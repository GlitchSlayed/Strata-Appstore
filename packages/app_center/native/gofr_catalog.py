#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Strata Software's native catalog and reviewed transaction bridge. No package manager command lines.

One isolated helper per window. GTK/Flutter owns the interface; native work is
off the UI thread. A cached query never opens a bus or talks to a remote.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import fcntl
import functools
import hashlib
import html
from html.parser import HTMLParser
import importlib.util
import json
import os
import platform
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import threading
import time
from typing import Iterable, Optional
from urllib.parse import urlsplit


def normalized(value: str) -> str:
    # AppStream IDs are case-sensitive. Only normalize the legacy desktop suffix.
    return value.strip().removesuffix(".desktop")


def plain(value: Optional[str], cap=4096) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value or "")).split())[:cap]


class DescriptionText(HTMLParser):
    """Preserve AppStream paragraphs and lists without rendering its markup."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "ul", "ol"}:
            self.parts.append("\n\n")
        elif tag == "li":
            self.parts.append("\n• ")

    def handle_endtag(self, tag):
        if tag in {"p", "ul", "ol"}:
            self.parts.append("\n\n")
        elif tag == "li":
            self.parts.append("\n")

    def handle_data(self, text):
        self.parts.append(re.sub(r"\s+", " ", text))


def description_text(markup):
    if not markup:
        return ""
    parser = DescriptionText()
    parser.feed(markup[:32_768])
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:4096]


@dataclasses.dataclass(frozen=True, slots=True)
class Screenshot:
    caption: str
    url: str


def https_media(value):
    if not value or len(value) > 2048 or any(ord(c) <= 32 for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme == "https" and parsed.hostname and parsed.username is None and parsed.password is None:
            return value
    except ValueError:
        pass
    return ""


def screenshot_links(component):
    out, seen = [], set()
    for screenshot in component.get_screenshots_all() or ():
        images = [(image, https_media(image.get_url())) for image in screenshot.get_images() or ()]
        valid = [(image, url) for image, url in images if url]
        if not valid:
            continue
        # Prefer the source-resolution frame over thumbnails. No image is
        # fetched by the helper; catalog media cannot initiate network access.
        _, url = max(valid, key=lambda pair: pair[0].get_width() * pair[0].get_height())
        if url not in seen:
            out.append(Screenshot(plain(screenshot.get_caption(), 240), url))
            seen.add(url)
        if len(out) == 10:
            break
    return tuple(out)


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
    update_package_id: str = ""
    update_issue: str = ""
    stale: bool = False
    commit: str = ""
    metadata_id: str = ""
    screenshots: tuple[Screenshot, ...] = ()

    @property
    def key(self):
        # A variant is not just an application ID. Flatpak name, branch,
        # architecture, scope and remote remain independent down to review.
        parts = (self.provider, self.scope, self.origin, self.package, self.component)
        if self.provider == "system" and self.package_id:
            parts += (self.package_id,)
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    @property
    def group(self):
        # Never join by a translated name or repository-local package alias.
        return normalized(self.component) or self.key


SOURCE_FIELDS = tuple(f.name for f in dataclasses.fields(Source) if f.name != "screenshots")


@dataclasses.dataclass(frozen=True, slots=True)
class UpdateCheck:
    state: str
    apps: int | None = None
    other: int | None = None
    warning: str = ""
    checked_scopes: frozenset[str] = frozenset()

    def verified(self, scope):
        return self.state == "complete" or scope in self.checked_scopes


@dataclasses.dataclass(frozen=True, slots=True)
class ProviderRead:
    rows: list[Source]
    warning: str
    backend: str
    updates: UpdateCheck | None = None
    inventory_available: bool | None = None
    packages: list[dict] | None = None
    package_failures: frozenset[tuple] = frozenset()

    def __iter__(self):
        return iter((self.rows, self.warning, self.backend))


SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
    variant TEXT PRIMARY KEY, app TEXT, name TEXT, summary TEXT, icon TEXT,
    provider TEXT, installed INTEGER, upgradable INTEGER, details TEXT
);
CREATE INDEX IF NOT EXISTS by_app ON sources(app, installed DESC, variant);
CREATE INDEX IF NOT EXISTS by_name ON sources(name COLLATE NOCASE, app);
CREATE INDEX IF NOT EXISTS by_provider ON sources(provider, app);
CREATE INDEX IF NOT EXISTS app_update_package ON sources(json_extract(details, '$.package_id'))
    WHERE provider='system' AND installed=1 AND upgradable=1;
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
CREATE TABLE IF NOT EXISTS revisions(provider TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS system_snapshots(
    domain TEXT PRIMARY KEY, state TEXT NOT NULL, checked INTEGER NOT NULL,
    synced INTEGER, warning TEXT NOT NULL, data TEXT
);
CREATE TABLE IF NOT EXISTS package_entries(
    variant TEXT PRIMARY KEY, provider TEXT NOT NULL, name TEXT NOT NULL,
    origin TEXT NOT NULL, installed INTEGER, upgradable INTEGER NOT NULL, details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS package_browse ON package_entries(name COLLATE NOCASE, variant);
CREATE INDEX IF NOT EXISTS package_provider ON package_entries(provider);
CREATE INDEX IF NOT EXISTS package_updates ON package_entries(upgradable);
CREATE TABLE IF NOT EXISTS operation_receipts(
    provider TEXT PRIMARY KEY, state TEXT NOT NULL, at INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS update_state(
    provider TEXT PRIMARY KEY, checked INTEGER, state TEXT,
    app_count INTEGER, other_count INTEGER, warning TEXT
);
"""


