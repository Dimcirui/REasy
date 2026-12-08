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
    for _ in range(4):   # the window grows until the Stage's own view is the size asked for
        view = stage.view
        if view is None:
            break
        dw, dh = int(size[0]) - view.width(), int(size[1]) - view.height()
        if abs(dw) <= 2 and abs(dh) <= 2:
            break
        editor.resize(max(400, editor.width() + dw), max(300, editor.height() + dh))
        _pump(app, 0.3)
    return editor, stage, editor.findChildren(TimelinePanel)[0]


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


def rendered(session, held, frames: list[int], out: str, size: tuple, yaw, pitch, fit: str, sample: int,
             markers: bool, zoom: float = 1.0) -> dict:
    import ui.scene.device_frames as frames_module
    frames_module._PREVIEW_MOST = max(int(size[0]), int(size[1]))   # the editor's own read-back keeps at most 640
    app = session.app()
    editor, stage, panel = _editor(session, held, size)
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
    camera = view.freecam
    if yaw is not None:
        camera.yaw = float(yaw)
    if pitch is not None:
        camera.pitch = max(-80.0, min(80.0, float(pitch)))

    def aim(points) -> None:
        if not len(points):
            return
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
        if not markers:
            stage.tool.shown = ()
            view.edit_tool_changed()
        view.update()
        preview = None
        if not _wait(app, lambda: (preview := _preview(editor)) is not None, 60):
            raise RuntimeError("the Stage has no drawn view")
        preview = _preview(editor)
        _pump(app, 1.5)
        box = []
        preview.image_read.connect(box.append)
        preview._image_of = None
        preview.read_image()
        _wait(app, lambda: bool(box), 60)
        preview.image_read.disconnect(box.append)
        frame_state = getattr(preview, "_frame", None)
        refused = getattr(frame_state, "effects_refused", "") or refused
        if not box or isinstance(box[0], Exception) or box[0] is None:
            saved.append({"frame": frame, "error": repr(box[0]) if box else "no image came back"})
            continue
        path = os.path.join(out, f"frame_{frame:04d}.png")
        box[0].save(path)
        saved.append({"frame": frame, "path": path, "size": [box[0].width(), box[0].height()],
                      "particles": int(len(_points(timeline, [frame])))})
    return {"images": saved, "frames_played": len(timeline.shots),
            "not_drawn": [part for part in refused.split("; ") if part], "camera": {
                "yaw": float(camera.yaw), "pitch": float(camera.pitch), "position": np.asarray(camera.pos).round(4).tolist(),
                "center": np.asarray(view.center).round(4).tolist(), "extent": round(float(view.extent), 4)}}
