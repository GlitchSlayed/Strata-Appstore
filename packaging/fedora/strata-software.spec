# Precompiled developer preview, not an official Fedora package.
%global debug_package %{nil}
%global __os_install_post %{nil}
%global __provides_exclude_from ^%{_libexecdir}/strata-software/.*
# The private loader finds these exact bundled libraries through its RUNPATH.
%global __requires_exclude ^lib(flutter_linux_gtk|gtk_plugin|handy_flutter|handy_window_plugin|screen_retriever_linux_plugin|window_manager_plugin|yaru_window_linux_plugin)\\.so.*$
Name:           strata-software
Version:        0.1.0~dev6
Release:        1%{?dist}
Summary:        Strata Software developer preview
License:        GPL-3.0-only AND LicenseRef-Bundled-ThirdParty
URL:            https://github.com/GlitchSlayed/Strata-Appstore
Source0:        strata-software-rpm-source.tar.xz
ExclusiveArch:  x86_64
Requires:       python3
Requires:       python3-gobject-base
Requires:       appstream
Requires:       dnf5daemon-server >= 5.4.8
Requires:       dnf5daemon-server-polkit
Requires:       flatpak-libs
Requires:       polkit
Provides:       strata-appstore-preview = %{version}-%{release}
Obsoletes:      strata-appstore-preview < %{version}-%{release}

%description
A Fedora package manager based on Ubuntu App Center using AppStream,
the official DNF5 daemon, and Flatpak. Browse apps, packages, runtimes, and
repositories. Changes require review. The bundled Flutter and
dependency notices are installed alongside the application.

%prep
%setup -q -n Strata-Software

%build
# The Flutter AOT application is precompiled in Source0.

%install
install -d %{buildroot}%{_libexecdir}/strata-software
cp -a bundle/gofr-app-center bundle/lib bundle/data \
  %{buildroot}%{_libexecdir}/strata-software
install -d %{buildroot}%{_bindir}
cat > %{buildroot}%{_bindir}/strata-software <<'EOF'
#!/bin/sh
exec /usr/libexec/strata-software/gofr-app-center "$@"
EOF
chmod 0755 %{buildroot}%{_bindir}/strata-software
ln -s strata-software %{buildroot}%{_bindir}/strata-appstore-preview
install -Dpm0644 repositories/*.service -t %{buildroot}%{_datadir}/dbus-1/system-services
install -Dpm0644 repositories/*.conf -t %{buildroot}%{_datadir}/dbus-1/system.d
install -Dpm0644 repositories/*.policy -t %{buildroot}%{_datadir}/polkit-1/actions
install -d %{buildroot}%{_datadir}/applications
sed -e 's/^Exec=.*/Exec=strata-software/' \
    bundle/share/applications/io.github.GlitchSlayed.GofrAppCenter.desktop \
    > %{buildroot}%{_datadir}/applications/io.github.GlitchSlayed.GofrAppCenter.desktop
install -Dpm0644 \
  bundle/share/icons/hicolor/scalable/apps/io.github.GlitchSlayed.GofrAppCenter.svg \
  %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.GlitchSlayed.GofrAppCenter.svg

%files
%license LICENSE bundle/data/third-party
%doc README.txt docs/GOFR.md docs/GOFR-transactions.md
%{_bindir}/strata-software
%{_bindir}/strata-appstore-preview
%{_datadir}/dbus-1/system-services/io.github.GlitchSlayed.StrataSoftware.Repositories.service
%{_datadir}/dbus-1/system.d/io.github.GlitchSlayed.StrataSoftware.Repositories.conf
%{_datadir}/polkit-1/actions/io.github.GlitchSlayed.StrataSoftware.Repositories.policy
%{_libexecdir}/strata-software/
%{_datadir}/applications/io.github.GlitchSlayed.GofrAppCenter.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.GlitchSlayed.GofrAppCenter.svg