class Catalog:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=4)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.executescript(SCHEMA)
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def _stale_system(self, entries):
        # An AppStream entry is not proof of installation. Keep the exact last
        # verified RPM on a matching metadata record, visibly stale.
        old = {}
        statement = "SELECT details FROM sources WHERE provider='system'"
        if entries:
            statement += " AND installed=1"
        for row in self.db.execute(statement):
            stored = json.loads(row[0])
            pictures = tuple(Screenshot(**picture) for picture in stored.pop("screenshots", []))
            prior = Source(**stored, screenshots=pictures)
            old.setdefault((prior.component, prior.package, prior.origin, prior.metadata_id), []).append(prior)
        if not entries:
            for items in old.values():
                for prior in items:
                    yield dataclasses.replace(prior, stale=prior.installed is True,
                                              installed=True if prior.installed is True else None)
            return
        for entry in entries:
            key = (entry.component, entry.package, entry.origin, entry.metadata_id)
            if key not in old:
                yield entry
                continue
            for prior in old[key]:
                yield dataclasses.replace(
                    entry, installed=True, stale=True, backend=prior.backend, scope=prior.scope,
                    package_id=prior.package_id, version=prior.version, update=prior.update,
                    update_package_id=prior.update_package_id)

    def replace(self, provider, entries: Iterable[Source], warning="", backend="", updates=None,
                *, inventory_available=None, projected=False, update_checked=None):
        # One transaction per complete source. Queries use the old WAL
        # snapshot until both content and search data are ready to swap.
        if provider == "system" and inventory_available is False:
            entries = self._stale_system(list(entries))
            previous = self.db.execute("SELECT backend FROM status WHERE provider='system'").fetchone()
            backend = backend or (previous[0] if previous else "")
            updates = updates or UpdateCheck("unavailable", warning=warning)
        previous_updates = {
            row["variant"]: json.loads(row["details"])
            for row in self.db.execute(
                "SELECT variant,details FROM sources WHERE provider=? AND upgradable=1", (provider,)
            )
        }
        rows = {}
        for entry in entries:
            old = previous_updates.get(entry.key)
            if (not projected and old and entry.installed and not entry.update
                    and (updates is None or not updates.verified(entry.scope))
                    and all(getattr(entry, k) == old.get(k) for k in ("version", "commit", "package_id"))):
                entry = dataclasses.replace(
                    entry, update=old["update"], update_package_id=old.get("update_package_id", ""))
            rows[entry.key] = entry
        if any(row.provider != provider for row in rows.values()):
            raise ValueError("Provider ownership mismatch")
        # Canonical per-source fingerprints let a periodic read update health
        # and freshness without rewriting the source rows or rebuilding FTS.
        values = []
        fingerprint = hashlib.sha256(b"strata-source-v1\n")
        for key, row in sorted(rows.items()):
            detail = {field: getattr(row, field) for field in SOURCE_FIELDS}
            if row.screenshots:
                detail["screenshots"] = [dataclasses.asdict(image) for image in row.screenshots]
            text = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
            for part in (key, row.group, text):
                fingerprint.update(part.encode())
                fingerprint.update(b"\0")
            values.append((key, row.group, row.name, row.summary, row.icon, provider,
                           row.installed, bool(row.update), text))
        signature = fingerprint.hexdigest()
        with (contextlib.nullcontext() if self.db.in_transaction else self.db):
            # The first write acquires the writer lock before the fingerprint
            # check; two independently completing readers cannot race it.
            self.db.execute("INSERT OR REPLACE INTO status VALUES (?,?,?,?)",
                            (provider, int(time.time()), warning, backend))
            self._record_updates(provider, updates, checked=update_checked)
            previous = self.db.execute("SELECT fingerprint FROM revisions WHERE provider=?",
                                       (provider,)).fetchone()
            if previous and previous[0] == signature:
                return False
            self.db.execute("DELETE FROM sources WHERE provider=?", (provider,))
            self.db.executemany("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?)", values)
            self._index()
            self.db.execute("INSERT OR REPLACE INTO revisions VALUES (?,?)", (provider, signature))
        return True

    def system_snapshot(self, domain):
        row = self.db.execute("SELECT * FROM system_snapshots WHERE domain=?", (domain,)).fetchone()
        if row is None:
            return {"state": "unchecked", "synced": None, "data": None, "warning": ""}
        return dict(row) | {"data": json.loads(row["data"]) if row["data"] is not None else None}

    def _save_system_snapshot(self, domain, state, data, warning):
        previous = self.system_snapshot(domain)
        now = int(time.time())
        self.db.execute(
            "INSERT OR REPLACE INTO system_snapshots VALUES (?,?,?,?,?,?)",
            (domain, state, now, now if state == "complete" else previous["synced"],
             plain(warning, 600), json.dumps(data if data is not None else previous["data"])),
        )

    def refresh_system(self, collection):
        """Publish independent provider snapshots and their derived catalog together."""
        with self.db:
            # Establish write ownership before reading the prior projection.
            self.db.execute("UPDATE system_snapshots SET checked=checked WHERE domain='inventory'")
            old_inventory = self.system_snapshot("inventory")
            new_backend = collection["backend"] or (old_inventory["data"] or {}).get("backend", "")
            previous_backend = (old_inventory["data"] or {}).get("backend")
            previous_adapter = (old_inventory["data"] or {}).get("adapter")
            adapter = collection.get("adapter")
            if (previous_backend and new_backend != previous_backend or
                    previous_adapter and adapter and previous_adapter != adapter):
                self.db.execute("DELETE FROM system_snapshots WHERE domain IN ('inventory','updates','repositories','repo_list','repo_cache','available')")
                self.db.execute("DELETE FROM update_state WHERE provider='system'")
            previous_repos = self.system_snapshot("repo_list")
            previous_repo_refresh = self.system_snapshot("repositories")
            for domain, result in collection["domains"].items():
                if domain != "updates":
                    state, data, warning = result
                    if domain == "inventory" and data is not None:
                        data = dict(data, adapter=adapter)
                    if domain == "metadata" and state == "partial":
                        old = self.system_snapshot(domain)["data"] or []
                        keys = {(row["component"], row["package"], row["origin"]) for row in data}
                        data = data + [row for row in old if
                                       (row["component"], row["package"], row["origin"]) not in keys]
                    self._save_system_snapshot(domain, state, data, warning)
            metadata = self.system_snapshot("metadata")
            inventory = self.system_snapshot("inventory")
            installed_ids = (inventory["data"] or {}).get("ids", [])
            repo_snapshot = self.system_snapshot("repo_list")
            # DNF5 can ignore a non-admin client's cacheonly override. Routine
            # reads use installed state and verify previously cached candidates
            # against current repository configuration without opening an
            # available-repository session that could refresh metadata.
            repo_rows = {row["id"]: row for row in repo_snapshot["data"] or ()}
            was_repo_rows = {row["id"]: row for row in previous_repos["data"] or ()}
            if adapter == "dnf5daemon" and "available" not in collection["domains"]:
                repo_changed = any(
                    row.get("enabled") != was_repo_rows.get(repo_id, {}).get("enabled")
                    or row.get("enabled") and row.get("revision") != was_repo_rows.get(repo_id, {}).get("revision")
                    for repo_id, row in repo_rows.items()
                ) or any(row.get("enabled") and repo_id not in repo_rows
                         for repo_id, row in was_repo_rows.items())
                if repo_changed or repo_snapshot["state"] != "complete":
                    warning = "Refresh repositories to verify their current package metadata."
                    if self.system_snapshot("available")["data"] is not None:
                        self._save_system_snapshot("available", "partial", None, warning)
                    saved_updates = self.system_snapshot("updates")["data"]
                    if saved_updates is not None:
                        self._save_system_snapshot("updates", "partial",
                                                   [dict(row, cached=True) for row in saved_updates],
                                                   warning)
            if update_result := collection["domains"].get("updates"):
                state, data, warning = update_result
                if data is not None:
                    observed = {}
                    for identity in installed_ids:
                        name, _, arch, _ = identity.split(";")
                        observed.setdefault((name, arch), []).append(identity)
                    data = [dict(row, installed_ids=observed.get((row["name"], row["arch"]), []),
                                 cached=inventory["state"] != "complete") for row in data]
                    if state == "partial":
                        old = self.system_snapshot("updates")["data"] or []
                        current_keys = {(row["name"], row["arch"]) for row in data}
                        data += [dict(row, cached=True) for row in old
                                 if (row["name"], row["arch"]) not in current_keys]
                self._save_system_snapshot("updates", state, data, warning)
            updates = self.system_snapshot("updates")
            old_ids = (old_inventory["data"] or {}).get("ids")
            if ("updates" not in collection["domains"] and updates["state"] == "complete"
                    and old_ids is not None and old_ids != installed_ids):
                warning = "Installed packages changed since the last update check."
                self.db.execute(
                    "UPDATE system_snapshots SET state='partial', warning=?, data=? WHERE domain='updates'",
                    (warning, json.dumps([dict(row, cached=True) for row in updates["data"] or []])),
                )
                updates = self.system_snapshot("updates")
            installed = {}
            for package_id in installed_ids:
                installed.setdefault(package_id.split(";")[0], []).append(package_id)
            by_package = {}
            for candidate in updates["data"] or []:
                by_package.setdefault((candidate["name"], candidate["arch"]), []).append(candidate)
            stored = metadata["data"]
            if stored is None:
                # Migrate the browse projection lazily when the first AppStream
                # read cannot supply metadata. Old installation facts start unknown.
                stored = {}
                for row in self.db.execute("SELECT details FROM sources WHERE provider='system'"):
                    item = json.loads(row["details"])
                    key = item["component"], item["package"], item["origin"]
                    stored.setdefault(key, item)
                stored = list(stored.values())
            rows = []
            for item in stored:
                source = Source(**(dict(item) | {
                    "screenshots": tuple(Screenshot(**shot) for shot in item.get("screenshots", [])),
                }))
                source = dataclasses.replace(source, backend=new_backend, scope="system", installed=None,
                                             version="", package_id="", update=None, update_package_id="",
                                             update_issue="", stale=metadata["state"] != "complete")
                matches = installed.get(source.package, [])
                if not matches:
                    rows.append(dataclasses.replace(
                        source, installed=False if inventory["state"] == "complete" else None))
                for package_id in matches:
                    name, version, arch, _ = package_id.split(";")
                    candidates = by_package.get((name, arch), [])
                    candidate = candidates[0] if len(candidates) == 1 else None
                    exact = ([value for value in matches if value.split(";")[2] == arch])
                    issue = ""
                    if candidates and (len(candidates) != 1 or len(exact) != 1):
                        issue = "Several installed versions or update candidates match this package."
                    elif candidate:
                        issue = candidate.get("issue") or (
                            "Check for updates again to verify this cached candidate."
                            if (candidate.get("cached") or updates["state"] not in {"partial", "complete"}
                                or candidate.get("installed_ids") != exact) else ""
                        )
                    current_version = candidate["version"] if candidate else None
                    if version == current_version:
                        current_version = None
                    rows.append(dataclasses.replace(
                        source, installed=True, scope="system:" + arch, version=version,
                        package_id=package_id, stale=source.stale or inventory["state"] != "complete",
                        update=current_version, update_issue=issue,
                        update_package_id=candidate["id"] if current_version and not issue else "",
                    ))
            details = self._system_update_rows(by_package, rows, updates["state"])
            list_changed = details != (self.system_snapshot("update_list")["data"] or [])
            if list_changed:
                self._save_system_snapshot("update_list", "complete", details, "")
            check = None
            if updates["state"] != "unchecked":
                state = updates["state"]
                if state == "complete" and (metadata["state"] != "complete" or inventory["state"] != "complete"):
                    state = "partial"
                check = UpdateCheck(state, len({(row.package, row.scope) for row in rows if row.update}),
                                    len(details), updates["warning"])
            warning = " · ".join(filter(None, (
                self.system_snapshot(domain)["warning"] for domain in
                ("metadata", "inventory", "updates", "repositories", "available")
            )))
            changed = self.replace("system", rows, warning[:600], new_backend,
                                   updates=check, projected=True, update_checked=updates.get("checked"))
            if adapter:
                packages_changed = self.replace_packages("system", self._native_packages(
                    inventory, updates, by_package, new_backend, adapter))
            else:
                packages_changed = False
            return (changed or list_changed or packages_changed
                    or any((self.system_snapshot(domain)["state"], self.system_snapshot(domain)["data"],
                            self.system_snapshot(domain)["warning"]) !=
                           (previous["state"], previous["data"], previous["warning"])
                           for domain, previous in (("repo_list", previous_repos),
                                                    ("repositories", previous_repo_refresh))))

    def _native_packages(self, inventory, updates, candidates, backend, adapter):
        available = self.system_snapshot("available")
        available_data = available["data"] or {}
        actions = adapter == "dnf5daemon"
        trusted = set(available_data.get("trusted", ()))
        installed = (inventory["data"] or {}).get("ids", [])
        latest_installed = set((inventory["data"] or {}).get("latest", []))
        installed_keys = {}
        for identity in installed:
            name, _, arch, _ = identity.split(";")
            installed_keys.setdefault((name, arch), []).append(identity)

        def row(identity, present, *, summary="", candidate=None):
            name, version, arch, origin = identity.split(";")
            if present:
                origin = origin.partition(":")[2]
            update_version = candidate["version"] if candidate else None
            issue = (candidate.get("issue", "") or "Check for updates again to verify this candidate."
                     if candidate and (candidate.get("issue") or candidate.get("cached")
                                       or updates["state"] not in {"partial", "complete"}) else "")
            stale = (inventory["state"] != "complete"
                     or present is False and available["state"] != "complete")
            return dict(kind="rpm" if actions else "native", provider="system", backend=backend,
                        package=name, name=name, package_id=identity, origin=origin, arch=arch,
                        scope="system:" + arch, installed=present, version=version,
                        summary=summary, update=update_version,
                        update_package_id=candidate["id"] if candidate and not issue else "",
                        update_issue=issue, stale=stale,
                        writable=actions and (present is True or origin in trusted))

        for (name, arch), identities in installed_keys.items():
            matching = candidates.get((name, arch), [])
            latest = matching[0] if len(matching) == 1 else None
            # For install-only packages, the daemon owns the retention policy.
            preferred = latest_installed.intersection(identities)
            for identity in identities:
                update = latest if (len(identities) == 1 or preferred == {identity}) else None
                if update and update["version"] == identity.split(";")[1]:
                    update = None
                yield row(identity, True, candidate=update)
        for identity, summary in available_data.get("records", []):
            name, _, arch, _ = identity.split(";")
            if (name, arch) not in installed_keys:
                yield row(identity, False, summary=summary)
        # Some PackageKit providers report an update without exposing a matching
        # installed identity. Preserve it as a read-only candidate.
        for key, matching in candidates.items():
            if key not in installed_keys or len(matching) > 1:
                for candidate in matching:
                    yield dict(row(candidate["id"], None, candidate=candidate), writable=False)

    def replace_packages(self, provider, rows):
        records = []
        digest = hashlib.sha256()
        for row in rows:
            exact = (row["kind"], row["scope"], row["origin"], row["package_id"], row["installed"])
            variant = hashlib.sha256(json.dumps(exact).encode()).hexdigest()
            details = json.dumps(dict(row, variant=variant, id="package:" + variant), sort_keys=True)
            records.append((variant, provider, row["name"], row["origin"],
                            row["installed"], bool(row.get("update")), details))
        records.sort()
        for record in records:
            digest.update(record[-1].encode())
        fingerprint = digest.hexdigest()
        key = provider + "_packages"
        revision = self.db.execute("SELECT fingerprint FROM revisions WHERE provider=?", (key,)).fetchone()
        if revision and revision[0] == fingerprint:
            return False
        self.db.execute("DELETE FROM package_entries WHERE provider=?", (provider,))
        self.db.executemany("INSERT OR REPLACE INTO package_entries VALUES (?,?,?,?,?,?,?)", records)
        self.db.execute("INSERT OR REPLACE INTO revisions VALUES (?,?)", (key, fingerprint))
        return True

    def merge_flatpak_packages(self, rows, check, failures):
        keys = {(row["scope"], row["package"], row["origin"], row["installed"]): row for row in rows}
        for raw, in self.db.execute("SELECT details FROM package_entries WHERE provider='flatpak'"):
            prior = json.loads(raw)
            scope, origin, installed = prior["scope"], prior["origin"], prior["installed"]
            identity = scope, prior["package"], origin, installed
            current = keys.get(identity)
            if current is None:
                if ((scope.split(":")[0],) in failures or (scope, installed) in failures
                        or (scope, installed, origin) in failures):
                    keys[identity] = dict(prior, stale=True)
            elif (installed and prior.get("update") and not current.get("update")
                  and prior.get("commit") == current.get("commit")
                  and (check is None or not check.verified(scope))):
                current.update(update=prior["update"], update_package_id="",
                               update_issue="Check for updates again to verify this cached candidate.")
        return self.replace_packages("flatpak", keys.values())

    def package_page(self, message):
        offset, limit = message.get("offset", 0), message.get("limit", 48)
        query, view = message.get("text", ""), message.get("view", "all")
        provider, repo = message.get("source", "all"), message.get("repo", "")
        if (type(offset) is not int or type(limit) is not int or not 0 <= offset <= 1000000
                or not 1 <= limit <= 80 or not isinstance(query, str) or len(query) > 256
                or not isinstance(repo, str) or len(repo) > 180 or provider not in ("all", "system", "flatpak")
                or view not in ("all", "installed", "available", "updates")):
            raise ValueError("Invalid package query")
        conditions, params = [], []
        if message.get("additional") is True:
            conditions.append("NOT EXISTS (SELECT 1 FROM sources AS app WHERE app.provider='system' "
                              "AND app.upgradable=1 AND app.installed=1 "
                              "AND json_extract(app.details, '$.package_id')="
                              "json_extract(package_entries.details, '$.package_id') "
                              "AND json_extract(app.details, '$.update_package_id') <> '')")
        if query.strip():
            conditions.append("instr(lower(name), lower(?)) > 0")
            params.append(query.strip())
        if provider != "all":
            conditions.append("provider=?")
            params.append(provider)
        if repo:
            conditions.append("origin=?")
            params.append(repo)
        filters = {"installed": "installed=1", "available": "installed=0", "updates": "upgradable=1"}
        if view in filters:
            conditions.append(filters[view])
        where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        with self.db:
            # Keep the generation and rows on the same WAL snapshot.
            self.db.execute("BEGIN")
            generation = ":".join(row[0] for row in self.db.execute(
                "SELECT fingerprint FROM revisions WHERE provider IN ('system_packages','flatpak_packages') "
                "ORDER BY provider"))
            reset = message.get("generation") not in (None, generation)
            rows = list(self.db.execute("SELECT details FROM package_entries" + where +
                                        " ORDER BY name COLLATE NOCASE, variant LIMIT ? OFFSET ?",
                                        (*params, limit + 1, 0 if reset else offset)))
        return {"rows": [json.loads(row[0]) for row in rows[:limit]], "more": len(rows) > limit,
                "generation": generation, "reset": reset}

    def repository_page(self):
        repos = self.system_snapshot("repo_list")
        cache = self.system_snapshot("repo_cache")["data"] or {}
        counts = dict(self.db.execute(
            "SELECT origin, count(*) FROM package_entries WHERE provider='system' "
            "AND installed=0 GROUP BY origin"))
        rows = [dict(row, **cache.get(row["id"], {}), packages=counts.get(row["id"], 0))
                for row in repos["data"] or ()]
        return {"rows": rows, "state": repos["state"], "warning": repos["warning"],
                "refresh": self.system_snapshot("repositories"),
                "receipt": next((r for r in self.receipts() if r["provider"] == "repositories"), None)}

    def package_details(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"package:[a-f0-9]{64}", key):
            raise ValueError("Invalid package identity")
        row = self.db.execute("SELECT details FROM package_entries WHERE variant=?", (key[8:],)).fetchone()
        if not row:
            raise ValueError("Package no longer in this catalog")
        return [json.loads(row[0])]

    @staticmethod
    def _system_update_rows(by_package, rows, state):
        shown_updates = {(row.package, row.scope.removeprefix("system:"))
                         for row in rows if row.update and not row.update_issue}
        installed = {(row.package, row.scope.removeprefix("system:"), row.version)
                     for row in rows if row.installed}
        return sorted((dict(value, cached=value.get("cached", False) or
                            state not in {"complete", "partial"})
                       for key, candidates in by_package.items() for value in candidates
                       if key not in shown_updates
                       and (value["name"], value["arch"], value["version"]) not in installed),
                      key=lambda row: (row["name"].casefold(), row["arch"], row["id"]))

    def system_updates(self, offset, limit, generation=None):
        if type(offset) is not int or type(limit) is not int or not 0 <= offset <= 100000 or not 1 <= limit <= 80:
            raise ValueError("Invalid package page bounds")
        rows = self.system_snapshot("update_list")["data"] or []
        current = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
        reset = generation is not None and current != generation
        if reset:
            offset = 0
        return {"rows": rows[offset:offset + limit], "more": offset + limit < len(rows),
                "generation": current, "reset": reset}

    def save_receipt(self, provider, state, data):
        self.db.execute("PRAGMA synchronous=FULL")
        try:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO operation_receipts VALUES (?,?,?,?)",
                                (provider, state, int(time.time()), json.dumps(data)))
        finally:
            self.db.execute("PRAGMA synchronous=NORMAL")

    def receipts(self):
        return [dict(json.loads(row["data"]), provider=row["provider"], at=row["at"],
                     state=row["state"]) for row in self.db.execute(
                         "SELECT * FROM operation_receipts ORDER BY at DESC, provider")]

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

    def _record_updates(self, provider, check, *, checked=None):
        if check is not None:
            self.db.execute("INSERT OR REPLACE INTO update_state VALUES (?,?,?,?,?,?)",
                            (provider, int(time.time()) if checked is None else checked, check.state, check.apps, check.other,
                             check.warning[:600]))

    def failed(self, provider, reason, updates=None):
        # An absent daemon/failed refresh must not destroy a usable snapshot.
        with self.db:
            self._record_updates(provider, updates)
            cached = [dict(json.loads(row[0]), stale=True) for row in self.db.execute(
                "SELECT details FROM package_entries WHERE provider=?", (provider,))]
            if cached:
                self.replace_packages(provider, cached)
            self.db.execute(
                "INSERT INTO status VALUES (?,NULL,?,'') ON CONFLICT(provider) "
                "DO UPDATE SET warning=excluded.warning", (provider, reason))

    def status(self):
        rows = [dict(row) for row in self.db.execute("""
            SELECT s.*, u.checked AS update_checked, u.state AS update_state,
                   u.app_count AS app_updates, u.other_count AS other_updates,
                   u.warning AS update_warning,
                   EXISTS(SELECT 1 FROM revisions r WHERE r.provider=s.provider || '_packages')
                       AS has_package_index,
                   (SELECT count(*) FROM package_entries p WHERE p.provider=s.provider
                     AND upgradable=1 AND installed=1
                     AND json_extract(p.details,'$.writable')=1
                     AND json_extract(p.details,'$.stale')=0
                     AND coalesce(json_extract(p.details,'$.update_issue'),'')=''
                     AND coalesce(json_extract(p.details,'$.update_package_id'),'')<>''
                   ) AS package_actions,
                   CASE WHEN s.provider='system' THEN (
                       SELECT json_group_object(d.domain, json_object(
                           'state', d.state, 'checked', d.checked, 'synced', d.synced,
                           'warning', d.warning))
                       FROM system_snapshots d WHERE d.domain != 'update_list'
                   ) END AS health
              FROM status s LEFT JOIN update_state u ON s.provider=u.provider
              ORDER BY s.provider
        """)]
        for row in rows:
            if row["health"] is not None:
                row["health"] = json.loads(row["health"])
        return rows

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
        # This separate browse-only operation describes a target, never
        # granting a transaction ticket or inferring a shell command.
        item = next((r for r in self.details(app) if r["variant"] == variant), None)
        if not item or item["installed"] is None or item.get("stale"):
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
                metadata_id=component.get_data_id() or "", screenshots=screenshot_links(component),
                summary=plain(component.get_summary(), 360), description=description_text(component.get_description()),
                developer=plain(developer.get_name(), 180) if developer else "",
                license=plain(component.get_project_license(), 256),
                categories=" ".join(component.get_categories() or [])[:512],
                icon=local_icon(filename))


