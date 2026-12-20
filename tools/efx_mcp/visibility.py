"""Interpret packed Wilds billboard fade inputs at particle centers, before texture and depth tests."""
from __future__ import annotations

import math

import numpy as np

from .trace import read_constants

# Shared operations in Billboard3D and BillboardShader. The recorded draw
# contains the post-expression constants (cosines, inverse ranges and flags).
_FIELDS = {
    "pos": ("cbEmitterPos", "emitterPos"),
    "flags": ("cbEffect3DFlags", "gpuEffectFlag"),
    "blend": ("cbEffect3DFlags2", "gpuEffectFlag"),
    "depth": ("cbFadeDepth", "fadeDepth"),
    "scale": ("cbScaleByDepthScale", "scaleByDepthScale"),
    "limits": ("cbScaleByDepthDepth", "scaleByDepthDepth"),
    "enable": ("cbFadeEnableAngle", "fadeEnableAngle"),
    "axis": ("cbFadeConeDir", "fadeConeDir"),
    "cone": ("cbFadeCone", "fadeCone"),
    "spread": ("cbFadeSpread", "fadeSpread"),
    "rate": ("cbFadeAlphaRate", "fadeAlphaRate"),
    "pt_enable": ("cbPtFadeEnableAngle", "fadeEmitterEnableAngle"),
    "pt_cone": ("cbPtFadeCone", "fadeEmitterCone"),
    "pt_spread": ("cbPtFadeSpread", "fadeEmitterSpread"),
    "pt_rate": ("cbPtFadeAlphaRate", "fadeEmitterAlphaRate"),
    "start": ("cbPtFadeinStart", "fadeEmitterFadeinStart"),
    "end": ("cbPtFadeinEnd", "fadeEmitterFadeinEnd"),
    "offset": ("cbOcclusionSphereOffset", "occlusionSphereOffset"),
    "radius": ("cbOcclusionSphereRadius", "occlusionSphereRadius"),
    "minimum": ("cbOcclusionSizeRate", "occlusionSizeRate"),
}


def _sat(v):
    return min(1., max(0., v))


def _depth(w, limits):
    low, near, far, high = limits
    if w < low or w > high:
        return 0.
    if w < near:
        return (w - low) / (near - low)
    if w > far:
        return 1 - (w - far) / (high - far)
    return 1.


def _scale(w, limits, amounts):
    inv_near, near, far, inv_far = limits
    if w >= far:
        return 1 + amounts[1] * (_sat((w - far) * inv_far) if inv_far else 1.)
    return 1 + amounts[0] * (_sat((near - w) * inv_near) if inv_near else float(w <= near))


def _unit(v):
    length = math.hypot(*v)
    return v / length if length else None


def _cone(score, cone, spread, rate, inverse=False):
    if score is None:
        value = 0.
    elif score >= cone:
        value = 1.
    elif score < spread:
        value = 0.
    else:
        value = (score - spread) / (cone - spread)
    return rate + (1 - rate) * (1 - value if inverse else value)


def _angles(camera, point, c):
    flags = c["flags"]
    target = point if flags & 1 else c["pos"]
    look = _unit(camera - target)
    score = float(look @ c["axis"]) if look is not None else None
    if flags & 4 and score is not None:
        score = abs(score)
    angle = _cone(score, c["cone"], c["spread"], c["rate"], flags & 2)
    amount = c["enable"]
    angle = (1 - amount) + amount * angle

    offset = camera - c["pos"]
    look, ray = _unit(offset), _unit(point - c["pos"])
    dot = float(look @ ray) if look is not None and ray is not None else None
    radial = _cone(dot, c["pt_cone"], c["pt_spread"], c["pt_rate"])
    end = c["end"]
    close = 1 - _sat((math.hypot(*offset) - end) / (max(c["start"], end + .01) - end))
    other = c["pt_enable"]
    radial = (1 - other) + other * _sat(radial + (1 - c["pt_rate"]) * close)

    # The choice uses the enable-weighted scores, not a min/max of
    # the resulting alphas. A disabled cone can still win in mode 1.
    first, second = (angle + 1) * amount, (radial + 1) * other
    blend = (angle if first >= second else radial, angle if first <= second else radial, angle * radial, 1.)
    return dict(angle_score=score, angle_alpha=angle, emitter_score=dot, emitter_alpha=radial,
                angle_blend=blend[c["blend"]])


