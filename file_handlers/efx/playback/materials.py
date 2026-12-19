"""See docs/internals/efx-motion.md, Mesh materials."""

from __future__ import annotations

import struct

lazy import fastparticles
lazy import numpy as np

from utils.hash_util import murmur3_hash_ascii

from ..items import row_words, updated_rows
from ..rules import effect_rules
from ..schema import name_hash
from .formula import Solver, lane_byte


def material_values(material) -> tuple[bytes, list[tuple[int, int, int]]]:
    data = bytearray(material.header.params_size + 15 & ~15)
    rows = []
    for param in material.parameters:
        count = param.component_count if 1 <= param.component_count <= 4 else 1
        struct.pack_into(f"<{count}f", data, param.param_rel_offset, *param.parameter[:count])
        rows.append((param.ascii_hash, param.param_rel_offset, param.component_count))
    return bytes(data), rows


def resolved(rows: list[tuple[int, int, int]], row: dict) -> int:
    hint, want = row["index"], row["hash"] & 0xFFFFFFFF
    if hint < 0:
        return -1
    if (rows[hint][0] if hint < len(rows) else 0) == want:
        return hint
    return next((at for at, held in enumerate(rows) if held[0] == want), -1)


def held_row(version: int, rule: dict, row: dict) -> dict:
    extra = next(extra for extra in effect_rules(version).items[rule["item"]].extras
                 if extra.get("name") == rule["rows"])
    shapes = extra["shapes"]
    shape = shapes["kinds"][str(row["type"])]
    elements, words = row_words(shape, row.get(shapes["value"]), 4)
    return row | shape.get("fixed", {}) | {"elements": elements, "words": words or (0.0,) * 4}


def first_row(rows: list[dict], hashed: int) -> int:
    return next((at for at, row in enumerate(rows) if row["hash"] == hashed), -1)


def mesh_flags(fields: dict, rule: dict, words: dict[str, int], options: dict) -> tuple[bool, ...]:
    item = fields[rule["item"]]
    return (bool(item[rule["per_slot"]]), bool(item[rule["random"]]),
            *(bool(words[word] >> bit & 1) for word, bit in (rule["clipped"], rule["expressed"])),
            bool(options[rule["legacy"]["mode"]]))


def primitive_rule(rule: dict, items: dict) -> dict | None:
    name = next((name for name in rule["types"] if name in items), None)
    express, clip = rule["expression"], rule["clip"]
    return None if name is None else rule | {"types": [name], "item": name, "salt": rule["types"][name],
                                             "expression": express | {"item": name + express["item"]},
                                             "clip": clip | {"item": name + clip["item"]}}


def gpu_flags(fields: dict, rule: dict) -> tuple[bool, ...]:
    return False, False, *(name in fields and bool(fields[name][rows]) for name, rows in (rule["clipped"],
                                                                                          rule["expressed"])), False


