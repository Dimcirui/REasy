"""Wilds custom volume decals on the decoded G-buffer, before deferred light."""
from __future__ import annotations

from functools import partial
import struct

import numpy as np

from file_handlers.mmtr.engine_buffers import CHECKER_BOARD_BUFFER, checker_board_values, laid_out
from file_handlers.mmtr.light_passes import Source, _BEHIND_VERTEX, _compiled
from file_handlers.mmtr.material_preview import (
    MaterialPreviewError, RANGE_CBV, SHADER_VISIBILITY, _NO_DEPTH_STENCIL, _RASTERIZER, _TRIANGLE_LIST, _UNBLENDED)
from file_handlers.mmtr.mesh_draw import input_elements, program_states
from file_handlers.mmtr.resident import RENDER_TARGET
from file_handlers.sdf.sdf_file import COMPARE_GREATER_EQUAL
from file_handlers.tex.dxgi import DXGI_FORMAT_R16_UINT

from .scene_effect_ground import pixel_plane
from .scene_effects import EffectPhase, UNGIVEN
from .scene_mesh_effects import master_document, master_program

_PROGRAM = "CustomMaterialVolumeDecal"
_VERTICES = ((-1, 1, -1), (1, 1, -1), (-1, -1, -1), (1, -1, -1),
             (1, 1, 1), (1, -1, 1), (-1, 1, 1), (-1, -1, 1))
_FACES = (0, 1, 2, 3, 2, 1, 1, 4, 3, 5, 3, 4, 4, 6, 5, 7, 5, 6, 6, 0, 7, 2, 7, 0, 6, 4, 0, 1, 0, 4, 5, 7, 3, 2, 3, 7)

# Scene-independent projection test surface. R10G10B10A2 holds octahedral
# view normal, roughness, and a nonzero receiver tag (1/3).
_RECEIVER = """
cbuffer Receiver : register(b0) { float4 plane; float2 up; };
void main(float4 at : SV_Position, out float depth : SV_Depth,
          out float4 emissive : SV_Target0, out float4 albedo : SV_Target1,
          out float4 normal : SV_Target2, out float4 velocity : SV_Target3)
{
    depth = dot(plane.xyz, float3(at.xy, 1.0));
    if (depth <= 0.0 || depth > 1.0) discard;
    emissive = 0;
    albedo = float4(0.18, 0.18, 0.18, 0);
    normal = float4(up, 0.8, 1.0 / 3.0);
    velocity = float4(0, 0, 1, 0);
}
"""


def receiver_normal(camera):
    # DeferredLight transforms the decoded normal by transposeViewMat.
    # Oct-encode world +Y in view space, including cameras below the plane.
    up = camera.view_matrix()[:3, 1]
    x, y, z = up / np.abs(up).sum()
    if z < 0:
        x, y = (1. - abs(y)) * (1 if x >= 0 else -1), (1. - abs(x)) * (1 if y >= 0 else -1)
    return (.5 + .5 * x, .5 + .5 * y)


def paths(draw):
    return {t.texture_type: t.texture_path for t in draw.prefab.surface.textures} | dict(draw.textures)


def gather(source, files):
    known = set()
    for frame in source.decals:
        for draw in frame:
            key = draw.prefab, draw.textures
            if key in known:
                continue
            known.add(key)
            for path in (draw.prefab.surface.mmtr_path, *paths(draw).values()):
                if path and path not in files and (found := source.resolve(path)):
                    files[path] = found[1]


def _halves(axis):
    return struct.pack("<4e", *axis, 1.)


def projection_constants(draw, name, layout):
    world = np.asarray(draw.matrix, np.float32).reshape(4, 4)
    if name == "cbDecal":
        return world.tobytes() + bytes(layout.byte_size - 64)
    if name == "CBParam":
        data = bytearray(layout.byte_size)
        data[:48] = np.linalg.inv(world)[:, :3].T.tobytes()
        tangent, paste = (v / np.linalg.norm(v) for v in world[:2, :3])
        data[56:80] = _halves(paste) + _halves(tangent) + _halves(np.cross(tangent, paste))
        return bytes(data)
    values = {p.name: p.values for p in draw.prefab.surface.parameters} | draw.values
    return bytes(laid_out(layout, {"VAR_" + n: np.asarray(v) for n, v in values.items()}, True))


