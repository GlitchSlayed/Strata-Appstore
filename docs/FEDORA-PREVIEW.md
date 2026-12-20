# Strata Appstore · Fedora 45 x86-64 preview

Use the Linux bundle artifact from the successful [App Store CI run](https://github.com/GlitchSlayed/Strata-Appstore/actions/workflows/app-store-ci.yml) for your source commit. Extract the artifact ZIP, verify the tarball with `sha256sum -c SHA256SUMS`, and extract the tarball. Run this as a normal user:

```sh
./bundle/gofr-app-center
# Optional: disable all package actions for this session.
./bundle/gofr-app-center --read-only
```

No Appstore installation or repository change is required to use the portable build. Fedora RPM discovery still needs the official DNF5 daemon and its matching Fedora authorization policy. Normal launches offer reviewed changes for supported sources, not automatic package changes. The Fedora RPM is an unsigned development package, not an official Fedora build. Use the portable bundle if your existing verification policy does not trust it. Keep that policy unchanged.

## Package the same CI build

From the exact source checkout that produced the CI artifact:

```sh
top="$(mktemp -d)"
/usr/bin/python3 tools/stage_fedora_preview.py /path/to/bundle \
  /path/to/GOFR-App-Center-dev2-Linux-x86_64.tar.xz "$top/SOURCES"
rpmbuild --define "_topdir $top" -bb packaging/fedora/strata-appstore-preview.spec
```

The packaging script uses the dev.2 archive only for its third-party notices (Flutter 3.50.3 and locked dependencies are unchanged). That immutable archive has SHA-256 `570abe6574c966dec427f52c8dbb4dacf3f308d4692ae65f74338f0251c087e4`. Code, binaries and assets come from the new verified CI build. The package has no installation scriptlets and upgrades an existing `strata-appstore-preview` in place. Its desktop launcher is **Strata Appstore (Preview)**. The application ID and app cache location are unchanged.

Check native dependencies with `/usr/bin/python3 -I bundle/data/gofr_catalog.py --probe` and the runner with `bundle/gofr-app-center --help`. See [GOFR.md](GOFR.md) for runtime requirements and [transaction limits](GOFR-transactions.md) before applying changes.

## Archived dev.2

Dev.2 binaries were built from [67266fda](https://github.com/GlitchSlayed/Strata-Appstore/commit/67266fda1c391bebb4ab4bca8eda52033048fb78) and launch read-only by default. The historical packaging instructions are at [4b17494](https://github.com/GlitchSlayed/Strata-Appstore/blob/4b17494af627c159f7df9092211cf6c84ba009d7/docs/FEDORA-PREVIEW.md). Do not repackage those binaries as a current DNF5-based preview.
