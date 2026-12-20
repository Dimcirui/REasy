"""Compare independent edits of the same document at matched frames, sample and camera."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from .experiment import apply, check, scratch
from .session import AgentError, plain
from .trace import frame_numbers

RENDER = ("width", "height", "yaw", "pitch", "position", "zoom", "background", "exposure", "global4_x",
          "lighting", "ground_depth", "triangle_depth", "checkerboard", "only", "lighting_samples", "vertex_samples",
          "vertex_fields")


def _rgb(path):
    from PySide6.QtGui import QImage
    image = QImage(path).convertToFormat(QImage.Format.Format_RGBA8888)
    if image.isNull():
        raise AgentError(f"cannot read render {path}")
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)[:, :, :3].copy()


def image_delta(before, after, control, tolerance):
    if "path" not in before or "path" not in after:
        return {"error": before.get("error") or after.get("error") or "image unavailable"}
    original = _rgb(before["path"])

    def difference(info):
        other = _rgb(info["path"])
        if other.shape != original.shape or before["camera"] != info["camera"]:
            raise AgentError("mismatched camera or image dimensions")
        return np.abs(np.subtract(original, other, dtype=np.int16))

    delta = difference(after)
    changed = delta.max(axis=2) > tolerance
    pixels = int(np.count_nonzero(changed))
    result = dict(changed=pixels, max_delta=int(delta.max()), mean_abs=float(delta.mean()))
    if pixels:
        y, x = np.flatnonzero(changed.any(axis=1)), np.flatnonzero(changed.any(axis=0))
        result["bounds"] = [int(x[0]), int(y[0]), int(x[-1]), int(y[-1])]
    if control and "path" in control:
        noise = difference(control).max(axis=2) > tolerance
        result["outside_repeat"] = int(np.count_nonzero(changed & ~noise))
    return result


def _changes(before, after, epsilon):
    """Report the largest observed change per field, retaining an example slot and the actual values."""
    signals = {}

    def close(a, b):
        if a == b:
            return True
        if isinstance(a, (float, int)) and isinstance(b, (float, int)):
            return abs(a - b) <= epsilon
        return (isinstance(a, list) and isinstance(b, list) and len(a) == len(b)
                and all(close(x, y) for x, y in zip(a, b)))

    def collect(key, left, right, slot=None):
        if left == right:
            return
        if key.startswith(("gpu.", "gpu_items.")) and isinstance(left, dict) and isinstance(right, dict):
            # Packed flags, indices and half floats need an exact comparison. Keep
            # the first changed slot and just the differing words for large items.
            if "u32" in left and "u32" in right and len(left["u32"]) == len(right["u32"]):
                changed = [i for i, (a, b) in enumerate(zip(left["u32"], right["u32"])) if a != b]
                if changed and key not in signals:
                    change = signals[key] = dict(offsets=[4 * i for i in changed],
                                                 xor=[left["u32"][i] ^ right["u32"][i] for i in changed])
                    for label, data in (("before", left), ("after", right)):
                        change[label] = {k: [data[k][i] for i in changed] for k in ("u32", "f32")}
                    if slot is not None:
                        change["slot"] = slot
                collect(f"{key}.tail", left.get("tail"), right.get("tail"), slot)
                return
        if isinstance(left, dict) and isinstance(right, dict):
            for k in sorted(left.keys() | right.keys()):
                collect(f"{key}.{k}" if key else k, left.get(k), right.get(k), slot)
            return
        if key.startswith("ribbon.") and isinstance(left, list) and isinstance(right, list) and (
                left and isinstance(left[0], list) or right and isinstance(right[0], list)):
            # One representative changed joint instead of thousands of control points.
            changed = [i for i in range(max(len(left), len(right)))
                       if i >= min(len(left), len(right)) or not close(left[i], right[i])]
            if len(changed) > signals.get(key, {}).get("changed_points", 0):
                i = changed[0]
                signals[key] = dict(slot=slot, index=i, changed_points=len(changed),
                                    before=left[i] if i < len(left) else None,
                                    after=right[i] if i < len(right) else None)
            return
        if isinstance(left, list) and isinstance(right, list) and left and isinstance(left[0], dict):
            for i in range(max(len(left), len(right))):
                collect(f"{key}[{i}]", left[i] if i < len(left) else None, right[i] if i < len(right) else None, slot)
            return
        if key.startswith(("expressions.", "instances.")) and close(left, right):
            return
        item = dict(before=left, after=right)
        if isinstance(left, (float, int)) and isinstance(right, (float, int)):
            item["max_delta"] = abs(left - right)
        elif isinstance(left, list) and isinstance(right, list) and len(left) == len(right) and all(
                isinstance(v, (float, int)) for v in left + right):
            item["max_delta"] = max(abs(a - b) for a, b in zip(left, right))
        if item.get("max_delta", math.inf) <= epsilon:
            return
        if slot is not None:
            item["slot"] = slot
        if key not in signals or item.get("max_delta", math.inf) > signals[key].get("max_delta", math.inf):
            signals[key] = item

    for key in ("ended", "active", "count", "stats", "transform", "material", "trigger", "listener", "hqss", "fluid",
                "surface", "cpu_events", "point_list", "gpu_items", "gpu_emitter", "gpu_unavailable", "bolt_impacts",
                "subscene_draws", "parameters", "terminal_joint", "expressions", "instances", "wind_field",
                "collision_influence", "vortexel_colliders", "vortexel_pairs", "particle_lighting", "radial_pass",
                "shaken_camera", "children", "seeds", "vertex_output", "visibility"):
        collect(key, before.get(key), after.get(key))
    if "constants" in before and "constants" in after:
        left, right = before["constants"], after["constants"]
        for name in sorted(left.keys() | right.keys()):
            a, b = left.get(name), right.get(name)
            if a != b:
                change = signals[f"constants.{name}"] = dict(before=a, after=b)
                if a and b and len(a["u32"]) == len(b["u32"]):
                    change["xor"] = [x ^ y for x, y in zip(a["u32"], b["u32"])]
    elif "constants" in before or "constants" in after:
        collect("constant_source", before.get("constant_source"), after.get("constant_source"))
    left, right = ({p["slot"]: p for p in row.get("particles", ())} for row in (before, after))
    if left.keys() != right.keys():
        signals["slots"] = dict(before=sorted(left), after=sorted(right))
    for slot in sorted(left.keys() & right.keys()):
        if left[slot]["alive"] != right[slot]["alive"]:
            collect("alive", left[slot]["alive"], right[slot]["alive"], slot)
        else:
            collect("", left[slot], right[slot], slot)
    return signals


def _save(directory, filename, data):
    path = directory / filename
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf8")
    return str(path)


def compared(session, name, which, frames, variants, sample=0, scene=None, actions=None, repeat=True,
             out=None, render=None, slots=None, limit=4, epsilon=1e-6, pixel_tolerance=0, constants=None,
             ribbons=False, fluid=False, gpu_items=None, expressions=None, instances=None, children=None,
             visibility=False):
    frames = frame_numbers(frames)
    if not variants or not isinstance(variants, list):
        raise AgentError("provide at least one variant")
    if not math.isfinite(epsilon) or epsilon < 0 or not 0 <= pixel_tolerance <= 255:
        raise AgentError("epsilon must be nonnegative and pixel_tolerance in 0..255")
    if render is not None and (not out or not isinstance(render, dict) or render.keys() - set(RENDER)):
        raise AgentError(f"render requires out and accepts {RENDER}")
    held = session._doc(name)
    target = session.container(name, "emitters", which)
    if target.header.get("root"):
        raise AgentError("choose an emitter with particle slots")
    index = held.document.effect.emitters.index(target)
    directory = Path(out).resolve() if out else None
    scene, render = scene or {}, dict(render or {})
    if visibility is not False:
        from .occlusion import settings
        visibility = settings(visibility, render if out else None)
    size = (render.pop("width", 640), render.pop("height", 360))
    if "only" in render and not isinstance(render["only"], list):
        raise AgentError("render.only requires a list of emitters")
    runs = [("base", {})] + ([("repeat", {})] if repeat else [])
    for i, variant in enumerate(variants):
        if not isinstance(variant, dict) or variant.keys() - {"label", "edits", "scene"}:
            raise AgentError(f"variant {i} accepts label, edits and scene")
        runs.append((f"v{i + 1:02d}", variant))
    if directory and any("camera" in src for src in [scene, *(v.get("scene", {}) for _, v in runs)]):
        raise AgentError("use render.position, yaw and pitch to set the common capture camera")
    camera = None
    report = dict(path=held.path, container=index, name=target.name, frames=frames, sample=sample, scene=scene,
                  actions=actions, slots=slots, limit=limit, epsilon=epsilon, pixel_tolerance=pixel_tolerance,
                  render=dict(**render, width=size[0], height=size[1]) if directory else None, variants=[])
    if constants:
        report["constants"] = constants
    if ribbons:
        report["ribbons"] = True
    if fluid:
        report["fluid"] = True
    if gpu_items:
        report["gpu_items"] = gpu_items
    if expressions:
        report["expressions"] = expressions
    if instances:
        report["instances"] = instances
    if children is not None:
        report["children"] = children
    baseline, original_images, noise, control = {}, {}, {}, {}
    for folder, variant in runs:
        with scratch(session, name) as key:
            edits = variant.get("edits", [])
            apply(session, key, index, edits, original=name)
            warnings = check(session, key)
            environment = scene | variant.get("scene", {})
            row = dict(id=folder, label=variant.get("label", folder), edits=edits, warnings=warnings, samples=[])
            images = {}
            if directory:
                destination = directory / folder
                options = {"only": [index]} | render | (camera or {})
                result = session.render(key, frames, str(destination), size=size, fit="all", sample=sample,
                                        scene=environment, actions=actions, **options)
                images = {im["frame"]: im for im in result["images"]}
                if camera is None:
                    first = next((im for im in images.values() if "camera" in im), result["camera"])
                    first = first.get("camera", first)
                    camera = {k: first[k] for k in ("yaw", "pitch", "position")}
                    report["camera"] = camera
                environment = environment | {"camera": camera | {"size": list(size)}}
                row["render"] = _save(destination, "render.json", result)
                row["not_drawn"] = result["not_drawn"]
                if "prepared_indirect" in result:
                    row["prepared_indirect"] = result["prepared_indirect"]
            trace = session.trace(key, index, frames, sample=sample, scene=environment, actions=actions,
                                  slots=slots, limit=limit, fields=["*"], materials=True, statistics=True,
                                  constants=constants, ribbons=ribbons, fluid=fluid, gpu_items=gpu_items,
                                  expressions=expressions, instances=instances, children=children, visibility=visibility,
                                  _draw_cameras={n: im["draw_camera"] for n, im in images.items() if "draw_camera" in im})
            if "child_tracks" in trace:
                row["child_tracks"] = trace["child_tracks"]
            if gpu_items:
                row["gpu_layout"] = trace["gpu_layout"]
            if "evaluation_layout" in trace:
                row["evaluation_layout"] = trace["evaluation_layout"]
            if directory:
                row["trace"] = _save(destination, "trace.json", trace)
            row.update(status=trace["status"], scene=trace["scene"])
            for current in trace["samples"]:
                at = current["frame"]
                if "particle_lighting" in images.get(at, {}):
                    current = current | {"particle_lighting": images[at]["particle_lighting"]}
                if "vertex_output" in images.get(at, {}):
                    current = current | {"vertex_output": images[at]["vertex_output"]}
                if "radial_blur" in images.get(at, {}):
                    current = current | {"radial_pass": images[at]["radial_blur"]}
                if "camera_shake" in images.get(at, {}):
                    current = current | {"shaken_camera": images[at]["camera_shake"]}
                entry = {k: current[k] for k in ("frame", "ended", "active", "count", "stats", "trigger", "listener",
                                                 "hqss", "fluid", "surface", "cpu_events", "point_list",
                                                 "gpu_emitter", "gpu_unavailable", "bolt_impacts", "subscene_draws",
                                                 "parameters", "terminal_joint", "expressions", "instances", "wind_field",
                                                 "collision_influence", "vortexel_colliders", "vortexel_pairs",
                                                 "particle_lighting", "children", "seeds", "vertex_output", "visibility")
                         if k in current}
                entry["draws"] = len(current.get("draws", ()))
                if "constant_source" in current:
                    entry["constant_source"] = current["constant_source"]
                    if folder == "base" and "*" not in constants:
                        entry["constants"] = current["constants"]
                if at in images:
                    entry["image"] = {k: v for k, v in images[at].items()
                                      if k in ("path", "error", "pixels", "failures", "missing_textures", "draws",
                                               "radial_blur", "camera_shake")}
                if folder == "base":
                    baseline[at] = current
                else:
                    base = baseline[at]
                    diff = _changes(base, current, epsilon)
                    entry["changes"] = diff
                    entry["draw_metadata_changed"] = base.get("draws") != current.get("draws")
                    if folder == "repeat":
                        noise[at] = set(diff)
                    elif repeat:
                        entry["also_changed_in_repeat"] = sorted(diff.keys() & noise[at])
                    if directory:
                        entry["pixels"] = image_delta(original_images[at], images[at], control.get(at), pixel_tolerance)
                row["samples"].append(entry)
            if folder == "base":
                report["base"], original_images = row, images
            elif folder == "repeat":
                report["repeat"], control = row, images
            else:
                report["variants"].append(row)
    report = plain(report, None)
    if directory:
        report["report"] = _save(directory, "comparison.json", report)
    return report
