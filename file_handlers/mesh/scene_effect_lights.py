"""Wilds clustered lighting resources for a small offline EFX scene."""
from __future__ import annotations

import math
import struct

from file_handlers.mmtr.game_light import float_word
from file_handlers.tex.dxgi import DXGI_FORMAT_R32_UINT

# The deferred and Forward shaders read 112 bytes per punctual light.
_LIGHT = struct.Struct("<15f2e4I4f4I")
_ALL = 0xFFFFFFFF
_ONE = 0x3C00
_PAIR = 0x3C003C00
_SCREEN = (float_word(1.), float_word(1.))


def pack(light) -> bytes:
    """Populate LightParameterSRV. Point or spot source, no shadow index or IES profile.

    Wilds evaluates 1/(C + L*d + Q*d*d) after subtracting the start distance
    and applies its own smooth cutoff near boundingRadius. C and the start are in
    ext.xy. L and Q are two halves in tolerance. The mapping from script curve
    names to coefficients and the close-range radius clamp are estimates.
    """
    reach = min(1.e15, max(1.e-5, light.reach))
    start = min(light.start, reach * .9999)
    constant, linear, quadratic = 1., 0., 0.
    if light.curve == "Linear":
        linear = 1.
    elif light.curve != "Constant":
        quadratic = 1.
        constant = min(1.e30, max(1.e-4, light.radius ** 2))
        if light.curve == "Quadratic":
            constant += 1.
    rgb = [min(1.e30, v * light.candela) for v in light.color]
    bias, slope = 1., 0.
    if light.cone:
        # The pixel shader evaluates smoothstep(saturate(dot * w + z) / falloff).
        inner, outer = (math.cos(math.radians(deg / 2)) for deg in light.cone)
        slope = 1. / max(inner - outer, 1.e-5)
        bias = -outer * slope
    return _LIGHT.pack(*light.position, reach, *(light.direction or (0., 0., -1.)), light.falloff,
                       0., light.roughness, bias, slope, *rgb, linear, quadratic,
                       _ALL, _ALL, 1, _ONE | (int(light.translucency) << 16),
                       constant, start, 0., 1., _PAIR, _PAIR, 0, 0)


class PointLights:
    """Share one candidate list across all 32 depth slices. The shaders reject out-of-range lights."""
    def __init__(self, device, effects, values, refuse):
        self.frames = {e.source.key: e.source.point_lights for e in effects if any(e.source.point_lights)}
        self.values = values
        # Low eight bits of each cell store the number of uint32 mask words,
        # high bits are a word offset. An offset of zero reuses the same list.
        most = sum(max(map(len, frames)) for frames in self.frames.values())
        self.capacity = min(255 * 32, most)
        if self.capacity < most:
            refuse("Point light candidate list exceeds 255 mask words")
        self.words = (self.capacity + 31) // 32
        self._time = self._data = None
        form = DXGI_FORMAT_R32_UINT
        volume = device.texture(form, (1, 1, 32), 0, struct.pack("<I", self.words) * 32)
        self.entries = {
            "LightCullingVolumeSRV": (0, form, volume),
            "LightCullingListSRV": (0, 0, 0, device.following((id(self), "list"), lambda: self._current()[1])),
            "LightParameterSRV": (0, 0, _LIGHT.size, device.following((id(self), "lights"), lambda: self._current()[2])),
        }

    def _current(self):
        time = tuple(self.values.now.get(key, -1) for key in self.frames)
        if self._time != time:
            selected = [light for at, frames in zip(time, self.frames.values()) if 0 <= at < len(frames)
                        for light in frames[at] if light.candela > 0. and light.reach > 0.][:self.capacity]
            mask = ((1 << len(selected)) - 1).to_bytes(self.words * 4, "little")
            data = b"".join(map(pack, selected)).ljust(self.capacity * _LIGHT.size, b"\0")
            self._data = len(selected), mask, data
            self._time = time
        return self._data

    def constants(self):
        count = (self._current()[0],)
        # Preserve the shader ABI spelling of Foward.
        return dict(PunctualLightCount=count, PunctualLightFowardCount=count,
                    LightCullingScreenSize=_SCREEN, InverseLightCullingScreenSize=_SCREEN)
