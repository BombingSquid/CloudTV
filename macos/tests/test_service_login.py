"""Exercise the real modal dialog with local test cookies and no website traffic."""
import os
import sys
import threading
import unittest
from unittest.mock import Mock, patch

if sys.platform == "linux" and not os.getenv("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt, QTimer, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWidgets import QApplication

if QCoreApplication.instance() is None:
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

from cloudtv_macos.login import _LoginDialog, login


API = "https://drive-pc.quark.cn/1/clouddrive/file/sort"


class LoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["CloudTV"])

    @staticmethod
    def prepare(dialog):
        dialog._automatic.setInterval(5)
        store = dialog._profile.cookieStore()
        store.loadAllCookies()
        for header, origin in (
            (b"other=value; Domain=.example.com; Path=/; Secure", "https://www.example.com/"),
            (b"__kps=fixture; Domain=.quark.cn; Path=/; Secure", "https://pan.quark.cn/"),
        ):
            store.setCookie(QNetworkCookie.parseCookies(header)[0], QUrl(origin))
        QTimer.singleShot(2000, dialog.reject)

    def test_private_dialog_connects_only_after_verification(self):
        service = Mock()
        service.verify.side_effect = lambda session: session.header(API) == "__kps=fixture"

        def load(dialog):
            self.assertTrue(dialog._profile.isOffTheRecord())
            self.prepare(dialog)

        with patch.object(_LoginDialog, "_load", load):
            self.assertTrue(login(None, service))
        service.verify.assert_called_once()
        session = service.verify.call_args.args[0]
        service.connect.assert_called_once_with(session, remember=False)
        self.assertEqual(len(session._cookies), 1)

    def test_cancel_revokes_pending_login(self):
        service = Mock()
        started, release = threading.Event(), threading.Event()
        destroyed = []

        def verify(_session):
            started.set()
            return release.wait(3)

        def load(dialog):
            dialog._view.page().destroyed.connect(lambda: destroyed.append("page"))
            dialog._profile.destroyed.connect(lambda: destroyed.append("profile"))
            self.prepare(dialog)
            poll = QTimer(dialog, interval=10)
            poll.timeout.connect(lambda: dialog.reject() if started.is_set() else None)
            poll.start()

        service.verify.side_effect = verify
        try:
            with patch.object(_LoginDialog, "_load", load):
                self.assertFalse(login(None, service))
            self.assertEqual(destroyed, ["page", "profile"])
            service.verify.assert_called_once()
            self.assertFalse(service.verify.call_args.args[0].header(API))
        finally:
            release.set()
        service.connect.assert_not_called()
