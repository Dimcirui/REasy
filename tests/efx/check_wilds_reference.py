"""Optional numerical regression against MotionVfxStudio's offline Wilds emitter.

Use trusted, unmodified local samples only. Nothing here runs in the editor or MCP server.
See docs/local-mhws/efx-lab.md for prerequisites and limitations.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys

VERSION = 5571972
BUILD = (546013600, 0x6ACECA63)
CASES = {
    "jimen": ("Common/slinger/11_pl_slinger_055_jimen", 12, 120),
    "box": ("Enemy/em0005/11_em0005_00_302", 5, 120),
    "fixed": ("Enemy/em0021/11_em0021_00_206", 2, 180),
    "water": ("Enemy/em0002/11_em0002_00_800", 1, 120),
    "fire": ("Enemy/em0005/11_em0005_00_204", 4, 120),
    "cylinder": ("Enemy/em0009/11_em0009_00_401", 11, 120),
    "poison": ("Enemy/em0009/11_em0009_00_204", 1, 120),
    "spark": ("Common/slinger/11_pl_slinger_053", 7, 120),
    "bug": ("Common/slinger/11_pl_slinger_000", 7, 120),
    "glow": ("Common/slinger/11_pl_slinger_012", 2, 120),
    "speed-a": ("Enemy/em0046/11_em0046_00_003", 1, 140),
    "speed-b": ("Enemy/em0046/11_em0046_00_003", 2, 140),
    "speed-uv": ("Player/pl_cm/pl_acc/11_acc000_040", 1, 140),
    "speed-fast": ("Enemy/em0158/11_em0158_00_711", 7, 140),
    "speed-weapon": ("Weapon/it09/11_it09_041", 21, 140),
}
TOLERANCES = {
    "position": 1e-4, "noise": 1e-4, "velocity": 1e-5, "size": 1e-4, "rotationX": 1e-4,
    "color": 1, "velocityCoef": 1e-5, "frame": 1e-4, "ratio": 1e-5, "gravity": 1e-5,
    "gravityAccume": 1e-5, "vanish": 1, "uv": 0, "displacement": 1e-4,
}


def movement(ticks):
    # Cross several different EM_SPEED thresholds, reverse and come to rest.
    steps = (0., .1, .033, .21, -.1, 0., -.125, .025, -.56, .08)
    keys = [0.]
    for i in range(1, ticks):
        keys.append(keys[-1] + steps[(i // 14) % len(steps)])
    return keys


def native(request):
    """Only in a disposable child, using the reference driver's matching sample build."""
    import mhwilds_emitter as driver
    import mhwildsnative as native_api

    if (native_api.BUILD.size, native_api.BUILD.timestamp) != BUILD:
        raise ValueError("the driver build changed, review the test emitter setup")
    image = native_api.load()
    driver.UVS_SHAPE[:] = request["shape"]
    driver.install_runtime(image)
    entry = driver.Entry(image, request["file"], request["offset"])
    entry.set_3d(True)  # All the fixtures use Transform3D
    entry.register_steps(image)
    emitter = driver.Emitter(image, entry)
    # Same initial input as MotionVfxStudio's exp_wilds_reference, on the test emitter only.
    native_api.set_u32(emitter.E + 0x98, request["seed"])
    emitter.play()
    frames = []
    for tick in range(request["ticks"]):
        if request.get("x") is not None:
            emitter.set_world(((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (request["x"][tick], 0, 0, 1)))
        emitter.tick(1 / 60 if tick else 0.0)
        frames.append({p["slot"]: {
            "position": p["pos"], "noise": p["noise"], "velocity": p["vel"], "size": p["size"],
            "rotationX": [p["rot"]], "color": list(struct.pack("<I", p["rgba"])), "velocityCoef": [p["coef"]],
            "frame": [p["age"]], "ratio": [p["life_t"]], "gravity": [p["accel"]],
            "gravityAccume": [p["gvel"]], "vanish": [p["life_alpha"]], "uv": [p["uv_seq"], p["uv_frame"]],
            "displacement": p["disp"],
        } for p in emitter.state() if p["flags"] & 1})
    print("RESULT " + json.dumps(frames, allow_nan=False))


def reference(driver, **request):
    process = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--child"],
                             cwd=driver, input=json.dumps(request), text=True, encoding="utf-8", errors="replace",
                             timeout=45, capture_output=True)
    for line in process.stdout.splitlines():
        if line.startswith("RESULT ") and not process.returncode:
            return json.loads(line[7:])
    raise RuntimeError(f"reference exited {process.returncode} {(process.stdout + process.stderr)[-500:]}")


def uvs_shape(container, library):
    item = next(it for it in container.items if it.type == "UVSequence")
    path = item.extras["path"]
    uvs = library.uvs(path)
    if not uvs or not uvs.sequences:
        raise ValueError(f"UVS unavailable {path}")
    low, high = item.fields["sequenceNo"]
    counts = {uvs.sequences[min(n, len(uvs.sequences) - 1)].pattern_count
              for n in range(low, max(low + 1, high))}
    if len(counts) != 1:
        raise ValueError(f"reference requires uniform pattern counts among selected sequences in {path}")
    return len(uvs.sequences), counts.pop()


