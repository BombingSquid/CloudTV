"""Route local UI actions. Playback URLs and account material stay in Python."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
import json
from pathlib import Path
from threading import Event
import sys

from PySide6.QtCore import QObject, Property, Qt, Signal, Slot
from PySide6.QtWidgets import QFileDialog

from . import ROOT, VERSION, catalog, diagnostics
from .animeskip import AnimeSkip
from .downloads import Downloads
from .drives import Drives
from .p2p import P2P
from .services import Services
from .subtitles import Subtitles


def failure(exc):
    if isinstance(exc, CancelledError):
        return {"error": "已取消", "code": "cancelled"}
    # Never forward raw HTTP exceptions, native paths, IPC payloads or access URLs.
    public = type(exc).__name__ in {
        "ServiceError", "LoginRequired", "DownloadError", "DriveError", "SubtitleError",
        "P2PError", "PlayerError", "PluginError", "ServicesError", "SourceError", "ValueError",
    } or hasattr(exc, "code") and type(exc).__module__.startswith("cloudtv.")
    message = str(exc) if public else ""
    if (not 0 < len(message) <= 240 or "://" in message or "\n" in message
            or not any("\u4e00" <= c <= "\u9fff" for c in message)):
        message = "操作失败，请检查连接或稍后重试"
    return {"error": message, "code": str(getattr(exc, "code", "error"))}


class Providers:
    def __init__(self, state):
        self.state = state
        path = state.directory
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        bin_dir = ROOT / ("bin" if getattr(sys, "frozen", False) else ".tvcloud-build/desktop")
        self.indexer = bin_dir / ("pansou.exe" if sys.platform == "win32" else "pansou")
        self.drives = Drives(path, self.indexer)
        self.p2p = P2P(path)
        self.p2p.configure(state.prefs)
        self.p2p.set_allowed(state.prefs.get("p2p") is True)
        self.downloads = Downloads(path, self.drives, self.p2p)
        self.subtitles = Subtitles(path)
        self.services = Services(path)
        self.modules = {"catalog": catalog, "anime": AnimeSkip(path), "drive": self.drives, "dl": self.downloads,
                        "p2p": self.p2p, "sub": self.subtitles, "svc": self.services}

    def resolve(self, params, cancel):
        source = params["source"]
        provider = source["provider"]
        key = source["ticket"]
        if not isinstance(key, str) or not key:
            raise ValueError("请重新选择片源")
        if provider == "file":
            return self.state.resolve_file(key)
        if provider == "local":
            return str(self.downloads.resolve(key, cancel))
        if provider == "magnet":
            return self.p2p.resolve(key, cancel)
        if key.startswith("svc_"):
            return self.services.resolve(key, cancel)
        if provider in ("quark", "aliyun"):
            if self.drives.requires_transfer(key) and source.get("transferConfirmed") is not True:
                raise ValueError("请先确认转存到网盘")
            remember = self.state.prefs.get("history", True) and self.state.prefs.get("rememberSource", True)
            return self.drives.resolve(key, cancel, remember=remember)
        raise ValueError("无法识别片源")

    def call(self, method, params, cancel):
        if cancel.is_set():
            raise CancelledError
        if method == "system.measure":
            return diagnostics.measure(params, cancel)
        if method == "play.open":
            return self.resolve(params, cancel)
        if method == "dl.prepare" and params["source"]["provider"] in ("quark", "aliyun"):
            source = params["source"]
            source["requiresTransfer"] = self.drives.requires_transfer(source["ticket"])
        if method == "state.remove":
            return self.state.remove(params["id"])
        if method == "state.save":
            old = self.state.prefs.get("p2p") is True
            self.state.save(params)
            enabled = self.state.prefs.get("p2p") is True
            if old != enabled:
                self.p2p.set_allowed(enabled)
            self.p2p.configure(self.state.prefs)
            return True
        return self.modules[method.partition(".")[0]].dispatch(method, params, cancel)

    def close(self):
        for service in (self.downloads, self.services, self.subtitles, self.p2p, self.drives):
            try:
                service.close()
            except Exception as error:
                print("停止服务失败", type(service).__name__, type(error).__name__, file=sys.stderr)


class Channel(QObject):
    """One channel per trusted main frame. No commands are exposed on login pages."""
    reply = Signal(str)
    playerEvent = Signal(str)
    version = Property(str, lambda self: VERSION, constant=True)

    def __init__(self, host):
        super().__init__(host)
        self.host = host

    @Slot(str)
    def send(self, message):
        self.host.request(message)


class Runtime(QObject):
    complete = Signal(str, object)
    progress = Signal(str, object)
    switched = Signal(str, object)

    def __init__(self, window, player, state):
        super().__init__(window)
        self.window, self.player, self.state = window, player, state
        self.providers = Providers(state)
        player.subtitles = self.providers.subtitles
        self.channel = Channel(self)
        self.workers = ThreadPoolExecutor(max_workers=12, thread_name_prefix="cloudtv")
        self.writes = ThreadPoolExecutor(max_workers=1, thread_name_prefix="profile")
        self.pending = {}
        self.exiting = False
        self.changing = False
        self.link = None
        self.session = None
        self.progress.connect(self._progress, Qt.ConnectionType.QueuedConnection)
        self.complete.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self.switched.connect(self._switched, Qt.ConnectionType.QueuedConnection)
        player.event.connect(self._video)

    def _video(self, event):
        if self.exiting:
            return
        if (event.get("event") == "ready" and event.get("session") == self.session and self.link
                and self.link[0] == self.providers.p2p.release and self.state.prefs.get("history", True)
                and self.state.prefs.get("rememberSource", True)):
            self.workers.submit(self.providers.p2p.remember, self.link[1])
        if event.get("event") in ("error", "closed", "ended") and event.get("session") == self.session:
            self._release()
        self.channel.playerEvent.emit(json.dumps(event, ensure_ascii=False))

    def _release(self):
        if self.link:
            release, url = self.link
            self.link = None
            self.workers.submit(release, url)

    def _respond(self, request_id, packet):
        if self.exiting:
            return
        self.channel.reply.emit(json.dumps({"id": request_id, **packet}, ensure_ascii=False, allow_nan=False))

    def _progress(self, rid, result):
        if rid in self.pending and not self.changing and not self.pending[rid][2].is_set():
            self._respond(rid, {"progress": result})

    def _login_done(self, request_id, result, message):
        if self.pending.pop(request_id, None) and not self.changing:
            self._respond(request_id, {"error": message} if message else {"value": result})

    def request(self, text):
        if self.exiting:
            return
        rid = ""
        try:
            request = json.loads(text)
            rid, method, p = request["id"], request["method"], request.get("params", {})
            if not isinstance(rid, str) or not isinstance(method, str) or not isinstance(p, dict):
                return
            if method == "cancel":
                pending = self.pending.get(p["id"])
                if pending:
                    pending[2].set()
                    if pending[0] == "drive.login":
                        self.providers.drives.cancel_login()
                return
            if self.changing:
                return self._respond(rid, {"error": "正在切换资料"})
            if method == "system.closeReady":
                if self.window.closing:
                    self.window.finish_close()
                return
            if method == "state.load":
                return self._respond(rid, {"value": self.state.data})
            if method == "state.switch":
                from .state import validate
                validate(p)
                if p["active"] not in [u["id"] for u in self.state.data["profiles"]]:
                    raise ValueError("该资料已不存在")
                self.player.stop()
                self.providers.drives.cancel_login()
                self.changing = True
                for _, _, cancel in self.pending.values():
                    cancel.set()
                self.writes.submit(self._change, rid, p)
                return
            if method == "system.clearImages":
                self.window.profile.clearHttpCache()
                return self._respond(rid, {"value": True})
            if method == "system.diagnostic":
                from PySide6.QtCore import QSysInfo, qVersion
                fmt = self.player.format()
                status = {"system": QSysInfo.prettyProductName(), "qt": qVersion(), "version": VERSION,
                          "mpv": "mpv" in sys.modules, "indexer": self.providers.indexer.is_file(),
                          "gl": f"{fmt.majorVersion()}.{fmt.minorVersion()}" if self.player.isValid() else "不可用"}
                return self._respond(rid, {"value": status})
            if method == "system.folder":
                selected = QFileDialog.getExistingDirectory(self.window, "选择下载目录")
                return self._respond(rid, {"value": selected})
            if method == "system.file":
                selected, _ = QFileDialog.getOpenFileName(
                    self.window, "打开本地视频", "", "视频文件 (*.mp4 *.mkv *.mov *.avi *.m4v *.ts *.m2ts *.mpg *.mpeg *.webm *.wmv *.flv)")
                item = self.state.remember_file(Path(selected)) if selected else None
                return self._respond(rid, {"value": item})
            if method == "system.fullscreen":
                self.window.toggle_fullscreen()
                return self._respond(rid, {"value": {"fullscreen": self.window.isFullScreen()}})
            if method == "play.control":
                value = self.player.dispatch(method, p)
                return self._respond(rid, {"value": value})
            event = Event()
            self.pending[rid] = (method, p, event)
            if method == "drive.login":
                self.providers.drives.login(self.window, lambda data, msg: self._login_done(rid, data, msg),
                                            provider=p.get("provider", "quark"))
                return
            if method == "play.open":
                for before, (action, _, cancel) in self.pending.items():
                    if before != rid and action == method:
                        cancel.set()
            pool = self.writes if method in ("state.save", "state.remove") else self.workers
            if method == "catalog.search":
                future = pool.submit(catalog.dispatch, method, p, event, lambda chunk: self.progress.emit(rid, chunk))
            else:
                future = pool.submit(self.providers.call, method, p, event)
            future.add_done_callback(lambda f: self.complete.emit(rid, f) if not self.exiting else None)
        except Exception as exc:
            self.pending.pop(rid, None)
            self._respond(rid, failure(exc))

    def _change(self, rid, params):
        # Drain old work before changing the process-wide Android engine account.
        previous = self.state.data
        self.workers.shutdown(wait=True, cancel_futures=True)
        self.providers.close()
        try:
            self.state.save(params, switch=True)
            self.providers = Providers(self.state)
        except Exception as exc:
            try:
                if self.state.data is not previous:
                    self.state.save(previous, switch=True)
                self.providers = Providers(self.state)
            except Exception:
                self.switched.emit(rid, {"fatal": True})
                return
            self.switched.emit(rid, failure(exc))
            return
        self.switched.emit(rid, None)

    def _switched(self, rid, err):
        if self.exiting:
            return
        self.changing = False
        if err and err.get("fatal"):
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self.window, "无法切换资料", "无法重新打开本机资料，请检查磁盘空间并重启应用。")
            self.window.close()
            return
        self.workers = ThreadPoolExecutor(max_workers=12, thread_name_prefix="cloudtv")
        self.player.subtitles = self.providers.subtitles
        self.pending.clear()
        if err:
            self._respond(rid, err)
            return
        self.window.reload_profile()

    def _deliver(self, rid, future):
        pending = self.pending.pop(rid, None)
        if self.exiting or not pending or self.changing:
            return
        method, p, cancel = pending
        opening = None
        try:
            result = future.result()
            if method == "play.open":
                provider = p["source"]["provider"]
                if provider == "magnet":
                    opening = (self.providers.p2p.release, result)
                elif provider in ("quark", "aliyun"):
                    opening = (self.providers.drives.release, result)
            if cancel.is_set():
                raise CancelledError
            if method == "play.open":
                result = self.player.open(result, p)
                self._release()
                self.link, opening = opening, None
                self.session = result["session"]
            self._respond(rid, {"value": result})
        except Exception as exc:
            if opening:
                self.workers.submit(*opening)
            self._respond(rid, failure(exc))

    def close(self):
        if self.exiting:
            return
        self.exiting = True
        for _, _, cancel in self.pending.values():
            cancel.set()
        self.providers.drives.cancel_login()
        self.player.close()
        self.writes.shutdown(wait=True)
        self.workers.shutdown(wait=False, cancel_futures=True)
        self.providers.close()
