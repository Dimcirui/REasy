"""local-mhws: frames of an effect as REasy's Stage draws them, saved as PNG, from an editor kept off screen."""
from __future__ import annotations

import gc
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


def _editor(session, held, size):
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
    _fit(app, editor, stage, size)
    return editor, stage, editor.findChildren(TimelinePanel)[0]


def _fit(app, editor, stage, size) -> None:
    """Grows the window until the Stage's own view is the size asked for, or as near as the window's least size
    lets it; ``_framed`` cuts what is left over."""
    for _ in range(4):
        view = stage.view
        if view is None:
            break
        dw, dh = int(size[0]) - view.width(), int(size[1]) - view.height()
        if abs(dw) <= 2 and abs(dh) <= 2:
            break
        editor.resize(max(400, editor.width() + dw), max(300, editor.height() + dh))
        _pump(app, 0.3)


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
    preview._image_of = None
    preview.read_image()
    _wait(app, lambda: bool(box), 60)
    preview.image_read.disconnect(box.append)
    return box


def _preview(editor):
    from file_handlers.mesh.device_preview import DevicePreview
    from file_handlers.mesh.scene_lit import SceneLitDrawer

    def inside(node) -> bool:
        while node is not None:
            if node is editor:
                return True
            node = node.parent()
        return False
    found = [one for one in gc.get_objects() if isinstance(one, DevicePreview)]
    mine = [one for one in found if inside(one)] or found
    return next((one for one in mine if isinstance(getattr(one, "_drawer", None), SceneLitDrawer)), None)


def _points(timeline, frames: list[int]) -> np.ndarray:
    rows = []
    for frame in frames:
        if 0 <= frame < len(timeline.shots):
            for _track, _final, points in timeline.shots[frame]:
                if len(points):
                    rows.append(np.asarray(points, np.float64).reshape(-1, 3))
    return np.concatenate(rows) if rows else np.zeros((0, 3))


_BACKGROUND = (0.08, 0.08, 0.08, 1.0)   # the scene preview's own
# Particles closer together than this are framed as a metre: their meshes' size is not in the points.
_LEAST = 0.01


def rendered(session, held, frames: list[int], out: str, size: tuple, yaw, pitch, fit: str, sample: int,
             markers: bool, zoom: float = 1.0, background=None, exposure: float | None = None,
             global4_x: float | None = None, lighting: str | None = None) -> dict:
    """``background``: [r, g, b] 0..255 behind the effect. ``exposure``: the scene's EV, whose exp2 effects multiply
    their colour by (EvPow2); the Stage's own is 0."""
    from file_handlers.mmtr import frame_clock, light_passes
    from file_handlers.mesh import scene_mesh_effects
    import ui.scene.device_frames as frames_module
    from file_handlers.efx.motion import engine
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
        editor, stage, panel = _editor(session, held, size)
        marking = stage.marking.isChecked()
        stage.marking.setChecked(bool(markers))
        try:
            result = _drawn(app, editor, stage, panel, frames, out, size, yaw, pitch, fit, sample, markers,
                            zoom, background)
        finally:
            stage.marking.setChecked(marking)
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


def _drawn(app, editor, stage, panel, frames, out, size, yaw, pitch, fit, sample, markers, zoom, background) -> dict:
    state = stage.state
    wanted = max(_RATE, int(math.ceil((max(frames) + 1) / _RATE)) * _RATE)
    old = state.timeline
    panel.sample.setValue(sample)
    panel.frames.setValue(max(panel.frames.value(), wanted) if old is not None else wanted)
    panel.rebuild()
    if not _wait(app, lambda: state.timeline is not None and state.timeline is not old, 600):
        raise RuntimeError("the timeline did not finish building")
    timeline = state.timeline
    view = stage.view
    shade = _BACKGROUND if background is None else (*(min(max(float(c), 0.0), 255.0) / 255.0 for c in background), 1.0)
    if getattr(view, "_background", shade) != shade:
        view._background = shade
        view._device_moved(())
    state.playback.set_frame(float(frames[0]))   # the timeline drawn, the panels beside the Stage take their room
    _pump(app, 0.5)
    _fit(app, editor, stage, size)
    camera = view.freecam
    if yaw is not None:
        camera.yaw = float(yaw)
    if pitch is not None:
        camera.pitch = max(-80.0, min(80.0, float(pitch)))

    def aim(points) -> None:
        if not len(points):
            return
        low, high = points.min(axis=0), points.max(axis=0)
        if float(np.max(high - low)) < _LEAST:   # one particle (a mesh emitter's): aim at a metre around it
            middle = (low + high) * 0.5
            points = np.array((middle - 0.5, middle + 0.5))
        view.fit_points(points)
        forward = camera.rotation() @ np.array((0.0, 0.0, -1.0), np.float32)
        camera.pos = (np.asarray(view.center, np.float32) - forward * max(float(view.extent) * 1.8 * zoom, 0.05)
                      ).astype(np.float32)
        view.update()
    if fit == "all":
        aim(_points(timeline, frames))
    os.makedirs(out, exist_ok=True)
    saved, refused = [], ""
    for frame in frames:
        if fit == "frame":
            aim(_points(timeline, [frame]))
        state.playback.set_frame(float(frame))
        _pump(app, 0.5)
        _fit(app, editor, stage, size)   # the panels beside the Stage take their room once the timeline is drawn
        if not markers:
            stage.tool.shown = ()
            view.edit_tool_changed()
        view.update()
        preview = None
        if not _wait(app, lambda: (preview := _preview(editor)) is not None, 60):
            raise RuntimeError("the Stage has no drawn view")
        preview = _preview(editor)
        _pump(app, 1.5)
        if not markers:   # the Stage draws its marks again as the timeline settles; the ground's lines too
            stage.tool.shown = ()
            view.edit_tool_changed()
            _pump(app, 0.3)
        box = _read(app, preview)
        frame_state = getattr(preview, "_frame", None)
        refused = getattr(frame_state, "effects_refused", "") or refused
        if not box or isinstance(box[0], Exception) or box[0] is None:
            saved.append({"frame": frame, "error": repr(box[0]) if box else "no image came back"})
            continue
        path = os.path.join(out, f"frame_{frame:04d}.png")
        box[0] = _framed(box[0], size)
        box[0].save(path)
        saved.append({"frame": frame, "path": path, "size": [box[0].width(), box[0].height()],
                      "particles": int(len(_points(timeline, [frame])))})
    return {"images": saved, "frames_played": len(timeline.shots),
            "not_drawn": [part for part in refused.split("; ") if part], "camera": {
                "yaw": float(camera.yaw), "pitch": float(camera.pitch), "position": np.asarray(camera.pos).round(4).tolist(),
                "center": np.asarray(view.center).round(4).tolist(), "extent": round(float(view.extent), 4)}}
