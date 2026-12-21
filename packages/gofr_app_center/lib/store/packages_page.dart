// SPDX-License-Identifier: GPL-3.0-only
import 'dart:async';

import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/store/repositories_page.dart';
import 'package:gofr_app_center/store/store_theme.dart';
import 'package:gofr_app_center/store/transaction_review.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class PackagesPage extends StatefulWidget {
  const PackagesPage({
    required this.catalog,
    this.repository = '',
    this.initialQuery = '',
    this.focus,
    super.key,
  });

  final Catalog catalog;
  final String repository, initialQuery;
  final FocusNode? focus;

  @override
  State<PackagesPage> createState() => _PackagesPageState();
}

class _PackagesPageState extends State<PackagesPage> {
  late final search = TextEditingController(text: widget.initialQuery);
  final rows = <RecordMap>[];
  var view = 'all';
  var source = 'all';
  int request = 0;
  int revision = -1;
  String? requestedAvailability;
  static final packageName = RegExp(r'^[A-Za-z0-9.+_-]{3,180}$');
  Timer? debounce;
  bool more = false, loading = false;
  String? error, generation;

  @override
  void initState() {
    super.initState();
    widget.catalog.addListener(_changed);
    _changed();
  }

  @override
  void dispose() {
    widget.catalog.removeListener(_changed);
    debounce?.cancel();
    search.dispose();
    super.dispose();
  }

  void _changed() {
    if (widget.catalog.ready && revision != widget.catalog.revision) {
      revision = widget.catalog.revision;
      if (debounce?.isActive != true) unawaited(_load());
    }
    if (view == 'available' || view == 'all') _loadAvailability();
    setState(() {});
  }

