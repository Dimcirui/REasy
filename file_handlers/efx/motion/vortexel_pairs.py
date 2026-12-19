"""An emitter-local Wilds sphere tree and rigid particle feedback."""
from __future__ import annotations

import functools
import struct

lazy from file_handlers.mmtr.material_preview import RANGE_CBV, RANGE_SRV, RANGE_UAV, SHADER_VISIBILITY
lazy from file_handlers.mmtr.resident import BUFFER, UNORDERED_ACCESS
lazy from file_handlers.sdf.hlsl import compile_hlsl_source

BASE = "natives/stm/systems/shader/vfx/vortexel/"
TREE = BASE + "spheretree/vortexelspheretree.sdf.250206176"
PHYSICS = BASE + "physics/vortexelphysics.sdf.250206176"
STRIDES = {"gSpheres": 20, "gSpheresUAV": 20, "gFeedbacks": 24, "gFeedbacksUAV": 24}
MAX_PARTICLES = 512


_ORDER = """
cbuffer Constants : register(b0) { uint capacity; uint flags; uint ids; };
ByteAddressBuffer state : register(t0);
ByteAddressBuffer particles : register(t1);
ByteAddressBuffer heads : register(t2);
ByteAddressBuffer counts : register(t3);
RWByteAddressBuffer pairs : register(u0);
RWByteAddressBuffer slots : register(u1);
groupshared uint compact[512];

// Commit writes each live particle's compact ID to the last word of
// PtVortexelPhysics. Feedback clears it. Sort each neighbour list in
// between, without disturbing either the IDs or the set of pairs.
[numthreads(64,1,1)]
void orderPairs(uint slot : SV_DispatchThreadID, uint lane : SV_GroupIndex)
{
    for (uint i = lane; i < capacity; i += 64)
        compact[i] = (state.Load(flags + i * 4) & 1u) ? particles.Load(ids + i * 4) : 0xffffffffu;
    GroupMemoryBarrierWithGroupSync();
    if (slot >= capacity)
        return;
    uint self = compact[slot];
    if (self >= capacity)
        return;
    slots.Store(self * 4, slot);
    uint count = counts.Load(self * 4);
    if (count < 2)
        return;
    uint start = heads.Load(self * 4);
    uint mask[16];
    [unroll] for (uint k = 0; k < 16; ++k)
        mask[k] = 0;
    for (uint j = 0; j < count; ++j) {
        uint id = pairs.Load((start + j) * 4);
        mask[id >> 5] |= 1u << (id & 31);
    }
    for (uint other = 0; other < capacity; ++other) {
        uint id = compact[other];
        if (id < capacity && (mask[(id >> 5) & 15] & (1u << (id & 31))))
            pairs.Store(start++ * 4, id);
    }
}
"""


@functools.cache
def _shader():
    return bytes(compile_hlsl_source(_ORDER, entry_point="orderPairs", target="cs_5_0"))


class Pairs:
    def __init__(self, scene, capacity, pack, shape, offset):
        self.commit = "CommitVortexelPhysicsWith" + shape
        self.pack, self.capacity = pack, capacity
        self.groups = ((capacity + 63) // 64, 1, 1)
        pairs = capacity * (capacity - 1)
        # Count all directed pairs in one cell. The real narrow phase loads
        # the 44-byte packed PhysicsParameters of each participant.
        span = 32768.
        tree = struct.pack("<4f3fI8I", -span, -span, -span, span * 2, span, span, span, 0,
                           1, 1, 1, 0, pairs, 0, 0, 0)
        settings = struct.pack("<IfII", capacity, 1., capacity - 1, 0)
        self.sizes = {
            "gPhysicsSystem": 16, "gSpheres": 20 * capacity, "gPhysicsParameters": 44 * capacity,
            "gTreeSystem": 24, "gSphereRecorder": 4 * capacity, "gTreeCounter": 4, "gTreeIndex": 4,
            "gTreeNode": 16 * capacity, "gCollisionPair": 8 * pairs, "gPairTreeHead": 4 * capacity,
            "gPairTreeCounter": 4 * capacity, "gPairTree": 4 * pairs, "gFeedbacks": 24 * capacity,
            "gIndirectArgs": 80}
        self.stable = offset is not None
        if self.stable:
            self.sizes["PairSlots"] = 4 * capacity
        buffers = {key: scene.buffer(bytes(size), UNORDERED_ACCESS, 0) for key, size in self.sizes.items()}
        self.buffers = buffers | {key + "UAV": value for key, value in buffers.items()}
        self.buffers["cbVortexelPhysics"] = scene.buffer(settings, 0, 1)
        self.buffers["cbVortexelSphereTree"] = scene.buffer(tree, 0, 0)
        self.buffers["PairZero"] = scene.buffer(bytes(max(24, 4 * capacity)), 0, 0)
        if self.stable:
            info = struct.pack("<4I", capacity, self.groups[0] * 64 * 28, (offset + 24) * capacity, 0)
            self.buffers["PairOrder"] = scene.buffer(info, 0, 1)

    def ordered(self, run, bound):
        seen = SHADER_VISIBILITY["compute"]
        tables = [(RANGE_CBV, 0, 0, 1, 0, seen, ((0, bound["PairOrder"]),))]
        for kind, names in ((RANGE_SRV, ("ParticleStructures", "GpuParticleBuffer", "gPairTreeHead", "gPairTreeCounter")),
                            (RANGE_UAV, ("gPairTree", "PairSlots"))):
            tables.extend((kind, index, 0, 1, BUFFER, seen, ((0, 0, 0, bound[name]),))
                          for index, name in enumerate(names))
        return run.scene.dispatch({"compute_shader": _shader(), "tables": tables, "heap": [], "groups": self.groups})

    def update(self, run, base):
        bound = base | self.buffers
        copy = run.scene.copy_bytes
        for name in ("gPhysicsSystem", "gTreeSystem", "gTreeCounter", "gPairTreeCounter"):
            run.steps.append(copy(bound[name], 0, bound["PairZero"], 0, self.sizes[name]))
        run.dispatch(self.commit, bound, self.groups, self.pack)
        # The commit compacts active particles into gSpheres. Keep the active
        # count on the GPU across the tree stages and Simulation.
        for name, offset in (("cbVortexelSphereTree", 28), ("gTreeSystem", 20)):
            run.steps.append(copy(bound[name], offset, bound["gPhysicsSystem"], 0, 4))
        for stage, groups in (("CountupToGrid", self.groups), ("AllocateNode", (1, 1, 1)),
                              ("InsertToGrid", self.groups), ("IntersectionDualWithPairTreeBySingleThread", self.groups),
                              ("SetupPairIndirectArgs", (1, 1, 1))):
            run.dispatch("VortexelSphereTree_" + stage, bound, groups, TREE)
        run.dispatch("VortexelSphereTree_BuildPairTree", bound, pack=TREE, indirect=(bound["gIndirectArgs"], 64))
        if self.stable:
            run.steps.append(self.ordered(run, bound))
        run.dispatch("Simulation", bound, self.groups, PHYSICS)
        run.dispatch("FeedbackVortexelPhysics", bound, self.groups, self.pack)
