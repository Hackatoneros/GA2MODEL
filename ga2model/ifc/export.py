"""IFC4 export: Project > Site > Building > Storey > equipment > parts.

The equipment is an IfcTank (pressure vessel) for vessels, IfcPump / IfcCompressor for machines.

Built from plain entities (no ifcopenshell.api) so it does not depend on the api version.
Every part carries its values and their provenance (source + confidence) as property sets.

GlobalIds are derived from the TAG and a stable key (the part name for parts), so an element
keeps its id across revisions and BIM tools keep the links, comments and connections made on it.
Owner history (who, which tool, when) and references to the source documents of the revision
let an engineer trace the model back to the drawings it was read from.
"""

from __future__ import annotations

import importlib.util
import math
import re
import uuid
from pathlib import Path

import ifcopenshell
import ifcopenshell.guid

from ga2model.geometry import Bend, Box, Cylinder, HeadSolid, Part, Prism, Revolved
from ga2model.geometry.model import head_profile
from ga2model.schema import (
    Change,
    Delta,
    DocumentRef,
    Equipment,
    Value,
    find_nozzle,
    get_value,
    iter_values,
)

BLIND_COVER = "blind_flange"  # nozzle.cover when a blind flange closes the nozzle
PART_CLASS = {"nozzle": "IfcPipeFitting"}
DEFAULT_PART_CLASS = "IfcBuildingElementProxy"
DATA_PSET = "Pset_GA2MODEL_Data"
PROVENANCE_PSET = "Pset_GA2MODEL_Provenance"
GUID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "ga2model/ifc")

# Owner history: the model is a draft made by the tool, until an engineer approves it.
ORG_NAME = "Hackatoneros"
APP_NAME = "GA2MODEL"
APP_VERSION = "0.1.0"
PERSON_NAME = "GA2MODEL draft"
# Revision change marking: same palette as the viewer (one constant to align them).
CHANGE_PSET = "Pset_GA2MODEL_Change"
UNCHANGED_ACTIONS = {"NOTDEFINED", "NOCHANGE"}
CHANGE_COLORS = {
    "added": (0.0, 0.65, 0.31),  # green
    "modified": (1.0, 0.55, 0.0),  # orange
}
# Revision written in a file name: GAD_<TAG>_rev2.pdf, HDM_<TAG>_rev1.pdf, BOMBA-GA1-Rev0.pdf
FILE_REVISION = re.compile(r"[_-](rev\d+)$", re.IGNORECASE)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return tuple(c / n for c in v)


def _perpendicular(axis):
    return _unit(_cross(axis, (0.0, 0.0, 1.0))) if abs(axis[2]) < 0.9 else (1.0, 0.0, 0.0)


# Machine packages are IFC distribution elements of their own kind; vessels stay pressure vessels.
EQUIPMENT_ENTITY = {
    "pump": ("IfcPump", "NOTDEFINED"),
    "compressor": ("IfcCompressor", "NOTDEFINED"),
}
VESSEL_ENTITY = ("IfcTank", "PRESSUREVESSEL")
# Atmospheric storage tanks (API 650, EN 14015) are IfcTank STORAGE, not pressure vessels.
STORAGE_TYPES = {"tank": ("IfcTank", "STORAGE")}


def _equipment_entity(eq: Equipment) -> tuple[str, str]:
    kind = str(eq.equipment_type.value)
    return EQUIPMENT_ENTITY.get(kind) or STORAGE_TYPES.get(kind) or VESSEL_ENTITY


def _equipment_class(eq: Equipment) -> str:
    return _equipment_entity(eq)[0]


def _equipment_predefined(eq: Equipment) -> str:
    return _equipment_entity(eq)[1]


def file_revision(name: str) -> str | None:
    match = FILE_REVISION.search(Path(name).stem)
    return match.group(1).lower() if match else None


def describe_source(value: Value) -> str:
    if not value.sources:
        return ""
    s = value.sources[0]
    where = s.cell or (f"p{s.page} {[round(c) for c in s.bbox]}" if s.bbox else f"p{s.page}")
    return f"{s.document} {where} '{s.raw_text}' [{s.method}]"


