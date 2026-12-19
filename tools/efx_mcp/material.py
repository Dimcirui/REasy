"""Inspect and edit material overrides, their expression companions and unnamed clip tracks."""
from __future__ import annotations

from file_handlers.efx import curves, materials as m
from file_handlers.efx.expression import formula
from file_handlers.efx.items import CLIP, EXPRESSION
from file_handlers.efx.schema import grammar
from file_handlers.efx.structure import Structure

from .clip import change_keys, number
from .session import AgentError, plain


class Material:
    def __init__(self, session, name, kind, which, item, scope="$root"):
        held = session._doc(name)
        self.doc = held.document
        self.rules = self.doc.rules
        self.effect = session.scoped(self.doc, scope)
        self.container = session._container(self.effect, kind, which)
        self.base = session.item(self.container, item)
        self.key = m.rows_name(self.rules, self.base)
        if not self.key:
            raise AgentError(f"{self.base.type} has no material override table")
        self.path = m.material_path(self.base)
        data = session._host(held).resolve_resource(self.path) if self.path else None
        self.entries = m.read_material(data[1], data[0]) if data else []
        self.names = {entry.hashed: entry for entry in self.entries}
        self.operators = {k: v for k, v in m._values(self.rules, m.FORMULA, "operator").items() if k != "ForceWord"}

    @property
    def rows(self):
        return self.base.extras[self.key]

    def find(self, parameter):
        if type(parameter) is int and 0 <= parameter < len(self.rows):
            return parameter
        found = [i for i, row in enumerate(self.rows) if m.name_of(self.names, row["hash"]) == parameter]
        if len(found) != 1:
            raise AgentError(f"expected a unique overridden parameter name or row, got {parameter!r}")
        return found[0]

    def drivers(self, curve):
        suffix, struct = (CLIP, m.CURVE) if curve else (EXPRESSION, m.FORMULA)
        holder = m.companion_of(self.container, self.base, suffix)
        extra = m.extra_of(self.rules, self.base.type + suffix, struct)
        key = extra["name"] if extra else None
        rows = holder.extras.get(key, ()) if holder and key else ()
        return holder, key, rows

    def describe(self, parameter=None):
        rules = self.rules
        known = Structure(self.doc.effect, rules, {}).names
        selected = self.find(parameter) if parameter is not None else None
        overrides = [dict(row=i, name=m.name_of(self.names, row["hash"]), kind=m.kind_name(rules, row),
                          formula_parts=[p.label for p in m.formula_parts(rules, row)],
                          curve_parts=[p.label for p in m.curve_parts(rules, row)], **row)
                     for i, row in enumerate(self.rows) if selected is None or i == selected]
        hashes = {row["hash"] for row in self.rows}
        available = [dict(name=e.name, hash=e.hashed, index=e.position, elements=e.elements,
                          values=e.values[:e.elements], path=e.path)
                     for e in self.entries if e.hashed not in hashes] if selected is None else []
        drivers = []
        for curve in (False, True):
            holder, key, rows = self.drivers(curve)
            indices = [i for i, p in enumerate(holder.extras.get("clip", ())) if "name" not in p] if holder else []
            for i, row in enumerate(rows):
                hashed = row["hashID"]
                if selected is not None and self.rows[selected]["hash"] != hashed:
                    continue
                part = m.part_label(rules, m.overridden(rules, self.base, hashed), row)
                driver = dict(name=m.name_of(self.names, hashed), part=part, hash=hashed, driver=i, holder=holder.type)
                if curve:
                    driver.update(track=indices[i] if i < len(indices) else None)
                else:
                    driver.update(text=formula(row["solver"]["tokens"], grammar(rules.version), known),
                                  operator=next((k for k, v in self.operators.items() if v == row["operator"]),
                                                row["operator"]))
                drivers.append(driver)
        return plain(dict(path=self.path, resolved=bool(self.entries), overrides=overrides, drivers=drivers,
                          available=available), None)

    def add(self, parameter, storage):
        found = [e for e in self.entries if e.name == parameter]
        if len(found) != 1:
            raise AgentError("add requires an unambiguous name from the material's available parameters")
        entry = found[0]
        allowed = ("Texture",) if entry.path is not None else ("Float", "Range") if entry.elements == 1 else ("Float",)
        storage = storage or allowed[0]
        if storage not in allowed:
            raise AgentError(f"choose {allowed} for {parameter}")
        m.add_override(self.doc, self.base, m.blank_override(self.rules, self.base, entry, storage), parameter)
        return len(self.rows) - 1

    def set(self, at, value, saturate):
        row = self.rows[at].copy()
        if value is not None:
            if "path" in row:
                if not isinstance(value, str):
                    raise AgentError("texture overrides require a path")
                row["path"] = value or None
            else:
                values = value if isinstance(value, (list, tuple)) else [value]
                if "value" not in row or len(values) != len(row["value"]):
                    raise AgentError(f"expected {len(row.get('value', ()))} values")
                for i, v in enumerate(values):
                    row = m.with_value(row, i, number(v))
        if saturate is not None:
            if "saturate" not in row or type(saturate) is not bool:
                raise AgentError("saturate requires a numeric override and true/false")
            row["saturate"] = int(saturate)
        m.set_row(self.doc, self.base, self.key, at, row, "agent: material value")

    def drive(self, at, action, part, text, operator, keys):
        curve = action.endswith("curve")
        doc, rules, row = self.doc, self.rules, self.rows[at]
        parts = {p.label: p for p in (m.curve_parts if curve else m.formula_parts)(rules, row)}
        if part not in parts:
            raise AgentError(f"part must be one of {list(parts)}")
        holder, key, drivers = self.drivers(curve)
        matches = [i for i, d in enumerate(drivers) if d["hashID"] == row["hash"] and
                   m.part_label(rules, row, d) == part]
        if len(matches) > 1:
            raise AgentError(f"ambiguous driver for {part}")
        if action.startswith("remove"):
            if not matches:
                raise AgentError(f"no such driver for {part}")
            (m.remove_curve if curve else m.remove_formula)(doc, self.container, holder, matches[0])
            return
        title = m.name_of(self.names, row["hash"]) + " " + part
        if matches:
            index = matches[0]
        elif curve:
            paired = sum("name" not in p for p in holder.extras.get("clip", ())) if holder else 0
            index = min(paired, len(drivers))
            m.add_curve(doc, self.effect, self.container, self.base, row, parts[part], title)
            holder, key, drivers = self.drivers(True)
        else:
            index = len(drivers)
            m.add_formula(doc, self.effect, self.container, self.base, row["hash"], parts[part], title)
            holder, key, drivers = self.drivers(False)
        if curve:
            tracks = [i for i, p in enumerate(holder.extras.get("clip", ())) if "name" not in p]
            if index >= len(tracks):
                if index != len(tracks) or not keys:
                    raise AgentError(f"{title} has no paired track, fill missing curves in driver order with keys")
                # Repair only the explicitly addressed missing pair. Adding a
                # second driver here would leave the reported mismatch in place.
                clip = holder.extras.get("clip", ())
                tracks.append(len(clip))
                curves.store(doc, holder, [*clip, dict(type=drivers[index]["type"], keys=[])],
                             "agent: pair material curve", structural=True, rows={key: drivers})
            if keys is not None:
                change_keys(doc, holder, tracks[index], "replace", keys)
            elif matches:
                raise AgentError("provide keys to replace this curve")
        else:
            if not isinstance(text, str) or not text.strip():
                raise AgentError("provide a nonempty formula")
            if operator is not None:
                if operator not in self.operators:
                    raise AgentError(f"operator must be one of {list(self.operators)}")
                m.set_row(doc, holder, key, index, drivers[index] | {"operator": self.operators[operator]},
                          "agent: material operator")
            m.set_formula(doc, holder, index, text)


def edit(session, name, kind, which, item, parameter, action="set", storage=None, value=None, saturate=None,
         part=None, text=None, operator=None, keys=None, scope="$root"):
    target = Material(session, name, kind, which, item, scope)
    at = target.add(parameter, storage) if action == "add" else target.find(parameter)
    if action in ("set", "add"):
        if value is not None or saturate is not None:
            target.set(at, value, saturate)
        elif action == "set":
            raise AgentError("provide value or saturate")
    elif action == "remove":
        m.remove_override(target.doc, target.container, target.base, at, str(parameter))
    elif action in ("formula", "curve", "remove_formula", "remove_curve"):
        target.drive(at, action, part, text, operator, keys)
    else:
        raise AgentError(f"unknown material action {action}")
