#!/usr/bin/bash
#
# than@redhat.com, new download script from GitHub.
#

GITHUB_REPO="chromium-linux-tarballs/chromium-tarballs"
WORK_DIR="$(pwd)/chromium_clean_build"

echo "=== 1. Fetching latest stable release from GitHub ==="
mkdir -p "${WORK_DIR}"
cd "${WORK_DIR}"

# Fetch the latest release tag name using GitHub API
VERSION=$(curl -s "https://api.github.com/repos/${GITHUB_REPO}/releases/latest" | grep -oP '"tag_name": "\K[^"]+')

if [ -z "${VERSION}" ]; then
  echo "Error: Could not determine the latest release from GitHub." >&2
  exit 1
fi

echo "Latest version found: ${VERSION}"

TARBALL_NAME="chromium-${VERSION}-linux.tar.xz"
CLEAN_TARBALL_NAME="chromium-${VERSION}-clean.tar.xz"
DOWNLOAD_URL="https://github.com/${GITHUB_REPO}/releases/download/${VERSION}/${TARBALL_NAME}"

# === 2. Download the Tarball ===
if [ ! -f "${TARBALL_NAME}" ]; then
  echo "=== 2. Downloading ${TARBALL_NAME} ==="
  wget -O "${TARBALL_NAME}" "${DOWNLOAD_URL}"
else
  echo "=== 2. Archive ${TARBALL_NAME} already exists locally ==="
fi

# === 3. Extract the Source ===
echo "=== 3. Extracting source code ==="
UNPACK_DIR="chromium-${VERSION}"
rm -rf "${UNPACK_DIR}"
tar -xf "${TARBALL_NAME}"

cd "${UNPACK_DIR}"

# === 4. Remove Proprietary Blobs & Precompiled Binaries ===
echo "=== 4. Removing proprietary blobs, binary files ==="
rm -rf build/linux/debian_bullseye_amd64-sysroot/ \
       build/linux/debian_bullseye_i386-sysroot/ \
       buildtools/linux64/ \
       third_party/node/linux/node-linux-x64/ \
       third_party/rust-toolchain/ \
       third_party/rust-src/ \
       third_party/devtools-frontend/src/third_party/esbuild/ \
       third_party/devtools-frontend/src/third_party/rollup_libs/ \
       third_party/devtools-frontend/src/node_modules/@rollup/rollup-linux-x64-gnu/ \
       third_party/enterprise_companion/chromium_linux64/ \
       third_party/enterprise_companion/chromium_mac_amd64/ \
       third_party/enterprise_companion/chromium_mac_arm64/ \
       third_party/enterprise_companion/chromium_win_x86/ \
       third_party/enterprise_companion/chromium_win_x86_64/ \
       third_party/enterprise_companion/chromium_linux64/cipd/ \
       third_party/ninja/ \
       third_party/openscreen/src/third_party/ninja/ \
       third_party/updater/chrome_linux64/ \
       third_party/updater/chrome_linux64_sans_iid/cipd/ \
       third_party/updater/chromium_linux64/ \
       third_party/updater/chromium_linux64_sans_iid/cipd/ \
       third_party/dawn/third_party/ninja/ \
       third_party/dawn/tools/golang/ \
       third_party/depot_tools/external_bin/ \
       third_party/libei/cipd/ \
       third_party/gperf/cipd/ \
       third_party/node/linux/node-linux-x64.tar.gz \
       buildtools/third_party/eu-strip/bin/eu-strip \
       buildtools/linux64/gn

# Find and delete all precompiled executables, dynamic libraries, and Java archives
find . -type f \( -name "*.exe" -o -name "*.dll" -o -name "*.so" -o -name "*.dylib" -o -name "*.jar" \) -delete

# Remove ffmpeg source
find third_party/ffmpeg/* -type d | xargs rm -rf

# Clean openh264 from proprietary things
find third_party/openh264/* -type d | xargs rm -rf

# === 5. Repack as -lite.tar.xz ===
echo "=== 5. Creating clean archive: ${CLEAN_TARBALL_NAME} ==="
cd ..

# Compress using xz with multithreading enabled (-T0 utilizes all CPU cores)
tar -cf - "${UNPACK_DIR}" | xz -v -9 -T0 > "${CLEAN_TARBALL_NAME}"

# Clean up temporary extracted folder
rm -rf "${UNPACK_DIR}"

echo "=== SUCCESS ==="
echo "Cleaned Lite Tarball created at: ${WORK_DIR}/${CLEAN_TARBALL_NAME}"
