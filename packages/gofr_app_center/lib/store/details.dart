// SPDX-License-Identifier: GPL-3.0-only
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/store/transaction_review.dart';
import 'package:gofr_app_center/profile.dart';
import 'package:gofr_app_center/store/catalog_page.dart';
import 'package:gofr_app_center/widgets/app_title.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';
import 'package:flutter/services.dart';
import 'package:gofr_app_center/store/app_page.dart';
import 'package:gofr_app_center/store/app_title_bar.dart';

class AppDetails extends StatefulWidget {
  const AppDetails({
    required this.catalog,
    required this.profile,
    required this.id,
    required this.preferred,
    required this.view,
    super.key,
  });
  final Catalog catalog;
  final Profile profile;
  final String id;
  final String preferred;
  final String view;
  @override
  State<AppDetails> createState() => _AppDetailsState();
}

class _AppDetailsState extends State<AppDetails> {
  List<RecordMap> variants = [];
  int selected = 0;
  String? error;
  String? preview;
  bool preparing = false;
  bool fetching = false;
  int request = 0;
  int lastRevision = -1;

  @override
  void initState() {
    super.initState();
    lastRevision = widget.catalog.revision;
    widget.catalog.addListener(_changed);
    _fetch();
  }

  void _changed() {
    if (!mounted) return;
    if (widget.catalog.revision != lastRevision) {
      lastRevision = widget.catalog.revision;
      _fetch(keepSource: true);
    }
    setState(() {});
  }

  @override
  void dispose() {
    widget.catalog.removeListener(_changed);
    super.dispose();
  }

  Future<void> _fetch({bool keepSource = false}) async {
    final generation = ++request;
    setState(() => fetching = true);
    try {
      final data = await widget.catalog.send('details', {'app': widget.id});
      if (!mounted || generation != request) return;
      final previous = keepSource && variants.isNotEmpty
          ? variants[selected]['variant']
          : null;
      setState(() {
        variants = (data['variants'] as List).cast<RecordMap>();
        final match = variants.indexWhere((row) => row['variant'] == previous);
        selected = match >= 0 ? match : _preferredVariant();
        if (keepSource && match < 0 && previous != null) preview = null;
        error = variants.isEmpty
            ? 'This app is no longer in the catalog.'
            : null;
        fetching = false;
      });
      widget.profile.afterFrame('details-built');
    } catch (e) {
      if (mounted && generation == request) {
        setState(() {
          error = e.toString();
          fetching = false;
        });
      }
    }
  }

  int _preferredVariant() {
    bool matchesProvider(RecordMap row) =>
        widget.preferred == 'all' || row['provider'] == widget.preferred;

    bool matchesView(RecordMap row) => switch (widget.view) {
      'installed' => row['installed'] == true,
      'updates' => row['installed'] == true && row['update'] != null,
      _ => true,
    };

    if (widget.view != 'all') {
      final eligible = variants.indexWhere(
        (row) =>
            matchesProvider(row) && matchesView(row) && row['stale'] != true,
      );
      if (eligible >= 0) return eligible;
    }
    final matching = variants.indexWhere(
      (row) => matchesProvider(row) && matchesView(row),
    );
    if (matching >= 0) return matching;
    final provider = variants.indexWhere(matchesProvider);
    return provider >= 0 ? provider : 0;
  }

