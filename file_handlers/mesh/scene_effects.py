"""See docs/internals/efx-motion.md, Drawing."""

from __future__ import annotations

import struct
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import NamedTuple

from PySide6.QtCore import QT_TRANSLATE_NOOP

lazy from file_handlers.efx.motion.device import Device, Programs as MotionPrograms
lazy from file_handlers.efx.motion.draws import (flat_priority, flat_stretch, light_indices, ordered, ribbon_indices,
                                                    sort_priorities)
lazy from file_handlers.efx.motion.fluid import FluidRecord, FluidRun
lazy from file_handlers.efx.motion.linked import SUBSCENE
lazy from file_handlers.efx.motion.particle_fluid import ParticleGrid, ParticleGridRun
from file_handlers.mesh.scene_haze import HazeFrames
lazy from file_handlers.mesh.scene_mesh_effects import master_document, master_program, material_surface, mesh_surface
lazy from file_handlers.mmtr.engine_buffers import with_words
lazy from file_handlers.mmtr.light_passes import PassRead, Source, keyed_steps
lazy import numpy as np

lazy from file_handlers.mmtr.material_preview import (
    _UAV_DIMENSIONS, RANGE_CBV, RANGE_SAMPLER, RANGE_SRV, RANGE_UAV, SHADER_VISIBILITY, VIEW_DIMENSIONS,
    MaterialPreviewError)
lazy from file_handlers.mmtr.mesh_draw import input_elements, program_states
lazy from file_handlers.mmtr.pretransform import SystemProgram
lazy from file_handlers.mmtr.profiles.base import same_mmtr_profile
lazy from file_handlers.mmtr.frame_clock import FrameClock, clock_words, frame_clock_catalog_for
lazy from file_handlers.mmtr.profiles.base import mmtr_profile_for_game
lazy from file_handlers.mmtr.resident import TEXTURE_2D, UNORDERED_ACCESS
lazy from file_handlers.mmtr.surface_meaning import GBUFFER_PURPOSE
lazy from file_handlers.sdf.models import program_names
lazy from file_handlers.tex.dxgi import DXGI_FORMAT_R11G11B10_FLOAT, DXGI_FORMAT_R32_FLOAT
lazy from file_handlers.tex.qt_image_utils import parse_tex_bytes
lazy from utils.hash_util import murmur3_hash_ascii


@dataclass(frozen=True, slots=True, eq=False)
class SceneEffectSource:
    key: str
    game: str
    frames: Sequence[Sequence]
    rule: Mapping
    resolve: Callable[[str], tuple[str, bytes] | None]
    gpu: Sequence[Sequence] = ()
    meshes: Sequence[Sequence] = ()
    resource: Callable[[str], object] | None = None
    ground_depth: float | None = None
    checkerboard: bool = False
    decals: Sequence[Sequence] = ()
    decal_ground: float | None = None
    point_lights: Sequence[Sequence] = ()
    lighting_probe: object | None = None
    indirect: object | None = None
    indirect_trace: set | None = None
    clusters: Sequence[Sequence] = ()
    handler: object | None = None
    radial_draws: Sequence[Sequence] = ()
    radial_trace: dict | None = None
    shakes: Sequence[Sequence] = ()
    shake_trace: dict | None = None
    vertex_probe: object | None = None
    depth_solids: tuple = ()


@dataclass(frozen=True, slots=True, eq=False)
class SceneLitEffect:
    source: SceneEffectSource
    kinds: Mapping[tuple, tuple[int, int, int]]
    lights: int
    temporal: bool
    meshes: Mapping[tuple, tuple | str]
    materials: Mapping[tuple, object]
    firsts: Mapping[tuple, object] = field(default_factory=dict)   # each kind's first draw
    subscene: tuple[int, tuple[int, int]] | None = None


class Kind(NamedTuple):
    number: int
    track: int
    pack: str
    program: int
    textures: tuple[tuple[str, str], ...]
    precalc: int
    lit_target: bool
    stride: int
    material: str
    atlas: int
    seen: int


def kinds_of(draws: Sequence, number: int = 0) -> dict[Kind, object]:
    seen, out = Counter(), {}
    for draw in draws:
        kind = (number, draw.track, draw.pack, draw.program, draw.textures, draw.precalc, draw.lit_target,
                draw.stride, draw.material, draw.atlas_program)
        out[Kind(*kind, seen[kind])] = draw
        seen[kind] += 1
    return out


def sized_words(names: Sequence[str] | None, size: tuple[int, int]) -> dict[str, tuple[int, ...]]:
    if not names:
        return {}
    held = np.array(size, np.float64)
    return {name: tuple(np.asarray(values, np.float32).view(np.uint32).tolist())
            for name, values in zip(names, (held, 1 / held))}


def needs_downsample(source: SceneEffectSource) -> bool:
    return (any(draw.flat or draw.down for draws in source.frames for draw in draws) or
            any(draw.down for draws in source.gpu for draw in draws))


def _subscene(source, draws, files):
    from file_handlers.rtex.rtex_file import RtexFormatError, TEXTURE_2D as RTV_2D, read_rtex
    from utils.resource_file_utils import resource_path_key
    target = resource_path_key(SUBSCENE)
    data = next((v for path, v in files.items() if ".rtex" in path.casefold() and resource_path_key(path) == target),
                None)
    if data is None and not any(draw.layer == "subscene" for draw in draws):
        return None
    if data is None and (found := source.resolve(SUBSCENE)):
        files[SUBSCENE] = data = found[1]
    if data is None:
        return None
    try:
        texture = read_rtex(data)
    except RtexFormatError:
        return None
    if (texture.form != DXGI_FORMAT_R11G11B10_FLOAT or not texture.set("RenderTargetView") or
            texture.fields["Dimension"] != RTV_2D or not all(0 < n <= 8192 for n in texture.size)):
        return None
    return texture.form, texture.size


def subscene_target(mesh, effects):
    for effect in effects:
        if effect.subscene:
            form, size = effect.subscene
            return form, mesh.render_texture(SUBSCENE, form, size), size
    return None


