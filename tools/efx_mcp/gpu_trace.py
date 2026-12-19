"""Inspect the exact ItemBuffer input and post-update GPU slot blocks from the same Stage run."""
from __future__ import annotations

import numpy as np

from .session import AgentError

_INSTANCE = ("maxParticle", "spawnNum", "segmentNum", "constantBufferSize", "randSeed0", "randSeed1",
             "totalSpawnNum", "particleBinaryHead", "spawnFinishedNum", "successNum", "activeIdxMax")
_CLOUD = "PointCloudEmitter"
_LIFE = ("unset", "appear", "endless", "keep", "hold", "late", "vanish", "dead")
# ParticleStructures offsets in the Wilds compute programs, with each field
# stored as a separate array. A float3 can be inside a float4 array.
_FIELDS = {
    "color": (12, 4), "position": (16, 12), "velocity": (32, 16), "colorRate": (48, 12),
    "colorRange": (60, 4), "size": (144, 12), "sizeScalar": (156, 4),
    "prevPosition": (176, 12), "prevGlobal": (192, 12), "seconds": (216, 4), "frame": (220, 4),
    "transformX": (240, 16), "transformY": (256, 16), "transformZ": (272, 16),
}
_DEFAULT = ("position", "velocity", "frame", "color", "size", "sizeScalar")
_AUX = {"alpha": (312, 4), "cell": (128, 8), "blend": (384, 12), "scroll": (136, 8)}