  void _loadAvailability({bool force = false}) {
    final catalog = widget.catalog;
    final query = search.text.trim();
    if (catalog.usesDnf5 ||
        catalog.busy ||
        catalog.transactionBusy ||
        !catalog.ready ||
        source == 'flatpak' ||
        !packageName.hasMatch(query) ||
        (!force && requestedAvailability == query)) {
      return;
    }
    requestedAvailability = query;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(catalog.loadPackageAvailability(query));
    });
  }

  Future<void> _load({bool append = false}) async {
    if (!widget.catalog.ready) return;
    if (view == 'available' || view == 'all') _loadAvailability();
    final serial = ++request;
    setState(() {
      loading = true;
      error = null;
      if (!append) {
        rows.clear();
        more = false;
      }
    });
    try {
      final result = await widget.catalog.send('packages', {
        'text': String.fromCharCodes(search.text.trim().runes.take(256)),
        'view': view,
        'source': widget.repository.isEmpty ? source : 'system',
        'repo': widget.repository,
        'offset': rows.length,
        if (append) 'generation': generation,
      });
      if (!mounted || serial != request) return;
      setState(() {
        if (result['reset'] == true) rows.clear();
        rows.addAll((result['rows'] as List).cast<RecordMap>());
        more = result['more'] == true;
        generation = result['generation'] as String?;
      });
    } catch (problem) {
      if (mounted && serial == request) {
        setState(() => error = problem.toString());
      }
    } finally {
      if (mounted && serial == request) setState(() => loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final repo = widget.repository;
    final catalog = widget.catalog;
    final theme = Theme.of(context);
    final packageKitSearch =
        view == 'available' && !catalog.usesDnf5 && source != 'flatpak';
    final validPackageName = packageName.hasMatch(search.text.trim());
    final systemHealth =
        catalog.sources
                .where((row) => row['provider'] == 'system')
                .firstOrNull?['health']
            as RecordMap?;
    final availabilityWarning =
        (systemHealth?['available'] as RecordMap?)?['warning'] as String?;
    return YaruDetailPage(
      appBar: YaruWindowTitleBar(
        border: BorderSide.none,
        leading: repo.isEmpty
            ? null
            : YaruBackButton(onPressed: () => Navigator.pop(context)),
        actions: [
          YaruIconButton(
            onPressed:
                catalog.busy ||
                    catalog.transactionBusy ||
                    !catalog.ready ||
                    packageKitSearch && !validPackageName
                ? null
                : packageKitSearch
                ? () => _loadAvailability(force: true)
                : () => catalog.refresh(updates: view == 'updates'),
            icon: const Icon(YaruIcons.refresh),
            tooltip: 'Refresh local package data',
          ),
          YaruIconButton(
            onPressed:
                !catalog.ready ||
                    catalog.busy ||
                    catalog.transactionBusy ||
                    !catalog.canRefreshRepositories
                ? null
                : catalog.refreshRepositories,
            icon: const Icon(Icons.cloud_sync_outlined, size: 18),
            tooltip: 'Refresh repositories',
          ),
        ],
      ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(24, 16, 24, 12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  repo.isEmpty ? 'Packages' : 'Packages from $repo',
                  style: Theme.of(context).textTheme.headlineMedium,
                ),
                const SizedBox(height: 12),
                YaruSearchField(
                  controller: search,
                  focusNode: widget.focus,
                  hintText: 'Search packages and runtimes',
                  clearIconSemanticLabel: 'Clear search',
                  onChanged: (_) {
                    request++;
                    debounce?.cancel();
                    debounce = Timer(const Duration(milliseconds: 150), _load);
                  },
                  onClear: () {
                    debounce?.cancel();
                    unawaited(_load());
                  },
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    for (final (value, label) in const [
                      ('all', 'All packages'),
                      ('installed', 'Installed'),
                      ('available', 'Available'),
                      ('updates', 'Updates'),
                    ])
                      ChoiceChip(
                        selected: view == value,
                        label: Text(label),
                        showCheckmark: false,
                        side: MediaQuery.highContrastOf(context)
                            ? null
                            : BorderSide.none,
                        backgroundColor: theme.storeSurface,
                        selectedColor: theme.colorScheme.secondaryContainer,
                        labelStyle: TextStyle(
                          color: view == value
                              ? theme.colorScheme.onSecondaryContainer
                              : theme.colorScheme.onSurface,
                        ),
                        onSelected: (_) {
                          debounce?.cancel();
                          setState(() => view = value);
                          unawaited(_load());
                          if (value == 'updates') {
                            unawaited(catalog.checkUpdatesIfDue());
                          } else if (value == 'available') {
                            _loadAvailability();
                          }
                        },
                      ),
                    if (repo.isEmpty)
                      DropdownButton<String>(
                        value: source,
                        items: [
                          for (final (value, label) in const [
                            ('all', 'All sources'),
                            ('system', 'System packages'),
                            ('flatpak', 'Flatpak runtimes'),
                          ])
                            DropdownMenuItem(value: value, child: Text(label)),
                        ],
                        onChanged: (value) {
                          if (value == null) return;
                          debounce?.cancel();
                          setState(() => source = value);
                          unawaited(_load());
                          if (view == 'available') _loadAvailability();
                        },
                      ),
                  ],
                ),
              ],
            ),
          ),
          if (loading || catalog.busy)
            const YaruLinearProgressIndicator(strokeWidth: 2),
          if (error != null || catalog.error != null)
            ListTile(
              title: Text(error ?? 'The local package catalog is unavailable.'),
              trailing: TextButton(
                onPressed: _load,
                child: const Text('Retry'),
              ),
            ),
          if (packageKitSearch && !validPackageName)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Text(
                'Enter at least three characters from a package name to search PackageKit.',
              ),
            )
          else if (packageKitSearch &&
              !catalog.busy &&
              availabilityWarning?.isNotEmpty == true)
            Padding(
              padding: const EdgeInsets.all(24),
              child: Text(availabilityWarning!),
            )
          else if (view == 'available' &&
              catalog.usesDnf5 &&
              source != 'flatpak' &&
              systemHealth?['available'] == null &&
              !catalog.busy)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Text('Refresh repositories to index available RPMs.'),
            )
          else if (rows.isEmpty &&
              !loading &&
              !catalog.busy &&
              error == null &&
              catalog.error == null)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Text('No packages match the current filters.'),
            ),
          Expanded(
            child: ListView.builder(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
              itemCount: rows.length + (more ? 1 : 0),
              itemBuilder: (context, index) => index == rows.length
                  ? Center(
                      child: TextButton(
                        onPressed: loading ? null : () => _load(append: true),
                        child: const Text('Load more packages'),
                      ),
                    )
                  : PackageTile(
                      catalog: catalog,
                      row: rows[index],
                      linkRepository: repo.isEmpty,
                    ),
            ),
          ),
        ],
      ),
    );
  }
}