class _Writer:
    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.f = ifcopenshell.file(schema="IFC4")
        # Deterministic export: same data -> same bytes, so commits dedupe and
        # `versioning status` reports clean on a clean re-run. Real run time
        # lives in the versioning log timestamps.
        self.f.header.file_name.time_stamp = "1970-01-01T00:00:00"
        self.origin = self._placement3d((0.0, 0.0, 0.0))
        self._user = None
        self._app = None
        self.context = self.f.create_entity(
            "IfcGeometricRepresentationContext",
            ContextType="Model",
            CoordinateSpaceDimension=3,
            Precision=1e-5,
            WorldCoordinateSystem=self.origin,
        )
        self.body = self.f.create_entity(
            "IfcGeometricRepresentationSubContext",
            ContextIdentifier="Body",
            ContextType="Model",
            ParentContext=self.context,
            TargetView="MODEL_VIEW",
        )

    def guid(self, key: str) -> str:
        """Same TAG + key -> same GlobalId in every revision."""
        return ifcopenshell.guid.compress(uuid.uuid5(GUID_NAMESPACE, f"{self.tag}/{key}").hex)

    def point(self, xyz):
        return self.f.create_entity("IfcCartesianPoint", Coordinates=tuple(float(c) for c in xyz))

    def direction(self, xyz):
        return self.f.create_entity("IfcDirection", DirectionRatios=tuple(float(c) for c in xyz))

    def _placement3d(self, location, axis=None, ref=None):
        return self.f.create_entity(
            "IfcAxis2Placement3D",
            Location=self.point(location),
            Axis=self.direction(axis) if axis else None,
            RefDirection=self.direction(ref) if ref else None,
        )

    def local_placement(self, relative_to=None):
        return self.f.create_entity(
            "IfcLocalPlacement", PlacementRelTo=relative_to, RelativePlacement=self.origin
        )

    def units(self):
        si = [
            ("LENGTHUNIT", "MILLI", "METRE"),
            ("AREAUNIT", None, "SQUARE_METRE"),
            ("VOLUMEUNIT", None, "CUBIC_METRE"),
            ("PLANEANGLEUNIT", None, "RADIAN"),
            ("MASSUNIT", "KILO", "GRAM"),
        ]
        units = [self.f.create_entity("IfcSIUnit", UnitType=t, Prefix=p, Name=n) for t, p, n in si]
        return self.f.create_entity("IfcUnitAssignment", Units=units)

    def cylinder(self, solid: Cylinder):
        if solid.inner_radius:
            profile = self.f.create_entity(
                "IfcCircleHollowProfileDef",
                ProfileType="AREA",
                Radius=solid.radius,
                WallThickness=solid.radius - solid.inner_radius,
            )
        else:
            profile = self.f.create_entity(
                "IfcCircleProfileDef", ProfileType="AREA", Radius=solid.radius
            )
        position = self._placement3d(solid.start, solid.axis, _perpendicular(solid.axis))
        return self.f.create_entity(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=position,
            ExtrudedDirection=self.direction((0, 0, 1)),
            Depth=solid.length,
        )

    def box(self, solid: Box):
        profile = self.f.create_entity(
            "IfcRectangleProfileDef", ProfileType="AREA", XDim=solid.size[0], YDim=solid.size[1]
        )
        base = (solid.centre[0], solid.centre[1], solid.centre[2] - solid.size[2] / 2)
        return self.f.create_entity(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=self._placement3d(base, (0, 0, 1), solid.x_axis),
            ExtrudedDirection=self.direction((0, 0, 1)),
            Depth=solid.size[2],
        )

    def head(self, solid: HeadSolid):
        return self._revolve(head_profile(solid), solid.base, solid.axis)

    def revolved(self, solid: Revolved):
        return self._revolve(list(solid.points), solid.base, solid.axis)

    def _revolve(self, points: list[tuple[float, float]], base, axis_direction):
        """A profile (radial, along the axis) revolved a full turn round the axis at `base`."""
        pts = [*points, points[0]]
        curve = self.f.create_entity("IfcPolyline", Points=[self.point(p) for p in pts])
        profile = self.f.create_entity(
            "IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=curve
        )
        radial = _perpendicular(axis_direction)
        position = self._placement3d(base, _cross(radial, axis_direction), radial)
        axis = self.f.create_entity(
            "IfcAxis1Placement", Location=self.point((0, 0, 0)), Axis=self.direction((0, 1, 0))
        )
        return self.f.create_entity(
            "IfcRevolvedAreaSolid",
            SweptArea=profile,
            Position=position,
            Axis=axis,
            Angle=2 * math.pi,
        )

    def bend(self, solid: Bend):
        """A quarter turn of a pipe section: the section starts in the plane normal to the flow
        and revolves about a line `bend_radius` away towards the turn."""
        if solid.inner_radius:
            profile = self.f.create_entity(
                "IfcCircleHollowProfileDef",
                ProfileType="AREA",
                Radius=solid.radius,
                WallThickness=solid.radius - solid.inner_radius,
            )
        else:
            profile = self.f.create_entity(
                "IfcCircleProfileDef", ProfileType="AREA", Radius=solid.radius
            )
        axis = self.f.create_entity(
            "IfcAxis1Placement",
            Location=self.point((solid.bend_radius, 0.0, 0.0)),
            Axis=self.direction((0, 1, 0)),
        )
        return self.f.create_entity(
            "IfcRevolvedAreaSolid",
            SweptArea=profile,
            Position=self._placement3d(solid.start, solid.axis, solid.turn),
            Axis=axis,
            Angle=math.pi / 2,
        )

    def prism(self, solid: Prism):
        """A section across the vessel axis extruded along +X: profile X -> Y, profile Y -> Z."""
        pts = [*solid.points, solid.points[0]]
        curve = self.f.create_entity("IfcPolyline", Points=[self.point(p) for p in pts])
        profile = self.f.create_entity(
            "IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=curve
        )
        return self.f.create_entity(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=self._placement3d((solid.start_x, 0.0, 0.0), (1, 0, 0), (0, 1, 0)),
            ExtrudedDirection=self.direction((0, 0, 1)),
            Depth=solid.length,
        )

    def shape(self, part: Part):
        items = []
        for solid in part.solids:
            if isinstance(solid, Cylinder) and solid.length > 0:
                items.append(self.cylinder(solid))
            elif isinstance(solid, Box):
                items.append(self.box(solid))
            elif isinstance(solid, HeadSolid):
                items.append(self.head(solid))
            elif isinstance(solid, Bend):
                items.append(self.bend(solid))
            elif isinstance(solid, Prism):
                items.append(self.prism(solid))
            elif isinstance(solid, Revolved):
                items.append(self.revolved(solid))
        if not items:  # every solid degenerate: an element without a shape, never an empty one
            return None
        rep = self.f.create_entity(
            "IfcShapeRepresentation",
            ContextOfItems=self.body,
            RepresentationIdentifier="Body",
            RepresentationType="SweptSolid",
            Items=items,
        )
        return self.f.create_entity("IfcProductDefinitionShape", Representations=[rep])

    def _nominal(self, value):
        if isinstance(value, bool):
            return self.f.create_entity("IfcBoolean", value)
        if isinstance(value, int | float):
            return self.f.create_entity("IfcReal", float(value))
        return self.f.create_entity("IfcLabel", str(value)[:255])

    def pset(self, owner, name: str, props: dict[str, object]) -> None:
        values = [
            self.f.create_entity(
                "IfcPropertySingleValue", Name=key, NominalValue=self._nominal(val)
            )
            for key, val in props.items()
            if val is not None
        ]
        if not values:
            return
        key = f"{owner.GlobalId}/{name}"
        pset = self.f.create_entity(
            "IfcPropertySet", GlobalId=self.guid(key), Name=name, HasProperties=values
        )
        self.f.create_entity(
            "IfcRelDefinesByProperties",
            GlobalId=self.guid(f"{key}/rel"),
            RelatedObjects=[owner],
            RelatingPropertyDefinition=pset,
        )

    def owner_history(self, action: str = "NOTDEFINED"):
        """One owner history per change action: the IFC-native revision marking."""
        if self._user is None:
            organization = self.f.create_entity("IfcOrganization", Name=ORG_NAME)
            person = self.f.create_entity("IfcPerson", FamilyName=PERSON_NAME)
            self._user = self.f.create_entity(
                "IfcPersonAndOrganization", ThePerson=person, TheOrganization=organization
            )
            self._app = self.f.create_entity(
                "IfcApplication",
                ApplicationDeveloper=organization,
                Version=APP_VERSION,
                ApplicationFullName=APP_NAME,
                ApplicationIdentifier=APP_NAME,
            )
        return self.f.create_entity(
            "IfcOwnerHistory",
            OwningUser=self._user,
            OwningApplication=self._app,
            ChangeAction=action,
            # Deterministic export: the same data must produce the same bytes, so the
            # commits dedupe and `versioning status` reports clean on a clean re-run.
            # The real run time lives in the versioning log timestamps.
            CreationDate=0,
            # IFC4 rule CorrectChangeAction: an ADDED / MODIFIED action needs its date.
            LastModifiedDate=None if action in UNCHANGED_ACTIONS else 0,
        )

    def change_style(self, kind: str) -> object:
        """Surface colour for a changed part, so any BIM tool shows the revision."""
        rgb = CHANGE_COLORS[kind]
        colour = self.f.create_entity("IfcColourRgb", Red=rgb[0], Green=rgb[1], Blue=rgb[2])
        rendering = self.f.create_entity(
            "IfcSurfaceStyleRendering",
            SurfaceColour=colour,
            Transparency=0.0,
            ReflectanceMethod="NOTDEFINED",
        )
        return self.f.create_entity(
            "IfcSurfaceStyle", Name=f"GA2MODEL {kind}", Side="BOTH", Styles=[rendering]
        )

    def mark_change(self, shape, kind: str) -> None:
        """Colour every representation item of a part."""
        style = self.change_style(kind)
        for representation in shape.Representations:
            for item in representation.Items:
                self.f.create_entity("IfcStyledItem", Styles=[style], Item=item)

    def documents(self, owner, documents: list[DocumentRef]) -> None:
        """Reference each source document from `owner`; the link id is stable per document kind."""
        for doc in documents:
            pages = f", {doc.pages} pages" if doc.pages else ""
            info = self.f.create_entity(
                "IfcDocumentInformation",
                Identification=doc.name,
                Name=doc.name,
                Description=f"{doc.kind} source document{pages}",
                Location=doc.name,
                Purpose=doc.kind,
                Revision=file_revision(doc.name),
            )
            # IFC4 rule WR1: a reference has a Name or a ReferencedDocument, not both.
            reference = self.f.create_entity(
                "IfcDocumentReference",
                Location=doc.name,
                Identification=doc.kind,
                ReferencedDocument=info,
            )
            self.f.create_entity(
                "IfcRelAssociatesDocument",
                GlobalId=self.guid(f"{owner.GlobalId}/document/{doc.kind}"),
                RelatedObjects=[owner],
                RelatingDocument=reference,
            )

    def stamp(self, history) -> None:
        """Give every rooted entity an owner history (one pass, after the model is built).

        Parts marked with a change keep their ADDED / MODIFIED history."""
        for entity in self.f.by_type("IfcRoot"):
            if getattr(entity, "OwnerHistory", None) is None:
                entity.OwnerHistory = history

    def nozzle_port(self, nozzle: object, part: Part, placement, blind: bool) -> object:
        """One IfcDistributionPort at the nozzle flange face, nested to the nozzle.

        SP3D / Tekla / Revit connect a pipe line to a port, not to the fitting: the port
        sits at the flange face pointing outwards, so the line lands on the right point. A
        blind flange bolted on the face is the last solid: the face is the one before it."""
        flange = part.solids[-2] if blind else part.solids[-1]
        face = tuple(a + flange.length * b for a, b in zip(flange.start, flange.axis, strict=True))
        port_place = self.f.create_entity(
            "IfcLocalPlacement",
            PlacementRelTo=placement,
            RelativePlacement=self._placement3d(face, flange.axis, _perpendicular(flange.axis)),
        )
        port = self.f.create_entity(
            "IfcDistributionPort",
            GlobalId=self.guid(f"port/{part.name}"),
            Name=f"{part.name} face",
            ObjectPlacement=port_place,
        )
        self.f.create_entity(
            "IfcRelNests",
            GlobalId=self.guid(f"port/{part.name}/nests"),
            RelatingObject=nozzle,
            RelatedObjects=[port],
        )
        return port

    def aggregate(self, parent, children) -> None:
        if not children:
            return
        self.f.create_entity(
            "IfcRelAggregates",
            GlobalId=self.guid(f"{parent.GlobalId}/aggregates"),
            RelatingObject=parent,
            RelatedObjects=children,
        )


