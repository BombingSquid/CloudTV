"""Offline tests of the desktop CLI, shared engine and loopback HTTP proxy."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, ProxyHandler, build_opener

from PySide6.QtNetwork import QNetworkCookie

from cloudtv_macos.bridge import QuarkSession
from cloudtv_macos.service import LoginRequired, MediaService, ServiceError, cloud, engine, search, tmdb_catalog


API = "https://drive-pc.quark.cn/1/clouddrive/file/sort"
MEDIA = {"type": "series", "id": "tmdb:17", "name": "剧集示例", "releaseInfo": "2025–",
         "poster": "https://image.tmdb.org/t/p/original/example.jpg"}


def account():
    return QuarkSession(QNetworkCookie.parseCookies(
        b"fixture=private-value; Domain=.quark.cn; Path=/; Secure; HttpOnly"))


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.cli = self.path / "pansou-cli"
        self.service = MediaService(self.path, self.cli)
        self.addCleanup(self.service.close)
        self.addCleanup(lambda: engine.RECORD_POOL.submit(lambda: None).result(timeout=2))
        for cache in (engine.VERSIONS, search.PAGE_CACHE, search.SHARE_CACHE, search.TOKEN_CACHE, search.SEARCH_CACHE):
            cache.clear()

    def write_cli(self, body):
        self.cli.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        self.cli.chmod(0o700)

    def test_catalog_search_and_episode_selection(self):
        with patch.object(tmdb_catalog, "discover_page", return_value={"items": [
                MEDIA, {}, None, dict(MEDIA, id="bad/url")]}) as page:
            row, = self.service.discover("series")
            page.assert_called_once_with("tmdb.trending", "tv")
            self.assertEqual((row["year"], row["poster"]), ("2025", "https://image.tmdb.org/t/p/w342/example.jpg"))
        with patch.object(search, "request", return_value={"metas": [dict(MEDIA, poster="file:///example")]}) as http:
            cards = self.service.search("中 / 文")
            self.assertEqual([r["type"] for r in cards], ["movie", "series"])
            self.assertTrue(all(r["poster"] == "" for r in cards))
            self.assertTrue(all("%20%2F%20" in call.args[0] for call in http.call_args_list))
        with patch.object(engine, "metadata", return_value=dict(MEDIA, videos=[
                {"season": 2, "episode": 1, "title": "新篇"},
                {"season": 1, "number": 2}, {"season": 1, "episode": 2, "name": "第二集"},
                {"season": 1, "episode": -1}, {"season": True, "episode": 1}])):
            info = self.service.details("series", MEDIA["id"])
            self.assertEqual(info["videos"], [{"season": 1, "episode": 2, "title": "第二集"},
                                              {"season": 2, "episode": 1, "title": "新篇"}])
        with patch.object(search, "request", side_effect=OSError("private upstream URL")):
            with self.assertRaises(ServiceError) as error:
                self.service.search("示例")
            self.assertNotIn("private", str(error.exception))

    def test_session_scope_rotation_and_logout(self):
        bridge = self.service._bridge
        session = account()
        for url in ("http://pan.quark.cn/", "https://quark.cn.example/", "https://foreign.example/",
                    "https://pan.quark.cn:8443/", "https://name@pan.quark.cn/"):
            self.assertFalse(session.header(url))
        session.update(API, "sub=test; Path=/1/; Secure")
        self.assertIn("sub=test", session.header(API))
        self.assertNotIn("sub=test", session.header("https://pan.quark.cn/1/"))
        self.service.connect(session)
        self.assertTrue(self.service.connected())
        self.assertIn("private-value", bridge.quarkCookie(API))
        self.service.logout()
        self.assertFalse(self.service.connected())
        replacement = account()
        self.service.connect(replacement)
        bridge.updateQuarkCookie(API, "late=test; Domain=.quark.cn; Path=/; Secure")
        self.assertFalse(session.header(API))
        self.assertNotIn("late", replacement.header(API))

    def test_search_cancellation_stops_process_and_allows_retry(self):
        cancel = threading.Event()
        with self.assertRaisesRegex(ServiceError, "PanSou"):
            self.service.sources(MEDIA, 1, 1, cancel)
        self.write_cli('touch started\nexec sleep 30\n')
        with patch.object(engine, "metadata", return_value=MEDIA), ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.service.sources, MEDIA, 1, 1, cancel)
            started = self.path / "pansou" / "started"
            deadline = time.monotonic() + 2
            while not started.exists() and not job.done() and time.monotonic() < deadline:
                time.sleep(.01)
            cancel.set()
            with self.assertRaises(CancelledError):
                job.result(timeout=2)
            self.assertTrue(started.exists())
            self.assertFalse(self.service._bridge._children)
            self.write_cli('echo \'{"complete": true, "merged_by_type": {"quark": []}}\'\n')
            self.assertEqual(self.service.sources(MEDIA, 1, 1, threading.Event()), [])

    def test_only_selected_file_transferred_and_served_on_loopback(self):
        snapshot = {"complete": True, "merged_by_type": {
            "quark": [{"url": "https://pan.quark.cn/s/fixture?pwd=x789", "note": "剧集示例 S01"}],
            "aliyun": [{"url": "https://www.alipan.com/s/ignore"}]}}
        self.write_cli('test "$1" = search && test "$2" = "$PWD" && test "$3" = 剧集示例 || exit 1\n'
                       f"echo '{json.dumps(snapshot, ensure_ascii=False)}'\n")
        selected = "剧集示例.S01E02.1080p.mkv"

        def public(url, *args, **kwargs):
            self.assertEqual(urlsplit(url).hostname, "drive.quark.cn")
            if "/token?" in url:
                self.assertEqual(args[0]["passcode"], "x789")
                return {"data": {"stoken": "public-token"}}
            return {"data": {"list": [{"fid": str(i), "file_name": f"剧集示例.S01E0{i}.1080p.mkv",
                                         "size": 20_000_000} for i in (1, 2)]}}

        copies, cancel = [], threading.Event()

        def private(url, body, headers, quark=False):
            self.assertTrue(quark)
            self.assertIn("fixture=private-value", headers["Cookie"])
            path = urlsplit(url).path.split("/clouddrive/")[1]
            if path == "file/sort":
                data = {"list": []}
            elif path == "file":
                data = {"fid": "new-folder"}
            elif path == "share/sharepage/token":
                data = {"stoken": "private-token"}
            elif path == "share/sharepage/detail":
                cancel.set()
                data = {"list": [{"fid": "2", "share_fid_token": "share-key"}]}
            elif path == "share/sharepage/save":
                copies.append(body["fid_list"])
                data = {"save_as_top_fids": ["selected"]}
            elif path == "file/download":
                self.assertEqual(body["fids"], ["selected"])
                data = [{"download_url": "https://media.quark.cn/video?signature=temporary"}]
            else:
                self.fail("Unexpected provider operation")
            return {"code": 0, "data": data}

        with (patch.object(engine, "metadata", return_value=MEDIA), patch.object(search, "request", side_effect=public),
              patch.object(cloud, "authenticated", side_effect=private) as auth,
              patch.object(engine, "start_cleanup") as cleanup):
            row, = self.service.sources(MEDIA, 1, 2, threading.Event())
            self.assertEqual(row["name"], selected)
            self.assertRegex(row["id"], r"^[a-f0-9]{24}$")
            self.assertNotIn("x789", str(row))
            with self.assertRaises(LoginRequired):
                self.service.play(row["ticket"])
            auth.assert_not_called()
            session = account()
            self.assertTrue(self.service.verify(session))
            self.assertFalse(self.service.connected())
            self.service.connect(session)
            with self.assertRaises(CancelledError):
                self.service.play(row["ticket"], cancel)
            self.assertFalse(copies)
            target = self.service.play(row["ticket"])
            self.assertEqual(copies, [["2"]])
            self.assertRegex(target, r"^http://127\.0\.0\.1:\d+/tvcloud/[\w-]+/stream$")
            reply = BytesIO(b"BC")
            reply.status = 206
            reply.headers = {"Content-Type": "video/mp4", "Content-Range": "bytes 1-2/4", "Content-Length": "2"}
            opener = build_opener(ProxyHandler({}))
            with patch.object(engine, "request_media", return_value=reply) as fetch:
                with opener.open(Request(target, headers={"Range": "bytes=1-2"}), timeout=2) as response:
                    self.assertEqual((response.status, response.read()), (206, b"BC"))
                    self.assertNotIn("Cookie", response.headers)
                self.assertEqual(fetch.call_args.args[1]["Range"], "bytes=1-2")
            cleanup.assert_not_called()
            self.service.logout()
            with self.assertRaises(HTTPError) as error:
                opener.open(target, timeout=2)
            self.assertEqual(error.exception.code, 404)
            error.exception.close()
            engine.RECORD_POOL.submit(lambda: None).result(timeout=2)
            data = (self.path / "cloud-v2.db").read_bytes()
            for value in (b"x789", b"private-value", b"private-token", b"share-key", b"signature=temporary"):
                self.assertNotIn(value, data)

    def test_existing_cloud_copy_is_not_automatically_removed_on_mac(self):
        with engine.database() as db:
            db.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,0)", ("v", "quark", "f", "p", "name", 12))
        with patch.object(engine, "start_cleanup") as cleanup:
            self.service.close()
            self.addCleanup(MediaService(self.path, self.cli).close)
            cleanup.assert_not_called()
            engine.init(str(self.path), None)
            cleanup.assert_called_once()

    def test_expired_login_is_reported_without_credentials(self):
        self.service.connect(account())
        engine.TICKETS["test"] = (time.monotonic(), {"provider": "quark"})
        with patch.object(engine, "mint", side_effect=cloud.SessionExpired("private-value")):
            with self.assertRaises(LoginRequired) as error:
                self.service.play("test")
        self.assertNotIn("private-value", str(error.exception))
        self.assertFalse(self.service.connected())

    def test_transfer_errors_suggest_specific_actions(self):
        self.service.connect(account())
        engine.TICKETS["test"] = (time.monotonic(), {"provider": "quark"})
        for failure, text in ((cloud.TransferPending, "尚未完成转存"), (cloud.ShareUnavailable, "分享已失效"),
                              (TimeoutError, "网络")):
            with self.subTest(failure=failure), patch.object(engine, "mint", side_effect=failure("secret")):
                with self.assertRaisesRegex(ServiceError, text) as error:
                    self.service.play("test")
                self.assertNotIn("secret", str(error.exception))

    def test_late_transfer_does_not_leave_a_proxy_after_close(self):
        self.service.connect(account())
        engine.TICKETS["test"] = (time.monotonic(), {"provider": "quark"})
        started, finish = threading.Event(), threading.Event()

        def delayed(*_):
            started.set()
            self.assertTrue(finish.wait(3))
            return "selected"

        with (patch.object(engine, "resolve_drive_file", side_effect=delayed),
              patch.object(cloud, "playback", return_value=("https://media.quark.cn/video", {})),
              ThreadPoolExecutor(1) as pool):
            play = pool.submit(self.service.play, "test")
            self.assertTrue(started.wait(1))
            self.service.close()
            finish.set()
            with self.assertRaises(CancelledError):
                play.result(timeout=2)
        self.assertIsNone(engine.SERVER)
        self.assertFalse(engine.ACTIVE or engine.TICKETS or engine.LINKS)
