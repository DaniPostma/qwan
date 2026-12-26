%global debug_package %{nil}
%global artifact_name qwan-%{version}-linux-%{_arch}

Name:           qwan
Version:        2.0.0
Release:        1%{?dist}
Summary:        Local-first neural retrieval engine, qwan CLI, and qwan-studio workbench
License:        MIT
URL:            https://github.com/DaniPostma/qwan
Source0:        %{url}/releases/download/v%{version}/qwan-%{version}-linux-%{_arch}.tar.gz
ExclusiveArch:  x86_64 aarch64

Requires:       python3 >= 3.10
Requires:       glibc
Recommends:     bash-completion
Recommends:     zsh
Recommends:     fish
Recommends:     desktop-file-utils
Recommends:     hicolor-icon-theme

Provides:       qwan-studio = %{version}-%{release}
Provides:       qwan-cli = %{version}-%{release}

%description
QWAN is a local-first neural retrieval engine built around the qbin model
bank format. This package installs the global qwan-studio workbench command,
the qwan CLI, their manual pages and shell completions, desktop and AppStream
metadata, and the prebuilt QWAN runtime payload. QWAN runs locally without
hosted AI services.

# No-compile rule: this spec never invokes a compiler, make, cmake, Python
# wheel builder, or language toolchain. Build and install only unpack and copy
# the prebuilt release bundle. The Source0 archive is the architecture-matched
# artifact whose SHA-256 is published in packaging/checksums/SHA256SUMS.

%prep
rm -rf %{_builddir}/qwan-artifact
mkdir -p %{_builddir}/qwan-artifact
tar -xzf %{SOURCE0} -C %{_builddir}/qwan-artifact

%build
# Prebuilt bundle only; no compilation is performed.
:

%install
rm -rf %{buildroot}
install -d %{buildroot}%{_bindir}
install -pm0755 %{_builddir}/qwan-artifact/bin/qwan %{buildroot}%{_bindir}/qwan
install -pm0755 %{_builddir}/qwan-artifact/bin/qwan-studio %{buildroot}%{_bindir}/qwan-studio
for helper in qwan-compile qwan-run; do
  if [ -f "%{_builddir}/qwan-artifact/bin/$helper" ]; then
    install -pm0755 "%{_builddir}/qwan-artifact/bin/$helper" "%{buildroot}%{_bindir}/$helper"
  fi
done

install -d %{buildroot}%{_prefix}/lib
cp -a %{_builddir}/qwan-artifact/lib/qwan %{buildroot}%{_prefix}/lib/qwan

install -Dpm0644 %{_builddir}/qwan-artifact/share/man/man1/qwan.1 %{buildroot}%{_mandir}/man1/qwan.1
install -Dpm0644 %{_builddir}/qwan-artifact/share/man/man1/qwan-studio.1 %{buildroot}%{_mandir}/man1/qwan-studio.1

install -Dpm0644 %{_builddir}/qwan-artifact/share/bash-completion/completions/qwan \
  %{buildroot}%{_datadir}/bash-completion/completions/qwan
install -Dpm0644 %{_builddir}/qwan-artifact/share/bash-completion/completions/qwan-studio \
  %{buildroot}%{_datadir}/bash-completion/completions/qwan-studio
install -Dpm0644 %{_builddir}/qwan-artifact/share/zsh/site-functions/_qwan \
  %{buildroot}%{_datadir}/zsh/site-functions/_qwan
install -Dpm0644 %{_builddir}/qwan-artifact/share/zsh/site-functions/_qwan-studio \
  %{buildroot}%{_datadir}/zsh/site-functions/_qwan-studio
install -Dpm0644 %{_builddir}/qwan-artifact/share/fish/vendor_completions.d/qwan.fish \
  %{buildroot}%{_datadir}/fish/vendor_completions.d/qwan.fish
install -Dpm0644 %{_builddir}/qwan-artifact/share/fish/vendor_completions.d/qwan-studio.fish \
  %{buildroot}%{_datadir}/fish/vendor_completions.d/qwan-studio.fish

install -Dpm0644 %{_builddir}/qwan-artifact/share/applications/qwan-studio.desktop \
  %{buildroot}%{_datadir}/applications/qwan-studio.desktop
install -Dpm0644 %{_builddir}/qwan-artifact/share/icons/hicolor/scalable/apps/qwan-studio.svg \
  %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/qwan-studio.svg
install -Dpm0644 %{_builddir}/qwan-artifact/share/metainfo/io.qwan.Studio.metainfo.xml \
  %{buildroot}%{_datadir}/metainfo/io.qwan.Studio.metainfo.xml

install -d %{buildroot}%{_datadir}/doc/qwan
cp -a %{_builddir}/qwan-artifact/share/doc/qwan/. %{buildroot}%{_datadir}/doc/qwan/

%files
%{_bindir}/qwan*
%{_prefix}/lib/qwan
%{_mandir}/man1/qwan.1*
%{_mandir}/man1/qwan-studio.1*
%{_datadir}/bash-completion/completions/qwan
%{_datadir}/bash-completion/completions/qwan-studio
%{_datadir}/zsh/site-functions/_qwan
%{_datadir}/zsh/site-functions/_qwan-studio
%{_datadir}/fish/vendor_completions.d/qwan.fish
%{_datadir}/fish/vendor_completions.d/qwan-studio.fish
%{_datadir}/applications/qwan-studio.desktop
%{_datadir}/icons/hicolor/scalable/apps/qwan-studio.svg
%{_datadir}/metainfo/io.qwan.Studio.metainfo.xml
%{_datadir}/doc/qwan/README.md
%{_datadir}/doc/qwan/CHANGELOG.md

%changelog
* Sat Dec 26 2026 QWAN Maintainers <qwan@users.noreply.github.com> - 2.0.0-1
- Package qwan 2.0.0 prebuilt artifacts with global qwan-studio and qwan commands
