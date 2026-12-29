"""Serialized, resumable downloads for the active desktop profile."""
from concurrent.futures import CancelledError
from contextlib import suppress
import errno
import hashlib
import http.client
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import stat
import sys
import threading
import time
from urllib.parse import urlsplit

from .state import read_json, write_json


class DownloadError(Exception):
    def __init__(self, message, code="download"):
        super().__init__(message)
        self.code = code


_BUSY = ("queued", "running", "pausing")
_OVERLAP = 64 * 1024
_ID = re.compile(r"[0-9a-f]{32}")
_EXTENSIONS = {".mkv", ".mp4", ".mov", ".avi", ".m4v", ".webm", ".mpg", ".mpeg", ".ts",
               ".m2ts", ".wmv", ".flv", ".rmvb", ".rm", ".ogv", ".vob", ".asf", ".3gp"}
_SOURCE_ERROR = "片源已过期，请重新选择下载版本"
_STORAGE_ERROR = "保存位置未连接或不可写，请检查磁盘或切换位置"
_SPACE_ERROR = "可用空间不足，请释放空间或切换保存位置"
_CHANGED = "原文件已移动或被替换，请检查保存位置"
_ERRORS = {
    "login": "网盘授权已失效，请重新连接后继续下载",
    "drive": "网盘暂时无法提供文件，请检查连接后重试",
    "p2p_disabled": "请先在设置中启用 P2P，再继续下载",
    "p2p_expired": _SOURCE_ERROR,
    "p2p_timeout": "未能连接磁力节点，请稍后重试或切换片源",
    "p2p_cache": "磁力临时缓存空间不足，请释放空间或增大磁力缓存",
    "p2p_busy": "同时使用的磁力片源过多，请稍后再试",
    "p2p_file": "未找到对应的视频，请更换磁力片源",
}


def _safe_error(error):
    if isinstance(error, DownloadError):
        return error
    code = getattr(error, "code", "")
    if code in _ERRORS:
        return DownloadError(_ERRORS[code], code)
    if isinstance(error, OSError):
        if error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            return DownloadError(_SPACE_ERROR, "space")
        if error.errno == errno.EFBIG:
            return DownloadError("文件超过目标磁盘支持的大小，请选择其他位置", "storage")
        if isinstance(error, (FileNotFoundError, PermissionError, NotADirectoryError)):
            return DownloadError(_STORAGE_ERROR, "storage")
    return DownloadError("下载中断，请检查网络和存储空间后重试")


def _check(cancel):
    if cancel.is_set():
        raise CancelledError()


def _text(value, length=160):
    if not isinstance(value, str) or re.search(r"(?i)://|magnet:|token=|cookie:|authorization:", value):
        return ""
    return re.sub(r"[\x00-\x1f\x7f]", "", value).strip()[:length]


def _media(source):
    kind = source.get("type")
    if kind not in ("series", "movie") or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", source.get("id", "")):
        raise DownloadError("请重新选择影片")
    item = {key: _text(source.get(key)) for key in ("id", "key", "type", "name", "en", "genre")}
    if not item["name"]:
        raise DownloadError("影片名称无效")
    item.update(year=_text(str(source.get("year", "")), 4), tv=kind == "series")
    for key in ("poster", "bg", "still"):
        # Keep public art only, never a signed media URL or tracking query.
        url = source.get(key) or ""
        item[key] = url if re.fullmatch(
            r"https://(?:image\.tmdb\.org|media\.themoviedb\.org)/t/p/[\w./-]+", url
        ) else ""
    return item


def _filename(job):
    media = job["media"]
    title = re.sub(r'[\/\\:*?"<>|]', "_", media["name"]).strip(" .")[:45] or "Video"
    episode = f" S{job['season']:02d}E{job['episode']:02d}" if media["tv"] else ""
    return f"{title}{episode} [{job['uid']}]{job['extension']}"


def _directory(folder):
    path = Path(folder)
    if not path.is_absolute() or not path.is_dir() or path.resolve() != path:
        raise DownloadError(_STORAGE_ERROR, "storage")
    return path


