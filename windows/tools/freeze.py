"""Freeze and check the shared desktop entry point for Windows x64."""
import argparse
import filecmp
import os
import re
from pathlib import Path
import subprocess
import sys
import sysconfig

WINDOWS = Path(__file__).resolve().parents[1]
ROOT = WINDOWS.parent
VERSION = (ROOT / "VERSION").read_text(encoding="ascii").strip()
ICON = Path("android/overlay/res/mipmap-xxxhdpi/ic_launcher.png")
UI = Path("desktop/ui")
ENTRY = ROOT / "desktop/cloudtv/__main__.py"
SEARCH_PATHS = ("desktop", "macos", "android/overlay/python", ".")
CRT = ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll", "vcruntime140_1.dll")
NATIVE = ("pansou.exe", "libmpv-2.dll", "vulkan-1.dll")
QT = (
    "Qt6Core.dll", "Qt6WebEngineCore.dll", "Qt6WebEngineWidgets.dll", "Qt6OpenGLWidgets.dll",
    "Qt6WebChannel.dll", "QtWebEngineProcess.exe", "plugins/platforms/qwindows.dll",
    "resources/icudtl.dat", "resources/qtwebengine_resources.pak", "resources/v8_context_snapshot.bin",
    "resources/qtwebengine_resources_100p.pak", "resources/qtwebengine_resources_200p.pak",
    "translations/qtwebengine_locales/en-US.pak", "translations/qtwebengine_locales/zh-CN.pak",
)
ASSETS = (Path("VERSION"), Path("assets/wordmark.png"), Path("assets/featured.json"), ICON)
OVERLAY = ROOT / "android/overlay"
MODEL = Path("assets/tvcloud-matcher")
MODEL_LIBRARIES = (
    "onnxruntime/capi/onnxruntime.dll", "onnxruntime/capi/onnxruntime_providers_shared.dll",
    "onnxruntime/capi/onnxruntime_pybind11_state.pyd", "numpy/_core/_multiarray_umath.cp312-win_amd64.pyd",
)
ORT_NOTICES = ("LICENSE", "ThirdPartyNotices.txt", "Privacy.md")
LICENSES = (
    ROOT / "android/overlay/assets/licenses/OpenCC.txt",
    ROOT / "android/overlay/assets/licenses/pypinyin-reading.txt",
    WINDOWS / "CloudTv.Desktop/Assets/mpv/LICENSE-mpv.txt",
    WINDOWS / "CloudTv.Desktop/Assets/mpv/LICENSE-mpv-GPL.txt",
)


def wheel_notices(site):
    for info in sorted(site.glob("*.dist-info")):
        for file in sorted(info.rglob("*")):
            if file.is_file() and file.name.lower().startswith(("license", "copying")):
                if file.name != "LicenseRef-Qt-Commercial.txt":
                    yield file, "licenses/" + info.name.removesuffix(".dist-info")
    yield site / "win32/license.txt", "licenses/pywin32"
    yield site / "win32com/License.txt", "licenses/pywin32-com"
    for name in ORT_NOTICES:
        yield site / "onnxruntime" / name, "licenses/onnxruntime"


def matcher_data():
    yield OVERLAY / MODEL, MODEL
    # grey_matcher checks raw source bytes through pkgutil.get_data(), including
    # the reading table's license. Do not ship developer __pycache__ directories.
    scripts = OVERLAY / "python"
    for pattern in ("*.py", "*.tsv", "reading.LICENSE.txt"):
        for path in sorted((scripts / "matcher613").glob(pattern)):
            yield path, "matcher613"
    for name in ("matching.py", "episodes.py", "hanzi.py"):
        yield scripts / name, "."


def check_matcher(internal):
    for source, dest in matcher_data():
        files = source.iterdir() if source.is_dir() else (source,)
        for path in files:
            deployed = internal / dest / path.name
            if not deployed.is_file() or not filecmp.cmp(path, deployed, shallow=False):
                raise SystemExit(f"Missing or modified v6.13 matcher file: {deployed}")
    if (internal / "matcher613/__pycache__").exists():
        raise SystemExit("Remove compiled matcher caches by rebuilding before distribution.")


def write_version(work):
    # The Windows application and NSIS installer use the same product metadata.
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )
    version = (*map(int, VERSION.split(".")), 0)
    strings = [
        StringStruct("CompanyName", "CloudTV contributors"), StringStruct("FileDescription", "CloudTV"),
        StringStruct("ProductName", "CloudTV"), StringStruct("OriginalFilename", "CloudTV.exe"),
        StringStruct("FileVersion", VERSION), StringStruct("ProductVersion", VERSION),
    ]
    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=version, prodvers=version, fileType=1, OS=0x40004),
        kids=[StringFileInfo([StringTable("080404B0", strings)]),
              VarFileInfo([VarStruct("Translation", [0x0804, 1200])])],
    )
    (work / "version.txt").write_text(str(info), encoding="utf-8")


