"""Estimate via.effect.script.EffectPointLight derivatives from live Wilds CPU particles."""
from __future__ import annotations

from dataclasses import dataclass
import math

lazy import numpy as np

from ..playback.behavior import property_values
from ..playback.generator import Generator, UNIT

SCRIPTS = {"via.effect.script.EffectLight1500lm": 1500., "via.effect.script.EffectLight5000lm": 5000.}


@dataclass(frozen=True, slots=True)
class PointLight:
    top_index: int
    item: int
    slot: int
    position: tuple[float, float, float]
    color: tuple[float, float, float]
    candela: float
    alpha: float
    amplitude: float
    radius: float
    reach: float
    start: float
    curve: str
    roughness: float
    translucency: bool

    def summary(self):
        return dict(item=self.item, position=self.position, color=self.color, candela=self.candela,
                    alpha=self.alpha, amplitude=self.amplitude, radius=self.radius, range=self.reach,
                    start=self.start, curve=self.curve, min_roughness=self.roughness, translucency=self.translucency)


class Variation:
    """A separate stream per particle. Pausing, seeking or enabling preview cannot advance EFX random state."""
    def __init__(self, random, serial):
        self.random, self.serial = random, serial
        self.first = self.end = self.last = 0.
        self.target = 0.

    def at(self, frame, low, high, shortest, longest):
        if self.end == 0. or frame >= self.end:
            self.first, self.last = frame, self.target
            self.end = frame + max(1., shortest + (longest - shortest) * self.random.next() * UNIT)
            self.target = low + (high - low) * self.random.next() * UNIT
        return self.last + (self.target - self.last) * max(0., (frame - self.first) / (self.end - self.first))


def _valid(value, fallback):
    return value if isinstance(value, (float, int)) and math.isfinite(value) else fallback


class PointSource:
    def __init__(self, item, index, scale, note):
        self.item, self.rows, self.history = index, {}, {}
        name = item["className"]
        p = property_values(item["properties"])
        def number(key, default=0.):
            return _valid(p.get(key), default)

        # The RSZ dump identifies Unit as via.render.LightPowerUnitType.
        # Only fill in missing serialized fields with estimates.
        unit = number("Unit", 1 if "Intensity" in p else 0)
        self.scale = (scale if p.get("EnableIntensityScale", True) else 1.) / (4 * math.pi if unit == 0 else 1.)
        self.intensity = number("Intensity", SCRIPTS[name])
        self.reach = max(0., number("ReferenceEffectiveRange", 10.))
        self.radius = max(0., number("Radius", .1))
        self.roughness = min(1., max(0., number("MinRoughness")))
        self.translucency = bool(p.get("_TranslucencyEnable"))
        self.start, self.curve = 0., "Default"
        if p.get("UseCustomAttenuation", False):
            self.start = min(self.reach, max(0., number("AttenuationStartDistance")))
            self.curve = p.get("AttenuationCurve", "Default")
            if self.curve not in ("Default", "Linear", "Quadratic", "Constant"):
                note("unrecognized attenuation curve, using Default")
                self.curve = "Default"
        self.variation = (number("IntensityAmplitudeMin"), number("IntensityAmplitudeMax"),
                          number("IntensityAmplitudeChangeFrameMin", 1.), number("IntensityAmplitudeChangeFrameMax", 1.))
        self.varies = any(self.variation[:2])
        note("C# defaults, particle alpha, amplitude and attenuation estimated. No shadows, bounce or volumetric light")

    def update(self, run):
        self.rows.clear()
        emitter = run.emitter
        if not emitter.drawn:
            self.history.clear()
            return
        engine = emitter.motion.engine
        for slot, particle in enumerate(emitter.particles):
            if not particle.alive:
                self.history.pop(slot, None)
                continue
            record = engine.record(slot)
            amplitude = 0.
            if self.varies:
                held = self.history.get(slot)
                if held is None or held.serial != particle.serial:
                    random = Generator.salted(181 + self.item, emitter.seeds, particle.serial)
                    held = self.history[slot] = Variation(random, particle.serial)
                amplitude = held.at(record["frame"], *self.variation)
            r, g, b, a = record["color"]
            alpha = particle.alpha * record["vanish"] * a * record["alphaRate"] / (255. ** 3)
            intensity = max(0., self.intensity + amplitude) * max(0., alpha) * self.scale
            position = tuple(np.frombuffer(engine.world([slot]), np.float32).tolist())
            if not all(map(math.isfinite, (*position, intensity, alpha))):
                continue
            rgb = tuple(x / 255. for x in (r, g, b))
            self.rows[slot] = PointLight(run.track.top_index, self.item, slot, position, rgb, intensity, alpha,
                                         amplitude, self.radius, self.reach, self.start, self.curve,
                                         self.roughness, self.translucency)


def point_source(item, emitter, index, scale):
    if (not item or item.get("className") not in SCRIPTS or not item.get("enableUpdateParticle")
            or emitter.motion is None or emitter.gpu is not None):
        return None

    def note(reason):
        emitter.approximations.append(item["className"].split(".")[-1] + ": " + reason)

    return PointSource(item, index, scale, note)


def bounds(frames, height):
    """Include the pool of light below the source when framing an isolated point effect."""
    if height is None:
        return
    for frame in frames:
        for light in frame:
            x, y, z = light.position
            radius = math.sqrt(max(0., light.reach ** 2 - (y - height) ** 2))
            if radius:
                # Very large stage lights illuminate the entire test area.
                span = min(radius, max(1., 2. * abs(y - height)))
                yield np.asarray(((x - span, height, z - span), (x + span, height, z + span)), np.float32)
