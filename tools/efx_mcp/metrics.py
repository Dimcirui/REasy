"""local-mhws: what an effect's emitters do over a playback, in numbers an agent can compare between edits."""
from __future__ import annotations

import numpy as np

ACTIONS = ("start", "pause_start", "pause", "resume", "step", "finish", "kill")


def player_actions(actions):
    asked = None if not actions else {int(frame): name for frame, name in actions.items()}
    for frame, name in (asked or {}).items():
        if frame < 0:
            raise ValueError("action frames must be non-negative")
        if name not in ACTIONS:
            raise ValueError(f"an action is one of {ACTIONS}")
    return asked


def _stats(rows: list[dict]) -> dict:
    if not rows:
        return {}
    size = np.array([[r["sizeScalar"] * s for s in r["size"][:2]] for r in rows], np.float64)
    color = np.array([r["color"] for r in rows], np.float64)
    alpha = np.array([r["alphaRate"] for r in rows], np.float64)
    life = np.array([r["life_alpha"] for r in rows], np.float64)
    speed = np.linalg.norm(np.array([r["velocity"] for r in rows], np.float64), axis=1)
    age = np.array([r["frame"] for r in rows], np.float64)
    return {"size_mean": size.mean(0).round(4).tolist(), "size_max": size.max(0).round(4).tolist(),
            "color_mean": color.mean(0).round(1).tolist(), "alpha_mean": round(float(alpha.mean()), 4),
            "life_alpha_mean": round(float(life.mean()), 2),
            "speed_mean": round(float(speed.mean()), 5), "age_max": round(float(age.max()), 2)}


def _points(points) -> dict:
    points = np.asarray(points, np.float64).reshape(-1, 3) if len(points) else np.zeros((0, 3))
    if not len(points):
        return {"count": 0}
    return {"count": int(len(points)), "min": points.min(0).round(4).tolist(), "max": points.max(0).round(4).tolist(),
            "mean": points.mean(0).round(4).tolist()}


def timeline(document, host, frames: int, sample: int, actions: dict | None = None, packs: bool = False,
             observe=None, view=None, camera=None, world=None, mirror=False, owner=None, wind=(0.0, 0.0, 0.0),
             mesh_timer="emitter", owner_mesh=None, joints=None, prepared=None, stable_slots=False, collision_stencil=0,
             solid=None, fluid_sources=(), enabled_parts=None, point_clouds=None, enemy=None, groups=None, decals=False,
             subscene_sources=(), light_scale=None, parameters=None, local_wind=True, wind_sources=(), indirect=None,
             particle_atlas=True, clusters=False, cluster_origin="authored", radial_blur=False, camera_shake=False,
             collision_material=None, dynamic_colliders=True, colliders=(), collider_sources=(), independent_seeds=False):
    """REasy's own Timeline for this document, as the editor's Stage builds it."""
    from file_handlers.efx.editor.library import Library
    from file_handlers.efx.editor.timeline import _timeline
    from file_handlers.efx.motion.rules import motion_rules
    from file_handlers.efx.playback.rules import playback_rules
    if frames < 1:
        raise ValueError("playback requires at least one frame")
    version = document.effect.version
    motion, library = motion_rules(version), Library(host)
    from .scene import owner_inputs
    mesh, cast = owner_inputs(library, owner, owner_mesh, joints)
    asked = player_actions(actions)
    return _timeline(document.effect, playback_rules(version), sample, frames, asked, uvs=library.uvs,
                     found=library.found, files=library.effect, tables=library.table, motion=motion,
                     device=library.device(), resources=library.resource, camera=camera, view=view,
                     observe=observe, world=world, mirror=mirror, owner=owner, wind=wind, mesh_timer=mesh_timer,
                     mesh=mesh, joints=cast, prepared=prepared, stable_slots=stable_slots,
                     independent_seeds=independent_seeds,
                     collision_stencil=collision_stencil, solid=solid, fluid_sources=fluid_sources,
                     collision_material=collision_material,
                     dynamic_colliders=dynamic_colliders, colliders=colliders, collider_sources=collider_sources,
                     subscene_sources=subscene_sources, local_wind=local_wind, wind_sources=wind_sources,
                     enabled_parts=enabled_parts, point_clouds=point_clouds, enemy=enemy, groups=groups,
                     parameters=parameters, indirect=indirect, particle_atlas=particle_atlas,
                     decal_source=library.decal if decals else None, light_scale=light_scale, clusters=clusters,
                     cluster_origin=cluster_origin, radial_blur=radial_blur, camera_shake=camera_shake,
                     packs=library.packs(motion["draw"]) if packs and motion and "draw" in motion else None)


def status(track) -> dict:
    return {"not_built": list(track.unbuilt), "not_drawn": list(track.undrawn), "draw_checked": track.draw_checked,
            **({"group_enabled": track.group_enabled, "group_source": track.group_source}
               if track.group_enabled is not None else {}),
            "scripts_not_run": list(track.unrun), "scene_missing": list(track.scene),
            **({"joint_names": sorted(track.joint_names), "missing_joints": sorted(track.missing_joints)}
               if track.joint_names else {}),
            "files_not_found": list(track.unfound),
            "launch_problems": [{"item": launch.item.type, "reason": reason, "path": path}
                                for launch in track.launches() for reason, path in launch.files],
            "approximations": list(track.approximations),
            "limits": {kind: [list(reason) for reason in rows] for kind, rows in track.limits.items() if rows},
            "notes": [list(n) if isinstance(n, tuple) else n for n in track.notes]}


def children(track, path):
    for launch in track.launches():
        for number, (_, tracks, _) in enumerate(launch.plays):
            for child in tracks:
                yield child, f"{path}/{launch.item.type}[{number}]/{child.index}"


