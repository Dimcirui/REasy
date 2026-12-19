"""See docs/internals/efx-motion.md, GPU particles."""

from __future__ import annotations

import functools
import math
import struct
import threading

import numpy as np

lazy from file_handlers.engine_math import crt
lazy from file_handlers.mmtr.engine_buffers import camera_key, laid_out, scene_values
lazy from file_handlers.mmtr.material_preview import (
    _RASTERIZER, _TRIANGLE_LIST, _UNBLENDED, RANGE_CBV, RANGE_SAMPLER, RANGE_SRV, RANGE_UAV, SHADER_VISIBILITY,
    VIEW_DIMENSIONS, _UAV_DIMENSIONS)
lazy from file_handlers.mmtr.pretransform import SystemProgram
lazy from file_handlers.mmtr.pretransform_passes import SystemPrograms
lazy from file_handlers.mmtr.profiles.base import mmtr_profile_for_game
lazy from file_handlers.mmtr.resident import BUFFER, DEPTH_STENCIL, RENDER_TARGET, UNORDERED_ACCESS, Resident
lazy from file_handlers.mmtr.sampler_states import sampler_catalog_for
lazy from file_handlers.sdf.hlsl import compile_hlsl_source
lazy from file_handlers.tex.dxgi import DXGI_FORMAT_R32_UINT, DXGI_FORMAT_R32G32B32_FLOAT, DXGI_FORMAT_R32G32B32A32_FLOAT
lazy from file_handlers.tex.tex_file import TexFile
lazy from utils.resource_file_utils import resource_version_from_path

from ..playback.generator import truncated
lazy from . import hqss, stable_slots, vortexel, vortexel_pairs
from .capture import mesh_worlds, transformed_box
lazy from .listening import Listening

MASK, CHUNK = 0xFFFFFFFF, 64
READBACK_BUDGET = 32 * 1024 * 1024
WORLD_DEPTH = {"vs_5_0": "cbuffer View : register(b0) { row_major float4x4 view_projection; };\n"
                         "float4 main(float3 position : POSITION) : SV_Position\n"
                         "{ return mul(float4(position, 1.0), view_projection); }\n",
               "ps_5_0": "float main(float4 position : SV_Position) : SV_Target { return position.z; }\n"}
NEAREST = (1, 1, 5, 0, 0xFF, 0xFF, (1, 1, 1, 8), (1, 1, 1, 8), 0)
DRAWS: dict[tuple, list[int]] = {}
DRAWING = threading.Lock()


@functools.cache
def world_program(target: str, surface: int | None = None, objects: bool = False) -> bytes:
    code = WORLD_DEPTH[target]
    if objects:
        code = hqss.shader(surface)
    elif surface is not None:
        code = ("void main(float4 position : SV_Position, out float depth : SV_Target0, "
                "out uint2 stencil : SV_Target1) "
                f"{{ depth = position.z; stencil = uint2(0, {int(surface) << 5}u); }}")
    return bytes(compile_hlsl_source(code, entry_point="main", target=target))


def drawn(rule: dict) -> int:
    (a, b, c, d), wide = rule["turns"], (1 << 64) - 1

    def rol(value: int, by: int) -> int:
        return (value << by | value >> 64 - by) & wide
    with DRAWING:
        low, high = held = DRAWS.setdefault((*rule["turns"], *rule["state"]), list(rule["state"]))
        value, high = (rol(low + high & wide, a) + low) & MASK, high ^ low
        held[:] = rol(low, b) ^ high ^ high << c & wide, rol(high, d)
    return value


def resolved(resolve, path: str) -> bytes | None:
    found = resolve(path)
    return None if found is None else found[1]


