// SPDX-License-Identifier: GPL-3.0-only
import 'package:gofr_app_center/catalog.dart';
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
    super.key,
  });
  final Catalog catalog;
  final Profile profile;
  final String id;
  final String preferred;
  @override
  State<AppDetails> createState() => _AppDetailsState();
}

class _AppDetailsState extends State<AppDetails> {
  List<RecordMap> variants = [];
  int selected = 0;
  String? error;
  String? preview;

  @override
  void initState() {
    super.initState();
    _fetch();
  }

  Future<void> _fetch() async {
    try {
      final data = await widget.catalog.send('details', {'app': widget.id});
      if (!mounted) return;
      setState(() {
        variants = (data['variants'] as List).cast<RecordMap>();
        final match = variants.indexWhere(
          (v) => v['provider'] == widget.preferred,
        );
        selected = match < 0 ? 0 : match;
      });
      widget.profile.afterFrame('details-built');
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  Future<void> _review(String action) async {
    final index = selected;
    try {
      final response = await widget.catalog.send('preview', {
        'app': widget.id,
        'variant': variants[index]['variant'],
        'action': action,
      });
      if (!mounted || index != selected) return;
      setState(() {
        preview =
            'Review only: ' +
            action +
            ' ' +
            (response['target'] as String) +
            ' (' +
            (response['scope'] as String) +
            '). No changes were made.';
      });
    } catch (e) {
      if (mounted && index == selected) setState(() => preview = e.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    final row = variants.isEmpty ? null : variants[selected];
    final theme = Theme.of(context);
    final muted = theme.textTheme.bodySmall?.copyWith(color: theme.hintColor);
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
                    dimension: 92,
                    child: FittedBox(child: AppIcon(row)),
                  ),
                  actions: row['installed'] == null
                      ? null
                      : Padding(
                          padding: const EdgeInsets.only(left: 12),
                          child: Wrap(
                            spacing: 8,
                            children: [
                              if (row['installed'] == false)
                                FilledButton(
                                  onPressed: () => _review('install'),
                                  child: const Text('Review install'),
                                ),
                              if (row['installed'] == true &&
                                  row['update'] != null)
                                FilledButton(
                                  onPressed: () => _review('update'),
                                  child: const Text('Review update'),
                                ),
                              if (row['installed'] == true)
                                OutlinedButton(
                                  onPressed: () => _review('remove'),
                                  child: const Text('Review removal'),
                                ),
                            ],
                          ),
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
                                if (item['installed'] == true) 'Installed',
                                if (item['installed'] == null)
                                  'Installation unknown',
                              ].where((s) => s != '').join('  ·  '),
                            ),
                            subtitle: Text(
                              [
                                item['package'],
                                item['scope'],
                                item['version'],
                              ].where((s) => s != '').join('  ·  '),
                              style: theme.textTheme.bodySmall,
                            ),
                            onChanged: (value) {
                              if (value != null)
                                setState(() {
                                  selected = value;
                                  preview = null;
                                });
                            },
                          ),
                      ],
                    ),
                    const SizedBox(height: 14),
                    Text(
                      preview ?? 'Read-only preview. Package operations are not enabled.',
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
                      ('Backend', row['backend']),
                      ('License', row['license']),
                      ('Known update', row['update']),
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
                  ],
                ),
              ),
      ),
    );
  }
}
