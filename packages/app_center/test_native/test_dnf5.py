# SPDX-License-Identifier: GPL-3.0-only
"""Exercise native DNF5 D-Bus boundaries without invoking a real transaction."""
import contextlib
import dataclasses
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "native"))
import gofr_catalog as cat
import gofr_dnf5 as dnf
import gofr_transactions as tx


def package(name="editor", version="1-1.fc45", arch="x86_64", repo="fedora", installed=False):
    return dnf.Package(name, version, arch, "@System" if installed else repo, installed,
                       dnf.Package.nevra(name, version, arch), repo)


def goal(action, pkg):
    return ("Package", action, "User", {},
            dict(name=pkg.name, evr=pkg.version, arch=pkg.arch, repo_id=pkg.repo,
                 from_repo_id=pkg.origin))


OLD = package(installed=True)
NEW = package(version="2:2-1.fc45", repo="updates")
DEP = package(name="editor-lib", arch="noarch", repo="updates")
SOURCE = cat.Source("io.test.Editor", "Editor", "system", "editor", origin="fedora",
                    installed=False, backend="dnf5daemon")


class Session:
    def __init__(self, daemon, path):
        self.daemon, self.path, self.closed = daemon, path, False
        self.owner = daemon.owner
        self.rows = tuple(daemon.installed)

    def close(self):
        self.closed = True

    def checked_repositories(self):
        return self.daemon.signed

    def repositories(self):
        return [{"id": "fedora", "enabled": True, "pkg_gpgcheck": True, "repo_gpgcheck": False}]

    def packages(self, scope, *, names=(), limit_latest=False, exact=None):
        self.daemon.events.append(("read", self.path, scope, names))
        values = {"installed": self.rows, "available": self.daemon.candidates,
                  "upgrades": self.daemon.candidates}[scope]
        return tuple(p for p in values if (not names or p.name in names)
                     and (exact is None or (p.name, p.version, p.arch, p.repo) == exact))

    def call(self, iface, method, signature, args, result, **flags):
        assert not self.closed, "closed native session"
        self.daemon.events.append((iface, method, self.path, args, flags))
        if iface == "rpm.Rpm":
            return ()
        if method == "read_all_repos":
            return (True,)
        if method == "resolve":
            return (self.daemon.solver, self.daemon.result)
        if method == "do_transaction":
            self.daemon.installed = self.daemon.after
            return ()
        raise AssertionError(method)


class Daemon:
    def __init__(self, *, installed=(), candidates=(NEW,), solver=(), after=()):
        self.events, self.sessions = [], []
        self.owner = ":1.28"
        self.installed, self.candidates, self.solver, self.after = installed, candidates, solver, after
        self.signed = frozenset({"fedora", "updates"})
        self.result = 0

    def open(self, **options):
        self.events.append(("open", options))
        session = Session(self, f"/org/rpm/dnf/v0/session/{len(self.sessions)}")
        self.sessions.append(session)
        return session

    @contextlib.contextmanager
    def session(self, **options):
        session = self.open(**options)
        try:
            yield session
        finally:
            session.close()

    @staticmethod
    def options(options):
        return {key: value for key, (_, value) in options.items()}


def selection(action="install"):
    source = SOURCE if action == "install" else dataclasses.replace(
        SOURCE, installed=True, version=OLD.version, scope="system:" + OLD.arch, package_id=OLD.get_id(),
        update=NEW.version, update_package_id=NEW.get_id())
    return tx.Selection.from_snapshot(source.group, source.key, action,
                                      [dict(dataclasses.asdict(source), variant=source.key)])


def backend(daemon):
    return tx.Dnf5(dnf, NS(), NS(), arch=lambda:"x86_64", transport=lambda:daemon)


