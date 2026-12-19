# Fedora 45 x86-64 preview

Start with the portable developer-preview archive if you just want to see the
UI. Extract it, then run the executable inside the bundle as a normal user:

```sh
./GOFR-App-Center/bundle/gofr-app-center
```

No install or repository change is needed to try it. This launch is read-only.
The unsigned Fedora RPM is an optional developer package, not an official
Fedora build or a GitHub Release. If your system does not trust the RPM, use
the portable bundle. Keep your package verification policy unchanged.

The dev.2 binaries use Flutter 3.50.3 and the source at
[67266fda](https://github.com/GlitchSlayed/Strata-Appstore/commit/67266fda1c391bebb4ab4bca8eda52033048fb78).
The RPM wraps the same portable executable and resources; it does not run any
install scriptlets or enable experimental transactions. Its desktop launcher
is **Strata App Store (Preview)**. Verify the extracted runner with `--help`
and the native dependency probe before starting it. See [GOFR.md](GOFR.md)
for runtime requirements and [experimental transactions](GOFR-transactions.md)
for limitations.

The dev.2 portable archive used for this package:

- Filename: `GOFR-App-Center-dev2-Linux-x86_64.tar.xz`
- SHA-256: `570abe6574c966dec427f52c8dbb4dacf3f308d4692ae65f74338f0251c087e4`

For an unprivileged build on Fedora 45 with the RPM build tools already
available, copy that exact archive into the RPM tree and build the packaged
preview. This command does not install it:

```sh
top="$(mktemp -d)"
mkdir -p "$top/SOURCES"
cp GOFR-App-Center-dev2-Linux-x86_64.tar.xz "$top/SOURCES/"
rpmbuild --define "_topdir $top" -bb packaging/fedora/strata-appstore-preview.spec
```

What was verified on Fedora 45: x86-64 dynamic linkage, command-line help,
all three GObject dependencies, desktop entry syntax, exact runtime files
after RPM extraction, and absence of install scriptlets. A live GUI session
and native package changes were not part of this smoke test.
