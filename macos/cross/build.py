"""Assemble a single-architecture, ad-hoc signed CloudTV.app from verified macOS inputs."""
import argparse
import hashlib
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
from zipfile import ZipFile

from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / ".tvcloud-build/mac-cross"
sys.path.insert(0, str(ROOT / "desktop"))
from cloudtv import VERSION

ICON = Path("android/overlay/res/mipmap-xxxhdpi/ic_launcher.png")
QT = set(("Core Gui Widgets OpenGL OpenGLWidgets Network PrintSupport WebChannel WebEngineCore "
          "WebEngineWidgets Positioning Qml QmlMeta QmlModels QmlWorkerScript Quick QuickWidgets Svg "
          "DBus Xml Concurrent").split())


def runtime_file(path):
    parts = path.parts
    if "tests" in parts or path.suffix in (".pyi", ".pyc", ".pth") or any(p.endswith(".data") for p in parts):
        return False
    if parts[0] != "PySide6":
        return True
    if len(parts) == 2:
        return (path.name.endswith((".py", ".dylib")) or
                path.name in {f"Qt{name}.abi3.so" for name in QT})
    if parts[1] == "support":
        return True
    if parts[1] != "Qt":
        return False
    if parts[2] == "plugins":
        if path.name == "libqpdf.dylib":
            return False
        return parts[3] in ("imageformats", "iconengines", "styles", "networkinformation", "tls") or path.name == "libqcocoa.dylib"
    if parts[2] == "translations":
        return path.name in ("qt_zh_CN.qm", "qtbase_zh_CN.qm", "qtwebengine_zh_CN.qm", "qtdeclarative_zh_CN.qm")
    if parts[2] == "lib" and parts[3] in {f"Qt{name}.framework" for name in QT}:
        return parts[4:6] == ("Versions", "A")
    return False


def thin(raw, arch):
    # Keep the original Mach-O slice, including load commands. Sign after assembly.
    if raw[:4] == b"\xca\xfe\xba\xbe":
        count, = struct.unpack_from(">I", raw, 4)
        for i in range(count):
            cpu, _, offset, size, _ = struct.unpack_from(">5I", raw, 8 + i * 20)
            if cpu == {"arm64": 0x100000c, "x86_64": 0x1000007}[arch]:
                return raw[offset:offset + size]
        raise ValueError(f"Missing {arch} in universal binary")
    return raw


def wheels(deps, packages, arch):
    for row in (HERE / f"{arch}.sha256").read_text().splitlines():
        sha, filename = row.split()
        wheel = deps / filename
        with wheel.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != sha:
                raise ValueError(f"Unverified wheel {wheel}")
        if wheel.name.startswith("pillow-"):  # Only the build host needs the icon encoder.
            continue
        with ZipFile(wheel) as z:
            for item in z.infolist():
                name = Path(item.filename)
                if name.is_absolute() or ".." in name.parts:
                    raise ValueError(name)
                if item.is_dir() or not runtime_file(name):
                    continue
                data = thin(z.read(item), arch)
                out = packages / name
                out.parent.mkdir(exist_ok=True, parents=True)
                out.write_bytes(data)
                out.chmod(0o755 if data[:4] == b"\xcf\xfa\xed\xfe" else 0o644)
    for fw in (packages / "PySide6/Qt/lib").glob("*.framework"):
        (fw / "Versions/Current").symlink_to("A")
        for child in (fw / "Versions/A").iterdir():
            (fw / child.name).symlink_to("Versions/Current/" + child.name)