def gather_effects(sources: Sequence[SceneEffectSource], game: str, files: dict) -> tuple[tuple[SceneLitEffect, ...],
                                                                                            str]:
    gathered, other = [], 0
    for source in sources:
        if not same_mmtr_profile(source.game, game):
            other += 1
            continue
        kinds: dict[tuple, tuple[int, int, int]] = {}
        firsts: dict[tuple, object] = {}
        for draws in source.frames:
            for kind, draw in kinds_of(draws).items():
                firsts.setdefault(kind, draw)
                most = kinds.get(kind, (0, 0, 0))
                kinds[kind] = (max(most[0], len(draw.instances)), max(most[1], len(draw.columns)),
                               max(most[2], len(draw.indices)))
        lights = max((sum(len(draw.lights) for draw in draws) for draws in source.frames), default=0)
        temporal = any(draw.temporal is not None for draws in source.frames for draw in draws)
        meshed = [draw for draws in source.meshes for draw in draws]
        timed = temporal or any(draw.temporal is not None for draw in meshed)
        lighting = bool(lights) or any(kind.atlas for kind in kinds) or any(draw.lights for draw in meshed)
        packs = [source.rule["lighting"]["compute"]["pack"]] * lighting + [
            source.rule["temporal"]["feedback"]["pack"]] * timed + [source.rule["events"]["clear"][0]] * any(
            draw.run is not None and draw.run.screen is not None
            for draw in (*meshed, *(draw for draws in source.gpu for draw in draws)))
        packs += [source.rule["flat"]["down"]["pack"]] * needs_downsample(source)
        mesh_rule = source.rule["mesh"]
        if "rough" in mesh_rule and any(draw.stage in mesh_rule["own_depth"] for draw in meshed):
            packs.append(mesh_rule["rough"])
        packs += [source.rule["haze"]["pack"]] * any(draw.haze and not draw.layer for draws in source.frames
                                                     for draw in draws)
        gpus = {path for draws in source.gpu for draw in draws for path in (draw.pack, *dict(draw.textures).values())
                + (source.rule["gpu"]["lighting"]["pack"],) * bool(draw.lighting)
                + (source.rule["gpu"]["sort"]["pack"],) * bool(draw.sort)} | {
            source.rule["gpu"]["lighting"]["pack"] for draw in meshed if draw.lighting}
        white = [source.rule["mesh"]["precalc"]["white"]] * bool(kinds)
        dissolve = [source.rule["dissolve"]["texture"]] * any(draw.prepass for draws in source.frames for draw in draws)
        for path in dict.fromkeys([*(path for kind in kinds for path in (
                kind.pack, *(path for _name, path in kind.textures))), *white, *dissolve, *sorted(gpus)]):
            found = None if path in files else source.resolve(path)
            if found is not None:
                files[path] = found[1]
        for path in packs:
            if path not in files and (found := source.resolve(path)) is not None:
                files[path] = found[1]
        meshes: dict[tuple, tuple | str] = {}
        for draw in (draw for draws in source.meshes for draw in draws):
            if (key := (draw.mesh, draw.material, draw.textures)) not in meshes:
                meshes[key] = mesh_surface(source, draw, files)
        materials = {}
        if any(source.decals):
            from .scene_effect_decals import gather
            gather(source, files)
        for draw in (draw for draws in source.frames for draw in draws if draw.material):
            if (key := (draw.material, draw.rows)) not in materials:
                materials[key] = material_surface(source, draw.material, draw.rows, files)
        subscene = _subscene(source, firsts.values(), files) if same_mmtr_profile(game, "MHWS") else None
        gathered.append(SceneLitEffect(source, kinds, lights, temporal, meshes, materials, firsts, subscene))
    return tuple(gathered), "" if not other else str(MaterialPreviewError(QT_TRANSLATE_NOOP(
        "MaterialPreview", "{count} effects of another game build than the meshes."), {"count": other}))


def engine_read(lit, bound: str, name: str):
    if bound == "engine":
        path = lit.scene.catalog.engine_texture(GBUFFER_PURPOSE, name)
        return Source("file", path) if path else None
    sources = {read.source for item in (*lit.catalog.phases, *lit.catalog.passes) for read in item.reads
               if read.name == name}
    return sources.pop() if len(sources) == 1 else None


