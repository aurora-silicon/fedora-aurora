%global commit 62869432ce7f722823cbc60507869020da067a12

Name: aurora-memory-pager
Version: 0.1.0
Release: 1%{?dist}
Summary: Compressed memory and on-demand encrypted swap for Aurora
License: MIT
URL: https://github.com/aurora-silicon/aurora-platform
Source0: %{name}-%{commit}.tar.gz
Source1: 20-modules.conf
Patch0: require-encrypted-swap.patch
Patch1: initialize-test-files.patch
ExclusiveArch: aarch64
BuildRequires: gcc make systemd-rpm-macros
Requires: systemd kmod btrfs-progs cryptsetup

%description
Manage zswap and grow encrypted swapfiles under memory pressure. Installing
this package selects the pager in place of Fedora's generated zram0 swap
on the next boot. Remove it and reboot to restore the distribution policy.

%prep
%autosetup -p1 -n aurora-platform-%{commit}

%build
%make_build -C memory/pager CFLAGS="%{optflags}" LDFLAGS="%{build_ldflags}"

%install
make install-memory-pager DESTDIR=%{buildroot} PREFIX=%{_prefix}
install -Dm644 %{SOURCE1} %{buildroot}%{_unitdir}/aurora-pagerd.service.d/20-modules.conf

%check
make -C memory/pager check CFLAGS="%{optflags}" LDFLAGS="%{build_ldflags}"
grep -Fx 'encrypt_unencrypted = require' %{buildroot}%{_sysconfdir}/aurora/pager.conf
grep -Fx 'zswap_mode = auto' %{buildroot}%{_sysconfdir}/aurora/pager.conf
grep -Fx 'zram-size = 0' %{buildroot}%{_prefix}/lib/systemd/zram-generator.conf.d/90-aurora-pagerd.conf
grep -Fx 'enable aurora-pagerd.service' %{buildroot}%{_presetdir}/90-aurora-pagerd.preset

%post
%systemd_post aurora-pagerd.service

%preun
%systemd_preun aurora-pagerd.service

%postun
%systemd_postun aurora-pagerd.service

%files
%license LICENSE
%{_bindir}/aurora-pagerd
%config(noreplace) %{_sysconfdir}/aurora/pager.conf
%{_unitdir}/aurora-pagerd.service
%{_unitdir}/aurora-pagerd.service.d/
%{_presetdir}/90-aurora-pagerd.preset
%{_prefix}/lib/systemd/zram-generator.conf.d/90-aurora-pagerd.conf
%{_docdir}/%{name}/

%changelog
* Fri Dec 25 2026 Dj <43033058+DjDeveloperr@users.noreply.github.com> - 0.1.0-1
- Package aurora-pagerd with WKdm probing and encrypted swapfile growth.