  Future<void> _review(String action) async {
    if (preparing || widget.catalog.transactionBusy) return;
    final catalog = widget.catalog;
    final source = variants[selected];
    final native = catalog.supportsTransactionPlan(
      source['provider'] as String,
    );
    setState(() {
      preparing = true;
      preview = null;
    });
    try {
      final response = await catalog.send(
        native ? 'plan_transaction' : 'preview',
        {'app': widget.id, 'variant': source['variant'], 'action': action},
      );
      if (!mounted ||
          variants.isEmpty ||
          source['variant'] != variants[selected]['variant']) {
        if (response['ticket'] case final String ticket) {
          await catalog.dismissTransaction(ticket);
        }
        return;
      }
      if (native) {
        final result = await Navigator.of(context, rootNavigator: true)
            .push<bool>(
              MaterialPageRoute(
                builder: (_) => TransactionReview(
                  plan: TransactionPlan(response),
                  catalog: catalog,
                ),
              ),
            );
        if (mounted && result == true) {
          preview = 'Package change reported complete. Checking the installed app catalog.';
          await _fetch(keepSource: true);
        }
      } else {
        setState(() {
          preview =
              'Review only: $action ${response['target']} (${response['scope']}). No changes were made.';
        });
      }
    } catch (e) {
      if (mounted)
        setState(
          () => preview = e is CatalogRequestError ? e.message : e.toString(),
        );
    } finally {
      if (mounted) setState(() => preparing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final row = variants.isEmpty ? null : variants[selected];
    final stale = row?['stale'] == true;
    final updateIssue = row?['update_issue'] as String? ?? '';
    final sourceReadOnly =
        row?['provider'] == 'system' && widget.catalog.systemBrowseOnly;
    final theme = Theme.of(context);
    final muted = theme.textTheme.bodySmall?.copyWith(color: theme.hintColor);
    final native =
        row != null &&
        widget.catalog.supportsTransactionPlan(row['provider'] as String);
    final awaiting =
        preparing ||
        fetching ||
        widget.catalog.transactionBusy ||
        (native && widget.catalog.busy);
    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.escape): () =>
            Navigator.of(context).maybePop(),
      },
      child: YaruDetailPage(
        appBar: YaruWindowTitleBar(
          border: BorderSide.none,
          leading: YaruBackButton(
            onPressed: () => Navigator.of(context).maybePop(),
          ),
          title: const Text('App details'),
        ),
        body: error != null
            ? Center(child: Text(error!))
            : row == null
            ? const Center(child: YaruCircularProgressIndicator())
            : AppPage(
                titleBar: AppTitleBar(
                  title: AppTitle(
                    title: row['name'] as String,
                    large: true,
                    publisher: row['developer'] == ''
                        ? row['summary'] as String
                        : row['developer'] as String,
                  ),
                  iconWidget: SizedBox.square(
                    dimension: 72,
                    child: FittedBox(child: AppIcon(row)),
                  ),
                ),
                actionBar: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Available sources',
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 12),
                    YaruTileList(
                      children: [
                        for (final (i, item) in variants.indexed)
                          YaruRadioListTile<int>(
                            value: i,
                            groupValue: selected,
                            contentPadding: const EdgeInsets.symmetric(
                              horizontal: 18,
                              vertical: 15,
                            ),
                            controlAffinity: ListTileControlAffinity.trailing,
                            secondary: Icon(
                              item['provider'] == 'flatpak'
                                  ? YaruIcons.package_flatpak
                                  : YaruIcons.package,
                              size: 28,
                            ),
                            title: Text(
                              [
                                widget.catalog.sourceName(
                                  item['provider'] as String,
                                ),
                                item['origin'],
                                if (item['stale'] == true)
                                  'Last verified installation'
                                else if (item['installed'] == true)
                                  'Installed'
                                else if (item['installed'] == false)
                                  'Not installed'
                                else
                                  'Installation unknown',
                              ].where((s) => s != '').join('  ·  '),
                            ),
                            subtitle: Text(
                              [
                                item['package'],
                                item['scope'],
                                if (item['version'] == '')
                                  'Version unknown'
                                else
                                  item['version'],
                              ].where((s) => s != '').join('  ·  '),
                              style: theme.textTheme.bodySmall,
                            ),
                            onChanged: preparing
                                ? null
                                : (value) {
                                    if (value != null)
                                      setState(() {
                                        selected = value;
                                        preview = null;
                                      });
                                  },
                          ),
                      ],
                    ),
                    if (!stale &&
                        row['installed'] != null &&
                        !sourceReadOnly) ...[
                      const SizedBox(height: 12),
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          if (row['installed'] == false)
                            FilledButton(
                              onPressed: awaiting
                                  ? null
                                  : () => _review('install'),
                              child: const Text('Review install'),
                            ),
                          if (row['installed'] == true &&
                              (row['update'] != null ||
                                  native && row['provider'] == 'flatpak'))
                            FilledButton(
                              onPressed: awaiting || updateIssue.isNotEmpty
                                  ? null
                                  : () => _review('update'),
                              child: const Text('Review update'),
                            ),
                          if (row['installed'] == true)
                            TextButton(
                              style: TextButton.styleFrom(
                                foregroundColor: theme.colorScheme.error,
                              ),
                              onPressed: awaiting
                                  ? null
                                  : () => _review('remove'),
                              child: const Text('Review removal'),
                            ),
                        ],
                      ),
                    ],
                    if (updateIssue.isNotEmpty) Text(updateIssue),
                    const SizedBox(height: 14),
                    Text(
                      preview ??
                          (stale
                              ? 'Source information is stale. Refresh the catalog before reviewing package changes.'
                              : sourceReadOnly
                              ? 'PackageKit provides installed and update information for this source.'
                              : preparing
                              ? 'Checking the selected source…'
                              : native && row['provider'] == 'system'
                              ? widget.catalog.rpmBackend == 'dnf5daemon'
                                    ? 'Review the exact RPM and its dependency changes before authorizing DNF5.'
                                    : 'This PackageKit backend may only support package review.'
                              : native
                              ? 'Review the selected Flatpak and its dependencies before applying changes.'
                              : widget.catalog.readOnly
                              ? 'Read-only launch. Package changes cannot be applied.'
                              : 'Package operations are unavailable for this source.'),
                      style: muted,
                    ),
                  ],
                ),
                infoBar: Wrap(
                  spacing: 36,
                  runSpacing: 16,
                  children: [
                    for (final pair in [
                      ('Application ID', row['component']),
                      ('AppStream source ID', row['metadata_id']),
                      if (row['package_id'] case final String id
                          when id.contains(';'))
                        ('Installed package ID', id),
                      ('Backend', row['backend']),
                      ('License', row['license']),
                      (
                        stale ? 'Last known update' : 'Known update',
                        row['update'],
                      ),
                      ('Update package ID', row['update_package_id']),
                      if (row['size'] != null)
                        (
                          'Installed size',
                          ((row['size'] as int) / 1048576).toStringAsFixed(1) +
                              ' MiB',
                        ),
                    ])
                      if (pair.$2 != null && pair.$2 != '')
                        Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(pair.$1, style: muted),
                            const SizedBox(height: 6),
                            SelectableText(pair.$2.toString()),
                          ],
                        ),
                  ],
                ),
                body: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'About this app',
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 10),
                    SelectableText(
                      row['description'] != ''
                          ? row['description'] as String
                          : row['summary'] as String,
                    ),
                    if (row['screenshots'] case final List screenshots
                        when screenshots.isNotEmpty) ...[
                      const SizedBox(height: 24),
                      Text(
                        'Screenshot links',
                        style: theme.textTheme.titleMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 8),
                      for (final screenshot in screenshots.cast<RecordMap>())
                        Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: SelectableText(
                            [screenshot['caption'], screenshot['url']]
                                .where(
                                  (part) => part is String && part.isNotEmpty,
                                )
                                .join('\n'),
                          ),
                        ),
                    ],
                  ],
                ),
              ),
      ),
    );
  }
}
