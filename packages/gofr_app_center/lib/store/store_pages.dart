// Adapted from Ubuntu App Center's StorePages for GOFR.
import 'package:material_ui/material_ui.dart';
import 'package:yaru/yaru.dart';

class NavigationTile extends StatelessWidget {
  const NavigationTile({required this.title, this.leading, this.trailing});

  final Widget? leading;
  final Widget? title;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final listTileTheme = theme.listTileTheme;
    final scope = YaruMasterTileScope.maybeOf(context);
    final isSelected = scope?.selected ?? false;

    final backgroundColor = isSelected
        ? listTileTheme.selectedTileColor
        : listTileTheme.tileColor;

    return YaruMasterTile(
      title: title,
      decoration: BoxDecoration(
        border: BoxBorder.all(color: Colors.transparent, width: 2),
        borderRadius: const BorderRadius.all(
          Radius.circular(kYaruButtonRadius),
        ),
        color: backgroundColor,
      ),
      focusDecoration: BoxDecoration(
        border: BoxBorder.all(color: theme.primaryColor, width: 2),
        borderRadius: const BorderRadius.all(
          Radius.circular(kYaruButtonRadius),
        ),
        color: backgroundColor ?? theme.cardColor,
      ),
      leading: leading,
      trailing: trailing,
      selected: isSelected,
    );
  }
}

const sections = [
  (label: 'Explore', icon: YaruIcons.app_grid, view: 'all'),
  (label: 'Installed', icon: YaruIcons.checkmark, view: 'installed'),
  (label: 'Updates', icon: YaruIcons.update, view: 'updates'),
  (label: 'Sources', icon: YaruIcons.package, view: 'sources'),
];