def _value_props(eq: Equipment, paths: list[str]) -> tuple[dict, dict]:
    data, provenance = {}, {}
    for path in paths:
        value = get_value(eq, path)
        if value is None or not value.known:
            continue
        key = f"{path} [{value.unit}]" if value.unit else path
        data[key] = value.value
        provenance[f"{path}.confidence"] = value.confidence
        provenance[f"{path}.source"] = describe_source(value)
        provenance[f"{path}.review"] = value.review
    return data, provenance


def _part_of(path: str) -> str | None:
    """The IFC element (part) a changed schema field belongs to; None = the vessel."""
    if path.startswith("nozzles."):
        return path.split(".")[1]
    if path.startswith("shell."):
        return "Shell"
    if path.startswith("heads."):
        return f"Head {path.split('.')[1]}"
    if path.startswith("support."):
        return "Support"
    return None


def _changes_by_part(changes: list[Change]) -> dict[str, dict]:
    """part name -> {kind, fields} for the parts the revision touched."""
    parts: dict[str, dict] = {}
    for change in changes:
        part = _part_of(change.path)
        if part is None:
            continue
        entry = parts.setdefault(part, {"kind": change.kind, "fields": []})
        if change.kind == "added":  # a part appears once: keep the stronger action
            entry["kind"] = "added"
        entry["fields"].append(change.path)
    return parts


