"""See docs/internals/efx-playback.md, Actions."""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

lazy import numpy as np

from ..errors import EfxFormatError
from .emitter import BOLT, ENDED, SPAWNED, TERMINATED, Emitter, Step
from .generator import MASK, UNIT, Generator
from .life import Particle
from .lightning import along, intensity, owner

IDLE, START, RUNNING, STOP, KILL = range(5)


@dataclass(slots=True)
class Tick:
    now: int
    frames: int
    ending: bool
    told: bool
    queue: list = field(default_factory=list)
    joints: dict | None = None


def holds(items: dict[str, dict], rules: dict) -> bool:
    life, kinds = items.get("Life"), rules["life"]["kinds"]
    return life is not None and life[rules["life"]["event"]] in (kinds["keep_hold"], kinds["finish_keep"])


class EmitterRun:
    def __init__(self, items: dict[str, dict], rules: dict, source, count: int, player: int, externs: dict,
                 values: dict, track, launcher: Launcher | None = None, brancher: Branch | None = None,
                 collider: Collider | None = None, motion=None, lanes: dict | None = None, started: bool = False,
                 impact: BoltCollider | None = None):
        self.track, self.launcher, self.brancher, self.collider = track, launcher, brancher, collider
        self.impact = impact
        self.launchers = tuple(it for it in (launcher, brancher, collider, impact) if it is not None)
        self.emitter = self.named(Emitter, items, rules, source, count, player, externs, values, track.index,
                                  track.uvs, track.tables, track.field_kind, track.flat, motion, lanes,
                                  track.referenced, started, track.setup)
        if brancher is not None:
            brancher.seeds = self.emitter.seeds
        self.state, self.live, self.followers, self.wakes = IDLE, False, [], rules["player"]["finish_wakes"]
        self.led = False
        self.listened, self.stale, self.lingers = None, False, "lingers" in rules["launch"]
        self.endless = self.emitter.spawn is not None and self.emitter.spawn.endless
        self.unending = self.endless or holds(items, rules)
        self.typed = any(name in items for name in rules["draws"]["typed"])

    def named(self, call, *arguments):
        try:
            return call(*arguments)
        except EfxFormatError as error:
            raise EfxFormatError(f"{self.track.container.name}: {error}") from error

    def update(self, tick: Tick, muted: bool = False) -> bool:
        if self.state == STOP:
            return self.stop(tick, muted)
        first, finishing = self.state == START, self.state == KILL
        if first:
            self.state = RUNNING
        if first or finishing and self.stale:
            self.live, self.stale = True, False
        if not self.live:
            if finishing and self.wakes and self.typed:
                step = self.named(self.emitter.update, False, tick.frames, np.float32(tick.frames / 60), True,
                                  tick.ending, muted)
                if not step.finished and self.emitter.pending is None:
                    return self.settle(tick, step)
            return False
        if not self.typed:
            return self.settle(tick, Step(finished=True))
        step = self.named(self.emitter.update, first, tick.frames, np.float32(tick.frames / 60), finishing,
                          tick.ending, muted, False, self.holding)
        return False if self.emitter.pending is not None else self.settle(tick, step)

    @property
    def holding(self) -> bool:
        listened = self.listened
        return listened is None or listened.state == START or listened.live

    def resume(self, tick: Tick) -> bool:
        return self.settle(tick, self.named(self.emitter.particles_step))

    def settle(self, tick: Tick, step) -> bool:
        self.live = not step.finished
        finishing, events = self.state == KILL, {}
        launchers = () if step.held else self.launchers
        for status, particle in step.events if launchers else ():
            events.setdefault(id(particle), []).append(status)
        for launcher in launchers:
            if step.started:
                launcher.reset()
            launcher.react(self.emitter.particles, events, tick.now, finishing, self.emitter.motion)
            self.live |= launcher.update(tick, finishing)
        self.track.record(tick.now, step, self.live, self.emitter.solved)
        return self.live

    def stop(self, tick: Tick, muted: bool = False) -> bool:
        live, self.state, self.live = self.live or self.stale, IDLE, False
        if not live:
            return False
        step = self.named(self.emitter.update, False, tick.frames, np.float32(tick.frames / 60), False, False, muted,
                          True, self.holding) if self.typed else self.emitter.stop()
        self.stale = (self.lingers or self.emitter.flat) and step.lingers
        for launcher in (held for held in (self.launcher, self.collider, self.impact) if held is not None):
            launcher.stop(tick)
        if self.brancher is not None:
            self.live = self.brancher.update(tick, False)
        self.track.record(tick.now, step, False, self.emitter.solved)
        return False


