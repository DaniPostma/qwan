Name:           qwan
Version:        2.0.0
Release:        1%{?dist}
Summary:        Self-contained neural retrieval and inference CLI with a Textual TUI
License:        MIT
URL:            https://github.com/DaniPostma/qwan
Source0:        %{url}/archive/refs/tags/v%{version}.tar.gz#/qwan-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  python3-devel
BuildRequires:  pyproject-rpm-macros
Requires:       python3-textual
Requires:       python3-rich

%description
QWAN is a local neural retrieval and inference engine built around the qbin
v2 bank format. The qwan command provides project setup, model compilation,
training, chat, inspection, diagnostics, serving, and a terminal studio
workbench using Textual and Rich. It runs locally without hosted AI services.

%prep
%autosetup -n qwan-%{version}

%generate_buildrequires
%pyproject_buildrequires

%build
%pyproject_wheel

%install
%pyproject_install
install -Dpm0644 packaging/man/qwan.1 %{buildroot}%{_mandir}/man1/qwan.1
install -Dpm0644 packaging/completions/qwan.bash %{buildroot}%{_datadir}/bash-completion/completions/qwan
install -Dpm0644 packaging/completions/qwan.zsh %{buildroot}%{_datadir}/zsh/site-functions/_qwan
install -Dpm0644 packaging/completions/qwan.fish %{buildroot}%{_datadir}/fish/vendor_completions.d/qwan.fish

%files
%doc README.md CHANGELOG.md
%{_bindir}/qwan
%{python3_sitelib}/qwan_cli
%{python3_sitelib}/qwan-*.dist-info
%{_mandir}/man1/qwan.1*
%{_datadir}/bash-completion/completions/qwan
%{_datadir}/zsh/site-functions/_qwan
%{_datadir}/fish/vendor_completions.d/qwan.fish

%changelog
* Sat Dec 26 2026 QWAN Maintainers <qwan@users.noreply.github.com> - 2.0.0-1
- Initial package of qwan 2.0.0
