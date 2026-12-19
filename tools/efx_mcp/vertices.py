"""Optional D3D12 stream output on the original Wilds Stage draw, before rasterization."""
from __future__ import annotations

import functools
import struct

import numpy as np

from .session import plain

_DEFAULT = ("color0", "alphacorrection0", "texcoord0")
_HEADER = 16
# A triangle strip expands into individual triangles on output. Cap the
# data read per draw, independently of the number of records printed.
_VERTICES = 3072
_BUDGET = 64 << 20


@functools.lru_cache(maxsize=96)
def signature(shader):
    from file_handlers.sdf.dxbc import parse_dxbc
    return parse_dxbc(shader).output_signature


def selection(shader, wanted):
    fields, available = [], []
    for output in signature(shader):
        if output.stream or not output.mask:
            continue
        name, index = output.semantic_name, output.semantic_index
        key = name.lower()
        label = name + str(index)
        available.append(label)
        if key != "sv_position" and not ("*" in wanted or key in wanted or label.lower() in wanted):
            continue
        dtype = {"float32": "<f4", "uint32": "<u4", "sint32": "<i4"}.get(output.component_type)
        if dtype is None:
            continue
        count = output.mask.bit_count()
        fields.append((name, index, count, dtype))
    if not any(k.lower() == "sv_position" and size == 4 for k, _, size, _ in fields):
        raise ValueError("no four-component SV_Position in stream zero")
    return fields, available


def summarize(data, fields, limit, size):
    stride = sum(4 * count for _, _, count, _ in fields)
    filled = struct.unpack_from("<I", data)[0]
    if filled > len(data) - _HEADER or filled % stride:
        return dict(unavailable="invalid stream output byte count", bytes=filled)
    count, capacity = filled // stride, (len(data) - _HEADER) // stride
    info = dict(vertices=count, capacity=capacity, at_limit=count + 2 >= capacity, records=[])
    if not count:
        return info
    values, offset = {}, _HEADER
    color = None
    for name, index, n, dtype in fields:
        column = np.ndarray((count, n), dtype, buffer=data, offset=offset, strides=(stride, 4))
        offset += 4 * n
        values[name + str(index)] = column
        if name.lower() == "sv_position" and n == 4:
            clip = column
        if name.lower() == "color" and not index and n == 4 and dtype == "<f4":
            color = column
    w = clip[:, 3]
    finite = np.isfinite(clip).all(axis=1)
    front = finite & (w > 0)
    inside = front & (np.abs(clip[:, 0]) <= w) & (np.abs(clip[:, 1]) <= w) & (clip[:, 2] >= 0) & (clip[:, 2] <= w)
    info.update(finite=int(finite.sum()), positive_w=int(front.sum()), inside=int(inside.sum()))
    if front.any():
        info["w_range"] = [float(w[front].min()), float(w[front].max())]
    if color is not None:
        alpha = color[:, 3]
        # Several Wilds vertex programs send zero-alpha vertices to
        # (+inf,+inf,+inf,+inf), so retain the colour even in that case.
        mask = np.isfinite(alpha)
        info["positive_alpha"] = int((mask & (alpha > 0)).sum())
        info["inside_positive_alpha"] = int((inside & mask & (alpha > 0)).sum())
        if mask.any():
            info["alpha_range"] = [float(alpha[mask].min()), float(alpha[mask].max())]
    # GPU draws can submit the full pool, including inactive slots. Prefer
    # usable positions, keeping the actual output index for every sample.
    chosen = np.flatnonzero(front) if front.any() else np.arange(count)
    for i in chosen[:limit].tolist():
        row = dict(vertex=i, inside=bool(inside[i]), values={k: v[i].tolist() for k, v in values.items()})
        if front[i]:
            x, y = float(clip[i, 0]) / float(w[i]), float(clip[i, 1]) / float(w[i])
            row["pixel"] = [(1 + x) * size[0] / 2, (1 - y) * size[1] / 2]
        info["records"].append(row)
    return info


class VertexProbe:
    def __init__(self, frames, limit, fields):
        import fastmatpreview
        if not getattr(fastmatpreview, "STREAM_OUTPUT", False):
            raise ValueError("vertex_samples requires rebuilding fastmatpreview with stream output")
        self.limit = limit
        self.wanted = set(_DEFAULT if fields is None else (key.lower() for key in fields))
        self.pending, self.remaining = {}, _BUDGET
        self.results = {frame: {} for frame in frames}

    def draw(self, lit, family, job, make):
        from file_handlers.mmtr.material_preview import MaterialPreviewError
        metadata = dict(family=family)
        try:
            shader = job.get("geometry_shader") or job.get("domain_shader") or job["vertex_shader"]
            fields, metadata["available"] = selection(shader, self.wanted)
            stride = sum(4 * count for _, _, count, _ in fields)
            length = _HEADER + _VERTICES * stride
            if length > self.remaining:
                raise ValueError("vertex readback budget reached, narrow the emitter selection")
            self.remaining -= length
            scene = lit.device.scene
            target = scene.buffer(bytes(length), 0, 0)
            clear = scene.copy_bytes(target, 0, lit.device.buffer(bytes(_HEADER)), 0, _HEADER)
            # Component indices in a declaration refer to the semantic, not
            # its packed DXBC register. Each selected semantic starts at 0.
            layout = [(name, index, 0, n) for name, index, n, _ in fields]
            steps = make(job | {"stream_output": (target, layout)})
        except (MaterialPreviewError, ValueError, RuntimeError) as exc:
            # Probe support must not decide whether a normal draw is visible.
            steps = make(job)
            metadata["unavailable"] = str(exc)
            self.pending[id(lit), steps[-1]] = (None, (), metadata)
            return steps
        self.pending[id(lit), clear] = (target, fields, metadata)
        return [clear, *steps]

    def sample(self, lit, frame, draw, steps):
        if frame not in self.results:
            return
        for step in steps:
            held = self.pending.get((id(lit), step))
            if held is None:
                continue
            target, fields, info = held
            row = dict(info, emitter=draw.top_index, track=draw.track, program=draw.program)
            key = (info["family"], draw.top_index, draw.track, str(draw.program), step)
            self.results[frame][key] = row
            if target is not None:
                size = lit.scene.size
                def receive(data, r=row, f=fields, marker=step, identity=key):
                    if marker in lit.scene.submitted_steps:
                        r.update(summarize(data, f, self.limit, size))
                    else:
                        self.results[frame].pop(identity, None)
                lit.read_after_frame(target, receive)

    def at(self, frame):
        rows = self.results.get(frame, {})
        return plain([rows[key] for key in sorted(rows)], None)
