"""See docs/internals/efx-editor.md, Stage."""

from __future__ import annotations

import collections
import html
import json
from dataclasses import replace
from weakref import WeakMethod, ref

from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout, QInputDialog, QMenu, QSpinBox, QToolButton,
                               QVBoxLayout, QWidget, QWidgetAction)

lazy import fastparticles
lazy import numpy as np

lazy from file_handlers.clip.editor.transport import Transport
lazy from file_handlers.efx.playback.timeline import REFUSED
lazy from file_handlers.engine_math import camera_world
lazy from file_handlers.mesh.lit_preview import LitLines, LitPoints
lazy from file_handlers.mmtr.engine_buffers import camera_key
lazy from file_handlers.mesh.scene_effects import SceneEffectSource
lazy from file_handlers.motion.preview import CharacterMotions
lazy from file_handlers.skeleton.viewport import FACES, octahedra
lazy from ui.editor_widgets import editor_strip, styled_label, tool_button
lazy from ui.scene.scene_buffers import transform_points
lazy from ui.scene.scene_model import SceneDrawMesh
lazy from utils.resource_file_utils import resource_context_for_handler

from .owner import CastJoints, JointPaths, OwnerPath, PartKeys, owner_inputs

_AXES = ((235, 80, 80, 255), (110, 205, 90, 255), (90, 140, 255, 255))
_LOCUS, _LIVE, _CHOSEN = (150, 155, 165, 110), (235, 238, 245, 255), (255, 226, 60, 255)
_REACH, _DOT, _GRAIN, _ROOM, _MARK = 0.05, 6.0, 2.0, 0.25, 0.012
_SOLID, _GROUND = (0.56, 0.6, 0.66), (120, 125, 135, 90)
_EFFECT = "stage"


def placed(points: np.ndarray, final: np.ndarray) -> np.ndarray:
    return points @ final[:3, :3] + final[3, :3]


def ground(extent: float, height: float) -> np.ndarray:
    steps, ends, level = np.linspace(-extent, extent, 21), np.full(21, extent), np.full(21, height)
    across = np.stack([np.stack([-ends, level, steps], 1), np.stack([ends, level, steps], 1)], 1)
    return np.concatenate([across, across[..., ::-1]]).astype(np.float32)


def origin(size: float) -> list[SceneDrawMesh]:
    corners = octahedra(np.array([[0.0, -size, 0.0]]), np.array([[0.0, size, 0.0]]), 0.5, np.full((1, 1), size))
    return [SceneDrawMesh("origin", corners.reshape(-1, 3).astype(np.float32), FACES.reshape(-1).astype(np.uint32),
                          _SOLID)]


class StageMarks:
    shown: tuple = ()

    def __init__(self, panel):
        self._panel = ref(panel)

    @property
    def panel(self):
        return self._panel()

    def marks(self) -> tuple:
        return self.shown

    def gizmo(self):
        return None if self.panel is None else self.panel.owner_gizmo()

    def gizmo_begin(self) -> None:
        self.panel.grabbed = self.panel.owner_rows()

    def gizmo_drag(self, matrix) -> None:
        self.panel.held = (self.panel.grabbed @ np.asarray(matrix, np.float64).T).astype(np.float32)
        self.panel.draw()

    def gizmo_end(self, commit: bool) -> None:
        self.panel.place_owner(commit)

    def leave(self) -> None:
        return None

    def press(self, *_) -> bool:
        return False

    move = release = wheel = key_press = takes_key = press


