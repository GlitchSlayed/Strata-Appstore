# SPDX-License-Identifier: GPL-3.0-only
"""Official DNF5 D-Bus transport; never launches a CLI or modifies trust policy."""
from __future__ import annotations

from contextlib import contextmanager, suppress
from dataclasses import dataclass
import json
import re
import tempfile

BUS = "org.rpm.dnf.v0"
ROOT = "/org/rpm/dnf/v0"
DBUS = "org.freedesktop.DBus"
DBUS_ROOT = "/org/freedesktop/DBus"
BACKEND = "dnf5daemon"

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,179}\Z")
EVR = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+~^-]{0,179}\Z")
ARCH = re.compile(r"[A-Za-z0-9_]{1,32}\Z")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:_+-]{0,179}\Z")
SESSION_PATH = re.compile(ROOT + r"/[A-Za-z0-9_/]+\Z")


@dataclass(frozen=True, slots=True)
class Package:
    name: str
    version: str
    arch: str
    repo: str
    installed: bool
    full_nevra: str
    origin: str

    @classmethod
    def parse(cls, row):
        name, evr, arch, repo = (row.get(k) for k in ("name", "evr", "arch", "repo_id"))
        installed, full = (row.get(k) for k in ("is_installed", "full_nevra"))
        if (not isinstance(name, str) or not NAME.fullmatch(name)
                or not isinstance(evr, str) or not EVR.fullmatch(evr)
                or not isinstance(arch, str) or not ARCH.fullmatch(arch)
                or not isinstance(repo, str) or not (repo == "@System" or REPO.fullmatch(repo))
                or type(installed) is not bool or installed != (repo == "@System")):
            raise ValueError("DNF5 returned an invalid RPM identity")
        exact = cls.nevra(name, evr, arch)
        if exact != full:
            raise ValueError("DNF5 RPM fields disagree with the exact NEVRA")
        origin = row.get("from_repo_id", "") if installed else repo
        if not isinstance(origin, str) or not REPO.fullmatch(origin):
            origin = ""
        # list_fd serializes an explicit zero epoch while the daemon's typed
        # list omits it. Use one identity for the catalog, solver and readback.
        return cls(name, evr.removeprefix("0:"), arch, repo, installed, exact, origin)

    @classmethod
    def from_goal(cls, value, *, installed):
        # Goal.resolve exposes NEVRA fields individually rather than full_nevra.
        name, evr, arch = (value.get(k) for k in ("name", "evr", "arch"))
        if not all(isinstance(part, str) for part in (name, evr, arch)):
            raise ValueError("DNF5 returned an incomplete solved RPM identity")
        return cls.parse(dict(value, full_nevra=cls.nevra(name, evr, arch), is_installed=installed))

    @staticmethod
    def nevra(name, evr, arch):
        return f"{name}-{evr if ':' in evr else '0:' + evr}.{arch}"

    def get_name(self):
        return self.name

    def get_version(self):
        return self.version

    def get_arch(self):
        return self.arch

    def get_id(self):
        source = ("installed" + (":" + self.origin if self.origin else "")) if self.installed else self.repo
        return ";".join((self.name, self.version, self.arch, source))


