# SPDX-License-Identifier: GPL-3.0-only
"""No test in this module uses GI, a system bus, native services or packages."""
from collections import deque
from contextlib import redirect_stdout
import contextlib
import dataclasses
import io
import json
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "native"))
import gofr_catalog as cat
import gofr_transactions as tx


RPM = cat.Source("io.test.Editor", "Editor", "system", "editor", origin="fedora", installed=False)
FLAT = cat.Source("io.test.Editor", "Editor", "flatpak", "app/io.test.Editor/x86_64/stable",
                  origin="flathub", scope="user", installed=False)
RUNTIME = "runtime/org.test.Platform/x86_64/47"
A, B = "a"*64, "b"*64


def select(row, action="install"):
    return tx.Selection.from_snapshot(
        row.group, row.key, action, [dict(dataclasses.asdict(row), variant=row.key)])


def cancellable():
    return Mock(cancel=Mock())


GIO = NS(Cancellable=NS(new=cancellable))


class StartupTests(unittest.TestCase):
    def run_helper(self, flags=(), *, uid=1000, backend="packagekit"):
        # Test the real launcher defaults against fake adapters. No GI package
        # library or native daemon is loaded, even on machines that have them.
        adapters = Mock()
        api = NS(PackageKit=Mock(return_value=adapters.system),
                 Dnf5=Mock(return_value=adapters.system),
                 Flatpak=Mock(return_value=adapters.flatpak),
                 Reviews=tx.Reviews, Rejected=tx.Rejected)
        source = io.BytesIO()
        output = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(sys, "argv", ["gofr_catalog", "--serve", *flags]),
            patch.object(sys, "stdin", NS(buffer=source)),
            patch.object(cat.os, "geteuid", return_value=uid),
            patch.object(cat.os, "umask"),
            patch.object(cat, "rpm_backend", return_value=backend),
            patch.object(cat, "native_dnf5", return_value=NS(BACKEND="dnf5daemon")),
            patch.object(cat, "cache_path", return_value=Path(directory) / "db"),
            patch.object(cat, "transaction_module", return_value=api) as load,
            patch.object(cat, "load_gi", side_effect=lambda name: NS(name=name)) as gi,
            patch.dict(sys.modules, {"gi.repository": NS(Gio=GIO, GLib=NS())}),
            redirect_stdout(output),
        ):
            self.assertEqual(cat.main(), 0)
        return [json.loads(line) for line in output.getvalue().splitlines()], adapters, load, gi

    def test_default_startup_offers_review_but_does_not_plan_or_apply(self):
        events, adapters, load, gi = self.run_helper()
        self.assertEqual(events[0]["transaction_providers"], ["flatpak"])
        self.assertEqual(events[0]["transaction_warning"], "")
        self.assertEqual(len(events), 1)
        self.assertEqual(adapters.mock_calls, [])
        load.assert_called_once()
        self.assertEqual([call.args[0] for call in gi.call_args_list],
                         ["Flatpak"])

    def test_fedora_registers_only_dnf5_daemon_and_flatpak(self):
        events, adapters, _, gi = self.run_helper(backend="dnf5daemon")
        self.assertEqual(events[0]["rpm_backend"], "dnf5daemon")
        self.assertEqual(events[0]["transaction_providers"], ["flatpak", "system"])
        self.assertEqual(adapters.mock_calls, [])
        self.assertEqual([call.args[0] for call in gi.call_args_list], ["Flatpak"])

    def test_explicit_read_only_and_root_do_not_load_transaction_module(self):
        for flags, uid in ((("--read-only",), 1000),
                           (("--experimental-transactions", "--read-only"), 1000),
                           ((), 0)):
            with self.subTest(flags=flags, uid=uid):
                events, adapters, load, gi = self.run_helper(flags, uid=uid)
                self.assertEqual(events[0]["transaction_providers"], [])
                self.assertEqual(adapters.mock_calls, [])
                load.assert_not_called()
                gi.assert_not_called()
                if uid == 0:
                    self.assertIn("cannot run as root", events[0]["transaction_warning"])


