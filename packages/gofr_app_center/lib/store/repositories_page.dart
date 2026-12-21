// SPDX-License-Identifier: GPL-3.0-only
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/store/packages_page.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class RepositoriesPage extends StatefulWidget {
  const RepositoriesPage({required this.catalog, this.initialRepo, super.key});

  final Catalog catalog;
  final String? initialRepo;

  @override
  State<RepositoriesPage> createState() => _RepositoriesPageState();
}

class _RepositoriesPageState extends State<RepositoriesPage> {
  static const chooser = MethodChannel('strata-software/repository-file');
  final query = TextEditingController();
  List<RecordMap> rows = [];
  RecordMap? receipt;
  var filter = 'all';
  String? warning, outcome;
  int revision = -1, serial = 0;
  bool working = false, loading = false, fresh = false;
  Catalog get catalog => widget.catalog;
  bool get canChange =>
      catalog.supportsTransactionPlan('system') &&
      fresh &&
      !catalog.busy &&
      !catalog.transactionBusy &&
      !working;

  @override
  void initState() {
    super.initState();
    catalog.addListener(_changed);
    _changed();
  }

  @override
  void dispose() {
    catalog.removeListener(_changed);
    query.dispose();
    super.dispose();
  }

  void _changed() {
    if (catalog.ready && catalog.usesDnf5 && revision != catalog.revision) {
      revision = catalog.revision;
      unawaited(_load());
    }
    setState(() {});
  }

  Future<void> _load() async {
    final request = ++serial;
    setState(() => loading = true);
    try {
      final result = await catalog.send('repositories');
      if (!mounted || serial != request) return;
      setState(() {
        rows = (result['rows'] as List).cast<RecordMap>();
        fresh = result['state'] == 'complete';
        receipt = result['receipt'] as RecordMap?;
        final refresh = result['refresh'] as RecordMap;
        warning = [
          result['warning'],
          if (refresh['warning'] case final String error when error.isNotEmpty)
            '$error Custom repositories require existing system trust for their signatures.',
        ].where((part) => part is String && part.isNotEmpty).join('\n');
      });
    } catch (error) {
      if (mounted && serial == request) {
        setState(() {
          fresh = false;
          warning = error.toString();
        });
      }
    } finally {
      if (mounted && serial == request) setState(() => loading = false);
    }
  }

  Future<void> _edit([RecordMap? entry]) async {
    final result = await showDialog<RecordMap>(
      context: context,
      builder: (_) => _RepositoryEditor(entry: entry),
    );
    if (mounted && result != null) {
      await _review(
        entry == null ? 'add' : 'edit',
        result['id'] as String,
        result,
      );
    }
  }

  Future<void> _import() async {
    try {
      final path = await chooser.invokeMethod<String>('choose');
      if (path == null || !mounted) return;
      if (await FileSystemEntity.type(path) != FileSystemEntityType.file) {
        throw const FormatException('Choose a regular .repo file.');
      }
      final file = await File(path).open();
      late final Uint8List data;
      try {
        data = await file.read(65537);
      } finally {
        await file.close();
      }
      if (data.length > 65536)
        throw const FormatException('Choose a .repo file up to 64 KiB.');
      final imported = await catalog.send('import_repositories', {
        'text': utf8.decode(data),
      });
      if (!mounted) return;
      final pending = (imported['rows'] as List).cast<RecordMap>();
      for (final entry in pending) {
        if (!mounted) return;
        final accepted = await _review('add', entry['id'] as String, entry);
        if (!accepted) return;
        await catalog.waitForRefresh();
        if (mounted) await _load();
      }
    } catch (error) {
      if (mounted) setState(() => outcome = error.toString());
    }
  }