def lighting_dispatch(lit, programs, rule: Mapping, capacity: int, owner: int) -> tuple[list[int], int, int, int]:
    device = lit.device
    payload, contract = programs.get(rule["target"], SystemProgram(rule["pack"], rule["program"]))
    records = rule["record"]
    held, count = device.scene.buffer(bytes(capacity), 0, 0), device.scene.buffer(bytes(4), 0, 0)
    results = device.scene.buffer(bytes(capacity // records * rule["result"]), UNORDERED_ACCESS, 0)
    tables, visibility = [], SHADER_VISIBILITY["compute"]
    for resource in contract.resources:
        place, name = (resource.bind_point, resource.register_space, resource.bind_count), resource.name
        if resource.register_class == "s" and name in lit.samplers.states:
            state = lit.samplers.states[name].descriptor()
            tables.append((RANGE_SAMPLER, *place, 0, visibility, ((0, *state),)))
        elif resource.register_class == "b":
            layout = contract.buffer(name)
            bound = count if name == rule["count"] else device.following(
                (owner, name, layout.byte_size, layout.variables), partial(lit.engine_block, name, layout)
            ) if lit.gives(name) or name in rule["sky"] else device.buffer(bytes(layout.byte_size), 1) if name in rule[
                "zero"] else None
            if bound is None:
                raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                    "MaterialPreview", "The particle lighting program reads a buffer {buffer} REasy does not fill."),
                    {"buffer": name})
            tables.append((RANGE_CBV, *place, 0, visibility, ((0, bound),)))
        elif resource.register_class == "t" and name in rule["sky"]:
            sky = lit.sky_entry(name)
            tables.append((RANGE_SRV, *place, VIEW_DIMENSIONS[resource.dimension], visibility, () if sky is None else (
                sky,)))
        elif resource.register_class == "t" and (name == rule["records"] or name in rule["none"]):
            dimension = resource.dimension if resource.input_type == "texture" else "buffer"
            # The same LightInfo count drives deferred, forward and particle
            # lighting. A null LightParameterSRV discards all local lights.
            entry = (0, 0, lit.stride(resource, contract), held) if name == rule["records"] else lit.effect_entry(name)
            tables.append((RANGE_SRV, *place, VIEW_DIMENSIONS[dimension], visibility,
                           () if entry is None else (entry,)))
        elif resource.register_class == "u" and name == rule["results"]:
            tables.append((RANGE_UAV, *place, _UAV_DIMENSIONS["buffer"], visibility,
                           ((0, 0, lit.stride(resource, contract), results),)))
        else:
            raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                "MaterialPreview", "The particle lighting program binds {resource}, which REasy does not give."),
                {"resource": name})
    return [device.scene.dispatch({"compute_shader": payload, "tables": tables, "heap": [],
                                   "groups": (-(-capacity // records // rule["group"]), 1, 1)})], held, count, results


UNGIVEN = object()


class EffectPhase:
    def __init__(self, lit, effects: Sequence, programs, values, refuse: Callable[[str], None]):
        self.lit, self.effects, self.programs, self.values, self.refuse = lit, tuple(effects), programs, values, refuse
        self.rule = rule = effects[0].source.rule
        number = lit.purpose_phase(rule["phase"], QT_TRANSLATE_NOOP(
            "MaterialPreview", "The light pass catalog has no {phase} phase to draw the effects after."))
        self.number, self.at = number, (lit.catalog.phases[number].after, number)
        self.forms = [row.format for row in sorted(lit.scene.catalog.formats, key=lambda row: row.target)
                      if row.purpose == rule["phase"] and row.blending]
        self._steps: dict[tuple, list[int] | None] = {}
        self._size: tuple | None = None

    def _draw_steps(self, number, family, program, job, targets, depth=None):
        probe = self.effects[number].source.vertex_probe
        if probe is None:
            return self.lit.scene.drawn_steps(program, job, targets, depth)
        return probe.draw(self.lit, family, job, lambda current: self.lit.scene.drawn_steps(
            program, current, targets, depth))

    def _sample_vertices(self, number, draw, steps):
        source = self.effects[number].source
        if source.vertex_probe is not None:
            source.vertex_probe.sample(self.lit, self.values.now.get(source.key, -1), draw, steps)

    def _down_target(self) -> tuple[int, int]:
        held, lit = self.rule["flat"]["down"], self.lit
        return lit.scaled_target(self.number, held["segment"], lit.phase_targets(self.number)[0][0], held["scale"])

    def _entry(self, stage: str, resource, contract, before: list[int], source) -> tuple:
        return self.lit.entry(PassRead(stage, resource.name, source, 0), resource, contract, self.at,
                              self.lit.scene.depth, before)

    def _events(self, resource) -> tuple | None:
        if resource.name not in self.rule["events"]["buffers"]:
            return None
        return ((0, 0, 0, self.lit.scene.uavs[resource.name]),) if self.lit.scene.uavs else ()

    def _bound(self, name: str, contracts: Mapping, bindings: Mapping, buffer: Callable, texture: Callable,
               written: Callable | None = None) -> list:
        lit, tables = self.lit, []
        for stage, contract in contracts.items():
            visibility = SHADER_VISIBILITY[stage]
            for resource in contract.resources:
                register, place = resource.register_class, (resource.bind_point, resource.register_space,
                                                            resource.bind_count)
                bound = bindings.get(resource.name)
                if register == "s" and resource.name in lit.samplers.states:
                    state = lit.samplers.states[resource.name].descriptor()
                    tables.append((RANGE_SAMPLER, *place, 0, visibility,
                                   tuple((slot, *state) for slot in range(max(1, resource.bind_count)))))
                elif register == "b":
                    layout = contract.buffer(resource.name)
                    if lit.indirect is not None and resource.name in lit.indirect.blocks:
                        held = lit.device.buffer(lit.indirect.block(resource.name, layout), 1)
                    else:
                        held = buffer(resource, bound, layout)
                    if held is None:
                        raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                            "MaterialPreview", "The effect program {name} reads a buffer {buffer} REasy does not "
                                               "fill."), {"name": name, "buffer": resource.name})
                    tables.append((RANGE_CBV, *place, 0, visibility, ((0, held),)))
                elif register == "t":
                    dimension = resource.dimension if resource.input_type == "texture" else "buffer"
                    entry = lit.effect_entry(resource.name)
                    if entry is None:
                        entry = texture(stage, resource, contract, bound)
                    if entry is UNGIVEN:
                        raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                            "MaterialPreview", "The effect program {name} reads {texture}, which REasy does not "
                                               "give."), {"name": name, "texture": resource.name})
                    tables.append((RANGE_SRV, *place, VIEW_DIMENSIONS[dimension], visibility,
                                   () if entry is None else (entry,)))
                elif register == "u" and written is not None and (entries := written(resource)) is not None:
                    tables.append((RANGE_UAV, *place, _UAV_DIMENSIONS["buffer"], visibility, entries))
                else:
                    raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                        "MaterialPreview", "The effect program {name} binds {resource}, which REasy does not give."),
                        {"name": name, "resource": resource.name})
        return tables


