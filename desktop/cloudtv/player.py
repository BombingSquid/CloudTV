"""Embedded libmpv video surface. Media locations never cross the JS bridge."""
from __future__ import annotations

import math
from pathlib import Path
import re
from urllib.parse import urlsplit
import uuid

from PySide6.QtCore import QCoreApplication, QProcess, QStandardPaths, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QOpenGLContext, QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QFileDialog


_STREAM = re.compile(r"http://127\.0\.0\.1:\d{1,5}/tvcloud/[\w-]+/stream(?:\.m3u8)?")
_VIDEO = {".mkv", ".mp4", ".mov", ".avi", ".m4v", ".webm", ".ts", ".m2ts",
          ".mpg", ".mpeg", ".wmv", ".flv", ".ogv", ".rmvb", ".vob", ".asf", ".3gp", ".rm"}
_NUMBERS = {
    "volume": (0, 100), "speed": (0.25, 4), "audioDelay": (-120, 120),
    "subDelay": (-86400, 86400), "subSize": (6, 200), "subScale": (0.1, 10),
    "subPosition": (0, 100), "subBorderSize": (0, 20), "gain": (-30, 20),
    "brightness": (-100, 100), "contrast": (-100, 100), "saturation": (-100, 100),
}
_FLAGS = {"muted", "subBold", "subBackground", "deinterlace", "nightMode", "hw"}
_COLORS = {"subColor", "subBorderColor"}
_BUFFER_SECONDS = {"small": 30, "medium": 60, "large": 120}
_CHOICES = {
    "aspect": ("auto", "fit", "zoom", "16:9", "4:3", "21:9"),
    "audioLanguage": ("original", "zh", "en"),
    "subtitleLanguage": ("off", "zh", "zh-Hant", "en", "dual"),
    "subBackup": ("off", "zh", "zh-Hant", "en"),
    "mix": ("auto", "stereo", "surround"),
    "buffer": ("auto", *_BUFFER_SECONDS),
    "cache": ("auto", "0", "256", "512", "1024"),
}
_PROPERTIES = {
    "volume": "volume", "speed": "speed", "muted": "mute", "subDelay": "sub-delay",
    "audioDelay": "audio-delay", "subSize": "sub-font-size", "subScale": "sub-scale",
    "subPosition": "sub-pos", "subColor": "sub-color", "subBold": "sub-bold",
    "subBorderColor": "sub-border-color", "subBorderSize": "sub-border-size",
    "deinterlace": "deinterlace", "brightness": "brightness", "contrast": "contrast",
    "saturation": "saturation",
}


class PlayerError(RuntimeError):
    pass


def configure_opengl():
    """Set the shared WebEngine/Qt context profile before constructing QApplication."""
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    fmt = QSurfaceFormat.defaultFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)


def _number(value, low=0, high=10**8):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError("播放参数超出有效范围。")
    return value


def _option(key, value):
    if not isinstance(key, str):
        raise ValueError("不支持该播放设置。")
    if key in _NUMBERS:
        return _number(value, *_NUMBERS[key])
    if key in _FLAGS and type(value) is bool:
        return value
    if key in _CHOICES and value in _CHOICES[key]:
        return value
    if key in _COLORS and isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return value
    raise ValueError("不支持该播放设置。")


def _text(value):
    if isinstance(value, bytes):
        value = value.decode("utf8", "replace")
    text = " ".join(str(value or "").split())
    return "" if "://" in text or "api_key=" in text else text[:180]


def _seconds(value):
    return value if isinstance(value, (float, int)) and math.isfinite(value) and value >= 0 else 0


def _tracks(raw):
    return [
        {"type": t["type"], "id": t["id"], "lang": _text(t.get("lang")),
         "title": _text(t.get("title")), "codec": _text(t.get("codec")),
         "channels": t.get("demux-channel-count", 0), "selected": bool(t.get("selected")),
         "external": bool(t.get("external"))}
        for t in raw or [] if t.get("type") in ("audio", "video", "sub")
    ]


