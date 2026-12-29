"""Build a Windows x64 installer on Linux, without loading Windows code on the host."""
import argparse
import filecmp
from hashlib import file_digest
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import freeze

WORK = freeze.ROOT / ".tvcloud-build/windows"
DEPS = WORK / "deps"
STAGE = WORK / "cross/CloudTV"
PYTHON = "python-3.12.10-embed-amd64.zip"
PYTHON_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
BUILD_ONLY = {"altgraph", "pefile", "pyinstaller", "pyinstaller-hooks-contrib", "pywin32-ctypes", "setuptools"}
QT_PLUGINS = {"iconengines", "imageformats", "networkinformation", "platforminputcontexts",
              "platforms", "styles", "tls"}
QT_MODULES = {"Qt" + name + ".pyd" for name in (
    "Core", "Gui", "Network", "OpenGL", "OpenGLWidgets", "Positioning", "PrintSupport", "Qml", "Quick",
    "QuickWidgets", "Svg", "WebChannel", "WebEngineCore", "WebEngineWidgets", "Widgets",
)}
WINDOWS_API = {
    "win32/win32crypt.pyd": "win32crypt.pyd",
    "win32/lib/pywintypes.py": "pywintypes.py",
    "pywin32_system32/pywintypes312.dll": "pywintypes312.dll",
    "win32/license.txt": "win32/license.txt",
    "win32com/License.txt": "win32com/License.txt",
}


def checked(path, digest):
    with path.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError(f"Archive SHA-256 mismatch: {path}")
    return path


def wheel_lock():
    for line in (freeze.WINDOWS / "requirements-win-x64.lock").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        package, digest = line.split(" --hash=sha256:")
        name, version = package.split("==")
        pattern = name.replace("-", "_") + "-" + version + "-*.whl"
        yield name, digest, list((DEPS / "wheels").glob(pattern))


def prepare_dependencies():
    DEPS.mkdir(parents=True, exist_ok=True)
    if not (DEPS / PYTHON).is_file():
        partial = DEPS / (PYTHON + ".part")
        for mirror in ("https://mirrors.huaweicloud.com/python/", "https://www.python.org/ftp/python/"):
            try:
                with urllib.request.urlopen(mirror + "3.12.10/" + PYTHON, timeout=60) as response:
                    with partial.open("wb") as stream:
                        shutil.copyfileobj(response, stream)
                checked(partial, PYTHON_SHA256).replace(DEPS / PYTHON)
                break
            except (OSError, ValueError) as error:
                print(f"{mirror}: {error}", file=sys.stderr)
        else:
            raise SystemExit(f"Unable to fetch a verified copy of {PYTHON}")
    checked(DEPS / PYTHON, PYTHON_SHA256)
    if any(not files for _, _, files in wheel_lock()):
        subprocess.run([
            sys.executable, "-m", "pip", "--isolated", "download", "--require-hashes", "--no-deps",
            "--only-binary=:all:", "--platform", "win_amd64", "--python-version", "3.12",
            "--implementation", "cp", "--index-url",
            os.environ.get("CLOUDTV_PYPI_INDEX", "https://pypi.tuna.tsinghua.edu.cn/simple"),
            "-r", freeze.WINDOWS / "requirements-win-x64.lock", "--dest", DEPS / "wheels",
        ], check=True)
    subprocess.run([sys.executable, "-I", TOOLS / "prepare-mpv.py", DEPS / "bin"], check=True)


def verified_wheels():
    wheels = {}
    for name, digest, files in wheel_lock():
        if len(files) != 1:
            raise SystemExit(f"Expected one wheel for {name} in {DEPS / 'wheels'}")
        wheels[name] = checked(files[0], digest)
    return wheels


