// SPDX-License-Identifier: GPL-3.0-only
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/layout.dart';
import 'package:gofr_app_center/profile.dart';
import 'package:gofr_app_center/store/details.dart';
import 'package:gofr_app_center/store/packages_page.dart';
import 'package:gofr_app_center/store/repositories_page.dart';
import 'package:gofr_app_center/store/store_pages.dart';
import 'package:gofr_app_center/store/store_theme.dart';
import 'package:gofr_app_center/store/transaction_review.dart';
import 'package:gofr_app_center/widgets/app_card.dart';
import 'package:gofr_app_center/widgets/category_banner.dart';
import 'package:gofr_app_center/widgets/app_title.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class CatalogPage extends StatefulWidget {
  const CatalogPage({
    required this.catalog,
    required this.profile,
    required this.section,
    this.initialQuery = '',
    super.key,
  });
  final Catalog catalog;
  final Profile profile;
  final int section;
  final String initialQuery;

  @override
  State<CatalogPage> createState() => CatalogPageState();
}

class CatalogPageState extends State<CatalogPage> {
  final focus = FocusNode();
  final scroll = ScrollController();
  late final text = TextEditingController(text: widget.initialQuery);
  final rows = <RecordMap>[];
  List<RecordMap> featured = const [];
  static const choices = ['all', 'system', 'flatpak'];
  Timer? debounce;
  int serial = 0;
  int revision = -1;
  bool more = false;
  bool pending = false;
  bool first = true;
  bool updateCheckQueued = false;
  String source = 'all';
  String? failure;
  bool failedAppend = false;
  String get view => sections[widget.section].view;
  Catalog get catalog => widget.catalog;
  Profile get profile => widget.profile;

  @override
  void initState() {
    super.initState();
    catalog.addListener(_changed);
    scroll.addListener(_next);
    _changed();
  }

  @override
  void dispose() {
    catalog.removeListener(_changed);
    serial++;
    debounce?.cancel();
    scroll.dispose();
    focus.dispose();
    text.dispose();
    super.dispose();
  }

  void _next() {
    if (scroll.hasClients &&
        scroll.position.extentAfter < 650 &&
        !pending &&
        failure == null &&
        more) {
      unawaited(_load(append: true));
    }
  }

