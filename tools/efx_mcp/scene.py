"""Deterministic inputs for an offline Stage. Distances are metres and angles are degrees."""
from __future__ import annotations

import math

from file_handlers.efx.editor.owner import owner_inputs
from file_handlers.efx.motion.geometry import triangle_solid
from file_handlers.efx.playback.cloud import PointClouds, transform
from file_handlers.efx.playback.selection import choices

_DEFAULT_VIEW = dict(position=[0.0, 0.0, 10.0], pitch=0.0, yaw=0.0, near=0.05, far=500.0, size=[640, 360])


def _number(value, key):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError(f"{key} needs a finite number")
    return float(value)


def _camera(given):
    from file_handlers.mesh.lit_preview import free_camera

    if given is None or given is False:
        return None, None
    if given is True:
        given = {}
    if not isinstance(given, dict) or given.keys() - _DEFAULT_VIEW.keys():
        raise ValueError(f"camera needs an object with keys from {tuple(_DEFAULT_VIEW)}, or false")
    values = _DEFAULT_VIEW | given
    if len(values["position"]) != 3:
        raise ValueError("camera position is [x, y, z]")
    values["position"] = [_number(v, "camera position") for v in values["position"]]
    for key in ("pitch", "yaw", "near", "far"):
        values[key] = _number(values[key], key)
    if not 0 < values["near"] < values["far"]:
        raise ValueError("expected 0 < near < far")
    size = values["size"]
    if len(size) != 2 or any(type(n) is not int or not 1 <= n <= 8192 for n in size):
        raise ValueError("camera size is [width, height] in pixels from 1 to 8192")
    return free_camera(**(values | {"size": tuple(size)})), values


def owner_keys(keys) -> dict:
    """Translate triples or accept the same row-vector affine matrices as the Stage."""
    if not isinstance(keys, dict):
        raise ValueError("owner is a mapping from frame to [x, y, z] or a 4x4 matrix")
    result = {}
    for frame, raw in keys.items():
        at = int(frame)
        if at < 0 or at in result or str(frame) != str(at):
            raise ValueError(f"invalid owner frame {frame}")
        result[at] = transform(raw, f"owner at {frame}")
    return result