def _sample(particle, camera, viewport, size, c, instances, occlusion):
    point = np.asarray(particle["world"], np.float64)
    if not np.isfinite(point).all():
        return dict(slot=particle["slot"], unavailable="non-finite world position")
    x, y, z, w = (*point, 1.) @ viewport
    pixel = [(1 + x / w) * size[0] * .5, (1 - y / w) * size[1] * .5] if w > 0 else None
    inside = bool(w > 0 and abs(x) <= w and abs(y) <= w and 0 <= z <= w)
    angles = _angles(camera, point, c)
    depth = _depth(w, c["depth"])
    combined = depth * angles["angle_blend"]
    result = dict(slot=particle["slot"], w=w, pixel=pixel, inside=inside, depth_alpha=depth,
                  scale=_scale(w, c["limits"], c["scale"]), **angles, combined=combined)
    if occlusion is not None:
        taps = result["occlusion"] = occlusion.sample(x, y, w, c["offset"], c["radius"], c["minimum"],
                                                       instances is None)
        if "alpha" in taps:
            combined *= taps["alpha"]
            result["estimated_scale"] = result["scale"] * taps["scale"]
    # CPU packing applies life, vanish and alphaRate to the raw color
    # before quantization. Read the resulting byte and the actual sort order.
    if instances is not None:
        result["instance"], alpha = instances.get(particle["slot"], (None, 0))
    elif (color := particle.get("record", {}).get("color")) is not None:
        alpha = color[3]
    else:
        return result
    result.update(input_alpha=alpha / 255., estimated_alpha=alpha / 255. * combined)
    return result


def color_inputs(effect, index):
    from file_handlers.efx.playback.parameters import describe
    # Report known dependencies, not a claim that any particular input
    # caused the zero. Other color modifiers can change the same byte.
    return [dict(name=p["name"], kind=p["kind"], default=p["default"], item=r["type"], slot=r["slot"])
            for p in describe(effect)["parameters"] for r in p["readers"]
            if r["scope"] == "$root" and r["container"] == index
            and ("color" in r["slot"].lower() or "alpha" in r["slot"].lower())]


def inspect_centers(track, emitter, draws, particles, setup, rule, options, drawn=None):
    types = {t.type for t in track.container.items}
    if not types.intersection(("TypeGpuBillboard", "TypeBillboard3D")):
        return dict(unavailable="requires TypeBillboard3D or TypeGpuBillboard")
    if emitter is None or not any(not draw.nested for draw, _ in draws):
        result = dict(unavailable="no direct draw this frame")
        if "TypeBillboard3D" in types:
            zeros = [p["slot"] for p in particles if p["alive"] and
                     (color := p.get("record", {}).get("color")) is not None and color[3] == 0]
            if zeros:
                result["zero_color_slots"] = zeros
        return result
    gpu = "TypeGpuBillboard" in types
    names = {key: pair[int(gpu)] for key, pair in _FIELDS.items()}
    packet = read_constants(emitter, draws, set(names.values()))
    source = packet["constant_source"]
    if "unmatched" in source:
        return dict(unavailable="missing billboard constants", source=source)
    c = {}
    for key, name in names.items():
        data = packet["constants"][name]["u32" if key in ("flags", "blend") else "f32"]
        c[key] = data[0] if len(data) == 1 else data
    c["blend"] = (c["blend"] >> (29 if gpu else 22)) & 3
    view, camera = setup["view"], setup["camera"][3, :3].astype(np.float64)
    if drawn is not None:
        from file_handlers.engine_math import camera_world
        from file_handlers.mmtr.engine_buffers import Camera
        view = Camera(np.asarray(drawn["view"]), tuple(drawn["scale"]), drawn["near"], drawn["far"],
                      tuple(drawn["size"]), tuple(drawn["jitter"]))
        camera = camera_world(view.view)[3, :3].astype(np.float64)
    elif "temporal_sample" in options:
        from file_handlers.mmtr.temporal import jittered
        view = jittered(view, options["temporal_sample"])
    viewport = view.view_matrix().T @ view.projection()
    instances = None
    if not gpu:
        from file_handlers.efx.motion.draws import ordered
        draw = next(draw for draw, _ in draws if not draw.nested)
        data = ordered(draw, "instances", rule, view.view) if draw.sorting else draw.instances
        words = np.frombuffer(data, "<u4").reshape(-1, rule["stride"] // 4)
        instances = {int(r[0]): (i, int(r[4]) >> 24) for i, r in enumerate(words)}
        source.update(instances=len(words), vertices_per_instance=draw.vertices)
    occlusion = None
    if c["radius"] > 0:
        from .occlusion import DepthSamples
        occlusion = DepthSamples(setup, options, camera, view)
    slots = [_sample(p, camera, viewport, view.size, c, instances, occlusion) for p in particles if p["alive"]]
    result = dict(basis="particle center", source=source, draw_camera=drawn is not None,
                  size=view.size, jitter=view.jitter, angle_target="particle" if c["flags"] & 1 else "emitter",
                  inverse=bool(c["flags"] & 2), both_dirs=bool(c["flags"] & 4), blend=c["blend"],
                  angle_enable=c["enable"], emitter_enable=c["pt_enable"], depth=c["depth"],
                  occlusion_requested="FadeByOcclusion" in types, expanded_depth=gpu,
                  samples=slots, positive=sum(q.get("combined", 0) > 0 for q in slots))
    if occlusion is not None:
        result["occlusion"] = dict(radius=c["radius"], offset=c["offset"][:2], minimum=c["minimum"],
                                   applies_minimum=not gpu, **options)
    if slots and all("estimated_alpha" in q for q in slots):
        result["positive_alpha"] = sum(q["estimated_alpha"] > 0 for q in slots)
    return result
