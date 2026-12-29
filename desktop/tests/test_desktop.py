"""Exercise the bundled UI, WebChannel, profile store and final composited picture."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from cloudtv import VERSION, catalog, plugins
from cloudtv.player import configure_opengl
from cloudtv.state import State
from cloudtv.window import Window


def offline(method, params, cancel):
    # Only replace the public catalog. The application must never need a fixture file.
    if method == "catalog.seed":
        return {"collections": []}
    card = {"id": "s_tmdb_71", "name": "本机剧集", "type": "series", "tv": True,
            "key": "tmdb:71", "seasons": {"1": [{"episode": 1, "name": "第一集"}]}}
    return card if method == "catalog.details" else {"items": [card], "next": ""}


@unittest.skipIf(sys.platform == "linux" and not os.getenv("DISPLAY"), "requires a real display or Xvfb")
class DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not QApplication.instance():
            configure_opengl()
        cls.app = QApplication.instance() or QApplication(["CloudTV"])
        cls.app.setQuitOnLastWindowClosed(False)
        plugins.register_sandbox(cls.app)

    def wait(self, condition, timeout=7):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            QTest.qWait(35)
            if condition():
                return
        self.fail("Desktop timed out waiting for " + str(condition))

    def js(self, expr):
        replies = []
        self.window.page.runJavaScript(f"JSON.stringify({expr})", replies.append)
        self.wait(lambda: replies)
        return json.loads(replies[0]) if replies[0] else None

    def click(self, action):
        selector = json.dumps(f'[data-act="{action}"]')
        self.assertTrue(self.js(f"!!document.querySelector({selector})"), action)
        self.js(f"document.querySelector({selector}).click()")

    def setUp(self):
        replace = patch.object(catalog, "dispatch", offline)
        replace.start()
        self.addCleanup(replace.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = State(self.root)
        self.window = Window(self.state)
        self.addCleanup(self.shutdown)
        self.window.resize(1024, 640)
        self.window.show()
        self.wait(lambda: self.js("!!document.querySelector('.hero h1')"))

    def shutdown(self):
        self.window.close()
        self.wait(lambda: not self.window.isVisible())
        self.window.deleteLater()
        QTest.qWait(80)

    def key(self, key):
        QTest.keyClick(self.window.web.focusProxy(), key)
        QTest.qWait(100)

    def test_bundled_matcher_verifies_original_files(self):
        import grey_matcher
        self.assertTrue(grey_matcher.warm(), grey_matcher.status())
        self.assertEqual(grey_matcher.status()["version"], "6.13")

    def test_settings_and_local_episode_resume_without_online_search(self):
        self.click("settings")
        self.click("cfg:about")
        self.assertTrue(self.js("document.querySelector('.aboutLogo p').textContent").endswith(" · " + VERSION))
        self.click("cfg:content")
        self.wait(lambda: self.js("!!document.querySelector('[data-act=\"svc:open:plugins\"]')"))
        self.click("svc:open:plugins")
        self.assertIn("插件", self.js("overlay.innerText"))
        self.key(Qt.Key.Key_Escape)
        self.click("cfg:drives")
        self.click("src:default")
        self.click("src:set:aliyun")
        self.wait(lambda: self.state.prefs.get("drive") == "aliyun")
        self.wait(lambda: self.js("!modal && !$('[data-act=\"src:only\"]').disabled"))
        self.click("src:only")
        self.wait(lambda: self.state.prefs.get("only"))
        self.click("cfg:integrations")
        self.click("meta:language")
        self.assertIn("日本語", self.js("overlay.innerText"))
        self.key(Qt.Key.Key_Escape)
        self.click("cfg:advanced")
        self.click("diag:report")
        self.wait(lambda: self.js("!!document.querySelector('.report')"))
        self.assertNotIn(str(self.root), self.js("document.querySelector('.report').value"))
        self.key(Qt.Key.Key_Escape)
        self.click("home")
        # Offline only. The player and network boundary are separately tested with real media.
        selected = self.js("""(()=>{
          const m=byId.s_tmdb_71
          dlState.items=[1,2].map(e=>({media:m,season:1,episode:e,status:'done',available:true,uid:'test'+e}))
          let request
          startPlayback=args=>request=args
          srcSearch=()=>{throw Error('must not look up a network version')}
          prefs.positions[m.id+':1:1']={position:20,duration:90,download:'test1'}
          runTitle(m.id,1,1,true,true)
          const rows=pvNumbers({m,source:request.source},1)
          return [request.source.provider,request.source.ticket,rows]
        })()""")
        self.assertEqual(selected, ["local", "test1", [1, 2]])

    def test_navigation_bindings_and_private_profiles(self):
        self.click("detail:s_tmdb_71")
        self.wait(lambda: self.js("!!document.querySelector('.episodes .tile')"))
        self.click("like:s_tmdb_71")
        self.click("library")
        self.assertTrue(self.js("main.innerText.includes('本机剧集')"))
        self.click("settings")
        self.click("cfg:keys")
        self.assertEqual(self.js("commands.length"), 22)
        self.assertFalse(self.js("!!document.querySelector('#rail [data-act*=keys]')"))
        self.click("kb:edit:pause")
        self.key(Qt.Key.Key_M)
        self.assertTrue(self.js("!!document.querySelector('[data-act=\"kb:save\"]').disabled"))
        self.key(Qt.Key.Key_B)
        self.click("kb:save")
        self.wait(lambda: self.state.prefs.get("bindings") == {"pause": "B"})
        self.click("cfg:profiles")
        self.click("user:create")
        self.js("($('#userName').value='第二个资料',$('#userForm').requestSubmit())")
        self.wait(lambda: len(self.state.data["profiles"]) == 2)
        self.click("profile")
        self.click("user:switch:" + self.state.data["profiles"][1]["id"])
        self.wait(lambda: self.js("document.querySelector('#heroSlot')&&document.querySelector('.top .avatar')?.title") == "第二个资料")
        self.assertEqual(self.js("[prefs.likes,prefs.bindings]"), [[], {}])
        self.click("profile")
        self.click("user:switch:main")
        self.wait(lambda: self.js("document.querySelector('#heroSlot')&&document.querySelector('.top .avatar')?.title") == "本地用户")
        self.assertEqual(self.js("[prefs.likes,prefs.bindings]"), [["s_tmdb_71"], {"pause": "B"}])
        key = self.state.data["profiles"][1]["id"]
        folder = self.root / "profiles" / key
        (folder / "example.mp4").write_bytes(b"do not remove")
        (folder / "quark.vault").write_bytes(b"temporary")
        self.click("settings")
        self.click("user:manage:" + key)
        self.click("user:delete:" + key)
        self.click("user:remove:" + key)
        self.wait(lambda: len(self.state.data["profiles"]) == 1)
        self.assertFalse((folder / "quark.vault").exists())
        self.assertEqual((folder / "example.mp4").read_bytes(), b"do not remove")

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg to generate a silent clip")
    def test_actual_video_is_visible_under_web_controls_and_resumes(self):
        clip = self.root / "本地测试.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x180:r=15:d=40",
                        "-c:v", "mpeg4", str(clip)], check=True, timeout=12)
        self.click("downloads")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(clip), "")):
            self.click("dl:open")
            self.wait(lambda: self.js("playing?.pos>1"))
        # A positive decoder timestamp alone does not prove Qt removed the opaque loading page.
        def visible():
            pic = self.app.primaryScreen().grabWindow(self.window.winId()).toImage()
            color = pic.pixelColor(pic.width() // 2, pic.height() // 2)
            return color.red() > 190 and color.blue() < 40 and color.green() < 40
        self.wait(visible)
        self.key(Qt.Key.Key_Space)
        self.wait(lambda: self.js("playing?.paused"))
        self.key(Qt.Key.Key_Right)
        self.wait(lambda: self.js("playing?.pos>=10"))
        self.key(Qt.Key.Key_Escape)
        self.wait(lambda: self.state.prefs.get("activity"))
        item, _, _, _, position, _ = self.state.prefs["activity"][0]
        self.assertNotIn(str(clip), self.state.path.read_text(encoding="utf-8"))
        self.click("home")
        self.click("resume:" + item)
        self.wait(lambda: self.js("playing?.pos") and self.js("playing.pos") >= position - 1)
        self.wait(visible)
        self.key(Qt.Key.Key_Escape)

