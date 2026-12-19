"""Wilds PtCollisionInfluence material groups for a uniform preview surface."""
from __future__ import annotations

import math
import struct

from ..schema import murmur3_hash

# Group strings in Art/VFX/collision.fxct.4 and all four stage variants.
# Do not use the order as a material ID. Each emitter carries its own table.
GROUPS = ("Soil", "Wood", "Ivy", "Rock", "Leaf", "Sand", "Mud", "Dust", "Water", "MuddyWater",
          "Snow", "Ice", "Soil_Wet", "Wood_Wet", "Rock_Wet", "Sand_Wet", "Lava", "Oil", "Rock_Dragon", "Web")
HASHES = {name: murmur3_hash(name.encode("utf-16le")) for name in GROUPS}
NAMES = {key: name for name, key in HASHES.items()}
ITEM = "PtCollisionInfluence"


def material(value):
    if value is None:
        return None
    if isinstance(value, str):
        if value in HASHES:
            return HASHES[value]
        if len(value) == 9 and value.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in value[1:]):
            return int(value[1:], 16)
    raise ValueError("collision_material needs a group name (" + ", ".join(GROUPS) + ") or #xxxxxxxx")


def choices(fields):
    return [NAMES.get(row["groupNameHash"], f"#{row['groupNameHash']:08x}")
            for row in fields.get("influenceInfos") or ()]


def binding(fields, name):
    key = material(name)
    if key is None or fields.get("useCollisionFilter") or fields.get("layerHash") or fields.get("maskHash"):
        return None
    row = next((r for r in fields.get("influenceInfos") or () if r["groupNameHash"] == key), None)
    if row is None:
        return None
    coefficients = tuple(row[key] for key in ("rotationCoef", "velocityCoef", "gravityCoef"))
    if not all(map(math.isfinite, coefficients)):
        return None
    return dict(group=name, groupNameHash=key, rotation=coefficients[0], velocity=coefficients[1],
                gravity=coefficients[2], sphere=bool(fields["useSphereCollision"]),
                sync_radius=bool(fields["useSyncPtCollisionRadius"]))


def extras(fields, selected):
    def pair(name):
        return fields[name + ".s"], fields[name + ".r"]

    return dict(influence=tuple(selected[k] for k in ("rotation", "velocity", "gravity")),
                influence_sphere=(selected["sphere"],), influence_sync=(selected["sync_radius"],),
                influence_radius=pair("radius"), influence_start=pair("startIntervalFrame"),
                influence_interval=pair("intervalFrame"))


def contact(motion, slot):
    words = motion.engine.held(slot, motion.keys.index("PtCollision"))
    hits, pending, *values = words[6:]
    radius, frame, x, y, z = struct.unpack("<5f", struct.pack("<5I", *values))
    return dict(hits=hits, pending=bool(pending), radius=radius,
                last_frame=frame if hits else None, point=(x, y, z) if hits else None)
