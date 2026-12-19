"""Optional repeatable free-slot selection around the Wilds EmitCS_Phase1 dispatch."""
from __future__ import annotations

import functools
import struct

lazy from file_handlers.mmtr.material_preview import RANGE_CBV, RANGE_SRV, RANGE_UAV, SHADER_VISIBILITY
lazy from file_handlers.mmtr.resident import BUFFER, UNORDERED_ACCESS
lazy from file_handlers.sdf.hlsl import compile_hlsl_source


# In free-slot mode each eligible thread clears the state (except bit 18),
# increments EmitterInstances.found, and only emits if the old count is
# below requested. Which free slots win depends on GPU scheduling. One
# group can scan the same dispatch range in order with no CPU readback.
# Temporarily park only the *excess* free slots, then reproduce the skipped
# clears and counter increments before running the next original shader.
_SOURCE = """
// Emitter constants, Wilds 5571972: requested particle count at +236.
cbuffer Emitter : register(b0) { uint4 header[14]; uint3 tail; uint requested; };
ByteAddressBuffer groups : register(t0);
RWByteAddressBuffer state : register(u0);
RWByteAddressBuffer saved : register(u1);
struct Instance { uint capacity; uint found; uint unused[9]; };
RWStructuredBuffer<Instance> instances : register(u2);
groupshared uint bits[2];

[numthreads(64,1,1)]
void selectFree(uint lane : SV_GroupIndex)
{
    uint capacity = instances[0].capacity;
    uint aligned = (capacity + 63) & ~63u;
    uint limit = groups.Load(0) * 64;
    uint used = 0;
    uint bit = 1u << (lane & 31);
    for (uint start = 0; start < limit; start += 64) {
        uint slot = start + lane;
        uint at = aligned * 28 + slot * 4;
        uint status = state.Load(at);
        bool available = slot < capacity && (status & 519u) == 0;
        if (lane < 2)
            bits[lane] = 0;
        GroupMemoryBarrierWithGroupSync();
        if (available)
            InterlockedOr(bits[lane / 32], bit);
        GroupMemoryBarrierWithGroupSync();
        uint lower = bits[0], upper = bits[1];
        uint rank = used + (lane < 32 ? countbits(lower & (bit - 1)) :
                          countbits(lower) + countbits(upper & (bit - 1)));
        bool park = available && rank >= requested;
        saved.Store(slot * 4, park ? (status & 0x40000u) : 0xffffffffu);
        if (park)
            state.Store(at, 512u);
        used += countbits(lower) + countbits(upper);
        GroupMemoryBarrierWithGroupSync();
    }
}

[numthreads(64,1,1)]
void releaseFree(uint slot : SV_DispatchThreadID)
{
    uint status = saved.Load(slot * 4);
    if (status == 0xffffffffu)
        return;
    uint aligned = (instances[0].capacity + 63) & ~63u;
    state.Store(aligned * 28 + slot * 4, status);
    InterlockedAdd(instances[0].found, 1);
}
"""


@functools.cache
def _shader(entry: str) -> bytes:
    return bytes(compile_hlsl_source(_SOURCE, entry_point=entry, target="cs_5_0"))


def eligible(constants: bytes, capacity: int) -> bool:
    # A full burst has no competition. Ring and try-all modes use different
    # predicates, and must retain the game's dispatch semantics.
    count, flags = struct.unpack_from("<II", constants, 236)
    head = struct.unpack_from("<i", constants, 272)[0]
    return 0 < count < capacity and head < 0 and not flags & (1 << 28)


def selection_steps(run, emitter: int) -> tuple[int, int]:
    """Use one scratch word per slot, shared by all ticks of this Run and released with its buffers."""
    buffers, scene = run.buffers, run.scene
    if "FreeSlotScratch" not in buffers:
        buffers["FreeSlotScratch"] = scene.buffer(bytes(run.aligned * 4), UNORDERED_ACCESS, 0)
    seen, args = SHADER_VISIBILITY["compute"], buffers["UpdateIndirectArgs"]
    tables = [(RANGE_UAV, index, 0, 1, BUFFER, seen, ((0, 0, stride, buffers[name]),))
              for index, (stride, name) in enumerate(((0, "ParticleStructures"), (0, "FreeSlotScratch"),
                                                      (44, "EmitterInstances")))]
    extra = [(RANGE_SRV, 0, 0, 1, BUFFER, seen, ((0, 0, 0, args),)),
             (RANGE_CBV, 0, 0, 1, 0, seen, ((0, emitter),))]
    select = scene.dispatch({"compute_shader": _shader("selectFree"), "tables": tables + extra, "heap": [],
                             "groups": (1, 1, 1)})
    release = scene.dispatch({"compute_shader": _shader("releaseFree"), "tables": tables, "heap": [],
                              "indirect": (args, 0)})
    return select, release
