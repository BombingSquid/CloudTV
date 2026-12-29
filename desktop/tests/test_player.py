"""Exercise real embedded playback under a display or xvfb-run. The generated audio is silent."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from cloudtv.player import VideoPlayer, configure_opengl
from cloudtv.subtitles import Subtitles


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required for the test clip")
@unittest.skipIf(sys.platform == "linux" and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
                 "run with xvfb-run for a real OpenGL context")
class PlayerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not QApplication.instance():
            configure_opengl()
        cls.app = QApplication.instance() or QApplication(["CloudTV"])
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name).resolve()
        cls.clip = cls.root / "测试 片段.mkv"
        cls.sub = cls.root / "中文字幕.srt"
        cls.sub.write_text("1\n00:00:00,000 --> 00:00:07,900\n测试字幕\n", encoding="utf8")
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:size=320x180:rate=15",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-i", str(cls.sub),
            "-map", "0:v", "-map", "1:a", "-map", "1:a", "-map", "2:s", "-map", "2:s",
            "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=chi",
            "-metadata:s:s:0", "language=chi", "-metadata:s:s:1", "language=eng",
            "-t", "8", "-c:a", "aac", "-c:v", "mpeg4", "-c:s", "srt", str(cls.clip),
        ], check=True, timeout=15)

    def setUp(self):
        self.video = VideoPlayer()
        self.video.subtitles = Subtitles(self.root)
        self.addCleanup(self.video.subtitles.close)
        self.addCleanup(self.video.close)
        self.events = []
        self.state = {}
        self.video.event.connect(self.events.append)
        self.video.event.connect(self.state.update)
        self.video.resize(480, 270)
        self.video.show()
        self.app.processEvents()

    def wait_for(self, predicate, timeout=6):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(15)
        self.assertTrue(predicate(), self.events[-3:])

    def control(self, action, **params):
        return self.video.dispatch("play.control", dict(action=action, session=self.session, **params))

    def test_picture_tracks_controls_and_session_replacement(self):
        options = dict(volume=47, muted=True, speed=1.25, subtitleLanguage="dual", audioLanguage="zh",
                       hw=False, gain=2, nightMode=True, mix="stereo", buffer="medium", cache="512")
        result = self.video.open(str(self.clip), {"start": 1.2, "options": options})
        self.session = result["session"]
        self.wait_for(lambda: self.state.get("position", 0) >= 1.1)
        self.assertEqual(self.events[0]["event"], "ready")
        self.assertEqual(self.state["aid"], 2)
        self.assertEqual(self.state["sid"], 1)
        self.assertTrue(self.state["muted"])
        self.assertEqual(self.state["volume"], 47)
        self.assertEqual(self.state["speed"], 1.25)
        core = self.video._player
        self.assertEqual(core["cache-secs"], 60)
        self.assertEqual(core["demuxer-max-bytes"], 512 * 1024**2)
        self.assertEqual(core.secondary_sid, 2)
        self.assertIn("acompressor", core.af[0]["params"]["graph"])
        # A working timeline alone does not prove that the widget displays video.
        self.wait_for(lambda: self.video.grabFramebuffer().pixelColor(30, 50).red() > 220)
        self.control("pause", paused=True)
        self.assertTrue(core.pause)
        self.control("audio", id=1)
        self.control("subtitle", id="no")
        self.assertEqual(self.state["aid"], 1)
        self.assertEqual(self.state["sid"], "no")
        self.assertFalse(core.secondary_sid)
        self.control("volume", volume=60)
        self.control("speed", speed=1.5)
        self.control("option", key="aspect", value="4:3")
        self.control("option", key="audioDelay", value=.075)
        self.assertEqual(core.volume, 60)
        self.assertEqual(core.speed, 1.5)
        self.assertAlmostEqual(core.video_aspect_override, 4 / 3)
        self.assertAlmostEqual(core.audio_delay, .075)
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
            self.assertFalse(self.control("chooseSubtitle"))
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.sub), "")):
            self.assertTrue(self.control("chooseSubtitle"))
        ticket = self.state["subtitleTicket"]
        self.assertTrue(ticket)
        self.assertTrue(any(t["external"] and t["selected"] for t in self.state["tracks"]))
        self.control("option", key="subDelay", value=.25)
        self.control("seek", position=4.2)
        self.wait_for(lambda: abs(self.state["position"] - 4.2) < .1)
        self.wait_for(lambda: "测试字幕" in (core.sub_text or ""))
        self.assertAlmostEqual(self.state["subtitleDelay"], .25)
        self.control("subtitle", id=2)
        self.assertEqual(self.state["subtitleTicket"], "")
        self.control("loadSubtitle", ticket=ticket)
        self.assertEqual(self.state["subtitleTicket"], ticket)
        with self.assertRaises(ValueError):
            self.control("loadSubtitle", path=str(self.sub))
        with self.assertRaises(ValueError):
            self.control("option", key="script", value="unknown")
        with self.assertRaises(ValueError):
            self.control("seek", position=float("nan"))
        new = self.video.open(str(self.clip), {"start": 7, "options": {"muted": True, "cache": "0"}})
        self.assertFalse(self.video._player["cache"])
        self.assertNotEqual(self.session, new["session"])
        self.assertFalse(self.control("stop"))  # delayed command for the old session
        self.wait_for(lambda: self.state.get("event") == "ended")
        self.assertEqual(self.state["session"], new["session"])
        self.assertEqual([e["event"] for e in self.events if e["event"] != "state"],
                         ["ready", "closed", "ready", "ended"])
        self.assertNotIn(str(self.root), str(self.events))
        self.assertIsNone(self.video._player)
        self.assertIsNone(self.video._renderer)

    def test_rejects_untrusted_sources_and_reports_decoder_failure(self):
        for url, params in [
            ("https://other.invalid/private", {}),
            ("http://127.0.0.1:1234/unsupported", {}),
            ("https://other.invalid/video?api_key=private",
             {"source": {"ticket": "svc_test"}, "external": True, "externalPlayer": "mpv"}),
        ]:
            with self.assertRaises(ValueError) as caught:
                self.video.open(url, params)
            self.assertNotIn("private", str(caught.exception))
        broken = self.root / "私有路径.mp4"
        broken.write_bytes(b"")
        self.video.open(str(broken), {"options": {"muted": True}})
        self.wait_for(lambda: self.state.get("event") == "error")
        self.assertNotIn("私有路径", str(self.events))
        self.assertIsNone(self.video._player)

    @unittest.skipUnless(shutil.which("mpv"), "external mpv not installed")
    def test_external_stream_ticket_is_not_in_argv_and_releases_session(self):
        requested = Event()
        content = self.clip.read_bytes()

        class Stream(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/tvcloud/opaque/stream":
                    self.send_error(404)
                    return
                requested.set()
                self.send_response(200)
                self.send_header("Content-Type", "video/x-matroska")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Stream) as server:
            Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/tvcloud/opaque/stream"
                result = self.video.open(url, {"external": True, "externalPlayer": "mpv"})
                self.assertTrue(result["external"])
                self.assertNotIn("opaque", str(self.video._external.arguments()))
                self.wait_for(requested.is_set)
                self.video._external.terminate()
                self.wait_for(lambda: self.state.get("event") == "closed")
                self.assertEqual(result["session"], self.state["session"])
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