class LocalReviewsTests(unittest.TestCase):
    def setUp(self):
        self.adapter = Mock()
        self.now = 0.0
        self.reviews = tx.Reviews({"flatpak": self.adapter}, clock=lambda: self.now)
        self.selected = select(FLAT)
        self.plan = tx.Plan(self.selected, "fake", (
            tx.Change("install", FLAT.package, FLAT.component, A, "x86_64", "flathub", "stable", True),
        ), True, "test")
        self.adapter.plan.return_value = self.plan
        self.adapter.apply.side_effect = lambda _, progress, guard: (guard(), progress("applying", 50))
        self.lookup = Mock(return_value=self.selected)
        self.report = Mock()

    def stage(self):
        payload = self.reviews.stage(self.selected)
        self.assertTrue(payload["executable"])
        self.assertFalse(payload["dependency_count"])
        return payload["ticket"]

    def accept(self, token):
        return self.reviews.accept(token, self.lookup, self.report)

    def test_requires_preparation_and_exact_confirmation_never_reusable(self):
        for forged in (None, "x"*32, True, ["x"*32]):
            with self.assertRaises(tx.Rejected):
                self.accept(forged)
        self.adapter.apply.assert_not_called()
        token = self.stage()
        self.assertEqual(self.accept(token)["status"], "applied")
        self.adapter.apply.assert_called_once()
        self.assertEqual(self.adapter.apply.call_args[0][0], self.plan)
        with self.assertRaises(tx.Rejected):
            self.accept(token)

    def test_cancel_expire_and_review_again_drop_old_tickets(self):
        first = self.stage()
        self.reviews.dismiss(first)
        with self.assertRaises(tx.Rejected):
            self.accept(first)
        first, second = self.stage(), self.stage()
        with self.assertRaises(tx.Rejected):
            self.accept(first)
        self.now = 90
        with self.assertRaisesRegex(tx.Rejected, "expired"):
            self.accept(second)
        self.adapter.apply.assert_not_called()

    def test_change_scope_branch_or_installed_state_never_reuses_approval(self):
        for fields in ({"scope": "system:default"}, {"package": FLAT.package.replace("stable", "beta")},
                       {"installed": True}, {"origin":"fedora"}, {"action":"update"}):
            token = self.stage()
            self.lookup.return_value = dataclasses.replace(self.selected, **fields)
            with self.assertRaisesRegex(tx.Rejected, "changed"):
                self.accept(token)
        self.adapter.apply.assert_not_called()

    def test_deadline_rechecked_on_native_boundary(self):
        token = self.stage()
        self.lookup.side_effect = lambda *_: self.advance_clock()
        with self.assertRaisesRegex(tx.Rejected, "expired"):
            self.accept(token)
        self.report.assert_not_called()
        self.assertIsNone(self.reviews.pending)

    def advance_clock(self):
        self.now = 95
        return self.selected

    def test_review_only_provider_never_issues_ticket(self):
        self.adapter.plan.return_value = dataclasses.replace(self.plan, executable=False)
        payload = self.reviews.stage(self.selected)
        self.assertFalse(payload["executable"])
        self.assertIsNone(payload["ticket"])
        self.assertIsNone(self.reviews.pending)
        self.adapter.apply.assert_not_called()

    def test_backend_failure_consumes_ticket_without_retries(self):
        token = self.stage()
        self.adapter.apply.side_effect = tx.Rejected("native-error", "failed", uncertain=True)
        with self.assertRaises(tx.Rejected) as caught:
            self.accept(token)
        self.assertTrue(caught.exception.uncertain)
        with self.assertRaises(tx.Rejected):
            self.accept(token)
        self.adapter.apply.assert_called_once()


class NativePackage:
    def __init__(self, pid, info="available"):
        self.pid, self.info = pid, info
    def get_id(self): return self.pid
    def get_info(self): return self.info
    def get_name(self): return self.pid.split(";")[0]


class Result:
    def __init__(self, packages=(), repos=(), exit="success", untrusted=False):
        self.packages, self.repos = packages, repos
        self.exit, self.untrusted = exit, untrusted
    def get_package_array(self): return self.packages
    def get_repo_detail_array(self): return self.repos
    def get_exit_code(self): return self.exit
    def get_error_code(self): return None
    def get_repo_signature_required_array(self): return ["fake-key"] if self.untrusted else []
    def get_eula_required_array(self): return []
    def get_media_change_required_array(self): return []


