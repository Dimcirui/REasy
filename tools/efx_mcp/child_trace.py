"""Inspect embedded and file-backed action instances in the parent's actual Stage playback."""
from __future__ import annotations

import numpy as np

from .metrics import status
from .session import AgentError


def _gpu(emitter, out, limit, wilds, items):
    # Most child runs are created after prepare(). The same buffer ranges
    # as the normal slot capture are still readable in the frame observer.
    device = emitter.device
    capacity, rules = device.capacity, device.rules
    tick, readbacks = device.shown, {}
    rows = rules["rows"]
    ranges = [("ParticleStructures", device.aligned * offset, capacity * size)
              for offset, size in (rows[key] for key in ("state", "position", "offset"))]

    def receive(data):
        state = np.frombuffer(data, "<u4", capacity)
        at = capacity * rows["state"][1]
        local = np.frombuffer(data, "<f4", 3 * capacity, at).reshape(-1, 3)
        at += capacity * rows["position"][1]
        offset = np.frombuffer(data, "<f4", 3 * capacity, at).reshape(-1, 3)
        mask, alive = rules["alive"]
        live = np.flatnonzero(state & mask == alive)
        particles = [dict(slot=i, alive=True, state=int(state[i]), world=(local[i] + offset[i]).tolist(),
                          position=local[i].tolist(), offset=offset[i].tolist()) for i in live[:limit].tolist()]
        out.update(count=len(live), particles=particles)
        readbacks[tick] = len(live), particles

    device.read_ranges(ranges, receive)
    if wilds:
        from .gpu_trace import ItemTrace
        # The selected slot readback above is queued first on the same device.
        ItemTrace(emitter, items, readbacks, None, limit).request(tick, out)


def _runs(run, path=()):
    for name, launch in (("launcher", "launch"), ("brancher", "branch"), ("collider", "collide"),
                         ("impact", "impact")):
        launcher = getattr(run, name)
        if launcher is None:
            continue
        item = getattr(run.track, launch).item.type
        for pool, instance in enumerate(launcher.pool):
            if not instance.active:
                continue
            link = dict(scope=run.track.group_source, container=run.track.index, item=item, pool=pool,
                        frame=instance.stamp)
            route = (*path, link)
            for play in instance.plays:
                for child in play.runs:
                    yield child, route
                    if child.launchers:
                        yield from _runs(child, route)


def _tracks(track, path=()):
    for launch in track.launches():
        route = (*path, dict(scope=track.group_source, container=track.index, item=launch.item.type))
        for _, tracks, _ in launch.plays:
            for child in tracks:
                yield child, route
                yield from _tracks(child, route)


class ChildTrace:
    def __init__(self, options, limit, wilds):
        if not isinstance(options, dict) or options.keys() - {"scope", "container", "item", "gpu_items"}:
            raise AgentError("children expects an object with optional scope, container, item and gpu_items")
        self.wilds, self.gpu_items = wilds, options.get("gpu_items", [])
        if "gpu_items" in options and (not wilds or not isinstance(self.gpu_items, list)
                                       or not all(isinstance(k, str) for k in self.gpu_items)):
            raise AgentError("children.gpu_items expects a Wilds effect and a list of GPU item types")
        for key in ("scope", "item"):
            if key in options and (not isinstance(options[key], str) or not options[key]):
                raise AgentError(f"children.{key} expects a nonempty string")
        which = options.get("container")
        if "container" in options and not (isinstance(which, str) and which or type(which) is int and which >= 0):
            raise AgentError("children.container expects an emitter name or nonnegative index")
        self.scope, self.which, self.item = options.get("scope"), which, options.get("item")
        self.limit, self.found = limit, {}

    def bind(self, track):
        for child, path in _tracks(track):
            if self.scope is not None and child.group_source != self.scope:
                continue
            if self.which is not None and self.which not in (child.index, child.container.name, str(child.index)):
                continue
            if self.item is not None and not any(it.type == self.item for it in child.container.items):
                continue
            self.found[child] = path

    def layout(self):
        results = []
        for index, (track, path) in enumerate(self.found.items()):
            data = dict(id=index, scope=track.group_source, container=track.index, name=track.container.name,
                        via=path, status=status(track))
            if track.group_enabled is False:
                data["disabled"] = "group"
            elif off := next((what for why, what in track.notes if why == "off"), None):
                data["disabled"] = off
            results.append(data)
        return results

    def record(self, root, materials, ribbons):
        from .trace import CPU, cpu_record, selected_rows
        # Pool entries are reused. Include the launching frame to disambiguate
        # two successive instances occupying the same entry.
        rows = {track: dict(id=i, scope=track.group_source, container=track.index, running=0, instances=[])
                for i, track in enumerate(self.found)}
        for run, path in _runs(root):
            row = rows.get(run.track)
            if row is None:
                continue
            row["running"] += 1
            if len(row["instances"]) >= self.limit:
                continue
            emitter = run.emitter
            entry = dict(via=path, active=bool(emitter.drawn), backend="gpu" if emitter.gpu is not None else "cpu")
            if self.wilds:
                entry["seeds"] = dict(seed=emitter.seeds.seed, state=emitter.seeds.state)
            row["instances"].append(entry)
            if not emitter.drawn:
                continue
            entry.update(count=0, particles=[])
            if emitter.device is not None:
                if emitter.device.shown is not None:
                    _gpu(emitter, entry, self.limit, self.wilds, self.gpu_items)
                if materials and emitter.materials is not None:
                    entry["material"] = selected_rows(emitter.materials, 0)
            else:
                live = [i for i, p in enumerate(emitter.particles) if p.alive]
                entry["count"] = len(live)
                for slot in live[:self.limit]:
                    particle = cpu_record(emitter, slot, CPU)
                    if materials and emitter.materials is not None:
                        particle["material"] = selected_rows(emitter.materials, slot)
                    if ribbons and (ribbon := emitter.motion.engine.ribbon(slot)) is not None:
                        particle["ribbon"] = ribbon
                    entry["particles"].append(particle)
        return list(rows.values())
