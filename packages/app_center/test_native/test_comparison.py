# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import compare_presented as cp


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.a = {**dict.fromkeys(cp.MATCH, "fixture"), "metric":"typed-results",
                  "instrument":"external-video", "pair":"one", "product":"gofr", "build":"a",
                  "outcome":"ok", "ms":"13"}
        self.b = {**self.a, "product":"gnome-software", "build":"b", "ms":"17"}

    def test_reject_missing_or_mismatched_endpoints(self):
        for trial in ([self.a], [self.a, self.a, self.b],
                      [self.a, {**self.b, "catalog":"different"}],
                      [self.a, {**self.b, "cache":"different"}],
                      [self.a, {**self.b, "instrument":"build-callback"}],
                      [self.a, {**self.b, "ms":"NaN"}]):
            with self.assertRaises(ValueError):
                cp.compare(trial)

    def test_readiness_warning_and_failures_not_filled_as_zero(self):
        group = cp.compare([self.a, self.b])["groups"][0]
        self.assertEqual(group["median_paired_difference_ms_gofr_minus_gnome"], -4)
        self.assertIn("warning", group)
        group = cp.compare([self.a, {**self.b, "outcome":"timeout", "ms":""}])["groups"][0]
        self.assertEqual(group["complete_pairs"], 0)
        self.assertEqual(group["failures"]["gnome-software"], 1)
        self.assertIsNone(group["median_paired_difference_ms_gofr_minus_gnome"])