def native_appstream(pool=None, *, rejected=None):
    AS = load_gi("AppStream")
    if pool is None:
        pool = AS.Pool.new()
        pool.set_flags(AS.PoolFlags.LOAD_OS_CATALOG | AS.PoolFlags.LOAD_OS_METAINFO)
    if not pool.load(None):
        raise RuntimeError("Cannot open local AppStream data")
    components = pool.get_components_by_kind(AS.ComponentKind.DESKTOP_APP)
    for component in components.as_array():
        try:
            if not component.get_id():
                continue
            packages = tuple(dict.fromkeys(p for p in component.get_pkgnames() or () if p))
            if not packages:
                continue
            fields = app_fields(component)
            origin = plain(component.get_origin(), 180)
            for package in packages:
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,179}", package):
                    if rejected is not None:
                        rejected.append(None)
                    continue
                yield Source(**fields, provider="system", package=package, origin=origin)
        except (AttributeError, TypeError, ValueError):
            if rejected is None:
                raise
            rejected.append(None)


def candidate_rows(ids, *, checked_repos=None):
    """Index exact native IDs without using string version ordering."""
    grouped = {}
    for package_id in sorted(set(ids)):
        name, version, arch, repo = package_id.split(";")
        grouped.setdefault((name, arch), []).append(
            {"id": package_id, "name": name, "version": version, "arch": arch, "repo": repo})
    ambiguous = False
    for matches in grouped.values():
        ambiguous |= len(matches) > 1
        for candidate in matches:
            candidate["issue"] = (
                "Several exact candidates were returned." if len(matches) > 1 else
                "The repository did not pass the RPM signature-policy check."
                if checked_repos is not None and candidate["repo"] not in checked_repos else ""
            )
    return [candidate for matches in grouped.values() for candidate in matches], ambiguous


