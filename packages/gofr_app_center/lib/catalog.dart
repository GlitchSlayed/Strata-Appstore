// SPDX-License-Identifier: GPL-3.0-only
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:gofr_app_center/profile.dart';

typedef RecordMap = Map<String, dynamic>;

class CatalogRequestError implements Exception {
  const CatalogRequestError(this.message, {this.code, this.uncertain = false});
  final String message;
  final String? code;
  final bool uncertain;
  @override
  String toString() => message;
}

/// One private catalog helper. Package writes always require a reviewed plan.
class Catalog extends ChangeNotifier {
  Catalog({this.profile, this.readOnly = false});
  final Profile? profile;
  final bool readOnly;
  Set<String> transactionProviders = const {};
  String? transactionWarning;
  String rpmBackend = 'packagekit';
  bool get usesDnf5 => rpmBackend == 'dnf5daemon';
  bool systemBrowseOnly = false;

  String get rpmBackendName =>
      rpmBackend == 'dnf5daemon' ? 'DNF5 daemon' : 'PackageKit';
  String transactionPhase = 'idle';
  int? transactionPercentage;
  bool confirming = false;
  bool get transactionBusy => transactionPhase != 'idle' || confirming;
  bool supportsTransactionPlan(String provider) =>
      !readOnly && transactionProviders.contains(provider);

  String sourceName(String source) {
    if (source == 'flatpak') return 'Flatpak';
    if (rpmBackend == 'dnf5daemon') return 'RPM';
    final backend = sources
        .where((s) => s['provider'] == 'system')
        .firstOrNull?['backend'];
    return switch (backend?.toString().toLowerCase()) {
      'dnf' ||
      'dnf5' ||
      'libdnf' ||
      'libdnf5' ||
      'yum' ||
      'zypp' ||
      'hif' => 'RPM',
      'apt' || 'aptcc' => 'DEB',
      _ => 'System',
    };
  }

  // Avoid waking PackageKit or re-parsing both catalogs on a quick reopen.
  // The refresh control always bypasses this short positive-cache window.
  Set<String> staleProviders(int now) {
    final stale = {'system', 'flatpak'};
    for (final source in sources) {
      final synced = source['synced'];
      final ttl = source['warning'] == '' ? 120 : 20;
      final backendMatches =
          source['provider'] != 'system' ||
          (rpmBackend == 'dnf5daemon') == (source['backend'] == 'dnf5daemon');
      if (backendMatches &&
          source['has_package_index'] != 0 &&
          synced is int &&
          synced <= now &&
          now - synced < ttl) {
        stale.remove(source['provider']);
      }
    }
    return stale;
  }

  bool fresh(int now) => staleProviders(now).isEmpty;

  final _requests = <int, Completer<RecordMap>>{};
  Process? _worker;
  bool _closed = false;
  bool ready = false;
  bool busy = false;
  bool checkingUpdates = false;
  bool refreshingRepositories = false;
  List<RecordMap> receipts = [];
  bool get canRefreshRepositories {
    final system = sources
        .where((row) => row['provider'] == 'system')
        .firstOrNull;
    final health = system?['health'] as RecordMap?;
    final flatpak = sources.any((row) => row['provider'] == 'flatpak');
    return flatpak ||
        (health?['repository_capability'] as RecordMap?)?['state'] !=
            'unsupported';
  }

  DateTime? _lastUpdateRequest;
  String? error;
  List<RecordMap> sources = [];
  int revision = 0;
  int _next = 0;

