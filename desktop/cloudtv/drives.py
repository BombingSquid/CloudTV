"""Provider boundary for the desktop UI. Only opaque offers leave the process."""
import base64
from concurrent.futures import CancelledError
from dataclasses import dataclass
import json
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener

from PySide6.QtCore import QBuffer, QIODevice, Qt, QTimer
from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import QDialog

from cloudtv_macos.bridge import AliSession, VaultError
from cloudtv_macos.service import LoginRequired, MediaService, ServiceError, cloud, engine, search


def _episode(params):
    media = params.get("media")
    if not isinstance(media, dict):
        raise ServiceError("请重新选择影片。")
    kind, key = media.get("type"), media.get("key")
    if kind not in ("movie", "series") or not isinstance(key, str) or not re.fullmatch(r"(?:tmdb:|tt)[0-9]{1,12}", key):
        raise ServiceError("影片编号无效，请重新选择。")
    if kind == "movie":
        return {"type": kind, "id": key}, -1, -1
    season, episode = params.get("season"), params.get("episode")
    if type(season) is not int or type(episode) is not int or not 0 <= season <= 9999 or not 1 <= episode <= 99999:
        raise ServiceError("请先选择要观看的季和集。")
    return {"type": kind, "id": key}, season, episode


def _qr_data(image: str) -> str:
    """Decode only bounded provider images. Never pass a remote URL to WebChannel."""
    limit = 1_000_000
    if not isinstance(image, str) or len(image) > limit:
        raise ValueError()
    if re.fullmatch(r"data:image/(?:png|jpeg);base64,[A-Za-z0-9+/=]+", image):
        data = base64.b64decode(image.split(",", 1)[1], validate=True)
    else:
        opener = build_opener(cloud.NoRedirect())
        for _ in range(3):
            target = urlsplit(image)
            host = target.hostname or ""
            trusted = host == "api.extscreen.com" or any(
                host == root or host.endswith("." + root)
                for root in ("alipan.com", "aliyundrive.com", "aliyun.com", "alicdn.com"))
            if not trusted or target.scheme != "https" or target.username is not None or target.port not in (None, 443):
                raise ValueError()
            try:
                with opener.open(image, timeout=10) as response:
                    data = response.read(limit + 1)
                    break
            except HTTPError as error:
                error.close()
                location = error.headers.get("Location") if error.headers else ""
                if not location or error.code not in (301, 302, 303, 307, 308):
                    raise
                image = urljoin(image, location)
        else:
            raise ValueError()
    if len(data) > limit or not data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        raise ValueError()
    source = QBuffer()
    source.setData(data)
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source)
    size = reader.size()
    if not (64 <= size.width() <= 2048 and 64 <= size.height() <= 2048):
        raise ValueError()
    decoded = reader.read()
    if decoded.isNull():
        raise ValueError()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not decoded.save(buffer, "PNG"):
        raise ValueError()
    return "data:image/png;base64," + base64.b64encode(bytes(buffer.data())).decode("ascii")


@dataclass(repr=False)
class _Grant:
    account: AliSession
    deadline: float
    sid: str = ""