class FakePK:
    install_target = "editor;2.0-1;x86_64;updates"
    old_target = "editor;1.0-1;x86_64;fedora"
    extra = "spell;1.1-1;noarch;fedora"
    dependencies = [NativePackage(extra, "install")]

    def __init__(self, *, action="install"):
        self.flags = NS(SIMULATE=2, ONLY_TRUSTED=1)
        self.filters = NS(INSTALLED=1, NOT_INSTALLED=2, NEWEST=3, ARCH=4)
        self.roles = NS(RESOLVE=1, INSTALL_PACKAGES=2, GET_REPO_LIST=3,
                        GET_UPDATES=4, REMOVE_PACKAGES=5)
        self.props = NS(locked=False, version_major=1, version_minor=4, version_micro=1,
                        backend_name="dnf5", roles=62, distro_id="fedora;45;x86_64")
        self.control = Mock()
        self.control.props = self.props
        self.control.get_properties.return_value = True
        self.client = Mock()
        self.client.install_packages.side_effect = self.install
        self.client.remove_packages.side_effect = self.remove
        self.client.resolve.side_effect = self.resolve
        self.client.get_updates.side_effect = self.get_updates
        self.client.get_repo_list.side_effect = self.get_repo_list
        self.client.update_packages.side_effect = AssertionError("Never use this write role")
        self.plan_action = action
        self.plan_override = None
        self.failure = None
        self.calls = []
        self.apply_count = 0
        self.success_without_change = False
        self.drop_dependency = False
        self.repo_ids = ["fedora", "updates"]
        self.targets = [self.install_target]
        self.pk = NS(TransactionFlagEnum=self.flags, FilterEnum=self.filters,
                     RoleEnum=self.roles, ExitEnum=NS(SUCCESS="success"),
                     Control=NS(new=lambda: self.control), Client=NS(new=lambda: self.client))

    def resolve(self, mask, packages, *args):
        if mask == 1 << self.filters.INSTALLED:
            if self.apply_count and not self.success_without_change:
                assert packages == ["editor", "spell"]
                files = [NativePackage(self.install_target,"installed")]
                if not self.drop_dependency:
                    files.append(NativePackage(self.extra,"installed"))
                return Result(files)
            return Result([NativePackage(self.old_target, "installed")] if self.plan_action != "install" else [])
        assert packages == ["editor"]
        return Result([NativePackage(identifier) for identifier in self.targets])

    def get_updates(self, mask, *args):
        return Result([NativePackage(identifier, "enhancement") for identifier in self.targets])

    def get_repo_list(self, mask, *args):
        return Result(repos=[NS(get_id=lambda ident=i: ident, get_enabled=lambda: True) for i in self.repo_ids])

    def install(self, flags, packages, *args):
        self.calls.append(("install", flags, packages))
        if flags & (1 << self.flags.SIMULATE) != 0:
            if self.failure:
                return self.failure
            if self.plan_override is not None:
                return Result(self.plan_override)
            return Result([NativePackage(packages[0], self.plan_action), *self.dependencies])
        self.apply_count += 1
        assert flags == 1 << self.flags.ONLY_TRUSTED
        report = args[1]
        report(NS(get_percentage=lambda:37), None, None)
        return self.failure or Result()

    def remove(self, flags, packages, allow_deps, autoremove, *args):
        self.calls.append(("remove", flags, packages))
        assert flags & (1 << self.flags.SIMULATE) and not (allow_deps or autoremove)
        return Result([NativePackage(packages[0], "remove")])

    def adapter(self):
        return tx.PackageKit(self.pk, GIO, arch=lambda:"x86_64")

    def selected(self):
        if self.plan_action == "install":
            return select(RPM)
        installed = dataclasses.replace(RPM, installed=True, version="1.0-1", update="2.0-1",
                                        package_id=self.old_target, scope="system:x86_64")
        return select(installed, self.plan_action)


