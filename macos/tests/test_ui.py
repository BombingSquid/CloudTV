"""Exercise the desktop UI against controlled service responses and real Qt signals."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

if sys.platform == "linux" and not os.getenv("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from cloudtv_macos.history import History
from cloudtv_macos.player import Player
from cloudtv_macos.service import LoginRequired, MediaService
from cloudtv_macos.ui import MainWindow


MOVIE = dict(type="movie", id="tmdb:1", name="电影", year="2026", poster="")
SERIES = dict(MOVIE, type="series", id="tt12345", name="剧集")
EPISODES = [dict(season=s, episode=e, title="片名") for s, e in ((0, 1), (1, 1), (1, 2))]
SOURCES = [dict(ticket=f"private-{i}", name=f"视频 {i}", id=str(i) * 24,
                label="1080p · HDR", resolution="1080p", size=2**31) for i in range(2)]


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["CloudTV"])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.service = Mock(spec=MediaService)
        self.service.connected.return_value = True
        self.service.discover.return_value = [MOVIE]
        self.service.search.return_value = [SERIES]
        self.service.details.side_effect = lambda kind, key: (
            dict(SERIES, videos=EPISODES) if kind == "series" else MOVIE
        )
        self.service.sources.return_value = SOURCES
        self.service.play.return_value = "http://127.0.0.1:1234/tvcloud/private/stream"
        self.player = Player(Path("unused"))
        self.addCleanup(self.player.close)
        self.player.play = Mock()
        self.player.seek = Mock()
        self.player.add_subtitle = Mock()
        self.player.subtitle_delay = Mock()
        self.window = MainWindow(self.service, self.player, self.directory)
        self.window.resize(800, 540)
        self.window.show()
        self.addCleanup(self.close_window)
        self.wait_for()

    def close_window(self):
        self.window.close()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def wait_for(self, condition=None):
        if condition is None:
            condition = lambda: self.window._pending is None
        end = time.monotonic() + 3
        while not condition() and time.monotonic() < end:
            QTest.qWait(10)
        self.assertTrue(condition(), self.window.message.text())
        self.app.processEvents()

    def search_series(self):
        self.window.search.setFocus()
        self.window.search.setText(" 剧集 ")
        QTest.keyClick(self.window.search, Qt.Key_Return)
        self.wait_for()
        self.service.search.assert_called_once_with("剧集")
        self.assertGreater(self.window.catalog.visualItemRect(self.window.catalog.item(0)).height(), 200)
        QTest.keyClick(self.window.catalog, Qt.Key_Return)

    def test_switching_episode_and_cancel_discard_inflight_work(self):
        win = self.window
        pending = threading.Event()
        cancelled = threading.Event()

        def sources(meta, season, episode, cancel):
            if episode == 1:
                pending.set()
                if cancel.wait(3):
                    cancelled.set()
                return SOURCES[:1]
            return SOURCES

        self.service.sources.side_effect = sources
        self.search_series()
        self.wait_for(pending.is_set)
        self.assertEqual(win.detail.selection(), (1, 1))
        win.detail.episode.setCurrentIndex(1)
        self.wait_for(cancelled.is_set)
        self.wait_for()
        self.assertEqual(win.detail.selection(), (1, 2))
        self.assertEqual(win.detail.sources.count(), 2)
        self.service.play.assert_not_called()
        self.service.play.side_effect = lambda ticket, cancel: cancel.wait(3)
        win.detail.watch.click()
        self.wait_for(lambda: self.service.play.called)
        self.assertTrue(win.action.isVisible())
        win.action.click()
        self.assertTrue(self.service.play.call_args.args[1].is_set())
        self.assertTrue(win.detail.isEnabled())
        self.player.play.assert_not_called()
        self.assertFalse(win.history.items)

    def test_selected_source_resume_and_finished_history(self):
        win = self.window
        self.search_series()
        self.wait_for()
        sources = win.detail.sources
        self.assertEqual(sources.item(1).text().count("1080p"), 1)
        QTest.mouseClick(sources.viewport(), Qt.LeftButton, pos=sources.visualItemRect(sources.item(1)).center())
        self.service.play.assert_not_called()
        sources.setFocus()
        QTest.keyClick(sources, Qt.Key_Return)
        self.wait_for()
        self.assertEqual(self.service.play.call_args.args[0], "private-1")
        self.assertTrue(win.bar.stop.isEnabled())
        self.assertFalse(win.bar.toggle.isEnabled())
        self.player.started.emit()
        self.assertFalse(win.detail.watch.isEnabled())
        sources.setCurrentRow(0)
        self.assertTrue(win.detail.watch.isEnabled())
        sources.setCurrentRow(1)
        self.assertFalse(win.detail.watch.isEnabled())
        self.player.progress.emit(43.5, 90)
        self.player.seek.assert_not_called()
        win.bar.slider.setValue(52)
        self.player.seek.assert_called_once_with(52)
        self.player.progress.emit(52, 90)
        self.player.paused.emit(True)
        self.assertEqual(win.bar.toggle.text(), "继续")
        win.detail.episode.setCurrentIndex(1)
        self.wait_for()
        win.detail.watch.click()
        self.wait_for()
        self.assertEqual(self.player.play.call_args.args[-1], 0)
        self.player.started.emit()
        self.player.progress.emit(17, 40)
        self.player.finished.emit()
        saved = History(self.directory)
        self.assertTrue(saved.items[0]["finished"])
        self.assertEqual(saved.items[1]["position"], 52)
        content = saved.path.read_text()
        self.assertNotIn("private", content)
        self.assertNotIn("127.0.0.1", content)
        self.assertEqual(saved.path.stat().st_mode & 0o777, 0o600)
        win.nav["history"].click()
        win.catalog.setCurrentRow(1)
        QTest.keyClick(win.catalog, Qt.Key_Return)
        self.wait_for()
        self.assertEqual(win.detail.selection(), (1, 1))
        self.assertEqual(win.detail.sources.currentRow(), 1)
        self.assertTrue(win.detail.restart.isVisible())
        win.detail.watch.click()
        self.wait_for()
        self.assertEqual(self.player.play.call_args.args[-1], 52)
        self.player.started.emit()
        self.player.progress.emit(57, 90)
        win.close()
        self.assertEqual(History(self.directory).items[0]["position"], 57)

    def test_local_subtitles_cancel_switch_and_remove_current_history(self):
        win = self.window
        path = self.directory / "本地 视频.mp4"
        path.touch()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            win._open_local()
        self.player.play.assert_called_once_with(str(path), "本地 视频", 0)
        self.player.started.emit()
        subtitle = str(self.directory / "双语.srt")
        with patch.object(QFileDialog, "getOpenFileName", side_effect=[("", ""), (subtitle, "")]):
            win.bar.subtitle_button.click()
            self.player.add_subtitle.assert_not_called()
            win.bar.subtitle_button.click()
        self.player.add_subtitle.assert_called_once_with(subtitle)
        self.player.subtitleLoaded.emit("双语.srt")
        self.assertEqual(win.bar.subtitle_button.toolTip(), "双语.srt")
        win.bar.delay.setValue(-0.35)
        self.player.subtitle_delay.assert_called_once_with(-0.35)
        win.nav["history"].click()
        QTest.keyClick(win.catalog, Qt.Key_Delete)
        self.player.progress.emit(9, 20)
        self.player.stopped.emit()
        self.assertFalse(History(self.directory).items)
        win._play_file(str(path))
        self.assertEqual(win.bar.delay.value(), 0)
        self.assertNotIn("双语", win.bar.subtitle_button.toolTip())
        self.player.error.emit("打开失败")
        self.assertFalse(win.bar.isVisible())
        self.assertFalse(History(self.directory).items)

    def test_login_cancel_and_failure_do_not_start_playback(self):
        win = self.window
        QTest.keyClick(win.catalog, Qt.Key_Return)
        self.wait_for()
        self.assertEqual(self.service.sources.call_args.args[1:3], (-1, -1))
        with patch.object(self.player, "_executable", None):
            win.detail.watch.click()
            self.assertIn("mpv", win.message.text())
        self.service.play.assert_not_called()
        self.service.connected.return_value = False
        with patch.object(win, "_connect") as login:
            win.detail.watch.click()
            login.assert_called_once()
        self.service.play.assert_not_called()
        self.service.connected.return_value = True
        self.service.play.side_effect = LoginRequired("请重新登录")
        win.detail.watch.click()
        self.wait_for()
        self.assertEqual(win.action.text(), "连接并重试")
        self.service.play.side_effect = RuntimeError("private data")
        win.detail.watch.click()
        self.wait_for()
        self.assertNotIn("private", win.message.text())
        self.player.play.assert_not_called()
        self.service.play.side_effect = None
        self.player.play.side_effect = lambda *_: self.player.error.emit("启动失败")
        win.action.click()
        self.wait_for()
        self.assertEqual(win.message.text(), "启动失败")
        self.assertFalse(win.bar.isVisible())
        self.assertFalse(win.history.items)

    def test_switching_source_dismisses_previous_transfer_retry(self):
        win = self.window
        self.search_series()
        self.wait_for()
        self.service.play.side_effect = LoginRequired("请重新登录")
        win.detail.watch.click()
        self.wait_for()
        self.assertEqual(self.service.play.call_args.args[0], SOURCES[0]["ticket"])
        self.assertTrue(win.action.isVisible())
        win.detail.sources.setCurrentRow(1)
        self.assertFalse(win.banner.isVisible())
        self.assertIsNone(win._action)
        self.service.play.assert_called_once()
        self.service.play.side_effect = None
        win.detail.watch.click()
        self.wait_for()
        self.assertEqual(self.service.play.call_args.args[0], SOURCES[1]["ticket"])
        self.player.play.assert_called_once()

    def test_bad_history_entries_are_ignored(self):
        path = self.window.history.path
        path.write_text(json.dumps([None, {}, dict(MOVIE, position=float("nan")),
                                    dict(MOVIE, id="https://example.org"), MOVIE]))
        recent = History(self.directory)
        self.assertEqual([row["id"] for row in recent.items], [MOVIE["id"]])
