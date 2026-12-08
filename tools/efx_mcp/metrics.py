"""local-mhws: what an effect's emitters do over a playback, in numbers an agent can compare between edits."""
from __future__ import annotations

import numpy as np

ACTIONS = ("start", "pause_start", "step", "finish", "kill")


def _stats(rows: list[dict]) -> dict:
    if not rows:
        return {}
    size = np.array([[r["sizeScalar"] * s for s in r["size"][:2]] for r in rows], np.float64)
    color = np.array([r["color"] for r in rows], np.float64)
    alpha = np.array([r["alphaRate"] for r in rows], np.float64)
    speed = np.linalg.norm(np.array([r["velocity"] for r in rows], np.float64), axis=1)
    age = np.array([r["frame"] for r in rows], np.float64)
    return {"size_mean": size.mean(0).round(4).tolist(), "size_max": size.max(0).round(4).tolist(),
            "color_mean": color.mean(0).round(1).tolist(), "alpha_mean": round(float(alpha.mean()), 4),
            "speed_mean": round(float(speed.mean()), 5), "age_max": round(float(age.max()), 2)}


def _points(points) -> dict:
    points = np.asarray(points, np.float64).reshape(-1, 3) if len(points) else np.zeros((0, 3))
    if not len(points):
        return {"count": 0}
    return {"count": int(len(points)), "min": points.min(0).round(4).tolist(), "max": points.max(0).round(4).tolist(),
            "mean": points.mean(0).round(4).tolist()}


def timeline(document, host, frames: int, sample: int, actions: dict | None = None, packs: bool = False,
             hook=None, view=None, camera=None):
    """REasy's own Timeline for this document, as the editor's Stage builds it."""
    from file_handlers.efx.editor.library import Library
    from file_handlers.efx.editor.timeline import _timeline
    from file_handlers.efx.motion.rules import motion_rules
    from file_handlers.efx.playback.rules import playback_rules
    import file_handlers.efx.playback.timeline as playing
    version = document.effect.version
    motion, library = motion_rules(version), Library(host)
    asked = None if not actions else {int(frame): name for frame, name in actions.items()}
    for name in (asked or {}).values():
        if name not in ACTIONS:
            raise ValueError(f"an action is one of {ACTIONS}")
    from file_handlers.efx.motion.capture import shot   # the module holds a lazy proxy, not the function
    before = playing.shot
    if hook is not None:
        playing.shot = hook(shot)
    try:
        return _timeline(document.effect, playback_rules(version), sample, frames, asked, uvs=library.uvs,
                         found=library.found, files=library.effect, tables=library.table, motion=motion,
                         device=library.device(), resources=library.resource, camera=camera, view=view,
                         packs=library.packs(motion["draw"]) if packs and motion and "draw" in motion else None)
    finally:
        playing.shot = before


def played(document, host, frames: int, sample: int, every: int, only=None, actions=None) -> dict:
    records: dict[tuple[int, int], list[dict]] = {}
    tick = [0]

    def hook(original):
        def recorded(runs):
            runs = list(runs)
            for run in runs:
                motion = run.emitter.motion
                if motion is None or tick[0] % every and tick[0] != frames - 1:
                    continue
                live = [slot for slot, particle in enumerate(run.emitter.particles) if particle.alive]
                records[(tick[0], id(run.track))] = [motion.engine.record(slot) for slot in live]
            tick[0] += 1
            return original(runs)
        return recorded

    made = timeline(document, host, frames, sample, actions, hook=hook)
    wanted = None if not only else {str(one) for one in only}
    emitters = []
    for track in made.tracks:
        name = track.container.name
        if wanted is not None and name not in wanted and str(track.index) not in wanted:
            continue
        running = [frame for frame, shot in enumerate(made.shots) if any(t is track for t, _, _ in shot)]
        samples = []
        for frame, shot in enumerate(made.shots):
            if frame % every and frame != len(made.shots) - 1:
                continue
            held = next((points for t, _, points in shot if t is track), None)
            if held is None:
                continue
            row = {"frame": frame, **_points(held)}
            row.update(_stats(records.get((frame, id(track)), [])))
            samples.append(row)
        peak = max((s["count"] for s in samples), default=0)
        emitters.append({
            "index": track.index, "name": name,
            "status": {"not_built": list(track.unbuilt), "not_drawn": list(track.undrawn),
                       "scripts_not_run": list(track.unrun), "files_not_found": list(track.unfound),
                       "notes": [list(n) if isinstance(n, tuple) else n for n in track.notes]},
            "first_frame": running[0] if running else None, "last_frame": running[-1] if running else None,
            "peak_count": peak, "samples": samples})
    return {"frames_played": len(made.shots), "ends_at": made.end if not made.cut else None,
            "runs_until_told": bool(made.cut), "emitters": emitters}
