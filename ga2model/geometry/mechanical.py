"""Machine package (pump or compressor with its driver on a base) as a simplified model.

The least data that still places the package: a base frame (length x width x base height), the
machine train as one envelope above it, and the connections from the schedule, each sized by the
standards. Connections whose position the drawing does not give stand in a row on top of the
envelope, flagged for review, so the model shows what the package connects without pretending
to know where.

Frame: X along the shaft from one end of the base, Y across it (centred), Z up from the bottom.
"""

from __future__ import annotations

from ga2model.geometry.model import UP, Box, Part, flanged_nozzle, nozzle_paths
from ga2model.schema import Equipment, Nozzle

TRAIN_LENGTH_RATIO = 0.9  # the machine train covers this share of the base length
TRAIN_WIDTH_RATIO = 0.6  # and this share of its width
CONNECTION_STANDOUT_MM = 250.0  # flange face above the envelope top
PACKAGE_PATHS = ["package.length", "package.width", "package.height", "package.base_height"]
UNPLACED = "position not read from the drawing: placed in a row on top for review"


def _size(eq: Equipment, field: str) -> float:
    value = getattr(eq.package, field).number
    if value is None:
        raise ValueError(f"package needs package.{field}; it has no default")
    return float(value)


def _connection(nozzle: Nozzle, at: tuple[float, float, float]) -> Part:
    solids, notes = flanged_nozzle(nozzle, at, UP, CONNECTION_STANDOUT_MM)
    return Part(nozzle.mark, "nozzle", solids, nozzle_paths(nozzle, ()), [UNPLACED, *notes])


def build_mechanical_parts(eq: Equipment) -> list[Part]:
    length, width = _size(eq, "length"), _size(eq, "width")
    height, base = _size(eq, "height"), _size(eq, "base_height")
    base_frame = Box((length / 2, 0.0, base / 2), (length, width, base))
    train_height = max(height - base, base)
    train = Box(
        (length / 2, 0.0, base + train_height / 2),
        (length * TRAIN_LENGTH_RATIO, width * TRAIN_WIDTH_RATIO, train_height),
    )
    parts = [
        Part("Base frame", "support", [base_frame], PACKAGE_PATHS),
        Part("Machine train", "machine", [train], PACKAGE_PATHS, ["envelope of the machines"]),
    ]
    connections = [n for n in eq.nozzles if n.state.value != "deleted"]
    top = base + train_height
    for i, nozzle in enumerate(connections, start=1):
        x = length * (1 - TRAIN_LENGTH_RATIO) / 2 + length * TRAIN_LENGTH_RATIO * i / (
            len(connections) + 1
        )
        parts.append(_connection(nozzle, (x, 0.0, top)))
    return parts