def runtime_file(package, filename):
    path = Path(filename)
    parts = path.parts
    if not parts or path.is_absolute() or ".." in parts:
        raise ValueError(f"Invalid wheel member {filename}")
    if parts[0].endswith(".dist-info"):
        return filename
    if any(part in {"tests", "__pycache__", "benchmarks", "datasets"} for part in parts):
        return None
    if package == "pywin32":
        return WINDOWS_API.get(filename)
    if parts[0] == "PySide6":
        if len(parts) == 2:
            if path.suffix == ".py" or path.name == "QtWebEngineProcess.exe" or path.name in QT_MODULES:
                return filename
            if path.suffix == ".dll" and not path.name.startswith(("avcodec-", "avformat-", "avutil-", "swresample-", "swscale-")):
                return filename
        if parts[1] in {"resources", "translations", "support"} and ".debug." not in filename:
            return filename
        if parts[1] == "plugins" and parts[2] in QT_PLUGINS:
            return filename
        return None
    if path.suffix in {".exe", ".lib", ".h", ".pyi", ".pth", ".pdb", ".whl"} or parts[0].endswith(".data"):
        return None
    return filename


def unpack_runtime(internal, wheels):
    with zipfile.ZipFile(checked(DEPS / PYTHON, PYTHON_SHA256)) as python:
        for name in python.namelist():
            if name.endswith((".dll", ".pyd", ".zip", "._pth", ".txt")):
                python.extract(name, internal)
    for name, wheel in wheels.items():
        if name in BUILD_ONLY:
            continue
        with zipfile.ZipFile(wheel) as archive:
            for item in archive.infolist():
                if item.is_dir():
                    continue
                target = runtime_file(name, item.filename)
                if target:
                    dest = internal / target
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    with archive.open(item) as reader, dest.open("wb") as writer:
                        shutil.copyfileobj(reader, writer)
    for dll in freeze.CRT:
        shutil.copyfile(internal / "PySide6" / dll, internal / dll)


def project_files():
    # The embedded interpreter has an isolated ._pth file. Keep the same import
    # paths and raw matcher files as the native PyInstaller distribution.
    for source in (freeze.ROOT / "desktop/cloudtv").glob("*.py"):
        yield source, Path("cloudtv") / source.name
    for name in ("__init__", "bridge", "history", "login", "service"):
        target = Path("cloudtv_macos") / (name + ".py")
        yield freeze.ROOT / "macos" / target, target
    for source in (freeze.OVERLAY / "python").glob("*.py"):
        yield source, Path(source.name)
    for name in ("cloudtv_bootstrap.py", "windows-startup.py"):
        yield TOOLS / name, Path(name)
    for source in (freeze.ROOT / freeze.UI).rglob("*"):
        if source.is_file():
            yield source, source.relative_to(freeze.ROOT)
    for path in freeze.ASSETS:
        yield freeze.ROOT / path, path


def copy_data(internal):
    for source, target in project_files():
        expose(source, internal / target.parent)
    for source, dest in freeze.matcher_data():
        expose(source, internal / dest)
    for filename in freeze.NATIVE:
        source = WORK / "bin" if filename == "pansou.exe" else DEPS / "bin"
        expose(source / filename, internal / "bin")
    licenses = internal / "licenses"
    expose(freeze.WINDOWS / "licenses", licenses)
    for notice in (*freeze.LICENSES, WORK / "bin/PanSou-MIT.txt", DEPS / "bin/VulkanRT-License.txt"):
        expose(notice, licenses)
    expose(internal / "LICENSE.txt", licenses / "Python")
    for source, dest in freeze.wheel_notices(internal):
        expose(source, internal / dest)


def expose(source, dest):
    if source.is_dir():
        shutil.copytree(source, dest, dirs_exist_ok=True)
    else:
        dest.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source, dest / source.name)