class LitFrames:
    def _lit(self) -> list[int]:
        if self._lighting is None:
            self._lighting, self.records, self.count, self.results = lighting_dispatch(
                self.lit, self.programs, self.rule["lighting"]["compute"], self.capacity, id(self))
        return self._lighting

    def _lighting_frame(self) -> list[int]:
        lighting = self._lit()
        for number, frame in enumerate(self._now[0]):
            last = self._last.get(number)
            if frame < 0 or not self._temporal[number] or last is not None and last <= frame <= last + 1:
                continue
            if last is None or frame < last:
                self._born = {identity for identity in self._born if identity[0] != number}
            for at in range(0 if last is None or frame < last else last + 1, frame):
                if fed := self._fed(self._gathered(tuple(at if index == number else -1
                                                         for index in range(len(self.effects))))):
                    self.lit.device.scene.run(lighting + fed, [])
        steps = lighting + self._fed(self._now)
        for number, effect in enumerate(self.effects):
            if (probe := effect.source.lighting_probe) is not None:
                probe.cpu(self.lit, number, self._now, self.results)
        self._last.update((number, frame) for number, frame in enumerate(self._now[0]) if frame >= 0)
        return steps

    def _fed(self, gathered: tuple) -> list[int]:
        lights, feeds = gathered[3], gathered[4]
        scene, rule = self.lit.device.scene, self.rule["temporal"]["feedback"]
        scene.write(self.records, lights + bytes(self.capacity - len(lights)))
        scene.write(self.count, struct.pack("<I", len(lights) // self.rule["lighting"]["compute"]["record"]))
        steps = []
        for identity, count, delays, entries in feeds:
            step, indices, constant, layout = self._feed(identity, count)
            scene.write(indices, entries)
            scene.write(constant, bytes(with_words(bytearray(layout.byte_size), layout, {
                **{name: (word,) for name, word in zip(rule["delays"], struct.unpack("<4I", delays))},
                rule["flags"]: (int(identity not in self._born),)})))
            self._born.add(identity)
            steps.append(step)
        return steps

    def _feed(self, identity: tuple, count: int) -> tuple:
        if identity not in self._feeds:
            lit, device, rule = self.lit, self.lit.device, self.rule["temporal"]["feedback"]
            payload, contract = self.programs.get(rule["target"], SystemProgram(rule["pack"], rule["program"]))
            indices, layout = device.scene.buffer(bytes(4 * count), 0, 0), contract.buffer(rule["constant"])
            constant = device.scene.buffer(bytes(layout.byte_size), 0, 0)
            held = {rule["indices"]: indices, rule["results"]: self.results,
                    rule["history"]: device.scene.buffer(bytes(count * rule["entry"]), UNORDERED_ACCESS, 0)}
            tables, visibility = [], SHADER_VISIBILITY["compute"]
            for resource in contract.resources:
                place, name = (resource.bind_point, resource.register_space, resource.bind_count), resource.name
                if resource.register_class == "b" and (name in (rule["constant"], rule["count"]) or lit.gives(name)):
                    block = contract.buffer(name)
                    tables.append((RANGE_CBV, *place, 0, visibility, ((0, constant if name == rule["constant"] else
                                   device.buffer(struct.pack("<I", count), 1) if name == rule["count"] else
                                   device.following((id(self), name, block.byte_size, block.variables),
                                                    partial(lit.engine_block, name, block))),)))
                elif resource.register_class in ("t", "u") and name in held:
                    tables.append((RANGE_SRV if resource.register_class == "t" else RANGE_UAV, *place,
                                   VIEW_DIMENSIONS["buffer"] if resource.register_class == "t" else
                                   _UAV_DIMENSIONS["buffer"], visibility,
                                   ((0, 0, lit.stride(resource, contract), held[name]),)))
                else:
                    raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                        "MaterialPreview", "The effect program {name} binds {resource}, which REasy does not give."),
                        {"name": rule["program"], "resource": name})
            self._feeds[identity] = device.scene.dispatch({
                "compute_shader": payload, "tables": tables, "heap": [],
                "groups": (-(-count // rule["group"]), 1, 1)}), indices, constant, layout
        return self._feeds[identity]


_KEPT_MOST = 256 << 20   # bytes of packed frames an effect phase keeps


def _passes_of(effects: Sequence[SceneLitEffect]) -> tuple:
    """What an EffectDraws adds to the light passes for ``effects``."""
    draws = [draw for effect in effects for frame in effect.source.frames for draw in frame]
    return (tuple(effect.source.key for effect in effects), tuple(effect.temporal for effect in effects),
            any(draw.precalc or draw.lit_target for draw in draws), frozenset(draw.layer for draw in draws),
            any(draw.prepass for draw in draws), any(needs_downsample(effect.source) for effect in effects),
            any(draw.haze and not draw.layer for draw in draws),
            any(any(effect.source.gpu) or any(effect.source.meshes) for effect in effects))


def _baked(draw) -> tuple | None:
    """What a kind's steps take from its first draw, as against what they read each frame; None: made anew."""
    if draw is None or draw.fluid is not None:
        return None
    return (draw.cutouts, draw.material, draw.rows, draw.layer, draw.haze, draw.over, draw.sub, draw.flat, draw.down,
            draw.prepass, len(draw.constant), len(draw.vertex_constant), len(draw.user))


class EffectDraws(EffectPhase, LitFrames, HazeFrames):
    def __init__(self, lit, effects: Sequence[SceneLitEffect], programs, values, refuse: Callable[[str], None]):
        super().__init__(lit, effects, programs, values, refuse)
        rule, number = self.rule, self.number
        self._now: tuple | None = None
        self.capacity = sum(effect.lights for effect in self.effects)
        self._lighting: list[int] | None = None
        self._unlit = False
        self._no_atlas: int | None = None
        self._temporal = [effect.temporal for effect in self.effects]
        self._feeds: dict[tuple, tuple] = {}
        self._born: set[tuple] = set()
        self._last: dict[int, int] = {}
        self._masters: dict[str, object] = {}
        self._fluids: dict[int, list] = {}
        # a played frame draws two or three times and loops; what it packs is kept, see _bytes
        self._kept: OrderedDict = OrderedDict()
        self._kept_bytes = 0
        self._sorted: tuple = (None, {})
        self._keys = [effect.source.key for effect in self.effects]
        self.atlas_starts = {}
        self._atlas = None
        if any(kind.atlas for e in effects for kind in e.kinds):
            from .scene_effect_atlas import ParticleAtlas, capacity
            count = capacity(effects)
            if 0 < count < 65536:
                try:
                    self._atlas = ParticleAtlas(self, count)
                    lit.add_before_scene(self._atlas.steps)
                except MaterialPreviewError as exc:
                    self.refuse(str(exc))
            elif count:
                self.refuse("Per-pixel lighting exceeds the 16-bit particle index range.")
        self._subscene = subscene_target(lit.scene, effects)
        if self._subscene:
            self._clear_subscene = lit.device.scene.clear(*self._subscene[:2])
            lit.add_before_scene(self._subscene_steps)
        elif any(d.layer == "subscene" for e in effects for d in e.firsts.values()):
            self.refuse(f"Missing or unsupported subscene texture {SUBSCENE}")
        lighting_source = next((e.source for e in effects if e.source.indirect is not None), None)
        if lighting_source is not None:
            from .scene_indirect import IndirectLight
            lit.indirect = IndirectLight(lit, lighting_source.indirect, lighting_source.indirect_trace)
        if any(any(e.source.point_lights) for e in effects):
            from .scene_effect_lights import PointLights
            lit.point_lights = PointLights(lit.device, effects, values, refuse)
        if any(any(e.source.radial_draws) for e in effects):
            from .scene_effect_radial import RadialPass
            lit.radial = RadialPass(lit, effects, values, programs, refuse)
        if any(any(e.source.decals) or e.source.decal_ground is not None for e in effects):
            from .scene_effect_decals import DecalDraws
            self._decals = DecalDraws(lit, effects, programs, values, refuse)
        if any(e.source.checkerboard for e in effects):
            from .scene_effect_ground import Checkerboard
            lit.add(self.at, Checkerboard(lit, number).steps, inside=True)
        ground = next((e.source.ground_depth for e in effects if e.source.ground_depth is not None), None)
        if ground is not None:
            from .scene_effect_ground import GroundDepth
            lit.add(self.at, GroundDepth(lit, ground).steps, inside=True)
        solids = tuple(dict.fromkeys(solid for e in effects for solid in e.source.depth_solids))
        if solids:
            from .scene_effect_ground import TriangleDepth
            lit.add(self.at, TriangleDepth(lit, solids).steps, inside=True)
        order = rule["order"]
        lit.colour_copy(number, order["copy"])
        lit.depth_copy(number, order["depth"])
        subs = sorted({sub for *_, sub in rule["subs"]["order"]} | set(rule["flat"]["segments"]))
        self._first = subs[0]
        for sub in subs:
            lit.add(self.at, partial(self._frame, sub), segment=sub, keyed=True)
        layer = rule["mesh"]["precalc"]
        self._layer = number, order["cleared"], layer["format"], layer["scales"][layer["resolution"]]
        self._passes: dict[tuple, list[int] | None] = {}
        self._depths: dict[tuple, list[int] | None] = {}
        if any(draw.precalc or draw.lit_target for effect in self.effects for frame in effect.source.frames
               for draw in frame):
            lit.scaled_target(*self._layer)
            lit.add(self.at, self._precalcs, segment=order["precalc"][1], keyed=True)
        layers = {draw.layer for effect in self.effects for frame in effect.source.frames for draw in frame}
        if "gbuffer" in layers:
            lit.add_start(partial(self._frame, None, "gbuffer"), keyed=True)
        if "solid" in layers:
            lit.add(self.at, lambda: keyed_steps([(True, self._frame(None, "solid"))]), inside=True)
        if "early" in layers:
            lit.add(self.at, lambda: keyed_steps([(True, self._frame(None, "early"))]), inside=True)
        if "under" in layers:
            # DD2 runs the underwater layer before solid blur. Wilds goes
            # straight from subsurface blur into forward, with no solid blur.
            after = next((index - 1 for index, item in enumerate(lit.catalog.passes)
                          if item.role == rule["under"]["before"]), self.at[0])
            lit.add((after, -1), lambda: keyed_steps([(True, self._frame(None, "under"))]))
        if any(draw.prepass for effect in self.effects for frame in effect.source.frames for draw in frame):
            lit.add_prepass(self._prepasses, keyed=True)
        self._down: list[int] = []
        if any(needs_downsample(effect.source) for effect in self.effects):
            self._down_target()
            lit.add(self.at, self._sampled, segment=rule["flat"]["down"]["segment"])
        self._haze: dict = {}
        self._hazing: dict[str, list[int]] = {}
        haze = rule["haze"]
        if any(draw.haze and not draw.layer for effect in self.effects for frame in effect.source.frames
               for draw in frame):
            for part, segment in (("start", haze["before"]), ("composite", haze["segment"])):
                lit.add(self.at, partial(self._hazed, part), segment=segment, keyed=True)
        self._plan = _passes_of(self.effects)

    def retarget(self, effects: Sequence[SceneLitEffect]) -> bool:
        """Draws ``effects`` from now on, if they add the same to the light passes; the steps of a kind stay when its
        buffers hold it and what it takes from its first draw is the same. False when the scene must be made again."""
        effects, old = tuple(effects), self.effects
        if any(any(e.source.decals) or any(e.source.point_lights) or any(e.source.radial_draws)
               for e in (*effects, *old)):
            # Projection materials and point-light buffers own their source timelines.
            return False
        if len(effects) != len(old) or any(
                new.source.game != held.source.game or new.source.rule != held.source.rule
                or new.subscene != held.subscene or new.source.lighting_probe is not held.source.lighting_probe
                or new.source.vertex_probe is not held.source.vertex_probe
                or new.source.depth_solids != held.source.depth_solids
                or new.source.indirect != held.source.indirect
                or new.source.indirect_trace is not held.source.indirect_trace
                or new.source.ground_depth != held.source.ground_depth or new.source.checkerboard != held.source.checkerboard
                for new, held in zip(effects, old)):
            return False
        if sum(effect.lights for effect in effects) > self.capacity or _passes_of(effects) != self._plan:
            return False
        if any(kind.atlas for e in effects for kind in e.kinds):
            from .scene_effect_atlas import capacity
            if self._atlas is None or capacity(effects) > self._atlas.count:
                return False
        stale = set()
        for kind in {*self._steps, *self._passes, *self._depths}:
            given, held, key = effects[kind.number], old[kind.number], kind._replace(number=0)
            sizes, baked = given.kinds.get(key), _baked(given.firsts.get(key))
            if sizes is None or any(new > most for new, most in zip(sizes, held.kinds[key])) or baked is None \
                    or baked != _baked(held.firsts.get(key)) or self._steps.get(kind, True) is None \
                    or self._passes.get(kind, True) is None or self._depths.get(kind, True) is None:
                stale.add(kind)
        for kind in stale:
            for made in (self._steps, self._passes, self._depths):
                made.pop(kind, None)
        if self._atlas:
            self._atlas.forget(stale)
        mine = id(self)
        self.lit.device.unfollow(lambda key: isinstance(key, tuple) and len(key) > 2 and key[0] == mine
                                 and key[1] in stale)
        self.effects, self._keys = effects, [effect.source.key for effect in effects]
        self._temporal = [effect.temporal for effect in effects]
        self._now, self._sorted, self._fluids = None, (None, {}), {}
        # The temporal history is of the frames played before: it plays again from the start, with its feeds anew,
        # whose sizes are the counts they were made for.
        self._last, self._born, self._feeds = {}, set(), {}
        self._kept.clear()
        self._kept_bytes = 0
        return True

    def _current(self) -> dict[tuple, object]:
        held = self.values.now   # called once a buffer each draw, so kept lean
        now = (held.get(self._keys[0], -1),) if len(self._keys) == 1 else tuple(held.get(key, -1) for key in self._keys)
        if self._now is None or self._now[0] != now:
            self._now = self._gathered(now)
        return self._now[1]

    def _gathered(self, now: tuple) -> tuple:
        frames = [effect.source.frames for effect in self.effects]
        drawn = {kind: draw for number, frame in enumerate(now) for kind, draw in kinds_of(
            frames[number][frame] if 0 <= frame < len(frames[number]) else (), number).items()}
        starts = dict(zip(drawn, np.cumsum([0, *(len(draw.lights) // self.rule["lighting"]["compute"]["record"]
                                                 for draw in drawn.values())]).tolist()))
        if self._atlas:
            self.atlas_starts, offset = {}, 0
            for kind, draw in drawn.items():
                if kind.atlas:
                    self.atlas_starts[kind] = offset
                    offset += len(draw.atlas_records) // 48
        feeds = [((kind.number, draw.temporal[0]), draw.temporal[1], draw.temporal[3],
                  ribbon_indices(draw.temporal, starts[kind]) if draw.indices else
                  light_indices(draw.instances, draw.temporal, starts[kind], self.rule["stride"]))
                 for kind, draw in drawn.items() if draw.temporal is not None]
        return now, drawn, starts, b"".join(draw.lights for draw in drawn.values()), feeds

    def _frame(self, sub: int | None, layer: str = "") -> list[tuple[int, list[int]]]:
        self._sized()
        if layer != "subscene":
            self._flowed()
        made = []
        for kind, draw in self._current().items():
            if draw.layer != layer:
                continue
            if kind not in self._steps:
                try:
                    self._steps[kind] = self._made(kind)
                except MaterialPreviewError as exc:
                    self._steps[kind] = None
                    self.refuse(str(exc))
            if sub in (None, draw.sub) and self._passes.get(kind, ()) is not None:
                self._sample_vertices(kind[0], draw, self._steps[kind] or ())
                made.append((draw, self._steps[kind] or []))
        drawn = [draw for draw, _ in made]
        steps = [(flat_priority(self.rule, draw) if draw.flat else priority, held) for draw, priority, (_, held)
                 in zip(drawn, self._priorities(drawn), made)]
        held = {draw.layer for draw in self._now[1].values()}
        first = next((name for name in ("under", "solid", "early") if name in held), "")
        if self._unlit:
            # Without the particle lighting pass the lit draws would read lighting that was never written: they
            # are left out, and the effect's other draws still show.
            return [step for step, draw in zip(steps, drawn) if not draw.lights]
        if (layer == first if first else sub == self._first and not layer) and self._now[3] and any(
                self._steps.get(kind, True) for kind, draw in self._now[1].items() if draw.layer != "gbuffer"):
            try:
                steps.insert(0, (-1, self._lighting_frame()))
            except MaterialPreviewError as exc:
                self._unlit = True
                self.refuse(str(exc))
                return [step for step, draw in zip(steps, drawn) if not draw.lights]
        return steps

    def _subscene_steps(self) -> list[int]:
        # Always clear, including after seeking backwards to a producer's delay.
        steps = self._frame(None, "subscene")
        return [self._clear_subscene, *keyed_steps([(True, steps)])]

    def _camera(self) -> tuple:
        camera = self.lit.scene.camera
        return (np.asarray(camera.view, np.float32).tobytes(), float(camera.near), float(camera.far),
                bool(camera.orthographic))

    def _priorities(self, draws: list, precalc: str = "") -> list[int]:
        """sort_priorities of ``draws``, once a frame and view; precalc ones sort as if unbiased and behind."""
        stamp = (self._now[0], self._camera())
        if self._sorted[0] != stamp:
            self._sorted = stamp, {}
        key = (precalc, *map(id, draws))
        held = self._sorted[1].get(key)
        if held is None:
            shown = [replace(draw, bias=0.0, front=False) for draw in draws] if precalc else draws
            held = self._sorted[1][key] = sort_priorities(self.rule, self.lit.scene.camera, shown)
        return held

    def _sized(self) -> None:
        if self._size != tuple(self.lit.scene.size):
            self._size, self._steps, self._passes = tuple(self.lit.scene.size), {}, {}
            self._depths, self._down, self._haze, self._hazing = {}, [], {}, {}

    def _precalcs(self) -> list[tuple[int, list[int]]]:
        self._sized()
        self._flowed()
        made = [(draw, self._precalc(kind)) for kind, draw in self._current().items() if draw.precalc]
        return list(zip(self._priorities([draw for draw, _ in made], "precalc"), [steps for _, steps in made]))

    def _dissolver(self) -> bytes:
        held = self.rule["dissolve"]
        tex = parse_tex_bytes(self.lit.scene.load_file(held["texture"]))
        width, height = np.float32(tex.header.width), np.float32(tex.header.height)
        return struct.pack("<4f", width * np.float32(held["scale"]), height, np.float32(1) / width,
                           np.float32(1) / height)

    def _prepasses(self) -> list[tuple[int, list[int]]]:
        self._sized()
        made = [(draw, self._prepass(kind)) for kind, draw in self._current().items() if draw.prepass]
        return list(zip(self._priorities([draw for draw, _ in made]), [steps for _, steps in made]))

    def _prepass(self, kind: tuple) -> list[int]:
        if kind not in self._depths:
            try:
                self._depths[kind] = self._made(kind, prepass=True)
            except MaterialPreviewError as exc:
                self._depths[kind] = self._passes[kind] = None
                self.refuse(str(exc))
        return self._depths[kind] or []

    def _precalc(self, kind: tuple) -> list[int]:
        if kind not in self._passes:
            try:
                self._passes[kind] = self._made(kind, True)
            except MaterialPreviewError as exc:
                self._passes[kind] = None
                self.refuse(str(exc))
        return self._passes[kind] or []

    def _flowed(self) -> None:
        for kind, draw in self._current().items():
            if draw.fluid is not None and (isinstance(draw.fluid[0], FluidRecord)
                                           or draw.fluid[1] and isinstance(draw.fluid[0], ParticleGrid)):
                self._fluid(kind.number, draw)

    def _fluid(self, number: int, draw) -> FluidRun:
        record, count, _made = draw.fluid
        game = self.effects[number].source.game
        if id(record) not in self._fluids:
            device = Device(game, self.effects[number].source.resolve, resident=self.lit.device)
            def engine(name, layout, clock):
                return self.lit.engine_block(name, layout, clock_words(clock, name, layout))
            run = ParticleGridRun(record, device, engine) if isinstance(record, ParticleGrid) else FluidRun(
                self.lit.device.scene, MotionPrograms(game, device.load), record.rules, record.args,
                partial(self._viewed, device), engine)
            self._fluids[id(record)] = [run, 0, None, record]
        held = self._fluids[id(record)]
        run, done, clock = held[:3]
        if clock is None or count < done:
            run.restart()
            clock, done = FrameClock(frame_clock_catalog_for(mmtr_profile_for_game(game))), 0
        for inputs in record.inputs[done:count]:
            clock.step(record.rules["frame"])
            run.update(inputs, clock)
        if run.steps:
            run.flush()
        held[1:3] = count, clock
        return run

    def _viewed(self, device: Device, path: str) -> tuple | None:
        held = device.texture(path)
        return None if held is None else (held[0], self.lit.device.read(TEXTURE_2D, (
            0, held[0], *held[1][:2], 1, 1, held[2]))[2], held[1][:2])

    def _layer_size(self) -> tuple[int, int]:
        return int(self.lit.scene.size[0] * self._layer[3]), int(self.lit.scene.size[1] * self._layer[3])

    def _bytes(self, kind: tuple, part: str, size: int, cell: list) -> bytes:
        # ``cell`` is this buffer's last frame, view and bytes. The same frame and view give the same bytes
        # object, which Resident.refresh does not write again; across frames the sorted and light-indexed data is
        # kept, so a looping play packs each frame once.
        drawn = self._current()
        if cell and cell[0] is self._now and (cell[1] is None or cell[1] == self._camera()):
            return cell[2]
        draw, strip = drawn.get(kind), kind.stride
        sorting = draw is not None and bool(draw.sorting) and part == ("indices" if strip else "instances")
        cell[:] = self._now, self._camera() if sorting else None, self._packing(kind, part, size, draw, sorting)
        return cell[2]

    def _packing(self, kind: tuple, part: str, size: int, draw, sorting: bool) -> bytes:
        strip = kind.stride
        if part == "arguments":
            return bytes(size) if draw is None else struct.pack("<5I", len(draw.indices) // 2, 1, 0, 0, 0) if strip \
                else struct.pack("<4I", draw.vertices, len(draw.instances) // (
                    self.rule["flat"]["stride"] if draw.flat else self.rule["stride"]), 0, 0)
        if draw is None:
            return bytes(size)
        if not sorting and not (part == "instances" and (draw.lights or kind.atlas)):
            data = getattr(draw, part)
        else:
            key = (kind, part, self._now[0], self._camera() if sorting else None)
            data = self._kept.get(key)
            if data is None:
                data = ordered(draw, part, self.rule, self.lit.scene.camera.view) if sorting else getattr(draw, part)
                if part == "instances" and data and (draw.lights or kind.atlas):
                    held = np.frombuffer(data, np.uint32).reshape(-1, (strip or self.rule["stride"]) // 4).copy()
                    if kind.atlas and kind not in self.atlas_starts:
                        held[:, 6] &= 0xFFFF0000
                    else:
                        start = self.atlas_starts[kind] if kind.atlas else self._now[2][kind]
                        held[:, 6] = held[:, 6] & 0xFFFF0000 | held[:, 6] + start & 0xFFFF
                    data = held.tobytes()
                self._keep(key, data)
            else:
                self._kept.move_to_end(key)
        return data + bytes(size - len(data))

    def _keep(self, key: tuple, data: bytes) -> None:
        self._kept[key] = data
        self._kept_bytes += len(data)
        while self._kept_bytes > _KEPT_MOST and len(self._kept) > 1:
            self._kept_bytes -= len(self._kept.popitem(last=False)[1])

    def _made(self, kind: tuple, precalc: bool = False, prepass: bool = False, atlas: bool = False) -> list[int]:
        lit, rule, device = self.lit, self.rule, self.lit.device
        number, _track, pack, shown, textures, drawn, _lit, strip, material, producer, _seen = kind
        draw = self._current()[kind]
        hashed = producer if atlas else draw.prepass if prepass else drawn if precalc else shown
        textures, surface = dict(textures), self.effects[number].materials.get((draw.material, draw.rows))
        if material and surface is None:
            raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                "MaterialPreview", "The effect material {path} was not found."), {"path": draw.material})
        if material:
            textures = {texture.texture_type: texture.texture_path for texture in surface.textures} | textures
            pack = surface.mmtr_path
        document = master_document(lit, self._masters, pack) if material else None
        names = {murmur3_hash_ascii(name): name for name in (
            document.sdf.targets[lit.scene.shader_target].program_indices if material else
            program_names(self.programs.document(pack).targets[rule["target"]]))}
        if hashed not in names:
            raise MaterialPreviewError(QT_TRANSLATE_NOOP(
                "MaterialPreview", "The game's shader file {path} has no program of hash {hash}."),
                {"path": pack, "hash": hashed})
        program, contracts = master_program(document, lit.scene.shader_target, names[hashed], pack) if material else \
            self.programs.graphics(rule["target"], SystemProgram(pack, names[hashed]))
        instances, columns, indices = self.effects[number].kinds[kind._replace(number=0)]
        buffers = {part: (device.following((id(self), kind, part), partial(self._bytes, kind, part, size, [])), size)
                   for part, size in (("instances", instances), ("columns", columns), ("indices", indices),
                                      ("arguments", 20 if strip else 16),
                                      ("constant", 0 if draw.flat else len(draw.constant)),
                                      ("vertex_constant", len(draw.vertex_constant)), ("user", len(draw.user)))
                   if size}
        before: list[int] = []
        tables = self._tables(kind, names[hashed], contracts, buffers, before, textures, precalc)
        hazed = not (prepass or precalc or draw.layer) and draw.haze
        if atlas:
            targets = [self._atlas.target]
        elif draw.layer == "subscene":
            targets = [self._subscene[:2]]
        elif prepass:
            targets = []
        elif precalc:
            targets = [lit.scaled_target(*self._layer)]
        elif hazed:
            targets = [self._hazes()["target"]]
        elif draw.layer == "gbuffer":
            targets = lit.scene.gbuffer_targets()
        elif draw.layer == "solid":
            # A phase can name a format without making its optional target.
            # Give those slots a private surface just as mesh effects do.
            given = lit.phase_targets(self.number)
            targets = given[:next((i for i, (form, _) in enumerate(given) if not form), len(given))]
            if any(target is None for _, target in targets):
                temporary = lit.scene.scratch(form for form, _ in targets)
                targets = [temporary[i] if target is None else (form, target)
                           for i, (form, target) in enumerate(targets)]
        else:
            given, spare = lit.phase_targets(self.number), lit.scene.scratch(self.forms)
            targets = [given[i] if i < len(given) and given[i][0] == form and given[i][1] is not None else spare[i]
                       for i, form in enumerate(self.forms)]
        strips = rule["ribbons"]
        job = {"vertex_shader": bytes(program.shader("vertex").payload),
               "pixel_shader": bytes(program.shader("pixel").payload),
               "vertex_buffers": [(buffers["instances"][0],
                                   strip or (rule["flat"]["stride"] if draw.flat else rule["stride"]))],
               "elements": input_elements(program), "indices": None, "indirect": (buffers["arguments"][0], 0),
               "tables": tables, "heap": [], **program_states(program, len(targets), 0)}
        if strip:
            job |= {"indices": buffers["indices"][0], "index_format": strips["index_format"],
                    "strip_cut": strips["strip_cut"]}
        if atlas:
            return [*before, *lit.scene.target_steps(job, targets, self._atlas.size)]
        if draw.layer == "subscene":
            return [*before, *lit.scene.target_steps(job, targets, self._subscene[2])]
        if precalc:
            return [*before, *lit.scene.target_steps(job, targets, self._layer_size())]
        if hazed:
            return [*before, *lit.scene.target_steps(job, targets, tuple(map(int, self._haze_sizes()[2])),
                                                     self._hazes()["depth"][1], rule["haze"]["depth"])]
        order = rule["order"]
        depth = lit.depth_copy(self.number, order["depth"]) if not (draw.layer or material) and (
            draw.over or order["over"][0] <= draw.sub <= order["over"][1]) else None
        if prepass:
            return [*before, *lit.scene.drawn_steps(program, job, targets, depth)]
        return [*before, *self._draw_steps(number, "particles", program, job, targets, depth)]

    def _flat(self, kind: tuple, layout) -> bytes:
        draw, held = self._current().get(kind), self.rule["flat"]["stretch"]
        if draw is None:
            return bytes(layout.byte_size)
        at = next(variable.byte_offset for variable in layout.variables if variable.name == held["scale"])
        return bytes(with_words(bytearray(draw.constant), layout, {held["member"]: flat_stretch(
            held, self.lit.scene.size, np.frombuffer(draw.constant, np.float32, 1, at)[0])}))

    def _sampled(self) -> list[int]:
        self._sized()
        if not self._down:
            self._down = self._down_sample()
        return self._down

    def _down_sample(self) -> list[int]:
        lit, held = self.lit, self.rule["flat"]["down"]
        size = np.float32(lit.scene.size) * np.float32(held["scale"])
        words = held["words"] | {held["size"]: np.concatenate([size, np.float32(1) / size]).view(np.uint32)}
        return self._screen_steps(held, held["program"], words, defaultdict(lambda: lit.phase_targets(self.number)[0]),
                                  [self._down_target()], tuple(int(side * held["scale"]) for side in lit.scene.size))

    def _screen_steps(self, held: Mapping, name: str, words: Mapping, reads: Mapping[str, tuple],
                      targets: Sequence[tuple[int, int]], size: tuple[int, int], depth: int | None = None,
                      depth_format: int | None = None) -> list[int]:
        lit, device = self.lit, self.lit.device
        program, contracts = self.programs.graphics(held["target"], SystemProgram(held["pack"], name))
        tables = []
        for stage, contract in contracts.items():
            visibility = SHADER_VISIBILITY[stage]
            for resource in contract.resources:
                place = (resource.bind_point, resource.register_space, resource.bind_count)
                if resource.register_class == "s":
                    tables.append((RANGE_SAMPLER, *place, 0, visibility,
                                   ((0, *lit.samplers.states[resource.name].descriptor()),)))
                elif resource.register_class == "b":
                    layout = contract.buffer(resource.name)
                    tables.append((RANGE_CBV, *place, 0, visibility, ((0, device.buffer(bytes(with_words(
                        bytearray(layout.byte_size), layout, words)), 1)),)))
                else:
                    tables.append((RANGE_SRV, *place, VIEW_DIMENSIONS[resource.dimension], visibility,
                                   ((0, *reads[resource.name]),)))
        points = np.array(held["triangle"], np.float32)
        job = {"vertex_shader": bytes(program.shader("vertex").payload),
               "pixel_shader": bytes(program.shader("pixel").payload),
               "vertex_buffers": [(device.buffer(points.tobytes()), points[0].nbytes)],
               "elements": input_elements(program), "indices": None, "draw": (len(points), 1, 0, 0, 0),
               "tables": tables, "heap": [], **program_states(program, len(targets), 0)}
        return lit.scene.target_steps(job, targets, size, depth, depth_format)

    def _tables(self, kind: Kind, name: str, contracts: Mapping, buffers: dict, before: list[int],
                textures: Mapping[str, str], precalc: bool = False) -> list:
        draw = self._current()[kind]
        made = {} if draw.fluid is None else dict(draw.fluid[2])
        return self._bound(name, contracts, self.rule["bindings"], partial(self._buffer, kind, buffers, precalc),
                           partial(self._texture, kind, draw, buffers, before, textures, made), self._events)

    def _buffer(self, kind: Kind, buffers: dict, precalc: bool, resource, bound, layout) -> int | None:
        lit, rule, device = self.lit, self.rule, self.lit.device
        if resource.name == "ParticleLightingTexAtlasCB" and self._atlas and self._atlas.applies(kind):
            return self._atlas.constant
        if bound in buffers and buffers[bound][1] == layout.byte_size:
            return buffers[bound][0]
        if bound == "words":
            return device.buffer(bytes(with_words(bytearray(layout.byte_size), layout,
                                                  rule["words"][resource.name])), 1)
        if bound == "zero":
            return device.buffer(bytes(layout.byte_size), 1)
        if bound == "dissolve":
            return device.buffer(self._dissolver(), 1)
        if bound == "flat":
            return device.following((id(self), kind, resource.name), partial(self._flat, kind, layout))
        if bound == "target":
            target = rule["flat"]["target"]
            return device.buffer(bytes(with_words(bytearray(layout.byte_size), layout, target["words"] | (
                sized_words([target["size"]], lit.scene.size)))), 1)
        if bound == "sky" or bound is None and lit.gives(resource.name):
            subscene = self._current()[kind].layer == "subscene"
            sized = rule["mesh"]["precalc"]["sized"].get(resource.name) if precalc or subscene else None
            given = sized_words(sized, self._subscene[2] if subscene else self._layer_size())
            return device.following(
                (id(self), resource.name, layout.byte_size, layout.variables, *given.items()),
                partial(lit.engine_block, resource.name, layout, given))
        return None

    def _texture(self, kind: Kind, draw, buffers: dict, before: list[int], textures: Mapping[str, str],
                 made: Mapping[str, str], stage: str, resource, contract, bound):
        lit, rule, device, name = self.lit, self.rule, self.lit.device, resource.name
        if self._atlas and self._atlas.applies(kind):
            if name == "ParticleInfo":
                return 0, 0, lit.stride(resource, contract), self._atlas.info
            if name == "LightIndexBuffer":
                return 0, 0, 0, self._atlas.indices
            if name == "ParticleLightingTex":
                return 0, *self._atlas.filtered
        if bound in ("columns", "user"):
            return (0, 0, lit.stride(resource, contract), buffers[bound][0]) if bound in buffers else None
        if bound == "cutouts":
            return (0, 0, lit.stride(resource, contract), device.buffer(draw.cutouts)) if draw.cutouts else None
        if bound == "lighting":
            self._lit()
            return 0, 0, lit.stride(resource, contract), self.results
        if bound == "scene":
            return 0, *lit.colour_copy(self.number, rule["order"]["copy"])
        if bound == "intermediate":
            return (0, *lit.scaled_target(*self._layer)) if kind.lit_target else self._entry(
                stage, resource, contract, before, Source("file", rule["mesh"]["precalc"]["white"]))
        if bound in ("engine", "catalog") and (read := engine_read(lit, bound, name)):
            return self._entry(stage, resource, contract, before, read)
        if name == rule["haze"]["read"] and draw.haze and not draw.layer:
            return 0, *self._hazes()["read"]
        if draw.layer == "subscene" and bound == "depth":
            # The main scene has not been drawn. Use reverse-Z far depth for the source camera.
            size = self._subscene[2]
            return 0, DXGI_FORMAT_R32_FLOAT, device.zeros(DXGI_FORMAT_R32_FLOAT, size, 0, size[0] * size[1] * 4)
        if bound == "depth" or name in textures:
            return self._entry(stage, resource, contract, before,
                               Source("file", textures[name]) if name in textures else Source("depth"))
        if made.get(name) == "ramp":
            held = draw.fluid[0].rules["ramp"]
            return device.read(TEXTURE_2D, (0, held["format"], held["width"], 1, 1, 1, draw.fluid[0].ramp))
        if made.get(name) == "zero":
            form, width, height, texel = draw.fluid[0].zero
            return 0, form, device.zeros(form, (width, height), 0, width * height * texel)
        if name in made:
            return 0, *self._fluids[id(draw.fluid[0])][0].textures[made[name]]
        if bound == "sky":
            return lit.sky_entry(name)
        if bound == "dissolve":
            return self._entry(stage, resource, contract, before, Source("file", rule["dissolve"]["texture"]))
        if bound == "down":
            return 0, *self._down_target()
        if bound == "unlit":
            return 0, 0, lit.stride(resource, contract), self._unlit_indices()
        return None if bound == "none" else UNGIVEN

    def _unlit_indices(self) -> int:
        """A light index of none (all bits set) for every index a draw's vertices name: a particle lighting atlas
        read through it is skipped, and the particle is lit at full strength, as when no lighting is drawn."""
        if self._no_atlas is None:
            count = self.capacity // self.rule["lighting"]["compute"]["record"] + 1
            if self._atlas:
                count = max(count, self._atlas.count)
            self._no_atlas = self.lit.device.buffer(b"\xff" * 4 * count)
        return self._no_atlas


__all__ = ["UNGIVEN", "EffectDraws", "EffectPhase", "Kind", "LitFrames", "SceneEffectSource", "SceneLitEffect",
           "engine_read", "gather_effects", "kinds_of", "lighting_dispatch", "sized_words", "subscene_target"]