class PackageKitTests(unittest.TestCase):
    def test_exact_install_only_trusted_keeps_dependencies_visible_and_rechecks(self):
        fake = FakePK()
        adapter = fake.adapter()
        plan = adapter.plan(fake.selected())
        self.assertTrue(plan.executable)
        self.assertEqual(plan.payload()["dependency_count"],1)
        self.assertEqual(plan.changes[0].version,"2.0-1")
        self.assertEqual(plan.changes[0].arch,"x86_64")
        self.assertEqual(plan.changes[1].target, fake.extra)
        self.assertEqual(fake.apply_count,0)
        progress = Mock()
        adapter.apply(plan, progress, Mock())
        self.assertEqual(fake.apply_count,1)
        self.assertEqual(fake.calls,[("install",6,[fake.install_target])]*2 + [("install",2,[fake.install_target])])
        progress.assert_any_call("applying",37)

    def test_changed_app_or_dependency_does_not_make_a_commit_call(self):
        for mutation in ("arch", "candidate", "dependency", "removal"):
            fake = FakePK()
            adapter = fake.adapter()
            plan = adapter.plan(fake.selected())
            if mutation == "arch":
                fake.targets = [fake.install_target.replace("x86_64","i686")]
            if mutation == "candidate":
                fake.targets = [fake.install_target.replace("2.0-1","3.0-1")]
            if mutation == "dependency":
                fake.dependencies = [NativePackage(fake.extra.replace("1.1-1","1.2-1"), "install")]
            if mutation == "removal":
                fake.dependencies = [NativePackage(fake.extra,"remove")]
            with self.assertRaises(tx.Rejected):
                adapter.apply(plan, Mock(), Mock())
            self.assertEqual(fake.apply_count,0)

    def test_reported_rpm_success_requires_exact_installed_packages(self):
        for field in ("success_without_change", "drop_dependency"):
            fake = FakePK()
            setattr(fake,field,True)
            a = fake.adapter()
            with self.assertRaisesRegex(tx.Rejected,"not in the installed inventory") as error:
                a.apply(a.plan(fake.selected()),Mock(),Mock())
            self.assertTrue(error.exception.uncertain)
            self.assertEqual(fake.apply_count,1)

    def test_no_real_rpm_update_removal_or_non_additive_install(self):
        for action in ("update","remove"):
            fake = FakePK(action=action)
            a = fake.adapter()
            plan = a.plan(fake.selected())
            self.assertFalse(plan.executable)
            self.assertEqual(plan.changes[0].action, action)
            self.assertEqual(plan.changes[0].previous_version,"1.0-1")
            with self.assertRaises(tx.Rejected):
                a.apply(plan, Mock(), Mock())
            self.assertEqual(fake.apply_count,0)
            fake.client.update_packages.assert_not_called()
        fake = FakePK()
        fake.dependencies = [NativePackage(fake.extra,"remove")]
        plan = fake.adapter().plan(fake.selected())
        self.assertFalse(plan.executable)

    def test_capability_signed_repo_and_failures_checked_without_fallback(self):
        for failure in ("locked","old","apt","missing-role","needs-key","local", "ambiguous","empty","untrusted"):
            fake = FakePK()
            if failure == "locked":
                fake.props.locked = True
            if failure == "old":
                fake.props.version_minor = 3
            if failure == "apt":
                fake.props.backend_name = "aptcc"
            if failure == "missing-role":
                fake.props.roles ^= 1 << fake.roles.INSTALL_PACKAGES
            if failure == "needs-key":
                fake.failure = Result(untrusted=True)
            if failure == "local":
                fake.targets = ["editor;1-1;x86_64;local"]
                fake.repo_ids.append("local")
            if failure == "ambiguous":
                fake.targets += ["editor;2-1;noarch;fedora"]
            if failure == "empty":
                fake.targets = []
            if failure == "untrusted":
                fake.dependencies = [NativePackage(fake.extra, "untrusted")]
            with self.subTest(failure=failure):
                with self.assertRaises(tx.Rejected):
                    fake.adapter().plan(fake.selected())
                self.assertEqual(fake.apply_count,0)
        fake = FakePK()
        fake.targets = ["editor;2-1;x86_64;thirdparty"]
        fake.repo_ids.append("thirdparty")
        plan = fake.adapter().plan(fake.selected())
        self.assertFalse(plan.executable)
        self.assertEqual(plan.changes[0].origin,"thirdparty")


class FakeError(RuntimeError):
    def __init__(self, which="aborted"): self.which = which
    def matches(self, domain, code): return domain == "fake-flatpak" and self.which == code


class Operation:
    def __init__(self, ref=FLAT.package, kind="install", origin="flathub", commit=A, auth=False, skipped=False):
        self.ref, self.kind, self.repo, self.commit, self.auth = ref, kind, origin, commit, auth
        self.skipped = skipped
    def get_ref(self): return self.ref
    def get_commit(self): return self.commit
    def get_remote(self): return self.repo
    def get_operation_type(self): return self.kind
    def get_download_size(self): return 500
    def get_is_skipped(self): return self.skipped
    def get_requires_authentication(self): return self.auth


