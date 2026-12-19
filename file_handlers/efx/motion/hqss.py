"""Wilds high-quality screen-space particle queries against the Stage's static triangle list."""
from __future__ import annotations

import math
import struct

import numpy as np

from file_handlers.mmtr.material_preview import RANGE_SRV
from file_handlers.mmtr.resident import BUFFER, UNORDERED_ACCESS

# The static (type 0) HQSSFetch branch indexes 12-byte XYZ with 16-bit
# indices. Repeat the same sequence for each 65535-vertex block.
TRIANGLES = 65535 // 3
OBJECT_FORMAT = 3  # R32G32B32A32_UINT
QUERY, RESULT = 52, 28


def shader(surface: int) -> str:
    return f"""
void main(float4 position : SV_Position, uint primitive : SV_PrimitiveID,
          out float depth : SV_Target0, out uint2 stencil : SV_Target1, out uint4 object : SV_Target2)
{{
    depth = position.z;
    stencil = uint2(0, {surface << 5}u);
    object = uint4(0u, 16u * (primitive / {TRIANGLES}u), primitive % {TRIANGLES}u, 0u);
}}
"""


def geometry(count: int) -> tuple[bytes, bytes]:
    blocks = max(1, -(-count // TRIANGLES))
    # ObjectID.y is a byte address of [mesh descriptor, first index,
    # first vertex]. HQSSFetch reads the geometry heap handles at +36 and
    # +40 of that descriptor, and the address multipliers at +80.
    base = blocks * 16
    table = bytearray(base + 96)
    for block in range(blocks):
        struct.pack_into("<3I", table, block * 16, base, 0, block * TRIANGLES * 3)
    struct.pack_into("<2I", table, base + 36, 1, 2)
    struct.pack_into("<I", table, base + 80, 2 | (12 << 8))
    words = max(1, min(TRIANGLES, count)) * 3
    indices = np.arange(words, dtype="<u2").tobytes()
    return bytes(table), indices.ljust((len(indices) + 3) & ~3, b"\0")


def bindings(resident, triangles: np.ndarray) -> dict:
    table, indices = geometry(len(triangles) // 3)
    points = np.ascontiguousarray(triangles, np.float32).tobytes() or bytes(36)
    matrix = np.eye(4, dtype=np.float32)[:3].tobytes()
    world = matrix * 2 + struct.pack("<2I", 0xffffffff, 0xffffffff) + bytes(24)
    return {"InstanceWorldInfo": resident.buffer(world),
            "BindlessBuffer": resident.buffer(table),
            "SkinningMatrices": resident.buffer(matrix),
            "Instances": resident.buffer(bytes(80)),
            "@heap": [(RANGE_SRV, BUFFER, (i, 0, 0, resident.buffer(data)))
                      for i, data in enumerate((indices, points), 1)]}


def _normal(x: float, y: float) -> list[float] | None:
    z = 1 - abs(x) - abs(y)
    if z < 0:
        x, y = math.copysign(1 - abs(y), x), math.copysign(1 - abs(x), y)
    length = math.hypot(x, y, z)
    return [v / length for v in (x, y, z)] if math.isfinite(length) and length else None


def report(data, limit: int) -> dict:
    count, = struct.unpack_from("<I", data)
    samples = []
    for i in range(min(count, limit)):
        _, block, face, _, a, b, c, *point = struct.unpack_from("<4I6f", data, 4 + QUERY * i)
        x, y, z, u, v, w, nx, ny = struct.unpack_from("<6f2e", data, 4 + QUERY * limit + RESULT * i)
        row = {"triangle": block // 16 * TRIANGLES + face,
               "query": "weights" if max(a, b, c) > 0 else "position"}
        source = [a, b, c] if row["query"] == "weights" else point
        if all(map(math.isfinite, source)):
            row["input"] = source
        if all(map(math.isfinite, (x, y, z, u, v, w))):
            row.update(position=[x, y, z], weights=[u, v, w], normal=_normal(nx, ny))
        samples.append(row)
    return dict(count=count, samples=samples)


class Fetch:
    def __init__(self, run):
        self.zero = run.scene.buffer(bytes(4), 0, 0)
        self.queries = run.scene.buffer(bytes(4 + QUERY * run.aligned), UNORDERED_ACCESS, 0)
        self.results = run.scene.buffer(bytes(RESULT * run.aligned), UNORDERED_ACCESS, 0)
        self.views = {"gFetchQueryUAV": self.queries, "gFetchQuerySRV": self.queries,
                      "gFetchResultUAV": self.results, "gFetchResultSRV": self.results}
        run.buffers.update(HQSSZero=self.zero, HQSSQueries=self.queries, HQSSResults=self.results)
        self.limit, self.pending, self.history = 0, {}, {}

    def dispatch(self, run, program, bound, pack):
        # Each lane sends at most one query. The fetch kernel bounds itself
        # by the actual counter, avoiding a second indirect argument buffer.
        run.steps.append(run.scene.copy_bytes(self.queries, 0, self.zero, 0, 4))
        views = bound | self.views
        run.dispatch(program, views, pack=pack)
        run.dispatch("HQSSFetch", views, (run.aligned // 64, 1, 1), pack, heap=views["@heap"])
        if self.limit and run.taking:
            # The post program clears the query counter. Capture both arrays
            # before it runs and defer readback until the normal chunk flush.
            a, b = 4 + self.limit * QUERY, self.limit * RESULT
            snapshot = run.scene.buffer(bytes(a + b), 0, 0)
            self.pending[len(run.inputs) - 1] = snapshot
            run.spent.append(snapshot)
            run.steps.append(run.scene.copy_bytes(snapshot, 0, self.queries, 0, a))
            run.steps.append(run.scene.copy_bytes(snapshot, a, self.results, 0, b))
        run.dispatch("Post" + program.removeprefix("Send"), views, pack=pack)
