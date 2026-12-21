#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Validated, Polkit-authorized edits to Strata-owned DNF repository files."""
from __future__ import annotations

import configparser
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
from urllib.parse import urlsplit

BUS = "io.github.GlitchSlayed.StrataSoftware.Repositories"
OBJECT = "/io/github/GlitchSlayed/StrataSoftware/Repositories"
ACTION = BUS + ".configure"
PREFIX = "strata-software-"
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,47}\Z")
CONFIG_DIR = Path("/etc/yum.repos.d")
MAX_CONFIG = 65536
XML = f"""<node><interface name="{BUS}">
<method name="Configure"><arg type="s" direction="in"/><arg type="s" direction="out"/></method>
</interface></node>"""


def validate(record):
    if not isinstance(record, dict) or record.keys() != {"id", "name", "kind", "url"}:
        raise ValueError("Enter a repository ID, name, source type, and HTTPS URL.")
    repo_id, name, kind, address = (record[key] for key in ("id", "name", "kind", "url"))
    if not isinstance(repo_id, str) or not repo_id.startswith(PREFIX) or not IDENTIFIER.fullmatch(repo_id[len(PREFIX):]):
        raise ValueError("Custom repository IDs must start with strata-software- and use lowercase letters, numbers, and hyphens.")
    if (not isinstance(name, str) or not 1 <= len(name) <= 100 or name.strip() != name
            or any(not ch.isprintable() for ch in name) or any(ch in name for ch in "#;")):
        raise ValueError("Enter a plain repository name up to 100 characters.")
    if kind not in ("baseurl", "mirrorlist", "metalink"):
        raise ValueError("Choose a base URL, mirror list, or metalink.")
    if (not isinstance(address, str) or len(address) > 2048
            or any(not ch.isascii() or ch.isspace() or ord(ch) < 33 or ord(ch) == 127 for ch in address)
            or any(ch in address for ch in '\\#;"\'')):
        raise ValueError("Enter a single HTTPS URL without credentials, a query, or a fragment.")
    url = urlsplit(address)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.password is not None or url.fragment or url.query or "$" in url.netloc):
        raise ValueError("Enter a single HTTPS URL without credentials, a query, or a fragment.")
    _ = url.port
    return dict(id=repo_id, name=name, kind=kind, url=address)


def parse_config(text, *, imported=False):
    if not isinstance(text, str) or len(text.encode()) > MAX_CONFIG or "\x00" in text:
        raise ValueError("Choose a UTF-8 .repo file up to 64 KiB.")
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",), strict=True,
                                       empty_lines_in_values=False, default_section="")
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        raise ValueError("The repository file contains invalid or duplicate settings.") from exc
    if not 1 <= len(parser.sections()) <= 64:
        raise ValueError("A repository file must contain between 1 and 64 repository sections.")
    entries = []
    for section in parser:
        if not section:
            continue
        values = parser[section]
        source_keys = set(values) & {"baseurl", "mirrorlist", "metalink"}
        allowed = {"name", "enabled", "gpgcheck", "pkg_gpgcheck", "repo_gpgcheck", "gpgkey", "sslverify", "skip_if_unavailable"}
        if len(source_keys) != 1 or set(values) - allowed - source_keys:
            raise ValueError(f"{section}: use one HTTPS source and supported signature settings.")
        if any(values.get(key, "1") != "1" for key in ("gpgcheck", "pkg_gpgcheck", "repo_gpgcheck", "sslverify")):
            raise ValueError(f"{section}: package, metadata, and TLS verification must be enabled.")
        if values.get("skip_if_unavailable", "0") != "0":
            raise ValueError(f"{section}: custom repository failures must be reported.")
        if values.get("gpgkey", ""):
            raise ValueError(f"{section}: remove the gpgkey directive to use existing system trust.")
        if values.get("enabled", "0") not in ("0", "1"):
            raise ValueError(f"{section}: enabled must be 0 or 1.")
        kind, = source_keys
        repo_id = PREFIX + section if imported and not section.startswith(PREFIX) else section
        entries.append(validate(dict(id=repo_id, name=values.get("name", section),
                                     kind=kind, url=values[kind])))
    if len({row["id"] for row in entries}) != len(entries):
        raise ValueError("The import contains duplicate custom repository IDs.")
    return entries


def render(entry, enabled):
    row = validate(entry)
    return (f"[{row['id']}]\nname={row['name']}\n{row['kind']}={row['url']}\n"
            f"enabled={int(enabled)}\ngpgcheck=1\nrepo_gpgcheck=1\ngpgkey=\nsslverify=1\nskip_if_unavailable=0\n").encode()


