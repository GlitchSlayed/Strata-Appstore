// SPDX-License-Identifier: GPL-3.0-only
import 'package:gofr_app_center/catalog.dart';
import 'package:gofr_app_center/store/catalog_page.dart';
import 'package:material_ui/material_ui.dart';
import 'package:gofr_app_center/store/store_theme.dart';

class CategoryBanner extends StatelessWidget {
  const CategoryBanner({
    required this.items,
    required this.onOpen,
    required this.onBrowse,
    super.key,
  });

  final Iterable<RecordMap> items;
  final ValueChanged<RecordMap> onOpen;
  final VoidCallback onBrowse;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: theme.storeSurface,
        border: MediaQuery.highContrastOf(context)
            ? Border.all(color: colors.outline)
            : null,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Wrap(
          spacing: 24,
          runSpacing: 12,
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Semantics(
                  header: true,
                  child: Text(
                    'Graphics & design',
                    style: theme.textTheme.titleLarge?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                const SizedBox(height: 4),
                FilledButton.tonal(
                  onPressed: onBrowse,
                  child: const Text('Explore graphics'),
                ),
              ],
            ),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                for (final item in items)
                  Tooltip(
                    message: item['name'] as String,
                    child: IconButton(
                      onPressed: () => onOpen(item),
                      icon: SizedBox.square(
                        dimension: 36,
                        child: FittedBox(child: AppIcon(item)),
                      ),
                    ),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
