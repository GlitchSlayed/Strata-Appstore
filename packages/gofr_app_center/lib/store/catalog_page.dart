// SPDX-License-Identifier: GPL-3.0-only
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/layout.dart';
import 'package:gofr_app_center/profile.dart';
import 'package:gofr_app_center/store/details.dart';
import 'package:gofr_app_center/store/store_pages.dart';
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
  State<CatalogPage> createState() => _CatalogPageState();
}

class _CatalogPageState extends State<CatalogPage> {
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
        more) {
      unawaited(_load(append: true));
    }
  }

  void _changed() {
    if (!mounted) return;
    if (catalog.ready && catalog.revision != revision && view != 'sources') {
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
    setState(() {
      pending = true;
    });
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
    final previousExtent = scroll.hasClients ? scroll.offset : 0.0;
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
      if (!append && previousExtent > 0 && scroll.hasClients) scroll.jumpTo(0);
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
        pending = false;
      });
    }
  }

  String _updateStatus() {
    if (catalog.checkingUpdates)
      return 'Checking ${catalog.rpmBackendName} and Flatpak for updates…';
    final labels = <String>[];
    for (final provider in ['system', 'flatpak']) {
      if (source != 'all' && source != provider) continue;
      final status = catalog.sources
          .where((row) => row['provider'] == provider)
          .firstOrNull;
      final name = provider == 'system' ? catalog.rpmBackendName : 'Flatpak';
      final state = status?['update_state'];
      if (state == 'unavailable') {
        labels.add(
          provider == 'system'
              ? '$name updates unavailable; cached RPM results may be shown'
              : 'Flatpak updates unavailable',
        );
      } else if (state == 'complete' || state == 'partial') {
        final apps = status?['app_updates'] as int? ?? 0;
        final other = status?['other_updates'] as int? ?? 0;
        final kind = provider == 'flatpak' ? 'runtime' : 'other package';
        final warning = state == 'partial' ? ' (incomplete results)' : '';
        labels.add('$name: $apps app, $other $kind$warning');
      } else {
        labels.add('$name not checked yet');
      }
    }
    return labels.join('  ·  ');
  }

  void _filter(String value) {
    debounce?.cancel();
    setState(() => source = value);
    unawaited(_load());
  }

  Future<void> _open(RecordMap row) async {
    profile.mark('details-request');
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (context) => AppDetails(
          catalog: catalog,
          profile: profile,
          id: row['id'] as String,
          preferred: source,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final sources = view == 'sources';
    final problem = catalog.error ?? failure;
    final loading = !catalog.ready || pending || catalog.busy;
    final warnings = catalog.sources
        .where((s) => (s['warning'] as String).isNotEmpty)
        .length;
    final updateView = view == 'updates';
    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.keyF, control: true): () {
          if (!sources) {
            final inner = focus.descendants
                .where((n) => n.canRequestFocus)
                .firstOrNull;
            (inner ?? focus).requestFocus();
            text.selection = TextSelection(
              baseOffset: 0,
              extentOffset: text.text.length,
            );
          }
        },
        const SingleActivator(LogicalKeyboardKey.escape): () {
          if (!sources && text.text.isNotEmpty) {
            text.clear();
            _typed('');
          }
        },
      },
      child: YaruDetailPage(
        appBar: YaruWindowTitleBar(
          border: BorderSide.none,
          title: sources
              ? const Text('Software sources')
              : SizedBox(
                  width: kSearchBarWidth,
                  child: YaruSearchField(
                    key: const ValueKey('catalog-search'),
                    autofocus: false,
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
          actions: [
            YaruIconButton(
              onPressed:
                  !catalog.ready || catalog.busy || catalog.transactionBusy
                  ? null
                  : () => catalog.refresh(updates: true),
              icon: const Icon(YaruIcons.refresh, size: 18),
              tooltip:
                  'Check ${catalog.rpmBackendName} and configured Flatpak sources for updates',
            ),
          ],
        ),
        body: problem != null
            ? Center(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Text(problem),
                ),
              )
            : sources
            ? _Sources(catalog)
            : Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (loading)
                    const YaruLinearProgressIndicator(strokeWidth: 2)
                  else
                    const SizedBox(height: 2),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(28, 20, 28, 12),
                    child: Wrap(
                      alignment: WrapAlignment.spaceBetween,
                      runSpacing: 12,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Text(
                          sections[widget.section].label,
                          style: Theme.of(context).textTheme.headlineSmall
                              ?.copyWith(fontWeight: FontWeight.w600),
                        ),
                        SizedBox(
                          width: 352,
                          child: DefaultTabController(
                            length: choices.length,
                            initialIndex: choices.indexOf(source),
                            child: YaruTabBar(
                              onTap: (index) => _filter(choices[index]),
                              tabs: [
                                for (final choice in choices)
                                  YaruTab(
                                    label: choice == 'all'
                                        ? 'All sources'
                                        : catalog.sourceName(choice),
                                  ),
                              ],
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  if (warnings > 0 || updateView)
                    Padding(
                      padding: const EdgeInsets.fromLTRB(28, 0, 28, 12),
                      child: Text(
                        updateView ? _updateStatus() : 'Some sources are incomplete. See Sources for details.',
                        style: Theme.of(context).textTheme.bodySmall,
                      ),
                    ),
                  Expanded(
                    child: rows.isEmpty
                        ? Center(
                            child: Text(
                              loading
                                  ? 'Reading the local catalog…'
                                  : text.text.isNotEmpty
                                  ? 'No apps match this search.'
                                  : updateView
                                  ? 'No app updates reported by the available sources.'
                                  : 'No apps in this view. Check Sources for availability.',
                            ),
                          )
                        : ResponsiveLayoutBuilder(
                            builder: (context) {
                              final layout = ResponsiveLayout.of(context);
                              return NotificationListener<ScrollNotification>(
                                onNotification: (event) {
                                  if (event is ScrollStartNotification)
                                    profile.mark('scroll-start');
                                  if (event is ScrollEndNotification)
                                    profile.mark('scroll-end');
                                  return false;
                                },
                                child: CustomScrollView(
                                  key: const ValueKey('app-grid'),
                                  controller: scroll,
                                  slivers: [
                                    if (featured.isNotEmpty &&
                                        text.text.trim().isEmpty)
                                      SliverToBoxAdapter(
                                        child: Padding(
                                          padding: const EdgeInsets.fromLTRB(
                                            28,
                                            4,
                                            28,
                                            14,
                                          ),
                                          child: CategoryBanner(
                                            items: featured,
                                            onOpen: _open,
                                            slogan: 'Graphics & design',
                                            height:
                                                172 *
                                                MediaQuery.textScalerOf(context)
                                                    .scale(1)
                                                    .clamp(1.0, 2.0),
                                            buttonLabel: 'Explore graphics',
                                            onPressed: () {
                                              text.text = 'graphics';
                                              _typed('graphics');
                                            },
                                          ),
                                        ),
                                      ),
                                    SliverPadding(
                                      padding: const EdgeInsets.fromLTRB(
                                        24,
                                        4,
                                        24,
                                        24,
                                      ),
                                      sliver: SliverGrid.builder(
                                        gridDelegate:
                                            SliverGridDelegateWithFixedCrossAxisCount(
                                              crossAxisCount:
                                                  layout.cardColumnCount,
                                              mainAxisExtent:
                                                  layout.cardSize.height *
                                                  MediaQuery.textScalerOf(
                                                    context,
                                                  ).scale(1).clamp(1.0, 2.0),
                                              crossAxisSpacing: kSpacingSmall,
                                              mainAxisSpacing: kSpacingSmall,
                                            ),
                                        itemCount: rows.length,
                                        itemBuilder: (context, i) {
                                          final row = rows[i];
                                          final labels =
                                              (row['sources'] as List)
                                                  .cast<String>()
                                                  .map(catalog.sourceName)
                                                  .join('  ·  ');
                                          return AppCard(
                                            key: ValueKey(row['id']),
                                            title: AppTitle(
                                              title: row['name'] as String,
                                              showPublisher: false,
                                            ),
                                            summary: row['summary'] as String,
                                            iconWidget: AppIcon(row),
                                            footer: Row(
                                              children: [
                                                Icon(
                                                  (row['sources'] as List)
                                                              .first ==
                                                          'system'
                                                      ? YaruIcons.package
                                                      : YaruIcons
                                                            .package_flatpak,
                                                  size: 14,
                                                  color: Theme.of(context)
                                                      .hintColor,
                                                ),
                                                const SizedBox(width: 6),
                                                Flexible(
                                                  child: Text(
                                                    labels,
                                                    maxLines: 1,
                                                    overflow:
                                                        TextOverflow.ellipsis,
                                                    style: Theme.of(context)
                                                        .textTheme
                                                        .bodySmall
                                                        ?.copyWith(
                                                          color: Theme.of(
                                                            context,
                                                          ).hintColor,
                                                        ),
                                                  ),
                                                ),
                                                if (row['installed'] == true ||
                                                    row['update'] == true) ...[
                                                  const SizedBox(width: 14),
                                                  Icon(
                                                    row['update'] == true
                                                        ? YaruIcons.update
                                                        : YaruIcons.checkmark,
                                                    size: 14,
                                                    color: Theme.of(context)
                                                        .colorScheme
                                                        .primary,
                                                  ),
                                                  const SizedBox(width: 4),
                                                  Text(
                                                    row['update'] == true
                                                        ? 'Update'
                                                        : 'Installed',
                                                    style: Theme.of(context)
                                                        .textTheme
                                                        .bodySmall,
                                                  ),
                                                ],
                                              ],
                                            ),
                                            onTap: () => _open(row),
                                          );
                                        },
                                      ),
                                    ),
                                  ],
                                ),
                              );
                            },
                          ),
                  ),
                ],
              ),
      ),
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

class _Sources extends StatelessWidget {
  const _Sources(this.catalog);
  final Catalog catalog;
  @override
  Widget build(BuildContext context) => ListView(
    padding: const EdgeInsets.all(28),
    children: [
      Text(
        'Where apps come from',
        style: Theme.of(context).textTheme.headlineSmall,
      ),
      const SizedBox(height: 16),
      const Text(
        'System packages use the selected native provider for this distribution. Flatpak sources stay separate per installation, remote and branch.',
      ),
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
