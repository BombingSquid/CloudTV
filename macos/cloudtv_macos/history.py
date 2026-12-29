"""Recent items keep stable IDs, never a transfer ticket or a playback URL."""

import json
import math
import re
from pathlib import Path

from PySide6.QtCore import QFileDevice, QIODevice, QSaveFile


def poster_url(value: str) -> str:
    match = re.fullmatch(
        r"https://(?:image\.tmdb\.org|media\.themoviedb\.org)/t/p/[^/]+/([\w.-]+)", value
    )
    return f"https://image.tmdb.org/t/p/w342/{match[1]}" if match else ""


def _entry(row: dict) -> dict:
    kind, key, title = row["type"], row["id"], row["name"]
    if kind == "local":
        if not Path(key).is_absolute():
            raise ValueError("Not a local file")
    elif kind not in ("movie", "series") or not re.fullmatch(r"(?:tmdb:|tt)[0-9]{1,12}", key):
        raise ValueError("Unknown media ID")
    if not isinstance(title, str) or not title:
        raise ValueError("Missing title")
    source = row.get("source", "")
    position, duration = float(row.get("position", 0)), float(row.get("duration", 0))
    if not all(math.isfinite(x) and x >= 0 for x in (position, duration)):
        raise ValueError("Invalid time")
    return {
        "type": kind, "id": key, "name": title, "year": str(row.get("year", "")),
        "poster": poster_url(row.get("poster") or ""),
        "season": int(row.get("season", -1)), "episode": int(row.get("episode", -1)),
        "source": source if re.fullmatch(r"[0-9a-f]{24}", source) else "",
        "position": position, "duration": duration, "finished": bool(row.get("finished")),
    }


def identity(row: dict) -> tuple:
    return row["type"], row["id"], row.get("season", -1), row.get("episode", -1)


class History:
    def __init__(self, directory: Path):
        self.path = directory / "history.json"
        self.items = []
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(rows, list):
            for row in rows[:100]:
                try:
                    self.items.append(_entry(row))
                except (KeyError, ValueError, TypeError, OverflowError):
                    continue

    def get(self, row: dict) -> dict | None:
        return next((item for item in self.items if identity(item) == identity(row)), None)

    def record(self, row: dict) -> None:
        item = _entry(row)
        self._save([item] + [i for i in self.items if identity(i) != identity(item)][:99])

    def remove(self, row: dict | None = None) -> None:
        self._save([i for i in self.items if row is not None and identity(i) != identity(row)])

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = json.dumps(items, ensure_ascii=False, allow_nan=False).encode()
        file = QSaveFile(str(self.path))
        permissions = QFileDevice.Permission.ReadOwner | QFileDevice.Permission.WriteOwner
        if not (file.open(QIODevice.WriteOnly) and file.setPermissions(permissions)
                and file.write(data) == len(data) and file.commit()):
            raise OSError("无法写入观看记录")
        self.items = items
