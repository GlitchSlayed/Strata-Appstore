#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Compare externally observed, matched GOFR / GNOME Software display latencies."""
import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from profile_session import summary

MATCH = ("session", "machine", "scale", "hz", "catalog", "cache", "network",
         "instrument", "workload", "metric")
SCHEMA = ("pair", "product", "build", *MATCH, "outcome", "ms")
PRODUCTS = {"gofr", "gnome-software"}
METRICS = {"launch-usable", "first-results", "typed-results", "open-details",
           "scroll-present-interval", "refresh-complete"}


def compare(rows):
    pairs = defaultdict(dict)
    builds = {}
    for row in rows:
        product = row["product"]
        if product not in PRODUCTS or row["metric"] not in METRICS:
            raise ValueError("Unknown product or display metric")
        if row["instrument"] not in {"external-video", "compositor-presentation", "at-spi"}:
            raise ValueError("Use one external instrument for both applications")
        if not all(row.get(k, "").strip() for k in SCHEMA if k != "ms"):
            raise ValueError("Missing pairing dimension or build")
        if builds.setdefault(product, row["build"]) != row["build"]:
            raise ValueError("Separate builds before comparing")
        if row["outcome"] not in {"ok", "timeout", "failed"}:
            raise ValueError("Unknown outcome")
        if row["outcome"] == "ok":
            ms = float(row["ms"])
            if not math.isfinite(ms) or ms <= 0:
                raise ValueError("Latency must be positive")
        else:
            ms = None
        pair = pairs[tuple(row[field] for field in (*MATCH, "pair"))]
        if product in pair:
            raise ValueError("Duplicate side of pair")
        pair[product] = ms
    if not pairs:
        raise ValueError("No paired results")
    groups = defaultdict(list)
    for key, pair in pairs.items():
        if set(pair) != PRODUCTS:
            raise ValueError("Unpaired or mismatched samples; check sources, cache and host")
        groups[key[:-1]].append(pair)
    output = []
    for key, trials in groups.items():
        good = [p for p in trials if None not in p.values()]
        result = {**dict(zip(MATCH, key)), "pairs": len(trials), "complete_pairs": len(good),
                  "failures": {p: sum(t[p] is None for t in trials) for p in sorted(PRODUCTS)}}
        for product in sorted(PRODUCTS):
            result[product] = summary(t[product] for t in good)
        result["median_paired_difference_ms_gofr_minus_gnome"] = (
            round(statistics.median(p["gofr"] - p["gnome-software"] for p in good), 3)
            if good else None)
        if len(good) < 20 or len(good) != len(trials):
            result["warning"] = "Insufficient clean pairs for a performance claim."
        output.append(result)
    return {"scope": "External live trials only. Source snapshots and endpoints require human verification.",
            "builds": builds, "groups": output}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="?", type=Path, help="Omit to emit a blank CSV header")
    args = parser.parse_args()
    if args.csv is None:
        print(",".join(SCHEMA))
    else:
        with args.csv.open(newline="") as source:
            print(json.dumps(compare(csv.DictReader(source)), indent=2))
