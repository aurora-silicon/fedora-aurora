%global commit cb962a804ba0eec80219593620def20cd5f4a962

Name: aurora-nvidia-egpu
Version: 0.1.14
Release: 1%{?dist}
Summary: Opt-in Thunderbolt/USB4 NVIDIA eGPU bring-up and desktop session integration
License: MIT
URL: https://github.com/aurora-silicon/aurora-platform
Source0: aurora-nvidia-egpu-%{commit}.tar.gz
BuildArch: noarch
BuildRequires: make python3 systemd-rpm-macros
Requires: bash coreutils gawk kmod systemd
Recommends: nvidia-open-aurora-dkms
Suggests: xorg-x11-drv-nvidia-libs

%description
Opt-in runtime and session integration for discrete NVIDIA eGPUs attached over
Thunderbolt/USB4 PCIe tunneling on Apple Silicon Macs. Installs modprobe
defaults, udev hotplug/detach triggers, a boot bring-up service, and a systemd
user environment generator that selects NVIDIA Vulkan/GLX/EGL/GBM only when an
NVIDIA eGPU with a connected external display is active. Undocked Macs remain
untouched.

Prerequisite: matching NVIDIA Vulkan/EGL/GLX/GBM userspace providing
nvidia_icd.json (for example, RPM Fusion xorg-x11-drv-nvidia-libs or NVIDIA
Linux aarch64 userspace). Because proprietary NVIDIA userspace is not shipped in
Fedora repositories, aurora-nvidia-egpu.service is gated on ConditionPathExists
for nvidia_icd.json and is only auto-enabled when an NVIDIA ICD is already
installed.

%prep
%autosetup -n aurora-platform-%{commit}

%build

%check
python3 -m unittest tests.test_nvidia_egpu

%install
make install-egpu DESTDIR=%{buildroot} PREFIX=%{_prefix}
install -Dm644 /dev/stdin %{buildroot}%{_presetdir}/90-aurora-nvidia-egpu.preset <<'EOF'
enable aurora-nvidia-egpu.service
EOF

%post
if [ "$1" -eq 1 ]; then
  if [ -r /usr/share/vulkan/icd.d/nvidia_icd.json ] || [ -r /etc/vulkan/icd.d/nvidia_icd.json ]; then
    %systemd_post aurora-nvidia-egpu.service
  else
    echo "aurora-nvidia-egpu: NVIDIA userspace ICD (nvidia_icd.json) not found; install NVIDIA userspace then run: systemctl enable --now aurora-nvidia-egpu.service" >&2
  fi
fi

%preun
%systemd_preun aurora-nvidia-egpu.service

%postun
%systemd_postun aurora-nvidia-egpu.service

%files
%license LICENSE
%{_libexecdir}/aurora/aurora-nvidia-egpu-up
%{_unitdir}/aurora-nvidia-egpu.service
%{_modprobedir}/aurora-nvidia-egpu.conf
%{_udevrulesdir}/70-aurora-nvidia-egpu.rules
%{_prefix}/lib/systemd/user-environment-generators/60-aurora-egpu
%config(noreplace) %{_sysconfdir}/profile.d/aurora-egpu.sh
%{_presetdir}/90-aurora-nvidia-egpu.preset
%{_datadir}/doc/aurora-nvidia-egpu/

%changelog
* Tue Dec 08 2026 DjDeveloperr <hey@djdev.me> - 0.1.14-1
- Package opt-in aurora-nvidia-egpu integration from aurora-platform cb962a80,
  gating service activation on installed NVIDIA userspace (nvidia_icd.json).