class FakeFlatpak:
    def __init__(self, *, scope="user", operations=None, installed=False):
        self.operations = operations or [Operation(), Operation(ref=RUNTIME)]
        self.commit_after_pre_auth = None
        self.go_wrong = None
        self.deployed = []
        self.success_without_change = False
        self.config = []
        self.signal_calls = []
        self.inst = Mock()
        self.inst.get_is_user.return_value = scope == "user"
        self.inst.get_id.return_value = "repo"
        self.inst.get_path.return_value = NS(get_path=lambda: "/test/" + scope)
        self.installed = {FLAT.package:(FLAT.origin,A)} if installed else {}
        self.inst.list_installed_refs_by_kind.side_effect = self.list_installed
        self.remote = Mock()
        self.remote.get_name.return_value = "flathub"
        self.remote.get_url.return_value = "https://fake-flatpak.invalid/repo/"
        self.remote.get_gpg_verify.return_value = True
        self.remote.get_disabled.return_value = False
        self.remote.get_collection_id.return_value = "org.test.FlatHub"
        self.inst.list_remotes_by_type.return_value = [self.remote]
        self.user_exists = scope == "user"
        self.system_exists = scope.startswith("system:")
        self.api = NS(Installation=NS(new_user=Mock(return_value=self.inst)),
                      RefKind=NS(APP="app", RUNTIME="runtime"),
                      RemoteType=NS(STATIC=0),
                      Error=NS(ABORTED="aborted",quark=lambda:"fake-flatpak"),
                      TransactionOperationType=NS(INSTALL="install", UPDATE="update", UNINSTALL="remove"),
                      get_system_installations=Mock(return_value=[self.inst]),
                      get_default_arch=lambda:"x86_64",
                      Transaction=NS(new_for_installation=lambda *_:self.native()))

    def list_installed(self, kind, _):
        return [
            NS(format_ref=lambda ref=ref:ref, get_origin=lambda origin=origin:origin,
               get_commit=lambda commit=commit:commit,get_appdata_version=lambda:"46")
            for ref,(origin,commit) in self.installed.items() if ref.startswith(kind+"/")
        ]

    def native(self):
        mock = Mock()
        mock.set_no_deploy.side_effect = lambda on: self.config.append(("no-deploy", on))
        callbacks = {}
        mock.connect.side_effect = lambda name, callback: callbacks.update({name:callback})
        mock.get_operations.side_effect = lambda: self.operations
        mock.add_install.side_effect = lambda *args: self.config.append(("install",args)) or True
        mock.add_update.side_effect = lambda *args: self.config.append(("update",args)) or True
        mock.add_uninstall.side_effect = lambda *args: self.config.append(("remove",args)) or True
        mock.set_disable_dependencies.side_effect = lambda on: self.config.append(("no-deps",on))
        mock.set_no_pull.side_effect = lambda on: self.config.append(("no-pull",on))
        mock.set_disable_related.side_effect = lambda on: self.config.append(("no-related",on))
        mock.set_force_uninstall.side_effect = lambda on: self.config.append(("force",on))
        mock.set_no_interaction.side_effect = lambda on: self.config.append(("interaction",on))
        mock.set_disable_prune.side_effect = lambda on: self.config.append(("no-prune",on))
        mock.set_disable_auto_pin.side_effect = lambda on: self.config.append(("no-auto-pin", on))
        def signal(name, *args):
            self.signal_calls.append(name)
            return callbacks[name](mock,*args)
        def run(_):
            if self.go_wrong == "missing-preauth":
                preauth = True
            else:
                if self.go_wrong and self.go_wrong != "partial":
                    signal(self.go_wrong)
                preauth = signal("ready-pre-auth")
            if self.commit_after_pre_auth:
                self.operations = self.commit_after_pre_auth
            if not preauth or not signal("ready"):
                raise FakeError()
            for op in self.operations:
                self.deployed.append(op.ref)
                if not self.success_without_change:
                    if op.kind == "remove":
                        self.installed.pop(op.ref, None)
                    else:
                        self.installed[op.ref] = op.repo, op.commit
                if self.go_wrong == "partial":
                    raise FakeError("disk-space")
                signal("operation-done")
            return True
        mock.run.side_effect = run
        return mock

    def adapter(self):
        return tx.Flatpak(self.api,GIO,lambda:(self.user_exists,self.system_exists))


