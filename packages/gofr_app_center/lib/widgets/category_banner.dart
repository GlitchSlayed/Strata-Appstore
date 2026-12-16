// Ubuntu App Center CategoryBanner, driven by the local AppStream index.
import 'package:gofr_app_center/layout.dart';
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/store/catalog_page.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class CategoryBanner extends StatelessWidget {
  const CategoryBanner({
    required this.items,
    required this.slogan,
    required this.onOpen,
    this.padding = const EdgeInsets.symmetric(horizontal: 36, vertical: 24),
    this.height = 184,
    this.maxSize = const Size.square(88),
    this.iconSize = const Size.square(64),
    super.key,
    this.buttonLabel,
    this.onPressed,
  });

  final Iterable<RecordMap> items;
  final String slogan;
  final String? buttonLabel;
  final VoidCallback? onPressed;
  final EdgeInsets padding;
  final double height;
  final Size maxSize;
  final Size iconSize;

  static const _kForegroundColor = Colors.white;
  final ValueChanged<RecordMap> onOpen;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final textTheme = theme.textTheme;
    final accent = theme.colorScheme.primary;
    final colors = [
      Color.lerp(const Color(0xff331e46), accent, .12)!,
      Color.lerp(const Color(0xff70315d), accent, .48)!,
    ];
    final titleTextStyle = iconSize.height > 40
        ? textTheme.headlineSmall!
        : textTheme.titleMedium!;
    return Container(
      padding: padding,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(8),
        gradient: LinearGradient(colors: colors),
      ),
      height: height,
      child: Center(
        child: Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Flexible(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    slogan,
                    style: titleTextStyle.copyWith(color: _kForegroundColor),
                    overflow: TextOverflow.ellipsis,
                    maxLines: 2,
                  ),
                  if (buttonLabel != null) ...[
                    const SizedBox(height: 24),
                    YaruFocusBorder.primary(
                      child: OutlinedButton(
                        onPressed: onPressed,
                        style: OutlinedButton.styleFrom(
                          foregroundColor: _kForegroundColor,
                          side: const BorderSide(color: _kForegroundColor),
                        ),
                        child: Text(buttonLabel!),
                      ),
                    ),
                  ],
                ],
              ),
            ),
            // TODO: add smooth transition
            if (ResponsiveLayout.of(context).type !=
                    ResponsiveLayoutType.small &&
                MediaQuery.textScalerOf(context).scale(1) < 1.4)
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceAround,
                children: items
                    .map(
                      (item) => Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 8),
                        child: SizedBox.fromSize(
                          size: maxSize,
                          child: Material(
                            color: Colors.white.withValues(alpha: .86),
                            borderRadius: BorderRadius.circular(18),
                            child: InkWell(
                              borderRadius: BorderRadius.circular(18),
                              onTap: () => onOpen(item),
                              child: Center(
                                child: SizedBox.fromSize(
                                  size: iconSize,
                                  child: FittedBox(child: AppIcon(item)),
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    )
                    .toList(),
              ),
          ],
        ),
      ),
    );
  }
}
