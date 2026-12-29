"""Prepare the pinned Windows player DLLs. Never execute downloaded files."""
import argparse
from hashlib import file_digest
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

MPV = "mpv-dev-x86_64-20261210-git-afd386480c.7z"
MPV_URL = "https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261210/" + MPV
MPV_HASH = "9f7cb0c52e4e1297aa5ab2e33fe59273b81646a8d93b9361042d8d4c875d3af5"

# This libmpv imports vulkan-1.dll before the OpenGL renderer can be selected.
VULKAN = "VulkanRT-X64-1.4.370.0-Components.zip"
VULKAN_URL = "https://sdk.lunarg.com/sdk/download/1.4.370.0/windows/" + VULKAN
VULKAN_HASH = "c6da9e9a9cd77302e93fa4d1c5e1bbe7587abad80108d5dbebebe0d9ee9dd82f"
FILES = {
    "libmpv-2.dll": "0cdea144d82472c0fa7b74e6184d30cbea123d2bcad9f4f8dec9bded4fccb62a",
    "vulkan-1.dll": "9498883131ff5cf0519700bdcda52713c917b2355cc277af8fade5fd2fe45969",
    "VulkanRT-License.txt": "404deb98dabf3e54bf9070d59676b31d69a3da2f9f6e56bdf09ad315c04c718c",
}


def matches(path, sha256):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest() == sha256


def archive(tmp, key, url, expected):
    if os.environ.get(key):
        path = Path(os.environ[key]).resolve(strict=True)
    else:
        path = tmp / url.rsplit("/", 1)[1]
        with urllib.request.urlopen(url, timeout=90) as response, path.open("wb") as dest:
            shutil.copyfileobj(response, dest)
    if not matches(path, expected):
        raise SystemExit(f"Unexpected archive SHA-256: {path.name}")
    return path


def prepare(output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        tmp = Path(work)
        if not matches(output / "libmpv-2.dll", FILES["libmpv-2.dll"]):
            seven_zip = shutil.which("7z") or shutil.which("7zz")
            if not seven_zip:
                installed = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe"
                if not installed.is_file():
                    raise SystemExit("7-Zip is required to extract libmpv.")
                seven_zip = str(installed)
            mpv = archive(tmp, "CLOUDTV_MPV_ARCHIVE", MPV_URL, MPV_HASH)
            subprocess.run([seven_zip, "e", "-o" + work, str(mpv), "libmpv-2.dll"], check=True)

        names = ("x64/vulkan-1.dll", "VulkanRT-License.txt")
        if any(not matches(output / Path(n).name, FILES[Path(n).name]) for n in names):
            vk = archive(tmp, "CLOUDTV_VULKAN_ARCHIVE", VULKAN_URL, VULKAN_HASH)
            with zipfile.ZipFile(vk) as source:
                for name in names:
                    entry = Path(VULKAN).stem + "/" + name
                    (tmp / Path(name).name).write_bytes(source.read(entry))

        for name, expected in FILES.items():
            if (tmp / name).exists():
                if not matches(tmp / name, expected):
                    raise SystemExit(f"Unexpected file SHA-256: {name}")
                os.replace(tmp / name, output / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verify", action="store_true", help="Check the deployed DLLs without fetching anything.")
    args = parser.parse_args()
    if args.verify:
        for name in ("libmpv-2.dll", "vulkan-1.dll"):
            if not matches(args.output / name, FILES[name]):
                raise SystemExit(f"Missing or altered player DLL: {name}")
    else:
        prepare(args.output.resolve())
