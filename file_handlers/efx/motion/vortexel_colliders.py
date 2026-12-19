"""Wilds dynamic primitives for the Vortexel physics and snap compute passes."""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct

lazy import numpy as np
lazy from file_handlers.engine_math import make_trs_matrix, matrix_rotation

from ..playback.lightning import owner

EMITTER = "VortexelCollider"
SHAPES = ("box", "sphere", "capsule")
ZERO = (0., 0., 0.)
IDENTITY = (0., 0., 0., 1.)
LIMIT = 128


@dataclass(frozen=True, slots=True)
class Body:
    source: str
    top_index: int
    slot: int
    group: int
    shape: int
    center: tuple
    rotation: tuple
    extent: tuple
    axis: tuple
    velocity: tuple = ZERO
    angular: tuple = ZERO
    missing_joints: tuple = ()
    collapsed_axis: str | None = None

    def primitive(self):
        # UpdateVortexelPhysicsSimple: bits 0..2 select the shape, 3..7
        # select a bit of the receiver mask. Type 1 is a world-aligned box.
        flag = self.group << 3
        if self.shape == 0:
            # The shader rotates world offsets into the local box.
            x, y, z, w = self.rotation
            return struct.pack("<I3f7e2x", flag | 2, *self.center, -x, -y, -z, w, *self.extent)
        if self.shape == 1:
            return struct.pack("<I4f12x", flag | 3, *self.center, self.extent[0])
        start = tuple(c - a * self.extent[1] for c, a in zip(self.center, self.axis))
        end = tuple(c + a * self.extent[1] for c, a in zip(self.center, self.axis))
        return struct.pack("<I7f", flag | 4, *start, *end, self.extent[0])

    def parameters(self):
        return struct.pack("<6e", *(min(65504., max(-65504., v)) for v in (*self.velocity, *self.angular)))

    def summary(self):
        row = dict(source=self.source, index=self.top_index, slot=self.slot, group=self.group,
                   shape=SHAPES[self.shape], center=self.center, rotation=self.rotation,
                   velocity=self.velocity, angular_velocity=self.angular)
        if self.shape == 0:
            row["size"] = tuple(2 * x for x in self.extent)
        else:
            row["radius"] = self.extent[0]
            if self.shape == 2:
                row["length"] = 2 * self.extent[1]
                row["axis"] = self.axis
        if self.missing_joints:
            row["missing_joints"] = self.missing_joints
        if self.collapsed_axis:
            row["collapsed_axis"] = self.collapsed_axis
        return row

    def config(self):
        return {k: v for k, v in self.summary().items()
                if k in ("shape", "group", "center", "rotation", "size", "radius", "length")}


def static_bodies(rows):
    if not isinstance(rows, list) or len(rows) > LIMIT:
        raise ValueError(f"colliders needs an array of at most {LIMIT} shapes")

    def vector(value, count, positive=False):
        if not isinstance(value, (list, tuple)) or len(value) != count or any(
                type(x) not in (float, int) or not -65504 <= x <= 65504 or positive and x <= 0 for x in value):
            raise ValueError("colliders needs finite coordinates and positive dimensions up to 65504")
        return tuple(map(float, value))

    out = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or row.get("shape") not in SHAPES:
            raise ValueError("colliders needs box, sphere or capsule shapes")
        shape = SHAPES.index(row["shape"])
        group = row.get("group", 0)
        keys = ({"size"}, {"radius"}, {"radius", "length"})[shape]
        if row.keys() - (keys | {"shape", "center", "group", "rotation"}) or not keys <= row.keys():
            raise ValueError("colliders expects shape, center, group, rotation and " + ", ".join(sorted(keys)))
        if type(group) is not int or group not in range(4):
            raise ValueError("colliders group must be 0..3")
        center = vector(row.get("center", ZERO), 3)
        q = vector(row.get("rotation", IDENTITY), 4)
        if (length := math.hypot(*q)) < 1.e-8:
            raise ValueError("colliders rotation needs a nonzero xyzw quaternion")
        rotation = tuple(x / length for x in q)
        axis = tuple(make_trs_matrix(ZERO, rotation, (1.,) * 3)[1, :3].tolist())
        if not shape:
            extent = tuple(.5 * x for x in vector(row["size"], 3, True))
            if min(extent) < 1.e-6:
                raise ValueError("colliders box is too small for half precision")
        else:
            radius, height = vector((row["radius"], row.get("length", 1.)), 2, True)
            extent = (radius, .5 * height if shape == 2 else 0., radius)
        out.append(Body("scene", i, 0, group, shape, center, rotation, extent, axis))
    return tuple(out)


