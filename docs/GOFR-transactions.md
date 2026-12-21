# Reviewed package transactions

Strata Software offers supported package actions on a normal launch. It never installs, updates or removes an application automatically. Use `--read-only` to browse without transaction capability, or cancel any review before applying. This is still a developer preview: fixture tests cover the transaction adapters, but native applies on Fedora have not yet been verified. Test applies in a disposable VM first.

## Exact review and confirmation

1. A normal launch enables the private catalog helper to ask the selected native provider for a plan when you click a review action. Startup does not invoke an installer or request authorization. A root launch, an explicit `--read-only`, or a missing native provider disables the relevant operations.
2. Open an app, package, or Flatpak runtime and choose **Review install**, **Review update**, or **Review removal**. Preparation verifies the selected candidate and asks the native solver for a plan. The native provider can validate source metadata while preparing an explicitly requested review. The displayed plan names the destination and backend, the selected package or Flatpak ref, source, architecture and available version or commit. Dependencies and removals appear individually. Flatpak download counts are provider-reported upper bounds when available; absent sizes remain unknown.
3. Only an executable plan has an **Apply reviewed changes** button. Cancel, a source choice change, an index refresh, expired approval or restarting the app requires a fresh review. The UI hands the helper a random, one-use token for one plan, expiring after 90 seconds. It never supplies package arguments for execution. No background apply, upgrade-all, native-manager retry, forced removal or package-management subprocess exists.
4. The helper serializes native package work and provider refresh among Strata Software instances sharing that cache. Cached search remains available. At apply, it retrieves the selected item from the current catalog, resolves the exact plan again and checks freshness. A plan that differs does not automatically proceed. Only the native backend can apply, and it verifies the reviewed items against installed inventory afterward. A disconnect or a failure after dispatch can leave partial changes. The UI never retries automatically or calls an uncertain result a success; check Installed or the native manager before retrying.

## Providers and limits

| Source | Review | Apply after confirmation |
| --- | --- | --- |
| Fedora-family RPM through the official DNF5 daemon | Exact install, update, or removal goal | Additive installs from checked repositories; exact updates with reviewed dependency changes; reviewed removals including native reverse dependencies. Native Polkit and repository signature policy remain in charge. This apply path is not yet end-to-end validated. |
| Flatpak through libflatpak | Exact app or runtime ref in one existing user or system installation | Install, update or remove if a supported native plan confirms. Additive runtime dependencies may appear explicitly. No new remote, remote login, rebase, removal of unrelated runtimes, or app data cleanup. |
| Fedora OCI Flatpak remotes, local/unsigned Flatpak sources, other PackageKit backends, external/local RPMs | Catalog data can still be browsed where available | Not enabled. An unsupported source is not relabeled as "trusted" or silently switched. |

On Fedora-family systems, DNF5 reads from its own system-bus service, not a CLI process. A review queues an exact NEVRA and resolves it without allowing erasures to fix dependencies. The helper holds the result only in the originating daemon-owner and session pair. It checks the affected installed packages and verifies that all inbound repositories still require signature verification before submitting that **same** resolved goal. Removing a package can also remove dependent packages when DNF's solver permits it. Every removal appears in the plan. DNF retains its protected-package and running-kernel guards, and automatic orphan removal is disabled. PackageKit provides installed inventory, update discovery, and metadata refresh on non-Fedora distributions.

The Flatpak adapter uses libflatpak's ready-pre-auth and ready signals. A review configures no deploy and stops before deployment. Apply permits the **same native transaction** to pass its final ready gate only when the ordered operations, source configuration, selected installation, refs and commits match the reviewed plan. It checks configured static signed HTTPS remotes for inbound refs and refuses new remote or authentication requests. The Fedora OCI registry has different verification semantics; it remains outside this supported apply policy. Disabled or changed remotes are not substituted. Installed system runtimes can satisfy dependencies without a cross-installation apply. Flatpak can have multiple operations even for one app; an error after the first dispatch may be partial, not atomic rollback.

Strata Software does not request privileges when reviewing or invoke sudo. Explicit confirmation is the first point that a DNF5 operation may request normal system Polkit authorization. Flatpak uses its existing noninteractive helper policy and fails if the requested scope requires unsupported authorization. Explicit `--read-only` skips loading the native transaction module.

## Update checks and recovery

