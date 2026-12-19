"""Search the configured REasy PAK list. Cache only container names and types, never edited documents."""
from __future__ import annotations

from collections import Counter
from functools import cached_property
from pathlib import PurePosixPath

from .session import AgentError, FILE_LIST, KINDS, _VERSION, plain


def _field(address: str) -> tuple[str, str]:
    after = address.removeprefix("root.")
    item, dot, key = after.partition(".")
    if not dot or not item or not key:
        raise AgentError(f"expected Type.field or Type#n.field, got {address!r}")
    return ("root." + item if after != address else item), key


def _matches(value, expected) -> bool:
    if isinstance(expected, dict):
        if not expected or expected.keys() - {"gt", "lt", "ne", "contains"}:
            raise AgentError("field comparisons accept gt, lt, ne or contains")
        if "ne" in expected and _matches(value, expected["ne"]):
            return False
        if "contains" in expected and (not isinstance(value, str)
                                       or expected["contains"].casefold() not in value.casefold()):
            return False
        if "gt" in expected or "lt" in expected:
            if not isinstance(value, (int, float)):
                return False
            if "gt" in expected and not value > expected["gt"] or "lt" in expected and not value < expected["lt"]:
                return False
        return True
    if isinstance(value, float) and isinstance(expected, (float, int)):
        from file_handlers.native_math import f32
        return value == f32(expected)
    return plain(value) == expected


class Catalog:
    def __init__(self, session):
        self.session = session
        self.index = {}
        self.errors = {}

    @cached_property
    def paths(self):
        from ui.project_manager.pak_file_lists import read_pak_list_file
        return sorted(p for p in read_pak_list_file(FILE_LIST) if ".efx." in p and _VERSION.search(p))

    def lookup(self, uri):
        name = uri[6:].replace("\\", "/").casefold().strip("/")
        if name in self.paths:
            return name
        # Match complete path components. Short names must have a unique result.
        suffix = "/" + name
        matches = [p for p in self.paths if ("/" + p).endswith(suffix)
                   or ("/" + p.rsplit(".", 1)[0]).endswith(suffix)
                   or ("/" + p.rsplit(".", 2)[0]).endswith(suffix)]
        if not name or len(matches) != 1:
            raise AgentError(f"{len(matches)} PAK matches for {name!r}, use efx_find_examples with contains")
        return matches[0]

    def data(self, path):
        file = self.session.context.pak_cached_reader.get_file(path)
        if file is None:
            raise AgentError(f"PAK entry unavailable: {path}")
        return file.read()

    def read(self, path):
        from file_handlers.efx.codec import read_effect
        return read_effect(self.data(path), int(PurePosixPath(path).suffix[1:]))

    def find(self, contains="", items=None, exclude=None, kind="emitters", where=None, select=None,
             offset=0, limit=10, version=None):
        """Search top-level containers in PAK files. The same path can yield multiple independent examples."""
        if kind not in (*KINDS, "roots"):
            raise AgentError(f"kind is one of {(*KINDS, 'roots')}")
        if not 1 <= limit <= 100 or offset < 0:
            raise AgentError("limit must be 1..100 and offset nonnegative")
        where = where or {}
        columns = {address: _field(address) for address in [*where, *(select or [])]}
        need = set(items or ()) | {item.partition("#")[0] for item, key in columns.values()}
        skip = set(exclude or ())
        if need & skip:
            raise AgentError(f"both required and excluded: {sorted(need & skip)}")
        required, excluded = ({v[5:] for v in names if v.startswith("root.")} for names in (need, skip))
        need, skip = ({v for v in names if not v.startswith("root.")} for names in (need, skip))
        group = "emitters" if kind == "roots" else kind
        needle = contains.replace("\\", "/").casefold()
        paths = [p for p in self.paths if needle in p and (version is None or p.endswith(f".{version}"))]
        matches, files, result, errors, frequent, missing = 0, 0, [], [], Counter(), Counter()
        for path in paths:
            if path in self.errors:
                errors.append({"path": path, "error": self.errors[path]})
                continue
            effect = None
            if path not in self.index:
                try:
                    effect = self.read(path)
                    self.index[path] = {
                        k: [(i, entry.name, tuple(it.type for it in entry.items))
                            for i, entry in enumerate(getattr(effect, k)) if not entry.header.get("root")]
                        for k in KINDS} | {"roots": [
                            (i, entry.name, tuple(it.type for it in entry.items))
                            for i, entry in enumerate(effect.emitters) if entry.header.get("root")]}
                except Exception as error:
                    self.errors[path] = str(error)
                    errors.append({"path": path, "error": str(error)})
                    continue
            if required or excluded:
                present = {t for _, _, types in self.index[path]["roots"] for t in types}
                if not required.issubset(present) or not excluded.isdisjoint(present):
                    continue
            hits = 0
            for index, title, types in self.index[path][kind]:
                if not need.issubset(types) or not skip.isdisjoint(types):
                    continue
                page = offset <= matches < offset + limit
                values = {}
                if where or columns and page:
                    if effect is None:
                        effect = self.read(path)
                    entry = getattr(effect, group)[index]
                    for address, (item, key) in columns.items():
                        if not page and address not in where:
                            continue
                        try:
                            if item.startswith("root."):
                                root_item = item[5:]
                                root = next(i for i, _, names in self.index[path]["roots"]
                                            if root_item.partition("#")[0] in names)
                                one = self.session.item(effect.emitters[root], root_item)
                            else:
                                one = self.session.item(entry, item)
                            if one.type == "PtBehavior" and key not in one.fields and key not in one.extras:
                                from .behavior import properties_by_name
                                prop, part = properties_by_name(one.extras["properties"])[key]
                                values[address] = prop[part]
                            else:
                                values[address] = one.fields[key] if key in one.fields else one.extras[key]
                        except (AgentError, KeyError):
                            missing[address] += 1
                    if any(k not in values or not _matches(values[k], v) for k, v in where.items()):
                        continue
                hits += 1
                matches += 1
                frequent.update(set(types) - need)
                if page:
                    result.append(dict(path="pak://" + path, kind=group, container=index, title=title,
                                       items=types, values=plain(values), **({"root": True} if kind == "roots" else {})))
            files += int(hits > 0)
        common = sorted(frequent.items(), key=lambda pair: (-pair[1], pair[0]))[:15]
        return dict(matches=matches, files=files, searched=len(paths), errors=len(errors), failures=errors[:5],
                    missing_fields=dict(missing), common_items=dict(common), examples=result,
                    next_offset=offset + limit if offset + limit < matches else None)