def _match_change(by_part: dict[str, dict], name: str) -> dict | None:
    if name in by_part:  # nozzle marks are exact part names
        return by_part[name]
    if name.split(" ")[0] == "Support":  # "Support skirt / legs / saddles"
        return next(
            (entry for part, entry in by_part.items() if part.startswith("Support")),
            None,
        )
    return None


def write_ifc(
    eq: Equipment, parts: list[Part], path: Path, changes: list[Change] | None = None
) -> None:
    tag = str(eq.tag.value)
    by_part = _changes_by_part(changes or [])
    w = _Writer(tag)
    project = w.f.create_entity(
        "IfcProject",
        GlobalId=w.guid("project"),
        Name=f"GA2MODEL {tag}",
        RepresentationContexts=[w.context],
        UnitsInContext=w.units(),
    )
    site_place = w.local_placement()
    site = w.f.create_entity(
        "IfcSite",
        GlobalId=w.guid("site"),
        Name="Site",
        ObjectPlacement=site_place,
        CompositionType="ELEMENT",
    )
    building_place = w.local_placement(site_place)
    building = w.f.create_entity(
        "IfcBuilding",
        GlobalId=w.guid("building"),
        Name="Plant",
        ObjectPlacement=building_place,
        CompositionType="ELEMENT",
    )
    storey_place = w.local_placement(building_place)
    storey = w.f.create_entity(
        "IfcBuildingStorey",
        GlobalId=w.guid("storey"),
        Name="Grade",
        ObjectPlacement=storey_place,
        CompositionType="ELEMENT",
        Elevation=0.0,
    )
    w.aggregate(project, [site])
    w.aggregate(site, [building])
    w.aggregate(building, [storey])

    tank_place = w.local_placement(storey_place)
    tank = w.f.create_entity(
        _equipment_class(eq),
        GlobalId=w.guid("equipment"),
        Name=tag,
        Description=f"{eq.status} {eq.revision}",
        ObjectType=str(eq.equipment_type.value),
        ObjectPlacement=tank_place,
        PredefinedType=_equipment_predefined(eq),
    )
    w.f.create_entity(
        "IfcRelContainedInSpatialStructure",
        GlobalId=w.guid(f"{storey.GlobalId}/contains"),
        RelatedElements=[tank],
        RelatingStructure=storey,
    )
    equipment_paths = [p for p, _ in iter_values(eq) if not p.startswith(("nozzles.", "heads."))]
    data, provenance = _value_props(eq, equipment_paths)
    w.pset(tank, DATA_PSET, {"Status": eq.status, "Revision": eq.revision, **data})
    w.pset(tank, PROVENANCE_PSET, provenance)
    w.documents(tank, eq.documents)
    if changes is not None:
        removed = [c.summary for c in changes if c.kind == "removed"]
        vessel_fields = [c.summary for c in changes if _part_of(c.path) is None]
        w.pset(
            tank,
            CHANGE_PSET,
            {
                "RemovedParts": "; ".join(removed) or None,
                "VesselFields": "; ".join(vessel_fields) or None,
            },
        )

    elements = []
    for part in parts:
        ifc_class = PART_CLASS.get(part.role, DEFAULT_PART_CLASS)
        change = _match_change(by_part, part.name)
        element = w.f.create_entity(
            ifc_class,
            GlobalId=w.guid(f"part/{part.name}"),
            Name=part.name,
            ObjectType=part.role.upper(),
            ObjectPlacement=w.local_placement(tank_place),
            # No solids: a nozzle whose position was not read, listed without geometry.
            Representation=w.shape(part) if part.solids else None,
            PredefinedType="USERDEFINED",
        )
        data, provenance = _value_props(eq, part.paths)
        w.pset(element, DATA_PSET, {"Role": part.role, **data})
        notes = {"Notes": "; ".join(part.notes)} if part.notes else {}
        w.pset(element, PROVENANCE_PSET, {**provenance, **notes})
        if change is not None:
            element.OwnerHistory = w.owner_history(
                "ADDED" if change["kind"] == "added" else "MODIFIED"
            )
            w.pset(
                element,
                CHANGE_PSET,
                {
                    "Change": change["kind"],
                    "Fields": "; ".join(change["fields"]),
                },
            )
            if element.Representation:
                w.mark_change(element.Representation, change["kind"])
        elements.append(element)
        if part.role == "nozzle" and part.solids:
            nozzle = find_nozzle(eq, part.name)
            blind = nozzle is not None and nozzle.cover.value == BLIND_COVER
            port = w.nozzle_port(element, part, tank_place, blind)
            port_paths = [
                f"nozzles.{part.name}.{f}" for f in ("size_dn", "rating", "facing", "service")
            ]
            port_data, _ = _value_props(eq, port_paths)
            w.pset(port, DATA_PSET, port_data)
    w.aggregate(tank, elements)
    w.stamp(w.owner_history())
    path.parent.mkdir(parents=True, exist_ok=True)
    w.f.write(str(path))


