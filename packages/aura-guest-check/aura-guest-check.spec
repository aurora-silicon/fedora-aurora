%global debug_package %{nil}
%global control 4b565ff8bf5de2a3e8f3b14f7c05fdf9315c75f7
%global candidate b7f9a3f96798844715352d3b433039f3ae2af70b

Name: aura-guest-check
Version: 20261212
Release: 1%{?dist}
Summary: Matched Aura USB guest test images and symbols
License: MIT AND GPL-2.0-only
URL: https://github.com/aurora-silicon/aura/pull/807
Source0: aura-%{candidate}.tar.gz
Source1: aura-%{control}.tar.gz
ExclusiveArch: aarch64
BuildRequires: clang llvm lld rust rust-src cargo make python3 tar gzip

%description
Two matching raw guest images and symbol files for the Aura USB handoff test.
Extract the archives for the tether host. This package has no boot hooks.

%prep
%setup -q -c -n %{name}-%{version} -a 1

%build
export RUSTC_BOOTSTRAP=1
for rev in %{control} %{candidate}; do
    (
        cd "aura-$rev"
        make %{?_smp_mflags} USE_CLANG=1 BUILDSTD=1 CHAINLOADING=1 SPTM_VIRT=1 AURACTL=1 EXTRA_CFLAGS=-Oz build/aura.bin
        test ! -e build/aura-boot.macho
        cd build
        echo "$rev" > AURA_SHA
        sha256sum AURA_SHA aura.bin aura-raw.elf build_cfg.h build_tag.h > SHA256SUMS
        tar -czf "../../$rev.tar.gz" AURA_SHA aura.bin aura-raw.elf build_cfg.h build_tag.h SHA256SUMS
    )
done

%install
mkdir -p %{buildroot}%{_datadir}/%{name}
install -m 0644 %{control}.tar.gz %{candidate}.tar.gz %{buildroot}%{_datadir}/%{name}/

%check
for rev in %{control} %{candidate}; do
    (
        cd "aura-$rev/build"
        sha256sum --check SHA256SUMS
        for flag in CHAINLOADING SPTM_VIRT AURACTL; do
            grep -Fx "#define $flag" build_cfg.h
        done
        llvm-objcopy -O binary --strip-debug aura-raw.elf verify.bin
        test "$(sha256sum verify.bin | cut -d' ' -f1)" = "$(sha256sum aura.bin | cut -d' ' -f1)"
    )
done

%files
%license aura-%{candidate}/LICENSE aura-%{candidate}/3rdparty_licenses/*
%{_datadir}/%{name}
