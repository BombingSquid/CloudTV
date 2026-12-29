"""Synchronous media operations for the desktop worker threads."""
from concurrent.futures import CancelledError, ThreadPoolExecutor, wait
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import quote

from . import ROOT
from .bridge import AliSession, DesktopBridge, QuarkSession, VaultError
from .history import poster_url

# These modules are also used in the Android package and have flat imports.
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(ROOT / "android" / "overlay" / "python"))
import cloud
import engine
import search
import tmdb_catalog


class ServiceError(Exception):
    """Only messages suitable for display, never upstream exceptions or URLs."""
    code = "drive"


class LoginRequired(ServiceError):
    code = "login"


_KINDS = ("movie", "series")
_MEDIA_ID = re.compile(r"(?:tmdb:|tt)[0-9]{1,12}")
_ERRORS = (OSError, HTTPException, ValueError, TypeError, LookupError, AttributeError, RuntimeError, sqlite3.Error, VaultError)
_PLAYBACK_ERRORS = {
    "source": "分享已失效或片源已过期，请重新查源。",
    "transfer": "转存失败，请检查网盘空间或更换片源。",
    "pending": "网盘尚未完成转存，请稍后重试。",
    "limited": "网盘请求过于频繁，请稍后重试。",
    "network": "连接网盘超时或网络异常，请检查网络后重试。",
    "link": "暂时无法获取播放地址，请重试或更换片源。",
}


def _card(kind: str, item: dict) -> dict | None:
    key, name = item.get("id"), item.get("name")
    if not isinstance(key, str) or not _MEDIA_ID.fullmatch(key):
        return None
    if not isinstance(name, str) or not name.strip():
        return None
    year = str(item.get("year") or item.get("releaseInfo") or "")[:4]
    poster = item.get("poster")
    return {"type": kind, "id": key, "name": name.strip(),
            "year": year if year.isnumeric() else "",
            "poster": poster_url(poster) if isinstance(poster, str) else ""}


def _cards(kind: str, rows: list) -> list[dict]:
    if not isinstance(rows, list):
        raise ValueError("Invalid catalog")
    return [card for row in rows if isinstance(row, dict) and (card := _card(kind, row))]


def _episodes(videos: list) -> list[dict]:
    episodes = {}
    for video in videos:
        if not isinstance(video, dict):
            continue
        season = video.get("season")
        number = video.get("episode", video.get("number"))
        if type(season) is int and season >= 0 and type(number) is int and number > 0:
            title = video.get("title") or video.get("name")
            episodes[season, number] = {"season": season, "episode": number,
                                        "title": title if isinstance(title, str) else ""}
    return [episodes[key] for key in sorted(episodes)]


