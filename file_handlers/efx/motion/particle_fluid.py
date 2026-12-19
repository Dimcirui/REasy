"""Wilds GPU particles writing into a FluidParticle2DSimulator.

A timeline keeps plane samples and cursors into each producer's ordinary
GPU replay. The Stage and a trace can therefore replay an isolated receiver
without making the producer visible, or reading its full buffers back to CPU.
"""

from __future__ import annotations

import math
import struct
from typing import NamedTuple

lazy import numpy as np

lazy from file_handlers.mmtr.engine_buffers import scene_values
lazy from file_handlers.mmtr.resident import UNORDERED_ACCESS
from ..errors import EfxFormatError
lazy from .device import bound_tables
from .fluid import FluidParticles, FluidRun

SOURCE = "FluidParticleEmitter"
TARGET = "FluidParticleEmitterTarget"
SIMULATOR = "FluidParticle2DSimulator"
# DXGI format and bytes per texel for the particle-to-grid intermediate.
SURFACES = {"Density": (41, 4), "Velocity": (16, 8), "WposBuffer": (2, 16), "Pressure": (41, 4)}


def size(fields, name):
    return fields[name + ".x"], fields[name + ".y"]


def grid_problem(target: dict, fields: dict) -> str | None:
    # The shaders use 8x8 tiles, and SourceId has 21 bits of linear address.
    grid, scale = size(fields, "gridResolution"), fields["visualResolutionScale"]
    for pair in (grid, size(target, "resolution"), size(target, "densityResolution")):
        if any(not 0 < v <= 16384 or v % 8 for v in pair) or math.prod(pair) > 2**21:
            return "invalid or oversized 8x8 grid"
    if scale <= 0 or max(grid) * scale > 16384 or math.prod(grid) * scale**2 > 2048**2:
        return "invalid or oversized visual grid"
    if not 0 <= fields["jacobiIterationCount"] <= 256:
        return "invalid Jacobi iteration count"
    if not all(1 <= fields[key] <= 64 for key in ("traceSplitNumDensity", "traceSplitNumVel")):
        return "invalid advection trace count"
    return None


def arguments(rules, f):
    width, height = size(f, "gridResolution")
    return rules["simulator"]["values"] | dict(
        width=width, height=height, scale=f["visualResolutionScale"], jacobi=f["jacobiIterationCount"],
        swirl=f["swirlCoefficient"], boundary=f["edgeDropoff"], dissipation=f["dissipation"],
        turbulence_scale=0., source_scale=f["sourceDensityScale"], restore=1., mask_scale=1.,
        velocity=f["useMacCormackAdvectionToVelocity"], element=f["useMacCormackAdvectionToElement"],
        obstacle=f["useObstacleVelocity"], continuous=0, alpha=0,
        trace=(f["traceSplitNumVel"], f["traceSplitNumDensity"]),
        limited=int(f["velocityLimit"] >= 0), limit=f["velocityLimit"],
        source_velocity_scale=f["sourceVelocityScale"], field_scale=f["sourcePressureScale"],
        temperature=f["buoyancy"], wsv=1, wsd=f["worldSpaceDensity"])


class Source(NamedTuple):
    index: int | str
    run: object
    packed: object
    items: dict
    count: int


class SourceEffect(NamedTuple):
    label: str
    effect: object


def shared_target(effect):
    if effect.version != 5571972:
        return ""
    return next((item.extras.get("userDataPath", "").replace("\\", "/").casefold()
                 for row in effect.emitters if row.header.get("root") for item in row.items
                 if item.type == TARGET and item.fields["valid"] and item.fields["globalTarget"]), "")