  Future<void> start() async {
    try {
      final root = File(Platform.resolvedExecutable).parent;
      final bridge = File.fromUri(root.uri.resolve('data/gofr_catalog.py'));
      if (!await bridge.exists())
        throw StateError('Catalog bridge missing from bundle');
      final worker = await Process.start('/usr/bin/python3', [
        '-I',
        bridge.path,
        '--serve',
        if (readOnly) '--read-only',
      ]);
      if (_closed) {
        worker.kill();
        return;
      }
      _worker = worker;
      worker.stderr.drain<void>();
      worker.stdout
          .transform(utf8.decoder)
          .transform(const LineSplitter())
          .listen(
            (line) {
              try {
                _handle(jsonDecode(line) as RecordMap);
              } catch (_) {
                _fail('The local catalog returned an invalid response.');
              }
            },
            onError: (_) => _fail('Lost the catalog connection.'),
            onDone: () => _fail(
              'The local catalog stopped. Check the installed runtime dependencies.',
            ),
          );
      worker.stdin.done.catchError(
        (Object _) => _fail('Cannot reach the local catalog.'),
      );
      Timer(const Duration(seconds: 12), () {
        if (!_closed && !ready && error == null)
          _fail('Catalog startup timed out.');
      });
    } catch (e) {
      _fail(e.toString());
    }
  }

  void _handle(RecordMap event) {
    if (_closed) return;
    if (event['event'] == 'ready') {
      if (event['version'] != 1) throw StateError('Catalog version mismatch');
      ready = true;
      profile?.mark('catalog-ready');
      sources = (event['sources'] as List).cast<RecordMap>();
      receipts = (event['receipts'] as List? ?? const []).cast<RecordMap>();
      rpmBackend = event['rpm_backend'] as String? ?? 'packagekit';
      systemBrowseOnly = rpmBackend == 'packagekit';
      transactionProviders =
          (event['transaction_providers'] as List? ?? const [])
              .cast<String>()
              .toSet();
      transactionWarning = event['transaction_warning'] as String?;
      if (transactionWarning == '') transactionWarning = null;
      notifyListeners();
      final stale = staleProviders(
        DateTime.now().millisecondsSinceEpoch ~/ 1000,
      );
      if (stale.isEmpty) {
        profile?.mark('cache-fresh');
      } else {
        unawaited(refresh(only: stale));
      }
    } else if (event['event'] == 'transaction') {
      transactionPhase = event['phase'] as String;
      transactionPercentage = event['percentage'] as int?;
      if (transactionPhase == 'idle') unawaited(_loadStatus());
      notifyListeners();
    } else if (event['event'] == 'refresh') {
      busy = event['busy'] as bool;
      profile?.mark('catalog-refresh', {
        'provider': event['provider'],
        'count': event['count'],
        'read_ms': event['read_ms'],
        'total_ms': event['total_ms'],
        'index_ms': event['index_ms'],
        'reused_index': event['reused_index'],
        'failed': event['error'] != null,
      });
      // Do not invalidate visible result pages for a health-only refresh.
      if (event['reused_index'] != true) revision++;
      unawaited(_loadStatus());
    } else {
      final request = _requests.remove(event['id']);
      if (request == null) return;
      if (event['error'] != null) {
        request.completeError(
          CatalogRequestError(
            event['error'] as String,
            code: event['error_code'] as String?,
            uncertain: event['uncertain'] == true,
          ),
        );
      } else {
        request.complete(event['data'] as RecordMap);
      }
    }
  }

  Future<RecordMap> send(String op, [RecordMap data = const {}]) {
    if (_closed || !ready || _worker == null) {
      return Future.error(StateError('The catalog is unavailable.'));
    }
    final id = ++_next;
    final response = Completer<RecordMap>();
    _requests[id] = response;
    try {
      _worker!.stdin.writeln(jsonEncode({...data, 'op': op, 'id': id}));
    } catch (err) {
      _requests.remove(id);
      response.completeError(err);
    }
    if (op == 'confirm_transaction' || op == 'confirm_repository') {
      return response.future;
    }
    return response.future.timeout(
      Duration(
        seconds: switch (op) {
          'plan_updates' => 120,
          'plan_transaction' || 'plan_repository' => 60,
          _ => 12,
        },
      ),
      onTimeout: () {
        _requests.remove(id);
        throw TimeoutException('The local catalog did not respond.');
      },
    );
  }

