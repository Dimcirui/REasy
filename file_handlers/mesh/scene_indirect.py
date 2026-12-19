"""Controlled inputs for the Wilds forward and transparent DPGI readers.

The game also builds the probes and screen-space lighting. Here the caller
supplies their values, in linear RGB, independently of the preview sky.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct

lazy from file_handlers.tex.dxgi import DXGI_FORMAT_R16G16B16A16_FLOAT as RGBA16F


def _number(value, label, minimum=0., maximum=65504.):
    if type(value) not in (float, int) or not minimum <= value <= maximum or not math.isfinite(value):
        raise ValueError(f"indirect.{label} expects numbers in [{minimum:g}, {maximum:g}]")
    return float(value)


def _triple(value, label, *limits):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"indirect.{label} expects three numbers")
    return tuple(_number(n, label, *limits) for n in value)


@dataclass(frozen=True, slots=True)
class Indirect:
    diffuse: tuple | None
    specular: tuple | None
    corners: tuple
    low: tuple | None
    high: tuple | None
    scale: float

    @classmethod
    def parse(cls, value):
        if not isinstance(value, dict) or not value or value.keys() - {"diffuse", "specular", "volume", "scale"}:
            raise ValueError("indirect accepts diffuse, specular, volume and volume scale")
        diffuse = _triple(value["diffuse"], "diffuse") if "diffuse" in value else None
        specular = _triple(value["specular"], "specular") if "specular" in value else None
        corners, low, high = (), None, None
        if "volume" in value:
            v = value["volume"]
            if isinstance(v, dict):
                if v.keys() != {"min", "max", "corners"}:
                    raise ValueError("indirect.volume needs min, max and corners")
                low, high = (_triple(v[k], "volume." + k, -1.e7, 1.e7) for k in ("min", "max"))
                if any(b - a < 1.e-4 for a, b in zip(low, high)):
                    raise ValueError("indirect.volume needs min < max by at least 0.0001 on all axes")
                if not isinstance(v["corners"], (list, tuple)) or len(v["corners"]) != 8:
                    raise ValueError("indirect.volume.corners needs eight RGB triples in X, Y, Z order (X fastest)")
                corners = tuple(_triple(rgb, "volume.corners") for rgb in v["corners"])
            else:
                corners = (_triple(v, "volume"),) * 8
        elif "scale" in value:
            raise ValueError("indirect.scale requires volume")
        return cls(diffuse, specular, corners, low, high, _number(value.get("scale", 1.), "scale"))

    def describe(self):
        result = {key: list(colour) for key, colour in (("diffuse", self.diffuse), ("specular", self.specular))
                  if colour is not None}
        if self.corners:
            result["volume"] = list(self.corners[0]) if self.low is None else dict(
                min=list(self.low), max=list(self.high), corners=list(map(list, self.corners)))
            result["scale"] = self.scale
        return result

    @property
    def forward(self):
        return self.diffuse is not None or self.specular is not None

    def volume_block(self):
        # One cell, two texels per axis. The reader adds half a texel, so
        # the supplied bounds land on texel centres and clamp outside.
        block = bytearray(192)
        if self.low is None:
            centre, size = (0.,) * 3, (1.,) * 3
        else:
            centre = tuple((a + b) * .5 for a, b in zip(self.low, self.high))
            size = tuple(b - a for a, b in zip(self.low, self.high))
        struct.pack_into("<3f", block, 0, *centre)
        struct.pack_into("<4I3fI5f", block, 128, 1, 1, 1, 1, 2., 2., 2., 1, *size, 2., self.scale)
        return bytes(block)


class IndirectLight:
    def __init__(self, lit, data: Indirect, trace=None):
        self.lit = lit
        self.blocks, self._screen, self._textures = {}, {}, {}
        self._volume = None
        self.used = trace if trace is not None else set()
        if data.forward:
            # Both Wilds programs read pixel.xy / 2 with UpSample set.
            self.blocks["DPGIForwardCB"] = struct.pack("<II", 1, 1)
            for suffix in ("2", "3"):
                self._screen["DPGIGIDSRV" + suffix] = data.diffuse or (0.,) * 3
                self._screen["DPGIGISSRV" + suffix] = data.specular or (0.,) * 3
        if data.corners:
            self.blocks["DPGITransCB"] = data.volume_block()
            texels = b"".join(struct.pack("<4e", *rgb, 1.) for rgb in data.corners)
            self._volume = lit.device.texture(RGBA16F, (2, 2, 2), 0, texels)

    def covers(self, name):
        return name in self.blocks or name in self._screen or name == "DPGITransGIDSRV" and self._volume is not None

    def block(self, name, layout):
        data = self.blocks[name]
        # DXIL prints an eight-byte ForwardCB. MMTR pads the last register.
        if layout.byte_size not in (len(data), (len(data) + 15) & ~15):
            raise ValueError(f"Unexpected {name} buffer size {layout.byte_size}")
        self.used.add(name)
        return data.ljust(layout.byte_size, b"\0")

    def entry(self, name):
        if name == "DPGITransGIDSRV" and self._volume is not None:
            self.used.add(name)
            return 0, RGBA16F, self._volume
        if name in self._screen:
            rgb = self._screen[name]
            size = tuple((i + 1) // 2 for i in self.lit.scene.size)
            if (rgb, size) not in self._textures:
                texels = struct.pack("<4e", *rgb, 1.) * math.prod(size)
                self._textures[rgb, size] = self.lit.device.texture(RGBA16F, size, 0, texels)
            self.used.add(name)
            return 0, RGBA16F, self._textures[rgb, size]
        return None
