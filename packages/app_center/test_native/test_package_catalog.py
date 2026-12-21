# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native"))
import gofr_catalog as catalog
import gofr_transactions as transactions


class PackageCatalogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "catalog.sqlite"
        self.db = catalog.Catalog(self.path)
        self.addCleanup(self.db.close)

    def publish(self, backend="dnf5daemon", *, available="complete"):
        self.db.refresh_system({
            "backend": backend,
            "adapter": backend,
            "domains": {
                "metadata": ("unavailable", None, "AppStream missing"),
                "inventory": ("complete", {"ids": ["console-tool;1-1;x86_64;installed:fedora"]}, ""),
                "available": (available, {"records": [("library;1-1;noarch;fedora", "Library")],
                                          "trusted": ["fedora"]} if available == "complete" else None, ""),
                "updates": ("complete", [{"id": "console-tool;2-1;x86_64;updates",
                                          "name": "console-tool", "version": "2-1", "arch": "x86_64",
                                          "repo": "updates", "issue": ""}], ""),
            },
        })

    def test_package_only_browse_update_and_generation_without_appstream(self):
        self.publish()
        available = self.db.package_page({"view": "available", "repo": "fedora"})
        row, = available["rows"]
        self.assertEqual(row["name"], "library")
        self.assertTrue(row["writable"])
        self.assertEqual(self.db.package_details(row["id"]), [row])
        self.assertEqual(self.db.search()["rows"], [])
        updated, = self.db.package_page({"view": "updates", "additional": True})["rows"]
        self.assertEqual(updated["update_package_id"], "console-tool;2-1;x86_64;updates")
        self.assertEqual(self.db.status()[0]["package_actions"], 1)

        self.publish(available="unavailable")
        stale = self.db.package_page({"view": "available", "offset": 48,
                                      "generation": available["generation"]})
        self.assertTrue(stale["reset"])
        self.assertTrue(stale["rows"][0]["stale"])

    def test_batch_includes_package_only_even_when_appstream_is_unavailable(self):
        self.publish()
        bridge = catalog.Bridge(self.path, lambda _: None, tx_api=transactions,
                                transactions=transactions.Reviews(
                                    {"system": SimpleNamespace(plan_updates=True)}))
        self.addCleanup(bridge.close)
        selections, skipped = bridge._update_selections(self.db)
        selected, = selections
        self.assertEqual((selected.package, selected.kind, skipped), ("console-tool", "rpm", 0))

    def test_packagekit_has_read_only_inventory_and_updates(self):
        self.publish(backend="packagekit")
        self.assertTrue(all(not row["writable"] for row in self.db.package_page({})["rows"]))
        self.assertEqual(self.db.status()[0]["package_actions"], 0)
