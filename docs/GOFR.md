# GOFR App Center · developer preview

### Source

Fork point: [ubuntu/app-center 12b8a3a44872f4291ee64df33e84dda040fcef1f](https://github.com/ubuntu/app-center/commit/12b8a3a44872f4291ee64df33e84dda040fcef1f), main. See [LICENSE](../LICENSE) (GPL version 3). The upstream project's names and marks belong to their respective owners. This derivative uses its own desktop ID, launcher and icon.

The GOFR target reuses and adapts the GTK runner, StoreApp, Yaru master/detail layout, theme customization, navigation, app cards, category banner, responsive sizing, AppPage and AppTitleBar. The original Snap controller, login, recommendations, URI handlers, launchers and DEB assumptions are not imported. The upstream source remains on this branch so reviews can trace changes and merge upstream fixes. Do not use the old Snap-oriented workflow to build the new app.

### Build and run

Use Linux x86-64, **Flutter 3.50.3 stable / Dart 3.14.3** and Flutter's Linux desktop prerequisites (C/C++ toolchain, CMake, Ninja, pkg-config, GTK3 development headers). From the repository root:

```sh
bash tools/build_gofr.sh
packages/gofr_app_center/build/linux/x64/release/bundle/gofr-app-center
```

The runtime needs GTK3, libhandy 1, Python 3.10+ at `/usr/bin/python3`, SQLite with JSON and FTS5, PyGObject, and GI typelibs AppStream 1.0, PackageKitGlib 1.0 and Flatpak 1.0. On Fedora ensure a populated distribution AppStream catalog and the correct PackageKit backend for that OS release; the frontend does not start dnf itself. Other PackageKit backends can supply different capabilities. A Flatpak catalog also requires an existing installation with a populated remote AppStream cache. No repository is added for you. The Linux runner itself needs a graphical session. A built bundle can be used in place with no desktop installation:

```sh
cd bundle
./gofr-app-center --help
/usr/bin/python3 -I data/gofr_catalog.py --probe
./gofr-app-center
```

First-launch alternatives: `--search inkscape`, `--installed`, or `--updates`. If an instance already owns the desktop application ID, launch requests focus that window. Ctrl+F searches, Esc goes back or clears search, Alt+Left and mouse Back return from a detail page, Ctrl+Q exits. The optional desktop file and icon are under `share/`; distributors should export them under the XDG data prefix and provide the executable on PATH without separating it from its data and lib directories.

Target session: Strata Wayland. The GTK runner is independent of GNOME Shell, but it and the Yaru plugins still need working desktop services. Yaru's theme detection reads the desktop when supported. Under `FLUTTER_TEST`, Linux variant detection is deliberately disabled by Yaru. Tests validate the native Flutter Yaru default and can select its Adwaita Blue variant explicitly. Neither verifies an actual compositor, portal or theme-change event.

[Experimental package transactions](GOFR-transactions.md) are disabled by default and are not verified on a live Fedora session.

### What the current preview does

- **One catalog for multiple formats.** It groups matching normalized AppStream component IDs (including the common .desktop suffix), never localized titles. An app's source choices keep their backend, remote, path scope, package identity and architecture/branch. Not every application uses the same ID across stores. False merges based on display names are worse than occasional duplicates.
- **OS packages.** libappstream reads local desktop-app metadata. PackageKitGlib probes the active backend, lock, supported roles and installed filter. Only a supported noninteractive installed-package query is made at launch as needed. A manual refresh may request PackageKit's known updates, using the maximum cache age. The daemon controls actual metadata behavior. A disabled or locked backend is reported, not silently replaced with a dnf subprocess. Metadata alone does not establish that a package can be installed.
- **Flatpak.** libflatpak enumerates existing user/system installations and app refs. Remote discovery uses cached AppStream XML, excludes disabled/non-enumerable remotes and never calls remote refresh. Selected source references include scope, remote, branch and architecture. A manual check shows only updates already fetched and known locally. This is not a full online inventory.
- **Read-only default.** Without the experimental launch flag, install, update and removal reviews only describe the selected target. There is no active commit RPC, elevation, password field, package-manager subprocess, or automatic remote enrollment. An experimental launch can request a native plan for one chosen source. See [experiment limitations](GOFR-transactions.md). The Updates page stays a snapshot, not an assurance the system is current.
- **Responsiveness.** A private Python helper reads JSON lines; SQLite WAL readers can use the last complete index while providers collect metadata off the Flutter thread. Normalized app rows, variant bitmasks and a prefix FTS5 index support incremental 48-card pages. Search coalesces input for 65 ms and discards superseded replies; a superseded SQLite query may still finish. A healthy snapshot less than 120 seconds old is reused on launch. The toolbar refresh bypasses this shortcut. The helper stores its per-user cache under `$XDG_CACHE_HOME/gofr-app-center` or `~/.cache/gofr-app-center`. Database and desktop caches are written; the package database is not.
- **Catalog limits.** Only desktop applications with usable metadata or an installed Flatpak ref appear. Search, icons, descriptions, origins and category availability depend on existing local caches. The Graphics & design banner is shown only for matches in the current provider filter, not a hardcoded endorsement. Failed complete provider refreshes keep the prior snapshot and expose a warning. A partial response can contain fewer entries.

### Verification

```sh
/usr/bin/python3 -m unittest discover -v -s packages/app_center/test_native
/usr/bin/python3 -I packages/app_center/native/gofr_catalog.py --probe
desktop-file-validate packages/gofr_app_center/linux/share/applications/*.desktop
cd packages/gofr_app_center
flutter pub get --enforce-lockfile
dart analyze lib test
flutter test
GOFR_TEST_THEME=adwaita-blue flutter test
```

A widget capture is opt-in: set `GOFR_CAPTURE_DIR` to an existing empty directory and optionally `GOFR_TEST_ICONS` to a local directory of matching 128px app PNGs. Only tests have a sample catalog. The installed app contains no sample apps, no fabricated ratings, and no performance promise.

This preview must be verified in a real Fedora/Strata session before distribution: launcher icon and single-instance activation, window controls, accent/high-contrast changes, supported DNF5 roles, locked daemon, stale/empty caches, Flatpak ref scope and partial failures. A passing GI import probe is not a live package-manager integration test.

### Reference APIs

- [PackageKit architecture](https://packagekit.freedesktop.org/doc/introduction.html) and [Fedora PackageKit packages](https://packages.fedoraproject.org/pkgs/PackageKit/PackageKit/)
- [AppStream documentation](https://www.freedesktop.org/software/appstream/docs/)
- [libflatpak reference](https://docs.flatpak.org/en/latest/libflatpak-api-reference.html)
- [Yaru 12.0.0 Flutter library](https://pub.dev/packages/yaru/versions/12.0.0)
