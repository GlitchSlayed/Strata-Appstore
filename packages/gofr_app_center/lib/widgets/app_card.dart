// SPDX-License-Identifier: GPL-3.0-only
import 'package:gofr_app_center/layout.dart';
import 'package:gofr_app_center/widgets/app_title.dart';
import 'package:material_ui/material_ui.dart';
import 'package:gofr_app_center/store/store_theme.dart';
import 'package:yaru/yaru.dart';

class AppCard extends StatelessWidget {
  const AppCard({
    required this.title,
    required this.summary,
    required this.onTap,
    required this.footer,
    required this.iconWidget,
    super.key,
  });

  final AppTitle title;
  final String summary;
  final VoidCallback onTap;
  final Widget footer;
  final Widget iconWidget;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final shape = RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(12),
      side: MediaQuery.highContrastOf(context)
          ? BorderSide(color: colors.outline)
          : BorderSide.none,
    );
    return YaruFocusBorder(
      child: Material(
        color: theme.storeSurface,
        clipBehavior: Clip.antiAlias,
        shape: shape,
        child: InkWell(
          onTap: onTap,
          customBorder: shape,
          focusColor: colors.primary.withValues(alpha: .16),
          child: Padding(
            padding: const EdgeInsets.all(kCardSpacing),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                iconWidget,
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      title,
                      if (summary.isNotEmpty) ...[
                        const SizedBox(height: 4),
                        Text(
                          summary,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.bodyMedium?.copyWith(
                            color: theme.storeSecondaryText,
                          ),
                        ),
                      ],
                      const SizedBox(height: 8),
                      DefaultTextStyle(
                        style: theme.textTheme.labelMedium!.copyWith(
                          color: theme.storeSecondaryText,
                        ),
                        child: footer,
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
