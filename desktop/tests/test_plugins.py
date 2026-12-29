"""All JavaScript, repositories and HTTPS responses in these tests are local fixtures."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from cloudtv import plugins
from cloudtv.services import ServiceError, Services


REPOSITORY = "https://repository.example.invalid/nuvio"
CODE = """
module.exports.getStreams = async function (id, type, season, episode) {
    const response = await fetch('https://catalog.example.invalid/test');
    const data = await response.json();
    const title = [id, type, season, episode, data.name].join(' / ');
    return [{title, quality:'1080p', size:'1.25 GB', url:'https://media.example.invalid/movie?signature=PRIVATE'},
            {url:'file:///unsupported'}, {url:'http://example.invalid/a'}, {url:'https://127.0.0.1/b'},
            {url:'https://media.example.invalid/c',headers:{Cookie:'not-supported'}}];
};
"""


def manifest(code=CODE):
    return json.dumps({"name": "测试仓库", "version": "1", "scrapers": [
        {"name": "提供者", "id": "test", "filename": "source.js", "version": "1",
         "supportedTypes": ["movie", "series"], "sha256": hashlib.sha256(code.encode()).hexdigest()}
    ]})


class PluginTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.svc = Services(Path(directory.name))
        self.svc._vault.persistent = False
        self.addCleanup(self.svc.close)
        self.cancel = threading.Event()
        self.documents = {REPOSITORY + "/manifest.json": manifest(), REPOSITORY + "/source.js": CODE,
                          "https://catalog.example.invalid/test": '{"name":"一次请求"}'}

    def read(self, url, *args):
        return self.documents[url]

    def call(self, method, **params):
        return self.svc.dispatch("svc.plugin." + method, params, self.cancel)

    def install(self):
        with patch.object(plugins, "_read", self.read):
            preview = self.call("preview", url=REPOSITORY)
        self.assertNotIn("PRIVATE", json.dumps(preview))
        with self.assertRaises(ServiceError):
            self.call("confirm", token=preview["token"], confirmed=False)
        state = self.call("confirm", token=preview["token"], confirmed=True)["plugins"]
        self.assertFalse(state["enabled"])
        repo = state["repos"][0]
        self.assertFalse(repo["providers"][0]["enabled"])
        return repo

    def test_check_repository_and_install_do_not_execute_javascript(self):
        with patch.object(plugins, "_run") as execute:
            repo = self.install()
            self.assertFalse(self.svc._plugins.active("movie"))
            self.assertFalse(execute.called)
            self.assertEqual(self.call("remove", id=repo["id"], confirmed=True)["plugins"]["repos"], [])

    def test_reject_invalid_targets_without_connecting(self):
        for value in ("https://user:password@public.example.invalid", "https://localhost/test",
                      "file:///folder/script.js", "https://10.1.2.3/manifest.json", "http://example.invalid/"):
            with self.assertRaises(plugins.PluginError):
                plugins._url(value)
        with patch.object(plugins.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.1", 443))]), \
                patch.object(plugins.socket, "create_connection") as connect:
            with self.assertRaises(plugins.PluginError):
                plugins.validate_stream("https://media.example.invalid/file", self.cancel)
            self.assertFalse(connect.called)

    def test_reject_mismatched_checksums_and_dex_manifests(self):
        self.documents[REPOSITORY + "/source.js"] += "\n// revision"
        with patch.object(plugins, "_read", self.read):
            with self.assertRaisesRegex(ServiceError, "SHA-256"):
                self.call("preview", url=REPOSITORY)
            self.documents[REPOSITORY + "/manifest.json"] = '{"name":"外部仓库","pluginLists":[]}'
            with self.assertRaisesRegex(ServiceError, "DEX"):
                self.call("preview", url=REPOSITORY)
        self.assertEqual(self.svc._plugins.state()["repos"], [])


@unittest.skipIf(sys.platform == "linux" and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
                 "run under xvfb-run for a real WebEngine renderer")
class WebEnginePluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["CloudTV"])
        plugins.register_sandbox(cls.app)
        if plugins._SANDBOX is None:
            raise unittest.SkipTest("WebEngine sandbox disabled in this environment")

    def run_background(self, callback, interrupt=None):
        with ThreadPoolExecutor(max_workers=1) as worker:
            future = worker.submit(callback)
            deadline = time.monotonic() + 5
            while not future.done() and time.monotonic() < deadline:
                QTest.qWait(15)
                if interrupt and plugins._SANDBOX.active:
                    interrupt.set()
            QTest.qWait(100)
            self.assertTrue(future.done())
            return future.result()

    def test_webengine_worker_is_separate_and_denies_local_access(self):
        code = """
        globalThis.getStreams = async () => {
          let blocked=false;
          try {await fetch('https://127.0.0.1/')}catch{blocked=true}
          return [{blocked,environment:[typeof qt,typeof document,typeof window,typeof localStorage,typeof Worker]}]
        }
        """
        with patch.object(plugins.socket, "create_connection") as connect:
            result = self.run_background(lambda: plugins._run(code, ["11", "movie", None, None], threading.Event()))
            self.assertFalse(connect.called)
        self.assertEqual(result, [{"blocked": True, "environment": ["undefined"] * 5}])
        self.assertFalse(plugins._SANDBOX.active)

    def test_timeout_and_cancel_destroy_worker(self):
        code = "module.exports.getStreams=()=>new Promise(()=>{});"
        cancel = threading.Event()
        with self.assertRaisesRegex(plugins.PluginError, "超时"):
            self.run_background(lambda: plugins._run(code, [], cancel, timeout=0.3))
        with self.assertRaises(CancelledError):
            self.run_background(lambda: plugins._run(code, [], cancel, timeout=2), interrupt=cancel)
        self.assertFalse(plugins._SANDBOX.active)

    def test_service_to_webengine_to_ticket_and_update_disables_changed_script(self):
        fixture = PluginTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        repo = fixture.install()
        provider = repo["providers"][0]
        with self.assertRaises(ServiceError):
            fixture.call("enabled", value=True)
        fixture.call("enabled", value=True, consent=True)
        with self.assertRaises(ServiceError):
            fixture.call("provider", id=provider["id"], value=True, consent=True, sha256="stale")
        fixture.call("provider", id=provider["id"], value=True, consent=True, sha256=provider["sha256"])
        params = {"media": {"type": "series", "key": "tmdb:99"}, "season": 2, "episode": 4}
        with patch.object(plugins, "_read", fixture.read):
            rows = self.run_background(lambda: fixture.svc.dispatch("svc.sources", params, fixture.cancel))
        self.assertEqual(len(rows), 1)
        self.assertNotIn("PRIVATE", json.dumps(rows))
        row = rows[0]
        self.assertEqual((row["name"], row["size"]), ("99 / series / 2 / 4 / 一次请求", 1342177280))
        with patch.object(plugins, "_address", return_value="93.184.216.34"):
            self.assertIn("signature=PRIVATE", fixture.svc.resolve(row["ticket"], fixture.cancel))
        changed = CODE + "\n// new version"
        fixture.documents[REPOSITORY + "/source.js"] = changed
        fixture.documents[REPOSITORY + "/manifest.json"] = manifest(changed)
        with patch.object(plugins, "_read", fixture.read):
            preview = fixture.call("preview", id=repo["id"])
        self.assertTrue(preview["update"])
        self.assertTrue(fixture.svc._plugins.active("series"))
        fixture.call("confirm", token=preview["token"], confirmed=True)
        self.assertFalse(fixture.svc._plugins.active("series"))
        with self.assertRaises(ServiceError):
            fixture.svc.resolve(row["ticket"], fixture.cancel)

