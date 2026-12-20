# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
from profile_session import analyze, decode, tree_kib


class ProfileTests(unittest.TestCase):
    def test_allowlist(self):
        self.assertIsNone(decode("not JSON", 1))
        self.assertIsNone(decode('{"event":"unknown","us":0}', 2))
        event = decode('{"event":"input","us":5,"ticket":10,"text":"private"}', 4)
        self.assertEqual(event, {"event":"input","us":5, "ticket":10, "observed_ms":4})

    def test_typed_results_are_matched_without_polluting_startup_or_paging(self):
        events = []
        def emit(name, ms, **fields):
            events.append({"event":name,"us":ms*1000,"observed_ms":ms+10,**fields})
        emit("shell-built", 15)
        emit("dispatch", 18, ticket=1, offset=0)
        emit("results-built", 20, ticket=1)
        emit("input", 200, ticket=2)
        emit("search-superseded", 210)
        emit("input", 210, ticket=3)
        emit("dispatch", 275, ticket=3, offset=0)
        emit("stale-dropped", 277, ticket=2)
        emit("results-built", 279, ticket=3)
        emit("dispatch", 289, ticket=4, offset=48)
        emit("results-built", 294, ticket=4)
        emit("details-request", 300)
        emit("details-built", 313)
        emit("catalog-refresh", 360, provider="system", read_ms=100, total_ms=175, count=5,
             index_ms=35, reused_index=True)
        result = analyze({"hz":60,"events":events,"cache":"warm"})
        self.assertEqual(result["startup_observed_ms"]["results-built"], 30)
        typed = result["input_to_results_build_including_debounce"]
        self.assertEqual((typed["n"],typed["median_ms"]), (1,69))
        self.assertEqual(result["dispatched_typed_query_to_results_build"]["median_ms"], 4)
        self.assertEqual(result["discarded_responses"], 1)
        self.assertEqual(result["details_request_to_build"]["median_ms"], 13)
        self.assertEqual(result["refreshes"][0]["read_ms"], 100)
        self.assertEqual(result["refreshes"][0]["index_ms"], 35)
        self.assertTrue(result["refreshes"][0]["reused_index"])
        self.assertIsNone(result["sampled_tree_memory_kib"]["peak_pss"])

    def test_batched_timings_exclude_non_scroll_frames(self):
        events = [{"event":"scroll-start","us":1500,"frame_id":10},
                  {"event":"scroll-end","us":20000,"frame_id":11}]
        events += [{"event":"frame","us":90000, "build_us": 26000 if i != 11 else 3000,
                    "raster_us":1200, "total_us":29000, "frame_id":i, "vsync_us":16667*i}
                   for i in (9,10,11,12)]
        result = analyze({"hz":60,"events":events,"cache":"warm"})["scroll"]
        self.assertEqual((result["frames"],result["build_or_raster_over_budget"]), (2,1))
        self.assertEqual(result["vsync_intervals"]["median_ms"],16.667)

    def test_memory_counts_only_own_descendants_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for pid in (3,4,5):
                path=root/str(pid)
                children=path/"task"/str(pid)/"children"
                children.parent.mkdir(parents=True)
                children.write_text("4 4" if pid==3 else "")
                (path/"smaps_rollup").write_text(f"Rss: {pid*2} kB\nPss: {pid} kB\n")
            self.assertEqual(tree_kib(3,root),{"rss":14,"pss":7,"processes":2})
            self.assertIsNone(tree_kib(9,root))
