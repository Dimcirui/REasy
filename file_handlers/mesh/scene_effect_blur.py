"""Wilds rough-transparent scene colour, following the DD2 solid-blur pass order."""
from __future__ import annotations

import struct
from functools import partial

from PySide6.QtCore import QT_TRANSLATE_NOOP
from file_handlers.efx.motion.device import bound_tables
from file_handlers.mmtr.light_passes import image_size
from file_handlers.mmtr.material_preview import MaterialPreviewError
from file_handlers.mmtr.mesh_render import DEPTH_VIEWS
from file_handlers.mmtr.pretransform import SystemProgram
from file_handlers.mmtr.resident import UNORDERED_ACCESS


class RoughScene:
    """One shared five-level chain for all stage-8 meshes at this viewport size."""
    def __init__(self, phase, path):
        lit, device = phase.lit, phase.lit.device
        # Forward samples the background with SampleBias. Even helper lanes
        # off the edge of a triangle contribute refraction UV derivatives.
        # A stale normal in these lanes makes the result depend on seek order.
        self.steps = [device.scene.clear(*phase._surface_targets()[1])]
        form, source = lit.colour_copy(phase.number, phase.rule["order"]["copy"])
        size = tuple(lit.scene.size)
        sizes = [tuple(max(1, value >> level) for value in size) for level in range(5)]

        def texture(level, axis):
            key = ("rough", phase.number, level, axis)
            return form, lit.sized(key, form, sizes[level], UNORDERED_ACCESS)

        def dispatch(name, bound, level, tile):
            shader, contract = phase.programs.get(lit.scene.shader_target, SystemProgram(path, name))
            for resource in contract.resources:
                key = resource.name
                if key in ("RangeCompressInfo", "Tonemap"):
                    layout = contract.buffer(key)
                    bound[key] = device.following((id(phase), "rough", key, layout.byte_size, layout.variables),
                                                  partial(lit.engine_block, key, layout))
                elif key not in bound:
                    raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                        "MaterialPreview", "Unbound rough transparency input {name}."), {"name": key})
            tables = bound_tables(lit, {}, contract, bound)
            groups = (*((value + step - 1) // step for value, step in zip(sizes[level], tile)), 1)
            self.steps.append(device.scene.dispatch({"compute_shader": shader, "tables": tables, "heap": [],
                                                     "groups": groups}))

        # DownsampleSPD uses a 256-lane wave group to cover a 32x32 tile. It
        # writes the full resolution image as well as the four reduced levels.
        levels = [texture(i, 0) for i in range(5)]
        dispatch("DownsampleSPD", {"WhitePtSrv": device.buffer(struct.pack("<f", 1.)), "imgSrc": (form, source),
                                   **{f"imgDst{i}": buf for i, buf in enumerate(levels)}}, 0, (32, 32))
        # Horizontal and vertical both write 64 output pixels per group in
        # Wilds. ImageSize holds the last legal texel, including at odd sizes.
        count = min(len(levels), max(size).bit_length())
        for i in range(1, count):
            temp = texture(i, 1)
            constants = device.buffer(struct.pack("<II", *image_size(sizes[i])), 1)
            dispatch("BlurHorizontal", {"ImageSize": constants, "DownsampledTexture": levels[i],
                                         "RWBlurredTexture": temp}, i, (64, 1))
            dispatch("BlurVertical", {"ImageSize": constants, "DownsampledTexture": temp,
                                       "RWBlurredTexture": levels[i]}, i, (1, 64))
        self.levels = count
        self.texture = form, lit.mip_chain(("rough", phase.number), form, (*size, 1),
                                          [handle for _, handle in levels[:count]], self.steps)


class ScriptSurfaces:
    """Wilds rough transparency on regular Stage objects created by a mesh script."""
    def __init__(self, phase):
        self.lit, self.number, self.rule = phase.lit, phase.number, phase.rule
        self.programs = phase.programs
        self.current = None
        self.readers = {}

    @classmethod
    def install(cls, phase):
        if "rough" not in phase.rule["mesh"]:
            return
        surface = cls(phase)
        scene = phase.lit.scene
        if any(surface.accepts(item) for item in scene._draws):
            scene.forward_surface = surface
            # After the opaque scene and checkerboard, before transparent scene
            # objects and the later EFX draw phases.
            phase.lit.add(phase.at, surface.prepare, inside=True)

    def accepts(self, item):
        return (item.purpose == "forward" and item.part.material.shading_type == 17 and
                "PrimitiveMeshEmitterCB" in self.lit.scene.objects[item.owner].engine and
                item.program.name in ("ForwardStatic", "ForwardSkinning"))

    def program(self, item):
        from .scene_mesh_effects import master_program
        name = item.program.name.replace("Forward", "PrePass", 1)
        return master_program(item.part.document, self.lit.scene.shader_target, name, "script mesh")[0]

    def targets(self):
        scene = self.lit.scene
        return scene.scratch(scene.target_formats[i] for i in (1, 2, 3))

    _surface_targets = targets

    def _chain(self):
        size = tuple(self.lit.scene.size)
        if self.current is None or self.current[0] != size:
            self.readers.clear()
            rough = RoughScene(self, self.rule["mesh"]["rough"])
            _, dst = self.lit.colour_copy(self.number, self.rule["order"]["copy"])
            _, src = self.lit.phase_targets(self.number)[0]
            # The default per-draw depth copy would include our own prepass.
            # That makes the apparent thickness zero and erases the tint.
            depth = self.lit.depth_copy(self.number, self.rule["order"]["depth"])
            self.current = size, rough, [self.lit.device.copy(dst, src),
                                         self.lit.device.copy(depth, self.lit.scene.depth), *rough.steps], depth
        return self.current

    def prepare(self):
        return self._chain()[2]

    def read(self, original):
        rough = self._chain()[1]
        if original not in self.readers:
            def texture(contract, resource):
                if resource.name == "BlurredSolid":
                    return 0, *rough.texture
                if resource.name == "SolidGBufferNormalRoughnessSRV":
                    return 0, *self.targets()[1]
                if resource.name == "ReadonlyDepth":
                    return 0, DEPTH_VIEWS[self.lit.scene.depth_format][1], self.current[3]
                return original(contract, resource)

            self.readers[original] = texture
        return self.readers[original]
