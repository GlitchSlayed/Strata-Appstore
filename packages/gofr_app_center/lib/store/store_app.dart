// GOFR port of Ubuntu App Center's StoreApp. GPL-3.0-only.
import 'dart:async';
import 'dart:ui';

import 'package:flutter/gestures.dart' show kBackMouseButton;
import 'package:flutter/services.dart';
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/layout.dart';
import 'package:gofr_app_center/profile.dart';
import 'package:gofr_app_center/store/catalog_page.dart';
import 'package:gofr_app_center/store/store_pages.dart';
import 'package:gofr_app_center/store/store_theme.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class StoreApp extends StatefulWidget {
  const StoreApp({
    required this.catalog,
    required this.profile,
    this.themeData = const YaruThemeData(variant: YaruVariant.adwaitaBlue),
    this.initialQuery = '',
    this.initialIndex = 0,
    super.key,
  });

  final Catalog catalog;
  final YaruThemeData themeData;
  final Profile profile;
  final String initialQuery;
  final int initialIndex;

  @override
  State<StoreApp> createState() => _StoreAppState();
}

class _StoreAppState extends State<StoreApp> with WidgetsBindingObserver {
  final navigator = GlobalKey<NavigatorState>();
  final details = GlobalKey<NavigatorState>();
  final pages = List.generate(
    sections.length,
    (_) => GlobalKey<CatalogPageState>(),
  );
  late Locale locale;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    locale = WidgetsBinding.instance.platformDispatcher.locale;
    widget.profile.afterFrame('shell-built');
  }

  @override
  void didChangeLocales(List<Locale>? locales) {
    final value = locales?.firstOrNull ?? const Locale('en');
    if (value != locale) setState(() => locale = value);
  }

  void goBack() {
    if (widget.catalog.confirming) return;
    final root = navigator.currentState;
    if (root != null && root.canPop()) {
      root.maybePop();
    } else {
      details.currentState?.maybePop();
    }
  }

  void focusSearch() {
    if (navigator.currentState?.canPop() == true ||
        details.currentState?.canPop() == true) {
      return;
    }
    for (final page in pages) {
      final state = page.currentState;
      if (state != null && ModalRoute.of(state.context)?.isCurrent == true) {
        state.focusSearch();
        return;
      }
    }
  }

  @override
  Future<AppExitResponse> didRequestAppExit() async =>
      widget.catalog.confirming ? AppExitResponse.cancel : AppExitResponse.exit;

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.catalog.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Listener(
    onPointerDown: (event) {
      if (event.buttons & kBackMouseButton != 0) goBack();
    },
    child: CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.keyQ, control: true): () {
          if (widget.catalog.confirming) return;
          unawaited(
            ServicesBinding.instance.exitApplication(AppExitType.cancelable),
          );
        },
        const SingleActivator(LogicalKeyboardKey.arrowLeft, alt: true): goBack,
        const SingleActivator(LogicalKeyboardKey.keyF, control: true):
            focusSearch,
      },
      child: YaruTheme(
        data: widget.themeData,
        builder: (context, yaru, child) => MaterialApp(
          title: 'Strata Software',
          theme: yaru.theme.customize(locale: locale),
          darkTheme: yaru.darkTheme.customize(locale: locale),
          highContrastTheme: yaruHighContrastLight.customize(
            locale: locale,
            highContrast: true,
          ),
          highContrastDarkTheme: yaruHighContrastDark.customize(
            locale: locale,
            highContrast: true,
          ),
          debugShowCheckedModeBanner: false,
          navigatorKey: navigator,
          scrollBehavior: const MaterialScrollBehavior().copyWith(
            dragDevices: {
              PointerDeviceKind.mouse,
              PointerDeviceKind.touch,
              PointerDeviceKind.stylus,
              PointerDeviceKind.unknown,
              PointerDeviceKind.trackpad,
            },
          ),
          home: _StoreAppHome(widget, details, pages),
        ),
      ),
    ),
  );
}

class _StoreAppHome extends StatelessWidget {
  const _StoreAppHome(this.app, this.navigatorKey, this.pages);
  final GlobalKey<NavigatorState> navigatorKey;
  final List<GlobalKey<CatalogPageState>> pages;
  final StoreApp app;

  @override
  Widget build(BuildContext context) {
    final textScalar = MediaQuery.textScalerOf(context);
    final paneWidth = kPaneWidth * textScalar.scale(1).clamp(1.0, 1.4);
    return Scaffold(
      body: YaruMasterDetailPage(
        navigatorKey: navigatorKey,
        length: sections.length,
        initialIndex: app.initialIndex,
        tileBuilder: (context, index, selected, width) => NavigationTile(
          leading: Icon(
            index == 0 && selected
                ? YaruIcons.compass_filled
                : sections[index].icon,
          ),
          title: Text(sections[index].label),
        ),
        pageBuilder: (context, index) => CatalogPage(
          key: pages[index],
          catalog: app.catalog,
          profile: app.profile,
          section: index,
          initialQuery: index == app.initialIndex ? app.initialQuery : '',
        ),
        paneLayoutDelegate: YaruResizablePaneDelegate(
          initialPaneSize: paneWidth,
          minPaneSize: paneWidth,
          minPageSize: 360,
        ),
        appBar: YaruWindowTitleBar(
          title: const Text('Strata Software'),
          border: BorderSide.none,
          backgroundColor: YaruMasterDetailTheme.of(context).sideBarColor,
        ),
        breakpoint: 0,
      ),
    );
  }
}
