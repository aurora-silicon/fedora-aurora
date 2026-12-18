%global commit ceffd9e0f3ac4c07498fd773531749d392705839
%global installer_commit ae7008f020712698a3a392d1b4dbc9d2b36aeecf
Name: aurora-stub-tools
Version: 0.1.0
Release: 1%{?dist}
Summary: Aurora Silicon APFS and boot-stub upgrade tools
License: MIT OR GPL-2.0-only
URL: https://github.com/aurora-silicon/apfs
Source0: aurora-stub-tools-%{commit}.tar.gz
Source1: aurora-installer-%{installer_commit}.tar.gz
ExclusiveArch: aarch64
BuildRequires: rust >= 1.90
BuildRequires: cargo make python3
BuildRequires: openssl >= 3.5
Requires: openssl >= 3.5
Requires: aurora-bless aurora-nvram curl util-linux-core util-linux cryptsetup e2fsprogs python3 systemd
Provides: aurora-stub = %{version}-%{release}
Provides: apfuse = %{version}-%{release}
Provides: aurora-upgrade = %{version}-%{release}

%description
Command-line tools for inspecting APFS containers (apfuse) and staging or
verifying Aurora Linux macOS boot stub upgrades from Linux (aurora-stub,
aurora-upgrade, aurora-esp-check, and Recovery enrollment helpers).

%prep
%autosetup -n apfs-%{commit}
tar -xzf %{SOURCE1}

%build
cargo build --locked --release -p aurora-stub -p apfuse-cli

%check
cargo test --locked -p apfuse-cli
make -C aurora-installer-%{installer_commit}/tools/upgrade check

%install
make -C crates/aurora-stub install DESTDIR=%{buildroot}
install -Dm0755 target/release/apfuse %{buildroot}%{_bindir}/apfuse
install -Dm0644 \
  crates/aurora-stub/data/stage1-metadata/root-ed25519.der \
  crates/aurora-stub/data/stage1-metadata/root-mldsa87.der \
  crates/aurora-stub/data/stage1-metadata/root-pins.sha384 \
  crates/aurora-stub/data/stage1-metadata/beta.pub \
  crates/aurora-stub/data/stage1-metadata/beta-mldsa65.der \
  crates/aurora-stub/data/stage1-metadata/beta-subkey-cert.txt \
  crates/aurora-stub/data/stage1-metadata/beta-subkey-cert.root-ed25519.sig \
  crates/aurora-stub/data/stage1-metadata/beta-subkey-cert.root-mldsa87.sig \
  crates/aurora-stub/data/stage1-metadata/revoked-subkeys.txt \
  crates/aurora-stub/data/stage1-metadata/revoked-subkeys.root-ed25519.sig \
  crates/aurora-stub/data/stage1-metadata/revoked-subkeys.root-mldsa87.sig \
  -t %{buildroot}/usr/share/aurora-stub/keys/stage1-metadata
make -C aurora-installer-%{installer_commit}/tools/upgrade install DESTDIR=%{buildroot} PREFIX=/usr
install -Dm0644 LICENSES/MIT.txt -t %{buildroot}%{_licensedir}/%{name}

%files
%{_bindir}/aurora-stub
%{_bindir}/apfuse
%{_bindir}/aurora-upgrade
%{_bindir}/aurora_owner.py
%{_bindir}/aurora-esp-check
%{_prefix}/lib/aurora/aurora-stage1-enrol.sh
%{_prefix}/lib/aurora/aurora-auth-pty.sh
%{_prefix}/lib/systemd/system/aurora-stub-finish.service
%{_datadir}/aurora-stub
%license %{_licensedir}/%{name}/MIT.txt

%changelog
* Fri Dec 18 2026 Ryan Murray <ryan@aurorasilicon.org> - 0.1.0-1
- Package aurora-stub and apfuse from aurora-silicon/apfs ceffd9e0 alongside
  aurora-upgrade, aurora_owner.py, aurora-esp-check, and Recovery shell helpers
  from aurora-silicon/aurora-installer ae7008f0.
