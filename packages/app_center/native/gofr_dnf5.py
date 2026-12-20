# SPDX-License-Identifier: GPL-3.0-only
"""Strata Appstore's native DNF5 catalog transport."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import re

BUS_NAME = "org.rpm.dnf.v0"
OBJECT_PATH = "/org/rpm/dnf/v0"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,179}\Z")
EVR = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+~^-]{0,179}\Z")
ARCH = re.compile(r"[A-Za-z0-9_]{1,32}\Z")


@dataclass(frozen=True, slots=True)
class Package:
    name: str
    version: str
    arch: str
    repo: str
    installed: bool

    @classmethod
    def parse(cls, value):
        name, evr, arch, repo = (value.get(k) for k in ("name", "evr", "arch", "repo_id"))
        installed = value.get("is_installed")
        if (not isinstance(name, str) or not NAME.fullmatch(name)
                or not isinstance(evr, str) or not EVR.fullmatch(evr)
                or not isinstance(arch, str) or not ARCH.fullmatch(arch)
                or not isinstance(repo, str) or not repo or ";" in repo
                or type(installed) is not bool
                or installed != (repo == "@System")):
            raise ValueError("DNF5 supplied an invalid package identity")
        return cls(name, evr, arch, repo, installed)

    def get_name(self):
        return self.name

    def get_version(self):
        return self.version

    def get_arch(self):
        return self.arch

    def get_id(self):
        return ";".join((self.name, self.version, self.arch,
                         "installed" if self.installed else self.repo))


class Daemon:
    def __init__(self, gio, glib):
        self.gio, self.glib = gio, glib
        self.bus = gio.bus_get_sync(gio.BusType.SYSTEM, None)

    def call(self, path, interface, method, signature, values, reply, *, timeout=15000):
        return self.bus.call_sync(
            BUS_NAME, path, BUS_NAME + "." + interface, method,
            self.glib.Variant(signature, values), self.glib.VariantType.new(reply),
            self.gio.DBusCallFlags.NONE, timeout, None
        ).unpack()

    def options(self, pairs):
        return {key: self.glib.Variant(sig, value) for key, (sig, value) in pairs.items()}

    @contextmanager
    def session(self, *, available=False):
        options = self.options({"load_system_repo": ("b", True),
                                "load_available_repos": ("b", available)})
        path, = self.call(OBJECT_PATH, "SessionManager", "open_session",
                          "(a{sv})", (options,), "(o)")
        if not path.startswith(OBJECT_PATH + "/"):
            raise ValueError("DNF5 returned an invalid session")
        try:
            yield path
        finally:
            try:
                self.call(OBJECT_PATH, "SessionManager", "close_session", "(o)", (path,), "(b)",
                          timeout=2000)
            except Exception:
                # A disappeared daemon no longer owns this session.
                pass

    def packages(self, path, scope):
        attrs = ["name", "evr", "arch", "repo_id", "is_installed"]
        options = self.options({"package_attrs": ("as", attrs), "scope": ("s", scope),
                                "interactive": ("b", False), "with_src": ("b", False),
                                **({"latest-limit": ("i", 1)} if scope == "upgrades" else {})})
        rows, = self.call(path, "rpm.Rpm", "list", "(a{sv})", (options,), "(aa{sv})",
                          timeout=35000 if scope == "upgrades" else 15000)
        return tuple(Package.parse(item) for item in rows)


def inventory(daemon, *, updates=False):
    with daemon.session() as path:
        rows = daemon.packages(path, "installed")
    if not rows or not all(row.installed for row in rows):
        raise RuntimeError("DNF5 did not return the installed RPM inventory")
    installed, available, warning = {}, {}, ""
    for row in rows:
        installed.setdefault(row.name, []).append(row)
    if updates:
        try:
            with daemon.session(available=True) as path:
                candidates = daemon.packages(path, "upgrades")
            if any(row.installed for row in candidates):
                raise ValueError("DNF5 update rows unexpectedly include installed packages")
            versions = {}
            for row in candidates:
                versions.setdefault((row.name, row.arch), set()).add(row.version)
            available = {key: version_set.pop() for key, version_set in versions.items()
                         if len(version_set) == 1}
            if len(available) != len(versions):
                warning = "Some RPMs have ambiguous update candidates."
        except Exception as exc:
            warning = "Updates unavailable: " + str(exc)
    return "dnf5daemon", installed, available, warning
