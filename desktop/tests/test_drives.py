"""Offline checks of the desktop drive boundary using provider-shaped test data."""
import base64
from concurrent.futures import CancelledError, ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.request import build_opener, ProxyHandler, Request

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage
from PySide6.QtNetwork import QNetworkCookie

from cloudtv.drives import Drives, LoginRequired, ServiceError, cloud, engine, search
from cloudtv_macos.bridge import AliSession, DesktopVault, QuarkSession, VaultError


MOVIE = {"media": {"key": "tmdb:18", "type": "movie"}, "season": 1, "episode": 1}
SHOW = {"media": {"key": "tt123", "type": "series"}, "season": 1, "episode": 2}
SHARE = {"url": "分享 https://pan.quark.cn/s/example 提取码：x789", **SHOW}
ORIGINAL = {"scope": "original", "consent": True}


def login():
    return QuarkSession(QNetworkCookie.parseCookies(
        b"fixture=private-value; Domain=.quark.cn; Path=/; Secure; HttpOnly"))


def sample_image():
    image = QImage(128, 128, QImage.Format.Format_RGB32)
    image.fill(0xFF000000)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise AssertionError("Qt PNG writer not available")
    return "data:image/png;base64," + base64.b64encode(bytes(buffer.data())).decode("ascii")


