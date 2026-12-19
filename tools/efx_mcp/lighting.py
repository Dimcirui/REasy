"""Read lighting at the renderer, after the Stage dispatches the lighting passes."""
from __future__ import annotations

import struct

import numpy as np

from .session import plain


class LightingProbe:
    def __init__(self, frames, limit):
        self.limit = limit
        self.results = {frame: {} for frame in frames}

    def at(self, frame):
        held = self.results.get(frame, {})
        return plain([held[key] for key in sorted(held)], None)

    def _save(self, frame, family, draw, count, rows, ordinal=0, **details):
        key = (family, draw.top_index, draw.track, str(draw.program), ordinal)
        self.results[frame][key] = dict(family=family, emitter=draw.top_index, track=draw.track,
                                        program=draw.program, count=count, records=rows, **details)

    def atlas(self, atlas, number, frame, current):
        from file_handlers.mesh.scene_effect_atlas import RECORD, rectangle
        if frame not in self.results:
            return
        selected = [(kind, draw, atlas.phase.atlas_starts[kind]) for kind, draw in current
                    if kind.number == number and atlas.applies(kind)]
        if not selected:
            return
        reads = {}

        def receive(which, data):
            reads[which] = data
            if len(reads) != 2:
                return
            indices = np.frombuffer(reads["indices"], "<u4")
            pixels = np.frombuffer(reads["image"], "<f2").reshape(*atlas.size[::-1], 4)
            for kind, draw, first in selected:
                count, rows = len(draw.atlas_records) // RECORD, []
                words = indices[first:first + count]
                levels = np.bincount(words[words != 0xffffffff] >> 30, minlength=4).tolist()
                for i in range(min(count, self.limit)):
                    pos = i * RECORD
                    word = int(indices[first + i])
                    box = rectangle(word, atlas.div)
                    entry = dict(index=i, position=struct.unpack_from("<3f", draw.atlas_records, pos),
                                 size=struct.unpack_from("<2f", draw.atlas_records, pos + 16),
                                 offset=struct.unpack_from("<3f", draw.atlas_records, pos + 32),
                                 allocated=box is not None)
                    if draw.stride:
                        flags = struct.unpack_from("<I", draw.atlas_records, pos + 12)[0]
                        entry.update(previous=bool(flags & 256), following=bool(flags & 512))
                        if draw.stride == 36:
                            across, along = struct.unpack_from("<HH", draw.atlas_records, pos + 28)
                            entry.update(left=bool(flags & 1024), right=bool(flags & 2048),
                                         column_stride=across, row_stride=along)
                    if box:
                        x, y, w, h = box
                        area = pixels[y:y + h, x:x + w, :3].astype(np.float32)
                        entry.update(level=word >> 30, rect=box, center=area[h // 2, w // 2].tolist(),
                                     nonzero=int(np.count_nonzero(np.any(area != 0, axis=2))),
                                     mean=area.mean(axis=(0, 1)).tolist(), peak=area.max(axis=(0, 1)).tolist())
                    rows.append(entry)
                self._save(frame, "atlas", draw, count, rows, kind.seen, atlas_program=draw.atlas_program,
                           texture_size=atlas.size, levels=levels, unallocated=count - sum(levels))

        atlas.lit.read_after_frame(atlas.indices, lambda data: receive("indices", data))
        atlas.lit.read_after_frame(atlas.filtered[1], lambda data: receive("image", data))

    def cpu(self, lit, number, gathered, result):
        times, drawn, starts, packed, _ = gathered
        frame = times[number]
        if frame not in self.results:
            return
        # Mesh parts on the same track share the same range of lighting records.
        ranges = {}
        for kind, draw in drawn.items():
            if not draw.lights:
                continue
            if hasattr(kind, "number"):
                if kind.number != number:
                    continue
                key, family = kind, "cpu"
            else:
                if kind[0] != number:
                    continue
                key, family = (number, draw.track), "cpu_mesh"
            ranges[key] = (family, draw, starts[key], len(draw.lights) // 80, getattr(kind, "seen", 0))

        def receive(data):
            for family, draw, first, count, ordinal in ranges.values():
                rows = []
                for i in range(first, first + min(count, self.limit)):
                    rgb = struct.unpack_from("<3fI4f", data, i * 32)
                    rows.append(dict(index=i - first, position=struct.unpack_from("<3f", packed, i * 80),
                                     coefficients=struct.unpack_from("<2e", packed, i * 80 + 76),
                                     diffuse=rgb[:3], in_shadow=rgb[3], fog=rgb[4:]))
                self._save(frame, family, draw, count, rows, ordinal)

        if ranges:
            lit.read_after_frame(result, receive)

    def gpu(self, lit, frame, draw, replay):
        if frame not in self.results:
            return
        ribbon = replay.ribbon is not None

        def receive(data):
            if ribbon:
                # The ribbon kernel skips a 128-byte segment when both endpoint colours are zero.
                words = np.frombuffer(data, "<u4", count=replay.capacity * replay.per * 32).reshape(-1, 32)
                indices = np.flatnonzero(words[:, 3] | words[:, 7])
                rows = []
                for i in indices[:self.limit].tolist():
                    base = i * 128
                    rows.append(dict(segment=i, slot=int(words[i, 25]),
                                     start=struct.unpack_from("<3f", data, base),
                                     end=struct.unpack_from("<3f", data, base + 16),
                                     diffuse_start=struct.unpack_from("<3f", data, base + 64),
                                     diffuse_end=struct.unpack_from("<3f", data, base + 80),
                                     fog=struct.unpack_from("<4f", data, base + 112)))
                self._save(frame, "gpu_ribbon", draw, len(indices), rows)
                return
            # Read the replay's own live mask. GPU slot order may differ from the simulation.
            n, (mask, alive) = replay.aligned, replay.rules["alive"]
            state = np.frombuffer(data, "<u4", replay.capacity, 28 * n)
            indices = np.flatnonzero((state & mask) == alive)
            rows = [dict(slot=i, position=struct.unpack_from("<3f", data, i * 12),
                         diffuse=struct.unpack_from("<3f", data, n * 112 + i * 12),
                         fog=struct.unpack_from("<4f", data, n * 64 + i * 16))
                    for i in indices[:self.limit].tolist()]
            self._save(frame, "gpu_mesh" if replay.mesh is not None else "gpu", draw, len(indices), rows)

        lit.read_after_frame(replay.buffers["RibbonParticleSegments" if ribbon else "ParticleStructures"], receive)
