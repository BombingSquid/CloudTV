#!/usr/bin/env bash
set -euo pipefail

tvcloud_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
tvcloud_sdk="${ANDROID_HOME:?Set ANDROID_HOME to the installed SDK}"
tvcloud_workers="$(nproc)"
export ANDROID_NDK_HOME="${ANDROID_NDK_HOME:-$tvcloud_sdk/ndk/29.0.14206865}"

tvcloud_mobile=false
if [[ "${1:-}" == "--mobile" ]]; then
    shift
    tvcloud_mobile=true
fi
if "$tvcloud_mobile"; then
    tvcloud_tv_src="$("$tvcloud_root/android/prepare-source.sh" --mobile)"
else
    tvcloud_tv_src="$("$tvcloud_root/android/prepare-source.sh")"
fi
tvcloud_variant=debug
if [[ "${1:-}" == "--release" ]]; then
    shift
    tvcloud_variant=release
    tvcloud_keys="${XDG_DATA_HOME:-$HOME/.local/share}/tvcloud/signing"
    export NUVIO_RELEASE_STORE_FILE="${TVCLOUD_KEYSTORE:-$tvcloud_keys/tvcloud.p12}"
    export NUVIO_RELEASE_KEY_ALIAS=tvcloud
    NUVIO_RELEASE_STORE_PASSWORD="$(<"${TVCLOUD_KEYSTORE_PASSPHRASE:-$tvcloud_keys/passphrase}")"
    export NUVIO_RELEASE_STORE_PASSWORD NUVIO_RELEASE_KEY_PASSWORD="$NUVIO_RELEASE_STORE_PASSWORD"
fi
tvcloud_suffix=
[[ "$tvcloud_variant" == release ]] || tvcloud_suffix=-preview
if "$tvcloud_mobile"; then
    tvcloud_abi="${TVCLOUD_MOBILE_TEST_ABI:-arm64-v8a}"
    [[ "$tvcloud_abi" == arm64-v8a || "$tvcloud_abi" == x86_64 ]]
    TVCLOUD_ABIS="$tvcloud_abi" "$tvcloud_root/android/pansou/build.sh" "$tvcloud_tv_src"
    cd -- "$tvcloud_tv_src"
    "${TVCLOUD_GRADLE:-gradle}" --parallel --max-workers="$tvcloud_workers" -I "$tvcloud_root/android/mirrors.gradle" \
        "-PtvcloudMobileAbi=$tvcloud_abi" ":app:assembleFull${tvcloud_variant^}" "$@"
    tvcloud_built="app/build/outputs/apk/full/$tvcloud_variant/app-full-$tvcloud_variant.apk"
    if [[ "$tvcloud_abi" == x86_64 ]]; then tvcloud_suffix=-emulator; fi
    tvcloud_name="CloudTV-Mobile-$tvcloud_abi$tvcloud_suffix.apk"
else
    "$tvcloud_root/android/pansou/build.sh" "$tvcloud_tv_src"
    cd -- "$tvcloud_tv_src"
    "${TVCLOUD_GRADLE:-gradle}" --parallel --max-workers="$tvcloud_workers" -I "$tvcloud_root/android/mirrors.gradle" ":app:assembleFull${tvcloud_variant^}" "$@"
    tvcloud_built="app/build/outputs/apk/full/$tvcloud_variant/app-full-$tvcloud_variant.apk"
    tvcloud_name="CloudTV-armeabi-v7a$tvcloud_suffix.apk"
fi
tvcloud_output="$tvcloud_root/.tvcloud-build/artifacts"
mkdir -p "$tvcloud_output"
tvcloud_apk="$tvcloud_output/$tvcloud_name"
cp "$tvcloud_built" "$tvcloud_apk"
"$tvcloud_sdk/build-tools/36.0.0/apksigner" verify --min-sdk-version 24 "$tvcloud_apk"
cd -- "$tvcloud_output"
sha256sum "$(basename -- "$tvcloud_apk")" > "$(basename -- "$tvcloud_apk").sha256"
printf '%s\n' "$tvcloud_apk"