class EffectRun:
    def __init__(self, runs: list[EmitterRun], file: bool = False):
        self.runs, self.file, self.state, self.request, self.owner = runs, file, IDLE, IDLE, None

    @property
    def stale(self) -> bool:
        return any(run.stale for run in self.runs)

    def update(self, tick: Tick, every: bool, muted: bool = False, spare: bool = False) -> bool:
        if self.request == START:
            order = RUNNING if self.state == KILL else START
            for run in self.runs:
                if order == RUNNING or not (spare and run.endless):
                    run.state = order
            self.state = RUNNING
        elif self.request == KILL:
            for run in self.runs:
                if every or run.unending:
                    run.state = KILL
            self.state = KILL
        elif self.request == STOP:
            for run in self.runs:
                run.state = STOP
        self.request = IDLE
        if self.state == IDLE and not self.stale:
            return False
        lives = []
        for run in self.runs:
            run.emitter.owner, run.emitter.joints = self.owner, tick.joints
            if run.emitter.spawn is not None and run.emitter.spawn.points is not None:
                run.emitter.cloud_at(tick.now)
            if run.emitter.part_keys is not None:
                run.emitter.part_enabled = run.emitter.part_keys(tick.now, run.emitter.item_buffer.contoured.part_id)
            lives.append(run.update(tick, muted))
            for held in (*[run] * (not run.led), *run.followers):
                if held.emitter.pending is not None:
                    held.live = True
                    lives.append(True)
                    tick.queue.append(held)
        if not any(lives):
            self.state = IDLE
        return self.state != IDLE


class Instance:
    __slots__ = ("plays", "active", "begin", "finish", "owned", "halt", "stamp", "owner")

    def __init__(self, plays: list[EffectRun]):
        self.plays, self.stamp, self.owner = plays, 0, None
        self.active = self.begin = self.finish = self.owned = self.halt = False


