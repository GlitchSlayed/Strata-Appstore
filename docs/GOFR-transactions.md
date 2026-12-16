# Experimental package transactions

GOFR App Center is **read-only by default**. This is an opt-in development path, not a production Fedora package manager. No package changes are needed to build or test this source. The transaction adapters have only been exercised with fake native services and fake Flutter input. Do not enable the flag on a daily-driver installation until the transaction matrix below is verified in a disposable VM.

## Exact review and confirmation

1. Launching with the explicit `--experimental-transactions` flag allows the private catalog helper to ask the selected native provider for a plan. It does not invoke an installer on launch. The flag is ignored for native writes when running as root or when the provider typelib cannot load.
2. In an app's details, choose a source and **Review install**, **Review update**, or **Review removal**. Preparation may update provider metadata and run a native dry run; it does not apply package changes. The displayed plan names the destination and backend, the selected package or Flatpak ref, source, architecture and available version or commit. Dependencies and removals appear individually. Flatpak download counts are provider-reported upper bounds when available; absent sizes remain unknown.
3. Only an executable plan has an **Apply reviewed changes** button. Cancel, a source choice change, an index refresh, expired approval or restarting the app requires a fresh review. The UI hands the helper a random, one-use token for one plan, expiring after 90 seconds. It never supplies package arguments for execution. No background apply, upgrade-all, native-manager retry, forced removal or package-management subprocess exists.
4. The helper serializes native package work and provider refresh among GOFR instances sharing that cache. Cached search remains available. At apply, it retrieves the selected app from the current catalog, resolves the exact plan again and checks freshness. A plan that differs does not automatically proceed. Only the native backend can apply, and it verifies the reviewed items against installed inventory afterward. A disconnect or a failure after dispatch can leave partial changes. The UI never retries automatically or calls an uncertain result a success; check Installed or the native manager before retrying.

## Providers and limits

| Source | Review | Experimental apply |
| --- | --- | --- |
| Fedora RPM through PackageKit 1.4.1+ with DNF5 | Single install, update, or removal if exact native simulation is available | **Additive installs only**, from enabled Fedora/Fedora Updates repository IDs. No downgrade, removal, replacement, reinstall, or dependency upgrade in an executable install plan. |
| Flatpak through libflatpak | Single app in one existing user or system installation; exact app ref and runtime plan | Install, update or remove if a supported native plan confirms. Additive runtime dependencies may appear explicitly. No new remote, remote login, rebase, removal of unrelated runtimes, or app data cleanup. |
| Fedora OCI Flatpak remotes, local/unsigned Flatpak sources, other PackageKit backends, external/local RPMs | Catalog data can still be browsed where available | Not enabled. An unsupported source is not relabeled as "trusted" or silently switched. |

PackageKit allows simulation and later submission, not a transaction token that freezes repository and RPM state. GOFR monitors capabilities, rejects an active backend lock, uses exact package IDs, re-simulates, and keeps `ONLY_TRUSTED` during both simulation and apply. Fedora’s installed repository configuration and daemon authorize the operation. No key or license is accepted on the user’s behalf. Another process can still change system state between the two PackageKit calls. GOFR does not open the broad `UpdatePackages` pathway, and its RPM remove simulation never applies or enables automatic unused-dependency removal. Use the system package manager to apply RPM updates/removals for now.

The Flatpak adapter uses libflatpak's ready-pre-auth and ready signals. A review configures no deploy and stops before deployment. Apply permits the **same native transaction** to pass its final ready gate only when the ordered operations, source configuration, selected installation, refs and commits match the reviewed plan. It checks configured static signed HTTPS remotes for inbound refs and refuses new remote or authentication requests. The Fedora OCI registry has different verification semantics; it remains outside this experimental apply policy. Disabled or changed remotes are not substituted. Installed system runtimes can satisfy dependencies without a cross-installation apply. Flatpak can have multiple operations even for one app; an error after the first dispatch may be partial, not atomic rollback.

GOFR does not request privileges when reviewing or invoke sudo. A genuine RPM apply, if manually enabled and confirmed, may use the normal system PackageKit authorization dialog. Flatpak uses its existing noninteractive helper policy and fails if the requested scope requires unsupported authorization. Browse-only startup does not open a native transaction module.

## Test and validation checklist

Automated tests, requiring no host package mutation:

```sh
/usr/bin/python3 -m unittest discover -v -s packages/app_center/test_native
cd packages/gofr_app_center
flutter test
GOFR_TEST_THEME=adwaita-blue flutter test
```

Fake-service tests verify no default write route, refusing unknown/stale/replayed reviews, constant source and architecture, permission failures, declines, partial completion, inventory checks, and no refresh overlap with a native operation. Widget tests use only sample fixtures and simulate window-close protection before a commit. Do not substitute synthetic successes for actual package integration evidence.

To qualify this developer build for wider use:

- Use a disposable Fedora 45 VM and verify both the stock desktop and GOFR’s Strata Wayland target, PackageKit’s exact shipped DNF5 build, native GTK close behavior, an existing signed Flatpak remote and appropriate test authority. Take a snapshot.
- Start without the flag. Verify that search, Installed and Sources work, and that the review UI offers no execute control. Do not reuse an already-running read-only window to test the experimental mode; the app focuses that first instance.
- In the disposable VM only, launch the experimental profile. Verify exact IDs and versions on read-only cancel paths. Check controller locked, extra dependency removal, unavailable repo, failed authorization, remote commit changes, role disabled, expiry, wrong scope, and package inventory differences. Always compare to package-manager state, including before/after sets when verifying side effects.
- With separate permission and an agreed throwaway package, validate a complete additive RPM install and one Flatpak install/update/uninstall; demonstrate only the reviewed scope and versions work and that a stale review never executes. Record backend differences and confirm that user data remains after removal. Revert the snapshot after the experiment. Do not attempt broad updates or removals.

References: [PackageKit D-Bus transaction interface](https://packagekit.freedesktop.org/doc/dbus-org.freedesktop.packagekit1.Transaction.html), [PackageKit in Fedora 45](https://packages.fedoraproject.org/pkgs/PackageKit/PackageKit/fedora-45-updates.html), [libflatpak transaction reference](https://docs.flatpak.org/en/latest/libflatpak-api-reference.html), and [Fedora’s Flatpak formats](https://developer.fedoraproject.org/deployment/flatpak/flatpak-usage.html).
