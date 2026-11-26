"""Build the glyph-order tables `ga2model/ingest/glyph_tables/` from installed fonts.

PDFs that embed a font subset without a character map extract glyph ids instead of text; the
glyph order of the full font maps them back (see `ga2model/ingest/glyphs.py`). A table holds only
glyph id -> character numbers, never font data.

    uv run python scripts/build_glyph_tables.py [--fonts /mnt/c/Windows/Fonts]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ga2model.ingest.glyphs import TABLE_DIR, glyph_map  # noqa: E402

# Font family (as the PDF names it, weights removed) -> font files of a standard Windows install.
# The weights of a family share one glyph order, so their maps merge into one table.
FONTS = {
    "calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf", "calibril.ttf"),
    "arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
}
DEFAULT_FONT_DIRS = (Path("/mnt/c/Windows/Fonts"), Path("C:/Windows/Fonts"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fonts", type=Path, help="folder with the font files")
    args = parser.parse_args()
    folders = [args.fonts] if args.fonts else [d for d in DEFAULT_FONT_DIRS if d.exists()]
    if not folders:
        raise SystemExit("no font folder found: pass --fonts")
    TABLE_DIR.mkdir(parents=True, exist_ok=True)
    for family, filenames in FONTS.items():
        mapping: dict[int, str] = {}
        sources = []
        for filename in filenames:
            path = next((f / filename for f in folders if (f / filename).exists()), None)
            if path is None:
                continue
            for gid, char in glyph_map(pymupdf.Font(fontfile=str(path))).items():
                mapping.setdefault(gid, char)
            sources.append(filename)
        if not mapping:
            print(f"skip {family}: none of {filenames} found")
            continue
        table = {
            "family": family,
            "sources": sources,
            "map": {str(gid): char for gid, char in sorted(mapping.items())},
        }
        out = TABLE_DIR / f"{family}.json"
        out.write_text(json.dumps(table, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
        print(f"{family}: {len(mapping)} glyphs from {', '.join(sources)} -> {out}")


if __name__ == "__main__":
    main()