class FlatpakTests(unittest.TestCase):
    def test_signals_do_not_deploy_in_preview_and_reuse_exact_plan(self):
        fake = FakeFlatpak()
        a = fake.adapter()
        selected = select(FLAT)
        plan = a.plan(selected)
        self.assertEqual(fake.signal_calls,["ready-pre-auth"])
        self.assertEqual(fake.deployed,[])
        self.assertIn(("no-deploy",True),fake.config)
        self.assertEqual(plan.payload()["download_bytes"],1000)
        self.assertEqual(plan.changes[1].branch,"47")
        self.assertEqual(plan.payload()["dependency_count"],1)
        a.apply(plan,Mock(),Mock())
        self.assertEqual(fake.deployed,[FLAT.package,RUNTIME])
        self.assertIn(("no-deploy",False),fake.config)

    def test_runtime_install_and_update_pin_and_bind_exact_commits(self):
        selected = dataclasses.replace(select(FLAT), kind="runtime", package=RUNTIME,
                                       commit=A, version=A[:12])
        fake = FakeFlatpak(operations=[Operation(ref=RUNTIME)])
        adapter = fake.adapter()
        plan = adapter.plan(selected)
        self.assertEqual(plan.changes[0].target, RUNTIME)
        self.assertFalse(fake.deployed)
        self.assertIn(("install", ("flathub", RUNTIME, None)), fake.config)
        self.assertIn(("no-auto-pin", False), fake.config)
        adapter.apply(plan, Mock(), Mock())
        self.assertEqual(fake.installed[RUNTIME], ("flathub", A))

        fake.operations = [Operation(ref=RUNTIME, kind="update", commit=B)]
        exact = dataclasses.replace(selected, installed=True, action="update", update=B[:12],
                                    update_package_id=B)
        adapter.apply(adapter.plan(exact), Mock(), Mock())
        self.assertEqual(fake.installed[RUNTIME], ("flathub", B))
        fake.installed[RUNTIME] = ("flathub", A)
        fake.operations = [Operation(ref=RUNTIME, kind="update", commit=A)]
        with self.assertRaises(tx.Rejected):
            adapter.plan(exact)

    def test_runtime_removal_refuses_installed_app_dependency(self):
        fake = FakeFlatpak(operations=[Operation(ref=RUNTIME, kind="remove")], installed=True)
        fake.installed[RUNTIME] = ("flathub", A)
        list_refs = fake.list_installed

        def with_metadata(kind, cancel):
            refs = list_refs(kind, cancel)
            for ref in refs:
                ref.get_name = lambda: "Test Editor"
                ref.load_metadata = lambda _cancel: b"[Application]\nruntime=org.test.Platform/x86_64/47\n"
            return refs

        fake.inst.list_installed_refs_by_kind.side_effect = with_metadata
        selected = dataclasses.replace(select(FLAT), kind="runtime", package=RUNTIME,
                                       installed=True, action="remove", version=A[:12], commit=A)
        adapter = fake.adapter()
        with self.assertRaisesRegex(tx.Rejected, "Test Editor uses"):
            adapter.plan(selected)
        self.assertFalse(fake.deployed)

    def test_update_batch_checks_both_apps_in_one_installation(self):
        other = dataclasses.replace(
            FLAT, component="io.test.Viewer", name="Viewer",
            package="app/io.test.Viewer/x86_64/stable",
        )
        choices = tuple(select(dataclasses.replace(app, installed=True, commit=A), "update")
                        for app in (FLAT, other))
        fake = FakeFlatpak(operations=[
            Operation(ref=app.package, kind="update", commit=B) for app in (FLAT, other)
        ], installed=True)
        fake.installed[other.package] = other.origin, A
        adapter = fake.adapter()
        plan = adapter.plan_updates(choices)
        self.assertEqual(fake.deployed, [])
        self.assertEqual({r.target for r in plan.changes if r.primary},
                         {app.package for app in (FLAT, other)})
        adapter.apply(plan, Mock(), Mock())
        self.assertEqual(fake.deployed, [FLAT.package, other.package])

    def test_ready_gate_catches_commit_or_dependency_changed_after_preauth(self):
        for alt in (Operation(commit=B), Operation(ref=RUNTIME.replace("47","48"))):
            fake = FakeFlatpak()
            a = fake.adapter()
            plan = a.plan(select(FLAT))
            fake.commit_after_pre_auth = [alt, Operation(ref=RUNTIME)] if alt.ref == FLAT.package else [Operation(),alt]
            with self.assertRaisesRegex(tx.Rejected,"changed"):
                a.apply(plan,Mock(),Mock())
            self.assertIn("ready",fake.signal_calls)
            self.assertFalse(fake.deployed)

    def test_rejects_wrong_source_auth_unsafe_remotes_and_new_remote_prompts(self):
        for risk in ("wrong-remote","auth","unsigned","auth-url","disabled","register","wrong-app","runtime-removal"):
            fake = FakeFlatpak()
            if risk == "wrong-remote":
                fake.operations = [Operation(origin="other")]
            if risk == "auth":
                fake.operations = [Operation(auth=True)]
            if risk == "unsigned":
                fake.remote.get_gpg_verify.return_value = False
            if risk == "auth-url":
                fake.remote.get_url.return_value = "https://fake-flatpak.invalid/repo/?access=credential"
            if risk == "disabled":
                fake.remote.get_disabled.return_value = True
            if risk == "register":
                fake.go_wrong = "add-new-remote"
            if risk == "wrong-app":
                fake.operations.append(Operation(ref=FLAT.package.replace("Editor","Other")))
            if risk == "runtime-removal":
                fake.operations.append(Operation(kind="remove",ref=RUNTIME))
            with self.subTest(risk=risk):
                with self.assertRaises(tx.Rejected):
                    fake.adapter().plan(select(FLAT))
                self.assertFalse(fake.deployed)

    def test_installed_update_and_remove_use_selected_system_scope(self):
        for verb in ("update","remove"):
            fake = FakeFlatpak(scope="system:repo",operations=[Operation(kind=verb,commit=B)],installed=True)
            a = fake.adapter()
            row = dataclasses.replace(FLAT,scope="system:repo",installed=True,version="46",commit=A)
            plan = a.plan(select(row,verb))
            self.assertEqual(plan.changes[0].version,B if verb=="update" else A)
            self.assertEqual(plan.changes[0].previous_version,A)
            self.assertEqual(plan.payload()["scope"],"system:repo")
            a.apply(plan,Mock(),Mock())
            fake.api.Installation.new_user.assert_not_called()
            if verb=="remove":
                self.assertTrue(all(x in fake.config for x in (
                    ("no-pull",True),("no-related",True),("no-prune",True),("force",False),
                )))
            if verb=="update":
                self.assertIn(("update",(FLAT.package,None,None)),fake.config)

    def test_missing_gate_expired_confirmation_and_partial_failure(self):
        fake = FakeFlatpak()
        a = fake.adapter()
        plan = a.plan(select(FLAT))
        fake.go_wrong = "missing-preauth"
        with self.assertRaisesRegex(tx.Rejected,"pre-deploy"):
            a.apply(plan,Mock(),Mock())
        self.assertFalse(fake.deployed)
        fake.go_wrong = None
        def expired(): raise tx.Rejected("expired","Expired")
        with self.assertRaisesRegex(tx.Rejected,"Expired"):
            a.apply(plan,Mock(),expired)
        self.assertFalse(fake.deployed)
        fake.go_wrong = "partial"
        with self.assertRaises(tx.Rejected) as caught:
            a.apply(plan,Mock(),Mock())
        self.assertTrue(caught.exception.uncertain)
        self.assertEqual(fake.deployed,[FLAT.package])

    def test_reported_flatpak_success_cannot_skip_expected_inventory(self):
        fake = FakeFlatpak()
        fake.success_without_change = True
        a = fake.adapter()
        with self.assertRaisesRegex(tx.Rejected,"could not be verified") as error:
            a.apply(a.plan(select(FLAT)),Mock(),Mock())
        self.assertTrue(error.exception.uncertain)

    def test_disappeared_installation_and_stale_commit_block_before_native_setup(self):
        fake = FakeFlatpak()
        a = fake.adapter()
        plan = a.plan(select(FLAT))
        fake.user_exists = False
        with self.assertRaises(tx.Rejected):
            a.apply(plan,Mock(),Mock())
        self.assertFalse(fake.deployed)
        fake = FakeFlatpak(installed=True, operations=[Operation(kind="update",commit=B)])
        row = dataclasses.replace(FLAT, installed=True, commit="f"*64, version="46")
        with self.assertRaisesRegex(tx.Rejected,"changed"):
            fake.adapter().plan(select(row,"update"))
        self.assertFalse(fake.deployed)



