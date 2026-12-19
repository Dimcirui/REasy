"""Offline approximation for Wilds PtLightningBranchAction on a live bolt."""

from __future__ import annotations

import math

lazy import fastparticles
lazy import numpy as np


def along(joints: list, ratio: float):
    # Segments are normalized before stretch, just like the ribbon UVs. The
    # world points move during stretch, the normalized coordinate stays fixed.
    start = 0.
    for left, right in zip(joints, joints[1:]):
        length = left[3]
        if length <= 0 or not math.isfinite(length):
            continue
        if start + length >= ratio:
            blend = max(0., (ratio - start) / length)
            point = tuple(a + blend * (b - a) for a, b in zip(left[0], right[0]))
            tone = (1 - blend) * (left[5] >> 24) + blend * (right[5] >> 24)
            return point, tone / 255
        start += length
    return joints[-1][0], (joints[-1][5] >> 24) / 255


def intensity(bolt: dict, record: dict, fields: dict, particle, ratio: float) -> float:
    # RibbonAcRiDefault VS computes 1 + (u - alpha) / -fade on appearance
    # and (u - alpha) / fade on disappearance. PS clamps after interpolation.
    # The action's choice of threshold signal is inferred from these inputs.
    rising = fields["enableAppearAnimation"] and particle.state in (2, 3)
    fading = fields["enableVanishAnimation"] and particle.state == 8
    if rising or fading:
        t = (ratio - bolt["alpha"]) / max(bolt["fade"], 2. ** -24)
        factor = 0. if particle.state == 2 else min(1., max(0., 1 - t if rising else t))
    else:
        factor = particle.alpha / 255
    return factor * (record["vanish"] / 255) * (record["color"][3] / 255) * record["alphaRate"]


def owner(record: dict, point: tuple, ignore_rotation: bool) -> tuple:
    # As in PtLife, keep the parent transform and optionally compose the
    # particle rotation. The branch location itself is already in world space.
    matrix = np.array(record["transform"], np.float32).reshape(4, 4)
    if not ignore_rotation:
        angle = tuple(a + b for a, b in zip(record["rotation"], record["rotationOffset"]))
        turn = np.array(fastparticles.rotation(angle, record["rotationOrder"]), np.float32).reshape(3, 3)
        matrix[:3, :3] = turn @ matrix[:3, :3]
    matrix[3, :3] = point
    return tuple(matrix.ravel().tolist())