def playback(effect, index, ticks, seed, library, x=None):
    from file_handlers.efx.borrowed import lifted
    from file_handlers.efx.motion.rules import motion_rules
    from file_handlers.efx.playback.generator import Generator
    from file_handlers.efx.playback.rules import playback_rules
    from file_handlers.efx.playback.timeline import Timeline

    class ReferenceTimeline(Timeline):
        def run(self, *args, **kwargs):
            run = super().run(*args, **kwargs)
            # The standalone reference has an initial seed and no subsequent player seed stream.
            if run.track.index == index:
                run.emitter.seeds.seed = seed
                run.emitter.source = Generator(0)
            return run

    frames = []

    def observe(now, play):
        emitter = next(run.emitter for run in play.runs if run.track.index == index)
        if emitter.motion is None:
            raise ValueError(f"no motion for emitter {index} {emitter.unbuilt}")
        live = {}
        for slot, particle in enumerate(emitter.particles):
            if not particle.alive:
                continue
            p = emitter.motion.engine.record(slot)
            uv = emitter.sequence.runs[slot]
            live[str(slot)] = {
                "position": p["position"], "noise": p["positionOffset"], "velocity": p["velocity"],
                "size": [p["sizeScalar"], *p["size"]], "rotationX": [p["rotation"][0]], "color": p["color"],
                "velocityCoef": [p["velocityCoef"]], "frame": [p["frame"]], "ratio": [p["ratio"]],
                "gravity": [p["gravity"]], "gravityAccume": [p["gravityAccume"]], "vanish": [particle.alpha],
                "uv": [uv.sequence, uv.pattern], "displacement": p["postTransformPositionOffset"],
            }
        frames.append(live)

    prepared, _ = lifted(effect)
    if x is not None:
        from file_handlers.efx.editor.owner import OwnerPath
        from tools.efx_mcp.scene import owner_keys
        owner = OwnerPath(owner_keys({i: [value, 0, 0] for i, value in enumerate(x)}))
    else:
        owner = None
    made = ReferenceTimeline(prepared, playback_rules(VERSION), 0, ticks, motion=motion_rules(VERSION),
                             uvs=library.uvs, resources=lambda path: None, observe=observe, owner=owner)
    if len(frames) < ticks and made.cut:
        raise ValueError("truncated playback")
    # Timeline stops at IDLE. Still check that no native particles come back after that point.
    return frames + [{} for _ in range(ticks - len(frames))]


def compare(expected, actual):
    maxima, errors, count = dict.fromkeys(TOLERANCES, 0.0), {}, 0
    for tick, (left, right) in enumerate(zip(expected, actual, strict=True)):
        if left.keys() != right.keys():
            errors.setdefault("alive", dict(tick=tick, native=sorted(left), reasy=sorted(right)))
        for slot in sorted(left.keys() & right.keys(), key=int):
            count += 1
            for key, tolerance in TOLERANCES.items():
                x, y = left[slot][key], right[slot][key]
                diffs = [abs(a - b) for a, b in zip(x, y, strict=True)]
                if not diffs or not all(map(math.isfinite, diffs)):
                    raise ValueError(f"invalid {key} at {tick}/{slot}")
                maxima[key] = max(maxima[key], max(diffs))
                if max(diffs) > tolerance:
                    errors.setdefault(key, dict(tick=tick, slot=int(slot), native=x, reasy=y))
    if not count:
        errors["empty"] = "no live particles compared"
    return dict(slot_frames=count, maximum=maxima, errors=errors)


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from file_handlers.efx.codec import read_effect
    from file_handlers.efx.editor.library import Library
    from tools.efx_mcp.session import GAME, Session

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--seed", type=lambda n: int(n, 0), action="append")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--driver", type=Path, default=os.environ.get(
        "EFX_REFERENCE_DRIVER", r"E:\Data\Github\RE-MotionVfxStudio\tools\Re4Native"))
    parser.add_argument("--root", type=Path, default=os.environ.get(
        "MHWILDS_EXTRACT", Path(GAME) / "MHWILDS_EXTRACT/natives/STM/Art/VFX"))
    args = parser.parse_args()
    if not (args.driver / "mhwilds_emitter.py").is_file():
        parser.error("specify the folder containing MotionVfxStudio's mhwilds_emitter.py with --driver")
    session = Session()

    class Host:
        resolve_resource = staticmethod(session.resolve)

    library, rows = Library(Host()), []
    for case in args.case or CASES:
        subpath, index, ticks = CASES[case]
        path = (args.root / f"EffectEditor/{subpath}.efx.{VERSION}").resolve()
        offsets = []
        data = path.read_bytes()
        effect = read_effect(data, VERSION, emitter_offsets=offsets)
        container = effect.emitters[index]
        shape = uvs_shape(container, library)
        x = movement(ticks) if case.startswith("speed-") else None
        for seed in args.seed or [0, 17, 12345]:
            seed &= 0xFFFFFFFF
            row = dict(case=case, file=path.name, index=index, name=container.name, offset=offsets[index],
                       ticks=ticks, seed=seed, uvs=shape, sha256=hashlib.sha256(data).hexdigest())
            try:
                actual = playback(effect, index, ticks, seed, library, x=x)
                if x is not None:
                    row["owner_x"] = x
                expected = reference(args.driver, file=str(path), offset=offsets[index], seed=seed, ticks=ticks,
                                     shape=shape, x=x)
                row.update(compare(expected, actual))
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                row["errors"] = {"exception": str(error)}
            rows.append(row)
            print(case, seed, row.get("slot_frames", 0), row["errors"] or "OK", flush=True)
    if args.out:
        args.out.write_text(json.dumps(dict(build=BUILD, tolerances=TOLERANCES, rows=rows), indent=2, ensure_ascii=False,
                                       allow_nan=False) + "\n", encoding="utf-8")
    return int(any(row["errors"] for row in rows))


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        sys.path.insert(0, os.getcwd())
        native(json.load(sys.stdin))
    else:
        sys.exit(main())