class Drives:
    """One owner for the shared engine, including downloads and login state."""

    def __init__(self, data: Path, pansou: Path):
        self.service = MediaService(data, pansou)
        self._bridge = self.service._bridge
        self._closed = threading.Event()
        self._login = None
        self._grant: _Grant | None = None
        self._poll_lock = threading.Lock()

    def status(self):
        with self._bridge.account_lock:
            session = self._bridge.ali
            return {"quark": self.service.connected(), "aliyun": bool(session and session.refresh),
                    "aliTv": bool(session and session.consent and session.original)}

    def login(self, parent, done, provider="quark"):
        """Open a fresh, isolated native browser without a nested Qt event loop."""
        from cloudtv_macos.login import _LoginDialog

        if self._closed.is_set() or self._login is not None:
            done({}, "已有登录窗口，请先完成或取消登录。")
            return
        if provider == "aliyun":
            self._cancel_grant()
        dialog = self._login = _LoginDialog(parent, self.service, provider)

        def finish(result):
            if self._login is dialog:
                self._login = None
                dialog.dispose()
            if not self._closed.is_set():
                done(self.status(), "" if result == QDialog.DialogCode.Accepted else "已取消登录。")

        # Leave the finished signal's native stack frame before deleting its page.
        dialog.finished.connect(lambda result: QTimer.singleShot(0, lambda: finish(result)))
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.show()

    def cancel_login(self):
        if self._login:
            # The runtime calls this on the GUI thread before switching
            # profiles, even when provider shutdown runs in a worker.
            dialog, self._login = self._login, None
            dialog.reject()
            dialog.dispose()

    def _cancel_grant(self, grant=None):
        with self._bridge.account_lock:
            if self._grant and (grant is None or grant is self._grant):
                self._grant.account.original = ""
                self._grant.account.pending_original = ""
                self._grant.account.consent = False
                self._grant = None

    def _interrupted(self, grant, cancel):
        return (cancel.is_set() or self._closed.is_set() or grant is not self._grant
                or grant.account is not self._bridge.ali or time.monotonic() >= grant.deadline)

    def _start(self, params, cancel):
        if params.get("scope") != "original" or params.get("consent") is not True:
            raise ServiceError("请阅读第三方原画授权说明并确认同意。")
        with self._bridge.account_lock:
            account = self._bridge.ali
            if not account or not account.refresh:
                raise LoginRequired("请先在阿里云盘官方页面登录。")
            if account.original:
                raise ServiceError("已完成原画授权。")
            self._cancel_grant()
            grant = self._grant = _Grant(account, time.monotonic() + 180)
            account.consent = True

        def stopped():
            return self._interrupted(grant, cancel)

        try:
            with self._bridge.using(account, stopped):
                raw = json.loads(engine.ali_tv_qr())
            search.check_cancelled(stopped)
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,511}", raw["sid"]):
                raise ValueError()
            image = _qr_data(raw["image"])
            search.check_cancelled(stopped)
            grant.sid = raw["sid"]
            return {"qr": image, "expiry": max(1, int(grant.deadline - time.monotonic())), "scope": "original"}
        except Exception as exc:
            self._cancel_grant(grant)
            if isinstance(exc, CancelledError):
                raise
            if "429" in str(exc):
                raise ServiceError("授权请求过于频繁，请稍后再申请二维码。") from None
            raise ServiceError("无法取得原画授权二维码，请检查网络后重试。") from None

    def _poll(self, params, cancel):
        if params.get("scope") != "original":
            raise ServiceError("原画授权参数无效。")
        grant = self._grant
        if not grant or not grant.sid:
            return {"status": "expired", **self.status()}

        def stopped():
            return self._interrupted(grant, cancel)

        with self._poll_lock:
            if stopped():
                self._cancel_grant(grant)
                return {"status": "expired", **self.status()}
            try:
                with self._bridge.using(grant.account, stopped):
                    result = engine.ali_tv_poll(grant.sid)
                with self._bridge.account_lock:
                    search.check_cancelled(stopped)
                    if result == "LoginSuccess" and grant.account.pending_original:
                        grant.account.original, grant.account.pending_original = grant.account.pending_original, ""
                        self._bridge.save_login(grant.account)
                        self._grant = None
                        status = "success"
                    elif result in ("QRCodeExpired", "LoginExpired", "LoginCanceled", "LoginFailed"):
                        self._cancel_grant(grant)
                        status = "cancelled" if result == "LoginCanceled" else "expired"
                    else:
                        status = "scanned" if result == "ScanSuccess" else "waiting"
                    return {"status": status, **self.status()}
            except Exception as exc:
                interrupted = stopped()
                self._cancel_grant(grant)
                if interrupted:
                    raise CancelledError() from None
                if isinstance(exc, VaultError):
                    raise ServiceError("无法安全保存原画授权，请检查系统权限后重新扫码。") from None
                if isinstance(exc, cloud.SessionExpired) and "账号不同" in str(exc):
                    raise ServiceError("扫码账号与网页账号不同，请用同一阿里云盘账号授权。") from None
                raise ServiceError("原画授权未完成，请重新申请二维码。") from None

    def _share(self, params, cancel):
        text, password = params.get("url"), params.get("password") or ""
        if not isinstance(text, str) or len(text) > 4096 or not isinstance(password, str):
            raise ServiceError("请输入有效的夸克分享链接。")
        url = re.search(r"https://[^\s<>，。；、]+", text)
        if not url:
            raise ServiceError("请使用夸克网盘的 HTTPS 分享链接。")
        password = password.strip()
        if not password and (match := re.search(r"(?:提取码|密码)[：:\s]*([A-Za-z0-9]{4,8})\b", text)):
            password = match[1]
        if password and not re.fullmatch("[A-Za-z0-9]{4,8}", password):
            raise ServiceError("请输入 4 至 8 位字母或数字组成的提取码。")
        share = {"url": url[0], "password": password}
        try:
            search.parse_share("quark", share)
        except ValueError:
            raise ServiceError("仅支持 pan.quark.cn 的有效分享链接。") from None
        media = None
        if params.get("media"):
            meta, season, episode = _episode(params)
            media = f"{meta['type']}/{meta['id']}/{season}/{episode}"
        epoch = self.service._epochs["quark"]

        def stopped():
            return cancel.is_set() or self._closed.is_set() or self.service._epochs["quark"] != epoch

        try:
            rows = search.files("quark", share, cancelled=stopped, max_videos=500)
        except search.IncompleteListing as exc:
            rows = exc.files
            if not rows:
                raise ServiceError("读取分享目录超时，请稍后重试。") from None
        except search.ShareUnavailable:
            raise ServiceError("夸克分享已失效或已被取消。") from None
        except (ValueError, KeyError, HTTPError):
            raise ServiceError("无法读取夸克分享，请检查链接和提取码。") from None
        search.check_cancelled(stopped)
        preferred = engine.last_version(media) if media else None
        # Manual selection must keep all episodes, even equally sized files.
        items = [r for r in rows if r.get("name") and not re.search(r"[/\\\x00-\x1f]", r["name"])]
        raw = engine.stream_rows("all", media, items, {}, preferred)
        return self.service.public_rows(raw)

    def dispatch(self, method, p, cancel: threading.Event):
        if self._closed.is_set() or cancel.is_set():
            raise CancelledError()
        try:
            if method == "drive.status":
                return self.status()
            if method == "drive.logout":
                if p.get("provider") == "aliyun":
                    self._cancel_grant()
                self.service.logout(p.get("provider"))
                return self.status()
            if method == "drive.aliStart":
                return self._start(p, cancel)
            if method == "drive.aliPoll":
                return self._poll(p, cancel)
            if method == "drive.aliCancel":
                self._cancel_grant()
                return self.status()
            if method == "drive.sources":
                meta, season, episode = _episode(p)
                provider = p.get("provider", "all")
                return self.service.sources(meta, season, episode, cancel, refresh=p.get("refresh") is True,
                                            provider=None if provider == "all" else provider)
            if method == "drive.share":
                return self._share(p, cancel)
            raise ServiceError("未知的网盘操作。")
        except (ServiceError, CancelledError):
            raise
        except Exception:
            raise ServiceError("网盘操作失败，请检查网络或重新连接。") from None

    def _offer(self, ticket):
        if self._closed.is_set():
            raise CancelledError()
        with engine.LOCK:
            engine.prune()
            entry = engine.TICKETS.get(ticket) if isinstance(ticket, str) else None
            if not entry or entry[1].get("provider") not in ("quark", "aliyun"):
                raise ServiceError("片源已过期，请重新查源。")
            return dict(entry[1])

    def requires_transfer(self, ticket: str) -> bool:
        """Only the engine can identify files already in the personal drive."""
        return not bool(self._offer(ticket).get("path"))

    def snapshot(self, ticket: str) -> str:
        """Offline only. Exclude temporary file tokens, access links and history."""
        with self._bridge.account_lock:
            item = self._offer(ticket)
            fields = ("provider", "share_id", "password", "parent_id", "file_id", "path", "name", "size")
            saved = {k: item[k] for k in fields if k in item}
            if item["provider"] == "aliyun" and self._bridge.ali:
                saved["account"] = self._bridge.ali.drive
        try:
            return self._bridge.vault.seal("download", json.dumps(saved, ensure_ascii=False))
        except VaultError:
            raise ServiceError("无法保护下载记录，请检查系统安全存储。") from None

    def restore(self, snapshot: str, cancel: threading.Event) -> str:
        if cancel.is_set() or self._closed.is_set():
            raise CancelledError()
        try:
            item = json.loads(self._bridge.vault.unseal("download", snapshot))
            if not isinstance(item, dict) or item.get("provider") not in ("quark", "aliyun"):
                raise ValueError()
        except (VaultError, ValueError, TypeError):
            raise ServiceError("本机无法恢复下载记录，请重新选择片源。") from None
        with self._bridge.account_lock:
            account = self._bridge.ali
            drive = item.pop("account", "")
            if drive and (not account or drive != account.drive):
                raise LoginRequired("请使用添加此任务时的阿里云盘账号继续下载。")
            epoch = self.service._epochs[item["provider"]]
        return self._issue(item, cancel, epoch)

    def resolve(self, ticket: str, cancel: threading.Event, remember: bool = True) -> str:
        with self._bridge.account_lock:
            item = self._offer(ticket)
            epoch = self.service._epochs[item["provider"]]
        # The shared proxy writes the last watched source on the first byte.
        # Omit the media key on this playback copy only, leaving the offer intact.
        if not remember:
            item.pop("media", None)
        return self._issue(item, cancel, epoch)

    def _issue(self, item, cancel, epoch):
        # Playback and each download own distinct proxy handles. Releasing one
        # must not interrupt the same source on the player or another retry.
        if cancel.is_set() or self._closed.is_set():
            raise CancelledError()
        if not item.get("media"):
            item.pop("media", None)
        ticket = secrets.token_urlsafe(24)
        with engine.LOCK:
            engine.TICKETS[ticket] = (time.monotonic(), item)
        try:
            local = self.service.play(ticket, cancel, epoch=epoch)
            if cancel.is_set() or self._closed.is_set():
                raise CancelledError()
            return local
        except Exception:
            self._release(ticket)
            raise

    @staticmethod
    def _release(ticket):
        with engine.LOCK:
            engine.TICKETS.pop(ticket, None)
            active = engine.ACTIVE.pop(ticket, None)
            if active:
                engine.LINK_REFRESHES.pop((ticket, active[1]), None)
            engine.LINKS.pop(ticket, None)
            engine.SEGMENTS.pop(ticket, None)
            engine.RECORDED.discard(ticket)

    def release(self, local_url: str):
        with engine.LOCK:
            if engine.provider_for_playback(local_url):
                self._release(urlsplit(local_url).path.strip("/").split("/")[1])

    def close(self):
        if self._closed.is_set():
            return
        self._closed.set()
        self._cancel_grant()
        self.cancel_login()
        self.service.close()