  void _changed() {
    if (!mounted) return;
    if (catalog.ready &&
        catalog.revision != revision &&
        !const {'sources', 'packages', 'repositories'}.contains(view)) {
      revision = catalog.revision;
      if (debounce?.isActive != true) unawaited(_load());
    }
    if (view == 'updates' &&
        catalog.ready &&
        !catalog.busy &&
        !updateCheckQueued) {
      updateCheckQueued = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        updateCheckQueued = false;
        if (mounted) unawaited(catalog.checkUpdatesIfDue());
      });
    }
    setState(() {});
  }

  void _typed(String value) {
    if (value.length > 256) {
      final bounded = String.fromCharCodes(value.runes.take(256));
      text.value = TextEditingValue(
        text: bounded,
        selection: TextSelection.collapsed(offset: bounded.length),
      );
    }
    if (debounce?.isActive == true || pending)
      profile.mark('search-superseded');
    debounce?.cancel();
    final ticket = ++serial;
    profile.mark('input', {'ticket': ticket});
    _resetResults();
    setState(() => pending = true);
    debounce = Timer(
      const Duration(milliseconds: 65),
      () => _load(ticket: ticket),
    );
  }

  Future<void> _load({bool append = false, int? ticket}) async {
    if (!catalog.ready || view == 'sources') return;
    final generation = ticket ?? ++serial;
    if (generation != serial) return;
    final offset = append ? rows.length : 0;
    setState(() {
      pending = true;
      failure = null;
    });
    profile.mark('dispatch', {'ticket': generation, 'offset': offset});
    try {
      final page = await catalog.send('search', {
        'text': text.text.trim(),
        'view': view,
        'source': source,
        'offset': offset,
        'limit': 48,
        'feature': view == 'all' && offset == 0 && text.text.trim().isEmpty,
      });
      if (!mounted || generation != serial) {
        profile.mark('stale-dropped', {'ticket': generation});
        return;
      }
      final data = (page['rows'] as List).cast<RecordMap>();
      setState(() {
        if (!append) {
          rows.clear();
          featured = (page['feature'] as List?)?.cast<RecordMap>() ?? const [];
        }
        rows.addAll(data);
        more = page['more'] as bool;
        pending = false;
      });
      profile.afterFrame('results-built', {
        'ticket': generation,
        'count': rows.length,
      });
      if (first && rows.isNotEmpty) {
        first = false;
        profile.afterFrame('first-nonempty-results');
      }
    } catch (error) {
      if (!mounted || generation != serial) return;
      setState(() {
        failure = error.toString();
        failedAppend = append;
        pending = false;
      });
    }
  }

  void _resetResults() {
    rows.clear();
    featured = const [];
    more = false;
    failure = null;
    if (scroll.hasClients && scroll.offset != 0) scroll.jumpTo(0);
  }

  void _filter(String value) {
    if (source == value) return;
    debounce?.cancel();
    setState(() {
      source = value;
      _resetResults();
    });
    unawaited(_load());
  }

  RecordMap? _sourceStatus(String provider) =>
      catalog.sources.where((row) => row['provider'] == provider).firstOrNull;

  Iterable<String> get _visibleProviders =>
      source == 'all' ? const ['system', 'flatpak'] : [source];

  bool get _upToDate =>
      !catalog.checkingUpdates &&
      _visibleProviders.every((provider) {
        final status = _sourceStatus(provider);
        return status?['update_state'] == 'complete' &&
            status?['app_updates'] == 0 &&
            status?['other_updates'] == 0;
      });

  Future<void> _open(RecordMap row) async {
    profile.mark('details-request');
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (context) => AppDetails(
          catalog: catalog,
          profile: profile,
          id: row['id'] as String,
          preferred: source,
          view: view,
        ),
      ),
    );
  }

  void focusSearch() {
    if (view == 'sources' || view == 'repositories') return;
    if (view == 'packages') {
      focus.requestFocus();
      return;
    }
    if (scroll.hasClients && scroll.offset != 0) scroll.jumpTo(0);
    final inner = focus.descendants
        .where((node) => node.canRequestFocus)
        .firstOrNull;
    (inner ?? focus).requestFocus();
    text.selection = TextSelection(
      baseOffset: 0,
      extentOffset: text.text.length,
    );
  }

  @override
  Widget build(BuildContext context) {
    if (view == 'packages') {
      return PackagesPage(
        catalog: catalog,
        initialQuery: widget.initialQuery,
        focus: focus,
      );
    }
    if (view == 'repositories') return RepositoriesPage(catalog: catalog);
    final sources = view == 'sources';
    final discover = view == 'all';
    final updates = view == 'updates';
    final label = sections[widget.section].label;
    final loading =
        catalog.error == null && (!catalog.ready || pending || catalog.busy);
    final hasWarnings = _visibleProviders.any(
      (provider) =>
          (_sourceStatus(provider)?['warning'] as String?)?.isNotEmpty == true,
    );
    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.escape): () {
          if (sources || text.text.isEmpty) return;
          text.clear();
          _typed('');
        },
      },
      child: YaruDetailPage(
        appBar: YaruWindowTitleBar(
          border: BorderSide.none,
          actions: [
            if (!updates)
              YaruIconButton(
                onPressed: _canRefresh ? () => catalog.refresh() : null,
                icon: const Icon(YaruIcons.refresh, size: 18),
                tooltip: 'Refresh the local catalog',
              ),
          ],
        ),
        body: sources
            ? _Sources(catalog)
            : LayoutBuilder(
                builder: (context, constraints) {
                  final columns = discover && constraints.maxWidth >= 720
                      ? 2
                      : 1;
                  return Column(
                    children: [
                      if (loading)
                        const YaruLinearProgressIndicator(strokeWidth: 2)
                      else
                        const SizedBox(height: 2),
                      Expanded(
                        child: NotificationListener<ScrollNotification>(
                          onNotification: (event) {
                            if (event is ScrollStartNotification) {
                              profile.mark('scroll-start');
                            }
                            if (event is ScrollEndNotification) {
                              profile.mark('scroll-end');
                            }
                            return false;
                          },
                          child: CustomScrollView(
                            key: const ValueKey('app-grid'),
                            controller: scroll,
                            slivers: [
                              SliverPadding(
                                padding: const EdgeInsets.fromLTRB(
                                  24,
                                  20,
                                  24,
                                  16,
                                ),
                                sliver: SliverToBoxAdapter(
                                  child: _toolbar(context, label, updates),
                                ),
                              ),
                              if (!updates && hasWarnings)
                                const SliverPadding(
                                  padding: EdgeInsets.fromLTRB(24, 0, 24, 12),
                                  sliver: SliverToBoxAdapter(
                                    child: Text(
                                      'Some sources are incomplete. See Sources for details.',
                                    ),
                                  ),
                                ),
                              if (catalog.error case final String error)
                                SliverToBoxAdapter(
                                  child: _CatalogNotice(
                                    message: 'The local catalog is unavailable. Reopen Strata Software to reconnect.',
                                    detail: error,
                                  ),
                                )
                              else if (!failedAppend && failure != null)
                                SliverToBoxAdapter(
                                  child: _CatalogNotice(
                                    message: 'Could not load apps.',
                                    detail: failure,
                                    onRetry: () => _load(),
                                  ),
                                ),
                              if (discover &&
                                  featured.isNotEmpty &&
                                  text.text.trim().isEmpty)
                                SliverPadding(
                                  padding: const EdgeInsets.fromLTRB(
                                    24,
                                    0,
                                    24,
                                    16,
                                  ),
                                  sliver: SliverToBoxAdapter(
                                    child: CategoryBanner(
                                      items: featured,
                                      onOpen: _open,
                                      onBrowse: () {
                                        text.text = 'graphics';
                                        _typed('graphics');
                                      },
                                    ),
                                  ),
                                ),
                              if (rows.isNotEmpty)
                                SliverPadding(
                                  padding: const EdgeInsets.fromLTRB(
                                    24,
                                    0,
                                    24,
                                    24,
                                  ),
                                  sliver: SliverList.builder(
                                    itemCount:
                                        (rows.length + columns - 1) ~/ columns,
                                    itemBuilder: (context, index) {
                                      final first = index * columns;
                                      if (!discover) {
                                        final row = rows[first];
                                        return _ManagementRow(
                                          key: ValueKey(row['id']),
                                          row: row,
                                          subtitle: source == 'all'
                                              ? row['summary'] as String
                                              : catalog.sourceName(source),
                                          onOpen: () => _open(row),
                                        );
                                      }
                                      return Padding(
                                        padding: const EdgeInsets.only(
                                          bottom: 10,
                                        ),
                                        child: Row(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.start,
                                          children: [
                                            for (
                                              var column = 0;
                                              column < columns;
                                              column++
                                            ) ...[
                                              if (column > 0)
                                                const SizedBox(width: 10),
                                              Expanded(
                                                child:
                                                    first + column < rows.length
                                                    ? _card(
                                                        rows[first + column],
                                                      )
                                                    : const SizedBox.shrink(),
                                              ),
                                            ],
                                          ],
                                        ),
                                      );
                                    },
                                  ),
                                )
                              else if (failure == null && catalog.error == null)
                                SliverToBoxAdapter(
                                  child: _CatalogNotice(
                                    message: _emptyMessage(
                                      loading,
                                      updates,
                                      discover,
                                    ),
                                  ),
                                ),
                              if (updates && catalog.ready)
                                SliverPadding(
                                  padding: const EdgeInsets.fromLTRB(
                                    24,
                                    0,
                                    24,
                                    20,
                                  ),
                                  sliver: SliverToBoxAdapter(
                                    child: _OtherPackages(
                                      key: ValueKey((
                                        'other-packages',
                                        catalog.revision,
                                        source,
                                      )),
                                      catalog: catalog,
                                      source: source,
                                    ),
                                  ),
                                ),
                              if (failedAppend &&
                                  failure != null &&
                                  catalog.error == null)
                                SliverToBoxAdapter(
                                  child: _CatalogNotice(
                                    message: 'Could not load more apps.',
                                    detail: failure,
                                    onRetry: () => _load(append: true),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                    ],
                  );
                },
              ),
      ),
    );
  }

  bool get _canRefresh =>
      catalog.ready && !catalog.busy && !catalog.transactionBusy;

  String _emptyMessage(bool loading, bool updates, bool discover) {
    if (loading) return 'Reading the local catalog…';
    if (text.text.trim().isNotEmpty) return 'No apps match this search.';
    if (!updates) {
      return discover
          ? 'No apps are available from these sources.'
          : 'No installed apps are listed for these sources.';
    }
    return _upToDate
        ? 'Up to date'
        : 'No app updates listed for these sources.';
  }

  bool _planningUpdates = false;
  String? _updatePlanError;

  bool get _canUpdateAll =>
      _canRefresh &&
      !_planningUpdates &&
      catalog.sources.any(
        (status) =>
            catalog.supportsTransactionPlan(status['provider'] as String) &&
            ((status['package_actions'] as int? ?? 0) > 0 ||
                status['update_state'] == 'complete' &&
                    (status['app_updates'] as int? ?? 0) > 0),
      );

  Future<void> _reviewUpdates() async {
    if (!_canUpdateAll) return;
    setState(() {
      _planningUpdates = true;
      _updatePlanError = null;
    });
    String? ticket;
    try {
      final result = await catalog.send('plan_updates');
      ticket = result['ticket'] as String?;
      if (!mounted) return;
      final plan = TransactionPlan(result);
      if (plan.ticket == null) {
        throw const CatalogRequestError(
          'The software updates could not be reviewed.',
        );
      }
      await Navigator.of(context, rootNavigator: true).push<bool>(
        MaterialPageRoute(
          builder: (_) => TransactionReview(plan: plan, catalog: catalog),
        ),
      );
      ticket = null;
    } catch (error) {
      if (mounted) setState(() => _updatePlanError = error.toString());
    } finally {
      if (ticket != null) await catalog.dismissTransaction(ticket);
      if (mounted) setState(() => _planningUpdates = false);
    }
  }

  Widget _toolbar(BuildContext context, String label, bool updates) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(
              child: Semantics(
                header: true,
                child: Text(
                  label,
                  style: theme.textTheme.headlineMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ),
            if (updates)
              IconButton(
                tooltip: 'Check for updates',
                onPressed: _canRefresh
                    ? () => catalog.refresh(updates: true)
                    : null,
                icon: const Icon(YaruIcons.refresh),
              ),
          ],
        ),
        const SizedBox(height: 12),
        ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 480),
          child: YaruSearchField(
            key: const ValueKey('catalog-search'),
            autofocus: false,
            height: MediaQuery.textScalerOf(context).scale(16) + 30,
            style: MediaQuery.highContrastOf(context)
                ? YaruSearchFieldStyle.outlined
                : YaruSearchFieldStyle.filled,
            fillColor: theme.storeSurface,
            clearIconSemanticLabel: 'Clear search',
            controller: text,
            focusNode: focus,
            onChanged: _typed,
            hintText: 'Search apps, packages, and categories',
            onClear: () {
              if (text.text.isNotEmpty) _typed('');
            },
            onSubmitted: (_) {
              debounce?.cancel();
              unawaited(_load());
            },
          ),
        ),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final choice in choices)
              ChoiceChip(
                label: Text(
                  choice == 'all' ? 'All sources' : catalog.sourceName(choice),
                ),
                selected: source == choice,
                showCheckmark: false,
                side: MediaQuery.highContrastOf(context)
                    ? null
                    : BorderSide.none,
                backgroundColor: theme.storeSurface,
                selectedColor: theme.colorScheme.secondaryContainer,
                labelStyle: TextStyle(
                  color: source == choice
                      ? theme.colorScheme.onSecondaryContainer
                      : theme.colorScheme.onSurface,
                ),
                onSelected: (_) => _filter(choice),
              ),
          ],
        ),
        if (updates) ...[
          const SizedBox(height: 16),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if (!catalog.readOnly)
                FilledButton(
                  onPressed: _canUpdateAll ? _reviewUpdates : null,
                  child: Text(
                    _planningUpdates ? 'Preparing updates…' : 'Update All',
                  ),
                ),
              if (source != 'flatpak')
                FilledButton.tonal(
                  onPressed: _canRefresh && catalog.canRefreshRepositories
                      ? catalog.refreshRepositories
                      : null,
                  child: Text(
                    catalog.refreshingRepositories
                        ? 'Refreshing repositories…'
                        : 'Refresh repositories',
                  ),
                ),
            ],
          ),
          if (_updatePlanError case final String error)
            Semantics(liveRegion: true, child: Text(error)),
          if (source != 'flatpak')
            _HealthLine(
              label: 'Repository refresh',
              health:
                  (_sourceStatus('system')?['health']
                          as RecordMap?)?['repositories']
                      as RecordMap?,
            ),
          for (final receipt in catalog.receipts)
            if (receipt['provider'] != 'repositories' &&
                (source == 'all' || source == receipt['provider']))
              _OperationReceipt(catalog: catalog, receipt: receipt),
          for (final provider in _visibleProviders)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: _ProviderUpdates(
                name: provider == 'system' ? catalog.rpmBackendName : 'Flatpak',
                status: _sourceStatus(provider),
                checking:
                    catalog.checkingUpdates &&
                    (!catalog.refreshingRepositories || provider == 'system'),
                flatpak: provider == 'flatpak',
              ),
            ),
        ],
      ],
    );
  }

  String _sourceLabels(RecordMap row) => (row['sources'] as List)
      .cast<String>()
      .map(catalog.sourceName)
      .join('  ·  ');

  Widget _card(RecordMap row) => AppCard(
    key: ValueKey(row['id']),
    title: AppTitle(title: row['name'] as String, showPublisher: false),
    summary: row['summary'] as String,
    iconWidget: AppIcon(row),
    footer: Wrap(
      spacing: 10,
      runSpacing: 4,
      children: [
        Text(_sourceLabels(row)),
        if (row['update'] == true)
          const Text('Update available')
        else if (row['installed'] == true)
          const Text('Installed'),
      ],
    ),
    onTap: () => _open(row),
  );
}

