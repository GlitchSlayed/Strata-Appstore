// SPDX-License-Identifier: GPL-3.0-only
// The only example data is in this test. The installed app never seeds a catalog.
import 'dart:async';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/profile.dart';
import 'package:gofr_app_center/store/store_app.dart';
import 'package:gofr_app_center/store/store_theme.dart';
import 'package:gofr_app_center/widgets/app_card.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class Fixture extends Catalog {
  Fixture({
    super.readOnly,
    this.transactionEnabled = false,
    this.transactionExecutable = true,
    this.ttl = 90,
    this.rpmStale = false,
    this.zeroUpdates = false,
    this.partialUpdates = false,
    this.alternateUpdateVariant = false,
  }) {
    if (transactionEnabled) transactionProviders = {'system', 'flatpak'};
    ready = true;
    sources = [
      {'provider': 'system', 'backend': 'dnf5', 'warning': '', 'synced': null},
      {
        'provider': 'flatpak',
        'backend': 'libflatpak',
        'warning': '',
        'synced': null,
      },
    ];
  }

  final bool transactionEnabled, transactionExecutable, rpmStale;
  final bool zeroUpdates, partialUpdates, alternateUpdateVariant;
  bool failNextSearch = false;
  bool reverseVariants = false;

  void refreshVariants() {
    reverseVariants = true;
    revision++;
    notifyListeners();
  }

  final int ttl;
  final operations = <String>[];
  final sent = <RecordMap>[];
  final windowProtection = <bool>[];
  final transactionDone = Completer<RecordMap>();
  static const fakeTicket = 'test-only-never-native-commit-000';
  final terms = <String>[];
  final delayed = Completer<RecordMap>();
  static const kernelPackage = <String, dynamic>{
    'id': 'package:kernel-6.13',
    'name': 'kernel',
    'package_id': 'kernel;6.13;x86_64;installed:fedora',
    'version': '6.13',
    'arch': 'x86_64',
    'origin': 'fedora',
    'provider': 'system',
    'kind': 'rpm',
    'scope': 'system:x86_64',
    'installed': true,
    'update': '6.14',
    'writable': false,
  };
  static const examples = [
    ('GIMP', 'Retouch photos and create original artwork.', 'gimp'),
    (
      'Kdenlive',
      'Cut video and mix sound on a multitrack timeline.',
      'kdenlive',
    ),
    (
      'KiCad',
      'Design electronic circuits and printed circuit boards.',
      'kicad',
    ),
    ('OpenSCAD', 'Build 3D models by writing code.', 'openscad'),
    ('Mousepad', 'Quickly edit text and source files.', 'org.xfce.mousepad'),
    ('Thunar', 'Manage your files and folders.', 'org.xfce.thunar'),
    ('Chromium', 'Browse the web.', 'chromium'),
    ('Terminal', 'Work with a command line.', 'org.xfce.terminal'),
  ];

  @override
  Future<RecordMap> send(String op, [RecordMap data = const {}]) async {
    operations.add(op);
    sent.add({'op': op, ...data});
    switch (op) {
      case 'refresh':
        if (data['updates'] == true) {
          sources[0].addAll(
            zeroUpdates
                ? {
                    'update_state': 'complete',
                    'app_updates': 0,
                    'other_updates': 0,
                  }
                : {'update_state': 'unavailable'},
          );
          sources[1].addAll({
            'update_state': partialUpdates ? 'partial' : 'complete',
            'app_updates': zeroUpdates ? 0 : 1,
            'other_updates': zeroUpdates ? 0 : 1,
          });
        }
        return {'started': false};
      case 'packages':
        return {
          'rows': <RecordMap>[kernelPackage],
          'more': false,
        };
      case 'package_details':
        return {
          'variants': <RecordMap>[kernelPackage],
        };
      case 'load_package_availability':
      case 'refresh_repositories':
      case 'recheck_operation':
        return {'started': false};
      case 'search':
        final term = data['text'] as String;
        terms.add(term);
        if (failNextSearch) {
          failNextSearch = false;
          throw const CatalogRequestError('Temporary catalog error.');
        }
        if (term == 'delay') return delayed.future;
        return {
          'more': false,
          if (data['feature'] == true)
            'feature': <RecordMap>[
              for (final item in [examples[0], examples[2], examples[3]])
                {'id': item.$3, 'name': item.$1, 'icon': iconPath(item.$3)},
            ],
          'rows': <RecordMap>[
            for (final (index, item) in examples.indexed)
              if ((item.$1.toLowerCase().contains(term.toLowerCase()) ||
                      term == 'graphics' && [0, 2, 3].contains(index)) &&
                  (data['view'] == 'all' ||
                      (data['view'] == 'installed' && index % 3 == 0) ||
                      (data['view'] == 'updates' &&
                          !zeroUpdates &&
                          index == 3)) &&
                  (data['source'] != 'flatpak' || index < 4))
                {
                  'id': item.$3,
                  'name': item.$1,
                  'summary': item.$2,
                  'icon': iconPath(item.$3),
                  'sources': ['system', if (index < 4) 'flatpak'],
                  'installed': index % 3 == 0,
                  'update': index == 3,
                },
          ],
        };
      case 'details':
        final sample = examples.firstWhere((e) => e.$3 == data['app']);
        return {
          'variants': <RecordMap>[
            for (final flat in reverseVariants ? [true, false] : [false, true])
              {
                'component': sample.$3,
                'name': sample.$1,
                'summary': sample.$2,
                'description': '',
                'developer': '',
                'license': '',
                'icon': iconPath(sample.$3),
                'provider': flat ? 'flatpak' : 'system',
                'origin': flat ? 'flathub' : 'fedora',
                'scope': flat ? 'user' : 'system:x86_64',
                'package': flat ? 'app/org.gimp.GIMP/x86_64/stable' : 'gimp',
                'installed':
                    !flat ||
                    (alternateUpdateVariant && sample.$3 == 'openscad'),
                'stale': !flat && rpmStale,
                'version': '',
                'backend': flat ? 'libflatpak' : 'dnf5',
                'variant': flat ? 'flat' : 'system',
                'update':
                    flat && alternateUpdateVariant && sample.$3 == 'openscad'
                    ? '2026.1'
                    : null,
                'metadata_id': 'system/package/fedora/gimp/stable',
                if (flat)
                  'screenshots': [
                    {
                      'caption': 'Original editor layout',
                      'url': 'https://media.example.test/gimp.png',
                    },
                  ],
              },
          ],
        };
      case 'plan_updates':
        return {
          'application': '2 software updates',
          'backend': '',
          'provider': 'batch',
          'scope': '',
          'action': 'update',
          'note': 'Each app source verifies its reviewed changes.',
          'changes': [
            for (final (name, provider, scope, version) in [
              ('Editor', 'system', 'system:x86_64', '47'),
              ('Viewer', 'flatpak', 'user', 'abcdef'),
            ])
              {
                'name': name,
                'target': name,
                'provider': provider,
                'scope': scope,
                'action': 'update',
                'primary': true,
                'arch': 'x86_64',
                'branch': '',
                'origin': 'updates',
                'version': version,
                'previous_version': '',
              },
          ],
          'executable': true,
          'ticket': fakeTicket,
          'valid_seconds': 90,
        };
      case 'plan_transaction':
        final system = data['variant'] == 'system';
        final action = data['action'] as String;
        final pkg = system
            ? 'gimp;3.0-1;x86_64;fedora'
            : 'app/org.gimp.GIMP/x86_64/stable';
        return {
          'application': 'GIMP',
          'backend': system ? 'PackageKit · DNF5' : 'libflatpak',
          'provider': system ? 'system' : 'flatpak',
          'scope': system ? 'system:x86_64' : 'user',
          'action': action,
          'note': transactionExecutable
              ? 'Flatpak rechecks this exact plan before deploying.'
              : 'This plan is review-only.',
          'changes': [
            {
              'name': system ? 'gimp' : 'org.gimp.GIMP',
              'action': action,
              'target': pkg,
              'primary': true,
              'arch': 'x86_64',
              'branch': system ? '' : 'stable',
              'origin': system ? 'fedora' : 'flathub',
              'version': system ? '3.0-1' : 'ab18f3f200000000000000000000000000000000000000000000000000000000',
              'previous_version': system ? '2.10-1' : '',
            },
            if (action == 'install')
              {
                'name': 'org.gnome.Platform',
                'action': 'install',
                'target': 'runtime/org.gnome.Platform/x86_64/47',
                'primary': false,
                'arch': 'x86_64',
                'branch': '47',
                'origin': 'flathub',
                'version': 'cfefe40f00000000000000000000000000000000000000000000000000000000',
                'previous_version': '',
              },
          ],
          'dependency_count': action == 'install' ? 1 : 0,
          'download_bytes': action == 'install' ? 48729328 : 0,
          'executable': transactionExecutable,
          'ticket': transactionExecutable ? fakeTicket : null,
          'valid_seconds': transactionExecutable ? ttl : null,
        };
      case 'confirm_transaction':
        transactionPhase = 'applying';
        transactionPercentage = 37;
        notifyListeners();
        return transactionDone.future;
      case 'dismiss_transaction':
        return {'dismissed': true};
      case 'preview':
        return {
          'target': 'app/org.gimp.GIMP/x86_64/stable',
          'scope': 'user',
          'executable': false,
        };
      default:
        throw StateError('Unexpected operation: ' + op);
    }
  }

  String iconPath(String name) {
    final root = Platform.environment['GOFR_TEST_ICONS'];
    return root == null ? '' : root + '/' + name + '.png';
  }
}

