"""Deterministic inputs for an offline Stage. Distances are metres and angles are degrees."""
from __future__ import annotations

import math

import numpy as np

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
        values = np.asarray(raw, dtype=np.float64)
        if not np.isfinite(values).all():
            raise ValueError(f"non-finite owner transform at {frame}")
        if values.shape == (3,):
            matrix = np.eye(4)
            matrix[3, :3] = values
        elif values.shape in ((4, 4), (16,)):
            matrix = values.reshape(4, 4)
            if not np.allclose(matrix[:, 3], [0, 0, 0, 1]) or np.linalg.det(matrix[:3, :3]) <= 0:
                raise ValueError(f"owner at {frame} needs an affine matrix with positive scale")
            axes = matrix[:3, :3] / np.linalg.norm(matrix[:3, :3], axis=1)[:, None]
            if not np.allclose(axes @ axes.T, np.eye(3), atol=1e-5):
                raise ValueError(f"owner at {frame} cannot contain shear")
        else:
            raise ValueError(f"owner at {frame} needs [x, y, z] or a row-vector 4x4 matrix")
        result[at] = matrix
    return result


class JointPaths:
    """Owner-space model matrices. Explicit poses replace just the named joints."""

    def __init__(self, owner, mesh, paths):
        from file_handlers.mesh.mesh_file import joint_name
        self.owner, self.paths = owner, paths
        self.partners = {}
        self.bind = {}
        if mesh is not None and mesh.world_matrices:
            names = tuple(joint_name(mesh, j) for j in range(len(mesh.world_matrices)))
            self.bind = dict(zip(names, np.asarray(mesh.world_matrices, np.float32).reshape(-1, 4, 4)))
            self.partners = {name: names[node.symmetry_index] for name, node in zip(names, mesh.bones)
                             if 0 <= node.symmetry_index < len(names)}
        self.names = tuple(dict.fromkeys((*self.bind, *self.paths)))
        self.static = None

    def __call__(self, now):
        from file_handlers.engine_math import transform_product
        if self.static is not None:
            return self.static
        poses = self.bind | {name: np.asarray(path(now), np.float32).reshape(4, 4)
                             for name, path in self.paths.items()}
        rows = np.asarray([poses[name] for name in self.names], np.float32)
        if self.owner is not None:
            rows = transform_product(rows, np.asarray(self.owner(now), np.float32).reshape(4, 4))
        out = dict(zip(self.names, map(tuple, rows.reshape(-1, 16).tolist())))
        if self.owner is None and not self.paths:
            self.static = out
        return out


def owner_inputs(library, owner, owner_mesh=None, joints=None):
    from file_handlers.mesh.mesh_file import MeshFile
    mesh = library.resource(owner_mesh) if owner_mesh else None
    if owner_mesh and (not isinstance(mesh, MeshFile) or not mesh.meshes or not mesh.meshes[0].lods):
        raise ValueError(f"cannot load owner_mesh with triangle LODs: {owner_mesh}")
    cast = JointPaths(owner, mesh, joints or {})
    return ((mesh, set(cast.names)) if mesh is not None else None, cast if cast.names else None)


def triangle_solid(values):
    import fastparticles

    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError("triangles needs a nonempty array of three XYZ points per triangle")
    points = np.asarray(values)
    if points.ndim != 3 or points.shape[1:] != (3, 3) or points.dtype.kind not in "fiu":
        raise ValueError("triangles needs three numeric XYZ points per triangle")
    with np.errstate(over="ignore"):
        points = np.ascontiguousarray(points, dtype=np.float32)
    if not np.isfinite(points).all():
        raise ValueError("triangles needs finite float32 coordinates")
    a, b, c = np.moveaxis(points.astype(np.float64), 1, 0)
    if not np.any(np.cross(b - a, c - a), axis=1).all():
        raise ValueError("triangles cannot contain degenerate faces")
    return fastparticles.Solid(points.reshape(-1, 3))


def inputs(version, scene=None):
    from file_handlers.efx.editor.owner import OwnerPath
    from file_handlers.engine_math import camera_world

    scene = {} if scene is None else scene
    accepted = ("camera", "ground", "mirror", "owner", "wind", "mesh_timer", "owner_mesh", "joints", "stable_slots",
                "collision_stencil", "triangles", "fluid_sources")
    if not isinstance(scene, dict) or scene.keys() - set(accepted):
        raise ValueError("scene accepts " + ", ".join(accepted))
    wilds = version == 5571972
    sources, labels = scene.get("fluid_sources", []), []
    if "fluid_sources" in scene:
        if not wilds or not isinstance(sources, list):
            raise ValueError("fluid_sources requires a list of Wilds EFX references")
        labels = [getattr(item, "label", item) for item in sources]
        if any(not isinstance(s, str) or not s.strip() for s in labels) or len({
                s.replace("\\", "/").casefold() for s in labels}) != len(labels):
            raise ValueError("fluid_sources needs unique nonempty paths")
    if "triangles" in scene and not wilds:
        raise ValueError("triangles requires a Wilds effect")
    solid = triangle_solid(scene["triangles"]) if "triangles" in scene else None
    stencil = scene.get("collision_stencil", 0)
    if type(stencil) is not int or not 0 <= stencil <= 16 or "collision_stencil" in scene and not wilds:
        raise ValueError("collision_stencil requires a Wilds effect and an integer between 0 and 16")
    stable = scene.get("stable_slots", False)
    if type(stable) is not bool or "stable_slots" in scene and not wilds:
        raise ValueError("stable_slots requires a Wilds effect and true or false")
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
    wind = scene.get("wind", [0, 0, 0] if wilds else None)
    if wind is not None:
        if not wilds or not isinstance(wind, (list, tuple)) or len(wind) != 3:
            raise ValueError("wind requires a Wilds effect and [x, y, z]")
        wind = tuple(_number(v, "wind") for v in wind)
    return (dict(view=view, camera=camera_world(view.view) if view is not None else None,
                 world=ground, mirror=mirror, owner=OwnerPath(keys) if keys else None, wind=wind, mesh_timer=timer,
                 stable_slots=stable, collision_stencil=stencil, solid=solid, fluid_sources=tuple(sources), **rig),
            dict(camera=description, ground=ground, mirror=mirror, owner=scene.get("owner", {}), wind=wind,
                 **({"triangles": scene["triangles"]} if solid is not None else {}),
                 **({"fluid_sources": labels} if sources else {}),
                 **({"owner_mesh": path, "joints": poses} if rig else {}),
                 **({"mesh_timer": timer, "stable_slots": stable, "collision_stencil": stencil} if wilds else {})))
