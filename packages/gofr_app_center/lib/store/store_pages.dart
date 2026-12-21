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
    final colors = Theme.of(context).colorScheme;
    return ListTileTheme.merge(
      selectedTileColor: colors.primaryContainer,
      selectedColor: colors.onPrimaryContainer,
      child: YaruMasterTile(title: title, leading: leading, trailing: trailing),
    );
  }
}

const sections = [
  (label: 'Discover', icon: YaruIcons.compass, view: 'all'),
  (label: 'Installed', icon: YaruIcons.checkmark, view: 'installed'),
  (label: 'Updates', icon: YaruIcons.update, view: 'updates'),
  (label: 'Packages', icon: YaruIcons.package, view: 'packages'),
  (label: 'Repositories', icon: Icons.storage, view: 'repositories'),
  (label: 'Sources', icon: Icons.layers_outlined, view: 'sources'),
];
