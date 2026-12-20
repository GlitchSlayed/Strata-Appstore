// Adapted from Ubuntu App Center's StoreAppThemeX.
import 'package:material_ui/material_ui.dart';

extension StoreAppThemeX on ThemeData {
  Color get storeSurface => Color.alphaBlend(
    colorScheme.onSurface.withValues(
      alpha: brightness == Brightness.dark ? .075 : .045,
    ),
    scaffoldBackgroundColor,
  );

  Color get storeSecondaryText {
    final color = colorScheme.onSurfaceVariant;
    final foreground = color.computeLuminance();
    final background = storeSurface.computeLuminance();
    final contrast = foreground > background
        ? (foreground + .05) / (background + .05)
        : (background + .05) / (foreground + .05);
    return contrast >= 4.5 ? color : colorScheme.onSurface;
  }

  ThemeData customize({required Locale locale, bool highContrast = false}) {
    final cjkFallback = _cjkFallbackFor(locale);
    TextStyle? withFallback(TextStyle? style) =>
        style?.apply(fontFamilyFallback: cjkFallback);
    InputDecorationThemeData withInputFallback(
      InputDecorationThemeData theme,
    ) => theme.copyWith(
      labelStyle: withFallback(theme.labelStyle),
      floatingLabelStyle: withFallback(theme.floatingLabelStyle),
      helperStyle: withFallback(theme.helperStyle),
      hintStyle: withFallback(theme.hintStyle),
      errorStyle: withFallback(theme.errorStyle),
      prefixStyle: withFallback(theme.prefixStyle),
      suffixStyle: withFallback(theme.suffixStyle),
      counterStyle: withFallback(theme.counterStyle),
    );
    WidgetStateProperty<TextStyle?>? withStateFallback(
      WidgetStateProperty<TextStyle?>? style,
    ) => style == null
        ? null
        : WidgetStateProperty.resolveWith(
            (states) => withFallback(style.resolve(states)),
          );

    final base = copyWith(
      hintColor: highContrast ? colorScheme.onSurface : storeSecondaryText,
      textTheme: textTheme.apply(fontFamilyFallback: cjkFallback),
      primaryTextTheme: primaryTextTheme.apply(fontFamilyFallback: cjkFallback),

      appBarTheme: appBarTheme.copyWith(
        toolbarTextStyle: withFallback(appBarTheme.toolbarTextStyle),
        titleTextStyle: withFallback(appBarTheme.titleTextStyle),
      ),

      navigationRailTheme: navigationRailTheme.copyWith(
        selectedLabelTextStyle: withFallback(
          navigationRailTheme.selectedLabelTextStyle,
        ),
        unselectedLabelTextStyle: withFallback(
          navigationRailTheme.unselectedLabelTextStyle,
        ),
      ),

      listTileTheme: listTileTheme.copyWith(
        titleTextStyle: withFallback(listTileTheme.titleTextStyle),
        subtitleTextStyle: withFallback(listTileTheme.subtitleTextStyle),
        leadingAndTrailingTextStyle: withFallback(
          listTileTheme.leadingAndTrailingTextStyle,
        ),
      ),

      chipTheme: chipTheme.copyWith(
        labelStyle: withFallback(chipTheme.labelStyle),
        secondaryLabelStyle: withFallback(chipTheme.secondaryLabelStyle),
      ),
      menuButtonTheme: MenuButtonThemeData(
        style: menuButtonTheme.style?.copyWith(
          textStyle: withStateFallback(menuButtonTheme.style?.textStyle),
        ),
      ),
      snackBarTheme: snackBarTheme.copyWith(
        contentTextStyle: withFallback(snackBarTheme.contentTextStyle),
      ),
      dropdownMenuTheme: dropdownMenuTheme.copyWith(
        textStyle: withFallback(dropdownMenuTheme.textStyle),
        inputDecorationTheme: dropdownMenuTheme.inputDecorationTheme == null
            ? null
            : withInputFallback(dropdownMenuTheme.inputDecorationTheme!),
      ),
      inputDecorationTheme: withInputFallback(inputDecorationTheme).copyWith(
        fillColor: colorScheme.surface,
        hoverColor: colorScheme.surface,
      ),
    );

    return base;
  }
}

List<String> _cjkFallbackFor(Locale locale) {
  const simplifiedChinese = 'Noto Sans CJK SC';
  const traditionalChinese = 'Noto Sans CJK TC';
  const hongKongChinese = 'Noto Sans CJK HK';
  const japanese = 'Noto Sans CJK JP';
  const korean = 'Noto Sans CJK KR';

  return switch ((locale.languageCode, locale.scriptCode, locale.countryCode)) {
    ('ja', _, _) => const [
      japanese,
      simplifiedChinese,
      traditionalChinese,
      hongKongChinese,
      korean,
    ],
    ('ko', _, _) => const [
      korean,
      simplifiedChinese,
      traditionalChinese,
      hongKongChinese,
      japanese,
    ],
    ('zh', _, 'HK') => const [
      hongKongChinese,
      traditionalChinese,
      simplifiedChinese,
      japanese,
      korean,
    ],
    ('zh', 'Hant', _) || ('zh', _, 'TW') => const [
      traditionalChinese,
      hongKongChinese,
      simplifiedChinese,
      japanese,
      korean,
    ],
    _ => const [
      simplifiedChinese,
      traditionalChinese,
      hongKongChinese,
      japanese,
      korean,
    ],
  };
}
