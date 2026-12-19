"""See docs/internals/efx-motion.md, Capture."""

from __future__ import annotations

import numpy as np

NONE = np.zeros((0, 3), np.float32)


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
    return np.zeros((1, 3), np.float32) if made is None else np.frombuffer(made, np.float32).reshape(-1, 3)