String packageLocation(RecordMap row) {
  if (row['provider'] == 'system') return row['origin'] as String? ?? '';
  final scope = row['scope'] as String;
  return [
    scope == 'user'
        ? 'Current user'
        : 'System installation ${scope.split(':').last}',
    row['origin'],
  ].where((value) => value is String && value.isNotEmpty).join(' · ');
}

class PackageTile extends StatelessWidget {
  const PackageTile({
    required this.catalog,
    required this.row,
    this.linkRepository = true,
    super.key,
  });

  final Catalog catalog;
  final RecordMap row;
  final bool linkRepository;

  @override
  Widget build(BuildContext context) => ListTile(
    leading: Icon(
      row['provider'] == 'flatpak'
          ? YaruIcons.package_flatpak
          : YaruIcons.package,
    ),
    title: Text(row['name'] as String),
    subtitle: Text(
      [
        row['version'],
        row['arch'],
        row['branch'],
        packageLocation(row),
        if (row['stale'] == true) 'Cached',
        if (row['update'] != null) 'Update available',
        if (row['installed'] == true) 'Installed',
      ].where((value) => value is String && value.isNotEmpty).join(' · '),
    ),
    trailing: const Icon(Icons.chevron_right),
    onTap: () => Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (_) => _PackageDetails(
          catalog: catalog,
          initial: row,
          linkRepository: linkRepository,
        ),
      ),
    ),
  );
}

class _PackageDetails extends StatefulWidget {
  const _PackageDetails({
    required this.catalog,
    required this.initial,
    required this.linkRepository,
  });

  final Catalog catalog;
  final RecordMap initial;
  final bool linkRepository;

  @override
  State<_PackageDetails> createState() => _PackageDetailsState();
}

class _PackageDetailsState extends State<_PackageDetails> {
  late RecordMap row = widget.initial;
  bool preparing = false, current = true;
  String? message;
  int revision = -1;

  Catalog get catalog => widget.catalog;

  @override
  void initState() {
    super.initState();
    catalog.addListener(_changed);
    _changed();
  }

  @override
  void dispose() {
    catalog.removeListener(_changed);
    super.dispose();
  }

  void _changed() {
    if (catalog.ready && revision != catalog.revision) {
      revision = catalog.revision;
      unawaited(_load(revision));
    }
    setState(() {});
  }

  Future<void> _load(int checkedRevision) async {
    try {
      final reply = await catalog.send('package_details', {
        'package': row['id'],
      });
      if (!mounted || checkedRevision != revision) return;
      setState(() {
        row = (reply['variants'] as List).cast<RecordMap>().single;
        current = true;
      });
    } catch (_) {
      if (mounted && checkedRevision == revision)
        setState(() => current = false);
    }
  }