class Launcher:
    def __init__(self, fields: dict, rules: dict, options: dict, size: int, holding: bool, make):
        self.status, self.size, self.make = fields[rules["status"]], size, make
        self.follows = any(fields[name] for name in rules["follow"])
        self.every = bool(fields[rules["finish"]])
        self.legacy, self.mute, self.tethered = options["LegacyTerminateChild"], "mute" in rules, "tethered" in rules
        self.drops = self.mute and not holding
        self.spare = holding and (options["LegacyMode2018"] or ("spare" in rules and not self.every))
        self.pool: list[Instance] = []
        self.held: dict[int, Instance] = {}

    def pick(self) -> Instance:
        free = next((instance for instance in self.pool if not instance.active), None)
        if free is None and len(self.pool) < self.size:
            self.pool.append(free := Instance([]))
        return free or min(self.pool, key=lambda instance: instance.stamp)

    def launch(self, particle: Particle, status: int, now: int, slot: int, motion) -> None:
        if status == SPAWNED:
            self.held.pop(id(particle), None)
        if status != self.status or status > TERMINATED:
            return
        instance = self.held.get(id(particle)) if self.follows else None
        if instance is None:
            instance = self.pick()
            if self.follows or self.every:
                self.held[id(particle)] = instance
        instance.active = instance.begin = instance.owned = True
        instance.finish, instance.halt, instance.stamp = False, instance.halt and self.mute, now
        if motion is not None:
            instance.owner = motion.engine.action(slot, True)

    def settle(self, particle: Particle, died: bool, finishing: bool) -> None:
        instance = self.held.get(id(particle))
        if instance is None:
            return
        if died and self.follows and not self.mute:
            instance.finish |= finishing != self.every
            instance.owned = False
        elif died and not self.legacy:
            instance.finish = True
        if died or (self.follows and not self.tethered and not instance.active):
            del self.held[id(particle)]

    def react(self, particles: list[Particle], events: dict[int, list[int]], now: int, finishing: bool,
              motion) -> None:
        for slot, particle in enumerate(particles):
            for status in events.get(id(particle), (None,)):
                if status is not None:
                    self.launch(particle, status, now, slot, motion)
                self.settle(particle, status in (TERMINATED, ENDED), finishing)
            if motion is not None and self.follows and (instance := self.held.get(id(particle))) is not None:
                instance.owner = motion.engine.action(slot, False)

    def reset(self) -> None:
        self.held.clear()
        for instance in self.pool:
            instance.halt, instance.begin, instance.owned = instance.active, False, False
            instance.finish &= self.mute

    def stop(self, tick: Tick) -> None:
        self.reset()
        self.update(tick, False)

    def update(self, tick: Tick, finishing: bool) -> bool:
        running = False
        for instance in self.pool:
            if not instance.active:
                continue
            if instance.halt:
                for play in instance.plays:
                    play.request = STOP
                    play.update(tick, True, self.mute and self.every and instance.finish)
                instance.active = any(play.stale for play in instance.plays)
                instance.begin = instance.halt = False
                continue
            if instance.begin and finishing and self.drops:
                instance.active = instance.begin = False
                continue
            if instance.begin and not instance.plays:
                instance.plays = self.make()
            instance.finish |= finishing and not self.mute and (self.every or not instance.owned)
            kill = tick.told and self.drops if self.mute else instance.finish
            muted = self.mute and self.every and instance.finish
            for play in instance.plays:
                play.request, play.owner = START if instance.begin else KILL if kill else IDLE, instance.owner
            instance.begin = False
            instance.active = any([play.update(tick, self.mute or self.every and not play.file, muted, self.spare)
                                   or play.stale for play in instance.plays])
            instance.finish &= instance.active
            running |= instance.active
        return running


class Collider(Launcher):
    def __init__(self, size: int, item: str, make):
        self.size, self.item, self.make = size, item, make
        self.every = self.mute = self.drops = self.spare = False
        self.pool: list[Instance] = []
        self.held: dict[int, Instance] = {}

    def react(self, particles: list[Particle], events: dict[int, list[int]], now: int, finishing: bool,
              motion) -> None:
        for matrix in () if motion is None else motion.hits(self.item):
            self.begin(now, matrix)

    def begin(self, now, matrix):
        instance = self.pick()
        instance.active = instance.begin = instance.owned = True
        instance.finish, instance.halt, instance.stamp, instance.owner = False, False, now, matrix


class BoltCollider(Collider):
    """Fire once per bolt when its appearance reaches the actual ray hit."""

    def __init__(self, size, item, make, fields, bolt):
        super().__init__(size, item, make)
        self.bolt, self.threshold = bolt, fields["invokeAlphaThreshold"]
        self.ignore = fields["ignoreParticleRotation"]
        self.launched = {}
        self.fired = []

    def reset(self):
        super().reset()
        self.launched.clear()
        self.fired.clear()

    def react(self, particles, events, now, finishing, motion):
        self.fired.clear()
        if motion is None:
            return
        for slot, particle in enumerate(particles):
            if not particle.alive or self.launched.get(slot) == particle.serial:
                continue
            bolt = motion.engine.ribbon(slot)
            if not bolt or not bolt["active"] or not bolt["hit"] or "impact" not in bolt:
                continue
            record = motion.engine.record(slot)
            # The ribbon tip can have zero decorative opacity even at full
            # extension. Use its life envelope independently of the gradient.
            alpha = intensity(bolt, record, self.bolt, particle, 1.)
            if alpha >= self.threshold:
                self.begin(now, owner(record, bolt["impact"], self.ignore))
                self.launched[slot] = particle.serial
                self.fired.append(dict(frame=now, slot=slot, serial=particle.serial, alpha=alpha,
                                       world=bolt["impact"], normal=bolt["normal"]))