Future<(GlobalKey, Fixture)> open(
  WidgetTester tester, {
  double width = 1240,
  double height = 840,
  double textScale = 1,
  Fixture? sample,
}) async {
  final fixture = sample ?? Fixture();
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = Size(width, height);
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.platformDispatcher.clearPlatformBrightnessTestValue);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const methods = MethodChannel('yaru_window');
  messenger.setMockMethodCallHandler(methods, (call) async {
    if (call.method == 'setClosable') {
      fixture.windowProtection.add((call.arguments as List).last as bool);
    }
    if (call.method == 'state') {
      return <String, dynamic>{
        'active': true,
        'closable': true,
        'maximizable': true,
        'minimizable': true,
        'visible': true,
      };
    }
    return null;
  });
  addTearDown(() => messenger.setMockMethodCallHandler(methods, null));
  const channel = MethodChannel('yaru_window/events');
  messenger.setMockMethodCallHandler(channel, (call) async => null);
  addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
  if (Platform.environment.containsKey('GOFR_TEST_ICONS')) {
    await tester.pumpWidget(
      const Directionality(textDirection: TextDirection.ltr, child: SizedBox()),
    );
    final context = tester.element(find.byType(SizedBox));
    await tester.runAsync(
      () => Future.wait([
        for (final item in Fixture.examples)
          precacheImage(
            ResizeImage(FileImage(File(fixture.iconPath(item.$3))), width: 112),
            context,
          ),
      ]).timeout(const Duration(seconds: 10)),
    );
  }
  final key = GlobalKey();
  final blue = Platform.environment['GOFR_TEST_THEME'] == 'adwaita-teal';
  await tester.pumpWidget(
    RepaintBoundary(
      key: key,
      child: Stack(
        textDirection: TextDirection.ltr,
        children: [
          if (blue)
            StoreApp(
              catalog: fixture,
              profile: Profile(),
              themeData: const YaruThemeData(variant: YaruVariant.adwaitaTeal),
            )
          else
            StoreApp(catalog: fixture, profile: Profile()),
          Positioned(
            left: 20,
            bottom: 22,
            child: IgnorePointer(
              child: Text(
                fixture.transactionEnabled
                    ? 'SAMPLE CATALOG · MOCK PACKAGE SERVICE'
                    : blue
                    ? 'SAMPLE CATALOG\nYARU · ADWAITA TEAL'
                    : 'SAMPLE CATALOG\nYARU · ADWAITA BLUE',
                textDirection: TextDirection.ltr,
                style: const TextStyle(
                  fontSize: 11,
                  color: Color(0xffadbac7),
                  letterSpacing: 1.2,
                ),
              ),
            ),
          ),
        ],
      ),
    ),
  );
  await tester.pumpAndSettle();
  return (key, fixture);
}