def inputs(version, scene=None):
    from file_handlers.efx.editor.owner import OwnerPath, PartKeys
    from file_handlers.engine_math import camera_world

    scene = {} if scene is None else scene
    accepted = ("camera", "ground", "mirror", "owner", "wind", "mesh_timer", "owner_mesh", "joints", "stable_slots",
                "collision_stencil", "triangles", "enemy_triangles", "fluid_sources", "enabled_parts", "point_clouds",
                "groups", "parameters", "decals", "lights", "light_scale", "subscene_sources",
                "local_wind", "wind_sources", "indirect", "particle_atlas", "clusters", "cluster_origin",
                "radial_blur", "camera_shake", "collision_material", "dynamic_colliders", "collider_sources",
                "colliders", "independent_seeds")
    if not isinstance(scene, dict) or scene.keys() - set(accepted):
        raise ValueError("scene accepts " + ", ".join(accepted))
    wilds = version == 5571972
    atlas = scene.get("particle_atlas", True)
    if type(atlas) is not bool or "particle_atlas" in scene and not wilds:
        raise ValueError("particle_atlas requires a Wilds effect and true or false")
    indirect = None
    if "indirect" in scene:
        from file_handlers.mesh.scene_indirect import Indirect
        if not wilds:
            raise ValueError("indirect requires a Wilds effect")
        if scene["indirect"] is not None:
            indirect = Indirect.parse(scene["indirect"])
    if "groups" in scene and not wilds:
        raise ValueError("groups requires a Wilds effect")
    groups = choices(scene.get("groups", {}))
    parameters = scene.get("parameters", {})
    if not isinstance(parameters, dict) or "parameters" in scene and not wilds:
        raise ValueError("parameters requires a Wilds effect and a mapping from name to value or frame keys")
    decals = scene.get("decals", False)
    if type(decals) is not bool or "decals" in scene and not wilds:
        raise ValueError("decals requires a Wilds effect and true or false")
    clusters = scene.get("clusters", False)
    if type(clusters) is not bool or "clusters" in scene and not wilds:
        raise ValueError("clusters requires a Wilds effect and true or false")
    origin = scene.get("cluster_origin", "authored")
    if origin not in ("authored", "relative") or "cluster_origin" in scene and not clusters:
        raise ValueError("cluster_origin requires clusters=true and 'authored' or 'relative'")
    radial = scene.get("radial_blur", False)
    if type(radial) is not bool or "radial_blur" in scene and not wilds:
        raise ValueError("radial_blur requires a Wilds effect and true or false")
    shake = scene.get("camera_shake", False)
    if type(shake) is not bool or "camera_shake" in scene and not wilds:
        raise ValueError("camera_shake requires a Wilds effect and true or false")
    lights = scene.get("lights", False)
    if type(lights) is not bool or "lights" in scene and not wilds:
        raise ValueError("lights requires a Wilds effect and true or false")
    scale = _number(scene.get("light_scale", 1.), "light_scale")
    if scale < 0 or "light_scale" in scene and not lights:
        raise ValueError("light_scale requires lights=true and a nonnegative multiplier")
    clouds = None
    if "point_clouds" in scene:
        if not wilds:
            raise ValueError("point_clouds requires a Wilds effect")
        clouds = PointClouds(scene["point_clouds"])
    linked, descriptions = {}, {}
    for key in ("fluid_sources", "subscene_sources", "wind_sources", "collider_sources"):
        if key not in scene:
            continue
        sources = scene[key]
        if not wilds or not isinstance(sources, list):
            raise ValueError(f"{key} requires a list of Wilds EFX references")
        labels = [getattr(item, "label", item) for item in sources]
        if any(not isinstance(s, str) or not s.strip() for s in labels) or len({
                s.replace("\\", "/").casefold() for s in labels}) != len(labels):
            raise ValueError(f"{key} needs unique nonempty paths")
        linked[key] = tuple(sources)
        if labels:
            descriptions[key] = labels
    if "triangles" in scene and not wilds:
        raise ValueError("triangles requires a Wilds effect")
    solid = triangle_solid(scene["triangles"]) if "triangles" in scene else None
    if "enemy_triangles" in scene and not wilds:
        raise ValueError("enemy_triangles requires a Wilds effect")
    enemy = triangle_solid(scene["enemy_triangles"], "enemy_triangles") if "enemy_triangles" in scene else None
    dynamic = scene.get("dynamic_colliders", wilds)
    if type(dynamic) is not bool or "dynamic_colliders" in scene and not wilds:
        raise ValueError("dynamic_colliders requires a Wilds effect and true or false")
    colliders = ()
    if "colliders" in scene:
        from file_handlers.efx.motion.vortexel_colliders import static_bodies
        if not wilds:
            raise ValueError("colliders requires a Wilds effect")
        colliders = static_bodies(scene["colliders"])
    surface = scene.get("collision_material")
    if "collision_material" in scene:
        from file_handlers.efx.motion.influence import material
        if not wilds:
            raise ValueError("collision_material requires a Wilds effect")
        material(surface)
    stencil = scene.get("collision_stencil", 0)
    if type(stencil) is not int or not 0 <= stencil <= 16 or "collision_stencil" in scene and not wilds:
        raise ValueError("collision_stencil requires a Wilds effect and an integer between 0 and 16")
    stable = scene.get("stable_slots", False)
    if type(stable) is not bool or "stable_slots" in scene and not wilds:
        raise ValueError("stable_slots requires a Wilds effect and true or false")
    independent = scene.get("independent_seeds", False)
    if type(independent) is not bool or "independent_seeds" in scene and not wilds:
        raise ValueError("independent_seeds requires a Wilds effect and true or false")
    timer = scene.get("mesh_timer", "emitter")
    if timer not in ("emitter", "particle") or "mesh_timer" in scene and not wilds:
        raise ValueError("mesh_timer requires a Wilds effect and 'emitter' or 'particle'")
    view, description = _camera(scene.get("camera", {} if wilds else None))
    ground = scene.get("ground", 0.0 if wilds else None)
    if ground is not None:
        ground = _number(ground, "ground")
    mirror = scene.get("mirror", False)
    if not isinstance(mirror, bool):
        raise ValueError("mirror must be true or false")
    keys = owner_keys(scene.get("owner", {}))
    path, poses = scene.get("owner_mesh"), scene.get("joints", {})
    if path is not None and (not isinstance(path, str) or not path.strip() or not wilds):
        raise ValueError("owner_mesh requires a Wilds mesh resource path")
    if not isinstance(poses, dict) or any(not isinstance(name, str) or not name or not track
                                         for name, track in poses.items()):
        raise ValueError("joints maps joint names to nonempty frame keys")
    paths = {name: OwnerPath(owner_keys(track)) for name, track in poses.items()}
    rig = {"owner_mesh": path, "joints": paths} if path or paths else {}
    if "enabled_parts" in scene:
        if not path:
            raise ValueError("enabled_parts requires owner_mesh")
        rig["enabled_parts"] = PartKeys(scene["enabled_parts"])
    wind = scene.get("wind", [0, 0, 0] if wilds else None)
    local_wind = scene.get("local_wind", wilds and wind is not None)
    if type(local_wind) is not bool or "local_wind" in scene and not wilds:
        raise ValueError("local_wind requires a Wilds effect and true or false")
    if wind is None and (local_wind or linked.get("wind_sources")):
        raise ValueError("local wind requires a wind input, use [0, 0, 0] for no global wind")
    if wind is not None:
        if not wilds or not isinstance(wind, (list, tuple)) or len(wind) != 3:
            raise ValueError("wind requires a Wilds effect and [x, y, z]")
        wind = tuple(_number(v, "wind") for v in wind)
    return (dict(view=view, camera=camera_world(view.view) if view is not None else None,
                 world=ground, mirror=mirror, owner=OwnerPath(keys) if keys else None, wind=wind, mesh_timer=timer,
                 stable_slots=stable, collision_stencil=stencil, solid=solid, local_wind=local_wind, **linked,
                 independent_seeds=independent,
                 collision_material=surface,
                 dynamic_colliders=dynamic, colliders=colliders,
                 point_clouds=clouds, enemy=enemy, groups=groups, decals=decals, light_scale=scale if lights else None,
                 parameters=parameters, indirect=indirect, particle_atlas=atlas, clusters=clusters,
                 cluster_origin=origin, radial_blur=radial, camera_shake=shake, **rig),
            dict(camera=description, ground=ground, mirror=mirror, owner=scene.get("owner", {}), wind=wind,
                 **({"triangles": scene["triangles"]} if solid is not None else {}),
                 **({"collision_material": surface} if surface is not None else {}),
                 **({"colliders": scene["colliders"]} if colliders else {}),
                 **({"dynamic_colliders": dynamic} if "dynamic_colliders" in scene else {}),
                 **({"enemy_triangles": scene["enemy_triangles"]} if enemy is not None else {}),
                 **({"groups": groups} if groups else {}),
                 **({"parameters": parameters} if parameters else {}),
                 **({"decals": True} if decals else {}),
                 **({"clusters": True, "cluster_origin": origin} if clusters else {}),
                 **({"radial_blur": True} if radial else {}),
                 **({"camera_shake": True} if shake else {}),
                 **({"lights": True, "light_scale": scale} if lights else {}),
                 **({"indirect": indirect.describe()} if indirect is not None else {}),
                 **descriptions,
                 **({"owner_mesh": path, "joints": poses} if rig else {}),
                 **({"enabled_parts": scene["enabled_parts"]} if "enabled_parts" in scene else {}),
                 **({"point_clouds": clouds.values} if clouds is not None else {}),
                 **({"mesh_timer": timer, "stable_slots": stable, "collision_stencil": stencil,
                     "independent_seeds": independent,
                     "local_wind": local_wind, "particle_atlas": atlas} if wilds else {})))
