"""Verify the nonblocking login dialog with private, in-memory Qt profiles."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if sys.platform == "linux" and not os.getenv("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEventLoop, Qt, QTimer, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWidgets import QApplication

if QCoreApplication.instance() is None:
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

from cloudtv.drives import Drives
from cloudtv_macos.login import _ali_return, _LoginDialog


class NativeLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["CloudTV"])

    def setUp(self):
        self.enterContext(patch("cloudtv_macos.bridge.sys", SimpleNamespace(platform="linux")))
        directory = self.enterContext(TemporaryDirectory())
        self.drives = Drives(Path(directory), Path(sys.executable))
        self.addCleanup(self.drives.close)
        self.loop = QEventLoop()
        self.responses = []

    def done(self, result, error):
        self.responses.append((result, error))
        self.loop.quit()

    def pump(self):
        timer = QTimer(singleShot=True, interval=3000)
        timer.timeout.connect(self.loop.quit)
        timer.start()
        self.loop.exec()
        self.assertEqual(len(self.responses), 1)

    def test_quark_async_connect(self):
        def seed(dialog):
            self.assertTrue(dialog._profile.isOffTheRecord())
            self.assertFalse(dialog._remember.isChecked())
            dialog._remember.setChecked(True)
            dialog._automatic.setInterval(10)
            store = dialog._profile.cookieStore()
            store.loadAllCookies()
            cookie = QNetworkCookie.parseCookies(b"__kps=fixture; Domain=.quark.cn; Path=/; Secure")[0]
            store.setCookie(cookie, QUrl("https://pan.quark.cn/"))

        with (patch.object(_LoginDialog, "_load", seed),
              patch.object(self.drives._bridge, "save_login") as save,
              patch.object(self.drives.service, "verify", return_value=True) as verify):
            self.drives.login(None, self.done, provider="quark")
            self.assertFalse(self.responses)
            self.pump()
            verify.assert_called_once()
            save.assert_called_once()
            self.assertTrue(save.call_args.args[0].remember)
        self.assertEqual(self.responses, [({"quark": True, "aliyun": False, "aliTv": False}, "")])
        self.assertIsNone(self.drives._login)

    def test_ali_cancel_disposes_profile_on_gui_thread(self):
        self.assertTrue(_ali_return(QUrl("https://www.alipan.com/drive")))
        for url in ("https://other.alipan.com/drive", "https://www.alipan.com:8080/drive",
                    "http://www.alipan.com/drive", "https://www.alipan.com/drive-new"):
            self.assertFalse(_ali_return(QUrl(url)))
        destroyed = []

        def offline(dialog):
            self.assertTrue(dialog._profile.isOffTheRecord())
            self.assertFalse(dialog._remember.isChecked())
            self.assertIn("原画授权", dialog._remember.text())
            dialog._view.page().destroyed.connect(lambda: destroyed.append("page"))
            dialog._profile.destroyed.connect(lambda: destroyed.append("profile"))

        with (patch.object(_LoginDialog, "_load", offline),
              patch.object(self.drives.service, "verify") as verify):
            self.drives.login(None, self.done, provider="aliyun")
            self.drives._login._verify()
            self.drives.cancel_login()
            self.assertEqual(destroyed, ["page", "profile"])
            self.assertIsNone(self.drives._login)
            self.pump()
            verify.assert_not_called()
        self.assertFalse(self.responses[0][0]["aliyun"])
        self.assertIn("取消", self.responses[0][1])
