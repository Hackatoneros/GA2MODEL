"""Download the public validation set: vessel GAs and data sheets that are not TR data.

    uv run python scripts/get_public_data.py
    uv run python -m ga2model.pipeline --all --data data/public/vessels --out outputs/public

Sources are public tender and sample documents (BHEL tender site, a pveng.com COMPRESS sample).
Each equipment is cut into the TR naming (`GAD_<TAG>_rev1.pdf`, `HDM_<TAG>.pdf`) under
`data/public/vessels/<TAG>/`, so the pipeline reads it unchanged. Like `data/tr`, it is never
committed: some pages carry the original project's confidentiality stamps.
"""

from __future__ import annotations

import urllib.request
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent / "data" / "public"
DOWNLOADS = ROOT / "downloads"
VESSELS = ROOT / "vessels"
TIMEOUT_S = 120
USER_AGENT = "Mozilla/5.0"

BHEL = "https://tenders.bhel.com/sites/default/files/"
FILES = {
    "Sample2_Drawing.pdf": "https://www.pveng.com/wp-content/uploads/2016/06/Sample2_Drawing.pdf",
    "4-Binder.pdf": BHEL + "4-Binder.pdf",
    "2-080557C-088-SP-0810-010_A.PDF": BHEL + "2-080557C-088-SP-0810-010_A.PDF",
    "3-HRRL_Fractionator_Column_Data_Sheet.pdf": BHEL + "3-HRRL_Fractionator_Column_Data_Sheet.pdf",
}

# TAG: (downloaded file, GA pages, HDM pages or None), 1-based inclusive page ranges.
EQUIPMENT = {
    # horizontal drum on saddles, dimensions in inches
    "PVE-5918": ("Sample2_Drawing.pdf", (1, 1), None),
    # column on a skirt
    "087-C-001": ("4-Binder.pdf", (30, 31), (27, 29)),
    # vertical drums on skirts
    "087-V-001": ("4-Binder.pdf", (38, 38), (35, 37)),
    "087-V-002": ("4-Binder.pdf", (45, 45), (42, 44)),
    "087-V-010": ("2-080557C-088-SP-0810-010_A.PDF", (7, 7), (4, 6)),
    # 54.5 m fractionator with two diameters; garbled text layer, needs OCR
    "111-C-2101": ("3-HRRL_Fractionator_Column_Data_Sheet.pdf", (4, 7), (1, 3)),
}


def download(name: str, url: str) -> Path:
    path = DOWNLOADS / name
    if path.exists():
        return path
    # Some hosts answer 403 to Python's default User-Agent.
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        data = response.read()
    if not data.startswith(b"%PDF"):
        raise ValueError(f"{url} did not return a PDF")
    path.write_bytes(data)
    return path


def cut(source: Path, pages: tuple[int, int], dest: Path) -> None:
    with pymupdf.open(source) as doc, pymupdf.open() as out:
        out.insert_pdf(doc, from_page=pages[0] - 1, to_page=pages[1] - 1)
        out.save(dest)


def main() -> None:
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    sources = {name: download(name, url) for name, url in FILES.items()}
    for tag, (name, ga_pages, hdm_pages) in EQUIPMENT.items():
        folder = VESSELS / tag
        folder.mkdir(parents=True, exist_ok=True)
        cut(sources[name], ga_pages, folder / f"GAD_{tag}_rev1.pdf")
        if hdm_pages:
            cut(sources[name], hdm_pages, folder / f"HDM_{tag}.pdf")
        print(f"{tag}: {', '.join(sorted(p.name for p in folder.iterdir()))}")
    print(f"Public validation set ready: {VESSELS}")


if __name__ == "__main__":
    main()
