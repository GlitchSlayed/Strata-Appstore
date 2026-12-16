// Ubuntu App Center title bar, accepting catalog widgets rather than store objects.
import 'package:gofr_app_center/widgets/app_title.dart';
import 'package:gofr_app_center/layout.dart';
import 'package:material_ui/material_ui.dart';

class AppTitleBar extends StatelessWidget {
  const AppTitleBar({
    required this.title,
    this.banner,
    this.actions,
    required this.iconWidget,
    super.key,
  });
  final AppTitle title;
  final Widget? banner;
  final Widget? actions;
  final Widget iconWidget;

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            iconWidget,
            const SizedBox(width: 16),
            Expanded(
              child: Semantics(header: true, focused: true, child: title),
            ),
            ?actions,
          ],
        ),
        if (banner != null) ...[const SizedBox(height: kPagePadding), banner!],
      ],
    );
  }
}
