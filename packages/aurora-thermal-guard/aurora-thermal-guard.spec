%global commit f7f3538ee80a2fbb256c52dc9e5777d10cb27498
Name: aurora-thermal-guard
Version: 0.2.1
Release: 1%{?dist}
Summary: Thermal management for fanless Apple silicon laptops
License: MIT
URL: https://github.com/tuxpepe1893/aurora-thermal-guard
Source0: https://github.com/tuxpepe1893/aurora-thermal-guard/archive/%{commit}/%{name}-%{commit}.tar.gz
BuildArch: noarch
BuildRequires: make python3-devel python3-pytest systemd-rpm-macros
Requires: python3 systemd
Recommends: libnotify

%description
Monitor die, battery and board temperatures and SMC thermal pressure.
Limit CPU frequencies in stages and release the limits after cooldown.
Where powerprofilesctl is available, the guard also requests Power Saver
under load. In auto mode it exits on machines with detected fans.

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
%{_libexecdir}/aurora/%{name}
%config(noreplace) %{_sysconfdir}/aurora/thermal-guard.conf
%{_unitdir}/%{name}.service
%{_presetdir}/90-%{name}.preset

%changelog
* Tue Dec 29 2026 David Tal <95068538+tuxpepe1893@users.noreply.github.com> - 0.2.1-1
- Package aurora-thermal-guard f7f3538 for fanless Apple silicon laptops.
