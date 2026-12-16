// Ubuntu App Center title, without store-specific publisher badges.
import 'package:material_ui/material_ui.dart';

class AppTitle extends StatelessWidget {
  const AppTitle({
    required this.title,
    super.key,
    this.publisher,
    this.showPublisher = true,
    this.large = false,
  });

  final String title;
  final String? publisher;
  final bool showPublisher;
  final bool large;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final textTheme = theme.textTheme;
    final titleTextStyle = large
        ? textTheme.headlineSmall!
        : textTheme.titleMedium!;
    final publisherTextStyle = textTheme.bodyMedium!;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(
          title,
          style: titleTextStyle.copyWith(fontWeight: FontWeight.w600),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
        ),
        if (showPublisher && publisher != null) ...[
          const SizedBox(height: 4),
          Row(
            children: [
              Flexible(
                child: Text(
                  publisher ?? 'Unknown publisher',
                  style: publisherTextStyle.copyWith(color: theme.hintColor),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ],
          ),
        ],
      ],
    );
  }
}
