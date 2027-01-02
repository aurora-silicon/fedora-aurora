%global commit 33c14eee6d747bb9e2e4ddc2d1bbab9286b70a5f
# Loaded by its path, never linked: no package may depend on it.
%global __provides_exclude_from ^%{_libdir}/liftblas/.*$
Name:           liftblas
Version:        0.2.1
Release:        1%{?dist}
Summary:        Large FP32 and FP64 matrix products on the GPU, behind the usual BLAS calls
License:        BSD-3-Clause
URL:            https://github.com/BL3IP/liftblas
# Upstream tag v0.2.1 (33c14eee6d74), pinned in sources.json.
Source0:        liftblas-%{commit}.tar.gz
ExclusiveArch:  aarch64

BuildRequires:  gcc
BuildRequires:  glslang
BuildRequires:  make
BuildRequires:  openblas-devel
BuildRequires:  vulkan-headers
# one test looks whether the library loads it
BuildRequires:  vulkan-loader%{?_isa}
# Opened with dlopen() at the first large product.
Requires:       vulkan-loader%{?_isa}

%description
LiftBLAS stands in front of the CPU BLAS of one program and runs its large
matrix products (SGEMM and DGEMM) on the GPU, through Vulkan cooperative
matrices. Everything else goes to the CPU library as before.

It is used for one command at a time: liftblas COMMAND. Installing it changes
nothing for other programs. There are built-in numbers for the M5 Max; on any
other Mac everything stays on the CPU until liftblas-calibrate has measured it.

%prep
%autosetup -n liftblas-%{commit}

%build
# -O3 as in the Makefile: the measurements in the README were made with it.
%make_build PREFIX=%{_prefix} LIBDIR=%{_libdir} CFLAGS="%{optflags} -O3" LDFLAGS="%{build_ldflags}"

%install
%make_install PREFIX=%{_prefix} LIBDIR=%{_libdir} CFLAGS="%{optflags} -O3" LDFLAGS="%{build_ldflags}"

%check
# Without a Vulkan driver: every product must arrive at the CPU library, with the same results.
%make_build tests PREFIX=%{_prefix} LIBDIR=%{_libdir} CFLAGS="%{optflags} -O3" LDFLAGS="%{build_ldflags}"
VK_DRIVER_FILES=/nonexistent tests/run.sh build/libliftblas.so

%files
%license LICENSE
%doc README.md CHANGELOG.md
%{_bindir}/liftblas
%{_bindir}/liftblas-calibrate
%{_mandir}/man1/liftblas.1*
%{_mandir}/man1/liftblas-calibrate.1*
%dir %{_libdir}/liftblas
%{_libdir}/liftblas/libliftblas.so

%changelog
* Sat Jan 02 2027 BL3IP <230514768+BL3IP@users.noreply.github.com> - 0.2.1-1
- Package LiftBLAS 0.2.1.
