%global commit dd6f0f316be9d83e41ae294b28456d4df4f35a06
Name: aurora-thermal-guard
Version: 0.2.2
Release: 1%{?dist}
Summary: Thermal management for fanless Apple silicon laptops
License: MIT
URL: https://github.com/tuxpepe1893/aurora-thermal-guard
Source0: https://github.com/tuxpepe1893/aurora-thermal-guard/archive/%{commit}/%{name}-%{commit}.tar.gz
BuildArch: noarch
BuildRequires: make python3-devel python3-pytest systemd-rpm-macros
Requires: python3
%{?systemd_requires}
Suggests: libnotify

%description
Monitor die, battery and board temperatures and SMC thermal pressure.
Limit CPU frequencies in stages and release the limits after cooldown.
Where powerprofilesctl is available, the guard also requests Power Saver
under load. In auto mode it activates only on allowlisted fanless Apple
silicon Device Tree compatibles with zero detected fan sensors.

%prep
%autosetup -n %{name}-%{commit}

%build
# The daemon is a standalone Python script.

%install
%make_install

%check
%{python3} -m pytest -q
%{buildroot}%{_bindir}/%{name} --config %{buildroot}%{_sysconfdir}/aurora/thermal-guard.conf --check-config

%post
%systemd_post aurora-thermal-guard.service
%preun
%systemd_preun aurora-thermal-guard.service
%postun
%systemd_postun_with_restart aurora-thermal-guard.service

%files
%license LICENSE
%doc README.md
%{_bindir}/%{name}
%dir %{_libexecdir}/aurora
%{_libexecdir}/aurora/%{name}
%dir %{_sysconfdir}/aurora
%config(noreplace) %{_sysconfdir}/aurora/thermal-guard.conf
%{_unitdir}/%{name}.service
%{_presetdir}/80-%{name}.preset

%changelog
* Tue Dec 29 2026 David Tal <95068538+tuxpepe1893@users.noreply.github.com> - 0.2.2-1
- Update to aurora-thermal-guard dd6f0f31 (explicit fanless Apple silicon
  Device Tree compatible allowlist and 80-aurora-thermal-guard.preset).
- Declare directory ownership for /usr/libexec/aurora and /etc/aurora, use
  %%{?systemd_requires}, and replace Recommends: libnotify with Suggests.

* Tue Dec 29 2026 David Tal <95068538+tuxpepe1893@users.noreply.github.com> - 0.2.1-1
- Package aurora-thermal-guard f7f3538 for fanless Apple silicon laptops.
