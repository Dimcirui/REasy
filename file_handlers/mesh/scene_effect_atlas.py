"""Wilds per-pixel particle lighting shared by the Stage's CPU effects."""
from __future__ import annotations

from functools import partial
import math
import struct

from file_handlers.efx.motion.device import bound_tables
from file_handlers.mmtr.material_preview import MaterialPreviewError
from file_handlers.mmtr.pretransform import SystemProgram
from file_handlers.mmtr.resident import RENDER_TARGET, UNORDERED_ACCESS
from file_handlers.tex.dxgi import DXGI_FORMAT_R16G16B16A16_FLOAT as RGBA16F

RECORD = 48
TILE = 64   # the four shader LODs use 64, 32, 16 and 8 texels
MAX_DIV = 32


def capacity(effects):
    return sum(max((sum(len(d.atlas_records) for d in frame) for frame in effect.source.frames), default=0)
               for effect in effects) // RECORD


def divisions(count):
    # The larger three LODs each leave the bottom right quadrant to the next LOD.
    return min(MAX_DIV, max(4, 2 * math.ceil(math.sqrt(count / 3))))


def rectangle(word, div):
    """Decode LightIndexBuffer as lightIndexToTexAltasUVRect does, in texels."""
    if word == 0xffffffff:
        return None
    level, flags = word >> 30, word >> 26 & 15
    size = TILE >> level
    y, x = divmod(word & 65535, div)
    if level < 3 and y >= div // 2:
        y = div // 2 + 2 * (y - div // 2) + int(x >= div // 2)
        x %= div // 2
    base = div * (TILE - size)
    w, h = (((word >> shift & 31) * size + 30) // 31 for shift in (21, 16))
    left, top = (flags >> 2) & 1, flags & 1
    return (base + x * size + left, base + y * size + top, min(w, size - left - (flags >> 3)),
            min(h, size - top - (flags >> 1 & 1)))


class ParticleAtlas:
    def __init__(self, phase, count):
        self.phase, self.lit, self.count = phase, phase.lit, count
        device, self.div = phase.lit.device, divisions(count)
        self.size = (TILE * self.div,) * 2
        self._draws = {}
        self.cells = self.div * self.div
        self.info = device.scene.buffer(bytes(count * RECORD), 0, 0)
        self.constant = device.scene.buffer(bytes(48), 0, 0)

        def uav(n):
            return device.scene.buffer(bytes(n * 4), UNORDERED_ACCESS, 0)

        self.alloc, self.indices = uav(4), uav(count)
        self.reverse, self.args = uav(3 * (self.cells * 3 // 4) + self.cells), uav(32)
        self.target = RGBA16F, device.texture(RGBA16F, self.size, RENDER_TARGET | UNORDERED_ACCESS)
        self.filtered = RGBA16F, device.texture(RGBA16F, self.size, RENDER_TARGET | UNORDERED_ACCESS)
        self._before = [device.scene.clear(*self.target), device.scene.clear(*self.filtered),
                        self._dispatch("PreCompute", groups=((count + 63) // 64, 1, 1)),
                        self._dispatch("PrepareIndirectArgs", groups=(1, 1, 1))]
        self._after = [self._dispatch(op, level, indirect=(self.args, level * 32))
                       for op in ("FillEdge", "Filter") for level in range(4)]

    def _dispatch(self, op, level=0, **options):
        rule, device = self.phase.rule["lighting"]["compute"], self.lit.device
        program = SystemProgram(rule["pack"], op + "PerPixelAtlas")
        shader, contract = self.phase.programs.get(rule["target"], program)
        bound = dict(ParticleLightingTexAtlasCB=self.constant, ParticleInfo=self.info,
                     RWAtlasAllocationInfoBuffer=self.alloc, AtlasAllocationInfoBuffer=self.alloc,
                     RWLightIndexBuffer=self.indices, LightIndexBuffer=self.indices,
                     RWAtlasIndexToParticleInfoIndexBuffer=self.reverse, AtlasIndexToParticleInfoIndexBuffer=self.reverse,
                     RWFilterIndirectArgs=self.args, RootConstant=device.buffer(struct.pack("<I", level), 1),
                     LightingTextureSrc=self.target, RWLightingTextureDst=self.target if op == "FillEdge" else self.filtered)
        for resource in contract.resources:
            if resource.name == "SceneInfo":
                layout = contract.buffer(resource.name)
                bound[resource.name] = device.following((id(self), "SceneInfo"),
                                                        partial(self.lit.engine_block, "SceneInfo", layout))
            elif resource.name not in bound:
                raise MaterialPreviewError(f"Unexpected particle atlas input {resource.name}")
        tables = bound_tables(self.lit, {"ParticleInfo": RECORD}, contract, bound)
        return device.scene.dispatch(dict(compute_shader=shader, tables=tables, heap=[], **options))

    def applies(self, kind):
        return bool(kind.atlas and self._draws.get(kind, True) is not None)

    def forget(self, stale):
        for kind in stale:
            self._draws.pop(kind, None)

    def steps(self):
        phase, scene = self.phase, self.lit.device.scene
        phase._sized()
        current = [(kind, draw) for kind, draw in phase._current().items() if kind in phase.atlas_starts]
        if not current:
            return []
        if any(draw.fluid is not None for _, draw in current):
            phase._flowed()
        draws = []
        for kind, draw in current:
            if kind not in self._draws:
                try:
                    self._draws[kind] = phase._made(kind, atlas=True)
                except MaterialPreviewError as exc:
                    phase.refuse(str(exc))
                    self._draws[kind] = None
            draws.extend(self._draws[kind] or ())
        if not draws:
            return []
        data = b"".join(draw.atlas_records for _, draw in current)
        n = len(data) // RECORD
        # The resolution multiplier and variance are preview settings. No
        # jitter, as no history from the game's temporal accumulation exists.
        block = struct.pack("<4I8f", self.div, self.div, n, self.cells, 1 / self.div, 1 / self.div,
                            float(TILE), .5, 0., 0., 0., 0.)
        scene.write(self.constant, block)
        scene.write(self.info, data.ljust(self.count * RECORD, b"\0"))
        scene.write(self.alloc, bytes(16))
        for number, effect in enumerate(phase.effects):
            if (probe := effect.source.lighting_probe) is not None:
                probe.atlas(self, number, phase._now[0][number], current)
        return [*self._before, *draws, *self._after]
