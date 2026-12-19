"""Place Wilds scripted particles as ordinary lit mesh groups in the Stage."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import struct

import numpy as np

from file_handlers.mmtr.draw_rules import MESH_COMPONENT
from file_handlers.mmtr.material_preview import MaterialPreviewError
from file_handlers.mmtr.mesh_render import object_box
from file_handlers.mmtr.meshlets import MeshletBuffer, meshlet_catalog_for, meshlet_runs, run_range
from file_handlers.tex.texture_quality import texture_quality_profile
from ui.scene.mesh_scene import group_submesh_numbers
from ui.scene.scene_model import SceneDrawBatch
from ui.scene.scene_view import SceneGeometry, ScenePlacement, ScenePose, SceneShape

from .lit_preview import LitPart
from .material_resolver import surface_profile
from .material_shader_preview import preview_material


def _mesh_constants():
    # Wilds' PrimitiveMeshEmitterCB. Ordinary Stage meshes have no EFX emitter.
    # In particular, a zero cbPrimMeshEmitterFadeDepth.w hides every surface of
    # the transparent Wave master, even when all directional fades are disabled.
    data = bytearray(144)
    struct.pack_into("<f", data, 8, 1.)  # cbPrimMeshEmitterEvPow2
    struct.pack_into("<4f", data, 80, 0., 0., 1.e12, 1.e12)
    return {"PrimitiveMeshEmitterCB": bytes(data)}


@dataclass(slots=True, eq=False)
class Opacity:
    field: str
    alpha: float = 1.

    def values(self, surface):
        name = self.field
        rgba = next((tuple(p.values) for p in surface.parameters if p.name == name), ())
        if len(rgba) == 4:
            return lambda: {name: (*rgba[:3], rgba[3] * self.alpha)}
        return None


@dataclass(slots=True, eq=False)
class ScriptMeshes:
    keys: tuple[str, ...]
    sources: tuple[tuple[str, list], ...]
    opacity: tuple[Opacity | None, ...]
    _last: tuple | None = None

    def place(self, view, placements, effects):
        # Hidden particles stay out of the render without rebuilding their shaders on every birth.
        # The scene settles on repeated draws of the same placement objects.
        ticks = tuple(effects.get(key, -1) for key, _ in self.sources)
        if self._last is not None and self._last[0] == ticks and self._last[1] == placements:
            return replace(view, hidden=view.hidden.union(self._last[2])), self._last[3]
        empty = np.empty((0, 3), np.float32)
        shape = SceneShape(empty, empty, None)
        inactive = ScenePlacement(shape, np.eye(3, 4), None)
        placed = [inactive] * len(self.keys)
        for at, (_, frames) in zip(ticks, self.sources):
            if 0 <= at < len(frames):
                for slot, particle in frames[at]:
                    world = np.asarray(particle.world, np.float64).reshape(3, 4)
                    pose = ScenePose(particle.pose.bones) if particle.pose is not None else None
                    placed[slot] = ScenePlacement(shape, world, None, pose)
                    if (target := self.opacity[slot]) is not None:
                        target.alpha = particle.alpha
        hidden = frozenset(key for key, value in zip(self.keys, placed) if value is inactive)
        self._last = ticks, placements, hidden, placements + tuple(placed)
        return replace(view, hidden=view.hidden.union(hidden)), self._last[3]


class Model:
    def __init__(self, source, instance):
        from .scene_lit import SceneLitMesh, _MeshRead, _read_lod
        self.model = model = source.resource(instance.mesh)
        mdf = source.resource(instance.material)
        if not model or not mdf or model.header.decoded_content_flags is None:
            raise MaterialPreviewError(f"Missing script mesh or material for {instance.mesh}")
        bones = max(int(model.joint_count), int(model.bone_remap_count), 1)
        skinned = bool(model.header.decoded_content_flags.is_skinning)
        self.geometry = _read_lod(model, 0, None, skinned, _MeshRead(model, bones))
        self.surfaces = {m.header.mat_name: surface_profile(m, mdf.file_version) for m in mdf.materials}
        flags = tuple((s.material_flags, s.flag_version) for s in self.surfaces.values())
        meshlets = any(isinstance(buffer, MeshletBuffer) for _, buffer in self.geometry.submeshes)
        self.mesh = SceneLitMesh(skinned, bones, flags, self.geometry.bounds, None, {}, {}, meshlets,
                                 engine=_mesh_constants(), box=object_box(model))
        self.materials, self.parts, self.cache = {}, {}, {}

    def pieces(self, instance, prepare, opacity):
        numbers = group_submesh_numbers(self.model, instance.group)
        subs = self.model.meshes[0].lods[0].mesh_groups[instance.group].submeshes
        counts = meshlet_runs(subs) if self.mesh.meshlets else [1] * len(subs)
        start = 0
        for count in counts:
            number, name = numbers[start], instance.materials[start]
            start += count
            if not subs[start - count].indices_count:
                continue
            if name not in self.materials:
                surface = self.surfaces[name]
                if reason := prepare(surface, self.cache):
                    raise MaterialPreviewError(reason)
                self.materials[name] = preview_material(surface, None, self.cache)
            if number not in self.parts:
                surface = self.surfaces[name]
                run = self.geometry.submeshes[number:number + count]
                sub = run_range([sub for sub, _ in run])
                self.parts[number] = LitPart(number, name, surface.mmtr_path, surface.instance_context,
                                             self.materials[name], run[0][1], sub)
            piece = self.parts[number]
            if opacity is not None and (values := opacity.values(self.surfaces[name])) is not None:
                piece = replace(piece, material=preview_material(self.surfaces[name], values, self.cache))
            yield piece


def gather(preview, content):
    """Add one placement per simultaneous use of a group. Geometry and material bindings are shared."""
    from .scene_lit import SceneLitObject, SceneLitPart
    meshes, objects, masters = list(content.meshes), list(content.objects), dict(content.masters)
    files, keys, sources, refused = {}, [], [], [content.effects_refused] if content.effects_refused else []
    opacity = []
    streaming = texture_quality_profile(preview._materials.texture_quality).prefer_streaming
    label = sum(len(mesh.batches) for mesh in meshes)
    empty = np.empty(0, np.uint32)
    for effect in content.effects:
        source = effect.source
        if not any(source.clusters):
            continue

        def prepare(surface, cache):
            return preview._gather_surface(source.handler, surface, source.resolve, masters, files, streaming, cache)

        models, slots, frames = {}, {}, []
        for frame in source.clusters:
            uses, current = Counter(), []
            frames.append(current)
            for draw in frame:
                pair = draw.mesh, draw.material
                group = pair, draw.group, draw.decals, draw.alpha_field
                slot = group, uses[group]
                uses[group] += 1
                if slot not in slots:
                    slots[slot] = None
                    try:
                        if pair not in models:
                            models[pair] = Model(source, draw)
                        model = models[pair]
                        target = Opacity(draw.alpha_field) if draw.alpha_field else None
                        pieces = tuple(model.pieces(draw, prepare, target))
                    except (MaterialPreviewError, ValueError, KeyError, IndexError) as error:
                        refused.append(f"{draw.mesh} group {draw.group}: {error}")
                        continue
                    if not pieces:
                        continue
                    keys.append(f"efx_cluster_{len(keys)}")
                    opacity.append(target)
                    slots[slot] = len(keys) - 1
                    receive = MESH_COMPONENT, "Enable" if draw.decals else "Disable"
                    batches = tuple(SceneDrawBatch(empty, piece.key, draw.group, submesh=(0, piece.index))
                                    for piece in pieces)
                    parts = tuple(SceneLitPart(label + i, draw.group, piece) for i, piece in enumerate(pieces))
                    preview._objects.extend(keys[-1] for _ in parts)
                    preview._labels.extend(f"{draw.mesh} [{draw.group}] {p.key}" for p in pieces)
                    label += len(parts)
                    number = len(meshes)
                    meshes.append(SceneGeometry(keys[-1], number, None, (1., 1., 1., 1.), None, None, batches,
                                                decal_receive=receive))
                    objects.append(SceneLitObject(number, model.mesh, parts, tuple((draw.group, p.index)
                                                                                 for p in pieces),
                                                  decal_receive=receive))
                if slots[slot] is not None:
                    current.append((slots[slot], draw))
        sources.append((source.key, frames))
    if any(item.of.meshlets for item in objects[len(content.objects):]):
        from file_handlers.mmtr.profiles import mmtr_profile_for_game
        from file_handlers.mmtr.light_passes import light_pass_catalog_for
        from utils.resource_file_utils import resource_path_with_version
        profile = mmtr_profile_for_game(content.game)
        version = light_pass_catalog_for(profile).resource_version
        for path in meshlet_catalog_for(profile).files():
            wanted = resource_path_with_version(path, "sdf", version) if path.endswith(".sdf") else path
            if (found := content.effects[0].source.resolve(wanted)) is not None:
                files[path] = found[1]
    if any(part.part.material.shading_type == 17 for item in objects[len(content.objects):] for part in item.parts):
        source = content.effects[0].source
        path = source.rule["mesh"].get("rough")
        if path and (found := source.resolve(path)) is not None:
            files[path] = found[1]
    content.files.add(files)
    layout = ScriptMeshes(tuple(keys), tuple(sources), tuple(opacity)) if keys else None
    return replace(content, masters=masters, meshes=tuple(meshes), objects=tuple(objects),
                   script_meshes=layout, effects_refused="; ".join(dict.fromkeys(refused)))
