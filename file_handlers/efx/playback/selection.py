"""Explicit Wilds effect group choices for the root and linked PlayEfx files."""
from __future__ import annotations

from collections import Counter

from ..errors import EfxFormatError

ROOT = "$root"


def choices(raw):
    """Normalize names without interpreting a material, UVar or compound name."""
    values = raw if isinstance(raw, dict) else {ROOT: raw}
    result = {}
    for source, selected in values.items():
        if not isinstance(source, str) or not source.strip():
            raise ValueError("groups needs $root or an external EFX name")
        names = [selected] if isinstance(selected, str) else selected
        if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
            raise ValueError(f"groups for {source} needs a name or a list of names")
        result[source] = list(dict.fromkeys(names))
    return result


def table(effect):
    groups, repeats = {}, Counter()
    for row in effect.groups:
        # Identical duplicate rows are common. A given emitter only plays once.
        groups.setdefault(row.name, set()).update(row.children)
        repeats[row.name] += 1
    valid = {i for i, e in enumerate(effect.emitters) if not e.header.get("root")}
    ungrouped = {i for i in valid if effect.emitters[i].header.get("ungrouped")}
    members = set().union(*groups.values()) & valid
    return dict(levels=[dict(type=x.type, path=x.path, name=x.name) for x in effect.group_levels],
                ungrouped=sorted(ungrouped), conflicts=sorted(ungrouped & members),
                unassigned=sorted(valid - ungrouped - members),
                groups=[dict(name=name, indices=sorted(ids & valid), rows=repeats[name])
                        for name, ids in groups.items()])


def embedded(source, action, item):
    return f"{source}#{action}.{item}"


def _payloads(effect, suffix=""):
    yield suffix, effect
    for a, action in enumerate(effect.actions):
        for i, item in enumerate(action.items):
            if item.type == "PlayEmitter" and (nested := item.extras.get("effectData")) is not None:
                yield from _payloads(nested, embedded(suffix, a, i))


def _links(payloads):
    for _, effect in payloads:
        for action in effect.actions:
            for item in action.items:
                if item.type == "PlayEfx" and (path := item.extras.get("resourceHandle")):
                    yield path


def _key(path):
    return path.lstrip("@").replace("\\", "/").casefold()


def _short(path):
    return _key(path).rsplit("/", 1)[-1].split(".efx")[0]


def sources(effect, load=None):
    """List available per-file selectors. Keep external names unambiguous."""
    if effect.version != 5571972:
        raise EfxFormatError("effect group selection requires a Wilds effect")
    found, missing, seen = {}, [], set()
    local = list(_payloads(effect))
    pending = list(_links(local)) if load is not None else []
    while pending:
        path = pending.pop()
        key = _key(path)
        if key in seen:
            continue
        seen.add(key)
        child = load(path)
        if child is None or child.version != effect.version:
            missing.append(path)
            continue
        children = list(_payloads(child))
        if any(document.groups for _, document in children):
            found[path] = children
        pending.extend(_links(children))
    count = Counter(map(_short, found))
    files = {ROOT + suffix: dict(path=None, suffix=suffix, **table(document)) for suffix, document in local
             if not suffix or document.groups}
    for path in sorted(found):
        stem = _short(path)
        key = stem if count[stem] == 1 else _key(path)
        for suffix, document in found[path]:
            if document.groups:
                files[key + suffix] = dict(path=path, suffix=suffix, **table(document))
    return dict(sources=files, missing=missing)


def masks(effect, selected, load):
    """Build file-local sets of emitter indices, preserving all emitter addresses."""
    linked = any(key.casefold().split("#", 1)[0] != ROOT for key in selected)
    files = sources(effect, load if linked else None)["sources"]
    # A trace reports the full file scope even if its short key is unique.
    files.update({_key(row["path"]) + row["suffix"]: row for row in files.values() if row["path"]})
    result = {}
    for key, names in selected.items():
        source = files.get(_key(key))
        if not source or not source["groups"]:
            raise EfxFormatError(f"No effect groups for {key}. Check the available sources with efx_groups.")
        by_name = {row["name"]: row["indices"] for row in source["groups"]}
        if missing := [name for name in names if name not in by_name]:
            raise EfxFormatError(f"Unknown groups for {key}: {', '.join(missing)}")
        path = (_key(source["path"]) if source["path"] else ROOT) + source["suffix"]
        if path in result:
            raise EfxFormatError(f"Duplicate effect group source {key}")
        result[path] = frozenset(source["ungrouped"]).union(*(by_name[n] for n in names))
    return result
