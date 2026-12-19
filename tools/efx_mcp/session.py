"""local-mhws: REasy's .efx editing, playback and drawing as plain calls, for an agent.

One Session holds the game's paks and the open effects. Every edit goes through REasy's own edit functions and
undo stack, so an effect written here is what REasy's editor would write. Addresses are plain data: a container is
(kind, index or name) with kind one of emitters / actions / fields; an item is its type name, or its index in the
container, or "Type#n" for the n-th of a repeatable type.
"""
from __future__ import annotations

import copy
import math
import os
import re
from dataclasses import dataclass, field
from functools import cached_property

GAME = os.environ.get("EFX_GAME_DIR", r"E:\Program\Steam\steamapps\common\MonsterHunterWilds")
FILE_LIST = os.environ.get("EFX_FILE_LIST", r"E:\Data\MODTools\RE9\REE PAK\ree-pak-tools\filelist\MHWS_STM.list")
GAME_ID = os.environ.get("EFX_GAME", "MHWS")
KINDS = ("emitters", "actions", "fields")
_VERSION = re.compile(r"\.efx\.(\d+)$", re.IGNORECASE)


class AgentError(Exception):
    pass


def plain(value, limit: int | None = 64):
    """JSON-able form of field values and extras; nested effects and long blobs are summarised."""
    from file_handlers.efx.model import Effect, Item
    if type(value).__module__ == "numpy" and hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    if isinstance(value, Effect):
        return f"<effect: {len(value.emitters)} emitters, {len(value.actions)} actions>"
    if isinstance(value, Item):
        return {"type": value.type, "fields": plain(value.fields, limit)}
    if isinstance(value, dict):
        return {str(key): plain(item, limit) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        if limit is not None and len(value) > limit:
            return [plain(item, limit) for item in value[:limit]] + [f"... {len(value) - limit} more"]
        return [plain(item, limit) for item in value]
    return value


@dataclass
class Open:
    path: str
    document: object
    editor: object = None
    host: object = None
    names: dict = field(default_factory=dict)
    owner_links: object = None


class Session:
    def __init__(self):
        self.documents: dict[str, Open] = {}
        self._context = None
        self._app = None

    # --- game files -------------------------------------------------------------------------------------------
    @property
    def context(self):
        if self._context is None:
            from file_handlers.pak.reader import CachedPakReader
            from file_handlers.pak.utils import scan_pak_files
            from ui.project_manager.pak_file_lists import read_pak_list_file
            from utils.resource_file_utils import ResourceResolutionContext, get_path_prefix_for_game
            reader = CachedPakReader.from_paks(scan_pak_files(GAME), game=GAME_ID).prepare(
                read_pak_list_file(FILE_LIST))
            self._context = ResourceResolutionContext(project_dir="", path_prefix=get_path_prefix_for_game(GAME_ID),
                                                      pak_cached_reader=reader, game=GAME_ID)
        return self._context

    def resolve(self, path: str):
        return self.context.resolve(path, allow_selection_dialog=False)

    @cached_property
    def catalog(self):
        from .catalog import Catalog
        return Catalog(self)

    def find_examples(self, **query) -> dict:
        return self.catalog.find(**query)

    def parameters(self, name) -> dict:
        from file_handlers.efx.playback.parameters import describe
        return describe(self._doc(name).document.effect)

    def groups(self, name, linked=True) -> dict:
        from file_handlers.efx.editor.library import Library
        from file_handlers.efx.playback.selection import sources
        held = self._doc(name)
        return sources(held.document.effect, Library(self._host(held)).effect if linked else None)

    def owner_meshes(self, name, which=None, hosts=None) -> dict:
        from file_handlers.efx.editor.surfaces import OwnerLinks
        held = self._doc(name)
        if held.owner_links is None:
            held.owner_links = OwnerLinks(self._host(held))
        row = self.container(name, "emitters", which) if which is not None else None
        return held.owner_links.find(held.document.effect, held.path, row, hosts)

    def app(self):
        if self._app is None:
            from PySide6.QtWidgets import QApplication
            self._app = QApplication.instance() or QApplication([])
        return self._app

    # --- documents ----------------------------------------------------------------------------------------------
    def _doc(self, name: str) -> Open:
        if name not in self.documents:
            raise AgentError(f"no open effect {name!r}; open: {sorted(self.documents)}")
        return self.documents[name]

    def open(self, path: str, name: str | None = None, summary: bool = False, replace: bool = False) -> dict:
        self.app()
        from file_handlers.efx.document import EfxDocument
        pak = path.casefold().startswith("pak://")
        if pak:
            path = "pak://" + self.catalog.lookup(path)
        found = _VERSION.search(path)
        if found is None:
            raise AgentError("the path must end in .efx.<version>, as in name.efx.5571972")
        name = name or os.path.basename(path)
        if not replace and name in self.documents and self.documents[name].document.modified:
            raise AgentError(f"{name!r} has unsaved edits; use a different name or replace=true")
        if pak:
            data = self.catalog.data(path[6:])
        else:
            with open(path, "rb") as handle:
                data = handle.read()
        document = EfxDocument.read(data, int(found.group(1)))
        self.close(name)
        self.documents[name] = Open(path, document)
        if summary:
            return dict(name=name, path=path, version=document.effect.version,
                        **{k: len(getattr(document.effect, k)) for k in KINDS})
        return {"name": name, **self.outline(name)}

    def close(self, name: str) -> None:
        held = self.documents.pop(name, None)
        if held is not None and held.editor is not None:
            held.editor.close()
            held.editor.deleteLater()

    @staticmethod
    def scoped(document, scope):
        if scope == "$root":
            return document.effect
        from file_handlers.efx.playback.selection import ROOT, payloads
        for path, effect in payloads(document.effect, ROOT):
            if path == scope:
                return effect
        raise AgentError(f"no embedded effect {scope!r}. List scopes with efx_outline.")

    def outline(self, name: str, scope="$root") -> dict:
        from file_handlers.efx.playback.selection import payloads
        effect = self.scoped(self._doc(name).document, scope)
        out = {"version": effect.version, "path": self._doc(name).path,
               "extern_parameters": [{"name": p.name, "values": plain(p.values)} for p in effect.extern_parameters]}
        if scope != "$root":
            out["scope"] = scope
        nested = [path for path, _ in payloads(effect, scope) if path != scope]
        if nested:
            out["embedded"] = nested
        for kind in KINDS:
            out[kind] = [{"index": at, "name": c.name, "items": [item.type for item in c.items],
                          **({"root": c.header["root"]} if "root" in c.header else {})}
                         for at, c in enumerate(getattr(effect, kind))]
        return out

    def container(self, name: str, kind: str, which, scope="$root"):
        return self._container(self.scoped(self._doc(name).document, scope), kind, which)

    @staticmethod
    def _container(effect, kind: str, which):
        if kind not in KINDS:
            raise AgentError(f"kind is one of {KINDS}")
        rows = getattr(effect, kind)
        if isinstance(which, int) or (isinstance(which, str) and which.isdigit()):
            at = int(which)
            if not 0 <= at < len(rows):
                raise AgentError(f"{kind} has {len(rows)} entries")
            return rows[at]
        hits = [row for row in rows if row.name == which]
        if len(hits) != 1:
            raise AgentError(f"{len(hits)} {kind} are named {which!r}")
        return hits[0]

    @staticmethod
    def item(container, which):
        if isinstance(which, int) or (isinstance(which, str) and which.isdigit()):
            at = int(which)
            if not 0 <= at < len(container.items):
                raise AgentError(f"{container.name} has {len(container.items)} items")
            return container.items[at]
        kind, _, nth = str(which).partition("#")
        hits = [item for item in container.items if item.type == kind]
        if not hits:
            raise AgentError(f"{container.name} has no {kind}; it has {[item.type for item in container.items]}")
        if nth and (not nth.isdigit() or int(nth) >= len(hits)):
            raise AgentError(f"{container.name} has {len(hits)} {kind} items; use #0 through #{len(hits)-1}")
        return hits[int(nth or 0)]

    def get(self, name: str, kind: str, which, item=None, scope="$root") -> dict:
        from file_handlers.efx.expression import formula, string_formula
        from file_handlers.efx.schema import grammar
        from file_handlers.efx.structure import Structure
        held = self._doc(name)
        target = self.container(name, kind, which, scope)
        if item is None:
            return {"name": target.name, "header": plain(target.header),
                    "items": [{"index": at, "type": one.type} for at, one in enumerate(target.items)]}
        one = self.item(target, item)
        out = {"type": one.type, "fields": plain(one.fields)}
        extras = dict(one.extras)
        solvers = extras.pop("solvers", None)
        if solvers:
            rules = held.document.rules
            names = Structure(held.document.effect, rules, {}).names
            out["formulas"] = {slot: (string_formula(s["tokens"], rules.string_tokens, names)
                                      if s.get("solverType") else formula(s["tokens"], grammar(rules.version), names))
                               for slot, s in solvers.items()}
        if extras:
            out["extras"] = plain(extras)
        return out

    # --- edits --------------------------------------------------------------------------------------------------
    @staticmethod
    def _coerced(old, new, key: str):
        from file_handlers.native_math import f32
        if isinstance(old, tuple):
            if not isinstance(new, (list, tuple)) or len(new) != len(old):
                raise AgentError(f"{key} holds {len(old)} values")
            return tuple(Session._coerced(a, b, key) for a, b in zip(old, new))
        if isinstance(old, bool):
            return bool(new)
        if isinstance(old, float):
            value = f32(float(new))
            if not math.isfinite(value):
                raise AgentError(f"{key}: beyond a 32-bit float")
            return value
        if isinstance(old, int):
            if isinstance(new, float) and not new.is_integer():
                raise AgentError(f"{key} is a whole number")
            return int(new)
        return new

    def set(self, name: str, kind: str, which, item, values: dict, scope="$root") -> dict:
        from file_handlers.efx import edits, materials
        from file_handlers.efx.schema import editor_table
        from file_handlers.efx.structure import extras_of
        held = self._doc(name)
        document = held.document
        one = self.item(self.container(name, kind, which, scope), item)
        # A resource path the item keeps beside its fields (meshHandle, materialHandle, ...), set as the editor does.
        codec = document.rules.items.get(one.type)
        paths = {extra["name"]: extra["kind"] for extra in (extras_of(codec) if codec else ())
                 if extra["kind"] in ("string", "chars") and extra.get("name") in one.extras}
        unknown = [key for key in values if key not in one.fields and key not in paths]
        if unknown:
            near = {key: [f for f in [*one.fields, *paths] if key.split(".")[0].lower() in f.lower()][:8]
                    for key in unknown}
            raise AgentError(f"{one.type} has no field {unknown}; close: {near}")
        for key in values.keys() & paths.keys():
            if values[key] is not None and not isinstance(values[key], str):
                raise AgentError(f"{key} is a path")
        made = {key: self._coerced(one.fields[key], value, key) for key, value in values.items() if key in one.fields}
        with document.macro("agent: set"):
            for key in values.keys() & paths.keys():
                path = values[key] or (None if paths[key] == "chars" else "")
                if key in editor_table()["material"]:
                    found = self._host(held).resolve_resource(path) if path else None
                    sizes = materials.material_sizes(found[1], found[0]) if found else None
                    materials.set_material_path(document, one, key, path, sizes)
                else:
                    edits.set_extra(document, one, key, path, "agent: set")
            if made:
                edits.set_fields(document, one, made, "agent: set")
        return {"type": one.type, "set": plain({key: one.fields[key] if key in one.fields else one.extras[key]
                                                for key in values})}

    def set_header(self, name: str, kind: str, which, values: dict, scope="$root") -> dict:
        from file_handlers.efx import edits
        target = self.container(name, kind, which, scope)
        unknown = [key for key in values if key not in target.header]
        if unknown:
            raise AgentError(f"no header field {unknown}; it has {sorted(target.header)}")
        made = {key: self._coerced(target.header[key], value, key) for key, value in values.items()}
        edits.set_values(self._doc(name).document, target, target.header, made, "agent: header")
        return plain(target.header)

    def set_formula(self, name: str, kind: str, which, item, slot: str, text: str | None, scope="$root") -> dict:
        from file_handlers.efx import edits
        document = self._doc(name).document
        effect = self.scoped(document, scope)
        target = self._container(effect, kind, which)
        edits.set_formula(document, effect, target, self.item(target, item), slot, text)
        return self.get(name, kind, which, item, scope)

    def add_item(self, name: str, kind: str, which, type_name: str, scope="$root") -> dict:
        from file_handlers.efx import edits
        document = self._doc(name).document
        effect = self.scoped(document, scope)
        target = self._container(effect, kind, which)
        if type_name not in document.rules.items:
            raise AgentError(f"version {document.effect.version} has no item type {type_name}")
        made = edits.add_item(document, effect, target, type_name)
        return {"type": made.type, "fields": plain(made.fields)}

    def remove_items(self, name: str, kind: str, which, items: list, scope="$root") -> dict:
        from file_handlers.efx import edits
        target = self.container(name, kind, which, scope)
        edits.remove_items(self._doc(name).document, target, [self.item(target, one) for one in items])
        return self.get(name, kind, which, scope=scope)

    def copy_items(self, source: str, kind: str, which, items: list, target: str, to_kind: str, to_which) -> dict:
        from file_handlers.efx import edits
        origin = self.container(source, kind, which)
        picked = [copy.deepcopy(self.item(origin, one)) for one in items]
        document = self._doc(target).document
        self._same_version(source, target)
        destination = self.container(target, to_kind, to_which)
        edits.insert_items(document, document.effect, destination, to_kind, picked, "agent: copy items")
        return self.get(target, to_kind, to_which)

    def copy_container(self, source: str, kind: str, which, target: str, rename: str | None = None) -> dict:
        from file_handlers.efx import edits
        self._same_version(source, target)
        made = copy.deepcopy(self.container(source, kind, which))
        if rename:
            made.name = rename
        document = self._doc(target).document
        edits.insert_containers(document, document.effect, kind, [made], "agent: copy")
        return {"index": getattr(document.effect, kind).index(made), "name": made.name}

    def add_container(self, name: str, kind: str, title: str | None = None) -> dict:
        from file_handlers.efx import edits
        document = self._doc(name).document
        made = edits.add_container(document, document.effect, kind, title)
        return {"index": getattr(document.effect, kind).index(made), "name": made.name}

    def remove_container(self, name: str, kind: str, which) -> dict:
        from file_handlers.efx import edits
        document = self._doc(name).document
        edits.remove_containers(document, document.effect, kind, [self.container(name, kind, which)])
        return self.outline(name)

    def move_container(self, name: str, kind: str, which, to: int) -> dict:
        from file_handlers.efx import edits
        document = self._doc(name).document
        edits.move_container(document, document.effect, kind, self.container(name, kind, which), int(to))
        return self.outline(name)

    def rename(self, name: str, kind: str, which, title: str) -> dict:
        from file_handlers.efx import edits
        edits.rename(self._doc(name).document, self.container(name, kind, which), title)
        return self.outline(name)

    def set_parameter(self, name: str, parameter: str, values: dict) -> dict:
        from file_handlers.efx import edits
        document = self._doc(name).document
        held = next((p for p in document.effect.extern_parameters if p.name == parameter), None)
        if held is None:
            raise AgentError(f"no extern parameter {parameter!r}")
        for key, value in values.items():
            if key not in held.values:
                raise AgentError(f"{parameter} has no value {key!r}; it has {sorted(held.values)}")
            edits.set_parameter_value(document, held, key, self._coerced(held.values[key], value, key))
        return {"name": held.name, "values": plain(held.values)}

    def undo(self, name: str, steps: int = 1) -> dict:
        stack = self._doc(name).document.undo_stack
        for _ in range(int(steps)):
            if not stack.canUndo():
                break
            stack.undo()
        return {"undone_to": stack.index(), "can_undo": stack.canUndo()}

    def redo(self, name: str, steps: int = 1) -> dict:
        stack = self._doc(name).document.undo_stack
        for _ in range(int(steps)):
            if not stack.canRedo():
                break
            stack.redo()
        return {"index": stack.index(), "can_redo": stack.canRedo()}

    def behavior(self, name: str, which=None, item="PtBehavior", scope="$root", kind="emitters") -> dict:
        from .behavior import inspect
        return inspect(self, name, kind, which, item, scope)

    def set_behavior(self, name: str, which, values, item="PtBehavior", scope="$root", kind="emitters") -> dict:
        return self.batch(name, which, [dict(op="set_behavior", kind=kind, item=item, scope=scope, values=values)])

    def copy_behavior(self, name: str, which, source: str, source_container, properties, **options) -> dict:
        return self.batch(name, which, [dict(op="copy_behavior", source=source, source_container=source_container,
                                            properties=properties, **options)])

    def clip(self, name: str, which, item, kind="emitters", **options) -> dict:
        from .clip import describe
        return describe(self, name, kind, which, item, **options)

    def material(self, name: str, which, item, parameter=None, kind="emitters", scope="$root") -> dict:
        from .material import Material
        return Material(self, name, kind, which, item, scope).describe(parameter)

    def set_clip(self, name: str, which, item, track, **options) -> dict:
        return self.batch(name, which, [dict(op="set_clip", item=item, track=track, **options)])

    def set_material(self, name: str, which, item, parameter, **options) -> dict:
        return self.batch(name, which, [dict(op="set_material", item=item, parameter=parameter, **options)])

    def batch(self, name: str, which, edits: list) -> dict:
        from .experiment import batch
        return batch(self, name, which, edits)

    def compare(self, name: str, which, frames: list, variants: list, **options) -> dict:
        from .compare import compared
        return compared(self, name, which, frames, variants, **options)

    def validate(self, name: str) -> dict:
        from .validation import checked
        return checked(self._doc(name).document)

    def save(self, name: str, path: str | None = None) -> dict:
        from PySide6.QtCore import QSaveFile, QIODevice
        held = self._doc(name)
        path = path or held.path
        if path.casefold().startswith("pak:"):
            raise AgentError("PAK entries are read-only; provide a local output path")
        if (suffix := _VERSION.search(path)) is None or int(suffix.group(1)) != held.document.effect.version:
            raise AgentError(f"the path must end in .efx.{held.document.effect.version}")
        data = held.document.write()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        handle = QSaveFile(path)
        if not handle.open(QIODevice.OpenModeFlag.WriteOnly) or handle.write(data) != len(data) or not handle.commit():
            raise AgentError(f"could not save {path}: {handle.errorString()}")
        held.path = path
        if held.host is not None:
            held.host.filepath = path
        held.document.mark_saved()
        return {"path": path, "bytes": len(data)}

    def _same_version(self, one: str, other: str) -> None:
        a, b = (self._doc(n).document.effect.version for n in (one, other))
        if a != b:
            raise AgentError(f"items move only between effects of one version ({a} vs {b})")

    def types(self, name: str, kind: str | None = None) -> dict:
        from file_handlers.efx.schema import editor_table
        from file_handlers.efx.structure import RECORDS
        rules = self._doc(name).document.rules
        table = editor_table()
        every = sorted(rules.items)
        if kind is None:
            return {"types": every}
        allowed = table["containers"].get(RECORDS[kind])
        elsewhere = {n for names in table["containers"].values() for n in names}
        return {"types": [t for t in every if (t not in elsewhere if allowed is None else t in allowed)],
                "repeatable": sorted(table["repeatable"])}

    # --- playback -----------------------------------------------------------------------------------------------
    def _host(self, held: Open):
        if held.host is None:
            from file_handlers.efx.efx_handler import EfxHandler
            host = EfxHandler()
            host.resource_context = self.context
            host.filepath = held.path
            host.document = held.document
            held.host = host
        return held.host

    def _scene(self, scene):
        links = ("fluid_sources", "subscene_sources", "wind_sources", "collider_sources")
        if not isinstance(scene, dict) or not any(key in scene for key in links):
            return scene
        from file_handlers.efx.motion.linked import SourceEffect
        scene = scene.copy()
        for key in links:
            if key not in scene:
                continue
            sources = scene[key]
            if not isinstance(sources, list) or any(not isinstance(path, str) or not path.strip() for path in sources):
                raise AgentError(f"{key} needs a list of EFX resource paths, pak:// names or doc:// names")
            resolved = []
            for path in sources:
                if path.startswith("doc://"):
                    resolved.append(SourceEffect(path, self._doc(path[6:]).document.effect))
                else:
                    resolved.append(self.catalog.lookup(path) if path.casefold().startswith("pak://") else path)
            scene[key] = resolved
        return scene

    def trace(self, name: str, which, frames: list, **options) -> dict:
        from .trace import traced
        held = self._doc(name)
        row = self.container(name, "emitters", which)
        if row.header.get("root"):
            raise AgentError("root records have no particle slots")
        options["scene"] = self._scene(options.get("scene"))
        return traced(held.document, self._host(held), held.document.effect.emitters.index(row), frames, **options)

    def simulate(self, name: str, frames: int = 60, sample: int = 0, every: int = 5,
                 only: list | None = None, actions: dict | None = None, scene: dict | None = None,
                 check_draws: bool = False, include_children: bool = False) -> dict:
        """Plays the effect as the Stage does; per emitter, what ran and how its particles look at sampled frames."""
        from .metrics import played
        held = self._doc(name)
        return played(held.document, self._host(held), int(frames), int(sample), max(1, int(every)), only, actions,
                      self._scene(scene), check_draws, include_children)

    def render(self, name: str, frames: list, out: str, size=(960, 540), yaw: float | None = None,
               pitch: float | None = None, fit: str = "frame", sample: int = 0, markers: bool = False,
               zoom: float = 1.0, background: list | None = None, exposure: float | None = None,
               global4_x: float | None = None, lighting: str | None = None, only: list | None = None,
               scene: dict | None = None, actions: dict | None = None, position: list | None = None,
               ground_depth: bool = False, checkerboard: bool = False, lighting_samples: int = 0,
               vertex_samples: int = 0, vertex_fields=None, triangle_depth: bool = False) -> dict:
        from .render import rendered
        held = self._doc(name)
        if background is not None and len(background) != 3:
            raise AgentError("background is [r, g, b], each 0..255")
        chosen = None
        if only:
            targets = {id(self.container(name, "emitters", value)) for value in only}
            chosen = frozenset(i for i, entry in enumerate(held.document.effect.emitters)
                               if id(entry) in targets and not entry.header.get("root"))
            if len(chosen) != len(targets):
                raise AgentError("root records have no drawable emitter of their own")
        return rendered(self, held, [int(f) for f in frames], out, tuple(size), yaw, pitch, fit, int(sample), markers,
                        float(zoom), background, exposure, global4_x, lighting, chosen, self._scene(scene), actions,
                        position, ground_depth, checkerboard, lighting_samples, vertex_samples, vertex_fields,
                        triangle_depth)
