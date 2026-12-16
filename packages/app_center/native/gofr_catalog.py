#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""GOFR's read-only native catalog bridge. No package manager command lines.

One isolated helper per window. GTK/Flutter owns the interface; native work is
off the UI thread. A cached query never opens a bus or talks to a remote.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from typing import Iterable, Optional


def normalized(value: str) -> str:
    return value.strip().casefold().removesuffix(".desktop")


def plain(value: Optional[str], cap=4096) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value or "")).split())[:cap]


@dataclasses.dataclass(frozen=True, slots=True)
class Source:
    component: str
    name: str
    provider: str
    package: str
    scope: str = "system"
    origin: str = ""
    summary: str = ""
    description: str = ""
    developer: str = ""
    license: str = ""
    categories: str = ""
    icon: str = ""
    installed: Optional[bool] = None
    version: str = ""
    update: Optional[str] = None
    backend: str = ""
    size: Optional[int] = None
    package_id: str = ""

    @property
    def key(self):
        # A variant is not just an application ID. Flatpak name, branch,
        # architecture, scope and remote remain independent down to review.
        parts = (self.provider, self.scope, self.origin, self.package, self.component)
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    @property
    def group(self):
        # Never join by a translated name or repository-local package alias.
        return normalized(self.component) or self.key


SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
    variant TEXT PRIMARY KEY, app TEXT, name TEXT, summary TEXT, icon TEXT,
    provider TEXT, installed INTEGER, upgradable INTEGER, details TEXT
);
CREATE INDEX IF NOT EXISTS by_app ON sources(app, installed DESC, variant);
CREATE INDEX IF NOT EXISTS by_name ON sources(name COLLATE NOCASE, app);
CREATE INDEX IF NOT EXISTS by_provider ON sources(provider, app);
CREATE TABLE IF NOT EXISTS cards(
    app TEXT UNIQUE, name TEXT, summary TEXT, icon TEXT, formats INTEGER,
    installations INTEGER, updates INTEGER
);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    name, identifier, package, summary, categories, developer,
    content='', prefix='1 2 3', tokenize='unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS status(
    provider TEXT PRIMARY KEY, synced INTEGER, warning TEXT, backend TEXT
);
"""


class Catalog:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=4)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def replace(self, provider, entries: Iterable[Source], warning="", backend=""):
        # One transaction per complete source. Queries use the old WAL
        # snapshot until both content and search data are ready to swap.
        rows = {entry.key: entry for entry in entries}
        if any(row.provider != provider for row in rows.values()):
            raise ValueError("Provider ownership mismatch")
        with self.db:
            self.db.execute("DELETE FROM sources WHERE provider = ?", (provider,))
            keys = [f.name for f in dataclasses.fields(Source)]
            values = (
                (key, row.group, row.name, row.summary, row.icon, provider,
                 row.installed, bool(row.update),
                 json.dumps({name: getattr(row, name) for name in keys},
                            ensure_ascii=False, separators=(",", ":")))
                for key, row in rows.items())
            self.db.executemany("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?)", values)
            self._index()
            self.db.execute("INSERT OR REPLACE INTO status VALUES (?,?,?,?)",
                            (provider, int(time.time()), warning, backend))

    def _index(self):
        # Precompute one browse row per app during refresh. Ordered rowids
        # let FTS stop at the current page instead of ranking every hit.
        self.db.execute("INSERT INTO search(search) VALUES('delete-all')")
        self.db.execute("DELETE FROM cards")
        self.db.execute("""
          WITH grouped AS (
            SELECT app,
              MAX(provider='system') + 2*MAX(provider='flatpak') AS formats,
              MAX(provider='system' AND installed IS 1) +
                2*MAX(provider='flatpak' AND installed IS 1) AS installations,
              MAX(provider='system' AND upgradable=1) +
                2*MAX(provider='flatpak' AND upgradable=1) AS updates
            FROM sources GROUP BY app
          )
          INSERT INTO cards
            SELECT g.app, s.name, s.summary, s.icon, g.formats, g.installations, g.updates
            FROM grouped g JOIN sources s ON s.rowid=(
              SELECT rowid FROM sources WHERE app=g.app
              ORDER BY installed DESC, provider DESC, variant LIMIT 1)
            ORDER BY s.name COLLATE NOCASE, g.app
        """)
        self.db.execute("""
          INSERT INTO search(rowid,name,identifier,package,summary,categories,developer)
            SELECT c.rowid, group_concat(s.name, ' '), c.app,
              group_concat(json_extract(s.details, '$.package'), ' '),
              group_concat(s.summary, ' '),
              group_concat(json_extract(s.details, '$.categories'), ' '),
              group_concat(json_extract(s.details, '$.developer'), ' ')
            FROM cards c JOIN sources s ON s.app=c.app GROUP BY c.rowid ORDER BY c.rowid
        """)

    def failed(self, provider, reason):
        # An absent daemon/failed refresh must not destroy a usable snapshot.
        with self.db:
            self.db.execute(
                "INSERT INTO status VALUES (?,NULL,?,'') ON CONFLICT(provider) "
                "DO UPDATE SET warning=excluded.warning", (provider, reason))

    def status(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM status ORDER BY provider")]

    def search(self, query="", view="all", provider="all", offset=0, limit=40):
        if view not in {"all", "installed", "updates"} or provider not in {"all", "system", "flatpak"}:
            raise ValueError("Unknown filter")
        if not isinstance(query, str) or len(query) > 256:
            raise ValueError("Invalid search text")
        if type(offset) is not int or type(limit) is not int or not 0 <= offset <= 100000 or not 1 <= limit <= 80:
            raise ValueError("Invalid page bounds")
        terms = re.findall(r"[^\W_]+", query, re.UNICODE)[:10]
        if query.strip() and not terms:
            return {"rows": [], "more": False}
        mask = {"all":3, "system":1, "flatpak":2}[provider]
        column = {"all":"formats", "installed":"installations", "updates":"updates"}[view]
        condition = f"c.{column} & ?"
        if terms:
            query_string = " AND ".join('"' + t + '"*' for t in terms)
            # First match app names; only fill remaining slots from other
            # metadata. Both scans are rowid ordered and disjoint.
            title = "name : (" + query_string + ")"
            sql = f"""SELECT * FROM (
                SELECT c.* FROM search JOIN cards c ON c.rowid=search.rowid
                WHERE search MATCH ? AND {condition} ORDER BY search.rowid
              ) UNION ALL SELECT * FROM (
                SELECT c.* FROM search JOIN cards c ON c.rowid=search.rowid
                WHERE search MATCH ? AND {condition} ORDER BY search.rowid
              ) LIMIT ? OFFSET ?"""
            args = (title, mask, "(" + query_string + ") NOT " + title, mask)
        else:
            sql = f"SELECT c.* FROM cards c WHERE {condition} ORDER BY c.rowid LIMIT ? OFFSET ?"
            args = (mask,)
        rows = []
        for r in self.db.execute(sql, (*args, limit+1, offset)):
            rows.append({"id": r["app"], "name": r["name"], "summary": r["summary"], "icon":r["icon"],
                         "sources":[name for bit,name in ((1,"system"),(2,"flatpak")) if bit & r["formats"]],
                         "installed":bool(r["installations"] & mask), "update":bool(r["updates"] & mask)})
        return {"rows":rows[:limit], "more":len(rows)>limit}

    def details(self, app):
        if not isinstance(app, str) or not app or len(app) > 512:
            raise ValueError("Invalid app ID")
        rows = list(self.db.execute("SELECT variant, details FROM sources WHERE app=? "
                                    "ORDER BY installed DESC, provider DESC, variant", (app,)))
        if not rows:
            raise ValueError("App no longer in this catalog")
        return [dict(json.loads(r["details"]), variant=r["variant"]) for r in rows]

    def preview(self, app, variant, action):
        # No commit operation exists in this protocol. Do not infer a package
        # manager command from text, IDs, desktop files or URI handlers.
        item = next((r for r in self.details(app) if r["variant"] == variant), None)
        if not item or item["installed"] is None:
            raise ValueError("Verify current source and installation state first")
        if action not in (["remove"] + (["update"] if item["update"] else [])
                          if item["installed"] else ["install"]):
            raise ValueError("Action unavailable for this source")
        return {"action": action, "provider": item["provider"], "origin": item["origin"],
                "scope": item["scope"], "target": item["package_id"] or item["package"],
                "executable": False}


def load_gi(name):
    import gi
    gi.require_version(name, "1.0")
    return getattr(__import__("gi.repository", fromlist=[name]), name)


def data_dir():
    path = Path(os.environ.get("XDG_DATA_HOME", ""))
    return path if path.is_absolute() else Path.home() / ".local/share"


def local_icon(filename, roots=None):
    # Never follow an icon in remote metadata to an unrelated local file.
    if not filename or not str(filename).endswith(".png"):
        return ""
    path = Path(filename)
    if not path.is_absolute():
        return ""
    if roots is None:
        roots = [Path("/usr/share/icons"), data_dir() / "icons",
                 *(Path(base) / kind / "icons"
                   for base in ("/usr/share", "/var/lib", "/var/cache")
                   for kind in ("swcatalog", "app-info"))]
    try:
        real = path.resolve(strict=True)
        if real.suffix != ".png" or not any(real.is_relative_to(root) for root in roots):
            return ""
        if not real.is_file() or real.stat().st_size > 4 * 1024 * 1024:
            return ""
        return str(real)
    except (OSError, ValueError, RuntimeError):
        return ""


def app_fields(component):
    developer = component.get_developer()
    icon = component.get_icon_by_size(64, 64) or component.get_icon_by_size(128, 128)
    filename = icon.get_filename() if icon else ""
    # Only local catalog PNGs are eligible, never network URLs.
    return dict(component=component.get_id() or "", name=plain(component.get_name(), 180),
                summary=plain(component.get_summary(), 360), description=plain(component.get_description()),
                developer=plain(developer.get_name(), 180) if developer else "",
                license=plain(component.get_project_license(), 256),
                categories=" ".join(component.get_categories() or [])[:512],
                icon=local_icon(filename))


def native_appstream(pool=None):
    AS = load_gi("AppStream")
    if pool is None:
        pool = AS.Pool.new()
        pool.set_flags(AS.PoolFlags.LOAD_OS_CATALOG | AS.PoolFlags.LOAD_OS_METAINFO)
    if not pool.load(None):
        raise RuntimeError("Cannot open local AppStream data")
    components = pool.get_components_by_kind(AS.ComponentKind.DESKTOP_APP)
    for component in components.as_array():
        package = component.get_pkgname()
        if component.get_id() and package and not component.get_bundle(AS.BundleKind.FLATPAK):
            yield Source(**app_fields(component), provider="system", package=package,
                         origin=component.get_origin() or "")


def packagekit_inventory(pk=None, *, updates=False):
    # libpackagekit-glib uses the distro's active backend. There is no
    # concurrent dnf process and no assumption that every role is implemented.
    pk = pk or load_gi("PackageKitGlib")
    control = pk.Control.new()
    if not control.get_properties(None):
        raise RuntimeError("PackageKit service unavailable")
    props = control.props
    backend = props.backend_name or "PackageKit"
    def supports(role):
        return bool(int(props.roles) & (1 << int(role)))
    if props.locked:
        raise RuntimeError("PackageKit is busy. Try again after that transaction finishes.")
    if not supports(pk.RoleEnum.GET_PACKAGES) or not int(props.filters) & (1 << int(pk.FilterEnum.INSTALLED)):
        raise RuntimeError(f"{backend} does not advertise installed-package listing")
    client = pk.Client.new()
    client.set_interactive(False)
    client.set_background(True)
    client.set_cache_age(0xffffffff)
    def read(method, flags):
        result = method(flags, None, lambda *args: None, None)
        error = result.get_error_code()
        if error is not None:
            raise RuntimeError(error.get_details() or "PackageKit query failed")
        if result.get_exit_code() != pk.ExitEnum.SUCCESS:
            raise RuntimeError("Incomplete PackageKit response")
        return result.get_package_array()
    by_name = {}
    for package in read(client.get_packages, 1 << int(pk.FilterEnum.INSTALLED)):
        by_name.setdefault(package.get_name(), []).append(package)
    available = {}
    warning = ""
    if updates:
        if supports(pk.RoleEnum.GET_UPDATES):
            try:
                for p in read(client.get_updates, 0):
                    available[p.get_name(), p.get_arch()] = p.get_version()
            except Exception as exc:
                warning = "Updates unavailable: " + str(exc)
        else:
            warning = "This PackageKit backend does not report updates."
    return backend, by_name, available, warning


def system_sources(*, updates=False, listing=native_appstream, inventory=packagekit_inventory):
    entries = list(listing())
    if not entries:
        return [], "No packaged desktop apps in the local AppStream catalog.", ""
    try:
        backend, installed, available, warning = inventory(updates=updates)
    except Exception as exc:
        return entries, "Installation state unknown: " + str(exc), ""
    result = []
    for item in entries:
        packages = installed.get(item.package, [])
        if not packages:
            result.append(dataclasses.replace(item, installed=False, backend=backend))
            continue
        # Keep the exact PackageKit ID for review. Avoid presenting an arbitrary
        # multilib architecture as the sole installed copy.
        for p in packages:
            result.append(dataclasses.replace(
                item, installed=True, version=p.get_version() or "", backend=backend,
                scope="system:" + (p.get_arch() or "unknown"), package_id=p.get_id(),
                update=available.get((p.get_name(), p.get_arch()))))
    return result, warning, backend


def flatpak_catalog(path, scope, origin, arch):
    AS = load_gi("AppStream")
    from gi.repository import Gio
    metadata = AS.Metadata.new()
    metadata.set_format_style(AS.FormatStyle.CATALOG)
    if not metadata.parse_file(Gio.File.new_for_path(str(path)), AS.FormatKind.XML):
        raise RuntimeError("Cannot parse cached Flatpak AppStream metadata")
    for comp in metadata.get_components().as_array():
        if comp.get_kind() != AS.ComponentKind.DESKTOP_APP or not comp.get_id():
            continue
        bundle = comp.get_bundle(AS.BundleKind.FLATPAK)
        if not bundle:
            continue
        ref = bundle.get_id() or ""
        parts = ref.split("/")
        if len(parts) != 4 or parts[0] != "app" or parts[2] != arch or not all(parts):
            continue
        fields = app_fields(comp)
        if not fields["icon"] and re.fullmatch(r"[a-zA-Z0-9_.-]+", parts[1]):
            root = path.parent.resolve() / "icons"
            for size in ("64x64", "128x128"):
                fields["icon"] = local_icon(root / size / (parts[1] + ".png"), [root])
                if fields["icon"]:
                    break
        yield Source(**fields, package=ref, scope=scope, origin=origin,
                     provider="flatpak", installed=False, backend="libflatpak")


def flatpak_locations():
    # Opening a new user installation can create an OSTree repository.
    # Probe existing locations only, including custom system installations.
    user = Path(os.environ.get("FLATPAK_USER_DIR", data_dir() / "flatpak"))
    system = Path(os.environ.get("FLATPAK_SYSTEM_DIR", "/var/lib/flatpak"))
    specific = Path(os.environ.get("FLATPAK_CONFIG_DIR", "/etc/flatpak"))
    def exists(folder):
        return folder.is_absolute() and (folder / "repo/config").is_file()
    return exists(user), exists(system) or any((specific / "installations.d").glob("*.conf"))


def flatpak_sources(*, updates=False, fp=None, catalog=flatpak_catalog, locations=flatpak_locations):
    fp = fp or load_gi("Flatpak")
    problems, result = [], {}
    installations = []
    user, system = locations()
    for active, acquire in ((user, lambda: [fp.Installation.new_user(None)]),
                            (system, lambda: fp.get_system_installations(None))):
        if not active:
            continue
        try:
            installations.extend(acquire())
        except Exception as exc:
            problems.append(str(exc))
    if not installations:
        if problems:
            raise RuntimeError("; ".join(problems))
        return [], "No existing Flatpak installation found.", "libflatpak"
    for inst in installations:
        scope = "user" if inst.get_is_user() else "system:" + (inst.get_id() or "default")
        inst.set_no_interaction(True)
        try:
            installed = inst.list_installed_refs_by_kind(fp.RefKind.APP, None)
        except Exception as exc:
            problems.append(f"{scope}: {exc}")
            installed = None
        try:
            remotes = inst.list_remotes(None)
        except Exception as exc:
            problems.append(f"{scope}: {exc}")
            remotes = []
        for remote in remotes:
            if remote.get_disabled() or remote.get_noenumerate():
                continue
            origin = remote.get_name()
            try:
                arch = fp.get_default_arch()
                folder = remote.get_appstream_dir(arch)
                root = Path(folder.get_path()) if folder and folder.get_path() else None
                path = next((root / name for name in ("appstream.xml.gz", "appstream.xml")
                             if root and (root / name).is_file()), None)
                if not path:
                    problems.append(f"{scope} · {origin}: no cached app metadata.")
                    continue
                for item in catalog(path, scope, origin, arch):
                    result[scope, origin, item.package] = (item if installed is not None
                                                          else dataclasses.replace(item, installed=None))
            except Exception as exc:
                problems.append(f"{scope} · {origin}: {exc}")
        for ref in installed or ():
            origin = ref.get_origin() or ""
            identity = scope, origin, ref.format_ref()
            match = result.get(identity) or Source(
                component=ref.get_name(), package=ref.format_ref(), origin=origin,
                scope=scope, provider="flatpak", backend="libflatpak",
                name=ref.get_appdata_name() or ref.get_name(),
                summary=ref.get_appdata_summary() or "", license=ref.get_appdata_license() or "")
            # This is a locally known, already fetched update only. Do not
            # contact remotes to pretend we know the full online update count.
            latest = ref.get_latest_commit() if updates else None
            result[identity] = dataclasses.replace(
                match, installed=True, version=ref.get_appdata_version() or (ref.get_commit() or "")[:12],
                update=latest[:12] if latest and latest != ref.get_commit() else None,
                size=ref.get_installed_size())
    return list(result.values()), "; ".join(problems), "libflatpak"


class Bridge:
    def __init__(self, dbpath, send, providers=None):
        self.path = dbpath
        self.send = send
        self.catalog = Catalog(dbpath)
        self.providers = providers or {"system": system_sources, "flatpak": flatpak_sources}
        self.refreshing = set()
        self.lock = threading.Lock()

    def refresh(self, updates=False):
        with self.lock:
            if self.refreshing:
                return False
            self.refreshing.update(self.providers)
        for provider, collect in self.providers.items():
            threading.Thread(target=self._refresh, args=(provider, collect, updates),
                             daemon=True, name="catalog-" + provider).start()
        return True

    def _refresh(self, provider, collect, updates):
        started = time.perf_counter()
        try:
            with contextlib.closing(Catalog(self.path)) as db:
                try:
                    rows, warning, backend = collect(updates=updates)
                    collected = time.perf_counter()
                    db.replace(provider, rows, warning[:600], backend)
                    result = {"count": len(rows), "read_ms": round((collected-started)*1000, 3)}
                except Exception as exc:
                    db.failed(provider, str(exc)[:600])
                    result = {"error": str(exc)[:600]}
        except Exception as exc:
            result = {"error": str(exc)[:600]}
        with self.lock:
            self.refreshing.discard(provider)
            busy = bool(self.refreshing)
            self.send({"event": "refresh", "provider": provider, "busy": busy,
                       "total_ms": round((time.perf_counter()-started)*1000, 3), **result})

    def handle(self, message):
        op = message.get("op")
        if op == "search":
            page = self.catalog.search(message.get("text", ""), message.get("view", "all"),
                                       message.get("source", "all"), message.get("offset", 0),
                                       message.get("limit", 40))
            if (message.get("feature") is True and not message.get("text")
                    and not message.get("offset") and message.get("view", "all") == "all"):
                # Only advertise a collection when the user's current sources
                # contain matching apps. Same query as the banner action.
                page["feature"] = self.catalog.search(
                    "graphics", provider=message.get("source", "all"), limit=3)["rows"]
            return page
        if op == "details":
            return {"variants": self.catalog.details(message["app"])}
        if op == "status":
            return {"sources": self.catalog.status(), "busy": bool(self.refreshing)}
        if op == "preview":
            return self.catalog.preview(message["app"], message["variant"], message["action"])
        if op == "refresh":
            return {"started": self.refresh(updates=message.get("updates") is True)}
        raise ValueError("Unsupported operation: this build is read-only")


def cache_path():
    root = Path(os.environ.get("XDG_CACHE_HOME", ""))
    if not root.is_absolute():
        root = Path.home() / ".cache"
    directory = root / "gofr-app-center"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory / "catalog-v2.sqlite"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--probe", action="store_true", help="Check native metadata libraries only")
    args = parser.parse_args()
    if args.probe:
        report = {}
        for name in ("AppStream", "PackageKitGlib", "Flatpak"):
            try:
                load_gi(name)
                report[name] = "available"
            except Exception as exc:
                report[name] = str(exc)
        print(json.dumps(report))
        return 0 if all(value == "available" for value in report.values()) else 1
    if not args.serve:
        parser.error("choose --probe or --serve")
    os.umask(0o077)
    output_lock = threading.Lock()
    def send(obj):
        with output_lock:
            print(json.dumps(obj, separators=(",", ":"), ensure_ascii=False), flush=True)
    service = Bridge(cache_path(), send)
    send({"event": "ready", "version": 1, "sources": service.catalog.status()})
    for raw in sys.stdin.buffer:
        request_id = None
        try:
            if len(raw) > 8192:
                raise ValueError("Request too large")
            msg = json.loads(raw)
            request_id = msg["id"]
            if type(request_id) is not int or request_id < 0:
                raise ValueError("Invalid request ID")
            result = service.handle(msg)
            send({"id": request_id, "data": result})
        except (KeyError, ValueError, TypeError, sqlite3.Error) as exc:
            send({"id": request_id, "error": str(exc)[:300]})
    service.catalog.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
