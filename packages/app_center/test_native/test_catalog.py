# SPDX-License-Identifier: GPL-3.0-only
import dataclasses
import gzip
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "native"))
import gofr_catalog as gc

RPM = gc.Source(component="org.gnome.Calculator.desktop", name="Calculator",
                provider="system", package="gnome-calculator", summary="Scientific arithmetic",
                categories="Utility", installed=True, version="46", update="47", backend="dnf5",
                package_id="gnome-calculator;46;x86_64;installed")
FLAT = gc.Source(component="org.gnome.Calculator", name="Calculator",
                 provider="flatpak", package="app/org.gnome.Calculator/x86_64/stable",
                 scope="user", origin="flathub", installed=False)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "temp.sqlite"
        self.service = gc.Bridge(self.path, lambda _: None)
        self.db = self.service.catalog
        self.addCleanup(self.db.close)
        self.db.replace("system", [RPM])
        self.db.replace("flatpak", [FLAT])

    def refresh_system(self, **domains):
        return self.db.refresh_system({"backend": "dnf5daemon", "adapter": "dnf5daemon",
                                       "domains": domains})

    def test_independent_snapshots_survive_metadata_and_inventory_outages(self):
        metadata = dataclasses.asdict(dataclasses.replace(RPM, origin="fedora"))
        self.refresh_system(metadata=("complete", [metadata], ""),
                            inventory=("complete", {"ids": [RPM.package_id], "backend": "dnf5daemon"}, ""))
        self.refresh_system(metadata=("unavailable", None, "Missing AppStream data"),
                            inventory=("complete", {"ids": [RPM.package_id], "backend": "dnf5daemon"}, ""))
        rpm = self.db.details(RPM.group)[0]
        self.assertTrue(rpm["installed"])
        self.assertTrue(rpm["stale"])
        system = next(row for row in self.db.status() if row["provider"] == "system")
        self.assertEqual(system["health"]["metadata"]["state"], "unavailable")
        self.assertEqual(system["health"]["inventory"]["state"], "complete")
        self.assertIsNotNone(system["health"]["metadata"]["synced"])
        self.refresh_system(metadata=("complete", [metadata], ""),
                            inventory=("busy", None, "Package manager busy"))
        self.assertTrue(self.db.search(view="installed", provider="system")["rows"])
        self.assertTrue(self.db.details(RPM.group)[0]["stale"])

    def test_exact_candidates_are_paged_and_discarded_after_authoritative_change(self):
        candidate_id = "gnome-calculator;47;x86_64;updates"
        candidates, _ = gc.candidate_rows(
            [candidate_id, "kernel;2:6.0-1;x86_64;updates",
             "libexample;2;i686;updates"], checked_repos={"updates"})
        self.refresh_system(metadata=("complete", [dataclasses.asdict(RPM)], ""),
                            inventory=("complete", {"ids": [RPM.package_id], "backend": "dnf5daemon"}, ""),
                            updates=("complete", candidates, ""))
        rpm = self.db.details(RPM.group)[0]
        self.assertEqual(rpm["update_package_id"], candidate_id)
        first = self.service.handle({"op": "system_updates", "limit": 1})
        second = self.service.handle({"op": "system_updates", "limit": 1, "offset": 1,
                                      "generation": first["generation"]})
        self.assertEqual(first["rows"][0]["name"], "kernel")
        self.assertTrue(first["more"])
        self.assertEqual(second["rows"][0]["arch"], "i686")
        self.assertFalse(second["more"])
        self.refresh_system(updates=("unavailable", None, "Offline"))
        self.assertEqual(self.db.details(RPM.group)[0]["update_package_id"], "")
        self.assertTrue(self.db.system_updates(0, 1)["rows"][0]["cached"])
        resumed = self.db.system_updates(1, 1, first["generation"])
        self.assertTrue(resumed["reset"])
        self.assertTrue(resumed["rows"][0]["cached"])
        self.refresh_system(updates=("complete", [], ""))
        self.assertFalse(self.db.system_updates(0, 1)["rows"])
        self.assertIsNone(self.db.details(RPM.group)[0]["update"])

    def test_changed_installed_inventory_invalidates_completed_update_check(self):
        candidate, _ = gc.candidate_rows(["gnome-calculator;47;x86_64;updates"])
        self.refresh_system(metadata=("complete", [dataclasses.asdict(RPM)], ""),
                            inventory=("complete", {"ids": [RPM.package_id], "backend": "dnf5daemon"}, ""),
                            updates=("complete", candidate, ""))
        replacement = RPM.package_id.replace(";46;", ";47;")
        self.refresh_system(inventory=("complete", {"ids": [replacement], "backend": "dnf5daemon"}, ""))
        system = next(row for row in self.db.status() if row["provider"] == "system")
        self.assertEqual(system["update_state"], "partial")
        self.assertEqual(self.db.details(RPM.group)[0]["update_package_id"], "")
        self.assertFalse(self.db.system_updates(0, 1)["rows"])

    def test_ambiguous_and_unchecked_candidates_have_no_action(self):
        candidates, ambiguous = gc.candidate_rows(
            ["gnome-calculator;47;x86_64;updates", "gnome-calculator;47;x86_64;other",
             "library;1;x86_64;other"], checked_repos={"updates"})
        self.assertTrue(ambiguous)
        self.refresh_system(metadata=("complete", [dataclasses.asdict(RPM)], ""),
                            inventory=("complete", {"ids": [RPM.package_id], "backend": "dnf5daemon"}, ""),
                            updates=("partial", candidates, "Ambiguous"))
        rpm = self.db.details(RPM.group)[0]
        self.assertEqual(rpm["update_package_id"], "")
        self.assertTrue(rpm["update_issue"])
        self.assertEqual(len(self.db.system_updates(0, 48)["rows"]), 3)

    def test_shared_app_id_unifies_without_merging_origins(self):
        variants = [FLAT, dataclasses.replace(FLAT, origin="fedora"),
                    dataclasses.replace(FLAT, scope="system:default"),
                    dataclasses.replace(FLAT, package=FLAT.package.replace("stable", "beta"))]
        self.db.replace("flatpak", variants + [FLAT])
        self.assertEqual(len(self.db.search()["rows"]), 1)
        self.assertEqual(len(self.db.details(RPM.group)), 5)

    def test_case_sensitive_ids_and_legacy_desktop_suffix(self):
        same = dataclasses.replace(FLAT, component=RPM.component.removesuffix(".desktop"))
        other = dataclasses.replace(FLAT, component=same.component.lower())
        self.db.replace("flatpak", [same, other])
        self.assertEqual(len(self.db.search()["rows"]), 2)
        self.assertEqual(len(self.db.details(RPM.group)), 2)
        self.assertEqual(len(self.db.details(other.group)), 1)

    def test_identical_provider_refresh_only_updates_health(self):
        other = dataclasses.replace(FLAT, component="org.other.Clock", name="Clock")
        self.assertTrue(self.db.replace("flatpak", [FLAT, other]))
        index = Mock(wraps=self.db._index)
        self.db._index = index
        self.assertFalse(self.db.replace("flatpak", [other, FLAT], "test warning", "Flatpak"))
        index.assert_not_called()
        self.assertIn("test warning", {s["warning"] for s in self.db.status()})
        self.assertEqual(len(self.db.search()["rows"]), 2)
        self.assertTrue(self.db.replace("flatpak", [FLAT, dataclasses.replace(other, name="Time")]))
        index.assert_called_once()
        self.assertEqual(self.db.search("Time")["rows"][0]["id"], other.group)

    def test_same_name_is_not_identity(self):
        other = dataclasses.replace(FLAT, component="org.other.Calc")
        self.db.replace("flatpak", [other])
        self.assertEqual(len(self.db.search("calc")["rows"]), 2)
        self.assertEqual(len(self.db.search("calc", "installed")["rows"]), 1)
        self.assertFalse(self.db.search("calc", "installed", "flatpak")["rows"])
        self.assertEqual(self.db.search(view="updates")["rows"][0]["id"], RPM.group)

    def test_query_is_literal_and_fields_are_searchable(self):
        for q in ("calC", "scien arit", "gnome-calcul", 'calc"*', "util"):
            self.assertEqual(len(self.db.search(q)["rows"]), 1, q)
        self.assertFalse(self.db.search("+++**'")["rows"])
        self.assertFalse(self.db.search("' OR sqlite_master --")["rows"])
        for kwargs in ({"view": "hidden"}, {"provider": "raw"}, {"limit": -1},
                       {"limit": 1000}, {"offset": -1}, {"query": "x"*300}):
            with self.assertRaises(ValueError):
                self.db.search(**kwargs)

    def test_passive_and_failed_refresh_keep_only_unchanged_update_identities(self):
        current = dataclasses.replace(FLAT, installed=True, version="1", commit="a"*64)
        self.db.replace("flatpak", [dataclasses.replace(current, update="Available")],
                        updates=gc.UpdateCheck("complete", 1, 1))
        self.db.replace("flatpak", [current])
        self.assertEqual(self.db.details(current.group)[1]["update"], "Available")
        self.db.replace("flatpak", [current], updates=gc.UpdateCheck("unavailable", warning="offline"))
        self.assertTrue(self.db.search(view="updates", provider="flatpak")["rows"])
        self.assertEqual(self.db.status()[0]["update_state"], "unavailable")
        self.db.replace("flatpak", [dataclasses.replace(current, version="2", commit="b"*64)])
        self.assertFalse(self.db.search(view="updates", provider="flatpak")["rows"])

    def test_successful_update_check_can_clear_only_its_scopes(self):
        app = dataclasses.replace(FLAT, installed=True, version="1")
        other_scope = dataclasses.replace(app, scope="system:default")
        self.db.replace("flatpak", [dataclasses.replace(r, update="Available") for r in (app, other_scope)],
                        updates=gc.UpdateCheck("complete", 2, 0))
        self.db.replace(
            "flatpak", [app, other_scope],
            updates=gc.UpdateCheck("partial", 0, 0, "user source unavailable", frozenset({"system:default"}))
        )
        candidates = {r["scope"]: r["update"] for r in self.db.details(app.group) if r["provider"]=="flatpak"}
        self.assertEqual(candidates, {"user": "Available", "system:default": None})

    def test_collection_only_uses_matching_apps_and_respects_source(self):
        modified = dataclasses.replace(FLAT, name="Graphics", component="org.example.Graphics")
        self.db.replace("flatpak", [modified])
        base = {"op":"search", "feature":True}
        self.assertEqual(self.service.handle(base)["feature"][0]["id"], modified.group)
        self.assertFalse(self.service.handle({**base, "source":"system"})["feature"])
        for patch in ({"text":"calc"}, {"view":"installed"}, {"offset":5}):
            self.assertNotIn("feature", self.service.handle({**base, **patch}))

    def test_paging_and_refresh_are_stable(self):
        entries = [dataclasses.replace(RPM, component=f"io.gofr.Suite{i}", name=f"Suite {i:02d}")
                   for i in reversed(range(17))]
        self.db.replace("system", entries)
        one = self.db.search("suite", limit=10)
        two = self.db.search("suite", offset=10, limit=10)
        self.assertTrue(one["more"])
        self.assertFalse(two["more"])
        self.assertEqual([row["name"] for row in one["rows"] + two["rows"]],
                         [f"Suite {i:02d}" for i in range(17)])
        self.db.replace("system", [RPM])
        self.assertEqual(self.db.search("suite")["rows"], [])

    def test_failed_and_invalid_refresh_preserve_cache(self):
        with self.assertRaises(ValueError):
            self.db.replace("system", [FLAT])
        self.db.failed("system", "Offline")
        self.assertTrue(self.db.search("calc")["rows"][0]["installed"])
        self.assertEqual(self.db.status()[-1]["warning"], "Offline")

    def test_preview_has_no_execute_capability(self):
        request = dict(op="preview", app=RPM.group, variant=RPM.key, action="update")
        plan = self.service.handle(request)
        self.assertFalse(plan["executable"])
        self.assertEqual(plan["target"], RPM.package_id)
        for patch in ({"op":"commit"}, {"op":"install"}, {"variant":"unknown"},
                      {"app":"wrong"}, {"action":"install"}):
            with self.assertRaises(ValueError):
                self.service.handle({**request, **patch})
        self.assertEqual(self.service.handle({**request, "variant":FLAT.key, "action":"install"})["origin"],
                         "flathub")
        self.assertEqual(self.db.details(RPM.group)[0]["version"], "46")

    def test_no_installation_state_means_no_plan(self):
        self.db.replace("system", [dataclasses.replace(RPM, installed=None)])
        with self.assertRaises(ValueError):
            self.db.preview(RPM.group, RPM.key, "install")

    def test_rpm_outage_preserves_verified_rows_only_and_blocks_review(self):
        available = dataclasses.replace(RPM, component="org.example.Other",
                                        package="other", installed=False, version="", update=None,
                                        package_id="")
        updated = dataclasses.replace(RPM, update_package_id="gnome-calculator;47;x86_64;updates")
        self.db.replace("system", [updated, available], "","dnf5", gc.UpdateCheck("complete", 1, 0))
        unknown = dataclasses.replace(RPM, installed=None, version="", update=None, package_id="")
        self.db.replace("system", [unknown, dataclasses.replace(available, installed=None)],
                        warning="PackageKit returned no packages", inventory_available=False)
        saved = next(r for r in self.db.details(RPM.group) if r["provider"] == "system")
        self.assertEqual((saved["installed"], saved["stale"], saved["update_package_id"]),
                         (True, True, updated.update_package_id))
        self.assertIsNone(self.db.details(available.group)[0]["installed"])
        self.assertEqual(self.db.status()[-1]["update_state"], "unavailable")
        self.assertEqual(self.db.status()[-1]["backend"], "dnf5")
        self.assertTrue(self.db.search(view="updates", provider="system")["rows"])
        with self.assertRaisesRegex(ValueError, "Verify current"):
            self.db.preview(RPM.group, saved["variant"], "remove")
        tx = gc.transaction_module()
        with self.assertRaisesRegex(tx.Rejected, "could not recheck"):
            tx.Selection.from_snapshot(RPM.group, saved["variant"], "remove", [saved])
        # Completely missing AppStream metadata still leaves last-known Browse entries.
        self.db.replace("system", [], warning="AppStream unreadable", inventory_available=False)
        self.assertTrue(self.db.search("other", provider="system")["rows"])
        # A successful zero-update check replaces the stale state, rather than
        # allowing an old diagnosis to dominate recovered native data.
        self.db.replace("system", [dataclasses.replace(RPM, update=None), available], "",
                        "dnf5", gc.UpdateCheck("complete", 0, 0), inventory_available=True)
        self.assertFalse(self.db.search(view="updates", provider="system")["rows"])
        self.assertFalse(self.db.details(RPM.group)[0]["stale"])
        self.assertEqual(self.db.status()[-1]["update_state"], "complete")

    def test_multiversion_rpm_identities_do_not_collide(self):
        old = dataclasses.replace(RPM, version="45", package_id="gnome-calculator;45;x86_64;installed")
        self.db.replace("system", [RPM, old])
        identities = {r["package_id"] for r in self.db.details(RPM.group) if r["provider"] == "system"}
        self.assertEqual(identities, {RPM.package_id, old.package_id})

    def test_refresh_does_not_block_search_or_duplicate_calls(self):
        gate, done = threading.Event(), threading.Event()
        def provider(updates):
            gate.wait(3)
            return [RPM], "", "dnf5"
        self.service.providers = {"system": provider}
        self.service.send = lambda event: done.set()
        self.assertTrue(self.service.refresh())
        self.assertFalse(self.service.refresh())
        self.assertTrue(self.db.search("calc")["rows"])
        gate.set()
        self.assertTrue(done.wait(5))

    def test_startup_refresh_can_leave_a_fresh_provider_alone(self):
        notices = threading.Event()
        system = Mock(return_value=([RPM], "", "dnf5"))
        flatpak = Mock(return_value=([FLAT], "", "libflatpak"))
        self.service.providers = {"system": system, "flatpak": flatpak}
        self.service.send = lambda _: notices.set()
        self.assertTrue(self.service.handle({"op": "refresh", "only": ["system"]})["started"])
        self.assertTrue(notices.wait(5))
        system.assert_called_once_with(updates=False)
        flatpak.assert_not_called()
        self.assertEqual(len(self.db.details(RPM.group)), 2)
        for invalid in ([], "system", ["other"], [{}], ["system", "flatpak", "system"]):
            with self.assertRaises(ValueError):
                self.service.handle({"op": "refresh", "only": invalid})

    def test_stdio_entry_point_uses_only_cache_for_search(self):
        env = {**os.environ, "XDG_CACHE_HOME":str(self.root)}
        requests = [{"op":"search","text":"calc","id":9}, {"op":"delete","id":10},
                    {"op":"status","id":11}]
        proc = subprocess.run([sys.executable, "-I", str(ROOT/"native/gofr_catalog.py"), "--serve"],
                              text=True, input="".join(json.dumps(r)+"\n" for r in requests),
                              env=env, capture_output=True, timeout=10, check=True)
        ready, result, denied, status = map(json.loads, proc.stdout.splitlines())
        self.assertEqual(ready["event"], "ready")
        self.assertEqual(result["data"]["rows"], [])
        self.assertIn("require a reviewed plan", denied["error"])
        self.assertFalse(status["data"]["busy"])


