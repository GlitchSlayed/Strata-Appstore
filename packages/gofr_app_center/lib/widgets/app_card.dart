// Ubuntu App Center card, adapted for GOFR's multi-source model.
import 'package:gofr_app_center/layout.dart';
import 'package:gofr_app_center/widgets/app_title.dart';
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class AppCard extends StatelessWidget {
  const AppCard({
    required this.title,
    required this.summary,
    super.key,
    this.onTap,
    this.compact = false,

    this.footer,
    this.iconWidget,
  });

  final AppTitle title;
  final String summary;
  final VoidCallback? onTap;
  final bool compact;

  final Widget? iconWidget;
  final Widget? footer;

  @override
  Widget build(BuildContext context) {
    final cardLabel = [
      '${title.title}.',
      if (title.publisher != null) title.publisher!,
      '$summary.',
    ].join(' ');

    return MergeSemantics(
      child: Semantics(
        button: true,
        label: cardLabel,
        child: YaruBanner(
          padding: const EdgeInsets.all(kCardSpacing),
          onTap: onTap,
          child: Flex(
            direction: compact ? Axis.vertical : Axis.horizontal,
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              iconWidget ?? const Icon(YaruIcons.application, size: kIconSize),
              const SizedBox(width: kCardSpacing, height: kCardSpacing),
              Expanded(
                child: _AppCardBody(
                  title: title,
                  summary: summary,
                  footer: footer,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _AppCardBody extends StatelessWidget {
  const _AppCardBody({required this.title, required this.summary, this.footer});

  final Widget title;
  final String summary;
  final Widget? footer;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        ExcludeSemantics(
          child: Container(
            constraints: const BoxConstraints(minHeight: 24),
            child: Align(alignment: Alignment.bottomLeft, child: title),
          ),
        ),
        if (summary.isNotEmpty) ...[
          Flexible(
            child: ExcludeSemantics(
              child: Text(
                summary,
                style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                ),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          ),
        ],
        if (footer != null) ...[footer!],
      ],
    );
  }
}
