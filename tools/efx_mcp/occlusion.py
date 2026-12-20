"""Reconstruct Wilds FadeByOcclusion taps against the optional static Stage depth inputs."""
from __future__ import annotations

import math

import numpy as np

from .session import AgentError


def settings(value, render=None):
    if value is False:
        return None
    options = dict(ground_depth=False, triangle_depth=False, taps=False)
    if value is not True:
        if not isinstance(value, dict):
            raise AgentError("visibility needs a boolean or options object")
        value = dict(value)
        if "temporal_sample" in value:
            from file_handlers.mmtr.temporal import FRAMES
            sample = value.pop("temporal_sample")
            if type(sample) is not int or not 0 <= sample < FRAMES:
                raise AgentError(f"temporal_sample must be an integer from 0 to {FRAMES - 1}")
            options["temporal_sample"] = sample
        if value.keys() - options.keys() or any(type(v) is not bool for v in value.values()):
            raise AgentError("visibility needs a boolean or ground_depth, triangle_depth and taps booleans")
        options.update(value)
    if render is not None:
        for key in ("ground_depth", "triangle_depth"):
            options[key] = render.get(key, False)
    return options


class DepthSamples:
    def __init__(self, setup, options, camera, view):
        self.view = view
        self.size, self.camera = view.size, camera
        self.plane = None
        if options["ground_depth"] and setup["world"] is not None:
            from file_handlers.mesh.scene_effect_ground import pixel_plane
            self.plane = pixel_plane(view, setup["world"], view.size)
        self.solids = [(name, setup[key]) for key, name in (("solid", "triangles"), ("enemy", "enemy_triangles"))
                       if options["triangle_depth"] and setup[key] is not None]
        self.details = options["taps"]
        self.projection = view.projection()
        self.turn = view.view[:, :3].T

    def _blocked(self, x, y, w):
        # textureLoad uses rounded integer pixel coordinates. Out-of-range
        # texture fetches return 0, unlike samples explicitly rejected by NDC.
        width, height = self.size
        if x >= width or y >= height:
            return None
        if self.plane is not None:
            a, b, c = self.plane
            depth = a * (x + .5) + b * (y + .5) + c
            if 0 < depth <= 1 and depth > self.projection[3, 2] / w - self.projection[2, 2]:
                return "ground"
        if self.solids and w > self.view.near:
            import fastparticles
            # Send the ray through the center of the addressed pixel. A
            # zero radius cast is two-sided and stops before the endpoint.
            ax, ay = self.view.scale
            jx, jy = self.view.jitter
            ray = self.turn @ (((2 * x + 1) / width - 1 + jx) / ax, (1 - (2 * y + 1) / height + jy) / ay, -1.)
            start = (self.camera + ray * self.view.near).tolist()
            end = (self.camera + ray * min(w, self.view.far)).tolist()
            for name, solid in self.solids:
                if fastparticles.cast(None, start, end, 0., solid) is not None:
                    return name
        return None

    def sample(self, x, y, w, offset, radius, minimum, gpu):
        if w <= 0:
            return dict(unavailable="center behind camera")
        width, height = self.size
        sx, sy = self.view.scale
        x, y = x / w, y / w
        dx, dy = offset[:2]
        angle = 0.
        positions = []
        for ring in range(3):
            distance = radius * (3 - ring) / 3
            angle += math.pi / 16
            for _ in range(8):
                positions.append((x + (dx + distance * math.cos(angle)) * sx / w,
                                  y + (dy + distance * math.sin(angle)) * sy / w))
                angle += math.pi / 4
        # Both programs add the last offset directly to NDC. Only the
        # preceding 24 samples project their offsets through the camera.
        positions.append((x + dx, y + dy))
        blocked, taps = {}, []
        for u, v in positions:
            px, py = int((1 + u) * width * .5 + .5), int((1 - v) * height * .5 + .5)
            reason = "outside" if abs(u) > 1 or abs(v) > 1 else self._blocked(px, py, w)
            if reason:
                blocked[reason] = blocked.get(reason, 0) + 1
            if self.details:
                taps.append(dict(pixel=[px, py], blocked=reason))
        visible = 25 - sum(blocked.values())
        factor = visible / 25
        # BillboardShader reads radius but does not load occlusionSizeRate.
        scale = 1. if gpu else minimum + (1 - minimum) * factor
        result = dict(visible=visible, blocked=blocked, alpha=factor, scale=scale)
        if self.details:
            result["taps"] = taps
        return result
