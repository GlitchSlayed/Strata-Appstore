# Strata Software · Fedora 45 x86-64 preview

Use the Linux bundle artifact from the successful [Strata Software CI run](https://github.com/GlitchSlayed/Strata-Appstore/actions/workflows/app-store-ci.yml) for your source commit. Extract the artifact ZIP, verify the tarball with `sha256sum -c SHA256SUMS`, and extract the tarball. Run this as a normal user:

```sh
./bundle/strata-software
# Optional: disable all package actions for this session.
./bundle/strata-software --read-only
```

No installed copy of Strata Software or repository change is required to use the portable build. Fedora RPM discovery still needs the official DNF5 daemon and its matching Fedora authorization policy. Normal launches offer reviewed changes for supported sources, not automatic package changes. The Fedora RPM is an unsigned development package, not an official Fedora build. Use the portable bundle if your existing verification policy does not trust it. Keep that policy unchanged.

## Build or publish the Fedora RPM

The Strata Software CI workflow builds the Fedora 45 x86-64 RPM from the Linux
bundle verified earlier in the same run. The Fedora job checks the RPM
metadata and payload, installs it in a disposable Fedora container, and
runs the command-line help and native dependency probe. Download the
`strata-software-fedora-45-x86_64` artifact and run
`sha256sum -c SHA256SUMS` after extracting it.

Run Strata Software CI manually with **Run workflow** to build an artifact.
Pass a prior run ID as `legacy_rpm_run` to test replacing its retained
`strata-appstore-fedora-45-x86_64` artifact and reopening its catalog.
For publication, push a tag matching the version and release from the
RPM spec. For the current `0.1.0~dev6-1` spec, the tag is
`rpm-v0.1.0-dev6-1`. After checks pass, the tag run publishes a GitHub
prerelease with the RPM and its checksum. Bump the spec's Release for a
new build of the same version.

To build locally on Fedora 45, use the bundle and the pinned SDK that built it:

```sh
top="$(mktemp -d)"
/usr/bin/python3 tools/stage_fedora_preview.py /path/to/bundle /path/to/flutter "$top/SOURCES"
rpmbuild --define "_topdir $top" -bb packaging/fedora/strata-software.spec
```

The staging script uses the build's Flutter notices and the pinned SDK's
engine license. The package installs the `strata-software` launcher and
keeps `strata-appstore-preview` as an alias. DNF replaces the earlier RPM
and preserves the desktop application ID and catalog under
`$XDG_CACHE_HOME/gofr-app-center`. The RPM also installs the Polkit policy
and system D-Bus service used to manage custom DNF repositories. For a browse-only
session, run `strata-software --read-only`. See [GOFR.md](GOFR.md)
for runtime requirements and [transaction limits](GOFR-transactions.md)
before applying package changes.

## Archived dev.2

Dev.2 binaries were built from [67266fda](https://github.com/GlitchSlayed/Strata-Appstore/commit/67266fda1c391bebb4ab4bca8eda52033048fb78) and launch read-only by default. The historical packaging instructions are at [4b17494](https://github.com/GlitchSlayed/Strata-Appstore/blob/4b17494af627c159f7df9092211cf6c84ba009d7/docs/FEDORA-PREVIEW.md). Do not repackage those binaries as a current DNF5-based preview.
