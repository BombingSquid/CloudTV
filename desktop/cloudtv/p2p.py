"""Desktop magnet selection and consent-gated, loopback-only media delivery."""
from collections import OrderedDict
from contextlib import suppress
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import select
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
from urllib.parse import urlsplit

import engine
import episodes
import libtorrent as lt
import magnet
import matching
import search


_SOURCE = re.compile(r"bt-([0-9a-f]{40})-(auto|[0-9]{1,10})(?:-s([0-9]{1,3})e([1-9][0-9]{0,3}))?")
_MIB = 1024 ** 2
_CACHE_LIMIT = 5 * 1024 * _MIB
_METADATA_TIMEOUT = 60
_PIECE_TIMEOUT = 45
_SETTINGS = {
    "listen_interfaces": "0.0.0.0:0,[::]:0",
    "enable_upnp": False, "enable_natpmp": False, "enable_lsd": False,
    "stop_tracker_timeout": 0, "connections_limit": 80,
    "ssrf_mitigation": True, "apply_ip_filter_to_trackers": True,
    "max_metadata_size": 8 * _MIB, "max_piece_count": 400_000,
    "alert_mask": lt.alert_category.error | lt.alert_category.storage,
}


class P2PError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _check(cancel):
    if cancel.is_set():
        raise P2PError("cancelled", "磁力请求已取消")


def _invalid():
    return P2PError("p2p_expired", "磁力片源已失效，请重新查源")


def _video(files, source):
    """Match the original torrent file index, including any pad files in the layout."""
    selected, season, episode = source.group(2, 3, 4)
    candidates = []
    for i in range(files.num_files()):
        if selected != "auto" and i != int(selected):
            continue
        if files.file_flags(i) & (lt.file_storage.flag_pad_file | lt.file_storage.flag_symlink):
            continue
        *folders, name = re.split(r"[/\\]", files.file_path(i))
        if not files.file_size(i) or not search.VIDEO.search(name):
            continue
        if any(matching.is_extra(part, []) for part in [*folders, name]):
            continue
        marker = magnet.EPISODE_MARKER.search(name)
        if season is not None:
            if marker and magnet.has_more_episodes(name[marker.end():]):
                continue
            if not episodes.matches({"name": name, "folders": folders}, [], int(season), int(episode),
                                    multi_season=True, check_title=False):
                continue
        elif marker:
            continue
        candidates.append(i)
    if not candidates or (season is not None and len(candidates) != 1):
        raise P2PError("p2p_file", "未找到对应的视频文件，请更换磁力片源")
    return max(candidates, key=files.file_size)


def _session(upload):
    # Do not let public index entries direct tracker or peer traffic to local services.
    blocked = lt.ip_filter()
    for first, last in (("0.0.0.0", "0.255.255.255"), ("10.0.0.0", "10.255.255.255"),
                        ("127.0.0.0", "127.255.255.255"), ("169.254.0.0", "169.254.255.255"),
                        ("172.16.0.0", "172.31.255.255"), ("192.168.0.0", "192.168.255.255"),
                        ("::", "::1"), ("fc00::", "fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"),
                        ("fe80::", "febf:ffff:ffff:ffff:ffff:ffff:ffff:ffff")):
        blocked.add_rule(first, last, 1)
    params = lt.session_params({**_SETTINGS, "upload_rate_limit": upload})
    params.ip_filter = blocked
    return lt.session(params)


