#!/usr/bin/env bash
set -euo pipefail

tvcloud_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
tvcloud_source="$tvcloud_root/.tvcloud-build/tuvora"
tvcloud_revision=57248d91541f6e277717be1f63c30f873b9228c5

if [[ "${1:-}" == --mobile ]]; then
    tvcloud_base="$tvcloud_source"
    tvcloud_source="$tvcloud_root/.tvcloud-build/tuvora-mobile"
    if [[ ! -d "$tvcloud_source/.git" && -d "$tvcloud_base/.git" ]]; then
        git clone --quiet --local "$tvcloud_base" "$tvcloud_source"
    fi
fi

if [[ ! -d "$tvcloud_source/.git" ]]; then
    mkdir -p -- "$(dirname -- "$tvcloud_source")"
    git clone --depth 1 --branch v1.20.2 https://github.com/paradox-kush/TuvoraTV.git "$tvcloud_source" >&2
fi

if [[ "$(git -C "$tvcloud_source" rev-parse HEAD)" != "$tvcloud_revision" ]]; then
    printf '%s\n' 'The checkout is not at the pinned TuvoraTV revision.' >&2
    exit 1
fi

tvcloud_patch="$tvcloud_root/android/tvcloud.patch"
tvcloud_previous="$tvcloud_source/.git/tvcloud-applied.patch"
tvcloud_phone_patch="$tvcloud_root/android/mobile/mobile.patch"
tvcloud_phone_previous="$tvcloud_source/.git/phone-applied.patch"
if [[ "${1:-}" == --mobile && -s "$tvcloud_phone_previous" ]]; then
    git -C "$tvcloud_source" apply --reverse "$tvcloud_phone_previous"
    rm "$tvcloud_phone_previous"
fi
if ! git -C "$tvcloud_source" apply --reverse --check "$tvcloud_patch" 2>/dev/null; then
    if [[ -s "$tvcloud_previous" ]]; then
        git -C "$tvcloud_source" apply --reverse --check "$tvcloud_previous"
        git -C "$tvcloud_source" apply --reverse "$tvcloud_previous"
    fi
    git -C "$tvcloud_source" apply --check "$tvcloud_patch"
    git -C "$tvcloud_source" apply "$tvcloud_patch"
fi
cp "$tvcloud_patch" "$tvcloud_previous"
if [[ "${1:-}" == --mobile && -s "$tvcloud_phone_patch" ]]; then
    git -C "$tvcloud_source" apply "$tvcloud_phone_patch"
    cp "$tvcloud_phone_patch" "$tvcloud_phone_previous"
fi
mkdir -p "$tvcloud_source/app/src/main/python"
cp "$tvcloud_root"/android/overlay/python/*.py "$tvcloud_source/app/src/main/python/"
rm -rf "$tvcloud_source/app/src/main/python/matcher613"
if [[ -d "$tvcloud_root/android/overlay/python/matcher613" ]]; then
    cp -R "$tvcloud_root/android/overlay/python/matcher613" "$tvcloud_source/app/src/main/python/"
fi
cp -R "$tvcloud_root/android/overlay/java/com/nuvio/tv/cloud" "$tvcloud_source/app/src/main/java/com/nuvio/tv/"
cp "$tvcloud_root"/android/shared/java/com/nuvio/tv/cloud/*.kt "$tvcloud_source/app/src/main/java/com/nuvio/tv/cloud/"
cp -R "$tvcloud_root/android/overlay/res/." "$tvcloud_source/app/src/main/res/"
install -m644 "$tvcloud_root/assets/wordmark.png" "$tvcloud_source/app/src/main/res/drawable-nodpi/app_logo_wordmark.png"
cp -R "$tvcloud_root/android/overlay/assets/tvcloud-metadata" "$tvcloud_source/app/src/main/assets/"
cp -R "$tvcloud_root/android/overlay/assets/tvcloud-vad" "$tvcloud_source/app/src/main/assets/"
install -Dm644 "$tvcloud_root/android/overlay/assets/licenses/Silero-VAD.txt" "$tvcloud_source/app/src/main/assets/licenses/Silero-VAD.txt"
rm -rf "$tvcloud_source/app/src/main/assets/tvcloud-matcher"
if [[ -d "$tvcloud_root/android/overlay/assets/tvcloud-matcher" ]]; then
    cp -R "$tvcloud_root/android/overlay/assets/tvcloud-matcher" "$tvcloud_source/app/src/main/assets/"
fi

install -Dm644 "$tvcloud_root/android/overlay/assets/licenses/OpenCC.txt" "$tvcloud_source/app/src/main/assets/licenses/OpenCC.txt"
if [[ -f "$tvcloud_root/android/overlay/assets/licenses/pypinyin-reading.txt" ]]; then
    install -Dm644 "$tvcloud_root/android/overlay/assets/licenses/pypinyin-reading.txt" "$tvcloud_source/app/src/main/assets/licenses/pypinyin-reading.txt"
fi
install -Dm644 "$tvcloud_source/LICENSE" "$tvcloud_source/app/src/main/assets/licenses/TuvoraTV-GPL-3.0.txt"
if [[ "${1:-}" == --mobile ]]; then
    (
        cd "$tvcloud_root/android/overlay/python"
        python3 -B -c 'import json; from datetime import date; from browse_catalog import options; print(json.dumps(options(date(1900, 1, 1)), ensure_ascii=False))'
    ) > "$tvcloud_source/app/src/main/assets/browse-options.json"
fi
printf '%s\n' "$tvcloud_source"