def _fmt(value: Value) -> str:
    number = value.number
    shown = f"{number:g}" if number is not None else str(value.value)
    return f"{shown} {value.unit}" if value.unit else shown


def _part_keys(name: str, changes: list) -> list:
    """The changes of one part, matched the same way the coloured model matches them."""
    return [
        c
        for c in changes
        if _part_of(c.path) == name
        or (_part_of(c.path) == "Support" and name.startswith("Support"))
    ]


def _change_props(change: Change, prefix: str) -> dict[str, object]:
    """What a reviewer opens alone needs: old and new value and the source."""
    old = _fmt(change.old) if change.old is not None else "-"
    new = _fmt(change.new) if change.new is not None else "-"
    source = describe_source(change.new or change.old)
    confidence = (change.new or change.old).confidence
    return {
        f"{prefix} change ({change.path})": f"{old} -> {new}",
        f"{prefix} source": source,
        f"{prefix} confidence": confidence,
        f"{prefix} kind": change.kind,
    }


def write_delta_ifc(eq: Equipment, parts: list[Part], delta: Delta, path: Path) -> int:
    """A self-contained IFC with only the parts a revision pair added or modified.

    Same GlobalIds as model.ifc, so the elements link back to the full model; the final
    (to-revision) geometry; a pset per element with the change, old and new value and the
    source; the removed marks in a pset of the vessel. Returns the element count."""
    tag = str(eq.tag.value)
    w = _Writer(tag)
    project = w.f.create_entity(
        "IfcProject",
        GlobalId=w.guid("project"),
        Name=f"GA2MODEL {tag} delta",
        RepresentationContexts=[w.context],
        UnitsInContext=w.units(),
    )
    site = w.f.create_entity(
        "IfcSite",
        GlobalId=w.guid("site"),
        Name="Site",
        ObjectPlacement=w.local_placement(),
    )
    building = w.f.create_entity(
        "IfcBuilding",
        GlobalId=w.guid("building"),
        Name="Plant",
        ObjectPlacement=w.local_placement(),
    )
    w.aggregate(project, [site])
    w.aggregate(site, [building])
    tank_place = w.local_placement()
    tank = w.f.create_entity(
        _equipment_class(eq),
        GlobalId=w.guid("equipment"),
        Name=tag,
        Description=f"delta {delta.from_revision} -> {delta.to_revision}",
        ObjectType=str(eq.equipment_type.value),
        ObjectPlacement=tank_place,
        PredefinedType=_equipment_predefined(eq),
    )
    w.f.create_entity(
        "IfcRelContainedInSpatialStructure",
        GlobalId=w.guid(f"{building.GlobalId}/contains"),
        RelatedElements=[tank],
        RelatingStructure=building,
    )
    removed = "; ".join(c.summary for c in delta.changes if c.kind == "removed") or None
    w.pset(
        tank,
        CHANGE_PSET,
        {
            "FromRevision": delta.from_revision,
            "ToRevision": delta.to_revision,
            "RemovedParts": removed,
        },
    )
    count = 0
    elements = []
    for part in parts:
        fields = _part_keys(part.name, delta.changes)
        if not fields:
            continue
        props: dict[str, object] = {
            "FromRevision": delta.from_revision,
            "ToRevision": delta.to_revision,
        }
        for i, change in enumerate(fields):
            props.update(_change_props(change, str(i + 1)))
        element = w.f.create_entity(
            PART_CLASS.get(part.role, DEFAULT_PART_CLASS),
            GlobalId=w.guid(f"part/{part.name}"),
            Name=part.name,
            ObjectType=part.role.upper(),
            ObjectPlacement=w.local_placement(tank_place),
            Representation=w.shape(part) if part.solids else None,
            PredefinedType="USERDEFINED",
        )
        w.pset(element, CHANGE_PSET, props)
        elements.append(element)
        count += 1
    w.aggregate(tank, elements)
    w.stamp(w.owner_history())
    path.parent.mkdir(parents=True, exist_ok=True)
    w.f.write(str(path))
    return count


def validate_ifc(path: Path) -> list[str]:
    """Schema validation messages, the IFC4 EXPRESS WHERE rules included (empty list = valid).

    IfcOpenShell evaluates those rules through pytest's assertion rewriting: without the dev
    dependencies installed (`uv sync`) only the schema is checked, and the list says so."""
    import ifcopenshell.validate

    express = importlib.util.find_spec("_pytest") is not None
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifcopenshell.open(str(path)), logger, express_rules=express)
    issues = [str(s.get("message", s)) for s in logger.statements]
    if not express:
        issues.append("EXPRESS rules not checked: pytest missing (run `uv sync`)")
    return issues
