"""Explicit links between independent Wilds effects sharing a scene."""
from __future__ import annotations

from dataclasses import replace
from typing import NamedTuple

from ..errors import EfxFormatError

SUBSCENE = "Art/VFX/VFX_SubScene_RenderTarget.rtex"


class SourceEffect(NamedTuple):
    label: str
    effect: object


def sources(paths, load, kind):
    for path in paths:
        label, source = path if isinstance(path, SourceEffect) else (path, load(path))
        if source is None:
            raise EfxFormatError(f"cannot load {kind} source {label}")
        yield SourceEffect(label, source)


def wind_sources(paths, load):
    from ..playback.selection import payloads
    for label, source in sources(paths, load, "wind"):
        if source.version != 5571972 or not any(it.type == "VortexelWindEmitter" for _, effect in payloads(source)
                                                for row in effect.emitters for it in row.items):
            raise EfxFormatError(f"wind source {label} needs a Wilds VortexelWindEmitter")
        yield SourceEffect(label, source)


def wind_frames(links):
    frames = {}
    for label, timeline in links:
        for tick, rows in timeline.wind_sources.items():
            frames.setdefault(tick, []).extend(replace(row, source=label) for row in rows)
    return frames


def collider_sources(paths, load):
    from ..playback.selection import payloads
    for label, source in sources(paths, load, "collider"):
        if source.version != 5571972 or not any(it.type == "VortexelCollider" for _, effect in payloads(source)
                                                for row in effect.emitters for it in row.items):
            raise EfxFormatError(f"collider source {label} needs a Wilds VortexelCollider")
        yield SourceEffect(label, source)


def collider_frames(links):
    frames = {}
    for label, timeline in links:
        for tick, rows in timeline.collider_sources.items():
            frames.setdefault(tick, []).extend(replace(row, source=label) for row in rows)
    return frames


def subscenes(paths, load):
    for label, source in sources(paths, load, "subscene"):
        if source.version != 5571972 or not any(it.type == "DrawSubscene" for row in source.emitters
                                                 if row.header.get("root") for it in row.items):
            raise EfxFormatError(f"subscene source {label} needs a Wilds DrawSubscene root")
        for i, row in enumerate(source.emitters):
            if not row.header.get("root") and not any(it.type in ("TypePolygon", "TypeNoDraw") for it in row.items):
                raise EfxFormatError(f"only TypePolygon and TypeNoDraw in subscene source {label} (#{i})")
        yield SourceEffect(label, source)


def subscene_frames(links):
    """Reserve the high word of the render-only track ID for each linked document.
    Keep the original lower bits used to break ties when sorting transparencies.
    """
    frames = []
    for number, (label, timeline) in enumerate(links, 1):
        issues = [f"#{t.index} {reason}" for t in timeline.tracks for reason in (*t.unbuilt, *t.undrawn)]
        if issues:
            raise EfxFormatError(f"cannot draw subscene {label} " + ", ".join(issues))
        for tick, frame in enumerate(timeline.draws):
            if len(frames) <= tick:
                frames.append([])
            for draw in frame:
                if (draw.layer or draw.lights or draw.precalc or draw.prepass or draw.flat or draw.haze
                        or draw.stride or draw.material or draw.fluid):
                    raise EfxFormatError(f"unsupported subscene pass in {label} (#{draw.track})")
                frames[tick].append(replace(draw, layer="subscene", track=number << 32 | draw.track))
    return frames