def _identity(info):
    return [info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", 0)]


def _paths(job):
    root = _directory(job["folder"])
    if root.name.casefold() != "cloudtv" or _identity(root.stat()) != job["directoryId"]:
        raise DownloadError("原存储设备已更换，请接回原磁盘", "storage")
    target = root / _filename(job)
    return target.with_suffix(target.suffix + ".part"), target


def _owned(path, job, *, changing=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise DownloadError(_CHANGED, "changed") from None
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino
            or _identity(info) != job.get("fileId")
            or not changing and (info.st_size != job["written"] or info.st_mtime_ns != job["mtime"])):
        raise DownloadError(_CHANGED, "changed")
    return info


def _commit(part, target, job):
    # Reserve the name exclusively, including on volumes without hard links.
    _paths(job)
    _owned(part, job)
    if os.name == "nt":
        # Unlike os.replace, Windows rename fails if the destination already exists.
        try:
            os.rename(part, target)
        except FileExistsError:
            raise DownloadError("目标位置已有同名文件，未覆盖原文件", "changed") from None
        return
    try:
        with target.open("xb") as handle:
            reserved = _identity(os.fstat(handle.fileno()))
    except FileExistsError:
        raise DownloadError("目标位置已有同名文件，未覆盖原文件", "changed") from None
    try:
        if _identity(target.lstat()) != reserved:
            raise DownloadError(_CHANGED, "changed")
        os.replace(part, target)
    except Exception:
        with suppress(OSError):
            if _identity(target.lstat()) == reserved:
                target.unlink()
        raise


def _response_size(response, start, offset, job):
    if response.status in (401, 403) and job["provider"] != "magnet":
        raise DownloadError(_ERRORS["login"], "login")
    if response.status in (503, 504) and job["provider"] == "magnet":
        raise DownloadError(_ERRORS["p2p_timeout"], "p2p_timeout")
    if response.status not in (200, 206):
        raise DownloadError("下载源未返回视频，请重新选源或重试")
    headers = response.headers
    mime = headers.get("Content-Type", "").lower()
    if (headers.get("Content-Encoding", "identity").lower() != "identity"
            or any(x in mime for x in ("text/", "html", "json", "mpegurl", "xml"))):
        raise DownloadError("片源未返回可下载的视频文件，请更换版本")
    length = int(headers.get("Content-Length", "-1"))
    if response.status == 206:
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", headers.get("Content-Range", ""))
        if not match:
            raise DownloadError("下载源返回的续传范围无效，请重新选源")
        first, last, total = map(int, match.groups())
        if first != start or last != total - 1 or first > last or length not in (-1, total - first):
            raise DownloadError("续传范围不一致，已保留原进度，请重新选源")
    else:
        # A non-ranged response can be close-delimited. The exact drive file
        # size still lets us detect a truncated body. Index estimates for
        # magnets are not authoritative and cannot be used for this check.
        first, total = 0, length
        if length == -1 and job["provider"] != "magnet":
            total = job["total"]
    if not 0 < total < 2**63:
        raise DownloadError("无法确定视频长度，请重新选择片源")
    etag = headers.get("ETag", "")
    tag = hashlib.sha256(etag.encode()).hexdigest() if etag.startswith('"') and etag.endswith('"') else ""
    if offset and (total < offset or total != job["total"] or job["etag"] and tag and job["etag"] != tag):
        raise DownloadError("视频版本已变更，已保留原进度，请重新选源", "changed")
    return first, total, tag


class Downloads:
    """The renderer only receives task IDs and public metadata, never snapshots or media URLs."""

    def __init__(self, data: Path, drives, p2p):
        self._path = Path(data) / "downloads.json"
        self._drives = drives
        self._p2p = p2p
        self._gate = threading.Condition()
        self._jobs = {}
        self._folders = {}
        self._pending = {}
        self._active = None
        self._last_write = 0.0
        self._socket = None
        self._stopping = threading.Event()
        self._closed = False
        self._store_error = False
        self._load()
        self._worker = threading.Thread(target=self._work, name="CloudTV downloads", daemon=True)
        self._worker.start()

    def _load(self):
        try:
            state = read_json(self._path, {"folders": {}, "jobs": []})
            if not isinstance(state["folders"], dict) or any(
                    not Path(path).is_absolute() or Path(path).name.casefold() != "cloudtv"
                    for path in state["folders"].values()):
                raise ValueError()
            jobs = {}
            for job in state["jobs"]:
                if (not _ID.fullmatch(job["uid"]) or job["uid"] in jobs or job["extension"] not in _EXTENSIONS
                        or job["provider"] not in ("quark", "aliyun", "magnet")
                        or job["status"] not in (*_BUSY, "done", "paused", "failed")
                        or not Path(job["folder"]).is_absolute() or Path(job["folder"]).name.casefold() != "cloudtv"
                        or not 0 <= job["written"] <= job["total"] < 2**63):
                    raise ValueError()
                job["media"] = _media(job["media"])
                if job["status"] in _BUSY:
                    job.update(status="paused", error="上次下载已中断，可继续下载", code="", speed=0)
                    if job.get("fileId"):
                        with suppress(OSError, DownloadError):
                            part, target = _paths(job)
                            path = part if part.exists() else target
                            info = _owned(path, job, changing=True)
                            job.update(written=info.st_size, mtime=info.st_mtime_ns)
                            if path == target and info.st_size == job["total"] > 0:
                                job.update(status="done", snapshot="", error="")
                jobs[job["uid"]] = job
            self._folders = state["folders"]
            self._jobs = jobs
            self._store_error = False
        except (OSError, ValueError, TypeError, KeyError, AttributeError, DownloadError):
            self._store_error = True

    def _save(self):
        if self._store_error:
            raise DownloadError("下载记录无法读取，已保留原记录")
        try:
            write_json(self._path, {"jobs": list(self._jobs.values()), "folders": self._folders})
        except OSError:
            raise DownloadError("无法保存下载记录，请检查本机可用空间", "storage") from None

    @staticmethod
    def _default_folder():
        return Path.home() / ("Movies" if sys.platform == "darwin" else "Videos") / "CloudTV"

    def _folder(self, profile, selected=""):
        if not selected:
            return self._folders.get(profile, str(self._default_folder()))
        parent = Path(selected)
        if not parent.is_absolute() or ".." in parent.parts:
            raise DownloadError("请选择有效的保存目录")
        if parent.is_symlink():
            raise DownloadError(_STORAGE_ERROR, "storage")
        parent = parent.resolve()
        return str(parent if parent.name.casefold() == "cloudtv" else parent / "CloudTV")

    def _storage(self, folder, *, create=False, exclude=""):
        path = Path(folder)
        try:
            if path == self._default_folder() and create:
                path.parent.mkdir(exist_ok=True)
            if create:
                parent = _directory(str(path.parent))
                if not path.exists() and not parent.stat().st_mode & 0o222:
                    raise DownloadError(_STORAGE_ERROR, "storage")
                path.mkdir(mode=0o700, exist_ok=True)
            parent = path if path.exists() else path.parent
            if not parent.exists() and path == self._default_folder():
                parent = Path.home()
            root = _directory(str(parent))
            info = root.stat()
            if not info.st_mode & 0o222 or not os.access(root, os.W_OK) or path.is_symlink():
                raise DownloadError(_STORAGE_ERROR, "storage")
            usage = shutil.disk_usage(root)
            with self._gate:
                reserved = sum(max(0, j["total"] - j["written"]) for j in self._jobs.values()
                               if j["status"] in _BUSY and j["uid"] != exclude and
                               j["directoryId"][0] == info.st_dev)
            return {"folder": folder, "free": usage.free, "total": usage.total,
                    "available": max(0, usage.free - reserved), "reserved": reserved, "error": ""}
        except (OSError, DownloadError):
            return {"folder": folder, "free": 0, "total": 0, "available": 0, "reserved": 0, "error": _STORAGE_ERROR}

    def _check_space(self, job, total):
        space = self._storage(job["folder"], create="directoryId" not in job, exclude=job["uid"])
        if space["error"]:
            raise DownloadError(space["error"], "storage")
        if total - job["written"] > space["available"]:
            raise DownloadError(_SPACE_ERROR, "space")
        directory_id = _identity(_directory(job["folder"]).stat())
        if "directoryId" in job and directory_id != job["directoryId"]:
            raise DownloadError("原存储设备已更换，请接回原磁盘", "storage")
        return directory_id

    def _adapter(self, job):
        return self._p2p if job["provider"] == "magnet" else self._drives

    def _remember(self, kind, profile, value):
        now = time.monotonic()
        with self._gate:
            self._pending = {k: v for k, v in self._pending.items() if v[2] > now}
            if len(self._pending) >= 32:
                self._pending.pop(next(iter(self._pending)))
            token = secrets.token_hex(16)
            self._pending[token] = (kind, profile, now + 600, value)
            return token

    def _pending_value(self, token, kind, profile):
        row = self._pending.get(token)
        if not row or row[0] != kind or row[1] != profile or row[2] < time.monotonic():
            raise DownloadError("确认已失效，请重新操作")
        return row[3]

    def _prepare(self, profile, p, cancel):
        source = p["source"]
        media = _media(p["media"])
        provider = source["provider"]
        if provider not in ("quark", "aliyun", "magnet") or not source.get("ticket") or not source.get("id"):
            raise DownloadError("该片源不支持本机下载")
        ext = Path(source.get("name") or "").suffix.lower()
        job = dict(uid=secrets.token_hex(16), media=media, profile=profile,
                   episode=max(1, int(p.get("episode", 1))) if media["tv"] else 1,
                   season=max(0, int(p.get("season", 1))) if media["tv"] else 1,
                   provider=provider, extension=ext if ext in _EXTENSIONS else ".mkv",
                   resolution=_text(str(source.get("resolution") or ""), 30),
                   label=_text(source.get("label"), 100), total=max(0, int(source.get("size") or 0)),
                   status="queued", written=0, speed=0, error="", code="", mtime=0, etag="",
                   sourceKey=hashlib.sha256(str(source["id"]).encode()).hexdigest())
        if job["total"] >= 2**63 or job["season"] > 20000 or job["episode"] > 20000:
            raise DownloadError("片源信息不完整，请重新选择版本")
        _check(cancel)
        try:
            job["snapshot"] = self._adapter(job).snapshot(source["ticket"])
            if not job["snapshot"]:
                raise DownloadError(_SOURCE_ERROR)
        except CancelledError:
            raise
        except Exception as exc:
            if getattr(exc, "code", "") in _ERRORS:
                raise _safe_error(exc) from None
            raise DownloadError(_SOURCE_ERROR) from None
        _check(cancel)
        job["transfer"] = provider != "magnet" and bool(source.get("requiresTransfer", not source.get("owned")))
        folder = self._folder(profile)
        space = self._storage(folder)
        _check(cancel)
        token = self._remember("start", profile, job)
        return {"token": token, "storage": space, "requiresTransfer": job["transfer"],
                "duplicate": self._duplicate(job, folder)}

    def _duplicate(self, job, folder):
        with self._gate:
            return next((other["uid"] for other in self._jobs.values()
                         if other["profile"] == job["profile"] and other["provider"] == job["provider"]
                         and other["sourceKey"] == job["sourceKey"] and other["folder"] == folder
                         and (other["season"], other["episode"]) == (job["season"], job["episode"])), "")

    def _start(self, profile, p, cancel):
        with self._gate:
            job = self._pending_value(p["token"], "start", profile).copy()
            folder = self._folder(profile, p.get("folder", ""))
            duplicate = self._duplicate(job, folder)
            if duplicate:
                self._pending.pop(p["token"])
                return {"uid": duplicate, "duplicate": True}
            if job["transfer"] and p.get("confirmed") is not True:
                raise DownloadError("请确认将分享文件转存至自己的网盘后再下载")
            job["folder"] = folder
            job["directoryId"] = self._check_space(job, job["total"])
            _check(cancel)
            old = self._folders.copy()
            self._folders[profile] = folder
            self._jobs[job["uid"]] = job
            try:
                self._save()
            except Exception:
                self._jobs.pop(job["uid"])
                self._folders = old
                raise
            self._pending.pop(p["token"])
            self._gate.notify_all()
            return {"uid": job["uid"], "duplicate": False}

    def _listing(self, profile):
        with self._gate:
            jobs = [j.copy() for j in self._jobs.values() if j["profile"] == profile]
            folder = self._folder(profile)
            stalled = time.monotonic() - self._last_write >= 5
        items = []
        for job in jobs:
            item = {k: job[k] for k in ("uid", "media", "season", "episode", "provider", "resolution",
                                         "label", "total", "written", "speed", "status", "error", "code", "folder")}
            item.update(filename=_filename(job), available=False)
            if stalled and job["status"] == "running":
                item["speed"] = 0
            if job["status"] == "done":
                try:
                    _owned(_paths(job)[1], job)
                    item["available"] = True
                except (OSError, DownloadError):
                    item["error"] = "文件不可用，请接回原磁盘或检查保存位置"
            items.append(item)
        return {"items": items, "storage": self._storage(folder)}

    def _selected(self, profile, uids):
        if not isinstance(uids, list) or not uids:
            raise DownloadError("请先选择下载任务")
        result = []
        for uid in dict.fromkeys(uids):
            job = self._jobs.get(uid)
            if not job or profile != job["profile"]:
                raise DownloadError("任务已变化，请刷新后重试")
            result.append(job)
        return result

    def _interrupt(self):
        self._stopping.set()
        if self._socket:
            with suppress(OSError):
                self._socket.shutdown(socket.SHUT_RDWR)

    def _pause(self, jobs):
        for job in jobs:
            if job["uid"] == self._active and job["status"] in ("running", "pausing"):
                job.update(status="pausing", speed=0)
                self._interrupt()
            elif job["status"] == "queued":
                job.update(status="paused", speed=0)

    def _resume(self, jobs):
        changed = []
        try:
            for job in jobs:
                if job["status"] not in ("paused", "failed"):
                    continue
                part, _ = _paths(job)
                if job.get("fileId"):
                    _owned(part, job)
                self._check_space(job, job["total"])
                changed.append((job, job.copy()))
                job.update(status="queued", error="", code="", speed=0)
            self._save()
        except Exception:
            for job, old in changed:
                job.update(old)
            raise
        self._gate.notify_all()

    def _delete(self, profile, p, cancel):
        # A short-lived handle binds confirmation to this profile and these exact IDs.
        uids = self._pending_value(p["token"], "delete", profile)
        self._pending.pop(p["token"])
        jobs = self._selected(profile, uids)
        # Deleting a completed download should also work when the system disk
        # has no room for an intermediate copy of the journal.
        self._pause(jobs)
        deadline = time.monotonic() + 10
        while self._active in uids:
            _check(cancel)
            if time.monotonic() >= deadline:
                raise DownloadError("下载尚未停止，请稍后重试")
            self._gate.wait(0.2)
        jobs = self._selected(profile, uids)
        if any(job["status"] in _BUSY for job in jobs):
            raise DownloadError("任务状态已发生变化，请重新确认")
        _check(cancel)
        targets = []
        if not p.get("keepFiles"):
            for job in jobs:
                if job.get("fileId"):
                    path = _paths(job)[int(job["status"] == "done")]
                    _owned(path, job)
                    targets.append((path, job))
        for path, job in targets:
            _owned(path, job)
            path.unlink()
        before = self._jobs.copy()
        for uid in uids:
            self._jobs.pop(uid)
        try:
            self._save()
        except DownloadError:
            self._jobs = before
            raise

    def dispatch(self, method, p, cancel):
        try:
            return self._dispatch(method, p, cancel)
        except (CancelledError, DownloadError):
            raise
        except Exception as exc:
            raise _safe_error(exc) from None

    def _dispatch(self, method, p, cancel):
        _check(cancel)
        if self._closed:
            raise CancelledError()
        if self._store_error and method == "dl.list":
            with self._gate:
                if self._store_error:
                    self._load()
        if self._store_error:
            raise DownloadError("下载记录无法读取，已保留原记录，请检查存储空间")
        profile = p.get("profileId", "main")
        if not isinstance(profile, str) or not re.fullmatch(r"[a-z0-9]{1,40}", profile):
            raise DownloadError("当前用户资料无效")
        if method == "dl.list":
            return self._listing(profile)
        if method == "dl.prepare":
            return self._prepare(profile, p, cancel)
        if method == "dl.start":
            return self._start(profile, p, cancel)
        if method in ("dl.storage", "dl.setFolder"):
            folder = self._folder(profile, p.get("folder", ""))
            space = self._storage(folder, create=method == "dl.setFolder")
            with self._gate:
                if p.get("token"):
                    job = self._pending_value(p["token"], "start", profile)
                    space["duplicate"] = self._duplicate(job, folder)
                if method == "dl.setFolder":
                    if space["error"]:
                        raise DownloadError(space["error"], "storage")
                    old = self._folders.copy()
                    self._folders[profile] = folder
                    try:
                        self._save()
                    except Exception:
                        self._folders = old
                        raise
            return space
        with self._gate:
            _check(cancel)
            if method == "dl.cancel":
                row = self._pending.get(p.get("token"))
                if row and row[1] == profile:
                    self._pending.pop(p["token"])
                return True
            if method == "dl.delete":
                self._delete(profile, p, cancel)
                return True
            jobs = self._selected(profile, p.get("uids"))
            if method == "dl.pause":
                self._pause(jobs)
                self._save()
            elif method == "dl.resume":
                self._resume(jobs)
            elif method == "dl.requestDelete":
                token = self._remember("delete", profile, [j["uid"] for j in jobs])
                return {"token": token, "count": len(jobs), "written": sum(j["written"] for j in jobs)}
            else:
                raise DownloadError("不支持的下载操作")
            return True

    def resolve(self, uid, cancel):
        _check(cancel)
        with self._gate:
            job = self._jobs.get(uid) if isinstance(uid, str) else None
            if not job or job["status"] != "done":
                raise DownloadError("该任务尚未完成或已被移除")
            try:
                path = _paths(job)[1]
                _owned(path, job)
            except (DownloadError, OSError):
                raise DownloadError("本机视频已移动或不可读，请检查原存储位置") from None
            _check(cancel)
            return str(path)

    def close(self):
        with self._gate:
            self._closed = True
            self._pending.clear()
            self._interrupt()
            self._gate.notify_all()
        self._worker.join(timeout=8)

    def _work(self):
        while True:
            with self._gate:
                while not self._closed:
                    job = next((j for j in self._jobs.values() if j["status"] == "queued"), None)
                    if job:
                        break
                    self._gate.wait()
                if self._closed:
                    return
                self._active = job["uid"]
                self._stopping = threading.Event()
                job.update(status="running", error="", code="")
            failure = None
            try:
                self._download(job)
            except Exception as exc:
                failure = _safe_error(exc)
            finally:
                with self._gate:
                    if job["status"] != "done":
                        if self._stopping.is_set():
                            job.update(status="paused", error="", code="")
                        else:
                            failure = failure or DownloadError("下载中断，请重试")
                            job.update(status="failed", error=str(failure), code=failure.code)
                    job["speed"] = 0
                    # A full disk must not kill the worker. The previous journal still
                    # identifies the file and recovery reconciles its actual byte count.
                    with suppress(DownloadError):
                        self._save()
                    self._active = None
                    self._socket = None
                    self._gate.notify_all()

    def _open_part(self, job, part):
        flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        existing = job.get("fileId")
        if existing:
            _owned(part, job)
        else:
            flags |= os.O_CREAT | os.O_EXCL
        try:
            file = os.fdopen(os.open(part, flags, 0o600), "r+b", buffering=0)
        except FileExistsError:
            raise DownloadError("临时文件已存在，未覆盖原文件", "changed") from None
        try:
            info = os.fstat(file.fileno())
            with self._gate:
                if not existing:
                    job.update(fileId=_identity(info), mtime=info.st_mtime_ns, written=0)
                if _identity(info) != job["fileId"]:
                    raise DownloadError(_CHANGED, "changed")
                _owned(part, job)
                self._save()
            return file
        except Exception:
            file.close()
            raise

    def _download(self, job):
        cancel = self._stopping
        part, target = _paths(job)
        if job.get("fileId"):
            _owned(part, job)
        if os.path.lexists(target):
            raise DownloadError("目标文件已存在，未覆盖原文件", "changed")
        self._check_space(job, job["total"])
        _check(cancel)
        adapter = self._adapter(job)
        url = adapter.restore(job["snapshot"], cancel)
        if not url:
            raise DownloadError(_ERRORS["login"], "login")
        try:
            _check(cancel)
            endpoint = urlsplit(url)
            if (endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port
                    or endpoint.username is not None or endpoint.password is not None):
                raise DownloadError("下载服务地址无效，请重新选择片源")
            connection = http.client.HTTPConnection("127.0.0.1", endpoint.port, timeout=60)
            try:
                offset = job["written"]
                start = max(0, offset - _OVERLAP)
                headers = {"Accept-Encoding": "identity", "Connection": "close", "Range": f"bytes={start}-"}
                connection.connect()
                with self._gate:
                    _check(cancel)
                    self._socket = connection.sock
                path = endpoint.path + (("?" + endpoint.query) if endpoint.query else "")
                connection.request("GET", path, headers=headers)
                with connection.getresponse() as response:
                    first, total, tag = _response_size(response, start, offset, job)
                    self._check_space(job, total)
                    _check(cancel)
                    output = self._open_part(job, part)
                    try:
                        with output:
                            self._write(job, output, response, first, total, tag)
                    finally:
                        # Windows can delay the last-write timestamp until after close.
                        info = _owned(part, job, changing=True)
                        with self._gate:
                            job.update(written=info.st_size, mtime=info.st_mtime_ns)
            finally:
                connection.close()
                with self._gate:
                    self._socket = None
            with self._gate:
                _check(cancel)
                if job["written"] != job["total"]:
                    raise DownloadError(_CHANGED, "changed")
                _commit(part, target, job)
                job.update(status="done", snapshot="", error="", code="", speed=0)
        finally:
            with suppress(Exception):
                adapter.release(url)

    def _write(self, job, output, response, first, total, tag):
        # If a provider ignores Range, compare its entire prefix. A changed or
        # truncated response must never corrupt a previously downloaded fragment.
        cancel = self._stopping
        offset = job["written"]
        output.seek(first)
        while first < offset:
            _check(cancel)
            chunk = response.read1(min(256 * 1024, offset - first))
            if not chunk or output.read(len(chunk)) != chunk:
                raise DownloadError("下载内容已改变，已保留原进度，请重新选源", "changed")
            first += len(chunk)
        with self._gate:
            job.update(total=total, etag=tag or job["etag"])
            self._save()
        stamp, saved = time.monotonic(), offset
        while offset < total:
            _check(cancel)
            chunk = response.read(min(256, total)) if not offset else response.read1(min(256 * 1024, total - offset))
            _check(cancel)
            if not chunk or offset + len(chunk) > total:
                raise DownloadError("下载中断，已保留进度，可重试续传")
            if not offset and chunk.lstrip(b"\xef\xbb\xbf \t\r\n").lower().startswith(
                    (b"#extm3u", b"<!doctype", b"<html", b"<?xml", b'{"error"')):
                raise DownloadError("片源未返回可下载的视频文件，请更换版本")
            if output.write(chunk) != len(chunk):
                raise DownloadError(_SPACE_ERROR, "space")
            offset += len(chunk)
            now = time.monotonic()
            with self._gate:
                self._last_write = now
                job["written"] = offset
                if now - stamp >= 0.5:
                    job["speed"] = int((offset - saved) / (now - stamp))
                    stamp, saved = now, offset
        if response.read(1):
            raise DownloadError("视频下载长度异常，请重新选源")
        os.fsync(output.fileno())
