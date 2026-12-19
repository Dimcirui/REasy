"""Optional soft-particle ground and refraction checkerboard for Wilds effect previews."""
from __future__ import annotations

import struct

import numpy as np

from file_handlers.mmtr.light_passes import _BEHIND_VERTEX, _compiled
from file_handlers.mmtr.material_preview import (
    RANGE_CBV, SHADER_VISIBILITY, _NO_DEPTH_STENCIL, _RASTERIZER, _TRIANGLE_LIST, _UNBLENDED)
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

TILE = 24
_CHECKER = f"""
cbuffer Checker : register(b0) {{ float4 lightTile; }};
float4 main(float4 at : SV_Position) : SV_Target
{{
    uint2 tile = uint2(at.xy) / {TILE}u;
    if (((tile.x ^ tile.y) & 1u) == 0u)
        discard;
    return lightTile;
}}
"""


def pixel_plane(camera, height: float, size: tuple[int, int]) -> tuple[float, float, float]:
    """Intersect y = height with each camera ray. Reversed clip depth is affine in pixel coordinates."""
    view_projection = camera.view_matrix().T @ camera.projection()
    x, y, z, w = np.linalg.solve(view_projection, (0.0, 1.0, 0.0, -height))
    if abs(z) < 1e-9:   # plane edge-on through the eye
        return 0.0, 0.0, 0.0
    return -2 * x / (size[0] * z), 2 * y / (size[1] * z), (x - y - w) / z


class _Backdrop:
    def __init__(self, lit):
        self.scene = lit.scene
        self.target = self.step = None

    def _draw(self, pixel, binding, targets):
        scene = self.scene
        key = scene.depth, scene.size, targets
        if key != self.target:
            device = scene.device
            plane = device.following(binding, self.constants)
            job = {"vertex_shader": _compiled(_BEHIND_VERTEX, "vs_5_0"),
                   "pixel_shader": _compiled(pixel, "ps_5_0"),
                   "vertex_buffers": [], "elements": [], "indices": None, "topology": _TRIANGLE_LIST,
                   "draw": (3, 1, 0, 0, 0), "rasterizer": _RASTERIZER,
                   "depth_stencil": (1, int(not targets), COMPARE_GREATER_EQUAL, *_NO_DEPTH_STENCIL[3:]),
                   "blend": (0, 0, [_UNBLENDED] * len(targets)), "heap": [],
                   "tables": [(RANGE_CBV, 0, 0, 1, 0, SHADER_VISIBILITY["pixel"], ((0, plane),))]}
            self.step = scene.target_steps(job, targets, scene.size, scene.depth)
            self.target = key
        return self.step


class GroundDepth(_Backdrop):
    """Draw after the clear background, before transparent effects and their depth snapshots."""

    def __init__(self, lit, height: float):
        super().__init__(lit)
        self.height = height

    def constants(self):
        return struct.pack("<3f4x", *pixel_plane(self.scene.camera, self.height, self.scene.size))

    def steps(self):
        return self._draw(_PIXEL, ("efx_ground", self.height), [])


class Checkerboard(_Backdrop):
    """Write only at clear depth. The VFX downsample and colour copy see these tiles."""

    def __init__(self, lit, number: int):
        super().__init__(lit)
        self.lit, self.number = lit, number

    def constants(self):
        bright = sum(self.lit.light.behind) < 384
        return self.lit.background_color((179, 195, 213) if bright else (38, 51, 70))

    def steps(self):
        return self._draw(_CHECKER, ("efx_checker",), [self.lit.phase_targets(self.number)[0]])
