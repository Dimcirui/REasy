"""Typed access to PtBehavior's serialized properties. No script execution."""
from __future__ import annotations

from copy import deepcopy
import math

from file_handlers.efx.playback.selection import ROOT, payloads
from .session import AgentError, plain

_DECAL = "via.effect.script.EffectDecal2.EffectDecal_V2"
_ENUMS = {"DecalDirection": "DecalDirectionEnum", "DecalUpDirection": "DecalUpEnum",
          "AlphaMaskRangeAnimType": "AnimationType", "FollowEffect": "DecalFollowEnum",
          "MultiplyParticleColor": "MultiplyParticleColorTarget", "ValueType": "MaterialParam.Type"}


def _leaves(properties, prefix=""):
    for prop in properties:
        key = prefix + prop["name"]
        if "members" in prop:
            yield from _leaves(prop["members"], key + ".")
        else:
            yield key, prop


def properties_by_name(properties):
    result = {}
    for path, prop in _leaves(properties):
        fields = [key for key in prop if key not in ("name", "type", "typeName")]
        for key in fields:
            full = path if len(fields) == 1 else path + "." + key
            if full in result:
                raise AgentError(f"ambiguous PtBehavior property {full!r}")
            result[full] = prop, key
    return result


def _target(session, document, kind, which, item, scope):
    effect = next((effect for path, effect in payloads(document.effect, ROOT) if path == scope), None)
    if effect is None:
        raise AgentError(f"no embedded effect {scope!r}. List scopes with efx_behavior.")
    found = session.item(session._container(effect, kind, which), item)
    if found.type != "PtBehavior":
        raise AgentError(f"expected PtBehavior, got {found.type}")
    return found


def inspect(session, name, kind, which, item, scope):
    doc = session._doc(name).document
    if which is None:
        return {"scripts": [dict(scope=path, container=i, title=row.name, item=j,
                                 class_name=it.extras["className"], properties=len(it.extras["properties"]))
                            for path, effect in payloads(doc.effect, ROOT)
                            for i, row in enumerate(effect.emitters) for j, it in enumerate(row.items)
                            if it.type == "PtBehavior"]}
    target = _target(session, doc, kind, which, item, scope)
    class_name = target.extras["className"]
    columns = properties_by_name(target.extras["properties"])
    header = doc.rules.structs["PtBehaviorValue"]
    key = next(member["enum"] for member in header.fields if member.get("name") == "type")
    types = {row["value"]: row["name"] for row in doc.rules.enums[key]}
    enums = {}
    if class_name == _DECAL:
        for path, (prop, _) in columns.items():
            if suffix := _ENUMS.get(prop["name"]):
                if choices := doc.rules.enums.get(f"{class_name}.{suffix}"):
                    enums[path] = {e["name"]: e["value"] for e in choices}
    from file_handlers.efx.motion.point_lights import SCRIPTS, SPOTS
    if class_name in (*SCRIPTS, *SPOTS) and "Unit" in columns:
        if choices := doc.rules.enums.get("via.render.LightPowerUnitType"):
            enums["Unit"] = {e["name"]: e["value"] for e in choices}
    return dict(scope=scope, class_name=class_name, fields=plain(target.fields),
                property_names=[prop["name"] for prop in target.extras["properties"]],
                values={path: plain(prop[k], None) for path, (prop, k) in columns.items()},
                types={path: types[prop["type"]] for path, (prop, _) in columns.items()}, enums=enums)


def _value(session, prop, key, value, path):
    old = prop[key]
    if isinstance(old, str):
        if not isinstance(value, str) or "\0" in value:
            raise AgentError(f"{path} requires text without embedded nulls")
        return value
    if prop["type"] == 14:
        if value not in (0, 1):
            raise AgentError(f"{path} is a Bool")
        return int(value)
    if key == "rgba" and isinstance(value, list):
        if len(value) != 4 or any(type(n) is not int or not 0 <= n <= 255 for n in value):
            raise AgentError(f"{path} needs a packed color or four integer RGBA bytes")
        return sum(n << (8 * i) for i, n in enumerate(value))
    if prop["type"] == 13:
        if not math.isfinite(number := float(value)):
            raise AgentError(f"{path} is not finite")
        return number
    return session._coerced(old, value, path)


def edit(session, name, kind, which, values, item="PtBehavior", scope=ROOT):
    from file_handlers.efx import edits

    if not isinstance(values, dict) or not values:
        raise AgentError("values needs one or more property names from efx_behavior")
    doc = session._doc(name).document
    target = _target(session, doc, kind, which, item, scope)
    rows = deepcopy(target.extras["properties"])
    columns = properties_by_name(rows)
    for path, value in values.items():
        if path not in columns:
            raise AgentError(f"no PtBehavior property {path!r} in {target.extras['className']}")
        prop, part = columns[path]
        prop[part] = _value(session, prop, part, value, path)
        if (target.extras["className"] == _DECAL and prop["name"] == "VariableName"
                and (other := path + "Hash") in columns and other not in values):
            # All 8197 such pairs in the Wilds list use the wide name.
            from utils.hash_util import murmur3_hash_utf16le
            entry, field = columns[other]
            entry[field] = murmur3_hash_utf16le(prop[part]) & 0xffffffff
    edits.set_extra(doc, target, "properties", rows, "Edit PtBehavior properties")


def copy_properties(session, name, kind, which, source, source_container, properties, item="PtBehavior", scope=ROOT,
                    source_item="PtBehavior", source_scope=ROOT, source_kind="emitters"):
    """Insert missing or replace existing whole typed properties, leaving the other target rows intact."""
    from file_handlers.efx import edits

    if (not isinstance(properties, list) or not properties or not all(isinstance(p, str) and p for p in properties)
            or len(set(properties)) != len(properties)):
        raise AgentError("properties needs distinct top-level names from efx_behavior.property_names")
    session._same_version(source, name)
    other = session._doc(source).document
    doc = session._doc(name).document
    donor = _target(session, other, source_kind, source_container, source_item, source_scope)
    target = _target(session, doc, kind, which, item, scope)
    if donor.extras["className"] != target.extras["className"]:
        raise AgentError("PtBehavior properties require matching script classes")
    provided = donor.extras["properties"]
    rows = deepcopy(target.extras["properties"])
    for group in (provided, rows):
        if len({p["name"] for p in group}) != len(group):
            raise AgentError("ambiguous top-level PtBehavior property")
    missing = set(properties) - {p["name"] for p in provided}
    if missing:
        raise AgentError(f"unknown source PtBehavior properties {sorted(missing)}")

    # Insert before the nearest following shared property. This preserves the
    # target's unrelated rows even when its serialized subset differs.
    positions = {p["name"]: i for i, p in enumerate(rows)}
    before = len(rows)
    for prop in reversed(provided):
        key = prop["name"]
        if key in positions:
            before = positions[key]
            if key in properties:
                if any(prop.get(k) != rows[before].get(k) for k in ("type", "typeName")):
                    raise AgentError(f"incompatible PtBehavior property type for {key!r}")
                rows[before] = deepcopy(prop)
        elif key in properties:
            rows.insert(before, deepcopy(prop))
            positions = {p["name"]: i for i, p in enumerate(rows)}
    properties_by_name(rows)
    edits.set_extra(doc, target, "properties", rows, "Copy PtBehavior properties")