def application(resources):
    packages = resources / "packages"
    overlay = ROOT / "android/overlay"
    for folder, target in (
        (ROOT / "desktop/cloudtv", packages / "cloudtv"),
        (overlay / "python", packages),
        (overlay / "python/matcher613", packages / "matcher613"),
    ):
        target.mkdir(parents=True, exist_ok=True)
        for file in folder.iterdir():
            if file.suffix in (".py", ".tsv", ".txt"):
                shutil.copyfile(file, target / file.name)
    bridge = packages / "cloudtv_macos"
    bridge.mkdir()
    for name in ("__init__", "bridge", "service", "history", "login"):
        shutil.copyfile(ROOT / "macos/cloudtv_macos" / f"{name}.py", bridge / f"{name}.py")
    shutil.copytree(ROOT / "desktop/ui", resources / "desktop/ui")
    shutil.copyfile(ROOT / "VERSION", resources / "VERSION")
    shutil.copytree(overlay / "assets/tvcloud-matcher", resources / "assets/tvcloud-matcher")
    shutil.copyfile(ROOT / "assets/featured.json", resources / "assets/featured.json")
    (resources / ICON.parent).mkdir(parents=True)
    shutil.copyfile(ROOT / ICON, resources / ICON)
    with Image.open(ROOT / ICON) as icon:
        icon.save(resources / "CloudTV.icns")
    notices = resources / "licenses"
    shutil.copytree(BUILD / "mpv/licenses", notices / "mpv")
    for name in ("windows/licenses/LICENSE", "windows/licenses/LGPL-3.txt", "windows/licenses/libtorrent-BSD.txt",
                 "windows/CloudTv.Desktop/Assets/mpv/LICENSE-mpv.txt", "android/overlay/assets/licenses/OpenCC.txt",
                 "android/overlay/assets/licenses/pypinyin-reading.txt"):
        shutil.copyfile(ROOT / name, notices / Path(name).name)


def assemble(arch):
    deps = BUILD / "deps" / arch
    prefix = deps / "python"
    app = BUILD / arch / "CloudTV.app"
    contents = app / "Contents"
    if app.is_dir():
        shutil.rmtree(app)
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Frameworks").mkdir()
    resources = contents / "Resources"
    packages = resources / "packages"
    shutil.copyfile(prefix / "lib/libpython3.12.dylib", contents / "Frameworks/libpython3.12.dylib")
    shutil.copytree(prefix / "lib/python3.12", resources / "lib/python3.12",
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__", "tkinter", "_tkinter*", "turtledemo", "idlelib"))
    subprocess.run([os.environ.get("ZIG", "zig"), "cc", "-target", arch.replace("arm64", "aarch64") + "-macos.15.0",
                    "-O2", "-I", prefix / "include/python3.12", "-L", prefix / "lib", HERE / "launcher.c",
                    "-lpython3.12", "-Wl,-headerpad,0x1000", "-Wl,-rpath,@executable_path/../Frameworks",
                    "-Wl,-rpath,@executable_path/../Resources/bin",
                    "-o", contents / "MacOS/CloudTV"], check=True)
    wheels(deps, packages, arch)
    application(resources)
    shutil.copytree(BUILD / "mpv" / arch, resources / "bin", symlinks=True)
    index = BUILD / "index" / arch.replace("x86_64", "amd64")
    shutil.copy(index / "pansou", resources / "bin/pansou")
    shutil.copyfile(index / "PanSou-MIT.txt", resources / "licenses/PanSou-MIT.txt")
    (resources / "qt.conf").write_text("[Paths]\nPrefix = packages/PySide6/Qt\n")
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundlePackageType": "APPL", "CFBundleName": "CloudTV", "CFBundleExecutable": "CloudTV",
        "CFBundleDisplayName": "CloudTV", "CFBundleIdentifier": "app.tvcloud.macos",
        "CFBundleIconFile": "CloudTV.icns", "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION, "LSMinimumSystemVersion": "15.0",
        "NSHighResolutionCapable": True, "NSSupportsAutomaticGraphicsSwitching": True,
    }))
    subprocess.run([BUILD / "tools/rcodesign", "sign", "-C", "/dev/null", app], check=True)
    app.chmod(0o755)
    for file in app.rglob("*"):
        if not file.is_symlink():
            file.chmod(0o755 if file.is_dir() or file.stat().st_mode & 0o111 else 0o644)
    print(app)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arch", choices=("arm64", "x86_64"))
    assemble(parser.parse_args().arch)
