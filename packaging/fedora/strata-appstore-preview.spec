# Precompiled developer preview, not an official Fedora package.
%global debug_package %{nil}
%global __os_install_post %{nil}
%global __provides_exclude_from ^%{_libexecdir}/strata-appstore-preview/.*
%global __requires_exclude ^libflutter_linux_gtk\\.so.*$
Name:           strata-appstore-preview
Version:        0.1.0~dev3
Release:        1%{?dist}
Summary:        Strata Appstore developer preview
License:        GPL-3.0-only AND LicenseRef-Bundled-ThirdParty
URL:            https://github.com/GlitchSlayed/Strata-Appstore
Source0:        Strata-Appstore-dev3-Linux-x86_64.tar.xz
ExclusiveArch:  x86_64
Requires:       python3
Requires:       python3-gobject-base
Requires:       appstream
Requires:       PackageKit
Requires:       PackageKit-glib
Requires:       dnf5daemon-server
Requires:       flatpak-libs

%description
A Fedora app store preview based on Ubuntu App Center using AppStream,
PackageKit, DNF5 and Flatpak. Package changes require review. The bundled Flutter and
dependency notices are installed alongside the application.

%prep
%setup -q -n Strata-Appstore

%build
# The Flutter AOT application is precompiled in Source0.

%install
install -d %{buildroot}%{_libexecdir}/strata-appstore-preview
cp -a bundle/gofr-app-center bundle/lib bundle/data \
  %{buildroot}%{_libexecdir}/strata-appstore-preview
install -d %{buildroot}%{_bindir}
cat > %{buildroot}%{_bindir}/strata-appstore-preview <<'EOF'
#!/bin/sh
exec /usr/libexec/strata-appstore-preview/gofr-app-center "$@"
EOF
chmod 0755 %{buildroot}%{_bindir}/strata-appstore-preview
install -d %{buildroot}%{_datadir}/applications
sed -e 's/^Name=.*/Name=Strata Appstore (Preview)/' \
    -e 's/^Exec=.*/Exec=strata-appstore-preview/' \
    bundle/share/applications/io.github.GlitchSlayed.GofrAppCenter.desktop \
    > %{buildroot}%{_datadir}/applications/io.github.GlitchSlayed.GofrAppCenter.desktop
install -Dpm0644 \
  bundle/share/icons/hicolor/scalable/apps/io.github.GlitchSlayed.GofrAppCenter.svg \
  %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.GlitchSlayed.GofrAppCenter.svg

%files
%license LICENSE bundle/data/third-party
%doc README.txt docs/GOFR.md docs/GOFR-transactions.md
%{_bindir}/strata-appstore-preview
%{_libexecdir}/strata-appstore-preview/
%{_datadir}/applications/io.github.GlitchSlayed.GofrAppCenter.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.GlitchSlayed.GofrAppCenter.svg
