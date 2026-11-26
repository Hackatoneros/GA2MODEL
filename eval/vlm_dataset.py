"""Fine-tuning examples for the vision reader, built from eval/synthgen.py drawings.

One example = one tile of a drawing + the prompt the reader would send + the JSON answer it should
get back. Tiles, images and prompts come from ga2model/extract/readers/local_vlm.py itself, so the
model trains on exactly what it will see in use. The answer holds only what is printed whole
inside the tile, copied as printed; a value cut by the tile edge is not asked for in that example,
so the model is never taught to omit something it can read.

The requests vary like the pipeline's: all 16 fields, a few missing ones, or only the nozzle
schedule. Splits go by drawing, never by tile; one drawing style family (synthgen
HELD_OUT_FAMILY) is kept out of training altogether as a transfer check.

    uv run python -m eval.vlm_dataset --data data/synthgen --out data/vlm_dataset

Writes <out>/images/*.png and <out>/{train,val,val_heldout}.jsonl in chat format:
{"id", "drawing", "messages": [{"role": "user", "content": [{"type": "image", "image": path},
{"type": "text", "text": prompt}]}, {"role": "assistant", "content": [{"type": "text", "text":
answer JSON}]}]}. Nothing here goes to git (data/ is ignored).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from eval.synthgen import HELD_OUT_FAMILY, OUT_DIR
from ga2model.config import DATA_DIR
from ga2model.extract.readers.local_vlm import FIELD_HINTS, _prompt, tile_image, tiles

DATASET_DIR = DATA_DIR / "vlm_dataset"
VAL_SHARE = 0.1
KEEP_EMPTY = 0.3  # share of tiles with nothing to answer that stay in, to teach omission
SUBSET_RANGE = (2, 8)
REQUESTS = ("all", "subset", "nozzles_only")
REQUEST_WEIGHTS = (0.4, 0.4, 0.2)
NOZZLE_KEYS = ("size", "rating", "facing", "service", "elevation", "orientation", "projection")
# One `HEADS: ...` line on a drawing answers both heads.
ALIASES = {"heads.bottom.kind": "heads.top.kind"}


def _inside(box: list[float], tile: tuple[float, float, float, float]) -> bool:
    return box[0] >= tile[0] and box[1] >= tile[1] and box[2] <= tile[2] and box[3] <= tile[3]


def _touches(box: list[float], tile: tuple[float, float, float, float]) -> bool:
    return box[0] < tile[2] and box[2] > tile[0] and box[1] < tile[3] and box[3] > tile[1]


def _split(tag: str, family: int) -> str:
    if family == HELD_OUT_FAMILY:
        return "val_heldout"
    bucket = int(hashlib.sha256(tag.encode()).hexdigest(), 16) % 1000 / 1000
    return "val" if bucket < VAL_SHARE else "train"


def _request(rng: random.Random) -> tuple[list[str], bool]:
    kind = rng.choices(REQUESTS, REQUEST_WEIGHTS)[0]
    paths = list(FIELD_HINTS)
    if kind == "nozzles_only":
        return [], True
    if kind == "subset":
        paths = rng.sample(paths, rng.randint(*SUBSET_RANGE))
    return paths, rng.random() < 0.7


def _answer(printed: dict, tile, paths: list[str], want_nozzles: bool) -> tuple[dict, list[str]]:
    """The expected JSON for one tile, and the requested paths that stay asked (a value cut by the
    tile edge is dropped from the request instead of being answered as absent)."""
    asked, fields = [], []
    for path in paths:
        source = ALIASES.get(path, path)
        printed_here = [f for f in printed["fields"] if f["path"] == source]
        whole = [f for f in printed_here if _inside(f["bbox"], tile)]
        if whole:
            fields.append({"path": path, "text": whole[0]["text"]})
            asked.append(path)
        elif not any(_touches(f["bbox"], tile) for f in printed_here):
            asked.append(path)  # truly absent from this tile: the right answer is to omit it
    nozzles = []
    if want_nozzles:
        for row in printed["nozzles"]:
            mark = row["cells"].get("mark")
            if not mark or not _inside(mark["bbox"], tile):
                continue
            entry = {"mark": mark["text"]}
            entry |= {
                key: cell["text"]
                for key, cell in row["cells"].items()
                if key in NOZZLE_KEYS and _inside(cell["bbox"], tile)
            }
            nozzles.append(entry)
    return {"fields": fields, "nozzles": nozzles}, asked


def _examples(folder: Path, rev: int, out: Path, rng: random.Random) -> list[tuple[str, dict]]:
    printed = json.loads((folder / "truth" / f"printed_rev{rev}.json").read_text())
    pdf = folder / f"GAD_{folder.name}_rev{rev}.pdf"
    sheet = printed["page"]
    page = SimpleNamespace(path=pdf, number=1, width=sheet["width"], height=sheet["height"])
    split = _split(folder.name, printed["family"])
    found = []
    for t, tile in enumerate(tiles(page)):
        paths, want_nozzles = _request(rng)
        answer, asked = _answer(printed, tile, paths, want_nozzles)
        if not answer["fields"] and not answer["nozzles"] and rng.random() > KEEP_EMPTY:
            continue
        name = f"{folder.name}_rev{rev}_t{t}"
        image = out / "images" / f"{name}.png"
        image.write_bytes(tile_image(page, tile))
        example = {
            "id": name,
            "drawing": folder.name,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "image": str(image.relative_to(out))},
                        {"type": "text", "text": _prompt(asked, want_nozzles)},
                    ],
                },
                {"role": "assistant", "content": [{"type": "text", "text": json.dumps(answer)}]},
            ],
        }
        found.append((split, example))
    return found


def build(data: Path, out: Path, seed: int = 0) -> Counter:
    rng = random.Random(seed)
    (out / "images").mkdir(parents=True, exist_ok=True)
    files = {s: (out / f"{s}.jsonl").open("w") for s in ("train", "val", "val_heldout")}
    counts: Counter = Counter()
    try:
        for folder in sorted(p for p in data.iterdir() if (p / "truth").is_dir()):
            for printed in sorted((folder / "truth").glob("printed_rev*.json")):
                rev = int(printed.stem.removeprefix("printed_rev"))
                for split, example in _examples(folder, rev, out, rng):
                    files[split].write(json.dumps(example, ensure_ascii=False) + "\n")
                    counts[split] += 1
    finally:
        for f in files.values():
            f.close()
    return counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Build the vision reader fine-tuning dataset")
    parser.add_argument("--data", type=Path, default=OUT_DIR)
    parser.add_argument("--out", type=Path, default=DATASET_DIR)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    counts = build(args.data, args.out, args.seed)
    print(f"examples: {dict(counts)} -> {args.out}")


if __name__ == "__main__":
    main()