Future<void> capture(WidgetTester tester, GlobalKey key, String name) async {
  final destination = Platform.environment['GOFR_CAPTURE_DIR'];
  if (destination == null || destination.isEmpty) return;
  await tester.runAsync(
    () => Future<void>.delayed(const Duration(milliseconds: 180)),
  );
  await tester.pumpAndSettle();
  final boundary =
      key.currentContext!.findRenderObject()! as RenderRepaintBoundary;
  await tester.runAsync(() async {
    final image = await boundary.toImage(pixelRatio: 1.25);
    final data = await image.toByteData(format: ui.ImageByteFormat.png);
    final file = File(destination + '/' + name + '.png');
    await file.create(exclusive: true);
    await file.writeAsBytes(data!.buffer.asUint8List(), flush: true);
    image.dispose();
  });
}

Future<(GlobalKey, Fixture)> openReview(
  WidgetTester tester, {
  bool executable = true,
  int lifetime = 90,
  bool system = false,
}) async {
  final result = await open(
    tester,
    sample: Fixture(
      transactionEnabled: true,
      transactionExecutable: executable,
      ttl: lifetime,
    ),
  );
  await tester.tap(find.text('GIMP'));
  await tester.pumpAndSettle();
  if (!system) {
    await tester.tap(find.textContaining('flathub'));
    await tester.pumpAndSettle();
  }
  await tester.tap(find.text(system ? 'Review removal' : 'Review install'));
  await tester.pumpAndSettle();
  return result;
}

