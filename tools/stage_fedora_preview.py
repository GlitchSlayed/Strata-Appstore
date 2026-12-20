#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Stage a verified Linux CI bundle as the reproducible Fedora preview source."""
from argparse import ArgumentParser
import hashlib
from pathlib import Path
import shutil
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEV2_SHA256 = "570abe6574c966dec427f52c8dbb4dacf3f308d4692ae65f74338f0251c087e4"
PREVIEW_ARCHIVE = "Strata-Appstore-dev5-Linux-x86_64.tar.xz"


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="extracted bundle from the verified Linux CI artifact")
    parser.add_argument("dev2_archive", type=Path, help="immutable original dev.2 archive providing notices")
    parser.add_argument("output", type=Path, help="your RPM build tree's SOURCES directory")
    args = parser.parse_args()

    for name in ("gofr-app-center", "lib/libapp.so", "data/gofr_catalog.py",
                 "data/gofr_transactions.py", "data/gofr_dnf5.py"):
        if not (args.bundle / name).is_file():
            parser.error(f"Not a complete Strata Appstore build: {name} missing")
    for path in args.bundle.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            parser.error(f"Unexpected special file in build: {path.relative_to(args.bundle)}")
    args.output.mkdir(parents=True, exist_ok=True)
    dest = args.output / PREVIEW_ARCHIVE
    if dest.exists():
        parser.error(f"Refusing to overwrite {dest}")
    with args.dev2_archive.open("rb") as previous:
        if hashlib.file_digest(previous, "sha256").hexdigest() != DEV2_SHA256:
            parser.error("Original notices archive does not match the recorded SHA-256")
        previous.seek(0)
        with tempfile.TemporaryDirectory(prefix="strata-preview-") as work:
            app = Path(work) / "Strata-Appstore"
            shutil.copytree(args.bundle, app / "bundle")
            notices = app / "bundle/data/third-party"
            if notices.exists():
                parser.error("The CI bundle already contains third-party notices; review them instead")
            notices.mkdir()
            prefix = "GOFR-App-Center/bundle/data/third-party/"
            with tarfile.open(fileobj=previous, mode="r:xz") as prior:
                count = 0
                for entry in prior:
                    if not entry.name.startswith(prefix) or entry.isdir():
                        continue
                    relative = Path(entry.name.removeprefix(prefix))
                    if (not entry.isfile() or not relative.parts or relative.is_absolute()
                            or ".." in relative.parts or entry.size > 2_000_000):
                        parser.error("Invalid third-party notice")
                    target = notices / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with prior.extractfile(entry) as source, target.open("xb") as out:
                        shutil.copyfileobj(source, out)
                    count += 1
                if not count or not (notices / "Flutter-engine-LICENSE").is_file():
                    parser.error("Missing dependency notices")
            shutil.copyfile(ROOT / "LICENSE", app / "LICENSE")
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

            with tarfile.open(dest, mode="x:xz") as out:
                out.add(app, arcname=app.name, filter=stable)
    print(dest)


if __name__ == "__main__":
    main()
