"""Wilds item 35. Feed a listener from its source's particle structures, even across deferred GPU batches."""
from __future__ import annotations

from file_handlers.mmtr.resident import UNORDERED_ACCESS

_COUNTERS = "gSpawnNumCountersUAV"
_PARTICLES = "gSpawnPerParticleBufferUAV"
_SOURCE = "ListenToParticleStructureResults"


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
        length = parent.sizes["ParticleStructures"]
        held = scene.buffer(bytes(length), 0, 0)
        run.spent.append(held)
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
        group = run.rules["group"]
        run.dispatch("SpawnListener", bound | {_SOURCE: held}, (-(-self.count // group), 1, 1), self.pack)
        snapshot = scene.buffer(bytes(sum(self.sizes.values())), 0, 0)
        run.spent.append(snapshot)
        self.pending.append(snapshot)
        self.copy(run, snapshot, restore=False)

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