def launcher():
    cc = shutil.which("x86_64-w64-mingw32-gcc") or shutil.which("x86_64-w64-mingw32-gcc-posix")
    if not cc:
        raise SystemExit("Install MinGW-w64 GCC for x64.")
    version = freeze.VERSION
    info = version.replace(".", ",") + ",0"
    rc = WORK / "cross/CloudTV.rc"
    rc.write_text(f'''1 ICON "{freeze.WINDOWS / 'CloudTv.Desktop/Assets/app.ico'}"
1 24 "{TOOLS / 'launcher.manifest'}"
1 VERSIONINFO
FILEVERSION {info}
PRODUCTVERSION {info}
FILEOS 0x40004
FILETYPE 1
BEGIN
 BLOCK "StringFileInfo"
 BEGIN
  BLOCK "080404B0"
  BEGIN
   VALUE "CompanyName", "CloudTV contributors"
   VALUE "FileDescription", "CloudTV"
   VALUE "FileVersion", "{version}"
   VALUE "ProductName", "CloudTV"
   VALUE "ProductVersion", "{version}"
   VALUE "OriginalFilename", "CloudTV.exe"
  END
 END
 BLOCK "VarFileInfo"
 BEGIN
  VALUE "Translation", 0x0804, 1200
 END
END
''', encoding="utf-8")
    obj = rc.with_suffix(".o")
    subprocess.run(["x86_64-w64-mingw32-windres", "--preprocessor", cc, "--preprocessor-arg=-E",
                    "--preprocessor-arg=-xc", "-O", "coff", rc, obj], check=True)
    subprocess.run([cc, "-std=c11", "-Os", "-s", "-static", "-municode", "-mwindows",
                    "-Wl,--no-insert-timestamp", TOOLS / "launcher.c", obj, "-o", STAGE / "CloudTV.exe"], check=True)


def stage(wheels):
    subprocess.run([sys.executable, "-I", TOOLS / "prepare-mpv.py", DEPS / "bin", "--verify"], check=True)
    subprocess.run([sys.executable, "-I", freeze.ROOT / "desktop/pansou/build.py",
                    "--output", WORK / "bin/pansou.exe"], env=dict(os.environ, GOOS="windows", GOARCH="amd64"), check=True)
    if STAGE.exists():
        shutil.rmtree(STAGE)
    internal = STAGE / "_internal"
    internal.mkdir(parents=True)
    launcher()
    unpack_runtime(internal, wheels)
    copy_data(internal)


def verify_stage():
    freeze.verify(STAGE)
    for source, relative in project_files():
        target = STAGE / "_internal" / relative
        if not target.is_file() or not filecmp.cmp(source, target, shallow=False):
            raise SystemExit(f"Missing or outdated deployment file: {target}. Rebuild the stage.")


def installer(fast):
    paths = sorted(STAGE.rglob("*"), reverse=True)
    manifest = WORK / "cross/uninstall-files.nsh"
    with manifest.open("w", encoding="utf-8-sig") as stream:
        for item in paths:
            relative = str(item.relative_to(STAGE)).replace("/", "\\").replace("$", "$$")
            command = "RMDir" if item.is_dir() else "Delete"
            stream.write(f'{command} "$INSTDIR\\{relative}"\n')
    size = (sum(file.stat().st_size for file in paths if file.is_file()) + 1023) // 1024
    out = WORK / f"CloudTV-Setup-{freeze.VERSION}-x64.exe"
    compression = ["-DCLOUDTV_FAST_COMPRESSION"] if fast else []
    subprocess.run(["makensis", "-V2", "-INPUTCHARSET", "UTF8", *compression, f"-DVERSION={freeze.VERSION}",
                    f"-DSTAGE={STAGE}", f"-DREMOVE_FILES={manifest}", f"-DOUT_FILE={out}",
                    f"-DSTAGE_SIZE_KB={size}", "CloudTV.nsi"], cwd=freeze.WINDOWS / "installer", check=True)
    with out.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    out.with_suffix(".exe.sha256").write_text(f"{digest}  {out.name}\n", encoding="ascii")
    print(digest, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    opt = parser.add_mutually_exclusive_group()
    opt.add_argument("--stage-only", action="store_true")
    opt.add_argument("--installer-only", action="store_true")
    parser.add_argument("--fast", action="store_true", help="Use faster zlib compression for a larger installer.")
    args = parser.parse_args()
    if not args.installer_only:
        prepare_dependencies()
    wheels = verified_wheels()
    # pefile is pure Python, and its wheel was checked against the Windows lock.
    sys.path.insert(0, str(wheels["pefile"]))
    if not args.installer_only:
        stage(wheels)
    verify_stage()
    if not args.stage_only:
        installer(args.fast)


if __name__ == "__main__":
    main()
