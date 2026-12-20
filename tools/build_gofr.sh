#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Build only the fork target. No global packages or desktop files are installed.
set -euo pipefail
cd "$(dirname "$0")/.."
export FLUTTER_SUPPRESS_ANALYTICS=true DART_SUPPRESS_ANALYTICS=true
mkdir -p packages/gofr_app_center/build/catalog-test
XDG_CACHE_HOME="$PWD/packages/gofr_app_center/build/catalog-test" \
  /usr/bin/python3 -m unittest discover -s packages/app_center/test_native
/usr/bin/python3 -I packages/app_center/native/gofr_catalog.py --probe
if command -v desktop-file-validate >/dev/null; then
  desktop-file-validate packages/gofr_app_center/linux/share/applications/*.desktop
fi
cd packages/gofr_app_center
flutter pub get --enforce-lockfile
if grep -Eq '^  (snapd|snapcraft_launcher):' pubspec.lock; then
  echo 'Snap dependencies must not be in the GOFR target' >&2
  exit 1
fi
dart analyze lib test
flutter test
GOFR_TEST_THEME=adwaita-teal flutter test
flutter build linux --release --no-pub