def words(data):
    raw = np.frombuffer(data, "<u4", len(data) // 4)
    values = dict(u32=raw.tolist(), f32=raw.view("<f4").tolist())
    if len(data) % 4:
        values["tail"] = list(data[raw.nbytes:])
    return values


def validate_fields(fields):
    if fields is not None and (unknown := set(fields) - _FIELDS.keys() - {"*"}):
        raise AgentError(f"unknown GPU record fields {sorted(unknown)}, available: {list(_FIELDS)}")


_PAIR_BUFFERS = ("gTreeSystem", "gPairTreeCounter", "gSpheres", "gFeedbacks")


def pair_summary(data, at, capacity, limit, stable):
    # Commit uses a compact counter, independent of slot allocation order.
    grid, _, directed, entries, _, count = np.frombuffer(data, "<u4", 6, at).tolist()
    at += 24
    counts = np.frombuffer(data, "<u4", capacity, at)[:count]
    at += capacity * 4
    spheres = np.frombuffer(data, "<f4", capacity * 5, at).reshape(-1, 5)
    at += capacity * 20
    feedback = np.frombuffer(data, "<f4", capacity * 6, at).reshape(-1, 6)
    contacts = np.flatnonzero(counts)
    if stable:
        slots = np.frombuffer(data, "<u4", capacity, at + capacity * 24)
        contacts = contacts[slots[contacts].argsort()]
    samples = []
    for i in contacts[:limit].tolist():
        angular = feedback[i, 3:].copy()
        # Simulation writes the presence of neighbours to the low bit of angular Y.
        angular.view("<u4")[1] &= 0xfffffffe
        key = dict(slot=int(slots[i])) if stable else dict(compact_index=i)
        samples.append(key | dict(neighbors=int(counts[i]), center=spheres[i, :3].tolist(),
                                  radius=float(spheres[i, 3]), velocity=feedback[i, :3].tolist(),
                                  angular_velocity=angular.tolist()))
    zero_radius = int(np.count_nonzero(spheres[:count, 3] == 0))
    return dict(active=count, in_grid=grid, zero_radius=zero_radius, directed=directed, entries=entries, involved=len(contacts),
                max_neighbors=int(counts.max(initial=0)), samples=samples)


class ItemTrace:
    def __init__(self, emitter, names, readbacks, fields, limit=8):
        items, self.device = emitter.item_buffer, emitter.device
        self.limit = limit
        self.frames, self.readbacks = {}, readbacks
        if fields is None:
            fields = _DEFAULT
        self.fields = {k: v for k, v in _FIELDS.items() if k in fields or "*" in fields}
        if "Life" in items.offsets:
            self.fields["alpha"] = _AUX["alpha"]
        if "UVSequence" in items.fields:
            self.fields["cell"] = _AUX["cell"]
            if items.fields["UVSequence"]["textureBlend"]:
                self.fields["blend"] = _AUX["blend"]
        if "UVScroll" in items.fields:
            self.fields["scroll"] = _AUX["scroll"]
        self.explicit = bool(names)
        self.item = {k: v for k, v in items.offsets.items() if "*" in names or k in names}
        slot = items.particle_ranges()
        self.slot = {name: (at * self.device.capacity, stride) for name, (at, stride) in slot.items()
                     if name in self.item or name in (_CLOUD, "Life")}
        self.layout = dict(available=list(items.offsets), unmatched=sorted(set(names) - items.offsets.keys() - {"*"}),
                           structures={k: dict(offset=a * self.device.aligned, stride=b)
                                       for k, (a, b) in self.fields.items()},
                           items={k: dict(id=items.rules["layout"][k][0], item_offset=start, item_bytes=size,
                                          slot_offset=self.slot[k][0] if k in self.slot else None,
                                          slot_stride=self.slot[k][1] if k in self.slot else 0)
                                  for k, (start, size) in self.item.items()})

    def request(self, tick, frame=None):
        if tick is None or tick in self.frames:
            return
        dev = self.device
        inputs = dev.inputs[tick][0]
        frame = self.frames[tick] = {} if frame is None else frame
        ranges = []
        if self.explicit:
            frame["gpu_items"] = {name: words(inputs[start:start + size]) for name, (start, size) in self.item.items()}
            ranges.append(("EmitterInstances", 0, 4 * len(_INSTANCE)))
        # EmitCS addresses an item's array with maxParticle. ParticleStructures
        # instead uses cbParticleLength (padded to a multiple of the group size).
        ranges.extend(("GpuParticleBuffer", start, stride * dev.capacity) for start, stride in self.slot.values())
        ranges.extend(("ParticleStructures", start * dev.aligned, stride * dev.capacity)
                      for start, stride in self.fields.values())
        if dev.pairs is not None:
            ranges.extend((k, 0, dev.pairs.sizes[k]) for k in _PAIR_BUFFERS)
            if dev.pairs.stable:
                ranges.append(("PairSlots", 0, dev.pairs.sizes["PairSlots"]))
        if ranges:
            dev.read_ranges(ranges, lambda data: self.receive(tick, data))

    def receive(self, tick, data):
        at = 0
        if self.explicit:
            raw = np.frombuffer(data, "<u4", len(_INSTANCE))
            values = dict(zip(_INSTANCE, raw.tolist()))
            self.frames[tick]["gpu_emitter"] = values
            at += raw.nbytes
            if values["particleBinaryHead"] or values["maxParticle"] != self.device.capacity:
                self.frames[tick]["gpu_unavailable"] = "unexpected particle buffer base or slot count"
                return
        particles = [row for row in self.readbacks[tick][1] if row["alive"]]
        for name, (_, stride) in self.slot.items():
            for row in particles:
                start = at + row["slot"] * stride
                raw = data[start:start + stride]
                if name == _CLOUD:
                    index = int.from_bytes(raw[:4], "little")
                    if index != 0xffffffff:
                        row["point_index"] = index
                if name == "Life" and stride >= 4:
                    value = int.from_bytes(raw[:4], "little")
                    stage = value >> 28
                    row["life"] = dict(state=stage, stage=_LIFE[stage] if stage < len(_LIFE) else "unknown",
                                       remaining=value & 0x3fff, total=(value >> 14) & 0x3fff)
                if name in self.item:
                    row.setdefault("gpu", {})[name] = words(raw)
            at += stride * self.device.capacity
        for name, (_, stride) in self.fields.items():
            for row in particles:
                start = at + row["slot"] * stride
                raw = data[start:start + stride]
                floats = np.frombuffer(raw, "<f4")
                if name == "alpha":
                    # EmitCS writes packed RGBA. UpdateCS alone writes the
                    # life factor at +312, so the birth tick has no value yet.
                    if not row["state"] & 4:
                        row.setdefault("life", {})["alpha"] = float(floats[0])
                elif name == "blend":
                    row.setdefault("uv", {}).update(previous_cell=floats[:2].tolist(), blend=float(floats[2]))
                elif name in ("cell", "scroll"):
                    row.setdefault("uv", {})[name] = floats.tolist()
                else:
                    record = row.setdefault("record", {})
                    if name in ("color", "colorRange"):
                        record[name] = list(raw)
                    elif name in ("colorRate", "seconds", "frame", "sizeScalar"):
                        record[name] = float(floats[0])
                    elif name == "velocity":
                        record[name] = floats[:3].tolist()
                    else:
                        record[name] = floats.tolist()
            at += stride * self.device.capacity
        if self.device.pairs is not None:
            self.frames[tick]["vortexel_pairs"] = pair_summary(data, at, self.device.capacity, self.limit,
                                                               self.device.pairs.stable)