class _CatalogNotice extends StatelessWidget {
  const _CatalogNotice({required this.message, this.detail, this.onRetry});

  final String message;
  final String? detail;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.fromLTRB(24, 12, 24, 24),
    child: Semantics(
      liveRegion: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(message, style: Theme.of(context).textTheme.titleMedium),
          if (detail case final String text) Text(text),
          if (onRetry != null)
            TextButton(onPressed: onRetry, child: const Text('Retry')),
        ],
      ),
    ),
  );
}

class _ProviderUpdates extends StatelessWidget {
  const _ProviderUpdates({
    required this.name,
    required this.status,
    required this.checking,
    required this.flatpak,
  });

  final String name;
  final RecordMap? status;
  final bool checking;
  final bool flatpak;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final state = status?['update_state'];
    final apps = status?['app_updates'] as int?;
    final other = status?['other_updates'] as int?;
    final unit = flatpak ? 'runtime' : 'other package';
    final counts = [
      if (apps != null) '$apps app${apps == 1 ? '' : 's'}',
      if (other != null) '$other $unit${other == 1 ? '' : 's'}',
    ].join(', ');
    final message = checking
        ? '$name: Checking for updates…'
        : switch (state) {
            'complete' => '$name: $counts',
            'partial' =>
              '$name: Incomplete check${counts.isEmpty ? '' : ' · $counts'}',
            'unavailable' =>
              '$name updates unavailable. Cached results may be shown.',
            'busy' => '$name is busy with another package operation.',
            'unsupported' => '$name does not support update discovery.',
            _ => '$name: Updates haven’t been checked.',
          };
    return Semantics(
      liveRegion: true,
      child: Text(message, style: theme.textTheme.bodySmall),
    );
  }
}