def fake_pk(*, locked=False, roles=32 | 512, filters=4, backend="dnf5"):
    control = Mock()
    control.props = NS(backend_name=backend, roles=roles, filters=filters, locked=locked)
    client = Mock(spec=["set_background", "set_interactive", "set_cache_age", "get_packages", "get_updates", "refresh_cache", "search_names"])
    for method, version in ((client.get_packages, "46"), (client.get_updates, "47")):
        package = Mock()
        package.get_name.return_value = RPM.package
        package.get_version.return_value = version
        package.get_arch.return_value = "x86_64"
        package.get_id.return_value = (RPM.package_id if version == "46"
                                       else "gnome-calculator;47;x86_64;updates")
        package.get_info.return_value = 1 if version == "46" else 3
        result = method.return_value
        result.get_package_array.return_value = [package]
        result.get_error_code.return_value = None
        result.get_exit_code.return_value = 1
    return NS(Control=NS(new=lambda:control), Client=NS(new=lambda:client),
              RoleEnum=NS(GET_PACKAGES=5, GET_UPDATES=9), FilterEnum=NS(INSTALLED=2),
              ExitEnum=NS(SUCCESS=1), InfoEnum=NS(INSTALLED=1))


class ProviderTests(unittest.TestCase):
    def test_packagekit_roles_and_explicit_update_request(self):
        pk = fake_pk()
        def lookup(**kwargs):
            return gc.packagekit_inventory(pk, **kwargs)
        data = lambda: [RPM, dataclasses.replace(RPM, package="other")]
        gc.system_sources(listing=data, inventory=lookup)
        client = pk.Client.new()
        client.get_updates.assert_not_called()
        client.set_interactive.assert_called_once_with(False)
        self.assertEqual(client.get_packages.call_args[0][0], 4)
        rows, warning, backend = gc.system_sources(updates=True, listing=data, inventory=lookup)
        self.assertEqual((rows[0].version, rows[0].update, warning, backend), ("46","47","","dnf5"))
        self.assertFalse(rows[1].installed)
        self.assertEqual(rows[0].update_package_id, "gnome-calculator;47;x86_64;updates")

    def test_capability_and_busy_do_not_fall_back_to_dnf(self):
        for pk in (fake_pk(locked=True), fake_pk(roles=0)):
            with self.assertRaises(RuntimeError):
                gc.packagekit_inventory(pk)
            pk.Client.new().get_packages.assert_not_called()
        pk = fake_pk(roles=32)
        self.assertIn("does not report", gc.packagekit_inventory(pk, updates=True)[-1])
        pk.Client.new().get_updates.assert_not_called()

    def test_dnf5_without_advertised_filters_still_uses_standard_api(self):
        pk = fake_pk(filters=0)
        self.assertEqual(gc.packagekit_inventory(pk)[1][RPM.package][0].get_version(), "46")
        pk.Client.new().get_packages.assert_called_once()
        unsupported = fake_pk(filters=0, backend="aptcc")
        with self.assertRaisesRegex(RuntimeError, "installed filter"):
            gc.packagekit_inventory(unsupported)
        unsupported.Client.new().get_packages.assert_not_called()

    def test_empty_or_noninstalled_packagekit_inventory_is_unknown(self):
        for empty in (True, False):
            pk = fake_pk(filters=0)
            result = pk.Client.new().get_packages.return_value
            if empty:
                result.get_package_array.return_value = []
            else:
                result.get_package_array.return_value[0].get_info.return_value = 2
            item = dataclasses.replace(RPM, installed=None)
            rows, warning, _ = gc.system_sources(
                listing=lambda: [item],
                inventory=lambda **kwargs: gc.packagekit_inventory(pk, **kwargs))
            self.assertIsNone(rows[0].installed)
            self.assertIn("Installation state unknown", warning)

    def test_packagekit_conflicting_update_origins_are_not_chosen_arbitrarily(self):
        pk = fake_pk()
        actual = pk.Client.new().get_updates.return_value.get_package_array.return_value[0]
        alternate = Mock()
        alternate.get_id.return_value = "gnome-calculator;47;x86_64;third-party"
        alternate.get_name.return_value = RPM.package
        alternate.get_arch.return_value = "x86_64"
        alternate.get_version.return_value = "47"
        alternate.get_info.return_value = 3
        pk.Client.new().get_updates.return_value.get_package_array.return_value = [actual, alternate]
        read = gc.system_sources(updates=True, listing=lambda: [RPM],
                                 inventory=lambda **kwargs: gc.packagekit_inventory(pk, **kwargs))
        self.assertTrue(read.rows[0].installed)
        self.assertFalse(read.rows[0].update_package_id)
        self.assertIsNone(read.rows[0].update)
        self.assertIn("ambiguous", read.updates.warning)

    def test_packagekit_failures_are_not_not_installed(self):
        pk = fake_pk()
        pk.Client.new().get_packages.return_value.get_exit_code.return_value = 2
        row = dataclasses.replace(RPM, installed=None)
        items, warning, _ = gc.system_sources(
            listing=lambda:[row], inventory=lambda **kwargs:gc.packagekit_inventory(pk, **kwargs))
        self.assertIsNone(items[0].installed)
        self.assertIn("unknown", warning)

    def test_packagekit_keeps_updates_when_inventory_is_unavailable(self):
        pk = fake_pk(roles=512, backend="aptcc")
        result = gc.read_packagekit(pk, updates=True)
        self.assertEqual(result["backend"], "aptcc")
        self.assertEqual(result["domains"]["inventory"][0], "unavailable")
        self.assertEqual(result["domains"]["updates"][0], "complete")
        pk.Client.new().get_packages.assert_not_called()
        pk.Client.new().refresh_cache.assert_not_called()

    def test_packagekit_positive_installed_capability_allows_available_filter(self):
        pk = fake_pk(backend="aptcc")
        pk.FilterEnum.NOT_INSTALLED = 3
        client = pk.Client.new()
        installed = client.get_packages.return_value
        available = client.get_updates.return_value
        available.get_package_array.return_value[0].get_summary.return_value = "Packaged calculator"
        client.get_packages.side_effect = (installed, available)
        state, data, warning = gc.read_packagekit(pk, browse=True)["domains"]["available"]
        self.assertEqual((state, warning), ("complete", ""))
        self.assertEqual(data["records"], [("gnome-calculator;47;x86_64;updates", "Packaged calculator")])
        self.assertEqual([call.args[0] for call in client.get_packages.call_args_list], [4, 8])
        client.refresh_cache.assert_not_called()

    def test_packagekit_available_name_lookup_does_not_enumerate_all_packages(self):
        pk = fake_pk(backend="aptcc")
        pk.FilterEnum.NOT_INSTALLED = 3
        pk.RoleEnum.SEARCH_NAME = 12
        pk.Control.new().props.roles |= 1 << 12
        client = pk.Client.new()
        client.search_names.return_value = client.get_updates.return_value
        client.search_names.return_value.get_package_array.return_value[0].get_summary.return_value = "Calculator"
        state, data, _ = gc.read_packagekit(pk, browse=True, available_query="calc")["domains"]["available"]
        self.assertEqual(state, "complete")
        self.assertEqual(data["records"], [("gnome-calculator;47;x86_64;updates", "Calculator")])
        self.assertEqual(client.search_names.call_args.args[:2], (8, ["calc"]))
        self.assertEqual(client.get_packages.call_args_list[0].args[0], 4)
        client.get_packages.assert_called_once()
        client.refresh_cache.assert_not_called()

    def test_packagekit_explicit_refresh_obeys_advertised_role(self):
        pk = fake_pk(backend="aptcc")
        result = gc.read_packagekit(pk, updates=True, repositories=True)
        self.assertEqual(result["domains"]["repositories"][0], "unsupported")
        client = pk.Client.new()
        client.refresh_cache.assert_not_called()
        pk.RoleEnum.REFRESH_CACHE = 12
        pk.Control.new().props.roles |= 1 << 12
        client.refresh_cache.return_value.get_error_code.return_value = None
        client.refresh_cache.return_value.get_exit_code.return_value = 1
        self.assertEqual(gc.read_packagekit(pk, updates=True, repositories=True)
                         ["domains"]["repositories"][0], "complete")
        self.assertIs(client.refresh_cache.call_args.args[0], False)

    def test_flatpak_scope_and_installed_only_origin_survive(self):
        def install(user):
            obj = Mock()
            obj.get_is_user.return_value = user
            obj.get_id.return_value = "default"
            obj.list_remotes.return_value = []
            ref = Mock()
            for key, value in dict(origin="flathub", name=FLAT.component, commit="a"*64,
                                   latest_commit="a"*64, installed_size=567, kind=0,
                                   appdata_name=FLAT.name, appdata_version="47", appdata_summary="",
                                   appdata_license="GPL-3.0").items():
                getattr(ref,"get_"+key).return_value = value
            ref.format_ref.return_value = FLAT.package
            obj.list_installed_refs_by_kind.return_value = [ref]
            runtime = Mock()
            runtime.get_kind.return_value = 1
            runtime.get_origin.return_value = "flathub"
            runtime.format_ref.return_value = "runtime/org.test.Platform/x86_64/47"
            obj.list_installed_refs_for_update.return_value = [ref, runtime]
            return obj
        user, system = install(True), install(False)
        fp = NS(Installation=NS(new_user=lambda _: user),
                get_system_installations=lambda _: [system], RefKind=NS(APP=0, RUNTIME=1))
        query = Mock(side_effect=lambda inst: inst.list_installed_refs_for_update(None))
        result = gc.flatpak_sources(fp=fp, updates=True, locations=lambda: (True, True), find_updates=query)
        rows, warning, _ = result
        self.assertFalse(warning)
        self.assertEqual({row.scope for row in rows}, {"user","system:default"})
        self.assertEqual({row.update for row in rows}, {"Available"})
        self.assertEqual({row.package for row in rows}, {FLAT.package})
        self.assertEqual((result.updates.state, result.updates.apps, result.updates.other),
                         ("complete", 2, 2))
        self.assertEqual([call.args[0] for call in query.call_args_list], [user, system])
        query.reset_mock()
        passive = gc.flatpak_sources(fp=fp, locations=lambda: (True, True), find_updates=query)
        self.assertIsNone(passive.updates)
        query.assert_not_called()
        query.side_effect = lambda inst: (inst.list_installed_refs_for_update(None)
                                         if inst is system else (r for r in ()).throw(OSError("offline")))
        partial = gc.flatpak_sources(fp=fp, updates=True, locations=lambda: (True, True), find_updates=query)
        self.assertEqual((partial.updates.state, partial.updates.apps, partial.updates.other),
                         ("partial", 1, 1))
        self.assertEqual(partial.updates.checked_scopes, frozenset({"system:default"}))

    def test_absent_flatpak_is_not_initialized(self):
        api = Mock()
        rows, warning, backend = gc.flatpak_sources(fp=api, locations=lambda: (False, False))
        self.assertEqual((rows, backend), ([], "libflatpak"))
        self.assertIn("No existing", warning)
        api.Installation.new_user.assert_not_called()
        api.get_system_installations.assert_not_called()

    def test_metadata_cannot_load_arbitrary_png_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "icons"
            root.mkdir()
            good = root / "ok.png"
            other = root.parent / "private.png"
            link = root / "link.png"
            good.write_bytes(b"valid path")
            other.write_bytes(b"unrelated")
            link.symlink_to(other)
            self.assertEqual(gc.local_icon(good, [root]), str(good))
            for path in (other, link, "https://remote.example/a.png", "../private.png", ""):
                self.assertFalse(gc.local_icon(path, [root]))

    def test_real_local_distribution_catalog_uses_appstream_ids(self):
        try:
            AS = gc.load_gi("AppStream")
        except (ImportError, ValueError):
            self.skipTest("Requires AppStream 1.0 typelib")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "xml").mkdir()
            (root / "xml/fedora.xml").write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
                <components version="1.0" origin="fedora">
                  <component type="desktop-application">
                    <id>io.gofr.Sample</id><name>Clock</name><summary>Sample app</summary>
                    <pkgname>gofr-clock</pkgname>
                    <pkgname>gofr-clock-optional</pkgname>
                    <bundle type="flatpak">app/io.gofr.Sample/x86_64/stable</bundle>
                    <launchable type="desktop-id">io.gofr.Sample.desktop</launchable>
                  </component>
                </components>""")
            pool = AS.Pool.new()
            pool.set_flags(AS.PoolFlags.NONE)
            pool.add_extra_data_location(tmp, AS.FormatStyle.CATALOG)
            rows = list(gc.native_appstream(pool))
            self.assertEqual({(r.component, r.package, r.origin) for r in rows},
                             {("io.gofr.Sample", "gofr-clock", "fedora"),
                              ("io.gofr.Sample", "gofr-clock-optional", "fedora")})
            self.assertIsNone(rows[0].installed)
            self.assertIn("io.gofr.Sample", rows[0].metadata_id)

    def test_real_appstream_flatpak_cache_parser(self):
        try:
            gc.load_gi("AppStream")
        except (ImportError, ValueError):
            self.skipTest("Requires AppStream 1.0 typelib")
        example = b"""<?xml version="1.0" encoding="UTF-8"?>
        <components version="1.0" origin="fixture">
        <component type="desktop-application">
        <id>io.gofr.Sample</id><name>Desk Clock</name>
        <summary>Show the local time</summary>
        <description><p>Local only.</p><p>Useful features:</p><ul><li>Clock</li><li>Timer</li></ul></description>
        <screenshots><screenshot type="default">
          <caption>Local clock</caption>
          <image type="source" width="800" height="600">https://media.example.test/clock.png</image>
         </screenshot><screenshot>
          <image type="source">file:///tmp/private.png</image>
         </screenshot></screenshots>
        <bundle type="flatpak">app/io.gofr.Sample/x86_64/stable</bundle>
        <bundle type="flatpak">app/io.gofr.Sample/x86_64/beta</bundle>
        </component></components>"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"appstream.xml.gz"
            path.write_bytes(gzip.compress(example))
            icon = path.parent / "icons/128x128/io.gofr.Sample.png"
            icon.parent.mkdir(parents=True)
            icon.write_bytes(b"cached icon")
            rows = list(gc.flatpak_catalog(path, "user", "test", "x86_64"))
            self.assertEqual({r.package.rsplit("/", 1)[-1] for r in rows}, {"stable", "beta"})
            self.assertEqual(rows[0].name, "Desk Clock")
            self.assertIn("Local only.\n\nUseful features:", rows[0].description)
            self.assertIn("• Clock", rows[0].description)
            self.assertEqual(rows[0].screenshots, (
                gc.Screenshot("Local clock", "https://media.example.test/clock.png"),))
            self.assertEqual(rows[0].icon, str(icon))
            self.assertEqual(list(gc.flatpak_catalog(path, "user", "test", "aarch64")), [])


if __name__ == "__main__":
    unittest.main()