class DecalDraws(EffectPhase):
    def __init__(self, lit, effects, programs, values, refuse):
        super().__init__(lit, effects, programs, values, refuse)
        self.number = lit.purpose_phase("blending", "No G-buffer blending phase for volume decals")
        self.at = lit.catalog.phases[self.number].after, self.number
        self._ground = next((e.source.decal_ground for e in effects if e.source.decal_ground is not None), None)
        self._masters, self._copies, self._active = {}, {}, {}
        self._time, self._receiver = None, []
        self._project = any(any(e.source.decals) for e in effects)
        if self._project:
            self._box = lit.device.buffer(np.asarray(_VERTICES, "<f4").tobytes(), 1)
            self._indices = lit.device.buffer(np.asarray(_FACES, "<u2").tobytes(), 1)
        lit.add(self.at, self._frame)

    def _surface(self, targets):
        scene = self.lit.scene

        def constants():
            return struct.pack("<3f4x2f8x", *pixel_plane(scene.camera, self._ground, scene.size),
                               *receiver_normal(scene.camera))

        held = scene.device.following((id(self), "receiver"), constants)
        job = {"vertex_shader": _compiled(_BEHIND_VERTEX, "vs_5_0"),
               "pixel_shader": _compiled(_RECEIVER, "ps_5_0"),
               "vertex_buffers": [], "elements": [], "indices": None, "topology": _TRIANGLE_LIST,
               "draw": (3, 1, 0, 0, 0), "rasterizer": _RASTERIZER,
               "depth_stencil": (1, 1, COMPARE_GREATER_EQUAL, *_NO_DEPTH_STENCIL[3:]),
               "blend": (0, 0, [_UNBLENDED] * len(targets)), "heap": [],
               "tables": [(RANGE_CBV, 0, 0, 1, 0, SHADER_VISIBILITY["pixel"], ((0, held),))]}
        return scene.target_steps(job, targets, scene.size, scene.depth)

    def _current(self):
        now = tuple(self.values.now.get(e.source.key, -1) for e in self.effects)
        if self._time != now:
            active, counts = {}, {}
            for effect, at in zip(self.effects, now):
                frames = effect.source.decals
                for draw in frames[at] if 0 <= at < len(frames) else ():
                    key = draw.prefab, draw.textures
                    n = counts.get(key, 0)
                    active[key, n] = draw
                    counts[key] = n + 1
            self._active, self._time = active, now
        return self._active

    def _frame(self):
        lit, device = self.lit, self.lit.device
        scene = lit.scene
        targets = lit.phase_targets(self.number)
        key = scene.depth, tuple(scene.size), tuple(targets)
        if key != self._size:
            if self._copies:
                device.release([handle for _, handle in self._copies.values()])
            self._size, self._steps = key, {}
            self._receiver = self._surface(targets) if self._ground is not None else []
            self._copies = {slot: (targets[slot][0], device.texture(targets[slot][0], scene.size, RENDER_TARGET))
                            for slot in (1, 2)} if self._project else {}
        steps = list(self._receiver)
        if active := self._current():
            for i, (_, handle) in self._copies.items():
                steps.append(device.copy(handle, targets[i][1]))
            for key, draw in sorted(active.items(), key=lambda entry: entry[1].priority):
                if key not in self._steps:
                    try:
                        self._steps[key] = self._make(key, draw, targets[:3])
                    except MaterialPreviewError as exc:
                        self.refuse(f"{draw.prefab.path}: {exc}")
                        self._steps[key] = []
                steps.extend(self._steps[key])
        return steps

    def _make(self, key, draw, targets):
        scene = self.lit.scene
        path = draw.prefab.surface.mmtr_path
        doc = master_document(self.lit, self._masters, path)
        program, contracts = master_program(doc, scene.shader_target, _PROGRAM, path)
        before = []
        tables = self._bound(_PROGRAM, contracts, {}, partial(self._buffer, key),
                             partial(self._texture, paths(draw), before))
        job = {"vertex_shader": bytes(program.shader("vertex").payload),
               "pixel_shader": bytes(program.shader("pixel").payload),
               "vertex_buffers": [(self._box, 12)], "elements": input_elements(program),
               "indices": self._indices, "index_format": DXGI_FORMAT_R16_UINT,
               "draw": (len(_FACES), 1, 0, 0, 0), "tables": tables, "heap": [],
               **program_states(program, len(targets), 0, (0., 1.))}
        return before + scene.target_steps(job, targets, scene.size, scene.depth)

    def _bytes(self, key, name, layout):
        row = self._current().get(key)
        return bytes(layout.byte_size) if row is None else projection_constants(row, name, layout)

    def _buffer(self, key, resource, bound, layout):
        lit, name = self.lit, resource.name
        if name in ("cbDecal", "CBParam", "UserMaterial"):
            return lit.device.following((id(self), key, name, layout.byte_size),
                                        partial(self._bytes, key, name, layout), 1)
        if name == CHECKER_BOARD_BUFFER:
            return lit.device.buffer(bytes(laid_out(layout, checker_board_values(), True)), 1)
        if lit.gives(name):
            return lit.device.following((id(self), name, layout.byte_size, layout.variables),
                                        partial(lit.engine_block, name, layout))
        return None

    def _texture(self, textures, before, stage, resource, contract, bound):
        name = resource.name
        if name == "BaseColorMetallicSRV":
            return 0, *self._copies[1]
        if name == "NormalXNormalYRoughnessMiscSRV":
            return 0, *self._copies[2]
        if name == "ReadonlyDepth":
            return self._entry(stage, resource, contract, before, Source("depth"))
        if name in textures:
            return self._entry(stage, resource, contract, before, Source("file", textures[name]))
        return UNGIVEN