def source_effects(effect, paths, load):
    """A reference names a separate effect. Match the global target, never just the grid size."""
    target = shared_target(effect)
    if not target or not any(it.type == SIMULATOR for row in effect.emitters for it in row.items):
        raise EfxFormatError("fluid_sources needs a Wilds simulator with a global FluidParticleEmitterTarget")
    for path in paths:
        label, source = path if isinstance(path, SourceEffect) else (path, load(path))
        if source is None:
            raise EfxFormatError(f"cannot load fluid source {label}")
        if target != shared_target(source):
            raise EfxFormatError(f"fluid source {label} must share userDataPath {target}")
        if not any(it.type == SOURCE for row in source.emitters for it in row.items):
            raise EfxFormatError(f"no {SOURCE} in {label}")
        yield SourceEffect(label, source)


def producers(runs, label=None):
    for run in runs:
        origin = run.emitter
        if origin.device is None or origin.motion is None:
            continue
        items = origin.motion.constant.items
        if SOURCE in items:
            index = run.track.index if label is None else f"{label}#{run.track.index}"
            yield Source(index, origin.device, origin.item_buffer, items, len(origin.device.inputs))


class Sample(NamedTuple):
    reset: bool
    dt: float
    plane: tuple
    sources: tuple[Source, ...]


class ParticleGrid(FluidParticles):
    def __init__(self, staged, fields: dict, index: int, target: dict):
        super().__init__(staged.gpu["fluid"], fields)
        self.fields, self.index, self.target = fields, index, target
        self.view, self.camera, self.ground = staged.view, staged.camera, staged.world
        self.args, self.inputs, self.ticks = arguments(self.rules, fields), [], []
        self.sources = {}

    def describe(self, emitter, runs, external):
        f = self.fields
        note = emitter.approximations.append
        if self.camera is None:
            emitter.motion.scene.append("FluidParticle2DSimulator: needs camera")
        if not external and not any(producers(runs)):
            emitter.motion.scene.append("FluidParticle2DSimulator: no GPU producer")
        note("FluidParticle2DSimulator: estimated projection, per-tick source decay and planar grid motion")
        if self.target["globalTarget"]:
            note("FluidParticle2DSimulator: private preview of shared target")
        for path in external:
            note(f"FluidParticle2DSimulator: synchronised external source {path}")
        if f["motionBlurThresholdUVSpeed"] or f["motionBlurIteration"] > 1:
            note("FluidParticle2DSimulator: velocity supplied without motion blur threshold scaling")
        if f["useExternWaterHeightMap"] or f["waterVelocityScale"]:
            note("FluidParticle2DSimulator: no external water field")
        if f["vortexelWindTransitionRate"]:
            note("FluidParticle2DSimulator: no grid wind injection")

    def bound(self, words, textures):
        files, made = super().bound(words, textures)
        if not self.inputs:
            return files, made
        names = self.rules["draw"]["names"]
        made = dict(made) | {names["density"]: "density", names["velocity"]: "velocity"}
        return tuple(pair for pair in files if pair[0] not in made), tuple(made.items())

    def record(self, emitter, runs, extra):
        if not emitter.stepped or not emitter.particles or not emitter.particles[0].alive:
            return
        held = emitter.motion.engine.held(0, self.index)
        if not held:
            return
        plane = struct.unpack("<14f", struct.pack("<14I", *held[1:]))
        if min(plane[3:5]) <= 1.e-7 or not all(map(math.isfinite, plane)):
            return
        sources = []
        for source in (*producers(runs), *extra):
            if source.count > self.sources.get(source.run, 0):
                sources.append(source)
                self.sources[source.run] = source.count
        dt = min(1., max(0., float(emitter.readings.delta) / self.rules["frame"]))
        self.inputs.append(Sample(not self.inputs or bool(held[0]), dt, plane, tuple(sources)))


