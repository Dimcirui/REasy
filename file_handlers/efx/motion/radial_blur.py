"""Opt-in Wilds EffectRadialBlur inputs derived from live CPU particles.

The shader consumes one centre per view. Script defaults, competition and
conversion of the PtBehavior fields to those inputs are estimates.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

lazy import numpy as np

from ..playback.behavior import property_values
from ..playback.lightning import owner


def _unit(value):
    return max(0., min(1., value))


def distance_fade(distance, start, end):
    if start == end:
        return float(distance <= start)
    return _unit((end - distance) / (end - start))


@dataclass(frozen=True, slots=True)
class Radial:
    top_index: int
    item: int
    slot: int
    position: tuple[float, float, float]
    direction: tuple[float, float, float]
    rgb: tuple[float, float, float]
    alpha: float
    settings: Settings

    def summary(self, camera):
        s = self.settings
        row = dict(container=self.top_index, item=self.item, slot=self.slot, priority=s.priority,
                   position=self.position, particle_alpha=self.alpha, sharp=s.sharp, sharp_range=s.sharp_range,
                   mask_rate=s.mask, mask_smoothstep=s.smooth, occlude_scale=s.occlude, occlude_samples=s.samples,
                   cone_cos=s.cone, direction=self.direction, compute_flags=s.flags, fade_alpha=s.cone_min)
        if camera is None:
            return row | {"inactive": "no camera"}
        view = camera.view @ np.array((*self.position, 1.))
        distance = float(np.linalg.norm(view))
        if not math.isfinite(distance) or view[2] >= -1.e-6:
            return row | {"inactive": "behind camera"}
        # A screen-space effect has one fixed centre throughout the temporal
        # average. Only depth reads need the individual subpixel offsets.
        w = 1. if camera.orthographic else -view[2]
        screen = (float(.5 * view[0] * camera.scale[0] / w), float(-.5 * view[1] * camera.scale[1] / w))
        fade = 1.
        if s.distance is not None:
            fade = s.minimum + (1. - s.minimum) * distance_fade(distance, *s.distance)
        alpha = _unit((s.alpha[0] + s.alpha[1] * self.alpha) / 255.)
        if s.fade_alpha:
            alpha *= fade
        row.update(screen=screen, distance=distance, fade=fade, power=s.power * fade, color=self.rgb,
                   alpha=alpha)
        if fade <= 0. or alpha <= 0.:
            row["inactive"] = "distance" if fade <= 0. else "alpha"
        return row


class Settings:
    def __init__(self, p):
        def number(key, default=0.):
            value = p.get(key)
            return value if isinstance(value, (int, float)) and math.isfinite(value) else default

        def pair(key, default):
            v = p.get(key)
            return v if (isinstance(v, tuple) and len(v) == 2 and
                         all(isinstance(n, (int, float)) and math.isfinite(n) for n in v)) else default

        self.priority = int(number("Priority"))
        self.sharp = bool(p.get("SharpMode"))
        self.sharp_range = max(0., number("SharpRange", 100.))
        self.rate = number("ColorRate", 1.)
        self.power = number("BlurPower", 1.)
        self.alpha = pair("ColorAlpha", (0., 255.))
        self.distance = ((number("FadeStartDistance"), number("FadeEndDistance"))
                         if p.get("EnableFadeDistance") else None)
        self.minimum = _unit(number("FadeDistanceMinRate"))
        self.fade_alpha = bool(p.get("EnableFadeDistanceColorAlpha", True))
        self.mask = _unit(number("MaskRate"))
        low, width = pair("MaskSmoothstep", (0., 1.))
        self.smooth = (1. / width, -low / width) if abs(width) > 1.e-6 else (1., 0.)
        self.occlude = max(0., number("OccludeScale"))
        self.samples = max(0, min(64, int(number("OccludeSampleNum"))))
        start, width = pair("FadeConeRange", (0., 0.))
        self.cone = tuple(math.cos(math.radians(max(0., min(180., d)))) for d in (start, start + width))
        self.cone_min = _unit(number("FadeAlphaRate"))
        self.flags = int(self.occlude > 0.)
        if self.cone[0] > self.cone[1]:
            self.flags |= 2 | (4 if p.get("EnableFadeInvert") else 0)


class RadialSource:
    def __init__(self, index, p, camera):
        self.item, self.rows, self.camera = index, {}, camera
        self.settings = Settings(p)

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
            r, g, b, a = record["color"]
            alpha = a * particle.alpha * record["vanish"] * record["alphaRate"] / (255. ** 3)
            point = tuple(np.frombuffer(engine.world([slot]), np.float32).tolist())
            axis = (0., 0., -1.)
            if self.settings.flags & 2:
                v = -np.array(owner(record, point, False)[8:11])
                length = np.linalg.norm(v)
                if math.isfinite(length) and length > 1.e-7:
                    axis = tuple((v / length).tolist())
            color = tuple(x * self.settings.rate / 255. for x in (r, g, b))
            if all(map(math.isfinite, (*point, *color, alpha))):
                self.rows[slot] = Radial(run.track.top_index, self.item, slot, point, axis, color, _unit(alpha),
                                         self.settings)


def radial_source(item, emitter, index, view):
    if (item.get("className") != "via.effect.script.EffectRadialBlur" or not item.get("enableUpdateParticle")
            or emitter.motion is None or emitter.gpu is not None):
        return None
    emitter.approximations.append(
        "EffectRadialBlur: estimated tint, fade, local -Z cone and priority. No gameplay culling.")
    return RadialSource(index, property_values(item["properties"]), view)
