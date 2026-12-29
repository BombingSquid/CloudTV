#!/usr/bin/env bash
set -euo pipefail

tvcloud_root="$(cd -- "$(dirname -- "$0")/../.." && pwd)"
tvcloud_source="${TVCLOUD_PANSOU_SOURCE:-$tvcloud_root/.tvcloud-build/pansou}"
tvcloud_app="${1:?Pass the prepared TuvoraTV checkout}"
tvcloud_go="${TVCLOUD_GO:-go}"
tvcloud_ndk="${ANDROID_NDK_HOME:?Set ANDROID_NDK_HOME}"
tvcloud_revision="$(<"$tvcloud_root/android/pansou/REVISION")"

if [[ ! -d "$tvcloud_source/.git" ]]; then
    mkdir -p -- "$tvcloud_source"
    git -C "$tvcloud_source" init -q
    git -C "$tvcloud_source" fetch --depth 1 https://github.com/fish2018/pansou.git "$tvcloud_revision"
    git -C "$tvcloud_source" checkout --detach FETCH_HEAD
fi
[[ "$(git -C "$tvcloud_source" rev-parse HEAD)" == "$tvcloud_revision" ]]
tvcloud_atomic="$tvcloud_root/android/pansou/atomic-32.patch"
if ! git -C "$tvcloud_source" apply --reverse --check "$tvcloud_atomic" 2>/dev/null; then
    git -C "$tvcloud_source" apply --check "$tvcloud_atomic"
    git -C "$tvcloud_source" apply "$tvcloud_atomic"
fi
tvcloud_search_patch="$tvcloud_root/android/pansou/search.patch"
if ! git -C "$tvcloud_source" apply --reverse --check "$tvcloud_search_patch" 2>/dev/null; then
    git -C "$tvcloud_source" apply "$tvcloud_search_patch"
fi
mkdir -p "$tvcloud_source/cmd/tvcloud"
cp "$tvcloud_root/android/pansou/"{search,jni}.go "$tvcloud_source/cmd/tvcloud/"
cp "$tvcloud_root/android/pansou/plugin_snapshot.go" "$tvcloud_source/plugin/tvcloud_snapshot.go"
cp "$tvcloud_root/android/pansou/service_snapshot.go" "$tvcloud_source/service/tvcloud_snapshot.go"
install -Dm644 "$tvcloud_source/LICENSE" "$tvcloud_app/app/src/main/assets/licenses/PanSou-MIT.txt"
# Sonic does not support 32-bit Go; preserve its UseNumber semantics with encoding/json.
cp "$tvcloud_root/android/pansou/json.go" "$tvcloud_source/util/json/json.go"
rm -f "$tvcloud_source/util/json/adapter.go"
cd -- "$tvcloud_source"

export GOPROXY="${GOPROXY:-https://goproxy.cn,https://proxy.golang.org,direct}"
export GOTOOLCHAIN=local GOOS=android CGO_ENABLED=1
tvcloud_bin="$tvcloud_ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
read -r -a tvcloud_abis <<< "${TVCLOUD_ABIS:-armeabi-v7a}"
for tvcloud_arch in "${tvcloud_abis[@]}"; do
        case "$tvcloud_arch" in
            armeabi-v7a) export GOARCH=arm GOARM=7 CC="$tvcloud_bin/armv7a-linux-androideabi24-clang" ;;
            arm64-v8a) export GOARCH=arm64 CC="$tvcloud_bin/aarch64-linux-android24-clang"; unset GOARM ;;
            x86) export GOARCH=386 GO386=sse2 CC="$tvcloud_bin/i686-linux-android24-clang"; unset GOARM ;;
            x86_64) export GOARCH=amd64 CC="$tvcloud_bin/x86_64-linux-android24-clang"; unset GOARM ;;
            *) exit 2 ;;
        esac
        tvcloud_output="$tvcloud_app/app/src/main/jniLibs/$tvcloud_arch"
        mkdir -p "$tvcloud_output"
        "$tvcloud_go" build -trimpath -ldflags="-s -w" -buildmode=c-shared -o "$tvcloud_output/libtvcloud_search.so" ./cmd/tvcloud
        rm -f "$tvcloud_output/libtvcloud_search.h"
done