  Future<bool> _review(
    String operation,
    String repo, [
    RecordMap? entry,
  ]) async {
    if (!canChange) return false;
    setState(() {
      working = true;
      outcome = null;
    });
    try {
      final plan = await catalog.send('plan_repository', {
        'operation': operation,
        'repo': repo,
        if (entry != null) 'entry': entry,
      });
      if (!mounted) return false;
      final previous = plan['before'] as RecordMap?;
      final proposed = plan['entry'] as RecordMap?;
      final title = switch (operation) {
        'add' => 'Add repository',
        'edit' => 'Save repository changes',
        'delete' => 'Remove repository',
        'enable' => 'Enable repository',
        _ => 'Disable repository',
      };
      final approved = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: Text(title),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SelectableText(repo),
                if (previous != null && operation == 'edit')
                  Text('Previous source: ${_repositoryUrl(previous)}'),
                if (proposed != null) ...[
                  const SizedBox(height: 8),
                  Text(proposed['name'] as String),
                  SelectableText('${proposed['kind']} · ${proposed['url']}'),
                ],
                const SizedBox(height: 12),
                Text(switch (operation) {
                  'add' || 'edit' => 'The repository will be saved disabled. Package and metadata signature verification use existing system trust.',
                  'enable' when proposed != null => 'DNF will use this source after it is enabled. Refresh repositories to check the metadata. If its signature is unfamiliar, the refresh can fail until an administrator configures system trust.',
                  'delete' => 'This removes the repository configuration. Installed packages remain installed.',
                  'disable' =>
                    'This repository will stop supplying packages and updates.',
                  _ => 'DNF will use this repository after it is enabled.',
                }),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: Text(title),
            ),
          ],
        ),
      );
      if (!mounted || approved != true) return false;
      final reply = await catalog.send('confirm_repository', {
        'ticket': plan['ticket'],
      });
      if (reply['status'] != 'applied')
        throw const FormatException('Repository change could not be verified.');
      if (mounted) {
        setState(() => outcome = 'Repository change verified.');
        await _load();
      }
      return true;
    } catch (error) {
      if (mounted) setState(() => outcome = error.toString());
      return false;
    } finally {
      if (mounted) setState(() => working = false);
    }
  }

  String _repositoryUrl(RecordMap row) {
    for (final key in ['metalink', 'mirrorlist']) {
      if (row[key] case final String value when value.isNotEmpty) return value;
    }
    return (row['baseurl'] as List?)?.join('\n') ?? '';
  }

  String _cache(RecordMap row) {
    if (row['enabled'] != true) return 'Disabled';
    if (row['cache_updated'] case final int date when date > 0) {
      final updated = DateTime.fromMillisecondsSinceEpoch(date * 1000);
      final expiry = row['metadata_expire'] as int? ?? -1;
      return expiry >= 0 &&
              DateTime.now().difference(updated).inSeconds >= expiry
          ? 'Metadata expired'
          : 'Cached metadata available';
    }
    return 'Metadata cache unverified';
  }

  Widget _repository(RecordMap row) {
    final id = row['id'] as String;
    final enabled = row['enabled'] == true;
    final managed = (row['managed'] as RecordMap?)?['entry'] as RecordMap?;
    return ExpansionTile(
      key: ValueKey(id),
      shape: MediaQuery.highContrastOf(context)
          ? null
          : const RoundedRectangleBorder(),
      initiallyExpanded: widget.initialRepo == id,
      title: Text(
        (row['name'] as String?)?.isNotEmpty == true
            ? row['name'] as String
            : id,
      ),
      subtitle: Text(
        '$id · ${_cache(row)} · ${row['packages']} cached package entries',
      ),
      childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
      expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_repositoryUrl(row).isNotEmpty) SelectableText(_repositoryUrl(row)),
        Text(
          [
            row['pkg_gpgcheck'] == true
                ? 'Package signatures checked'
                : 'Package signature checks disabled',
            row['repo_gpgcheck'] == true
                ? 'Metadata signatures checked'
                : 'Metadata signature checks disabled',
            if (managed != null) 'Managed by Strata Software',
          ].join(' · '),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            TextButton(
              onPressed: () => Navigator.of(context).push<void>(
                MaterialPageRoute(
                  builder: (_) =>
                      PackagesPage(catalog: catalog, repository: id),
                ),
              ),
              child: const Text('Browse packages'),
            ),
            if (!catalog.readOnly)
              FilledButton.tonal(
                onPressed: canChange
                    ? () => _review(enabled ? 'disable' : 'enable', id)
                    : null,
                child: Text(enabled ? 'Review disable' : 'Review enable'),
              ),
            if (managed != null && !enabled && !catalog.readOnly) ...[
              TextButton(
                onPressed: canChange ? () => _edit(managed) : null,
                child: const Text('Edit'),
              ),
              TextButton(
                onPressed: canChange ? () => _review('delete', id) : null,
                child: const Text('Review removal'),
              ),
            ],
          ],
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final target = widget.initialRepo;
    final matches = rows.where((row) {
      if (target != null) return row['id'] == target;
      if (filter == 'enabled' && row['enabled'] != true) return false;
      if (filter == 'disabled' && row['enabled'] == true) return false;
      return '${row['name']} ${row['id']}'.toLowerCase().contains(
        query.text.toLowerCase().trim(),
      );
    }).toList();
    return YaruDetailPage(
      appBar: YaruWindowTitleBar(
        border: BorderSide.none,
        leading: target == null
            ? null
            : YaruBackButton(onPressed: () => Navigator.pop(context)),
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(24, 16, 24, 24),
        children: [
          Text(
            catalog.usesDnf5 ? 'DNF Repositories' : 'Repositories',
            style: Theme.of(context).textTheme.headlineMedium,
          ),
          const SizedBox(height: 12),
          if (!catalog.usesDnf5)
            Text(
              catalog.ready
                  ? 'Repository configuration is available on Fedora with DNF5.'
                  : 'Opening the local catalog…',
            )
          else ...[
            if (target == null) ...[
              YaruSearchField(
                controller: query,
                hintText: 'Search DNF repositories',
                clearIconSemanticLabel: 'Clear search',
                onChanged: (_) => setState(() {}),
                onClear: () => setState(() {}),
              ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final (value, label) in const [
                    ('all', 'All repositories'),
                    ('enabled', 'Enabled'),
                    ('disabled', 'Disabled'),
                  ])
                    ChoiceChip(
                      selected: filter == value,
                      label: Text(label),
                      onSelected: (_) => setState(() => filter = value),
                    ),
                  FilledButton.tonal(
                    onPressed:
                        catalog.canRefreshRepositories &&
                            !catalog.busy &&
                            !catalog.transactionBusy &&
                            !working
                        ? catalog.refreshRepositories
                        : null,
                    child: const Text('Refresh repositories'),
                  ),
                  if (!catalog.readOnly) ...[
                    FilledButton(
                      onPressed: canChange ? _edit : null,
                      child: const Text('Add repository'),
                    ),
                    TextButton(
                      onPressed: canChange ? _import : null,
                      child: const Text('Import .repo file'),
                    ),
                  ],
                ],
              ),
            ],
            if (loading || catalog.busy || working)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 12),
                child: YaruLinearProgressIndicator(strokeWidth: 2),
              ),
            if (warning case final String text when text.isNotEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text(text),
              ),
            if (outcome != null)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Semantics(liveRegion: true, child: Text(outcome!)),
              ),
            if (receipt case final RecordMap result when outcome == null)
              ListTile(
                title: Text('Last change · ${result['application']}'),
                subtitle: Text(
                  result['state'] == 'verified'
                      ? 'Repository configuration verified.'
                      : 'Completion could not be verified. Review the current configuration before retrying.',
                ),
              ),
            if (matches.isEmpty && !loading && !catalog.busy)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 12),
                child: Text('No matching configured repositories.'),
              ),
            for (final row in matches) _repository(row),
          ],
        ],
      ),
    );
  }
}

