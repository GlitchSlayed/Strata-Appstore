#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in Linux GOFR profiling. Only frames, timings, counts and provider names are retained.

Capture with --binary BUNDLE/strata-software --output NEW.json --hz 60 --cache warm.
Close the launched app normally when done. Analyze a saved trace with --analyze FILE.
"""
from __future__ import annotations
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import threading
import time


EVENTS = {"dart-entry", "shell-built", "catalog-ready", "cache-fresh", "input",
          "search-superseded", "dispatch", "stale-dropped", "results-built",
          "first-nonempty-results", "details-request", "details-built", "frame",
          "scroll-start", "scroll-end", "catalog-refresh"}
FIELDS = {"us", "frame_id", "ticket", "count", "offset", "build_us", "raster_us",
          "total_us", "vsync_us", "read_ms", "total_ms", "failed", "index_ms", "reused_index"}


def decode(line, elapsed):
    try:
        raw = json.loads(line)
    except (json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("event"), str):
        return None
    if raw["event"] not in EVENTS or type(raw.get("us")) is not int:
        return None
    item = {k: raw[k] for k in FIELDS if isinstance(raw.get(k), (float, int))
            and math.isfinite(raw[k])}
    item.update(event=raw["event"], observed_ms=round(elapsed, 3))
    if raw.get("provider") in ("system", "flatpak"):
        item["provider"] = raw["provider"]
    return item


def summary(points):
    seq = sorted(points)
    if not seq:
        return {"n": 0}
    return {"n": len(seq), "median_ms": round(statistics.median(seq), 3),
            "p95_ms": round(seq[math.ceil(.95 * len(seq)) - 1], 3),
            "max_ms": round(max(seq), 3)}


def tree_kib(root, proc=Path("/proc")):
    # Report totals only for the launched process and its descendants; do not
    # silently substitute zero when a kernel disallows access to smaps_rollup.
    todo, seen = [root], set()
    totals = {"rss": 0, "pss": 0}
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        path = proc / str(pid)
        try:
            for child_list in (path / "task").glob("*/children"):
                try:
                    todo.extend(map(int, child_list.read_text().split()))
                except FileNotFoundError:
                    continue
            fields = {}
            for line in (path / "smaps_rollup").read_text().splitlines():
                if line.startswith(("Rss:", "Pss:")):
                    name, amount, unit = line.split()
                    fields[name[:-1].lower()] = int(amount)
            if set(fields) != set(totals):
                return None
            for key, value in fields.items():
                totals[key] += value
        except (OSError, ValueError):
            return None
    return {**totals, "processes": len(seen)}


def analyze(trace):
    hz = trace["hz"]
    if not (0 < hz <= 1000):
        raise ValueError("Set the display's actual fixed refresh rate")
    starts, requests = {}, {}
    input_ms, query_ms, detail_ms, refresh = [], [], [], []
    frames, scroll_ranges = {}, []
    startup, counts = {}, {}
    detail_start = scroll_start = None
    for e in trace["events"]:
        name, us = e["event"], e["us"]
        counts[name] = counts.get(name, 0) + 1
        if name in {"dart-entry", "catalog-ready", "shell-built", "results-built",
                    "first-nonempty-results"}:
            startup.setdefault(name, e["observed_ms"])
        if name == "input":
            starts[e["ticket"]] = us
        elif name == "dispatch":
            requests[e["ticket"]] = us, e["offset"]
        elif name == "stale-dropped":
            starts.pop(e["ticket"], None)
            requests.pop(e["ticket"], None)
        elif name == "results-built":
            key = e["ticket"]
            dispatch = requests.pop(key, None)
            start = starts.pop(key, None)
            if dispatch is None or dispatch[1] != 0:
                continue
            if start is not None and start <= dispatch[0] <= us:
                input_ms.append((us - start) / 1000)
                query_ms.append((us - dispatch[0]) / 1000)
            # Older incomplete searches must not be matched in a new tab.
            starts = {k: v for k, v in starts.items() if v > dispatch[0]}
        elif name == "details-request":
            detail_start = us
        elif name == "details-built" and detail_start is not None:
            detail_ms.append((us - detail_start) / 1000)
            detail_start = None
        elif name == "catalog-refresh":
            refresh.append({k: e[k] for k in ("provider", "count", "read_ms", "total_ms",
                                               "failed", "index_ms", "reused_index") if k in e})
        elif name == "frame" and e.get("frame_id", -1) >= 0:
            frames[e["frame_id"]] = e
        elif name == "scroll-start":
            scroll_start = e.get("frame_id")
        elif name == "scroll-end" and scroll_start is not None:
            scroll_ranges.append((scroll_start, e["frame_id"]))
            scroll_start = None
    # Frame timing batches arrive later than input events. Match frame IDs,
    # not arrival timestamps, and never count a gap between separate gestures.
    selected, deltas = set(), []
    for begin, end in scroll_ranges:
        ids = sorted(i for i in frames if begin <= i <= end)
        selected.update(ids)
        for a, b in zip(ids, ids[1:]):
            if b == a + 1:
                deltas.append((frames[b]["vsync_us"] - frames[a]["vsync_us"]) / 1000)
    def timing(key):
        return summary(frames[i][key] / 1000 for i in selected)
    budget = 1000000 / hz
    over = sum(max(frames[i]["build_us"], frames[i]["raster_us"]) > budget for i in selected)
    mem = trace.get("memory_kib", [])
    return {
        "scope": "GOFR internal callbacks only; not display presentation or a GNOME comparison.",
        "cache": trace["cache"], "hz": hz, "exit_status": trace.get("exit_status"),
        "startup_observed_ms": startup,
        "input_to_results_build_including_debounce": summary(input_ms),
        "dispatched_typed_query_to_results_build": summary(query_ms),
        "superseded_inputs": counts.get("search-superseded", 0),
        "discarded_responses": counts.get("stale-dropped", 0),
        "details_request_to_build": summary(detail_ms), "refreshes": refresh,
        "scroll": {"gestures": len(scroll_ranges), "frames": len(selected),
                   "build": timing("build_us"), "raster": timing("raster_us"),
                   "pipeline_total": timing("total_us"), "vsync_intervals": summary(deltas),
                   "build_or_raster_over_budget": over},
        "sampled_tree_memory_kib": {"n": len(mem),
             "peak_rss": max((m["rss"] for m in mem), default=None),
             "peak_pss": max((m["pss"] for m in mem), default=None)},
    }


def capture(binary, hz, cache):
    trace = {"schema": 1, "hz": hz, "cache": cache, "events": [], "memory_kib": []}
    start = time.perf_counter_ns()
    def elapsed():
        return (time.perf_counter_ns() - start) / 1e6
    stop = threading.Event()
    with subprocess.Popen([str(binary.resolve())], env={**os.environ, "GOFR_PROFILE": "1"},
                          stdout=subprocess.PIPE) as proc:
        def sample():
            while not stop.is_set() and proc.poll() is None:
                sample = tree_kib(proc.pid)
                if sample:
                    trace["memory_kib"].append({"observed_ms": round(elapsed(), 3), **sample})
                stop.wait(.25)
        thread = threading.Thread(target=sample, daemon=True)
        thread.start()
        try:
            for line in proc.stdout:
                event = decode(line, elapsed())
                if event is not None:
                    trace["events"].append(event)
            trace["exit_status"] = proc.wait()
        finally:
            stop.set()
            thread.join()
    if not trace["events"]:
        raise RuntimeError("No GOFR events. Close existing App Center instances and check the display.")
    return trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--binary", type=Path)
    mode.add_argument("--analyze", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--hz", type=float)
    parser.add_argument("--cache", choices=("warm", "cold-vm", "empty-index", "fresh-install"))
    args = parser.parse_args()
    if args.analyze:
        trace = json.loads(args.analyze.read_text())
    else:
        if not args.cache or not args.output or not args.hz or not 0 < args.hz <= 1000:
            parser.error("capture needs --cache, --hz and --output")
        if args.output.exists():
            parser.error("choose a new --output file")
        trace = capture(args.binary, args.hz, args.cache)
        with args.output.open("x") as out:
            json.dump(trace, out, separators=(",", ":"))
    print(json.dumps(analyze(trace), indent=2))


if __name__ == "__main__":
    main()
