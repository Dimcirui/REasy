"""Absolute local motion channels on a Wilds script mesh's own joints."""
from __future__ import annotations

from dataclasses import dataclass
import math

lazy import numpy as np

lazy from file_handlers.engine_math import transform_product
lazy from file_handlers.mmtr.mesh_render import object_box
lazy from file_handlers.motion.pose import MotionSampler, Rig
lazy from file_handlers.rsz.scn_scene_graph import mesh_joints

from ..playback.generator import Generator, Seeds, UNIT


@dataclass(frozen=True, slots=True, eq=False)
class Pose:
    path: str
    frame: float
    start: float
    speed: float
    loop: bool
    end: float
    matched: int
    channels: int
    bones: np.ndarray
    bounds: np.ndarray | None
    root_offset: tuple[float, float, float] | None

    def summary(self):
        return dict(path=self.path, frame=self.frame, start=self.start, speed=self.speed, loop=self.loop, end=self.end,
                    matched=self.matched, channels=self.channels, bones=len(self.bones),
                    first_skin_matrix=self.bones[0].ravel().tolist(),
                    bounds=None if self.bounds is None else self.bounds.tolist(),
                    **({"root_offset": self.root_offset} if self.root_offset is not None else {}))


class Clip:
    """The same mesh/motion pair can be used by multiple emitters, parts and live slots."""
    def __init__(self, model, motion, relative=False):
        joints = mesh_joints(model)
        if joints is None or joints.inverse_binds is None or not joints.remap:
            raise ValueError("missing mesh skin or inverse binds")
        self.sampler, self.rig = MotionSampler(motion), Rig.of_joints(joints)
        self.rows, self.slots = self.rig.bind(self.sampler.hashes)
        if not len(self.rows):
            raise ValueError("no matching motion channels")
        self.remap = np.asarray(joints.remap, np.int64)
        if self.remap.min() < 0 or self.remap.max() >= len(joints.names):
            raise ValueError("invalid mesh bone remap")
        self.inverse = np.asarray(joints.inverse_binds, np.float32)[self.remap].transpose(0, 2, 1)
        box = object_box(model)
        self.boxes = None if box is None else box.bones
        self.root_offset = self._origin() if relative else None
        self.cache = {}

    def _origin(self):
        # Only the named skeleton root. A first animated joint may instead be
        # a hip, a floating fragment or one of several independent pieces.
        root = self.rig.root
        if root < 0 or self.rig.parents[root] >= 0:
            return None
        slots = self.slots[self.rows == root]
        if len(slots) != 1:
            return None
        values, keyed = self.sampler.sample(0.)
        if not keyed[0][slots[0]]:
            return None
        return tuple((values[0][slots[0]] - self.rig.base[0][root]).tolist())

    def skin(self, frame):
        if frame in self.cache:
            return self.cache[frame]
        rig, slots = self.rig, self.slots
        values, keyed = self.sampler.sample(frame)
        pose = tuple(base.copy() for base in rig.base)
        for dst, source, active in zip(pose, values, keyed):
            mapped = active[slots]
            dst[self.rows[mapped]] = source[slots[mapped]]
        if self.root_offset is not None:
            pose[0][rig.root] -= self.root_offset
        models = rig.models(rig.locals(pose, self.rows))
        bones = np.ascontiguousarray(transform_product(models[self.remap], self.inverse)[:, :3])
        if not np.isfinite(bones).all():
            raise ValueError("nonfinite skinning matrix")
        bones.flags.writeable = False
        bounds = None
        if self.boxes is not None:
            # Bone boxes are in the bind pose. Root motion may put the whole
            # model hundreds of metres from its emitter in a cutscene.
            rows = bones[:len(self.boxes)]
            points = np.einsum("rij,rkj->rki", rows[:, :, :3], self.boxes) + rows[:, None, :, 3]
            bounds = np.array([points.min(axis=(0, 1)), points.max(axis=(0, 1))], np.float32)
            bounds.flags.writeable = False
        if len(self.cache) >= 64:
            self.cache.clear()
        self.cache[frame] = bones, bounds
        return bones, bounds


def _pair(value):
    if (not isinstance(value, tuple) or len(value) != 2 or
            not all(isinstance(x, (int, float)) and math.isfinite(x) for x in value)):
        raise ValueError("invalid motion start or speed range")
    return value


class Motion:
    def __init__(self, clip, p):
        self.path, self.clip = p["Motion"], clip
        self.start = _pair(p.get("StartFrame", (0., 0.)))
        self.speed = _pair(p.get("PlaySpeed", (1., 0.)))
        self.end = float(clip.sampler.motion.end_frame)
        self.loop = bool(p.get("Loop", clip.sampler.motion.loop_frame >= 0))
        if not math.isfinite(self.end) or self.end < 0:
            raise ValueError("invalid motion end frame")

    def at(self, age, seed, serial):
        clip = self.clip
        # The script RNG is unknown. Keep birth samples stable as the emitter
        # advances and across changes to the other range.
        rnd = Generator.salted(149, Seeds(seed), serial)
        start = self.start[0] + self.start[1] * (rnd.next() * UNIT)
        speed = self.speed[0] + self.speed[1] * (rnd.next() * UNIT)
        frame = start + age * speed * clip.sampler.motion.fps / 60.
        if not math.isfinite(frame):
            raise ValueError("nonfinite motion time")
        if self.loop:
            frame %= self.end + 1.
        frame = min(self.end, max(0., frame))
        return Pose(self.path, frame, start, speed, self.loop, self.end, len(clip.rows), len(clip.sampler.hashes),
                    *clip.skin(frame), clip.root_offset)