**Update All** reviews eligible apps, package-only RPM updates, and Flatpak
runtime updates across sources. An RPM shown in both Discover and Packages
appears once in the plan. DNF5 groups RPMs into one goal; Flatpak groups refs
by installation. Each group applies and verifies separately. A failure stops
the remaining groups and leaves previously verified groups applied.

**Check for updates** uses local caches. DNF5 limits the daemon’s cache-only
override to administrators, so routine Fedora checks compare the last indexed
candidates with the current installed packages and repository configuration.
Use **Refresh repositories** to populate that index and fetch fresh metadata. The Updates page shows
package and runtime candidates in an expandable list. PackageKit supplies
browsing and discovery on non-Fedora distributions.

## DNF repository changes

Strata Software uses the stock DNF5 daemon to enable or disable existing
system repositories. Its RPM ships a narrow Polkit-authorized service for
adding, editing, enabling, disabling, and deleting Strata-managed repositories.
Custom definitions use IDs beginning with `strata-software-` and are saved
disabled. Disable a custom source before editing or removing it.

A form or `.repo` import accepts a single HTTPS base URL, mirror list, or
metalink per repository. The import validates every section and presents each
configuration for review. Both package and metadata signatures are required,
and the system must already trust the signing keys. Custom repositories with
unfamiliar signatures can fail to refresh until the administrator configures
system trust. The app keeps system-owned repository files outside the custom
editing flow.

The helper records the latest dispatched operation per provider in the
private catalog database and records verification when it completes. If an
operation was interrupted, use **Recheck installed state** to compare current
versions or Flatpak commits with the reviewed targets. A matching recheck
describes current state. Any later package change starts from a fresh review.

## Test and validation checklist

Automated tests, requiring no host package mutation:

```sh
/usr/bin/python3 -m unittest discover -v -s packages/app_center/test_native
cd packages/gofr_app_center
flutter test
GOFR_TEST_THEME=adwaita-teal flutter test
```

Fake-service tests verify that default startup does not plan or apply, that explicit read-only startup disables all package operations, and that unknown, stale and replayed reviews are refused. They also check constant source and architecture, permission failures, declines, partial completion, inventory checks, and no refresh overlap with a native operation. Widget tests use only sample fixtures and simulate window-close protection before a commit. Do not substitute synthetic successes for actual package integration evidence. The Fedora 45 release-image VM resolved one exact GNOME Calculator removal through its stock DNF5 daemon and discarded it; the before/after inventory matched all 1,974 RPMs. The installed Fedora 45 daemon reported 2,684 installed packages and 31 cached update candidates in a separate read-only check. These are native discovery and review results, not proof of an authorized apply.

To qualify this developer build for wider use:

- Use a disposable Fedora 45 VM and verify both the stock desktop and Strata Software’s Strata Wayland target, the distribution’s official DNF5 daemon version, native GTK close behavior, an existing signed Flatpak remote and appropriate test authority. Take a snapshot.
- Start with `--read-only`. Verify that search, Installed and Sources work and that no review offers an execute control. Close the window first when switching modes; a new launch otherwise focuses the existing instance.
- In the disposable VM, launch normally. Verify exact IDs and versions, then cancel the first review without approving it. Check controller locked, extra dependency removal, unavailable repo, failed authorization, remote commit changes, role disabled, expiry, wrong scope, and package inventory differences. Always compare to package-manager state, including before/after sets when verifying side effects.
- With separate permission and an agreed throwaway package, validate a complete additive RPM install and one Flatpak install/update/uninstall; demonstrate only the reviewed scope and versions work and that a stale review never executes. Record backend differences and confirm that user data remains after removal. Revert the snapshot after the experiment. Do not attempt broad updates or removals.

References: [DNF5 daemon D-Bus API](https://dnf5.readthedocs.io/en/latest/dnf_daemon/dnf5daemon_dbus_api.8.html), [PackageKit D-Bus transaction interface](https://packagekit.freedesktop.org/doc/dbus-org.freedesktop.packagekit1.Transaction.html), [PackageKit in Fedora 45](https://packages.fedoraproject.org/pkgs/PackageKit/PackageKit/fedora-45-updates.html), [libflatpak transaction reference](https://docs.flatpak.org/en/latest/libflatpak-api-reference.html), and [Fedora’s Flatpak formats](https://developer.fedoraproject.org/deployment/flatpak/flatpak-usage.html).