def read_managed(directory, repo_id, *, owner=0):
    if not isinstance(repo_id, str) or not repo_id.startswith(PREFIX) or not IDENTIFIER.fullmatch(repo_id[len(PREFIX):]):
        return None
    try:
        fd = os.open(repo_id + ".repo", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as file:
        props = os.fstat(file.fileno())
        if not stat.S_ISREG(props.st_mode) or props.st_uid != owner or props.st_mode & 0o022:
            raise ValueError("The repository file is not a protected Strata configuration.")
        content = file.read(MAX_CONFIG + 1)
    rows = parse_config(content.decode())
    if len(rows) != 1 or rows[0]["id"] != repo_id:
        raise ValueError("The repository file does not match the managed ID.")
    for enabled in (False, True):
        if content == render(rows[0], enabled):
            return dict(entry=rows[0], enabled=enabled, revision=hashlib.sha256(content).hexdigest())
    raise ValueError("The repository configuration has been changed outside Strata Software.")


def managed(repo_id, *, path=CONFIG_DIR):
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        return read_managed(directory, repo_id)
    finally:
        os.close(directory)


def check_collision(directory, repo_id):
    # Standard system repository definitions may use any filename.
    section = re.compile(r"^\s*\[" + re.escape(repo_id) + r"\]\s*(?:[#;].*)?$", re.MULTILINE)
    for filename in os.listdir(directory):
        if not filename.endswith(".repo"):
            continue
        fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise ValueError("A repository definition is not a regular file.")
            content = file.read(4 * 1024 * 1024 + 1)
        if len(content) > 4 * 1024 * 1024 or section.search(content.decode(errors="replace")):
            raise ValueError("A system configuration already uses that repository ID or cannot be checked.")


def configure(request, *, path=CONFIG_DIR, owner=0):
    if not isinstance(request, dict) or request.keys() != {"operation", "entry", "revision"}:
        raise ValueError("Invalid repository operation.")
    operation, revision = request["operation"], request["revision"]
    row = validate(request["entry"])
    repo_id = row["id"]
    filename = repo_id + ".repo"
    if operation not in ("add", "edit", "delete", "enable", "disable"):
        raise ValueError("Unknown repository operation.")
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        props = os.fstat(directory)
        if props.st_uid != owner or props.st_mode & 0o022:
            raise ValueError("The system repository directory is not protected.")
        fcntl.flock(directory, fcntl.LOCK_EX)
        existing = read_managed(directory, repo_id, owner=owner)
        if operation == "add":
            if existing or revision is not None:
                raise ValueError("A repository already uses this ID.")
            check_collision(directory, repo_id)
        elif not existing or existing["revision"] != revision:
            raise ValueError("The repository changed. Reload it before reviewing again.")
        elif operation in ("edit", "delete") and existing["enabled"]:
            raise ValueError("Disable this repository before editing or removing it.")
        if operation == "delete":
            os.unlink(filename, dir_fd=directory)
        else:
            if operation in ("enable", "disable"):
                row = existing["entry"]
            temp = ".strata-" + secrets.token_hex(16)
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=directory)
            try:
                with os.fdopen(fd, "wb") as file:
                    file.write(render(row, operation == "enable"))
                    file.flush()
                    os.fsync(file.fileno())
                if operation == "add":
                    os.link(temp, filename, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                else:
                    os.replace(temp, filename, src_dir_fd=directory, dst_dir_fd=directory)
            finally:
                try:
                    os.unlink(temp, dir_fd=directory)
                except FileNotFoundError:
                    pass
        os.fsync(directory)
    finally:
        os.close(directory)


def apply(request, gio, glib):
    bus = gio.bus_get_sync(gio.BusType.SYSTEM, None)
    result = bus.call_sync(BUS, OBJECT, BUS, "Configure",
                           glib.Variant("(s)", (json.dumps(request),)), glib.VariantType.new("(s)"),
                           gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, 120000, None)
    error, = result.unpack()
    if error:
        raise ValueError(error)


def serve():
    from gi.repository import Gio, GLib

    if os.geteuid() != 0:
        raise SystemExit("The D-Bus repository service must be started as root.")
    node = Gio.DBusNodeInfo.new_for_xml(XML)
    loop = GLib.MainLoop.new(None, False)

    def expired(*_):
        loop.quit()
        return False

    timer = 0

    def request(bus, sender, _path, _interface, _method, parameters, invocation):
        nonlocal timer
        if timer:
            GLib.source_remove(timer)
        try:
            if not sender or not re.fullmatch(r":\d+\.\d+", sender):
                raise ValueError("The caller has no verified system bus identity.")
            data, = parameters.unpack()
            if len(data.encode()) > 8192:
                raise ValueError("The repository request is too large.")
            subject = ("system-bus-name", {"name": GLib.Variant("s", sender)})
            result = bus.call_sync("org.freedesktop.PolicyKit1", "/org/freedesktop/PolicyKit1/Authority",
                                   "org.freedesktop.PolicyKit1.Authority", "CheckAuthorization",
                                   GLib.Variant("((sa{sv})sa{ss}us)", (subject, ACTION, {}, 1, "")),
                                   GLib.VariantType.new("((bba{ss}))"),
                                   Gio.DBusCallFlags.NONE, 110000, None)
            (authorized, _, _), = result.unpack()
            if not authorized:
                raise ValueError("System authorization for this repository change was declined.")
            configure(json.loads(data))
            error = ""
        except (ValueError, OSError) as exc:
            error = str(exc)[:600]
        except GLib.Error:
            error = "System authorization for this repository change was unavailable."
        invocation.return_value(GLib.Variant("(s)", (error,)))
        timer = GLib.timeout_add_seconds(30, expired)

    def acquired(connection, _name):
        nonlocal timer
        connection.register_object(OBJECT, node.interfaces[0], request, None, None)
        timer = GLib.timeout_add_seconds(30, expired)

    owner = Gio.bus_own_name(Gio.BusType.SYSTEM, BUS, Gio.BusNameOwnerFlags.NONE, acquired, None, expired)
    loop.run()
    Gio.bus_unown_name(owner)


if __name__ == "__main__":
    serve()
