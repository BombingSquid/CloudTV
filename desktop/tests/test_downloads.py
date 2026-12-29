"""Exercise the desktop queue against real loopback HTTP and isolated local files."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cloudtv.downloads import DownloadError, Downloads
from cloudtv.state import write_json


VIDEO = bytes(range(256)) * 2048 + b"end"
FRAGMENT = 160 * 1024
MEDIA = {"id": "s_tmdb_51", "key": "tmdb:51", "name": "示例剧集", "type": "series",
         "poster": "https://image.tmdb.org/t/p/w342/test.jpg", "signed": "PRIVATE_ART"}
SOURCE = {"id": "PRIVATE_SOURCE", "ticket": "PRIVATE_TICKET", "provider": "quark",
          "size": len(VIDEO), "name": "../../clip.mp4", "resolution": "1080p",
          "label": "1080P", "owned": True}


class Proxy(BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        behavior = server.behavior
        start = self.headers.get("Range", "")
        server.ranges.append(start)
        if behavior == "unauthorized":
            self.send_error(401)
            return
        if behavior == "redirect":
            self.send_response(302)
            self.send_header("Location", "/unexpected")
            self.end_headers()
            return
        payload = VIDEO if behavior != "changed" else bytes(len(VIDEO))
        if behavior == "playlist":
            payload = b"#EXTM3U\n#EXTINF:4.0\nfake.ts"
        ranged = bool(start and behavior not in ("ignore", "close-delimited"))
        first = int(start[6:-1]) if ranged else 0
        self.send_response(206 if ranged else 200)
        if ranged:
            begin = first if behavior != "wrong-range" else first + 1
            self.send_header("Content-Range", f"bytes {begin}-{len(payload)-1}/{len(payload)}")
        self.send_header("Content-Type", "video/mp4")
        if behavior not in ("close-delimited", "range-only"):
            self.send_header("Content-Length", str(len(payload) - first))
        self.send_header("ETag", '"NEW"' if behavior == "etag" else '"PRIVATE_ETAG"')
        self.end_headers()
        if behavior in ("short", "hold"):
            self.wfile.write(payload[first:FRAGMENT])
            self.wfile.flush()
            if behavior == "hold":
                server.resume.wait(5)
            return
        self.wfile.write(payload[first:])

    def log_message(self, *args):
        pass


class Adapter:
    def __init__(self, url):
        self.url = url
        self.releases = []
        self.snapshots = []
        self.expired = False

    def snapshot(self, ticket):
        self.snapshots.append(ticket)
        return "encrypted-state"

    def restore(self, snapshot, cancel):
        if self.expired:
            raise RuntimeError("PRIVATE_URL?token=SECRET")
        return self.url

    def release(self, url):
        self.releases.append(url)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.dest = self.root / "video"
        self.dest.mkdir()
        self.data = self.root / "state"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        self.server.behavior = "normal"
        self.server.ranges = []
        self.server.resume = threading.Event()
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.resume.set)
        url = "http://127.0.0.1:%s/private?token=PRIVATE_URL" % self.server.server_port
        self.drive = Adapter(url)
        self.p2p = Adapter(url)
        self.start_service()
        self.call("setFolder", folder=str(self.dest))

    def start_service(self):
        self.service = Downloads(self.data, self.drive, self.p2p)
        self.addCleanup(self.service.close)

    def call(self, method, **params):
        return self.service.dispatch("dl." + method, {"profileId": "main", **params}, threading.Event())

    def prepare(self, **source):
        return self.call("prepare", source={**SOURCE, **source}, media=MEDIA, episode=2, season=3)

    def enqueue(self, **source):
        return self.call("start", token=self.prepare(**source)["token"])["uid"]

    def wait(self, uid, status, *, minimum=0):
        deadline = time.monotonic() + 5
        while True:
            item = next(j for j in self.call("list")["items"] if j["uid"] == uid)
            if item["status"] == status and item["written"] >= minimum:
                return item
            if time.monotonic() >= deadline:
                self.fail(f"Expected {status}, got {item}")
            time.sleep(0.01)

    def test_finished_survives_restart_and_keeps_source_private(self):
        uid = self.enqueue()
        result = self.wait(uid, "done")
        self.assertTrue(result["available"])
        path = Path(self.service.resolve(uid, threading.Event()))
        self.assertEqual(self.dest / "CloudTV", path.parent)
        self.assertEqual(VIDEO, path.read_bytes())
        self.assertTrue(path.name.endswith(".mp4"))
        self.assertNotIn("PRIVATE_", (self.data / "downloads.json").read_text())
        self.assertNotIn("encrypted-state", json.dumps(result))
        self.assertEqual([], self.call("list", profileId="another")["items"])
        self.service.close()
        self.assertEqual([self.drive.url], self.drive.releases)
        self.drive.expired = True
        self.start_service()
        self.assertEqual(str(path), self.service.resolve(uid, threading.Event()))
        self.assertEqual(1, len(self.drive.releases))

    def test_duplicate_clicks_single_writer_and_next_queued_after_pause(self):
        self.server.behavior = "hold"
        tokens = [self.prepare()["token"] for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(lambda token: self.call("start", token=token), tokens))
        self.assertEqual(1, len({r["uid"] for r in result}))
        self.assertEqual(1, sum(r["duplicate"] for r in result))
        first = result[0]["uid"]
        self.wait(first, "running", minimum=FRAGMENT)
        second = self.enqueue(id="second", provider="magnet")
        self.wait(second, "queued")
        self.server.behavior = "normal"
        self.call("pause", uids=[first])
        self.wait(first, "paused", minimum=FRAGMENT)
        self.wait(second, "done")
        self.assertEqual(["PRIVATE_TICKET"], self.p2p.snapshots)
        self.service.close()
        self.assertEqual([self.p2p.url], self.p2p.releases)
        self.start_service()
        self.call("resume", uids=[first])
        self.wait(first, "done")
        self.assertEqual(f"bytes={FRAGMENT - 65536}-", self.server.ranges[-1])
        self.assertEqual(VIDEO, Path(self.service.resolve(first, threading.Event())).read_bytes())

    def test_retries_refuse_changed_join_and_malformed_range(self):
        self.server.behavior = "short"
        uid = self.enqueue()
        item = self.wait(uid, "failed", minimum=FRAGMENT)
        part = Path(item["folder"]) / (item["filename"] + ".part")
        for mode in ("wrong-range", "changed", "etag", "unauthorized"):
            self.server.behavior = mode
            self.call("resume", uids=[uid])
            failed = self.wait(uid, "failed")
            self.assertEqual(VIDEO[:FRAGMENT], part.read_bytes())
            if mode == "unauthorized":
                self.assertEqual("login", failed["code"])
        self.server.behavior = "ignore"
        self.call("resume", uids=[uid])
        self.wait(uid, "done")
        self.assertEqual(VIDEO, Path(self.service.resolve(uid, threading.Event())).read_bytes())

    def test_length_uses_content_range_or_exact_drive_metadata(self):
        for mode in ("close-delimited", "range-only"):
            self.server.behavior = mode
            uid = self.enqueue(id=mode, provider="aliyun")
            self.wait(uid, "done")
            self.assertEqual(VIDEO, Path(self.service.resolve(uid, threading.Event())).read_bytes())
        self.server.behavior = "close-delimited"
        uid = self.enqueue(id="wrong-size", size=len(VIDEO) + 2048)
        self.wait(uid, "failed")
        with self.assertRaises(DownloadError):
            self.service.resolve(uid, threading.Event())

    def test_pausing_during_source_resolution_does_not_open_http(self):
        restoring = threading.Event()

        def wait_for_cancel(snapshot, cancel):
            restoring.set()
            if cancel.wait(2):
                raise CancelledError()
            return self.drive.url

        with patch.object(self.drive, "restore", side_effect=wait_for_cancel):
            uid = self.enqueue()
            self.assertTrue(restoring.wait(1))
            self.call("pause", uids=[uid])
            self.wait(uid, "paused")
            self.assertFalse(self.server.ranges)
        self.call("resume", uids=[uid])
        self.wait(uid, "done")

    def test_recovery_reads_actual_partial_size_after_interruption(self):
        self.server.behavior = "hold"
        uid = self.enqueue()
        self.wait(uid, "running", minimum=FRAGMENT)
        # Re-open the last on-disk journal seen while the stream was live. It
        # records the file identity, but the latest bytes were only in memory.
        journal = self.data / "downloads.json"
        interrupted = journal.read_bytes()
        self.assertEqual("running", json.loads(interrupted)["jobs"][0]["status"])
        self.service.close()
        journal.write_bytes(interrupted)
        self.start_service()
        paused = self.wait(uid, "paused")
        self.assertEqual(FRAGMENT, paused["written"])
        self.server.behavior = "normal"
        self.call("resume", uids=[uid])
        self.wait(uid, "done")
        self.assertEqual(VIDEO, Path(self.service.resolve(uid, threading.Event())).read_bytes())

    def test_replaced_partial_is_not_appended_or_removed(self):
        self.server.behavior = "short"
        uid = self.enqueue()
        item = self.wait(uid, "failed")
        part = Path(item["folder"]) / (item["filename"] + ".part")
        part.rename(part.with_name("original.part"))
        part.write_bytes(bytes(FRAGMENT))
        with self.assertRaisesRegex(DownloadError, "替换"):
            self.call("resume", uids=[uid])
        confirmation = self.call("requestDelete", uids=[uid])
        with self.assertRaisesRegex(DownloadError, "替换"):
            self.call("delete", token=confirmation["token"])
        self.assertEqual(bytes(FRAGMENT), part.read_bytes())
        self.assertEqual(1, len(self.server.ranges))

    def test_invalid_sources_do_not_become_offline_media(self):
        for mode in ("playlist", "redirect", "unauthorized"):
            self.server.behavior = mode
            uid = self.enqueue(id=mode)
            self.wait(uid, "failed")
            with self.assertRaises(DownloadError):
                self.service.resolve(uid, threading.Event())
        self.drive.expired = True
        uid = self.enqueue(id="expired")
        self.wait(uid, "failed")
        self.assertNotIn("PRIVATE_", json.dumps(self.call("list")))
        self.assertNotIn("PRIVATE_", (self.data / "downloads.json").read_text())

    def test_prepare_cancellation_and_transfer_confirmation(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(CancelledError):
            self.service.dispatch("dl.prepare", {"source": SOURCE, "media": MEDIA}, cancel)
        self.assertFalse(self.drive.snapshots)
        draft = self.prepare(owned=False)
        self.assertTrue(draft["requiresTransfer"])
        with self.assertRaises(DownloadError):
            self.call("start", token=draft["token"])
        self.call("cancel", token=draft["token"])
        with self.assertRaises(DownloadError):
            self.call("start", token=draft["token"], confirmed=True)
        self.assertEqual([], self.call("list")["items"])
        self.assertEqual([], self.server.ranges)

    def test_space_rechecked_and_folder_change_does_not_move_files(self):
        t = self.prepare()["token"]
        with patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=10, total=10000)):
            with self.assertRaisesRegex(DownloadError, "空间不足"):
                self.call("start", token=t)
        uid = self.call("start", token=t)["uid"]
        self.wait(uid, "done")
        new = self.root / "other"
        new.mkdir()
        self.call("setFolder", folder=str(new))
        self.assertEqual(str(new / "CloudTV"), self.call("list")["storage"]["folder"])
        self.assertEqual(self.dest / "CloudTV", Path(self.service.resolve(uid, threading.Event())).parent)
        with self.assertRaises(DownloadError):
            self.call("setFolder", folder=str(new / "unmounted" / "device"))

    def test_failed_enqueue_still_allows_retry_at_a_new_location(self):
        token = self.prepare()["token"]
        with patch("cloudtv.downloads.write_json", side_effect=OSError()):
            with self.assertRaises(DownloadError):
                self.call("start", token=token)
        self.assertEqual([], self.call("list")["items"])
        new = self.root / "another"
        new.mkdir()
        uid = self.call("start", token=token, folder=str(new))["uid"]
        self.wait(uid, "done")
        self.assertEqual(new / "CloudTV", Path(self.service.resolve(uid, threading.Event())).parent)

    def test_unreadable_journal_is_preserved_until_storage_recovers(self):
        uid = self.enqueue()
        self.wait(uid, "done")
        self.service.close()
        journal = self.data / "downloads.json"
        saved = journal.read_bytes()
        journal.write_bytes(b"{")
        self.start_service()
        with self.assertRaises(DownloadError):
            self.call("list")
        with self.assertRaises(DownloadError):
            self.call("setFolder", folder=str(self.root))
        self.assertEqual(b"{", journal.read_bytes())
        journal.write_bytes(saved)
        self.assertTrue(self.call("list")["items"][0]["available"])

    def test_delete_requires_single_use_confirmation_and_preserves_other_files(self):
        uid = self.enqueue()
        self.wait(uid, "done")
        path = Path(self.service.resolve(uid, threading.Event()))
        other = path.with_name("other.mkv")
        other.write_bytes(b"keep")
        with self.assertRaises(DownloadError):
            self.call("delete", uids=[uid], path=str(other))
        with self.assertRaises(DownloadError):
            self.call("requestDelete", uids=[uid], profileId="another")
        token = self.call("requestDelete", uids=[uid])["token"]
        self.call("delete", token=token, path=str(other))
        self.assertFalse(path.exists())
        self.assertEqual(b"keep", other.read_bytes())
        with self.assertRaises(DownloadError):
            self.call("delete", token=token)

    def test_confirmed_batch_delete_stops_active_and_queued_tasks(self):
        self.server.behavior = "hold"
        first = self.enqueue()
        self.wait(first, "running", minimum=FRAGMENT)
        second = self.enqueue(id="queued")
        self.wait(second, "queued")
        confirm = self.call("requestDelete", uids=[first, first, second])
        self.assertEqual((2, FRAGMENT), (confirm["count"], confirm["written"]))
        self.call("delete", token=confirm["token"])
        self.assertFalse(self.call("list")["items"])
        self.assertFalse(list((self.dest / "CloudTV").iterdir()))
        self.assertEqual([self.drive.url], self.drive.releases)
        self.assertEqual(1, len(self.server.ranges))

    def test_full_disk_does_not_prevent_freeing_space(self):
        uid = self.enqueue()
        self.wait(uid, "done")
        path = Path(self.service.resolve(uid, threading.Event()))

        def save_if_space(journal, content):
            if path.exists():
                raise OSError("Disk full")
            write_json(journal, content)

        with patch("cloudtv.downloads.write_json", side_effect=save_if_space):
            token = self.call("requestDelete", uids=[uid])["token"]
            with self.assertRaises(DownloadError):
                self.call("delete", token=token, keepFiles=True)
            self.assertEqual(str(path), self.service.resolve(uid, threading.Event()))
            token = self.call("requestDelete", uids=[uid])["token"]
            self.call("delete", token=token)
        self.assertFalse(path.exists())
        self.assertFalse(self.call("list")["items"])

    def test_replaced_file_is_not_played_or_deleted(self):
        uid = self.enqueue()
        self.wait(uid, "done")
        path = Path(self.service.resolve(uid, threading.Event()))
        token = self.call("requestDelete", uids=[uid])["token"]
        path.rename(path.with_name("moved.mp4"))
        path.write_bytes(b"other data")
        self.assertFalse(self.call("list")["items"][0]["available"])
        with self.assertRaises(DownloadError):
            self.service.resolve(uid, threading.Event())
        with self.assertRaises(DownloadError):
            self.call("delete", token=token)
        self.assertEqual(b"other data", path.read_bytes())
        token = self.call("requestDelete", uids=[uid])["token"]
        self.call("delete", token=token, keepFiles=True)
        self.assertTrue(path.exists())
        self.assertFalse(self.call("list")["items"])

    def test_directory_symlink_cannot_redirect_cleanup(self):
        uid = self.enqueue()
        self.wait(uid, "done")
        path = Path(self.service.resolve(uid, threading.Event()))
        old = path.parent.rename(self.root / "moved")
        try:
            path.parent.symlink_to(old, target_is_directory=True)
        except OSError:
            self.skipTest("Creating directory symlinks is not supported")
        token = self.call("requestDelete", uids=[uid])["token"]
        with self.assertRaises(DownloadError):
            self.call("delete", token=token)
        self.assertEqual(VIDEO, (old / path.name).read_bytes())


if __name__ == "__main__":
    unittest.main()