  Future<void> _review(String action) async {
    String? ticket;
    setState(() {
      preparing = true;
      message = null;
    });
    try {
      final response = await catalog.send('plan_transaction', {
        'app': row['id'],
        'variant': row['variant'],
        'action': action,
      });
      ticket = response['ticket'] as String?;
      if (!mounted) return;
      final plan = TransactionPlan(response);
      final applied = await Navigator.of(context, rootNavigator: true)
          .push<bool>(
            MaterialPageRoute(
              builder: (_) => TransactionReview(plan: plan, catalog: catalog),
            ),
          );
      ticket = null;
      if (mounted && applied == true) {
        setState(() {
          current = false;
          message = 'Package change verified.';
        });
      }
    } catch (error) {
      if (mounted) setState(() => message = error.toString());
    } finally {
      if (ticket != null) await catalog.dismissTransaction(ticket);
      if (mounted) setState(() => preparing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final installed = row['installed'];
    final origin = row['origin'] as String? ?? '';
    final system = row['provider'] == 'system';
    final possible =
        current &&
        row['writable'] == true &&
        row['stale'] != true &&
        !preparing &&
        !catalog.busy &&
        !catalog.transactionBusy &&
        catalog.supportsTransactionPlan(row['provider'] as String);
    final update = row['update'] as String?;
    final issue = row['update_issue'] as String? ?? '';
    return YaruDetailPage(
      appBar: YaruWindowTitleBar(
        border: BorderSide.none,
        leading: YaruBackButton(onPressed: () => Navigator.pop(context)),
      ),
      body: ListView(
        padding: const EdgeInsets.all(24),
        children: [
          Text(
            row['name'] as String,
            style: Theme.of(context).textTheme.headlineMedium,
          ),
          Text(system ? 'System package' : 'Flatpak runtime'),
          if (row['summary'] case final String summary when summary.isNotEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: Text(summary),
            ),
          const SizedBox(height: 16),
          ListTile(
            title: const Text('Version'),
            subtitle: SelectableText(row['version'] as String),
          ),
          ListTile(
            title: const Text('Architecture'),
            subtitle: Text(row['arch'] as String),
          ),
          if (packageLocation(row).isNotEmpty)
            ListTile(
              title: const Text('Source'),
              subtitle: Text(packageLocation(row)),
            ),
          ListTile(
            title: const Text('Exact identity'),
            subtitle: SelectableText(row['package_id'] as String),
          ),
          if (row['commit'] case final String commit when commit.isNotEmpty)
            ListTile(
              title: const Text('Commit'),
              subtitle: SelectableText(commit),
            ),
          if (update != null)
            ListTile(
              title: const Text('Available update'),
              subtitle: SelectableText(
                [
                  update,
                  row['update_package_id'],
                ].where((v) => v is String && v.isNotEmpty).join('\n'),
              ),
            ),
          if (row['stale'] == true)
            const Text('Showing cached data. Refresh the source to verify it.'),
          if (!current && message == null)
            const Text('This exact entry is no longer in the catalog.'),
          if (row['writable'] != true)
            const Text('Browsing and update discovery only for this source.'),
          if (issue.isNotEmpty) Text(issue),
          if (message != null)
            Semantics(liveRegion: true, child: Text(message!)),
          const SizedBox(height: 16),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if (installed == false &&
                  row['writable'] == true &&
                  !catalog.readOnly)
                FilledButton(
                  onPressed: possible ? () => _review('install') : null,
                  child: const Text('Review install'),
                ),
              if (installed == true &&
                  update != null &&
                  row['writable'] == true &&
                  !catalog.readOnly)
                FilledButton(
                  onPressed: possible && issue.isEmpty
                      ? () => _review('update')
                      : null,
                  child: const Text('Review update'),
                ),
              if (installed == true &&
                  row['writable'] == true &&
                  !catalog.readOnly)
                FilledButton.tonal(
                  onPressed: possible ? () => _review('remove') : null,
                  child: const Text('Review removal'),
                ),
              if (system &&
                  catalog.usesDnf5 &&
                  origin.isNotEmpty &&
                  widget.linkRepository)
                TextButton(
                  onPressed: () => Navigator.of(context).push<void>(
                    MaterialPageRoute(
                      builder: (_) => RepositoriesPage(
                        catalog: catalog,
                        initialRepo: origin,
                      ),
                    ),
                  ),
                  child: const Text('View repository'),
                ),
            ],
          ),
        ],
      ),
    );
  }
}
