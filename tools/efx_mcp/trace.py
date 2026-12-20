"""Read one top-level emitter from a real Stage playback, without editing or replaying it in isolation."""
from __future__ import annotations

import numpy as np

from file_handlers.efx.motion.capture import mesh_worlds

from .metrics import _points, _stats, status, timeline
from .scene import inputs
from .session import AgentError, plain

CPU = ("frame", "position", "velocity", "rotation", "size", "sizeScalar", "color", "alphaRate", "ratio",
       "flowStrength", "flowPhase")


def frame_numbers(numbers):
    if not numbers or any(type(n) is not int or n < 0 for n in numbers):
        raise AgentError("frames must be a nonempty list of nonnegative integer frame numbers")
    return sorted(set(numbers))


def selected_rows(material, slot):
    if material is None:
        return []
    result = []
    for i, row in enumerate(material.item[material.rule["rows"]]):
        raw = material.state.get(slot if material.per_slot else 0, i)
        result.append(dict(row=i, hash=row["hash"], type=row["type"], lanes=raw[:8], flags=raw[8]))
    return result


def cpu_record(emitter, slot, fields):
    particle, engine = emitter.particles[slot], emitter.motion.engine
    if not particle.alive:
        return dict(slot=slot, alive=False)
    raw = engine.record(slot)
    point_index = raw.get("pointIndex")
    if fields is not None and "*" not in fields:
        if unknown := set(fields) - raw.keys():
            raise AgentError(f"unknown CPU record fields {sorted(unknown)}, available: {list(raw)}")
        raw = {k: raw[k] for k in fields}
    result = dict(slot=slot, serial=particle.serial, alive=True,
                  world=np.frombuffer(engine.world([slot]), np.float32).tolist(), record=raw,
                  life=dict(alpha=particle.alpha, state=particle.state, event=particle.event,
                            remaining=particle.remaining, total=particle.total, held=particle.held))
    if emitter.decals:
        result["decals"] = [d.rows[slot].summary() for d in emitter.decals if slot in d.rows]
    if emitter.point_sources:
        result["lights"] = [d.rows[slot].summary() for d in emitter.point_sources if slot in d.rows]
    if emitter.radial_sources:
        result["radial_blur"] = [d.rows[slot].summary(d.camera) for d in emitter.radial_sources if slot in d.rows]
    if emitter.shake_sources:
        result["camera_shake"] = [d.rows[slot].summary(d.camera) for d in emitter.shake_sources if slot in d.rows]
    if emitter.motion.influence is not None:
        from file_handlers.efx.motion.influence import contact
        result["collision_influence"] = contact(emitter.motion, slot)
    if emitter.cluster_sources:
        result["clusters"] = [d.rows[slot].summary() for d in emitter.cluster_sources if slot in d.rows]
    sequence = emitter.sequence
    if point_index is not None:
        result["point_index"] = point_index
    runs = getattr(sequence, "runs", ())
    if slot < len(runs) and (run := runs[slot]) is not None and hasattr(run, "pattern"):
        result["uv"] = dict(sequence=int(run.sequence), pattern=int(run.pattern), timer=float(run.timer),
                            duration=float(run.duration), flags=int(sequence.marks[slot]),
                            blend=float(sequence.blends[slot]))
    return result


