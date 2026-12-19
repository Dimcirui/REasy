"""See docs/internals/efx-playback.md, Timeline."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field

lazy import numpy as np

lazy from file_handlers.efcsv import EfcsvFile
lazy from file_handlers.uvs.uvs_file import UvsFile

from ..expression import name_text
from ..model import Container, Effect, Item
from ..schema import name_hash

lazy from ..motion.capture import NONE, locus, resolved, shot
lazy from ..motion.decals import projector
lazy from ..motion.point_lights import point_source
lazy from ..motion.radial_blur import radial_source
lazy from ..motion.camera_shake import shake_source
lazy from ..motion.clusters import cluster_sources
lazy from .behavior import collect
lazy from ..motion.draws import construct_mesh, frame_draws
lazy from ..motion.engine import unbuilt
lazy from ..motion.fluid import FluidRecord
lazy from ..motion.listening import CpuSource
lazy from ..motion.particle_fluid import ParticleGrid
lazy from ..motion.rules import Staged
lazy from ..motion.words import resources_loaded
from .actions import IDLE, KILL, START, STOP, BoltCollider, Branch, Collider, EffectRun, EmitterRun, Launcher, Tick, holds
from .emitter import Step, binds_last, gpu_kind, late, slots
from .formula import ITEMS, externs_read, lane_values, refuse, scene_bound
from .generator import MASK, Stream, member, signed
from .gpu import PARTS, field_kind, frozen, ranged, shader, unported
from .gpu_parts import gpu_ending, rewritten
from .gpu_sequence import sequenced
from .parts import ending, moving, tabled, unfollowed
from .selection import ROOT, embedded
from .sequence import linked

SPAWNS, LIVES, REFUSED = "spawns", "lives", "refused"
STARTS = ("start", "pause_start")
HELD, COPY = (1 << 20, 1 << 22), 16


class Parameters:
    """One set of external defaults per launch chain. Parent values take precedence by name and type."""

    def __init__(self, effect, rules, motion, parent=None, curves=None):
        own = {name_hash(p.name): p for p in effect.extern_parameters}
        self.names = {key: p.name for key, p in own.items()}
        self.held = {key: p.values for key, p in own.items()}
        # Only the root writes preview values. Linked effects inherit its row
        # by identity when both the name and type agree.
        for key in curves or ():
            curve = curves[key]
            self.names[key] = curve.name
            self.held[key] = dict(self.held.get(key, {"type": curve.code}))
            curve.write(self.held[key], 0)
        self.origins = {}
        if parent is not None:
            for key, p in own.items():
                inherit = key in parent.held and parent.held[key]["type"] == p.values["type"]
                self.origins[p.name] = "parent" if inherit else "file"
                if inherit:
                    self.held[key] = parent.held[key]
            self.names = parent.names | self.names
            self.held = parent.held | self.held
        self.externs = {key: row["value"] for key, row in self.held.items() if "value" in row}
        self.values = self.externs | {key: row["boolValue"] for key, row in self.held.items() if "boolValue" in row}
        self.lanes = lane_values(self.held, rules["formula"]) if "lanes" in rules["formula"] else {}
        self.motion = motion if parent is None else (
            motion.with_parameters(self.held) if motion is not None and own else parent.motion)
        if self.motion is not None:
            self.motion.joint_inputs = {k: row for k, row in self.held.items() if row.get("type") == 4}

    def refresh(self, changes, rules):
        # Readings, Spawn and materials retain these dictionaries throughout playback.
        shared = {k: row for k, row in changes.items() if self.held.get(k) is row}
        for key, row in shared.items():
            if "value" in row:
                self.externs[key] = self.values[key] = row["value"]
            elif "boolValue" in row:
                self.values[key] = row["boolValue"]
            if self.motion is not None:
                self.motion.parameters[key] = (row.get("value", 0.), tuple(row.get(f"color.{c}", 0) for c in "rgba"))
        if shared and "lanes" in rules:
            self.lanes.update(lane_values(shared, rules))

    def snapshot(self):
        from .parameters import value
        return {self.names[k]: value(v) for k, v in self.held.items()}


@dataclass(slots=True, eq=False)
class Launch:
    item: Item
    action: Container | None
    plays: list[tuple[Effect, list[Track], bool]] = field(default_factory=list)
    files: list[tuple[str, str]] = field(default_factory=list)
    per: int = 1


@dataclass(slots=True, eq=False)
class Track:
    container: Container
    index: int
    limits: dict[str, list[tuple[str, str]]]
    notes: list[tuple[str, str]]
    launch: Launch | None = None
    branch: Launch | None = None
    collide: Launch | None = None
    impact: Launch | None = None
    uvs: UvsFile | None = None
    tables: dict[str, EfcsvFile] = field(default_factory=dict)
    running: list[int] = field(default_factory=list)
    waiting: list[int] = field(default_factory=list)
    asked: list[int] = field(default_factory=list)
    spawned: list[int] = field(default_factory=list)
    stages: tuple[list[int], list[int], list[int]] = field(default_factory=lambda: ([], [], []))
    ends: list[int] = field(default_factory=list)
    endless: bool = False
    holding: bool = False
    field_kind: str | None = None
    referenced: dict[str, dict] = field(default_factory=dict)
    flat: bool = False
    held: tuple[int, int] = (0, 0)
    values: dict[tuple[str, str], dict[int, list]] = field(default_factory=dict)
    unbuilt: list[str] = field(default_factory=list)
    unrun: list[str] = field(default_factory=list)
    scene: list[str] = field(default_factory=list)
    unfound: list[str] = field(default_factory=list)
    undrawn: list[str] = field(default_factory=list)
    draw_checked: bool = False
    approximations: list[str] = field(default_factory=list)
    joint_names: set[str] = field(default_factory=set)
    missing_joints: set[str] = field(default_factory=set)
    top_index: int = -1
    source_path: str | None = None
    group_enabled: bool | None = None
    group_source: str = ROOT
    parameters: Parameters | None = field(default=None, repr=False)
    covered: list[tuple[str, str]] = field(default_factory=list)
    setup: dict = field(default_factory=dict)

    def shows(self, part: str) -> bool:
        return not self.limits[SPAWNS] and (part == SPAWNS or not self.limits[LIVES])

    def weigh(self, own: int, cpu: bool) -> tuple[str, str] | None:
        if not self.shows(LIVES):
            self.held = COPY * self.shows(SPAWNS), 0
            return None
        alone = (max(own, COPY), 0) if cpu else (COPY, own)
        inner = [(launch.per, track.held) for launch in self.launches() if cpu
                 for _, tracks, _ in launch.plays for track in tracks]
        pool = 2 * own * self.branch.per if cpu and self.branch is not None else 0
        self.held = tuple(part + 2 * own * sum(per * row[at] for per, row in inner) + pool * (not at)
                          for at, part in enumerate(alone))
        if all(part <= most for part, most in zip(self.held, HELD)):
            return None
        self.held = COPY, 0
        return ("slots", str(own)) if any(part > most for part, most in zip(alone, HELD)) else ("started", "")

    def launches(self) -> list[Launch]:
        return [launch for launch in (self.launch, self.branch, self.collide, self.impact) if launch is not None]

    @property
    def open(self) -> int:
        return self.running[-1] - self.ends.count(len(self.running) - 1) if self.running else 0

    def record(self, now: int, step: Step, live: bool, solved: dict) -> None:
        for name, held in solved.items():
            for slot, values in held.taken.items():
                self.values.setdefault((name, slot), {}).setdefault(now, []).extend(values)
            held.taken.clear()
        for row in (self.running, self.waiting, self.asked, self.spawned, *self.stages):
            row.extend([0] * (now + 1 - len(row)))
        self.running[now] += 1
        self.waiting[now] += step.held
        self.asked[now] += step.asked
        self.spawned[now] += step.spawned
        for row, count in zip(self.stages, step.stages):
            row[now] += count
        if not live:
            self.ends.append(now)

    def hold(self, now: int) -> None:
        if len(self.running) == now and (count := self.open):
            for row, value in zip((self.running, self.waiting, self.asked, self.spawned, *self.stages),
                                  (count, self.waiting[-1], 0, 0, *(stage[-1] for stage in self.stages))):
                row.append(value)


def tracked(tracks: list[Track]):
    for track in tracks:
        yield track
        for _, nested, _ in (play for launch in track.launches() for play in launch.plays):
            yield from tracked(nested)


def stream_keys(tracks, parent):
    """Keep siblings independent when a comparison enables another action or emitter."""
    for track in tracks:
        path = f"{parent}/{track.group_source}:{track.index}"
        yield track, (path, 0)
        for launch in track.launches():
            for number, (_, nested, _) in enumerate(launch.plays):
                yield from stream_keys(nested, f"{path}/{launch.item.type}:{number}")


def idle(items: dict[str, dict], rules: dict) -> bool:
    return not any(name in items for name in ("Spawn", *rules["fluids"]["kinds"], *rules["fluids"]["slotted"]))


def limits(items: dict[str, dict], rules: dict, field: str | None = None, flat: bool = False,
           moved: bool = False) -> tuple[dict[str, list[tuple[str, str]]], list[tuple[str, str]]]:
    kind = gpu_kind(items, rules)
    unread = idle(items, rules) and (kind is not None or "Layout" in items)
    found, covered = {SPAWNS: [("none", "Spawn")] if unread else [], LIVES: []}, []
    found[SPAWNS] += [("flat", name) for name in rules["draws"]["spatial"] if flat and name in items]
    order, redrawn = list(items), rules["seed"].get("redrawn")
    if redrawn in items and "FixRandomGenerator" in items and order.index(redrawn) < order.index("FixRandomGenerator"):
        found[SPAWNS].append(("unpicked", redrawn))
    found[SPAWNS] += [("later", name) for name in rules["fluids"]["unbuilt"] if name in items and not flat]
    modular = "modular" in rules and kind in rules["modular"]["types"]
    for rule in rules["limits"]:
        if "claims" in rule or not {rule["item"], rule.get("with", rule["item"])} <= items.keys() or (
                rule.get("gpu") and kind is None) or (rule.get("cpu") and kind is not None) or rule.get(
                "modular", False) != modular or rule.get("moved") and moved:
            continue
        if "shares" in rule and not binds_last(items, rules, kind, rule["item"], rule["shares"]):
            continue
        if rule.get("sequenced") and not (sequenced(items, rules["sequence"], kind) or rewritten(items, rules, kind)):
            continue
        if "bound" in rule and rule["bound"] in late(items, rules, kind):
            continue
        if "when" in rule and not ((held := items.get(rule["when"][0])) is not None and member(
                held, rule["when"][1]) == rule["when"][2]):
            continue
        if rule.get("held") and not holds(items, rules):
            continue
        if (rule["why"] == "cloud" and "point_clouds" in rules
                and rules["point_clouds"].lookup(items[rule["item"]]) is not None):
            continue
        if "member" in rule and "range" not in rule and not any(member(items[rule["item"]], rule["member"])):
            continue
        if "range" in rule:
            low, high = rule["range"]
            value = member(items[rule["item"]], rule["member"])
            if "into" in rule:
                value = member(items[rule["item"]], rule["into"]) // value if value else 1
            if value < low or (high is not None and value > high):
                continue
        row = (rule["why"], ".".join(filter(None, (rule["item"], rule.get("member")))))
        found[rule["part"]].append(row)
        covered += [row] * bool(rule.get("device") and kind is not None)
    found[LIVES] += [] if flat else branching(items, rules, moved)
    if kind is not None and not modular and (path := shader(items, rules)):
        found[LIVES].append(("program", path))
    if modular:
        found[SPAWNS] += unmodelled(items, rules, kind)
    elif kind is not None:
        parts = None if ranged(items.get("Life"), rules) else (*PARTS[:2], PARTS[3]) if sequenced(
            items, rules["sequence"], kind) or rewritten(items, rules, kind) else PARTS[:2] if gpu_ending(
            items, rules["parts"], kind) else ()
        if frozen(items, rules["gpu"]["frozen"], kind, late(items, rules, kind), field):
            parts = parts and (*parts, PARTS[2])
        elif parts is None and rules["gpu"]["model"] == "time":
            parts = (*PARTS[:2], PARTS[3])
        randoms = [("random", name) for name in unported(items, rules, parts)]
        found[LIVES] += randoms
        covered += [row for row in randoms if rules["chain"][row[1]].get("device")]
    return found, covered


def unmodelled(items: dict[str, dict], rules: dict, kind: str) -> list[tuple[str, str]]:
    modular, capacity, after = rules["modular"], rules["gpu"]["capacity"], late(items, rules, kind)
    group, bits = modular["group"], member(items[kind], modular["bits"])
    aligned = (member(items[kind], capacity) + group - 1) & MASK & -group
    found = [("later", f"{kind}.{capacity}")] if aligned > group else []
    for name, bit in modular["modules"].items():
        if bits >> bit & 1 and (name not in items and name != "Spawn" or name in after):
            found.append(("later", name))
    return found


def branching(items: dict[str, dict], rules: dict, moved: bool = False) -> list[tuple[str, str]]:
    rule = rules.get("branch")
    if rule is None or not {rule["item"], rule["type"]} <= items.keys() or items[rule["type"]][rule["mode"]] not in (
            *rule["strikes"], *rules.get("bolt", {}).get("starts", ())):
        return []
    fields, blink = items[rule["item"]], rule["blink"]
    fewest, extra = (items[rule["type"]][name] for name in rule["points"])
    # The Wilds path uses the actual control points and Blink's alphaRate.
    # One segment suffices, and its first point is a valid branch location.
    placed = moved and "positioned" in rule
    invalid = (not fields[rule["threshold"]] <= (1 if placed else 0)
               or not lowest(fields, rule) >= (0 if placed else rule["least"])
               or fewest < (1 if placed else rule["fewest"]) or extra < 0)
    found = [("bolt", rule["item"])] if invalid else []
    if (held := items.get(blink["item"])) is not None:
        mode = held[blink["mode"]] if "mode" in blink else None
        bounded = all(0 <= held[name] <= blink["most"] for name in blink["rates"])
        if (mode in blink.get("adds", ()) and not (placed and bounded) or
                mode in blink.get("clamps", (None,)) and not bounded):
            found.append(("later", blink["item"]))
    return found


def lowest(fields: dict, rule: dict):
    start, extent = (np.float32(fields[name]) for name in rule["range"])
    return start if not extent < 0 else (start + extent) - np.float32(rule["margin"]) * np.spacing(
        max(abs(start), abs(extent)))


def off(items: dict[str, dict], rules: dict) -> bool:
    if "masked" not in rules["draws"]:
        return False
    item, name = rules["draws"]["masked"]
    return item in items and not items[item][name]


def notes(items: dict[str, dict], rules: dict, names: dict[int, str], moved: bool,
          gpu_speed: bool = False) -> list[tuple[str, str]]:
    if off(items, rules):
        return [("off", rules["draws"]["masked"][0])]
    found = [(why, key) for key, why in rules["notes"].items() if not (moved and why == "moving")
             and (parts := key.partition("."))[0] in items and (not parts[2] or items[parts[0]][parts[2]])]
    if idle(items, rules) and gpu_kind(items, rules) is None and "Layout" not in items:
        found.append(("none", "Spawn"))
    if not any(name in items for name in rules["draws"]["typed"]):
        found.append(("untyped", ""))
    kinds = ("scene",) if moved or gpu_speed else ("scene", "emitter_speed")
    found += [("scene", name) for name in ITEMS if name in items and scene_bound(items[name], rules["formula"], None,
                                                                                   kinds)]
    channels = {name: {slot for pair in entry["slots"].values() for slot in pair}
                for name, entry in rules["formula"].get("channels", {}).items()
                if name in items and gpu_kind(items, rules) is not None}
    found += [("scene", name) for name, slots in channels.items()
              if scene_bound(items[name], rules["formula"], slots, kinds)]
    solved = {name: None for name in (*ITEMS, rules["seed"].get("redrawn")) if name in items} | channels
    read = {hashed for name, slots in solved.items() for hashed in externs_read(items[name], rules["formula"], slots)}
    read |= {value for kind in ("Spawn", "Life") if kind in items for key, value in items[kind].items()
             if key.endswith(".extern") and value is not None}
    if read:
        found.append(("extern", ", ".join(sorted(name_text(hashed, names) for hashed in read))))
    return found


def walk(play: EffectRun):
    for run in play.runs:
        yield run
        for launcher in run.launchers:
            for nested in (play for instance in launcher.pool for play in instance.plays):
                yield from walk(nested)


def fluids(play: EffectRun, camera: tuple, paused=False, extra=()) -> None:
    motions = [(run, run.emitter.motion) for run in play.runs if run.emitter.motion is not None]
    rows = b"".join(motion.engine.fluid_rows(motion.source, run.track.index) for run, motion in motions
                    if motion.source is not None)
    for run, motion in motions:
        if isinstance(motion.fluid, FluidRecord):
            motion.fluid.record(motion.engine, rows, camera, run.emitter.stepped)
        elif isinstance(motion.fluid, ParticleGrid):
            if not paused:
                motion.fluid.record(run.emitter, play.runs, extra)
            # A shared render target can have no direct draw at all.
            motion.fluid.ticks.append(len(motion.fluid.inputs))
    for run in play.runs:
        for launcher in run.launchers:
            for nested in (play for instance in launcher.pool for play in instance.plays):
                fluids(nested, camera, paused)


class Timeline:
    def __init__(self, effect: Effect, rules: dict, sample: int = 0, limit: int = 600,
                 actions: dict[int, str] | None = None, *, uvs=None, found=None, files=None, tables=None,
                 stop=None, motion: dict | None = None, camera: np.ndarray | None = None, device=None, owner=None,
                 joints=None, resources=None, mirror: bool = False, world: float | None = None, solid=None,
                 packs=None, view=None, mesh=None, early: tuple | None = None, observe=None, wind=(0.0, 0.0, 0.0),
                 mesh_timer="emitter", prepared=None, stable_slots=False, collision_stencil=0, fluid_inputs=None,
                 enabled_parts=None, point_clouds=None, enemy=None, group_masks=None, decal_source=None,
                 subscene_draws=(), light_scale=None, parameter_curves=None, local_wind=True, wind_inputs=None,
                 indirect=None, clusters=False, cluster_origin="authored", radial_blur=False, camera_shake=False,
                 collision_material=None, dynamic_colliders=True, colliders=(), collider_inputs=None,
                 independent_seeds=False):
        """``early`` gets the first frames drawn (see ``drawn_so_far``).

        ``prepared(play)`` runs once before the first tick, e.g. to capture GPU slot indices.
        ``observe(frame, play)`` can read the live CPU state at the same instant as the shot.
        The callback and mutable particle slots belong to this playback only.
        """
        if mesh_timer == "particle":
            rules = rules | {"formula": rules["formula"] | {"mesh_timer": mesh_timer}}
        if wind is not None and rules["formula"].get("effect_version") == 5571972:
            formula = rules["formula"]
            rules = rules | {"formula": formula | {"wind_speed": math.hypot(*wind),
                                                  "variables": formula["variables"] | {"WIND_SPEED": "wind_speed"}}}
        if enabled_parts is not None:
            rules = rules | {"enabled_parts": enabled_parts}
        if point_clouds is not None:
            rules = rules | {"point_clouds": point_clouds}
        if enemy is not None:
            rules = rules | {"enemy": enemy}
        if collision_material is not None:
            rules = rules | {"collision_material": collision_material}
        if indirect is not None:
            rules = rules | {"indirect": indirect}
        if device is not None and motion is not None and motion.get("borrower") == 5571972:
            # Real source particle data lets SpawnListener handle collision,
            # timing and moving-source limits that the counter model cannot.
            rules = rules | {"limits": [row for row in rules["limits"] if row.get("bound") != "Listener"],
                             "gpu_listener": True}
        self.rules, self.source, self.owner = rules, Stream((sample + 1) * 0x9E3779B1, rules["seed"]["bits"]), owner
        self.motion = None if motion is None else Staged(motion, effect, camera, device, resources, mirror,
                                                         None if joints is None else joints.partners, world, solid,
                                                         uvs, view, mesh, wind, stable_slots, collision_stencil)
        self.wind_field, self.wind_sources, self.wind_inputs = None, {}, wind_inputs or {}
        self.collider_field, self.collider_sources, self.collider_inputs = None, {}, collider_inputs or {}
        if dynamic_colliders and motion is not None and motion.get("borrower") == 5571972:
            from ..motion.vortexel_colliders import Field as ColliderField
            self.collider_field = self.motion.collider_field = ColliderField(colliders)
        if local_wind and wind is not None and motion is not None and motion.get("borrower") == 5571972:
            from ..motion.turbulence import Field
            self.wind_field = self.motion.wind_field = Field()
        self.joints = joints
        self.uvs, self.found, self.files, self.tables, self.packs = uvs, found, files, tables, packs
        self.player = self.source.next() & 0xFFF
        self.parameter_curves = parameter_curves
        root_parameters = Parameters(effect, rules, self.motion, curves=parameter_curves)
        self.parameters = {(): root_parameters}
        self.names, self.externs = root_parameters.names, root_parameters.externs
        self.values, self.lanes = root_parameters.values, root_parameters.lanes
        self.group_masks = group_masks or {}
        self.decal_source, self.decal_draws = decal_source, []
        self.light_scale, self.point_lights = light_scale, []
        self.radial_blur, self.radial_draws = radial_blur, []
        self.camera_shake, self.shakes = camera_shake, []
        self.cluster_resource, self.clusters = resources if clusters else None, []
        self.cluster_clips = {}
        self.cluster_origin = cluster_origin
        self.subscene_draws = subscene_draws
        self.tracks = self.describe(effect)
        self.streams = dict(stream_keys(self.tracks, f"EFX/{sample}")) if independent_seeds else None
        for root in self.tracks:
            for track in tracked([root]):
                track.top_index = root.index
        self.fluid_inputs = fluid_inputs or {}
        if self.parameter_curves:
            self.apply_parameters(0)
        play = self.effect_run = self.play(self.tracks)
        if prepared is not None:
            prepared(play)
        self.direct(actions)
        waking = (*STARTS, "step") if rules["player"]["step_starts"] else STARTS
        last = max((frame for frame, name in self.actions.items() if name in waking and frame < limit), default=0)
        self.shots, self.loci, self.draws, self.gpu_draws, self.mesh_draws, refused, emitters = (
            [], {}, [], [], [], {}, {})
        for now in range(limit):
            if stop is not None and stop():
                break
            self.advance(now)
            if self.motion is not None:
                if self.decal_source is not None:
                    self.decal_draws.append(collect(walk(play), "decals"))
                if self.light_scale is not None:
                    self.point_lights.append(collect(walk(play), "point_sources"))
                if self.radial_blur:
                    self.radial_draws.append(collect(walk(play), "radial_sources"))
                if self.camera_shake:
                    self.shakes.append(collect(walk(play), "shake_sources"))
                if self.cluster_resource is not None:
                    self.clusters.append(collect(walk(play), "cluster_sources"))
                if observe is not None:
                    observe(now, play)
                self.shots.append(shot(walk(play)))
                if packs is not None:
                    if self.motion.camera is not None:
                        extra = [source for frames in self.fluid_inputs.values() for source in frames.get(now, ())]
                        fluids(play, self.motion.camera, self.pausing, extra)
                    drawn, gpus, meshes = frame_draws(walk(play), packs, refused, emitters, now)
                    self.draws.append(drawn)
                    self.gpu_draws.append(gpus)
                    self.mesh_draws.append(meshes)
                else:
                    for run in walk(play):
                        if run.emitter.stepped:
                            construct_mesh(run.emitter)
                self.loci |= {id(run.track): locus(run.emitter.motion) for run in walk(play)
                              if run.emitter.drawn and id(run.track) not in self.loci}
                if early is not None and now == early[0] and packs is not None and (held := self.drawn_so_far()):
                    early[1](held)
            if play.state == IDLE and play.request != START and now >= last:
                break
        self.shots = resolved(self.shots)
        for run in walk(play) if self.motion is not None else ():
            why = "gpu" if run.emitter.gpu is not None else "lives"
            # A nested Track can be shared by several launched instances, including idle ones.
            track, emitter = run.track, run.emitter
            track.unbuilt = emitter.unbuilt or [why] * (emitter.motion is None)
            track.unrun = [] if emitter.motion is None else emitter.motion.unrun
            track.scene = [] if emitter.motion is None else emitter.motion.scene
            track.unfound = emitter.unfound
            if id(emitter.motion) in refused:
                track.undrawn = list(dict.fromkeys([*track.undrawn, *refused[id(emitter.motion)]]))
                track.draw_checked = not track.unbuilt
            track.approximations = emitter.approximations
            if (emitter.collider_field is not None and emitter.device is not None
                    and (self.collider_sources or self.collider_inputs or emitter.collider_field.fixed)):
                track.approximations[:] = [s.replace(", no dynamic colliders", ", estimated dynamic colliders")
                                           for s in track.approximations]
                if (dropped := emitter.collider_field.max_dropped):
                    track.approximations.append(f"VortexelCollider: up to {dropped} excess colliders skipped")
            if emitter.wind_field is not None and (self.wind_sources or self.wind_inputs):
                local = emitter.device is not None or emitter.motion.wind_field is not None
                if local:
                    track.approximations[:] = [s for s in track.approximations if s not in (
                        "PtVortexelWind: uniform wind", "PtVortexelWind: CPU uniform wind estimated from GPU")]
                    label = "GPU" if emitter.device is not None else "CPU estimated from GPU"
                    track.approximations.append(f"PtVortexelWind: {label}, previous tick procedural wind, no fluid grid")
                    if (dropped := emitter.wind_field.max_dropped):
                        track.approximations.append(f"PtVortexelWind: up to {dropped} excess wind sources skipped")
                elif emitter.gpu is None:
                    track.approximations.append("PtVortexelWind: rebuild fastparticles for local wind")
            if emitter.motion is not None:
                track.joint_names.update(emitter.motion.joint_names)
                track.missing_joints.update(emitter.motion.missing_joints)
        self.viewed = any(run.emitter.motion is not None and run.emitter.motion.viewed for run in walk(play))
        self.cut, self.finishing = play.state != IDLE or play.request == START, self.ending
        for run in walk(play):
            run.track.endless |= run.emitter.spawn is not None and run.emitter.spawn.endless
            run.track.holding |= any(
                particle.alive and particle.hold == self.rules["life"]["forever"] and not particle.held
                for particle in run.emitter.particles) or (
                run.emitter.gpu is not None and run.track.shows(LIVES) and run.emitter.gpu.holding)
            parts = run.emitter.gpu and run.emitter.gpu.parts
            for rule in (rule for rule in rules["limits"] if "claims" in rule and parts):
                held, row = run.track.limits[rule["part"]], (rule["why"], f"{rule['item']}.{rule['member']}")
                if parts.most >= rule["claims"] and row not in held:
                    held.append(row)

    def isolated(self, indices: frozenset[int]) -> Timeline:
        """Filter already simulated frames by the top-level emitter, keeping all its nested plays."""
        held = copy.copy(self)
        held.tracks = [track for track in self.tracks if track.index in indices]
        held.shots = [[row for row in frame if row[0].top_index in indices] for frame in self.shots]
        for name in ("draws", "gpu_draws", "mesh_draws", "decal_draws", "point_lights", "clusters", "radial_draws",
                     "shakes"):
            setattr(held, name, [[draw for draw in frame if draw.top_index in indices] for frame in getattr(self, name)])
        return held

    def direct(self, actions: dict[int, str] | None) -> None:
        self.actions, self.length, self.paused = actions or {}, 0, []
        self.asked, self.pausing, self.ending, self.enabled = "start", False, False, False

    def apply_parameters(self, now):
        root = self.parameters[()].held
        changed = {}
        for key, curve in self.parameter_curves.items():
            row = changed[key] = root[key]
            curve.write(row, now)
        for parameters in set(self.parameters.values()):
            parameters.refresh(changed, self.rules["formula"])

    def advance(self, now: int) -> bool:
        play, asked = self.effect_run, self.actions.get(now, self.asked)
        still, told = asked in STARTS and self.rules["player"]["still_start"], asked == "finish"
        if asked in STARTS:
            play.request, self.pausing, self.ending, self.enabled = START, asked == "pause_start", False, True
        elif asked in ("finish", "kill"):
            play.request, self.pausing, self.ending = KILL if told else STOP, False, told
        elif asked == "step" and self.enabled and (self.ending or play.state == IDLE and not self.pausing
                                                   and self.rules["player"]["step_starts"]):
            play.request, self.pausing, self.ending = START, False, False
        elif asked is not None:
            self.pausing = asked == "pause"
        self.asked, self.length = "pause" if asked == "step" else None, now + 1
        bodies = self.collider_field
        if bodies is not None and (bodies.producing or bodies.fixed or self.collider_inputs):
            if play.request == START:
                bodies.reset()
            if not self.pausing or play.request == START:
                bodies.begin(self.collider_inputs.get(now, ()))
            if bodies.local:
                self.collider_sources[now] = bodies.local
        field = self.wind_field
        if field is not None and (field.producing or self.wind_inputs):
            if play.request == START:
                field.pending = ()
            if not self.pausing or play.request == START:
                field.begin(self.wind_inputs.get(now, ()))
            if field.local:
                self.wind_sources[now] = field.local
        if self.pausing:
            self.paused.append(now)
            for track in tracked(self.tracks):
                track.hold(now)
            return True
        if self.parameter_curves:
            self.apply_parameters(now)
        tick = Tick(now, int(not still), self.ending, told, joints=None if self.joints is None else self.joints(now))
        if self.owner is not None:
            play.owner = self.owner(now)
        live = play.update(tick, True)
        for run in tick.queue:
            run.resume(tick)
        if bodies is not None and bodies.producing:
            bodies.collect(walk(play))
        if field is not None and field.producing:
            from ..motion.turbulence import sources
            field.pending = tuple(row for run in walk(play) for row in sources(run))
        self.ending &= live
        return live

    @property
    def end(self) -> int:
        return max((len(track.running) for track in self.tracks), default=0)

    def describe(self, effect: Effect, unseen: Container | None = None, chain: tuple[str, ...] = (),
                 launched: str | None = None, starter: str | None = None, scope: str = ROOT) -> list[Track]:
        tracks = []
        if chain not in self.parameters:
            parent = self.parameters[chain[:-1]]
            self.parameters[chain] = Parameters(effect, self.rules, self.motion, parent) if (
                self.rules["formula"].get("effect_version") == 5571972) else parent
        parameters = self.parameters[chain]
        # A PlayEmitter payload has its own indices. Never reuse its parent's
        # mask, even if the payload is embedded inside a PlayEfx document.
        selected = self.group_masks.get(scope)
        for index, container in enumerate(effect.emitters):
            if container.header.get("root"):
                continue
            items = {item.type: item for item in container.items}
            fields = {kind: item.fields | item.extras for kind, item in items.items()}
            refuse(fields, self.rules["formula"])
            kind = gpu_kind(fields, self.rules)
            loaded = None if kind is None else field_kind(fields, effect.fields, self.rules["gpu"]["frozen"],
                                                           late(fields, self.rules, kind))
            rule = None if self.motion is None or (packing := self.motion.gpu) is None else packing["field"]
            at = fields[rule["item"]][rule["index"]] if rule is not None and rule["item"] in fields else -1
            referenced = {item.type: item.fields | item.extras for item in effect.fields[at].items[::-1]} if (
                0 <= at < len(effect.fields)) else {}
            flat = not effect.header["rootDimension"] & 1
            moved = self.motion is not None and launched not in self.motion.rules["unplaced"] and not flat and (
                kind is None) and not unbuilt(
                fields, self.motion, self.rules, tabled(fields, self.rules["parts"], self.tables)[0])
            held, covered = limits(fields, self.rules, loaded, flat, moved)
            gpu_speed = (self.motion is not None and kind is not None and not flat
                         and self.rules["formula"].get("effect_version") == 5571972)
            hints = notes(fields, self.rules, parameters.names, moved, gpu_speed)
            track = Track(container, index, held, hints, field_kind=loaded,
                          group_enabled=None if selected is None else index in selected, group_source=scope,
                          parameters=parameters,
                          referenced=referenced, flat=flat, covered=covered, setup={
                              **container.header, "dimension": effect.header["rootDimension"],
                              "launcher": starter, "actions": len(effect.actions),
                              "rooted": {item.type: item.fields for row in effect.emitters if row.header.get("root")
                                         for item in row.items},
                              "loaded": {} if self.motion is None else resources_loaded(
                                  fields, self.found, self.motion.rules["words"]),
                              "bound": set() if self.motion is None else {item.type for item in container.items if any(
                                  index != self.motion.rules["bound"]["unbound"] for index in item.binding_indices)}})
            if unseen is not None:
                track.limits[SPAWNS].append(("parent", unseen.name))
            played = not rewritten(fields, self.rules, kind)
            if track.shows(LIVES) and (path := linked(fields, self.rules["sequence"], played)):
                track.uvs = self.uvs(path) if self.uvs is not None else None
                if track.uvs is None:
                    whole = "modular" in self.rules and kind in self.rules["modular"]["types"]
                    track.limits[SPAWNS if whole else LIVES].append(self.lacked(path, "missing", "unread"))
            if self.motion is not None and track.uvs is None and (
                    self.uvs is not None and (path := linked(fields, self.rules["sequence"], False))):
                track.uvs = self.uvs(path)
            if track.shows(LIVES) and not flat and ending(fields, self.rules["parts"]) and (
                    held := unfollowed(fields, self.rules["parts"], self.found)):
                track.limits[LIVES].append(held)
            # A GPU-only lifetime check (e.g. VanishArea3D) can be resolved
            # by the device, but the device itself needs these tables.
            if not flat and (track.shows(LIVES) or self._device_covers(track)):
                track.tables, path = tabled(fields, self.rules["parts"], self.tables)
                if path and moving(fields, self.rules["parts"]):
                    track.limits[LIVES].append(self.lacked(path, "table", "untabled"))
            self.started(track, effect, items, None if track.shows(LIVES) else container, chain)
            if (why := track.weigh(slots(fields, self.rules), kind is None)) is not None:
                track.limits[LIVES].append(why)
                self.started(track, effect, items, container, chain)
            elif track.shows(LIVES) and any(not nested.shows(LIVES) for launch in track.launches()
                                            for _, tracks, _ in launch.plays for nested in tracked(tracks)):
                track.notes.append(("outlived", ""))
            tracks.append(track)
        self.listen(tracks)
        return tracks

    def started(self, track: Track, effect: Effect, items: dict[str, Item], unseen: Container | None,
                chain: tuple[str, ...]) -> None:
        if "PtLife" in items:
            track.launch = self.launch(effect, items["PtLife"], unseen, chain, track.group_source)
        rule = self.rules.get("branch")
        if rule is not None and rule["item"] in items and (
                per := signed(sum(items[rule["item"]].fields[name] for name in rule["count"]))) >= 1:
            track.branch = self.launch(effect, items[rule["item"]], unseen, chain, track.group_source, per)
        rule = self.rules.get("collider")
        if rule is not None and rule["item"] in items:
            track.collide = self.launch(effect, items[rule["item"]], unseen, chain, track.group_source)
        if (rule and rule.get("bolt") in items and (kind := self.rules["branch"]["type"]) in items
                and items[kind].fields["lightningType"] in (0, 2)):
            track.impact = self.launch(effect, items[rule["bolt"]], unseen, chain, track.group_source)

    def listen(self, tracks: list[Track]) -> None:
        if "listener" not in self.rules:
            return
        name, found = self.rules["listener"], {track.index: track for track in tracks}
        if "reaction" in name:
            return self.react(tracks, name, found)
        for track in tracks:
            fields = {item.type: item.fields for item in track.container.items}
            if name["item"] not in fields or not track.shows(SPAWNS) or track.group_enabled is False:
                continue
            target = found.get(fields[name["item"]][name["target"]])
            items = {item.type: item.fields for item in target.container.items} if target is not None else {}
            kind = gpu_kind(fields, self.rules)
            if self.rules.get("gpu_listener"):
                source = fields[name["item"]][name["target"]]
                reason = ""
                if kind is None or not items:
                    reason = "requires a source and a GPU listener"
                elif gpu_kind(items, self.rules) is None and (target.flat or "Spawn" not in items):
                    reason = "requires a 3D particle source"
                elif name["item"] in items or not slots(items, self.rules):
                    reason = "nested or zero-capacity target"
                elif target.group_enabled is False or any(note == "off" for note, _ in target.notes):
                    reason = "disabled source"
                elif fields[name["item"]]["reactionType"] != 1 or fields[name["item"]]["actionType"] not in (1, 2, 3):
                    reason = "unsupported action or reaction"
                elif "Spawn" not in fields:
                    reason = "no Spawn"
                if reason:
                    track.limits[SPAWNS].append(("later", name["item"]))
                    track.unbuilt.append(f"Listener: emitter {source}: {reason}")
                    continue
            if kind is not None and name["item"] in late(fields, self.rules, kind):
                if target is None:
                    track.limits[SPAWNS].append(("later", name["item"]))
            elif (kind is None or gpu_kind(items, self.rules) is None and not self.rules.get("gpu_listener")
                    or not slots(items, self.rules) or name["item"] in items):
                track.limits[SPAWNS].append(("later", name["item"]))
            elif not target.shows(LIVES) and not (self.rules.get("gpu_listener") and self._device_covers(target)):
                track.limits[SPAWNS].append(("parent", target.container.name))

    def react(self, tracks: list[Track], name: dict, found: dict[int, Track]) -> None:
        pending = True
        while pending:
            pending = False
            for track in tracks:
                fields = {item.type: item.fields for item in track.container.items}
                if not track.shows(SPAWNS) or (target := self.heard(fields, found)) is None:
                    continue
                held, collide = fields[name["item"]], ("collide", name["item"])
                if "Spawn" not in {item.type for item in target.container.items}:
                    track.limits[SPAWNS].append(("later", name["item"]))
                    pending = True
                elif not target.shows(SPAWNS):
                    track.limits[SPAWNS].append(("parent", target.container.name))
                    pending = True
                elif (member(held, name["reaction"]), member(held, name["action"])) == (
                        name["reacts"], name["collides"]) and collide not in track.limits[LIVES]:
                    track.limits[LIVES].append(collide)

    def heard(self, fields: dict, found: dict[int, Track]) -> Track | None:
        name, kind = self.rules["listener"], gpu_kind(fields, self.rules)
        if name["item"] not in fields or kind not in name["targets"] or name["item"] in late(fields, self.rules, kind):
            return None
        target = found.get(member(fields[name["item"]], name["target"]))
        items = {item.type: item.fields for item in target.container.items} if target is not None else {}
        return target if gpu_kind(items, self.rules) in name["targets"] else None

    def lacked(self, path: str, missing: str, unread: str) -> tuple[str, str]:
        return unread if self.found is not None and self.found(path) else missing, path

    def launch(self, effect: Effect, item: Item, unseen: Container | None, chain: tuple[str, ...],
               scope: str, per: int = 1) -> Launch:
        names, index = self.rules["launch"], item.fields[self.rules["launch"]["action"]]
        launch = Launch(item, effect.actions[index] if 0 <= index < len(effect.actions) else None, per=per)
        for i, held in enumerate(launch.action.items if launch.action is not None else ()):
            if (nested := held.extras.get(names["nested"])) is not None:
                children = self.describe(nested, unseen, chain, item.type, held.type, embedded(scope, index, i))
                launch.plays.append((nested, children, False))
            if path := held.extras.get(names["file"]):
                key = path.lstrip("@").replace("\\", "/").casefold()
                read = self.files(path) if self.files is not None and key not in chain else None
                if read is not None and read.version == effect.version:
                    children = self.describe(read, unseen, (*chain, key), item.type, held.type, key)
                    for child in children:
                        child.source_path = path
                    launch.plays.append((read, children, True))
                else:
                    launch.files.append(("again", path) if key in chain else self.lacked(path, "file", "unplayed"))
        return launch

    def drawn_so_far(self) -> Timeline | None:
        """A copy holding the frames drawn so far, to show while the rest are made: the same frames the whole timeline
        will hold. None while GPU particles run, whose draws read their device's later state."""
        if any(self.gpu_draws) or any(draw.run is not None for frame in self.mesh_draws for draw in frame):
            return None
        held = copy.copy(self)
        held.decal_draws = list(self.decal_draws)
        held.point_lights = list(self.point_lights)
        held.radial_draws = list(self.radial_draws)
        held.shakes = list(self.shakes)
        held.clusters = list(self.clusters)
        held.draws, held.gpu_draws, held.mesh_draws, held.loci = (
            list(self.draws), list(self.gpu_draws), list(self.mesh_draws), dict(self.loci))
        held.shots = [[(track, final, NONE if isinstance(points, tuple) else points) for track, final, points in frame]
                      for frame in self.shots]
        return held

    def play(self, tracks: list[Track], file: bool = False, launched: str | None = None) -> EffectRun:
        runs = [self.run(track, launched, not file) for track in tracks
                if track.group_enabled is not False and track.shows(SPAWNS)
                and all(why != "off" for why, _ in track.notes)]
        found = {run.track.index: at for at, run in enumerate(runs)}
        shown, name = {run.track.index: run.track for run in runs}, self.rules.get("listener")
        for at, run in enumerate(runs):
            run.emitter.deferred = run.emitter.gpu is not None
            if (listener := run.emitter.listener) is not None:
                if listener.index not in found:
                    run.emitter.reject_listener("source unavailable")
                    continue
                target = runs[found[listener.index]]
                source = target.emitter.gpu
                if source is None:
                    if not target.emitter.particles or target.emitter.motion is None or run.emitter.device is None:
                        run.emitter.reject_listener("CPU source or listener cannot be simulated")
                        continue
                    source = listener.cpu = CpuSource(target.emitter, run.emitter.device.rules, self.motion.world,
                                                      self.motion.solid, listener.action == 1)
                    run.listened = target
                listener.bind(source)
                if self.rules.get("gpu_listener") and run.emitter.device is not None:
                    run.emitter.listen_to(target.emitter)
                if found[listener.index] > at:
                    run.led = True
                    target.followers.append(run)
            if run.emitter.gated and (target := found.get(member(
                    next(item.fields for item in run.track.container.items if item.type == name["item"]),
                    name["target"]))) is not None and runs[target].emitter.gpu is not None:
                run.listened = runs[target]
            if run.emitter.reaction is not None and (target := self.heard(
                    {item.type: item.fields for item in run.track.container.items}, shown)) is not None:
                run.emitter.reaction.bind(runs[found[target.index]].emitter, target.index < run.track.index)
        for run in runs:
            motion = run.emitter.motion
            if motion is not None and isinstance(motion.fluid, ParticleGrid):
                motion.fluid.describe(run.emitter, runs, self.fluid_inputs if tracks is self.tracks else {})
        return EffectRun(runs, file)

    def _device_covers(self, track: Track) -> bool:
        return self.motion is not None and self.motion.device is not None and not track.limits[SPAWNS] and set(
            track.limits[LIVES]) <= set(track.covered)

    def run(self, track: Track, launched: str | None = None, embedded: bool = True) -> EmitterRun:
        rules, launch, branch, launcher, brancher, refused = self.rules, track.launch, track.branch, None, None, []
        items = {item.type: item.fields | item.extras for item in track.container.items}
        drawn = self._device_covers(track)
        count = slots(items, rules) if track.shows(LIVES) or drawn or rules["options"]["LegacyMode2018"] and gpu_kind(
            items, rules) is None else 0
        if launch is not None and track.shows(LIVES):
            launcher = Launcher(launch.item.fields, rules["launch"], rules["options"], 2 * count, holds(items, rules),
                                lambda: [self.play(tracks, file, REFUSED if refused else launch.item.type)
                                         for _, tracks, file in launch.plays])
        if branch is not None and track.shows(LIVES):
            every = launch is not None and bool(launch.item.fields[rules["launch"]["finish"]])
            brancher = Branch(branch.item.fields, rules["branch"], every, 2 * count * branch.per,
                              lambda: [self.play(tracks, file, REFUSED if refused else branch.item.type)
                                       for _, tracks, file in branch.plays], items.get(rules["branch"]["type"]))
        collide, collider = track.collide, None
        if collide is not None and collide.action is None:
            del items[collide.item.type]
        elif collide is not None and track.shows(LIVES):
            collider = Collider(2 * count, collide.item.type, lambda: [self.play(
                tracks, file, REFUSED if refused else collide.item.type) for _, tracks, file in collide.plays])
        strike, impact = track.impact, None
        if strike is not None and strike.action is not None and track.shows(LIVES) and count:
            impact = BoltCollider(2 * count, strike.item.type, lambda: [self.play(
                tracks, file, REFUSED if refused else strike.item.type) for _, tracks, file in strike.plays],
                strike.item.fields, items[rules["branch"]["type"]])
        unplaced = self.motion is not None and launched in (*self.motion.rules["unplaced"], REFUSED)
        params = track.parameters or self.parameters[()]
        source = self.source
        if self.streams is not None:
            path, index = self.streams[track]
            self.streams[track] = path, index + 1
            # Distinguish created pool entries. Reusing one keeps its current
            # stream, including the game's normal restart and fixed-seed rules.
            source = Stream(name_hash(f"{path}/{index}") or 1, rules["seed"]["bits"])
        made = EmitterRun(items, rules, source, count, self.player, params.externs, params.values, track,
                          launcher, brancher, collider, None if unplaced else params.motion, params.lanes,
                          launched is not None and embedded, impact)
        if self.decal_source is not None and self.motion is not None and "PtBehavior" in items:
            made.emitter.decals = tuple(d for index, item in enumerate(track.container.items)
                                        if item.type == "PtBehavior" and (d := projector(
                                            item.fields | item.extras, made.emitter, self.decal_source,
                                            self.motion.world, index)) is not None)
        if self.light_scale is not None and self.motion is not None and "PtBehavior" in items:
            made.emitter.point_sources = tuple(d for index, item in enumerate(track.container.items)
                                               if item.type == "PtBehavior" and (d := point_source(
                                                   item.fields | item.extras, made.emitter, index,
                                                   self.light_scale)) is not None)
        if self.radial_blur and self.motion is not None and "PtBehavior" in items:
            made.emitter.radial_sources = tuple(d for index, item in enumerate(track.container.items)
                                                if item.type == "PtBehavior" and (d := radial_source(
                                                    item.fields | item.extras, made.emitter, index,
                                                    self.motion.view)) is not None)
        if self.camera_shake and self.motion is not None and "PtBehavior" in items:
            made.emitter.shake_sources = tuple(d for index, item in enumerate(track.container.items)
                                               if item.type == "PtBehavior" and (d := shake_source(
                                                   item.fields | item.extras, made.emitter, index,
                                                   self.motion.view)) is not None)
        if self.cluster_resource is not None and self.motion is not None and "PtBehavior" in items:
            made.emitter.cluster_sources = tuple(
                source for index, item in enumerate(track.container.items) if item.type == "PtBehavior"
                for source in cluster_sources(item.fields | item.extras, made.emitter, index,
                                              self.cluster_resource, self.cluster_clips, self.cluster_origin))
            if made.emitter.cluster_sources and items.get("TypeMesh", {}).get("color.a") == 0:
                made.emitter.approximations.append(
                    "EffectMeshCluster: TypeMesh.color.a starts at zero. Zero-alpha particles hide script meshes.")
        if impact is not None and (motion := made.emitter.motion) is not None and motion.impact_ready:
            motion.scene = [name for name in motion.scene if name != impact.item]
            made.emitter.approximations.append("PtLightningColliderAction: endpoint alpha and rotation estimated")
        if unplaced:
            made.emitter.unbuilt = [launched]
        refused += made.emitter.unbuilt
        return made
