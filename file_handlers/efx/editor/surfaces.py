"""Find plausible Wilds MeshEmitter surfaces from character prefabs and event scenes.

A resource name narrows the search. For events the actual join is the manager's target GUID.
No mesh selection here modifies the EFX or asserts which game object is active.
"""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from functools import cached_property

lazy from file_handlers.mesh.mesh_file import MeshFile
lazy from file_handlers.rsz.character_catalogs import rsz_reader
lazy from file_handlers.rsz.plain_values import plain_value
lazy from file_handlers.rsz.spawn_rules import type_name_of
lazy from utils.resource_file_utils import listed_resource_paths

lazy from ..motion.contour import selected
lazy from ..motion.rules import gpu_rules
lazy from .library import Library

_EMITTER = "via.effect.MeshMaterialEmitter"
_RENDER = "via.render.Mesh"
_MANAGER = "via.effect.script.EventEffectManager"


def _clean(path):
    return path.lstrip("@").replace("\\", "/").casefold()


def _name(path):
    return _clean(path).rsplit("/", 1)[-1].partition(".")[0]


def _refs(obj, suffix):
    return [p for r in obj.resource_infos if (p := _clean(obj.get_resource_string(r))).endswith(suffix)]


def _parts(obj):
    for go in obj.gameobjects:
        row = obj.parsed_elements[obj.object_table[go.id]]
        name = plain_value(row["Name"])
        for i in obj.object_table[go.id + 1:go.id + 1 + go.component_count]:
            yield go, name, type_name_of(obj, i), obj.parsed_elements[i]


def _surfaces(obj, kind, fields):
    if kind in (_RENDER, _EMITTER) and (path := plain_value(fields["Mesh"])):
        yield dict(path=_clean(path), component=kind)
    if kind == "app.CutSceneEffectValiationController" and plain_value(fields["Enabled"]):
        control = obj.parsed_elements.get(fields["_EmitterCtrl"].value, {})
        if "_EmitterParamList" in control:
            for entry in plain_value(control["_EmitterParamList"], obj.parsed_elements.__getitem__):
                if entry["Mesh"]:
                    yield dict(path=_clean(entry["Mesh"]), component=_EMITTER, controller=kind,
                               **{"any_of" if entry["IsOr"] else "all_of": entry["VarParamList"]})


