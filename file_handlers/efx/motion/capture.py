"""See docs/internals/efx-motion.md, Capture."""

from __future__ import annotations

import numpy as np

NONE = np.zeros((0, 3), np.float32)


def transformed_box(bounds, worlds):
    """World AABB of affine 3x4 transforms, including reflected or nonuniform scales."""
    if not len(worlds):
        return None
    low, high = np.asarray(bounds, np.float32)[:, :3]
    if not np.all(low <= high):
        return None
    # Inactive instance slots have no basis. A zero translation is perfectly valid.
    linear = worlds[:, :, :3]
    mid = linear @ ((low + high) * 0.5) + worlds[:, :, 3]
    radius = np.abs(linear) @ ((high - low) * 0.5)
    valid = np.any(linear, axis=(1, 2)) & np.isfinite(mid).all(1) & np.isfinite(radius).all(1)
    if valid.any():
        return np.array([(mid - radius)[valid].min(0), (mid + radius)[valid].max(0)])
    return None


def mesh_worlds(data):
    # World and InstanceWorldInfo have two row-major 3x4 matrices per 128-byte row.
    return np.ndarray((len(data) // 128, 3, 4), "<f4", data, strides=(128, 16, 4))


def mesh_bounds(draws, resource, animated=()):
    """Use the mesh's own bounds and transforms. Each GPU part shares one set of instances."""
    models = {}
    placeholders = {(t.top_index, t.index) for t in animated}
    for frame in draws:
        seen = set()
        for draw in frame:
            if ((draw.top_index, draw.track) in placeholders
                    and draw.mesh.casefold().endswith("/11_cm_null_00.mesh")):
                continue
            if draw.run is not None:
                key = id(draw.run), draw.updates
                if key not in seen:
                    seen.add(key)
                    if (box := draw.run.mesh_boxes.get(draw.updates - 1)) is not None:
                        yield box
                continue
            if not draw.world or len(draw.world) % 128:
                continue
            if draw.mesh not in models:
                model = resource(draw.mesh)
                models[draw.mesh] = model.meshes[0].bounding_box if model and model.meshes else None
            bounds = models[draw.mesh]
            if bounds is not None and (box := transformed_box(bounds, mesh_worlds(draw.world))) is not None:
                yield box


def strip_bounds(draws):
    """Bounds from the CPU strip vertices. A ribbon can extend metres beyond its one live slot."""
    for frame in draws:
        for draw in frame:
            # fastparticles.put_vertex stores the world anchor after the slot,
            # then the signed offset used to extrude the two sides at byte 28.
            # motion_trails instead supplies already separated points.
            if not draw.indices or draw.stride not in (36, 48) or not draw.instances:
                continue
            count = len(draw.instances) // draw.stride
            points = np.ndarray((count, 3), "<f4", draw.instances, 4, (draw.stride, 4))
            radius = np.abs(np.ndarray((count, 1), "<f2", draw.instances, 28, (48, 2))) if draw.stride == 48 else 0
            box = np.array([(points - radius).min(0), (points + radius).max(0)])
            if np.isfinite(box).all():
                yield box


def shot(runs) -> list[tuple]:
    out = []
    for run in runs:
        motion, device = run.emitter.motion, run.emitter.device
        if run.emitter.drawn:
            live = [slot for slot, particle in enumerate(run.emitter.particles) if particle.alive]
            out.append((run.track, np.array(motion.engine.final(), np.float32).reshape(4, 4),
                        (device, device.shown) if device is not None else
                        np.frombuffer(motion.engine.world(live), np.float32).reshape(-1, 3)))
    return out


def resolved(shots: list[list[tuple]]) -> list[list[tuple]]:
    done = {}
    for held in shots:
        for at, (track, final, points) in enumerate(held):
            if isinstance(points, tuple):
                device, index = points
                if id(device) not in done:
                    done[id(device)] = device.finish()
                held[at] = (track, final, NONE if index is None else done[id(device)][index])
    return shots


def locus(motion) -> np.ndarray:
    rule = motion.rules["locus"]
    made = motion.engine.locus(motion.keys.index(rule["step"]), rule["count"], motion.seeds.seed, motion.seeds.state)
    # Some emitter shapes yield non-finite helper samples even when live particles
    # are valid. Keep them out of both Stage fitting and the Marks overlay.
    if made is not None:
        points = np.frombuffer(made, np.float32).reshape(-1, 3)
        valid = np.isfinite(points).all(axis=1)
        if valid.any():
            return points if valid.all() else points[valid]
    return np.zeros((1, 3), np.float32)
