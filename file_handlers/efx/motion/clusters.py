"""Opt-in Wilds preview of the mesh groups selected by particle scripts."""
from __future__ import annotations

from dataclasses import dataclass
import math

lazy import numpy as np

from ..playback.behavior import property_values
from ..playback.generator import Generator, Seeds, UNIT
from ..playback.lightning import owner

MATERIAL = "app.EffectMeshClusterMaterial"


@dataclass(frozen=True, slots=True)
class Cluster:
    top_index: int
    item: int
    slot: int
    serial: int
    mesh: str
    material: str
    group: int
    materials: tuple[str, ...]
    world: tuple[float, ...]  # row-major 3x4, as in a ScenePlacement
    alpha: float
    decals: bool
    alpha_field: str

    def summary(self):
        return dict(item=self.item, mesh=self.mesh, material=self.material, group=self.group,
                    materials=tuple(dict.fromkeys(self.materials)), world=self.world, alpha=self.alpha,
                    decals=self.decals, alpha_field=self.alpha_field)


def transform(record, point):
    matrix = np.array(owner(record, point, False), np.float32).reshape(4, 4)
    size = np.asarray(record["size"], np.float32) * record["sizeScalar"]
    if record["useSizeMultiplier"]:
        size *= record["sizeMultiplier"]
    matrix[:3, :3] *= size[:, None]
    return tuple(matrix.T[:3].ravel().tolist())


class ClusterSource:
    def __init__(self, index, mesh, material, groups, p, note, seed):
        self.item, self.mesh, self.material, self.groups = index, mesh, material, groups
        self.seed = seed
        self.rows = {}
        self.decals = bool(p.get("IsDecalReceive", 0))
        self.ordered = bool(p.get("PartsInOrder", 0))
        first, extra = p.get("Parts", (0, 0))
        self.first = int(first)
        self.count = min(int(extra) + 1, len(groups) - self.first)
        if self.count != int(extra) + 1:
            note("Parts range limited to available LOD 0 groups")
        if not self.ordered and self.count > 1:
            note("estimated independent random selection")
        self.alpha_field = str(p.get("AlphaParamaterName") or "")
        if self.alpha_field:
            note(f"particle alpha multiplies {self.alpha_field}.a where the material has that vector")
        note("estimated group and transform from CPU particles, opaque materials keep their own opacity")

    def update(self, run):
        self.rows.clear()
        emitter = run.emitter
        if not emitter.drawn:
            return
        engine = emitter.motion.engine
        slots = [slot for slot, particle in enumerate(emitter.particles) if particle.alive]
        if not slots:
            return
        points = np.frombuffer(engine.world(slots), np.float32).reshape(-1, 3)
        for slot, point in zip(slots, points):
            particle = emitter.particles[slot]
            record = engine.record(slot)
            alpha = particle.alpha * record["color"][3] * record["vanish"] * record["alphaRate"] / (255. ** 3)
            if not math.isfinite(alpha) or alpha <= 0.:
                continue
            number = particle.serial % self.count
            if self.count > 1 and not self.ordered:
                # Each birth has a private selection. The emitter advances its
                # state on later births, which must not change a live piece.
                rnd = Generator.salted(139, Seeds(self.seed), particle.serial)
                number = min(int(rnd.next() * UNIT * self.count), self.count - 1)
            group = self.first + number
            world = transform(record, point)
            if not all(map(math.isfinite, world)) or not self.groups[group]:
                continue
            self.rows[slot] = Cluster(run.track.top_index, self.item, slot, particle.serial, self.mesh,
                                      self.material, group, self.groups[group], world, alpha, self.decals,
                                      self.alpha_field)


def cluster_source(item, emitter, index, resource):
    if (item.get("className") != MATERIAL or not item.get("enableUpdateParticle")
            or emitter.motion is None or emitter.gpu is not None):
        return None

    def note(reason):
        emitter.approximations.append("EffectMeshClusterMaterial: " + reason)

    p = property_values(item["properties"])
    mesh, material = p.get("Mesh"), p.get("Material")
    if not mesh or not material:
        note("missing Mesh or Material property")
        return None
    model, mdf = resource(mesh), resource(material)
    if not getattr(model, "meshes", None) or not model.meshes[0].lods or not getattr(mdf, "materials", None):
        note("missing mesh LOD or MDF")
        return None
    names = model.material_names
    available = {entry.header.mat_name for entry in mdf.materials}
    groups = []
    for group in model.meshes[0].lods[0].mesh_groups:
        used = []
        for sub in group.submeshes:
            if not 0 <= sub.material_index < len(names) or names[sub.material_index] not in available:
                note("unmatched submesh material")
                return None
            used.append(names[sub.material_index])
        groups.append(tuple(used))
    parts = p.get("Parts", (0, 0))
    if (not isinstance(parts, tuple) or len(parts) != 2
            or not all(isinstance(x, (int, float)) and math.isfinite(x) and x >= 0 for x in parts)
            or parts[0] >= len(groups)):
        note("invalid Parts range")
        return None
    if model.bones:
        note("bind pose only")
    return ClusterSource(index, mesh, material, tuple(groups), p, note, emitter.seeds.seed)


def _box(mesh, group):
    """Bounds of the actual triangles, not all the other debris groups in the same file."""
    data = mesh.meshes[0]
    size = 4 if data.has_32bit_index_buffer else 2
    boxes = []
    for sub in data.lods[0].mesh_groups[group].submeshes:
        payload = mesh.mesh_buffer.buffer_payloads.get(sub.buffer_index)
        if payload is None or not sub.indices_count:
            continue
        header = next((h for h in payload.buffer_headers if h.type == 0 and h.size == 12), None)
        if (header is None or size * (sub.faces_index_offset + sub.indices_count) > len(payload.face_bytes)
                or header.offset + 12 * payload.vertex_count > len(payload.vertex_bytes)):
            return data.bounding_box
        indices = np.frombuffer(payload.face_bytes, "<u4" if size == 4 else "<u2", sub.indices_count,
                                sub.faces_index_offset * size).astype(np.int64) + sub.verts_index_offset
        if indices.max() >= payload.vertex_count or indices.min() < 0:
            return data.bounding_box
        vertices = np.frombuffer(payload.vertex_bytes, "<f4", 3 * payload.vertex_count, header.offset)
        points = vertices.reshape(-1, 3)[indices]
        boxes.append((points.min(0), points.max(0)))
    if not boxes:
        return data.bounding_box
    boxes = np.asarray(boxes)
    return boxes[:, 0].min(0), boxes[:, 1].max(0)


def bounds(frames, resource):
    from .capture import transformed_box
    placed = {}
    for frame in frames:
        for row in frame:
            placed.setdefault((row.mesh, row.group), []).append(row.world)
    for (path, group), matrices in placed.items():
        box = _box(resource(path), group)
        if box is not None:
            result = transformed_box(box, np.asarray(matrices, np.float32).reshape(-1, 3, 4))
            if result is not None:
                yield result
