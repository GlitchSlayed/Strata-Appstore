# Performance protocol

**No GNOME Software speedup has been measured.** The initial measurements below cover the catalog helper in a cloud Linux container only. The release binary was compiled, and Flutter tests rendered with the headless software engine. Neither is a Fedora/Strata performance test. Do not put the synthetic data on a chart opposite an end-to-end application result.

## 1. Repeatable synthetic workloads

From the repository root:

```sh
/usr/bin/python3 tools/bench_catalog.py --apps 10000 --runs 20 --processes 10 > run.json
```

The harness builds 10,000 unique synthetic desktop app IDs and 20,000 source variants in a temporary SQLite database. The system fixture is inserted first. The second build includes reindexing both sources. In-process queries receive a warmup pass, then 20 rotations of 12 search prefixes/phrases including an empty page and a miss. A separate test starts 10 new worker processes **against the already built warm-disk database**. Each performs one first-page lookup and 11 subsequent JSON-pipe requests. The fixture does not exercise PackageKit, live Flatpak catalogs, GTK or the compositor. The benchmark reports raw values as well as median, nearest-rank p95 and max; it excludes Flutter's intentional 65 ms debounce. With only 10 starts, p95 is simply the slowest observation.

Initial exploratory run: x86-64 Linux cloud environment, Python 3.13.5, SQLite 3.46.1. See `measurements/initial-indexed.json` for raw results from the indexed catalog implementation and `initial-baseline.json` for the earlier checkpoint. They were separate, non-interleaved runs on a shared host; scheduling noise and tiny sample sizes preclude a general speedup claim.

| Indexed helper stage | n | median | p95 |
|---|---:|---:|---:|
| Search in-process | 240 | 0.207 ms | 3.115 ms |
| Warm search over private JSON pipes | 110 | 0.438 ms | 2.362 ms |
| Worker launch to first page, warm disk | 10 | 65.063 ms | 134.632 ms |

Repeat on the same shared host (`measurements/repeat-indexed.json`): median/p95 core search **0.326 / 3.421 ms**, helper IPC **2.371 / 19.085 ms**, and worker to first page **228.801 / 513.793 ms**. This variability is why the fastest run must not be treated as a launch guarantee. The two runs use the same benchmark workload, not a test of the desktop or the optional Explore banner.

## 2. Application-side diagnostics

Close other instances of this app. On a desktop with a known fixed refresh rate, start the release binary through the recorder. Choose a new destination for each trace. The tool does not clear caches, change displays, start a package transaction or kill a desktop process. Close its window normally to finish.

```sh
/usr/bin/python3 tools/profile_session.py --binary ./bundle/gofr-app-center \
  --hz 60 --cache warm --output run-01.json
/usr/bin/python3 tools/profile_session.py --analyze run-01.json
```

`--cache` is a label for the state the tester prepared, not an operation. Use the monitor's actual Hz. The recorder reports:

- Wall-clock launch to observed Dart initialization, catalog readiness, first shell callback, first built page, and first nonempty built page. A shell without results is **not** usable. A built frame has not necessarily reached the monitor.
- Input to matching result build, with vs. without debounce; canceled/superseded input, stale responses discarded, and opening an app's source details. Conflate neither initial browsing nor pagination with typed search.
- FrameTiming build, raster and total span for frame IDs inside scroll gestures. Late engine callbacks are matched by frame ID, not callback time. Build/raster individually over the fixed-Hz frame budget are a diagnostic, not a count of missed presentation deadlines. Preserve empty samples as missing data.
- Reading provider metadata versus total refresh time (including queueing, indexing and commit). Launch and a manual update check are distinct workloads.
- Linux RSS and PSS for the launched process and children, sampled every 250 ms, excluding unrelated services. Missing smaps access is not reported as zero. Report PackageKit and other shared services separately in OS-level profiles.

Events are opt-in. The recorder keeps only event names, timings, provider names, counts, flags and frame IDs, not typed text, package names, paths or diagnostics. The app sends no telemetry. Disable instrumentation for public head-to-head timing and estimate its overhead separately.

## 3. Matched comparison on Fedora

A fair comparison requires GNOME Software **and** GOFR on the same Fedora machine, running under the same compositor. Benchmark GOFR’s default read-only launch; the experimental native apply workflow is a separate workload. Run Strata Wayland as the first session. Repeat both under GNOME Wayland as a separate stratum if desired. Do not mix physical scanout, nested sessions and VMs.

1. Record exact OS, Mesa, GPU, CPU, power profile, memory, compositor, fixed Hz, scale, window size, locale and both build IDs. Disable unrelated benchmarks. List enabled repos, exact RPM/Flatpak AppStream snapshot hashes, enabled remotes per user/system installation, architecture, warm metadata status and timestamps. Verify that both expose the same target IDs. Do not compare identical-looking names if their sources differ. Leave unmatched workloads out and state why.
2. Separate **warm relaunch**, **cold VM boot from an equivalent snapshot**, **empty local app index with matched metadata**, and **fresh metadata/network**. Use disposable snapshots, never drop a user's caches. Distinguish a resident service reactivation from process launch. Alternate AB/BA order and restore the same state between paired trials. Keep online/offline and background activity fixed. Avoid initial application updates. Record failures and timed-out searches rather than assigning zero.
3. Use the same external instrument for both apps: timestamped compositor presentation events or high-frame-rate external video with a common input marker. AT-SPI callbacks measure accessibility readiness only and must be labeled separately. Never compare GOFR internal callbacks with GNOME's visible frames. Collect at least 20 clean paired trials per condition, preferably 30–50 for tail latency. Use one same-size window, a fixed 10-second idle period, then a fixed series of keystrokes, a click, scrolling and a repeat.
4. Mark **launch to usable** when a populated visible page accepts input; **first results** when the same common target first appears; **typing** from the last character to the correct visible page. Suggested agreed targets: GIMP, Inkscape and a miss, plus prefixes g → gi → gim → gimp every 45 ms and every 160 ms. Verify no older result overwrites the latest. Measure opening the same source details, and a 10-second steady scroll with the same input rate and distance. Use one p95 presentation interval per gesture per trial, not individual frames treated as independent runs. Record stutters, idle PSS and peak PSS including helpers and incremental service costs separately.
5. Measure a provider refresh only if its end condition is equivalent. A local cache reread cannot be compared with an online download. Treat network bytes, provider metadata fetch, indexing, icon decoding and rendering as separate measurements. Do not claim feature parity: the default preview does not apply changes, and experimental writes have narrower capabilities and no live verification.

Generate an empty CSV template, populate it with externally observed latencies, then validate the pairs:

```sh
/usr/bin/python3 tools/compare_presented.py > pairs.csv
/usr/bin/python3 tools/compare_presented.py pairs.csv
```

Each pair needs one `gofr` and one `gnome-software` row, distinct build IDs per product, a common instrument (`external-video`, `compositor-presentation` or `at-spi`), and identical other dimensions. Use metric `launch-usable`, `first-results`, `typed-results`, `open-details`, `scroll-present-interval` or `refresh-complete`. The workload label must identify the input sequence, endpoint and cache details. Use outcome `ok` and positive milliseconds, or `failed` / `timeout` with blank milliseconds. The script rejects duplicate, cross-cache, cross-machine and unpaired samples, counts failures, reports per-product medians and p95 and the median paired difference, and flags sample limits. Manually confirm that snapshot hashes and presentation semantics truly match before publishing.