class Materials:
    def __init__(self, fields: dict, rule: dict, slots: int, version: int, material, flags: tuple[bool, ...],
                 options: dict, formula: dict):
        item = fields[rule["item"]]
        base, rows = material_values(material)
        self.rule, self.item = rule, item
        self.per_slot, particle_random, self.clipped, self.expressed, resets = flags
        # In Wilds, TypeMeshExpression reads the emitter's TIMER even when
        # enableParticleMaterialClip gives every particle its own material.
        # Retain the earlier per-birth interpretation for controlled comparisons.
        self.age_entries = {}
        express = rule["expression"]
        self.age_origin = {}
        if (formula.get("effect_version", version) == 5571972 and formula.get("mesh_timer") == "particle"
                and rule["item"] == "TypeMesh" and self.expressed
                and (self.per_slot or rule["clip"]["item"] not in fields)):
            timers = {name_hash(name) for name, kind in formula["variables"].items() if kind == "timer"}
            for at, entry in enumerate(fields.get(express["item"], {}).get(express["rows"], ())):
                variables = entry["solver"]["variables"]
                indices = [i for i, v in enumerate(variables) if v["identifier"] == formula["identifiers"]["override"]
                           and v["hashID"] in timers]
                if indices:
                    self.age_entries[at] = indices
        self.per_slot = self.per_slot or bool(self.age_entries)
        self.slotted = bool(self.age_entries) or self.per_slot and rule["solve"] == "particle"
        self.readings, self.first = None, False
        found = [next((at for at, row in enumerate(rows) if row[0] == murmur3_hash_ascii(name)), -1)
                 for name in rule["found"]]
        params, listed = [], item[rule["rows"]]
        for row in (held_row(version, rule, row) for row in listed):
            params += [resolved(rows, row), row["type"], row["elements"], row["saturate"], *map(float, row["words"])]
        self.state = fastparticles.Materials(base, tuple(value for row in rows for value in row[1:]),
                                             (*found, *[-1] * (4 - len(found))), tuple(params), slots, rule["salt"],
                                             self.per_slot, particle_random)
        self.legacy = legacy = {name: bool(options[option]) for name, option in rule["legacy"].items()}
        express, clip = rule["expression"], rule["clip"]
        expression = fields.get(express["item"])
        self.expression = expression is not None
        held = expression[express["rows"]] if self.expression else []
        self.solvers = [Solver(entry["solver"], formula) for entry in held]
        self.entries, self.results = held, np.zeros((len(held), 4), np.float32)
        if self.expression:
            self.state.express_setup(tuple(value for entry in held for value in (
                first_row(listed, entry["hashID"]), entry["operator"], entry["type"], entry["index"],
                entry["isRangeResult"])), tuple(updated_rows(listed, held)), legacy["clip"], legacy["range"])
        self.timing = timing = fields.get(clip["item"])
        self.timed = timing is not None
        self.approximations = []
        if self.age_entries:
            self.approximations.append("TypeMeshExpression: experimental per-particle TIMER")
        if self.timed:
            tracks = {str(at): tuple(value for key in track["keys"] for value in (
                key["frame"], key["interpolatorType"], key["value"],
                *(key.get(handle, 0.0) for handle in ("startX", "startY", "endX", "endY"))))
                for at, track in enumerate(timing["clip"])}
            # A few stock 11_em0157 meshes declare a third parameter without a third curve.
            # Keep the original rows in the document and apply only the matched prefix.
            entries = timing[clip["rows"]]
            if len(tracks) != len(entries):
                self.approximations.append(f"{clip['item']}: {len(tracks)} curves, {len(entries)} parameters, "
                                           f"using first {min(len(tracks), len(entries))} pairs")
                entries = entries[:len(tracks)]
            self.state.clip_setup(tracks, tuple(value for row in entries for value in (
                first_row(listed, row["hashID"]), row["index"])), tuple(updated_rows(listed, entries)),
                {"loop": (timing[clip["loop"]],), "last": (timing[clip["last"]],)}, rule["rate"],
                self.per_slot and clip["bound"] is not None and bool(timing[clip["bound"]]), resets)

    def unbuilt(self) -> list[str]:
        clip = self.rule["clip"]
        return [f"{clip['item']}: a material track of key type {track['type']}"
                for track in (self.timing or {}).get("clip", []) if track["type"] != clip["float"]]

    def solve(self, readings, first: bool) -> None:
        if self.slotted:
            self.readings, self.first = readings, first
            if not self.age_entries:
                return
            # Evaluate once to preserve RNG order and non-time variables.
        self.solved(readings, first)

    def solved(self, readings, first: bool) -> None:
        for at, (entry, solver) in enumerate(zip(self.entries, self.solvers)):
            if entry["isRangeResult"] and self.legacy["range"]:
                continue
            if entry["type"] == 0:
                value = solver.result(first, readings)
                self.results[at, entry["index"]] = np.float32(0) if value is None else value
            elif entry["type"] == 1:
                lanes = solver.lanes(first, readings)
                self.results[at] = np.array([lane_byte(lane) for lane in lanes], np.float32) / np.float32(255)
            else:
                self.results[at] = 0

    def start(self, first: bool, delta, seeds) -> None:
        if first and not self.per_slot and not self.clipped and not self.expressed:
            self.state.update(0, True, seeds.seed, seeds.state)
        if self.timed and not self.per_slot:
            self.state.clip(-1, first, 0.0, float(delta), self.expressed, seeds.seed, seeds.state)
        if self.expression and not self.slotted:
            self.state.express(tuple(map(float, self.results.ravel())), -1, first, self.clipped, seeds.seed,
                               seeds.state)

    def update(self, slot: int, spawning: bool, ratio, delta, seeds, serial: int, motion) -> None:
        if not self.per_slot:
            return
        if self.slotted or not self.clipped and not self.expressed:
            self.state.update(slot, spawning, seeds.seed, seeds.state, self.slotted)
        if self.timed:
            self.state.clip(slot, spawning, float(ratio), float(delta), self.expressed, seeds.seed, seeds.state)
        if self.expression and self.slotted:
            if self.age_entries and spawning and motion is not None:
                # The first motion step can be 0 at frame zero and 1 on subsequent births.
                self.age_origin[slot] = motion.engine.record(slot)["frame"] - self.readings.step
            self.state.express(self.particle(slot, serial, motion), slot, spawning, self.clipped, seeds.seed,
                               seeds.state, spawning if self.age_entries else self.first)
        elif self.expression:
            self.state.express(None, slot, spawning, self.clipped, seeds.seed, seeds.state)

    def particle(self, slot: int, serial: int, motion) -> tuple:
        if self.age_entries:
            if motion is None:
                return tuple(map(float, self.results.ravel()))
            age = np.float32(motion.engine.record(slot)["frame"] - self.age_origin.get(slot, 0))
            results = self.results.copy()
            for at, indices in self.age_entries.items():
                entry, solver = self.entries[at], self.solvers[at]
                if entry["isRangeResult"] and self.legacy["range"]:
                    continue
                variables = [solver.variables[i] for i in indices]
                saved = [(v.value, v.lanes) for v in variables]
                try:
                    for variable in variables:
                        variable.value, variable.lanes = age, (age,) * 4
                    if entry["type"] == 0:
                        value = solver.solved(solver.steps, np.float32(0))
                        results[at, entry["index"]] = np.float32(0) if value is None else value
                    elif entry["type"] == 1:
                        lanes = solver.solved(solver.shaded, (np.float32(0),) * 4)
                        results[at] = np.array([lane_byte(lane) for lane in lanes], np.float32) / np.float32(255)
                finally:
                    for variable, (value, lanes) in zip(variables, saved):
                        variable.value, variable.lanes = value, lanes
            return tuple(map(float, results.ravel()))
        self.readings.particle = [slot, serial, 0, motion]
        try:
            self.solved(self.readings, self.first)
        finally:
            self.readings.particle = None
        return tuple(map(float, self.results.ravel()))

    def emissive(self) -> tuple[int, float] | None:
        colour, rate = self.rule["emissive"]
        if not self.item[self.rule["glows"]]:
            return None
        return sum(self.item[f"{colour}.{part}"] << 8 * at for at, part in enumerate("rgba")), self.item[rate]


class GpuMaterials(Materials):

    def start(self, first: bool, delta, seeds) -> None:
        if first:
            self.state.update(0, True, seeds.seed, seeds.state)
        if self.timed:
            self.state.clip(-1, first, 0.0, float(delta), True, seeds.seed, seeds.state)
        if self.expression:
            self.state.express(tuple(map(float, self.results.ravel())), -1, first, self.clipped, seeds.seed,
                               seeds.state)

    def block(self) -> bytes:
        return self.state.compose([0], [0], 0.0, None)
