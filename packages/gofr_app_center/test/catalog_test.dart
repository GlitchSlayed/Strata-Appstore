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
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class Fixture extends Catalog {
  Fixture() {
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

  final operations = <String>[];
  final terms = <String>[];
  final delayed = Completer<RecordMap>();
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
    switch (op) {
      case 'search':
        final term = data['text'] as String;
        terms.add(term);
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
                      (data['view'] == 'updates' && index == 3)) &&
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
            for (final flat in [false, true])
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
                'installed': !flat,
                'version': '',
                'backend': flat ? 'libflatpak' : 'dnf5',
                'variant': flat ? 'flat' : 'system',
                'update': null,
              },
          ],
        };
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
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = Size(width, 840);
  tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.platformDispatcher.clearPlatformBrightnessTestValue);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const methods = MethodChannel('yaru_window');
  messenger.setMockMethodCallHandler(
    methods,
    (call) async => call.method == 'state'
        ? <String, dynamic>{
            'active': true,
            'closable': true,
            'maximizable': true,
            'minimizable': true,
            'visible': true,
          }
        : null,
  );
  addTearDown(() => messenger.setMockMethodCallHandler(methods, null));
  const channel = MethodChannel('yaru_window/events');
  messenger.setMockMethodCallHandler(channel, (call) async => null);
  addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
  final fixture = Fixture();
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
  final blue = Platform.environment['GOFR_TEST_THEME'] == 'adwaita-blue';
  await tester.pumpWidget(
    RepaintBoundary(
      key: key,
      child: Stack(
        textDirection: TextDirection.ltr,
        children: [
          StoreApp(
            catalog: fixture,
            profile: Profile(),
            themeData: YaruThemeData(
              variant: blue ? YaruVariant.adwaitaBlue : null,
            ),
          ),
          Positioned(
            left: 20,
            bottom: 22,
            child: IgnorePointer(
              child: Text(
                blue
                    ? 'SAMPLE CATALOG\nYARU · ADWAITA BLUE'
                    : 'SAMPLE CATALOG\nYARU · DEFAULT DARK',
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

void main() {
  test('reuse only complete recent snapshots, recognize enrolled backends', () {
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

  testWidgets('Updates is a local snapshot, never an update action', (
    tester,
  ) async {
    final (_, fixture) = await open(tester);
    await tester.tap(find.text('Updates').first);
    await tester.pumpAndSettle();
    expect(find.text('OpenSCAD'), findsOneWidget);
    expect(find.text('GIMP'), findsNothing);
    expect(find.textContaining('Cached results only.'), findsOneWidget);
    expect(fixture.operations.every((op) => op == 'search'), isTrue);
  });
  testWidgets('real app cards, source selection and review only', (
    tester,
  ) async {
    final (key, fixture) = await open(tester);
    expect(find.text('GIMP'), findsOneWidget);
    expect(find.text('KiCad'), findsOneWidget);
    expect(find.byType(YaruTabBar), findsOneWidget);
    expect(find.byType(YaruSearchField), findsOneWidget);
    final context = tester.element(
      find.byKey(const ValueKey('catalog-search')),
    );
    final theme = Theme.of(context);
    final yaru = YaruTheme.of(context);
    expect(theme.brightness, Brightness.dark);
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
}