class StagePanel(QWidget):
    def __init__(self, state, parent: QWidget | None = None):
        super().__init__(parent)
        self.state, self.view, self.motions, self.tool, self.fitted = state, None, None, StageMarks(self), False
        self.grabbed = self.held = self.trail = None
        self.only, self._filtered, self.hide_helpers = None, None, False
        self.surface_path, self.surface_links = "", None
        self.mark, self.posed, self.told = _ROOM * _MARK, (None, []), ""
        strip, row = editor_strip()
        self.note = styled_label("", strip, tone="subtle")
        self.note.setWordWrap(True)
        row.addWidget(tool_button("fit", self.tr("Fit the emitters and their particles (F)."), self.fit))
        self.owning = tool_button("move", self.tr(
            "Move the object the effect plays on with the gizmo. A move keys it at the current frame; keys at other "
            "frames make a path it follows, as a moving owner in game. The preview's own input, not saved in the "
            "file."), self.draw, text=self.tr("Owner"))
        self.owning.setCheckable(True)
        row.addWidget(self.owning)
        row.addWidget(tool_button("reset", self.tr("Put the owner back at the origin and drop its keys."),
                                  self._clear_owner))
        self.listing = tool_button("user", self.tr(
            "Show the motions of a character the effect plays on: pick the character above the view, then a motion "
            "in the list. Items that name a joint of it follow that joint."), self._list, text=self.tr("Character"))
        self.listing.setCheckable(True)
        row.addWidget(self.listing)
        self.mirroring = tool_button("mirror", self.tr(
            "Play the effect mirrored, as an effect player with MirrorX set does in game: ParentOptions mirrors the "
            "emitters across the X axis and joints are taken from the other side of the character. The preview's own "
            "input, not saved in the file."), self._mirror, text=self.tr("Mirror"))
        self.mirroring.setCheckable(True)
        row.addWidget(self.mirroring)
        self.marking = tool_button("eye", self.tr(
            "Show each emitter's place and axes and its particles as dots over the drawn effect. Off, only the effect "
            "is shown."), self.draw, text=self.tr("Marks"))
        self.marking.setCheckable(True)
        self.marking.setChecked(True)
        row.addWidget(self.marking)
        self.solo = QToolButton(strip)
        self.solo.setAutoRaise(True)
        self.solo.setText(self.tr("Solo"))
        self.solo.setToolTip(self.tr("Show only the selected emitter and its children. All emitters still play."))
        self.solo.setCheckable(True)
        self.solo.toggled.connect(self._selection)
        row.addWidget(self.solo)
        self.grounding = tool_button("grid", self.tr(
            "Give the effect a ground to hit: a plane at the height beside it, solid below, that the particles of "
            "items hitting the scene collide with, as they do with the level in game. The preview's own input, not "
            "saved in the file."), self._ground, text=self.tr("Ground"))
        self.grounding.setCheckable(True)
        self.grounding.setChecked(state.world is not None)
        row.addWidget(self.grounding)
        self.height = QDoubleSpinBox(strip)
        self.height.setRange(-10000.0, 10000.0)
        self.height.setSingleStep(0.1)
        self.height.setProperty("scrub", True)
        self.height.setValue(state.world or 0.0)
        self.height.setEnabled(state.world is not None)
        self.height.setToolTip(self.tr("The ground's height."))
        self.height.valueChanged.connect(self._ground)
        row.addWidget(self.height)
        self.depth_button = None
        self.checkerboard = False
        self.triangle_depth = False
        self.lighting_probe = None
        self.vertex_probe = None
        self.radial_trace = None
        self.shake_trace = None
        self.indirect_trace = None
        if state.rules.version == 5571972:
            self.depth_button = tool_button("grid", self.tr(
                "Write the ground to scene depth for soft particles and contact effects. "
                "It can hide particles below the plane. This has no effect on the saved file."),
                self._played, text=self.tr("Depth"))
            self.depth_button.setCheckable(True)
            self.depth_button.setEnabled(self.grounding.isChecked())
            row.addWidget(self.depth_button)
            row.addWidget(self._scene_button(strip))
        row.addWidget(self.note, 1)
        self.transport = Transport(state.playback, self)
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        self.rows.addWidget(strip)
        self.rows.addWidget(self.transport)
        for keys, slot in (("Space", self.transport.toggle), ("Home", self._rewind), ("End", self.transport.go_to_end),
                           ("F", self.fit)):
            QShortcut(keys, self, slot).setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        state.played.connect(self._played)
        state.previewed.connect(self._played)
        state.selection_changed.connect(self._selection)
        state.playback.frame_changed.connect(self.draw)
        state.playback.frame_changed.connect(self._pose)

    def _scene_button(self, strip):
        button = QToolButton(strip)
        button.setAutoRaise(True)
        button.setText(self.tr("Scene"))
        button.setToolTip(self.tr("Preview scene inputs and effect groups. These settings are not saved."))
        menu = QMenu(button)
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        panel = QWidget(menu)
        form = QFormLayout(panel)
        action = QWidgetAction(menu)
        action.setDefaultWidget(panel)
        menu.addSection(self.tr("Wind (m/s)"))
        menu.addAction(action)
        boxes = []

        def update(*_):
            self.state.wind = tuple(box.value() for box in boxes)
            self.state.staging.emit()

        def reset():
            for box in boxes:
                box.blockSignals(True)
                box.setValue(0)
                box.blockSignals(False)
            update()

        for axis, value in zip("XYZ", self.state.wind):
            box = QDoubleSpinBox(panel)
            box.setRange(-10000.0, 10000.0)
            box.setSingleStep(0.5)
            box.setValue(value)
            box.setKeyboardTracking(False)
            box.valueChanged.connect(update)
            form.addRow(axis, box)
            boxes.append(box)
        stencil = QSpinBox(panel)
        stencil.setRange(0, 16)
        stencil.setValue(self.state.collision_stencil)
        stencil.setKeyboardTracking(False)
        stencil.setToolTip(self.tr("DepthOperator surface ID. 0-15 test ignoreStencilValue, 16 tests ignoreSkinnedMesh."))
        stencil.valueChanged.connect(self._collision_stencil)
        form.addRow(self.tr("Collision stencil"), stencil)
        if self.state.document.effect.version == 5571972:
            from ..motion.influence import GROUPS
            material = QComboBox(panel)
            material.addItem(self.tr("Unspecified"), None)
            for name in GROUPS:
                material.addItem(name, name)
            material.setCurrentIndex(max(0, material.findData(self.state.collision_material)))
            material.setToolTip(self.tr("Preview PtCollisionInfluence with one material on the ground and triangles."))
            material.currentIndexChanged.connect(lambda i: self._collision_material(material.itemData(i)))
            form.addRow(self.tr("Collision material"), material)
        menu.addAction(self.tr("Reset global wind"), reset)
        from ..motion.particle_fluid import SIMULATOR, shared_target
        effect = self.state.document.effect
        if effect.version == 5571972:
            local_wind = menu.addAction(self.tr("Local wind emitters"))
            local_wind.setCheckable(True)
            local_wind.setChecked(self.state.local_wind)
            local_wind.setToolTip(self.tr("Apply the previous tick's VortexelWindEmitter volumes to wind particles."))
            local_wind.toggled.connect(self._local_wind)
            menu.addAction(self.tr("Wind sources…"), self._wind_sources)
            dynamic = menu.addAction(self.tr("Dynamic Vortexel collisions"))
            dynamic.setCheckable(True)
            dynamic.setChecked(self.state.dynamic_colliders)
            dynamic.toggled.connect(self._dynamic_colliders)
            menu.addAction(self.tr("Collider sources…"), self._collider_sources)
            menu.addAction(self.tr("Test colliders…"), self._colliders)
            menu.addAction(self.tr("Effect groups…"), self._effect_groups)
            menu.addAction(self.tr("External parameters…"), self._parameters)
            menu.addAction(self.tr("Subscene sources…"), self._subscene_sources)
            decals = menu.addAction(self.tr("Preview script decals"))
            decals.setCheckable(True)
            decals.setChecked(self.state.decals)
            decals.setToolTip(self.tr("Approximate EffectDecal_V2 with prefab materials. Adds a receiver on the ground."))
            decals.toggled.connect(self._decals)
            clusters = menu.addAction(self.tr("Preview script meshes"))
            clusters.setCheckable(True)
            clusters.setChecked(self.state.clusters)
            clusters.setToolTip(self.tr("Estimate mesh groups and transforms from Wilds particle scripts."))
            clusters.toggled.connect(self._clusters)
            relative = menu.addAction(self.tr("Remove initial script root translation"))
            relative.setCheckable(True)
            relative.setChecked(self.state.cluster_origin == "relative")
            relative.setEnabled(self.state.clusters)
            relative.setToolTip(self.tr("Subtract the .mot frame 0 root displacement. Keep later motion."))
            clusters.toggled.connect(relative.setEnabled)
            relative.toggled.connect(self._cluster_origin)
            lights = menu.addAction(self.tr("Preview script lights"))
            lights.setCheckable(True)
            lights.setChecked(self.state.light_scale is not None)
            lights.setToolTip(self.tr("Estimate point and spot lights. Adds a ground receiver."))
            lights.toggled.connect(self._lights)
            radial = menu.addAction(self.tr("Preview script radial blur"))
            radial.setCheckable(True)
            radial.setChecked(self.state.radial_blur)
            radial.setToolTip(self.tr("Estimate EffectRadialBlur inputs for the Wilds post-process shaders."))
            radial.toggled.connect(self._radial_blur)
            shake = menu.addAction(self.tr("Preview script camera shake"))
            shake.setCheckable(True)
            shake.setChecked(self.state.camera_shake)
            shake.setToolTip(self.tr("Apply estimated EffectShakeCameraCustom offsets to the rendered camera."))
            shake.toggled.connect(self._camera_shake)
            menu.addAction(self.tr("Indirect lighting…"), self._indirect)
            atlas = menu.addAction(self.tr("Per-pixel particle lighting"))
            atlas.setCheckable(True)
            atlas.setChecked(self.state.particle_atlas)
            atlas.setToolTip(self.tr("Run the Wilds lighting atlas for supported particles."))
            atlas.toggled.connect(self._particle_atlas)
            menu.addAction(self.tr("Emitter mesh…"), self._surface)
            menu.addAction(self.tr("Enabled mesh parts…"), self._parts)
            menu.addAction(self.tr("Point clouds…"), self._clouds)
            menu.addAction(self.tr("Lightning targets…"), self._targets)
        if shared_target(effect) and any(it.type == SIMULATOR for row in effect.emitters for it in row.items):
            menu.addAction(self.tr("Fluid sources…"), self._fluid_sources)
        menu.addSection(self.tr("Comparison"))
        stable = menu.addAction(self.tr("Stable GPU slots"))
        stable.setCheckable(True)
        stable.setChecked(self.state.stable_slots)
        stable.setToolTip(self.tr("Prefer low GPU slots and order rigid particle contacts by slot."))
        stable.toggled.connect(self._stable_slots)
        streams = menu.addAction(self.tr("Independent emitter seeds"))
        streams.setCheckable(True)
        streams.setChecked(self.state.independent_seeds)
        streams.setToolTip(self.tr("Give each emitter its own random stream to isolate edits. Changes the baseline."))
        streams.toggled.connect(self._independent_seeds)
        checker = menu.addAction(self.tr("Checkerboard background"))
        checker.setCheckable(True)
        checker.setToolTip(self.tr("Show distortions and scene sampling on a contrasting reference pattern."))
        checker.toggled.connect(self._checkerboard)
        triangles = menu.addAction(self.tr("Collision triangle depth"))
        triangles.setCheckable(True)
        triangles.setToolTip(self.tr("Write static collision and lightning target triangles to scene depth. "
                                     "They can hide particles and affect depth sampling."))
        triangles.toggled.connect(self._triangle_depth)
        return button

    def _decals(self, enabled):
        self.state.decals = enabled
        self.state.staging.emit()

    def _lights(self, enabled):
        self.state.light_scale = 1. if enabled else None
        self.state.staging.emit()

    def _radial_blur(self, enabled):
        self.state.radial_blur = enabled
        self.state.staging.emit()

    def _camera_shake(self, enabled):
        self.state.camera_shake = enabled
        self.state.staging.emit()

    def _clusters(self, enabled):
        self.state.clusters = enabled
        self.state.staging.emit()

    def _cluster_origin(self, enabled):
        self.state.cluster_origin = "relative" if enabled else "authored"
        self.state.staging.emit()

    def _particle_atlas(self, enabled):
        self.state.particle_atlas = enabled
        self.state.staging.emit()

    def _indirect(self):
        from file_handlers.mesh.scene_indirect import Indirect
        current = self.state.indirect
        text, ok = QInputDialog.getMultiLineText(
            self, self.tr("Indirect lighting"),
            self.tr('Substitute DPGI textures with linear RGB values. Clear to reset.\n'
                    'Forward materials use diffuse and specular. Particles and transparency use volume.\n'
                    'Example   {"diffuse":[1,0.5,0.25],"specular":[1,1,1],"volume":[0.1,0.2,1]}\n'
                    'For a gradient, give volume min and max XYZ and eight corners in X-fastest order.'),
            json.dumps(current.describe()) if current is not None else "")
        if ok:
            try:
                self.state.indirect = Indirect.parse(json.loads(text)) if text.strip() else None
            except ValueError as error:
                self.state.refused.emit(str(error))
                return
            self.state.staging.emit()

    def _parameters(self):
        from .scene_parameters import ParameterDialog
        dialog = ParameterDialog(self, self.state.document.effect, self.state.parameters)
        try:
            if not dialog.tree.topLevelItemCount():
                if self.state.parameters:
                    self.state.parameters = {}
                    self.state.staging.emit()
                self.state.refused.emit(self.tr("This file has no external parameters."))
            elif dialog.exec() and self.state.parameters != dialog.selected:
                self.state.parameters = dialog.selected
                self.state.staging.emit()
        finally:
            dialog.deleteLater()

    def _effect_groups(self):
        from ..playback.selection import sources
        from .effect_groups import GroupDialog
        files = sources(self.state.document.effect, self.state.library.effect)["sources"]
        dialog = GroupDialog(self, files, self.state.effect_groups)
        try:
            if not dialog.sources:
                if self.state.effect_groups:
                    self.state.effect_groups = {}
                    self.state.staging.emit()
                self.state.refused.emit(self.tr("No effect groups in this file or its available PlayEfx files."))
            elif dialog.exec() and self.state.effect_groups != (groups := dialog.selected()):
                self.state.effect_groups = groups
                self.state.staging.emit()
        finally:
            dialog.deleteLater()

    def _surface(self):
        from .surfaces import OwnerLinks
        host = self.state.library.host
        if self.surface_links is None:
            self.surface_links = OwnerLinks(host)
        title = self.tr("Emitter mesh")
        choices = {self.tr("Use the Stage character"): ""}
        try:
            report = self.surface_links.find(self.state.document.effect, str(host.filepath or ""))
        except (ValueError, KeyError, IndexError, OSError) as error:
            self.state.refused.emit(str(error))
            return
        for candidate in report["candidates"]:
            path = candidate["scene"]["owner_mesh"]
            origin = candidate["origins"][0]
            kind = origin["component"].split(".")[-1]
            variant = next((o for o in candidate["origins"] if "controller" in o), {})
            op = " | " if "any_of" in variant else " & "
            keys = op.join(f'{v["GroupId"]}={v["VariationId"]}'
                           for v in variant.get("any_of", variant.get("all_of", ())))
            label = f'{len(candidate["matches"])}/{len(report["requests"])}  {kind}  {keys}  {path}'
            choices[label] = path
        if self.surface_path not in choices.values():
            choices[self.surface_path] = self.surface_path
        typed, ok = QInputDialog.getItem(
            self, title, self.tr("Matched MeshEmitter tracks. Select a candidate or enter a .mesh resource path.\n"
                                 "Uses the bind pose unless a character motion is playing. Preview only."),
            list(choices), list(choices.values()).index(self.surface_path), True)
        if not ok:
            return
        path = choices.get(typed, typed.strip())
        try:
            owner_inputs(self.state.library, None, path)
        except ValueError as error:
            self.state.refused.emit(str(error))
            return
        self.surface_path = path
        self.state.staging.emit()

    def _parts(self):
        surface = self.owner_mesh()
        if surface is None:
            self.state.refused.emit(self.tr("Select an emitter mesh or a character first."))
            return
        groups = surface[0].meshes[0].lods[0].mesh_groups
        ids = ", ".join(str(g.part_id) for g in groups)
        current = self.state.enabled_parts
        text, ok = QInputDialog.getMultiLineText(
            self, self.tr("Enabled mesh parts"),
            self.tr("LOD 0 part IDs\n{0}\n\nFor syncEmissionWithPartsEnabled, enter an ID list such as [10,11]\n"
                    "or frame keys such as {{\"0\":[10],\"20\":[],\"40\":null}}. Clear to enable all.").format(ids),
            json.dumps(current.values) if current is not None else "")
        if ok:
            try:
                self.state.enabled_parts = PartKeys(json.loads(text)) if text.strip() else None
            except ValueError as error:
                self.state.refused.emit(str(error))
                return
            self.state.staging.emit()

    def _clouds(self):
        from ..playback.cloud import PointClouds, list_id
        ids = sorted({list_id(it.fields) for row in self.state.document.effect.emitters
                      for it in row.items if it.type == "PointCloudEmitter"})
        current = self.state.point_clouds
        text, ok = QInputDialog.getMultiLineText(
            self, self.tr("Point clouds"),
            self.tr("Point list IDs in this file\n{0}\n\nMap IDs to world positions or 4×4 row transforms.\n"
                    'Example with frame keys   {{"0":{{"0":[[1,0,0]],"10":[]}}}}\n'
                    'Fixed points   {{"0":[[1,0,0],[2,0,0]]}}').format(", ".join(map(str, ids)) or "—"),
            json.dumps(current.values) if current is not None else "")
        if ok:
            try:
                self.state.point_clouds = PointClouds(json.loads(text)) if text.strip() else None
            except (ValueError, TypeError, OverflowError) as error:
                self.state.refused.emit(str(error))
                return
            self.state.staging.emit()

    def _targets(self):
        from ..motion.geometry import triangle_solid
        current = self.state.enemy_triangles
        text, ok = QInputDialog.getMultiLineText(
            self, self.tr("Lightning targets"),
            self.tr("Attack_Enemy targets for lightning casts. Enable Collision triangle depth to occlude effects.\n"
                    "Enter triangles in world metres, or clear to remove the targets.\n"
                    "Example   [[[-5,-5,2],[0,5,2],[5,-5,2]]]"),
            json.dumps(current) if current else "")
        if ok:
            try:
                values = json.loads(text) if text.strip() else None
                self.state.enemy = triangle_solid(values, "Attack_Enemy") if values is not None else None
                self.state.enemy_triangles = values
            except (ValueError, TypeError, OverflowError) as error:
                self.state.refused.emit(str(error))
                return
            self.state.staging.emit()

    def _local_wind(self, enabled):
        self.state.local_wind = enabled
        self.state.staging.emit()

    def _wind_sources(self):
        from ..motion.linked import wind_sources
        self._volume_sources(self.tr("Wind sources"), self.tr(
            "Wilds EFX resource paths with VortexelWindEmitter, one per line.\n"
            "Enable Local wind emitters to include these volumes. Clear to use this file alone."),
            "wind_sources", wind_sources)

    def _dynamic_colliders(self, enabled):
        self.state.dynamic_colliders = enabled
        self.state.staging.emit()

    def _collider_sources(self):
        from ..motion.linked import collider_sources
        self._volume_sources(self.tr("Collider sources"), self.tr(
            "Wilds EFX resource paths with VortexelCollider, one per line.\n"
            "Enable Dynamic Vortexel collisions to apply them. Clear to use this file alone."),
            "collider_sources", collider_sources)

    def _volume_sources(self, title, prompt, key, validate):
        from ..errors import EfxFormatError
        text, ok = QInputDialog.getMultiLineText(self, title, prompt, "\n".join(getattr(self.state, key)))
        if not ok:
            return
        paths = tuple(dict.fromkeys(p.strip() for p in text.splitlines() if p.strip()))
        try:
            tuple(validate(paths, self.state.library.effect))
        except EfxFormatError as error:
            self.state.refused.emit(str(error))
            return
        setattr(self.state, key, paths)
        self.state.staging.emit()

    def _colliders(self):
        from ..motion.vortexel_colliders import static_bodies
        text, ok = QInputDialog.getMultiLineText(
            self, self.tr("Test colliders"), self.tr(
                'World-space JSON array. Example [{"shape":"sphere","center":[0,0,0],"radius":1,"group":0}]\n'
                'Use size [x,y,z] for box, radius and length for capsule. Optional rotation [x,y,z,w].'),
            json.dumps([body.config() for body in self.state.colliders], indent=2))
        if not ok:
            return
        try:
            self.state.colliders = static_bodies(json.loads(text) if text.strip() else [])
        except ValueError as error:
            self.state.refused.emit(str(error))
            return
        self.state.staging.emit()

    def _subscene_sources(self):
        from ..errors import EfxFormatError
        from ..motion.linked import subscenes
        text, ok = QInputDialog.getMultiLineText(
            self, self.tr("Subscene sources"),
            self.tr("Wilds EFX resource paths with DrawSubscene, one per line.\n"
                    "These supply the VFX subscene texture for materials and decals. Clear for black."),
            "\n".join(self.state.subscene_sources))
        if not ok:
            return
        paths = tuple(dict.fromkeys(p.strip() for p in text.splitlines() if p.strip()))
        try:
            tuple(subscenes(paths, self.state.library.effect))
        except EfxFormatError as error:
            self.state.refused.emit(str(error))
            return
        self.state.subscene_sources = paths
        self.state.staging.emit()

    def _fluid_sources(self):
        from ..errors import EfxFormatError
        from ..motion.particle_fluid import shared_target, source_effects
        effect = self.state.document.effect
        text, ok = QInputDialog.getMultiLineText(
            self, self.tr("Fluid sources"),
            self.tr("EFX resource paths sharing {0}\nOne path per line. Clear to use local emitters only.").format(
                shared_target(effect)), "\n".join(self.state.fluid_sources))
        if not ok:
            return
        paths = tuple(dict.fromkeys(p.strip() for p in text.splitlines() if p.strip()))
        if paths:
            try:
                tuple(source_effects(effect, paths, self.state.library.effect))
            except EfxFormatError as error:
                self.state.refused.emit(str(error))
                return
        self.state.fluid_sources = paths
        self.state.staging.emit()

    def _collision_stencil(self, value: int) -> None:
        self.state.collision_stencil = value
        self.state.staging.emit()

    def _collision_material(self, name):
        self.state.collision_material = name
        self.state.staging.emit()

    def _checkerboard(self, on: bool) -> None:
        self.checkerboard = on
        self._played()

    def _triangle_depth(self, on: bool) -> None:
        self.triangle_depth = on
        self._played()

    def _stable_slots(self, on: bool) -> None:
        self.state.stable_slots = on
        self.state.staging.emit()

    def _independent_seeds(self, on: bool) -> None:
        self.state.independent_seeds = on
        self.state.staging.emit()

    def _mirror(self, on: bool) -> None:
        self.state.mirror = on
        self.state.staging.emit()

    def _ground(self, *_) -> None:
        self.height.setEnabled(self.grounding.isChecked())
        if self.depth_button is not None:
            self.depth_button.setEnabled(self.grounding.isChecked())
        self.state.world = self.height.value() if self.grounding.isChecked() else None
        self.state.staging.emit()
        self.draw()

    def _solid(self) -> None:
        hidden, corners = self.view.hidden_keys, []
        for loaded in self.motions.preview.scene.loaded_meshes():
            mesh = loaded.drawn
            if loaded.key in hidden or mesh.bones is not None or not mesh.batches:
                continue
            points = np.asarray(mesh.vertices, np.float32).reshape(-1, 3)
            if mesh.transform_matrix is not None:
                points = transform_points(points, mesh.transform_matrix)
            corners.append(points[np.concatenate([batch.indices for batch in mesh.batches])])
        self.state.solid = fastparticles.Solid(np.concatenate(corners)) if corners else None
        self.state.staging.emit()

    def _rewind(self) -> None:
        self.state.playback.set_frame(0.0)

    def _looked(self, *_) -> None:
        self._tell()
        view = replace(self.view.view_camera()[0], jitter=(0.0, 0.0), previous=None)
        if self.state.view is not None and camera_key(view) == camera_key(self.state.view):
            return
        self.state.camera, self.state.view = camera_world(view.view), view
        if self.state.timeline is not None and self.state.timeline.viewed:
            self.state.staging.emit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.view is None:
            self.motions = CharacterMotions(self.state.library.host, self, own=False)
            self.motions.transport.hide()
            self.motions.widget(0).hide()
            self.motions.preview.scene.idle_scene = lambda: origin(self.mark)
            self.motions.preview.scene.renderables_changed.connect(self._solid)
            self.motions.preview.played.connect(self._cast)
            self.state.cast, self.state.owner_mesh = WeakMethod(self.cast), WeakMethod(self.owner_mesh)
            self.view = self.motions.preview.scene.preview
            self.rows.insertWidget(1, self.motions, 1)
            self.view.set_scene(origin(self.mark), reset_camera=True)
            self.view.set_edit_tool(self.tool)
            self.view.device_view_changed.connect(self._looked)
            self.view.component_sources["effects"] = self._effects
            self.state.view = replace(self.view.view_camera()[0], jitter=(0.0, 0.0), previous=None)
            self.state.camera = camera_world(self.state.view.view)
        if not self.state.staged:
            self.state.staged = True
            self.state.staging.emit()
        self._played()

    def _selection(self, *_):
        selected = {id(self.state.container_of(node)) for node in self.state.selection}
        picked = frozenset(i for i, entry in enumerate(self.state.document.effect.emitters)
                           if id(entry) in selected and not entry.header.get("root"))
        if self.solo.isChecked() and picked:
            self.isolate(picked)
        elif not self.solo.isChecked():
            self.isolate(None)
        self.draw()

    def isolate(self, indices):
        if self.only != indices:
            self.only, self._filtered = indices, None
            self._played()

    def shown(self):
        """The timeline drawn: the frames made so far up to the playhead while the rest are made."""
        timeline = self.state.timeline if self.state.preview is None else self.state.preview
        if timeline is None or self.only is None:
            self._filtered = None
            return timeline
        if self._filtered is None or self._filtered[0] is not timeline:
            self._filtered = timeline, timeline.isolated(self.only)
        return self._filtered[1]

    def shots(self) -> list:
        return [] if (timeline := self.shown()) is None else timeline.shots

    def _effects(self) -> tuple:
        timeline, host = self.shown(), self.state.library.host
        context = resource_context_for_handler(host)
        if timeline is None or timeline.packs is None or context is None or not any(
                timeline.draws) and not any(timeline.gpu_draws) and not any(timeline.mesh_draws) and not any(
                    timeline.decal_draws) and not any(timeline.point_lights) and not any(timeline.clusters) and not any(
                        timeline.radial_draws) and not any(timeline.shakes):
            return ()
        depth = self.state.world if self.depth_button is not None and self.depth_button.isChecked() else None
        solids = (self.state.solid, self.state.enemy) if self.triangle_depth else ()
        frames = timeline.draws
        if timeline.subscene_draws:
            frames = [[*local, *linked] for local, linked in zip(frames, timeline.subscene_draws)] + frames[
                len(timeline.subscene_draws):]
        receiver = self.state.world if any(timeline.decal_draws) or any(timeline.point_lights) else None
        return SceneEffectSource(_EFFECT, context.game, frames, timeline.packs.rule, host.resolve_resource,
                                 timeline.gpu_draws, timeline.mesh_draws, self.state.library.resource, depth,
                                 self.checkerboard, timeline.decal_draws, receiver, timeline.point_lights,
                                 self.lighting_probe, self.state.indirect, self.indirect_trace,
                                 clusters=timeline.clusters, handler=host,
                                 radial_draws=timeline.radial_draws, radial_trace=self.radial_trace,
                                 shakes=timeline.shakes, shake_trace=self.shake_trace, vertex_probe=self.vertex_probe,
                                 depth_solids=tuple(s for s in solids if s is not None)),

    def _played(self) -> None:
        timeline, shots = self.shown(), self.shots()
        owner = None if timeline is None else timeline.owner
        self.trail = None if owner is None or len(self.state.owner) < 2 else np.array(
            [owner(now)[12:15] for now in range(len(shots))], np.float32)
        if self.state.preview is None:   # the frames so far end at the playhead, not where the effect does
            self.state.playback.set_end_frame(float(max(len(shots) - 1, 0)))
        self.told = "" if timeline is None else self._report(timeline)
        if shots and not self.fitted:
            self.fit()
        if self.view is not None:
            self.motions.preview.scene.idle_lighting()
            self.view.materials_changed()
        self._tell()
        self.draw()

    def _tell(self) -> None:
        timeline = self.shown()
        hint = timeline is not None and self.view is not None and self.view.lighting_mode != "game" and (any(
            timeline.draws) or any(timeline.gpu_draws) or any(timeline.mesh_draws) or any(timeline.decal_draws)
            or any(timeline.point_lights) or any(timeline.clusters) or any(timeline.radial_draws)
            or any(timeline.shakes))
        text = self.told + (" " + html.escape(self.tr("The effects draw with Game lighting.")) if hint else "")
        if text != self.note.text():
            self.note.setText(text)

    def _report(self, timeline) -> str:
        codes = {"gpu": self.tr("GPU particles"), "lives": self.tr("no particle run"),
                 "gui": self.tr("GUI effects, which their GUI draws in game"),
                 REFUSED: self.tr("started by an emitter not built")}
        if timeline.motion is None:   # the pass before staging has no particles; the staged one follows
            return self.tr("Preparing playback…")
        missing = collections.Counter(codes.get(name, name) for track in timeline.tracks for name in track.unbuilt)
        text = self.tr("Emitters shown: {0} of {1}.").format(
            sum(id(track) in timeline.loci for track in timeline.tracks), len(timeline.tracks))
        if missing:
            text += " " + self.tr("Not built yet: {0}.").format(", ".join(
                f"{name} ({count})" for name, count in missing.most_common()))
        if undrawn := collections.Counter(codes.get(name, name) for track in timeline.tracks for name in track.undrawn):
            text += " " + self.tr("Not drawn yet: {0}.").format(", ".join(
                f"{name} ({count})" for name, count in undrawn.most_common()))
        if unrun := collections.Counter(name for track in timeline.tracks for name in track.unrun):
            text += " " + self.tr("Scripts not run: {0}.").format(", ".join(
                f"{name} ({count})" for name, count in unrun.most_common()))
        if scene := collections.Counter(name for track in timeline.tracks for name in track.scene):
            text += " " + self.tr("No scene to hit: {0}.").format(", ".join(
                f"{name} ({count})" for name, count in scene.most_common()))
        if approximated := collections.Counter(name for track in timeline.tracks for name in track.approximations):
            text += " " + self.tr("Approximations: {0}.").format(", ".join(
                f"{name} ({count})" for name, count in approximated.most_common()))
        if unfound := collections.Counter(path for track in timeline.tracks for path in track.unfound):
            text += " " + self.tr("Files not found: {0}.").format(", ".join(
                f"{path} ({count})" for path, count in unfound.most_common()))
        return html.escape(text)

    def fit(self, *_) -> None:
        from ..motion.capture import mesh_bounds, strip_bounds
        timeline, shots = self.shown(), self.shots()
        if self.view is None or not shots:
            return
        loci = timeline.loci
        from ..motion.clusters import animated_tracks
        animated = animated_tracks(timeline.clusters)
        points = [placed(loci[id(track)], final) for shot in shots[::max(1, len(shots) // 30)]
                  for track, final, _points in shot if track not in animated]
        points += [held for shot in shots for track, _final, held in shot if len(held) and track not in animated]
        points.extend(strip_bounds(timeline.draws))
        points.extend(mesh_bounds(timeline.mesh_draws, self.state.library.resource, animated))
        if timeline.clusters:
            from ..motion.clusters import bounds
            points.extend(bounds(timeline.clusters, self.state.library.resource))
        if timeline.decal_draws:
            from ..motion.decals import bounds
            points.extend(bounds(timeline.decal_draws))
        if timeline.point_lights:
            from ..motion.point_lights import bounds
            points.extend(bounds(timeline.point_lights, self.state.world))
        if points:
            points = np.concatenate(points).astype(np.float64)
            points = points[np.isfinite(points).all(axis=1)]
            if not len(points):
                return
            low, high = points.min(axis=0), points.max(axis=0)
            spare = max(_ROOM - float((high - low).max()), 0.0) / 2
            self.mark = (float((high - low).max()) + 2 * spare) * _MARK
            if not self.motions.preview.scene.loaded_meshes():
                self.view.set_scene(origin(self.mark), reset_camera=False)
            self.view.fit_points(np.array((low - spare, high + spare)))
            self.fitted = True

    def draw(self, *_) -> None:
        shots = self.shots()
        if self.view is None:
            return
        now = min(int(self.state.playback.frame), len(shots) - 1)
        shot = shots[now] if shots else ()
        self.view.set_time_effects({_EFFECT: now} if shots else {})
        if self.hide_helpers:
            self.tool.shown = ()
            self.view.edit_tool_changed()
            return
        chosen, loci = self.state.container_of(self.state.current), self.shown().loci if shots else {}
        reach, marks = self.view.extent * _REACH, []
        if self.state.world is not None:
            marks.append(LitLines(ground(self.view.extent, self.state.world), 1.0, _GROUND, False))
        if shot and self.marking.isChecked():   # one batch of lines or points per colour, the chosen emitter's last
            finals = np.array([final for _track, final, _points in shot], np.float32)
            for axis, colour in enumerate(_AXES):
                rows = finals[:, axis, :3]
                lengths = np.maximum(np.linalg.norm(rows, axis=1), np.float32(1e-9))[:, None]
                marks.append(LitLines(np.stack([finals[:, 3, :3], finals[:, 3, :3] + rows / lengths * reach], 1),
                                      2.0, colour, False))
            batches: dict[tuple, list] = {}
            for track, final, points in shot:
                mine = track.container is chosen
                batches.setdefault((mine, _GRAIN, _CHOSEN if mine else _LOCUS), []).append(
                    placed(loci[id(track)], final))
                if len(points):
                    batches.setdefault((mine, _DOT, _CHOSEN if mine else _LIVE), []).append(
                        np.asarray(points, np.float32).reshape(-1, 3))
            for (_mine, size, colour), parts in sorted(batches.items(), key=lambda item: item[0][:2]):
                marks.append(LitPoints(np.concatenate(parts).astype(np.float32, copy=False), size, colour, False))
        if self.trail is not None and len(self.trail) > 1:
            marks.append(LitLines(np.stack([self.trail[:-1], self.trail[1:]], axis=1), 1.0, _LOCUS, False))
        if self.state.owner:
            marks.append(LitPoints(np.array([rows[3, :3] for rows in self.state.owner.values()], np.float32), _DOT,
                                   _LIVE, False))
        self.tool.shown = tuple(marks)
        self.view.edit_tool_changed()

    def owner_rows(self) -> np.ndarray:
        if self.held is not None:
            return self.held
        owner = self.state.owner
        return np.reshape(np.array(OwnerPath(owner)(int(self.state.playback.frame)), np.float32), (4, 4)) if (
            owner) else np.eye(4, dtype=np.float32)

    def owner_gizmo(self):
        if not self.owning.isChecked():
            return None
        rows = self.owner_rows()
        return rows[3, :3], 1.0, rows[:3, :3] / np.linalg.norm(rows[:3, :3], axis=1)[:, None]

    def place_owner(self, commit: bool) -> None:
        if commit and self.held is not None:
            self.state.owner[int(self.state.playback.frame)] = self.held
            self.state.staging.emit()
        self.grabbed = self.held = None
        self.draw()

    def _clear_owner(self) -> None:
        if self.state.owner:
            self.state.owner.clear()
            self.state.staging.emit()
        self.draw()

    def _list(self, shown: bool) -> None:
        self.motions.widget(0).setVisible(shown)

    def _cast(self) -> None:
        self._pose(self.state.playback.frame)
        self.state.staging.emit()

    def _moment(self, frame: float) -> float:
        moved, end = float(frame) * self.motions.transport.rate_spin.value() / 60, self.motions.playback.end_frame
        return moved % end if end else moved

    def _pose(self, frame: float) -> None:
        if self.motions is not None and self.motions.preview.sampler is not None:
            self.motions.preview.set_frame(self._moment(frame))

    def cast(self, frames: int) -> CastJoints | JointPaths | None:
        preview = self.motions.preview
        poser, sampler, rig = preview.poser, preview.sampler, preview.rig()
        if poser is None or sampler is None or rig is None:
            if self.surface_path:
                owner = OwnerPath(self.state.owner) if self.state.owner else None
                return owner_inputs(self.state.library, owner, self.surface_path)[1]
            return None
        key = (id(sampler), id(rig), frames, self._moment(1.0), self.motions.playback.end_frame, preview.lock_root)
        if self.posed[0] != key:
            index, models = next(at for at, entry in enumerate(poser.rigs) if entry.rig is rig), []
            for now in range(frames):
                for _ in poser.poses(sampler, self._moment(now), preview.lock_root, True):
                    pass
                models.append(poser.joint_models(index).copy())
            self.posed = key, models
            self._pose(self.state.playback.frame)
        return CastJoints(rig.names, self.posed[1], OwnerPath(self.state.owner) if self.state.owner else None,
                          {rig.names[at]: rig.names[other] for at, other in enumerate(rig.symmetry)
                           if 0 <= other < len(rig.names)})

    def owner_mesh(self) -> tuple | None:
        preview = self.motions.preview
        rig = preview.rig()
        if self.surface_path:
            if rig is not None and preview.poser is not None and preview.sampler is not None:
                return self.state.library.resource(self.surface_path), set(rig.names)
            return owner_inputs(self.state.library, None, self.surface_path)[0]
        held = None if rig is None else next((handler.mesh for owner, handler in preview.shown_meshes()
                                              if owner is rig), None)
        return None if held is None else (held, set(rig.names))

    def cleanup(self) -> None:
        self.transport.stop()
        if self.motions is not None:
            self.motions.cleanup()
