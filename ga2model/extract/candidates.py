"""A reading of one field from one place, before sources are reconciled."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ga2model.config import BASE_SCORE
from ga2model.schema import Source


@dataclass
class Candidate:
    path: str
    value: float | str
    unit: str | None
    source: Source
    origin: str  # key of BASE_SCORE: table, label, excel, dimension, ...
    bonus: float = 0.0  # extraction-specific adjustment (e.g. scale-fit residual)
    superseded: bool = False  # from a document issued before the revision being read

    @property
    def score(self) -> float:
        maximum = 0.7 if self.source.method == "ocr" else 0.99
        return max(0.0, min(maximum, BASE_SCORE[self.origin] + self.bonus))

    @property
    def doc_kind(self) -> str:
        """GAD / HDM / VESOR / ESTRUCTURA from the TR file name, OTHER otherwise."""
        match = re.match(r"(GAD|HDM|VESOR|ESTRUCTURA)_", self.source.document, re.IGNORECASE)
        return match.group(1).upper() if match else "OTHER"
