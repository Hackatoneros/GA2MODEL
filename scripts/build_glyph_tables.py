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

# Table key (as `glyphs.font_key` names the PDF font) -> font file of a standard Windows install.
FONTS = {
    "calibri": "calibri.ttf",
    "calibri-bold": "calibrib.ttf",
    "calibri-italic": "calibrii.ttf",
    "calibri-bolditalic": "calibriz.ttf",
    "calibri-light": "calibril.ttf",
    "arial": "arial.ttf",
    "arial-bold": "arialbd.ttf",
    "arial-italic": "ariali.ttf",
    "arial-bolditalic": "arialbi.ttf",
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
    for key, filename in FONTS.items():
        path = next((f / filename for f in folders if (f / filename).exists()), None)
        if path is None:
            print(f"skip {key}: {filename} not found")
            continue
        font = pymupdf.Font(fontfile=str(path))
        mapping = glyph_map(font)
        table = {
            "font": key,
            "source": filename,
            "glyph_count": font.glyph_count,
            "map": {str(gid): char for gid, char in sorted(mapping.items())},
        }
        out = TABLE_DIR / f"{key}.json"
        out.write_text(json.dumps(table, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
        print(f"{key}: {len(mapping)} glyphs from {path} -> {out}")


if __name__ == "__main__":
    main()
