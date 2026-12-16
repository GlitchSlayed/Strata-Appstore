// SPDX-License-Identifier: GPL-3.0-only
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:gofr_app_center/profile.dart';

typedef RecordMap = Map<String, dynamic>;

/// One private helper; the protocol has no package-changing command.
class Catalog extends ChangeNotifier {
  Catalog({this.profile});
  final Profile? profile;

  String sourceName(String source) {
    if (source == 'flatpak') return 'Flatpak';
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
  bool fresh(int now) {
    final ok = <String>{};
    for (final source in sources) {
      final synced = source['synced'];
      if (synced is int &&
          synced <= now &&
          now - synced < 120 &&
          source['warning'] == '') {
        ok.add(source['provider'] as String);
      }
    }
    return ok.containsAll({'system', 'flatpak'});
  }

  final _requests = <int, Completer<RecordMap>>{};
  Process? _worker;
  bool _closed = false;
  bool ready = false;
  bool busy = false;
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
      notifyListeners();
      if (fresh(DateTime.now().millisecondsSinceEpoch ~/ 1000)) {
        profile?.mark('cache-fresh');
      } else {
        unawaited(refresh());
      }
    } else if (event['event'] == 'refresh') {
      busy = event['busy'] as bool;
      profile?.mark('catalog-refresh', {
        'provider': event['provider'],
        'count': event['count'],
        'read_ms': event['read_ms'],
        'total_ms': event['total_ms'],
        'failed': event['error'] != null,
      });
      revision++;
      unawaited(_loadStatus());
    } else {
      final request = _requests.remove(event['id']);
      if (request == null) return;
      if (event['error'] != null) {
        request.completeError(StateError(event['error'] as String));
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
    return response.future.timeout(
      const Duration(seconds: 12),
      onTimeout: () {
        _requests.remove(id);
        throw TimeoutException('The local catalog did not respond.');
      },
    );
  }

  Future<void> _loadStatus() async {
    try {
      final result = await send('status');
      if (_closed) return;
      sources = (result['sources'] as List).cast<RecordMap>();
      busy = result['busy'] as bool;
      notifyListeners();
    } catch (err) {
      _fail(err.toString());
    }
  }

  Future<void> refresh({bool updates = false}) async {
    if (!ready || busy || _closed) return;
    busy = true;
    notifyListeners();
    try {
      await send('refresh', {'updates': updates});
    } catch (err) {
      _fail(err.toString());
    }
  }

  void _fail(String reason) {
    if (_closed || error != null) return;
    ready = false;
    busy = false;
    error = reason;
    for (final response in _requests.values) {
      response.completeError(StateError(reason));
    }
    _requests.clear();
    _worker?.kill();
    notifyListeners();
  }

  @override
  void dispose() {
    _closed = true;
    _worker?.kill();
    for (final response in _requests.values) {
      response.completeError(StateError('Window closed'));
    }
    _requests.clear();
    super.dispose();
  }
}
