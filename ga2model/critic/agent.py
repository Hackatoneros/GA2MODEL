"""A tool-using agent: a served model in a loop, calling tools until it calls `finish`."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from dataclasses import dataclass, field

from ga2model.critic.llm import chat

FINISH = "finish"
BUDGET_WARNING_TURNS = 3
# Older images are dropped from a conversation past this many base64 bytes (request limit).
MAX_IMAGE_BYTES = 9_000_000
USAGE_KEYS = ("prompt_tokens", "completion_tokens", "cache_read_input_tokens")


@dataclass
class Result:
    """What a tool hands back to the model: text, and images it should look at."""

    text: str
    images: list[bytes] = field(default_factory=list)

    def content(self) -> str | list[dict]:
        if not self.images:
            return self.text
        parts: list[dict] = [{"type": "text", "text": self.text}]
        for png in self.images:
            data = base64.b64encode(png).decode()
            # Anthropic's own image block: the serving layer passes tool results through as is.
            image = {"type": "base64", "media_type": "image/png", "data": data}
            parts.append({"type": "image", "source": image})
        return parts


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable[[dict], Result]

    def spec(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class Run:
    agent: str
    turns: int = 0
    finished: bool = False
    usage: dict[str, int] = field(default_factory=lambda: dict.fromkeys(USAGE_KEYS, 0))
    messages: list[dict] = field(default_factory=list)  # the conversation, to continue it


def _finish_tool() -> Tool:
    return Tool(
        FINISH,
        "Call once when your task is complete. Say briefly what you could not settle.",
        {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]},
        lambda args: Result("done"),
    )


def _image_bytes(message: dict) -> int:
    content = message.get("content")
    if not isinstance(content, list):
        return 0
    return sum(len(p["source"]["data"]) for p in content if p.get("type") == "image")


def _drop_old_images(messages: list[dict]) -> None:
    total = sum(_image_bytes(m) for m in messages)
    for message in messages:
        if total <= MAX_IMAGE_BYTES:
            return
        size = _image_bytes(message)
        if size:
            note = {"type": "text", "text": "[older image removed: zoom again if needed]"}
            message["content"] = [
                p if p.get("type") != "image" else note for p in message["content"]
            ]
            total -= size


def run_agent(
    agent: str,
    model: str,
    system: str,
    task: list[dict] | str,
    tools: list[Tool],
    max_turns: int,
    history: list[dict] | None = None,
) -> Run:
    """`history`: an earlier run's messages, to continue the same conversation with a new task
    (the server's prompt cache keeps that cheap)."""
    tools = [*tools, _finish_tool()]
    by_name = {tool.name: tool for tool in tools}
    specs = [tool.spec() for tool in tools]
    messages = history if history is not None else [{"role": "system", "content": system}]
    messages.append({"role": "user", "content": task})
    run = Run(agent, messages=messages)
    for turn in range(1, max_turns + 1):
        run.turns = turn
        _drop_old_images(messages)
        message, usage = chat(model, messages, specs)
        for key in USAGE_KEYS:
            run.usage[key] += usage.get(key, 0) or 0
        calls = message.get("tool_calls") or []
        reply = {"role": "assistant", "content": message.get("content") or ""}
        messages.append({**reply, "tool_calls": calls} if calls else reply)
        if not calls:
            if turn == max_turns:
                break
            hint = "Hand your results over with the tools, then call finish."
            messages.append({"role": "user", "content": hint})
            continue
        left = max_turns - turn
        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
                result = by_name[name].run(args)
            except Exception as err:  # the model sees its mistake and corrects the call
                result = Result(f"error: {type(err).__name__}: {err}")
            run.finished |= name == FINISH
            if left <= BUDGET_WARNING_TURNS and name != FINISH:
                result.text += f"\n[only {left} turn(s) left: hand over what you have, then finish]"
            messages.append(
                {"role": "tool", "tool_call_id": call["id"], "content": result.content()}
            )
        if run.finished:
            break
    return run