def played(document, host, frames: int, sample: int, every: int, only=None, actions=None,
           scene=None, check_draws=False, include_children=False) -> dict:
    from file_handlers.efx.playback.timeline import walk
    from .scene import inputs
    setup, environment = inputs(document.effect.version, scene)
    wanted = None if not only else {str(one) for one in only}
    records, lights, clusters, radial, shakes = {}, {}, {}, {}, {}

    def selected(track):
        return wanted is None or track.container.name in wanted or str(track.index) in wanted

    def record(now, play):
        roots = {run.track.index for run in play.runs if selected(run.track)}
        stats = {}
        for run in walk(play) if include_children else play.runs:
            emitter = run.emitter
            if emitter.motion is None or run.track.top_index not in roots or not emitter.drawn:
                continue
            stats.setdefault(run.track, []).extend(
                emitter.motion.engine.record(slot) | {"life_alpha": particle.alpha}
                for slot, particle in enumerate(emitter.particles) if particle.alive)
        for track, rows in stats.items():
            records[now, track] = _stats(rows)

    def observe(now, play):
        if now % every == 0:
            record(now, play)
        if setup["clusters"]:
            counts = {}
            for run in walk(play) if include_children else play.runs:
                for source in run.emitter.cluster_sources:
                    for draw in source.rows.values():
                        counts[run.track] = counts.get(run.track, 0) + 1
                        stats = clusters.setdefault(run.track, dict(first_frame=now, peak_count=0, groups=set()))
                        stats["last_frame"] = now
                        stats["groups"].add(draw.group)
                        if counts[run.track] > stats["peak_count"]:
                            stats.update(peak_frame=now, peak_count=counts[run.track])
        if setup["radial_blur"]:
            for run in walk(play) if include_children else play.runs:
                for source in run.emitter.radial_sources:
                    for blur in source.rows.values():
                        row = blur.summary(source.camera)
                        if "inactive" in row:
                            continue
                        info = radial.setdefault(run.track, dict(first_frame=now, peak_alpha=0.))
                        info["last_frame"] = now
                        if row["alpha"] > info["peak_alpha"]:
                            info.update(peak_frame=now, peak_alpha=row["alpha"], power=row["power"],
                                        center=row["screen"], sharp=row["sharp"])
        if setup["camera_shake"]:
            for run in walk(play) if include_children else play.runs:
                for source in run.emitter.shake_sources:
                    for shake in source.rows.values():
                        row = shake.summary(source.camera)
                        if not row.get("strength"):
                            continue
                        info = shakes.setdefault(run.track, dict(first_frame=now, peak_translation=0., peak_degrees=0.))
                        info["last_frame"] = now
                        for field in ("translation", "degrees"):
                            size = float(np.linalg.norm(row[field]))
                            if size > info["peak_" + field]:
                                info["peak_" + field], info[field + "_frame"] = size, now
        if setup["light_scale"] is not None:
            for run in walk(play) if include_children else play.runs:
                for source in run.emitter.point_sources:
                    for light in source.rows.values():
                        peak = lights.setdefault(run.track, dict(first_frame=None, last_frame=None,
                                                                peak_frame=None, peak_candela=0.))
                        if light.candela <= 0. or light.reach <= 0.:
                            continue
                        if peak["first_frame"] is None:
                            peak["first_frame"] = now
                        peak["last_frame"] = now
                        if light.candela > peak["peak_candela"]:
                            peak.update(peak_frame=now, peak_candela=light.candela, item=light.item, slot=light.slot)

    made = timeline(document, host, frames, sample, actions, packs=check_draws, observe=observe, **setup)
    last = len(made.shots) - 1
    if last >= 0 and last % every:
        record(last, made.effect_run)
    by_track = {}
    for frame, shot in enumerate(made.shots):
        for track, _, points in shot:
            by_track.setdefault(track, {}).setdefault(frame, []).append(points)

    def summary(track, path):
        shots = by_track.get(track, {})
        live = [(frame, n) for frame, groups in shots.items() if (n := sum(map(len, groups)))]
        peak_frame, peak = max(live, key=lambda pair: pair[1], default=(None, 0))
        samples = [{"frame": frame, **_points(groups[0] if len(groups) == 1 else np.concatenate(groups)),
                    **records.get((frame, track), {})}
                   for frame, groups in shots.items() if frame % every == 0 or frame == last]
        row = {
            "index": track.index, "name": track.container.name, "status": status(track),
            "first_frame": live[0][0] if live else None, "last_frame": live[-1][0] if live else None,
            "peak_count": peak, "peak_frame": peak_frame, "live_frames": len(live),
            "endless": bool(track.endless), "holding": bool(track.holding), "samples": samples}
        if track in lights:
            row["lights"] = lights[track]
        if track in radial:
            row["radial_blur"] = radial[track]
        if track in shakes:
            row["camera_shake"] = shakes[track]
        if track in clusters:
            row["clusters"] = clusters[track] | {"groups": sorted(clusters[track]["groups"])}
        if include_children:
            row.update(path=path, source=track.source_path, scope=track.group_source,
                       children=[summary(child, key) for child, key in children(track, path)])
            if track.source_path and track.parameters.origins:
                row["parameter_sources"] = dict(track.parameters.origins)
        return row

    emitters = [summary(track, str(track.index)) for track in made.tracks if selected(track)]
    return {"frames_played": len(made.shots), "ends_at": made.end if not made.cut else None,
            "runs_until_told": bool(made.cut), "reached_limit": bool(made.cut), "sample": sample,
            "scene": environment, "draws_requested": check_draws, "emitters": emitters}
