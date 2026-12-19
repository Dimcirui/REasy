"""Survey real top-level emitters with the same playback and checks as efx_simulate."""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path
import time

from stock import Stock


def survey(stock, files, frames, sample, scene, check_draws, out, items=()):
    totals, reasons, start = collections.Counter(), collections.defaultdict(collections.Counter), time.monotonic()
    for number, path in enumerate(files):
        if number % 100 == 0:
            print(number, round(time.monotonic() - start, 1), dict(totals), flush=True)
        try:
            stock.load(path)
            effect = stock.session.documents["x"].document.effect
            if items and not any(it.type in items for entry in effect.emitters for it in entry.items):
                continue
            data = stock.session.simulate("x", frames=frames, sample=sample, every=frames,
                                          check_draws=check_draws, scene=scene)
        except Exception as error:
            print(path, type(error).__name__, str(error)[:240], flush=True)
            totals["errors"] += 1
            out.write(json.dumps(dict(path=path, error=str(error)), ensure_ascii=False) + "\n")
            continue
        totals["files"] += 1
        for row in data["emitters"]:
            del row["samples"]
            names = [it.type for it in effect.emitters[row["index"]].items]
            family = "gpu" if any(name.startswith("TypeGpu") for name in names) else "other"
            totals[family] += 1
            status = row["status"]
            for key in ("not_built", "not_drawn", "scene_missing", "files_not_found", "scripts_not_run", "approximations"):
                if status.get(key):
                    totals[f"{family}_{key}"] += 1
                    reasons[f"{family}_{key}"].update(status[key])
            if row["peak_count"]:
                totals[f"{family}_live"] += 1
            if status["draw_checked"]:
                totals[f"{family}_draw_checked"] += 1
            out.write(json.dumps(dict(path=path, types=names, **row), ensure_ascii=False, allow_nan=False) + "\n")
        out.flush()
    return dict(seconds=round(time.monotonic() - start, 1), frames=frames, sample=sample, scene=scene,
                check_draws=check_draws, totals=totals, reasons={key: dict(value.most_common())
                                                              for key, value in reasons.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=12)
    parser.add_argument("--sample", type=int, default=0)
    parser.add_argument("--contains", default="/weapon/")
    parser.add_argument("--item", action="append", help="require one of these top-level item types in the file")
    parser.add_argument("--scene", type=json.loads)
    parser.add_argument("--check-draws", action="store_true")
    parser.add_argument("--out", type=Path, required=True, help="path ending in .jsonl (summary goes to .json)")
    args = parser.parse_args()
    if args.out.suffix != ".jsonl":
        parser.error("expected a .jsonl path")
    stock = Stock()
    files = sorted(p for p in stock.files if args.contains.casefold() in p.casefold())
    if not files:
        parser.error("no matching PAK files")
    with args.out.open("w", encoding="utf-8") as stream:
        summary = survey(stock, files, args.frames, args.sample, args.scene, args.check_draws, stream, args.item)
        summary.update(contains=args.contains, items=args.item)
    args.out.with_suffix(".json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(summary["totals"])
    return int(bool(summary["totals"]["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
