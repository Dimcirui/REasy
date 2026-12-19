"""Use Wilds' radial permutations of the Stage's existing tone mapping pass."""
from __future__ import annotations

from functools import partial
import struct

from file_handlers.efx.motion.device import bound_tables
from file_handlers.mmtr.game_light import float_word
from file_handlers.mmtr.material_preview import MaterialPreviewError
from file_handlers.mmtr.mesh_render import DEPTH_VIEWS
from file_handlers.mmtr.pretransform import SystemProgram
from file_handlers.mmtr.resident import UNORDERED_ACCESS

_BASE = "LwLDRPostProcessWithToneMapC4L3Section"


def _words(*values):
    return tuple(map(float_word, values))


class RadialPass:
    def __init__(self, lit, effects, values, programs, refuse):
        self.sources = [e.source for e in effects if any(e.source.radial_draws)]
        self.lit, self.values, self.programs, self.refuse = lit, values, programs, refuse
        self.index = next((i for i, p in enumerate(lit.catalog.passes) if p.name == _BASE), None)
        if self.index is None:
            refuse("EffectRadialBlur needs the Wilds LDR light pass.")
            return
        self.item = lit.catalog.passes[self.index]
        self.mode = {}
        self.current = None
        self.compute = bytes(48)
        self.output = lit.device.scene.buffer(bytes(4), UNORDERED_ACCESS, 0)
        self.depth = self.step = None

    def entry(self, name):
        return (0, 0, 4, self.output) if name == "ComputeResultSRV" else None

    def _dispatch(self):
        lit = self.lit
        if self.depth != lit.scene.depth:
            shader, contract = self.programs.get(self.item.target, SystemProgram(self.item.file, "RadialBlurCompute"))
            bound = {"ReadonlyDepth": (DEPTH_VIEWS[lit.scene.depth_format][1], lit.scene.depth),
                     "RWRadialBlurComputeResult": self.output,
                     "CBRadialBlurCompute": lit.device.following((id(self), "compute"), lambda: self.compute),
                     "SceneInfo": lit.device.following((id(self), "camera"), partial(
                         lit.engine_block, "SceneInfo", contract.buffer("SceneInfo")))}
            tables = bound_tables(lit, {"RWRadialBlurComputeResult": 4}, contract, bound)
            self.step = lit.device.scene.dispatch({"compute_shader": shader, "tables": tables, "heap": [],
                                                   "groups": (1, 1, 1)})
            self.depth = lit.scene.depth
        return self.step

    def select(self):
        candidates = []
        for source in self.sources:
            now = self.values.now.get(source.key, -1)
            if 0 <= now < len(source.radial_draws):
                if source.radial_trace is not None:
                    source.radial_trace.pop(now, None)
                for particle in source.radial_draws[now]:
                    row = particle.summary(self.lit.scene.camera)
                    if "inactive" not in row:
                        candidates.append((row, source, now))
        self.current = None
        if not candidates:
            return None
        row, source, now = max(candidates, key=lambda x: (x[0]["priority"], x[0]["alpha"]))
        name = _BASE + ("RadialBlurSharpMode" if row["sharp"] else "RadialBlur")
        try:
            if name not in self.mode:
                self.mode[name] = self.programs.graphics(self.item.target, SystemProgram(self.item.file, name))
            self.compute = struct.pack("<3fIfI6f", *row["position"], row["compute_flags"], row["occlude_scale"],
                                       row["occlude_samples"], *row["cone_cos"], *row["direction"], row["fade_alpha"])
            step = self._dispatch()
        except MaterialPreviewError as error:
            self.refuse(str(error))
            return None
        self.current = row
        if source.radial_trace is not None:
            snapshot = source.radial_trace[now] = row | dict(program=name, candidates=len(candidates))

            def receive(data):
                snapshot["compute_alpha"] = struct.unpack_from("<f", data)[0]

            self.lit.read_after_frame(self.output, receive)
        return name, self.mode[name], step

    def constants(self):
        p = self.current
        if p is None:
            return {}
        return {"cbRadialColor": _words(*p["color"], p["alpha"]),
                "cbRadialScreenPos": _words(*p["screen"]),
                "cbRadialMaskSmoothstep": _words(*p["mask_smoothstep"]),
                "cbRadialMaskRate": _words(p["mask_rate"], 1 - p["mask_rate"]),
                "cbRadialBlurPower": _words(p["power"]), "cbRadialSharpRange": _words(p["sharp_range"]),
                "cbRadialBlurFlags": (2 if p["compute_flags"] else 0,)}
