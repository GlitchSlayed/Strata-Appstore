// SPDX-License-Identifier: GPL-3.0-only
import 'dart:async';

import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/profile.dart';
import 'package:gofr_app_center/store/store_app.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

Future<void> main(List<String> args) async {
  WidgetsFlutterBinding.ensureInitialized();
  final profile = Profile()..mark('dart-entry');
  profile.watchFrames();
  final catalog = Catalog(
    profile: profile,
    readOnly: args.contains('--read-only'),
  );
  unawaited(catalog.start());
  await YaruWindowTitleBar.ensureInitialized();
  final index = args.indexOf('--search');
  runApp(
    StoreApp(
      catalog: catalog,
      profile: profile,
      initialQuery: index >= 0 && index + 1 < args.length
          ? args[index + 1]
          : '',
      initialIndex: args.contains('--installed')
          ? 1
          : args.contains('--updates')
          ? 2
          : args.contains('--packages')
          ? 3
          : 0,
    ),
  );
}
