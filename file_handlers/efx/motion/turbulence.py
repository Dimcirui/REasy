"""Wilds procedural wind volumes as consumed by the WithVortexel particle shaders."""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct

lazy import numpy as np
lazy from file_handlers.engine_math import matrix_rotation

from ..playback.lightning import owner

EMITTER = "VortexelWindEmitter"
RECEIVER = "PtVortexelWind"
SLOTS = {"speed": "speed", "boxSizeX": "size.x", "boxSizeY": "size.y", "boxSizeZ": "size.z",
         "radius": "radius", "length": "length", "headRadius": "headRadius", "bottomRadius": "bottomRadius",
         "pressureMin": "pressure.x", "pressureMax": "pressure.y"}
MEMBERS = {key: key for key in SLOTS.values()}
INFO = struct.Struct("<H7e4f12f")
# The out-of-range Build kernel accepts up to sixteen records of each kind per cell.
LIMIT = 16
DOMAIN = 65536.


def _axis(fields):
    x, y, z = (fields["axis." + c] for c in "xyz")
    d = abs(x) + abs(y) + abs(z)
    if not d or not math.isfinite(d):
        return 0., 1.
    x, y = x / d, y / d
    if z < 0:
        x, y = (1 - abs(y)) * (1 if x >= 0 else -1), (1 - abs(x)) * (1 if y >= 0 else -1)
    return x, y


@dataclass(frozen=True, slots=True)
class Volume:
    top_index: int
    slot: int
    center: tuple[float, float, float]
    extent: tuple[float, float, float]
    acceleration: bool
    info: bytes
    source: str | None = None

    def summary(self):
        flags, speed, bottom, head, *rest = INFO.unpack(self.info)
        return dict(emitter=self.top_index, slot=self.slot, source=self.source, center=self.center, half_extents=self.extent,
                    emit_type=int(self.acceleration), shape=flags >> 4 & 7, direction=flags >> 7 & 7,
                    attenuation=flags >> 10 & 7, speed=speed, cone=(bottom, head),
                    axis_oct=tuple(rest[:2]), rotation=tuple(rest[4:8]))


def volume(fields, matrix, scale, life=1., top_index=0, slot=0):
    """Build one ProcedualVelocityInfo. Shape anchoring and particle scaling are estimated."""
    shape, direction, attenuation = (fields[k] for k in ("shape", "direction", "attenuation"))
    if shape not in range(4) or direction not in range(4) or attenuation not in range(5):
        return None
    bottom = head = 0.
    if shape == 0:
        size = [fields["size." + c] * .5 for c in "xyz"]
    elif shape == 1:
        size = [fields["radius"]] * 3
    else:
        radius = fields["radius"]
        if shape == 2:
            bottom, head = (max(0., fields[k]) for k in ("bottomRadius", "headRadius"))
            radius = max(bottom, head)
            if not radius:
                return None
            bottom, head = bottom / radius, head / radius
        size = [radius, fields["length"] * .5, radius]
    speed = fields["speed"] * (life if fields["useLife"] else 1.)
    if not speed or not math.isfinite(speed) or not all(map(math.isfinite, (*size, *scale, *matrix))):
        return None
    rows = np.asarray(matrix, dtype=float).reshape(4, 4)
    center, basis = rows[3, :3], rows[:3, :3]
    lengths = np.linalg.norm(basis, axis=1)
    extent = lengths * np.abs(scale) * size
    if np.any(extent < 1.e-6) or np.any(lengths < 1.e-8):
        return None
    rotation = basis / lengths[:, None]
    # Parent scaling can shear the axes. Use a proper rotation for the velocity.
    if not np.allclose(rotation @ rotation.T, np.eye(3), atol=1.e-5):
        u, _, v = np.linalg.svd(rotation)
        rotation = u @ v
    if np.linalg.det(rotation) < 0.:
        rotation[0] *= -1
    inverse = rotation.T / extent
    translation = -center @ inverse
    if not np.all(np.abs(translation) < 1.e35):
        return None
    flags = shape << 4 | direction << 7 | attenuation << 10
    pressure = [fields["pressure." + c] for c in "xy"]
    info = INFO.pack(flags, min(65504., max(-65504., speed)), bottom, head, *_axis(fields),
                     *(min(65504., max(-65504., f)) for f in pressure), *matrix_rotation(rotation),
                     *inverse.flat, *translation)
    return Volume(top_index, slot, tuple(center.tolist()), tuple(extent.tolist()), bool(fields["emitType"]), info)


def sources(run):
    emitter = run.emitter
    if not emitter.drawn or emitter.wind_source is None:
        return
    engine = emitter.motion.engine
    held = emitter.motion.instances[EMITTER].held
    fields = emitter.wind_source | {k: float(held[k][0]) for k in MEMBERS}
    for slot, particle in enumerate(emitter.particles):
        if not particle.alive:
            continue
        record = engine.record(slot)
        point = tuple(np.frombuffer(engine.world([slot]), np.float32).tolist())
        # Billboards store XY only. The unused zero Z would flatten all 15
        # wind boxes in 11_st101_wind_000, despite their authored depth.
        size = record["size"]
        if any(item.type == "TypeBillboard3D" for item in run.track.container.items):
            size = (*size[:2], 1.)
        scale = tuple(s * record["sizeScalar"] * m for s, m in zip(size, record["sizeMultiplier"]))
        row = volume(fields, owner(record, point, False), scale, particle.alpha / 255., run.track.top_index, slot)
        if row is not None:
            yield row


@dataclass(frozen=True, slots=True)
class Packet:
    accel: int
    overwrite: int
    records: bytes

    def constants(self, wind):
        # Keep the unused 2x2x2 simulation volume outside the procedural domain.
        # The shader then samples its analytic field with blend weight one.
        data = bytearray(176)
        struct.pack_into("<3I", data, 0, 2, 2, 2)
        struct.pack_into("<3f", data, 16, *([1.e6] * 3))
        struct.pack_into("<7f", data, 32, *([1.e6 + 2.] * 3), 1., *wind)
        struct.pack_into("<f2I7fI", data, 116, .25, self.accel, self.overwrite, *([-DOMAIN] * 3),
                         DOMAIN, *([DOMAIN] * 3), 2 | 2 << 10 | 2 << 20)
        return bytes(data)

    def grid(self):
        return struct.pack("<I", self.accel << 20 | self.overwrite << 26) * 8


class Field:
    """Every receiver sees the same last completed tick, independent of emitter order."""
    def __init__(self):
        self.producing = False
        self.pending = self.local = self.active = ()
        self.packet = None
        self.dropped = self.max_dropped = 0

    def begin(self, extra=()):
        self.local = self.pending
        groups = [[], []]
        for row in (*self.pending, *extra):
            groups[0 if row.acceleration else 1].append(row)
        a, b = groups
        self.dropped = max(0, len(a) - LIMIT) + max(0, len(b) - LIMIT)
        self.max_dropped = max(self.max_dropped, self.dropped)
        self.active = tuple(a[:LIMIT] + b[:LIMIT])
        self.packet = (Packet(min(len(a), LIMIT), min(len(b), LIMIT), b"".join(row.info for row in self.active))
                       if self.active else None)
