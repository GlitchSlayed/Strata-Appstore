import 'package:material_ui/material_ui.dart';

extension StoreAppThemeX on ThemeData {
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

    final dark = brightness == Brightness.dark;
    final accent = dark ? const Color(0xff76dfd3) : const Color(0xff00675f);
    final tint = dark ? const Color(0xff155049) : const Color(0xffb0eee4);
    final ink = dark ? const Color(0xffc0f8ef) : const Color(0xff003531);
    final palette = highContrast
        ? colorScheme
        : colorScheme.copyWith(
            primary: accent,
            primaryContainer: tint,
            onPrimaryContainer: ink,
            secondaryContainer: tint,
            onSecondaryContainer: ink,
          );
    final base = copyWith(
      primaryColor: palette.primary,
      colorScheme: palette,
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
        selectedColor: highContrast ? null : tint,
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

    final highContrastTheme = base.copyWith(hintColor: colorScheme.onSurface);

    return highContrast ? highContrastTheme : base;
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
