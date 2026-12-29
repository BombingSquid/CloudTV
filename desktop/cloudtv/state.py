"""Small local preferences and native-only file handles."""
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading


def write_json(path, data):
    content = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    handle, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_json(path, initial):
    if not path.exists():
        return initial
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("本机资料无法读取。请检查数据目录，原有文件已保留。") from None


def validate(data):
    profiles = data.get("profiles") if isinstance(data, dict) else None
    if not isinstance(profiles, list) or not 1 <= len(profiles) <= 6:
        raise ValueError("个人资料数量不正确")
    ids = set()
    for item in profiles:
        identity = item.get("id") if isinstance(item, dict) else None
        if not isinstance(identity, str) or not re.fullmatch("[a-z0-9]{1,40}", identity):
            raise ValueError("无效的个人资料")
        ids.add(identity)
        if (not isinstance(item.get("prefs"), dict) or not isinstance(item.get("name"), str)
                or not 0 < len(item["name"].strip()) <= 32):
            raise ValueError("无效的个人资料")
    if "main" not in ids or data.get("active") not in ids or len(profiles) != len(ids):
        raise ValueError("请检查个人资料")


class State:
    def __init__(self, root: Path):
        self.root = root
        self.path = root / "profiles.json"
        self.lock = threading.RLock()
        self.data = read_json(self.path, {
            "active": "main",
            "profiles": [{"id": "main", "name": "本地用户", "color": 0, "prefs": {}}],
        })
        validate(self.data)

    @property
    def directory(self):
        return self.root / "profiles" / self.data["active"]

    @property
    def prefs(self):
        return next(x["prefs"] for x in self.data["profiles"] if x["id"] == self.data["active"])

    def save(self, data, switch=False):
        validate(data)
        with self.lock:
            if not switch and self.data["active"] != data["active"]:
                raise ValueError("个人资料已经切换，请重新打开应用")
            write_json(self.path, data)
            self.data = data

    def remove(self, identity):
        """Only remove private app data. Download files can be anywhere, even under the profile."""
        with self.lock:
            profiles = [p for p in self.data["profiles"] if p["id"] != identity]
            if identity in ("main", self.data["active"]) or len(profiles) == len(self.data["profiles"]):
                raise ValueError("请先切换至另一份资料")
            folder = self.root / "profiles" / identity
            if folder.resolve() != self.root.resolve() / "profiles" / identity:
                raise ValueError("资料目录已更改，请检查路径")
            try:
                for name in ("quark.vault", "aliyun.vault", "Services.vault", "AnimeSkip.vault", "NuvioPlugins.vault",
                             "files.json", "downloads.json", "cloud-v2.db", "cloud-v2.db-journal",
                             "cloud-v2.db-wal", "cloud-v2.db-shm"):
                    (folder / name).unlink(missing_ok=True)
                self.save({**self.data, "profiles": profiles})
            except OSError:
                raise ValueError("未能完全清除本机资料，请检查目录权限后重试") from None
            return True

    def remember_file(self, path: Path):
        if not path.is_file() or path.suffix.lower() not in {
            ".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm", ".ts", ".m2ts", ".mpg", ".mpeg", ".flv", ".wmv",
        }:
            raise ValueError("请选择本机视频文件")
        with self.lock:
            registry = self.directory / "files.json"
            files = read_json(registry, {})
            key = next((k for k, value in files.items() if value == str(path)), None)
            if key is None:
                key = "file_" + secrets.token_hex(16)
                files[key] = str(path)
                write_json(registry, files)
            return {"id": key, "type": "local", "name": path.stem, "tv": False}

    def resolve_file(self, key):
        with self.lock:
            files = read_json(self.directory / "files.json", {})
            if key not in files or not Path(files[key]).is_file():
                raise ValueError("本机文件已移动或被删除，请重新选择")
            return files[key]
