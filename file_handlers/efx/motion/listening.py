"""Wilds item 35. Feed a listener from its source's particle structures, even across deferred GPU batches."""
from __future__ import annotations

lazy import fastparticles
lazy import numpy as np

from file_handlers.mmtr.resident import UNORDERED_ACCESS

lazy from ..playback.gpu import wang
lazy from ..playback.lightning import owner

_COUNTERS = "gSpawnNumCountersUAV"
_PARTICLES = "gSpawnPerParticleBufferUAV"
_SOURCE = "ListenToParticleStructureResults"


class CpuSource:
    """Adapt the current CPU slot records to the fields read by Wilds SpawnListener.

    CPU records have no GPU bit 17. For the two rain effects estimate this event from a
    swept point against the preview geometry. Never change the sender's trajectory.
    """

    scene = None

    def __init__(self, emitter, device, world, solid, collision):
        self.emitter, self.world, self.solid = emitter, world, solid
        self.collision, self.contacts = collision, {}
        self.capacity = n = len(emitter.particles)
        self.alive, self.born, self.hit = (np.zeros(n, bool) for _ in range(3))
        self.serial = [None] * n
        self.previous = np.zeros((n, 3), np.float32)
        # GPU rows are structure-of-arrays with 64-slot alignment, even for
        # the 30-slot CPU layout in 11_evc0014_50_001.
        stride = -(-n // device["group"]) * device["group"]
        self.data = bytearray(stride * device["structures"])

        def row(offset, width=1, dtype=np.uint32):
            array = np.frombuffer(self.data, dtype, width * n, offset * stride)
            return array if width == 1 else array.reshape(n, width)

        self.position = row(0, 3, np.float32)
        self.state = row(28)
        self.normal = row(108)
        self.h, self.c = row(208, 2).T
        # The position includes offsets. The particle rotation is already in
        # the three basis vectors, so leave +224 zero and +352 identity.
        self.axes = [row(at, 4, np.float32) for at in (240, 256, 272)]
        row(352, 4, np.float32)[:, 3] = 1.

    def update(self, first):
        engine = self.emitter.motion.engine
        self.contacts.clear()
        self.state.fill(0)
        self.hit.fill(False)
        self.born.fill(False)
        ids = [i for i, p in enumerate(self.emitter.particles) if p.alive]
        points = np.frombuffer(engine.world(ids), np.float32).reshape(-1, 3)
        for i, point in zip(ids, points):
            particle = self.emitter.particles[i]
            born = first or not self.alive[i] or self.serial[i] != particle.serial
            self.state[i], self.born[i] = 5 if born else 1, born
            self.normal[i] = 0
            self.position[i] = point
            if born:
                self.serial[i] = particle.serial
                # Deterministic listener-only draws, without consuming the CPU emitter's stream.
                self.h[i], self.c[i] = wang(self.emitter.seeds.seed ^ i), particle.serial & 0xffffffff
            elif self.collision and (hit := fastparticles.cast(
                    self.world, self.previous[i], point, 0., self.solid)) is not None:
                pos, normal = hit
                self.contacts[i] = hit
                self.position[i] = pos
                self.state[i] |= 1 << 17
                self.hit[i] = True
                self.normal[i] = sum(min(255, max(0, round((1 + x) * 127.5))) << shift
                                     for x, shift in zip(normal, (24, 16, 8)))
            matrix = np.asarray(owner(engine.record(i), point, False), np.float32).reshape(4, 4)
            for axis, direction in zip(self.axes, matrix.T[:3]):
                axis[i, :3] = direction[:3]
            self.previous[i] = point
        self.alive[:] = self.state & 1


class Listening:
    """The per-source spawn counters and transforms are the complete input to the two consumer programs."""

    def __init__(self, run, count: int, source=None, history=None):
        self.count, self.source = count, source
        self.history = [] if history is None else history
        self.pending, self.at = [], 0
        self.pack = run.rules["listener"]["pack"]
        # SpawnListener writes eight arrays at +0,16,28,44,60,76,92,108 * count.
        self.sizes = {_COUNTERS: 4 * count, _PARTICLES: 124 * count}
        for name, size in self.sizes.items():
            run.buffers[name] = run.scene.buffer(bytes(size), UNORDERED_ACCESS, 0)
        run.buffers["gSpawnPerParticleBuffer"] = run.buffers[_PARTICLES]
        run.sizes.update(self.sizes)

    def prepare(self, run, bound):
        scene = run.scene
        if not run.taking:
            # Replaying in isolation or after a seek must not sample an unrelated
            # frame or require a second, potentially different run of the parent.
            snapshot = scene.buffer(self.history[self.at], 0, 0)
            run.spent.append(snapshot)
            self.at += 1
            self.copy(run, snapshot, restore=True)
            return
        parent = self.source
        if isinstance(parent, CpuSource):
            held = scene.buffer(bytes(parent.data), 0, 0)
        else:
            held = self.gpu_snapshot(run, parent)
        run.spent.append(held)
        group = run.rules["group"]
        run.dispatch("SpawnListener", bound | {_SOURCE: held}, (-(-self.count // group), 1, 1), self.pack)
        snapshot = scene.buffer(bytes(sum(self.sizes.values())), 0, 0)
        run.spent.append(snapshot)
        self.pending.append(snapshot)
        self.copy(run, snapshot, restore=False)

    @staticmethod
    def gpu_snapshot(run, parent):
        scene = run.scene
        length = parent.sizes["ParticleStructures"]
        held = scene.buffer(bytes(length), 0, 0)
        if parent.shown is not None or parent.inputs:
            # Put the snapshot on the producer queue immediately after its current
            # update. The consumer owns its lifetime and flushes the producer first.
            parent.steps.append(scene.copy_bytes(held, 0, parent.buffers["ParticleStructures"], 0, length))
            if parent.shown is None:
                # An emitter can end immediately after the last live shot.
                # Preserve the death position and transform. An all-zero
                # transform would generate NaNs when EmitListener normalizes it.
                offset, size = parent.rules["rows"]["state"]
                zero = scene.buffer(bytes(parent.aligned * size), 0, 0)
                run.spent.append(zero)
                parent.steps.append(scene.copy_bytes(held, offset * parent.aligned, zero, 0, parent.aligned * size))
        return held

    def copy(self, run, snapshot, restore):
        at = 0
        for name, size in self.sizes.items():
            buffer = run.buffers[name]
            args = (buffer, 0, snapshot, at) if restore else (snapshot, at, buffer, 0)
            run.steps.append(run.scene.copy_bytes(*args, size))
            at += size

    def ready(self):
        if self.source is not None and self.source.scene is not None and self.source.steps:
            self.source.flush()
        pending, self.pending = self.pending, []
        return pending