class Device:
    def __init__(self, game: str, resolve, resident=None):
        self.game, self.resolve, self.resident, self.textures, self.files = game, resolve, resident, {}, {}
        self.palettes = {}

    @functools.cached_property
    def made(self) -> tuple:
        return self.resident or Resident(True), Programs(self.game, functools.partial(resolved, self.resolve)), {}

    def file(self, path: str) -> tuple[str, bytes] | None:
        if path not in self.files:
            self.files[path] = self.resolve(path)
        return self.files[path]

    def load(self, path: str) -> bytes | None:
        return resolved(self.file, path)

    def texture(self, path: str) -> tuple | None:
        if path not in self.textures:
            found, read = self.file(path), TexFile()
            version = None if found is None else resource_version_from_path(found[0], "tex")
            self.textures[path] = (read.header.format, (read.header.width, read.header.height, read.header.depth),
                                   read.read_mip_level(0)) if version is not None and read.read(found[1], version) \
                else None
        return self.textures[path]

    def size(self, path: str) -> tuple[int, int]:
        held = self.texture(path)
        return (0, 0) if held is None else held[1][:2]

    def missing(self, packed) -> list[str]:
        rules = packed.rules["device"]
        needed = [rules["pack"], *(spec["pack"] for name, spec in (rules["ribbons"] | rules["meshes"]).items()
                                   if name in packed.fields)] + [
            rules[name]["pack"] for name in ("terrain", "depth", "screen") if rules[name]["item"] in packed.fields] + [
            rules["contour"]["skinning"]["pack"]] * (rules["contour"]["item"] in packed.fields)
        if packed.field is not None:
            spec, path = rules["fields"][packed.field[0]], packed.field[1]
            needed += [spec["pack"], spec["default"], *[path] * ("texture" in spec)]
        needed += [spec["pack"] for name, spec in rules.get("coprocessors", {}).items() if name in packed.fields]
        for kind in ("trigger", "listener"):
            if (spec := rules.get(kind)) and spec["item"] in packed.fields:
                needed.append(spec["pack"])
        return [*packed.unfound, *(path for path in dict.fromkeys(needed) if self.file(path) is None)]

    def run(self, packed, shots: bool = True) -> Run:
        rules = packed.rules["device"]
        resident, programs, views = self.made

        def view(path):
            if path not in views:
                form, size, texels = self.texture(path)
                views[path] = form, resident.texture(form, size, 0, texels)
            return views[path]
        aligned = -(-packed.capacity // rules["group"]) * rules["group"]
        extend, particles = packed.extension(aligned)
        skipped = {name for name, items in rules["gated"].items() if not set(items) & set(packed.fields)}
        field = None
        if packed.field is not None:
            spec, path = rules["fields"][packed.field[0]], packed.field[1]
            held = {name: view(spec["default"]) for name in spec["globals"]}
            field = spec | {"views": held | ({spec["texture"]: view(path)} if "texture" in spec else {})}
        rule = rules["collider"]
        collider = rule["programs"][packed.fields[rule["item"]][rule["by"]]] if rule["item"] in packed.fields else None
        rule, height, owner = rules["terrain"], packed.world, packed.rules["field"]["item"]
        terrain = (rule["pack"], height)
        if rule["item"] in packed.fields and height is not None and terrain not in views:
            words = bytearray(rule["size"])
            for at, value in [*rule["words"], [rule["height"], height]]:
                struct.pack_into("<f", words, at, value)
            views[terrain] = {rule["constants"]: resident.scene.buffer(bytes(words), 0, 1)} | {
                name: (form, resident.texture(form, (1, 1), 0, struct.pack(f"<{len(texel)}f", *texel)))
                for name, form, texel in rule["textures"]}
            if rule["sectors"]:
                name, size = rule["sectors"]
                views[terrain][name] = resident.scene.buffer(bytes(size), 0, 0)
            for name, dimension in rule.get("zero_pages", {}).items():
                page = resident.scene.texture(DXGI_FORMAT_R32_UINT, 1, 1, 1, 1, VIEW_DIMENSIONS[dimension], 0, bytes(4))
                views[terrain][name] = (DXGI_FORMAT_R32_UINT, page)
        coprocessors = []
        for name in packed.fields:
            if name == owner and field is not None:
                coprocessors.append(field)
            elif name == rule["item"]:
                coprocessors.append({"programs": rule["programs"][height is not None], "pack": rule["pack"],
                                     "views": {} if height is None else views[terrain]})
            elif name in rules.get("coprocessors", {}):
                spec = rules["coprocessors"][name]
                if spec.get("vortexel"):
                    pair = vortexel.programs(name, packed.fields)
                    pairs = None
                    if (name == vortexel.RIGID and packed.fields[name].get("interactParticle")
                            and 1 < packed.capacity <= vortexel_pairs.MAX_PARTICLES
                            and all(self.file(p) is not None for p in (vortexel_pairs.TREE, vortexel_pairs.PHYSICS))):
                        pairs = vortexel_pairs.Pairs(resident.scene, packed.capacity, spec["pack"],
                                                     vortexel.SHAPES[packed.fields[name]["shape"]],
                                                     packed.particle_ranges()[name][0] if rules.get("stable_slots") else None)
                    coprocessors.append({"programs": pair, "pack": spec["pack"], "vortexel": True,
                                         "pairs": pairs,
                                         "views": vortexel.bindings(resident, height)})
                    continue
                pair = next((pair for key, pair in spec.get("overrides", {}).items() if key in packed.fields),
                            spec["programs"])
                coprocessors.append({"programs": pair, "pack": spec["pack"], "views": {}})
        rule = rules["depth"]
        program = rule["programs"][packed.fields[rule["item"]][rule["by"]]] if rule["item"] in packed.fields else None
        depth = None if program is None or packed.view is None else (program, self.seen(rule, program, packed))

        def sized(spec: dict, fields: dict) -> dict:
            return {**spec, "fields": fields, "sizes": {
                name: -(-math.prod(fields[count] for count in counts) * (aligned if scaled else 1)
                        // rules["group"]) * rules["group"] * size
                for name, (counts, size, scaled) in spec["buffers"].items()} | {
                name: -(-len(fields[key]) // rules["group"]) * rules["group"] for name, key in spec["data"].items()
                if name not in spec["buffers"]}}
        ribbon = next((sized(spec, packed.fields[kind]) | {"count": packed.fields[kind][spec["per"]]}
                       for kind, spec in rules["ribbons"].items() if kind in packed.fields), None)
        mesh = next((sized(spec, packed.fields[kind]) for kind, spec in rules["meshes"].items()
                     if kind in packed.fields), None)
        rule = rules["screen"]
        screen = rule | {"mask": packed.fields[rule["item"]][rule["by"]]} if rule["item"] in packed.fields else None
        wind = None if packed.wind is None else WindBindings(resident, packed.wind)
        limit = None
        if (trigger := rules.get("trigger")) and trigger["item"] in packed.fields:
            limit = packed.fields[trigger["item"]][trigger["limit"]] & MASK
        return Run(resident.scene, programs, rules, packed.capacity, extend, particles, packed.unified,
                   skipped, field, collider, shots, ribbon, mesh, coprocessors, depth, self.contour(packed, view),
                   screen, wind, limit)

    def node(self, chain) -> NodeRun:
        return NodeRun(self.made[0].scene, self.made[1], chain)

    def contour(self, packed, view) -> dict | None:
        held, rule = packed.contoured, packed.rules["device"]["contour"]
        if held is None:
            return None
        fields = packed.fields[rule["item"]]
        pick = {"MeshContourEmissionMaskUVs": fields[rule["sets"][1]] & 1,
                "MeshContourSampleColorUVs": fields[rule["sets"][0]] & 1,
                "TriangleAreas": fields[rule["geometry"]["item"]] & 1}
        maps = {rule["map"]: view(fields[rule["mask"][1]])} if held.masked else {}
        if fields[rule["colour"]]:
            maps[rule["color_map"]] = view(fields[rule["colour"]])
        return {"emit": held.emit, "mesh": held.mesh, "rule": rule,
                "follow": bool(rule.get("follow") and fields[rule["follow"]]),
                "areas": held.areas(fields) if pick["TriangleAreas"] else 0,
                "views": {name: store if isinstance(store, str) else store[pick[name]]
                          for name, store in rule["views"].items()},
                "maps": maps}

    def seen(self, rule: dict, program: str, packed) -> dict:
        resident, programs, views = self.made
        camera, scene = packed.view, resident.scene
        surface = rule.get("surface")
        objects = program.endswith("HQSS")
        key = (rule["item"], packed.world, packed.solid, camera_key(camera), surface, objects)
        if key in views:
            return views[key]
        (name, form, depth_form), (stencil, stencil_form, texel) = rule["depth"], rule["stencil"]
        values, (width, height), far = scene_values(camera), camera.size, camera.far
        view = np.asarray(camera.view, np.float64).reshape(3, 4)
        x, _, z = -view[:, :3].T @ view[:, 3]
        corners = [np.frombuffer(packed.solid.corners(), np.float32).reshape(-1, 3)] if packed.solid else []
        if packed.world is not None:
            (a, b), (c, d), h = (x - far, x + far), (z - far, z + far), packed.world
            plane = np.array([[a, h, c], [b, h, c], [b, h, d], [a, h, c], [b, h, d], [a, h, d]], np.float32)
            corners.append(plane[::-1] if objects else plane)
        target = resident.texture(form, (width, height), RENDER_TARGET)
        targets = [(form, target)]
        steps = [scene.clear(form, target)]
        if surface is not None:
            ids = resident.texture(stencil_form, (width, height), RENDER_TARGET)
            targets.append((stencil_form, ids))
            steps.append(scene.clear(stencil_form, ids))
        else:
            ids = resident.zeros(stencil_form, (width, height), 0, width * height * texel)
        extra = {}
        if objects:
            texture = resident.texture(hqss.OBJECT_FORMAT, (width, height), RENDER_TARGET)
            targets.append((hqss.OBJECT_FORMAT, texture))
            steps.append(scene.clear(hqss.OBJECT_FORMAT, texture))
            extra["ObjectIDTex"] = (hqss.OBJECT_FORMAT, texture)
        whole = np.concatenate(corners) if corners else np.empty((0, 3), np.float32)
        if objects:
            extra |= hqss.bindings(resident, whole)
        if corners:
            zbuffer = resident.texture(depth_form, (width, height), DEPTH_STENCIL)
            placed = scene.buffer(np.asarray(values["viewProjMat"], np.float32).tobytes(), 0, 1)
            steps += [scene.clear(depth_form, zbuffer), scene.draw({
                "vertex_shader": world_program("vs_5_0"), "pixel_shader": world_program("ps_5_0", surface, objects),
                "vertex_buffers": [(scene.buffer(whole.tobytes(), 0, 1), 12)],
                "elements": [("POSITION", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 0, 0, 0)], "indices": None,
                "index_format": DXGI_FORMAT_R32_UINT, "topology": _TRIANGLE_LIST, "draw": (len(whole), 1, 0, 0, 0),
                "rasterizer": _RASTERIZER, "depth_stencil": NEAREST, "blend": (0, 0, [_UNBLENDED] * len(targets)),
                "tables": [(RANGE_CBV, 0, 0, 1, 0, 0, ((0, placed),))], "heap": [], "size": (width, height),
                "viewport": (0.0, 0.0, float(width), float(height), 0.0, 1.0), "scissor": (0, 0, width, height),
                "targets": targets, "depth": (depth_form, zbuffer)})]
        scene.run(steps, [])
        layout = programs.get(packed.rules["device"]["target"], rule["pack"], program)[1].buffer(rule["scene"])
        views[key] = {rule["scene"]: scene.buffer(bytes(laid_out(layout, values, True)), 0, 1), name: (form, target),
                      stencil: (stencil_form, ids)} | extra
        return views[key]


def uniform_wind(resident, velocity) -> dict:
    """Wilds' WithVortexel kernels use cbTurbulenceGlobalVelocity directly for a zero voxel size."""
    constants = bytearray(176)
    struct.pack_into("<3f", constants, 48, *velocity)
    # The unused volume and procedural grid must still be valid 3D views. Two slices select Texture3D.
    form = DXGI_FORMAT_R32G32B32A32_FLOAT
    return {"cbVortexelTurbulence": resident.buffer(bytes(constants), 1),
            "gVelocityMap": (form, resident.zeros(form, (2, 2, 2), 0, 128)),
            "gOutOfRangeVelocityGrid": (DXGI_FORMAT_R32_UINT, resident.zeros(DXGI_FORMAT_R32_UINT, (2, 2, 2), 0, 32)),
            "gOutOfRangeVelocityInfos": resident.buffer(bytes(80), 80)}


class WindBindings:
    def __init__(self, resident, velocity):
        self.resident, self.velocity = resident, velocity
        self.uniform = uniform_wind(resident, velocity)

    def views(self, packet, spent):
        if packet is None:
            return self.uniform
        # Counts and grids repeat, but moving sources need a separate buffer for
        # each queued dispatch. Release these at flush, including Stage replays.
        grid = self.resident.read(VIEW_DIMENSIONS["texture3d"],
                                  (0, DXGI_FORMAT_R32_UINT, 2, 2, 2, 1, packet.grid()))
        infos = self.resident.scene.buffer(packet.records, 0, 80)
        spent.append(infos)
        return self.uniform | {"cbVortexelTurbulence": self.resident.buffer(packet.constants(self.velocity), 1),
                               "gOutOfRangeVelocityGrid": grid[1:], "gOutOfRangeVelocityInfos": infos}


def bound_tables(programs, strides: dict, contract, bound: dict) -> list:
    out, seen = [], SHADER_VISIBILITY["compute"]
    for resource in contract.resources:
        place, held = (resource.bind_point, resource.register_space, resource.bind_count), bound.get(resource.name)
        if resource.register_class == "s":
            state = programs.samplers.states[resource.name].descriptor()
            out.append((RANGE_SAMPLER, *place, 0, seen, ((0, *state),)))
        elif resource.register_class == "b":
            out.append((RANGE_CBV, *place, 0, seen, ((0, held),)))
        elif resource.register_class == "t" and isinstance(held, tuple):
            out.append((RANGE_SRV, *place, VIEW_DIMENSIONS[resource.dimension], seen, ((0, *held),)))
        elif resource.register_class == "t":
            out.append((RANGE_SRV, *place, BUFFER, seen, ((0, 0, strides.get(resource.name, 0), held),)))
        elif isinstance(held, tuple):
            out.append((RANGE_UAV, *place, _UAV_DIMENSIONS[resource.dimension], seen, ((0, *held),)))
        else:
            out.append((RANGE_UAV, *place, BUFFER, seen, ((0, 0, strides.get(resource.name, 0), held),)))
    return out


class NodeRun:

    def __init__(self, scene, programs: Programs, chain):
        rule = chain.rule
        self.scene, self.programs, self.rule, self.chain = scene, programs, rule, chain
        self.size, self.groups = chain.aligned * rule["stride"], (chain.aligned // rule["group"], 1, 1)
        self.buffers = {rule["particles"]: scene.buffer(bytes(self.size), UNORDERED_ACCESS, 0)}
        self.initial = scene.buffer(bytes(chain.initial), 0, 1)
        self.steps, self.spent, self.bound, self.screen, self.started = [], [], {}, None, False
        self.lit = {"groups": self.groups}

    def dispatch(self, name: str, bound: dict) -> None:
        payload, contract = self.programs.get(self.rule["target"], self.rule["pack"], name)
        tables = bound_tables(self.programs, {self.rule["particles"]: self.rule["stride"]}, contract, bound)
        self.steps.append(self.scene.dispatch({"compute_shader": payload, "tables": tables, "heap": [],
                                               "groups": self.groups}))

    def reset(self) -> None:
        self.scene.write(self.buffers[self.rule["particles"]], bytes(self.size))
        self.started = False

    def update(self, constant: bytes) -> None:
        held = self.scene.buffer(constant, 0, 1)
        self.spent.append(held)
        self.bound = self.buffers | {self.rule["constant"]: held}
        if not self.started:
            self.dispatch(self.chain.programs["initialize"], self.buffers | {self.rule["initial"][0]: self.initial})
            self.started = True
        self.dispatch(self.chain.program, self.bound)


class Programs:
    def __init__(self, game: str, load):
        profile = mmtr_profile_for_game(game)
        self.source, self.samplers = SystemPrograms(profile, load), sampler_catalog_for(profile)

    def get(self, target: int, pack: str, name: str) -> tuple[bytes, object]:
        return self.source.get(target, SystemProgram(pack, name))


class Run:
    def __init__(self, scene, programs: Programs, rules: dict, capacity: int, extend: bytes, particles: int,
                 unified: bytes, skipped: set[str] = frozenset(), field: dict | None = None,
                 collider: str | None = None, shots: bool = True, ribbon: dict | None = None,
                 mesh: dict | None = None, coprocessors: tuple | list = (), depth: tuple | None = None,
                 contour: dict | None = None, screen: dict | None = None, wind: WindBindings | None = None,
                 trigger_limit: int | None = None):
        self.scene, self.programs, self.rules, self.capacity, self.skipped = scene, programs, rules, capacity, skipped
        self.aligned, self.field = (capacity + rules["group"] - 1) // rules["group"] * rules["group"], field
        self.coprocessors, self.depth = coprocessors, depth
        self.pairs = next((s["pairs"] for s in coprocessors if s.get("pairs") is not None), None)
        if self.pairs is not None:
            self.rules = rules | {"strides": rules["strides"] | vortexel_pairs.STRIDES}
        self.wind = wind
        self.collider, self.taking, self.inputs, self.ribbon, self.mesh = collider, shots, [], ribbon, mesh
        self.per = 1 if ribbon is None else ribbon["count"]
        specs = [spec for spec in (ribbon, mesh) if spec is not None]
        self.initial = {} if mesh is None else {name: mesh["fields"][key] for name, key in mesh["data"].items()}
        self.waiting = False
        self.buffers = {
            "EmitterInstances": scene.buffer(bytes(rules["instance"]), UNORDERED_ACCESS, 0),
            "ParticleStructures": scene.buffer(bytes(self.aligned * rules["structures"]), UNORDERED_ACCESS, 0),
            "GpuParticleBuffer": scene.buffer(bytes(particles), UNORDERED_ACCESS, 0),
            "UpdateIndirectArgs": scene.buffer(bytes(rules["indirect"]), UNORDERED_ACCESS, 0),
            "ExtendParticleVertexConstant": scene.buffer(extend, 0, 1),
            "UnifiedResourceBuffer": scene.buffer(unified, 0, 0)}
        if field is not None:
            self.buffers[field["attributes"]] = scene.buffer(bytes(self.aligned * rules["attributes"]),
                                                             UNORDERED_ACCESS, 0)
        for spec in specs:
            for name, size in spec["sizes"].items():
                self.buffers[name] = scene.buffer(self.initial.get(name, b"").ljust(size, b"\0"), UNORDERED_ACCESS, 0)
            self.buffers |= {view: self.buffers[name] for view, name in spec["views"].items()}
        self.bounding = None if mesh is None or "bounding" not in mesh else scene.buffer(
            mesh["fields"][mesh["bounding"][1]], 0, 1)
        self.trail, self.seeded = None, False
        self.sizes = {"EmitterInstances": rules["instance"], "ParticleStructures": self.aligned * rules["structures"],
                      "GpuParticleBuffer": particles, "UpdateIndirectArgs": rules["indirect"]} | (
            {} if field is None else {field["attributes"]: self.aligned * rules["attributes"]}) | {
            name: size for spec in specs for name, size in spec["sizes"].items()}
        self.steps, self.shots, self.spent, self.done = [], [], [], []
        self.capture = None
        self.readbacks = []
        if self.pairs is not None:
            self.buffers.update(self.pairs.buffers)
            self.sizes.update(self.pairs.sizes)
        self.readback_size = 0
        self.mesh_capture = None
        self.fluid_slots = None
        self.mesh_boxes, self.mesh_reads = {}, {}
        self.listener = None
        self.fetch = hqss.Fetch(self) if depth is not None and "@heap" in depth[1] else None
        self.trigger_bytes, self.triggered = 0, {}
        if trigger_limit is not None:
            # One append per slot at most. The counter is incremented even
            # when an effect only requests a count (zero position capacity).
            self.trigger_bytes = 4 + min(trigger_limit, self.aligned) * 12
            self.buffers["gTriggeredBufferUAV"] = scene.buffer(bytes(self.trigger_bytes), UNORDERED_ACCESS, 0)
        self.contour, self.drawn, self.stored, self.screen, self.turn = contour, {}, {}, screen, 0
        self.renamed = {rules["emit"][1]: held["emit"] for held in (screen, contour) if held is not None}
        if screen is not None:
            (name, _view, size), (counter, words) = screen["structures"], screen["counter"]
            made = {(key, turn): length for key, length in ((name, size), (counter, words)) for turn in (0, 1)}
            self.buffers |= {key: scene.buffer(bytes(length), UNORDERED_ACCESS, 0) for key, length in made.items()} | {
                "zero": scene.buffer(bytes(words), 0, 0),
                screen["constants"][1]: scene.buffer(struct.pack("<4I", screen["mask"], 0, 0, 0), 0, 1)}
            self.sizes |= made
            self.seeds = [drawn(rules["random"]), 0]
        if contour is not None:
            held = contour["mesh"]
            stores = {name: scene.buffer(bytes(-(-size // 4) * 4 or 4), UNORDERED_ACCESS, 0)
                      for name, size in held["stores"].items()}
            stores |= {"areas": scene.buffer(bytes(contour["areas"] or 4), UNORDERED_ACCESS, 0),
                       "vertices": scene.buffer(held["vertices"], 0, 0),
                       "indices": scene.buffer(held["indices"].ljust(-(-len(held["indices"]) // 4) * 4, b"\0"),
                                               0, 0)}
            self.drawn = {view: stores[name] for view, name in contour["views"].items()} | contour["maps"]
            self.stored = stores
        self.items, self.item_buffer, self.shown, self.bound = None, None, None, {}
        self.lit = {"indirect": (self.buffers["UpdateIndirectArgs"], 0)}

    def tables(self, contract, bound: dict) -> list:
        return bound_tables(self.programs, self.rules["strides"], contract, bound)

    def replay(self, device, packed) -> Run:
        run = device.run(packed, False)
        if self.listener is not None:
            run.listener = Listening(run, self.listener.count, history=self.listener.history)
        return run

    def listen(self, parent) -> None:
        self.listener = Listening(self, parent.capacity, source=parent)

    def dispatch(self, name: str, bound: dict, groups=None, pack: str | None = None, *, heap=(), indirect=None) -> None:
        payload, contract = self.programs.get(self.rules["target"], pack or self.rules["pack"], name)
        job = {"compute_shader": payload, "tables": self.tables(contract, bound), "heap": heap}
        if groups is not None:
            job["groups"] = groups
        else:
            job["indirect"] = indirect or (self.buffers["UpdateIndirectArgs"], 0)
        self.steps.append(self.scene.dispatch(job))

    def depth_pass(self) -> None:
        program, views = self.depth
        pack = self.rules["depth"]["pack"]
        if self.fetch is None:
            self.dispatch(program, self.bound | views, pack=pack)
        else:
            self.fetch.dispatch(self, program, self.bound | views, pack)

    def reset(self) -> None:
        if self.listener is not None:
            self.listener.at = 0
        for name, size in self.sizes.items():
            self.scene.write(self.buffers[name], self.initial.get(name, b"").ljust(size, b"\0"))
        self.spent += [self.item_buffer] if self.item_buffer is not None else []
        self.items = self.item_buffer = None
        if self.screen is not None:
            self.turn, self.seeds = 0, [drawn(self.rules["random"]), 0]

    def update(self, items: bytes, constants: bytes, seed: int | None, spawning: bool, coprocess: str | None,
               source: bytes | None = None, trail: bytes | None = None, deform: dict | None = None,
               wind_packet=None, collider_packet=None, vs: bytes | None = None) -> None:
        scene, rules, field, mesh = self.scene, self.rules, self.field, self.mesh
        if self.taking:
            self.inputs.append((items, constants, seed, spawning, coprocess, source, trail, deform, wind_packet,
                                collider_packet))
        self.trail, self.seeded = trail, seed is not None
        if items != self.items:
            self.spent += [self.item_buffer] if self.item_buffer is not None else []
            self.items, self.item_buffer = items, scene.buffer(items, 0, 0)
        bound = self.buffers | {"ItemBuffer": self.item_buffer, "GpuEmitter": scene.buffer(constants, 0, 1)}
        if self.wind is not None:
            bound |= self.wind.views(wind_packet, self.spent)
        dynamic = collider_packet.views(scene, self.spent) if collider_packet is not None else {}
        bound |= {name: bound[lent] for name, lent in rules.get("renamed", {}).items()}
        if self.contour is not None:
            self.deform(deform)
            bound |= self.drawn
        self.spent.append(bound["GpuEmitter"])
        if self.screen is not None:
            bound |= self.screened(constants)
        self.bound = bound
        if source is not None:
            held = scene.buffer(source, 0, 0)
            self.spent.append(held)
            self.steps.append(scene.copy_bytes(self.buffers[mesh["source"]], 0, held, 0, len(source)))
        if seed is not None:
            size = 0 if mesh is None else mesh["fields"][mesh["size"]]
            fresh = scene.buffer(struct.pack("<4i2I5i", self.capacity, 0, self.per, size, seed & MASK, 0, 0, 0, 0, 0,
                                             0), 0, 0)
            self.spent.append(fresh)
            self.steps.append(scene.copy_bytes(self.buffers["EmitterInstances"], 0, fresh, 0, rules["instance"]))
            self.dispatch(rules["initialize"], bound, (self.aligned // rules["group"], 1, 1))
            for spec in (self.ribbon, mesh):
                if spec is not None:
                    self.dispatch(spec["initialize"], bound, (self.aligned // rules["group"], 1, 1), spec["pack"])
        if self.screen is not None:
            self.dispatch(self.screen["randomize"], bound, (1, 1, 1), self.screen["pack"])
        if spawning:
            self.dispatch(rules["emit"][0], bound, (1, 1, 1))
        if self.listener is not None:
            self.listener.prepare(self, bound)
            groups = self.aligned // rules["group"], 1, 1
            if spawning:
                self.dispatch("EmitListener", bound, groups, self.listener.pack)
            self.dispatch("UpdateListener", bound, groups, self.listener.pack)
        slots = {rules["emit"][1]: 0, rules["update"][0]: 1}
        for name in (*rules["emit"][1:], *rules["update"]) if spawning else rules["update"]:
            if name in self.skipped:
                continue
            program = (field["update"] if field is not None and name == rules["update"][0] else
                       self.renamed.get(name, name))
            if name == rules["update"][0] and self.contour and self.contour["follow"]:
                program += "MeshContour"
            if self.wind is not None and name in slots:
                program += "WithVortexel"
            if (name == rules["emit"][1] and rules.get("stable_slots") and self.screen is None and self.listener is None
                    and stable_slots.eligible(constants, self.capacity)):
                select, release = stable_slots.selection_steps(self, bound["GpuEmitter"])
                self.steps.append(select)
                self.dispatch(program, bound)
                self.steps.append(release)
            else:
                self.dispatch(program, bound)
            for spec in self.coprocessors if name in slots else ():
                program = (None, coprocess)[slots[name]] if spec is field else spec["programs"][slots[name]]
                if program is not None:
                    views = spec["views"] | dynamic if spec.get("vortexel") and dynamic else spec["views"]
                    self.dispatch(program, bound | views, (self.aligned // rules["group"], 1, 1), spec["pack"])
                    if name == rules["update"][0] and spec.get("pairs") is not None:
                        spec["pairs"].update(self, bound | views)
            if name == rules["update"][0] and self.collider is not None:
                self.dispatch(self.collider, bound, pack=rules["collider"]["pack"])
        if self.ribbon is not None and self.ribbon["update"] is not None:
            self.dispatch(self.ribbon["update"], bound, pack=self.ribbon["pack"])
        if self.ribbon is not None:
            self.dispatch(self.ribbon["construct"], bound, (self.aligned // rules["group"], 1, 1), self.ribbon["pack"])
        if self.depth is not None and mesh is None:
            self.depth_pass()
        if self.trigger_bytes:
            pack = rules["trigger"]["pack"]
            self.dispatch("ResetTrigger", bound, (1, 1, 1), pack)
            self.dispatch("CollectTrigger", bound, (self.aligned // rules["group"], 1, 1), pack)
        self.waiting = mesh is not None
        if vs is not None:
            self.construct(vs)
        if not self.taking:
            return
        self.shown = len(self.done) + len(self.shots)
        size = self.capacity * sum(size for _, size in rules["rows"].values())
        extra = self.trigger_bytes if self.capture is not None else 0
        shot = scene.buffer(bytes(size + extra), UNORDERED_ACCESS, 0)
        at = 0
        for row, size in rules["rows"].values():
            self.steps.append(scene.copy_bytes(shot, at, self.buffers["ParticleStructures"], self.aligned * row,
                                               self.capacity * size))
            at += self.capacity * size
        if extra:
            self.steps.append(scene.copy_bytes(shot, at, self.buffers["gTriggeredBufferUAV"], 0, extra))
        self.shots.append(shot)
        self.spent.append(shot)
        if len(self.shots) == CHUNK and not self.waiting:
            self.flush()

    def screened(self, constants: bytes) -> dict:
        screen, scene = self.screen, self.scene
        (name, view, _size), (counter, words), (ln2, bias, most) = screen["structures"], screen["counter"], screen[
            "shift"]
        self.turn ^= 1
        (count,), (at, bit) = struct.unpack_from("<I", constants, screen["count"]), screen["starting"]
        for turn in (self.turn ^ 1, self.turn)[:1 + (struct.unpack_from("<I", constants, at)[0] >> bit & 1)]:
            self.steps.append(scene.copy_bytes(self.buffers[counter, turn], 0, self.buffers["zero"], 0, words))
        value = float(np.floor(np.float32(crt("logf")(float(np.float32(count)))) / np.float32(ln2)) + np.float32(bias))
        shift = min(truncated(value), most)
        held = scene.buffer(struct.pack("<4I", shift, count, *self.seeds), 0, 1)
        self.spent.append(held)
        self.seeds[1] = self.seeds[1] + bool(count) & MASK
        return {screen["constants"][0]: held, name: self.buffers[name, self.turn], view: self.buffers[name, self.turn],
                counter: self.buffers[counter, self.turn]}

    def prepare(self, given: dict) -> int:
        screen = self.screen
        (name, _view, _size), (counter, _words) = screen["structures"], screen["counter"]
        payload, contract = self.programs.get(self.rules["target"], screen["pack"], screen["prepare"])
        bound = self.buffers | {key: held(contract.buffer(key)) if callable(held) else held
                                for key, held in given.items()} | {
            name: self.buffers[name, self.turn ^ 1], counter: self.buffers[counter, self.turn ^ 1]}
        return self.scene.dispatch({"compute_shader": payload, "tables": self.tables(contract, bound), "heap": [],
                                    "groups": tuple(screen["groups"])})

    def deform(self, deform: dict) -> None:
        scene, contour = self.scene, self.contour
        pack, made = contour["rule"]["skinning"]["pack"], {
            name: scene.buffer(deform[key], 0, int(name != "SkinningMatrices"))
            for name, key in (("World", "world"), ("SkinningMatrices", "matrices"))}
        self.spent += list(made.values())
        for program, cs, offsets, groups in contour["mesh"]["skins"]:
            held = {"cbCSSkinning": scene.buffer(cs, 0, 1), "cbStoreOffset": scene.buffer(offsets, 0, 1)}
            self.spent += list(held.values())
            self.dispatch(program, self.stored | self.drawn | made | held, (groups, 1, 1), pack)
        if deform["triangles"] is None:
            return
        info, first, rest = deform["triangles"]
        held = self.stored | self.drawn | {"cbTriangleInfo": scene.buffer(info, 0, 1)}
        self.spent.append(held["cbTriangleInfo"])
        programs = contour["rule"]["geometry"]["programs"]
        self.dispatch(programs[0], held, (first, 1, 1), pack)
        for program in programs[1:] if rest else ():
            self.dispatch(program, held, (struct.unpack_from("<I", info, 20)[0], 1, 1), pack)

    def construct(self, vs: bytes, bounds=False) -> None:
        mesh, scene, self.waiting = self.mesh, self.scene, False
        if self.taking:
            self.inputs[-1] = (*self.inputs[-1], vs)
        held = scene.buffer(vs, 0, 1)
        self.spent.append(held)
        bound = self.bound | {mesh["vs"]: held}
        if "instance" in mesh:
            if self.bounding is not None:
                bound[mesh["bounding"][0]] = self.bounding
            index = mesh["fields"][mesh["program"]] if "program" in mesh else 0
            self.dispatch(mesh["instance"][index], bound, (1, 1, 1), mesh["pack"])
        self.dispatch(mesh["construct"][mesh["fields"][mesh["timed"]] if "timed" in mesh else 0], bound,
                      (self.aligned // self.rules["group"], 1, 1), mesh["pack"])
        if "vertex" in mesh:
            data = scene.buffer(self.trail, 0, 1)
            self.spent.append(data)
            self.dispatch(mesh["fields"][mesh["vertex"]][self.seeded], bound | {mesh["trail"]: data},
                          (self.capacity, 1, 1), mesh["pack"])
        if self.depth is not None:
            self.depth_pass()
        if bounds and self.taking and self.shots and "@box" in mesh["fields"]:
            # Only retain two points per tick after the chunk has completed. No
            # readback on the replay path or in simulations without draw data.
            size = self.capacity * 128
            target = scene.buffer(bytes(size), UNORDERED_ACCESS, 0)
            self.steps.append(scene.copy_bytes(target, 0, self.buffers["VfxWorldInstances"], 0, size))
            self.mesh_reads[len(self.shots) - 1] = target
            self.spent.append(target)
        if len(self.shots) == CHUNK or self.readback_size >= READBACK_BUDGET:
            self.flush()

    def stop(self) -> None:
        self.shown = None

    def read_ranges(self, ranges, receive):
        """Snapshot selected buffer slices after this update. Results follow the corresponding slot mask."""
        length = sum(size for _, _, size in ranges)
        if not length or any(start < 0 or size <= 0 or start + size > self.sizes[name]
                             for name, start, size in ranges):
            raise ValueError("invalid particle readback range")
        target = self.scene.buffer(bytes(length), UNORDERED_ACCESS, 0)
        self.spent.append(target)
        offset = 0
        for name, start, size in ranges:
            self.steps.append(self.scene.copy_bytes(target, offset, self.buffers[name], start, size))
            offset += size
        self.readbacks.append((target, receive))
        self.readback_size += length
        if self.readback_size >= READBACK_BUDGET and not self.waiting:
            self.flush()

    def flush(self) -> None:
        rows, capacity, (mask, alive) = self.rules["rows"], self.capacity, self.rules["alive"]
        pending = self.listener.ready() if self.listener is not None else []
        first, masks = len(self.done), []
        buffers = self.shots + list(self.mesh_reads.values()) + pending
        end = len(buffers)
        if self.fetch is not None:
            samples = list(self.fetch.pending)
            buffers.extend(self.fetch.pending.values())
            self.fetch.pending.clear()
        snapshots = len(buffers)
        buffers.extend(target for target, _ in self.readbacks)
        for i, data in enumerate(self.scene.run(self.steps, buffers)):
            if i >= snapshots:
                self.readbacks[i - snapshots][1](data)
                continue
            if i >= end:
                self.fetch.history[samples[i - end]] = hqss.report(data, self.fetch.limit)
                continue
            if len(self.shots) <= i < len(self.shots) + len(masks):
                tick, live = masks[i - len(self.shots)]
                worlds = mesh_worlds(data)[:capacity]
                self.mesh_boxes[tick] = transformed_box(self.mesh["fields"]["@box"], worlds[live])
                if self.mesh_capture is not None:
                    self.mesh_capture(tick, worlds)
                continue
            if i >= len(self.shots):
                self.listener.history.append(bytes(data))
                continue
            state = np.frombuffer(data, np.uint32, capacity, 0)
            position = np.frombuffer(data, np.float32, 3 * capacity, capacity * rows["state"][1]).reshape(-1, 3)
            offset = np.frombuffer(data, np.float32, 3 * capacity,
                                   capacity * (rows["state"][1] + rows["position"][1])).reshape(-1, 3)
            live = state & mask == alive
            if self.fluid_slots is not None:
                # FluidParticleEmitterWrite checks only bit zero, including
                # particles hidden from the regular GPU draw by bit 23.
                self.fluid_slots.append(np.flatnonzero(state & 1).tolist())
            if i in self.mesh_reads:
                masks.append((first + i, live))
            if self.capture is not None:
                if self.trigger_bytes:
                    at = capacity * sum(size for _, size in rows.values())
                    count, = struct.unpack_from("<I", data, at)
                    stored = min(count, (self.trigger_bytes - 4) // 12)
                    self.triggered[len(self.done)] = count, np.frombuffer(
                        data, np.float32, 3 * stored, at + 4).reshape(-1, 3).copy()
                self.capture(len(self.done), live, state, position, offset)
            self.done.append((position + offset)[live])
        self.scene.release(sorted(set(self.spent)))
        self.mesh_reads.clear()
        self.readbacks.clear()
        self.readback_size = 0
        self.steps, self.shots, self.spent = [], [], []

    def finish(self) -> list[np.ndarray]:
        self.flush()
        self.scene.release(sorted({*self.buffers.values(), *[self.item_buffer] * (self.item_buffer is not None),
                                   *[self.bounding] * (self.bounding is not None), *self.stored.values()}))
        self.scene = None
        return self.done