def collect_system(backend, *, updates=False, repositories=False, browse_packagekit=None):
    adapter = backend
    domains = {}
    try:
        rejected = []
        metadata = list(native_appstream(rejected=rejected))
        if not metadata:
            raise RuntimeError("No packaged desktop apps in the local AppStream catalog.")
        # Duplicate catalogue and metainfo entries should resolve consistently.
        metadata.sort(key=lambda row: (row.component, row.package, row.origin,
                                       not bool(row.summary), not bool(row.description), row.metadata_id))
        unique = {}
        for row in metadata:
            unique.setdefault((row.component, row.package, row.origin), dataclasses.asdict(row))
        domains["metadata"] = ("partial" if rejected else "complete", list(unique.values()),
                               "Some AppStream records are malformed." if rejected else "")
    except Exception as exc:
        domains["metadata"] = ("unavailable", None, "AppStream: " + str(exc))
    try:
        if backend == "dnf5daemon":
            from gi.repository import Gio, GLib
            native = native_dnf5()
            result = native.read_system(native.Daemon(Gio, GLib), updates=updates,
                                        repositories=repositories, browse=True,
                                        read_available=repositories)
            state, rows, warning = result["domains"]["repo_list"]
            if rows is not None:
                result["domains"]["repo_list"] = (state, enrich_repositories(rows), warning)
            if "updates" in result["domains"]:
                state, data, warning = result["domains"]["updates"]
                if data is not None:
                    ids, repos = data
                    candidates, ambiguous = candidate_rows(ids, checked_repos=repos)
                    if ambiguous:
                        state = "partial"
                        warning = "DNF5 reported competing exact update candidates."
                    result["domains"]["updates"] = (state, candidates, warning)
        else:
            result = read_packagekit(updates=updates, repositories=repositories,
                                     browse=browse_packagekit is not None,
                                     available_query=browse_packagekit)
        backend = result["backend"]
        domains.update(result["domains"])
    except Exception as exc:
        warning = str(exc)
        domains["inventory"] = ("unavailable", None, warning)
        if adapter == "dnf5daemon" or browse_packagekit is not None or repositories:
            domains["available"] = ("unavailable", None, warning)
        if adapter == "dnf5daemon":
            domains["repo_list"] = ("unavailable", None, warning)
        if updates:
            domains["updates"] = ("unavailable", None, warning)
        if repositories:
            domains["repositories"] = ("unavailable", None, warning)
        if backend != "dnf5daemon":
            backend = ""  # Keep the last known PackageKit backend during a service outage.
    return {"backend": backend, "domains": domains, "adapter": adapter}


class InventoryUnavailable(RuntimeError):
    def __init__(self, message, backend):
        super().__init__(message)
        self.backend = backend


def packagekit_identity(package):
    """Read an exact libpackagekit ID, not an inferred version or repo."""
    package_id = package.get_id() or ""
    fields = package_id.split(";")
    if (len(fields) != 4 or not all(fields[:3]) or len(package_id) > 600
            or any(ord(char) < 32 for char in package_id)
            or fields[:3] != [package.get_name(), package.get_version(), package.get_arch()]):
        raise RuntimeError("PackageKit returned an incomplete package identity")
    return package_id, fields


@contextlib.contextmanager
def packagekit_read_deadline(seconds=20):
    from gi.repository import Gio
    cancel = Gio.Cancellable.new()
    timer = threading.Timer(seconds, cancel.cancel)
    timer.daemon = True
    timer.start()
    try:
        yield cancel
    finally:
        timer.cancel()


def packagekit_inventory(pk=None, *, updates=False):
    native = pk is None
    pk = pk or load_gi("PackageKitGlib")
    deadline = packagekit_read_deadline() if native else contextlib.nullcontext()
    with deadline as cancel:
        return _packagekit_inventory(pk, updates, cancel)


def packagekit_client(pk, cancel):
    control = pk.Control.new()
    if not control.get_properties(cancel):
        raise RuntimeError("PackageKit service unavailable")
    props = control.props
    backend = props.backend_name or "PackageKit"
    client = pk.Client.new()
    client.set_interactive(False)
    client.set_background(True)
    client.set_cache_age(0xffffffff)
    return client, props, backend


def packagekit_supports(props, pk, name):
    role = getattr(pk.RoleEnum, name, None)
    return role is not None and bool(int(props.roles) & (1 << int(role)))


def packagekit_result(pk, method, argument, cancel):
    result = method(argument, cancel, lambda *args: None, None)
    error = result.get_error_code()
    if error is not None:
        raise RuntimeError(error.get_details() or "PackageKit query failed")
    if result.get_exit_code() != pk.ExitEnum.SUCCESS:
        raise RuntimeError("Incomplete PackageKit response")
    return result


def packagekit_installed(pk, client, props, backend, cancel):
    if not packagekit_supports(props, pk, "GET_PACKAGES"):
        raise RuntimeError(f"{backend} does not advertise the PackageKit GetPackages role")
    installed_filter = 1 << int(pk.FilterEnum.INSTALLED)
    if not int(props.filters) & installed_filter and not (
        backend.lower() == "dnf5" and int(props.filters) == 0
    ):
        raise RuntimeError(f"{backend} does not advertise the PackageKit installed filter")
    records = packagekit_result(pk, client.get_packages, installed_filter, cancel).get_package_array()
    if not records:
        raise InventoryUnavailable(
            f"PackageKit ({backend}) returned an empty installed-package inventory", backend)
    return records


def _packagekit_inventory(pk, updates, cancel):
    client, props, backend = packagekit_client(pk, cancel)
    if props.locked:
        raise RuntimeError("PackageKit is busy. Try again after that transaction finishes.")
    by_name = {}
    records = packagekit_installed(pk, client, props, backend, cancel)
    seen = set()
    for package in records:
        if package.get_info() != pk.InfoEnum.INSTALLED:
            raise RuntimeError(f"PackageKit ({backend}) returned unverified installed-package state")
        package_id, fields = packagekit_identity(package)
        if package_id not in seen:
            by_name.setdefault(fields[0], []).append(package)
            seen.add(package_id)
    available = {}
    warning = ""
    if updates:
        if packagekit_supports(props, pk, "GET_UPDATES"):
            try:
                choices = {}
                for p in packagekit_result(pk, client.get_updates, 0, cancel).get_package_array():
                    package_id, (name, _, arch, repo) = packagekit_identity(p)
                    if not repo or p.get_info() == pk.InfoEnum.INSTALLED:
                        raise RuntimeError("PackageKit returned an invalid update identity")
                    choices.setdefault((name, arch), set()).add(package_id)
                available = {key: next(iter(matches)) for key, matches in choices.items()
                             if len(matches) == 1}
                if len(available) != len(choices):
                    warning = "Some package update candidates were ambiguous and were omitted."
            except Exception as exc:
                warning = "Updates unavailable: " + str(exc)
        else:
            warning = "This PackageKit backend does not report updates."
    return backend, by_name, available, warning