def _pose(fields, matrix, size):
    shape, group, bias = fields["shape"], fields["collisionGroup"], fields["velocityBias"]
    if shape not in range(3) or group not in range(4) or not all(map(math.isfinite, (*matrix, *size, bias))):
        return None
    rows = np.asarray(matrix, dtype=float).reshape(4, 4)
    center, basis = rows[3, :3], rows[:3, :3]
    lengths = np.linalg.norm(basis, axis=1)
    scale = lengths * np.abs(size)
    collapsed = np.flatnonzero(lengths < 1.e-8)
    if len(collapsed) > 1:
        return None
    if len(collapsed):
        # Fourteen Wilds leg volumes have localScale.z = 0. Restore only
        # the orientation. Keep a flat box flat and take the larger radial
        # scale for capsules, as with an ordinary nonuniform transform.
        i = collapsed[0]
        basis = basis.copy()
        basis[i] = np.cross(basis[(i + 1) % 3], basis[(i + 2) % 3])
        lengths[i] = np.linalg.norm(basis[i])
        if lengths[i] < 1.e-8:
            return None
    turn = basis / lengths[:, None]
    if not np.allclose(turn @ turn.T, np.eye(3), atol=1.e-5):
        u, _, v = np.linalg.svd(turn)
        turn = u @ v
    if np.linalg.det(turn) < 0:
        turn[0] *= -1
    if shape == 0:
        extent = tuple(float(.5 * s * fields["size." + k]) for s, k in zip(scale, "xyz"))
    else:
        radius = float(fields["radius"] * (max(scale) if shape == 1 else max(scale[0], scale[2])))
        half = float(fields["length"] * .5 * scale[1]) if shape == 2 else radius
        extent = (radius, half, radius)
        if shape == 2 and 0 <= half < 1.e-6:
            shape, extent = 1, (radius,) * 3
    flat_axes = sum(x < 1.e-6 for x in extent)
    if not all(0. <= x <= 65504. for x in extent) or flat_axes > (1 if shape == 0 else 0):
        return None
    return center, turn, shape, extent, ("xyz"[collapsed[0]] if len(collapsed) else None)


def speeds(previous, center, turn, bias):
    if previous is None or not bias:
        return ZERO, ZERO
    # World-space velocity per second from successive 60 Hz samples.
    origin, prior = previous
    delta = matrix_rotation(prior.T @ turn)
    axis, w = delta[:3], delta[3]
    length = math.hypot(*axis)
    factor = (2 * math.atan2(length, abs(w)) / length if length > 1.e-8 else 0.) * (-1 if w < 0 else 1)
    return tuple(((center - origin) * (60. * bias)).tolist()), tuple(a * factor * (60. * bias) for a in axis)


def sources(run, previous, current):
    emitter = run.emitter
    if not emitter.drawn or emitter.collider_source is None:
        return
    engine, fields = emitter.motion.engine, emitter.collider_source
    for slot, particle in enumerate(emitter.particles):
        if not particle.alive:
            continue
        record = engine.record(slot)
        point = tuple(np.frombuffer(engine.world([slot]), np.float32).tolist())
        scale = tuple(s * record["sizeScalar"] * m for s, m in zip(record["size"], record["sizeMultiplier"]))
        pose = _pose(fields, owner(record, point, False), scale)
        if pose is None:
            continue
        key = id(emitter), slot, particle.serial
        center, turn, shape, extent, collapsed = pose
        velocity, angular = speeds(previous.get(key), center, turn, fields["velocityBias"])
        current[key] = (center, turn)
        yield Body("$root", run.track.top_index, slot, fields["collisionGroup"], shape, tuple(center.tolist()),
                   matrix_rotation(turn), extent, tuple(turn[1].tolist()), velocity, angular,
                   tuple(sorted(emitter.motion.missing_joints)), collapsed)


@dataclass(frozen=True, slots=True)
class Packet:
    count: int
    span: float
    bodies: bytes
    params: bytes

    def views(self, scene, spent):
        # A single cell lists all preview bodies once. The original shaders
        # still perform group filtering, narrow phase and contact resolution.
        r, n = self.span, self.count
        constants = struct.pack("<4f3fI4I", -r, -r, -r, 2 * r, r, r, r, n, 1, 1, 1, 1)
        views = {"cbVortexelItemTree": scene.buffer(constants, 0, 1),
                 "gItemTreeCounter": scene.buffer(struct.pack("<I", n), 0, 0),
                 "gItemTreeIndex": scene.buffer(bytes(4), 0, 0),
                 "gItemTreeNode": scene.buffer(struct.pack(f"<{n}I", *range(n)), 0, 0),
                 "gDynamicPrimitives": scene.buffer(self.bodies, 0, 0),
                 "gDynamicPrimitiveParams": scene.buffer(self.params, 0, 0)}
        spent.extend(views.values())
        return views


def packet(rows):
    if not rows:
        return None
    maximum = max(max(map(abs, body.center)) + sum(body.extent) for body in rows)
    span = float(2 ** math.ceil(math.log2(max(32., maximum + 1.))))
    return Packet(len(rows), span, b"".join(body.primitive() for body in rows),
                  b"".join(body.parameters() for body in rows))


class Field:
    def __init__(self, fixed):
        self.fixed, self.producing = fixed, False
        self.pending = self.active = self.local = ()
        self.packet = None
        self.dropped = self.max_dropped = 0
        self.history = {}

    def reset(self):
        self.pending = ()
        self.history.clear()

    def begin(self, extra=()):
        self.local = self.pending
        bodies = self.fixed + self.local + tuple(extra)
        self.dropped = max(0, len(bodies) - LIMIT)
        self.max_dropped = max(self.max_dropped, self.dropped)
        active = bodies[:LIMIT]
        if active != self.active:
            self.active = active
            self.packet = packet(active)

    def collect(self, runs):
        current = {}
        self.pending = tuple(body for run in runs for body in sources(run, self.history, current))
        self.history = current
