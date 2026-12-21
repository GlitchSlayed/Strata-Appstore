# Strata Software CI

This repository preserves the upstream Ubuntu App Center history. To avoid
running Canonical's publishing, translation, issue or telemetry jobs in this
repository, the inherited GitHub workflows and related bot settings are
archived under `docs/upstream-ci/`. They are not active GitHub configuration.

`Strata Software CI` runs on pushes and pull requests to `main`, using a read-only
repository token and no persisted checkout credentials. It verifies the
pinned Flutter SDK archive and the dependency lockfile, checks formatting
and desktop metadata, runs the Python backend tests and both Flutter themes,
and builds the Linux x86-64 bundle. A headless desktop check opens Discover,
search, Installed, Updates, and Packages in read-only mode. Provider tests use local
fixtures or fakes.

Successful builds on main and pull requests from branches in this repository
retain a checksummed workflow artifact for seven days. The artifact contains
the portable Linux preview bundle. Fedora desktop and package transaction
verification still requires a real Fedora session.

See [build and verification](GOFR.md) and [experimental transactions](GOFR-transactions.md).


The Fedora 45 x86-64 RPM job packages the same verified Linux build. The
`strata-software-fedora-45-x86_64` artifact contains the RPM and its checksum.
The Fedora job installs the RPM in a container, checks the official
DNF5 daemon's inventory and repository reads, and verifies activation of
the custom repository service. A manual run can also test upgrade from a
prior GitHub Actions artifact. A matching `rpm-v*` tag publishes a
prerelease after the Fedora job passes.
See [Fedora preview packaging](FEDORA-PREVIEW.md).
