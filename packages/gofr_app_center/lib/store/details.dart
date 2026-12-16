// SPDX-License-Identifier: GPL-3.0-only
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/profile.dart';
import 'package:gofr_app_center/store/catalog_page.dart';
import 'package:gofr_app_center/widgets/app_title.dart';
import 'package:material_ui/material_ui.dart';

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
    return AlertDialog(
      title: row == null
          ? const Text('App details')
          : Row(
              children: [
                AppIcon(row),
                const SizedBox(width: 16),
                Expanded(
                  child: AppTitle(
                    title: row['name'] as String,
                    publisher: row['developer'] == ''
                        ? null
                        : row['developer'] as String,
                    large: true,
                  ),
                ),
              ],
            ),
      content: SizedBox(
        width: 560,
        child: SingleChildScrollView(
          child: error != null
              ? Text(error!)
              : row == null
              ? const LinearProgressIndicator()
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      row['description'] != ''
                          ? row['description'] as String
                          : row['summary'] as String,
                    ),
                    const SizedBox(height: 20),
                    Text(
                      'Available sources',
                      style: Theme.of(context).textTheme.titleMedium,
                    ),
                    for (final (i, item) in variants.indexed)
                      ListTile(
                        selected: selected == i,
                        leading: Icon(
                          selected == i
                              ? Icons.radio_button_checked
                              : Icons.radio_button_off,
                        ),
                        title: Text(
                          [
                            widget.catalog.sourceName(
                              item['provider'] as String,
                            ),
                            item['origin'],
                            item['scope'],
                          ].where((s) => s != '').join('  ·  '),
                        ),
                        subtitle: Text(
                          [
                            item['package'],
                            if (item['installed'] == true) 'Installed',
                            if (item['installed'] == null)
                              'Installation unknown',
                            item['version'],
                          ].where((s) => s != '').join('  ·  '),
                        ),
                        onTap: () => setState(() {
                          selected = i;
                          preview = null;
                        }),
                      ),
                    const Divider(),
                    for (final pair in [
                      ('Application', row['component']),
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
                        Padding(
                          padding: const EdgeInsets.only(top: 6),
                          child: SelectableText(
                            pair.$1 + ': ' + pair.$2.toString(),
                          ),
                        ),
                    const SizedBox(height: 18),
                    if (row['installed'] != null)
                      Wrap(
                        spacing: 8,
                        children: [
                          if (row['installed'] == false)
                            OutlinedButton(
                              onPressed: () => _review('install'),
                              child: const Text('Review install'),
                            ),
                          if (row['installed'] == true && row['update'] != null)
                            OutlinedButton(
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
                    const SizedBox(height: 10),
                    Text(
                      preview ?? 'Read-only preview. Package operations are not enabled.',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ],
                ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Close'),
        ),
      ],
    );
  }
}