class DriveTests(unittest.TestCase):
    def setUp(self):
        # No real OS accounts, credential stores, cloud services or search CLI.
        self.enterContext(patch("cloudtv_macos.bridge.sys", SimpleNamespace(platform="linux")))
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder)
        self.drive = Drives(self.path, Path(sys.executable))
        self.addCleanup(self.drive.close)
        self.cancel = Event()

    def call(self, method, **params):
        return self.drive.dispatch("drive." + method, params, self.cancel)

    def reopen(self, path=None):
        self.drive.close()
        self.drive = Drives(path or self.path, Path(sys.executable))
        self.addCleanup(self.drive.close)

    def replace_module(self, name, module):
        # Restore only this import, leaving lazily loaded native Qt and
        # cryptography modules intact for the rest of the test process.
        if name in sys.modules:
            self.addCleanup(sys.modules.__setitem__, name, sys.modules[name])
        else:
            self.addCleanup(sys.modules.pop, name, None)
        sys.modules[name] = module

    def test_search_scope_and_episode_mapping(self):
        with patch.object(engine, "streams", return_value="[]") as streams:
            self.assertEqual(self.call("sources", provider="aliyun", **MOVIE), [])
            self.assertEqual(streams.call_args.args, ("all", "movie", "tmdb:18", -1, -1, 0))
            self.assertEqual(streams.call_args.kwargs["only_provider"], "aliyun")
            self.call("sources", provider="all", refresh=True, **SHOW)
            self.assertEqual(streams.call_args.args, ("all", "series", "tt123", 1, 2, 1))
            self.assertIsNone(streams.call_args.kwargs["only_provider"])
            with self.assertRaises(ServiceError):
                self.call("sources", **{**SHOW, "episode": True})
            with self.assertRaises(ServiceError):
                self.call("sources", provider="other", **MOVIE)
            self.assertEqual(streams.call_count, 2)

    def test_ali_only_search_uses_matching_episode_without_connecting_or_copying(self):
        metadata = {"type": "series", "id": "tmdb:17", "name": "剧集示例", "releaseInfo": "2025"}
        catalog = {"complete": True, "merged_by_type": {
            "quark": [{"url": "https://pan.quark.cn/s/ignored", "note": "剧集示例 S01"}],
            "aliyun": [{"url": "https://www.alipan.com/s/fixture?pwd=x789", "note": "剧集示例 S01"}]}}

        def public(url, data, headers, **kwargs):
            self.assertTrue(url.startswith("https://api.alipan.com/"))
            self.assertNotIn("Authorization", headers)
            if url.endswith("get_share_token"):
                self.assertEqual(data["share_pwd"], "x789")
                return {"share_token": "private-share-token"}
            return {"items": [{"file_id": str(i), "name": f"剧集示例.S01E0{i}.1080p.mkv",
                               "size": 20_000_000} for i in (1, 2)]}

        with (patch.object(engine, "metadata", return_value=metadata),
              patch.object(self.drive._bridge, "_query", return_value=json.dumps(catalog)),
              patch.object(cloud, "authenticated") as auth, patch.object(cloud, "transfer") as transfer,
              patch.object(search, "request", side_effect=public)):
            row, = self.call("sources", media={"type": "series", "key": "tmdb:17"},
                             season=1, episode=2, provider="aliyun")
            self.assertEqual(row["name"], "剧集示例.S01E02.1080p.mkv")
            self.assertEqual(row["provider"], "aliyun")
            self.assertTrue(row["requiresTransfer"])
            self.assertNotIn("x789", str(row))
            self.assertNotIn("private-share-token", str(row))
            auth.assert_not_called()
            transfer.assert_not_called()

    def test_manual_share_selection_resume_history_and_independent_proxies(self):
        def public(url, *args, **kwargs):
            if "/token?" in url:
                self.assertEqual(args[0], {"pwd_id": "example", "passcode": "x789"})
                return {"data": {"stoken": "temporary"}}
            return {"data": {"list": [{"fid": str(i), "size": 12_000_000,
                                        "share_fid_token": "ephemeral",
                                        "file_name": f"剧集示例 S01E0{i} 1080p.mp4"} for i in (1, 2)]}}

        self.enterContext(patch.object(search, "request", side_effect=public))
        transfer = self.enterContext(patch.object(cloud, "transfer", return_value=("copy", "folder", False)))
        self.enterContext(patch.object(cloud, "playback", return_value=(
            "https://media.quark.cn/example?signature=hidden", {"Cookie": "private-value"})))
        rows = self.call("share", **SHARE)
        self.assertEqual(len(rows), 2)
        self.assertNotIn("x789", str(rows))
        self.assertNotIn("ephemeral", str(rows))
        selected = rows[1]
        self.assertTrue(selected["requiresTransfer"])
        self.assertFalse(selected["owned"] or selected["wasLastWatched"])
        self.assertEqual(selected["provider"], "quark")
        self.assertRegex(selected["id"], r"^[0-9a-f]{24}$")
        ticket = selected["ticket"]
        self.assertTrue(self.drive.requires_transfer(ticket))
        with self.assertRaises(ServiceError):
            self.drive.requires_transfer("missing")
        with self.assertRaises(LoginRequired):
            self.drive.resolve(ticket, self.cancel)
        self.drive.service.connect(login())
        payload = self.drive.snapshot(ticket)
        self.assertNotIn("x789", payload)
        snapshot = json.loads(self.drive._bridge.vault.unseal("download", payload))
        self.assertEqual(snapshot["password"], "x789")
        for key in ("media", "file_token", "cookie", "url", "ticket"):
            self.assertNotIn(key, snapshot)
        with self.assertRaises(ServiceError):
            self.drive.restore("damaged", self.cancel)
        transfer.assert_not_called()
        private = self.drive.resolve(ticket, self.cancel, remember=False)
        player = self.drive.resolve(ticket, self.cancel)
        download = self.drive.restore(payload, self.cancel)
        self.assertNotEqual(player, download)
        self.assertEqual([call.args[0]["file_id"] for call in transfer.call_args_list], ["2", "2", "2"])
        self.assertNotIn("media", transfer.call_args_list[0].args[0])
        self.assertEqual(transfer.call_args_list[1].args[0]["media"], "series/tt123/1/2")
        self.assertEqual(engine.provider_for_playback(player), "quark")
        self.assertEqual(engine.provider_for_playback(download), "quark")
        opener = build_opener(ProxyHandler({}))
        for local, watched in ((private, False), (download, False), (player, True)):
            reply = BytesIO(b"BC")
            reply.status = 206
            reply.headers = {"Content-Type": "video/mp4", "Content-Range": "bytes 1-2/4", "Content-Length": "2",
                             "ETag": '"fixture"'}
            with patch.object(engine, "request_media", return_value=reply):
                with opener.open(Request(local, headers={"Range": "bytes=1-2"}), timeout=3) as response:
                    self.assertEqual((response.status, response.read()), (206, b"BC"))
                    self.assertEqual(response.headers["ETag"], '"fixture"')
                    self.assertNotIn("Cookie", response.headers)
            engine.RECORD_POOL.submit(lambda: None).result(timeout=3)
            self.assertEqual(self.call("share", **SHARE)[1]["wasLastWatched"], watched)
            if local != player:
                self.drive.release(local)
                self.assertFalse(engine.provider_for_playback(local))
                self.assertEqual(engine.provider_for_playback(player), "quark")
        self.call("logout", provider="quark")
        self.assertFalse(engine.provider_for_playback(player))
        with self.assertRaises(LoginRequired):
            self.drive.restore(payload, self.cancel)
        for value in (b"x789", b"private-value", b"ephemeral", b"signature=hidden"):
            self.assertNotIn(value, (self.path / "cloud-v2.db").read_bytes())

    def test_invalid_share_and_provider_errors_are_private(self):
        with patch.object(search, "files") as files:
            for link in ("http://pan.quark.cn/s/x", "https://pan.quark.cn.example.net/s/x",
                         "https://pan.quark.cn:444/s/x", "https://user@pan.quark.cn/s/x"):
                with self.assertRaises(ServiceError):
                    self.call("share", url=link)
            files.assert_not_called()
            files.side_effect = RuntimeError("private-value")
            with self.assertRaises(ServiceError) as failure:
                self.call("share", **SHARE)
            self.assertNotIn("private-value", str(failure.exception))

    def web_login(self, drive="fixture-drive", *, remember=False):
        session = AliSession("initial")
        with patch.object(cloud, "authenticated", side_effect=[
            {"access_token": "fixture-access", "refresh_token": "rotated", "resource_drive_id": drive},
            {"items": []},
        ]):
            self.assertTrue(self.drive.service.verify(session))
        self.assertFalse(cloud.ALI)
        self.drive.service.connect(session, remember=remember)
        self.assertEqual(session.drive, drive)
        self.assertEqual(session.refresh, "rotated")
        return session

    def grant(self):
        with patch.object(cloud, "ali_tv_request", return_value={"sid": "private-sid", "qrCodeUrl": sample_image()}):
            response = self.call("aliStart", **ORIGINAL)
        self.assertTrue(response["qr"].startswith("data:image/png;base64,"))
        self.assertNotIn("private-sid", str(response))
        self.assertTrue(0 < response["expiry"] <= 180)

    def test_original_consent_matching_account_and_owned_download(self):
        session = self.web_login()
        self.assertEqual(self.call("status"), {"quark": False, "aliyun": True, "aliTv": False})
        owned = {"provider": "aliyun", "file_id": "personal", "path": "aliyun:personal",
                 "name": "影片示例.mp4", "size": 9_000_000, "resolution": "1080p", "label": "1080p"}
        row, = self.drive.service.public_rows(engine.stream_rows("all", "movie/tmdb:18/-1/-1", [owned], {}))
        self.assertTrue(row["owned"])
        self.assertFalse(row["requiresTransfer"])
        self.assertFalse(self.drive.requires_transfer(row["ticket"]))
        with patch.object(engine, "ali_tv_qr") as qr:
            with self.assertRaises(LoginRequired):
                self.drive.resolve(row["ticket"], self.cancel)
            with self.assertRaises(ServiceError):
                self.call("aliStart", scope="original", consent=False)
            qr.assert_not_called()
        self.grant()
        self.assertFalse(session.original)
        token = {"access_token": "original-access", "refresh_token": "original-refresh"}
        with (patch.object(cloud, "authenticated", side_effect=[
            {"status": "WaitLogin"}, {"status": "ScanSuccess"}, {"status": "LoginSuccess", "authCode": "test"},
            {"resource_drive_id": session.drive}]), patch.object(cloud, "ali_tv_request", return_value=token)):
            for status in ("waiting", "scanned", "success"):
                result = self.call("aliPoll", scope="original")
                self.assertEqual(result["status"], status)
                self.assertEqual(result["aliTv"], status == "success")
                self.assertNotIn("original-refresh", str(result))
        snapshot = self.drive.snapshot(row["ticket"])
        with (patch.object(cloud, "transfer") as transfer,
              patch.object(cloud, "authenticated", return_value={"url": "https://media.alipan.com/fixture"}) as api):
            local = self.drive.resolve(row["ticket"], self.cancel)
            self.assertTrue(api.call_args.args[0].endswith("/openFile/getDownloadUrl"))
            self.assertEqual(api.call_args.args[1]["file_id"], "personal")
            transfer.assert_not_called()
        reply = BytesIO(b"ABC")
        reply.status = 206
        reply.headers = {"Content-Type": "video/mp4", "Content-Range": "bytes 0-2/3", "Content-Length": "3"}
        with patch.object(engine, "request_media", return_value=reply) as media:
            opener = build_opener(ProxyHandler({}))
            with opener.open(Request(local, headers={"Range": "bytes=0-"}), timeout=3) as response:
                self.assertEqual((response.status, response.read()), (206, b"ABC"))
                self.assertEqual(response.headers["Content-Length"], "3")
                self.assertEqual(response.headers["Content-Range"], "bytes 0-2/3")
            self.assertEqual(media.call_args.args[1]["Range"], "bytes=0-")
        self.call("logout", provider="aliyun")
        self.assertFalse(session.refresh or session.original or session.consent)
        self.assertFalse(engine.provider_for_playback(local))
        self.web_login("different")
        with self.assertRaises(ServiceError):
            self.drive.resolve(row["ticket"], self.cancel)
        with self.assertRaisesRegex(LoginRequired, "添加此任务"):
            self.drive.restore(snapshot, self.cancel)

    def test_wrong_account_and_cancelled_scan_never_enable_playback(self):
        session = self.web_login()
        self.grant()
        with (patch.object(cloud, "authenticated", side_effect=[
                {"status": "LoginSuccess", "authCode": "fixture"}, {"resource_drive_id": "other"}]),
              patch.object(cloud, "ali_tv_request", return_value={"access_token": "a", "refresh_token": "b"})):
            with self.assertRaisesRegex(ServiceError, "同一"):
                self.call("aliPoll", scope="original")
        self.assertFalse(session.original or session.consent)
        self.grant()
        started, resume = Event(), Event()

        def delayed(_):
            started.set()
            self.assertTrue(resume.wait(3))
            self.drive._bridge.saveAliTv("too-late")
            return "LoginSuccess"

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(engine, "ali_tv_poll", side_effect=delayed):
            future = pool.submit(self.call, "aliPoll", scope="original")
            self.assertTrue(started.wait(3))
            self.call("aliCancel")
            resume.set()
            with self.assertRaises(CancelledError):
                future.result(timeout=3)
        self.assertFalse(session.original or session.consent)
        self.assertFalse(self.call("status")["aliTv"])

    def test_windows_persistence_uses_current_user_protection_and_removes_login(self):
        # Emulate just the DPAPI bindings. Never inspect a host credential store.
        protected = {}

        def protect(data, description, entropy, reserved, prompt, flags):
            self.assertEqual((description, reserved, prompt, flags), ("CloudTV", None, None, 1))
            protected[b"blob", entropy] = data
            return b"blob"

        def unprotect(blob, entropy, reserved, prompt, flags):
            self.assertEqual((reserved, prompt, flags), (None, None, 1))
            return "CloudTV", protected[blob, entropy]

        self.drive.close()
        self.enterContext(patch("cloudtv_macos.bridge.sys", SimpleNamespace(platform="win32")))
        bindings = SimpleNamespace(CryptProtectData=protect, CryptUnprotectData=unprotect)
        self.replace_module("win32crypt", bindings)
        vault = self.path / "quark.vault"
        self.reopen()
        self.drive.service.connect(login())
        self.assertFalse(vault.exists())
        self.drive.service.connect(login(), remember=True)
        url = "https://drive-pc.quark.cn/1/clouddrive/"
        self.drive._bridge.quarkCookie(url)
        self.drive._bridge.updateQuarkCookie(url, "fixture=renewed; Domain=.quark.cn; Path=/; Secure; HttpOnly")
        self.assertNotIn("renewed", vault.read_text())
        self.assertNotIn("private-value", vault.read_text())
        other = self.path / "secondary"
        other.mkdir()
        (other / vault.name).write_bytes(vault.read_bytes())
        self.reopen(other)
        self.assertFalse(self.call("status")["quark"])
        self.call("logout", provider="quark")
        self.reopen()
        self.assertTrue(self.call("status")["quark"])
        self.assertEqual(self.drive._bridge.quarkCookie(url), "fixture=renewed")
        self.call("logout", provider="quark")
        self.assertFalse(vault.exists())

    def mac_store(self):
        secrets = {}

        class Store:
            def get_password(self, label, account):
                return secrets.get((label, account))

            def set_password(self, label, account, value):
                secrets[label, account] = value

        self.enterContext(patch("cloudtv_macos.bridge.sys", SimpleNamespace(platform="darwin")))
        self.replace_module("keyring.backends.macOS", SimpleNamespace(Keyring=Store))
        return Store

    def test_mac_keychain_keeps_profile_keys_separate_and_fails_closed(self):
        Store = self.mac_store()
        vault = DesktopVault(self.path)
        vault.save("Services", {"private": "sensitive-example"})
        self.assertEqual(DesktopVault(self.path).load("Services"), {"private": "sensitive-example"})
        self.assertNotIn("sensitive-example", (self.path / "Services.vault").read_text())
        sealed = vault.seal("download", "protected")
        with self.assertRaises(VaultError):
            DesktopVault(self.path / "another").unseal("download", sealed)
        with patch.object(Store, "get_password", side_effect=OSError("denied")):
            with self.assertRaises(VaultError):
                DesktopVault(self.path).save("NoAccess", {"private": "sensitive-example"})
        self.assertFalse((self.path / "NoAccess.vault").exists())

    def test_remember_ali_grant_rotation_and_logout_are_profile_local(self):
        self.mac_store()
        self.reopen()
        self.web_login()
        self.assertFalse((self.path / "aliyun.vault").exists())
        self.drive.service.connect(login(), remember=True)
        session = self.web_login(remember=True)
        device = session.device
        self.grant()

        def abandon(_sid):
            self.drive._bridge.saveAliTv("not-confirmed")
            self.call("aliCancel")
            return "LoginSuccess"

        with patch.object(engine, "ali_tv_poll", side_effect=abandon), self.assertRaises(CancelledError):
            self.call("aliPoll", scope="original")
        self.reopen()
        self.assertEqual(self.call("status"), {"quark": True, "aliyun": True, "aliTv": False})
        self.grant()
        with (patch.object(cloud, "authenticated", side_effect=[
                {"status": "LoginSuccess", "authCode": "test"},
                {"resource_drive_id": "fixture-drive", "access_token": "web-access", "refresh_token": "web"},
                {"resource_drive_id": "fixture-drive"}]),
              patch.object(cloud, "ali_tv_request", return_value={"access_token": "a", "refresh_token": "original"})):
            self.assertTrue(self.call("aliPoll", scope="original")["aliTv"])
        self.reopen()
        self.assertTrue(self.call("status")["aliTv"])
        self.assertEqual(self.drive._bridge.aliTvDevice(), device)
        with (patch.object(cloud, "authenticated", side_effect=[
                {"resource_drive_id": "fixture-drive", "access_token": "web-access", "refresh_token": "web-new"},
                {"resource_drive_id": "fixture-drive"}]),
              patch.object(cloud, "ali_tv_request", return_value={"access_token": "tv-access", "refresh_token": "tv-new"})):
            self.assertEqual(cloud.ali_tv_access(), ("tv-access", "fixture-drive"))
        saved = self.drive._bridge.vault.load("aliyun")
        self.assertEqual((saved["refresh"], saved["original"]), ("web-new", "tv-new"))
        for token in ("web-new", "tv-new", "web-access", "tv-access"):
            self.assertNotIn(token, (self.path / "aliyun.vault").read_text())
        self.assertNotIn("web-access", str(saved))
        self.assertNotIn("tv-access", str(saved))
        other = self.path / "another"
        self.reopen(other)
        self.assertFalse(any(self.call("status").values()))
        self.web_login("secondary", remember=True)
        self.call("logout", provider="aliyun")
        self.reopen()
        self.assertEqual(self.drive._bridge.aliRefresh(), "web-new")
        self.assertEqual(self.drive._bridge.aliTvRefresh(), "tv-new")
        self.call("logout", provider="aliyun")
        self.assertFalse((self.path / "aliyun.vault").exists())
        self.assertTrue(self.call("status")["quark"])
        self.drive.service.connect(login())
        self.reopen()
        self.assertFalse(any(self.call("status").values()))

    def test_protected_settings_and_protocol_transport(self):
        vault = DesktopVault(self.path)
        vault.save("Services-test", {"name": "示例"})
        self.assertEqual(vault.load("Services-test"), {"name": "示例"})
        vault.delete("Services-test")
        self.assertIsNone(vault.load("Services-test"))
        envelope = vault.seal("share", "分享示例")
        self.assertEqual(vault.unseal("share", envelope), "分享示例")
        with self.assertRaises(VaultError):
            vault.unseal("download", envelope)
        with self.assertRaises(VaultError):
            vault.save("../bad", {})
        self.assertFalse(list(self.path.glob("*.vault")))
        key, iv = "fixture-key-1234" * 2, "fixture-iv-12345"
        request = self.drive._bridge.aliTvEncrypt(key, iv, "授权测试")
        self.assertEqual(self.drive._bridge.aliTvDecrypt(key, iv.encode().hex(), request), "授权测试")
