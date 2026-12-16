#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic, local benchmark for the actual GOFR catalog. Never a GNOME comparison."""
import argparse
import contextlib
import dataclasses
import json
import math
import os
import platform
import resource
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "packages/app_center/native"
sys.path.insert(0, str(ROOT))
from gofr_catalog import Catalog, Source

QUERIES = ("", "e", "ed", "edit", "editor", "photo", "photo editor",
           "project 0099", "rendering", "org.sample", "zznomatch", "audio")
KINDS = ("Photo Editor", "Audio Console", "Media Player", "Text Editor",
         "Web Browser", "Project Planner", "Image Viewer", "Time Tracker")


def items(n, kind):
    for i in range(n):
        k = KINDS[i % len(KINDS)]
        code = f"{i:05d}"
        component = "org.sample.Program" + code
        native = kind == "system"
        yield Source(component, k + " " + code, kind,
                     "project-" + code if native else f"app/{component}/x86_64/stable",
                     scope="system" if native else "user", origin="fixture" if native else "example",
                     summary=("Edit photo rendering projects" if not i % 8 else "Manage local files"),
                     developer="Example Software", installed=(i % 7 == 0 and native),
                     update="1.1" if i % 70 == 0 and native else None)


def summary(values):
    seq = sorted(values)
    return {"n":len(seq), "median_ms":round(statistics.median(seq), 3),
            "p95_ms":round(seq[math.ceil(len(seq)*0.95)-1], 3), "max_ms":round(max(seq), 3)}


def measure(callback):
    start = time.perf_counter_ns()
    value = callback()
    return (time.perf_counter_ns()-start)/1e6, value


def run(n, runs, processes):
    with tempfile.TemporaryDirectory(prefix="gofr-bench-") as temp:
        path = Path(temp)/"gofr-app-center"/"catalog-v2.sqlite"
        path.parent.mkdir()
        with contextlib.closing(Catalog(path)) as catalog:
            build_ms = {}
            for kind in ("system","flatpak"):
                build_ms[kind] = round(measure(lambda: catalog.replace(kind,items(n,kind)))[0],3)
            assert len(catalog.details("org.sample.program00000")) == 2
            # Warm both the virtual table and the normal paginated path.
            for query in QUERIES:
                catalog.search(query)
            by_query = {q:[] for q in QUERIES}
            details, pages = [], []
            for rep in range(runs):
                for j in range(len(QUERIES)):
                    query = QUERIES[(rep+j)%len(QUERIES)]
                    ms, data = measure(lambda: catalog.search(query))
                    by_query[query].append(ms)
                    if query == "zznomatch":
                        assert not data["rows"]
                ms, variants = measure(lambda: catalog.details(f"org.sample.program{rep%n:05d}"))
                assert len(variants)==2
                details.append(ms)
                pages.append(measure(lambda: catalog.search(offset=40*(rep%max(1,n//40))))[0])
        launches, firsts, exchanges = [], [], []
        for _ in range(processes):
            start = time.perf_counter_ns()
            with subprocess.Popen([sys.executable,"-I",str(ROOT/"gofr_catalog.py"),"--serve"],
                    text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                    env={**os.environ,"XDG_CACHE_HOME":temp}) as p:
                assert json.loads(p.stdout.readline())["event"]=="ready"
                launches.append((time.perf_counter_ns()-start)/1e6)
                for i,q in enumerate(QUERIES):
                    event_time = time.perf_counter_ns()
                    p.stdin.write(json.dumps({"op":"search","id":i,"text":q})+"\n")
                    p.stdin.flush()
                    reply = json.loads(p.stdout.readline())
                    assert reply["id"]==i and "data" in reply
                    now = time.perf_counter_ns()
                    if i==0:
                        firsts.append((now-start)/1e6)
                    else:
                        exchanges.append((now-event_time)/1e6)
                p.stdin.close()
                assert p.wait(timeout=5)==0
        return {"scope":"Synthetic fixture. No GNOME Software, Flutter frames, network or package transactions.",
                "python":platform.python_version(),"sqlite":sqlite3.sqlite_version,"arch":platform.machine(),
                "unique_apps":n,"source_variants":2*n,"database_bytes":path.stat().st_size,
                "one_shot_fixture_build_ms":build_ms,"process_to_ready_warm_disk":summary(launches),
                "process_to_first_page_warm_disk":summary(firsts),"warm_ipc_search":summary(exchanges),
                "warm_core_search":summary([v for q in by_query.values() for v in q]),
                "warm_core_search_by_query":{k:summary(v) for k,v in by_query.items()},
                "warm_details":summary(details),"warm_pages":summary(pages),
                "max_helper_rss_kib":resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                "raw_ms":{"launch":launches,"first_page":firsts,"ipc":exchanges,"query":by_query,
                          "detail":details,"page":pages}}


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apps",type=int,default=10000)
    parser.add_argument("--runs",type=int,default=20)
    parser.add_argument("--processes",type=int,default=10)
    args=parser.parse_args()
    if min(args.apps,args.runs,args.processes)<1:
        parser.error("All counts must be positive")
    print(json.dumps(run(args.apps,args.runs,args.processes),indent=2))
