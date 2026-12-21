# Strata Software

A Fedora / Strata Wayland edition of the [Ubuntu App Center](https://github.com/ubuntu/app-center/tree/12b8a3a44872f4291ee64df33e84dda040fcef1f) Flutter application. This is a source fork, not an Ubuntu, Fedora or GNOME release. The Strata build target has **no Snap dependency**. Its local catalog uses AppStream and libflatpak. Fedora-family systems use the official DNF5 daemon D-Bus API for RPMs; other distributions select PackageKit. Strata never shells out to a package manager or runs two system-package backends on one installation.

[Package actions](docs/GOFR-transactions.md) require you to review and confirm the exact change. Use `--read-only` if you only want to browse. This preview gains support provider by provider; see the linked limits before applying. Desktop integration uses a GTK3/libhandy host with Yaru Flutter widgets, not libadwaita widgets.

- [Build, data flow and verification](docs/GOFR.md)
- [Native package providers and GNOME Software parity plan](docs/PARITY.md)
- [Measure the right things](docs/GOFR-performance.md)
- [Fedora 45 preview and RPM packaging](docs/FEDORA-PREVIEW.md)
- [Linux CI](docs/CI.md)

Use `packages/gofr_app_center` or `bash tools/build_gofr.sh` for Strata Software. The preexisting `packages/app_center` Flutter app, Snap packaging and upstream CI remain in this history for ongoing upstream merges. They are **not** the Strata runtime. The upstream documentation below describes that different build.

---

# Welcome to App Center

[actions-image]: https://github.com/ubuntu/app-center/actions/workflows/ci.yaml/badge.svg
[actions-url]: https://github.com/ubuntu/app-center/actions/workflows/ci.yaml

[license-image]: https://img.shields.io/badge/License-GPL3.0-blue.svg

[codecov-image]: https://codecov.io/gh/ubuntu/app-center/graph/badge.svg?token=E7rXg31KRk
[codecov-url]: https://codecov.io/gh/ubuntu/app-center

[weblate-image]: https://hosted.weblate.org/widget/ubuntu-desktop-translations/app-center/svg-badge.svg
[weblate-url]: https://hosted.weblate.org/projects/ubuntu-desktop-translations/app-center/

[snap-image]: https://snapcraft.io/snap-store/badge.svg
[snap-url]: https://snapcraft.io/snap-store


[![snap-store][snap-image]][snap-url]
[![Code quality][actions-image]][actions-url]
[![License][license-image]](LICENSE)
[![Code coverage][codecov-image]][codecov-url]
[![Translation status][weblate-image]][weblate-url]

This is the code repository for **App Center**

## Deep links

App Center supports these navigation links:

| URI | Destination |
| --- | --- |
| `snap://<snap-name>` | Details for the named snap (for example, `snap://firefox`) |
| `appcenter://addons` | Add-ons |
| `appcenter://addons/media-support` | Media Support |

Open links with `xdg-open`, for example:

```bash
xdg-open 'snap://firefox'
xdg-open 'appcenter://addons/media-support'
```

Links work on launch and while App Center is running, without starting an
installation.

## Get involved

This is an [open source](LICENSE) project and we warmly welcome community contributions, suggestions, and constructive feedback. If you're interested in contributing, please take a look at our [Contribution guidelines](CONTRIBUTING.md) first.