class OwnerLinks:
    """Keep only the links. Full event scenes and streamed mesh buffers can be large."""

    def __init__(self, host):
        self.host = host
        self.scenes, self.prefabs = {}, {}

    @cached_property
    def read(self):
        return rsz_reader("MHWilds", self.host.resolve_resource)

    @cached_property
    def armor(self):
        return {_name(p): p for p in listed_resource_paths(self.host, "pfb") if "/_prefab/armor/" in _clean(p)}

    def prefab(self, path, name):
        if path not in self.prefabs:
            obj = self.read(path)
            if obj is None:
                return []
            providers = {}
            for p in _refs(obj, ".pfb"):
                if "/effectprovider/" in p and (provider := self.read(p)) is not None:
                    providers[p] = {_name(resource) for resource in _refs(provider, ".efx")}
            surfaces = [(plain_value(d["Mesh"]), kind, owner) for _, owner, kind, d in _parts(obj)
                        if kind in (_RENDER, _EMITTER) and plain_value(d["Mesh"])]
            self.prefabs[path] = providers, surfaces
        providers, surfaces = self.prefabs[path]
        link = next((k for k, names in providers.items() if name in names), None)
        return [dict(path=_clean(p), component=kind, object=owner, prefab=path, provider=link)
                for p, kind, owner in surfaces]

    def scene(self, path):
        if path not in self.scenes:
            obj = self.read(path)
            managers, targets, links = defaultdict(list), defaultdict(list), []
            if obj is not None:
                links = _refs(obj, ".scn")
                guids = {go.id: str(uuid.UUID(bytes_le=bytes(go.guid))) for go in obj.gameobjects if any(go.guid)}
                for go, owner, kind, d in _parts(obj):
                    if kind == _MANAGER:
                        target = plain_value(d["TargetGameObject"])
                        for element in d["Elements"].values:
                            fields = obj.parsed_elements.get(element.value, {})
                            if "Resources" in fields:
                                for resource in plain_value(fields["Resources"]):
                                    managers[_name(resource)].append((owner, target))
                    for surface in _surfaces(obj, kind, d):
                        # BodyObj carries the surface for actors. Props may attach it to the target itself.
                        for key in (go.id, go.parent_id):
                            if key in guids:
                                targets[guids[key]].append(surface | dict(object=owner, scene=path))
            self.scenes[path] = managers, targets, links
        return self.scenes[path]

    def event(self, name, event, area):
        base = f"gamedesign/event/evc/{event}/{event}_"
        effect = base + "effect.scn"
        segment = f"art/vfx/effecteditor/event/{event}/{area}/{area}.scn"
        for path in dict.fromkeys([effect, segment, *self.scene(effect)[2]]):
            for owner, guid in self.scene(path)[0].get(name, ()):
                for other in dict.fromkeys([path, effect, base + "chara.scn", base + "props.scn"]):
                    for link in self.scene(other)[1].get(guid, ()):
                        yield link | dict(manager_scene=path, manager=owner, target_guid=guid)

    def infer(self, path, hosts):
        name = _name(path)
        if hosts is not None:
            for p in hosts:
                if _clean(p).endswith(".mesh"):
                    yield dict(path=_clean(p), component="manual")
                else:
                    yield from self.prefab(p, name)
        elif match := re.match(r"11_(em\d{4}_\d\d)(?:_|$)", name):
            yield from self.prefab(f"gamedesign/enemy/_prefab/character/{match[1]}_0.pfb", name)
        elif match := re.match(r"11_(ch\d\d_\d{3}_\d{4})", name):
            if prefab := self.armor.get(match[1]):
                yield from self.prefab(prefab, name)
        elif match := re.match(r"11_((evc\d{4})_\d\d)_", name):
            yield from self.event(name, match[2], match[1])

    def find(self, effect, path, emitter=None, hosts=None):
        if effect.version != 5571972:
            raise ValueError("owner discovery needs a Wilds effect")
        if hosts is not None and (not isinstance(hosts, list) or not hosts or any(
                not isinstance(p, str) or not p.casefold().endswith((".mesh", ".pfb")) for p in hosts)):
            raise ValueError("hosts needs a nonempty list of .pfb or .mesh resource paths")
        requests, assigned = {}, {}
        for i, row in enumerate(effect.emitters):
            if emitter is None or row is emitter:
                for item in row.items:
                    if item.type == "MeshEmitter":
                        fields = item.fields | item.extras
                        if mesh := fields.get("meshPath"):
                            assigned[i] = mesh
                        else:
                            requests[i] = fields
        links = defaultdict(list)
        if requests:
            for hit in self.infer(path, hosts):
                origin = hit.copy()
                p = origin.pop("path")
                if origin not in links[p]:
                    links[p].append(origin)
        rule = gpu_rules(effect.version)["device"]["contour"]
        resources = Library(self.host)
        results = []
        for p, origins in links.items():
            mesh = resources.resource(p)
            accepted, failed, materials = [], defaultdict(list), set()
            result = dict(scene=dict(owner_mesh=p), origins=origins, matches=accepted, rejected=failed)
            for i, fields in requests.items():
                if not isinstance(mesh, MeshFile) or not mesh.meshes or not mesh.meshes[0].lods:
                    failed["missing mesh or triangle LODs"].append(i)
                    continue
                choice = selected(fields, mesh, rule)
                if isinstance(choice, str):
                    failed[choice].append(i)
                    continue
                accepted.append(i)
                lod, part, cluster = choice
                group = mesh.meshes[0].lods[lod].mesh_groups[part]
                sub = group.submeshes[cluster]
                material = (mesh.material_names[sub.material_index]
                            if 0 <= sub.material_index < len(mesh.material_names) else "")
                materials.add(material)
                if len(requests) == 1:
                    result["selection"] = dict(lod=lod, part=part, part_id=group.part_id, cluster=cluster,
                                               triangles=sub.indices_count // 3, material=material)
            results.append(result | dict(materials=sorted(materials)))
        results.sort(key=lambda r: (-len(r["matches"]), not any(
            o["component"] == _EMITTER for o in r["origins"]), r["scene"]["owner_mesh"]))
        return dict(requests=list(requests), assigned=assigned, candidates=results,
                    unmatched=sorted(set(requests).difference(*(r["matches"] for r in results))),
                    note="Part and cluster matches only. Active object, pose, enabled parts and emission are unverified.")