def read_packagekit(pk=None, *, updates=False, repositories=False, browse=False, available_query=None):
    native = pk is None
    pk = pk or load_gi("PackageKitGlib")
    deadline = packagekit_read_deadline if native else contextlib.nullcontext
    with deadline() as cancel:
        client, props, backend = packagekit_client(pk, cancel)
    domains = {}
    refresh_capable = packagekit_supports(props, pk, "REFRESH_CACHE")
    domains["repository_capability"] = (
        "complete" if refresh_capable else "unsupported", refresh_capable, "")
    if props.locked:
        for domain in ("inventory", *(("available",) if browse else ()), *(("updates",) if updates else ()),
                       *(("repositories",) if repositories else ())):
            domains[domain] = ("busy", None, "PackageKit is busy with another operation.")
        return {"backend": backend, "domains": domains}
    if repositories:
        if refresh_capable:
            try:
                refresh_deadline = packagekit_read_deadline(120) if native else contextlib.nullcontext()
                with refresh_deadline as cancel:
                    packagekit_result(pk, client.refresh_cache, False, cancel)
                domains["repositories"] = ("complete", {}, "")
            except Exception as exc:
                domains["repositories"] = ("unavailable", None, "Repository refresh: " + str(exc))
        else:
            domains["repositories"] = ("unsupported", None, "PackageKit does not support repository refresh.")
    try:
        with deadline() as cancel:
            records = packagekit_installed(pk, client, props, backend, cancel)
            ids = set()
            for package in records:
                if package.get_info() != pk.InfoEnum.INSTALLED:
                    raise RuntimeError("PackageKit returned unverified installed-package state.")
                ids.add(packagekit_identity(package)[0])
        domains["inventory"] = ("complete", {"backend": backend, "ids": sorted(ids)}, "")
    except Exception as exc:
        domains["inventory"] = ("unavailable", None, str(exc))
    if browse:
        available = getattr(pk.FilterEnum, "NOT_INSTALLED", None)
        installed_filter = 1 << int(pk.FilterEnum.INSTALLED)
        # PackageKit backends such as apt advertise the positive filter
        # capability and accept its negated variant on a GetPackages request.
        role = "SEARCH_NAME" if available_query is not None else "GET_PACKAGES"
        if (available is None or not packagekit_supports(props, pk, role)
                or not int(props.filters) & (installed_filter | (1 << int(available)))):
            domains["available"] = ("unsupported", None, "This PackageKit backend does not list available packages.")
        else:
            try:
                with deadline() as cancel:
                    if available_query is None:
                        packages = packagekit_result(pk, client.get_packages, 1 << int(available),
                                                     cancel).get_package_array()
                    else:
                        def search(flags, *arguments):
                            return client.search_names(flags, [available_query], *arguments)
                        packages = packagekit_result(pk, search, 1 << int(available),
                                                     cancel).get_package_array()
                    records = [(packagekit_identity(pkg)[0], plain(pkg.get_summary(), 600))
                               for pkg in packages if pkg.get_info() != pk.InfoEnum.INSTALLED]
                domains["available"] = ("complete", {"records": records}, "")
            except Exception as exc:
                domains["available"] = ("unavailable", None, "Available PackageKit packages: " + str(exc))
    if updates:
        if not packagekit_supports(props, pk, "GET_UPDATES"):
            domains["updates"] = ("unsupported", None, "This PackageKit backend does not report updates.")
        else:
            try:
                ids, malformed = [], False
                with deadline() as cancel:
                    packages = packagekit_result(pk, client.get_updates, 0, cancel).get_package_array()
                    for package in packages:
                        try:
                            package_id, fields = packagekit_identity(package)
                            if not fields[3] or package.get_info() == pk.InfoEnum.INSTALLED:
                                raise RuntimeError("Invalid update identity.")
                            ids.append(package_id)
                        except (RuntimeError, TypeError, ValueError):
                            malformed = True
                candidates, ambiguous = candidate_rows(ids)
                partial = malformed or ambiguous
                domains["updates"] = ("partial" if partial else "complete", candidates,
                                      "Some PackageKit candidates are malformed or ambiguous." if partial else "")
            except Exception as exc:
                domains["updates"] = ("unavailable", None, "PackageKit update check: " + str(exc))
    return {"backend": backend, "domains": domains}