class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.events = queue.Queue()
        self.fake = FakeFlatpak()
        self.stored = [FLAT]
        self.provider_called = threading.Event()
        def provider(updates):
            self.provider_called.set()
            return self.stored, "", "fake"
        self.b = cat.Bridge(Path(self.directory.name) / "db", self.events.put, {"flatpak":provider},
                            transactions=tx.Reviews({"flatpak":self.fake.adapter()}), tx_api=tx)
        self.addCleanup(self.b.close)
        self.b.catalog.replace("flatpak", self.stored)

    def response(self, ident):
        for _ in range(20):
            msg = self.events.get(timeout=2)
            if msg.get("id") == ident:
                return msg
        self.fail(f"No response for {ident}")

    def plan(self, ident):
        self.b.transaction({"id":ident,"op":"plan_transaction","app":FLAT.group,
                            "variant":FLAT.key,"action":"install","target":"ignored",
                            "allow_unsigned": True})
        return self.response(ident)["data"]

    def confirm(self, ident, ticket):
        self.b.transaction({"id":ident,"op":"confirm_transaction","ticket":ticket,
                            "provider":"ignored","target":"ignored","action":"remove"})
        return self.response(ident)

    def test_read_only_helper_refuses_execute_even_with_well_formed_requests(self):
        env = {"XDG_CACHE_HOME": self.directory.name}
        msg = [{"id":1,"op":"plan_transaction","app":FLAT.group,"variant":FLAT.key,"action":"install"},
               {"id":2,"op":"confirm_transaction","ticket":"x"*32},
               {"id":3,"op":"install_packages"}]
        result = subprocess.run(
            [sys.executable, "-I", str(ROOT / "native/gofr_catalog.py"), "--serve", "--read-only"],
            env=env, input="".join(json.dumps(m)+"\n" for m in msg), capture_output=True,
            text=True, check=True, timeout=5)
        ready, first, second, last = map(json.loads,result.stdout.splitlines())
        self.assertEqual(ready["transaction_providers"],[])
        self.assertEqual(first["error_code"],"read-only")
        self.assertEqual(second["error_code"],"read-only")
        self.assertIn("require a reviewed plan", last["error"])

    def test_write_path_uses_only_approved_catalog_target_refresh_after_success(self):
        ticket = self.plan(1)["ticket"]
        self.assertEqual(self.fake.deployed,[])
        result = self.confirm(2,ticket)
        self.assertEqual(result["data"]["status"],"applied")
        self.assertEqual(self.fake.deployed,[FLAT.package,RUNTIME])
        self.assertTrue(self.provider_called.wait(2))
        repeat = self.confirm(3,ticket)
        self.assertIn(repeat["error_code"],{"busy","confirmation"})

    def test_latest_outcome_persists_and_contains_no_approval(self):
        ticket = self.plan(1)["ticket"]
        self.assertFalse(self.b.catalog.receipts())
        self.assertEqual(self.confirm(2, ticket)["data"]["status"], "applied")
        with contextlib.closing(cat.Catalog(self.b.path)) as reopened:
            receipt, = reopened.receipts()
        self.assertEqual(receipt["state"], "verified")
        self.assertEqual(receipt["provider"], "flatpak")
        self.assertEqual(receipt["changes"][0]["target"], FLAT.package)
        self.assertNotIn(ticket, json.dumps(receipt))

    def test_journal_failure_refuses_dispatch(self):
        ticket = self.plan(1)["ticket"]
        with patch.object(cat.Catalog, "save_receipt", side_effect=OSError("disk full")):
            result = self.confirm(2, ticket)
        self.assertFalse(result["uncertain"])
        self.assertFalse(self.fake.deployed)
        self.assertFalse(self.b.catalog.receipts())

    def test_catalog_refresh_invalidates_existing_plan_without_write(self):
        ticket = self.plan(1)["ticket"]
        self.assertTrue(self.b.refresh())
        self.assertTrue(self.provider_called.wait(2))
        while self.events.get(timeout=2).get("event") != "refresh":
            pass
        self.assertEqual(self.confirm(2,ticket)["error_code"],"confirmation")
        self.assertFalse(self.fake.deployed)

    def test_shared_cache_lock_serializes_separate_helpers(self):
        release = threading.Event()
        started = threading.Event()
        def provider(updates):
            started.set()
            release.wait(2)
            return [FLAT], "", "fake"
        released = threading.Event()
        def notified(event):
            if event.get("event") == "refresh":
                released.set()
        rival = cat.Bridge(self.b.path, notified, {"flatpak":provider})
        self.addCleanup(rival.close)
        try:
            self.assertTrue(rival.refresh())
            self.assertTrue(started.wait(2))
            self.assertFalse(self.b.refresh())
            self.b.transaction({"id":1,"op":"plan_transaction","app":FLAT.group,
                                "variant":FLAT.key,"action":"install"})
            self.assertEqual(self.response(1)["error_code"],"busy")
            self.assertTrue(self.b.handle({"op":"search"})["rows"])
            self.assertFalse(self.fake.deployed)
        finally:
            release.set()
        self.assertTrue(released.wait(3))
        self.assertIsNone(rival.refresh_lease)
        self.assertTrue(self.plan(2)["ticket"])

    def test_concurrent_work_keeps_read_only_catalog_online(self):
        release = threading.Event()
        started = threading.Event()
        adapter = self.b.reviews.adapters["flatpak"]
        initial = adapter.plan
        def delay(selected):
            started.set()
            release.wait(2)
            return initial(selected)
        adapter.plan = delay
        self.b.transaction({"id":1,"op":"plan_transaction","app":FLAT.group,
                            "variant":FLAT.key,"action":"install"})
        self.assertTrue(started.wait(2))
        self.assertTrue(self.b.handle({"op":"search"})["rows"])
        self.assertFalse(self.b.refresh())
        self.assertEqual(self.confirm(2,"x"*32)["error_code"],"busy")
        release.set()
        self.assertTrue(self.response(1)["data"]["ticket"])
        self.assertFalse(self.fake.deployed)


if __name__ == "__main__":
    unittest.main()