class Daemon:
    def __init__(self, gio, glib, bus=None):
        self.gio, self.glib = gio, glib
        self.bus = bus if bus is not None else gio.bus_get_sync(gio.BusType.SYSTEM, None)

    def _call(self, owner, path, iface, method, signature, values, reply, *, timeout=15000,
              interactive=False):
        flags = self.gio.DBusCallFlags.NO_AUTO_START
        if interactive:
            flags |= self.gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION
        return self.bus.call_sync(owner, path, iface, method,
                                  self.glib.Variant(signature, values),
                                  self.glib.VariantType.new(reply), flags, timeout, None).unpack()

    def options(self, pairs):
        return {key: self.glib.Variant(sig, value) for key, (sig, value) in pairs.items()}

    def owner(self):
        def owner():
            return self._call(DBUS, DBUS_ROOT, DBUS, "GetNameOwner", "(s)", (BUS,), "(s)")[0]
        try:
            value = owner()
        except self.glib.Error as exc:
            if self.gio.DBusError.get_remote_error(exc) != DBUS + ".Error.NameHasNoOwner":
                raise
            self._call(DBUS, DBUS_ROOT, DBUS, "StartServiceByName", "(su)", (BUS, 0), "(u)")
            value = owner()
        if not isinstance(value, str) or not re.fullmatch(r":\d+\.\d+", value):
            raise ValueError("DNF5 daemon has no verified D-Bus owner")
        return value

    def open(self, *, available=False, cache_only=True, keep_dependencies=False, metadata_only=False):
        owner = self.owner()
        options = {"load_system_repo": ("b", True), "load_available_repos": ("b", available)}
        config = {}
        if available and metadata_only:
            config["cacheonly"] = "metadata"
        elif available and cache_only:
            config["cacheonly"] = "all"
        if keep_dependencies:
            config["clean_requirements_on_remove"] = "false"
        if config:
            options["config"] = ("a{ss}", config)
        path, = self._call(owner, ROOT, BUS + ".SessionManager", "open_session",
                           "(a{sv})", (self.options(options),), "(o)")
        if not isinstance(path, str) or not SESSION_PATH.fullmatch(path):
            raise ValueError("DNF5 returned an invalid session object")
        return Session(self, owner, path)

    @contextmanager
    def session(self, **options):
        session = self.open(**options)
        try:
            yield session
        finally:
            session.close()