def system_sources(*, updates=False, listing=native_appstream, inventory=packagekit_inventory):
    try:
        entries = list(listing())
        if not entries:
            raise RuntimeError("No packaged desktop apps in the local AppStream catalog.")
    except Exception as exc:
        warning = "AppStream metadata unavailable: " + str(exc)
        return ProviderRead([], warning, "", UpdateCheck("unavailable", warning=warning) if updates else None,
                            inventory_available=False)
    try:
        backend, installed, available, warning = inventory(updates=updates)
    except Exception as exc:
        warning = "Installation state unknown: " + str(exc)
        return ProviderRead(entries, warning, getattr(exc, "backend", ""),
                            UpdateCheck("unavailable", warning=warning) if updates else None,
                            inventory_available=False)
    result = []
    for item in entries:
        packages = installed.get(item.package, [])
        if not packages:
            result.append(dataclasses.replace(item, installed=False, backend=backend))
            continue
        # Keep the exact PackageKit ID for review. Avoid presenting an arbitrary
        # multilib architecture as the sole installed copy.
        for p in packages:
            candidate = available.get((p.get_name(), p.get_arch()), "")
            version = candidate.split(";")[1] if candidate else None
            if version == p.get_version():
                candidate, version = "", None
            result.append(dataclasses.replace(
                item, installed=True, version=p.get_version(), backend=backend,
                scope="system:" + p.get_arch(), package_id=p.get_id(),
                update=version, update_package_id=candidate))
    check = None
    if updates:
        if warning and not available:
            check = UpdateCheck("unavailable", warning=warning)
        else:
            keys = {(item.package, item.scope.removeprefix("system:"))
                    for item in result if item.update}
            check = UpdateCheck("partial" if warning else "complete", len(keys),
                                len(set(available) - keys), warning)
    return ProviderRead(result, warning, backend, check, inventory_available=True)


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
        fields = None
        seen = set()
        for bundle in comp.get_bundles() or ():
            if bundle.get_kind() != AS.BundleKind.FLATPAK:
                continue
            ref = bundle.get_id() or ""
            parts = ref.split("/")
            if (ref in seen or len(parts) != 4 or parts[0] != "app" or parts[2] != arch
                    or any(not re.fullmatch(r"[a-zA-Z0-9_.-]+", part) for part in parts[1:])):
                continue
            seen.add(ref)
            if fields is None:
                fields = app_fields(comp)
            variant = dict(fields)
            if not variant["icon"]:
                root = path.parent.resolve() / "icons"
                for size in ("64x64", "128x128"):
                    variant["icon"] = local_icon(root / size / (parts[1] + ".png"), [root])
                    if variant["icon"]:
                        break
            yield Source(**variant, package=ref, scope=scope, origin=origin,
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


def scan_flatpak_updates(installation):
    """Use libflatpak's noninteractive discovery, without fetching/installing apps."""
    from gi.repository import Gio
    cancel = Gio.Cancellable.new()
    guard = threading.Timer(25, cancel.cancel)
    guard.daemon = True
    guard.start()
    try:
        return installation.list_installed_refs_for_update(cancel)
    finally:
        guard.cancel()


def flatpak_remote_refs(fp, inst, origin, *, refresh=False):
    from gi.repository import Gio
    with transaction_module().deadline(Gio, 20) as cancel:
        return inst.list_remote_refs_sync_full(origin, 0 if refresh else fp.QueryFlags.ONLY_CACHED, cancel)


def runtime_package(ref, scope, origin, *, installed):
    commit = ref.get_commit() or ""
    exact = ref.format_ref()
    return dict(kind="runtime", provider="flatpak", backend="libflatpak", package=exact,
                name=ref.get_name(), package_id=exact, origin=origin, scope=scope,
                arch=ref.get_arch(), branch=ref.get_branch(), summary="", commit=commit,
                installed=installed, version=commit[:12], update=None, stale=False,
                writable=bool(origin) or installed)


def flatpak_sources(*, updates=False, fp=None, catalog=flatpak_catalog, locations=flatpak_locations,
                    find_updates=scan_flatpak_updates, browse=False, repositories=False):
    fp = fp or load_gi("Flatpak")
    problems, result = [], {}
    installations, package_rows, package_failures = [], {}, set()
    app_updates, runtimes, checked_scopes, update_failures = {}, set(), set(), []
    user, system = locations()
    for kind, active, acquire in (("user", user, lambda: [fp.Installation.new_user(None)]),
                                  ("system", system, lambda: fp.get_system_installations(None))):
        if not active:
            continue
        try:
            installations.extend(acquire())
        except Exception as exc:
            problems.append(str(exc))
            package_failures.add((kind,))
    if not installations:
        if problems:
            raise RuntimeError("; ".join(problems))
        return ProviderRead([], "No existing Flatpak installation found.", "libflatpak",
                            UpdateCheck("complete", 0, 0) if updates else None,
                            packages=[] if browse else None)
    if updates and problems:
        update_failures.append("Some Flatpak installations could not be opened.")
    for inst in installations:
        scope = "user" if inst.get_is_user() else "system:" + (inst.get_id() or "default")
        inst.set_no_interaction(True)
        try:
            installed = inst.list_installed_refs_by_kind(fp.RefKind.APP, None)
        except Exception as exc:
            problems.append(f"{scope}: {exc}")
            installed = None
        if updates and not browse:
            if installed is None:
                update_failures.append(f"{scope}: Flatpak installation state is unavailable.")
            else:
                try:
                    scoped_apps, scoped_runtimes = {}, set()
                    for ref in find_updates(inst):
                        key = scope, ref.get_origin() or "", ref.format_ref()
                        if ref.get_kind() == fp.RefKind.APP:
                            latest, current = ref.get_latest_commit(), ref.get_commit()
                            scoped_apps[key] = (latest[:12] if latest and latest != current
                                                else "Available")
                        elif ref.get_kind() == fp.RefKind.RUNTIME:
                            scoped_runtimes.add(key)
                    app_updates.update(scoped_apps)
                    runtimes.update(scoped_runtimes)
                    checked_scopes.add(scope)
                except Exception:
                    update_failures.append(f"{scope}: Flatpak update discovery did not complete.")
        runtime_inventory = None
        if browse:
            try:
                runtime_inventory = inst.list_installed_refs_by_kind(fp.RefKind.RUNTIME, None)
                for ref in runtime_inventory:
                    row = runtime_package(ref, scope, ref.get_origin() or "", installed=True)
                    if (scope, row["origin"], row["package"]) in runtimes:
                        row["update"] = "Available"
                    package_rows[scope, row["package"], row["origin"]] = row
            except Exception as exc:
                problems.append(f"{scope} · installed runtimes: {exc}")
                package_failures.add((scope, True))
        installed_by_ref = {ref.format_ref(): ref for ref in (*(installed or ()), *(runtime_inventory or ()))}
        try:
            remotes = inst.list_remotes(None)
        except Exception as exc:
            problems.append(f"{scope}: {exc}")
            package_failures.add((scope, False))
            if updates and browse:
                update_failures.append(f"{scope} · configured remotes could not be read.")
            remotes = []
        for remote in remotes:
            if remote.get_disabled() or remote.get_noenumerate():
                continue
            origin = remote.get_name()
            if browse:
                try:
                    refs = flatpak_remote_refs(fp, inst, origin, refresh=repositories)
                    address = urlsplit(remote.get_url() or "")
                    trusted = (remote.get_gpg_verify() and address.scheme == "https"
                               and address.hostname and address.username is None
                               and address.password is None and not address.query and not address.fragment)
                    for ref in refs:
                        if ref.get_arch() != fp.get_default_arch():
                            continue
                        key = scope, ref.format_ref(), origin
                        current = installed_by_ref.get(key[1])
                        if current and (current.get_origin() or "") != origin:
                            continue
                        newer = (updates and current and ref.get_commit()
                                 and current.get_commit() != ref.get_commit())
                        if ref.get_kind() == fp.RefKind.RUNTIME:
                            if current and newer:
                                runtimes.add(key)
                                package_rows[key]["update"] = ref.get_commit()[:12]
                                package_rows[key]["update_package_id"] = ref.get_commit()
                                if not trusted:
                                    package_rows[key]["update_issue"] = "This runtime remote does not meet the signed HTTPS apply policy."
                            elif not current:
                                package_rows[key] = dict(runtime_package(ref, scope, origin, installed=False),
                                                         stale=runtime_inventory is None,
                                                         writable=bool(trusted and ref.get_commit()))
                        elif newer:
                            app_updates[key] = ref.get_commit()[:12]
                except Exception as exc:
                    problems.append(f"{scope} · {origin} runtime cache: {exc}")
                    package_failures.add((scope, False, origin))
                    if updates:
                        update_failures.append(f"{scope} · {origin}: remote refs are unavailable.")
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
        if browse and updates:
            if installed is None or runtime_inventory is None:
                update_failures.append(f"{scope} · installed Flatpak state is unavailable.")
            if not any(warning.startswith(scope + " · ") for warning in update_failures):
                checked_scopes.add(scope)
        for ref in installed or ():
            origin = ref.get_origin() or ""
            identity = scope, origin, ref.format_ref()
            match = result.get(identity) or Source(
                component=ref.get_name(), package=ref.format_ref(), origin=origin,
                scope=scope, provider="flatpak", backend="libflatpak",
                name=ref.get_appdata_name() or ref.get_name(),
                summary=ref.get_appdata_summary() or "", license=ref.get_appdata_license() or "")
            result[identity] = dataclasses.replace(
                match, installed=True, version=ref.get_appdata_version() or (ref.get_commit() or "")[:12],
                update=app_updates.get(identity), commit=ref.get_commit() or "",
                size=ref.get_installed_size())
    check = None
    if updates:
        matched = sum(r.update is not None for r in result.values() if r.installed)
        if update_failures:
            check = UpdateCheck("partial" if checked_scopes else "unavailable",
                                matched if checked_scopes else None,
                                len(runtimes) if checked_scopes else None,
                                "; ".join(update_failures), frozenset(checked_scopes))
        else:
            check = UpdateCheck("complete", matched, len(runtimes))
    return ProviderRead(list(result.values()), "; ".join(problems), "libflatpak", check,
                        packages=list(package_rows.values()) if browse else None,
                        package_failures=frozenset(package_failures))


TRANSACTION_REQUESTS = frozenset({"plan_transaction", "plan_updates", "confirm_transaction", "dismiss_transaction"})


@functools.lru_cache(maxsize=2)
def _native_sibling(module):
    name = "_strata_native_" + module
    path = Path(__file__).resolve().with_name("gofr_" + module + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    # -I keeps the bundle off sys.path. Import only this exact sibling.
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


@functools.lru_cache(maxsize=1)
def repository_module():
    return _native_sibling("gofr_repositories")


def enrich_repositories(rows):
    def public_url(address):
        try:
            url = urlsplit(address)
            return url._replace(netloc=url.netloc.rpartition("@")[2], query="", fragment="").geturl()
        except ValueError:
            return ""

    helper = repository_module()
    for row in rows:
        row["revision"] = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
        for field in ("metalink", "mirrorlist"):
            row[field] = public_url(row.get(field, ""))
        row["baseurl"] = [public_url(address) for address in row.get("baseurl", ())]
        if row["id"].startswith(helper.PREFIX):
            try:
                info = helper.managed(row["id"])
                if info is not None:
                    row["managed"] = info
            except (OSError, ValueError):
                pass
    return rows


def transaction_module():
    return _native_sibling("transactions")


def native_dnf5():
    return _native_sibling("dnf5")


def rpm_backend(release=None):
    if release is None:
        try:
            release = platform.freedesktop_os_release()
        except OSError:
            return "packagekit"
    ancestors = release.get("ID_LIKE", "").lower().split()
    return ("dnf5daemon" if release.get("ID", "").lower() == "fedora" or "fedora" in ancestors
            else "packagekit")


def native_lock(path):
    """Serialize GOFR native provider calls sharing this catalog cache."""
    target = Path(path).with_suffix(".native.lock")
    fd = os.open(target, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise OSError("The native service lock is not a private regular file")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


class Bridge:
    def __init__(self, dbpath, send, providers=None, *, transactions=None, tx_api=None, backend=None):
        self.path = dbpath
        self.send = send
        self.catalog = Catalog(dbpath)
        self.rpm_backend = rpm_backend() if backend is None else backend
        self.managed_system = providers is None
        self.providers = providers or {
            "system": lambda **options: collect_system(self.rpm_backend, **options),
            "flatpak": functools.partial(flatpak_sources, browse=True),
        }
        self.refreshing = set()
        self.lock = threading.Lock()
        self.reviews = transactions
        self.tx_api = tx_api
        self.operation = None
        self.refresh_lease = None
        self.repo_review = None
        self.alive = threading.Event()
        self.alive.set()

    def refresh(self, updates=False, only=None, repositories=False, recheck=False, browse_packagekit=None):
        with self.lock:
            if self.refreshing or self.operation is not None:
                return False
            if isinstance(only, str):
                selected = {only}
            elif isinstance(only, (set, frozenset)):
                selected = only
            elif only is None:
                selected = self.providers
            else:
                raise ValueError("Invalid provider selection")
            providers = {p: f for p, f in self.providers.items() if p in selected}
            if not providers:
                return False
            try:
                self.refresh_lease = native_lock(self.path)
            except OSError:
                return False
            if self.reviews is not None:
                self.reviews.invalidate()
            self.repo_review = None
            self.refreshing.update(providers)
        for provider, collect in providers.items():
            threading.Thread(target=self._refresh, args=(provider, collect, updates, repositories, recheck, browse_packagekit),
                             daemon=True, name="catalog-" + provider).start()
        return bool(providers)

    def _select(self, db, app, variant, action):
        if isinstance(app, str) and app.startswith("package:"):
            rows = db.package_details(app)
            if not rows[0]["writable"]:
                raise self.tx_api.unavailable("This provider offers package browsing only for this source.")
        else:
            rows = db.details(app)
        return self.tx_api.Selection.from_snapshot(app, variant, action, rows)

    def _update_selections(self, db):
        states = {row["provider"]: row["update_state"] for row in db.status()}
        candidates = {}
        skipped = 0
        for row in db.db.execute(
            "SELECT app, variant, details FROM sources WHERE upgradable=1 "
            "UNION ALL SELECT 'package:' || variant, variant, details FROM package_entries "
            "WHERE upgradable=1 ORDER BY app, variant"
        ):
            item = json.loads(row["details"])
            provider = item["provider"]
            adapter = self.reviews.adapters.get(provider)
            if (getattr(adapter, "plan_updates", None) is None
                    or item.get("writable") is False
                    or item.get("kind", "app") == "app" and states.get(provider) != "complete"
                    or item.get("kind", "app") != "app" and not item.get("update_package_id")
                    or provider == "system" and not item.get("update_package_id")):
                skipped += 1
                continue
            try:
                selected = self.tx_api.Selection.from_snapshot(
                    row["app"], row["variant"], "update", [dict(item, variant=row["variant"])]
                )
            except self.tx_api.Rejected:
                skipped += 1
                continue
            identity = (provider, selected.scope, selected.package)
            exact = (selected.package_id, selected.update_package_id, selected.commit)
            if provider == "flatpak":
                exact += (selected.origin,)
            if identity in candidates and candidates[identity][0] != exact:
                raise self.tx_api.changed()
            candidates.setdefault(identity, (exact, selected))
            if len(candidates) > self.tx_api.MAX_OPERATIONS:
                raise self.tx_api.unavailable("The update set is too large. Update packages individually.")
        return tuple(item[1] for item in candidates.values()), skipped

    def transaction(self, message):
        ident, op = message["id"], message["op"]
        if self.reviews is None:
            self.send({"id": ident, "error": "Package actions are disabled for this launch.",
                       "error_code": "read-only"})
            return
        with self.lock:
            if self.operation is not None or self.refreshing:
                self.send({"id": ident, "error": "A package or catalog request is already running.",
                           "error_code": "busy"})
                return
            if op == "dismiss_transaction":
                self.reviews.dismiss(message.get("ticket"))
                self.send({"id": ident, "data": {"dismissed": True}})
                return
            if op in {"plan_transaction", "plan_updates"}:
                # A new intent invalidates earlier tickets even if it fails.
                self.reviews.invalidate()
                self.repo_review = None
                try:
                    value = (self._select(self.catalog, message.get("app"), message.get("variant"),
                                          message.get("action")) if op == "plan_transaction" else None)
                except self.tx_api.Rejected as exc:
                    self.send({"id": ident, "error": str(exc), "error_code": exc.code})
                    return
                except (ValueError, KeyError, TypeError, sqlite3.Error):
                    self.send({"id": ident, "error": "That source is no longer in this catalog.",
                               "error_code": "changed"})
                    return
            else:
                value = message.get("ticket")
            job = threading.Thread(target=self._run_transaction, args=(ident, op, value),
                                   daemon=False, name="gofr-transaction")
            self.operation = job
        job.start()

    def repository_request(self, message):
        ident, op = message["id"], message["op"]
        with self.lock:
            if self.rpm_backend != "dnf5daemon" or not self.reviews or "system" not in self.reviews.adapters:
                self.send({"id": ident, "error": "Repository changes require Fedora DNF5 and a writable launch."})
                return
            if self.operation is not None or self.refreshing:
                self.send({"id": ident, "error": "A package or catalog request is already running."})
                return
            self.reviews.invalidate()
            review = self.repo_review
            self.repo_review = None
            self.operation = threading.Thread(target=self._run_repository,
                                              args=(ident, op, message, review), name="strata-repository")
            self.operation.start()

    def _run_repository(self, ident, op, message, review):
        from gi.repository import Gio, GLib
        helper = repository_module()
        lease = None
        submitted = False
        receipt = None
        response = {"id": ident, "error": "The local repository service could not finish."}
        try:
            lease = native_lock(self.path)
            daemon = native_dnf5().Daemon(Gio, GLib)
            with daemon.session() as session:
                current = {row["id"]: row for row in enrich_repositories(session.repositories())}
                if op == "plan_repository":
                    operation, repo_id = message.get("operation"), message.get("repo")
                    if not isinstance(repo_id, str) or not native_dnf5().REPO.fullmatch(repo_id):
                        raise ValueError("Invalid repository ID.")
                    before = current.get(repo_id)
                    managed = (before or {}).get("managed")
                    entry = None
                    if operation in ("add", "edit"):
                        entry = helper.validate(message.get("entry"))
                        if entry["id"] != repo_id:
                            raise ValueError("A repository ID cannot be changed.")
                    if operation == "add" and before is not None:
                        raise ValueError("A configured repository already uses this ID.")
                    if operation in ("edit", "delete") and (not managed or before["enabled"] or managed["enabled"]):
                        raise ValueError("Editing and removal require a disabled Strata-managed repository.")
                    if operation in ("enable", "disable"):
                        enabled = operation == "enable"
                        if before is None or before["enabled"] == enabled:
                            raise ValueError("That repository state changed. Reload and try again.")
                        if managed and managed["enabled"] != before["enabled"]:
                            raise ValueError("A system override controls this repository. Use DNF to clear the override.")
                        if managed and enabled and not (before["pkg_gpgcheck"] and before["repo_gpgcheck"]):
                            raise ValueError("A system override has disabled the custom repository’s signature checks.")
                    elif operation not in ("add", "edit", "delete"):
                        raise ValueError("Unknown repository operation.")
                    ticket = secrets.token_urlsafe(32)
                    entry = entry or (managed or {}).get("entry")
                    self.repo_review = (ticket, time.monotonic() + 90, repo_id, operation, before, entry)
                    data = {"ticket": ticket, "repo": repo_id, "operation": operation, "entry": entry,
                            "before": before}
                else:
                    if not self.alive.is_set() or not review or message.get("ticket") != review[0] or time.monotonic() > review[1]:
                        raise ValueError("The repository review expired. Review the change again.")
                    _, _, repo_id, operation, before, entry = review
                    if current.get(repo_id) != before:
                        raise ValueError("This repository changed. Review it again.")
                    managed = (before or {}).get("managed")
                    if not self.alive.is_set():
                        raise ValueError("The repository review window closed.")
                    receipt = {"application": repo_id, "action": operation}
                    with contextlib.closing(Catalog(self.path)) as db:
                        db.save_receipt("repositories", "submitted", receipt)
                    submitted = True
                    self.send({"event": "transaction", "phase": "applying", "percentage": None})
                    if entry is not None:
                        helper.apply({"operation": operation, "entry": entry,
                                      "revision": managed["revision"] if managed else None}, Gio, GLib)
                    else:
                        session.set_repository_enabled(repo_id, operation == "enable")
            if submitted:
                with daemon.session() as session:
                    observed = {row["id"]: row for row in enrich_repositories(session.repositories())}.get(repo_id)
                if operation == "delete":
                    valid = observed is None
                else:
                    valid = observed is not None and observed["enabled"] == (operation == "enable")
                    if valid and entry is not None:
                        valid = ((observed.get("managed") or {}).get("entry") == entry
                                 and observed["pkg_gpgcheck"] and observed["repo_gpgcheck"])
                if not valid:
                    raise ValueError("The repository change could not be verified. Review the current configuration before retrying.")
                data = {"status": "applied"}
            response = {"id": ident, "data": data}
        except BlockingIOError:
            response = {"id": ident, "error": "Another Strata Software window is using the package providers."}
        except (ValueError, OSError, GLib.Error) as exc:
            response = {"id": ident, "error": str(exc)[:600], "uncertain": submitted}
        except Exception:
            response["uncertain"] = submitted
        finally:
            if submitted and receipt:
                with contextlib.suppress(OSError, sqlite3.Error), contextlib.closing(Catalog(self.path)) as db:
                    db.save_receipt("repositories", "uncertain" if "error" in response else "verified",
                                    receipt | {"message": response.get("error", "")})
            if lease is not None:
                os.close(lease)
            with self.lock:
                self.operation = None
                if submitted:
                    self.send({"event": "transaction", "phase": "idle", "percentage": None})
            if submitted and self.alive.is_set():
                self.refresh(updates=True, only="system")
            self.send(response)

    def _run_transaction(self, ident, op, value):
        commit = op == "confirm_transaction"
        refresh = False
        check_updates = False
        applying = False
        progress_state = None
        lease = None
        receipt = None
        receipt_provider = None

        def journal(plan):
            nonlocal receipt, receipt_provider
            provider = plan.selection.provider
            data = {
                "application": plan.selection.label if len(plan.selections) == 1
                               else f"{len(plan.selections)} software updates",
                "scope": plan.selection.scope, "backend": plan.backend, "action": plan.selection.action,
                "changes": [change.payload() for change in plan.changes],
            }
            if provider == "flatpak" and plan.binding:
                data["installation"] = plan.binding[0]
            with contextlib.closing(Catalog(self.path)) as db:
                db.save_receipt(provider, "submitted", data)
            receipt, receipt_provider = data, provider

        def finish_receipt(state, message=""):
            nonlocal receipt, receipt_provider
            if receipt is not None:
                try:
                    with contextlib.closing(Catalog(self.path)) as db:
                        db.save_receipt(receipt_provider, state, receipt | {"message": message})
                except (OSError, sqlite3.Error):
                    # The durable submitted record still exposes the interruption.
                    pass
                receipt, receipt_provider = None, None

        def check_client():
            if not self.alive.is_set():
                raise self.tx_api.Rejected("closed", "The review window is closed.")

        def progress(phase, amount):
            nonlocal progress_state, applying
            if phase == "applying" and not applying:
                check_client()
                applying = True
            snapshot = phase, amount
            if progress_state != snapshot:
                self.send({"event": "transaction", "phase": phase, "percentage": amount})
                progress_state = snapshot

        try:
            check_client()
            try:
                lease = native_lock(self.path)
            except BlockingIOError as exc:
                raise self.tx_api.Rejected("busy", "Another Strata Software window is using the package providers.") from exc
            except OSError as exc:
                raise self.tx_api.Rejected("lock", "The local package service could not acquire its transaction lock.") from exc
            progress("checking", None)
            if commit:
                with contextlib.closing(Catalog(self.path)) as db:
                    result = self.reviews.accept(
                        value, lambda *args: self._select(db, *args), progress, check_client,
                        on_dispatch=journal, on_verified=lambda _: finish_receipt("verified"))
                check_updates = True
                refresh = True if result["provider"] == "batch" else result["provider"]
            elif op == "plan_updates":
                with contextlib.closing(Catalog(self.path)) as db:
                    result = self.reviews.stage_updates(*self._update_selections(db))
            else:
                result = self.reviews.stage(value)
            response = {"id": ident, "data": result}
        except self.tx_api.Rejected as exc:
            refresh = True if exc.uncertain or applying else refresh
            response = {"id": ident, "error": str(exc), "error_code": exc.code,
                        "uncertain": exc.uncertain or receipt is not None}
        except Exception:
            response = {"id": ident, "error": "The local package service could not finish.",
                        "error_code": "backend-error", "uncertain": receipt is not None}
            refresh = applying
        finally:
            if receipt is not None:
                finish_receipt("uncertain", response.get("error", ""))
            with self.lock:
                if lease is not None:
                    os.close(lease)
                self.operation = None
                self.send({"event": "transaction", "phase": "idle", "percentage": None})
                self.send(response)
        if refresh and self.alive.is_set():
            self.refresh(updates=check_updates, only=refresh if isinstance(refresh, str) else None)

    def close(self):
        self.alive.clear()
        with self.lock:
            job = self.operation
        if job is not None:
            job.join()
        if self.reviews is not None:
            self.reviews.invalidate()
        self.catalog.close()

    def _refresh(self, provider, collect, updates, repositories=False, recheck=False,
                 browse_packagekit=None):
        started = time.perf_counter()
        try:
            with contextlib.closing(Catalog(self.path)) as db:
                try:
                    if provider == "system" and self.managed_system:
                        options = {"updates": updates}
                        if repositories:
                            options["repositories"] = True
                        if browse_packagekit:
                            options["browse_packagekit"] = True
                        read = collect(**options)
                    elif provider == "flatpak" and self.managed_system:
                        read = collect(updates=updates, repositories=repositories)
                    else:
                        read = collect(updates=updates)
                    collected = time.perf_counter()
                    if isinstance(read, dict) and "domains" in read:
                        changed = db.refresh_system(read)
                        count = db.db.execute(
                            "SELECT count(*) FROM sources WHERE provider='system'").fetchone()[0]
                    else:
                        rows, warning, backend = read
                        with db.db:
                            package_rows = getattr(read, "packages", None)
                            package_changed = (package_rows is not None and db.merge_flatpak_packages(
                                package_rows, read.updates, read.package_failures))
                            changed = db.replace(provider, rows, warning[:600], backend,
                                                 updates=getattr(read, "updates", None),
                                                 inventory_available=getattr(read, "inventory_available", None))
                        changed = changed or package_changed
                        count = len(rows)
                    if recheck:
                        self._recheck(db, provider)
                    result = {"count": count, "read_ms": round((collected-started)*1000, 3),
                              "index_ms": round((time.perf_counter()-collected)*1000, 3),
                              "reused_index": not changed}
                except Exception as exc:
                    warning = str(exc)[:600]
                    db.failed(provider, warning, UpdateCheck("unavailable", warning=warning) if updates else None)
                    result = {"error": warning}
        except Exception as exc:
            result = {"error": str(exc)[:600]}
        with self.lock:
            self.refreshing.discard(provider)
            busy = bool(self.refreshing)
            if not busy and self.refresh_lease is not None:
                os.close(self.refresh_lease)
                self.refresh_lease = None
            self.send({"event": "refresh", "provider": provider, "busy": busy,
                       "total_ms": round((time.perf_counter()-started)*1000, 3), **result})

    def _recheck(self, db, provider):
        receipt = next((row for row in db.receipts() if row["provider"] == provider), None)
        if not receipt or receipt["state"] not in {"submitted", "uncertain"}:
            return
        scope, changes = receipt["scope"], receipt["changes"]
        try:
            if provider == "system":
                snapshot = db.system_snapshot("inventory")
                if self.rpm_backend != "dnf5daemon" or snapshot["state"] != "complete":
                    raise RuntimeError("Current RPM inventory could not be verified.")
                installed = set(snapshot["data"]["ids"])
                def present(change):
                    if change["action"] == "remove":
                        return change["target"] in installed
                    return ";".join((change["name"], change["version"], change["arch"],
                                     "installed:" + change["origin"])) in installed
            else:
                fp = load_gi("Flatpak")
                from gi.repository import Gio
                with packagekit_read_deadline() as cancel:
                    if scope == "user":
                        installation = fp.Installation.new_user(cancel)
                    else:
                        installation, = [i for i in fp.get_system_installations(cancel)
                                         if not i.get_is_user() and
                                         "system:" + (i.get_id() or "default") == scope]
                    if installation.get_path().get_path() != receipt.get("installation"):
                        raise RuntimeError("The reviewed Flatpak installation changed.")
                    installed = {ref.format_ref(): ref.get_commit()
                                 for ref in installation.list_installed_refs(cancel)}
                def present(change):
                    return installed.get(change["target"]) == change["version"]
            matched = all(present(change) == (change["action"] != "remove") for change in changes)
            confirmation = "matches-reviewed-targets" if matched else "differs-from-reviewed-targets"
        except Exception:
            confirmation = "unavailable"
        state, at = receipt.pop("state"), receipt.pop("at")
        receipt.pop("provider")
        receipt.update(recheck=confirmation, checked=int(time.time()), dispatched_at=receipt.get("dispatched_at", at))
        db.save_receipt(provider, state, receipt)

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
        if op == "packages":
            return self.catalog.package_page(message)
        if op == "package_details":
            return {"variants": self.catalog.package_details(message.get("package"))}
        if op == "repositories":
            return self.catalog.repository_page()
        if op == "import_repositories":
            return {"rows": repository_module().parse_config(message.get("text"), imported=True)}
        if op == "status":
            return {"sources": self.catalog.status(), "busy": bool(self.refreshing),
                    "transaction_busy": self.operation is not None, "receipts": self.catalog.receipts()}
        if op == "system_updates":
            return self.catalog.system_updates(message.get("offset", 0), message.get("limit", 48),
                                               message.get("generation"))
        if op == "refresh_repositories":
            return {"started": self.refresh(updates=True, repositories=True)}
        if op == "load_package_availability":
            query = message.get("text")
            if not isinstance(query, str) or not re.fullmatch(r"[A-Za-z0-9.+_-]{3,180}", query):
                raise ValueError("Enter at least three characters from a package name.")
            return {"started": self.refresh(only="system", browse_packagekit=query)}
        if op == "recheck_operation":
            provider = message.get("provider")
            if provider not in ("system", "flatpak"):
                raise ValueError("Unknown package provider")
            return {"started": self.refresh(only=provider, recheck=True)}
        if op == "preview":
            return self.catalog.preview(message["app"], message["variant"], message["action"])
        if op == "refresh":
            only = message.get("only")
            if only is not None:
                if (not isinstance(only, list) or not 1 <= len(only) <= 2
                        or any(v not in ("system", "flatpak") for v in only)):
                    raise ValueError("Invalid refresh sources")
                only = frozenset(only)
            return {"started": self.refresh(updates=message.get("updates") is True, only=only)}
        raise ValueError("Unsupported operation: package changes require a reviewed plan")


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
    parser.add_argument("--read-only", action="store_true",
                        help="Disable native package operations for this launch")
    # Old launchers already pass this flag. Normal launch is now equivalent,
    # and an explicit --read-only always wins.
    parser.add_argument("--experimental-transactions", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--probe", action="store_true", help="Check native metadata libraries only")
    args = parser.parse_args()
    backend = rpm_backend()
    if args.probe:
        report = {}
        libraries = ("AppStream", "Flatpak", *(("PackageKitGlib",) if backend == "packagekit" else ()))
        for name in libraries:
            try:
                load_gi(name)
                report[name] = "available"
            except Exception as exc:
                report[name] = str(exc)
        if backend == "dnf5daemon":
            try:
                from gi.repository import Gio, GLib
                native_dnf5()
                report["DNF5-D-Bus"] = "available"
            except (ValueError, ImportError, OSError) as exc:
                report["DNF5-D-Bus"] = str(exc)
        print(json.dumps(report))
        return 0 if all(value == "available" for value in report.values()) else 1
    if not args.serve:
        parser.error("choose --probe or --serve")
    os.umask(0o077)
    output_lock = threading.Lock()
    alive = threading.Event()
    alive.set()
    def send(obj):
        with output_lock:
            if not alive.is_set():
                return
            try:
                print(json.dumps(obj, separators=(",", ":"), ensure_ascii=False), flush=True)
            except BrokenPipeError:
                # If the window disappears, abort any pre-commit review.
                # An already submitted call may proceed; never auto-retry it.
                alive.clear()
    api = reviews = None
    unavailable = ""
    if not args.read_only:
        if os.geteuid() == 0:
            unavailable = "Package operations cannot run as root."
        else:
            try:
                api = transaction_module()
                from gi.repository import Gio
                adapters = {}
                definitions = [("flatpak", "Flatpak", lambda n: api.Flatpak(n, Gio, flatpak_locations))]
                for key, namespace, create in definitions:
                    try:
                        adapters[key] = create(load_gi(namespace))
                    except (ValueError, ImportError):
                        continue
                if backend == "dnf5daemon":
                    try:
                        from gi.repository import GLib
                        adapters["system"] = api.Dnf5(native_dnf5(), Gio, GLib)
                    except (ImportError, ValueError, OSError):
                        unavailable = "The Fedora DNF5 D-Bus client could not load."
                if adapters:
                    reviews = api.Reviews(adapters)
                else:
                    unavailable = "Neither native package library is available."
            except (ImportError, OSError, ValueError):
                unavailable = "The native transaction module could not load."
    service = Bridge(cache_path(), send, transactions=reviews, tx_api=api, backend=backend)
    service.alive = alive
    send({"event": "ready", "version": 1, "sources": service.catalog.status(),
          "transaction_providers": sorted(reviews.adapters) if reviews else [],
          "transaction_warning": unavailable, "rpm_backend": backend,
          "receipts": service.catalog.receipts()})
    for raw in sys.stdin.buffer:
        request_id = None
        try:
            if len(raw) > 400000:
                raise ValueError("Request too large")
            msg = json.loads(raw)
            request_id = msg["id"]
            if type(request_id) is not int or request_id < 0:
                raise ValueError("Invalid request ID")
            op = msg.get("op")
            if op != "import_repositories" and len(raw) > 8192:
                raise ValueError("Request too large")
            if op in TRANSACTION_REQUESTS:
                service.transaction(msg)
                continue
            if op in {"plan_repository", "confirm_repository"}:
                service.repository_request(msg)
                continue
            result = service.handle(msg)
            send({"id": request_id, "data": result})
        except (KeyError, ValueError, TypeError, sqlite3.Error) as exc:
            send({"id": request_id, "error": str(exc)[:300]})
    service.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