class _RepositoryEditor extends StatefulWidget {
  const _RepositoryEditor({this.entry});

  final RecordMap? entry;

  @override
  State<_RepositoryEditor> createState() => _RepositoryEditorState();
}

class _RepositoryEditorState extends State<_RepositoryEditor> {
  final form = GlobalKey<FormState>();
  late final id = TextEditingController(
    text: (widget.entry?['id'] as String?)?.replaceFirst(
      'strata-software-',
      '',
    ),
  );
  late final name = TextEditingController(
    text: widget.entry?['name'] as String?,
  );
  late final url = TextEditingController(text: widget.entry?['url'] as String?);
  late String kind = widget.entry?['kind'] as String? ?? 'baseurl';

  @override
  void dispose() {
    id.dispose();
    name.dispose();
    url.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(
      widget.entry == null ? 'Add custom repository' : 'Edit custom repository',
    ),
    content: SingleChildScrollView(
      child: Form(
        key: form,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextFormField(
              controller: id,
              readOnly: widget.entry != null,
              decoration: const InputDecoration(
                labelText: 'Repository ID',
                prefixText: 'strata-software-',
              ),
              validator: (value) =>
                  RegExp(r'^[a-z0-9][a-z0-9-]{0,47}$').hasMatch(value ?? '')
                  ? null
                  : 'Use lowercase letters, numbers, and hyphens.',
            ),
            TextFormField(
              controller: name,
              maxLength: 100,
              decoration: const InputDecoration(labelText: 'Name'),
              validator: (value) => value?.trim().isEmpty != false
                  ? 'Enter a repository name.'
                  : null,
            ),
            DropdownButtonFormField<String>(
              initialValue: kind,
              decoration: const InputDecoration(labelText: 'Source type'),
              items: const [
                DropdownMenuItem(value: 'baseurl', child: Text('Base URL')),
                DropdownMenuItem(
                  value: 'mirrorlist',
                  child: Text('Mirror list'),
                ),
                DropdownMenuItem(value: 'metalink', child: Text('Metalink')),
              ],
              onChanged: (value) => setState(() => kind = value ?? 'baseurl'),
            ),
            TextFormField(
              controller: url,
              decoration: const InputDecoration(labelText: 'HTTPS address'),
              validator: (value) =>
                  Uri.tryParse(value?.trim() ?? '')?.scheme == 'https'
                  ? null
                  : 'Enter an HTTPS address.',
            ),
          ],
        ),
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      FilledButton(
        onPressed: () {
          if (form.currentState?.validate() != true) return;
          Navigator.pop(context, <String, dynamic>{
            'id': 'strata-software-${id.text}',
            'name': name.text.trim(),
            'kind': kind,
            'url': url.text.trim(),
          });
        },
        child: const Text('Review'),
      ),
    ],
  );
}