class MediaService:
    """One instance per application, matching the shared engine's lifetime."""

    def __init__(self, data_dir: Path, pansou: Path):
        data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._closed = threading.Event()
        self._queries = threading.Lock()
        self._plays = threading.Lock()
        self._bridge = DesktopBridge(pansou, data_dir / "pansou")
        self._account_lock = self._bridge.account_lock
        self._generation = 0
        self._epochs = {"quark": 0, "aliyun": 0}
        engine.init(str(data_dir), self._bridge, cleanup_enabled=False)

    def discover(self, kind: str) -> list[dict]:
        if kind not in _KINDS:
            raise ServiceError("请选择电影或剧集。")
        try:
            page = tmdb_catalog.discover_page("tmdb.trending", "tv" if kind == "series" else kind)
            return _cards(kind, page["items"])
        except _ERRORS:
            raise ServiceError("发现页加载失败，请检查网络后重试。") from None

    def search(self, query: str) -> list[dict]:
        query = query.strip()
        if not 1 <= len(query) <= 80:
            raise ServiceError("请输入 1 至 80 个字的片名。")

        def lookup(kind):
            route = f"catalog/{kind}/tmdb.search/search={quote(query, safe='')}.json"
            result = search.request(f"{engine.META}/{route}", timeout=10)
            return _cards(kind, result["metas"])

        results, failed = [], False
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(lookup, kind) for kind in _KINDS]
            for task in tasks:
                try:
                    results.extend(task.result())
                except _ERRORS:
                    failed = True
        if failed and not results:
            raise ServiceError("搜索暂不可用，请检查网络后重试。")
        return results

    def details(self, kind: str, key: str) -> dict:
        if kind not in _KINDS or not isinstance(key, str) or not _MEDIA_ID.fullmatch(key):
            raise ServiceError("影片编号无效，请重新选择。")
        try:
            item = engine.metadata(engine.META, kind, key, int(time.time() // 1800))
            card = _card(kind, item) if isinstance(item, dict) else None
            if not card:
                raise ServiceError("这部影片的资料暂不可用。")
            description = item.get("description")
            return {**card, "id": key, "description": description if isinstance(description, str) else "",
                    "videos": _episodes(item.get("videos") or []) if kind == "series" else []}
        except _ERRORS:
            raise ServiceError("加载详情失败，请稍后重试。") from None

    def sources(self, meta: dict, season: int, episode: int, cancel: threading.Event,
                *, provider: str | None = "quark", refresh: bool = False) -> list[dict]:
        if provider is not None and provider not in self._epochs:
            raise ServiceError("请选择支持的网盘。")
        epochs = self._epochs.copy()

        def cancelled():
            return (self._closed.is_set() or cancel.is_set() or
                    any(epochs[p] != self._epochs[p] for p in epochs if not provider or p == provider))

        if cancelled():
            raise CancelledError()
        path = self._bridge.pansou_path
        if not path.is_file() or not os.access(path, os.X_OK):
            raise ServiceError("查源组件未安装或无法运行，请检查 PanSou 安装。")
        try:
            # The engine fans out to several aliases. Only the current title
            # owns the CLI processes, so cancelling it cannot kill a new search.
            with engine.search_lock(self._queries, cancelled):
                if refresh:
                    self._generation += 1
                try:
                    with self._bridge.searching():
                        raw = engine.streams("all", meta["type"], meta["id"], season, episode, self._generation,
                                             cancelled=cancelled, limit=25, only_provider=provider)
                finally:
                    # The shared index reuses in-flight title lookups. Reap the
                    # cancelled CLI jobs before a retry can attach to them.
                    with search.INDEX_LOCK:
                        pending = tuple(search.INDEX_TASKS.values())
                    wait(pending, timeout=1)
            search.check_cancelled(cancelled)
            return self.public_rows(raw)
        except _ERRORS:
            raise ServiceError("未能完成查源，请检查网络或稍后重试。") from None

    @staticmethod
    def public_rows(raw: str) -> list[dict]:
        fields = ("ticket", "id", "provider", "name", "label", "resolution", "size", "owned", "wasLastWatched")
        return [{**{name: item[name] for name in fields}, "requiresTransfer": not item["owned"]}
                for item in json.loads(raw)]

    def verify(self, session: QuarkSession | AliSession) -> bool:
        if self._closed.is_set():
            return False
        with self._bridge.using(session):
            try:
                if isinstance(session, AliSession):
                    updated = engine.verify_ali(session.refresh)
                    with cloud.ALI_LOCK:
                        if cloud.ALI.get("refresh_token") != updated:
                            return False
                        # A cancelled dialog must leave no pending login in
                        # the shared engine, even after verification succeeds.
                        validated = cloud.ALI.copy()
                        cloud.ALI.clear()
                    drive = validated.get("resource_drive_id") or validated.get("default_drive_id")
                    if not drive or not session.refresh or self._closed.is_set():
                        return False
                    session.drive = str(drive)
                    session.refresh = updated
                    session.validated = validated
                    return True
                # The normal directory listing fetches 200 items per page.
                result = cloud.api("quark", "file/sort?pdir_fid=0&_page=1&_size=1")
                return isinstance(result.get("list"), list)
            except cloud.SessionExpired:
                return False
            except _ERRORS:
                raise ServiceError("网盘连接验证失败，请检查网络后重试。") from None

    def connect(self, session: QuarkSession | AliSession, *, remember: bool = False):
        provider = "aliyun" if isinstance(session, AliSession) else "quark"
        with self._account_lock:
            if self._closed.is_set():
                session.revoke()
                return
            previous = self.account(provider)
            session.remember = remember is True
            try:
                if session.remember:
                    self._bridge.save_login(session)
                else:
                    # A new temporary login supersedes any previous saved one.
                    self._bridge.vault.delete(provider)
            except VaultError:
                if session.remember:
                    raise ServiceError("无法安全保存登录，请检查系统权限或取消勾选「记住登录」后重试。") from None
                raise ServiceError("无法移除已保存的登录，请检查当前资料的存储权限。") from None
            if provider == "aliyun":
                self._bridge.ali = session
                # Never block the GUI behind a network refresh. A busy cache
                # will be refreshed by the next normal authenticated request.
                if session.validated and cloud.ALI_LOCK.acquire(blocking=False):
                    try:
                        cloud.ALI.clear()
                        cloud.ALI.update(session.validated)
                    finally:
                        cloud.ALI_LOCK.release()
                session.validated.clear()
                if previous and previous is not session and cloud.ALI_TV_LOCK.acquire(blocking=False):
                    try:
                        cloud.ALI_TV.clear()
                    finally:
                        cloud.ALI_TV_LOCK.release()
            else:
                self._bridge.session = session
            if previous and previous is not session:
                previous.revoke()
            self._invalidate(provider)

    def account(self, provider: str):
        if provider == "quark":
            return self._bridge.session
        if provider == "aliyun":
            return self._bridge.ali
        raise ServiceError("未知的网盘。")

    def connected(self) -> bool:
        session = self._bridge.session
        return bool(session and session.header("https://drive-pc.quark.cn/1/clouddrive/"))

    def _invalidate(self, provider: str):
        # A public candidate selected before login must remain selectable. A
        # personal file and an issued proxy link must never survive a change.
        self._epochs[provider] += 1
        self._generation += 1
        with engine.LOCK:
            for ticket, (_, item) in list(engine.TICKETS.items()):
                if item.get("provider") != provider:
                    continue
                if item.get("path") or ticket in engine.ACTIVE:
                    # An already-open reader may still hold this reference
                    # while its last HTTP request finishes after disconnection.
                    item.pop("media", None)
                    engine.TICKETS.pop(ticket, None)
                    engine.RECORDED.discard(ticket)
                engine.ACTIVE.pop(ticket, None)
                engine.LINKS.pop(ticket, None)
                engine.SEGMENTS.pop(ticket, None)
            for key in list(engine.LINK_REFRESHES):
                if key[0] not in engine.ACTIVE:
                    engine.LINK_REFRESHES.pop(key, None)
            engine.VERSIONS.clear()
        if provider == "aliyun":
            with engine.OWNED_CACHE_LOCK:
                engine.OWNED_CACHE.clear()

    def logout(self, provider: str = "quark", *, forget=True, expected=None):
        failed = False
        with self._account_lock:
            session = self.account(provider)
            if expected is not None and session is not expected:
                return
            if provider == "quark":
                self._bridge.session = None
            else:
                self._bridge.ali = None
            if session:
                session.revoke()
            self._invalidate(provider)
            if forget:
                try:
                    self._bridge.vault.delete(provider)
                except VaultError:
                    failed = True
        if provider == "aliyun" and session:
            # Token refresh enters the bridge while holding these locks.
            # Never wait for them under account_lock.
            with cloud.ALI_LOCK:
                cloud.ALI.clear()
            with cloud.ALI_TV_LOCK:
                cloud.ALI_TV.clear()
        if forget:
            engine.clear_search(provider)
        if failed:
            raise ServiceError("本次连接已断开，但无法移除系统保存的登录。")

    def play(self, ticket: str, cancel: threading.Event | None = None, *, epoch: int | None = None) -> str:
        with engine.LOCK:
            entry = engine.TICKETS.get(ticket)
            if not entry:
                raise ServiceError(_PLAYBACK_ERRORS["source"])
            provider = entry[1]["provider"]
        with self._account_lock:
            session = self.account(provider)
            if epoch is not None and self._epochs[provider] != epoch:
                raise CancelledError()
        if not session:
            raise LoginRequired("请先连接阿里云盘。" if provider == "aliyun" else "请先连接夸克网盘。")
        if provider == "aliyun" and not (session.consent and session.original):
            raise LoginRequired("请先使用同一阿里云盘账号扫码授权原画播放。")

        def interrupted():
            return (self._closed.is_set() or self.account(provider) is not session
                    or (cancel is not None and cancel.is_set()))

        observer = SimpleNamespace(active=lambda: not interrupted(), stage=lambda _: None)
        # A retry may reuse the same ticket while the first transfer is ending.
        with engine.search_lock(self._plays, interrupted), self._bridge.using(session):
            with engine.LOCK:
                if ticket not in engine.TICKETS:
                    raise ServiceError(_PLAYBACK_ERRORS["source"])
            started = False
            try:
                result = engine.open_playback(ticket, observer)
                if interrupted() or result == "cancelled":
                    raise CancelledError()
                if result == "auth":
                    self.logout(provider, expected=session)
                    raise LoginRequired("网盘授权已过期，请重新连接。")
                if not result.startswith("http://127.0.0.1:"):
                    raise ServiceError(_PLAYBACK_ERRORS.get(result, "打开片源失败，请重试。"))
                started = True
                return result
            except _ERRORS:
                raise ServiceError("无法打开该片源，请重试或更换片源。") from None
            finally:
                if not started:
                    with engine.LOCK:
                        engine.ACTIVE.pop(ticket, None)
                        engine.LINKS.pop(ticket, None)
                # A transfer may finish after the window closes.
                if self._closed.is_set() and cloud.BRIDGE is self._bridge:
                    self._stop_proxy()

    @staticmethod
    def _stop_proxy():
        with engine.LOCK:
            server, engine.SERVER = engine.SERVER, None
            engine.ACTIVE.clear()
            engine.TICKETS.clear()
            engine.LINKS.clear()
            engine.LINK_REFRESHES.clear()
            engine.SEGMENTS.clear()
            engine.RECORDED.clear()
        if server:
            server.shutdown()
            server.server_close()
        with engine.MEDIA_LOCK:
            while engine.MEDIA_IDLE:
                engine.MEDIA_IDLE.pop()[2].close()

    def close(self):
        if self._closed.is_set():
            return
        self._closed.set()
        self._bridge.stop_search()
        self.logout("quark", forget=False)
        self.logout("aliyun", forget=False)
        self._stop_proxy()
        # The next profile may run in the same process. Retire in-flight
        # history writes without deleting the previous profile's database.
        with engine.HISTORY_LOCK:
            for provider in self._epochs:
                engine.ACCOUNT_EPOCHS[provider] += 1
        with search.SHARE_CACHE_LOCK:
            search.SHARE_CACHE.clear()
            search.TOKEN_CACHE.clear()
        with search.PAGE_CACHE_LOCK:
            search.PAGE_CACHE.clear()
        with search.SEARCH_CACHE_LOCK:
            search.SEARCH_CACHE.clear()
