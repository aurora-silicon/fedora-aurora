#! /usr/bin/bash
#
# Need to install following rpms first:
# rpm-build rpmdevtools rpmlint golang go-rpm-macros tar gzip patch git
#

path=$PWD
echo "Downloading upstream typescript..."
curl -fL https://github.com/microsoft/TypeScript/archive/refs/tags/v7.0.2.tar.gz \
  -o TypeScript-7.0.2.tar.gz
tar xf TypeScript-7.0.2.tar.gz
pushd TypeScript-7.0.2/tsc
export GOTOOLCHAIN=local
export GOPROXY=https://proxy.golang.org
echo "Creating vendor archive file..."
go mod vendor
tar -czf $path/TypeScript-7.0.2-vendor.tar.gz vendor
popd
echo "$path/TypeScript-7.0.2-vendor.tar.gz is created."
