# SPDX-License-Identifier: GPL-3.0-only
"""Reviewed native transaction plans for Strata Appstore.

A reviewed plan is a short-lived capability, not a command line. Client text
never becomes an operating-system argument or changes repository policy.
"""
from __future__ import annotations

import contextlib
import dataclasses
import platform
import re
import secrets
from threading import Timer
import time
from urllib.parse import urlsplit


RPM_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,179}\Z")
RPM_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+~^-]{0,179}\Z")
ARCH = re.compile(r"[A-Za-z0-9_]{1,32}\Z")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}\Z")
REF = re.compile(r"(app|runtime)/([A-Za-z0-9_][A-Za-z0-9_.-]{1,200})/"
                 r"([A-Za-z0-9_]{1,32})/([A-Za-z0-9][A-Za-z0-9_.-]{0,80})\Z")
COMMIT = re.compile(r"[0-9a-f]{64}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_-]{32}\Z")
ACTIONS = ("install", "update", "remove")
MAX_OPERATIONS = 128
RPM_SAFE_REPOS = frozenset({"fedora", "updates"})


class Rejected(RuntimeError):
    def __init__(self, code, message, *, uncertain=False):
        super().__init__(message)
        self.code = code
        self.uncertain = uncertain


def changed():
    return Rejected("changed", "The available packages or installation changed. Review a fresh plan.")


def unavailable(detail="The current backend cannot safely complete this operation."):
    return Rejected("unavailable", detail)


def _rpm_id(value, *, installed=False):
    if not isinstance(value, str):
        raise unavailable("The package manager did not give an exact package ID.")
    parts = value.split(";")
    if len(parts) != 4:
        raise unavailable("The package manager did not give an exact package ID.")
    name, version, arch, repo = parts
    if (not RPM_NAME.fullmatch(name) or not RPM_VERSION.fullmatch(version) or
            not ARCH.fullmatch(arch) or (not installed and not REPO.fullmatch(repo)) or
            (installed and repo and not REPO.fullmatch(repo))):
        raise unavailable("The package manager did not give a supported package ID.")
    return name, version, arch, repo


def _ref(value):
    match = REF.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise unavailable("The Flatpak source did not give an exact app or runtime ref.")
    return match.groups()


def _commit(value):
    if not isinstance(value, str) or not COMMIT.fullmatch(value):
        raise unavailable("The Flatpak source did not give an exact commit.")
    return value


@dataclasses.dataclass(frozen=True, slots=True)
class Selection:
    app: str
    variant: str
    action: str
    provider: str
    label: str
    package: str
    package_id: str
    origin: str
    scope: str
    installed: bool
    version: str
    update: str | None
    commit: str
    update_package_id: str = ""

    @classmethod
    def from_snapshot(cls, app, variant, action, rows):
        if not isinstance(action, str) or action not in ACTIONS:
            raise unavailable("Unknown operation.")
        if not isinstance(variant, str) or not re.fullmatch("[a-f0-9]{64}", variant):
            raise unavailable("Select a catalog source before reviewing.")
        row = next((r for r in rows if r["variant"] == variant), None)
        if row is None:
            raise changed()
        if row.get("stale"):
            raise unavailable("PackageKit could not recheck this RPM. Refresh its source before reviewing changes.")
        if row["provider"] not in {"system", "flatpak"} or type(row["installed"]) is not bool:
            raise unavailable("The installation state or package source is unknown.")
        if row["installed"] == (action == "install"):
            raise changed()
        return cls(app, variant, action, row["provider"], row["name"], row["package"],
                   row["package_id"], row["origin"], row["scope"], row["installed"],
                   row["version"], row["update"], row.get("commit", ""),
                   row.get("update_package_id", ""))