class _ManagementRow extends StatelessWidget {
  const _ManagementRow({
    required this.row,
    required this.subtitle,
    required this.onOpen,
    super.key,
  });

  final RecordMap row;
  final String subtitle;
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      children: [
        ListTile(
          contentPadding: const EdgeInsets.symmetric(
            horizontal: 12,
            vertical: 4,
          ),
          leading: SizedBox.square(
            dimension: 36,
            child: FittedBox(child: AppIcon(row)),
          ),
          title: Text(
            row['name'] as String,
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w600,
            ),
          ),
          subtitle: subtitle.isEmpty ? null : Text(subtitle),
          trailing: const Icon(Icons.chevron_right),
          onTap: onOpen,
        ),
        const Divider(height: 1),
      ],
    );
  }
}

class AppIcon extends StatelessWidget {
  const AppIcon(this.row, {super.key});
  final RecordMap row;

  @override
  Widget build(BuildContext context) {
    final path = row['icon'] as String;
    final name = row['name'] as String;
    final c = Theme.of(context).colorScheme;
    final fallback = Container(
      width: kIconSize,
      height: kIconSize,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: c.primaryContainer,
        borderRadius: BorderRadius.circular(14),
      ),
      child: Text(
        name.isNotEmpty ? name.characters.first.toUpperCase() : '?',
        style: Theme.of(context).textTheme.headlineSmall
            ?.copyWith(color: c.onPrimaryContainer),
      ),
    );
    return path.isEmpty
        ? fallback
        : Image.file(
            File(path),
            width: kIconSize,
            height: kIconSize,
            cacheWidth: 112,
            frameBuilder: (_, child, frame, _) =>
                frame == null ? fallback : child,
            errorBuilder: (_, object, trace) => fallback,
          );
  }
}

