"""Shell material read by its shape: a standard grade on a row about the shell.

Data sheets often list materials per part without a `MATERIAL` label (`13 Shell / Cone
SA-516 Gr.60N 26,24, 22`), and a label can hold a description instead of the grade
(`Shell material: Killed Carbon Steel`). A grade designation on a row that names the shell is
read whatever the row's label says.
"""

from __future__ import annotations

from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext, component_in
from ga2model.extract.layout import text_of
from ga2model.extract.vocab import material_grade
from ga2model.ingest import Page


def shell_material(page: Page) -> list[Candidate]:
    context = DrawingContext(page)
    found = []
    for row in context.rows:
        text = text_of(row)
        grade = material_grade(text)
        if grade is None or component_in(text) != "shell":
            continue
        source = context.source(row, component="shell")
        found.append(Candidate("design.material", grade, None, source, "label"))
    return found
