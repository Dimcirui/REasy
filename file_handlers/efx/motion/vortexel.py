"""Wilds Vortexel item records and the preview's static, planar collision volume."""

from __future__ import annotations

import functools
import math
import struct

SHAPES = ("Sphere", "Box", "Card", "Tetrahedron", "Capsule")
RIGID, SIMPLE, SNAP = "PtVortexelPhysics", "PtVortexelPhysicsSimple", "PtVortexelSnap"
WRITERS = {
    RIGID: {"size": 52, "fields": [
        [0, "half2", "bounceRate.s", "bounceRate.r"], [4, "half2", "friction.s", "friction.r"],
        [8, "half2", "size.x", "size.y"], [12, "half2", "size.z", "massDensity"],
        [16, "half2", "penaltyKinetic", "momentBias"],
        *[[20 + i * 4, "half2", name + ".s", name + ".r"] for i, name in enumerate((
            "rotationX", "rotationY", "rotationZ", "initAngularVelocityX", "initAngularVelocityY",
            "initAngularVelocityZ", "angularVelocityCoef"))],
        [48, "bit", "ignoreScale", 0], [48, "bit", "wakeupOverReaction", 1], [48, "bit", "markHitParticle", 2],
        [48, "bit", "hitToFollowVectorField", 3], [48, "bit", "reverseRandom", 4],
        [48, "bit", "collideBrickTree", 5], [48, "field", "collisionGroupMask", 6, 15]]},
    SIMPLE: {"size": 16, "fields": [
        [0, "half2", "horizontalBounceRate.s", "horizontalBounceRate.r"],
        [4, "half2", "verticalBounceRate.s", "verticalBounceRate.r"], [8, "f32", "radius"],
        [12, "bit", "ignoreScale", 0], [12, "bit", "hitToVanish", 1], [12, "bit", "hitToKill", 2],
        [12, "bit", "hitToFreeze", 3], [12, "bit", "markHitParticle", 4],
        [12, "bit", "hitToFollowVectorField", 5], [12, "bit", "collideBrickTree", 6],
        [12, "field", "collisionGroupMask", 7, 15]]},
    SNAP: {"size": 20, "fields": [
        [0, "bit", "ignoreScale", 0], [0, "field", "rayDirection", 1, 7], [0, "field", "failedTo", 4, 7],
        [0, "bit", "finishAngle", 7], [0, "bit", "collideBrickTree", 8], [0, "field", "collisionGroupMask", 9, 15],
        [4, "half2", "rayDistance", "rayStartOffset"], [8, "half2", "rayHitOffset", "@zero"],
        [12, "half2", "@octX", "@octY"], [16, "half2", "@cosMin", "@cosMax"]]},
}


def register(rules: dict) -> None:
    device = rules["device"]
    pack = device["fields"]["VectorField"]["pack"]
    for name, writer in WRITERS.items():
        rules["writers"][name] = writer
        device["unbuilt"].remove(name)
        device["coprocessors"][name] = {
            "pack": pack.replace("/coprocess.", "/vortexelsnapcoprocess.") if name == SNAP else pack,
            "vortexel": True}
    device["snap"] = SNAP
    device["vortexel_ranges"] = [(RIGID, "shape", len(SHAPES)), (SNAP, "axis", 6), (SNAP, "snapTiming", 2),
                                 (SNAP, "rayDirection", 3), (SNAP, "failedTo", 3)]


def programs(name: str, items: dict) -> tuple[str | None, str | None]:
    fields = items[name]
    if name == SIMPLE:
        update = "UpdateVortexelPhysicsSimple"
        if fields["hitToOrientNormal"]:
            update += "OrientNormal"
        if fields["enableCCD"]:
            update += "WithCCD"
        return "EmitVortexelPhysicsSimple", update
    if name == RIGID:
        shape = SHAPES[fields["shape"]]
        return "EmitVortexelPhysics", "UpdateVortexelPhysicsWith" + shape + ("Rotate" if fields["feedbackRotate"] else "")
    suffix = "VortexelSnap"
    if fields["hitToOrientNormal"]:
        suffix += "OrientNormal"
        if RIGID in items and (shape := SHAPES[items[RIGID]["shape"]]) in ("Box", "Tetrahedron", "Card"):
            suffix += shape
    return (None, "Update" + suffix) if fields["snapTiming"] else ("Emit" + suffix, None)


def snap_values(fields: dict, final) -> dict:
    axis = fields["axis"]
    at, sign = axis % 3, 1.0 if axis < 3 else -1.0
    if fields["ignoreRotateAxis"]:
        x, y, z = (sign if i == at else 0.0 for i in range(3))
    else:
        x, y, z = (sign * float(final[at * 4 + i]) for i in range(3))
    length = abs(x) + abs(y) + abs(z)
    if length > 0:
        x, y = x / length, y / length
        if z < 0:
            x, y = math.copysign(1 - abs(y), x), math.copysign(1 - abs(x), y)
    return {"@octX": x, "@octY": y, "@zero": 0.0,
            "@cosMin": math.cos(fields["finishAngleMin"]), "@cosMax": math.cos(fields["finishAngleMax"])}


# UpdateVortexelPhysics samples 8 neighbouring voxels. Bricks step by seven voxels,
# sharing the last sample. Reuse the same three bricks in every XZ column.
WIDTH, ROWS, VOXEL = 64, 5, 1.0


@functools.cache
def volume() -> tuple[bytes, bytes]:
    # Voxel bits 7..1 give distance in units of 2 * voxelSize / 127, plus
    # 0.001 m. Bit 0 is set outside. Centre the surface between two samples.
    near = round((0.5 * VOXEL - 0.001) * 127 / (2 * VOXEL))
    far = round((1.5 * VOXEL - 0.001) * 127 / (2 * VOXEL))
    profile = [254, 254, far * 2, near * 2, near * 2 + 1, far * 2 + 1, 255, 255]
    voxels = bytes([254]) * 512 + b"".join(bytes([v]) * 8 for v in profile) * 8 + bytes([255]) * 512
    column = (0,) * (ROWS // 2) + (1,) + (2,) * (ROWS // 2)
    indices = b"".join(struct.pack("<I", brick) * WIDTH for brick in column) * WIDTH
    return indices, voxels


def bindings(resident, height: float | None) -> dict:
    tree, voxels = volume()
    # No ground means an empty tree, with a valid voxel size for radius clamping.
    width = 0 if height is None else WIDTH
    half, rise = 3.5 * VOXEL * width, 3.5 * VOXEL * ROWS
    y = height or 0.0
    constants = struct.pack("<4f3fI4I8i", -half, y - rise, -half, VOXEL, half, y + rise, half, 3,
                            width, ROWS, width, 0, 0, 0, 0, 0, width * 7 - 1, ROWS * 7 - 1, width * 7 - 1, 0)
    # There are no dynamic primitives or inter-particle pairs on this stage.
    empty = resident.buffer(bytes(16))
    return {"cbVortexel": resident.buffer(constants, 1),
            "cbVortexelPhysics": resident.buffer(struct.pack("<If2I", 0, VOXEL, 0, 0), 1),
            "cbVortexelItemTree": resident.buffer(struct.pack("<4f32x", 0, 0, 0, VOXEL), 1),
            "gBrickTree": resident.buffer(tree), "gVoxels": resident.buffer(voxels),
            "gIsOccludedNeighbor": resident.buffer(b"\xff" * (64 * 3)),
            "gDynamicPrimitives": empty, "gDynamicPrimitiveParams": empty,
            "gItemTreeCounter": empty, "gItemTreeIndex": empty, "gItemTreeNode": empty}