class DnfInventoryTests(unittest.TestCase):
    def test_selection_deterministic_without_trying_the_other_backend(self):
        for release in ({"ID":"fedora"}, {"ID":"nobara","ID_LIKE":"fedora"},
                        {"ID":"gofr","ID_LIKE":"rhel fedora"}):
            self.assertEqual(cat.rpm_backend(release), "dnf5daemon")
        for release in ({"ID":"debian"}, {"ID":"ubuntu","ID_LIKE":"debian"},
                        {"ID":"opensuse-tumbleweed","ID_LIKE":"opensuse suse"}):
            self.assertEqual(cat.rpm_backend(release), "packagekit")

    def test_routine_check_never_opens_an_available_repository_session(self):
        daemon = Daemon(installed=(OLD,))
        read = dnf.read_system(daemon, updates=True, browse=True, read_available=False)
        self.assertEqual(set(read["domains"]), {"inventory", "repo_list", "repository_capability"})
        openings = [event[1] for event in daemon.events if event[0] == "open"]
        self.assertTrue(openings)
        self.assertFalse(any(options.get("available", False) for options in openings))

    def test_stream_and_typed_rows_share_the_zero_epoch_identity(self):
        identity = dict(name="nano", arch="x86_64", repo_id="fedora", is_installed=False,
                        full_nevra="nano-0:9.2-1.fc45.x86_64")
        stream = dnf.Package.parse(dict(identity, evr="0:9.2-1.fc45"))
        typed = dnf.Package.parse(dict(identity, evr="9.2-1.fc45"))
        self.assertEqual(stream, typed)
        self.assertEqual(stream.get_id(), "nano;9.2-1.fc45;x86_64;fedora")
        explicit = dnf.Package.parse(dict(identity, evr="2:9.2-1.fc45",
                                         full_nevra="nano-2:9.2-1.fc45.x86_64"))
        self.assertEqual(explicit.get_id(), "nano;2:9.2-1.fc45;x86_64;fedora")

    def test_inventory_preserves_epoch_repo_and_exact_independent_architectures(self):
        x86 = package(arch="i686", installed=True)
        transport = Daemon(installed=(OLD,x86), candidates=(NEW,))
        name, installed, updates, warning = dnf.inventory(transport, updates=True)
        self.assertEqual(name, "dnf5daemon")
        self.assertEqual(installed["editor"], [OLD,x86])
        self.assertEqual(updates[("editor","x86_64")], NEW.get_id())
        self.assertIn("2:2-1.fc45", updates[("editor","x86_64")])
        self.assertFalse(warning)
        self.assertTrue(all(s.closed for s in transport.sessions))
        with self.assertRaisesRegex(ValueError, "exact NEVRA"):
            dnf.Package.parse(dict(name="editor", evr="1-1.fc45", arch="x86_64",
                                   repo_id="updates", is_installed=False, full_nevra=NEW.full_nevra))

    def test_repository_loading_is_network_enabled_only_on_explicit_request(self):
        daemon = Daemon(installed=(OLD,))
        first = dnf.read_system(daemon, updates=True)
        self.assertEqual(first["domains"]["updates"][0], "complete")
        self.assertFalse(any(event[1].get("cache_only") is False
                             for event in daemon.events if event[0] == "open"))
        second = dnf.read_system(daemon, updates=True, repositories=True)
        self.assertEqual(second["domains"]["repositories"][0], "complete")
        self.assertEqual(sum(event[1].get("cache_only") is False
                             for event in daemon.events if event[0] == "open"), 1)
        self.assertTrue(all(session.closed for session in daemon.sessions))

    def test_ambiguous_updates_and_missing_inventory_do_not_look_current(self):
        other = package(version=NEW.version, repo="fedora")
        daemon = Daemon(installed=(OLD,), candidates=(NEW,other))
        name, _, candidates, warning = dnf.inventory(daemon, updates=True)
        self.assertEqual((name,candidates), ("dnf5daemon",{}))
        self.assertIn("omitted", warning)
        with self.assertRaisesRegex(RuntimeError, "installed RPM inventory"):
            dnf.inventory(Daemon(), updates=True)


