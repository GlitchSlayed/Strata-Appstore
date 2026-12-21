// SPDX-License-Identifier: GPL-3.0-only
import 'dart:async';

import 'package:flutter/services.dart';
import 'package:gofr_app_center/catalog.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

String operationLabel(String verb) => switch (verb) {
  'install' => 'Install',
  'update' => 'Update',
  'remove' => 'Remove',
  _ => 'Change',
};

/// A real plan comes from the selected native backend, not from catalog text.
class TransactionPlan {
  TransactionPlan(RecordMap data)
    : application = data['application'] as String,
      backend = data['backend'] as String,
      provider = data['provider'] as String,
      scope = data['scope'] as String,
      action = data['action'] as String,
      note = data['note'] as String,
      operations = (data['changes'] as List).cast<RecordMap>(),
      downloadBytes = data['download_bytes'] as int?,
      lifetime = data['valid_seconds'] as int?,
      ticket = data['executable'] == true ? data['ticket'] as String? : null {
    if (operations.isEmpty ||
        operations.length > 4096 ||
        (isBatch
            ? !operations.any((row) => row['primary'] == true)
            : operations.where((row) => row['primary'] == true).length != 1)) {
      throw const FormatException(
        'The review did not contain a complete package plan.',
      );
    }
  }
  final String application, backend, provider, scope, action, note;
  final List<RecordMap> operations;
  final int? downloadBytes, lifetime;
  final String? ticket;

  bool get isBatch => provider == 'batch';

  static String formatDestination(String provider, String scope) =>
      provider == 'system'
      ? 'System packages'
      : scope == 'user'
      ? 'Current user'
      : switch (scope.split(':')) {
          ['system', final name] => 'System Flatpak · $name',
          _ => scope,
        };

  String get destination => scope == 'user'
      ? 'Current user'
      : switch (scope.split(':')) {
          ['system', final name] when provider == 'flatpak' =>
            'System Flatpak · $name',
          ['system', _] || ['system'] => 'System packages',
          _ => scope,
        };
}

class TransactionReview extends StatefulWidget {
  const TransactionReview({
    super.key,
    required this.plan,
    required this.catalog,
  });
  final TransactionPlan plan;
  final Catalog catalog;

  @override
  State<TransactionReview> createState() => _TransactionReviewState();
}

class _TransactionReviewState extends State<TransactionReview> {
  int page = 0;
  static const pageSize = 30;
  bool applying = false;
  bool answered = false;
  bool expired = false;
  bool applied = false;
  String? outcome;
  Timer? timer;

  @override
  void initState() {
    super.initState();
    final seconds = widget.plan.lifetime;
    if (seconds != null) {
      timer = Timer(Duration(seconds: seconds), () {
        if (mounted && !answered) setState(() => expired = true);
      });
    }
  }

  @override
  void dispose() {
    timer?.cancel();
    if (!answered && widget.plan.ticket != null) {
      unawaited(widget.catalog.dismissTransaction(widget.plan.ticket!));
    }
    super.dispose();
  }

  Future<void> _apply() async {
    final ticket = widget.plan.ticket;
    if (applying || answered || expired || ticket == null) return;
    setState(() {
      applying = true;
      answered = true;
    });
    timer?.cancel();
    try {
      await YaruWindow.setClosable(context, false);
      if (!mounted) {
        await widget.catalog.dismissTransaction(ticket);
        return;
      }
    } catch (_) {
      await widget.catalog.dismissTransaction(ticket);
      if (mounted)
        setState(() {
          applying = false;
          outcome =
              'The app could not protect this window during an operation. No request was sent.';
        });
      return;
    }
    final window = YaruWindow.of(context);
    try {
      final reply = await widget.catalog.confirmTransaction(ticket);
      if (reply['status'] != 'applied') {
        throw const CatalogRequestError(
          'The backend did not confirm completion.',
          uncertain: true,
        );
      }
      if (mounted)
        setState(() {
          applied = true;
          outcome =
              'Applied changes were verified. The local catalog is refreshing.';
        });
    } catch (error) {
      if (mounted)
        setState(() {
          outcome = switch (error) {
            CatalogRequestError(:final message, uncertain: true) =>
              '$message The system state may have changed. Check Installed before trying again.',
            CatalogRequestError(:final message) => message,
            _ =>
              'The operation did not report completion. Check Installed before trying again.',
          };
        });
    } finally {
      try {
        await window.setClosable(true);
      } catch (_) {
        // The operation result remains authoritative if the window service failed.
      }
      if (mounted) setState(() => applying = false);
    }
  }

  void _back() {
    if (!applying) Navigator.of(context).pop(applied);
  }