void main() {
  const confirmKey = ValueKey('confirm-package-changes');

  testWidgets(
    'shows exact reviewed Flatpak and dependency; cancel does not apply',
    (tester) async {
      final (key, fixture) = await openReview(tester);
      expect(find.text('Install GIMP'), findsOneWidget);
      expect(find.textContaining('Current user'), findsOneWidget);
      expect(find.textContaining('Dependencies: 1'), findsOneWidget);
      expect(
        find.textContaining('flathub  ·  x86_64  ·  stable'),
        findsOneWidget,
      );
      expect(find.text('Install org.gnome.Platform'), findsOneWidget);
      expect(
        find.textContaining('cfefe40f', findRichText: true),
        findsOneWidget,
      );
      expect(
        fixture.operations.where((s) => s == 'confirm_transaction'),
        isEmpty,
      );
      await tester.tap(find.text('Details').first);
      await tester.pumpAndSettle();
      expect(find.text('Exact commit'), findsOneWidget);
      expect(find.textContaining('ab18f3f2', findRichText: true), findsWidgets);
      await tester.tap(find.text('Close'));
      await tester.pumpAndSettle();
      await capture(tester, key, 'GOFR-Transaction-Review');
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(fixture.operations, [
        'search',
        'details',
        'plan_transaction',
        'dismiss_transaction',
      ]);
      expect(fixture.sent.last['ticket'], Fixture.fakeTicket);
    },
  );

  testWidgets('confirm is explicit, consumed once and guarded while applying', (
    tester,
  ) async {
    final (_, fixture) = await openReview(tester);
    final button = find.byKey(confirmKey);
    await tester.ensureVisible(button);
    await tester.tap(button);
    await tester.tap(button);
    await tester.pump(const Duration(milliseconds: 250));
    expect(
      fixture.operations.where((s) => s == 'confirm_transaction').length,
      1,
    );
    expect(fixture.sent.last, {
      'op': 'confirm_transaction',
      'ticket': Fixture.fakeTicket,
    });
    expect(fixture.confirming, isTrue);
    expect(find.text('Applying the reviewed change…'), findsOneWidget);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pump();
    expect(find.text('Applying the reviewed change…'), findsOneWidget);
    expect(fixture.windowProtection, [false]);
    fixture.transactionDone.complete({'status': 'applied'});
    await tester.pumpAndSettle();
    expect(fixture.confirming, isFalse);
    expect(fixture.windowProtection, [false, true]);
    expect(
      find.textContaining('Applied changes were verified'),
      findsOneWidget,
    );
    expect(find.byKey(confirmKey), findsNothing);
  });

  testWidgets('uncertain native completion does not retry or report success', (
    tester,
  ) async {
    final (_, fixture) = await openReview(tester);
    final button = find.byKey(confirmKey);
    await tester.ensureVisible(button);
    await tester.tap(button);
    await tester.pump();
    fixture.transactionDone.completeError(
      const CatalogRequestError('Connection lost.', uncertain: true),
    );
    await tester.pumpAndSettle();
    expect(find.textContaining('state may have changed'), findsOneWidget);
    expect(find.textContaining('Applied changes were verified'), findsNothing);
    expect(find.byKey(confirmKey), findsNothing);
    expect(
      fixture.operations.where((s) => s == 'confirm_transaction').length,
      1,
    );
  });

  testWidgets('review-only RPM removal shows plan but no confirm', (
    tester,
  ) async {
    final (_, fixture) = await openReview(
      tester,
      system: true,
      executable: false,
    );
    expect(find.text('Remove GIMP'), findsOneWidget);
    expect(
      find.textContaining('System packages  ·  PackageKit'),
      findsOneWidget,
    );
    expect(find.textContaining('review-only'), findsOneWidget);
    expect(find.byKey(confirmKey), findsNothing);
    expect(fixture.operations.contains('confirm_transaction'), isFalse);
  });

  testWidgets(
    'stale RPM state is labeled and blocks review without blocking Flatpak',
    (tester) async {
      final (_, fixture) = await open(
        tester,
        sample: Fixture(transactionEnabled: true, rpmStale: true),
      );
      await tester.tap(find.text('GIMP'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Last verified installation'), findsOneWidget);
      expect(find.text('Review removal'), findsNothing);
      expect(find.text('Review update'), findsNothing);
      expect(fixture.operations.contains('plan_transaction'), isFalse);
      await tester.tap(find.textContaining('flathub'));
      await tester.pumpAndSettle();
      expect(find.text('Review install'), findsOneWidget);
    },
  );

  testWidgets('expired review removes confirmation without changing software', (
    tester,
  ) async {
    final (_, fixture) = await openReview(tester, lifetime: 3);
    expect(find.byKey(confirmKey), findsOneWidget);
    await tester.pump(const Duration(seconds: 4));
    expect(find.byKey(confirmKey), findsNothing);
    expect(find.textContaining('plan has expired'), findsOneWidget);
    expect(fixture.operations.contains('confirm_transaction'), isFalse);
  });

  test(
    'normal launch accepts providers; explicit read-only refuses apply',
    () async {
      final normal = Fixture(transactionEnabled: true);
      addTearDown(normal.dispose);
      expect(normal.readOnly, isFalse);
      expect(normal.supportsTransactionPlan('system'), isTrue);
      expect(normal.supportsTransactionPlan('flatpak'), isTrue);

      final readOnly = Fixture(readOnly: true, transactionEnabled: true);
      addTearDown(readOnly.dispose);
      expect(readOnly.supportsTransactionPlan('system'), isFalse);
      expect(readOnly.supportsTransactionPlan('flatpak'), isFalse);
      await expectLater(
        readOnly.confirmTransaction(Fixture.fakeTicket),
        throwsA(isA<CatalogRequestError>()),
      );
      expect(readOnly.operations, isEmpty);
    },
  );

  test('reuse recent snapshots with a shorter warning backoff', () {
    final c = Fixture();
    addTearDown(c.dispose);
    expect(c.fresh(500), isFalse);
    for (final s in c.sources) {
      s['synced'] = 400;
    }
    expect(c.fresh(500), isTrue);
    expect(c.fresh(520), isFalse);
    expect(c.fresh(399), isFalse);
    c.sources[1]['warning'] = 'no local data';
    expect(c.fresh(500), isFalse);
    expect(c.staleProviders(500), {'flatpak'});
    c.sources[1]['synced'] = 490;
    expect(c.fresh(500), isTrue);
    expect(c.fresh(510), isFalse);
    expect(c.sourceName('system'), 'RPM');
    c.sources.first['backend'] = 'aptcc';
    expect(c.sourceName('system'), 'DEB');
    c.sources.first['backend'] = 'unknown';
    expect(c.sourceName('system'), 'System');
    expect(c.sourceName('flatpak'), 'Flatpak');
  });

  testWidgets('selecting Flatpak filters availability and keeps app identity', (
    tester,
  ) async {
    await open(tester);
    await tester.tap(find.text('Flatpak').first);
    await tester.pumpAndSettle();
    expect(find.text('Mousepad'), findsNothing);
    expect(find.text('GIMP'), findsOneWidget);
    await tester.tap(find.text('GIMP'));
    await tester.pumpAndSettle();
    expect(find.text('Review install'), findsOneWidget);
    expect(find.text('Review removal'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Updates checks both providers without applying anything', (
    tester,
  ) async {
    final (_, fixture) = await open(tester);
    await tester.tap(find.text('Updates').first);
    await tester.pumpAndSettle();
    expect(find.text('OpenSCAD'), findsOneWidget);
    expect(find.text('GIMP'), findsNothing);
    expect(
      find.textContaining('PackageKit updates unavailable'),
      findsOneWidget,
    );
    expect(find.textContaining('Flatpak: 1 app, 1 runtime'), findsOneWidget);
    expect(fixture.sent.where((r) => r['op'] == 'refresh').toList(), [
      {'op': 'refresh', 'updates': true},
    ]);
    expect(
      fixture.operations.every((op) => op == 'search' || op == 'refresh'),
      isTrue,
    );
  });
  testWidgets('real app cards, source selection and review only', (
    tester,
  ) async {
    final (key, fixture) = await open(tester);
    expect(find.text('GIMP'), findsOneWidget);
    expect(find.text('KiCad'), findsOneWidget);
    expect(find.byType(ChoiceChip), findsNWidgets(3));
    expect(find.byType(YaruSearchField), findsOneWidget);
    final context = tester.element(
      find.byKey(const ValueKey('catalog-search')),
    );
    final theme = Theme.of(context);
    final yaru = YaruTheme.of(context);
    expect(theme.brightness, Brightness.dark);
    expect(
      yaru.variant,
      Platform.environment['GOFR_TEST_THEME'] == 'adwaita-teal'
          ? YaruVariant.adwaitaTeal
          : YaruVariant.adwaitaBlue,
    );
    expect(theme.colorScheme.primary, yaru.darkTheme.colorScheme.primary);
    expect(
      theme.textTheme.bodyMedium?.fontFamily,
      yaru.darkTheme.textTheme.bodyMedium?.fontFamily,
    );
    print(
      'YARU readback variant=' +
          (yaru.variant?.name ?? 'fallback') +
          ' primary=' +
          theme.colorScheme.primary.toARGB32().toRadixString(16) +
          ' base=' +
          theme.scaffoldBackgroundColor.toARGB32().toRadixString(16) +
          ' font=' +
          (theme.textTheme.bodyMedium?.fontFamily ?? 'none'),
    );
    await capture(tester, key, 'GOFR-Yaru-Explore');
    await tester.tap(find.text('GIMP'));
    await tester.pumpAndSettle();
    expect(find.text('Available sources'), findsOneWidget);
    expect(find.byType(YaruRadioListTile<int>), findsNWidgets(2));
    expect(find.byType(AlertDialog), findsNothing);
    await tester.tap(find.textContaining('flathub'));
    await tester.pumpAndSettle();
    expect(find.text('Review install'), findsOneWidget);
    expect(find.text('AppStream source ID'), findsOneWidget);
    expect(
      find.textContaining(
        'Original editor layout\nhttps://media.example.test/gimp.png',
      ),
      findsOneWidget,
    );
    await capture(tester, key, 'GOFR-Yaru-Sources');
    await tester.tap(find.text('Review install'));
    await tester.pumpAndSettle();
    expect(find.textContaining('No changes were made.'), findsOneWidget);
    expect(fixture.operations, ['search', 'details', 'preview']);
    await tester.tap(find.byType(YaruBackButton).first);
    await tester.pumpAndSettle();
    expect(find.byType(YaruSearchField), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'typing coalesces, stale completion never replaces latest results',
    (tester) async {
      final (_, fixture) = await open(tester, width: 900);
      final field = find.byKey(const ValueKey('catalog-search'));
      await tester.enterText(field, 'delay');
      await tester.pump(const Duration(milliseconds: 75));
      await tester.enterText(field, 'gim');
      await tester.pump(const Duration(milliseconds: 15));
      await tester.enterText(field, 'kden');
      await tester.pump(const Duration(milliseconds: 75));
      await tester.pump();
      expect(fixture.terms, ['', 'delay', 'kden']);
      fixture.delayed.complete({'rows': <RecordMap>[], 'more': false});
      await tester.pumpAndSettle();
      expect(find.text('Kdenlive'), findsOneWidget);
      expect(find.text('GIMP'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('installed filter and source health use separate pages', (
    tester,
  ) async {
    await open(tester);
    await tester.tap(find.text('Installed').first);
    await tester.pumpAndSettle();
    expect(find.text('GIMP'), findsOneWidget);
    expect(find.text('KiCad'), findsNothing);
    await tester.tap(find.text('Sources').first);
    await tester.pumpAndSettle();
    expect(find.textContaining('dnf5'), findsOneWidget);
    expect(find.textContaining('libflatpak'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'Discover changes from two columns to one and supports large text',
    (tester) async {
      await open(tester, textScale: 1.8);
      final cards = find.byType(AppCard);
      expect(
        tester.getTopLeft(cards.at(0)).dy,
        tester.getTopLeft(cards.at(1)).dy,
      );

      tester.view.physicalSize = const Size(800, 600);
      await tester.pumpAndSettle();
      final catalog = find.byKey(const ValueKey('app-grid'));
      final scrollable = find
          .descendant(of: catalog, matching: find.byType(Scrollable))
          .first;
      final label = find.text('GIMP');
      await tester.scrollUntilVisible(label, 120, scrollable: scrollable);
      await tester.pumpAndSettle();
      final card = find.ancestor(of: label, matching: cards);
      expect(tester.getSize(card).width, tester.getSize(catalog).width - 48);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('search and provider survive returning from details', (
    tester,
  ) async {
    final (_, fixture) = await open(tester);
    await tester.tap(find.widgetWithText(ChoiceChip, 'Flatpak'));
    await tester.pumpAndSettle();
    final field = find.byKey(const ValueKey('catalog-search'));
    await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.keyF);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await tester.pump();
    final editable = find.descendant(
      of: field,
      matching: find.byType(EditableText),
    );
    expect(tester.widget<EditableText>(editable).focusNode.hasFocus, isTrue);
    await tester.enterText(field, 'gim');
    await tester.pumpAndSettle(const Duration(milliseconds: 80));
    expect(find.text('Graphics & design'), findsNothing);
    await tester.tap(find.text('GIMP'));
    await tester.pumpAndSettle();

    await tester.sendKeyDownEvent(LogicalKeyboardKey.altLeft);
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.altLeft);
    await tester.pumpAndSettle();
    expect(find.text('gim'), findsOneWidget);
    expect(
      tester
          .widget<ChoiceChip>(find.widgetWithText(ChoiceChip, 'Flatpak'))
          .selected,
      isTrue,
    );
    expect(find.text('GIMP'), findsOneWidget);
    expect(fixture.terms.last, 'gim');

    await tester.tap(field);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle(const Duration(milliseconds: 80));
    expect(fixture.terms.last, '');
    expect(find.text('Graphics & design'), findsOneWidget);
  });

  testWidgets('returning from an app keeps the catalog scroll offset', (
    tester,
  ) async {
    await open(tester, width: 890, height: 600);
    final catalog = find.byKey(const ValueKey('app-grid'));
    final app = find.text('Chromium');
    await tester.scrollUntilVisible(
      app,
      170,
      scrollable: find
          .descendant(of: catalog, matching: find.byType(Scrollable))
          .first,
    );
    final view = tester.widget<CustomScrollView>(catalog);
    final offset = view.controller!.offset;
    await tester.tap(app);
    await tester.pumpAndSettle();
    await tester.tap(find.byType(YaruBackButton).first);
    await tester.pumpAndSettle();
    expect(view.controller!.offset, offset);
  });

  testWidgets('failed searches can be retried with the same query', (
    tester,
  ) async {
    final (_, fixture) = await open(tester);
    fixture.failNextSearch = true;
    await tester.enterText(find.byKey(const ValueKey('catalog-search')), 'gim');
    await tester.pumpAndSettle(const Duration(milliseconds: 80));
    expect(find.text('Could not load apps.'), findsOneWidget);
    expect(find.text('No apps match this search.'), findsNothing);
    await tester.tap(find.text('Retry'));
    await tester.pumpAndSettle();
    expect(fixture.terms.skip(1), ['gim', 'gim']);
    expect(find.text('GIMP'), findsOneWidget);
  });

  testWidgets('updates only reports up to date for a complete provider check', (
    tester,
  ) async {
    await open(
      tester,
      sample: Fixture(zeroUpdates: true, partialUpdates: true),
    );
    await tester.tap(find.text('Updates').first);
    await tester.pumpAndSettle();
    expect(find.text('Up to date'), findsNothing);
    expect(find.textContaining('Flatpak: Incomplete check'), findsOneWidget);

    await tester.tap(find.widgetWithText(ChoiceChip, 'RPM'));
    await tester.pumpAndSettle();
    expect(find.text('Up to date'), findsOneWidget);
  });

  testWidgets(
    'Updates opens the matching variant and preserves it after refresh',
    (tester) async {
      final (_, fixture) = await open(
        tester,
        sample: Fixture(alternateUpdateVariant: true),
      );
      await tester.tap(find.text('Updates').first);
      await tester.pumpAndSettle();
      await tester.tap(find.text('OpenSCAD'));
      await tester.pumpAndSettle();
      expect(find.text('Review update'), findsOneWidget);

      fixture.refreshVariants();
      await tester.pumpAndSettle();
      await tester.tap(find.text('Review update'));
      await tester.pumpAndSettle();
      expect(fixture.sent.last['variant'], 'flat');
    },
  );

  testWidgets('read-only mode keeps package actions in preview', (
    tester,
  ) async {
    final (_, fixture) = await open(
      tester,
      sample: Fixture(readOnly: true, transactionEnabled: true),
    );
    await tester.tap(find.text('GIMP'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Read-only launch'), findsOneWidget);
    await tester.tap(find.text('Review removal'));
    await tester.pumpAndSettle();
    expect(fixture.operations, contains('preview'));
    expect(fixture.operations, isNot(contains('plan_transaction')));
    expect(find.byKey(confirmKey), findsNothing);
  });
  testWidgets(
    'Update actions distinguish repository refresh from cached discovery',
    (tester) async {
      final (_, fixture) = await open(tester);
      await tester.tap(find.text('Updates').first);
      await tester.pumpAndSettle();
      expect(fixture.operations, contains('refresh'));
      expect(fixture.operations, isNot(contains('refresh_repositories')));
      await tester.tap(find.text('Refresh repositories'));
      await tester.pumpAndSettle();
      expect(fixture.operations, contains('refresh_repositories'));

      final packages = find.text('Package and runtime updates');
      await tester.ensureVisible(packages);
      await tester.pumpAndSettle();
      await tester.tap(packages);
      await tester.pumpAndSettle();
      expect(fixture.operations, contains('packages'));
      expect(find.text('kernel'), findsOneWidget);
    },
  );

  testWidgets('Packages opens an exact package without AppStream metadata', (
    tester,
  ) async {
    final (_, fixture) = await open(tester);
    await tester.tap(find.text('Packages').first);
    await tester.pumpAndSettle();
    expect(fixture.operations, contains('packages'));
    await tester.tap(find.text('kernel'));
    await tester.pumpAndSettle();
    expect(fixture.operations, contains('package_details'));
    expect(find.text('kernel;6.13;x86_64;installed:fedora'), findsOneWidget);
    expect(find.text('Review removal'), findsNothing);
  });

  testWidgets('Uncertain outcomes offer a read-only installed-state check', (
    tester,
  ) async {
    final fixture = Fixture()
      ..receipts = [
        {'provider': 'system', 'application': 'GIMP', 'state': 'submitted'},
      ];
    await open(tester, sample: fixture);
    await tester.tap(find.text('Sources').first);
    await tester.pumpAndSettle();
    expect(find.text('Completion could not be verified.'), findsOneWidget);
    await tester.tap(find.text('Recheck installed state'));
    await tester.pumpAndSettle();
    expect(fixture.sent.last, {
      'op': 'recheck_operation',
      'provider': 'system',
    });
  });
  testWidgets('Update All reviews the batch before sending a confirmation', (
    tester,
  ) async {
    final (_, fixture) = await open(
      tester,
      sample: Fixture(transactionEnabled: true),
    );
    await tester.tap(find.text('Updates').first);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Update All'));
    await tester.pumpAndSettle();
    expect(find.text('2 software updates'), findsOneWidget);
    expect(find.text('Update Editor'), findsOneWidget);
    expect(find.text('Update Viewer'), findsOneWidget);
    expect(fixture.operations, contains('plan_updates'));
    expect(fixture.operations, isNot(contains('confirm_transaction')));
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(fixture.operations, contains('dismiss_transaction'));
  });
  testWidgets('Adwaita card text has readable contrast in light and dark', (
    tester,
  ) async {
    await open(tester);
    for (final brightness in [Brightness.dark, Brightness.light]) {
      tester.platformDispatcher.platformBrightnessTestValue = brightness;
      await tester.pumpAndSettle();
      final theme = Theme.of(tester.element(find.byType(AppCard).first));
      expect(theme.brightness, brightness);
      final colors = [
        theme.storeSurface.computeLuminance(),
        theme.storeSecondaryText.computeLuminance(),
      ]..sort();
      expect(
        (colors.last + .05) / (colors.first + .05),
        greaterThanOrEqualTo(4.5),
      );
    }
  });
}
