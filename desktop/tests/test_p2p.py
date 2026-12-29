"""Offline integration tests using libtorrent's native metadata and piece import."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import libtorrent as lt

from cloudtv import p2p
from cloudtv.downloads import Downloads


PIECE = 16 * 1024
VIDEO = bytes(range(251)) * 2500
OFFLINE = {
    "listen_interfaces": "", "enable_dht": False, "dht_bootstrap_nodes": "",
    "enable_outgoing_tcp": False, "enable_outgoing_utp": False,
    "enable_incoming_tcp": False, "enable_incoming_utp": False,
}


def torrent(files):
    content = b"".join(data for _, data in files)
    pieces = [content[i:i + PIECE] for i in range(0, len(content), PIECE)]
    info = {
        b"name": b"Example", b"piece length": PIECE,
        b"files": [{b"path": [name.encode()], b"length": len(data)} for name, data in files],
        b"pieces": b"".join(hashlib.sha1(piece).digest() for piece in pieces),
    }
    return lt.torrent_info(lt.bencode({b"info": info})), pieces


def request(url, header=None, *, method="GET", etag=None):
    target = urlsplit(url)
    headers = {"Range": header} if header is not None else {}
    if etag:
        headers["If-Range"] = etag
    conn = http.client.HTTPConnection(target.hostname, target.port, timeout=3)
    try:
        conn.request(method, target.path, headers=headers)
        with conn.getresponse() as response:
            return response.status, response.headers, response.read()
    finally:
        conn.close()


class P2PTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(p2p._SETTINGS, OFFLINE))
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=3))
        self.service = p2p.P2P(self.root)
        self.addCleanup(self.service.close)
        self.cancel = threading.Event()
        self.info, self.pieces = torrent([
            ("notes.txt", b"prefix" * 53), ("Example.Film.2024.1080p.mkv", VIDEO),
            ("sample.mp4", b"suffix" * 15),
        ])
        self.key = "bt-" + str(self.info.info_hashes().v1) + "-auto"

    def wait_for(self, test):
        until = time.monotonic() + 3
        while not test():
            if time.monotonic() >= until:
                self.fail("Timed out waiting for local libtorrent")
            time.sleep(0.01)

    def start(self, key=None, *, ticket=None, metadata=True):
        before = self.service._active.copy()
        method = self.service.resolve if ticket else self.service.restore
        future = self.pool.submit(method, ticket or key or self.key, self.cancel)
        self.wait_for(lambda: future.done() or self.service._active - before)
        if future.done():
            future.result()
        job, = self.service._active - before
        self.assertFalse(job.session.is_listening())
        self.assertFalse(job.session.is_dht_running())
        if metadata:
            job.handle.set_metadata(self.info.info_section())
        return future, job

    def supply(self, job):
        for index, data in enumerate(self.pieces):
            job.handle.add_piece(index, data, 0)

    def lookup(self):
        engine, magnet = p2p.engine, p2p.magnet
        self.addCleanup(magnet.query.cache_clear)
        self.addCleanup(engine.metadata.cache_clear)
        self.enterContext(patch.object(engine, "STATE", str(self.root)))
        with engine.database() as db:
            db.execute("CREATE TABLE choices (media TEXT PRIMARY KEY, version TEXT, touched REAL)")

        def reply(url, **_):
            if url.startswith(engine.META + "/"):
                return {"meta": {"name": "Example Film", "releaseInfo": "2024"}}
            self.assertTrue(url.startswith(magnet.API + "?"))
            self.assertIn("Example+Film+2024", url)
            return {"hits": [
                {"title": "Example.Film.2024.1080p.mkv", "hash": str(self.info.info_hashes().v1),
                 "bytes": 800_000_000, "seeders": 4},
                {"title": "Example.Film.2019.mkv", "hash": "f" * 40, "bytes": 800_000_000},
            ]}

        args = {"media": {"type": "movie", "key": "tmdb:7734"}, "season": 1, "episode": 1, "refresh": True}
        with patch.object(p2p.search, "request", side_effect=reply):
            rows = self.service.dispatch("p2p.sources", args, self.cancel)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["id"], rows[0]["provider"], rows[0]["resolution"]), (self.key, "magnet", "1080p"))
        self.assertNotIn("sources", rows[0])
        return rows[0]["ticket"]

    def test_index_without_p2p_then_play_restore_and_revoke(self):
        ticket = self.lookup()
        self.assertFalse((self.root / "p2p").exists())
        for call in (lambda: self.service.resolve(ticket, self.cancel),
                     lambda: self.service.restore(self.key, self.cancel), lambda: self.service.snapshot(ticket)):
            with self.assertRaises(p2p.P2PError) as error:
                call()
            self.assertEqual(error.exception.code, "p2p_disabled")
        self.service.set_allowed(True)
        snapshot = self.service.snapshot(ticket)
        self.assertEqual(snapshot, self.key)
        future, job = self.start(ticket=ticket)
        self.wait_for(lambda: job.handle.piece_priority(0) > 0)
        self.assertFalse(future.done())
        self.assertEqual(job.handle.get_file_priorities(), [0, 0, 0])
        self.supply(job)
        url = future.result(timeout=3)
        self.assertEqual(urlsplit(url).hostname, "127.0.0.1")
        self.assertEqual(request(url)[2], VIDEO)
        media = "movie/tmdb:7734/-1/-1"
        self.assertIsNone(p2p.engine.last_version(media))
        self.service.remember(url)
        self.assertEqual(p2p.engine.last_version(media), snapshot)
        self.assertTrue(all(p.suffix == ".parts" for p in Path(job.cache.name).rglob("*")))
        self.service.release(url)
        self.service.release(url)
        self.assertFalse(Path(job.cache.name).exists())
        self.service.close()
        self.service = p2p.P2P(self.root)
        self.addCleanup(self.service.close)
        self.service.set_allowed(True)
        future, job = self.start(snapshot)
        url = future.result(timeout=3)
        self.supply(job)
        self.assertEqual(request(url, "bytes=999-")[2], VIDEO[999:])
        self.service.set_allowed(False)
        self.assertFalse(self.service._active)
        self.assertFalse(Path(job.cache.name).exists())
        with self.assertRaises(OSError):
            request(url)

    def test_file_boundaries_head_suffix_seek_validator_and_rejected_ranges(self):
        self.service.set_allowed(True)
        future, job = self.start()
        url = future.result(timeout=3)
        code, headers, data = request(url, method="HEAD")
        self.assertEqual((code, int(headers["Content-Length"]), data), (200, len(VIDEO), b""))
        self.assertEqual(request(url + "-wrong")[0], 404)
        for bad in ("bytes=-0", "bytes=4-3", "bytes=0-1,8-9", "bytes=999999999-"):
            code, headers_bad, body = request(url, bad)
            self.assertEqual((code, headers_bad["Content-Range"], body), (416, f"bytes */{len(VIDEO)}", b""))
        self.assertFalse(any(job.handle.get_piece_priorities()))
        self.supply(job)
        for start, end in ((0, 0), (PIECE - 400, PIECE + 5), (len(VIDEO) - 77, len(VIDEO) + 6)):
            code, res, body = request(url, f"bytes={start}-{end}", etag=headers["ETag"])
            self.assertEqual((code, body), (206, VIDEO[start:end + 1]))
            self.assertEqual(res["Content-Range"], f"bytes {start}-{min(end, len(VIDEO)-1)}/{len(VIDEO)}")
        self.assertEqual(request(url, "bytes=-120")[2], VIDEO[-120:])
        self.assertEqual(request(url, "bytes=400-", etag='"other"')[2], VIDEO)

    def test_download_pauses_and_restarts_with_new_p2p_session(self):
        self.service.set_allowed(True)
        queue = Downloads(self.root, None, self.service)
        self.addCleanup(queue.close)

        def call(method, **options):
            return queue.dispatch("dl." + method, options, self.cancel)

        call("setFolder", folder=str(self.root.resolve()))
        source = {"id": self.key, "provider": "magnet", "ticket": self.lookup(),
                  "name": "Example.Film.mkv", "size": len(VIDEO)}
        media = {"id": "m_tmdb_7734", "key": "tmdb:7734", "type": "movie", "name": "Example Film"}
        prepared = call("prepare", media=media, source=source)
        self.assertFalse(prepared["requiresTransfer"])
        uid = call("start", token=prepared["token"])["uid"]
        self.wait_for(lambda: self.service._active)
        job, = self.service._active
        job.handle.set_metadata(self.info.info_section())
        self.wait_for(lambda: job.url)
        for i, piece in enumerate(self.pieces[:10]):
            job.handle.add_piece(i, piece, 0)
        self.wait_for(lambda: call("list")["items"][0]["written"] > 65536)
        call("pause", uids=[uid])
        self.wait_for(lambda: call("list")["items"][0]["status"] == "paused")
        self.assertFalse(self.service._active)
        queue.close()
        self.service.close()
        self.service = p2p.P2P(self.root)
        self.addCleanup(self.service.close)
        self.service.set_allowed(True)
        queue = Downloads(self.root, None, self.service)
        self.addCleanup(queue.close)
        call("resume", uids=[uid])
        self.wait_for(lambda: self.service._active)
        job, = self.service._active
        job.handle.set_metadata(self.info.info_section())
        self.wait_for(lambda: job.url)
        self.supply(job)
        self.wait_for(lambda: call("list")["items"][0]["status"] == "done")
        self.service.set_allowed(False)
        self.assertEqual(Path(queue.resolve(uid, self.cancel)).read_bytes(), VIDEO)

    def test_episode_selection_checks_index_and_avoids_multi_episode_release(self):
        self.info, self.pieces = torrent([
            ("Example.Show.S02E01.mkv", b"1" * 5700), ("Example.Show.S02E02.mkv", VIDEO),
            ("Example.Show.S02E02-E03.mkv", b"3" * 7800),
        ])
        self.service.set_allowed(True)
        key = "bt-" + str(self.info.info_hashes().v1)
        for index in ("0", "2"):
            future, _ = self.start(key + f"-{index}-s2e2")
            with self.assertRaisesRegex(p2p.P2PError, "对应"):
                future.result(timeout=3)
        future, job = self.start(key + "-auto-s2e2")
        url = future.result(timeout=3)
        self.supply(job)
        self.assertEqual(request(url)[2], VIDEO)

    def test_disconnected_reader_releases_window_and_undownloaded_tail_can_overtake_it(self):
        self.service.set_allowed(True)
        future, job = self.start()
        url = future.result(timeout=3)
        target = urlsplit(url)
        conn = http.client.HTTPConnection(target.hostname, target.port, timeout=3)
        self.addCleanup(conn.close)
        conn.request("GET", target.path)
        with conn.getresponse() as first:
            self.wait_for(lambda: job.handle.piece_priority(0) > 0)
            self.assertEqual(first.status, 200)
            self.assertEqual(job.handle.piece_priority(len(self.pieces) - 1), 0)
            second = self.pool.submit(request, url, "bytes=-64")
            self.wait_for(lambda: job.handle.piece_priority(len(self.pieces) - 1) > 0)
            job.handle.add_piece(len(self.pieces) - 1, self.pieces[-1], 0)
            self.assertEqual(second.result(timeout=3)[2], VIDEO[-64:])
        conn.close()
        self.wait_for(lambda: not job.windows and not any(job.handle.get_piece_priorities()))

    def test_limits_apply_to_the_sum_of_live_play_and_download_sessions(self):
        self.service.configure({"p2pCache": "1", "p2pSpeed": "3"})
        self.service.set_allowed(True)
        with patch.object(p2p.shutil, "disk_usage", return_value=shutil.disk_usage(self.root)._replace(free=40 * 1024**3)):
            first, job = self.start()
        url = first.result(timeout=3)
        self.assertEqual(job.cache_bytes, 1024**3)
        second, other = self.start()
        second.result(timeout=3)
        self.assertEqual(job.cache_bytes + other.cache_bytes, 1024**3)
        self.assertEqual(sum(t.session.get_settings()["upload_rate_limit"] for t in (job, other)), 3 * 1024**2)
        self.service.configure({"p2pCache": "2", "p2pSpeed": "5"})
        self.assertEqual(job.cache_bytes, 1024**3)
        self.service.release(url)
        self.assertEqual(other.cache_bytes, 2 * 1024**3)
        self.assertEqual(other.session.get_settings()["upload_rate_limit"], 5 * 1024**2)
        self.service.configure({"p2pCache": "auto", "p2pSpeed": "auto"})
        self.assertEqual(other.session.get_settings()["upload_rate_limit"], 0)
        self.assertLessEqual(other.cache_bytes, 5 * 1024**3)

    def test_cache_rotation_releases_parts_and_preserves_contiguous_bytes_and_back_seek(self):
        self.service.set_allowed(True)
        limit = 10 * PIECE + 4096
        self.enterContext(patch.object(p2p, "_CACHE_LIMIT", limit))
        future, job = self.start()
        url = future.result(timeout=3)
        handles = []
        cache = Path(job.cache.name)
        for header, expected in ((None, VIDEO), ("bytes=57-40000", VIDEO[57:40001])):
            reading = self.pool.submit(request, url, header)
            sent = set()

            def feed():
                # No remote peer. Inject only the pieces requested by the live scheduler.
                with job.gate:
                    if not handles or handles[-1] is not job.handle:
                        handles.append(job.handle)
                        sent.clear()
                    for index, priority in enumerate(job.handle.get_piece_priorities()):
                        if priority and index not in sent and not job.handle.have_piece(index):
                            job.handle.add_piece(index, self.pieces[index], 0)
                            sent.add(index)
                    self.assertLessEqual(sum(f.stat().st_size for f in cache.iterdir()), limit)
                return reading.done()

            self.wait_for(feed)
            self.assertEqual(reading.result()[2], expected)
        self.assertGreaterEqual(len(handles), 4)
        self.assertFalse(any(h.is_valid() for h in handles[:-1]))
        self.service.release(url)
        self.assertFalse(cache.exists())

    def test_unverified_piece_cannot_reach_the_reader(self):
        self.service.set_allowed(True)
        future, job = self.start()
        url = future.result(timeout=3)
        with patch.object(p2p, "_PIECE_TIMEOUT", 0.2):
            job.handle.add_piece(0, bytes(PIECE), 0)
            with self.assertRaises(http.client.IncompleteRead) as error:
                request(url, "bytes=0-63")
            self.assertEqual(error.exception.partial, b"")
        job.handle.add_piece(0, self.pieces[0], 0)
        self.assertEqual(request(url, "bytes=0-63")[2], VIDEO[:64])

    def test_cancel_revoke_bad_snapshot_and_cache_quota_leave_no_files(self):
        self.service.set_allowed(True)
        for value in ("magnet:?xt=secret", "http://localhost", self.key + "-s2e0", None):
            with self.assertRaises(p2p.P2PError) as error:
                self.service.restore(value, self.cancel)
            self.assertEqual(error.exception.code, "p2p_expired")
        future, _ = self.start(metadata=False)
        self.cancel.set()
        with self.assertRaises(p2p.P2PError) as error:
            future.result(timeout=3)
        self.assertEqual(error.exception.code, "cancelled")
        self.cancel.clear()
        with patch.object(p2p, "_CACHE_LIMIT", 50):
            future, _ = self.start()
            with self.assertRaises(p2p.P2PError) as error:
                future.result(timeout=3)
            self.assertEqual(error.exception.code, "p2p_cache")
        future, _ = self.start(metadata=False)
        self.service.set_allowed(False)
        with self.assertRaises(p2p.P2PError):
            future.result(timeout=3)
        self.assertFalse(self.service._active)
        self.assertEqual(list((self.root / "p2p").iterdir()), [])
