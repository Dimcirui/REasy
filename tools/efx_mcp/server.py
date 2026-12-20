"""local-mhws: an MCP server (stdio) over tools/efx_mcp/session.py, for agents that edit, play and look at .efx.

    <REasy>/.venv/Scripts/python.exe -X utf8 <REasy>/tools/efx_mcp/server.py

Game files come from EFX_GAME_DIR / EFX_FILE_LIST / EFX_GAME (see session.py); the defaults are MH Wilds'.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROTOCOL = "2025-06-18"

_ADDRESS = {
    "name": {"type": "string", "description": "the open effect's name, as efx_open gave it"},
    "kind": {"type": "string", "enum": ["emitters", "actions", "fields"]},
    "container": {"type": ["integer", "string"], "description": "index or name of the emitter / action / field"},
}
_SCOPE = {"type": "string", "description": "Effect scope, $root or an embedded PlayEmitter such as $root#1.0."}
_SCOPED = {**_ADDRESS, "scope": _SCOPE}
_ITEM = {"type": ["integer", "string"],
         "description": "item type name (e.g. Spawn, Life, RgbCommon), its index, or Type#n for a repeated type"}
_ACTIONS = {"type": "object", "additionalProperties": {"type": "string"},
            "description": "frame -> start | pause_start | pause | resume | step | finish | kill. "
                           "Starts at frame 0 by default."}
_SCENE = {"type": "object", "additionalProperties": False, "properties": {
    "camera": {"type": ["object", "boolean", "null"],
               "description": "position [x,y,z], pitch, yaw (degrees), near, far, size [width,height]. "
                              "Wilds defaults to [0,0,10] facing -Z. false disables the view."},
    "ground": {"type": ["number", "null"], "description": "Ground height (default Wilds 0). null disables it."},
    "triangles": {"type": "array", "minItems": 1,
                  "items": {"type": "array", "minItems": 3, "maxItems": 3,
                            "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}},
                  "description": "Static world-space Wilds collision triangles, three XYZ points each. "
                                 "Used for CPU solid tests and DepthOperator. Enable triangle_depth to occlude."},
    "mirror": {"type": "boolean"},
    "decals": {"type": "boolean", "description": "Preview Wilds EffectDecal_V2 using the prefab's custom material, "
               "estimated script parameters and a neutral ground receiver. Try pitch=-45 when rendering."},
    "clusters": {"type": "boolean", "description": "Preview Wilds EffectMeshClusterMaterial parts, MaterialAnim "
                 "frame groups and Motoin skinning from .mot assets. Timing is estimated. No C# execution."},
    "cluster_origin": {"type": "string", "enum": ["authored", "relative"],
                       "description": "With clusters=true, relative subtracts a named root's frame 0 offset "
                       "in .mot clips. The default authored keeps the original translations."},
    "radial_blur": {"type": "boolean", "description": "Estimate EffectRadialBlur from Wilds CPU particles and "
                    "run the game's radial post-process. Try checkerboard=true to see screen sampling."},
    "camera_shake": {"type": "boolean", "description": "Estimate EffectShakeCameraCustom on the Wilds Stage view. "
                     "Keep visible siblings in render.only. The simulation and base camera stay fixed."},
    "lights": {"type": "boolean", "description": "Estimate Wilds point and spot lights on particles. "
               "Try ground=-1, pitch=-45 for lights near the origin. No C# execution."},
    "light_scale": {"type": "number", "minimum": 0, "description": "Preview multiplier when lights=true and "
                    "EnableIntensityScale is set. Defaults to 1."},
    "particle_atlas": {"type": "boolean", "description": "Wilds per-pixel particle lighting. Enabled by default "
                       "for supported draws. Use false to compare with full-strength unlit fallback."},
    "indirect": {"type": ["object", "null"], "description":
                 "Wilds DPGI inputs, linear RGB. Forward diffuse and specular are uniform. Particle and transparent "
                 "volume accepts RGB or {min:XYZ,max:XYZ,corners:[8 RGB triples, X fastest]}. Optional scale "
                 "only multiplies the volume. Example {diffuse:[1,0,0],volume:[0,1,0]}. null resets."},
    "parameters": {"type": "object", "description":
                   "Wilds preview only. Map a declared or inferred extern name to a value or frame keys such as "
                   "{ChargeRate: {'0': 0, '20': 1}}. Linear float and RGBA bytes, stepped bool or joint name "
                   "from scene.joints or the owner mesh. File defaults "
                   "before the first key. See efx_parameters for names, defaults and readers."},
    "groups": {"type": ["string", "array", "object"], "description":
               "Wilds group names to play with ungrouped emitters. String or array for the root alone, "
               "or source -> name or array, e.g. {\"11_em_stab_000\":\"Water\"}. "
               "Use efx_groups for names. [] keeps only ungrouped emitters. Omit to play all."},
    "enemy_triangles": {"type": "array", "minItems": 1,
                        "items": {"type": "array", "minItems": 3, "maxItems": 3,
                                  "items": {"type": "array", "items": {"type": "number"},
                                            "minItems": 3, "maxItems": 3}},
                        "description": "Static Wilds Attack_Enemy targets for TypeLightningExpensive. "
                                       "Three world XYZ points per triangle, independent of floor and terrain."},
    "point_clouds": {"type": "object", "additionalProperties": {"type": ["array", "object"]},
                     "description": "Wilds PointCloudEmitter. Map list IDs to arrays of world XYZ points or "
                                    "4x4 row transforms, optionally keyed by frame (stepped). [] clears a list."},
    "enabled_parts": {"type": ["array", "object"],
                      "description": "For syncEmissionWithPartsEnabled on owner_mesh. IDs of emitting parts, "
                                     "or frame -> ID list (null restores all). Empty list suppresses new births."},
    "subscene_sources": {"type": "array", "uniqueItems": True, "items": {"type": "string"},
                         "description": "Wilds DrawSubscene EFX resource paths, pak:// names or doc://openName. "
                                        "Draw to the shared VFX render texture used by decals and materials."},
    "fluid_sources": {"type": "array", "uniqueItems": True, "items": {"type": "string"},
                      "description": "Wilds EFX resource paths, pak:// names or doc://openName producers sharing "
                                     "the same global FluidParticleEmitterTarget.userDataPath as this simulator."},
    "mesh_timer": {"enum": ["emitter", "particle"],
                   "description": "Wilds TypeMeshExpression TIMER. Default emitter, particle for experimental A/B."},
    "wind": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
             "description": "Wilds global wind [x,y,z] (default still air). null withholds the wind input."},
    "local_wind": {"type": "boolean", "description": "Wilds procedural VortexelWindEmitter volumes, sampled "
                   "one tick later by PtVortexelWind. Enabled by default with a wind input."},
    "wind_sources": {"type": "array", "uniqueItems": True, "items": {"type": "string"},
                     "description": "Extra independent Wilds EFX with VortexelWindEmitter. Resource paths, "
                     "pak:// names or doc:// names. Only the wind volumes are shared."},
    "dynamic_colliders": {"type": "boolean", "description": "Apply Wilds VortexelCollider volumes and test "
                          "colliders to rigid, simple and snap GPU particles. On by default."},
    "collider_sources": {"type": "array", "uniqueItems": True, "items": {"type": "string"},
                         "description": "Wilds VortexelCollider EFX resource paths, pak:// or doc:// names. "
                                        "Use the same owner and joints. Only the previous tick's bodies are shared."},
    "colliders": {"type": "array", "maxItems": 128,
                  "description": "Fixed Vortexel shapes in world space. Center defaults to the origin. "
                                 "Optional group 0..3 and xyzw rotation. Box size is full XYZ, sphere needs radius, "
                                 "capsule uses radius and Y axis length between cap centers.",
                  "items": {"type": "object", "required": ["shape"], "additionalProperties": False, "properties": {
                      "shape": {"type": "string", "enum": ["box", "sphere", "capsule"]},
                      "group": {"type": "integer", "minimum": 0, "maximum": 3},
                      "center": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                      "rotation": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                      "size": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                      "radius": {"type": "number"}, "length": {"type": "number"}}}},
    "collision_material": {"type": ["string", "null"],
                           "description": "Wilds PtCollisionInfluence estimate for ground and triangles. Use a group "
                                          "from trace.collision_influence, e.g. Water, Sand, Soil, or #xxxxxxxx. "
                                          "Null leaves the material unspecified."},
    "collision_stencil": {"type": "integer", "minimum": 0, "maximum": 16,
                          "description": "Wilds DepthOperator surface ID for plane and triangles, default 0. "
                                         "0-15 select ignoreStencilValue bits. 16 selects ignoreSkinnedMesh."},
    "stable_slots": {"type": "boolean", "description": "Prefer lower free Wilds GPU slots and process rigid "
                     "particle contacts in slot order. Off by default. Other sources of randomness can remain."},
    "independent_seeds": {"type": "boolean", "description": "Give each Wilds emitter instance a separate random "
                          "stream for comparisons. Changes the baseline. Off by default."},
    "owner": {"type": "object", "description": "Frame -> translation [x,y,z] or a 4x4 row-vector transform. "
                                                "The Stage interpolates between keys."},
    "owner_mesh": {"type": "string", "description": "Wilds mesh resource path for MeshEmitter and bind-pose "
                                                     "joints. Supplies geometry for simulation only."},
    "joints": {"type": "object", "description": "Joint name -> frame -> translation or matrix, like owner. "
                                               "Absolute owner-space poses replace named joints only."},
}}


def _schema(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required}


TOOLS = {
    "efx_parameters": ("parameters", "List Wilds external parameters and the formulas reading them, including "
                       "embedded emitters and unresolved hashes. Use scene.parameters for temporary playback inputs.",
                       _schema({"name": _ADDRESS["name"]}, ["name"])),
    "efx_groups": ("groups", "List Wilds effect groups and emitter indices by source for scene.groups. "
                   "Includes the open effect ($root), embedded PlayEmitter (#action.item) and grouped PlayEfx files. "
                   "Compound names such as Group_1&&&Water are literal. Conflicts are also flagged ungrouped.",
                   _schema({"name": _ADDRESS["name"], "linked": {"type": "boolean"}}, ["name"])),
    "efx_owner_meshes": ("owner_meshes", "Find Wilds MeshEmitter surfaces through prefabs and event target GUIDs. "
                         "Returns candidate scene inputs, matched indices and evidence. Specify one emitter to see "
                         "its LOD, part, material and triangle count. Pass a candidate's scene to trace or render.",
                         _schema({"name": _ADDRESS["name"], "container": _ADDRESS["container"],
                                  "hosts": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                                            "description": "Test these .pfb or .mesh resource paths in place of "
                                                           "automatic discovery, e.g. for shared effects."}}, ["name"])),
    "efx_find_examples": ("find_examples", "Search top-level PAK containers by path substring, required and "
                          "excluded item types, and fields. Supports PtBehavior.className and properties like "
                          "PtBehavior.ScaleXYZ.s. Use the returned path with efx_open. Counts are "
                          "containers. Use kind=roots for the root emitter, or prefix an item or field with "
                          "root. to filter other containers by a root attribute. First use builds an in-memory index.",
                          _schema({"contains": {"type": "string"},
                                   "kind": {"enum": ["emitters", "actions", "fields", "roots"]},
                                   "items": {"type": "array", "items": {"type": "string"}},
                                   "exclude": {"type": "array", "items": {"type": "string"}},
                                   "where": {"type": "object", "description": "Map Type.field, Type#n.field "
                                             "or Type.extra to an exact value or {gt, lt, ne, contains} conditions."},
                                   "select": {"type": "array", "items": {"type": "string"},
                                              "description": "Also show these Type.field values on the page."},
                                   "version": {"type": "integer"}, "offset": {"type": "integer", "minimum": 0},
                                   "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, [])),
    "efx_open": ("open", "Open a local .efx.<version> path or a read-only PAK entry (pak:// followed by a "
                 "full resource path or unique stem). Returns the outline, or counts with summary=true.",
                 _schema({"path": {"type": "string"}, "name": {"type": "string"}, "summary": {"type": "boolean"},
                          "replace": {"type": "boolean", "description": "Discard unsaved edits under this name."}},
                         ["path"])),
    "efx_close": ("close", "Close an open effect.", _schema({"name": _ADDRESS["name"]}, ["name"])),
    "efx_outline": ("outline", "The effect's emitters, actions and fields with their item types. Lists embedded "
                    "PlayEmitter scopes. Pass a scope to inspect its own container indices.",
                    _schema({"name": _ADDRESS["name"], "scope": _SCOPE}, ["name"])),
    "efx_get": ("get", "Without item: a container's header and item list. With item: the item's fields (exact "
                "file keys), its formulas as text, and its other data.",
                _schema({**_SCOPED, "item": _ITEM}, ["name", "kind", "container"])),
    "efx_set": ("set", "Set an item's fields: {field key: value}. Keys as efx_get shows them; tuples as lists. Resource "
                "paths among its extras (meshHandle, materialHandle) are set the same way, as strings.",
                _schema({**_SCOPED, "item": _ITEM, "values": {"type": "object"}},
                        ["name", "kind", "container", "item", "values"])),
    "efx_set_header": ("set_header", "Set fields of a container's header.",
                       _schema({**_SCOPED, "values": {"type": "object"}}, ["name", "kind", "container", "values"])),
    "efx_set_formula": ("set_formula", "Set (text) or clear (null) the formula of one field slot of an item, as "
                        "the editor's expression box does; the Expression companion item is made or pruned.",
                        _schema({**_SCOPED, "item": _ITEM, "slot": {"type": "string"},
                                 "text": {"type": ["string", "null"]}},
                                ["name", "kind", "container", "item", "slot", "text"])),
    "efx_add_item": ("add_item", "Add a blank item of a type to a container (efx_types lists what fits).",
                     _schema({**_SCOPED, "type": {"type": "string"}}, ["name", "kind", "container", "type"])),
    "efx_remove_items": ("remove_items", "Remove items (and their companions) from a container.",
                         _schema({**_SCOPED, "items": {"type": "array", "items": _ITEM}},
                                 ["name", "kind", "container", "items"])),
    "efx_copy_items": ("copy_items", "Copy items from one container into another, in the same or another open "
                       "effect of the same version.",
                       _schema({"source": _ADDRESS["name"], "kind": _ADDRESS["kind"],
                                "container": _ADDRESS["container"], "items": {"type": "array", "items": _ITEM},
                                "target": _ADDRESS["name"], "to_kind": _ADDRESS["kind"],
                                "to_container": _ADDRESS["container"]},
                               ["source", "kind", "container", "items", "target", "to_kind", "to_container"])),
    "efx_copy_container": ("copy_container", "Copy a whole emitter / action / field (with its items) into an "
                           "open effect of the same version, at the end.",
                           _schema({"source": _ADDRESS["name"], "kind": _ADDRESS["kind"],
                                    "container": _ADDRESS["container"], "target": _ADDRESS["name"],
                                    "rename": {"type": "string"}}, ["source", "kind", "container", "target"])),
    "efx_add_container": ("add_container", "Add an empty emitter / action / field.",
                          _schema({"name": _ADDRESS["name"], "kind": _ADDRESS["kind"], "title": {"type": "string"}},
                                  ["name", "kind"])),
    "efx_remove_container": ("remove_container", "Remove an emitter / action / field.",
                             _schema(dict(_ADDRESS), ["name", "kind", "container"])),
    "efx_move_container": ("move_container", "Move an emitter / action / field to another index; references "
                           "to it are renumbered.", _schema({**_ADDRESS, "to": {"type": "integer"}},
                                                            ["name", "kind", "container", "to"])),
    "efx_rename": ("rename", "Rename an emitter / action / field.",
                   _schema({**_ADDRESS, "title": {"type": "string"}}, ["name", "kind", "container", "title"])),
    "efx_set_parameter": ("set_parameter", "Set an extern parameter's values (e.g. {value: 1}); playback reads "
                          "them as the game would get them from its caller.",
                          _schema({"name": _ADDRESS["name"], "parameter": {"type": "string"},
                                   "values": {"type": "object"}}, ["name", "parameter", "values"])),
    "efx_types": ("types", "Item types of this version; with kind, those that belong in that kind of container.",
                  _schema({"name": _ADDRESS["name"], "kind": _ADDRESS["kind"]}, ["name"])),
    "efx_undo": ("undo", "Undo edits.", _schema({"name": _ADDRESS["name"], "steps": {"type": "integer"}}, ["name"])),
    "efx_redo": ("redo", "Redo edits.", _schema({"name": _ADDRESS["name"], "steps": {"type": "integer"}}, ["name"])),
    "efx_validate": ("validate", "Check the document and nested effects with REasy validation, report "
                     "material clip mismatches and verify write/read/write stability in memory. No playback.",
                     _schema({"name": _ADDRESS["name"]}, ["name"])),
    "efx_save": ("save", "Write the effect atomically. A PAK source requires a local path. Save As changes "
                 "the active path for subsequent saves.",
                 _schema({"name": _ADDRESS["name"], "path": {"type": "string"}}, ["name"])),
    "efx_trace": ("trace", "Trace individual slots of a top-level emitter at specific frames. CPU returns "
                  "life, serial, world position, UVs and raw motion fields. GPU returns live bits, position "
                  "and offset in the actual readback slot. Wilds also decodes GPU Life if present. "
                  "With draw checks, static meshes include mesh_world "
                  "(row-major 3x4) and 2D billboards include screen position, packed extent, RGBA and order. "
                  "GPU trigger, listener, HQSS and vortexel_pairs samples are per emitter, independent of slot "
                  "selection. Pair counts are directed. Use stable_slots to identify participants by slot. "
                  "Draw commands include children. First 4 live slots "
                  "by default. A GPU slot can be reused.",
                  _schema({"name": _ADDRESS["name"], "container": _ADDRESS["container"],
                           "frames": {"type": "array", "items": {"type": "integer", "minimum": 0}},
                           "slots": {"type": "array", "items": {"type": "integer", "minimum": 0}},
                           "children": {"type": "object", "properties": {"scope": _SCOPE,
                                        "container": _ADDRESS["container"], "item": {"type": "string"},
                                        "gpu_items": {"type": "array", "items": {"type": "string"},
                                                      "description": "Wilds child GPU item types or ['*']."}},
                                        "additionalProperties": False,
                                        "description": "Inspect launched descendants, including disabled tracks. "
                                        "Use {} for all, or filter by scope, child emitter and attribute type. "
                                        "Limit applies per track to instances and per instance to live slots."},
                           "limit": {"type": "integer", "minimum": 1}, "sample": {"type": "integer"},
                           "fields": {"type": "array", "items": {"type": "string"},
                                      "description": "CPU or Wilds GPU record fields, or ['*'] for all. GPU supports "
                                                     "position (local), velocity, frame, seconds, size, sizeScalar, "
                                                     "color, colorRate, colorRange, prevPosition, prevGlobal, "
                                                     "transformX, transformY, transformZ."},
                           "gpu_items": {"type": "array", "items": {"type": "string"},
                                         "description": "Wilds GPU item types or ['*']. Read packed emitter inputs, "
                                                        "counters and per-live-slot item words as u32/f32."},
                           "expressions": {"type": "array", "items": {"type": "string"},
                                           "description": "Recorded Stage solver results by expression item, slot, "
                                                          "Item.slot or ['*']. Includes formula text and counts over "
                                                          "all frames. Material and particle solvers are separate."},
                           "instances": {"type": "array", "items": {"type": "string"},
                                         "description": "Snapshot resolved motion inputs by item, Item.member or ['*']. "
                                                        "For example TypeNoDraw.color or Attractor.offset. "
                                                        "Includes fields selected by expressions before particle draws."},
                           "materials": {"type": "boolean", "description": "Include raw material override lanes."},
                           "visibility": {"oneOf": [{"type": "boolean"}, _schema({
                               "triangle_depth": {"type": "boolean"}, "ground_depth": {"type": "boolean"},
                               "taps": {"type": "boolean"},
                               "temporal_sample": {"type": "integer", "minimum": 0, "maximum": 7}}, [])],
                               "description":
                               "Wilds CPU/GPU billboard centers. Estimate depth, scale, angle and static occlusion "
                               "fades. Use taps to show all 25 samples. With out, use actual final draw camera and "
                               "render depth options. Otherwise temporal_sample selects an optional jitter. "
                               "Excludes vertex expansion and material. Estimated alpha uses CPU packed "
                               "instances or GPU record.color. Needs a camera."},
                           "constants": {"type": "array", "items": {"type": "string"},
                                         "description": "Named values or ['*'] from the first direct Stage draw "
                                                        "at each frame. Read both float and unsigned bit patterns "
                                                        "before renderer overrides. Requires check_draws."},
                           "ribbons": {"type": "boolean", "description": "Include native CPU ribbon, trail or lightning "
                                       "control points. Lightning branch triggers are included even when false."},
                           "fluid": {"type": "boolean", "description": "Read Wilds FluidParticle2DSimulator fields "
                                     "from the GPU, including upstream density, speed and pressure. Requires "
                                     "check_draws and a camera."},
                           "check_draws": {"type": "boolean"}, "scene": _SCENE, "actions": _ACTIONS},
                          ["name", "container", "frames"])),
    "efx_simulate": ("simulate", "Play the effect offline as REasy's Stage does (MH Wilds through DD2's motion "
                     "rules). Per emitter: what was not built / drawn / run and why, first and last frame, peak "
                     "count, estimated peak intensity if scene.lights is active, and every `every` frames the "
                     "particles' count, bounds, mean size, base colour, alpha, "
                     "speed and oldest age. Live counts and timing use every frame. Set check_draws to also "
                     "build draw commands and report refusals. This does not check pixels.",
                     _schema({"name": _ADDRESS["name"], "frames": {"type": "integer"},
                              "sample": {"type": "integer", "description": "random-number sample, 0..999"},
                              "every": {"type": "integer"}, "only": {"type": "array", "items": _ITEM},
                              "actions": _ACTIONS, "scene": _SCENE, "check_draws": {"type": "boolean"},
                              "include_children": {"type": "boolean", "description":
                                  "Expand nested launches, combining live instances of each child per frame."}}, ["name"])),
    "efx_render": ("render", "Draw frames as REasy's Stage does, with the game's own shaders, into PNG files under "
                   "out; images come back inline unless inline is false. fit: frame (aim at each frame's "
                   "particles), all (one camera for all frames), none (keep the last camera). yaw / pitch in "
                   "degrees (yaw 0 looks along -Z, 90 along -X; pitch -80..80), zoom > 1 steps back. not_drawn "
                   "lists what the renderer refused, e.g. lit (Dl) programs. background: [r, g, b] 0..255 (default "
                   "near black); a bright one tells additive from alpha-blended. exposure: the scene's EV (default 0), "
                   "whose exp2 is the EvPow2 effects multiply their colour by; the game's day and night values are "
                   "not known here.",
                   _schema({"name": _ADDRESS["name"], "frames": {"type": "array", "items": {"type": "integer"}},
                            "out": {"type": "string"}, "width": {"type": "integer"}, "height": {"type": "integer"},
                            "yaw": {"type": "number"}, "pitch": {"type": "number"}, "zoom": {"type": "number"},
                            "fit": {"type": "string", "enum": ["frame", "all", "none"]},
                            "position": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
                                         "description": "Fix the camera at [x,y,z] instead of automatic framing."},
                            "only": {"type": "array", "items": _ITEM,
                                     "description": "Draw these top-level emitters and their children. All still play."},
                            "actions": _ACTIONS,
                            "scene": {**_SCENE, "properties": {k: v for k, v in _SCENE["properties"].items()
                                                              if k != "camera"}},
                            "sample": {"type": "integer"}, "markers": {"type": "boolean"},
                            "vertex_samples": {"type": "integer", "minimum": 0, "maximum": 64,
                                               "description": "Wilds. Read original pre-raster shader outputs on "
                                               "primary particle and mesh draws. Limit shown per draw. Zero disables."},
                            "vertex_fields": {"type": "array", "items": {"type": "string"},
                                              "description": "Output semantics with vertex_samples. Defaults to "
                                              "Color0, AlphaCorrection0, TexCoord0 plus SV_Position0. Use ['*'] for all."},
                            "lighting_samples": {"type": "integer", "minimum": 0, "maximum": 32,
                                                 "description": "Wilds only. Read this many samples per particle "
                                                 "lighting draw after rendering. Atlas samples include filtered RGB, "
                                                 "tile bounds, adjacent segments and nonzero texel count. Zero "
                                                 "disables readback."},
                            "checkerboard": {"type": "boolean", "description": "Wilds only. Draw alternating tiles "
                                             "behind effects so distortion and other scene sampling are visible."},
                            "triangle_depth": {"type": "boolean", "description": "Wilds. Write scene.triangles and "
                                               "scene.enemy_triangles to scene depth before effects. Two-sided, "
                                               "no color. Does not require ground_depth."},
                            "ground_depth": {"type": "boolean",
                                             "description": "Wilds only. Write scene.ground to depth before "
                                                            "transparent effects (contact and soft particles)."},
                            "inline": {"type": "boolean"},
                            "background": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                            "exposure": {"type": "number"}, "global4_x": {"type": "number"},
                            "lighting": {"type":"string","enum":["day_sample","night_sample"],
                                         "description":"Experimental Wilds samples. Not calibrated. Explicit values win."}},
                           ["name", "frames", "out"])),
}


_AT = {**_SCOPED, "item": _ITEM}
_FRAMES = {"type": "array", "items": {"type": "number"}}
_KEYS = {"type": "array", "items": _schema({
    "frame": {"type": "number"}, "value": {"type": "number"},
    "mode": {"enum": ["Discrete", "Linear", "Hermite"]},
    "interpolatorType": {"type": "integer"},
    **{k: {"type": "number"} for k in ("startX", "startY", "endX", "endY")}}, ["frame"])}
_TRACK = {"type": ["integer", "string"], "description": "Track index or exact named property."}
_PARAMETER = {"type": ["integer", "string"], "description": "Override row index or material parameter name."}
_MATERIAL = {"parameter": _PARAMETER, "storage": {"enum": ["Float", "Range", "Texture"]},
             "value": {"type": ["number", "string", "array"], "items": {"type": "number"}},
             "saturate": {"type": "boolean"}, "part": {"type": "string"}, "text": {"type": "string"},
             "operator": {"enum": ["Assign", "Addition", "Subtraction", "Multiplication", "Division"]}, "keys": _KEYS}
_CLIP = {"track": _TRACK, "keys": _KEYS, "frames": _FRAMES}
TOOLS["efx_behavior"] = (
    "behavior", "List PtBehavior scripts in the open file including embedded PlayEmitter scopes. "
    "With container, read the serialized property values, types and available decal and light enums. "
    "Use values keys in efx_set_behavior and property_names in efx_copy_behavior. No managed scripts run.",
    _schema(_AT, ["name"]))
TOOLS["efx_set_behavior"] = (
    "set_behavior", "Change existing PtBehavior properties by name. Use values such as "
    "{\"Extent.x\":2.5,\"BaseColorMod\":[255,60,20,128],\"ScaleXYZ.s\":1.1}. "
    "Nested objects use dotted names from efx_behavior. One undo step.",
    _schema({**_AT, "values": {"type": "object"}}, ["name", "container", "values"]))
_BEHAVIOR_COPY = {"source": _ADDRESS["name"], "source_kind": _ADDRESS["kind"],
                  "source_container": _ADDRESS["container"], "source_item": _ITEM, "source_scope": _SCOPE,
                  "properties": {"type": "array", "items": {"type": "string"}, "minItems": 1, "uniqueItems": True}}
TOOLS["efx_copy_behavior"] = (
    "copy_behavior", "Copy whole named PtBehavior properties from an open source document to the target name. "
    "Requires the same EFX version and script class. Adds or replaces only the selected top-level properties "
    "including nested members. Example properties [\"Mesh\", \"Material\"]. One undo step.",
    _schema({**_AT, **_BEHAVIOR_COPY},
            ["name", "container", "source", "source_container", "properties"]))
TOOLS["efx_material"] = (
    "material", "Inspect a base item's MDF overrides, available parameters, and named formulas and curve bindings. "
    "A null track indicates an unmatched material driver.",
    _schema({**_AT, "parameter": _PARAMETER}, ["name", "container", "item"]))
TOOLS["efx_set_material"] = (
    "set_material", "Edit an MDF override on a base item. Set a number, vector, min/max pair or texture path. "
    "Use a part from efx_material for formula (text and optional operator) or curve (keys). Removing an override "
    "also removes its drivers. One undo step.",
    _schema({**_AT, **_MATERIAL, "action": {"enum": ["set", "add", "remove", "formula", "curve",
                                                     "remove_formula", "remove_curve"]}},
            ["name", "container", "item", "parameter"]))
TOOLS["efx_clip"] = (
    "clip", "Read full curve keys, available named properties and optional samples at clip-local frame numbers. "
    "Accepts the base item or Clip companion. Use efx_material to identify unnamed tracks.",
    _schema({**_AT, "track": _TRACK, "frames": _FRAMES}, ["name", "container", "item"]))
TOOLS["efx_set_clip"] = (
    "set_clip", "Put keys (insert or update), replace a curve, delete keys by frames, or add or remove a named "
    "property. Keys are {frame,value,mode?}, with optional Hermite startX/startY/endX/endY. One undo step.",
    _schema({**_AT, **_CLIP, "action": {"enum": ["put", "replace", "delete", "add", "remove"]}},
            ["name", "container", "item", "track"]))
_EDITS = {"type": "array", "items": {"type": "object", "properties": {
    **_CLIP, **_MATERIAL, **_BEHAVIOR_COPY, "action": {"type": "string"},
    "op": {"enum": ["set", "set_formula", "set_header", "set_parameter", "add_item", "remove_items", "set_clip",
                    "set_material", "set_behavior", "copy_behavior"]}, "scope": _SCOPE,
    "item": _ITEM, "items": {"type": "array", "items": _ITEM}, "type": {"type": "string"},
    "values": {"type": "object"}, "slot": {"type": "string"}, "text": {"type": ["string", "null"]},
    "kind": _ADDRESS["kind"], "container": _ADDRESS["container"]}},
    "description": "Steps use the matching efx_<op> arguments without name. Defaults to op=set, kind=emitters "
                   "and the selected container. Example [{item: 'FlowMap', values: {'strength.s': 0}}]."}

TOOLS["efx_batch"] = (
    "batch", "Try edits on a copy, check serialization and apply as one undo step to the open document.",
    _schema({"name": _ADDRESS["name"], "container": _ADDRESS["container"], "edits": _EDITS},
            ["name", "container", "edits"]))
TOOLS["efx_compare"] = (
    "compare", "Compare independent variants on copies of the current effect. Trace one top-level emitter with "
    "the same sample, include an unchanged repeat by default. With out, render PNGs on one locked camera and "
    "write comparison.json plus full traces. Default to the traced emitter. Supply render.only to include other "
    "emitters such as a light and its receiver, or [] for the whole scene. No edits to the original.",
    _schema({"name": _ADDRESS["name"], "container": _ADDRESS["container"],
             "frames": {"type": "array", "items": {"type": "integer", "minimum": 0}},
             "variants": {"type": "array", "items": _schema({"label": {"type": "string"}, "edits": _EDITS,
                                                             "scene": _SCENE}, [])},
             "scene": _SCENE, "sample": {"type": "integer"}, "actions": _ACTIONS,
             "repeat": {"type": "boolean"}, "epsilon": {"type": "number", "minimum": 0},
             "constants": TOOLS["efx_trace"][2]["properties"]["constants"],
             "visibility": TOOLS["efx_trace"][2]["properties"]["visibility"],
             "gpu_items": TOOLS["efx_trace"][2]["properties"]["gpu_items"],
             "expressions": TOOLS["efx_trace"][2]["properties"]["expressions"],
             "instances": TOOLS["efx_trace"][2]["properties"]["instances"],
             "children": TOOLS["efx_trace"][2]["properties"]["children"],
             "ribbons": TOOLS["efx_trace"][2]["properties"]["ribbons"],
             "fluid": TOOLS["efx_trace"][2]["properties"]["fluid"],
             "pixel_tolerance": {"type": "integer", "minimum": 0, "maximum": 255},
             "slots": {"type": "array", "items": {"type": "integer", "minimum": 0}},
             "limit": {"type": "integer", "minimum": 1}, "out": {"type": "string"},
             "render": _schema({k: v for k, v in TOOLS["efx_render"][2]["properties"].items()
                                if k not in {"name", "frames", "out", "sample", "scene", "actions", "fit",
                                             "markers", "inline"}}, [])}, ["name", "container", "frames", "variants"]))


class Server:
    def __init__(self, out):
        from tools.efx_mcp.session import Session
        self.session, self.out = Session(), out

    def send(self, message: dict) -> None:
        self.out.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        self.out.flush()

    def call(self, tool: str, arguments: dict) -> dict:
        method, _, _ = TOOLS[tool]
        arguments = dict(arguments)
        inline = arguments.pop("inline", True)
        if tool == "efx_render":
            arguments["size"] = (arguments.pop("width", 960), arguments.pop("height", 540))
        if tool == "efx_add_item":
            arguments["type_name"] = arguments.pop("type")
        arguments = {{"container": "which", "to_container": "to_which"}.get(k, k): v for k, v in arguments.items()}
        result = getattr(self.session, method)(**arguments)
        content = [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]
        if tool == "efx_render" and inline:
            for image in result.get("images", []):
                if "path" in image:
                    with open(image["path"], "rb") as handle:
                        content.append({"type": "image", "data": base64.b64encode(handle.read()).decode("ascii"),
                                        "mimeType": "image/png"})
        return {"content": content}

    def handle(self, message: dict) -> None:
        method, ident = message.get("method"), message.get("id")
        if ident is None:
            return
        if method == "initialize":
            result = {"protocolVersion": message.get("params", {}).get("protocolVersion", PROTOCOL),
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "reasy-efx", "version": "0.1.0"}}
        elif method == "tools/list":
            result = {"tools": [{"name": name, "description": text, "inputSchema": schema}
                                for name, (_, text, schema) in TOOLS.items()]}
        elif method == "tools/call":
            params = message.get("params", {})
            try:
                result = self.call(params["name"], params.get("arguments") or {})
            except Exception as error:   # the agent reads the reason and tries again
                traceback.print_exc(file=sys.stderr)
                result = {"content": [{"type": "text", "text": f"{type(error).__name__}: {error}"}], "isError": True}
        elif method == "ping":
            result = {}
        else:
            self.send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"no method {method}"}})
            return
        self.send({"jsonrpc": "2.0", "id": ident, "result": result})


def main() -> None:
    os.chdir(ROOT)
    sys.path.insert(0, ROOT)
    out = sys.stdout.buffer
    sys.stdout = sys.stderr   # REasy's own prints must not reach the protocol stream
    server = Server(out)
    for line in sys.stdin.buffer:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        server.handle(message)


if __name__ == "__main__":
    main()
