"""An isolated, cancellable login to the selected provider's official website."""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, Qt, QTimer, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .bridge import AliSession, QuarkSession, is_quark, trusted
from .service import MediaService, ServiceError

_LOGIN_URLS = {
    "quark": "https://pan.quark.cn/list#/list/all",
    "aliyun": "https://www.alipan.com/sign/in?ad__pass__q__loginType=qrcode&back=https%3A%2F%2Fwww.alipan.com%2Fdrive",
}


def _ali_return(url):
    return (url.isValid() and url.scheme() == "https" and not url.userInfo()
            and url.port(443) == 443 and url.host() in ("www.alipan.com", "www.aliyundrive.com")
            and (url.path() == "/drive" or url.path().startswith("/drive/")))


class _LoginPage(QWebEnginePage):
    def __init__(self, profile, dialog):
        super().__init__(profile, dialog)
        self.provider = dialog.provider

    def acceptNavigationRequest(self, url, _kind, is_main_frame):
        if not is_main_frame:
            return True
        if self.provider == "aliyun":
            return (url.isValid() and url.scheme() == "https" and url.port(443) == 443 and not url.userInfo()
                    and any(url.host() == host or url.host().endswith("." + host)
                            for host in ("alipan.com", "aliyundrive.com", "aliyun.com")))
        return trusted(url) or (
            url.scheme() == "https" and url.port(443) == 443 and not url.userInfo()
            and (url.host() == "uc.cn" or url.host().endswith(".uc.cn")))

    def javaScriptConsoleMessage(self, *_):
        # Do not forward account-page diagnostics or URLs to the process log.
        pass


