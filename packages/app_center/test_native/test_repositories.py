# SPDX-License-Identifier: GPL-3.0-only
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native"))
import gofr_repositories as repos


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.entry = {"id": "strata-software-testing", "name": "Tests",
                      "kind": "baseurl", "url": "https://example.org/rpm/$releasever/$basearch"}

    def current(self):
        directory = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            return repos.read_managed(directory, self.entry["id"], owner=os.getuid())
        finally:
            os.close(directory)

    def configure(self, verb, revision=None, **fields):
        repos.configure({"operation": verb, "revision": revision, "entry": self.entry | fields},
                        path=self.path, owner=os.getuid())

    def test_managed_lifecycle_and_stale_revision(self):
        self.configure("add")
        added = self.current()
        self.assertFalse(added["enabled"])
        self.configure("enable", added["revision"])
        enabled = self.current()
        self.assertTrue(enabled["enabled"])
        with self.assertRaisesRegex(ValueError, "changed"):
            self.configure("disable", added["revision"])
        with self.assertRaisesRegex(ValueError, "Disable"):
            self.configure("delete", enabled["revision"])
        self.configure("disable", enabled["revision"])
        self.configure("edit", self.current()["revision"], name="Revised")
        self.assertEqual(self.current()["entry"]["name"], "Revised")
        self.configure("delete", self.current()["revision"])
        self.assertIsNone(self.current())

    def test_admin_file_collision_is_preserved(self):
        contents = "[strata-software-testing]\nname=Owned by administrator\n"
        admin = self.path / "admin.repo"
        admin.write_text(contents)
        with self.assertRaisesRegex(ValueError, "already uses"):
            self.configure("add")
        self.assertEqual(admin.read_text(), contents)
        self.assertIsNone(self.current())

    def test_import_validates_every_section_and_enforces_disabled_signed_policy(self):
        data = ("[alpha]\nname=Alpha\nenabled=1\nbaseurl=https://example.org/rpm\n"
                "[beta]\nmetalink=https://example.org/metalink\nrepo_gpgcheck=1\n")
        alpha, beta = repos.parse_config(data, imported=True)
        self.assertEqual(alpha["id"], "strata-software-alpha")
        self.assertEqual(beta["kind"], "metalink")
        self.assertIn(b"enabled=0\ngpgcheck=1\nrepo_gpgcheck=1\n", repos.render(alpha, False))
        for invalid in ("gpgkey=https://example.org/key\n", "sslverify=0\n", "priority=8\n"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                repos.parse_config(data + invalid, imported=True)