def _language(track, lang):
    tag = _text(track.get("lang")).lower()
    name = _text(track.get("title")).lower()
    if lang == "original":
        return track.get("original") or "原声" in name or "original" in name
    if lang == "dual":
        return re.search(r"双语|雙語|中英|英中|dual|bilingual", name)
    if lang == "en":
        return tag in ("eng", "en") or tag.startswith("en-") or re.search(r"英文|英语|英語|english", name)
    if lang == "zh-Hant":
        return tag in ("zh-hant", "zh-tw", "zh-hk", "cht") or re.search(r"繁|hant|\bcht\b", name)
    return (tag in ("chi", "zho", "zh", "cmn", "chs", "cht") or tag.startswith("zh-")
            or re.search(r"中文|简|簡|繁|国语|國語|普通话|chinese|mandarin|\bchs\b", name))


def _pick(tracks, lang):
    if not lang or lang == "off":
        return None
    matches = [t for t in tracks if _language(t, lang)]
    if lang == "zh":
        matches.sort(key=lambda t: bool(_language(t, "zh-Hant")))
    return matches[0]["id"] if matches else None


class VideoPlayer(QOpenGLWidget):
    event = Signal(dict)
    _redraw = Signal()
    _notice = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.subtitles = None
        self._player = self._renderer = self._proc = None
        self._external = None
        self._session = self._url = ""
        self._loaded = False
        self._state = {}
        self._tickets = {}
        self._options = {}
        # libmpv callbacks run on native threads. Never touch the widget there.
        self._redraw.connect(self.update, Qt.ConnectionType.QueuedConnection)
        self._notice.connect(self._on_notice, Qt.ConnectionType.QueuedConnection)
        self._timer = QTimer(self, interval=200)
        self._timer.timeout.connect(self._report)
        self._opening = QTimer(self, singleShot=True, interval=45000)
        self._opening.timeout.connect(lambda: self._finish("error", "打开影片超时，请重试或切换片源。"))

    def initializeGL(self):
        self.context().aboutToBeDestroyed.connect(self.stop)

    def paintGL(self):
        if self._renderer is None:
            gl = self.context().functions()
            gl.glClearColor(0, 0, 0, 1)
            gl.glClear(0x4000)  # GL_COLOR_BUFFER_BIT
            return
        ratio = self.devicePixelRatioF()
        self._renderer.update()
        fbo = self.defaultFramebufferObject()
        self._renderer.render(
            opengl_fbo={"fbo": fbo, "w": round(self.width() * ratio),
                        "h": round(self.height() * ratio)}, flip_y=True, block_for_target_time=False)
        # libmpv unbinds the widget FBO. Qt still needs it for composition.
        self.context().functions().glBindFramebuffer(0x8D40, fbo)

    def _bind_renderer(self, mpv):
        self.makeCurrent()
        try:
            self._proc = mpv.MpvGlGetProcAddressFn(
                lambda _, name: QOpenGLContext.currentContext().getProcAddress(name))
            self._renderer = mpv.MpvRenderContext(
                self._player, "opengl", opengl_init_params={"get_proc_address": self._proc})
            self._renderer.update_cb = self._redraw.emit
        finally:
            self.doneCurrent()

    def open(self, url: str, p: dict) -> dict:
        """Only the native controller supplies url, after local/engine resolution."""
        source = p.get("source") or {}
        stream = bool(_STREAM.fullmatch(url))
        if not stream and url.lower().startswith(("http://", "https://")):
            # Only URLs resolved by the native services module reach this branch.
            remote = urlsplit(url)
            if not str(source.get("ticket", "")).startswith("svc_") or not remote.hostname:
                raise ValueError("请选择已授权的片源。")
            if p.get("external"):
                raise ValueError("服务地址可能包含授权信息，请使用内置播放器。")
        elif not stream:
            local = Path(url)
            if not local.is_absolute() or local.suffix.lower() not in _VIDEO or not local.is_file():
                raise ValueError("无法打开影片，请检查文件或重新选择片源。")
        start = _number(p.get("start") or 0)
        options = {k: _option(k, v) for k, v in (p.get("options") or {}).items()
                   if k in _NUMBERS or k in _FLAGS or k in _COLORS or k in _CHOICES}
        session = uuid.uuid4().hex
        if p.get("external") is True:
            process = self._open_external(url, stream, p.get("externalPlayer"), start)
            self.stop()
            if process is not None:
                self._external, self._session = process, session
                process.finished.connect(lambda *_: self._on_notice(session, "closed"))
                process.finished.connect(process.deleteLater)
            return {"session": session, "external": True}
        if not self.isValid():
            raise PlayerError("显示设备未能初始化 OpenGL，请检查显卡驱动。")
        try:
            import mpv
        except (ImportError, OSError):
            raise PlayerError("无法加载内置播放器，请检查 libmpv 安装。") from None
        self.stop()
        self._session, self._url = session, url
        try:
            self._player = mpv.MPV(
                # The default scaler can produce black frames on shared Mesa contexts.
                vo="libmpv", scale="bilinear", config=False, load_scripts=False, input_default_bindings=False,
                input_vo_keyboard=False, osc=False, ytdl=False, terminal=False, osd_level=0,
                autoload_files=False, sub_auto="no", save_position_on_quit=False,
                network_timeout=25, start=start)
            self._bind_renderer(mpv)

            @self._player.event_callback("playback-restart", "end-file")
            def on_event(event):
                if event.event_id.value == mpv.MpvEventID.PLAYBACK_RESTART:
                    self._notice.emit(session, "ready")
                elif event.data.reason != mpv.MpvEventEndFile.REDIRECT:
                    reason = {mpv.MpvEventEndFile.EOF: "ended",
                              mpv.MpvEventEndFile.ERROR: "error"}.get(event.data.reason, "closed")
                    self._notice.emit(session, reason)

            for key, value in options.items():
                self._apply(key, value)
            if self.subtitles:
                self.subtitles.set_media(url, None)
            self._opening.start()
            self._player.loadfile(url)
        except Exception:
            self._finish("error", "无法初始化播放器，请检查播放设置。")
            raise PlayerError("无法初始化播放器，请检查播放设置。") from None
        return {"session": session, "external": False}

    def _open_external(self, url, stream, player, start):
        if player != "mpv":
            if stream:
                raise ValueError("网盘视频仅支持使用已安装的 mpv 外部播放器。")
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(url)):
                raise PlayerError("无法打开系统默认播放器。")
            return
        executable = QStandardPaths.findExecutable("mpv")
        if not executable:
            raise PlayerError("未检测到 mpv，请安装后重试。")
        process = QProcess(self)
        process.setStandardOutputFile(QProcess.nullDevice())
        process.setStandardErrorFile(QProcess.nullDevice())
        args = ["--no-config", "--no-load-scripts", "--no-ytdl", "--no-terminal",
                "--no-save-position-on-quit", "--no-autoload-files", f"--start={start:.3f}"]
        # Keep engine tickets out of the external player's command line.
        process.start(executable, [*args, "--playlist=-"] if stream else [*args, "--", url])
        if not process.waitForStarted(1500):
            process.deleteLater()
            raise PlayerError("无法启动 mpv 外部播放器。")
        if stream:
            process.write((url + "\n").encode("utf8"))
        process.closeWriteChannel()
        return process

    @Slot(str, str)
    def _on_notice(self, session, kind):
        if self._session != session:
            return
        if kind != "ready":
            self._finish(kind, "播放失败，请检查文件、网络或网盘授权。" if kind == "error" else "")
            return
        if self._loaded:  # mpv also reports playback-restart after each seek.
            return
        self._opening.stop()
        self._loaded = True
        self._languages()
        self._timer.start()
        self._report("ready")

    def _languages(self):
        player = self._player
        tracks = player.track_list or []
        if "audioLanguage" in self._options:
            audio = [t for t in tracks if t["type"] == "audio"]
            aid = _pick(audio, self._options["audioLanguage"])
            if audio:
                player.aid = aid or next((t["id"] for t in audio if t.get("default")), audio[0]["id"])
        lang = self._options.get("subtitleLanguage")
        if lang:
            subs = [t for t in tracks if t["type"] == "sub"]
            sid = _pick(subs, lang)
            second = None
            if lang == "dual" and not sid:
                sid, second = _pick(subs, "zh"), _pick(subs, "en")
                if not sid or sid == second:
                    sid, second = sid or second, None
            if not sid and lang != "off":
                sid = _pick(subs, self._options.get("subBackup"))
            player.secondary_sid = "no"
            player.sid = sid or "no"
            if second:
                player.secondary_sid = second

    def _apply(self, key, value):
        player = self._player
        if key in _PROPERTIES:
            player[_PROPERTIES[key]] = value
        elif key == "subBackground":
            player["sub-back-color"] = "#90000000" if value else "#00000000"
        elif key == "aspect":
            player["video-aspect-override"] = value if ":" in value else -1
            player["panscan"] = 1 if value == "zoom" else 0
        elif key == "mix":
            player["audio-channels"] = {"auto": "auto-safe", "stereo": "stereo", "surround": "5.1"}[value]
        elif key == "hw":
            player["hwdec"] = "auto-copy" if value else "no"
        elif key == "buffer":
            if value != "auto":
                player["cache-secs"] = _BUFFER_SECONDS[value]
        elif key == "cache":
            if value == "0":
                player["cache"] = False
                player["demuxer-readahead-secs"] = 0
            elif value != "auto":
                player["cache"] = True
                player["demuxer-max-bytes"] = int(value) * 1024**2
        elif key in ("nightMode", "gain"):
            opts = {**self._options, key: value}
            filters = []
            if opts.get("nightMode"):
                filters.append("acompressor=threshold=0.08:ratio=5:attack=20:release=300")
            if opts.get("gain"):
                filters.append(f"volume={opts['gain']:.3f}dB")
            player["af"] = f"lavfi=[{','.join(filters)}]" if filters else ""
        self._options[key] = value
        if self._loaded and key in ("audioLanguage", "subtitleLanguage", "subBackup"):
            self._languages()

    def _report(self, event="state"):
        if not self._loaded:
            return
        player = self._player
        sid = player.sid or "no"
        state = {
            "position": _seconds(player.time_pos), "duration": _seconds(player.duration),
            "seekable": bool(player.seekable),
            "paused": bool(player.pause), "buffering": bool(player.paused_for_cache),
            "speed": player.speed, "volume": player.volume, "muted": bool(player.mute),
            "aid": player.aid or "no", "sid": sid, "subtitleTicket": self._tickets.get(sid, ""),
            "subtitleDelay": player.sub_delay, "options": dict(self._options),
            "width": player.width, "height": player.height, "videoCodec": _text(player.video_codec),
            "tracks": _tracks(player.track_list),
            "chapters": [{"title": _text(c.get("title")), "time": _seconds(c.get("time"))}
                         for c in player.chapter_list or []],
        }
        if self._url.startswith(("http://", "https://")):
            cache = player.demuxer_cache_state or {}
            state["inputRate"] = _seconds(cache.get("raw-input-rate"))
            state["cachedSeconds"] = _seconds(cache.get("cache-duration"))
        if self.subtitles and state["aid"] != self._state.get("aid"):
            self.subtitles.set_media(self._url, state["aid"] if isinstance(state["aid"], int) else None)
        changes = {k: v for k, v in state.items() if self._state.get(k) != v}
        self._state = state
        if changes or event == "ready":
            self.event.emit({"session": self._session, "event": event, **changes})

    def _add_subtitle(self, params):
        if not self.subtitles or not self._loaded:
            raise PlayerError("请在影片加载后选择字幕。")
        if params["action"] == "chooseSubtitle":
            path, _ = QFileDialog.getOpenFileName(self, "选择本地字幕", "", "字幕 (*.srt *.ass *.ssa *.vtt)")
            if not path or params["session"] != self._session:
                return False
            info = self.subtitles.register_local(Path(path))
            ticket, label = info["ticket"], info["label"]
        else:
            ticket, label = params.get("ticket"), params.get("label")
        if not isinstance(ticket, str) or not ticket:
            raise ValueError("请选择已授权的字幕。")
        path = self.subtitles.resolve(ticket)
        player = self._player
        sid = next((sid for sid, key in self._tickets.items() if key == ticket), None)
        if not sid:
            try:
                player.sub_add(str(path), "select", _text(label) or path.name)
            except Exception:
                raise ValueError("字幕读取失败，请选择有效的字幕文件。") from None
            sid = player.sid
            if not sid:
                raise ValueError("未能载入字幕。")
            self._tickets[sid] = ticket
        player.secondary_sid = "no"
        player.sid = sid
        return True

    def dispatch(self, method: str, p: dict):
        if method != "play.control":
            raise ValueError("不支持该播放器请求。")
        if not self._session or p.get("session") != self._session:
            return False
        action = p.get("action")
        player = self._player
        if action == "stop":
            self.stop()
            return True
        if player is None:
            return False
        if action == "toggle":
            player.pause = not player.pause
        elif action == "pause":
            if type(p.get("paused")) is not bool:
                raise ValueError("暂停状态无效。")
            player.pause = p["paused"]
        elif action == "seek":
            player.command("seek", _number(p.get("position")), "absolute+exact")
        elif action == "volume":
            for key in ("volume", "muted"):
                if key in p:
                    self._apply(key, _option(key, p[key]))
        elif action == "speed":
            self._apply("speed", _option("speed", p.get("speed")))
        elif action in ("audio", "subtitle"):
            track_id = p.get("id")
            kind = "audio" if action == "audio" else "sub"
            if not (action == "subtitle" and track_id == "no"):
                if type(track_id) is not int or not any(
                        t["type"] == kind and t["id"] == track_id for t in player.track_list or []):
                    raise ValueError("所选轨道不可用。")
            if action == "audio":
                player.aid = track_id
            else:
                player.secondary_sid = "no"
                player.sid = track_id
        elif action in ("chooseSubtitle", "loadSubtitle"):
            if not self._add_subtitle(p):
                return False
        elif action == "option":
            key = p.get("key")
            if key in ("buffer", "cache"):
                raise ValueError("缓冲与缓存设置将在下次打开影片时生效。")
            self._apply(key, _option(key, p.get("value")))
        else:
            raise ValueError("不支持该播放操作。")
        self._report()
        return True

    def _finish(self, kind, error=""):
        if not self._session:
            return
        session, self._session = self._session, ""
        self._loaded = False
        self._opening.stop()
        self._timer.stop()
        if self._external is not None:
            process, self._external = self._external, None
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(500)
        if self.subtitles:
            self.subtitles.set_media("", None)
        self._url = ""
        if self._renderer is not None:
            self.makeCurrent()
            try:
                self._renderer.free()
            finally:
                self.doneCurrent()
                self._renderer = self._proc = None
        if self._player is not None:
            self._player.terminate()
            self._player = None
        self.update()
        state, self._state = self._state, {}
        self._options.clear()
        self._tickets.clear()
        self.event.emit({"session": session, "event": kind, "error": error, "subtitleTicket": "",
                         "position": state.get("position", 0), "duration": state.get("duration", 0)})

    def stop(self):
        self._finish("closed")

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)