class _Transfer:
    """An isolated session per URL keeps simultaneous playback and downloads independent."""

    def __init__(self, directory, source, trackers, media, upload):
        self.source = source
        self.media = media
        self.stop = threading.Event()
        self.gate = threading.Lock()
        self.windows = {}
        self.charged = set()
        self.length = 0
        self.url = self.server = self.session = self.handle = None
        self.cache = tempfile.TemporaryDirectory(prefix="stream-", dir=directory)
        try:
            params = self.params = lt.parse_magnet_uri("magnet:?xt=urn:btih:" + source[1])
            params.trackers = list(trackers)
            params.save_path = self.cache.name
            # All files stay at priority zero. Only explicit pieces enter libtorrent's
            # private part file. Never open a path supplied by torrent metadata.
            flags = lt.torrent_flags
            params.flags &= ~(flags.paused | flags.auto_managed)
            params.flags |= flags.default_dont_download | flags.override_web_seeds | flags.apply_ip_filter
            self.session = _session(upload)
            self.handle = self.session.add_torrent(params)
        except Exception:
            self.close()
            raise

    def metadata(self, cancel):
        until = time.monotonic() + _METADATA_TIMEOUT
        while True:
            _check(cancel)
            with self.gate:
                _check(self.stop)
                status = self.handle.status()
                if status.errc.value():
                    raise P2PError("p2p_file", "无法读取种子信息，请更换磁力片源")
                if status.has_metadata and status.state not in (lt.torrent_status.checking_files,
                                                                lt.torrent_status.checking_resume_data):
                    info = self.handle.torrent_file()
                    break
            if time.monotonic() >= until:
                raise P2PError("p2p_timeout", "获取种子信息超时，请重试或换源")
            cancel.wait(0.1)
        if (not info or info.num_files() > 20_000 or not 0 < info.piece_length() <= 32 * _MIB
                or str(info.info_hashes().v1) != self.source[1]):
            raise _invalid()
        files = info.layout()
        index = _video(files, self.source)
        self.offset, self.size = files.file_offset(index), files.file_size(index)
        self.etag = f'"{self.source[1]}-{index}"'
        with self.gate:
            _check(self.stop)
            self.length = info.piece_length()
            # libtorrent's part file contains a slot table and an aligned header.
            self.header = 4 * info.num_pieces() + 2048
            self._capacity()

    def _capacity(self):
        slots = (self.cache_bytes - self.header) // self.length
        if slots < 1:
            raise P2PError("p2p_cache", "磁力临时缓存空间不足，请释放空间后重试")
        return slots

    def configure(self, cache_bytes, upload):
        with self.gate:
            if self.stop.is_set():
                return
            self.session.apply_settings({"upload_rate_limit": upload})
            self.cache_bytes = cache_bytes
            if self.length and len(self.charged) > self._capacity():
                self._prioritize(set())

    def _recycle(self):
        # The Python bindings can't evict individual pieces. Keep the session,
        # verified metadata and live peer addresses, and rotate the part file.
        self.params.ti = self.handle.torrent_file()
        self.params.file_priorities = [0] * self.params.ti.num_files()
        self.params.peers = [peer.ip for peer in self.handle.get_peer_info()]
        self.session.remove_torrent(self.handle, lt.session.delete_partfile)
        self.handle = None
        until = time.monotonic() + 5
        while time.monotonic() < until:
            _check(self.stop)
            self.session.wait_for_alert(20)
            for alert in self.session.pop_alerts():
                if isinstance(alert, lt.torrent_deleted_alert):
                    self.handle = self.session.add_torrent(self.params)
                    self.charged.clear()
                    return
                if isinstance(alert, lt.torrent_delete_failed_alert):
                    raise P2PError("p2p_cache", "无法回收磁力缓存，请停止播放后重试")
        raise P2PError("p2p_cache", "回收磁力缓存超时，请重试")

    def _prioritize(self, before):
        wanted = set().union(*self.windows.values())
        capacity = self._capacity()
        if len(wanted) > capacity:
            raise P2PError("p2p_cache", "并行读取的分片过多，请增大磁力缓存")
        # Count all requested pieces, including incomplete ones left behind by seeks.
        if len(self.charged) + len(wanted - self.charged) > capacity:
            try:
                self._recycle()
            except Exception:
                self.stop.set()
                raise
            before = set()
        self.charged.update(wanted)
        for piece in before - wanted:
            self.handle.reset_piece_deadline(piece)
            self.handle.piece_priority(piece, 0)
        for piece in wanted - before:
            self.handle.piece_priority(piece, 4)
        for window in self.windows.values():
            if not self.handle.have_piece(window.start):
                self.handle.set_piece_deadline(window.start, 0)

    def _schedule(self, reader, current=None, last=None):
        with self.gate:
            if self.stop.is_set():
                return
            before = set().union(*self.windows.values())
            if current is None:
                self.windows.pop(reader, None)
            else:
                ahead = max(1, min(24, 12 * _MIB // self.length, self._capacity() // 4))
                self.windows[reader] = range(current, min(last + 1, current + ahead))
            self._prioritize(before)

    def _wait(self, piece, cancel, client=None):
        until = time.monotonic() + _PIECE_TIMEOUT
        while True:
            _check(cancel)
            with self.gate:
                _check(self.stop)
                if self.handle.have_piece(piece):
                    return self._read(piece) if client else None
                if self.handle.status().errc.value():
                    raise P2PError("p2p_cache", "无法缓存磁力分片，请检查剩余空间")
            # A seek often closes an old HTTP request while no piece is ready to write.
            if client and select.select([client], [], [], 0)[0] and not client.recv(1, socket.MSG_PEEK):
                raise BrokenPipeError()
            if time.monotonic() >= until:
                raise P2PError("p2p_timeout", "等待磁力分片超时，请重试或换源")
            self.stop.wait(0.08)

    def warm(self, cancel):
        piece = self.offset // self.length
        try:
            self._schedule(None, piece, piece)
            self._wait(piece, cancel)
        finally:
            self._schedule(None)

    def _read(self, index):
        # Serialize disk reads and part file rotation. Peer waits release the lock.
        until = time.monotonic() + 5
        self.handle.read_piece(index)
        while time.monotonic() < until:
            _check(self.stop)
            self.session.wait_for_alert(20)
            for alert in self.session.pop_alerts():
                if isinstance(alert, lt.read_piece_alert) and alert.piece == index:
                    if alert.error.value() or not alert.size:
                        raise OSError("读取磁力缓存失败")
                    return alert.buffer
        raise OSError("读取磁力缓存超时")

    def send(self, request, begin, end):
        reader = request.connection
        position, stop = self.offset + begin, self.offset + end + 1
        try:
            while position < stop:
                index, start = divmod(position, self.length)
                self._schedule(reader, index, (stop - 1) // self.length)
                data = self._wait(index, self.stop, reader)
                size = min(stop - position, self.length - start)
                if start + size > len(data):
                    raise OSError("磁力分片不完整")
                _check(self.stop)
                request.wfile.write(memoryview(data)[start:start + size])
                position += size
        finally:
            self._schedule(reader)

    def serve(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.transfer = self
        server.path = f"/tvcloud/{secrets.token_urlsafe(32)}/stream"
        try:
            threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        except RuntimeError:
            server.server_close()
            raise
        self.server = server
        self.url = f"http://127.0.0.1:{server.server_port}{server.path}"
        return self.url

    def close(self):
        self.stop.set()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        with self.gate:
            for client in self.windows:
                if client:
                    with suppress(OSError):
                        client.shutdown(socket.SHUT_RDWR)
            self.windows.clear()
            if self.handle is not None:
                with suppress(RuntimeError):
                    self.session.remove_torrent(self.handle, lt.session.delete_partfile)
            self.handle = self.session = None
        self.cache.cleanup()


def _range(header, size):
    match = re.fullmatch(r"bytes=([0-9]{0,19})-([0-9]{0,19})", header)
    if not match or not any(match.groups()):
        return None
    first, last = match.groups()
    if not first:
        return (max(0, size - int(last)), size - 1) if int(last) else None
    begin = int(first)
    end = min(int(last), size - 1) if last else size - 1
    return (begin, end) if begin <= end else None


class _Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *_):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        stream = self.server.transfer
        if self.path != self.server.path or stream.stop.is_set():
            self.send_error(404)
            return
        header = self.headers.get("Range")
        if self.headers.get("If-Range", stream.etag) != stream.etag:
            header = None
        bounds = _range(header, stream.size) if header is not None else (0, stream.size - 1)
        if not bounds:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{stream.size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        begin, end = bounds
        self.send_response(206 if header else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(end - begin + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", stream.etag)
        self.send_header("Cache-Control", "no-store")
        if header:
            self.send_header("Content-Range", f"bytes {begin}-{end}/{stream.size}")
        self.end_headers()
        if self.command == "GET":
            try:
                stream.send(self, begin, end)
            except (OSError, RuntimeError):
                self.close_connection = True


class P2P:
    def __init__(self, data: Path):
        self._directory = Path(data) / "p2p"
        self._gate = threading.Lock()
        self._sources = OrderedDict()
        self._active = set()
        self._allowed = self._closed = False
        self._cache = self._upload = 0

    def configure(self, prefs):
        cache, upload = prefs.get("p2pCache"), prefs.get("p2pSpeed")
        cache = int(cache) * 1024 * _MIB if cache in ("1", "2", "5") else 0
        upload = int(upload) * _MIB if upload in ("1", "3", "5") else 0
        with self._gate:
            if (self._cache, self._upload) != (cache, upload):
                self._cache, self._upload = cache, upload
                self._balance()

    def _balance(self):
        count = len(self._active)
        if count:
            # Auto uses at most a tenth of free space. All live sessions share
            # the same configured upload and temporary storage budgets.
            total = min(self._cache or self._space // 10, _CACHE_LIMIT, self._space)
            for job in self._active:
                job.configure(total // count, self._upload // count)

    def dispatch(self, method, p, cancel):
        _check(cancel)
        if self._closed:
            raise _invalid()
        if method != "p2p.sources":
            raise ValueError("未知的磁力操作")
        media = p.get("media")
        if not isinstance(media, dict):
            raise _invalid()
        kind, key = media.get("type"), media.get("key")
        if kind not in ("series", "movie") or not isinstance(key, str) or not re.fullmatch(r"(?:tmdb:|tt)[0-9]{1,12}", key):
            raise _invalid()
        season, episode = (-1, -1) if kind == "movie" else (p.get("season"), p.get("episode"))
        if kind == "series" and (type(season) is not int or type(episode) is not int
                                 or not 0 <= season <= 999 or not 1 <= episode <= 9999):
            raise _invalid()
        if p.get("refresh") is True:
            magnet.torrentio_query.cache_clear()
            magnet.query.cache_clear()
        # This only queries the HTTPS indexes. No libtorrent session before consent.
        try:
            rows = json.loads(engine.magnet_streams(kind, key, season, episode))
        except (OSError, HTTPException, ValueError, TypeError, LookupError, RuntimeError, sqlite3.Error):
            raise P2PError("p2p_search", "磁力索引暂时不可用，请稍后重试") from None
        _check(cancel)
        result = []
        with self._gate:
            if self._closed:
                raise _invalid()
            for row in rows:
                index = row["fileIdx"]
                if index is not None and (type(index) is not int or not 0 <= index < 2**31):
                    continue
                source = magnet.version_id(row["hash"], index)
                if kind == "series":
                    source += f"-s{season}e{episode}"
                ticket = secrets.token_urlsafe(24)
                trackers = [s[8:] for s in magnet.tracker_sources(row) if urlsplit(s[8:]).username is None]
                self._sources[ticket] = source, trackers, (kind, key, season, episode)
                if len(self._sources) > 128:
                    self._sources.popitem(last=False)
                result.append({"provider": "magnet", "id": source, "ticket": ticket,
                               "wasLastWatched": row["wasLastWatched"],
                               **{k: row[k] for k in ("name", "label", "resolution", "size", "seeders")}})
        return result

    def _require(self):
        if self._closed or not self._allowed:
            raise P2PError("p2p_disabled", "请先在设置中启用 P2P")

    def _selection(self, ticket):
        with self._gate:
            self._require()
            if not isinstance(ticket, str) or ticket not in self._sources:
                raise _invalid()
            return self._sources[ticket]

    def snapshot(self, ticket):
        # Public content ID plus file selector only. No credentials, trackers or URLs.
        return self._selection(ticket)[0]

    def resolve(self, ticket, cancel):
        return self._start(cancel, *self._selection(ticket))

    def restore(self, snapshot, cancel):
        with self._gate:
            trackers = next((urls for key, urls, _ in reversed(self._sources.values()) if key == snapshot), ())
        return self._start(cancel, snapshot, trackers, None)

    def _start(self, cancel, snapshot, trackers, media):
        _check(cancel)
        source = _SOURCE.fullmatch(snapshot) if isinstance(snapshot, str) else None
        if not source:
            raise _invalid()
        job = None
        try:
            with self._gate:
                self._require()
                if len(self._active) >= 3:
                    raise P2PError("p2p_busy", "同时使用的磁力片源过多，请先停止其他播放或下载")
                self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                if not self._active:
                    self._space = max(0, shutil.disk_usage(self._directory).free - 256 * _MIB)
                job = _Transfer(self._directory, source, trackers, media, self._upload // (len(self._active) + 1))
                self._active.add(job)
                self._balance()
            job.metadata(cancel)
            if media:
                job.warm(cancel)
            with self._gate:
                self._require()
                _check(cancel)
                _check(job.stop)
                return job.serve()
        except Exception as error:
            with self._gate:
                if job in self._active:
                    self._active.remove(job)
                    job.close()
                    self._balance()
            if isinstance(error, P2PError):
                raise
            raise P2PError("p2p_unavailable", "启动磁力取流失败，请检查网络与存储空间") from None

    def remember(self, url):
        # Only the native player can confirm a successful start with history enabled.
        with self._gate:
            job = next((t for t in self._active if t.media and t.url and t.url == url), None)
        if job:
            index = job.source[2]
            engine.remember_magnet(*job.media, job.source[1], -1 if index == "auto" else int(index),
                                   int(time.time() * 1000))

    def release(self, url):
        with self._gate:
            job = next((job for job in self._active if job.url and job.url == url), None)
            if job:
                self._active.remove(job)
                job.close()
                self._balance()

    def set_allowed(self, enabled):
        with self._gate:
            self._allowed = enabled is True and not self._closed
            if not self._allowed:
                for job in self._active:
                    job.stop.set()
                while self._active:
                    # One locked cache directory must not leave other sessions running.
                    with suppress(OSError):
                        self._active.pop().close()

    def close(self):
        with self._gate:
            self._closed = True
            self._sources.clear()
        self.set_allowed(False)
