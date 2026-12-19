"""Optional depth-only ground for Wilds effect previews. No G-buffer or scene colour is fabricated."""
from __future__ import annotations

import struct

import numpy as np

from file_handlers.mmtr.light_passes import _BEHIND_VERTEX, _compiled
from file_handlers.mmtr.material_preview import (
    RANGE_CBV, SHADER_VISIBILITY, _NO_DEPTH_STENCIL, _RASTERIZER, _TRIANGLE_LIST)
from file_handlers.sdf.sdf_file import COMPARE_GREATER_EQUAL

_PIXEL = """
cbuffer Ground : register(b0) { float4 plane; };
float main(float4 at : SV_Position) : SV_Depth
{
    float z = dot(plane.xyz, float3(at.xy, 1.0));
    if (z <= 0.0 || z > 1.0)
        discard;
    return z;
}
"""


def pixel_plane(camera, height: float, size: tuple[int, int]) -> tuple[float, float, float]:
    """Intersect y = height with each camera ray. Reversed clip depth is affine in pixel coordinates."""
    view_projection = camera.view_matrix().T @ camera.projection()
    x, y, z, w = np.linalg.solve(view_projection, (0.0, 1.0, 0.0, -height))
    if abs(z) < 1e-9:   # plane edge-on through the eye
        return 0.0, 0.0, 0.0
    return -2 * x / (size[0] * z), 2 * y / (size[1] * z), (x - y - w) / z


class GroundDepth:
    """Draw after the clear background, before transparent effects and their depth snapshots."""

    def __init__(self, lit, height: float):
        self.scene, self.height = lit.scene, height
        self.target = self.step = None

    def constants(self):
        return struct.pack("<3f4x", *pixel_plane(self.scene.camera, self.height, self.scene.size))

    def steps(self):
        scene = self.scene
        key = scene.depth, scene.size
        if key != self.target:
            device = scene.device
            plane = device.following(("efx_ground", self.height), self.constants)
            job = {"vertex_shader": _compiled(_BEHIND_VERTEX, "vs_5_0"),
                   "pixel_shader": _compiled(_PIXEL, "ps_5_0"),
                   "vertex_buffers": [], "elements": [], "indices": None, "topology": _TRIANGLE_LIST,
                   "draw": (3, 1, 0, 0, 0), "rasterizer": _RASTERIZER,
                   "depth_stencil": (1, 1, COMPARE_GREATER_EQUAL, *_NO_DEPTH_STENCIL[3:]),
                   "blend": (0, 0, []), "heap": [],
                   "tables": [(RANGE_CBV, 0, 0, 1, 0, SHADER_VISIBILITY["pixel"], ((0, plane),))]}
            self.step = scene.target_steps(job, [], scene.size, scene.depth)
            self.target = key
        return self.step