def arguments(configuration, work, site):
    args = [
        sys.executable, "-I", "-m", "PyInstaller", "--clean", "--noconfirm", "--onedir", "--noupx",
        "--console" if configuration == "Debug" else "--windowed", "--name", "CloudTV",
        "--contents-directory", "_internal", "--distpath", str(WINDOWS / "dist" / configuration),
        "--workpath", str(work / "work"), "--specpath", str(work),
        "--runtime-hook", str(WINDOWS / "tools/windows-startup.py"), "--icon", str(ROOT / ICON),
        "--collect-binaries", "onnxruntime", "--version-file", str(work / "version.txt"),
    ]
    for path in SEARCH_PATHS:
        args.extend(["--paths", str(ROOT / path)])
    for name in ("cloudtv.subtitle_files", "mpv", "libtorrent", "win32crypt", "pywintypes",
                 "PySide6.QtWebChannel", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets"):
        args.extend(["--hidden-import", name])
    for name in NATIVE:
        args.extend(["--add-binary", f"{work / 'bin' / name}:bin"])
    # libtorrent is imported outside PySide6. It also needs the VC++ runtime.
    for name in CRT:
        args.extend(["--add-binary", f"{site / 'PySide6' / name}:."])
    data = [
        (ROOT / UI, UI),
        *matcher_data(),
        *((ROOT / path, path.parent) for path in ASSETS),
        (WINDOWS / "licenses", "licenses"),
        *((path, "licenses") for path in LICENSES),
        (work / "bin/PanSou-MIT.txt", "licenses"),
        (work / "bin/VulkanRT-License.txt", "licenses"),
        (Path(sys.base_prefix) / "LICENSE.txt", "licenses/Python"),
        *wheel_notices(site),
    ]
    for src, dest in data:
        args.extend(["--add-data", f"{src}:{dest}"])
    return [*args, str(ENTRY)]


def check_ui(ui):
    html = (ui / "index.html").read_text(encoding="utf-8")
    for local in re.findall(r'<(?:link|img|script)\b[^>]*\b(?:src|href)="([^"]+)"', html):
        if local != "qrc:///qtwebchannel/qwebchannel.js" and not (ui / local).is_file():
            raise SystemExit(f"Missing UI asset: {local}")


def verify(stage):
    internal = stage / "_internal"
    required = [
        "python312.dll", "certifi/cacert.pem", "libtorrent/__init__.cp312-win_amd64.pyd",
        "cryptography/hazmat/bindings/_rust.pyd", "desktop/ui/index.html", "desktop/ui/Lucide-LICENSE.txt",
        "licenses/LICENSE", "licenses/PanSou-MIT.txt", "licenses/VulkanRT-License.txt",
        "licenses/LGPL-3.txt", "licenses/libtorrent-BSD.txt", "licenses/Python/LICENSE.txt",
        "licenses/SOURCES.txt", *ASSETS, *CRT, *MODEL_LIBRARIES,
        *(f"licenses/onnxruntime/{name}" for name in ORT_NOTICES),
        *(f"PySide6/{name}" for name in QT),
        *(f"bin/{name}" for name in NATIVE),
        *(f"licenses/{path.name}" for path in LICENSES),
        *(path.relative_to(ROOT) for path in (ROOT / UI).rglob("*") if path.is_file()),
    ]
    for path in (stage / "CloudTV.exe", *(internal / name for name in required)):
        if not path.is_file() or not path.stat().st_size:
            raise SystemExit(f"Missing or empty deployment file: {path}")
    if {path.name for path in stage.iterdir()} != {"CloudTV.exe", "_internal"}:
        raise SystemExit("Unexpected files in the CloudTV distribution root. Run a clean build.")
    if (internal / "VERSION").read_text(encoding="ascii").strip() != VERSION:
        raise SystemExit("The packaged application version does not match the repository VERSION.")
    check_ui(internal / UI)
    check_matcher(internal)
    for pattern in ("libscipy_openblas64_*.dll", "msvcp140-*.dll"):
        if not any(path.stat().st_size for path in (internal / "numpy.libs").glob(pattern)):
            raise SystemExit(f"Missing NumPy runtime: {pattern}")
    for name in ("win32crypt.pyd", "pywintypes312.dll"):
        if not any(path.stat().st_size for path in internal.rglob(name) if path.is_file()):
            raise SystemExit(f"Missing Windows credential component: {name}")
    import pefile

    for image in (stage / "CloudTV.exe", internal / "bin/pansou.exe", internal / "PySide6/QtWebEngineProcess.exe"):
        with pefile.PE(str(image), fast_load=True) as executable:
            if executable.FILE_HEADER.Machine != pefile.MACHINE_TYPE["IMAGE_FILE_MACHINE_AMD64"]:
                raise SystemExit(f"Expected a Windows x64 executable: {image}")
            if image.name == "CloudTV.exe":
                executable.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
                info = getattr(executable, "VS_FIXEDFILEINFO", [])
                major, minor, patch = map(int, VERSION.split("."))
                expected = (major << 16 | minor, patch << 16)
                if not info or (info[0].ProductVersionMS, info[0].ProductVersionLS) != expected:
                    raise SystemExit(f"Expected CloudTV.exe product version {VERSION}. Rebuild the stage.")
    subprocess.run([sys.executable, "-I", WINDOWS / "tools/prepare-mpv.py",
                    internal / "bin", "--verify"], check=True)
    print(f"Verified CloudTV Windows x64 layout: {stage}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("configuration", choices=("Debug", "Release"))
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if not args.verify:
        if sys.version_info[:2] != (3, 12) or sysconfig.get_platform() != "win-amd64":
            raise SystemExit("Build on Windows x64 with CPython 3.12.")
        check_ui(ROOT / UI)
        work = ROOT / ".tvcloud-build/windows" / args.configuration
        site = Path(sysconfig.get_path("platlib"))
        write_version(work)
        env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work / "cache"))
        subprocess.run(arguments(args.configuration, work, site), cwd=ROOT, env=env, check=True)
    verify(WINDOWS / "dist" / args.configuration / "CloudTV")


if __name__ == "__main__":
    main()
