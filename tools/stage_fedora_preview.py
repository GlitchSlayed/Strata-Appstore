#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Stage the verified Flutter Linux build for Fedora rpmbuild."""
from argparse import ArgumentParser
import gzip
from pathlib import Path
import shutil
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PREVIEW_ARCHIVE = "strata-software-rpm-source.tar.xz"


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="verified Flutter Linux bundle")
    parser.add_argument("flutter_sdk", type=Path, help="pinned Flutter SDK used to build the bundle")
    parser.add_argument("output", type=Path, help="RPM source directory")
    args = parser.parse_args()

    required = (
        "strata-software", "lib/libapp.so", "data/gofr_catalog.py",
        "data/gofr_transactions.py", "data/gofr_dnf5.py", "data/gofr_repositories.py",
        "data/flutter_assets/NOTICES.Z",
    )
    for name in required:
        if not (args.bundle / name).is_file():
            parser.error(f"Not a complete Strata Software build: {name} missing")
    for path in args.bundle.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            parser.error(f"Unexpected special file in build: {path.relative_to(args.bundle)}")
    engine_license = args.flutter_sdk / "engine/src/flutter/LICENSE"
    if not engine_license.is_file():
        parser.error("Flutter engine license is missing from the build SDK")

    args.output.mkdir(parents=True, exist_ok=True)
    destination = args.output / PREVIEW_ARCHIVE
    if destination.exists():
        parser.error(f"Refusing to overwrite {destination}")
    with tempfile.TemporaryDirectory(prefix="strata-preview-") as work:
        app = Path(work) / "Strata-Software"
        shutil.copytree(args.bundle, app / "bundle")
        notices = app / "bundle/data/third-party"
        notices.mkdir()
        compressed = app / "bundle/data/flutter_assets/NOTICES.Z"
        try:
            text = gzip.decompress(compressed.read_bytes())
        except (OSError, EOFError) as exc:
            parser.error(f"Cannot decompress Flutter license notices: {exc}")
        if not text.strip():
            parser.error("Flutter license notices are empty")
        (notices / "Flutter-NOTICES").write_bytes(text)
        shutil.copyfile(engine_license, notices / "Flutter-engine-LICENSE")
        engine_notices = (
            args.flutter_sdk / "bin/cache/artifacts/engine/linux-x64-release/LICENSE.flutter_gtk.md"
        )
        if engine_notices.is_file():
            shutil.copyfile(engine_notices, notices / engine_notices.name)
        shutil.copyfile(ROOT / "LICENSE", app / "LICENSE")
        shutil.copytree(ROOT / "packaging/fedora/repositories", app / "repositories")
        docs = app / "docs"
        docs.mkdir()
        for name in ("GOFR.md", "GOFR-transactions.md"):
            shutil.copyfile(ROOT / "docs" / name, docs / name)
        shutil.copyfile(ROOT / "docs/FEDORA-PREVIEW.md", app / "README.txt")

        def stable(meta):
            meta.mode &= 0o755 if meta.isdir() or meta.mode & 0o111 else 0o644
            meta.uid = meta.gid = meta.mtime = 0
            meta.uname = meta.gname = ""
            return meta

        with tarfile.open(destination, mode="x:xz") as out:
            out.add(app, arcname=app.name, filter=stable)
    print(destination)


if __name__ == "__main__":
    main()