class _LoginDialog(QDialog):
    def __init__(self, parent, service, provider="quark"):
        super().__init__(parent)
        if provider not in _LOGIN_URLS:
            raise ServiceError("请选择支持的网盘。")
        self.provider = provider
        self._disposed = False
        self._label = "夸克网盘" if provider == "quark" else "阿里云盘"
        self.setWindowTitle("连接" + self._label)
        self.resize(900, 620)
        self.service = service
        self._cookies = {}
        self._pending = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="drive-verify")

        # Unnamed profiles keep all web state in memory. Make the profile the
        # last of these children so the page is destroyed before the profile.
        self._profile = QWebEngineProfile()
        page = _LoginPage(self._profile, self)
        self._view = QWebEngineView(page, self)
        self._profile.setParent(self)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        for name in ("LocalContentCanAccessFileUrls", "JavascriptCanOpenWindows",
                     "JavascriptCanAccessClipboard"):
            page.settings().setAttribute(getattr(QWebEngineSettings.WebAttribute, name), False)
        if provider == "quark":
            self._profile.cookieStore().cookieAdded.connect(self._added)
            self._profile.cookieStore().cookieRemoved.connect(self._removed)
        self._profile.downloadRequested.connect(lambda download: download.cancel())

        layout = QVBoxLayout(self)
        if provider == "aliyun":
            text = ("请在阿里云盘官方页面扫码登录。点击下方同意后，CloudTV 会使用本次登录会话查找“影视”目录的影片、"
                    "转存你选中的文件。原画播放需要单独扫码授权。")
        else:
            text = "请在夸克官方页面登录。应用会读取最多一条根目录记录来确认连接。"
        notice = QLabel(text)
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self._remember = QCheckBox("记住登录" + ("（含后续扫码确认的原画授权）" if provider == "aliyun" else ""))
        self._remember.setChecked(False)
        layout.addWidget(self._remember)
        retention = QLabel("勾选后，登录信息将加密保存在本机当前资料中，断开连接时移除。未勾选时，退出应用后需重新登录。")
        retention.setWordWrap(True)
        layout.addWidget(retention)
        layout.addWidget(self._view, 1)
        controls = QHBoxLayout()
        self._status = QLabel()
        self._status.setWordWrap(True)
        controls.addWidget(self._status, 1)
        self._reload = QPushButton("重新加载")
        self._reload.clicked.connect(self._load)
        self._confirm = QPushButton("同意并连接阿里云盘" if provider == "aliyun" else "已登录，检查连接")
        self._confirm.clicked.connect(self._verify)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        for button in (self._reload, self._confirm, cancel):
            button.setAutoDefault(False)
            controls.addWidget(button)
        layout.addLayout(controls)

        self._automatic = QTimer(self, singleShot=True, interval=600)
        self._automatic.timeout.connect(self._verify)
        self._checking = QTimer(self, interval=100)
        self._checking.timeout.connect(self._result)
        self._timeout = QTimer(self, singleShot=True, interval=25000)
        self._timeout.timeout.connect(self._timed_out)
        self._view.loadFinished.connect(self._loaded)
        self._view.renderProcessTerminated.connect(lambda *_: self._loaded(False))
        self._load()

    def _load(self):
        self._status.setText("正在打开" + self._label + "…")
        self._timeout.start()
        self._view.setUrl(QUrl(_LOGIN_URLS[self.provider]))

    def _loaded(self, ok):
        self._timeout.stop()
        if not self._pending:
            tip = "扫码登录后，请点击「同意并连接阿里云盘」。" if self.provider == "aliyun" else "登录后将自动检查连接。"
            self._status.setText(tip if ok else "登录页加载失败，请检查网络或重新加载。")

    def _timed_out(self):
        if not self._pending:
            self._status.setText("页面加载时间较长，可以重新加载或取消。")

    def _added(self, cookie: QNetworkCookie):
        if not is_quark(cookie.domain().lstrip(".")):
            return
        name = bytes(cookie.name())
        self._cookies[cookie.domain(), cookie.path(), name] = QNetworkCookie(cookie)
        if name in (b"__kps", b"__pus", b"__puus") and cookie.value():
            self._automatic.start()

    def _removed(self, cookie: QNetworkCookie):
        self._cookies.pop((cookie.domain(), cookie.path(), bytes(cookie.name())), None)

    def _verify(self):
        if not self.isVisible():
            return
        if self._pending:
            # The page can finish issuing login cookies during the first check.
            self._automatic.start()
            return
        self._automatic.stop()
        if self.provider == "aliyun":
            if not _ali_return(self._view.url()):
                self._status.setText("请先在上方的官方页面扫码并完成登录。")
                return
            self._confirm.setEnabled(False)
            self._reload.setEnabled(False)
            # Same handoff as Android. Only the freshly authorized, off-record
            # profile is visible here, and only after clicking the consent button.
            self._view.page().runJavaScript(
                """(() => {
                    if (!['https://www.alipan.com','https://www.aliyundrive.com'].includes(location.origin)
                        || !/^\\/drive(?:\\/|$)/.test(location.pathname)) return '';
                    try { return JSON.parse(localStorage.getItem('token') || '{}').refresh_token || ''; }
                    catch (_) { return ''; }
                })()""", QWebEngineScript.ScriptWorldId.ApplicationWorld.value, self._ali_result)
            return
        self._check(QuarkSession(self._cookies.values()))

    def _ali_result(self, value):
        if self._disposed or not self.isVisible():
            return
        if not (_ali_return(self._view.url()) and isinstance(value, str) and 16 <= len(value) <= 4096):
            self._confirm.setEnabled(True)
            self._reload.setEnabled(True)
            self._status.setText("尚未确认登录，请完成扫码后重试。")
            return
        self._check(AliSession(value))

    def _check(self, session):
        self._status.setText("正在检查" + self._label + "连接…")
        self._confirm.setEnabled(False)
        self._reload.setEnabled(False)
        self._pending = session, self._executor.submit(self.service.verify, session)
        self._checking.start()

    def _result(self):
        session, future = self._pending
        if not future.done():
            return
        self._checking.stop()
        self._pending = None
        self._confirm.setEnabled(True)
        self._reload.setEnabled(True)
        try:
            if future.result():
                self.service.connect(session, remember=self._remember.isChecked())
                self.accept()
                return
            self._status.setText("尚未确认登录，请完成登录后再检查。")
        except ServiceError as error:
            self._status.setText(str(error))
        session.revoke()

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self._checking.stop()
        self._automatic.stop()
        self._timeout.stop()
        if self._pending:
            self._pending[0].revoke()
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._view.stop()
        self._cookies.clear()
        self.deleteLater()
        # A quit during the modal loop can leave no subsequent event-loop
        # turn to destroy the page before Chromium tears down its profile.
        QCoreApplication.sendPostedEvents(self, QEvent.Type.DeferredDelete)


def login(parent: QWidget, service: MediaService) -> bool:
    dialog = _LoginDialog(parent, service)
    # A WebEngine surface can hide and remap its top-level window during
    # initialization. Wait for the user's decision, not a transient hide.
    loop = QEventLoop()
    dialog.finished.connect(loop.quit)
    try:
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.show()
        loop.exec()
        return dialog.result() == QDialog.DialogCode.Accepted
    finally:
        dialog.dispose()