def groups(size):
    return tuple(-(-side // 8) for side in size) + (1,)


def projection(camera, view):
    eye = camera[0][12:15]
    if view is None:
        return eye, (0., 0., 1.), camera[1]
    values = scene_values(view)
    return eye, values["ZToLinear"][:3], np.asarray(values["viewProjMat"]).ravel()


def producer_constants(items, projection):
    f, fade = items[SOURCE], items.get("FadeByDepth")
    eye, z, vp = projection
    block = bytearray(176)
    flags = (int(bool(f["depthOcclusion"])) << 2) | (int(bool(fade)) << 1)
    struct.pack_into("<I7f", block, 0, 0, f["densityScale"], f["velocityScale"], f["sizeScale"], *eye,
                     f["pressureScale"])
    if fade:
        struct.pack_into("<4f", block, 48, *(fade[k] for k in ("nearStart", "nearEnd", "farStart", "farEnd")))
    struct.pack_into("<3fI16f", block, 64, *z, flags, *vp)
    return bytes(block)


def receiver_constants(f, resolution, plane, projection, reset):
    eye, z, vp = projection
    p, (w, h), axes = plane[:3], plane[3:5], plane[5:]
    projected = not f["ignoreCameraProjection"]
    flags = 32 | 128 | (int(projected) << 4) | (f["useDepthCollision"] << 2) | (f["useVortexelCollision"] << 3)
    block = bytearray(224)
    struct.pack_into("<2I8x4f3fI", block, 0, *resolution, w, h, 0. if reset else f["sourceDensityDecayCoef"],
                     0. if reset else f["sourceVelocityDecayCoef"], *p, flags)
    for i, key in enumerate(("depthCollisionZWidth", "vortexelCollisionZWidth", "vortexelCollisionZOffset")):
        struct.pack_into("<4f", block, 48 + 16 * i, *axes[3 * i:3 * i + 3], f[key])
    struct.pack_into("<3f4x19f", block, 112, *eye, *vp, *z)
    # This is the target record read at cByteOffset from UnifiedResourceBuffer.
    mode = 3 | 8 | (f["useParticleRange"] << 4) | (int(projected) << 5)
    half = 0.5 * f["particleRangeScale"]
    target = struct.pack("<I17f", mode, *plane, half * w, half * h, half * max(w, h))
    return bytes(block), target


def planar_obstacles(resident, ground):
    # CalcObstacle reads occupancy bits, not the distance bytes used by
    # UpdateVortexelPhysics. It also takes absolute integer voxel bounds.
    # Three 7-cell bricks, shared by all columns, with 2x2x2 bits per voxel.
    width, voxel = 64, 1.
    row = math.floor((ground or 0.) / voxel) - 3
    low = -7 * width // 2
    constants = struct.pack("<4f16x4I8i", 0., 0., 0., voxel, width if ground is not None else 0, 3, width, 0,
                            low, row - 7, low, 0, -low, row + 14, -low, 0)
    tree = b"".join(struct.pack("<I", i) * width for i in range(3)) * width
    column = bytes(sum(1 << bit for bit in range(8)
                       if row + i + (0.75 if bit & 2 else 0.25) < (ground or 0.)) for i in range(8))
    centre = b"".join(bytes([bits]) * 8 for bits in column) * 8
    return {"cbVortexel": resident.buffer(constants, 1), "gBrickTree": resident.buffer(tree),
            "gHighResOcclusions": resident.buffer(b"\xff" * 512 + centre + bytes(512)),
            "VelHeightLevelSRV": (2, resident.zeros(2, (1, 1), 0, 16))}


def pose(plane, previous, args, fields):
    origin, axes = np.array(plane[:3]), np.array(plane[5:]).reshape(3, 3)
    matrix = np.eye(4)
    matrix[:3, :3], matrix[3, :3] = axes, origin
    inverse = matrix.copy()
    inverse[:3, :3], inverse[3, :3] = axes.T, -axes @ origin
    delta = axes[:2] @ (origin - previous[:3]) if previous else np.zeros(2)
    cell = plane[3] / args["width"]
    motion = (*(-fields["internalInherit"] * delta),
              *(-delta if fields["movingVelocityToBoundary"] else (0., 0.)))
    # WSD stores into the prior field shifted by visual texels. WSV rescales
    # the very same offset to the lower-resolution velocity grid.
    offset = tuple(round(-d / cell) * args["scale"] for d in delta)
    return cell, (*matrix.ravel(), *inverse.ravel()), motion, offset


class ParticleGridRun(FluidRun):
    """Device-local state. Only the small emitter input history crosses scenes."""

    def __init__(self, record, device, engine):
        self.record, self.device = record, device
        self.resident, programs, _ = device.made
        self.replays, self.sources, self.active = {}, {}, {}
        self.readonly = None
        self.projection = projection(record.camera, record.view)
        self.resolution = size(record.target, "resolution")
        self.upres = size(record.target, "densityResolution")
        self.strides = {"SourceIdUAV": 4, "SourceIdSRV": 4, "EmitterInstances": 44}
        super().__init__(self.resident.scene, programs, record.rules, record.args,
                         self.sources.get, engine)
        f = record.fields
        self.zero, self.targets = {}, []
        for name, (form, texel) in SURFACES.items():
            self.zero[name] = (form, self.resident.zeros(form, self.resolution, 0, math.prod(self.resolution) * texel))
        for _ in range(2):
            self.targets.append({name: self.surface(form, self.resolution) for name, (form, _) in SURFACES.items()})
        self.ids = None
        self.expanded = None if self.resolution == self.upres else self.surface(41, self.upres)
        self.obstacle = None
        if not f["ignoreObstacles"] and (f["useDepthCollision"] or f["useVortexelCollision"]):
            self.obstacle = self.surface(41, self.sizes["grid"])
            self.environment = planar_obstacles(self.resident, record.ground) if f["useVortexelCollision"] else {}
            self.sources["obstacle"] = *self.obstacle, self.sizes["grid"]

    def surface(self, form, size):
        return form, self.resident.texture(form, size, UNORDERED_ACCESS)

    def restart(self):
        super().restart()
        for replay in self.replays.values():
            replay.reset()
        self.last, self.cursors, self.active = None, {}, {}

    def compute(self, suffix, bound, work):
        pack = self.rules["particle_pack" if suffix.startswith("Write") else "post_pack"]
        payload, contract = self.programs.get(self.rules["target"], pack, SOURCE + suffix)
        tables = bound_tables(self.programs, self.strides, contract, bound)
        self.steps.append(self.scene.dispatch({"compute_shader": payload, "groups": work, "tables": tables, "heap": []}))

    def decay(self, cb, reset, moved):
        old = self.zero if reset else self.active
        new = self.targets[1] if old is self.targets[0] else self.targets[0]
        inputs = {name + "SRV": view for name, view in old.items()}
        outputs = {name + "UAV": view for name, view in new.items()}
        tiles = groups(self.resolution)
        self.compute("PostProcess2CS", cb | inputs | outputs, tiles)
        if moved and not reset:
            count = math.prod(self.resolution) * 4
            if self.ids is None:
                self.ids = self.scene.buffer(bytes(count), UNORDERED_ACCESS, 0)
            self.steps.append(self.scene.copy_bytes(self.ids, 0, self.resident.buffer(bytes(count)), 0, count))
            inputs = {name + "SRV": view for name, view in new.items()}
            outputs = {name + "UAV": view for name, view in old.items()}
            self.compute("PostProcessCalcSourceIdCS", cb | inputs | {"SourceIdUAV": self.ids}, tiles)
            self.compute("PostProcessReprojectCS", cb | inputs | outputs | {"SourceIdSRV": self.ids}, tiles)
            old["Pressure"], new["Pressure"] = new["Pressure"], old["Pressure"]
            new = old
        self.active = new

    def depth(self, packed=None):
        if self.readonly is None and packed is not None and packed.view is not None:
            rule = packed.rules["device"]["depth"]
            self.readonly = self.device.seen(rule, rule["programs"][0], packed)["ReadonlyDepth"]
        return self.readonly or (41, self.resident.zeros(41, (1, 1), 0, 4))

    def write(self, source, target):
        key = source.run
        if key not in self.replays:
            self.replays[key] = key.replay(self.device, source.packed)
        replay, start = self.replays[key], self.cursors.get(key, 0)
        for inputs in key.inputs[start:source.count]:
            replay.update(*inputs)
            self.steps.extend(replay.steps)
            self.spent.extend(replay.spent)
            replay.steps, replay.spent = [], []
        self.cursors[key] = source.count
        if source.count == start:
            return
        bound = replay.bound | {SOURCE + name: view for name, view in self.active.items()}
        bound |= {"cbFluidPtEm": self.held(producer_constants(source.items, self.projection), 1),
                  "UnifiedResourceBuffer": target, "ReadonlyDepth": self.depth(source.packed)}
        slots = key.fluid_slots
        live = slots[source.count - 1] if slots is not None and len(slots) >= source.count else None
        if live == []:
            return
        self.compute("Write" if replay.wind is None else "WriteWithVortexel", bound, (replay.aligned // 64, 1, 1))
        if live and len(live) > 1:
            self.ordered(replay, live, self.steps.pop())

    def ordered(self, replay, live, write):
        # Overlap in the game's scatter shader is last-writer-wins, even
        # between waves in the same group. In stable mode expose one live
        # slot at a time. Reuse the dispatch and restore the state row before
        # replaying the next frame, without a GPU->CPU sync in the renderer.
        stride, word = replay.rules["rows"]["state"]
        start, count = stride * replay.aligned, word * replay.aligned
        state = replay.buffers["ParticleStructures"]
        zero = self.resident.buffer(bytes(count))
        saved = self.scene.buffer(bytes(count), UNORDERED_ACCESS, 0)
        self.spent.append(saved)
        copy = self.scene.copy_bytes
        self.steps.extend([copy(saved, 0, state, start, count), copy(state, start, zero, 0, count)])
        for slot in live:
            offset = slot * word
            self.steps.extend([copy(state, start + offset, saved, offset, word), write,
                               copy(state, start + offset, zero, 0, word)])
        self.steps.append(copy(state, start, saved, 0, count))

    def update(self, sample, clock):
        reset, dt, plane, sources = sample
        f = self.record.fields
        reset = reset or not self.last
        block, data = receiver_constants(f, self.resolution, plane, self.projection, reset)
        cb = {"FluidParticleEmitterCB": self.held(block, 1)}
        self.decay(cb, reset, self.last != plane)
        if sources:
            target = self.held(data, 0)
            for source in sources:
                self.write(source, target)
        density = self.active["Density"]
        if self.expanded:
            self.compute("UpresCS", {"DensitySRV": density, "DensityUAV": self.expanded}, groups(self.upres))
            density = self.expanded
        self.sources.update(source=(*density, self.upres), velocity_source=(*self.active["Velocity"], self.resolution),
                            field=(*self.active["Pressure"], self.resolution))
        # A zero-time spawn still updates the producer surfaces.
        for key in ("source", "velocity_source", "field"):
            self.textures[key] = self.sources[key][:2]
        if self.obstacle:
            self.compute("CalcObstacleWithVortexelCS" if self.environment else "CalcObstacleCS",
                         cb | self.environment | {"ReadonlyDepth": self.depth(), "ObstacleUAV": self.obstacle},
                         groups(self.sizes["grid"]))
        cell, matrix, motion, offset = pose(plane, None if reset else self.last, self.args, f)
        self.last = plane
        files = {name: (name, self.rules["rect"], 1.) for name in self.sources}
        super().update((reset, 1, dt, cell, matrix, motion, b"", files), clock, offset=offset)
        if len(self.steps) > 1024:
            self.flush()
