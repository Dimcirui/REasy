"""Opt-in Wilds EffectDecal_V2 preview. Interpret a serialized script configuration, never execute it."""
from __future__ import annotations

from dataclasses import dataclass

lazy import numpy as np
lazy import fastparticles

from ..playback.generator import Generator, UNIT
from ..playback.lightning import owner

SCRIPT = "via.effect.script.EffectDecal2.EffectDecal_V2"
COMPONENTS = ("via.render.VolumeDecal", "via.effect.VolumeDecalVfx")


@dataclass(frozen=True, slots=True, eq=False)
class Prefab:
    path: str
    component: str
    fields: dict
    scale: tuple
    surface: object


@dataclass(frozen=True, slots=True, eq=False)
class Projection:
    top_index: int
    prefab: Prefab
    priority: int
    slot: int
    matrix: tuple
    values: dict
    textures: tuple
    scale: float
    item: int

    def summary(self):
        return dict(item=self.item, prefab=self.prefab.path, material=self.prefab.fields["CustomMaterial"],
                    template=self.prefab.surface.mmtr_path, priority=self.priority, world=self.matrix,
                    parameters=self.values, textures=dict(self.textures), scale=self.scale)


def prefab(path, read, resource):
    from file_handlers.rsz.plain_values import plain_value
    from file_handlers.rsz.spawn_rules import type_name_of
    from file_handlers.mesh.material_resolver import surface_profile

    obj = read(path)
    if obj is None:
        return f"missing prefab {path}"
    parts = [(type_name_of(obj, i), row) for i, row in obj.parsed_elements.items() if i]
    scale = next((plain_value(d["Scale"]) for kind, d in parts if kind == "via.Transform"), (1., 1., 1.))
    for kind, row in parts:
        if kind not in COMPONENTS:
            continue
        fields = {name: plain_value(value) for name, value in row.items() if name in (
            "CustomMaterial", "ProjectionShape", "Priority", "NormalMod", "BaseColorMod", "EmissiveMod",
            "EmissiveIntensity", "Opacity", "UVOffset", "UVScale", "NormalUVOffset", "NormalUVScale",
            "AlphaMaskRange", "NormalAngleThreshold", "FalloffThreshold", "ParallaxHeight")}
        material = fields.get("CustomMaterial")
        if not material:
            return f"{path} uses direct texture maps"
        mdf = resource(material)
        if mdf is None or not getattr(mdf, "materials", None):
            return f"missing material {material}"
        if mdf.materials[0].header.shader_type != 26:
            return f"{material} is not a Wilds custom volume decal"
        return Prefab(path, kind, fields, tuple(scale), surface_profile(mdf.materials[0], mdf.file_version))
    return f"no volume decal in {path}"


def property_values(properties):
    """Convert named script values to scalars and component tuples, keeping object/array member names."""
    result = {}
    for row in properties:
        if "members" in row:
            value = property_values(row["members"])
        else:
            parts = [v for k, v in row.items() if k not in ("type", "name", "typeName")]
            value = parts[0] if len(parts) == 1 else tuple(parts)
        result[row["name"]] = value
    return result


def _rgba(value):
    return tuple((value >> shift & 255) / 255. for shift in (0, 8, 16, 24)) if isinstance(value, int) else tuple(
        n / 255. for n in value)