  Future<RecordMap> confirmTransaction(String ticket) async {
    if (readOnly || confirming || transactionProviders.isEmpty) {
      throw const CatalogRequestError(
        'Another review is active or package operations are disabled.',
      );
    }
    confirming = true;
    notifyListeners();
    try {
      return await send('confirm_transaction', {'ticket': ticket});
    } finally {
      confirming = false;
      if (!_closed) notifyListeners();
    }
  }

  Future<void> dismissTransaction(String ticket) async {
    if (!ready || _closed) return;
    try {
      await send('dismiss_transaction', {'ticket': ticket});
    } catch (_) {
      // Unused, expired or already discarded tickets never commit.
    }
  }

  Future<void> _loadStatus() async {
    try {
      final result = await send('status');
      if (_closed) return;
      sources = (result['sources'] as List).cast<RecordMap>();
      busy = result['busy'] as bool;
      receipts = (result['receipts'] as List? ?? const []).cast<RecordMap>();
      if (!busy) {
        checkingUpdates = false;
        refreshingRepositories = false;
      }
      notifyListeners();
    } catch (err) {
      _fail(err.toString());
    }
  }

  Future<void> checkUpdatesIfDue() async {
    final last = _lastUpdateRequest;
    final now = DateTime.now();
    if (last != null && now.difference(last) < const Duration(minutes: 2)) {
      return;
    }
    await refresh(updates: true);
  }

  Future<void> refresh({bool updates = false, Set<String>? only}) =>
      _startRefresh('refresh', {
        'updates': updates,
        if (only != null) 'only': only.toList(growable: false),
      }, updates: updates);

  Future<void> refreshRepositories() =>
      _startRefresh('refresh_repositories', const {}, updates: true);

  Future<void> loadPackageAvailability(String query) =>
      _startRefresh('load_package_availability', {'text': query});

  Future<void> waitForRefresh() async {
    final deadline = DateTime.now().add(const Duration(minutes: 2));
    while (ready && !_closed) {
      final status = await send('status');
      if (status['busy'] != true) {
        await _loadStatus();
        return;
      }
      if (DateTime.now().isAfter(deadline)) {
        throw TimeoutException('The local catalog is still reloading.');
      }
      await Future<void>.delayed(const Duration(milliseconds: 300));
    }
  }

  Future<void> recheckOperation(String provider) =>
      _startRefresh('recheck_operation', {'provider': provider});

  Future<void> _startRefresh(
    String operation,
    RecordMap arguments, {
    bool updates = false,
  }) async {
    if (!ready || busy || transactionBusy || _closed) return;
    if (updates) _lastUpdateRequest = DateTime.now();
    checkingUpdates = updates;
    refreshingRepositories = operation == 'refresh_repositories';
    busy = true;
    notifyListeners();
    try {
      final response = await send(operation, arguments);
      if (!_closed && response['started'] == false) {
        busy = false;
        checkingUpdates = false;
        refreshingRepositories = false;
        notifyListeners();
      }
    } catch (err) {
      _fail(err.toString());
    }
  }

  void _fail(String reason) {
    if (_closed || error != null) return;
    ready = false;
    busy = false;
    checkingUpdates = false;
    refreshingRepositories = false;
    error = reason;
    for (final response in _requests.values) {
      response.completeError(
        CatalogRequestError(reason, uncertain: confirming),
      );
    }
    _requests.clear();
    _endWorker();
    notifyListeners();
  }

  void _endWorker() {
    final worker = _worker;
    if (worker == null) return;
    if (confirming || transactionPhase == 'applying') {
      // Closing a window is not permission to kill a live native operation.
      // EOF revokes unsubmitted reviews and lets an in-flight one finish.
      unawaited(
        worker.stdin.close().then<void>((_) {}, onError: (Object _) {}),
      );
    } else {
      worker.kill();
    }
  }

  @override
  void dispose() {
    _closed = true;
    _endWorker();
    for (final response in _requests.values) {
      response.completeError(StateError('Window closed'));
    }
    _requests.clear();
    super.dispose();
  }
}
