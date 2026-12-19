"""Preview app.EffectShakeCameraCustom without changing the editor's camera or the EFX random stream."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

lazy import numpy as np

lazy from file_handlers.engine_math import euler_rotation, make_trs_matrix

from ..playback.behavior import distance_fade, property_values
from ..playback.generator import Generator, Seeds, UNIT


@dataclass(frozen=True, slots=True)
class Shake:
    top_index: int
    item: int
    slot: int
    position: tuple[float, float, float]
    age: float
    alpha: float
    period: int
    sample: tuple[float, ...]
    distance: tuple[float, float] | None
    cone: tuple[float, float] | None

    def summary(self, camera):
        row = dict(container=self.top_index, item=self.item, slot=self.slot, age=self.age, period=self.period,
                   position=self.position, particle_alpha=self.alpha, sampled_translation=self.sample[:3],
                   sampled_degrees=self.sample[3:])
        if camera is None:
            return row | {"inactive": "no camera"}
        view = camera.view @ np.array((*self.position, 1.))
        d = float(np.linalg.norm(view))
        if not math.isfinite(d):
            return row | {"inactive": "invalid distance"}
        fade = 1. if self.distance is None else distance_fade(d, *self.distance)
        if self.cone is not None and d > 1.e-6:
            angle = math.degrees(math.acos(max(-1., min(1., -float(view[2]) / d))))
            fade *= distance_fade(angle, *self.cone)
            row["angle"] = angle
        strength = self.alpha * fade
        return row | dict(distance=d, fade=fade, strength=strength,
                          translation=tuple(v * strength for v in self.sample[:3]),
                          degrees=tuple(v * strength for v in self.sample[3:]))


class ShakeSource:
    def __init__(self, index, p, camera, seed):
        self.item, self.camera, self.rows, self.seed = index, camera, {}, seed

        def pair(key, otherwise=(0., 0.)):
            vals = p.get(key)
            return vals if (isinstance(vals, tuple) and len(vals) == 2 and
                            all(isinstance(v, (float, int)) and math.isfinite(v) for v in vals)) else otherwise

        self.ranges = [pair(kind + axis + "Range") for kind in ("Translation", "Rotation") for axis in "XYZ"]
        self.period = tuple(max(0, int(v)) for v in pair("Period", (1, 0)))
        self.distance = None
        if p.get("UseDistanceAttenuation"):
            self.distance = p.get("DistanceAttenuationStart", 0.), p.get("DistanceAttenuationEnd", 0.)
        self.cone = None
        if p.get("UseAngleAttenuation"):
            start = p.get("AngleAttenuationConeOffset", 0.)
            self.cone = start, start + p.get("AngleAttenuationSpread", 0.)

    def _wave(self, serial, age):
        # Do not consume EFX RNG or depend on the number of editor redraws.
        # The period is sampled at birth and every knot draws all six axes,
        # including absent ones, to isolate single-attribute experiments.
        stream = Generator.salted(193 + self.item, Seeds(self.seed), serial)
        period = max(1, self.period[0] + stream.next() % (self.period[1] + 1))
        cycle, at = divmod(age, period)

        def knot(step):
            random = Generator.salted(197, Seeds(stream.state), step)
            return [low + span * (random.next() * UNIT) for low, span in self.ranges]

        a, b = knot(int(cycle)), knot(int(cycle) + 1)
        return period, tuple(x + (y - x) * (at / period) for x, y in zip(a, b))

    def update(self, run):
        self.rows.clear()
        e = run.emitter
        if not e.drawn:
            return
        engine = e.motion.engine
        for slot, particle in enumerate(e.particles):
            if not particle.alive:
                continue
            record = engine.record(slot)
            age = record["frame"]
            alpha = particle.alpha * record["vanish"] * record["color"][3] * record["alphaRate"] / (255. ** 3)
            point = tuple(np.frombuffer(engine.world([slot]), np.float32).tolist())
            if not all(map(math.isfinite, (*point, age, alpha))):
                continue
            period, delta = self._wave(particle.serial, max(0., age))
            self.rows[slot] = Shake(run.track.top_index, self.item, slot, point, age, max(0., min(1., alpha)),
                                    period, delta, self.distance, self.cone)


def shake_source(item, emitter, index, view):
    if (item.get("className") != "app.EffectShakeCameraCustom" or not item.get("enableUpdateParticle")
            or emitter.motion is None or emitter.gpu is not None):
        return None
    emitter.approximations.append(
        "EffectShakeCameraCustom: estimated camera-local metres/degrees, linear shake periods and attenuation. "
        "The simulation keeps its original camera.")
    return ShakeSource(index, property_values(item["properties"]), view, emitter.seeds.seed)


def shaken(view, effects, frames):
    """Apply the summed local offsets only to the view submitted to the Stage renderer."""
    camera = view.camera()
    rows, traces = [], []
    for effect in effects:
        source = effect.source
        at = frames.get(source.key, -1)
        if 0 <= at < len(source.shakes):
            if source.shake_trace is not None:
                traces.append((source.shake_trace, at))
            rows.extend(row.summary(camera) for row in source.shakes[at])
    live = [row for row in rows if row.get("strength", 0.) > 0.]
    eye = camera.view
    translation = tuple(sum(row["translation"][i] for row in live) for i in range(3))
    degrees = tuple(sum(row["degrees"][i] for row in live) for i in range(3))
    if any(translation) or any(degrees):
        # For world-to-camera R|t, displacement d along the camera axes
        # gives R|t-d. Then change into the rotated local basis.
        eye = camera.view.copy()
        eye[:, 3] -= translation
        if any(degrees):
            rotation = euler_rotation(tuple(map(math.radians, degrees)))
            eye = make_trs_matrix((0., 0., 0.), rotation, (1., 1., 1.))[:3, :3].T @ eye
        view = replace(view, eye=tuple(eye.ravel().tolist()))
    if traces:
        position = camera.view[:, :3].T @ (translation - camera.view[:, 3])
        data = dict(translation=translation, degrees=degrees, candidates=len(rows), active=len(live),
                    position=position.tolist(), view=eye.ravel().tolist())
        for trace, at in traces:
            trace[at] = data
    return view
