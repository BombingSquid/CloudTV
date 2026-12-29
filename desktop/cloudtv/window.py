"""Desktop shell with one trusted packaged UI over the native video surface."""
import os
from pathlib import Path

from PySide6.QtCore import QEvent, QTimer, Qt, QUrl
from PySide6.QtGui import QColor
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMainWindow, QStackedLayout, QWidget

from . import UI
from .player import VideoPlayer
from .runtime import Runtime

INDEX = UI / "index.html"


class Resources(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, request):
        url = request.requestUrl()
        scheme = url.scheme()
        if scheme == "file" and url.isLocalFile() and not url.host():
            path = Path(url.toLocalFile()).resolve()
            if path.parent == UI.resolve() and path.suffix in {".html", ".js", ".css", ".png", ".svg"}:
                return
        if scheme == "qrc" and url.path() == "/qtwebchannel/qwebchannel.js":
            return
        if request.resourceType() == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeImage:
            if scheme == "data" or (scheme == "https" and url.host() == "image.tmdb.org"
                                    and url.path().startswith("/t/p/") and url.port(443) == 443):
                return
        request.block(True)


class LocalPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, main_frame):
        return main_frame and url == QUrl.fromLocalFile(str(INDEX))

    def createWindow(self, kind):
        return None

    def javaScriptConsoleMessage(self, level, message, line, source):
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            print("界面错误", Path(source).name[:40], line)
            if os.getenv("CLOUDTV_UI_DEBUG") == "1":
                print(message[:200])


class Window(QMainWindow):
    def __init__(self, state):
        super().__init__()
        self.setWindowTitle("CloudTV")
        self.setMinimumSize(800, 540)
        self.resize(1366, 810)
        self._was_maximized = False
        self.closing = False
        self._finished = False
        container = QWidget()
        self.setCentralWidget(container)
        stack = QStackedLayout(container)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        self.player = VideoPlayer()
        self.runtime = Runtime(self, self.player, state)
        self.profile = QWebEngineProfile("CloudTV", self)
        self.profile.setCachePath(str(state.root / "images"))
        self.profile.setHttpCacheMaximumSize(200 * 1024**2)
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self.profile.setPersistentStoragePath(str(state.root / "engine"))
        self.interceptor = Resources(self)
        self.profile.setUrlRequestInterceptor(self.interceptor)
        self.web = QWebEngineView()
        self.web.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.web.setAcceptDrops(False)
        self.page = LocalPage(self.profile, self.web)
        self.web.setPage(self.page)
        # The compositor exists only after navigation. Enabling alpha earlier
        # leaves pixels from the loading page over the native video surface.
        self.page.setBackgroundColor(QColor("#090a0c"))
        self.web.loadFinished.connect(self._enable_video_layer)
        for name in ("JavascriptCanOpenWindows", "JavascriptCanAccessClipboard", "LocalStorageEnabled",
                     "PluginsEnabled", "AllowRunningInsecureContent", "NavigateOnDropEnabled"):
            self.page.settings().setAttribute(getattr(QWebEngineSettings.WebAttribute, name), False)
        self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        self.channel = QWebChannel(self.page)
        self.channel.registerObject("desktop", self.runtime.channel)
        self.page.setWebChannel(self.channel)
        stack.addWidget(self.player)
        stack.addWidget(self.web)
        stack.setCurrentWidget(self.web)
        self.web.setFocus()
        self.web.load(QUrl.fromLocalFile(str(INDEX)))

    def _enable_video_layer(self, ok):
        if ok:
            self.page.setBackgroundColor(QColor(Qt.GlobalColor.transparent))

    def reload_profile(self):
        self.web.reload()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self._was_maximized else self.showNormal()
        else:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "runtime"):
            self.runtime._video({"event": "fullscreen", "fullscreen": self.isFullScreen()})

    def finish_close(self):
        if not self._finished:
            self._finished = True
            QTimer.singleShot(0, self.close)

    def closeEvent(self, event):
        if not self._finished:
            event.ignore()
            if not self.closing:
                self.closing = True
                self.page.runJavaScript("if(window.finishPlayback) window.finishPlayback()")
                # The process must still be able to exit if the web renderer has stopped.
                QTimer.singleShot(2500, self, self.finish_close)
            return
        self.runtime.close()
        self.page.setWebChannel(None)
        self.web.deleteLater()
        super().closeEvent(event)