class DnfReviewTests(unittest.TestCase):
    def invoke(self, adapter, daemon, action):
        chosen = selection(action)
        reviews = tx.Reviews({"system":adapter})
        state = reviews.stage(chosen)
        self.assertTrue(state["executable"], state)
        self.assertTrue(state["ticket"])
        self.assertFalse(any(e[1] == "do_transaction" for e in daemon.events))
        return chosen, reviews, state

    def test_package_install_binds_the_exact_available_version_arch_and_repository(self):
        older = package(version="1:1-1.fc45", repo="updates")
        other_repo = package(version=NEW.version, repo="fedora")
        installed_other_arch = package(arch="i686", installed=True)
        daemon = Daemon(installed=(installed_other_arch,), candidates=(older, other_repo, NEW),
                        solver=(goal("Install", NEW),))
        requested = dataclasses.replace(selection(), kind="rpm", origin=NEW.repo,
                                       package_id=NEW.get_id(), scope="system:" + NEW.arch)
        adapter = backend(daemon)
        plan = adapter.plan(requested)
        self.assertEqual([row.target for row in plan.changes], [NEW.get_id()])
        adapter.discard(plan)

    def test_install_applies_same_session_and_same_goal_only_after_confirmation(self):
        daemon = Daemon(solver=(goal("Install",NEW), goal("Install",DEP)),
                        after=(package(version=NEW.version, repo=NEW.repo, installed=True),
                               package(DEP.name, DEP.version, DEP.arch, DEP.repo, installed=True)))
        a = backend(daemon)
        chosen, reviews, state = self.invoke(a, daemon, "install")
        self.assertEqual(state["dependency_count"],1)
        self.assertEqual(state["changes"][0]["target"],NEW.get_id())
        path = a.held.session.path
        queue = next(e for e in daemon.events if e[:2] == ("rpm.Rpm","install"))
        self.assertEqual(queue[3], ([NEW.full_nevra], dict(interactive=False,repo_ids=["updates"],
                                                          skip_unavailable=False,skip_broken=False)))
        progress = []
        done = reviews.accept(state["ticket"], lambda *_: chosen, lambda *p:progress.append(p))
        self.assertEqual(done["status"],"applied")
        writes = [e for e in daemon.events if e[1] == "do_transaction"]
        self.assertEqual(len(writes),1)
        self.assertEqual(writes[0][2],path)
        self.assertTrue(writes[0][4]["interactive"])
        self.assertTrue(all(s.closed for s in daemon.sessions))
        self.assertEqual([p[0] for p in progress], ["checking","applying","verifying"])
        with self.assertRaises(tx.Rejected):
            reviews.accept(state["ticket"], lambda *_: chosen, lambda *_:None)

    def test_update_all_reviews_two_exact_packages_in_one_held_session(self):
        old_other = package("viewer", installed=True)
        new_other = package("viewer", version="2-1.fc45", repo="updates")
        rows = (selection("update"), dataclasses.replace(
            selection("update"), app="io.test.Viewer", variant="b" * 64,
            package="viewer", package_id=old_other.get_id(), update=new_other.version,
            update_package_id=new_other.get_id(),
        ))
        daemon = Daemon(
            installed=(OLD, old_other), candidates=(NEW, new_other),
            solver=(goal("Upgrade", NEW), goal("Replaced", OLD),
                    goal("Upgrade", new_other), goal("Replaced", old_other)),
            after=(package(version=NEW.version, repo=NEW.repo, installed=True),
                   package("viewer", version=new_other.version, repo=new_other.repo, installed=True)),
        )
        reviews = tx.Reviews({"system": backend(daemon)})
        plan = reviews.stage_updates(rows, 0)
        self.assertEqual({r["target"] for r in plan["changes"] if r["primary"]},
                         {NEW.get_id(), new_other.get_id()})
        self.assertFalse(any(e[1] == "do_transaction" for e in daemon.events))
        lookup = {r.app: r for r in rows}
        result = reviews.accept(plan["ticket"], lambda app, *_: lookup[app], lambda *_: None)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(sum(e[1] == "do_transaction" for e in daemon.events), 1)
        self.assertTrue(all(session.closed for session in daemon.sessions))

    def test_update_replaces_exact_old_nevra_and_preserves_other_arch(self):
        other = package(arch="i686", installed=True)
        updated = package(version=NEW.version, repo=NEW.repo, installed=True)
        daemon = Daemon(installed=(OLD,other), solver=(goal("Upgrade",NEW), goal("Replaced",OLD)),
                        after=(updated,other))
        chosen,reviews,state = self.invoke(backend(daemon), daemon,"update")
        self.assertEqual(len(state["changes"]),1)
        self.assertEqual(state["changes"][0]["previous_version"],OLD.version)
        self.assertEqual(reviews.accept(state["ticket"],lambda *_:chosen,lambda *_:None)["status"],"applied")

    def test_remove_reviews_reverse_dependencies_without_autoremove(self):
        dependency = package(name="editor-desktop", installed=True)
        reviewed = Daemon(installed=(OLD, dependency), after=(),
                          solver=(goal("Remove", OLD), goal("Remove", dependency)))
        selection_, reviews, state = self.invoke(backend(reviewed), reviewed, "remove")
        self.assertEqual([row["primary"] for row in state["changes"]], [True, False])
        self.assertTrue(reviewed.events[0][1]["keep_dependencies"])
        self.assertEqual(reviews.accept(state["ticket"], lambda *_: selection_,
                                        lambda *_: None)["status"], "applied")
        daemon = Daemon(installed=(OLD,dependency), solver=(goal("Remove",OLD),), after=(dependency,))
        chosen,reviews,state = self.invoke(backend(daemon),daemon,"remove")
        self.assertTrue(daemon.events[0][1]["keep_dependencies"])
        self.assertEqual(reviews.accept(state["ticket"],lambda *_:chosen,lambda *_:None)["status"],"applied")

    def test_cancel_expiry_owner_change_and_revoked_trust_close_without_apply(self):
        for tamper in ("dismiss", "expire", "owner", "trust", "rpmdb"):
            with self.subTest(tamper=tamper):
                daemon = Daemon(solver=(goal("Install",NEW),))
                adapter = backend(daemon)
                clock = [0]
                reviews = tx.Reviews({"system":adapter}, clock=lambda:clock[0])
                chosen = selection()
                ticket = reviews.stage(chosen)["ticket"]
                if tamper == "dismiss":
                    reviews.dismiss(ticket)
                if tamper == "expire":
                    clock[0] = 91
                if tamper == "owner":
                    daemon.owner = ":1.30"
                if tamper == "trust":
                    daemon.signed = frozenset({"fedora"})
                if tamper == "rpmdb":
                    daemon.installed = (OLD,)
                with self.assertRaises(tx.Rejected):
                    reviews.accept(ticket,lambda *_:chosen,lambda *_:None)
                self.assertTrue(all(s.closed for s in daemon.sessions))
                self.assertFalse(any(e[1] == "do_transaction" for e in daemon.events))

    def test_missing_inventory_verification_becomes_uncertain_not_success(self):
        daemon = Daemon(solver=(goal("Install", NEW),), after=())
        chosen,reviews,state = self.invoke(backend(daemon),daemon,"install")
        with self.assertRaises(tx.Rejected) as ctx:
            reviews.accept(state["ticket"],lambda *_:chosen,lambda *_:None)
        self.assertTrue(ctx.exception.uncertain)
        self.assertEqual(ctx.exception.code,"verify")


if __name__ == "__main__":
    unittest.main()