class _OtherPackages extends StatefulWidget {
  const _OtherPackages({
    required this.catalog,
    required this.source,
    super.key,
  });
  final Catalog catalog;
  final String source;

  @override
  State<_OtherPackages> createState() => _OtherPackagesState();
}

class _OtherPackagesState extends State<_OtherPackages> {
  final rows = <RecordMap>[];
  bool more = true;
  bool loading = false;
  String? error;
  String? generation;

  Future<void> _load() async {
    if (loading || !more) return;
    setState(() {
      loading = true;
      error = null;
    });
    try {
      final result = await widget.catalog.send('packages', {
        'view': 'updates',
        'source': widget.source,
        'additional': true,
        'offset': rows.length,
        'limit': 48,
        if (generation != null) 'generation': generation,
      });
      if (!mounted) return;
      setState(() {
        if (result['reset'] == true) rows.clear();
        generation = result['generation'] as String?;
        rows.addAll((result['rows'] as List).cast<RecordMap>());
        more = result['more'] == true;
      });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

  @override
  Widget build(BuildContext context) => ExpansionTile(
    title: const Text('Package and runtime updates'),
    onExpansionChanged: (expanded) {
      if (expanded && rows.isEmpty) unawaited(_load());
    },
    children: [
      for (final row in rows) PackageTile(catalog: widget.catalog, row: row),
      if (loading) const LinearProgressIndicator(),
      if (error != null) Text(error!),
      if (more && !loading)
        TextButton(
          onPressed: _load,
          child: Text(error == null ? 'Load more packages' : 'Retry'),
        ),
      if (!more && rows.isEmpty)
        const Text('No additional package or runtime updates listed.'),
    ],
  );
}

class _HealthLine extends StatelessWidget {
  const _HealthLine({required this.label, required this.health});
  final String label;
  final RecordMap? health;

  @override
  Widget build(BuildContext context) {
    final state = switch (health?['state']) {
      'complete' => 'Current',
      'partial' => 'Incomplete',
      'busy' => 'Provider busy',
      'unsupported' => 'Unsupported',
      'unavailable' => 'Unavailable',
      _ => 'Not checked',
    };
    final synced = health?['synced'] as int?;
    final warning = health?['warning'] as String? ?? '';
    return Text(
      [
        '$label · $state',
        if (synced != null)
          'Last successful read: ${_localDate(context, synced)}',
        if (warning.isNotEmpty) warning,
      ].join(' · '),
    );
  }
}

String _localDate(BuildContext context, int seconds) {
  final value = DateTime.fromMillisecondsSinceEpoch(seconds * 1000);
  final localizations = MaterialLocalizations.of(context);
  return '${localizations.formatCompactDate(value)} '
      '${localizations.formatTimeOfDay(TimeOfDay.fromDateTime(value))}';
}

class _OperationReceipt extends StatelessWidget {
  const _OperationReceipt({required this.catalog, required this.receipt});
  final Catalog catalog;
  final RecordMap receipt;

  @override
  Widget build(BuildContext context) {
    final provider = receipt['provider'] as String;
    final verified = receipt['state'] == 'verified';
    final message = switch (receipt['recheck']) {
      'matches-reviewed-targets' =>
        'Current installed packages match the reviewed targets.',
      'differs-from-reviewed-targets' =>
        'Current installed packages differ from the reviewed targets.',
      'unavailable' => 'The current installed state could not be verified.',
      _ =>
        verified
            ? 'Applied changes verified.'
            : 'Completion could not be verified.',
    };
    return ListTile(
      title: Text(
        '${catalog.sourceName(provider)} · ${receipt['application']}',
      ),
      subtitle: Text(message),
      trailing: verified
          ? null
          : TextButton(
              onPressed:
                  catalog.ready && !catalog.busy && !catalog.transactionBusy
                  ? () => catalog.recheckOperation(provider)
                  : null,
              child: const Text('Recheck installed state'),
            ),
    );
  }
}

class _Sources extends StatelessWidget {
  const _Sources(this.catalog);
  final Catalog catalog;
  @override
  Widget build(BuildContext context) => ListView(
    padding: const EdgeInsets.all(28),
    children: [
      Semantics(
        header: true,
        child: Text(
          'Software sources',
          style: Theme.of(context).textTheme.headlineMedium,
        ),
      ),
      if (catalog.error case final String error) ...[
        const SizedBox(height: 12),
        Text(error),
      ],
      const SizedBox(height: 20),
      if (catalog.busy) const YaruLinearProgressIndicator(strokeWidth: 2),
      YaruTileList(
        children: [
          for (final source in catalog.sources)
            YaruListTile.square(
              contentPadding: const EdgeInsets.all(16),
              leading: Icon(
                source['provider'] == 'flatpak'
                    ? YaruIcons.package_flatpak
                    : YaruIcons.package,
              ),
              title: Text(
                [
                  catalog.sourceName(source['provider'] as String),
                  source['backend'] as String,
                ].where((s) => s.isNotEmpty).join('  ·  '),
              ),
              subtitle: Text(
                [
                  if (source['synced'] != null)
                    'Last read: ' +
                        DateTime.fromMillisecondsSinceEpoch(
                          (source['synced'] as int) * 1000,
                        ).toLocal().toString(),
                  if (source['warning'] != '') source['warning'] as String,
                  if (source['update_warning'] case final String warning
                      when warning.isNotEmpty && warning != source['warning'])
                    warning,
                ].join('\n'),
              ),
            ),
        ],
      ),
      for (final source in catalog.sources)
        if (source['health'] case final RecordMap health
            when health.isNotEmpty) ...[
          const SizedBox(height: 16),
          _HealthLine(
            label: 'AppStream metadata',
            health: health['metadata'] as RecordMap?,
          ),
          _HealthLine(
            label: 'Installed inventory',
            health: health['inventory'] as RecordMap?,
          ),
          _HealthLine(
            label: 'Update candidates',
            health: health['updates'] as RecordMap?,
          ),
          _HealthLine(
            label: 'Repository refresh',
            health:
                (health['repositories'] ?? health['repository_capability'])
                    as RecordMap?,
          ),
        ],
      for (final receipt in catalog.receipts)
        if (receipt['provider'] != 'repositories')
          _OperationReceipt(catalog: catalog, receipt: receipt),
      const SizedBox(height: 24),
      if (catalog.transactionWarning case final String warning) Text(warning),
      Text(
        catalog.readOnly
            ? 'Read-only launch. No package changes can be applied.'
            : catalog.transactionProviders.isEmpty
            ? 'No package operation providers are available. You can still browse the catalog.'
            : 'Installed software only changes after you review and confirm a supported package action.',
      ),
    ],
  );
}
