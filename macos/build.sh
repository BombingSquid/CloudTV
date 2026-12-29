#!/usr/bin/env bash
# Freeze the shared client for the architecture of this macOS Python.
set -euo pipefail
cd "$(dirname "$0")/.."
python="${PYTHON:-python3}"
build="$PWD/.tvcloud-build/macos"
bin="$PWD/.tvcloud-build/desktop"
icon="android/overlay/res/mipmap-xxxhdpi/ic_launcher.png"
if [[ "$(uname -s)" != Darwin ]]; then
    echo "CloudTV.app 需要在 macOS 上构建。" >&2
    exit 1
fi
"$python" -c 'import platform,sys; sys.exit(0 if int(platform.mac_ver()[0].split(".")[0])>=15 else "libtorrent 需要 macOS 15 或更高版本")'
mpv="${CLOUDTV_LIBMPV:-}"
if [[ -z "$mpv" ]] && command -v brew >/dev/null; then
    mpv="$(brew --prefix mpv)/lib/libmpv.dylib"
fi
if [[ ! -f "$mpv" ]]; then
    echo "请安装 mpv 或将 CLOUDTV_LIBMPV 设为 libmpv.dylib 的完整路径。" >&2
    exit 1
fi
mkdir -p "$build"
# Give ctypes an unversioned filename inside the bundle even with a versioned input library.
cp -L "$mpv" "$build/libmpv.dylib"
# grey_matcher verifies the original source bytes and reading table at startup.
matcher=(--collect-binaries onnxruntime --add-data "$PWD/android/overlay/assets/tvcloud-matcher:assets/tvcloud-matcher")
for name in matching episodes hanzi; do
    matcher+=(--add-data "$PWD/android/overlay/python/$name.py:.")
done
for file in "$PWD"/android/overlay/python/matcher613/*.{py,tsv,LICENSE.txt}; do
    matcher+=(--add-data "$file:matcher613")
done
DYLD_FALLBACK_LIBRARY_PATH="$(dirname "$mpv"):/usr/lib" PYTHONPATH="$PWD/desktop" \
    "$python" -c 'import libtorrent, mpv, keyring.backends.macOS, cloudtv.window'
"$python" desktop/pansou/build.py --output "$bin/pansou"
"$python" -m PyInstaller --noconfirm --clean --onedir --windowed --name CloudTV \
    --workpath "$build/work" --distpath "$build/dist" --specpath "$build" \
    --icon "$PWD/$icon" --osx-bundle-identifier app.tvcloud.macos \
    --paths "$PWD" --paths "$PWD/desktop" --paths "$PWD/macos" --paths "$PWD/android/overlay/python" \
    --hidden-import mpv --hidden-import libtorrent --hidden-import cloudtv.subtitle_files \
    --hidden-import keyring.backends.macOS "${matcher[@]}" \
    --add-binary "$bin/pansou:bin" --add-binary "$build/libmpv.dylib:bin" \
    --add-data "$PWD/VERSION:." --add-data "$PWD/desktop/ui:desktop/ui" --add-data "$PWD/assets/featured.json:assets" \
    --add-data "$PWD/$icon:$(dirname "$icon")" \
    --add-data "$bin/PanSou-MIT.txt:licenses" --add-data "$PWD/windows/licenses/LICENSE:licenses" \
    --add-data "$PWD/windows/licenses/libtorrent-BSD.txt:licenses" \
    --add-data "$PWD/windows/licenses/LGPL-3.txt:licenses" \
    --add-data "$PWD/windows/CloudTv.Desktop/Assets/mpv/LICENSE-mpv.txt:licenses" \
    --add-data "$PWD/android/overlay/assets/licenses/OpenCC.txt:licenses" \
    --add-data "$PWD/android/overlay/assets/licenses/pypinyin-reading.txt:licenses" \
    "$PWD/desktop/cloudtv/__main__.py"
app="$build/dist/CloudTV.app/Contents"
test -x "$app/MacOS/CloudTV"
version="$(PYTHONPATH="$PWD/desktop" "$python" -c 'from cloudtv import VERSION; print(VERSION)')"
plutil -replace CFBundleShortVersionString -string "$version" "$app/Info.plist"
plutil -insert CFBundleVersion -string "$version" "$app/Info.plist"
plutil -insert LSMinimumSystemVersion -string 15.0 "$app/Info.plist"
codesign --force --sign - --timestamp=none "$build/dist/CloudTV.app"
codesign --verify --deep --strict "$build/dist/CloudTV.app"
for item in VERSION bin/pansou bin/libmpv.dylib desktop/ui/index.html assets/featured.json; do
    test -f "$app/Frameworks/$item" || test -f "$app/Resources/$item"
done
echo "$build/dist/CloudTV.app"
