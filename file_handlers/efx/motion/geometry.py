"""World-space external collision surfaces shared by Stage and the offline tools."""
from __future__ import annotations

lazy import numpy as np


def triangle_solid(values, label="triangles"):
    import fastparticles

    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError(f"{label} needs a nonempty array of three XYZ points per triangle")
    points = np.asarray(values)
    if points.ndim != 3 or points.shape[1:] != (3, 3) or points.dtype.kind not in "fiu":
        raise ValueError(f"{label} needs three numeric XYZ points per triangle")
    with np.errstate(over="ignore"):
        points = np.ascontiguousarray(points, dtype=np.float32)
    if not np.isfinite(points).all():
        raise ValueError(f"{label} needs finite float32 coordinates")
    a, b, c = np.moveaxis(points.astype(np.float64), 1, 0)
    if not np.any(np.cross(b - a, c - a), axis=1).all():
        raise ValueError(f"{label} cannot contain degenerate faces")
    return fastparticles.Solid(points.reshape(-1, 3))
