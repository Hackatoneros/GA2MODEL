"""JSON contract shared by every pipeline step.

Every extracted quantity is a `Value`: value + unit + sources + confidence. A value without a
source and a confidence is a bug.

Conventions (to be checked against the reference IFCs once the TR dataset is available):
- Lengths in mm, masses in kg, pressures in barg, temperatures in degC, angles in deg.
- Origin on the vessel axis at the bottom of the support (base ring / grade), Z up.
- Nozzle `elevation` is the Z of the nozzle axis (shell nozzles) or of the flange face
  (head nozzles), measured from that origin. `projection` is the distance from the vessel axis to
  the flange face (shell nozzles); `offset` the radial distance of a head nozzle from the axis.
- A head nozzle with `outlet` = `side` leaves its head at `offset`, turns 90 deg and runs level
  to a flange facing out at `orientation`: `elevation` is the Z of that level run's axis and
  `projection` the distance from the vessel axis to its flange face (a gooseneck over the top
  head, an outlet through the skirt). Without it a head nozzle runs straight along the axis.
- Plan angle (`orientation`): 0 deg = plant North = +Y, growing clockwise seen from above.

Horizontal vessels (`equipment_type = horizontal_vessel`, on saddles) reuse the same fields:
- The vessel axis runs along +X at Z = `support.height` (base of the saddles to the axis).
  X = 0 is the first tangent line; `heads.bottom` closes X = 0, `heads.top` closes X = TL-TL.
- Nozzle `elevation` is the X position along the axis (nozzle axis for shell nozzles, flange face
  for head nozzles). `orientation` is the angle around the vessel axis: 0 deg = up (+Z), growing
  clockwise looking along +X (90 deg = -Y). `offset` keeps its meaning for head nozzles.
- `support.spacing` is the centre-to-centre distance between the two saddles, centred on the
  shell.
- `support.orientation` (legs): plan angle of the first leg; the others follow evenly round.
- `heads.top.flange_diameter`: outside diameter of the body flange a flat top cover is bolted
  to (the cover closes the shell at the top tangent line, which is the flange face).
- `heads.top.kind` = `dome`: a storage tank's dome roof, a spherical cap of `crown_radius`
  standing `depth` above the top of the shell.

Machine packages (`equipment_type` pump or compressor) use `package` instead of shell and heads:
- Frame: X along the shaft from the end of the base drawn on the left of the front view, Y across
  it (+Y the side the plan view draws on top), centred on the base, Z up from the bottom of the
  base.
- `package.shaft_height` / `shaft_offset`: Z and Y of the shaft centreline.
- Connection `x`, `y`, `z` (terminal point tables) are the flange face measured from the
  drawing's datum: a point on the shaft centreline at `package.datum_x` along the base.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "0.1"
HORIZONTAL_VESSEL = "horizontal_vessel"
# Machine packages (pump, compressor + driver on a baseplate): no shell, heads or tangent lines.
MECHANICAL_TYPES = ("pump", "compressor")

Method = Literal["pdf_text", "ocr", "vector", "excel", "model", "derived", "default", "human"]
ReviewState = Literal["draft", "approved", "corrected"]
BBox = tuple[float, float, float, float]
# What a position read from a document is measured from. GAs mostly measure nozzle elevations
# from the bottom tangent line (`+500 TO T.L.`, `EL.+ 24180` with `T.L. EL ±0.00`); the schema
# measures from the base. None: not a position, or the document does not say.
Datum = Literal["base", "bottom_tl"]


class Source(BaseModel):
    """Where a value was read: document, page and region (PDF points) or Excel cell."""

    document: str
    page: int | None = None
    bbox: BBox | None = None
    cell: str | None = None
    raw_text: str = ""
    method: Method
    component: str | None = None
    region_kind: str | None = None
    reference: str | None = None
    original_value: float | str | None = None
    original_unit: str | None = None
    view_bbox: BBox | None = None
    endpoints: list[tuple[float, float]] = Field(default_factory=list)
    datum: Datum | None = None  # positions only: what the document measured from
    notes: list[str] = Field(default_factory=list)  # ids of engineer notes the reader relied on
    rule: str | None = None  # learned extraction rule (`<id>@<version>`) that read the value


class Value(BaseModel):
    value: float | str | None = None
    unit: str | None = None
    confidence: float = 0.0
    sources: list[Source] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=list)
    review: ReviewState = "draft"

    @property
    def number(self) -> float | None:
        return self.value if isinstance(self.value, int | float) else None

    @property
    def known(self) -> bool:
        return self.value is not None


class Course(BaseModel):
    """One ring of plates of the shell or the skirt. Courses are listed from the bottom (the
    bottom tangent line for the shell, the base for the skirt) and stack one on the other, so
    each starts where the previous one ends. Path: `shell.courses.1.thickness`."""

    length: Value = Field(default_factory=Value)
    thickness: Value = Field(default_factory=Value)
    material: Value = Field(default_factory=Value)
    # A shell of several diameters (a column wider at the bottom): the course's own inside
    # diameter, and for a cone the one at its top end (empty: the same as at its bottom).
    inner_diameter: Value = Field(default_factory=Value)
    top_inner_diameter: Value = Field(default_factory=Value)


class Shell(BaseModel):
    inner_diameter: Value = Field(default_factory=Value)
    thickness: Value = Field(default_factory=Value)
    tangent_length: Value = Field(default_factory=Value)
    length_kind: Value = Field(default_factory=Value)
    courses: list[Course] = Field(default_factory=list)  # empty: one course, `thickness`


class Head(BaseModel):
    position: Literal["top", "bottom"]
    kind: Value = Field(default_factory=Value)
    depth: Value = Field(default_factory=Value)
    thickness: Value = Field(default_factory=Value)
    flange_diameter: Value = Field(default_factory=Value)  # bolted flat cover: body flange OD
    crown_radius: Value = Field(default_factory=Value)  # dome roof: radius of its sphere


class Nozzle(BaseModel):
    mark: str
    kind: Value = Field(default_factory=Value)
    state: Value = Field(default_factory=Value)
    service: Value = Field(default_factory=Value)
    size_dn: Value = Field(default_factory=Value)
    rating: Value = Field(default_factory=Value)
    facing: Value = Field(default_factory=Value)
    location: Value = Field(default_factory=Value)
    elevation: Value = Field(default_factory=Value)
    orientation: Value = Field(default_factory=Value)
    projection: Value = Field(default_factory=Value)
    offset: Value = Field(default_factory=Value)  # head nozzles: radial distance from the axis
    # Machine packages: flange face from the drawing's datum (see the package conventions).
    x: Value = Field(default_factory=Value)
    y: Value = Field(default_factory=Value)
    z: Value = Field(default_factory=Value)
    outlet: Value = Field(default_factory=Value)  # head nozzles: side when it turns out level
    # Flange specification from the nozzle schedule; dimensions come from the standards.
    flange_type: Value = Field(default_factory=Value)  # WN, LWN, SO, SW, LJ, BL, IRN, THREADED
    schedule: Value = Field(default_factory=Value)  # SCH80, STD, XS...
    wall_thickness: Value = Field(default_factory=Value)  # mm, when the table gives it instead
    standard: Value = Field(default_factory=Value)  # ASME B16.5, ASME B16.47A, EN 1092-1...
    cover: Value = Field(default_factory=Value)  # blind_flange when a remark says so


class Support(BaseModel):
    kind: Value = Field(default_factory=Value)
    height: Value = Field(default_factory=Value)
    spacing: Value = Field(default_factory=Value)  # saddles: centre-to-centre distance
    orientation: Value = Field(default_factory=Value)  # legs: plan angle of the first leg
    courses: list[Course] = Field(default_factory=list)  # skirt courses, from the base up


class Package(BaseModel):
    """Envelope of a machine package (pump or compressor with its driver on a baseplate or base
    frame): `length` along the shaft, `width` across it, `height` overall from the bottom of the
    base, `base_height` of the baseplate or base frame itself."""

    length: Value = Field(default_factory=Value)
    width: Value = Field(default_factory=Value)
    height: Value = Field(default_factory=Value)
    base_height: Value = Field(default_factory=Value)
    shaft_height: Value = Field(default_factory=Value)
    shaft_offset: Value = Field(default_factory=Value)
    datum_x: Value = Field(default_factory=Value)
    driver_end: Value = Field(default_factory=Value)  # start | end of the base along X
    process_outlet: Value = Field(default_factory=Value)  # up | down: process flanges' side
    # Foundation block longer than the base: the driver stands off the base frame, on it.
    foundation_length: Value = Field(default_factory=Value)
    # The train along the shaft, as pump GAs dimension it: the driven machine's centreline (the
    # axis its suction and discharge stand on) from the free end of the base, from there to its
    # shaft end, the distance between shaft ends (the coupling) and the driver's length.
    machine_axis: Value = Field(default_factory=Value)
    machine_length: Value = Field(default_factory=Value)
    dbse: Value = Field(default_factory=Value)
    driver_length: Value = Field(default_factory=Value)


class DesignData(BaseModel):
    pressure: Value = Field(default_factory=Value)
    temperature: Value = Field(default_factory=Value)
    material: Value = Field(default_factory=Value)
    code: Value = Field(default_factory=Value)
    corrosion_allowance: Value = Field(default_factory=Value)


class Weights(BaseModel):
    empty: Value = Field(default_factory=Value)
    operating: Value = Field(default_factory=Value)
    test: Value = Field(default_factory=Value)
    full: Value = Field(default_factory=Value)


class Finding(BaseModel):
    """Something the engineer should look at: a conflict between sources or a failed check."""

    path: str
    severity: Literal["info", "warning", "conflict"]
    message: str
    sources: list[Source] = Field(default_factory=list)


class DocumentRef(BaseModel):
    kind: str
    name: str
    pages: int = 0


class Equipment(BaseModel):
    schema_version: str = SCHEMA_VERSION
    tag: Value = Field(default_factory=Value)
    revision: str = ""
    equipment_type: Value = Field(default_factory=Value)
    shell: Shell = Field(default_factory=Shell)
    heads: list[Head] = Field(default_factory=list)
    nozzles: list[Nozzle] = Field(default_factory=list)
    support: Support = Field(default_factory=Support)
    package: Package = Field(default_factory=Package)  # machine packages only
    design: DesignData = Field(default_factory=DesignData)
    weights: Weights = Field(default_factory=Weights)
    findings: list[Finding] = Field(default_factory=list)
    documents: list[DocumentRef] = Field(default_factory=list)
    status: Literal["DRAFT", "APPROVED"] = "DRAFT"

    @property
    def horizontal(self) -> bool:
        return self.equipment_type.value == HORIZONTAL_VESSEL

    @property
    def mechanical(self) -> bool:
        return self.equipment_type.value in MECHANICAL_TYPES


class Change(BaseModel):
    path: str
    kind: Literal["added", "removed", "modified"]
    old: Value | None = None
    new: Value | None = None
    delta: float | None = None
    unit: str | None = None
    disciplines: list[str] = Field(default_factory=list)
    summary: str = ""


class TextChange(BaseModel):
    """Drawing text that changed between revisions without a schema field."""

    kind: Literal["added", "removed", "modified"]
    page: int
    text: str
    similar: str = ""  # the counterpart line this replaces, for 'modified'
    similarity: float = 0.0


class Delta(BaseModel):
    tag: str
    from_revision: str
    to_revision: str
    changes: list[Change] = Field(default_factory=list)
    text_changes: list[TextChange] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