@dataclasses.dataclass(frozen=True, order=True, slots=True)
class Change:
    action: str
    target: str
    name: str
    version: str
    arch: str
    origin: str
    branch: str = ""
    primary: bool = False
    previous_version: str = ""
    # Download availability can change while the requested package does not.
    download_bytes: int | None = dataclasses.field(default=None, compare=False)

    def payload(self):
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True, slots=True)
class Plan:
    selection: Selection
    backend: str
    changes: tuple[Change, ...]
    # No execution token is issued for plans without a real safe apply path.
    executable: bool
    note: str
    # Backend-only identity (e.g. canonical installation and remote URLs).
    binding: tuple = ()

    def __post_init__(self):
        if not self.changes or len(self.changes) > MAX_OPERATIONS:
            raise unavailable("There is no complete, bounded operation list to review.")
        targets = [c for c in self.changes if c.primary]
        if len(targets) != 1 or targets[0].action != self.selection.action:
            raise changed()
        if len({c.target for c in self.changes}) != len(self.changes):
            raise unavailable("The backend repeated a package operation ambiguously.")

    def payload(self, ticket=None, seconds=None):
        sizes = (c.download_bytes for c in self.changes if c.action != "remove")
        sizes = tuple(sizes)
        return {
            "application": self.selection.label, "provider": self.selection.provider,
            "scope": self.selection.scope, "action": self.selection.action,
            "backend": self.backend, "changes": [c.payload() for c in self.changes],
            "dependency_count": sum(not c.primary for c in self.changes),
            "download_bytes": None if None in sizes else sum(sizes),
            "executable": self.executable, "note": self.note, "ticket": ticket,
            "valid_seconds": seconds,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class Approval:
    token: str
    plan: Plan
    until: float


class Reviews:
    """Serialized externally with catalog refreshes; no local persistent privileges."""
    def __init__(self, adapters, *, ttl=90, clock=time.monotonic):
        self.adapters = adapters
        self.ttl = ttl
        self.clock = clock
        self.pending: Approval | None = None

    def stage(self, selection):
        self.pending = None
        adapter = self.adapters.get(selection.provider)
        if adapter is None:
            raise unavailable()
        plan = adapter.plan(selection)
        if plan.selection != selection:
            raise changed()
        if not plan.executable:
            return plan.payload()
        token = secrets.token_urlsafe(24)
        self.pending = Approval(token, plan, self.clock() + self.ttl)
        return plan.payload(token, self.ttl)

    def dismiss(self, token):
        if self._matches(token):
            self.invalidate()

    def invalidate(self):
        self.pending = None

    def _matches(self, token):
        return bool(self.pending and isinstance(token, str) and TOKEN.fullmatch(token)
                    and secrets.compare_digest(token, self.pending.token))

    def accept(self, token, lookup, progress, guard=lambda: None):
        if not self._matches(token):
            raise Rejected("confirmation", "No matching plan is awaiting confirmation.")
        approval = self.pending
        self.invalidate()  # even a failed or lost execution must be re-reviewed
        if self.clock() >= approval.until:
            raise Rejected("expired", "This review has expired. Prepare a fresh plan.")
        plan = approval.plan
        selected = plan.selection
        try:
            current = lookup(selected.app, selected.variant, selected.action)
        except (ValueError, KeyError, Rejected) as exc:
            raise changed() from exc
        if current != selected:
            raise changed()
        def check_deadline():
            guard()
            if self.clock() >= approval.until:
                raise Rejected("expired", "This review expired while checking the plan.")
        # The provider must check the plan it will actually use, not one
        # supplied by the frontend, before any call that can change packages.
        self.adapters[selected.provider].apply(plan, progress, check_deadline)
        return {"status": "applied", "provider": selected.provider, "action": selected.action}


@contextlib.contextmanager
def deadline(gio, seconds=35):
    cancellable = gio.Cancellable.new()
    timer = Timer(seconds, cancellable.cancel)
    timer.daemon = True
    timer.start()
    try:
        yield cancellable
    finally:
        timer.cancel()


def _nick(value):
    return getattr(value, "value_nick", str(value)).lower().replace("_", "-")


def _bit(enum_value):
    return 1 << int(enum_value)


def _limited_jobs(jobs):
    if len(jobs) > MAX_OPERATIONS:
        raise unavailable("The package plan is too large for this preview.")
    return jobs


class PackageKit:
    """DNF5 through PackageKit only. No libdnf5 or dnf bypass."""
    def __init__(self, pk, gio, arch=platform.machine):
        self.pk, self.gio, self.arch = pk, gio, arch

    def _open(self, action, cancel):
        pk = self.pk
        control = pk.Control.new()
        if not control.get_properties(cancel):
            raise unavailable("Cannot reach the PackageKit service.")
        p = control.props
        if p.locked:
            raise Rejected("busy", "PackageKit is busy. Wait for the other package operation.")
        v = (p.version_major, p.version_minor, p.version_micro)
        if str(p.backend_name).lower() != "dnf5" or v < (1, 4, 1):
            raise unavailable("Native RPM plans need PackageKit 1.4.1+ with the DNF5 backend.")
        role = pk.RoleEnum
        # Update reviews model installing a specific newer package, never a
        # potentially broad UpdatePackages call.
        required = (role.RESOLVE, role.REMOVE_PACKAGES) if action == "remove" else (
            role.RESOLVE, role.INSTALL_PACKAGES, role.GET_REPO_LIST,
            *( (role.GET_UPDATES,) if action == "update" else () ),
        )
        if any(not int(p.roles) & _bit(r) for r in required):
            raise unavailable("The active backend does not advertise the required PackageKit calls.")
        client = pk.Client.new()
        client.set_background(False)
        client.set_interactive(False)
        client.set_cache_age(0xffffffff)
        return client, (str(p.distro_id or "").split(";")[0] == "fedora")

    def _result(self, call, args, cancel, update=None, *, applying=False):
        def report(progress, *_):
            if update is not None:
                percentage = progress.get_percentage()
                update("applying", percentage if 0 <= percentage <= 100 else None)
        try:
            result = call(*args, cancel, report, None)
        except Exception as exc:
            raise Rejected("packagekit", "PackageKit did not finish the request.", uncertain=applying) from exc
        outcome = _nick(result.get_exit_code())
        if any(getattr(result, m)() for m in (
            "get_repo_signature_required_array", "get_eula_required_array", "get_media_change_required_array",
        )) or outcome in {"need-untrusted", "key-required", "eula-required", "media-change-required"}:
            raise Rejected("trust", "PackageKit requested an unsigned package, new key, license or media. Nothing was accepted automatically.",
                           uncertain=applying)
        error = result.get_error_code()
        if error is not None or result.get_exit_code() != self.pk.ExitEnum.SUCCESS:
            code = _nick(error.get_code()) if error is not None else outcome
            if code in {"not-authorized", "not-authorised", "transaction-cancelled", "cancelled"}:
                raise Rejected("denied", "PackageKit did not authorize or complete the operation.", uncertain=applying)
            raise Rejected("packagekit", "PackageKit rejected the operation or could not solve the package requirements.",
                           uncertain=applying)
        return result

    def _query(self, call, args, cancel):
        return self._result(call, args, cancel).get_package_array()

    def _ensure_installed(self, exact, selection, installed):
        if selection.action == "install":
            if installed:
                raise changed()
        elif exact is None or not any(p.get_id() == selection.package_id for p in installed):
            raise changed()

    def _repo_candidates(self, client, cancel):
        result = self._result(client.get_repo_list, (0,), cancel)
        return frozenset(r.get_id() for r in result.get_repo_detail_array()
                         if r.get_enabled() and r.get_id() and REPO.fullmatch(r.get_id())
                         and r.get_id() not in {"local", "system", "installed", "commandline"})

    def _select(self, client, selection, cancel):
        pk = self.pk
        if not RPM_NAME.fullmatch(selection.package) or not (
            selection.scope == "system" or selection.scope.startswith("system:")
        ):
            raise unavailable("The system catalog did not give a supported RPM identity.")
        exact = _rpm_id(selection.package_id, installed=True) if selection.installed else None
        if exact and (exact[0] != selection.package or exact[1] != selection.version or
                      selection.scope != "system:" + exact[2]):
            raise changed()
        installed = self._query(client.resolve, (_bit(pk.FilterEnum.INSTALLED), [selection.package]), cancel)
        installed = tuple(p for p in installed if p.get_name() == selection.package)
        self._ensure_installed(exact, selection, installed)
        if selection.action == "remove":
            return selection.package_id, frozenset()
        repos = self._repo_candidates(client, cancel)
        if selection.action == "install":
            candidates = self._query(client.resolve, (
                _bit(pk.FilterEnum.NOT_INSTALLED) | _bit(pk.FilterEnum.NEWEST) |
                _bit(pk.FilterEnum.ARCH), [selection.package],
            ), cancel)
            arch = {self.arch(), "noarch"}
        else:
            candidates = self._query(client.get_updates, (0,), cancel)
            arch = {exact[2]}
        eligible = set()
        for p in candidates:
            if p.get_name() != selection.package:
                continue
            parts = _rpm_id(p.get_id())
            if parts[0] != selection.package or parts[2] not in arch or parts[3] not in repos:
                continue
            if exact and (parts[1] == exact[1] or selection.update and parts[1] != selection.update
                          or selection.update_package_id and p.get_id() != selection.update_package_id):
                continue
            eligible.add(p.get_id())
        if len(eligible) != 1:
            raise unavailable("No unique exact RPM candidate is available. Refresh the catalog or review it with the system package manager.")
        return eligible.pop(), repos

    def _simulate(self, client, selection, target, repos, cancel):
        flags = self.pk.TransactionFlagEnum
        dry = _bit(flags.SIMULATE) | _bit(flags.ONLY_TRUSTED)
        if selection.action == "remove":
            records = self._query(client.remove_packages, (dry, [target], False, False), cancel)
        else:
            records = self._query(client.install_packages, (dry, [target]), cancel)
        ops = []
        for p in _limited_jobs(records):
            kind = _nick(p.get_info())
            verb = {"install":"install", "installing":"install", "update":"update", "updating":"update",
                    "remove":"remove", "removing":"remove", "obsolete":"remove", "obsoleting":"remove",
                    "untrusted": "untrusted"}.get(kind)
            if verb == "untrusted":
                raise Rejected("trust", "The simulated RPM plan has an untrusted package.")
            if not verb:
                raise unavailable("The RPM resolver returned a plan with an unsupported action.")
            name, version, arch, repo = _rpm_id(p.get_id(), installed=verb == "remove")
            if verb != "remove" and repo not in repos:
                raise Rejected("trust", "The simulated package is not from an enabled RPM repository.")
            previous = selection.version if p.get_id() == target and selection.installed else ""
            ops.append(Change(verb, p.get_id(), name, version, arch, repo, primary=p.get_id() == target,
                              previous_version=previous))
        return tuple(sorted(ops, key=lambda op: (not op.primary, op)))

    def _plan(self, selection, cancel):
        client, fedora = self._open(selection.action, cancel)
        target, repos = self._select(client, selection, cancel)
        ops = self._simulate(client, selection, target, repos, cancel)
        no_removals = all(op.action != "remove" for op in ops)
        trusted_repos = all(op.origin in RPM_SAFE_REPOS for op in ops)
        # The supported write surface is deliberately narrower than
        # the read-only resolver until exact Fedora cases are smoke-tested.
        executable = (
            selection.action == "install" and fedora and no_removals and trusted_repos and
            all(op.action == "install" for op in ops)
        )
        if selection.action != "install":
            note = "RPM updates and removals can be reviewed here but still need your system package manager to apply safely."
        elif not executable:
            note = "Only additive installs from Fedora or Fedora Updates are enabled. This plan is review-only."
        else:
            note = "PackageKit rechecks the plan before submitting this exact RPM install. Do not run another package manager concurrently."
        return Plan(selection, "PackageKit · DNF5", ops, executable, note,
                    (target,)), client, target

    def plan(self, selection):
        try:
            with deadline(self.gio) as cancel:
                return self._plan(selection, cancel)[0]
        except Rejected:
            raise
        except Exception as exc:
            raise unavailable("Cannot verify an exact PackageKit plan.") from exc

    def apply(self, approved, progress, check_deadline):
        if not approved.executable or approved.selection.action != "install":
            raise unavailable()
        progress("checking", None)
        with deadline(self.gio) as cancel:
            current, client, target = self._plan(approved.selection, cancel)
        if approved != current:
            raise changed()
        check_deadline()
        client.set_interactive(True)
        progress("applying", None)
        self._result(client.install_packages, (_bit(self.pk.TransactionFlagEnum.ONLY_TRUSTED), [target]),
                     None, progress, applying=True)
        try:
            progress("verifying", None)
            with deadline(self.gio, seconds=15) as cancel:
                client.set_interactive(False)
                client.set_cache_age(0)
                expected = {_rpm_id(op.target)[:3] for op in approved.changes}
                names = sorted({parts[0] for parts in expected})
                installed = self._query(client.resolve, (_bit(self.pk.FilterEnum.INSTALLED), names), cancel)
                verified = {_rpm_id(p.get_id(), installed=True)[:3] for p in installed}
        except Exception as exc:
            raise Rejected("verify", "PackageKit finished but the installed versions could not be verified.",
                           uncertain=True) from exc
        if not expected <= verified:
            raise Rejected("verify", "PackageKit finished but some reviewed versions are not in the installed inventory.",
                           uncertain=True)



class Flatpak:
    """Flatpak transaction adapter that guards the resolution-to-apply boundary."""
    def __init__(self, api, gio, locations):
        self.api, self.gio, self.locations = api, gio, locations

    def _installation(self, scope, cancel):
        api = self.api
        user, system = self.locations()
        if scope == "user":
            choices = [api.Installation.new_user(cancel)] if user else []
        elif scope.startswith("system:") and system:
            choices = [i for i in api.get_system_installations(cancel)
                       if not i.get_is_user() and "system:" + (i.get_id() or "default") == scope]
        else:
            choices = []
        if len(choices) != 1 or choices[0].get_is_user() != (scope == "user"):
            raise unavailable("The selected Flatpak installation is no longer available.")
        inst = choices[0]
        inst.set_no_interaction(True)
        path = inst.get_path().get_path()
        if not path or not path.startswith("/"):
            raise unavailable("Could not identify the selected Flatpak installation.")
        return inst, path

    def _signed_remote(self, inst, name, cancel):
        if not name or not REPO.fullmatch(name):
            raise Rejected("trust", "The Flatpak operation did not identify a configured remote.")
        remotes = [r for r in inst.list_remotes_by_type([self.api.RemoteType.STATIC], cancel)
                   if r.get_name() == name]
        if len(remotes) != 1:
            raise Rejected("trust", "The Flatpak operation does not use a configured static remote.")
        remote = remotes[0]
        raw = remote.get_url() or ""
        try:
            url = urlsplit(raw)
            valid = url.scheme == "https" and url.hostname and url.username is None and (
                url.password is None and not url.query and not url.fragment
            )
        except (ValueError, TypeError):
            valid = False
        if remote.get_disabled() or not remote.get_gpg_verify() or not valid:
            raise Rejected("trust", "Only configured, signed HTTPS Flatpak sources are enabled in this preview.")
        return raw, remote.get_collection_id() or ""

    def _installed(self, inst, selection, cancel):
        installed = [r for r in inst.list_installed_refs_by_kind(self.api.RefKind.APP, cancel)
                     if r.format_ref() == selection.package]
        if any((ref.get_origin() or "") != selection.origin for ref in installed) or len(installed) > 1:
            raise changed()
        if bool(installed) != selection.installed:
            raise changed()
        if installed:
            ref = installed[0]
            latest = _commit(ref.get_commit())
            if selection.commit and selection.commit != latest:
                raise changed()
            if selection.version and selection.version not in (ref.get_appdata_version(), latest[:12]):
                raise changed()
            return latest
        return ""

    def _resolved(self, tx, inst, path, selection, current, cancel):
        api = self.api
        key = _ref(selection.package)
        result, remote_bindings, native_order = [], {}, []
        for op in _limited_jobs(tx.get_operations()):
            if op.get_is_skipped():
                continue
            verb = {
                api.TransactionOperationType.INSTALL: "install",
                api.TransactionOperationType.UPDATE: "update",
                api.TransactionOperationType.UNINSTALL: "remove",
            }.get(op.get_operation_type())
            ref = op.get_ref()
            kind, name, arch, branch = _ref(ref)
            primary = key == (kind, name, arch, branch)
            origin = op.get_remote() or ""
            if verb is None or (not primary and (kind != "runtime" or verb == "remove")):
                raise unavailable("The Flatpak plan would change an unrelated app or remove a runtime.")
            if verb == "remove":
                # The only eligible removal is the requested app, and no
                # deploy/pull is permitted for such an operation.
                origin = selection.origin
                version = current
            else:
                if op.get_requires_authentication():
                    raise Rejected("trust", "This Flatpak needs remote authentication, which this preview does not handle.")
                version = _commit(op.get_commit())
                if primary and origin != selection.origin:
                    raise changed()
                remote_bindings[origin] = self._signed_remote(inst, origin, cancel)
            size = op.get_download_size() if verb != "remove" else 0
            native_order.append(ref)
            result.append(Change(verb, ref, name, version, arch, origin, branch, primary,
                                 current if primary else "", size if 0 <= size < 2**63 else None))
        note = ("Only the selected Flatpak will be removed. App data and installed runtimes are kept."
                if selection.action == "remove"
                else "Flatpak rechecks the same list of refs, commits and sources before deploying.")
        return Plan(selection, "libflatpak", tuple(sorted(result, key=lambda op: (not op.primary, op))), True,
                    note, (path, current, tuple(sorted(remote_bindings.items())), tuple(native_order)))

    def _configure(self, inst, selection, cancel, preview):
        api = self.api
        kind, name, arch, _ = _ref(selection.package)
        if kind != "app":
            raise unavailable("Only desktop-app refs can be selected for a transaction.")
        if arch != api.get_default_arch():
            raise unavailable("Only the host's native Flatpak architecture is enabled.")
        tx = api.Transaction.new_for_installation(inst, cancel)
        tx.set_no_interaction(True)
        tx.set_disable_prune(True)
        tx.set_disable_auto_pin(True)
        tx.set_reinstall(False)
        tx.set_force_uninstall(False)
        if selection.action != "remove" and self.locations()[1]:
            # Reuse already installed system runtimes, but create no operation
            # in another installation. The plan only binds one destination.
            tx.add_default_dependency_sources()
        if selection.action == "remove":
            tx.set_no_pull(True)
            tx.set_disable_related(True)
            tx.set_disable_dependencies(True)
            added = tx.add_uninstall(selection.package)
        elif selection.action == "install":
            added = tx.add_install(selection.origin, selection.package, None)
        else:
            # Do not pass an explicit old commit, which would authorize a
            # downgrade. The native ready gate will compare the actual commit.
            added = tx.add_update(selection.package, None, None)
        if not added:
            raise unavailable("Flatpak could not queue that exact app ref.")
        # Set this after enqueueing: libflatpak otherwise ignores
        # add_uninstall in a no-deploy transaction. Both ready callbacks still
        # independently abort before any review-only deployment.
        tx.set_no_deploy(preview)
        return tx

    def _run(self, selection, cancel, approved=None, progress=None, check_deadline=None):
        inst, path = self._installation(selection.scope, cancel)
        current = self._installed(inst, selection, cancel)
        if selection.action != "remove":
            self._signed_remote(inst, selection.origin, cancel)
        tx = self._configure(inst, selection, cancel, approved is None)
        captured = problem = None
        before_authorized = False
        allowed = False
        completed = 0

        def gate(native, *, final):
            nonlocal captured, problem, before_authorized, allowed
            if problem is not None:
                return False
            try:
                # This callback is inside the transaction that could deploy.
                # A different operation, commit, source, architecture or
                # installation cancels before the deploy phase.
                captured = self._resolved(native, inst, path, selection, current, cancel)
                if approved is None:
                    return False
                if captured != approved:
                    raise changed()
                if self._installed(inst, selection, cancel) != current:
                    raise changed()
                check_deadline()
                if not final:
                    before_authorized = True
                    return True
                if not before_authorized:
                    raise unavailable("This Flatpak backend did not yield the pre-deploy authorization gate.")
                progress("applying", None)
                allowed = True
                return True
            except Exception as exc:
                problem = exc if isinstance(exc, Rejected) else unavailable("Could not verify the Flatpak operation list.")
                return False

        def refuse(*_):
            nonlocal problem
            problem = Rejected("trust", "This Flatpak plan needs a new remote, a rebase or remote authentication.")
            return False

        def choose_remote(_tx, _ref_value, _for_ref, names):
            nonlocal problem
            # An ambiguous runtime source needs a deliberate user choice
            # elsewhere; never silently select a different configured remote.
            choices = []
            for i, name in enumerate(names):
                try:
                    self._signed_remote(inst, name, cancel)
                    choices.append(i)
                except Rejected:
                    continue
            if len(choices) == 1:
                return choices[0]
            problem = Rejected("trust", "Flatpak could not uniquely select a trusted runtime source.")
            return -1

        def new_operation(_tx, _op, native_progress):
            if not allowed or progress is None:
                return
            native_progress.set_update_frequency(300)
            def forward(info):
                amount = info.get_progress()
                if 0 <= amount <= 100:
                    progress("applying", (100 * completed + amount) // len(approved.changes))
            native_progress.connect("changed", forward)

        def operation_done(*_):
            nonlocal completed
            completed += 1

        tx.connect("ready-pre-auth", lambda obj: gate(obj, final=False))
        tx.connect("ready", lambda obj: gate(obj, final=True))
        tx.connect("add-new-remote", refuse)
        tx.connect("end-of-lifed-with-rebase", refuse)
        tx.connect("basic-auth-start", refuse)
        tx.connect("webflow-start", refuse)
        tx.connect("install-authenticator", lambda *_: refuse())
        tx.connect("choose-remote-for-ref", choose_remote)
        tx.connect("new-operation", new_operation)
        tx.connect("operation-done", operation_done)
        tx.connect("operation-error", lambda *_: False)
        try:
            result = tx.run(cancel)
        except Exception as exc:
            if problem is not None:
                raise problem from exc
            # The expected error for the deliberately aborted native preview
            # is the one distinguished by the libflatpak error domain.
            if approved is None and captured is not None and self._aborted(exc):
                return captured
            raise Rejected("flatpak", "Flatpak did not complete the request. Check the selected installation and source.",
                           uncertain=allowed) from exc
        if problem is not None:
            raise problem
        if approved is None:
            raise unavailable("Flatpak did not stop at the expected read-only review boundary.")
        if not allowed or not result:
            raise Rejected("flatpak", "Flatpak did not report a successful approved apply.", uncertain=allowed)
        try:
            progress("verifying", None)
            with deadline(self.gio, seconds=15) as verification:
                installed = {}
                for kind in (self.api.RefKind.APP, self.api.RefKind.RUNTIME):
                    for ref in inst.list_installed_refs_by_kind(kind, verification):
                        installed[ref.format_ref()] = ref.get_origin(), ref.get_commit()
                if any(
                    (op.target in installed if op.action == "remove"
                     else installed.get(op.target) != (op.origin, op.version))
                    for op in approved.changes
                ):
                    raise ValueError("Inventory differs from the completed plan")
        except Exception as exc:
            raise Rejected("verify", "Flatpak finished but the reviewed changes could not be verified in the selected installation.",
                           uncertain=True) from exc
        return captured

    def _aborted(self, problem):
        return hasattr(problem, "matches") and problem.matches(self.api.Error.quark(), self.api.Error.ABORTED)

    def plan(self, selection):
        try:
            with deadline(self.gio) as cancel:
                return self._run(selection, cancel)
        except Rejected:
            raise
        except Exception as exc:
            raise unavailable("Cannot resolve a trusted Flatpak plan for this app.") from exc

    def apply(self, approved, progress, check_deadline):
        if not approved.executable:
            raise unavailable()
        progress("checking", None)
        # The user has approved one exact plan. Do not time out midway through
        # a real deployment. Its native status is authoritative.
        try:
            self._run(approved.selection, None, approved, progress, check_deadline)
        except Rejected:
            raise
        except Exception as exc:
            raise unavailable("Flatpak could not recheck the selected installation.") from exc
