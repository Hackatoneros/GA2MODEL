"""Install only the language data needed by PyMuPDF's bundled local OCR engine."""

from __future__ import annotations

import hashlib
import urllib.request
from pathlib import Path

MODEL_URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata"
MODEL_SHA256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"


def main() -> None:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from ga2model.ingest.ocr import TESSDATA_DIR

    model = TESSDATA_DIR / "eng.traineddata"
    data = (
        model.read_bytes()
        if model.exists()
        else urllib.request.urlopen(MODEL_URL, timeout=60).read()
    )
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("unexpected OCR language data checksum")
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(data)
    print(f"Local OCR ready: {model}")


if __name__ == "__main__":
    main()