class Branch(Launcher):
    def __init__(self, fields: dict, rules: dict, every: bool, size: int, make, bolt: dict | None = None):
        self.size, self.make, self.every, self.seeds, self.salt = size, make, every, None, rules["salt"]
        self.least, self.extra = (fields[name] for name in rules["count"])
        self.mute = self.drops = self.spare = False
        self.pool: list[Instance] = []
        self.order: list[tuple[int, int]] = []
        self.bolt = bolt if "positioned" in rules else None
        self.pending: dict[int, tuple[int, list[float]]] = {}
        self.fired: list[tuple[int, int, float, float, tuple]] = []
        if self.bolt is not None:
            self.start, self.span = (fields[name] for name in rules["range"])
            self.threshold, self.ignore = fields[rules["threshold"]], fields[rules["positioned"]]

    def pick(self, now: int) -> Instance:
        if len(self.pool) < self.size:
            self.pool.append(Instance(self.make()))
            heapq.heappush(self.order, (now, len(self.pool) - 1))
            return self.pool[-1]
        at = self.order[0][1]
        heapq.heapreplace(self.order, (now, at))
        return self.pool[at]

    def begin(self, now: int, matrix=None) -> None:
        instance = self.pick(now)
        instance.active, instance.begin, instance.finish, instance.stamp = True, True, False, now
        instance.owner = matrix

    def queue(self, slot: int, serial: int, now: int, positioned: bool) -> None:
        if self.extra == -1:
            raise EfxFormatError("a spawnActionNum.r of -1 makes the game divide by zero")
        random = Generator.salted(self.salt, self.seeds, serial)
        count = (random.next() % (self.extra + 1 & MASK) + self.least) & MASK
        if count > self.least + self.extra:
            raise EfxFormatError("a negative spawnActionNum makes the game write past a particle's branch points")
        count = min(count, self.size)
        if positioned:
            self.pending[slot] = serial, [self.start + self.span * (random.next() * UNIT) for _ in range(count)]
        else:
            for _ in range(count):
                self.begin(now)

    def react(self, particles: list[Particle], events: dict[int, list[int]], now: int, finishing: bool,
              motion) -> None:
        self.fired.clear()
        for slot, particle in enumerate(particles):
            if BOLT in events.get(id(particle), ()):
                self.queue(slot, particle.serial, now, self.bolt is not None and motion is not None)
            # A bolt can take several ticks to light up. Keep the sampled ratios
            # until they fire once or the slot expires, including on pool reuse.
            if slot not in self.pending:
                continue
            serial, ratios = self.pending.pop(slot)
            if not particle.alive or serial != particle.serial or not ratios:
                continue
            bolt = motion.engine.ribbon(slot)
            if not bolt["active"] or len(bolt["joints"]) < 2:
                continue
            record, waiting = motion.engine.record(slot), []
            for ratio in ratios:
                point, tone = along(bolt["joints"], ratio)
                alpha = tone * intensity(bolt, record, self.bolt, particle, ratio)
                if alpha >= self.threshold:
                    self.begin(now, owner(record, point, self.ignore))
                    self.fired.append((now, slot, ratio, alpha, point))
                else:
                    waiting.append(ratio)
            if waiting:
                self.pending[slot] = serial, waiting

    def reset(self) -> None:
        self.pending.clear()
        self.fired.clear()