  Widget _commitText(String value, String old) {
    String short(String hash) =>
        hash.length == 64 ? hash.substring(0, 12) : hash;
    final current = short(value);
    final previous = short(old);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Flexible(
          child: SelectableText(
            old.isEmpty || old == value
                ? 'Commit $current'
                : 'Commit $previous → $current',
          ),
        ),
        TextButton(
          onPressed: applying
              ? null
              : () => showDialog<void>(
                  context: context,
                  builder: (context) => AlertDialog(
                    title: const Text('Exact commit'),
                    content: SelectableText(
                      old.isEmpty || old == value ? value : '$old\n→ $value',
                    ),
                    actions: [
                      TextButton(
                        onPressed: () => Navigator.pop(context),
                        child: const Text('Close'),
                      ),
                    ],
                  ),
                ),
          child: const Text('Details'),
        ),
      ],
    );
  }

  Widget _operation(RecordMap entry) {
    final action = entry['action'] as String;
    final primary = entry['primary'] == true;
    final provider = entry['provider'] as String? ?? widget.plan.provider;
    final scope = entry['scope'] as String? ?? widget.plan.scope;
    final variant = [
      if (widget.plan.isBatch)
        TransactionPlan.formatDestination(provider, scope),
      entry['origin'],
      entry['arch'],
      entry['branch'],
    ].where((value) => value is String && value.isNotEmpty).join('  ·  ');
    final old = entry['previous_version'] as String;
    final next = entry['version'] as String;
    final version = action == 'update' && old.isNotEmpty && old != next
        ? '$old\n→ $next'
        : next;
    return YaruListTile.square(
      key: ValueKey((provider, scope, entry['target'])),
      leading: Icon(
        primary && provider == 'flatpak'
            ? YaruIcons.package_flatpak
            : YaruIcons.package,
      ),
      titleText: '${operationLabel(action)} ${entry['name']}',
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (variant.isNotEmpty)
            Text([if (!primary) 'Dependency', variant].join('  ·  ')),
          if (provider == 'flatpak')
            _commitText(next, old)
          else
            SelectableText('Version $version'),
        ],
      ),
      contentPadding: const EdgeInsets.symmetric(vertical: 12, horizontal: 16),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = widget.plan;
    final theme = Theme.of(context);
    final label = operationLabel(p.action);
    final dependencies = p.operations.where((r) => r['primary'] != true).length;
    final hasReview = p.ticket != null && !answered && !expired;
    final bytes = p.downloadBytes;
    final start = page * pageSize;
    final visible = p.operations
        .skip(start)
        .take(pageSize)
        .map(_operation)
        .toList();
    final end = start + visible.length;
    return PopScope(
      canPop: !applying,
      child: CallbackShortcuts(
        bindings: {const SingleActivator(LogicalKeyboardKey.escape): _back},
        child: YaruDetailPage(
          appBar: YaruWindowTitleBar(
            leading: applying ? null : YaruBackButton(onPressed: _back),
            title: Text(
              p.isBatch
                  ? 'Review software updates'
                  : p.action == 'remove'
                  ? 'Review removal'
                  : 'Review ${p.action}',
            ),
          ),
          body: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(24, 22, 24, 32),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 780),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      p.isBatch ? p.application : '$label ${p.application}',
                      style: theme.textTheme.headlineMedium,
                    ),
                    const SizedBox(height: 8),
                    if (!p.isBatch)
                      Text(
                        '${p.destination}  ·  ${p.backend}',
                        style: theme.textTheme.titleMedium,
                      ),
                    const SizedBox(height: 20),
                    Text(p.note),
                    const SizedBox(height: 16),
                    Text(
                      [
                        'Package changes: ${p.operations.length}',
                        'Dependencies: $dependencies',
                        if (bytes != null && bytes > 0)
                          'Up to ${(bytes / 1048576).toStringAsFixed(1)} MiB download',
                        if (bytes == null && p.action != 'remove')
                          'Download size not reported',
                      ].join('  ·  '),
                    ),
                    const SizedBox(height: 16),
                    YaruTileList(children: visible),
                    if (p.operations.length > pageSize)
                      Wrap(
                        spacing: 12,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          Text(
                            '${start + 1}–$end of ${p.operations.length} changes',
                          ),
                          TextButton(
                            onPressed: page == 0
                                ? null
                                : () => setState(() => page--),
                            child: const Text('Previous'),
                          ),
                          TextButton(
                            onPressed: end == p.operations.length
                                ? null
                                : () => setState(() => page++),
                            child: const Text('Next'),
                          ),
                        ],
                      ),
                    const SizedBox(height: 20),
                    if (applying)
                      ListenableBuilder(
                        listenable: widget.catalog,
                        builder: (context, _) {
                          final pct = widget.catalog.transactionPercentage;
                          return Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(switch (widget.catalog.transactionPhase) {
                                'downloading' =>
                                  'Downloading the reviewed packages…',
                                'applying' => 'Applying the reviewed change…',
                                'verifying' => 'Verifying installed versions…',
                                _ => 'Rechecking the approved plan…',
                              }),
                              const SizedBox(height: 10),
                              YaruLinearProgressIndicator(
                                value: pct == null ? null : pct / 100,
                              ),
                              const SizedBox(height: 10),
                              const Text(
                                'Keep this window open. This preview does not interrupt an active operation.',
                              ),
                            ],
                          );
                        },
                      ),
                    if (outcome != null)
                      Semantics(
                        liveRegion: true,
                        child: Text(
                          outcome!,
                          key: const ValueKey('transaction-outcome'),
                        ),
                      ),
                    if (expired)
                      const Text(
                        'This plan has expired. Go back and request a fresh review.',
                      ),
                    if (hasReview) ...[
                      Text(
                        'Review the listed changes and destination before applying. This plan expires after ${p.lifetime} seconds.',
                        style: theme.textTheme.bodySmall,
                      ),
                      const SizedBox(height: 12),
                    ],
                    if (!applying)
                      Wrap(
                        alignment: WrapAlignment.end,
                        spacing: 12,
                        runSpacing: 6,
                        children: [
                          TextButton(
                            onPressed: _back,
                            child: Text(hasReview ? 'Cancel' : 'Back'),
                          ),
                          if (hasReview)
                            FilledButton(
                              key: const ValueKey('confirm-package-changes'),
                              onPressed: _apply,
                              style: FilledButton.styleFrom(
                                backgroundColor: p.action == 'remove'
                                    ? theme.colorScheme.error
                                    : theme.colorScheme.primary,
                                foregroundColor: p.action == 'remove'
                                    ? theme.colorScheme.onError
                                    : theme.colorScheme.onPrimary,
                              ),
                              child: const Text('Apply reviewed changes'),
                            ),
                        ],
                      ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