def _axis(index):
    axis = np.zeros(3)
    axis[index // 2] = -1. if index & 1 else 1.
    return axis


def orientation(direction, up):
    if not (0 <= direction < 6 and 0 <= up < 6) or up // 2 == direction // 2:
        raise ValueError("DecalDirection and DecalUpDirection need perpendicular axes")
    y, z = -_axis(direction), _axis(up)
    return np.asarray([np.cross(y, z), y, z])


def uv_rect(sequence, slot):
    if not getattr(sequence, "runs", ()) or sequence.runs[slot] is None:
        return None
    # Same clamping, selected frame and mirror flags as an ordinary particle.
    left, top, right, bottom = sequence.tail([slot], False)[0][0].tolist()
    return right - left, bottom - top, left, top


def envelope(mode, state, alpha, initial, final, fixed):
    """Estimate the seven AnimationType modes from the particle life phases."""
    appear, vanish = state in (2, 3), state == 8
    animated = mode in (5, 6) or (mode in (1, 2) and not vanish) or (mode in (3, 4) and not appear)
    if not mode:
        return tuple(fixed), alpha
    t = alpha if animated else 1.
    opacity = alpha if mode == 5 or mode == 2 and vanish or mode == 4 and appear else 1.
    return tuple(a + (b - a) * t for a, b in zip(initial, final)), opacity


def _overrides(properties, asset, note):
    material = properties.get("OtherMaterialParamater", {})
    path = material.get("MaterialPath")
    if path and path.casefold() != asset.fields["CustomMaterial"].casefold():
        note("material path differs, matched overrides to the prefab")
    layout = {p.name: len(p.values) for p in asset.surface.parameters if not p.locked}
    files = {t.texture_type for t in asset.surface.textures if not t.locked}
    values, textures, skipped = {}, {}, []
    for entry in material.get("OtherMaterialParamList", {}).values():
        name, kind = entry.get("VariableName"), entry.get("ValueType")
        if kind == 0 and layout.get(name) == 1 and "ValueF" in entry:
            values[name] = (entry["ValueF"],)
        elif kind == 1 and layout.get(name) == 4 and "ValueVec4" in entry:
            values[name] = entry["ValueVec4"]
        elif kind == 3 and name in files and entry.get("ValueTexture"):
            textures[name] = entry["ValueTexture"]
        else:
            skipped.append(str(name or "?"))
    if skipped:
        note("ignored unmatched overrides " + ", ".join(dict.fromkeys(skipped)))
    return values, tuple(sorted(textures.items()))


class Projector:
    def __init__(self, asset, properties, ground, note, item):
        self.asset, self.properties, self.ground = asset, properties, ground
        self.item = item
        self.rows = {}
        p = properties
        if p.get("ProjectionShape", asset.fields.get("ProjectionShape", 0)) != 0:
            raise ValueError("only box projection is supported")
        direction = p.get("DecalDirection", 3)
        fallback = 4 if direction // 2 == 1 else 2
        up = p.get("DecalUpDirection", fallback)
        if 0 <= direction < 6 and direction // 2 == up // 2:
            up = fallback
            note("parallel projection and up axes, chose an orthogonal up axis")
        self.axes = orientation(direction, up)
        self.extent = np.asarray(p.get("Extent", (1., 1., 1.))) * np.asarray(asset.scale)
        self.priority = p.get("Priority", 4) if p.get("OverridePriority") else asset.fields.get("Priority", 4)
        self.fixed, self.textures = _overrides(p, asset, note)
        if any(t.texture_path.endswith(".rtex") for t in asset.surface.textures):
            note("render target depends on scene input (VFX_SubScene clears to black without sources)")
        self.defaults = asset.fields | p
        self.sizes = {v.name: len(v.values) for v in asset.surface.parameters if not v.locked}
        self.origins = {}
        note("C# placement, default parameters, random scale and alpha animation estimated")

    def values(self, record, particle, uv=None):
        p = self.defaults
        mask, opacity = envelope(p.get("AlphaMaskRangeAnimType", 0), particle.state, particle.alpha / 255,
                                 p.get("Alpha0", (1., 1.)), p.get("Alpha1", (0., 1.)), p["AlphaMaskRange"])
        base, emission = _rgba(p["BaseColorMod"]), _rgba(p["EmissiveMod"])
        tint, multiply = _rgba(record["color"]), p.get("MultiplyParticleColor", 0)
        if multiply == 1:
            emission = tuple(a * b for a, b in zip(emission, tint))
        if multiply == 2:
            base = tuple(a * b for a, b in zip(base, tint))
        opacity *= p["Opacity"] * record["alphaRate"] * record["vanish"] / 255
        def transform(prefix):
            sx, sy = p[prefix + "UVScale"]
            x, y = p[prefix + "UVOffset"]
            if uv is None:
                return sx, sy, x, y
            w, h, u, v = uv
            return sx * w, sy * h, x * w + u, y * h + v

        generated = dict(Opacity=(opacity,), ColorParam=base, BaseColorBlend=(base[3],),
                         EmissiveColorParam=emission, EmissiveBlend=(emission[3],),
                         NormalBlend=(p["NormalMod"],), EmissiveIntensity=(p["EmissiveIntensity"],),
                         AlphaMaskRange_Min=(mask[0],), AlphaMaskRange_Max=(mask[1],), UVTransform=transform(""),
                         UVTransform_Normal=transform("Normal"),
                         PtDecalTimer=(record["frame"] / 60.,))
        return {k: v for k, v in generated.items() if self.sizes.get(k) == len(v)} | self.fixed

    def project(self, record, point, scale):
        p = self.properties
        transform = np.array(owner(record, point, not p.get("SetParticleTransform", True))).reshape(4, 4)
        dimensions = np.asarray(record["size"]) * record["sizeScalar"]
        if record["useSizeMultiplier"]:
            dimensions *= record["sizeMultiplier"]
        if not p.get("SetParticleTransform", True):
            dimensions.fill(1.)
        basis = self.axes @ (dimensions[:, None] * transform[:3, :3])
        transform[:3, :3] = (self.extent * scale)[:, None] * basis
        if not np.isfinite(transform).all() or abs(np.linalg.det(transform[:3, :3])) < 1.e-14:
            return None
        if self.ground is not None and not p.get("NoUseSearchTerrain") and abs(basis[1, 1]) > 1.e-6:
            offset = (point[1] - self.ground) / basis[1, 1]
            if 0 <= offset * np.linalg.norm(basis[1]) <= p.get("SearchTerrainDistance", 1.):
                transform[3, :3] -= offset * basis[1]
        return tuple(transform.ravel().tolist())

    def update(self, run):
        self.rows.clear()
        emitter = run.emitter
        if not emitter.drawn:
            self.origins.clear()
            return
        engine, p = emitter.motion.engine, self.properties
        for slot, particle in enumerate(emitter.particles):
            if not particle.alive:
                self.origins.pop(slot, None)
                continue
            record = engine.record(slot)
            previous = self.origins.get(slot)
            if previous is None or previous[0] != particle.serial or record["start"]:
                size, radius = p.get("ScaleXYZ", (1., 0.))
                # Isolate the estimate from the EFX stream and retain it through motion.
                random = Generator.salted(137, emitter.seeds, particle.serial)
                scale = size + radius * (2 * random.next() * UNIT - 1)
                previous = particle.serial, scale, None
            serial, scale, matrix = previous
            if matrix is None or p.get("FollowEffect") == 1:
                point = np.frombuffer(engine.world([slot]), np.float32)
                matrix = self.project(record, point, scale)
                self.origins[slot] = serial, scale, matrix
            if matrix is None:
                continue
            uv = uv_rect(emitter.sequence, slot) if p.get("EnableUVRect") else None
            self.rows[slot] = Projection(run.track.top_index, self.asset, self.priority, slot,
                                         matrix, self.values(record, particle, uv), self.textures, scale, self.item)


def projector(item, emitter, resolve, ground, index):
    if (not item or item.get("className") != SCRIPT or not item.get("enableUpdateParticle") or
            emitter.motion is None or emitter.gpu is not None):
        return None

    def note(reason):
        emitter.approximations.append("EffectDecal_V2: " + reason)

    props = property_values(item["properties"])
    path = props.get("DecalPrefab")
    if not path:
        note("no prefab")
        return None
    asset = resolve(path)
    if isinstance(asset, str):
        note(asset)
        return None
    try:
        return Projector(asset, props, ground, note, index)
    except ValueError as error:
        note(str(error))
        return None


def bounds(frames):
    for frame in frames:
        if frame:
            worlds = np.asarray([d.matrix for d in frame]).reshape(-1, 4, 4)
            spread = np.abs(worlds[:, :3, :3]).sum(axis=1)
            center = worlds[:, 3, :3]
            yield np.stack(((center - spread).min(axis=0), (center + spread).max(axis=0)))
