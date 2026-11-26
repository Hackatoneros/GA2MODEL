"""Stable dotted paths for every `Value` of an `Equipment`.

Lists are keyed by their natural id so paths survive revisions:
`shell.inner_diameter`, `heads.top.kind`, `nozzles.N3.elevation`, `weights.operating`.
Courses are keyed by their number from the bottom: `shell.courses.1.thickness`.
"""

from __future__ import annotations

from collections.abc import Iterator

from pydantic import BaseModel

from ga2model.schema.models import Course, Equipment, Head, Nozzle, Value

GROUPS = ("shell", "support", "package", "design", "weights")
COURSED = ("shell", "support")  # groups with a `courses` list
TOP_LEVEL = ("tag", "equipment_type")


def _value_fields(model: BaseModel) -> Iterator[tuple[str, Value]]:
    for name in type(model).model_fields:
        attr = getattr(model, name)
        if isinstance(attr, Value):
            yield name, attr


def iter_values(eq: Equipment) -> Iterator[tuple[str, Value]]:
    for name in TOP_LEVEL:
        yield name, getattr(eq, name)
    for group in GROUPS:
        for name, value in _value_fields(getattr(eq, group)):
            yield f"{group}.{name}", value
    for group in COURSED:
        for number, course in enumerate(getattr(eq, group).courses, start=1):
            for name, value in _value_fields(course):
                yield f"{group}.courses.{number}.{name}", value
    for head in eq.heads:
        for name, value in _value_fields(head):
            yield f"heads.{head.position}.{name}", value
    for nozzle in eq.nozzles:
        for name, value in _value_fields(nozzle):
            yield f"nozzles.{nozzle.mark}.{name}", value


def get_value(eq: Equipment, path: str) -> Value | None:
    return dict(iter_values(eq)).get(path)


def find_head(eq: Equipment, position: str) -> Head | None:
    return next((h for h in eq.heads if h.position == position), None)


def find_nozzle(eq: Equipment, mark: str) -> Nozzle | None:
    return next((n for n in eq.nozzles if n.mark == mark), None)


def set_value(eq: Equipment, path: str, value: Value) -> None:
    """Assign `value` at `path`, creating the head or nozzle entry when it does not exist."""
    parts = path.split(".")
    if len(parts) == 1:
        setattr(eq, parts[0], value)
        return
    if parts[0] in COURSED and parts[1] == "courses":
        courses = getattr(eq, parts[0]).courses
        number = int(parts[2])
        while len(courses) < number:
            courses.append(Course())
        setattr(courses[number - 1], parts[3], value)
        return
    if parts[0] in GROUPS:
        setattr(getattr(eq, parts[0]), parts[1], value)
        return
    if parts[0] == "heads":
        head = find_head(eq, parts[1])
        if head is None:
            head = Head(position=parts[1])
            eq.heads.append(head)
        setattr(head, parts[2], value)
        return
    if parts[0] == "nozzles":
        nozzle = find_nozzle(eq, parts[1])
        if nozzle is None:
            nozzle = Nozzle(mark=parts[1])
            eq.nozzles.append(nozzle)
        setattr(nozzle, parts[2], value)
        return
    raise KeyError(f"unknown value path: {path}")