def draw_record(draw, family):
    row = dict(family=family, track=draw.track, program=draw.program, textures=draw.textures)
    for key in ("pack", "vertices", "layer", "mesh", "material", "part", "count", "phase", "stage", "lighting", "sub"):
        value = getattr(draw, key, None)
        if value is not None and value != "":
            row[key] = value
    if family == "particles":
        row.update(column_bytes=len(draw.columns), instance_bytes=len(draw.instances))
        if draw.atlas_program:
            row.update(atlas_program=draw.atlas_program, atlas_records=len(draw.atlas_records) // 48)
        if draw.flat:
            row["screen_space"] = True
            row["sorting"] = "alpha" if draw.sorting == 2 else "slots"
    elif family == "gpu":
        row.update(instances=draw.instances)
    if getattr(draw, "down", False):
        row["downsample"] = True
    if draw.nested:
        row["nested"] = True
    return row


def read_constants(emitter, draws, selected):
    """Read the first direct Stage command. These bytes precede any renderer-side overrides."""
    for draw, family in draws:
        if draw.nested:
            continue
        motion = emitter.motion
        layout, start = motion.constant, 0
        if family == "gpu":
            data = draw.vs
            if draw.family == "gpu":
                layout = motion.vs
        else:
            data = draw.constant
            if family == "mesh":
                start = motion.rules["draw"]["gpu_mesh" if draw.run is not None else "mesh"]["constant"]
        source = dict(family=family, program=draw.program, size=len(data))
        if family == "mesh":
            source["part"] = draw.part
            if draw.run is None and not draw.offsets:
                source["slot"] = draw.slot
        values = {}
        for name, address, size in layout.rules["members"]:
            offset = address - start
            if offset < 0 or offset + size > len(data) or ("*" not in selected and name not in selected):
                continue
            raw = np.frombuffer(data, "<u4", size // 4, offset)
            values[name] = dict(offset=offset, u32=raw.tolist(), f32=raw.view("<f4").tolist())
        if missing := selected - values.keys() - {"*"}:
            source["unmatched"] = sorted(missing)
        return dict(constant_source=source, constants=values)
    return {}


def grid_stats(data, width, channels, dtype):
    values = np.frombuffer(data, dtype).reshape(-1, width, channels).astype(np.float32)
    amount = np.hypot(values[..., 0], values[..., 1]) if channels == 2 else values[..., 0]
    invalid = ~np.isfinite(amount)
    amount[invalid] = 0.
    y, x = np.unravel_index(np.abs(amount).argmax(), amount.shape)
    return dict(size=[width, len(values)], nonzero=int(np.count_nonzero(amount)), invalid=int(invalid.sum()),
                peak=float(amount[y, x]), peak_xy=[int(x), int(y)] if amount[y, x] else None,
                sum=float(amount.sum(dtype=np.float64)))


class GridTrace:
    """Read only the requested frames. The renderer can run on a different D3D scene."""

    def __init__(self, record, device):
        from file_handlers.efx.motion.particle_fluid import ParticleGridRun
        # No CPU FluidEmitter2D rows, renderer textures or environment inputs.
        self.grid = ParticleGridRun(record, device, lambda name, layout, clock: bytes(layout.byte_size))
        self.record, self.cursor, self.last = record, 0, None

    def sample(self, count):
        if count == self.cursor:
            return self.last
        g = self.grid
        for tick in self.record.inputs[self.cursor:count]:
            g.update(tick, {})
        self.cursor = count
        names = {"density": ("density", g.sizes["visual"][0], 1, np.float16),
                 "velocity": ("velocity", g.sizes["grid"][0], 2, np.float16),
                 "source": ("source_density", g.upres[0], 1, np.float32),
                 "velocity_source": ("source_velocity", g.resolution[0], 2, np.float32),
                 "field": ("source_pressure", g.resolution[0], 1, np.float32)}
        if g.obstacle:
            g.textures["external_obstacle"] = g.obstacle
            names["external_obstacle"] = ("obstacle", g.sizes["grid"][0], 1, np.float32)
        maps = g.flush(tuple(names))
        details = {name: grid_stats(data, *spec) for (name, *spec), data in zip(names.values(), maps)}
        current = self.record.inputs[count - 1]
        self.last = dict(tick=count - 1, center=current.plane[:3], extent=current.plane[3:5],
                         sources=[source.index for source in current.sources], **details)
        return self.last


def traced(document, host, index, frames, sample=0, slots=None, limit=4, fields=None, scene=None,
           actions=None, check_draws=True, materials=False, statistics=False, ribbons=False, constants=None,
           fluid=False, gpu_items=None, expressions=None, instances=None, children=None, visibility=False,
           _draw_cameras=None):
    frames = frame_numbers(frames)
    wanted = set(frames)
    if slots is not None and (not slots or any(type(i) is not int or i < 0 for i in slots)):
        raise AgentError("slots must be nonnegative integers")
    if type(limit) is not int or limit < 1:
        raise AgentError("limit must be positive")
    if constants is not None and (not isinstance(constants, list) or any(not isinstance(s, str) for s in constants)):
        raise AgentError("constants must be a list of member names or ['*']")
    if constants and not check_draws:
        raise AgentError("constants require check_draws")
    if fluid and not check_draws:
        raise AgentError("fluid requires check_draws")
    if gpu_items is not None and (not isinstance(gpu_items, list) or any(not isinstance(s, str) for s in gpu_items)):
        raise AgentError("gpu_items must be a list of item types or ['*']")
    slots = list(dict.fromkeys(slots)) if slots is not None else None
    if fields is not None and (not isinstance(fields, list) or any(not isinstance(s, str) for s in fields)):
        raise AgentError("fields must be a list of record keys or ['*']")
    from file_handlers.efx.playback.rules import playback_rules
    rules = playback_rules(document.effect.version)
    wilds_gpu = document.effect.version == 5571972 and any(
        it.type in rules["draws"]["gpu"] for it in document.effect.emitters[index].items)
    if gpu_items and not wilds_gpu:
        raise AgentError("gpu_items requires a Wilds GPU emitter")
    if wilds_gpu:
        from .gpu_trace import validate_fields
        validate_fields(fields)
    cpu_fields = CPU if fields is None else fields
    setup, environment = inputs(document.effect.version, scene)
    from .occlusion import settings
    visibility = settings(visibility)
    if visibility and (
            document.effect.version != 5571972 or not check_draws or setup["view"] is None):
        raise AgentError("visibility requires a Wilds effect, check_draws and a camera")
    result, readbacks, ticks = {}, {}, {}
    wind_packets = {}
    gpu = False
    capacity, brancher, impact = 0, None, None
    emitter, pending = None, set()
    item_trace = None
    descendants = root = None
    if children is not None:
        from .child_trace import ChildTrace
        descendants = ChildTrace(children, limit, document.effect.version == 5571972)
    evaluations = None
    if expressions is not None or instances is not None:
        from .evaluations import Evaluations
        evaluations = Evaluations(document, index, expressions, instances)
    point_item = next((it.fields for it in document.effect.emitters[index].items if it.type == "PointCloudEmitter"),
                      None)

    def capture(tick, live, state, position, offset):
        # The submission can flush on the tick itself, before observe() sees it.
        # Keep just the requested slots, never references to the full staging memory.
        if tick not in pending and tick != emitter.device.shown:
            return
        selected = slots if slots is not None else np.flatnonzero(live)[:limit].tolist()
        rows = []
        for i in selected:
            row = dict(slot=i, alive=bool(live[i]), state=int(state[i]))
            if live[i]:
                row.update(world=(position[i] + offset[i]).tolist(), position=position[i].tolist(),
                           offset=offset[i].tolist())
            rows.append(row)
        readbacks[tick] = int(np.count_nonzero(live)), rows

    def mesh_capture(tick, worlds):
        if tick in readbacks:
            for row in readbacks[tick][1]:
                if row["alive"]:
                    row["mesh_world"] = worlds[row["slot"]].ravel().tolist()

    def prepare(play):
        nonlocal gpu, capacity, emitter, brancher, impact, item_trace, root
        run = next((r for r in play.runs if r.track.index == index), None)
        if run is None:
            return
        if descendants is not None:
            root = run
            descendants.bind(run.track)
        emitter, brancher, impact = run.emitter, run.brancher, run.impact
        if evaluations is not None:
            evaluations.bind(emitter)
        gpu = emitter.gpu is not None
        device = emitter.device
        capacity = device.capacity if device is not None else len(emitter.particles)
        if slots and capacity and max(slots) >= capacity:
            raise AgentError(f"slot {max(slots)} outside capacity {capacity}")
        if device is not None:
            device.capture = capture
            device.mesh_capture = mesh_capture
            if wilds_gpu:
                from .gpu_trace import ItemTrace
                item_trace = ItemTrace(emitter, gpu_items or [], readbacks, fields, limit)
            if device.fetch is not None:
                device.fetch.limit = min(limit, capacity)

    def record(now, play):
        if now not in wanted:
            return
        active = emitter is not None and bool(emitter.drawn)
        row = result[now] = dict(frame=now, active=active, count=0, particles=[])
        if emitter is not None and document.effect.version == 5571972:
            row["seeds"] = dict(seed=emitter.seeds.seed, state=emitter.seeds.state)
        if root is not None:
            row["children"] = descendants.record(root, materials, ribbons)
        if emitter is not None and (bodies := emitter.collider_field) is not None:
            row["vortexel_colliders"] = dict(sources=[b.summary() for b in bodies.active], skipped=bodies.dropped)
            if emitter.collider_source is not None:
                row["vortexel_colliders"]["next"] = [b.summary() for b in bodies.pending if b.top_index == index]
        if emitter is not None and (field := emitter.wind_field or emitter.source_field) is not None:
            wind_packets[now] = field.packet
            row["wind_field"] = dict(sources=[v.summary() for v in field.active], skipped=field.dropped)
            if emitter.source_field is not None:
                row["wind_field"]["next"] = [v.summary() for v in field.pending if v.top_index == index]
        if evaluations is not None:
            evaluations.record(row)
        if document.effect.version == 5571972 and (document.effect.extern_parameters or setup["parameters"]):
            if (run := next((r for r in play.runs if r.track.index == index), None)) is not None:
                row["parameters"] = run.track.parameters.snapshot()
        if impact is not None:
            hits = [entry for entry in impact.fired if entry["frame"] == now]
            row["bolt_impacts"] = dict(count=len(hits), fired=hits[:limit])
        if emitter is not None and emitter.motion is not None and emitter.motion.terminal_input is not None:
            row["terminal_joint"] = dict(name=emitter.motion.terminal_name, bound=emitter.motion.terminal_bound)
        if (emitter is not None and emitter.motion is not None and document.effect.version == 5571972
                and "PtCollisionInfluence" in emitter.motion.constant.items):
            from file_handlers.efx.motion.influence import choices
            row["collision_influence"] = dict(groups=choices(emitter.motion.constant.items["PtCollisionInfluence"]),
                                              selected=emitter.motion.influence, estimated=True)
        if point_item is not None:
            from file_handlers.efx.playback.cloud import list_id
            clouds = setup["point_clouds"]
            points = clouds.lookup(point_item) if clouds is not None else None
            row["point_list"] = dict(id=list_id(point_item), supplied=points is not None,
                                     count=len(points.at(now)[0]) // 64 if points else 0,
                                     use_count=bool(point_item.get("useSpawnNumFromPointCloud")),
                                     local=bool(point_item.get("usePointCloudLocal")))
        if emitter is not None and emitter.item_buffer is not None and (surface := emitter.item_buffer.contoured):
            lod, part, cluster = surface.held
            row["surface"] = dict(lod=lod, part=part, part_id=surface.part_id, cluster=cluster,
                                  enabled=emitter.part_enabled)
        if not active:
            return
        if emitter.listener is not None and (sender := emitter.listener.cpu) is not None:
            row["cpu_events"] = dict(births=int(sender.born.sum()), hits=len(sender.contacts),
                                     contacts=[dict(slot=i, position=p, normal=n)
                                               for i, (p, n) in list(sender.contacts.items())[:limit]])
        row["transform"] = emitter.motion.engine.final()
        if emitter.device is not None:
            ticks[now] = emitter.device.shown
            pending.add(ticks[now])
            if item_trace is not None:
                item_trace.request(ticks[now])
            if materials:
                row["material"] = selected_rows(emitter.materials, 0)
        else:
            live = [i for i, p in enumerate(emitter.particles) if p.alive]
            row["count"] = len(live)
            if statistics:
                row["stats"] = _stats([emitter.motion.engine.record(i) | {"life_alpha": emitter.particles[i].alpha}
                                       for i in live])
            for i in slots if slots is not None else live[:limit]:
                particle = cpu_record(emitter, i, cpu_fields)
                if materials and particle["alive"]:
                    particle["material"] = selected_rows(emitter.materials, i)
                if ribbons and particle["alive"]:
                    if (ribbon := emitter.motion.engine.ribbon(i)) is not None:
                        particle["ribbon"] = ribbon
                if brancher is not None and brancher.bolt is not None and particle["alive"]:
                    particle["branches"] = dict(pending=brancher.pending.get(i, (None, []))[1],
                                                fired=[dict(ratio=ratio, alpha=alpha, world=point)
                                                       for t, slot, ratio, alpha, point in brancher.fired
                                                       if t == now and slot == i])
                row["particles"].append(particle)

    made = timeline(document, host, frames[-1] + 1, sample, actions, packs=check_draws, observe=record,
                    prepared=prepare, **setup)
    track = next(t for t in made.tracks if t.index == index)
    color_inputs = None
    if evaluations is not None:
        if emitter is None:
            evaluations.bind(None)
        evaluations.finish(track, result, emitter)
    grid = None
    if fluid:
        from file_handlers.efx.motion.particle_fluid import ParticleGrid
        if not isinstance(getattr(getattr(emitter, "motion", None), "fluid", None), ParticleGrid):
            raise AgentError("fluid requires a Wilds FluidParticle2DSimulator and rebuilt fastparticles")
        if made.motion.view is None or made.motion.device is None:
            raise AgentError("fluid needs a preview camera and shader packs")
        grid = GridTrace(emitter.motion.fluid, made.motion.device)
    if emitter is not None and emitter.device is not None:
        emitter.device.capture = None
        emitter.device.mesh_capture = None
    for now, row in result.items():
        tick = ticks.get(now)
        if tick is not None:
            row["count"], row["particles"] = readbacks[tick]
            if item_trace is not None:
                row.update(item_trace.frames[tick])
            if tick in emitter.device.triggered:
                count, points = emitter.device.triggered[tick]
                row["trigger"] = dict(count=count, stored=len(points), positions=points[:limit].tolist())
            if (fetch := emitter.device.fetch) is not None and tick in fetch.history:
                row["hqss"] = fetch.history[tick]
            if (link := emitter.device.listener) is not None:
                counts = np.frombuffer(link.history[tick], np.uint32, link.count)
                sources = np.flatnonzero(counts)
                row["listener"] = dict(emitter=emitter.listener.index, action=emitter.listener.action,
                                       per_source=emitter.listener.per, requested=int(counts.sum()),
                                       active_sources=len(sources), sources=[
                                           dict(slot=int(i), requested=int(counts[i])) for i in sources[:limit]])
        if now in wind_packets:
            import fastparticles
            packet = wind_packets[now]
            if packet is None or getattr(fastparticles, "LOCAL_WIND", False):
                def at(point):
                    return setup["wind"] if packet is None else fastparticles.wind_at(
                        packet.records, packet.accel, setup["wind"], point)

                # The trace reports the field at the recorded position, after
                # integration. It is independent of the receiver's cap and rate.
                row["wind_field"]["origin"] = at((0., 0., 0.))
                row["wind_field"]["at_particles"] = [
                    dict(slot=p["slot"], velocity=at(p["world"])) for p in row["particles"] if p["alive"]]
            else:
                row["wind_field"]["unavailable"] = "rebuild fastparticles for CPU field sampling"
        if statistics:
            points = next((p for t, _, p in made.shots[now] if t is track), [])
            row.setdefault("stats", {}).update(_points(points))
        if check_draws:
            if (emitter is not None and emitter.flat and emitter.motion is not None
                    and "TypeBillboard2D" in emitter.motion.constant.items):
                from file_handlers.efx.motion.draws import ordered
                by_slot = {p["slot"]: p for p in row["particles"] if p["alive"]}
                for draw in made.draws[now]:
                    if draw.flat and not draw.nested and draw.top_index == index:
                        data = ordered(draw, "instances", made.packs.rule, None) if draw.sorting else draw.instances
                        words = np.frombuffer(data, np.uint32).reshape(-1, 5)
                        for at, packed in enumerate(words):
                            if (particle := by_slot.get(int(packed[0]))) is not None:
                                particle["screen"] = dict(order=at, xy=packed[1:3].view(np.float32).tolist(),
                                                          rgba=packed[3:4].view(np.uint8).tolist(),
                                                          extent=packed[4:5].view(np.float16).tolist())
                        break
            if emitter is not None and emitter.parts is not None:
                by_slot = {p["slot"]: p for p in row["particles"] if p["alive"]}
                for draw in made.mesh_draws[now]:
                    if not draw.nested and draw.top_index == index and draw.world:
                        worlds = mesh_worlds(draw.world)
                        if draw.offsets:
                            for slot, particle in by_slot.items():
                                if slot < len(worlds):
                                    particle["mesh_world"] = worlds[slot].ravel().tolist()
                            break
                        if draw.slot in by_slot:
                            by_slot[draw.slot]["mesh_world"] = worlds[0].ravel().tolist()
            draws = [(draw, family) for family, groups in (("particles", made.draws), ("gpu", made.gpu_draws),
                                                           ("mesh", made.mesh_draws))
                     for draw in groups[now] if draw.top_index == index]
            row["draws"] = [draw_record(draw, family) for draw, family in draws]
            if "subscene_sources" in environment:
                row["subscene_draws"] = [
                    draw_record(draw, "particles") | dict(track=draw.track & 0xffffffff,
                        source=environment["subscene_sources"][(draw.track >> 32) - 1])
                    for draw in (made.subscene_draws[now] if now < len(made.subscene_draws) else ())]
            if grid is not None and now < len(grid.record.ticks) and grid.record.ticks[now]:
                row["fluid"] = grid.sample(grid.record.ticks[now])
            if constants and emitter is not None:
                row.update(read_constants(emitter, draws, set(constants)))
            if visibility:
                from .visibility import color_inputs as readers, inspect_centers
                row["visibility"] = inspect_centers(track, emitter, draws, row["particles"], setup,
                                                    made.packs.rule if made.packs is not None else None, visibility,
                                                    (_draw_cameras or {}).get(now))
                if "zero_color_slots" in row["visibility"]:
                    if color_inputs is None:
                        color_inputs = readers(document.effect, index)
                    row["visibility"]["color_inputs"] = color_inputs
    if descendants is not None and root is None:
        descendants.bind(track)
    return dict(index=index, name=track.container.name, sample=sample, scene=environment, capacity=capacity,
                **({"child_tracks": plain(descendants.layout(), None)} if descendants is not None else {}),
                **({"gpu_layout": item_trace.layout if item_trace else None} if gpu_items else {}),
                **({"evaluation_layout": evaluations.layout} if evaluations is not None else {}),
                backend="inactive" if emitter is None else "gpu" if gpu else "cpu",
                status=status(track), frames_played=len(made.shots),
                samples=[plain(result[f], None) if f in result else dict(frame=f, ended=True) for f in frames])
