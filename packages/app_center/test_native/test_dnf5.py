# SPDX-License-Identifier: GPL-3.0-only
"""DNF5 catalog fixture tests; never connects to a privileged package service."""

from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "native"))

import gofr_catalog as cat
import gofr_dnf5 as dnf5


def row(*, name="gimp", arch="x86_64", version="3.0-1.fc45", installed=True):
    return dnf5.Package.parse({
        "name": name, "evr": version, "arch": arch, "is_installed": installed,
        "repo_id": "@System" if installed else "updates",
    })


class FakeDaemon:
    def __init__(self, installed, updates=()):
        self.installed = installed
        self.updates = updates
        self.events = []

    @contextmanager
    def session(self, *, available=False):
        self.events.append(("open", available))
        try:
            yield available
        finally:
            self.events.append(("close", available))

    def packages(self, path, scope):
        self.events.append(("list", path, scope))
        result = self.installed if scope == "installed" else self.updates
        if isinstance(result, Exception):
            raise result
        return result


class DnfInventoryTests(unittest.TestCase):
    def test_launch_reads_only_installed_repo_and_preserves_arch(self):
        first, second = row(), row(arch="i686")
        daemon = FakeDaemon((first, second))
        provider, installed, upgrades, warning = dnf5.inventory(daemon)
        self.assertEqual((provider, installed, upgrades, warning),
                         ("dnf5daemon", {"gimp": [first, second]}, {}, ""))
        self.assertEqual(daemon.events, [("open", False), ("list", False, "installed"),
                                         ("close", False)])
        self.assertEqual(first.get_id(), "gimp;3.0-1.fc45;x86_64;installed")

    def test_empty_or_malformed_inventory_does_not_mean_uninstalled(self):
        for rows in ([], [row(installed=False)]):
            with self.subTest(rows=rows):
                with self.assertRaisesRegex(RuntimeError, "installed RPM inventory"):
                    dnf5.inventory(FakeDaemon(rows))
        with self.assertRaises(ValueError):
            dnf5.Package.parse({"name": "gimp", "evr": "3.1", "arch": "x86_64",
                                "repo_id": "@System", "is_installed": False})

    def test_explicit_updates_have_a_separate_scope_and_preserve_installed_on_failure(self):
        first = row()
        daemon = FakeDaemon((first,), (row(version="3.2-1.fc45", installed=False),))
        _, installed, updates, warning = dnf5.inventory(daemon, updates=True)
        self.assertEqual(updates, {("gimp", "x86_64"): "3.2-1.fc45"})
        self.assertFalse(warning)
        self.assertEqual(daemon.events[-3:], [("open", True), ("list", True, "upgrades"),
                                              ("close", True)])
        daemon.updates = RuntimeError("offline")
        _, old, updates, warning = dnf5.inventory(daemon, updates=True)
        self.assertEqual(old, installed)
        self.assertFalse(updates)
        self.assertIn("offline", warning)

    def test_other_distribution_uses_only_packagekit(self):
        with (patch.object(cat.platform, "freedesktop_os_release", return_value={"ID": "debian"}),
              patch.object(cat, "packagekit_inventory", return_value=("aptcc", {}, {}, "")) as pk,
              patch.object(cat, "bundle_module") as native):
            self.assertEqual(cat.native_system_inventory()[0], "aptcc")
        pk.assert_called_once_with(updates=False)
        native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
