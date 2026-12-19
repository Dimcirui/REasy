"""Wilds external parameter input. Curves are scoped to one preview, in absolute Stage frames."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import math

from ..errors import EfxFormatError
from ..schema import name_hash
from .selection import ROOT, payloads

KINDS = {0: "float", 1: "rgba", 2: "range", 3: "bool", 4: "joint"}
# Other stock files declare the names corresponding to the four unresolved
# variable IDs. Keep those guesses separate from the actual parameter list.
HINTS = {name_hash(n): (n, t) for n, t in (("Route_posX", 0), ("Route_posY", 0), ("Route_posZ", 0), ("SColor_A", 1))}


def value(row):
    if row["type"] == 4:
        return row.get("joint")
    if row["type"] == 1:
        return [row[f"color.{c}"] for c in "rgba"]
    if row["type"] == 3:
        return bool(row["boolValue"])
    return row.get("value")


def describe(effect):
    """Locate readers in the current file, including embedded PlayEmitter actions."""
    if effect.version != 5571972:
        raise EfxFormatError("scene.parameters requires a Wilds effect")
    found, missing = {}, {}
    for p in effect.extern_parameters:
        row = p.values
        key = name_hash(p.name)
        kind = KINDS.get(row["type"])
        found[key] = dict(name=p.name, hash=key, type=row["type"], kind=kind, default=value(row),
                          **(dict(range=[row["minValue"], row["maxValue"]]) if kind == "range" else {}),
                          readers=[])
    for scope, current in payloads(effect, ROOT):
        for index, container in enumerate(current.emitters):
            for at, item in enumerate(container.items):
                for slot, solver in item.extras.get("solvers", {}).items():
                    keys = ((t["value"] for t in solver["tokens"] if t["type"] == 1) if solver.get("solverType")
                            else (v["hashID"] for v in solver["variables"] if v["identifier"] == 0))
                    for key in dict.fromkeys(keys):
                        readers = found[key]["readers"] if key in found else missing.setdefault(key, [])
                        readers.append(dict(scope=scope, container=index, item=at, type=item.type, slot=slot))
    unresolved = []
    for key, readers in missing.items():
        name, kind = HINTS.get(key, (None, None))
        unresolved.append(dict(hash=key, readers=readers, inferred_name=name, inferred_kind=KINDS.get(kind)))
    return dict(parameters=list(found.values()), undeclared=unresolved)


def _checked(raw, kind, name):
    if kind == "joint":
        if not isinstance(raw, str) or not raw.strip():
            raise EfxFormatError(f"{name} needs a joint name")
        return raw
    if kind == "bool":
        if type(raw) is not bool:
            raise EfxFormatError(f"{name} needs true or false")
        return raw
    if kind == "rgba":
        if not (isinstance(raw, list) and len(raw) == 4 and all(type(n) is int and 0 <= n <= 255 for n in raw)):
            raise EfxFormatError(f"{name} needs [r, g, b, a] with integers in 0..255")
        return list(raw)
    if type(raw) not in (int, float) or abs(raw) > 3.4028234663852886e38 or not math.isfinite(raw):
        raise EfxFormatError(f"{name} needs a finite float32 value")
    return float(raw)


@dataclass(frozen=True)
class Curve:
    name: str
    code: int
    default: object
    kind: str
    frames: tuple
    values: tuple

    def sample(self, now):
        pos = bisect_right(self.frames, now)
        if not pos:
            return self.default
        left = self.values[pos - 1]
        frame = self.frames[pos - 1]
        if frame == now or pos == len(self.values) or self.kind in ("bool", "joint"):
            return left
        t = (now - frame) / (self.frames[pos] - frame)
        right = self.values[pos]
        if self.kind == "rgba":
            return [int(a + (b - a) * t + .5) for a, b in zip(left, right)]
        return left + (right - left) * t

    def write(self, row, now):
        current = self.sample(now)
        if self.kind == "rgba":
            row.update((f"color.{c}", v) for c, v in zip("rgba", current))
        elif self.kind == "joint":
            row["joint"] = current
        elif self.kind == "bool":
            row["boolValue"] = float(current)
        else:
            row["value"] = current


def curves(effect, selected):
    if effect.version != 5571972 or not isinstance(selected, dict):
        raise EfxFormatError("parameters requires a Wilds effect and a mapping from name to value or frame keys")
    declared = {p.name: p.values for p in effect.extern_parameters}
    if selected.keys() - declared.keys():
        for missing in describe(effect)["undeclared"]:
            if missing["hash"] in HINTS:
                name, code = HINTS[missing["hash"]]
                # Before the first key preserve the formula solver's null fallback.
                declared[name] = dict(type=code, value=0.) if code == 0 else {
                    "type": code, **{f"color.{c}": 0 for c in "rgba"}}
    made = {}
    for name, raw in selected.items():
        if name not in declared:
            raise EfxFormatError(f"No extern parameter {name!r}. Check efx_parameters.")
        row = declared[name]
        kind = KINDS.get(row["type"])
        if kind is None:
            raise EfxFormatError(f"{name} has no preview value (type {row['type']})")
        points = raw if isinstance(raw, dict) else {0: raw}
        if not points:
            raise EfxFormatError(f"{name} needs at least one frame key")
        keys = {}
        for frame, given in points.items():
            if not str(frame).isdecimal() or len(str(frame)) > 10 or str(int(frame)) != str(frame) or int(frame) in keys:
                raise EfxFormatError(f"{name} has an invalid or duplicate frame {frame!r}")
            keys[int(frame)] = _checked(given, kind, name)
        frames = tuple(sorted(keys))
        made[name_hash(name)] = Curve(name, row["type"], value(row), kind, frames, tuple(keys[t] for t in frames))
    return made
