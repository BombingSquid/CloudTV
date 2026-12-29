"""Control a private mpv window from Qt, without a listening IPC socket."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import re
import socket
import subprocess

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalSocket


def _reap(process):
    # mpv normally exits when the last end of input-ipc-client is closed.
    try:
        process.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class Player(QObject):
    started = Signal()
    progress = Signal(float, float)
    paused = Signal(bool)
    finished = Signal()
    stopped = Signal()
    error = Signal(str)
    notice = Signal(str)
    subtitleLoaded = Signal(str)

    def __init__(self, executable: Path | None):
        super().__init__()
        self._executable = str(executable) if executable else None
        self._ipc = None
        self._process = None
        self._subtitles = deque()
        self._reaper = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mpv-exit")
        self._opening = QTimer(self, singleShot=True, interval=45_000)
        self._opening.timeout.connect(lambda: self._fail("打开影片超时，请重试或切换片源。"))

    @property
    def available(self) -> bool:
        return self._executable is not None

    def play(self, url: str, title: str, start: float = 0):
        self._release()
        if not self.available:
            self.error.emit("请先安装 mpv 播放器，然后重新打开 CloudTV。")
            return
        local = Path(url)
        if not re.fullmatch(r"http://127\.0\.0\.1:\d+/tvcloud/[\w-]+/stream(?:\.m3u8)?", url):
            if not local.is_absolute() or not local.is_file():
                self.error.emit("无法打开影片，请检查文件或重新选择片源。")
                return
        self._duration = self._position = 0.0
        self._loaded = False
        ipc = QLocalSocket(self)
        self._ipc = ipc
        try:
            app, child = socket.socketpair()
            with app, child:
                if not ipc.setSocketDescriptor(app.fileno()):
                    raise OSError("IPC unavailable")
                app.detach()  # QLocalSocket now owns the fd.
                # The media URL is sent only over the socket. It must not appear
                # in process listings, history, crash reports or command lines.
                self._process = subprocess.Popen(
                    [self._executable, "--idle=yes", "--no-config", "--no-load-scripts",
                     "--no-terminal", "--no-ytdl", "--no-save-position-on-quit",
                     "--no-autoload-files", "--osc=yes", "--network-timeout=25",
                     # mpv uses this only when the file is not already UTF-8.
                     "--sub-codepage=gb18030",
                     f"--input-ipc-client=fd://{child.fileno()}",
                     f"--start={max(0, start) if math.isfinite(start) else 0:.3f}"],
                    pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self._fail("无法启动 mpv，请检查播放器安装。")
            return
        ipc.readyRead.connect(lambda: self._receive(ipc))
        ipc.disconnected.connect(lambda: self._disconnected(ipc))
        self._opening.start()
        for index, prop in enumerate(("time-pos", "duration", "pause"), 1):
            self._command("observe_property", index, prop)
        self._command("set_property", "force-media-title", title)
        self._command("loadfile", url, "replace", request_id=1)

    def _command(self, *args, request_id=0):
        if self._ipc is not None:
            data = json.dumps({"command": args, "request_id": request_id}, ensure_ascii=False)
            self._ipc.write(data.encode("utf-8") + b"\n")

    def _receive(self, ipc):
        # A new selection can replace the session from inside a signal handler.
        while ipc is self._ipc and ipc.canReadLine():
            try:
                event = json.loads(bytes(ipc.readLine()))
            except ValueError:
                continue
            kind = event.get("event")
            if kind == "file-loaded":
                self._opening.stop()
                self._loaded = True
                self.started.emit()
            elif kind == "property-change":
                self._property(event.get("name"), event.get("data"))
            elif kind == "end-file":
                reason = event.get("reason")
                if reason == "error":
                    self._fail("播放失败，请检查文件、网络或网盘授权后重试。")
                elif reason == "eof":
                    self._release()
                    self.finished.emit()
                elif reason in ("quit", "stop"):
                    self.stop()
            elif event.get("request_id") == 1 and event.get("error") != "success":
                self._fail("无法读取视频，请更换片源。")
            elif event.get("request_id") == 2 and self._subtitles:
                name = self._subtitles.popleft()
                if event.get("error") == "success":
                    self._command("set_property", "sub-visibility", True)
                    self.subtitleLoaded.emit(name)
                    self.notice.emit(f"已加载字幕 · {name}")
                else:
                    self.notice.emit("字幕读取失败，请选择有效的字幕文件。")

    def _property(self, key, value):
        if value is None:
            return
        if key == "pause":
            self.paused.emit(bool(value))
        elif key in ("time-pos", "duration") and math.isfinite(value):
            if key == "duration":
                self._duration = max(0, value)
            else:
                self._position = max(0, value)
            if self._loaded:
                self.progress.emit(self._position, self._duration)

    def pause(self):
        self._command("cycle", "pause")

    def seek(self, position: float):
        if math.isfinite(position):
            self._command("seek", max(0, position), "absolute+exact")

    def fullscreen(self):
        self._command("cycle", "fullscreen")

    def add_subtitle(self, path: str):
        file = Path(path)
        if not file.is_absolute() or file.suffix.lower() not in (".srt", ".ssa", ".ass", ".vtt") or not file.is_file():
            self.notice.emit("请选择可读取的 SRT、ASS、SSA 或 VTT 字幕文件。")
            return
        if self._ipc is not None:
            name = " ".join(file.name.split())
            self._subtitles.append(name if len(name) <= 80 else name[:64] + "…" + name[-15:])
            self._command("sub-add", path, "select", request_id=2)

    def toggle_subtitle(self):
        self._command("cycle", "sub-visibility")

    def subtitle_delay(self, seconds: float):
        if math.isfinite(seconds):
            self._command("set_property", "sub-delay", seconds)

    def _disconnected(self, ipc):
        if ipc is self._ipc:
            self._receive(ipc)
        if ipc is self._ipc:
            if self._loaded and self._process.poll() in (0, None):
                self.stop()
            else:
                self._fail("播放器意外退出，请重试。")

    def _fail(self, message):
        self._release()
        self.error.emit(message)

    def _release(self):
        self._opening.stop()
        self._subtitles.clear()
        ipc, self._ipc = self._ipc, None
        if ipc is not None:
            ipc.abort()
            ipc.deleteLater()
        if self._process is not None:
            self._reaper.submit(_reap, self._process)
            self._process = None

    def stop(self):
        if self._ipc is not None:
            self._release()
            self.stopped.emit()

    def close(self):
        self._release()
        self._reaper.shutdown()
