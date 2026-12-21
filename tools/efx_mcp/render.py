"""local-mhws: frames of an effect as REasy's Stage draws them, saved as PNG, from an editor kept off screen."""
from __future__ import annotations

import math
import os
import time

import numpy as np

_RATE = 60


def _pump(app, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def _wait(app, test, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if test():
            return True
        time.sleep(0.02)
    return test()


def _editor(session, held, size, wanted):
    from PySide6.QtCore import Qt
    from file_handlers.efx.editor.stage import StagePanel
    from file_handlers.efx.editor.timeline import TimelinePanel
    app = session.app()
    if held.editor is None:
        editor = session._host(held).create_viewer()
        editor.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                              Qt.WindowType.WindowDoesNotAcceptFocus)
        editor.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        held.editor = editor
    editor = held.editor
    panel = editor.findChild(TimelinePanel)
    panel.capture_frames = 0
    panel.frames.setValue(wanted)
    if editor.isHidden():
        editor.resize(int(size[0] * 2.1), int(size[1] * 1.7))
    editor.move(-20000, -20000)
    editor.show()
    stage = editor.findChildren(StagePanel)[0]
    tabs = stage.parentWidget()
    while tabs is not None and not hasattr(tabs, "setCurrentWidget"):
        tabs = tabs.parentWidget()
    if tabs is not None:   # the stage stands beside the overview, in no tabs of its own
        tabs.setCurrentWidget(stage)
    _pump(app, 0.3)
    # Camera-dependent tracks rebuild when the viewport changes. A wrapping status
    # label or the busy indicator must not resize it again during that rebuild.
    if stage.view is None:
        raise RuntimeError("the Stage did not create a viewport")
    stage.view.setFixedSize(*size)
    stage.note.hide()
    return stage, panel


def _framed(image, size):
    """The middle of ``image`` at the aspect asked for, scaled to the size asked for."""
    from PySide6.QtCore import QRect, Qt
    width, height = int(size[0]), int(size[1])
    if (image.width(), image.height()) == (width, height):
        return image
    scale = min(image.width() / width, image.height() / height)
    cut_w, cut_h = round(width * scale), round(height * scale)
    cut = image.copy(QRect((image.width() - cut_w) // 2, (image.height() - cut_h) // 2, cut_w, cut_h))
    return cut if (cut_w, cut_h) == (width, height) else cut.scaled(
        width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _read(app, preview) -> list:
    box = []
    preview.image_read.connect(box.append)
    try:
        preview._image_of = None
        preview.read_image()
        _wait(app, lambda: bool(box), 60)
    finally:
        preview.image_read.disconnect(box.append)
    return box


def _ready(panel):
    if panel.last_error:
        raise RuntimeError(f"Stage timeline failed: {panel.last_error}")
    return not panel.stale and not panel.building and panel.state.timeline is not None


def _current(app, stage, panel):
    # Only use this editor's own renderer. Wait for the requested placement and frame,
    # including any timeline rebuilt after moving a depth-sensitive camera.
    preview = stage.motions.preview.scene._device_preview._lit
    view = stage.view
    view._device_moved(())
    view.update()
    failure = None

    def ready():
        nonlocal failure
        if not _ready(panel):
            failure = None
            return False
        frame = preview._frame
        # Leave time for an older render job to be superseded after the camera
        # moved. A persistent error on an idle device cannot produce a frame.
        if preview._error and not preview._drawing and preview._due is None and not preview._asked:
            key = preview._error, view._device_content, view._device_motion
            if failure is None or key != failure[0]:
                failure = key, time.monotonic()
            elif time.monotonic() - failure[1] > 2:
                raise RuntimeError(preview._error)
        else:
            failure = None
        return (frame is not None and frame.drawn and not frame.settling and
                frame.view.content == view._device_content and frame.view.motion == view._device_motion)

    if not _wait(app, ready, 60):
        raise RuntimeError(preview._error or "the Stage did not draw the requested frame")
    return preview


def _edges(a):
    return np.concatenate((a[0], a[-1], a[:, 0], a[:, -1]))


def _checker_reference(source, size):
    """Recreate the background at physical resolution, including Qt's crop and HiDPI resampling."""
    from PySide6.QtGui import QImage
    from file_handlers.mesh.scene_effect_ground import TILE
    w, h = source.width(), source.height()
    copy = source.convertToFormat(QImage.Format.Format_RGBA8888)
    tiles = np.frombuffer(copy.bits(), np.uint8).reshape(h, w, 4)
    x = ((np.arange(w) // TILE) & 1).astype(np.uint8)
    y = ((np.arange(h) // TILE) & 1).astype(np.uint8)
    parity = x ^ y[:, None]
    sides, colors = _edges(parity), _edges(tiles)
    if not sides.any():
        border = np.median(colors[:, :3], axis=0)
        return border, border
    pair = np.array([np.median(colors[sides == i], axis=0) for i in range(2)], dtype=np.uint8)
    # The PNG renderer measures RGB and discards alpha.
    pair[:, 3] = 255
    np.take(pair, parity, axis=0, out=tiles, mode="clip")
    ref = _framed(copy, size).convertToFormat(QImage.Format.Format_RGBA8888)
    rgb = np.frombuffer(ref.constBits(), np.uint8).reshape(ref.height(), ref.width(), 4)
    return pair[:, :3], rgb[:, :, :3].astype(np.int16)


def pixels(image, checkerboard=False, source=None) -> dict:
    """A visible-change diagnostic. Full-screen effects can cover the border as well."""
    from PySide6.QtGui import QImage
    held = image.convertToFormat(QImage.Format.Format_RGB888)
    rgb = np.frombuffer(held.constBits(), np.uint8).reshape(held.height(), held.bytesPerLine())
    rgb = rgb[:, :held.width() * 3].reshape(held.height(), held.width(), 3)
    if checkerboard:
        border, reference = _checker_reference(source if source is not None else image, (held.width(), held.height()))
    else:
        border = reference = np.median(_edges(rgb), axis=0)
    difference = np.abs(rgb.astype(np.int16) - reference.astype(np.int16, copy=False)).max(axis=2)
    changed = difference > 2
    y, x = np.nonzero(changed)
    return {"border_rgb": border.tolist(), "mean_rgb": rgb.mean(axis=(0, 1)).round(3).tolist(),
            "peak_rgb": rgb.max(axis=(0, 1)).tolist(), "max_border_delta": int(difference.max()),
            "pixels_changed": int(np.count_nonzero(difference)), "pixels_off_border": int(len(x)),
            "bounds": [int(x.min()), int(y.min()), int(x.max()), int(y.max())] if len(x) else None}


def _points(timeline, frames: list[int], exclude=()) -> np.ndarray:
    rows = []
    for frame in frames:
        if 0 <= frame < len(timeline.shots):
            for track, _final, points in timeline.shots[frame]:
                if len(points) and track not in exclude:
                    rows.append(np.asarray(points, np.float64).reshape(-1, 3))
    return np.concatenate(rows) if rows else np.zeros((0, 3))


_BACKGROUND = (0.08, 0.08, 0.08, 1.0)   # the scene preview's own
# Particles closer together than this are framed as a metre: their meshes' size is not in the points.
_LEAST = 0.01


def _near_distance(timeline, frames) -> float:
    """A small particle cloud can be entirely transparent at the geometric fit distance."""
    visible = {track for frame in frames if 0 <= frame < len(timeline.shots)
               for track, _, points in timeline.shots[frame] if len(points)}
    distances = []
    for track in visible:
        for item in track.container.items:
            if item.type == "FadeByDepth":
                start, end = item.fields.get("nearStart", 0), item.fields.get("nearEnd", 0)
                if 0 <= start <= end and math.isfinite(end):
                    distances.append(end)
    return max(distances, default=0.0)


def rendered(session, held, frames: list[int], out: str, size: tuple, yaw, pitch, fit: str, sample: int,
             markers: bool, zoom: float = 1.0, background=None, exposure: float | None = None,
             global4_x: float | None = None, lighting: str | None = None, only=None, scene=None,
             actions=None, position=None, ground_depth=False, checkerboard=False, lighting_samples=0,
             vertex_samples=0, vertex_fields=None, triangle_depth=False) -> dict:
    """``background``: [r, g, b] 0..255 behind the effect. ``exposure``: the scene's EV, whose exp2 effects multiply
    their colour by (EvPow2); the Stage's own is 0."""
    from file_handlers.mmtr import frame_clock, light_passes
    from file_handlers.mesh import scene_mesh_effects
    import ui.scene.device_frames as frames_module
    from file_handlers.efx.motion import engine
    from .metrics import player_actions
    from .scene import inputs, owner_inputs, owner_keys
    if not frames or min(frames) < 0 or max(frames) >= 60 * _RATE:
        raise ValueError("request one or more frames in the Stage's range 0..3599")
    if not 0 <= sample <= 999:
        raise ValueError("the Stage sample is in 0..999")
    if len(size) != 2 or any(type(n) is not int or not 1 <= n <= 8192 for n in size):
        raise ValueError("width and height must be integers in 1..8192")
    if not math.isfinite(zoom) or zoom <= 0 or fit not in ("all", "frame", "none"):
        raise ValueError("use positive zoom and fit all, frame or none")
    if position is not None:
        if len(position) != 3 or not all(math.isfinite(c) for c in position):
            raise ValueError("position needs three finite numbers")
        fit = "none"
    if any(v is not None and not math.isfinite(v) for v in (yaw, pitch)):
        raise ValueError("yaw and pitch must be finite")
    if scene and "camera" in scene:
        raise ValueError("use position, yaw, pitch, width and height for the render camera")
    setup, environment = inputs(held.document.effect.version, {"ground": 0.0, **(scene or {}), "camera": False})
    if setup["parameters"]:
        from file_handlers.efx.playback.parameters import curves
        curves(held.document.effect, setup["parameters"])
    environment.pop("camera")
    if not isinstance(ground_depth, bool) or ground_depth and (
            held.document.effect.version != 5571972 or setup["world"] is None):
        raise ValueError("ground_depth is a boolean. Enabling it requires a Wilds effect and a ground height")
    environment["ground_depth"] = ground_depth
    if type(triangle_depth) is not bool or triangle_depth and held.document.effect.version != 5571972:
        raise ValueError("triangle_depth requires a Wilds effect and true or false")
    if triangle_depth:
        environment["triangle_depth"] = True
        environment["depth_faces"] = sum(len(environment.get(k, ())) for k in ("triangles", "enemy_triangles"))
    if type(checkerboard) is not bool or checkerboard and held.document.effect.version != 5571972:
        raise ValueError("checkerboard requires a Wilds effect and true or false")
    environment["checkerboard"] = checkerboard
    if type(lighting_samples) is not int or not 0 <= lighting_samples <= 32 or (
            lighting_samples and held.document.effect.version != 5571972):
        raise ValueError("lighting_samples accepts 0..32 for Wilds")
    probe = None
    if lighting_samples:
        from .lighting import LightingProbe
        probe = LightingProbe(frames, lighting_samples)
    if type(vertex_samples) is not int or not 0 <= vertex_samples <= 64 or (
            vertex_samples and held.document.effect.version != 5571972):
        raise ValueError("vertex_samples accepts 0..64 for Wilds")
    if vertex_fields is not None and (not vertex_samples or not isinstance(vertex_fields, list)
                                     or not all(isinstance(k, str) and k for k in vertex_fields)):
        raise ValueError("vertex_fields expects a list of output semantics and positive vertex_samples")
    vertices = None
    if vertex_samples:
        from .vertices import VertexProbe
        vertices = VertexProbe(frames, vertex_samples, vertex_fields)
    overrides = player_actions(actions)
    wanted = ((max(frames) // _RATE) + 1) * _RATE
    if lighting not in (None, "day_sample", "night_sample"):
        raise ValueError("lighting must be day_sample or night_sample")
    if (lighting or global4_x is not None) and held.document.effect.version != 5571972:
        raise ValueError("The environment overrides are only for MH Wilds")
    # Opt-in diagnostic snapshots, not calibrated engine constants. User input wins.
    if lighting:
        if exposure is None:
            exposure = 0.0
        if global4_x is None:
            global4_x = {"day_sample": 44.240692, "night_sample": 3358.1724}[lighting]
    if exposure is not None and not -100 <= float(exposure) <= 100:
        raise ValueError("exposure must be within -100..100")
    if global4_x is not None and not 0 <= float(global4_x) <= 1e8:
        raise ValueError("global4_x must be within 0..1e8")
    if background is not None and (len(background) != 3 or not all(0 <= float(c) <= 255 for c in background)):
        raise ValueError("background requires three numbers in 0..255")
    previous, limit = engine.SCENE_INPUTS.copy(), frames_module._PREVIEW_MOST
    old_gain = frame_clock.MHWS_PREVIEW_GAIN
    old_tex, old_mesh = light_passes.FILE_TRACE, scene_mesh_effects.PROGRAM_TRACE
    textures, programs = {}, {}
    try:
        engine.SCENE_INPUTS.clear()
        if exposure is not None:
            engine.SCENE_INPUTS["renderer_3508"] = float(exposure)
        frame_clock.MHWS_PREVIEW_GAIN = None if global4_x is None else float(global4_x)
        light_passes.FILE_TRACE, scene_mesh_effects.PROGRAM_TRACE = textures, programs
        frames_module._PREVIEW_MOST = 1 << 14
        app = session.app()
        stage, panel = _editor(session, held, size, wanted)
        marking = stage.marking.isChecked()
        depth = stage.depth_button
        depth_enabled = depth is not None and depth.isChecked()
        previous_checker = stage.checkerboard
        previous_triangles = stage.triangle_depth
        previous_probe = stage.lighting_probe
        previous_vertices = stage.vertex_probe
        previous_trace = stage.indirect_trace
        state = stage.state
        previous_radial = state.radial_blur, stage.radial_trace
        previous_shake = state.camera_shake, stage.shake_trace
        previous_timer, previous_stable = state.mesh_timer, state.stable_slots
        previous_streams = state.independent_seeds
        previous_stencil = state.collision_stencil
        previous_material = state.collision_material
        previous_sources = state.fluid_sources
        previous_wind = state.local_wind, state.wind_sources
        previous_colliders = state.dynamic_colliders, state.collider_sources, state.colliders
        previous_subscene = state.subscene_sources
        previous_solid = state.solid
        previous_enemy = state.enemy
        previous_groups = state.effect_groups
        previous_parameters = state.parameters
        previous_decals = state.decals
        previous_clusters = state.clusters, state.cluster_origin
        previous_scale = state.light_scale
        previous_indirect = state.indirect
        previous_atlas = state.particle_atlas
        previous_cast = panel.cast_override
        previous_parts = state.enabled_parts
        previous_clouds = state.point_clouds
        old = state.wind, state.mirror, state.world, state.owner, stage.only, stage.hide_helpers, panel.action_override
        hidden = stage.view.hidden_keys
        try:
            panel.action_override = overrides
            panel.cast_override = owner_inputs(state.library, setup["owner"], setup.get("owner_mesh"), setup.get("joints"))
            state.enabled_parts = setup.get("enabled_parts")
            state.point_clouds = setup.get("point_clouds")
            if depth is not None:
                depth.setChecked(ground_depth)
            stage.checkerboard = checkerboard
            stage.triangle_depth = triangle_depth
            stage.lighting_probe = probe
            stage.vertex_probe = vertices
            state.radial_blur = setup["radial_blur"]
            stage.radial_trace = {} if state.radial_blur else None
            state.camera_shake = setup["camera_shake"]
            stage.shake_trace = {} if state.camera_shake else None
            state.mesh_timer, state.stable_slots = setup["mesh_timer"], setup["stable_slots"]
            state.independent_seeds = setup["independent_seeds"]
            state.collision_stencil = setup["collision_stencil"]
            state.collision_material = setup["collision_material"]
            state.fluid_sources = setup.get("fluid_sources", ())
            state.local_wind, state.wind_sources = setup["local_wind"], setup.get("wind_sources", ())
            state.dynamic_colliders = setup["dynamic_colliders"]
            state.collider_sources, state.colliders = setup.get("collider_sources", ()), setup["colliders"]
            state.subscene_sources = setup.get("subscene_sources", ())
            state.solid = setup["solid"]
            state.enemy = setup["enemy"]
            state.effect_groups = setup["groups"]
            state.parameters = setup["parameters"]
            state.decals = setup["decals"]
            state.clusters, state.cluster_origin = setup["clusters"], setup["cluster_origin"]
            state.light_scale = setup["light_scale"]
            state.indirect = setup["indirect"]
            state.particle_atlas = setup["particle_atlas"]
            stage.indirect_trace = set() if state.indirect is not None else None
            state.wind, state.mirror, state.world = setup["wind"], setup["mirror"], setup["world"]
            state.owner = owner_keys(environment["owner"])
            stage.marking.setChecked(bool(markers))
            stage.hide_helpers = not markers
            stage.isolate(only)
            # A manually aimed capture needs only the requested ticks. Keep
            # full auto-fit for callers using the Stage's own default camera.
            tight = held.document.effect.version == 5571972 and (fit != "none" or position is not None)
            panel.capture_frames = max(frames) + 1 if tight else wanted
            result = _drawn(app, stage, panel, frames, out, size, yaw, pitch, fit, sample, markers,
                            zoom, background, position)
            if stage.indirect_trace is not None:
                result["prepared_indirect"] = sorted(stage.indirect_trace)
        finally:
            panel.capture_frames = 0
            if depth is not None:
                depth.setChecked(depth_enabled)
            stage.checkerboard = previous_checker
            stage.triangle_depth = previous_triangles
            stage.lighting_probe = previous_probe
            stage.vertex_probe = previous_vertices
            state.radial_blur, stage.radial_trace = previous_radial
            state.camera_shake, stage.shake_trace = previous_shake
            stage.indirect_trace = previous_trace
            state.mesh_timer, state.stable_slots = previous_timer, previous_stable
            state.independent_seeds = previous_streams
            state.collision_stencil = previous_stencil
            state.collision_material = previous_material
            state.fluid_sources = previous_sources
            state.local_wind, state.wind_sources = previous_wind
            state.dynamic_colliders, state.collider_sources, state.colliders = previous_colliders
            state.subscene_sources = previous_subscene
            state.solid = previous_solid
            state.enemy = previous_enemy
            state.effect_groups = previous_groups
            state.parameters = previous_parameters
            state.decals = previous_decals
            state.clusters, state.cluster_origin = previous_clusters
            state.light_scale = previous_scale
            state.indirect = previous_indirect
            state.particle_atlas = previous_atlas
            panel.cast_override = previous_cast
            state.enabled_parts = previous_parts
            state.point_clouds = previous_clouds
            stage.marking.setChecked(marking)
            stage.view.set_hidden_keys(hidden)
            state.wind, state.mirror, state.world, state.owner, previous_only, stage.hide_helpers, panel.action_override = old
            stage.isolate(previous_only)
        result["scene"] = environment
        result["only"] = None if only is None else sorted(only)
        result["environment"] = {"lighting": lighting, "exposure": exposure, "global4_x": global4_x,
                                 "experimental": bool(lighting)}
        result["prepared_programs"] = list(programs.values())
        result["prepared_textures"] = list(textures.values())
        result["trace_scope"] = "New Stage bindings during this call. Cached bindings can be absent."
        return result
    finally:
        engine.SCENE_INPUTS.clear()
        engine.SCENE_INPUTS.update(previous)
        frames_module._PREVIEW_MOST = limit
        frame_clock.MHWS_PREVIEW_GAIN = old_gain
        light_passes.FILE_TRACE, scene_mesh_effects.PROGRAM_TRACE = old_tex, old_mesh


def _drawn(app, stage, panel, frames, out, size, yaw, pitch, fit, sample, markers, zoom, background,
           position) -> dict:
    from .metrics import status
    state = stage.state
    panel.sample.setValue(sample)
    panel.rebuild()
    if not _wait(app, lambda: _ready(panel), 600):
        raise RuntimeError("the timeline did not finish building")
    timeline = stage.shown()
    # A requested lead-in can be blank, but a later birth provides the Stage
    # source needed to draw that blank frame. Preserve the old one-second window.
    if (not markers and not stage._effects() and panel.capture_frames < panel.frames.value()
            and max(frames) < len(timeline.shots)):
        panel.capture_frames = panel.frames.value()
        panel.rebuild()
        if not _wait(app, lambda: _ready(panel), 600):
            raise RuntimeError("the timeline did not finish building")
        timeline = stage.shown()
    view = stage.view
    shade = _BACKGROUND if background is None else (*(min(max(float(c), 0.0), 255.0) / 255.0 for c in background), 1.0)
    if getattr(view, "_background", shade) != shade:
        view._background = shade
        view._device_moved(())
    state.playback.set_frame(float(frames[0]))   # the timeline drawn, the panels beside the Stage take their room
    _pump(app, 0.5)
    camera = view.freecam
    if yaw is not None:
        camera.yaw = float(yaw)
    if pitch is not None:
        camera.pitch = max(-80.0, min(80.0, float(pitch)))
    if position is not None:
        camera.pos = np.asarray(position, np.float32)

    def aim(chosen) -> None:
        from file_handlers.efx.motion.capture import mesh_bounds, strip_bounds
        from file_handlers.efx.motion.clusters import animated_tracks
        animated = animated_tracks(timeline.clusters[i] for i in chosen if i < len(timeline.clusters))
        points = _points(timeline, chosen, animated)
        boxes = list(strip_bounds(timeline.draws[i] for i in chosen if i < len(timeline.draws)))
        boxes.extend(mesh_bounds((timeline.mesh_draws[i] for i in chosen if i < len(timeline.mesh_draws)),
                                 state.library.resource, animated))
        if timeline.clusters:
            from file_handlers.efx.motion.clusters import bounds
            boxes.extend(bounds((timeline.clusters[i] for i in chosen if i < len(timeline.clusters)),
                                state.library.resource))
        if timeline.decal_draws:
            from file_handlers.efx.motion.decals import bounds
            boxes.extend(bounds(timeline.decal_draws[i] for i in chosen if i < len(timeline.decal_draws)))
        if timeline.point_lights:
            from file_handlers.efx.motion.point_lights import bounds
            boxes.extend(bounds((timeline.point_lights[i] for i in chosen if i < len(timeline.point_lights)),
                                state.world))
        if boxes:
            points = np.concatenate([points, *boxes])
        points = points[np.isfinite(points).all(axis=1)]
        if not len(points):
            return
        low, high = points.min(axis=0), points.max(axis=0)
        if float(np.max(high - low)) < _LEAST:   # one particle (a mesh emitter's): aim at a metre around it
            middle = (low + high) * 0.5
            points = np.array((middle - 0.5, middle + 0.5))
        view.fit_points(points)
        forward = camera.rotation() @ np.array((0.0, 0.0, -1.0), np.float32)
        radius = float(np.max(np.abs((points - view.center) @ forward)))
        distance = max(float(view.extent) * 1.8, _near_distance(timeline, chosen) + radius)
        camera.pos = (np.asarray(view.center, np.float32) - forward * max(distance * zoom, 0.05)).astype(np.float32)
        view.update()
    if fit == "all":
        aim(frames)
    os.makedirs(out, exist_ok=True)
    saved, refused = [], {}
    for frame in frames:
        if frame >= len(timeline.shots):
            saved.append({"frame": frame, "error": "the effect ended before this frame"})
            continue
        # Without a Stage source and with the origin hidden the renderer has
        # nothing to submit. A previous frame in the editor is not a result.
        if not markers and not stage._effects():
            reasons = list(dict.fromkeys(why for t in timeline.tracks for why in (*t.unbuilt, *t.undrawn)))
            refused.update(dict.fromkeys(reasons))
            saved.append({"frame": frame, "error": "no draw commands in the selected timeline",
                          "particles": int(len(_points(timeline, [frame]))), "not_drawn": reasons,
                          "draws": {"draws": 0, "gpu_draws": 0, "mesh_draws": 0}})
            continue
        if fit == "frame":
            aim([frame])
        state.playback.set_frame(float(frame))
        _pump(app, 0.05)
        if not markers:
            view.set_hidden_keys(view.hidden_keys | {"origin"})
            stage.tool.shown = ()
            view.edit_tool_changed()
        preview = _current(app, stage, panel)
        timeline = stage.shown()
        frame_state = preview._frame
        # Stage can refuse a resource while gathering the scene or during a draw.
        # Both are independent of the per-object failures reported on the frame.
        reasons = list(dict.fromkeys(part for source in (preview._scene, frame_state) if source is not None
                                     for part in source.effects_refused.split("; ") if part))
        refused.update(dict.fromkeys(reasons))
        box = _read(app, preview)
        if not box or isinstance(box[0], Exception) or box[0] is None:
            saved.append({"frame": frame, "error": repr(box[0]) if box else "no image came back"})
            continue
        path = os.path.join(out, f"frame_{frame:04d}.png")
        source = box[0]
        box[0] = _framed(source, size)
        if not box[0].save(path):
            raise OSError(f"cannot save {path}")
        # Keep the input camera suitable for a second render. Report the
        # actual last subframe projection (shake and jitter) separately.
        drawn = getattr(frame_state, "draw_camera", None)
        projection = {} if drawn is None else dict(draw_camera=dict(
            view=np.asarray(drawn.view).tolist(), size=list(drawn.size), scale=list(drawn.scale),
            near=float(drawn.near), far=float(drawn.far), jitter=list(drawn.jitter)))
        saved.append({"frame": frame, "path": path, "size": [box[0].width(), box[0].height()],
                      **projection,
                      "camera": {"yaw": float(camera.yaw), "pitch": float(camera.pitch),
                                 "position": np.asarray(camera.pos).tolist()},
                      "particles": int(len(_points(timeline, [frame]))),
                      "pixels": pixels(box[0], stage.checkerboard, source),
                      **({"particle_lighting": stage.lighting_probe.at(frame)} if stage.lighting_probe else {}),
                      **({"vertex_output": stage.vertex_probe.at(frame)} if stage.vertex_probe else {}),
                      **({"radial_blur": stage.radial_trace.get(frame)} if stage.radial_trace is not None else {}),
                      **({"camera_shake": stage.shake_trace.get(frame)} if stage.shake_trace is not None else {}),
                      "draws": {key: len(getattr(timeline, key)[frame])
                                for key in ("draws", "gpu_draws", "mesh_draws", "decal_draws", "subscene_draws",
                                            "point_lights", "clusters", "radial_draws", "shakes")
                                if frame < len(getattr(timeline, key))},
                      "not_drawn": reasons, "missing_textures": list(frame_state.missing_textures),
                      "failures": list(dict.fromkeys(str(error) for error in frame_state.failures.values()))})
    return {"images": saved, "frames_played": len(timeline.shots),
            "tracks": [{"index": t.index, "name": t.container.name, "status": status(t)} for t in timeline.tracks],
            "not_drawn": list(refused), "camera": {
                "yaw": float(camera.yaw), "pitch": float(camera.pitch), "position": np.asarray(camera.pos).round(4).tolist(),
                "center": np.asarray(view.center).round(4).tolist(), "extent": round(float(view.extent), 4)}}
