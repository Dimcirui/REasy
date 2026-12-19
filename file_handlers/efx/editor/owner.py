"""See docs/internals/efx-editor.md, Stage."""

from __future__ import annotations

import bisect

lazy import numpy as np

lazy from file_handlers.engine_math import make_trs_matrix, matrix_rotation, transform_product


class OwnerPath:
    __slots__ = ("frames", "keys")

    def __init__(self, keys: dict[int, np.ndarray]):
        self.frames, self.keys = sorted(keys), []
        for frame in self.frames:
            rows = np.asarray(keys[frame], np.float64)
            scale = np.linalg.norm(rows[:3, :3], axis=1)
            self.keys.append((rows[3, :3], np.array(matrix_rotation(rows[:3, :3] / scale[:, None])), scale))

    def __call__(self, now: int) -> tuple[float, ...]:
        at = bisect.bisect_right(self.frames, now)
        low, high = max(at - 1, 0), min(at, len(self.frames) - 1)
        (position, rotation, scale), end = self.keys[low], self.keys[high]
        rate = 0.0 if low == high else (now - self.frames[low]) / (self.frames[high] - self.frames[low])
        turn = end[1] if float(np.dot(rotation, end[1])) >= 0 else -end[1]
        angle = float(np.arccos(min(float(np.dot(rotation, turn)), 1.0)))
        turn = (np.sin((1 - rate) * angle) * rotation + np.sin(rate * angle) * turn) / np.sin(angle) if (
            angle > 1e-6) else rotation + (turn - rotation) * rate
        return tuple(make_trs_matrix(tuple(position + (end[0] - position) * rate), tuple(turn),
                                     tuple(scale + (end[2] - scale) * rate)).T.ravel().tolist())


class PartKeys:
    """Stepped world-frame visibility. The mesh's part IDs are independent of LOD group indices."""

    def __init__(self, values):
        self.values = values
        if isinstance(values, list):
            values = {0: values}
        if not isinstance(values, dict):
            raise ValueError("enabled_parts needs an ID list or frame to ID list mapping")
        keys = {}
        for key, parts in values.items():
            if not str(key).isascii() or not str(key).isdecimal() or str(int(key)) != str(key) or int(key) in keys:
                raise ValueError("enabled_parts frames must be unique nonnegative integers")
            if parts is not None and (not isinstance(parts, list) or any(
                    type(p) is not int or not 0 <= p <= 0xffffffff for p in parts)):
                raise ValueError("enabled_parts needs unsigned part IDs or null for all parts")
            keys[int(key)] = None if parts is None else frozenset(parts)
        self.frames, self.keys = sorted(keys), keys

    def __call__(self, now, part):
        index = bisect.bisect_right(self.frames, now) - 1
        active = None if index < 0 else self.keys[self.frames[index]]
        return active is None or part in active


class CastJoints:
    __slots__ = ("names", "models", "owner", "partners")

    def __init__(self, names: tuple[str, ...], models: list[np.ndarray], owner: OwnerPath | None,
                 partners: dict[str, str]):
        self.names, self.models, self.owner, self.partners = names, models, owner, partners

    def __call__(self, now: int) -> dict[str, tuple[float, ...]]:
        rows = np.swapaxes(self.models[now], 1, 2).astype(np.float32)
        if self.owner is not None:
            rows = transform_product(rows, np.reshape(np.array(self.owner(now), np.float32), (4, 4)))
        return dict(zip(self.names, map(tuple, rows.reshape(-1, 16).tolist())))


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
