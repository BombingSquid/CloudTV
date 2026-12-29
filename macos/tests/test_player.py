"""Exercise the real mpv IPC path with a short, silent local test video."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

if sys.platform == "linux" and not os.getenv("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from cloudtv_macos.player import Player


class PlayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QCoreApplication.instance() is None:
            QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication(["CloudTV"])

    def wait_for(self, predicate, timeout=6):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(predicate())

    def test_missing_player_and_external_urls_do_not_start_processes(self):
        for executable in (None, Path("unused")):
            player = Player(executable)
            self.addCleanup(player.close)
            errors = []
            player.error.connect(errors.append)
            self.assertEqual(player.available, executable is not None)
            player.play("https://other.invalid/private", "示例")
            self.assertEqual(len(errors), 1)
            self.assertNotIn("private", errors[0])
            self.assertIsNone(player._process)

    @unittest.skipUnless(shutil.which("mpv") and shutil.which("ffmpeg"), "mpv and ffmpeg required")
    def test_play_subtitle_seek_replace_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            clip = base / "测试 片段.mp4"
            sub = base / "双语 简体.srt"
            sub.write_text("1\n00:00:00,000 --> 00:00:07,000\n字幕示例\nExample\n", encoding="utf8")
            legacy = base / "旧编码.srt"
            legacy.write_text("1\n00:00:00,000 --> 00:00:07,000\n中文简体测试字幕\n", encoding="gb18030")
            invalid = base / "损坏.srt"
            invalid.write_text("无法识别", encoding="utf8")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=160x90:rate=10", "-f", "lavfi", "-i",
                            "anullsrc=r=48000:cl=mono", "-t", "8", "-c:a", "aac",
                            "-c:v", "mpeg4", str(clip)], check=True, timeout=15)
            launcher = base / "test-mpv"
            launcher.write_text('#!/bin/sh\nexec mpv --vo=null --ao=null "$@"\n')
            launcher.chmod(0o700)
            observed, notices = {}, []

            class Probe(Player):
                def _property(self, key, value):
                    observed[key] = value
                    super()._property(key, value)

            player = Probe(launcher)
            starts, positions, subtitles, pauses, errors, finished = [], [], [], [], [], []
            player.started.connect(lambda: starts.append(True))
            player.progress.connect(lambda pos, _: positions.append(pos))
            player.paused.connect(pauses.append)
            player.error.connect(errors.append)
            player.notice.connect(notices.append)
            player.subtitleLoaded.connect(subtitles.append)
            player.finished.connect(lambda: finished.append(True))
            try:
                player.play(str(clip), "示例 1", 1.5)
                first = player._process
                self.assertNotIn(str(clip), first.args)
                player._command("observe_property", 4, "audio-params")
                player._command("observe_property", 5, "sub-text")
                self.wait_for(lambda: positions and positions[-1] >= 1.4)
                self.wait_for(lambda: (observed.get("audio-params") or {}).get("samplerate") == 48000)
                player.pause()
                self.wait_for(lambda: pauses and pauses[-1])
                player.add_subtitle(str(sub))
                self.wait_for(lambda: subtitles == [sub.name])
                self.wait_for(lambda: "字幕示例" in (observed.get("sub-text") or ""))
                self.assertIn("Example", observed["sub-text"])
                player.add_subtitle(str(legacy))
                self.wait_for(lambda: observed.get("sub-text") == "中文简体测试字幕")
                player.add_subtitle(str(invalid))
                self.wait_for(lambda: "字幕读取失败" in notices[-1])
                self.assertEqual(subtitles, [sub.name, legacy.name])
                self.assertEqual(observed["sub-text"], "中文简体测试字幕")
                player.subtitle_delay(0.3)
                player.toggle_subtitle()
                player.seek(4)
                self.wait_for(lambda: abs(positions[-1] - 4) < .2)
                player.play(str(clip), "示例 2", 7.25)
                second = player._process
                self.wait_for(lambda: finished)
                self.assertEqual(len(starts), 2)
                self.assertEqual(len(finished), 1)
                self.assertEqual(errors, [])
            finally:
                player.close()
            self.assertIsNotNone(first.poll())
            self.assertIsNotNone(second.poll())
