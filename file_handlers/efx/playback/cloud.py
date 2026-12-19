"""External world-space point transforms for Wilds PointCloudEmitter."""
from __future__ import annotations

from bisect import bisect_right

lazy import numpy as np


def list_id(item):
    return item["pointListID"] if item.get("usePointListID") else 0


def _keys(values):
    keys = {}
    if not isinstance(values, dict):
        raise ValueError("point_clouds needs a map of list IDs to arrays or frame maps")
    for key, value in values.items():
        if (not str(key).isascii() or not str(key).isdecimal() or str(int(key)) != str(key)
                or int(key) in keys or int(key) > 0xffffffff):
            raise ValueError("point_clouds needs unique unsigned list IDs and frames")
        keys[int(key)] = value
    return keys


def transform(raw, label):
    """Stage row-vector convention, rotation and positive scale with no shear."""
    values = np.asarray(raw)
    if values.dtype.kind not in "fiu" or not np.isfinite(values).all():
        raise ValueError(f"{label} needs finite numbers")
    if values.shape == (3,):
        matrix = np.eye(4)
        matrix[3, :3] = values
    elif values.shape in ((4, 4), (16,)):
        matrix = values.astype(np.float64).reshape(4, 4)
        if not np.allclose(matrix[:, 3], [0, 0, 0, 1]) or np.linalg.det(matrix[:3, :3]) <= 0:
            raise ValueError(f"{label} needs an affine matrix with positive scale")
        axes = matrix[:3, :3] / np.linalg.norm(matrix[:3, :3], axis=1)[:, None]
        if not np.allclose(axes @ axes.T, np.eye(3), atol=1e-5):
            raise ValueError(f"{label} cannot contain shear")
    else:
        raise ValueError(f"{label} needs [x, y, z] or a row-vector 4x4 matrix")
    return matrix


def _matrices(raw):
    if not isinstance(raw, list):
        raise ValueError("point_clouds needs an array of points at each frame")
    with np.errstate(over="ignore"):
        rows = np.asarray([transform(row, f"point_clouds point {i}") for i, row in enumerate(raw)], np.float32)
    if not np.isfinite(rows).all() or len(rows) and (np.linalg.det(rows[:, :3, :3].astype(np.float64)) <= 0).any():
        raise ValueError("point_clouds needs finite nonsingular float32 transforms")
    return rows.tobytes()


class Points:
    """Stepped world frames. An empty key clears the list until the next key."""

    def __init__(self, values):
        keyed = {0: values} if isinstance(values, list) else _keys(values)
        self.frames = sorted(keyed)
        self.blocks = tuple(_matrices(keyed[t]) for t in self.frames)

    def at(self, now):
        index = bisect_right(self.frames, now) - 1
        if index < 0:
            return b"", b""
        current = self.blocks[index]
        if now == self.frames[index] and now:
            return current, self.blocks[index - 1] if index else b""
        return current, current

    def pack(self, unified):
        # EmitCS indexes the previous list immediately after the current one.
        # Two copies per key in reverse order cover both the transition and the
        # held frames. Each frame's packed parameters remain valid on replay.
        offsets = [0] * len(self.frames)
        for i in reversed(range(len(self.frames))):
            offsets[i] = len(unified)
            unified.extend(self.blocks[i])
            unified.extend(self.blocks[i])

        def parameters(now):
            index = bisect_right(self.frames, now) - 1
            current, previous = self.at(now)
            offset = offsets[index] if index >= 0 else 0
            if current is not previous:
                offset += len(current)
            return {"@cloudOffset": offset, "@points": len(current) // 64, "@previous": len(previous) // 64}
        return parameters


class PointClouds:
    def __init__(self, values):
        self.values = values
        self.lists = {index: Points(data) for index, data in _keys(values).items()}

    def lookup(self, item):
        return self.lists.get(list_id(item))
