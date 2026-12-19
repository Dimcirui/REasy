"""Expose REasy curve operations. Track indices include both named and material curves."""
from __future__ import annotations

import math

from file_handlers.efx import curves, materials
from file_handlers.efx.items import CLIP
from file_handlers.efx.structure import extras_of
from file_handlers.native_math import f32

from .session import AgentError, plain

HANDLES = ("startX", "startY", "endX", "endY")


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value := f32(value)):
        raise AgentError("expected a finite float32 key or value")
    return value


def _clip(session, name, kind, which, item, scope):
    doc = session._doc(name).document
    container = session.container(name, kind, which, scope)
    base = session.item(container, item)
    rules = doc.rules
    own = any(e["kind"] == "clip" for e in extras_of(rules.items[base.type]))
    holder = base if own else materials.companion_of(container, base, CLIP)
    key = base.type if own else base.type + CLIP
    if key not in rules.items or not any(e["kind"] == "clip" for e in extras_of(rules.items[key])):
        raise AgentError(f"{base.type} has no clip in this version")
    return doc, container, base, holder, key


def _at(props, track):
    if type(track) is int and 0 <= track < len(props):
        return track
    found = [i for i, p in enumerate(props) if isinstance(track, str) and p.get("name") == track]
    if len(found) != 1:
        raise AgentError(f"no unique curve {track!r} among {len(props)} tracks")
    return found[0]


def describe(session, name, kind, which, item, track=None, frames=None, scope="$root"):
    doc, container, base, holder, key = _clip(session, name, kind, which, item, scope)
    rules = doc.rules
    props = holder.extras.get("clip", []) if holder else []
    selected = _at(props, track) if track is not None else None
    names = [p.get("name") for p in props]
    keys = curves.key_types(rules)
    modes = {v: k for k, v in curves.interpolations(rules).items()}
    tracks = []
    for i, prop in enumerate(props):
        if selected is not None and i != selected:
            continue
        row = dict(index=i, **prop)
        row["keys"] = [dict(**k, mode=modes.get(k["interpolatorType"])) for k in prop["keys"]]
        if frames and row["keys"]:
            row["samples"] = [dict(frame=at, value=curves.sample(rules, prop, number(at))) for at in frames]
        tracks.append(row)
    return plain(dict(holder=key, fields=holder.fields if holder else None, tracks=tracks,
                      available=[k for k in rules.items[key].clip_names if k in keys and k not in names]), None)


def _value(rules, prop, value):
    if curves.is_integer(rules, prop):
        if type(value) not in (float, int) or not math.isfinite(value) or value != int(value):
            raise AgentError("this track needs integer keys")
        return int(value)
    return number(value)


def change_keys(doc, holder, index, action, keys, frames=None):
    rules = doc.rules
    prop = holder.extras["clip"][index]
    mode = curves.interpolations(rules)
    result = list(prop["keys"]) if action != "replace" else []
    if action == "delete":
        remove = {number(at) for at in frames or ()}
        if not remove or remove - {k["frame"] for k in result}:
            raise AgentError("delete needs the frame numbers of existing keys")
        result = [k for k in result if k["frame"] not in remove]
    else:
        if not keys or action not in ("put", "replace"):
            raise AgentError("use put or replace with a nonempty list of keys")
        seen = set()
        for given in keys:
            if not isinstance(given, dict) or "frame" not in given or given.keys() - {
                    "frame", "value", "mode", "interpolatorType", *HANDLES}:
                raise AgentError("each key takes frame, value, optional mode and Hermite handles")
            frame = number(given["frame"])
            if frame in seen:
                raise AgentError(f"duplicate key at {frame}")
            seen.add(frame)
            at = next((i for i, k in enumerate(result) if k["frame"] == frame), None)
            if at is None:
                if "value" not in given:
                    raise AgentError("a new key needs a value")
                value = _value(rules, prop, given["value"])
                if action == "replace":
                    at = len(result)
                    result.append(dict(frame=frame, value=value, interpolatorType=mode["Linear"]))
                else:
                    result = curves.with_key(rules, prop | {"keys": result}, frame, value)
                    at = next(i for i, k in enumerate(result) if k["frame"] == frame)
            key = dict(result[at])
            if "value" in given:
                key["value"] = _value(rules, prop, given["value"])
            method = mode.get(given["mode"]) if "mode" in given else given.get("interpolatorType", key["interpolatorType"])
            if method not in mode.values():
                raise AgentError(f"unknown interpolation, choose from {list(mode)}")
            if method != key["interpolatorType"] and method not in (mode["Linear"], mode["Hermite"], mode["Discrete"]):
                raise AgentError("new interpolation must be Linear, Hermite or Discrete")
            key = curves.with_mode(rules, key, method)
            for handle in HANDLES:
                if handle in given:
                    if method != mode["Hermite"]:
                        raise AgentError("only Hermite keys have handles")
                    key[handle] = number(given[handle])
            result[at] = key
    if not result:
        raise AgentError("use remove to remove a track, or leave at least one key")
    curves.set_keys(doc, holder, index, result, "agent: edit keys")


def edit(session, name, kind, which, item, track, action="put", keys=None, frames=None, scope="$root"):
    doc, container, base, holder, key = _clip(session, name, kind, which, item, scope)
    if action == "add":
        if track not in describe(session, name, kind, which, item, scope=scope)["available"]:
            raise AgentError(f"{track!r} is not available on {key}")
        curves.add_property(doc, session.scoped(doc, scope), container, base, track)
        if keys is None:
            return
        holder, action = session.item(container, key), "replace"
    if holder is None:
        raise AgentError(f"add a named property before editing {key}")
    props = holder.extras.get("clip", ())
    at = _at(props, track)
    if action == "remove":
        if "name" not in props[at]:
            raise AgentError("use set_material with remove_curve to remove the parameter too")
        curves.remove_property(doc, container, holder, props[at]["name"])
        return
    change_keys(doc, holder, at, action, keys, frames)
