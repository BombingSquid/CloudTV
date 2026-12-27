"""Download the bundled demo artwork and trailer for the Windows prototype.

Usage:  python windows/tools/fetch_media.py

Artwork comes from Cinemeta / Metahub (the same public metadata source CloudTV
uses on Android). The trailer is the CC-BY Sintel trailer from Blender Foundation.
The downloaded files are committed as local assets so the prototype works offline.
"""

from __future__ import annotations

import io
import json
import shutil
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "CloudTv.Desktop" / "Assets"
MEDIA = ASSETS / "Media"
REPO = ROOT.parent

ITEMS = [
    ("tt0816692", "movie"),
    ("tt1375666", "movie"),
    ("tt15239678", "movie"),
    ("tt15398776", "movie"),
    ("tt0468569", "movie"),
    ("tt13539646", "movie"),
    ("tt0245429", "movie"),
    ("tt0111161", "movie"),
    ("tt1856101", "movie"),
    ("tt1392190", "movie"),
    ("tt0133093", "movie"),
    ("tt0903747", "series"),
    ("tt11280740", "series"),
    ("tt3581920", "series"),
    ("tt0944947", "series"),
]

TRAILER_URL = "https://download.blender.org/durian/trailer/sintel_trailer-720p.mp4"
UA = {"User-Agent": "CloudTV-Windows-Prototype/0.1"}


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def save_jpeg(data: bytes, target: Path, max_width: int) -> None:
    image = Image.open(io.BytesIO(data)).convert("RGB")
    if image.width > max_width:
        image = image.resize(
            (max_width, round(image.height * max_width / image.width)),
            Image.Resampling.LANCZOS,
        )
    image.save(target, "JPEG", quality=86, optimize=True, progressive=True)
    print(f"{target.name}: {image.width}x{image.height}, {target.stat().st_size // 1024} KB")


def main() -> None:
    MEDIA.mkdir(parents=True, exist_ok=True)

    for imdb_id, kind in ITEMS:
        meta_url = f"https://v3-cinemeta.strem.io/meta/{kind}/{imdb_id}.json"
        meta = json.loads(fetch(meta_url))["meta"]
        poster_url = meta["poster"].replace("/poster/small/", "/poster/large/")
        backdrop_url = meta["background"].replace("/background/small/", "/background/medium/")
        save_jpeg(fetch(poster_url), MEDIA / f"{imdb_id}-poster.jpg", 500)
        save_jpeg(fetch(backdrop_url), MEDIA / f"{imdb_id}-backdrop.jpg", 1600)

    trailer = MEDIA / "sintel_trailer.mp4"
    trailer.write_bytes(fetch(TRAILER_URL))
    print(f"{trailer.name}: {trailer.stat().st_size // 1024} KB")

    wordmark_src = REPO / "web" / "wordmark.png"
    if wordmark_src.exists():
        shutil.copyfile(wordmark_src, ASSETS / "wordmark.png")

    icon_src = REPO / "android" / "overlay" / "res" / "mipmap-xxxhdpi" / "ic_launcher.png"
    if icon_src.exists():
        icon = Image.open(icon_src).convert("RGBA")
        icon.save(
            ASSETS / "app.ico",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
        print("app.ico written")


if __name__ == "__main__":
    main()