class Session:
    def __init__(self, daemon, owner, path):
        self.daemon, self.owner, self.path = daemon, owner, path
        self.closed = False

    def call(self, iface, method, signature, values, reply, **options):
        if self.closed:
            raise RuntimeError("The DNF5 session is closed")
        return self.daemon._call(self.owner, self.path, BUS + "." + iface, method,
                                 signature, values, reply, **options)

    def close(self):
        if not self.closed:
            self.closed = True
            with suppress(Exception):
                self.daemon._call(self.owner, ROOT, BUS + ".SessionManager", "close_session",
                                  "(o)", (self.path,), "(b)", timeout=2500)

    def packages(self, scope, *, names=(), limit_latest=False, bulk=False, exact=None):
        attrs = ["name", "evr", "arch", "repo_id", "from_repo_id", "is_installed", "full_nevra"]
        pairs = {"package_attrs": ("as", attrs), "scope": ("s", scope),
                 "interactive": ("b", False), "with_src": ("b", False),
                 "with_provides": ("b", False), "with_filenames": ("b", False),
                 "with_binaries": ("b", False), "with_nevra": ("b", True), "icase": ("b", False)}
        if exact is not None:
            name, evr, arch, repo = exact
            if (names or limit_latest or not NAME.fullmatch(name) or not EVR.fullmatch(evr)
                    or not ARCH.fullmatch(arch) or not REPO.fullmatch(repo)):
                raise ValueError("Invalid exact RPM identity")
            pairs["patterns"] = ("as", [Package.nevra(name, evr, arch)])
            pairs["repo"] = ("as", [repo])
            pairs["arch"] = ("as", [arch])
        elif names:
            if any(not NAME.fullmatch(name) or name.lower().endswith(".rpm") for name in names):
                raise ValueError("RPM names must be exact package names")
            pairs["patterns"] = ("as", list(names))
        if limit_latest:
            pairs["latest-limit"] = ("i", 1)
        if bulk:
            attrs.append("summary")
            return self.package_stream(pairs)
        rows, = self.call("rpm.Rpm", "list", "(a{sv})", (self.daemon.options(pairs),),
                          "(aa{sv})", timeout=35000 if scope != "installed" else 15000)
        return tuple(Package.parse(item) for item in rows)

    def package_stream(self, pairs):
        """Receive the daemon's newline-delimited JSON without a giant D-Bus reply."""
        daemon = self.daemon
        gio, glib = daemon.gio, daemon.glib
        context = glib.MainContext.new()
        loop = glib.MainLoop.new(context, False)
        results = {}

        def finished(_bus, _sender, _path, _iface, _signal, parameters):
            success, transfer, error = parameters.unpack()
            results[transfer] = (success, error)
            loop.quit()

        iface = BUS + ".rpm.Rpm"
        with tempfile.TemporaryFile() as output:
            fds = gio.UnixFDList.new()
            index = fds.append(output.fileno())
            context.push_thread_default()
            timer = glib.timeout_source_new_seconds(45)
            timer.set_callback(lambda *_: (loop.quit(), False)[1])
            subscription = daemon.bus.signal_subscribe(
                self.owner, iface, "write_to_fd_finished", self.path, None,
                gio.DBusSignalFlags.NONE, finished)
            try:
                reply, _ = daemon.bus.call_with_unix_fd_list_sync(
                    self.owner, self.path, iface, "list_fd",
                    glib.Variant("(a{sv}h)", (daemon.options(pairs), index)),
                    glib.VariantType.new("(s)"), gio.DBusCallFlags.NO_AUTO_START,
                    15000, fds, None)
                transfer, = reply.unpack()
                timer.attach(context)
                loop.run()
                success, error = results.get(transfer, (False, "Package inventory transfer timed out."))
                if not success:
                    raise RuntimeError(error)
            finally:
                timer.destroy()
                daemon.bus.signal_unsubscribe(subscription)
                context.pop_thread_default()
            output.seek(0)
            result = []
            for line in output:
                row = json.loads(line)
                package = Package.parse(row)
                if not package.installed:
                    result.append((package.get_id(), str(row.get("summary", ""))[:600]))
            return result

    def run_goal(self, options, progress):
        """Listen on the same connection, owner and session as the held goal."""
        daemon = self.daemon
        glib, gio = daemon.glib, daemon.gio
        context = glib.MainContext.new()
        loop = glib.MainLoop.new(context, False)
        subscriptions = []
        errors = []
        applying = False

        def changed(_bus, sender, path, iface, signal, parameters):
            nonlocal applying
            if sender != self.owner or path != self.path:
                return
            values = parameters.unpack()
            if not values or values[0] != self.path:
                return
            if iface == BUS + ".Base" and signal == "download_progress" and not applying:
                progress("downloading", None)
            elif iface == BUS + ".rpm.Rpm" and signal == "transaction_before_begin":
                applying = True
                progress("applying", None)
            elif iface == BUS + ".rpm.Rpm" and signal == "transaction_elem_progress" and len(values) == 4:
                applying = True
                done, total = values[2:]
                if type(done) is int and type(total) is int and 0 <= done <= total and total:
                    progress("applying", done * 100 // total)

        def finished(bus, result, *_):
            try:
                bus.call_finish(result)
            except Exception as exc:
                errors.append(exc)
            finally:
                loop.quit()

        context.push_thread_default()
        try:
            for iface in (BUS + ".Base", BUS + ".rpm.Rpm"):
                subscriptions.append(daemon.bus.signal_subscribe(
                    self.owner, iface, None, self.path, None,
                    gio.DBusSignalFlags.NONE, changed))
            daemon.bus.call(
                self.owner, self.path, BUS + ".Goal", "do_transaction",
                glib.Variant("(a{sv})", (options,)), glib.VariantType.new("()"),
                gio.DBusCallFlags.NO_AUTO_START | gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
                600000, None, finished, None)
            loop.run()
        finally:
            for subscription in subscriptions:
                daemon.bus.signal_unsubscribe(subscription)
            context.pop_thread_default()
        if errors:
            raise errors[0]

    def repositories(self, *, cached=False):
        attrs = ["id", "name", "enabled", "pkg_gpgcheck", "repo_gpgcheck",
                 "baseurl", "metalink", "mirrorlist"]
        if cached:
            attrs = ["id", "cache_updated", "metadata_expire"]
        pairs = {"repo_attrs": ("as", attrs),
                 "enable_disable": ("s", "enabled" if cached else "all"),
                 "interactive": ("b", False)}
        rows, = self.call("rpm.Repo", "list", "(a{sv})", (self.daemon.options(pairs),), "(aa{sv})")
        return [row for row in rows if isinstance(row.get("id"), str) and REPO.fullmatch(row["id"])]

    def set_repository_enabled(self, repo_id, enabled):
        if not REPO.fullmatch(repo_id):
            raise ValueError("Invalid repository ID.")
        options = self.daemon.options({"interactive": ("b", True)})
        self.call("rpm.Repo", "enable_with_options" if enabled else "disable_with_options",
                  "(asa{sv})", ([repo_id], options), "()", timeout=120000, interactive=True)

    def checked_repositories(self):
        pairs = {"repo_attrs": ("as", ["id", "pkg_gpgcheck", "repo_gpgcheck"]),
                 "enable_disable": ("s", "enabled"), "interactive": ("b", False)}
        rows, = self.call("rpm.Repo", "list", "(a{sv})", (self.daemon.options(pairs),), "(aa{sv})")
        return frozenset(r["id"] for r in rows if isinstance(r.get("id"), str)
                         and REPO.fullmatch(r["id"]) and r.get("pkg_gpgcheck") is True
                         and (not r["id"].startswith("strata-software-") or r.get("repo_gpgcheck") is True))


def inventory(daemon, *, updates=False):
    with daemon.session() as session:
        rows = session.packages("installed")
    if not rows or not all(row.installed for row in rows):
        raise RuntimeError("DNF5 did not return the installed RPM inventory")
    installed, available, warning = {}, {}, ""
    for row in dict.fromkeys(rows):
        installed.setdefault(row.name, []).append(row)
    if updates:
        try:
            with daemon.session(available=True) as session:
                candidates = session.packages("upgrades", limit_latest=True)
                if not session.checked_repositories():
                    raise RuntimeError("DNF5 did not report any enabled repositories with RPM signature checks")
            if any(row.installed for row in candidates):
                raise ValueError("DNF5 update rows unexpectedly include installed packages")
            choices = {}
            for row in candidates:
                choices.setdefault((row.name, row.arch), set()).add(row.get_id())
            available = {key: next(iter(matches)) for key, matches in choices.items()
                         if len(matches) == 1}
            if len(available) != len(choices):
                warning = "Some Fedora RPM updates had several equally eligible sources and were omitted."
        except Exception as exc:
            warning = "DNF5 updates unavailable: " + str(exc)
    return BACKEND, installed, available, warning


def read_system(daemon, *, updates=False, repositories=False, browse=False, read_available=True):
    domains = {"repository_capability": ("complete", True, "")}
    try:
        with daemon.session() as session:
            installed = session.packages("installed")
            latest = session.packages("installed", limit_latest=True) if browse else ()
        if not installed or not all(row.installed for row in installed):
            raise RuntimeError("DNF5 did not return the installed RPM inventory.")
        domains["inventory"] = ("complete", {"backend": BACKEND,
                                             "ids": sorted({r.get_id() for r in installed}),
                                             "latest": sorted({r.get_id() for r in latest})}, "")
    except Exception as exc:
        domains["inventory"] = ("unavailable", None, "DNF5 inventory: " + str(exc))
    if repositories:
        try:
            with daemon.session(available=True, cache_only=False) as session:
                loaded, = session.call("Base", "read_all_repos", "()", (), "(b)", timeout=60000)
                if not loaded:
                    raise RuntimeError("DNF5 could not load repository metadata.")
            domains["repositories"] = ("complete", {}, "")
        except Exception as exc:
            domains["repositories"] = ("unavailable", None, "Repository refresh: " + str(exc))
    if browse:
        try:
            with daemon.session() as session:
                domains["repo_list"] = ("complete", session.repositories(), "")
        except Exception as exc:
            domains["repo_list"] = ("unavailable", None, "DNF5 repository list: " + str(exc))
    if browse and read_available:
        try:
            with daemon.session(available=True) as session:
                records = session.packages("available", limit_latest=True, bulk=True)
                trusted = session.checked_repositories()
                with suppress(Exception):
                    cache = session.repositories(cached=True)
                    domains["repo_cache"] = ("complete", {row["id"]: row for row in cache}, "")
            domains["available"] = ("complete", {"records": records, "trusted": sorted(trusted)}, "")
        except Exception as exc:
            domains["available"] = ("unavailable", None, "Cached DNF5 packages: " + str(exc))
    if updates and read_available:
        try:
            with daemon.session(available=True) as session:
                loaded, = session.call("Base", "read_all_repos", "()", (), "(b)", timeout=35000)
                if not loaded:
                    raise RuntimeError("Repository metadata is unavailable. Refresh repositories to try again.")
                candidates = session.packages("upgrades", limit_latest=True)
                checked_repos = session.checked_repositories()
            if any(row.installed for row in candidates):
                raise ValueError("DNF5 update rows unexpectedly include installed packages.")
            domains["updates"] = ("complete", ([row.get_id() for row in candidates], checked_repos), "")
        except Exception as exc:
            domains["updates"] = ("unavailable", None, "DNF5 update check: " + str(exc))
    return {"backend": BACKEND, "domains": domains}
