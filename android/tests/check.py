"""Run with python3 android/tests/check.py; no provider accounts or live writes."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from email.message import Message
import io
from http.client import HTTPConnection, IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Barrier, Event, Thread
import time
from urllib.parse import urljoin, urlsplit
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError
from urllib.request import Request, build_opener, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "overlay/python"))
import cloud
import engine
import episodes
import grey_matcher
import matching
import magnet
import search

BASELINE = json.loads((ROOT / "bridge-baseline.json").read_text())

class MagnetChecks(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        saved_state = patch.object(engine, "STATE", state.name)
        saved_state.start()
        self.addCleanup(saved_state.stop)
        with engine.database() as db:
            db.execute("CREATE TABLE choices (media TEXT PRIMARY KEY, version TEXT NOT NULL, touched REAL NOT NULL)")

    def tearDown(self):
        magnet.query.cache_clear()
        magnet.torrentio_query.cache_clear()

    def test_metadata_to_movie_streams_rejects_wrong_titles_and_bad_rows(self):
        def metadata(base, *args):
            return {"name": "电影示例" if base == engine.META else "Example Film",
                    "releaseInfo": "2024", "imdb_id": "tt123"}
        def row(name, char="a", seeds=10, **extra):
            return {"title": name, "hash": char * 40, "bytes": 2_000_000_000, "seeders": seeds, **extra}
        rows = [row("Example.Film.2024.1080p.WEB-DL.x264.DTS-HD.MA.5.1"),
                row("Example.Film.2024.720p.mkv", "b", 20),
                row("Example Film 2.2024.1080p", "c", 100),
                row("Example.Film.2019.1080p", "d", 100),
                row("Example.Film.2024.sample.mkv", "e", 100),
                row("Example.Film.2024.mkv", "f", 0),
                row("Example.Film.2024.mkv", "x", 100),
                row("Example.Film.2024.mkv", bytes="invalid"), None]
        with patch.object(engine, "metadata", side_effect=metadata), \
             patch.object(search, "request", return_value={"hits": rows, "streams": []}) as request:
            found = json.loads(engine.magnet_streams("movie", "tt123", -1, -1))
        self.assertEqual([x["hash"] for x in found], ["b" * 40, "a" * 40, "f" * 40])
        self.assertEqual([item["label"] for item in found[:2]], ["720p", "1080p · DTS-HD MA 5.1（文件名标注）"])
        self.assertEqual(found[-1]["seeders"], 0)
        self.assertEqual(request.call_count, 3)
        index_requests = [call for call in request.call_args_list if "api.knaben.org" in call.args[0]]
        self.assertEqual(len(index_requests), 2)
        self.assertTrue(all("o=seeders" in call.args[0] and "s=150" in call.args[0] for call in index_requests))

    def test_series_request_keeps_only_the_requested_single_episode(self):
        names = ["Example.Show.S01E01.1080p.mkv", "Example.Show.S01E02.1080p.mkv",
                 "Example.Show.S02E01.1080p.mkv", "Example.Show.S01.Complete.1080p",
                 "Example.Show.S01E01-E02.1080p.mkv", "Example.Show.Extra.S01E01.mkv",
                 "Example_Show_S01E01_sample.mkv", "Example.Show.S01E01+E02.1080p.mkv",
                 "Example.Show.S01E01.S01E02.mkv", "Example.Show.S01EP01-EP02.mkv",
                 "Example.Show.S01EP01.mkv", "Example.Show.S01E01-1080p.mkv"]
        rows = [{"title": name, "hash": f"{i:040x}", "seeders": 10, "bytes": 800_000_000}
                for i, name in enumerate(names, 1)]
        with patch.object(engine, "metadata", return_value={"name": "Example Show"}), \
             patch.object(search, "request", return_value={"hits": rows}):
            found = json.loads(engine.magnet_streams("series", "tmdb:1", 1, 1))
        self.assertEqual({x["name"] for x in found}, {names[0], names[-2], names[-1]})
        self.assertEqual(found[0]["filename"], "Example Show.S01E01.mkv")
        self.assertEqual(engine.magnet_streams("series", "tmdb:1", -1, 1), "[]")

    def test_failed_or_empty_index_can_be_retried(self):
        args = ({"releaseInfo": "2024"}, ["Example Film"], "movie", -1, -1)
        with patch.object(search, "request", side_effect=[OSError("offline"), {"hits": []},
                         {"hits": [{"title": "Example.Film.2024.mkv", "hash": "a" * 40,
                                    "seeders": 5, "bytes": 100_000_000}]}]) as request:
            with self.assertRaisesRegex(RuntimeError, "磁力搜索暂不可用"):
                magnet.streams(*args)
            self.assertEqual(json.loads(magnet.streams(*args)), [])
            self.assertEqual(len(json.loads(magnet.streams(*args))), 1)
            self.assertEqual(request.call_count, 3)

    def test_magnet_top_five_prioritizes_seed_count(self):
        specs = ["1080p.REMUX", "2160p.WEB-DL", "2160p.REMUX.HDR", "720p.WEB-DL",
                 "2160p", "1080p.WEB-DL.HDR", "720p.REMUX"]
        seeds = [1000, 2, 1, 5000, 3, 9, 10]
        hits = [{"title": f"Example.Film.2024.{spec}.mkv", "hash": f"{index + 1:040x}",
                 "seeders": seeds[index], "bytes": 2_000_000_000}
                for index, spec in enumerate(specs)]
        with patch.object(magnet, "query", return_value=hits):
            found = json.loads(magnet.streams({"releaseInfo": "2024"}, ["Example Film"], "movie", -1, -1))
        self.assertEqual([row["hash"] for row in found], [hits[index]["hash"] for index in (3, 0, 6, 5, 4)])

    def test_episode_history_places_one_candidate_ahead_of_seed_counts(self):
        hits = [{"title": "Example.Show.S02E03.1080p.mkv", "hash": f"{index:040x}",
                 "bytes": 2_000_000_000, "seeders": count}
                for index, count in enumerate([0, None, 10, 20, 30, 40, 50])]
        history = hits[1]["hash"]
        with patch.object(magnet, "query", return_value=hits), \
             patch.object(engine, "metadata", return_value={"name": "Example Show"}):
            engine.remember_magnet("series", "tmdb:12", 2, 3, history, -1, 2_000)
            engine.remember_magnet("series", "tmdb:12", 2, 3, hits[-1]["hash"], -1, 1_000)
            current = json.loads(engine.magnet_streams("series", "tmdb:12", 2, 3))
            next_ep = json.loads(engine.magnet_streams("series", "tmdb:12", 2, 4))
        self.assertEqual(len(current), 5)
        self.assertEqual([row["hash"] for row in current if row["wasLastWatched"]], [history])
        self.assertIsNone(current[0]["seeders"])
        self.assertEqual([row["seeders"] for row in current[1:]], [50, 40, 30, 20])
        self.assertEqual(next_ep, [])

    def test_equal_seed_counts_use_quality(self):
        hits = [{"title": f"Example.Film.2024.{spec}.mkv", "hash": f"{index + 1:040x}",
                 "seeders": 100, "bytes": 2_000_000_000}
                for index, spec in enumerate(["1080p", "2160p", "720p", "2160p.REMUX"])]
        with patch.object(magnet, "query", return_value=hits):
            found = json.loads(magnet.streams({"releaseInfo": "2024"}, ["Example Film"], "movie", -1, -1))
        self.assertEqual([row["hash"] for row in found], [hits[index]["hash"] for index in (3, 1, 0, 2)])

    def test_indexes_merge_seed_counts_trackers_and_selected_file(self):
        shared = {"title": "Example.Film.2024.1080p.mkv", "hash": "a" * 40,
                  "seeders": 50, "bytes": 2_000_000_000,
                  "magnetUrl": "magnet:?xt=urn:btih:" + "a" * 40 + "&tr=udp%3A%2F%2Ftracker.example%3A80%2Fannounce"}
        streams = [{"title": "Example.Film.2024.1080p\n👤 120 💾 2.5 GB", "infoHash": "A" * 40,
                    "fileIdx": 2, "behaviorHints": {"filename": "Example.Film.2024.1080p.mkv"},
                    "sources": ["tracker:https://tracker.example/announce", "dht:" + "a" * 40,
                                "tracker:javascript:invalid", None]},
                   {"title": "Example.Film.2024.720p\n👤 200 💾 1 GB", "infoHash": "b" * 40},
                   {"title": "Example.Film.2024.2160p\n👤 150 💾 1 GB", "infoHash": "a" * 40},
                   {"title": "Other.Film.2024.720p\n👤 5000 💾 1 GB", "infoHash": "c" * 40},
                   {"title": "Example.Film.2024.720p\n👤 1000 💾 1 GB", "infoHash": "d" * 40, "fileIdx": -1}]
        def request(url, **kwargs):
            return {"streams": streams} if "torrentio.strem.fun" in url else {"hits": [shared]}
        with patch.object(search, "request", side_effect=request):
            found = json.loads(magnet.streams({"releaseInfo": "2024", "imdb_id": "tt123"},
                                              ["Example Film"], "movie", -1, -1))
        self.assertEqual([row["hash"] for row in found], ["b" * 40, "a" * 40])
        self.assertEqual(found[1]["seeders"], 150)
        self.assertEqual(found[1]["fileIdx"], 2)
        self.assertEqual(found[1]["name"], "Example.Film.2024.1080p.mkv")
        self.assertEqual(found[1]["size"], int(2.5 * 1024**3))
        self.assertEqual(found[1]["sources"], ["tracker:udp://tracker.example:80/announce", "tracker:https://tracker.example/announce"])

    def test_catalog_episode_file_survives_another_index_failure(self):
        stream = {"title": "Example.Show.S01.Complete\n👤 300 💾 1 GB", "infoHash": "a" * 40,
                  "fileIdx": 3, "behaviorHints": {"filename": "Example.Show.S01E02.mkv"}}
        def request(url, **kwargs):
            if "torrentio.strem.fun" in url:
                self.assertTrue(url.endswith("/stream/series/tt123:1:2.json"))
                return {"streams": [stream]}
            raise OSError("index offline")
        with patch.object(search, "request", side_effect=request):
            found = json.loads(magnet.streams({"imdb_id": "tt123"}, ["Example Show"], "series", 1, 2))
        self.assertEqual(found[0]["fileIdx"], 3)
        self.assertEqual(found[0]["filename"], "Example Show.S01E02.mkv")

    def test_magnet_waits_for_both_indexes_before_selecting_best_five(self):
        slow_started, release_slow = Event(), Event()

        def query(title, *args):
            if title == "电影示例":
                slow_started.set()
                release_slow.wait(3)
                seeds = [500]
            else:
                seeds = [100, 200, 30, 40, 50, 60]
            return [{"title": "Example.Film.2024.1080p.mkv", "hash": f"{count:040x}",
                     "bytes": 2_000_000_000, "seeders": count} for count in seeds]

        with patch.object(magnet, "query", side_effect=query), ThreadPoolExecutor(max_workers=1) as worker:
            task = worker.submit(magnet.streams, {"releaseInfo": "2024"},
                                 ["Example Film", "电影示例"], "movie", -1, -1)
            try:
                self.assertTrue(slow_started.wait(1))
                self.assertFalse(task.done())
            finally:
                release_slow.set()
            result = json.loads(task.result(timeout=2))
        self.assertEqual([row["seeders"] for row in result], [500, 200, 100, 60, 50])

    def test_failed_index_retries_without_evicting_another_index_cache(self):
        def request(url, **kwargs):
            if "torrentio.strem.fun" in url:
                return {"streams": [{"title": "Example.Film.2024.1080p\n👤 100 💾 2 GB", "infoHash": "a" * 40}]}
            raise OSError("index offline")
        with patch.object(search, "request", side_effect=request) as calls:
            args = ({"releaseInfo": "2024", "imdb_id": "tt123"}, ["Example Film"], "movie", -1, -1)
            self.assertTrue(json.loads(magnet.streams(*args)))
            self.assertTrue(json.loads(magnet.streams(*args)))
        self.assertEqual(sum("torrentio.strem.fun" in call.args[0] for call in calls.call_args_list), 1)
        self.assertEqual(sum("api.knaben.org" in call.args[0] for call in calls.call_args_list), 2)

    def test_imdb_metadata_and_catalog_requests_overlap(self):
        alias_started, catalog_started = Event(), Event()
        def metadata(base, *args):
            if base == engine.ALIASES:
                alias_started.set()
                return {"name": "Example Film"}
            self.assertTrue(alias_started.wait(1))
            self.assertTrue(catalog_started.wait(1))
            return {"name": "电影示例", "releaseInfo": "2024"}
        def catalog(*args):
            catalog_started.set()
            return [{"title": "Example.Film.2024.1080p.mkv", "hash": "a" * 40,
                     "bytes": 2_000_000_000, "seeders": 100}]
        with patch.object(engine, "metadata", side_effect=metadata), \
             patch.object(magnet, "torrentio_query", side_effect=catalog) as fetch_catalog, \
             patch.object(magnet, "query", return_value=[]):
            result = json.loads(engine.magnet_streams("movie", "tt123", -1, -1))
        self.assertEqual(len(result), 1)
        self.assertEqual(fetch_catalog.call_count, 1)

class BridgeChecks(unittest.TestCase):
    def test_normalize_share_links_and_dead_quark(self):
        self.assertEqual(search.parse_share("aliyun", {
            "url": "http://aliyundrive.com/s/A12/folder/child_2?pwd=abcd"}), ("A12", "child_2", "abcd"))
        self.assertEqual(search.parse_share("quark", {
            "url": "https://pan.quark.cn/s/B?passcode=bad!", "password": "code"}), ("B", None, "code"))
        for url in ("https://alipan.com.invalid/s/A", "https://user@alipan.com/s/A",
                    "https://alipan.com:8000/s/A", "file:///s/A", "https://alipan.com/s/../"):
            with self.assertRaises(ValueError):
                search.parse_share("aliyun", {"url": url})
        share = {"url": "https://pan.quark.cn/s/dead"}
        access = Future()
        access.set_result("")
        with patch.object(search, "ENGINE") as bridge, patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
             patch.object(search, "SHARE_CACHE", search.OrderedDict()), \
             patch.object(search, "request", return_value={"code": 410, "message": "分享已取消"}) as request:
            bridge.pansou.return_value = json.dumps({"complete": True, "merged_by_type": {"quark": [share]}})
            for term in ("甲", "乙"):
                result = search.search([term], access, None, 200)
                self.assertTrue(result["complete"])
                self.assertFalse(result["files"])
            request.assert_called_once()

    def test_history_keeps_transient_failures_and_drops_missing_or_dead_shares(self):
        with tempfile.TemporaryDirectory() as state:
            engine.init(state, None)
            work = "series/tmdb:987"
            item = {"name": "Series.S01E01.mkv", "provider": "quark", "share_id": "a",
                    "file_id": "f1", "size": 20_000_000}
            with engine.database() as db:
                def load():
                    return engine.memory.load(db, None, work, "", 1, 1)
                def verify(**flags):
                    known = load()
                    known[("quark", "a", "")].update(flags)
                    engine.memory.verified(db, known, [])
                for played in (True, False):
                    engine.memory.record(db, None, work, "", 1, 1, [item], played=played)
                verify()
                self.assertEqual(db.execute("SELECT SUM(fail_streak) FROM known_shares").fetchone()[0], 0)
                verify(scanned=True, same_season=True)
                verify(scanned=True, same_season=True)
                self.assertEqual(next(iter(load().values()))["tier"], 2)
                verify(scanned=True)
                self.assertTrue(load())
                verify(scanned=True)
                self.assertFalse(load())
                engine.memory.record(db, None, work, "", 1, 1, [item])
                verify(dead=True)
                self.assertFalse(load())

    def test_single_plugin_timeout_does_not_invalidate_completed_drives_and_scan_limits(self):
        access = Future()
        access.set_result("")
        groups = {p: [{"url": f"https://{host}/s/x{i}"} for i in range(40)]
                  for p, host in (("quark", "pan.quark.cn"), ("aliyun", "www.alipan.com"))}
        stats = search.SearchStats()
        done = []
        with patch.object(search, "ENGINE") as bridge, patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
             patch.object(search, "cached_files", return_value=[]) as scan:
            bridge.pansou.return_value = json.dumps({"merged_by_type": groups,
                "sources": {"fast": 80, "slow": 0}, "complete": False, "pending": False})
            result = search.search(["测试影片"], access, None, 200, lambda *_: None, stats=stats, on_complete=done.append)
            self.assertTrue(result["complete"])
            self.assertCountEqual(done, ["quark", "aliyun"])
            self.assertEqual(stats.scan["quark"]["queued"], 24)
            self.assertEqual(stats.scan["aliyun"]["queued"], 16)
            self.assertEqual(scan.call_count, 40)

    def test_android_timeouts_and_quark_concurrency_recovery(self):
        with patch.object(search, "QUARK_LIMIT", 12), patch.object(search, "QUARK_TIMEOUTS", search.deque()), \
             patch.object(search, "QUARK_LAST_CHANGE", 0), patch.object(search, "NETWORK", return_value='{"timeout":true}'), \
             patch.object(search.time, "monotonic", return_value=100) as clock:
            for expected in (12, 12, 8):
                with self.assertRaises(TimeoutError) as caught:
                    search.request("https://drive.quark.cn/")
                self.assertEqual(search.quark_concurrency(caught.exception), expected)
            self.assertEqual(search.quark_concurrency(HTTPError("https://drive.quark.cn/", 429, "", {}, None)), 6)
            clock.return_value += 61
            self.assertEqual(search.quark_concurrency(), 8)
            clock.return_value += 61
            self.assertEqual(search.quark_concurrency(), 12)

    def test_direct_history_revalidation_aliases_and_account_disconnect(self):
        class Bridge:
            def __init__(self):
                self.reports = []
                self.available = True
            def pansou(self, name):
                shares = [{"url": "http://pan.quark.cn/s/old/folder/target?pwd=ab12",
                           "note": "剧集示例 S01 提取码 ab12"}] if self.available else []
                return json.dumps({"complete": True, "merged_by_type": {"quark": shares}})
            def encryptSecret(self, password):
                self.password = password
                return "sealed"
            def decryptSecret(self, value):
                assert value == "sealed"
                return self.password
            def searchStats(self, report):
                self.reports.append(report)
        bridge = Bridge()
        def request(url, *args, **kwargs):
            if "/token?" in url:
                self.assertEqual(args[0]["passcode"], "ab12")
                return {"data": {"stoken": "private-token"}}
            self.assertIn("pdir_fid=target", url)
            return {"data": {"list": [
                {"fid": str(i), "file_name": f"Test.Series.S01E0{i}.UHD.mkv", "size": 20_000_000}
                for i in (1, 2)]}}
        def metadata(base, *args):
            if base == engine.META:
                return {"id": "tmdb:32", "name": "剧集示例", "imdb_id": "tt123"}
            return {"name": "Test Series"}
        def query(key, episode):
            rows = json.loads(engine.streams("all", "series", key, 1, episode, 0))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["resolution"], "4K")
            self.assertIn(f"S01E0{episode}", rows[0]["name"])
            return rows[0]
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "VERSIONS", {}), \
             patch.object(search, "SHARE_CACHE", search.OrderedDict()), patch.object(search, "ENGINE", bridge), \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()), patch.object(search, "request", side_effect=request) as http, \
             patch.object(engine, "metadata", side_effect=metadata) as remote, patch.object(engine, "access_for_search", return_value=""), \
             patch.object(cloud, "transfer") as transfer, patch.object(cloud, "api") as api:
            engine.init(state, None)
            search.ENGINE = bridge
            row = query("tmdb:32", 1)
            engine.record_playback(row["ticket"], engine.TICKETS[row["ticket"]][1], "owned")
            engine.RECORD_POOL.submit(lambda: None).result()
            bridge.available = False
            self.assertEqual(http.call_count, 2)
            self.assertEqual(query("tt123", 2)["provider"], "quark")
            self.assertEqual(http.call_count, 2)
            for cache in (engine.VERSIONS, search.PAGE_CACHE, search.SHARE_CACHE, search.TOKEN_CACHE, search.SEARCH_CACHE):
                cache.clear()
            remote.reset_mock()
            self.assertTrue(query("tt123", 1)["wasLastWatched"])
            self.assertEqual(http.call_count, 4)
            self.assertEqual(remote.call_count, 1)
            engine.RECORD_POOL.submit(lambda: None).result()
            with engine.database() as db:
                data = db.execute("SELECT * FROM known_shares").fetchall()
                self.assertEqual({r[11] for r in data}, {1, 2})
                self.assertTrue(all(r[6] == "sealed" for r in data))
                self.assertNotIn("ab12", str(data))
                self.assertNotIn("private-token", str(data))
            self.assertNotIn("ab12", str(bridge.reports))
            self.assertNotIn("Test Series", str(bridge.reports))
            engine.clear_search("quark")
            with engine.database() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM known_shares").fetchone()[0], 0)
            transfer.assert_not_called()
            api.assert_not_called()

    def test_late_note_updates_without_another_scan_and_auxiliary_errors_are_local(self):
        access = Future()
        access.set_result("")
        target = "捕风追影"
        def response(note, complete):
            return json.dumps({"complete": complete, "pending": not complete, "merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/test", "note": note}]}})
        def listing(provider, share, *_):
            return [{"provider": provider, "share_id": "test", "file_id": "fid",
                     "size": 10_000_000, "name": "2025.2160p.H265.mkv", "share_note": share["note"]}]
        with patch.object(search, "ENGINE") as bridge, patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
             patch.object(search, "INDEX_POLL_INTERVAL", .01), patch.object(search, "cached_files", side_effect=listing) as scan:
            bridge.pansou.side_effect = lambda kw: response("4K", False) if kw == target else '{"error":"unavailable"}'
            bridge.pansouSnapshot.return_value = response("《捕风追影》夸克网盘链接", True)
            result = search.search([target, "The Shadow's Edge"], access, None, 200, work="movie/tmdb:23")
            scan.assert_called_once()
            self.assertTrue(result["complete"])
            self.assertTrue(matching.matches(result["files"][0], [target], "2025"))

    def test_target_directory_precedes_noise_and_direct_folder_miss_restarts_at_root(self):
        share = {"url": "https://pan.quark.cn/s/collection/folder/missing"}
        def folder(fid, name):
            return {"fid": fid, "file_name": name, "dir": True}
        folders = [folder(str(i), f"其他影片{i} 4K REMUX") for i in range(40)]
        folders.extend([folder("bonus", "花絮"), folder("target", "目标电影 (2025)")])
        def request(url, *args, **kwargs):
            if "/token?" in url:
                return {"data": {"stoken": "token"}}
            if "pdir_fid=missing" in url:
                rows = []
            elif "pdir_fid=0" in url:
                rows = folders
            else:
                rows = [{"fid": "file", "file_name": "正片.mp4", "size": 30_000_000},
                        {"fid": "other", "file_name": "正片.4K.mkv", "size": 40_000_000}]
            return {"data": {"list": rows}}
        with patch.object(search, "request", side_effect=request) as http:
            with self.assertRaises(search.IncompleteListing) as partial:
                search.files("quark", share, titles=["目标电影"], year="2025", max_videos=1)
            self.assertEqual(partial.exception.files[0]["folders"], ["目标电影 (2025)"])
            complete = search.files("quark", share, titles=["目标电影"], year="2025", max_videos=2)
            self.assertEqual(len(complete), 2)
            self.assertEqual(http.call_count, 4)

    def test_extended_ranking_and_renamed_duplicate(self):
        rows = [{"provider": "quark", "name": f"Film.1080p.REMUX.{i}.mkv", "resolution": "1080p",
                 "size": 500_000_000 + i} for i in range(28)]
        duplicate = {**rows[-1], "path": "owned", "name": "[转载]Film.1080p.REMUX.mkv"}
        cam = {**rows[-1], "name": "Film.4K.CAM.mkv", "resolution": "4K", "size": 999_000_000}
        self.assertEqual(engine.ranked([cam, rows[-1], duplicate]), [duplicate, cam])
        self.assertEqual(len(engine.ranked(rows)), 25)
        self.assertEqual(engine.ranked(rows, limit=5), engine.ranked(rows)[:5])

    def test_episode_constraints_precede_title_review(self):
        for name, reason in (
            ("Other.Show.S01E03.mkv", "episode"), ("Other.Show.S0202.mkv", "season"),
            ("Other.Show.1x03.mkv", "episode"), ("Other.Show.S01E03.花絮.mp4", "extra"),
            ("Other.Show.SP02.mkv", "season"), ("Other.Show.20250316.mp4", "date"),
            ("Other.Show.第03期.20250315.mp4", "episode"),
            ("Other.Show.S01E02.20250316.mp4", "date"), ("Other.Show.第03集.mp4", "episode"),
            ("Other.Show.第02集.mp4", "season_ambiguous"), ("Other.Show.S01E02.mkv", "title_mismatch"),
            ("S01E02.mkv", "title_missing"),
        ):
            with self.subTest(name=name):
                args = ({"name": name}, ["Example Show"], 1, 2, "2025-03-15", True)
                self.assertEqual(episodes.explain(*args), reason)
                self.assertFalse(episodes.matches(*args))

        for name, folder in (("Other.S01E02.mkv", "第二季"), ("Other.E02.mkv", "S02-S04")):
            self.assertEqual(episodes.explain({"name": name, "folders": [folder]}, ["Example Show"],
                                              1, 2, multi_season=True), "season")

    def test_release_year_and_adjacent_files_survive_traversal(self):
        titles = ["电影示例"]
        for edition in ("修复", "重制", "重映", "典藏", "洗版", "压制", "翻新"):
            self.assertEqual(matching.years(f"电影示例.1994.2025年{edition}版.mkv", titles), {"1994"})
        rows = []
        for year in (2023, 2024, 2025, 2026, 2027):
            name = f"电影示例.{year}.2160p.mkv"
            rows.append({"fid": str(year), "file_name": name, "size": 600 * 1024**2})
            expected = {0: "ok", 1: "year_adjacent", 2: "year"}[abs(year - 2025)]
            self.assertEqual(matching.explain({"name": name}, titles, "2025"), expected)
            self.assertEqual(matching.matches({"name": name}, titles, "2025"), year == 2025)
        for context in ({"folders": ["电影示例.2024"]}, {"share_note": "电影示例.2026"}):
            self.assertEqual(matching.explain({"name": "正片.mp4", **context}, titles, "2025"), "year_adjacent")
        with patch.object(search, "request", side_effect=[{"data": {"stoken": "token"}}, {"data": {"list": rows}}]):
            result = search.files("quark", {"url": "https://pan.quark.cn/s/editions"}, titles=titles, year="2025")
        self.assertEqual([row["file_id"] for row in result], ["2024", "2025", "2026"])

    def test_number_in_title_survives_a_late_english_alias(self):
        titles = ["2001太空漫游"]
        rows = [{"fid": str(i), "file_name": name, "size": 700_000_000} for i, name in enumerate([
            "2001.A.Space.Odyssey.1080p.mkv", "2001.A.Space.Odyssey.1984.1080p.mkv", "Other.Film.2001.mkv",
        ])]
        with patch.object(search, "request", side_effect=[{"data": {"stoken": "t"}}, {"data": {"list": rows}}]):
            files = search.files("quark", {"url": "https://pan.quark.cn/s/latealias"}, titles=titles, year="1968")
        self.assertEqual([x["file_id"] for x in files], ["0", "2"])
        self.assertNotEqual(grey_matcher.route_candidate(files[0], titles, "1968", None, None), "ok")
        titles.append("2001: A Space Odyssey")
        self.assertEqual([grey_matcher.route_candidate(x, titles, "1968", None, None) for x in files], ["ok", "year"])

    def test_attached_bonus_and_deferred_sibling_directories(self):
        for count, aliases, kept in ((4, ["Example Film"], 4), (5, [], 5), (5, ["Example Film"], 0)):
            with self.subTest(count=count, aliases=aliases):
                search.PAGE_CACHE.clear()
                search.TOKEN_CACHE.clear()
                folders = ["目标影片 4K 含花絮", "花絮", "Extras", "预告片", "特典", "番外篇"]
                folders.extend(f"Unlisted {i}" for i in range(count))
                visits = []
                def request(url, *args, **kwargs):
                    if "/token?" in url:
                        return {"data": {"stoken": "token"}}
                    if "pdir_fid=0" in url:
                        rows = [{"fid": f"d{i}", "dir": True, "file_name": name} for i, name in enumerate(folders)]
                    else:
                        index = next(i for i in range(len(folders)) if f"pdir_fid=d{i}&" in url)
                        visits.append(folders[index])
                        rows = [{"fid": str(index), "file_name": "目标影片.2025.mkv", "size": 7_000_000}]
                    return {"data": {"list": rows}}
                with patch.object(search, "request", side_effect=request):
                    result = search.files("quark", {"url": "https://pan.quark.cn/s/siblings"},
                                          titles=["目标影片", *aliases], year="2025")
                self.assertEqual(visits, [folders[0], *folders[6:6 + kept]])
                self.assertEqual(len(result), 1 + kept)
                self.assertTrue(matching.matches(result[0], ["目标影片"], "2025"))

    def test_search_funnel_counts_early_and_final_rejections_once(self):
        for kind, inputs, expected in (
            ("movie", [("目标影片.2025", 800), ("目标影片.2023", 501), ("目标影片.2024", 501),
                       ("目标影片.2026", 500), ("目标影片.2025.花絮", 800)],
             {"year": 1, "year_adjacent": 1, "extra": 1}),
            ("series", [("目标影片.S01E02", 200), ("其他.S02E02", 101), ("目标影片.第02集", 101),
                        ("目标影片.E02", 100), ("其他.S01E03", 200)],
             {"season": 1, "season_ambiguous": 1, "episode": 1}),
        ):
            with self.subTest(kind=kind), patch.object(search, "ENGINE") as bridge, \
                 patch.object(engine, "STATE", None), patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
                 patch.object(search, "SHARE_CACHE", search.OrderedDict()), \
                 patch.object(engine, "metadata", return_value={"name": "目标影片", "releaseInfo": "2025",
                     "videos": [{"season": 1, "episode": 2}, {"season": 2, "episode": 2}]}), \
                 patch.object(cloud, "api") as api, patch.object(cloud, "transfer") as transfer:
                rows = [{"fid": str(i), "file_name": name + ".mp4", "size": size * 1024**2}
                        for i, (name, size) in enumerate(inputs)]
                bridge.pansou.return_value = json.dumps({"complete": True, "merged_by_type": {
                    "quark": [{"url": f"https://pan.quark.cn/s/{kind}Private?pwd=abcd"}]}})
                stats = search.SearchStats()
                season, episode = (None, None) if kind == "movie" else (1, 2)
                with patch.object(search, "request", side_effect=[{"data": {"stoken": "secret"}}, {"data": {"list": rows}}]):
                    result = engine.versions(kind, "tmdb:224", season, episode, 0, 1, providers=["quark"], stats=stats)
                self.assertEqual([r["file_id"] for r in result["files"]], ["0"])
                report = stats.report()
                for private in ("Private", "abcd", "secret", "目标影片"):
                    self.assertNotIn(private, report)
                funnel = json.loads(report)["funnel"]
                self.assertEqual(funnel["raw_videos"], len(inputs))
                self.assertEqual(funnel["matched"], 1)
                self.assertEqual(funnel["rejected_hard"], 2)
                self.assertEqual(funnel["rejected_soft"], 2)
                hard, soft = ("year", "year_adjacent") if kind == "movie" else ("season", "season_ambiguous")
                self.assertEqual(funnel["rejected_" + hard], 1)
                self.assertEqual(funnel["rejected_" + soft], 2)
                self.assertEqual(funnel["rejected_large"], expected)
                api.assert_not_called()
                transfer.assert_not_called()

    def test_matching_corpus(self):
        for row in json.loads((ROOT / "tests/matching_corpus.json").read_text()):
            for group in ("accept", "reject"):
                for name in row.get(group, []):
                    with self.subTest(name=name, titles=row["titles"]):
                        item = dict(row, name=name)
                        if "season" in row:
                            code = episodes.explain(item, row["titles"], row["season"], row["episode"],
                                                    row.get("released", ""), row.get("multi", False))
                        else:
                            code = matching.explain(item, row["titles"], row["year"])
                        self.assertEqual(code == "ok", group == "accept", code)
        for text in ("全4季", "第1到4季", "S1到S4"):
            self.assertEqual(episodes.seasons(text), {1, 2, 3, 4})
        self.assertEqual(episodes.seasons("季4"), {4})

    def test_download_snapshot_survives_ticket_loss_and_does_not_record_play_history(self):
        original = {"provider": "quark", "file_id": "example", "name": "Example.S01E01.mkv",
                    "size": 123456, "media": "movie:tt123"}
        with patch.object(engine, "TICKETS", {"selected": (time.monotonic(), original)}):
            snapshot = engine.download_snapshot("selected")
            self.assertNotIn("media", json.loads(snapshot))
            self.assertIn("media", original)
            engine.TICKETS.clear()
            with patch.object(engine, "mint_if_connected", return_value="http://127.0.0.1:1234/tvcloud/new/stream") as mint:
                result = engine.mint_download(snapshot)
                ticket = mint.call_args.args[0]
                self.assertEqual(result, mint.return_value)
                self.assertEqual(engine.TICKETS[ticket][1]["file_id"], "example")
                self.assertNotIn("media", engine.TICKETS[ticket][1])

    def test_download_snapshot_rejects_unknown_providers(self):
        with self.assertRaises(ValueError):
            engine.mint_download(json.dumps({"provider": "unsupported"}))

    def setUp(self):
        search.PAGE_CACHE.clear()
        search.TOKEN_CACHE.clear()
        engine.OWNED_CACHE.clear()
        engine.PREPARED_META.clear()
        search.NETWORK = None
        search.ALI_SHARE_NEXT_REQUEST = 0

    def test_early_preview_precedes_alias_and_directory_completion(self):
        self.assertEqual(search.PREVIEW_DELAY, 1.8)
        release, scanned, published = Event(), Event(), Event()
        snapshots = []
        rows = [{"provider": "quark", "share_id": "preview", "file_id": str(i),
                 "name": f"电影示例.2025.1080p.{i}.mkv", "size": 6_000_000 + i,
                 "resolution": "1080p", "label": "1080p"} for i in range(5)]
        best = {**rows[0], "file_id": "best", "name": "电影示例.2025.2160p.REMUX.mkv", "size": 50_000_000,
                "resolution": "4K", "label": "4K"}
        def meta(base, *_):
            if base == engine.ALIASES:
                release.wait(7)
                return {"name": "Example Film"}
            return {"name": "电影示例", "releaseInfo": "2025", "imdb_id": "tt123"}
        def listing(*args):
            args[-1](rows)
            scanned.set()
            release.wait(7)
            return [*rows, best]
        class Observer:
            def publishCompletion(self, providers):
                self.completed = json.loads(providers)

            def isCancelled(self):
                return False
            def publish(self, payload):
                batch = json.loads(payload)
                if batch:
                    snapshots.append((time.monotonic(), batch))
                    published.set()
        with tempfile.TemporaryDirectory() as state, ThreadPoolExecutor(1) as pool, \
             patch.object(engine, "metadata", side_effect=meta), patch.object(engine, "access_for_search", return_value=""), \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()), patch.object(search, "ENGINE") as bridge, \
             patch.object(search, "cached_files", side_effect=listing):
            engine.init(state, None)
            search.ENGINE = bridge
            bridge.pansou.return_value = json.dumps({"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/preview"}]}, "complete": True})
            before = time.monotonic()
            task = pool.submit(engine.streams, "all", "movie", "tmdb:123", -1, -1, 0, Observer())
            try:
                self.assertTrue(scanned.wait(1))
                self.assertTrue(published.wait(5.5))
                self.assertFalse(task.done())
                self.assertGreaterEqual(snapshots[0][0] - before, 1.7)
                self.assertLess(snapshots[0][0] - before, 2.5)
                self.assertEqual(len(snapshots[0][1]), 5)
            finally:
                release.set()
            final = json.loads(task.result(timeout=2))
            # The final preview schedules a SQLite history write. Drain that
            # work before removing this temporary database.
            engine.RECORD_POOL.submit(lambda: None).result(timeout=3)
            self.assertEqual(len(final), 5)
            self.assertEqual(final[0]["name"], best["name"])
            old = {row["name"]: row["ticket"] for row in snapshots[0][1]}
            for row in final[1:]:
                self.assertEqual(row["ticket"], old[row["name"]])

    def test_resolved_alias_hits_cache_and_failed_drive_retries_independently(self):
        access, alias = Future(), Future()
        access.set_result("")
        alias.set_result({"name": "Example Film"})
        item = {"provider": "quark", "share_id": "q", "file_id": "file", "size": 6_000_000}
        calls = []
        def listing(provider, *_):
            calls.append(provider)
            if provider == "aliyun":
                raise TimeoutError()
            return [item]
        response = {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/q"}],
                                      "aliyun": [{"url": "https://www.alipan.com/s/a"}]}, "complete": True}
        with patch.object(search, "ENGINE") as bridge, patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
             patch.object(search, "cached_files", side_effect=listing):
            bridge.pansou.return_value = json.dumps(response)
            first = search.search(["电影示例"], access, None, 200, alias_task=alias)
            second = search.search(["电影示例"], access, None, 200, alias_task=alias)
            self.assertEqual(first["files"], second["files"])
            self.assertEqual(first["complete_providers"], ["quark"])
            self.assertEqual(calls.count("quark"), 1)
            self.assertEqual(calls.count("aliyun"), 2)
            count = bridge.pansou.call_count
            search.search(["电影示例"], access, None, 200, alias_task=alias, providers=["quark"])
            self.assertEqual(bridge.pansou.call_count, count)
            bridge.pansou.return_value = json.dumps({"error": "unavailable"})
            failed_retry = search.search(["电影示例"], access, None, 200, alias_task=alias)
            self.assertEqual(failed_retry["files"], [item])
            self.assertEqual(failed_retry["complete_providers"], ["quark"])

    def test_successful_provider_result_survives_other_provider_retry(self):
        q = {"provider": "quark", "share_id": "q", "file_id": "q", "name": "Movie.2025.mkv",
             "size": 6_000_000, "resolution": "1080p", "label": "1080p"}
        a = {**q, "provider": "aliyun", "share_id": "a", "file_id": "a"}
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "VERSIONS", {}), \
             patch.object(engine.time, "monotonic", return_value=100) as clock, \
             patch.object(engine, "versions", side_effect=[{"files": [q], "complete": False, "complete_providers": ["quark"]},
                                                         {"files": [a], "complete": True}]) as lookup:
            engine.init(state, None)
            engine.streams("all", "movie", "tmdb:12", -1, -1, 0)
            clock.return_value = 103
            rows = json.loads(engine.streams("all", "movie", "tmdb:12", -1, -1, 0))
            self.assertEqual({row["provider"] for row in rows}, {"quark", "aliyun"})
            self.assertEqual(lookup.call_args.kwargs["providers"], ["aliyun"])

    def test_single_drive_limits_requests_history_previews_and_cache_without_deleting_other_drive(self):
        name = "Example.Film.2024.2160p.REMUX.mkv"
        rows = [{"name": name, "provider": p, "share_id": p, "file_id": name,
                 **search.technical({"name": name, "size": 10_000_000})} for p in ("aliyun", "quark")]
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "VERSIONS", {}), \
             patch.object(engine, "metadata", return_value={"name": "Example Film", "releaseInfo": "2024"}), \
             patch.object(engine, "access_for_search", return_value="") as ali_access, \
             patch.object(engine, "owned_after_access", return_value=[]) as owned, \
             patch.object(engine.RECORD_POOL, "submit"), \
             patch.object(search, "search", return_value={"files": rows, "complete": True}) as query:
            engine.init(state, None)
            with engine.database() as db:
                db.execute("INSERT INTO choices VALUES (?,?,?)",
                           ("movie/tt9/-1/-1", matching.identifier(rows[0]), time.time()))
                engine.memory.record(db, None, "movie/tt9", "tt9", -1, -1, rows, played=True)
            args = ("all", "movie", "tt9", -1, -1, 0)
            first = json.loads(engine.streams(*args, only_provider="aliyun"))
            self.assertEqual([(r["provider"], r["wasLastWatched"]) for r in first], [("aliyun", True)])
            self.assertEqual(query.call_args.kwargs["providers"], ("aliyun",))
            ali_access.reset_mock()
            owned.reset_mock()
            published, completed = [], []

            class Observer:
                def isCancelled(self):
                    return False

                def publish(self, payload):
                    published.extend(json.loads(payload))

                def publishCompletion(self, providers):
                    completed.extend(json.loads(providers))

            single = json.loads(engine.streams(*args, observer=Observer(), only_provider="quark"))
            self.assertEqual(query.call_args.kwargs["providers"], ("quark",))
            self.assertEqual(set(query.call_args.kwargs["known"]), {("quark", "quark", "")})
            self.assertEqual([(r["provider"], r["wasLastWatched"]) for r in single], [("quark", False)])
            self.assertEqual({r["provider"] for r in published}, {"quark"})
            self.assertEqual(set(completed), {"quark"})
            ali_access.assert_not_called()
            owned.assert_not_called()
            restored = json.loads(engine.streams(*args))
            self.assertEqual({r["provider"] for r in restored}, {"aliyun", "quark"})
            self.assertEqual([r["provider"] for r in restored if r["wasLastWatched"]], ["aliyun"])
            self.assertEqual(query.call_count, 2)
            with self.assertRaises(ValueError):
                engine.streams(*args, only_provider="unknown")

    def test_flat_personal_films_and_episodes_keep_their_own_subtitles(self):
        folder = [{"type": "folder", "file_id": "films", "name": "影视"}]
        files = [{"file_id": name, "name": name, "size": 1000 if name.endswith("srt") else 7_000_000}
                 for name in ("电影示例.2025.mkv", "电影示例.2025.zh.srt", "剧集示例.S02E03.mkv",
                              "剧集示例.S02E03.zh.srt", "其他.S02E03.mkv", "zh.en.srt")]
        for title, year, season, filename in (("电影示例", "2025", None, "电影示例.2025"),
                                               ("剧集示例", "", 2, "剧集示例.S02E03")):
            with patch.object(engine, "owned_listing", side_effect=[folder, files]):
                rows = engine.owned([title], year, season, time.monotonic() + 5)
                self.assertEqual([r["name"] for r in rows], [filename + ".mkv"])
                self.assertEqual([r["name"] for r in rows[0]["subtitles"]], [filename + ".zh.srt"])

    def test_startup_cleanup_skips_hidden_drive_until_preferences_are_restored(self):
        with tempfile.TemporaryDirectory() as state:
            engine.init(state, None)
            with engine.database() as db:
                db.executemany("INSERT INTO transfers VALUES (?,?,?,?,?,?,?)",
                               [(str(i), "aliyun", str(i), "folder", "movie", 6_000_000, i) for i in range(15)] +
                               [("selected", "quark", "selected", "folder", "movie", 6_000_000, 20)])
            with patch.object(search, "ENGINE") as bridge, patch.object(cloud, "remove_copy", return_value=True) as remote:
                bridge.onlyDrive.return_value = "quark"
                engine.cleanup()
                remote.assert_called_once_with("quark", "selected", "folder", "selected", "movie", 6_000_000)
                bridge.onlyDrive.return_value = None
                remote.reset_mock()
                engine.cleanup()
                self.assertEqual(remote.call_count, 15)
                self.assertTrue(all(call.args[0] == "aliyun" for call in remote.call_args_list))

    def test_failed_cleanup_batch_leaves_room_for_other_due_copies(self):
        with tempfile.TemporaryDirectory() as state:
            engine.init(state, None)
            with engine.database() as db:
                db.executemany("INSERT INTO transfers VALUES (?,?,?,?,?,?,?)",
                               [(str(i), "quark", str(i), "folder", "movie", 6_000_000, i) for i in range(16)])
            def remove(provider, key, *args):
                if int(key) % 2:
                    raise OSError("unavailable")
                return key == "14"
            with patch.object(cloud, "remove_copy", side_effect=remove) as remote:
                engine.cleanup()
                self.assertEqual(remote.call_count, 15)
                engine.cleanup()
                self.assertEqual(remote.call_args.args[1], "15")
                self.assertEqual(remote.call_count, 16)
            with engine.database() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM transfers").fetchone()[0], 15)

    def test_ali_tv_requires_relay_consent_before_any_network_request(self):
        with patch.object(cloud, "BRIDGE") as bridge, patch.object(cloud, "authenticated") as network:
            bridge.aliTvConsent.return_value = False
            for path, body in (("/v2/qrcode", {}), ("/v4/token", {"code": "example"}),
                               ("/v4/token", {"refresh_token": "example"})):
                with self.assertRaises(cloud.SessionExpired):
                    cloud.ali_tv_request(path, body)
            network.assert_not_called()

    def test_personal_directory_cache_is_bounded_by_account_and_deadline(self):
        def listing(_provider, parent, *_):
            if parent == "root":
                return [{"type": "folder", "file_id": "films", "name": "影视"}]
            if parent == "films":
                return [{"type": "folder", "file_id": "movie", "name": "电影示例"}]
            return [{"file_id": "video", "name": "电影示例.2025.mkv", "size": 6_000_000}]
        with patch.object(cloud, "listing", side_effect=listing) as read:
            deadline = time.monotonic() + 5
            for _ in range(2):
                self.assertEqual(len(engine.owned(["电影示例"], "2025", None, deadline, account="account-a")), 1)
            self.assertEqual(read.call_count, 3)
            engine.owned(["电影示例"], "2025", None, deadline, account="account-b")
            self.assertEqual(read.call_count, 6)
        with patch.object(cloud, "listing", side_effect=TimeoutError()):
            with self.assertRaises(TimeoutError):
                engine.owned_listing("incomplete", deadline, "account-a", None)
            self.assertNotIn(("account-a", "incomplete"), engine.OWNED_CACHE)
        with patch.object(engine, "owned_listing", side_effect=[
            [{"type": "folder", "file_id": "films", "name": "影视"}],
            [{"type": "folder", "file_id": str(i), "name": "电影示例"} for i in range(31)],
            *([[]] * 30),
        ]):
            with self.assertRaises(search.IncompleteListing):
                engine.owned(["电影示例"], "2025", None, deadline, account="account-a")

    def test_detail_metadata_is_reused_without_another_metadata_request(self):
        meta = {"name": "节目示例", "releaseInfo": "2025", "videos": [{"season": 2, "episode": 3, "released": "2025-01-01"}]}
        with patch.object(search, "index_task") as index, patch.object(engine, "metadata") as remote:
            engine.preload_index("series", "tmdb:123", json.dumps(meta))
            self.assertEqual(engine.search_metadata("series", "tmdb:123", 1), meta)
            remote.assert_not_called()
            index.assert_called_once_with(meta["name"], prefetch=True)

    def test_native_search_transport_preserves_http_status_and_retry_after(self):
        def transport(url, body, headers, timeout):
            self.assertEqual(timeout, 1500)
            self.assertEqual(json.loads(body), {"share_id": "example"})
            return json.dumps({"status": 429, "headers": {"retry-after": "2"},
                               "body": '{"code":"TooManyRequests"}'})
        with patch.object(search, "NETWORK", transport):
            with self.assertRaises(HTTPError) as error:
                search.request("https://api.aliyundrive.com/test", {"share_id": "example"}, timeout=1.5)
            self.assertEqual(error.exception.code, 429)
            self.assertEqual(error.exception.headers.get("Retry-After"), "2")
            self.assertEqual(json.load(error.exception), {"code": "TooManyRequests"})

    def test_ali_share_requests_share_pacing_and_retry_after(self):
        clock, starts = [100.0], []
        headers = Message()
        headers["Retry-After"] = "2"
        responses = [HTTPError("https://api.aliyundrive.com/test", 429, "limited", headers, io.BytesIO(b"{}")), {}, {}]
        def request(*args, **kwargs):
            starts.append(clock[0])
            reply = responses.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        def sleep(seconds):
            clock[0] += seconds
        with patch.object(search.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(search.time, "sleep", side_effect=sleep), \
             patch.object(search, "request", side_effect=request):
            search.ali_share_request("https://api.aliyundrive.com/test", {}, {}, 120)
            search.ali_share_request("https://api.aliyundrive.com/other", {}, {}, 120)
        self.assertEqual(starts, [100, 102, 102.5])

    def test_ali_share_listing_uses_the_current_share_api_and_pages(self):
        share = {"url": "https://www.alipan.com/s/movie", "password": "code"}
        video = {"file_id": "video", "name": "电影示例.2024.2160p.mkv", "size": 20_000_000}
        subtitle = {"file_id": "sub", "name": "电影示例.2024.2160p.chs.ass", "size": 4000}
        with patch.object(search, "ali_share_request", side_effect=[
            {"share_token": "share-session"}, {"items": [video], "next_marker": "page-two"},
            {"items": [subtitle], "next_marker": ""}
        ]) as request:
            rows = search.files("aliyun", share, deadline=time.monotonic() + 5)
        self.assertEqual(rows[0]["file_id"], "video")
        self.assertEqual([s["file_id"] for s in rows[0]["subtitles"]], ["sub"])
        self.assertEqual(request.call_args_list[0].args[0], "https://api.alipan.com/v2/share_link/get_share_token")
        self.assertEqual(request.call_args_list[0].args[1]["share_pwd"], "code")
        self.assertEqual(request.call_args_list[-1].args[0], "https://api.alipan.com/adrive/v3/file/list")
        self.assertEqual(request.call_args_list[-1].args[1]["marker"], "page-two")
        self.assertEqual(request.call_args_list[-1].args[2]["X-Canary"], "client=web,app=share,version=v2.3.1")
        self.assertEqual(request.call_args_list[-1].args[2]["X-Share-Token"], "share-session")

    def test_share_sidecar_from_a_later_folder_reaches_the_active_player(self):
        share = {"url": "https://pan.quark.cn/s/example"}
        data = b"1\n00:00:01,000 --> 00:00:02,000\nSubtitle"
        pages = [{"data": {"stoken": "token"}}, {"data": {"list": [
            {"fid": "v", "file_name": "Example.S01E01.mkv", "size": 20_000_000},
            {"fid": "folder", "file_name": "Subs", "dir": True}]}}, {"data": {"list": [
            {"fid": "s", "file_name": "Example.S01E01.zh-CN.srt", "size": len(data)},
            {"fid": "wrong", "file_name": "Example.S01E02.zh-CN.srt", "size": 100}]}}]
        snapshots = []
        with patch.object(search, "request", side_effect=pages), patch.object(cloud, "transfer") as copy:
            rows = search.files("quark", share, on_files=snapshots.append)
            tickets = json.loads(engine.stream_rows("all", "series/test/1/1", rows, {}))
            copy.assert_not_called()
        self.assertNotIn("subtitles", snapshots[0][0])
        self.assertEqual([s["file_id"] for s in rows[0]["subtitles"]], ["s"])
        self.assertIn("外挂字幕 1 条", tickets[0]["label"])
        ticket = tickets[0]["ticket"]
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "start_cleanup"), \
             patch.object(cloud, "transfer", side_effect=lambda item, key, journal, check_active: (item["file_id"], "dest", True)) as copy, \
             patch.object(cloud, "playback", return_value=("https://media.quark.cn/file", {})), \
             patch.object(engine, "open_media", return_value=io.BytesIO(data)):
            engine.init(state, None)
            url = engine.mint(ticket)
            try:
                tracks = json.loads(engine.playback_subtitles(url))
                self.assertEqual([s["name"] for s in tracks], ["Example.S01E01.zh-CN.srt"])
                self.assertEqual(copy.call_count, 1)
                with urlopen(tracks[0]["url"]) as reply:
                    self.assertEqual(reply.read(), data)
                self.assertEqual(copy.call_args.args[0]["file_id"], "s")
                self.assertNotIn(ticket, engine.RECORDED)
            finally:
                engine.SERVER.shutdown()
                engine.SERVER.server_close()
                engine.SERVER = None

    def test_ali_shared_cooldown_respects_the_query_deadline(self):
        with patch.object(search, "ALI_SHARE_NEXT_REQUEST", 120), \
             patch.object(search.time, "monotonic", return_value=100), \
             patch.object(search.time, "sleep") as sleep, patch.object(search, "request") as request:
            with self.assertRaises(TimeoutError):
                search.ali_share_request("https://api.aliyundrive.com/test", {}, {}, 110)
        request.assert_not_called()
        sleep.assert_not_called()

    def test_unavailable_ali_shares_are_not_queried_again_on_refresh(self):
        share = {"url": "https://www.alipan.com/s/closed"}
        for code in ("ShareLink.Cancelled", "ShareLink.Expired", "NotFound.ShareLink", "ShareLink.Forbidden"):
            with self.subTest(code=code), patch.object(search, "SHARE_CACHE", search.OrderedDict()), \
                 patch.object(search, "NETWORK", return_value=json.dumps({
                     "status": 400, "headers": {}, "body": json.dumps({"code": code})
                 })) as network:
                search.ALI_SHARE_NEXT_REQUEST = 0
                for _ in range(2):
                    self.assertEqual(search.cached_files("aliyun", share, "", None, 200, time.monotonic() + 5), [])
                network.assert_called_once()

    def test_temporary_ali_errors_and_wrong_passwords_are_retryable(self):
        share = {"url": "https://www.alipan.com/s/retry"}
        for status, code in ((400, "ShareLink.InvalidPassword"), (401, "AccessTokenInvalid"),
                             (429, "TooManyRequests"), (500, "InternalError")):
            def failure(*args, **kwargs):
                raise HTTPError(share["url"], status, "failure", Message(),
                                io.BytesIO(json.dumps({"code": code}).encode()))
            with self.subTest(status=status), patch.object(search, "SHARE_CACHE", search.OrderedDict()) as cache, \
                 patch.object(search, "files", side_effect=failure) as files:
                for _ in range(2):
                    with self.assertRaises(HTTPError) as caught:
                        search.cached_files("aliyun", share, "", None, 200, time.monotonic() + 5)
                    self.assertEqual(json.load(caught.exception), {"code": code})
                self.assertFalse(cache)
                self.assertEqual(files.call_count, 2)

    def test_chinese_imax_edition_keeps_the_movie_identity(self):
        name = "[小体积]星际穿越.IMAX版.2014.BD1080p.国英双语.特效中英双字.mp4"
        titles = ["星际穿越", "Interstellar"]
        self.assertTrue(matching.matches({"name": name}, titles, "2014"))
        self.assertFalse(matching.matches({"name": name}, titles, "2013"))
        self.assertFalse(matching.matches({"name": name.replace("星际穿越", "星际穿越2")}, titles, "2014"))

    def test_share_scan_starts_before_english_metadata_finishes(self):
        scanned = Event()
        item = {"provider": "quark", "share_id": "fast", "file_id": "file", "size": 6_000_000,
                "name": "Example.Film.2025.mkv", "resolution": "1080p", "label": "1080p"}

        def metadata(base, *_):
            if base == engine.ALIASES:
                self.assertTrue(scanned.wait(1), "English metadata blocked the primary scan")
                return {"name": "Example Film"}
            return {"name": "电影示例", "imdb_id": "tt123", "releaseInfo": "2025"}

        def lookup(*_):
            scanned.set()
            return [item]

        with patch.object(engine, "metadata", side_effect=metadata), \
             patch.object(engine, "access_for_search", return_value=""), \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
             patch.object(search, "ENGINE") as bridge, patch.object(search, "cached_files", side_effect=lookup):
            bridge.pansou.return_value = json.dumps({"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/fast"}]}, "complete": True})
            result = engine.versions("movie", "tmdb:1", None, None, 0, 1)
            self.assertEqual(result["files"], [item])
            self.assertCountEqual([call.args[0] for call in bridge.pansou.call_args_list], ["电影示例", "Example Film"])

    def test_cancelled_search_does_not_scan_queued_shares(self):
        started, release, cancelled = Event(), Event(), Event()
        access = Future()
        access.set_result("")

        def files(*_, **kwargs):
            started.set()
            release.wait(2)
            return []

        with ThreadPoolExecutor(1) as shares, ThreadPoolExecutor(1) as queries, \
             patch.object(search, "SHARE_POOLS", {"quark": shares}), \
             patch.object(search, "ENGINE") as bridge, patch.object(search, "files", side_effect=files) as listing:
            bridge.pansou.return_value = json.dumps({"merged_by_type": {"quark": [
                {"url": f"https://pan.quark.cn/s/cancel{i}"} for i in range(5)]}, "complete": True})
            task = queries.submit(search.search, ["cancel"], access, None, 200, cancelled=cancelled.is_set)
            try:
                self.assertTrue(started.wait(1))
                cancelled.set()
                with self.assertRaises(search.concurrent.futures.CancelledError):
                    task.result(timeout=1)
            finally:
                release.set()
            shares.shutdown(wait=True)
            self.assertEqual(listing.call_count, 1)

    def test_failed_directory_retry_reuses_only_successful_pages(self):
        counts = {"root": 0, "child": 0}
        def request(url, *_args, **_kwargs):
            if "/token?" in url:
                return {"data": {"stoken": "token"}}
            parent = "child" if "pdir_fid=child" in url else "root"
            counts[parent] += 1
            if parent == "child" and counts[parent] == 1:
                raise TimeoutError()
            rows = [{"fid": parent, "file_name": parent + ".mkv", "size": 6_000_000}]
            if parent == "root":
                rows.append({"fid": "child", "file_name": "folder", "dir": True})
            return {"data": {"list": rows}, "metadata": {"_total": len(rows)}}

        with patch.object(search, "request", side_effect=request), patch.object(search, "SHARE_CACHE", search.OrderedDict()):
            args = ("quark", {"url": "https://pan.quark.cn/s/retry"}, "", None, 200, time.monotonic() + 5)
            with self.assertRaises(search.IncompleteListing):
                search.cached_files(*args)
            self.assertEqual(len(search.cached_files(*args)), 2)
            self.assertEqual(counts, {"root": 1, "child": 2})

    def test_late_index_results_arrive_without_restarting_upstream_search(self):
        access = Future()
        access.set_result("")
        low = {"provider": "quark", "share_id": "low", "file_id": "low", "size": 6_000_000}
        high = {**low, "share_id": "high", "file_id": "high", "size": 20_000_000}
        initial = {"quark": [{"url": "https://pan.quark.cn/s/low"}]}
        final = {"quark": [*initial["quark"], {"url": "https://pan.quark.cn/s/high"}]}
        batches = []
        with patch.object(search, "ENGINE") as bridge, \
             patch.object(search, "INDEX_POLL_INTERVAL", .01), \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
             patch.object(search, "cached_files", side_effect=lambda _, share, *_args:
                          [high if share["url"].endswith("high") else low]) as lookup:
            bridge.pansou.return_value = json.dumps({"merged_by_type": initial, "complete": False, "pending": True})
            bridge.pansouSnapshot.return_value = json.dumps({"merged_by_type": final, "complete": True, "pending": False})
            result = search.search(["Example Film"], access, None, 200, lambda provider, rows: batches.append((provider, rows)))
        self.assertTrue(result["complete"])
        self.assertEqual(result["files"], [high, low])
        self.assertEqual(batches, [("aliyun", []), ("quark", [high, low])])
        bridge.pansou.assert_called_once_with("Example Film")
        bridge.pansouSnapshot.assert_called_once_with("Example Film")
        self.assertEqual(lookup.call_count, 2)

    def test_incomplete_index_keeps_results_and_allows_retry(self):
        access = Future()
        access.set_result("")
        item = {"provider": "quark", "share_id": "example", "file_id": "file", "size": 6_000_000}
        groups = {"quark": [{"url": "https://pan.quark.cn/s/example"}]}
        with patch.object(search, "ENGINE") as bridge, \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()) as cache, \
             patch.object(search, "cached_files", return_value=[item]):
            bridge.pansou.side_effect = [
                json.dumps({"merged_by_type": groups, "complete": False, "pending": False}),
                json.dumps({"merged_by_type": groups, "complete": True, "pending": False}),
            ]
            partial = search.search(["Example Film"], access, None, 200)
            self.assertEqual(partial["files"], [item])
            self.assertFalse(partial["complete"])
            self.assertFalse(cache)
            self.assertTrue(search.search(["Example Film"], access, None, 200)["complete"])
            bridge.pansouSnapshot.assert_not_called()
            self.assertEqual(bridge.pansou.call_count, 2)

    def test_pending_index_stops_at_query_deadline_without_caching_partial_hits(self):
        access = Future()
        access.set_result("")
        item = {"provider": "quark", "share_id": "example", "file_id": "file", "size": 6_000_000}
        response = json.dumps({"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/example"}]},
                               "complete": False, "pending": True})
        with patch.object(search, "ENGINE") as bridge, patch.object(search, "QUERY_TIMEOUT", .05), \
             patch.object(search, "INDEX_POLL_INTERVAL", .01), \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()) as cache, \
             patch.object(search, "cached_files", return_value=[item]):
            bridge.pansou.return_value = bridge.pansouSnapshot.return_value = response
            result = search.search(["Example Film"], access, None, 200)
        self.assertEqual(result["files"], [item])
        self.assertFalse(result["complete"])
        self.assertIn({"provider": "index", "error": "TimeoutError"}, result["errors"])
        self.assertFalse(cache)
        bridge.pansou.assert_called_once()

    def test_incomplete_nonempty_versions_expire_quickly(self):
        item = {"provider": "quark", "share_id": "share", "file_id": "id", "size": 6_000_000,
                "name": "Example Film 2024.mp4", "resolution": "1080p", "label": "1080p"}
        high = {**item, "file_id": "4k", "name": "Example Film 2024 2160p.mp4", "resolution": "4K"}
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "VERSIONS", {}), \
             patch.object(engine, "versions", side_effect=[{"files": [item], "complete": False},
                          {"files": [high, item], "complete": True}]) as query, \
             patch.object(engine.time, "monotonic", return_value=100) as clock:
            engine.init(state, None)
            args = ("quark", "movie", "tmdb:2", -1, -1, 0)
            self.assertEqual(len(json.loads(engine.streams(*args))), 1)
            clock.return_value = 101
            self.assertEqual(len(json.loads(engine.streams(*args))), 1)
            clock.return_value = 103
            self.assertEqual(len(json.loads(engine.streams(*args))), 2)
            self.assertEqual(query.call_count, 2)

    def test_share_lookup_prioritizes_higher_quality(self):
        access = Future()
        access.set_result("")
        shares = [{"url": f"https://pan.quark.cn/s/{index}", "note": note} for index, note in enumerate([
            "Example Film 1080p", "Example Film 2160p WEB-DL", "Example Film 2160p BluRay REMUX HDR",
        ])]
        order = []
        with ThreadPoolExecutor(1) as pool, patch.object(search, "SHARE_POOLS", {"quark": pool}), \
             patch.object(search, "ENGINE") as bridge, \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
             patch.object(search, "cached_files", side_effect=lambda _, share, *_args: order.append(share["note"]) or []):
            bridge.pansou.return_value = json.dumps({"merged_by_type": {"quark": shares}, "complete": True})
            search.search(["Example Film"], access, None, 200)
        self.assertEqual(order, [row["note"] for row in reversed(shares)])

    def test_truncated_listing_preserves_files_without_caching(self):
        share = {"url": "https://pan.quark.cn/s/example"}
        folders = [{"dir": True, "fid": str(index), "file_name": name} for index, name in enumerate([
            "1080p", "2160p WEB-DL", "2160p BluRay REMUX HDR",
        ])]
        responses = [{"data": {"stoken": "token"}}, {"data": {"list": folders}},
                     {"data": {"list": [{"fid": "video", "file_name": "Example Film 2160p.mkv", "size": 20_000_000}]}}]
        with patch.object(search, "SHARE_CACHE", search.OrderedDict()) as cache, \
             patch.object(search, "request", side_effect=responses) as request:
            with self.assertRaises(search.IncompleteListing) as caught:
                search.cached_files("quark", share, "", None, 1, time.monotonic() + 5)
        self.assertEqual(caught.exception.files[0]["folders"], [folders[-1]["file_name"]])
        self.assertIn("pdir_fid=2", request.call_args.args[0])
        self.assertFalse(cache)
        access = Future()
        access.set_result("")
        with patch.object(search, "ENGINE") as bridge, \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()) as cache, \
             patch.object(search, "cached_files", side_effect=caught.exception):
            bridge.pansou.return_value = json.dumps({"merged_by_type": {"quark": [share]}, "complete": True})
            result = search.search(["Example Film"], access, None, 200)
        self.assertEqual(result["files"], caught.exception.files)
        self.assertFalse(result["complete"])
        self.assertFalse(any(key[0] == "quark" for key in cache))

    def test_alias_notes_share_one_file_listing_and_keep_current_matching_context(self):
        share = {"url": "https://pan.quark.cn/s/example", "note": "Example Film 2024"}
        item = {"provider": "quark", "share_id": "example", "file_id": "video", "share_note": share["note"]}
        with patch.object(search, "SHARE_CACHE", search.OrderedDict()), \
             patch.object(search, "files", return_value=[item]) as listing:
            deadline = time.monotonic() + 5
            self.assertEqual(search.cached_files("quark", share, "", None, 200, deadline), [item])
            current = search.cached_files("quark", {**share, "note": "电影示例 2024"}, "", None, 200, deadline)
        listing.assert_called_once()
        self.assertEqual(current[0]["share_note"], "电影示例 2024")
        self.assertEqual(item["share_note"], "Example Film 2024")

    def test_original_dimensions_take_precedence_over_filename_resolution(self):
        self.assertEqual(search.technical({"name": "Film.4K.mkv", "video_height": 1080, "video_width": 1920})["resolution"], "1080p")
        self.assertEqual(search.technical({"name": "Film.1080p.mkv", "video_height": 1608, "video_width": 3840})["resolution"], "4K")
        self.assertEqual(search.technical({"name": "Film.2160p.mkv"})["resolution"], "4K")

    def test_later_page_failure_preserves_verified_files(self):
        video = {"fid": "video", "file_name": "Example Film 1080p.mkv", "size": 10_000_000}
        with patch.object(search, "SHARE_CACHE", search.OrderedDict()) as cache, \
             patch.object(search, "request", side_effect=[{"data": {"stoken": "token"}},
                          {"data": {"list": [video]}, "metadata": {"_total": 201}}, OSError("offline")]):
            with self.assertRaises(search.IncompleteListing) as caught:
                search.cached_files("quark", {"url": "https://pan.quark.cn/s/example"}, "", None, 200, time.monotonic() + 5)
        self.assertEqual(caught.exception.files[0]["file_id"], "video")
        self.assertFalse(cache)

    def test_source_audio_and_channels_are_displayed_from_filenames(self):
        cases = {
            "Film.2024.TrueHD.Atmos.7.1.mkv": "TrueHD Atmos 7.1",
            "Film.2024.DTS-HD.MA.5.1.mkv": "DTS-HD MA 5.1",
            "Film.2024.DTS-HD.Master.Audio.7.1.mkv": "DTS-HD MA 7.1",
            "Film.2024.DTS_HD_HRA_7_1.mkv": "DTS-HD HRA 7.1",
            "Film.2024.DTS-X.7.1.4.mkv": "DTS:X 7.1.4",
            "Film.2024.DTS.5.1.mkv": "DTS 5.1",
            "Film.2024.DDP5.1.Atmos.mkv": "E-AC-3 Atmos 5.1",
            "Film.2024.DD+5.1.mkv": "E-AC-3 5.1",
            "Film.2024.E-AC-3.5.1.2.mkv": "E-AC-3 5.1.2",
            "Film.2024.AC3.5.1.mkv": "AC-3 5.1",
            "Film.2024.AAC2.0.mkv": "AAC 2.0",
            "Film.2024.HE-AAC.2.0.mkv": "HE-AAC 2.0",
            "Film.2024.FLAC.6CH.mkv": "FLAC 6ch",
            "Film.2024.LPCM.8声道.mkv": "LPCM 8ch",
            "Film.2024.TrueHD.7.1.DTS.5.1.mkv": "TrueHD / DTS 7.1 / 5.1",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertIn(expected + "（文件名标注）", search.technical({"name": name})["label"])
        for name in ["Film.2024.2160p.x265.10bit.mkv", "Atmospheric.2024.1080p.mkv", "Film.2024.5.1.mkv"]:
            self.assertNotIn("文件名标注", search.technical({"name": name})["label"])
        self.assertEqual(search.technical({"name": "Film.2160p.HEVC.HDR.DV.mkv"})["label"],
                         "4K · HDR（文件名标注） · 杜比视界（文件名标注）")

    def test_movie_title_format_combinations(self):
        for title in ("电影示例", "Example Film", "1917", "1984", "2001: A Space Odyssey", "The Sample"):
            for separator in (" ", ".", "_", "-", "·"):
                for wrapper in ("{}", "[{}]", "【{}】", "({})"):
                    name = "[Group]" + wrapper.format(title.replace(" ", separator)) + separator + "2024.1080p.mkv"
                    with self.subTest(name=name):
                        self.assertTrue(matching.matches({"name": name}, [title], "2024"))

    def test_movie_identity_boundaries_and_context(self):
        accepted = [
            {"name": "[Example Film].2024.1080p.mkv"},
            {"name": "[Group][Example Film].2024.1080p.mkv"},
            {"name": "[Group][Example Film (2024)].1080p.mkv"},
            {"name": "2024.Example.Film.1080p.mkv"},
            {"name": "Example.Film.2024.1080p.mkv", "folders": ["2025 movies"]},
            {"name": "00001.m2ts", "folders": ["Example Film (2024)", "BDMV", "STREAM"]},
            {"name": "movie.mp4", "folders": ["Example Film (2024)"]},
            {"name": "Ｅｘａｍｐｌｅ．Ｆｉｌｍ．２０２４．１０８０ｐ.mkv"},
            {"name": "Example.Film.Director's.Cut.2024.1080p.mkv"},
            {"name": "Example.Film.Extended.2024.1080p.mkv"},
        ]
        rejected = [
            {"name": "Example.Film.2.2024.mkv", "folders": ["Example Film (2024)"]},
            {"name": "Other.Film.2024.mkv", "folders": ["Example Film (2024)"]},
            {"name": "Example.Film.2023.mkv", "folders": ["Example Film (2024)"]},
            {"name": "Example.Film.2024.sample.mkv"},
            {"name": "Example.Film.2024.mkv", "folders": ["trailers"]},
            {"name": "movie.mp4", "folders": ["Example Film 2 (2024)"]},
            {"name": "00001.m2ts", "folders": ["Example Film (2023)", "BDMV", "STREAM"]},
        ]
        for wanted, rows in ((True, accepted), (False, rejected)):
            for item in rows:
                with self.subTest(item=item):
                    self.assertEqual(matching.matches(item, ["Example Film"], "2024"), wanted)
        for title in ("The Sample", "The HDR Effect", "1917", "2001: A Space Odyssey"):
            with self.subTest(title=title):
                self.assertTrue(matching.matches({"name": f"{title}.2024.1080p.mkv"}, [title], "2024"))
        self.assertTrue(matching.matches({"name": "银翼杀手2049 4K原盘.mkv"}, ["银翼杀手2049"], "2017"))
        self.assertFalse(matching.matches({"name": "Someone.2024.mkv"}, ["One"], "2024"))

    def test_episode_identity_numbers_ranges_and_extras(self):
        cases = [
            ("Example.Show.S01E01.mkv", [], "Example Show", 1, 1, True),
            ("Example.Show.S01.E01.mkv", [], "Example Show", 1, 1, True),
            ("Example.Show.S01E01-E03.mkv", [], "Example Show", 1, 2, True),
            ("Example.Show.S01E01E03.mkv", [], "Example Show", 1, 2, False),
            ("Example.Show.S01E01E03.mkv", [], "Example Show", 1, 3, True),
            ("Example.Show.S01E01-1080p.mkv", [], "Example Show", 1, 2, False),
            ("Example.Show.S01E01-1080p.mkv", [], "Example Show", 1, 1, True),
            ("Example.Show.S01E01.trailer.mkv", [], "Example Show", 1, 1, False),
            ("Example.Show.S01E01.mkv", ["预告片"], "Example Show", 1, 1, False),
            ("The.Sample.Show.S01E01.mkv", [], "The Sample Show", 1, 1, True),
            ("Dark.Matter.S01E01.mkv", [], "Dark", 1, 1, False),
            ("Someone.S01E01.mkv", [], "One", 1, 1, False),
            ("Example.Show.2.S01E01.mkv", ["Example Show"], "Example Show", 1, 1, False),
            ("示例剧2.S01E01.mkv", [], "示例剧", 1, 1, False),
            ("示例剧第三集.mkv", [], "示例剧", 1, 3, True),
            ("示例剧第1集.mkv", ["第二季"], "示例剧", 2, 1, True),
            ("03.mkv", ["Example Show", "Season 2"], "Example Show", 2, 3, True),
            ("Example.Show.S0103.mkv", [], "Example Show", 1, 3, True),
            ("Example.Show.1x03.mkv", [], "Example Show", 1, 3, True),
            ("Example.Show.EP.03.mkv", [], "Example Show", 1, 3, True),
            ("Example.Show.S00E01.mkv", [], "Example Show", 0, 1, True),
            ("Example.Show.SP01.mkv", [], "Example Show", 0, 1, True),
            ("Example.Show.S01E01.mkv", [], "Example Show", 0, 1, False),
            ("Example.Show.S01E01.mkv", [], "Example Show", 1, 0, False),
        ]
        for name, folders, title, season, episode, wanted in cases:
            with self.subTest(name=name, season=season, episode=episode):
                self.assertEqual(episodes.matches({"name": name, "folders": folders}, [title], season, episode), wanted)
        self.assertEqual(episodes.number("二〇二"), 202)
        self.assertEqual(episodes.number("一千零二"), 1002)
        self.assertEqual(episodes.seasons("S01-S02 2024-3-5"), {1, 2})
        self.assertEqual(episodes.seasons("第1-3季"), {1, 2, 3})
        self.assertEqual(episodes.dates("2024-02-30"), set())
        self.assertTrue(episodes.matches({"name": "Example.Show.20240229.mkv"}, ["Example Show"], 1, 1, "2024-02-29"))
        self.assertFalse(episodes.matches({"name": "Example.Show.20240229.mkv"}, ["Example Show"], 1, 1, "2024-03-01"))
        self.assertFalse(episodes.matches({"name": "Example.Show.20240229.mkv", "folders": ["Season 2"]},
                                         ["Example Show"], 1, 1, "2024-02-29"))

    def test_series_without_a_selected_episode_does_not_search(self):
        with patch.object(engine, "metadata") as meta:
            self.assertEqual(engine.versions("series", "tt1", None, None, 0, 0), {"files": [], "complete": True})
            self.assertEqual(engine.versions("series", "tt1", 1, 0, 0, 0), {"files": [], "complete": True})
        meta.assert_not_called()

    def test_season_and_rank(self):
        for row in BASELINE["episodeCases"]:
            with self.subTest(row=row):
                self.assertEqual(episodes.matches(row, BASELINE["episodeTitles"], row["season"], row["episode"],
                                                 row["released"], row["multiSeason"]), row["matches"])
        ranking = BASELINE["ranking"]
        found = engine.ranked(ranking["candidates"])
        self.assertEqual([row["id"] for row in found], ranking["rankedSources"])
        for group, expected in ranking["byEntry"].items():
            self.assertEqual([row["id"] for row in found if matching.selected(group, row)][:5], expected)

    def test_each_source_retains_its_own_quality_top_five(self):
        rows = []
        for provider, spec in (("aliyun", "2160p.REMUX"), ("quark", "2160p.REMUX"),
                               ("quark", "2160p.WEB-DL.HDR")):
            for index in range(6):
                name = f"Example.Film.2024.{spec}.{index}.mkv"
                rows.append({"name": name, "provider": provider, "share_id": "share",
                             "file_id": name, **search.technical({"name": name, "size": 10_000_000 + index})})
        rows.append(dict(rows[0]))
        found = engine.ranked(reversed(rows), limit=5)
        self.assertEqual(len(found), 10)
        expected = {
            "aliyun": list(reversed(rows[:6]))[:5],
            "quark": list(reversed(rows[6:12]))[:5],
        }
        for profile, wanted in expected.items():
            self.assertEqual([row["name"] for row in found if row["provider"] == profile],
                             [row["name"] for row in wanted])
        preferred = rows[12]
        expected["quark"] = [preferred, *expected["quark"][:4]]
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "VERSIONS", {}), \
             patch.object(engine, "metadata", return_value={"name": "Example Film", "releaseInfo": "2024"}), \
             patch.object(cloud, "ali_access", side_effect=cloud.SessionExpired), \
             patch.object(search, "search", return_value={"files": rows, "complete": True}) as query:
            engine.init(state, None)
            with engine.database() as db:
                db.execute("INSERT INTO choices VALUES (?,?,?)",
                           ("movie/tt9/-1/-1", matching.identifier(preferred), time.time()))
            all_rows = json.loads(engine.streams("all", "movie", "tt9", -1, -1, 0))
            self.assertEqual(len(all_rows), 10)
            self.assertEqual(all_rows[0]["name"], preferred["name"])
            for profile, wanted in expected.items():
                with self.subTest(profile=profile):
                    result = json.loads(engine.streams(profile, "movie", "tt9", -1, -1, 0))
                    self.assertEqual([row["name"] for row in result], [row["name"] for row in wanted])
            self.assertEqual(query.call_count, 1)
            with engine.database() as db:
                db.execute("UPDATE choices SET version=?", (matching.identifier(rows[0]),))
            changed = json.loads(engine.streams("aliyun", "movie", "tt9", -1, -1, 0))
            self.assertEqual([row["name"] for row in changed],
                             [rows[0]["name"], *[row["name"] for row in expected["aliyun"][:4]]])
            self.assertEqual(query.call_count, 2)

    def test_reuse_without_deleting_unowned_file(self):
        item = {"provider": "quark", "name": "film.mp4", "size": 6000000}
        key = "1" * 24
        with patch.object(cloud, "folder", side_effect=["tvcloud", "selected"]), \
             patch.object(cloud, "listing", return_value=[{"fid": "original", "file_name": item["name"], "size": item["size"]}]), \
             patch.object(cloud, "api", side_effect=AssertionError("unexpected mutation")):
            self.assertEqual(cloud.transfer(item, key), ("original", "selected", False))
        with patch.object(cloud, "folder", side_effect=["tvcloud", "different"]), \
             patch.object(cloud, "api", side_effect=AssertionError("unexpected mutation")):
            self.assertFalse(cloud.remove_copy("quark", key, "selected", "original", item["name"], item["size"]))

    def test_title_match_rejects_sequel_and_wrong_year(self):
        titles = ["Example Film", "电影示例"]
        for filename in ("Example Film 2.1080p.mkv", "电影示例 2019 1080p.mp4",
                         "电影示例2.IMAX.Example.Film.2024.2160p.mp4"):
            self.assertFalse(matching.matches({"name": filename}, titles, "2024"))
        self.assertTrue(matching.matches({"name": "Example.Film.2024.1080p.mkv"}, titles, "2024"))
        self.assertTrue(matching.matches({"name": "电影示例.IMAX.Example.Film.2024.2160p.mp4"}, titles, "2024"))

    def test_drive_release_names_need_corroborating_title_and_episode(self):
        film = {"name": "[大体积]星JC越.2014.IMAX版.mp4", "folders": ["星际穿越.2014"]}
        titles = ["星际穿越", "Interstellar"]
        self.assertTrue(matching.matches(film, titles, "2014"))
        self.assertFalse(matching.matches({**film, "folders": []}, titles, "2014"))
        self.assertFalse(matching.matches(film, titles, "2024"))
        show = {"name": "风S律师.Better.Call.Saul.S01E02.2160p.mp4"}
        for episode, wanted in ((2, True), (3, False)):
            self.assertEqual(episodes.matches(show, ["风骚律师", "Better Call Saul"], 1, episode), wanted)
        release = {"name": "S09E03.1080p.AMZN.WEB-DL.mkv", "share_note": "瑞克和莫蒂 [1-9季] 合集"}
        self.assertTrue(episodes.matches(release, ["瑞克和莫蒂"], 9, 3))
        self.assertFalse(episodes.matches(release, ["瑞克和莫蒂"], 8, 3))
        self.assertFalse(episodes.matches(release, ["别的剧"], 9, 3))
        self.assertFalse(episodes.matches({**release, "name": "Other.Show.S09E03.mkv"}, ["瑞克和莫蒂"], 9, 3))
        hotel = ["布达佩斯大饭店", "The Grand Budapest Hotel"]
        folder = "The.Grand.Budapest.Hotel.2014.1080p.x264-BLOW[rarbg]"
        scene = {"name": "blow-the.grand.budapest.hotel.2014.1080p.mkv", "folders": [folder]}
        self.assertTrue(matching.matches(scene, hotel, "2014"))
        self.assertFalse(matching.matches({**scene, "folders": [folder.replace("BLOW", "OTHER")]}, hotel, "2014"))
        self.assertTrue(matching.matches({"name": "Top182.布达佩斯大饭店.2014.mkv"}, hotel, "2014"))
        self.assertFalse(matching.matches({"name": "Top182.布达佩斯大饭店2.2014.mkv"}, hotel, "2014"))

    def test_existing_file_survives_search_error(self):
        item = {"provider": "aliyun", "path": "aliyun:id", "file_id": "id", "size": 6000000,
                "name": "Example Film 2024.mp4"}
        with patch.object(engine, "metadata", return_value={"name": "Example Film", "releaseInfo": "2024"}), \
             patch.object(cloud, "ali_access", return_value="fixture"), \
             patch.object(engine, "owned", return_value=[item]), \
             patch.object(search, "search", side_effect=RuntimeError("unavailable")):
            self.assertEqual(engine.versions("movie", "tmdb:1", None, None, 0, 1)["files"], [item])

    def test_numbered_movie_titles_do_not_become_release_years(self):
        cases = [
            (["银翼杀手2049", "Blade Runner 2049"], "2017", "银翼杀手2049.2160p.mkv"),
            (["银翼杀手2049", "Blade Runner 2049"], "2017", "Blade.Runner.2049.2017.1080p.mkv"),
            (["2001: A Space Odyssey"], "1968", "2001.A.Space.Odyssey.1968.1080p.mkv"),
            (["1917"], "2019", "1917.2019.1080p.mkv"),
            (["1984"], "1984", "1984.1984.1080p.mkv"),
        ]
        for titles, year, filename in cases:
            with self.subTest(filename=filename):
                self.assertTrue(matching.matches({"name": filename}, titles, year))
        titles = ["银翼杀手2049", "Blade Runner 2049"]
        for filename in ("Blade.Runner.2049.1982.1080p.mkv", "银翼杀手2077.2017.mkv",
                         "Blade.Runner.20492.2017.mkv"):
            with self.subTest(filename=filename):
                self.assertFalse(matching.matches({"name": filename}, titles, "2017"))
        self.assertFalse(matching.matches({"name": "unknown.2049.mkv", "folders": ["银翼杀手2049"]}, titles, "2017"))

    def test_numbered_title_omission_requires_matching_year_and_full_context(self):
        titles = ["银翼杀手2049", "Blade Runner 2049"]
        name = "Blade Runner (2017) - 2160p BluRay REMUX HDR10 H265 TrueHD 7.1 Atmos.mkv"
        self.assertTrue(matching.matches({"name": name, "folders": ["银翼杀手2049 (2017)"]}, titles, "2017"))
        self.assertTrue(matching.matches({"name": name, "share_note": "银翼杀手2049 (2017) 4K REMUX"}, titles, "2017"))
        for item in (
            {"name": name},
            {"name": name.replace("2017", "1982"), "folders": ["银翼杀手2049 (2017)"]},
            {"name": name.replace(" (2017)", ""), "folders": ["银翼杀手2049 (2017)"]},
            {"name": name, "folders": ["银翼杀手2077 (2017)"]},
            {"name": name.replace("Blade Runner", "Other Film"), "folders": ["银翼杀手2049 (2017)"]},
        ):
            with self.subTest(item=item):
                self.assertFalse(matching.matches(item, titles, "2017"))

    def test_blade_runner_reaches_cloud_owned_and_magnet_results(self):
        names = ["银翼杀手2049.2017.2160p.mkv", "Blade.Runner.2049.2017.1080p.mkv",
                 "Blade.Runner.2049.1982.1080p.mkv", "银翼杀手2077.2017.mkv"]
        files = [{"name": name, "provider": "quark", "share_id": "share", "file_id": str(i),
                  **search.technical({"name": name, "size": 10_000_000})}
                 for i, name in enumerate(names)]
        owned_name = "Blade.Runner.2049.mkv"
        def metadata(base, *_args):
            return {"name": "银翼杀手2049" if base == engine.META else "Blade Runner 2049",
                    "releaseInfo": "2017", "imdb_id": "tt1856101"}
        def listing(_provider, parent, *_args):
            if parent == "root":
                return [{"type": "folder", "file_id": "films", "name": "影视"}]
            if parent == "films":
                return [{"type": "folder", "file_id": "movie", "name": "银翼杀手2049"}]
            return [{"file_id": "owned", "name": owned_name, "size": 8_000_000}]
        hits = [{"title": name, "hash": f"{i:040x}", "seeders": 5, "bytes": 10_000_000}
                for i, name in enumerate(names)]
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "VERSIONS", {}), \
             patch.object(engine, "metadata", side_effect=metadata), \
             patch.object(cloud, "ali_access", return_value="fixture"), \
             patch.object(cloud, "folder", return_value="films"), \
             patch.object(cloud, "listing", side_effect=listing), \
             patch.object(search, "search", return_value={"files": files, "complete": True}), \
             patch.object(magnet, "query", return_value=hits), \
             patch.object(magnet, "torrentio_query", return_value=[]):
            engine.init(state, None)
            found = json.loads(engine.streams("all", "movie", "tt1856101", -1, -1, 0))
            # Finish the share-history write before removing the temporary database.
            engine.RECORD_POOL.submit(lambda: None).result(timeout=3)
            self.assertEqual({item["name"] for item in found}, {*names[:2], owned_name})
            self.assertTrue(next(item for item in found if item["name"] == owned_name)["owned"])
            torrents = json.loads(engine.magnet_streams("movie", "tt1856101", -1, -1))
            self.assertEqual({item["name"] for item in torrents}, set(names[:2]))

    def test_public_share_survives_slow_personal_drive(self):
        item = {"provider": "quark", "share_id": "share", "file_id": "file", "size": 6000000,
                "name": "Example Film 2024.mp4"}
        waiting = Future()
        with patch.object(engine, "metadata", return_value={"name": "Example Film", "releaseInfo": "2024"}), \
             patch.object(cloud, "ali_access", return_value="fixture"), \
             patch.object(engine, "OWNED_BUDGET", 0), \
             patch.object(engine.OWNED_POOL, "submit", return_value=waiting), \
             patch.object(search, "search", return_value={"files": [item], "complete": True}):
            self.assertEqual(engine.versions("movie", "tmdb:1", None, None, 0, 1)["files"], [item])
        self.assertTrue(waiting.cancelled())

    def test_quark_lookup_starts_during_ali_auth_and_empty_search_keeps_cached_hits(self):
        quark_started = Event()
        access = Future()
        groups = {"quark": [{"url": "https://pan.quark.cn/s/example"}],
                  "aliyun": [{"url": "https://www.alipan.com/s/example"}]}
        item = {"provider": "quark", "share_id": "example", "file_id": "file", "size": 6000000}

        def share(provider, row, token, *args):
            if provider == "quark":
                quark_started.set()
                return [item]
            self.assertEqual(token, "fixture")
            return []

        with patch.object(search, "SEARCH_CACHE", search.OrderedDict()), \
             patch.object(search, "ENGINE") as bridge, \
             patch.object(search, "cached_files", side_effect=share) as lookup, ThreadPoolExecutor(1) as pool:
            bridge.pansou.side_effect = [json.dumps({"merged_by_type": groups, "complete": True}), '{"merged_by_type":{},"complete":true}']
            pending = pool.submit(search.search, ["Example"], access, None, 200)
            try:
                self.assertTrue(quark_started.wait(1))
            finally:
                access.set_result("fixture")
            self.assertEqual(pending.result(timeout=1)["files"], [item])
            self.assertEqual(lookup.call_count, 2)
            self.assertFalse(search.search(["Other"], access, None, 200)["files"])
            self.assertEqual(search.search(["Example"], access, None, 200)["files"], [item])
            self.assertEqual(bridge.pansou.call_count, 2)

    def test_f1_resolves_both_drives_using_aliases_and_share_titles(self):
        title, english, subtitle = "F1：狂飙飞车", "F1: The Movie", "狂飙飞车"
        names = ["2025.2160p.BluRay.REMUX.HDR.DV.HEVC.mkv", "F1.2025.mp4",
                 "F1.The.Movie.2025.1080p.mkv", "1080P.中英双字歌词注释版本.AAC-LC.mp4"]
        ali = {"url": "https://www.alipan.com/s/ali", "note": f"【原盘】{title} (2025) 4K REMUX"}
        quark = {"url": "https://pan.quark.cn/s/quark", "note": f"{title} {english} (2025)"}
        original = {"url": "https://pan.quark.cn/s/original", "note": english}
        index = {title: {"aliyun": [ali]}, english: {"quark": [quark, original]}, subtitle: {"quark": [quark]}}
        requested = []

        def listing(provider, share, *_):
            sid = search.share_id(provider, share["url"])
            requested.append(sid)
            videos = (names[0], names[3], "Other.Film.2025.2160p.mkv", "2024.2160p.mkv",
                      "2025.2160p.trailer.mkv") if provider == "aliyun" else (
                          names[1], "F1.The.Academy.2025.1080p.mkv") if sid == "quark" else (names[2],)
            return [{"provider": provider, "share_id": sid, "file_id": str(i), "name": name,
                     "share_note": share["note"], **search.technical({"name": name, "size": 10_000_000})}
                    for i, name in enumerate(videos)]

        with patch.object(engine, "metadata", side_effect=[
                 {"name": title, "releaseInfo": "2025", "imdb_id": "tt16311594"}, {"name": english}]), \
             patch.object(cloud, "ali_access", side_effect=cloud.SessionExpired), \
             patch.object(search, "ENGINE") as bridge, patch.object(search, "cached_files", side_effect=listing):
            bridge.pansou.side_effect = lambda keyword: json.dumps({"merged_by_type": index[keyword], "complete": True})
            found = engine.versions("movie", "tmdb:911430", None, None, 0, 1)
        self.assertEqual({item["name"] for item in found["files"]}, set(names))
        self.assertCountEqual(requested, ["ali", "quark", "original"])
        self.assertCountEqual([call.args[0] for call in bridge.pansou.call_args_list], [title, english, subtitle])

    def test_primary_share_starts_while_an_alias_is_pending(self):
        started = Event()
        access = Future()
        access.set_result("")
        item = {"provider": "quark", "share_id": "example", "file_id": "file", "size": 6000000}

        def lookup(*_):
            started.set()
            return [item]

        def pansou(keyword):
            if keyword == "Example Film":
                return json.dumps({"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/example"}]}, "complete": True})
            self.assertTrue(started.wait(2))
            return '{"error":"search_failed"}'

        with patch.object(search, "ENGINE") as bridge, patch.object(search, "cached_files", side_effect=lookup), \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()) as cache:
            bridge.pansou.side_effect = pansou
            result = search.search(["Example Film", "电影示例"], access, None, 200)
            self.assertEqual(result["files"], [item])
            self.assertEqual(result["errors"], [{"provider": "index", "error": "RuntimeError"}])
            self.assertFalse(cache)

    def test_foreground_search_reuses_prefetch_and_other_prefetch_waits(self):
        started, release = Event(), Event()

        def pansou(_):
            started.set()
            release.wait(3)
            return '{"merged_by_type":{},"complete":true}'

        with patch.object(search, "ENGINE") as bridge:
            bridge.pansou.side_effect = pansou
            task = search.index_task("Example", prefetch=True)
            try:
                self.assertTrue(started.wait(1))
                self.assertIs(search.index_task("Example"), task)
                self.assertIsNone(search.index_task("Other", prefetch=True))
            finally:
                release.set()
            self.assertEqual(task.result(timeout=1), {"merged_by_type": {}, "complete": True})
            bridge.pansou.assert_called_once_with("Example")

    def test_retry_transient_empty(self):
        item = {"provider": "aliyun", "path": "aliyun:id", "file_id": "id", "size": 6000000,
                "name": "Example Film 2024.mp4", "resolution": "1080p", "label": "1080p"}
        with tempfile.TemporaryDirectory() as state, \
             patch.object(engine, "VERSIONS", {}), \
             patch.object(engine, "versions", side_effect=[{"files": [], "complete": False}, {"files": [item], "complete": True}]) as query, \
             patch.object(engine.time, "monotonic", return_value=100) as clock:
            engine.init(state, None)
            self.assertFalse(json.loads(engine.streams("aliyun", "movie", "tmdb:2", -1, -1, 0)))
            clock.return_value = 101
            self.assertFalse(json.loads(engine.streams("quark", "movie", "tmdb:2", -1, -1, 0)))
            clock.return_value = 103
            self.assertEqual(len(json.loads(engine.streams("aliyun", "movie", "tmdb:2", -1, -1, 0))), 1)
            self.assertEqual(query.call_count, 2)

    def test_phone_all_sources_share_the_tv_ranking(self):
        rows = [
            {"provider": "quark", "share_id": "q", "file_id": "1", "name": "q.mkv", "size": 7_000_000,
             "resolution": "4K", "label": "4K HDR", "hdr": True},
            {"provider": "aliyun", "share_id": "a", "file_id": "2", "name": "a.mp4", "size": 6_000_000,
             "resolution": "4K", "label": "4K SDR", "hdr": False},
        ]
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "VERSIONS", {}), \
                patch.object(engine, "versions", return_value={"files": rows, "complete": True}) as query:
            engine.init(state, None)
            def get(profile):
                return json.loads(engine.streams(profile, "movie", "tmdb:157336", -1, -1, 0))
            all_rows = get("all")
            self.assertEqual([(row["name"], row["rank"]) for row in all_rows],
                             [("q.mkv", 0), ("a.mp4", 1)])
            self.assertEqual([row["name"] for row in get("quark")], ["q.mkv"])
            self.assertEqual([row["rank"] for row in get("aliyun")], [1])
            query.assert_called_once()

    def test_each_completed_drive_publishes_its_best_five_as_a_batch(self):
        first, fast_ready, release_quark, release_ali = Event(), Event(), Event(), Event()
        snapshots = []
        groups = {"quark": [{"url": "https://pan.quark.cn/s/fast"}, {"url": "https://pan.quark.cn/s/quark"}],
                  "aliyun": [{"url": "https://www.alipan.com/s/ali"}]}

        def row(provider, name, size=7_000_000):
            return {"provider": provider, "share_id": provider, "file_id": name, "name": name,
                    "resolution": "4K", "label": "4K", "size": size}

        fast = row("quark", "Example Show.S01E02.2160p.mkv")
        wrong = row("quark", "Example Show.S01E03.2160p.mkv")
        quality = [row("quark", f"Example Show.S01E02.2160p.Remux.{i}.mkv", 9_000_000 + i) for i in range(6)]
        ali = row("aliyun", "Example Show.S01E02.2160p.BluRay.mkv")
        personal = {**ali, "name": "Example Show.S01E02.2160p.Remux.mkv", "path": "aliyun:owned"}

        def lookup(provider, share, *_):
            if provider == "aliyun":
                return [ali]
            if share["url"].endswith("/fast"):
                fast_ready.set()
                return [wrong, fast]
            release_quark.wait(3)
            return quality

        def owned(*_):
            release_ali.wait(3)
            return [personal]

        completed = Event()
        class Observer:
            def publishCompletion(self, providers):
                self.completed = json.loads(providers)
                completed.set()

            def isCancelled(self):
                return False

            def publish(self, payload):
                snapshots.append(json.loads(payload))
                first.set()

        with tempfile.TemporaryDirectory() as state, patch.object(engine, "VERSIONS", {}), \
             patch.object(search, "SEARCH_CACHE", search.OrderedDict()), patch.object(search, "ENGINE") as bridge, \
             patch.object(search, "cached_files", side_effect=lookup) as listings, \
             patch.object(engine, "metadata", return_value={"name": "Example Show"}), \
             patch.object(engine, "owned", side_effect=owned), patch.object(cloud, "ali_access", return_value="fixture"), \
             ThreadPoolExecutor(1) as pool:
            engine.init(state, None)
            search.ENGINE = bridge
            bridge.pansou.return_value = json.dumps({"merged_by_type": groups, "complete": True})
            args = ("all", "series", "tmdb:1", 1, 2, 0)
            observer = Observer()
            loading = pool.submit(engine.streams, *args, observer)
            quark_names = [row["name"] for row in reversed(quality[1:])]
            try:
                self.assertTrue(fast_ready.wait(1))
                self.assertFalse(first.wait(.1))
                release_quark.set()
                self.assertTrue(first.wait(1))
                self.assertFalse(loading.done())
                self.assertTrue(completed.wait(1))
                self.assertEqual(observer.completed, ["quark"])
                self.assertEqual(len(snapshots), 1)
                self.assertEqual([x["name"] for x in snapshots[0]], quark_names)
                self.assertEqual(engine.TICKETS[snapshots[0][0]["ticket"]][1]["file_id"], quality[-1]["file_id"])
            finally:
                release_quark.set()
                release_ali.set()
            final = json.loads(loading.result(timeout=2))
            names = quark_names + [personal["name"], ali["name"]]
            self.assertEqual([x["name"] for x in final], names)
            self.assertEqual(snapshots, [final[:5], final])
            self.assertEqual([x["name"] for x in json.loads(engine.streams(*args))], names)
            self.assertEqual(listings.call_count, 3)

    def test_interrupted_transfer_keeps_journal(self):
        item = {"provider": "quark", "name": "film.mp4", "size": 6000000,
                "share_id": "share", "file_id": "file"}
        ticket = secrets.token_urlsafe(24)
        with tempfile.TemporaryDirectory() as state:
            engine.init(state, None)
            engine.TICKETS[ticket] = (time.monotonic(), item)
            def interrupt(_item, key, journal, check_active):
                self.assertIsNone(journal("destination", "load"))
                journal("destination", "starting")
                journal("destination", "task-from-provider")
                with engine.database() as db:
                    self.assertEqual(db.execute("SELECT task FROM pending WHERE version=?", (key,)).fetchone(),
                                     ("task-from-provider",))
                raise OSError("connection lost")
            with patch.object(cloud, "transfer", side_effect=interrupt), self.assertRaises(OSError):
                engine.mint(ticket)
            engine.init(state, None)
            with engine.database() as db:
                self.assertEqual(db.execute("SELECT task FROM pending").fetchone(), ("task-from-provider",))
                self.assertEqual(db.execute("SELECT count(*) FROM transfers").fetchone(), (0,))

    def test_playback_status_does_not_leak_provider_errors_or_prompt_for_network_failures(self):
        ticket = secrets.token_urlsafe(24)
        item = {"provider": "aliyun", "path": "aliyun:file", "file_id": "file"}
        observer = Mock()
        observer.active.return_value = True
        private = "https://media.alipan.com/private?signature=redacted"
        with patch.dict(engine.TICKETS, {ticket: (time.monotonic(), item)}), \
             patch.object(engine, "ACTIVE", {}), patch.object(engine, "LINKS", {}), \
             patch.object(engine, "SERVER") as server, patch.object(engine, "start_cleanup"), \
             patch.object(cloud, "playback") as playback:
            self.assertEqual(engine.open_playback("expired-ticket", observer), "source")
            observer.stage.assert_not_called()
            server.server_port = 1234
            for error, status in [(cloud.SessionExpired(private), "auth"), (TimeoutError(private), "network"),
                                  (HTTPError(private, 429, private, {}, io.BytesIO()), "limited"),
                                  (HTTPError(private, 410, private, {}, io.BytesIO()), "source"),
                                  (RuntimeError(private), "link")]:
                playback.side_effect = error
                self.assertEqual(engine.open_playback(ticket, observer), status)
                observer.stage.assert_called_once_with("link")
                observer.stage.reset_mock()
            playback.side_effect = None
            playback.return_value = (private, {})
            self.assertEqual(engine.open_playback(ticket, observer), f"http://127.0.0.1:1234/tvcloud/{ticket}/stream")
            observer.stage.assert_called_once_with("link")

    def test_playback_transfer_cancel_resumes_provider_task_without_a_second_copy(self):
        ticket = secrets.token_urlsafe(24)
        item = {"provider": "quark", "name": "movie.mp4", "size": 6000000, "password": "",
                "share_id": "share", "parent_id": "root", "file_id": "file"}
        observer = Mock()
        observer.active.return_value = True

        def save(provider, path, body=None):
            if path == "share/sharepage/token":
                return {"stoken": "token"}
            if path.startswith("share/sharepage/detail?"):
                return {"list": [{"fid": "file", "share_fid_token": "key"}]}
            self.assertEqual(path, "share/sharepage/save")
            observer.active.return_value = False
            return {"task_id": "accepted"}

        with tempfile.TemporaryDirectory() as state, patch.dict(engine.TICKETS, {ticket: (time.monotonic(), item)}), \
             patch.object(engine, "ACTIVE", {}), patch.object(engine, "LINKS", {}), \
             patch.object(engine, "SERVER") as server, patch.object(engine, "start_cleanup"), \
             patch.object(cloud, "folder", return_value="dest"), patch.object(cloud, "listing", return_value=[]), \
             patch.object(cloud, "api", side_effect=save) as api, \
             patch.object(cloud, "playback", return_value=("https://media.quark.cn/video", {})) as playback:
            engine.init(state, None)
            server.server_port = 1234
            self.assertEqual(engine.open_playback(ticket, observer), "cancelled")
            playback.assert_not_called()
            observer.stage.assert_called_once_with("transfer")
            with engine.database() as db:
                self.assertEqual(db.execute("SELECT task FROM pending").fetchone(), ("accepted",))
            observer.active.return_value = True
            observer.stage.reset_mock()
            api.reset_mock()
            api.side_effect = None
            api.return_value = {"save_as": {"save_as_top_fids": ["copy"]}}
            self.assertEqual(engine.open_playback(ticket, observer), f"http://127.0.0.1:1234/tvcloud/{ticket}/stream")
            api.assert_called_once_with("quark", "task?task_id=accepted&retry_index=0")
            self.assertEqual(observer.stage.call_args_list, [call("transfer"), call("link")])
            playback.assert_called_once_with("quark", "copy")

    def test_playback_distinguishes_missing_shares_and_pending_transfers(self):
        ticket = secrets.token_urlsafe(24)
        item = {"provider": "quark", "name": "movie.mp4", "size": 6000000, "password": "",
                "share_id": "share", "parent_id": "root", "file_id": "file"}
        with tempfile.TemporaryDirectory() as state, patch.dict(engine.TICKETS, {ticket: (time.monotonic(), item)}), \
             patch.object(cloud, "folder", return_value="dest"), patch.object(cloud, "listing", return_value=[]), \
             patch.object(cloud, "api", side_effect=[{"stoken": "token"}, {"list": []}, RuntimeError("quota")]), \
             patch.object(cloud, "playback") as playback:
            engine.init(state, None)
            self.assertEqual(engine.open_playback(ticket, Mock()), "source")
            self.assertEqual(engine.open_playback(ticket, Mock()), "transfer")
            with engine.database() as db:
                db.execute("INSERT INTO pending VALUES (?,?,?,?,?)",
                           ("quark", "dest", matching.identifier(item), "starting", time.time()))
            self.assertEqual(engine.open_playback(ticket, Mock()), "pending")
            playback.assert_not_called()

    def test_quark_deleted_share_does_not_require_account_reauthorization(self):
        with patch.object(cloud, "BRIDGE") as bridge, patch.object(cloud, "authenticated", side_effect=[
            {"code": 410, "message": "分享已取消"}, {"code": 401, "message": "请先登录"}]):
            bridge.quarkCookie.return_value = "fixture"
            with self.assertRaises(search.ShareUnavailable):
                cloud.api("quark", "share/sharepage/token")
            with self.assertRaises(cloud.SessionExpired):
                cloud.api("quark", "share/sharepage/token")

    def test_slow_playback_setup_allows_search_to_return_and_only_expiry_requests_login(self):
        ticket = secrets.token_urlsafe(24)
        item = {"provider": "aliyun", "path": "aliyun:file", "file_id": "file"}
        started, release = Event(), Event()

        def playback(*_):
            started.set()
            release.wait(3)
            raise cloud.SessionExpired()

        with tempfile.TemporaryDirectory() as state, \
             patch.object(engine, "VERSIONS", {}), patch.object(engine, "versions", return_value={"files": [], "complete": True}), \
             patch.dict(engine.TICKETS, {ticket: (time.monotonic(), item)}), \
             patch.object(cloud, "playback", side_effect=playback) as request, ThreadPoolExecutor(2) as pool:
            engine.init(state, None)
            opening = pool.submit(engine.mint_if_connected, ticket)
            try:
                self.assertTrue(started.wait(1))
                streams = pool.submit(engine.streams, "all", "movie", "tmdb:2", -1, -1, 0)
                self.assertEqual(streams.result(timeout=1), "[]")
            finally:
                release.set()
            self.assertEqual(opening.result(timeout=1), "")
            request.side_effect = OSError("network unavailable")
            with self.assertRaises(OSError):
                engine.mint_if_connected(ticket)

    def test_owned_playback_does_not_wait_for_transfer_cleanup(self):
        ticket = secrets.token_urlsafe(24)
        item = {"provider": "aliyun", "path": "aliyun:file", "file_id": "file"}
        with patch.dict(engine.TICKETS, {ticket: (time.monotonic(), item)}), \
             patch.object(engine, "ACTIVE", {}), patch.object(engine, "LINKS", {}), \
             patch.object(engine, "SERVER") as server, patch.object(engine, "start_cleanup"), \
             patch.object(cloud, "playback", return_value=("https://media.alipan.com/video", {})) as playback, \
             ThreadPoolExecutor(1) as pool:
            server.server_port = 1234
            with cloud.TRANSFER_LOCK:
                result = pool.submit(engine.mint, ticket).result(timeout=1)
            self.assertEqual(result, f"http://127.0.0.1:1234/tvcloud/{ticket}/stream")
            self.assertEqual(engine.mint(ticket), result)
            playback.assert_called_once_with("aliyun", "file")
            engine.TICKETS[ticket] = (time.monotonic(), {**item, "file_id": "different-file"})
            self.assertEqual(engine.mint(ticket), result)
            playback.assert_called_with("aliyun", "different-file")
            self.assertEqual(playback.call_count, 2)
            engine.invalidate_media_links()
            self.assertEqual(engine.mint(ticket), result)
            self.assertEqual(playback.call_count, 3)

    def test_download_url_lookup_releases_transfer_lock_but_protects_copy(self):
        ticket = secrets.token_urlsafe(24)
        item = {"provider": "quark", "name": "film.mp4", "size": 6000000,
                "share_id": "share", "file_id": "source"}
        started, release = Event(), Event()

        def playback(*_):
            started.set()
            if not release.wait(3):
                raise TimeoutError("fixture was not released")
            return "https://media.quark.cn/video", {}

        with tempfile.TemporaryDirectory() as state, patch.object(engine, "start_cleanup"), \
             patch.object(engine, "ACTIVE", {}), patch.object(engine, "LINKS", {}), \
             patch.dict(engine.TICKETS, {ticket: (time.monotonic(), item)}), \
             patch.object(engine, "SERVER") as server, \
             patch.object(cloud, "transfer", return_value=("copy", "folder", True)), \
             patch.object(cloud, "playback", side_effect=playback), ThreadPoolExecutor(1) as pool:
            engine.init(state, None)
            server.server_port = 1234
            opening = pool.submit(engine.mint, ticket)
            try:
                self.assertTrue(started.wait(1))
                acquired = cloud.TRANSFER_LOCK.acquire(blocking=False)
                self.assertTrue(acquired)
                if acquired:
                    try:
                        self.assertEqual(engine.ACTIVE[ticket][1], "copy")
                    finally:
                        cloud.TRANSFER_LOCK.release()
            finally:
                release.set()
            self.assertIn("/stream", opening.result(timeout=1))

    def test_parallel_external_requests_share_expiry_and_forbidden_refresh(self):
        class Reply(io.BytesIO):
            status = 206
            headers = {"Content-Type": "video/mp4", "Content-Length": "3", "Content-Range": "bytes 0-2/3"}

        for expired in (True, False):
            joined, release = Barrier(4), Event()

            class SharedFuture(Future):
                def result(self, timeout=None):
                    joined.wait(timeout=3)
                    return super().result(timeout)

            def refresh(*_):
                if not release.wait(3):
                    raise TimeoutError("fixture was not released")
                return "https://media.alipan.com/new", {}

            def upstream(url, headers, method):
                byte_range = headers.get("Range")
                self.assertIn(byte_range, ("bytes=0-0", "bytes=0-2"))
                if url.endswith("/old"):
                    raise HTTPError(url, 403, "expired", {}, None)
                if byte_range == "bytes=0-0":
                    reply = Reply(b"m")
                    reply.headers = {**reply.headers, "Content-Length": "1", "Content-Range": "bytes 0-0/3"}
                    return reply
                return Reply(b"mp4")

            def read(url, method):
                with urlopen(Request(url, method=method, headers={"Range": "bytes=0-2"}), timeout=4) as response:
                    return response.status, response.read()

            ticket = secrets.token_urlsafe(24)
            item = {"provider": "aliyun", "file_id": "file", "path": "aliyun:file"}
            with self.subTest(expired=expired), tempfile.TemporaryDirectory() as state, \
                 patch.object(engine, "start_cleanup"), patch.object(engine, "Future", SharedFuture), \
                 patch.object(engine, "open_media", side_effect=upstream), \
                 patch.object(cloud, "playback", return_value=("https://media.alipan.com/old", {})) as playback:
                engine.init(state, None)
                engine.TICKETS[ticket] = (time.monotonic(), item)
                url = engine.mint(ticket)
                old = engine.LINKS[ticket]
                if expired:
                    engine.LINKS[ticket] = old = (time.monotonic() - 601, *old[1:])
                playback.reset_mock()
                playback.side_effect = refresh
                try:
                    with ThreadPoolExecutor(4) as pool:
                        tasks = [pool.submit(read, url, method) for method in ("HEAD", "GET", "GET", "GET")]
                        try:
                            joined.wait(timeout=3)
                            playback.assert_called_once()
                        finally:
                            release.set()
                        self.assertEqual([task.result(timeout=2) for task in tasks],
                                         [(206, b""), (206, b"mp4"), (206, b"mp4"), (206, b"mp4")])
                    self.assertIs(engine.media_link(ticket, item, "file", rejected=old), engine.LINKS[ticket])
                    playback.assert_called_once()
                    self.assertFalse(engine.LINK_REFRESHES)
                finally:
                    release.set()
                    engine.SERVER.shutdown()
                    engine.SERVER.server_close()
                    engine.SERVER = None

    def test_reconnecting_does_not_restore_a_superseded_download_link(self):
        item = {"provider": "aliyun"}
        started, release = Event(), Event()

        def old_link(*_):
            started.set()
            if not release.wait(3):
                raise TimeoutError("fixture was not released")
            return "https://media.alipan.com/old", {}

        with patch.object(engine, "LINKS", {}), patch.object(engine, "LINK_REFRESHES", {}), \
             patch.object(engine, "ACTIVE", {"ticket": (time.monotonic(), "file")}), \
             patch.object(engine, "provider_for_playback", return_value="aliyun"), \
             patch.object(cloud, "playback", side_effect=old_link) as playback, ThreadPoolExecutor(1) as pool:
            old = pool.submit(engine.media_link, "ticket", item, "file")
            try:
                self.assertTrue(started.wait(1))
                self.assertTrue(engine.renew("http://127.0.0.1:1234/tvcloud/ticket/stream"))
                playback.side_effect = None
                playback.return_value = ("https://media.alipan.com/new", {})
                new = engine.media_link("ticket", item, "file")
            finally:
                release.set()
            self.assertTrue(old.result(timeout=1)[1].endswith("/old"))
            self.assertIs(engine.LINKS["ticket"], new)
            self.assertTrue(new[1].endswith("/new"))
            self.assertEqual(engine.LINK_REFRESHES, {})

    def test_failed_link_refresh_is_retryable_and_rejects_untrusted_hosts(self):
        item = {"provider": "aliyun"}
        with patch.object(engine, "LINKS", {}), patch.object(engine, "LINK_REFRESHES", {}), \
             patch.object(cloud, "playback", side_effect=[cloud.SessionExpired(),
                 ("https://evil.example/video", {}), ("https://media.alipan.com/video", {})]):
            with self.assertRaises(cloud.SessionExpired):
                engine.media_link("ticket", item, "file")
            with self.assertRaises(ValueError):
                engine.media_link("ticket", item, "file")
            self.assertEqual(engine.LINKS, {})
            self.assertEqual(engine.LINK_REFRESHES, {})
            self.assertEqual(engine.media_link("ticket", item, "file")[1], "https://media.alipan.com/video")

    def test_rejected_ali_refresh_is_reported_as_expired(self):
        with patch.object(cloud, "ALI", {}), patch.object(cloud, "BRIDGE") as bridge, \
             patch.object(cloud, "authenticated", side_effect=HTTPError("", 400, "", {}, io.BytesIO())):
            bridge.aliRefresh.return_value = "fixture"
            with self.assertRaises(cloud.SessionExpired):
                cloud.ali_access()
            bridge.rotateAliRefresh.assert_not_called()

    def test_ali_tv_scan_checks_account_and_uses_open_download_endpoint(self):
        tokens = {"access_token": "tv-access", "refresh_token": "tv-refresh"}
        with patch.object(cloud, "ALI_TV", {}), patch.object(cloud, "BRIDGE") as bridge, \
             patch.object(cloud, "drive_id", return_value="web-drive"), \
             patch.object(cloud, "ali_tv_request", return_value=tokens) as exchange, \
             patch.object(cloud, "authenticated", side_effect=[
                 {"status": "WaitLogin"}, {"status": "LoginSuccess", "authCode": "scanned"},
                 {"resource_drive_id": "web-drive"}, {"url": "https://dl1-v6.aliyundrive.cloud/video"},
             ]) as request:
            self.assertEqual(engine.ali_tv_poll("session"), "WaitLogin")
            exchange.assert_not_called()
            self.assertEqual(engine.ali_tv_poll("session"), "LoginSuccess")
            exchange.assert_called_once_with("/v4/token", {"code": "scanned"})
            bridge.saveAliTv.assert_called_once_with("tv-refresh")
            bridge.aliTvRefresh.return_value = "tv-refresh"
            self.assertEqual(cloud.playback("aliyun", "saved-file"), ("https://dl1-v6.aliyundrive.cloud/video", {}))
            request.assert_called_with("https://openapi.alipan.com/adrive/v1.0/openFile/getDownloadUrl",
                                       {"drive_id": "web-drive", "file_id": "saved-file", "expire_sec": 14400},
                                       {"Authorization": "Bearer tv-access"})

    def test_ali_tv_refresh_rejects_wrong_drive_and_preserves_web_session(self):
        with patch.object(cloud, "ALI_TV", {}), patch.object(cloud, "BRIDGE") as bridge, \
             patch.object(cloud, "drive_id", return_value="web-drive"), \
             patch.object(cloud, "ali_tv_request", return_value={"access_token": "tv-access", "refresh_token": "new"}) as exchange, \
             patch.object(cloud, "ali_tv_open", side_effect=[OSError("temporary"), {"resource_drive_id": "wrong"},
                                                           {"default_drive_id": "web-drive"}]):
            bridge.aliTvRefresh.return_value = "old"
            with self.assertRaises(OSError):
                cloud.ali_tv_access()
            bridge.rotateAliTvRefresh.assert_called_once_with("old", "new")
            bridge.aliTvRefresh.return_value = "new"
            self.assertFalse(engine.ali_tv_ready())
            self.assertEqual(cloud.ali_tv_access(), ("tv-access", "web-drive"))
            exchange.assert_called_once()
            bridge.rotateAliRefresh.assert_not_called()

    def test_ali_tv_qr_cooldown_respects_retry_after(self):
        rate_limit = HTTPError("", 429, "", {"Retry-After": "120"}, io.BytesIO())
        with patch.object(cloud, "ALI_TV_QR_RETRY_AT", 0), \
             patch.object(cloud.time, "monotonic", return_value=100) as now, \
             patch.object(cloud, "ali_tv_request", side_effect=[rate_limit, {"sid": "sid", "qrCodeUrl": "image"}]) as qr:
            with self.assertRaisesRegex(RuntimeError, "429"):
                engine.ali_tv_qr()
            now.return_value = 219
            with self.assertRaisesRegex(RuntimeError, "429"):
                engine.ali_tv_qr()
            qr.assert_called_once()
            now.return_value = 220
            self.assertEqual(json.loads(engine.ali_tv_qr()), {"sid": "sid", "image": "image"})

    def test_ali_tv_is_required_before_share_transfer(self):
        ticket = secrets.token_urlsafe(24)
        item = {"provider": "aliyun"}
        with patch.dict(engine.TICKETS, {ticket: (time.monotonic(), item)}), \
             patch.object(cloud, "ali_tv_access", side_effect=cloud.SessionExpired()), \
             patch.object(cloud, "transfer") as transfer:
            self.assertEqual(engine.mint_if_connected(ticket), "")
            transfer.assert_not_called()

    def test_persistent_transfer_task_is_resumed(self):
        item = {"provider": "quark", "name": "film.mp4", "size": 6000000}
        key = "1" * 24
        def api(provider, path, body=None):
            self.assertTrue(path.startswith("task?task_id=recorded"))
            return {"save_as": {"save_as_top_fids": ["confirmed"]}}
        with patch.object(cloud, "folder", side_effect=["tvcloud", "selected"]), \
             patch.object(cloud, "listing", return_value=[]), \
             patch.object(cloud, "api", side_effect=api):
            self.assertEqual(cloud.transfer(item, key, lambda folder, phase: "recorded"),
                             ("confirmed", "selected", True))

    def test_hls_segments_and_expired_session(self):
        manifest = b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n#EXTINF:4,\nsegment.ts\n'
        class Reply(io.BytesIO):
            status = 200
            def __init__(self, data, mime):
                super().__init__(data)
                self.headers = {"Content-Type": mime, "Content-Length": str(len(data))}
        def upstream(url, _headers, _method):
            if url.endswith(".m3u8"):
                return Reply(manifest, "application/vnd.apple.mpegurl")
            return Reply(b"segment", "video/mp2t")
        item = {"provider": "quark", "file_id": "file", "path": "quark:file"}
        ticket = secrets.token_urlsafe(24)
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "start_cleanup"), \
             patch.object(cloud, "playback", return_value=("https://media.quark.cn/folder/root.m3u8", {})), \
             patch.object(engine, "open_media", side_effect=upstream):
            engine.init(state, None)
            engine.TICKETS[ticket] = (time.monotonic(), item)
            url = engine.mint(ticket)
            try:
                self.assertTrue(url.endswith(".m3u8"))
                with urlopen(url) as r:
                    rewritten = r.read().decode()
                with urlopen(url) as r:
                    self.assertEqual(r.read().decode(), rewritten)
                self.assertIn('URI="/tvcloud/', rewritten)
                with urlopen(urljoin(url, rewritten.splitlines()[-1])) as r:
                    self.assertEqual(r.read(), b"segment")
                self.assertEqual(engine.provider_for_playback(url), "quark")
                self.assertTrue(engine.renew(url))
                with patch.object(cloud, "playback", side_effect=cloud.SessionExpired):
                    with self.assertRaises(HTTPError) as error:
                        urlopen(url)
                    self.assertEqual(error.exception.code, 401)
            finally:
                engine.SERVER.shutdown()
                engine.SERVER.server_close()
                engine.SERVER = None

    def test_quark_mint_and_seek_keep_required_headers(self):
        class Bridge:
            def searchRequest(self, *_):
                raise AssertionError("Playback must not use the search transport")

            def quarkCookie(self, _url):
                return "__puus=fixture"

        class Reply(io.BytesIO):
            def __init__(self, data, status=200, mime="application/json"):
                super().__init__(data)
                self.status = status
                self.headers = Message()
                self.headers["Content-Type"] = mime
                self.headers["Content-Length"] = str(len(data))
                if status == 206:
                    self.headers["Content-Range"] = f"bytes 20-{19 + len(data)}/40"

        for redirect_host in ("media.quark.cn", "cdn.quark.cn"):
            with self.subTest(redirect_host=redirect_host):
                api_requests, media_requests = [], []
                def upstream(request, timeout):
                    headers = {key.lower(): value for key, value in request.header_items()}
                    api_requests.append((headers, json.loads(request.data)))
                    return Reply(json.dumps({"code": 0, "data": [
                        {"download_url": "https://media.quark.cn/file"}]}).encode())

                @contextmanager
                def upstream_media(url, headers, method):
                    if url.endswith("/file"):
                        with Reply(b"", 302) as response:
                            response.headers["Location"] = f"https://{redirect_host}/redirected.mkv"
                            yield response
                    else:
                        media_requests.append(({key.lower(): value for key, value in headers.items()}, method))
                        body = b"m" if headers["Range"] == "bytes=20-20" else b"mp4"
                        with Reply(body, 206, "video/mp4") as response:
                            yield response

                ticket = secrets.token_urlsafe(24)
                local_opener = build_opener()
                with tempfile.TemporaryDirectory() as state, patch.object(engine, "start_cleanup"), \
                     patch.object(cloud.urllib.request, "build_opener") as api_opener, \
                     patch.object(engine, "request_media", side_effect=upstream_media):
                    api_opener.return_value.open.side_effect = upstream
                    engine.init(state, Bridge())
                    engine.TICKETS[ticket] = (time.monotonic(),
                        {"provider": "quark", "file_id": "file", "path": "quark:file"})
                    try:
                        url = engine.mint(ticket)
                        for method in ("GET", "HEAD"):
                            with local_opener.open(Request(url, method=method, headers={"Range": "bytes=20-22"})) as reply:
                                self.assertEqual(reply.status, 206)
                                self.assertEqual(reply.read(), b"mp4" if method == "GET" else b"")
                        self.assertEqual(api_requests[0][1], {"fids": ["file"]})
                        api_headers = api_requests[0][0]
                        cookie = api_headers["cookie"] if redirect_host == "media.quark.cn" else None
                        self.assertEqual(
                            [(h.get("user-agent"), h.get("cookie"), h.get("referer"), h.get("range"), method)
                             for h, method in media_requests],
                            [(api_headers["user-agent"], cookie, "https://pan.quark.cn/", byte_range, "GET")
                             for byte_range in ("bytes=20-22", "bytes=20-20")])
                    finally:
                        engine.SERVER.shutdown()
                        engine.SERVER.server_close()
                        engine.SERVER = None

    def test_external_head_and_ranges_reuse_local_and_upstream_connections(self):
        ports = []

        class Upstream(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def handle_one_request(self):
                try:
                    super().handle_one_request()
                except ConnectionResetError:
                    self.close_connection = True

            def send_range(self):
                ports.append(self.client_address[1])
                probe = self.headers.get("Range") == "bytes=0-0"
                if self.command == "HEAD":
                    self.send_error(403)
                    return
                self.send_response(206)
                self.send_header("Content-Range", "bytes 0-0/40" if probe else "bytes 10-12/40")
                self.send_header("Content-Length", "1" if probe else "3")
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(b"m" if probe else b"mp4")

            do_HEAD = do_GET = send_range

            def log_message(self, *_):
                pass

        item = {"provider": "aliyun", "file_id": "file", "path": "aliyun:file"}
        ticket = secrets.token_urlsafe(24)
        with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream, \
             tempfile.TemporaryDirectory() as state, patch.object(engine, "MEDIA_IDLE", engine.deque()), \
             patch.object(engine, "getproxies", return_value={}), \
             patch.object(engine, "start_cleanup"), \
             patch.object(engine, "HTTPSConnection", side_effect=lambda *_args, **_kwargs: HTTPConnection(
                 "127.0.0.1", upstream.server_port, timeout=3)) as connect, \
             patch.object(cloud, "playback", return_value=("https://media.alipan.com/video", {})):
            Thread(target=upstream.serve_forever, daemon=True).start()
            engine.init(state, None)
            engine.TICKETS[ticket] = (time.monotonic(), item)
            url = urlsplit(engine.mint(ticket))
            local = HTTPConnection(url.hostname, url.port, timeout=3)
            try:
                for method in ("HEAD", "GET", "GET"):
                    local.request(method, url.path, headers={} if method == "HEAD" else {"Range": "bytes=10-12"})
                    with local.getresponse() as response:
                        self.assertEqual(response.status, 200 if method == "HEAD" else 206)
                        self.assertEqual(response.headers["Content-Length"], "40" if method == "HEAD" else "3")
                        self.assertEqual(response.read(), b"mp4" if method == "GET" else b"")
                    if method == "HEAD":
                        socket = local.sock
                    self.assertIsNotNone(socket)
                    self.assertIs(local.sock, socket)
                self.assertEqual(len(set(ports)), 1)
                connect.assert_called_once()
                with engine.request_media("https://media.alipan.com/video", {}, "GET") as partial:
                    self.assertEqual(partial.read1(1), b"m")
                with engine.request_media("https://media.alipan.com/video", {}, "GET") as complete:
                    self.assertEqual(complete.read(), b"mp4")
                self.assertEqual(connect.call_count, 2)
                self.assertEqual(len(set(ports)), 2)
            finally:
                local.close()
                engine.SERVER.shutdown()
                engine.SERVER.server_close()
                engine.SERVER = None
                for _, _, connection in engine.MEDIA_IDLE:
                    connection.close()
                upstream.shutdown()

    def test_configured_https_proxy_uses_existing_proxy_route(self):
        url = "https://media.alipan.com/video"
        with patch.object(engine, "getproxies", return_value={"https": "http://proxy.example:3128"}), \
             patch.object(engine, "proxy_bypass", return_value=False), \
             patch.object(engine, "build_opener") as opener, patch.object(engine, "HTTPSConnection") as connect:
            opener.return_value.open.return_value = io.BytesIO(b"video")
            with engine.request_media(url, {"Range": "bytes=0-4"}, "GET") as response:
                self.assertEqual(response.read(), b"video")
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual((request.full_url, request.headers["Range"]), (url, "bytes=0-4"))
            connect.assert_not_called()

    def test_partial_chunks_reach_player_while_playback_history_is_waiting(self):
        release_media, release_db, writing = Event(), Event(), Event()
        reports = []

        class Bridge:
            searchRequest = None

            def playbackStats(self, report):
                reports.append(report)

        class Reply(io.BytesIO):
            status = 206
            headers = {"Content-Type": "video/mp4", "Content-Length": "3", "Content-Range": "bytes 0-2/3"}

            def read1(self, _count):
                if self.tell() == 2 and not release_media.wait(3):
                    raise TimeoutError("fixture was not released")
                return super().read(1)

            def read(self, count=-1):
                if not release_media.wait(3):
                    raise TimeoutError("fixture was not released")
                return super().read(count)

        item = {"provider": "aliyun", "file_id": "file", "path": "aliyun:file", "media": "movie/tmdb:1/-1/-1"}
        ticket = secrets.token_urlsafe(24)
        database = engine.database

        def slow_database():
            writing.set()
            release_db.wait(3)
            return database()

        with tempfile.TemporaryDirectory() as state, patch.object(engine, "RECORDED", set()), \
             patch.object(engine, "start_cleanup"), patch.object(engine, "open_media", side_effect=lambda *_: Reply(b"abc")), \
             patch.object(cloud, "playback", return_value=("https://media.alipan.com/video", {})):
            engine.init(state, Bridge())
            engine.TICKETS[ticket] = (time.monotonic(), item)
            url = engine.mint(ticket)
            try:
                with patch.object(engine, "database", side_effect=slow_database) as writes:
                    try:
                        with urlopen(url, timeout=1) as response:
                            self.assertEqual(response.read(2), b"ab")
                            self.assertTrue(writing.wait(1))
                            release_media.set()
                            self.assertEqual(response.read(), b"c")
                        with urlopen(url, timeout=1) as response:
                            self.assertEqual(response.read(), b"abc")
                        self.assertEqual(writes.call_count, 1)
                        self.assertEqual(len(reports), 1)
                        self.assertRegex(reports[0], r"^stage=first_byte elapsedMs=\d+$")
                    finally:
                        release_media.set()
                        release_db.set()
                        engine.RECORD_POOL.submit(lambda: None).result(timeout=3)
                with database() as db:
                    self.assertEqual(db.execute("SELECT media FROM choices").fetchone(), (item["media"],))
            finally:
                engine.SERVER.shutdown()
                engine.SERVER.server_close()
                engine.SERVER = None

    def test_download_hosts(self):
        for host in ("media.quark.cn", "cn-beijing-data.aliyundrive.net", "dl1-v6.aliyundrive.cloud",
                     "bj29-hz.cn-hangzhou.data.alicloudccp.com"):
            with self.subTest(host=host):
                self.assertTrue(engine.allowed_download(f"https://{host}/file"))
        for url in ("http://cn-beijing-data.aliyundrive.net/file",
                    "https://cn-beijing-data.aliyundrive.net:444/file",
                    "https://user@cn-beijing-data.aliyundrive.net/file",
                    "https://aliyundrive.net.evil.test/file",
                    "https://aliyundrive.cloud.evil.test/file", "https://evilaliyundrive.cloud/file",
                    "https://evilaliyundrive.net/file", "https://127.0.0.1/file"):
            with self.subTest(url=url):
                self.assertFalse(engine.allowed_download(url))

    def test_select_and_seek_refresh(self):
        class Reply(io.BytesIO):
            status = 206
            headers = {"Content-Type": "video/mp4", "Content-Length": "3", "Content-Range": "bytes 20-22/40"}

        requested = []
        def upstream(url, headers, method):
            requested.append((url, headers.get("Range"), method))
            if len(requested) == 1:
                raise HTTPError(url, 403, "expired", {}, io.BytesIO())
            if headers.get("Range") == "bytes=20-20":
                reply = Reply(b"m")
                reply.headers = {**reply.headers, "Content-Length": "1", "Content-Range": "bytes 20-20/40"}
                return reply
            return Reply(b"mp4")

        item = {"provider": "aliyun", "file_id": "file", "path": "aliyun:file"}
        ticket = secrets.token_urlsafe(24)
        with tempfile.TemporaryDirectory() as state, patch.object(engine, "start_cleanup"), \
             patch.object(cloud, "playback", side_effect=[("https://cn-beijing-data.aliyundrive.net/file", {}),
                                                         ("https://bj29-hz.cn-hangzhou.data.alicloudccp.com/file", {})]), \
             patch.object(engine, "open_media", side_effect=upstream):
            engine.init(state, None)
            engine.TICKETS[ticket] = (0, item)
            url = engine.mint(ticket)
            try:
                with urlopen(Request(url, headers={"Range": "bytes=20-22"})) as reply:
                    self.assertEqual(reply.status, 206)
                    self.assertEqual(reply.headers["Content-Range"], "bytes 20-22/40")
                    self.assertEqual(reply.read(), b"mp4")
                with urlopen(Request(url, method="HEAD", headers={"Range": "bytes=20-22"})) as reply:
                    self.assertEqual(reply.status, 206)
                    self.assertEqual(reply.headers["Content-Type"], "video/mp4")
                    self.assertEqual(reply.headers["Content-Range"], "bytes 20-22/40")
                    self.assertEqual(reply.read(), b"")
                self.assertEqual([row[1:] for row in requested],
                                 [("bytes=20-22", "GET"), ("bytes=20-22", "GET"), ("bytes=20-20", "GET")])
            finally:
                engine.SERVER.shutdown()
                engine.SERVER.server_close()
                engine.SERVER = None

class MediaRangeChecks(unittest.TestCase):
    payload = bytes(range(26))

    class Reply(io.BytesIO):
        def __init__(self, body, status, headers):
            super().__init__(body)
            self.status, self.headers = status, headers

    def reply(self, headers):
        value = headers.get("Range")
        if value is None:
            return self.Reply(self.payload, 200, {"Content-Length": "26", "Content-Type": "video/mp4"})
        first, last = value.removeprefix("bytes=").split("-")
        if not first:
            offset, end = max(0, 26 - int(last)), 25
        else:
            offset, end = int(first), min(int(last), 25) if last else 25
        return self.Reply(self.payload[offset:end + 1], 206, {
            "Content-Range": f"bytes {offset}-{end}/26", "Content-Length": str(end - offset + 1),
            "Content-Type": "video/mp4", "ETag": '"same-file"'
        })

    @contextmanager
    def proxy(self, handler):
        ticket = "range-test"
        item = {"provider": "quark", "file_id": "file", "path": "quark:file"}
        self.requests = []

        def upstream(url, headers, method):
            self.requests.append((headers.get("Range"), headers.get("If-Range")))
            return handler(headers)

        with patch.object(engine, "MEDIA_CHUNK_SIZE", 8), \
             patch.object(engine, "TICKETS", {ticket: (time.monotonic(), item)}), \
             patch.object(engine, "ACTIVE", {ticket: (time.monotonic(), "file")}), \
             patch.object(engine, "READERS", {}), patch.object(engine, "LINK_REFRESHES", {}), \
             patch.object(engine, "LINKS", {ticket: (time.monotonic(), "https://media.quark.cn/video", {}, "file")}), \
             patch.object(engine, "open_media", side_effect=upstream), \
             ThreadingHTTPServer(("127.0.0.1", 0), engine.Playback) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                yield f"http://127.0.0.1:{server.server_port}/tvcloud/{ticket}/stream"
            finally:
                server.shutdown()

    def test_dialogue_tap_reuses_forwarded_bytes_and_resets_on_seek(self):
        prefix = bytes.fromhex("1a45dfa3810110")
        cluster = bytes.fromhex("1f43b67583e78101")
        self.payload = prefix + cluster + cluster + b"end"
        tap = engine.dialogue_tap.Tap("range-test")
        self.addCleanup(tap.close)
        with self.proxy(self.reply) as url:
            with urlopen(url) as response:
                self.assertEqual(response.read(), self.payload)
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(tap.read(), prefix)
        self.assertEqual(b"".join(iter(tap.read, None)), cluster + cluster + b"end")
        engine.dialogue_tap.observe("range-test", 700, cluster)
        self.assertEqual(tap.read(), b"")
        self.assertEqual(tap.read(), prefix)
        self.assertEqual(tap.read(), cluster)
        self.assertIsNone(tap.read())

    def test_whole_file_open_ended_bounded_suffix_and_head(self):
        for value, method, expected, status, ranges in (
            (None, "GET", self.payload, 200, ["bytes=0-7", "bytes=8-15", "bytes=16-23", "bytes=24-25"]),
            ("bytes=3-", "GET", self.payload[3:], 206, ["bytes=3-10", "bytes=11-18", "bytes=19-25"]),
            ("bytes=3-18", "GET", self.payload[3:19], 206, ["bytes=3-10", "bytes=11-18"]),
            ("bytes=-4", "GET", self.payload[-4:], 206, ["bytes=-4"]),
            ("bytes=4-6", "GET", self.payload[4:7], 206, ["bytes=4-6"]),
            (None, "HEAD", self.payload, 200, ["bytes=0-0"]),
            ("bytes=3-", "HEAD", self.payload[3:], 206, ["bytes=3-3"]),
            ("bytes=3-40", "HEAD", self.payload[3:], 206, ["bytes=3-3"]),
            ("bytes=-4", "HEAD", self.payload[-4:], 206, ["bytes=-1"]),
        ):
            with self.subTest(value=value, method=method), self.proxy(self.reply) as url:
                with urlopen(Request(url, headers={"Range": value} if value else {}, method=method)) as response:
                    self.assertEqual(response.status, status)
                    self.assertEqual(response.read(), b"" if method == "HEAD" else expected)
                    self.assertEqual(int(response.headers["Content-Length"]), len(expected))
                    self.assertEqual(response.headers.get("ETag"), '"same-file"')
                    if value is None:
                        self.assertIsNone(response.headers.get("Content-Range"))
                    else:
                        self.assertEqual(response.headers["Content-Range"], f"bytes {expected[0]}-{expected[-1]}/26")
                self.assertEqual(self.requests[0][0], ranges[0])
                self.assertCountEqual([row[0] for row in self.requests], ranges)
                self.assertTrue(all(row[1] == '\"same-file\"' for row in self.requests[1:]))

    def test_first_part_gets_exclusive_bandwidth_on_open_and_seek(self):
        for offset in (0, 5):
            release = Event()

            class First(self.Reply):
                def read1(self, size):
                    if self.tell() and not release.wait(2):
                        raise TimeoutError("fixture not released")
                    return super().read1(1)

            def upstream(headers):
                reply = self.reply(headers)
                if headers["Range"] == f"bytes={offset}-{offset + 7}":
                    return First(reply.getvalue(), reply.status, reply.headers)
                return reply

            with self.subTest(offset=offset), self.proxy(upstream) as url:
                request = Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
                with urlopen(request, timeout=3) as response:
                    try:
                        self.assertEqual(response.read(1), self.payload[offset:offset + 1])
                        self.assertEqual(self.requests, [(f"bytes={offset}-{offset + 7}", None)])
                    finally:
                        release.set()
                    self.assertEqual(response.read(), self.payload[offset + 1:])

    def test_range_window_measures_aggregate_gain_and_player_backpressure(self):
        window, mib = engine.MediaRangeWindow(), 1024**2
        self.assertEqual(window.lanes, 1)
        self.assertEqual(window.part_size(None), mib)
        window.observe(2 * mib, 1, 0, 1)
        self.assertEqual(window.lanes, 2)
        self.assertEqual(window.part_size(20 * mib), mib // 2)
        window.observe(4 * mib, 2, 0, 3)  # Same aggregate rate
        self.assertEqual(window.lanes, 1)
        self.assertEqual(window.part_size(20 * mib), 4 * mib)
        window.observe(2 * mib, 1, 0, 4)
        self.assertEqual(window.lanes, 1)
        window.observe(2 * mib, 1, 0, 24)  # Permit another probe later
        self.assertEqual(window.lanes, 2)
        self.assertEqual(window.part_size(20 * mib), mib // 2)
        window.observe(4 * mib, 1, 0, 25)
        self.assertEqual(window.lanes, 3)
        self.assertEqual(window.part_size(20 * mib), 2 * mib)
        self.assertEqual(window.part_size(4 * mib), (4 * mib + 2) // 3)
        window.observe(6 * mib, 1, 0, 26)
        self.assertEqual(window.lanes, 3)
        window.observe(6 * mib, 1.5, 0, 27.5)
        self.assertEqual(window.lanes, 2)
        window.observe(4 * mib, 1, 0.4, 28.5)
        self.assertEqual(window.lanes, 1)
        window.observe(2 * mib, 0.06, 0, 50)
        self.assertEqual(window.lanes, 1)
        window.observe(4 * mib, 1, 0, 51)
        self.assertEqual(window.lanes, 2)
        self.assertEqual(window.part_size(20 * mib), mib // 2)

    def test_truncated_hls_manifest_is_not_published(self):
        for status, headers in ((206, {"Content-Range": "bytes 0-7/100"}), (200, {"Content-Length": "100"})):
            def partial(_):
                return self.Reply(b"#EXTM3U\n", status, {**headers, "Content-Type": "application/vnd.apple.mpegurl"})

            with self.subTest(status=status), self.proxy(partial) as url:
                with self.assertRaises(HTTPError) as failure:
                    with urlopen(url, timeout=2) as response:
                        response.read()
                self.assertEqual(failure.exception.code, 502)
                failure.exception.close()

    def test_rate_limit_reaches_player_without_retrying_the_cdn(self):
        def limited(_):
            raise HTTPError("", 429, "busy", {"Retry-After": "30"}, None)

        with self.proxy(limited) as url:
            with self.assertRaises(HTTPError) as failure:
                urlopen(url, timeout=2)
            with failure.exception as response:
                self.assertEqual(response.code, 429)
                self.assertEqual(response.headers["Retry-After"], "30")
            self.assertEqual(len(self.requests), 1)

    def test_prefetch_is_parallel_but_output_stays_in_file_order(self):
        later_started = Event()

        def upstream(headers):
            if headers["Range"] == "bytes=8-15":
                if not later_started.wait(2):
                    raise TimeoutError("Prefetch was serialized")
            elif headers["Range"] == "bytes=16-23":
                later_started.set()
            return self.reply(headers)

        with self.proxy(upstream) as url:
            with urlopen(url, timeout=3) as response:
                self.assertEqual(response.read(), self.payload)
            self.assertTrue(later_started.is_set())

    def test_disconnect_stops_prefetch_before_reading_the_rest(self):
        started, release, closed = Event(), Event(), Event()
        reads = []

        class SlowReply(self.Reply):
            def read1(self, count):
                started.set()
                if not release.wait(3):
                    raise TimeoutError("fixture was not released")
                reads.append(count)
                return super().read1(1)

            def close(self):
                super().close()
                closed.set()

        def upstream(headers):
            reply = self.reply(headers)
            if headers["Range"] == "bytes=16-23":
                return SlowReply(reply.getvalue(), reply.status, reply.headers)
            return reply

        with self.proxy(upstream) as url:
            try:
                with urlopen(url, timeout=2) as response:
                    self.assertEqual(response.read(16), self.payload[:16])
                    self.assertTrue(started.wait(1))
                # No more data arrives for the previous reader to write. A
                # new seek on the same ticket must work without waiting for it.
                with urlopen(Request(url, headers={"Range": "bytes=24-25"}), timeout=1) as response:
                    self.assertEqual(response.read(), self.payload[24:])
                deadline = time.monotonic() + 1
                while engine.READERS and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertFalse(engine.READERS)
            finally:
                release.set()
                self.assertTrue(closed.wait(1))
            self.assertEqual(reads, [8])
            self.assertCountEqual([row[0] for row in self.requests],
                                  ["bytes=0-7", "bytes=8-15", "bytes=16-23", "bytes=24-25"])

    def test_download_link_can_refresh_between_parts(self):
        rejected = Event()

        def upstream(headers):
            if headers["Range"] == "bytes=8-15" and not rejected.is_set():
                rejected.set()
                raise HTTPError("", 403, "expired", {}, None)
            return self.reply(headers)

        with self.proxy(upstream) as url, \
             patch.object(cloud, "playback", return_value=("https://media.quark.cn/refreshed", {})) as refresh:
            with urlopen(url, timeout=3) as response:
                self.assertEqual(response.read(), self.payload)
            refresh.assert_called_once()
            self.assertEqual(sum(value == "bytes=8-15" for value, _ in self.requests), 2)

    def test_rejected_links_are_not_reused_or_retried_unchanged(self):
        for code, status in ((401, 401), (403, 502), (404, 404), (410, 410)):
            def unavailable(headers):
                raise HTTPError("", code, "not available", {}, None)

            with self.subTest(code=code), self.proxy(unavailable) as url, \
                 patch.object(cloud, "playback", return_value=("https://media.quark.cn/video", {})) as refresh:
                with self.assertRaises(HTTPError) as failure:
                    urlopen(url, timeout=2)
                self.assertEqual(failure.exception.code, status)
                failure.exception.close()
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(refresh.call_count, int(code in (401, 403)))
                self.assertNotIn("range-test", engine.LINKS)

    def test_short_seek_retries_open_and_resumes_only_missing_bytes(self):
        def upstream(headers):
            if len(self.requests) == 1:
                raise HTTPError("", 503, "transient", {}, None)
            reply = self.reply(headers)
            if len(self.requests) == 2:
                return self.Reply(reply.getvalue()[:2], reply.status, reply.headers)
            return reply

        with self.proxy(upstream) as url:
            with urlopen(Request(url, headers={"Range": "bytes=7-11"}), timeout=2) as response:
                self.assertEqual(response.read(), self.payload[7:12])
            self.assertEqual(self.requests, [("bytes=7-11", None), ("bytes=7-11", None),
                                             ("bytes=9-11", '"same-file"')])

    def test_open_and_body_share_retry_budget_and_respect_backoff(self):
        def broken(headers):
            if len(self.requests) < 3:
                raise TimeoutError()
            reply = self.reply(headers)
            return self.Reply(reply.getvalue()[:2], reply.status, reply.headers)

        with self.proxy(broken) as url:
            with urlopen(url, timeout=2) as response, self.assertRaises(IncompleteRead) as error:
                response.read()
            self.assertEqual(error.exception.partial, self.payload[:2])
            self.assertEqual(len(self.requests), 3)

        def busy(headers):
            raise HTTPError("", 503, "busy", {"Retry-After": "30"}, None)

        with self.proxy(busy) as url:
            with self.assertRaises(HTTPError) as failure:
                urlopen(url, timeout=2)
            self.assertEqual(failure.exception.code, 502)
            failure.exception.close()
            self.assertEqual(len(self.requests), 1)

    def test_partial_disconnect_resumes_missing_bytes_in_first_and_prefetched_parts(self):
        for broken_range, resumed in (("bytes=0-7", "bytes=3-7"), ("bytes=8-15", "bytes=11-15"),
                                      ("bytes=16-23", "bytes=19-23")):
            failed = Event()

            def upstream(headers):
                reply = self.reply(headers)
                if headers["Range"] == broken_range and not failed.is_set():
                    failed.set()
                    return self.Reply(reply.getvalue()[:3], reply.status, reply.headers)
                return reply

            with self.subTest(broken_range=broken_range), self.proxy(upstream) as url:
                with urlopen(url, timeout=3) as response:
                    self.assertEqual(response.read(), self.payload)
                self.assertIn((resumed, '"same-file"'), self.requests)

    def test_transient_upstream_failure_retries_but_corrupt_resume_is_rejected(self):
        for failure in ("timeout", "unavailable", "changed", "ignored"):
            failed = Event()

            def upstream(headers):
                reply = self.reply(headers)
                if headers["Range"] == "bytes=8-15" and not failed.is_set():
                    failed.set()
                    if failure == "timeout":
                        raise TimeoutError()
                    if failure == "unavailable":
                        raise HTTPError("", 503, "unavailable", {}, None)
                    return self.Reply(reply.getvalue()[:3], reply.status, reply.headers)
                if headers["Range"] == "bytes=11-15":
                    if failure == "changed": reply.headers["ETag"] = '"changed"'
                    if failure == "ignored": reply.status = 200
                return reply

            with self.subTest(failure=failure), self.proxy(upstream) as url:
                with urlopen(url, timeout=3) as response:
                    if failure in ("timeout", "unavailable"):
                        self.assertEqual(response.read(), self.payload)
                    else:
                        with self.assertRaises(IncompleteRead) as error:
                            response.read()
                        # The foreground part now streams immediately. Its
                        # three already-validated bytes are the last playable ones.
                        self.assertEqual(error.exception.partial, self.payload[:11])

    def test_bad_followup_closes_stream_without_appending_error_page(self):
        for failure in ("offset", "length", "truncated", "changed", "ignored", "auth", "status"):
            def upstream(headers):
                reply = self.reply(headers)
                if headers["Range"] == "bytes=0-7":
                    return reply
                if failure == "offset": reply.headers["Content-Range"] = "bytes 9-16/26"
                if failure == "length": reply.headers["Content-Length"] = "9"
                if failure == "truncated": return self.Reply(b"", reply.status, reply.headers)
                if failure == "changed": reply.headers["ETag"] = '\"another-file\"'
                if failure == "ignored": reply.status = 200
                if failure == "auth": raise cloud.SessionExpired()
                if failure == "status": raise HTTPError("", 500, "failed", {}, None)
                return reply

            with self.subTest(failure=failure), self.proxy(upstream) as url:
                with urlopen(url, timeout=2) as response:
                    with self.assertRaises(IncompleteRead) as error:
                        response.read()
                    self.assertEqual(error.exception.partial, self.payload[:8])

    def test_changed_file_during_prefetch_does_not_leak_a_partial_part(self):
        def upstream(headers):
            reply = self.reply(headers)
            if headers["Range"] == "bytes=16-23":
                return self.Reply(reply.getvalue()[:3], reply.status, reply.headers)
            if headers["Range"] == "bytes=19-23":
                reply.headers["ETag"] = '"changed"'
            return reply

        with self.proxy(upstream) as url:
            with urlopen(url, timeout=2) as response, self.assertRaises(IncompleteRead) as error:
                response.read()
            self.assertEqual(error.exception.partial, self.payload[:16])
            self.assertIn(("bytes=19-23", '"same-file"'), self.requests)

    def test_server_ignoring_initial_range_keeps_normal_full_response(self):
        with self.proxy(lambda _: self.reply({})) as url:
            with urlopen(url) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), self.payload)
            self.assertEqual(len(self.requests), 1)


class GreyMatcherChecks(unittest.TestCase):
    def tearDown(self):
        grey_matcher.configure(None)

    def test_scan_mixed_collection_but_not_bonus_only_folders(self):
        titles = ["玩具总动员4", "Toy Story 4"]
        folders = ["玩具总动员 1-4部+2部番外🔥", "玩具总动员4 导演剪辑版", "番外", "花絮", "剪辑版"]
        root = [{"dir": True, "file_name": name, "fid": str(i + 1)} for i, name in enumerate(folders)]
        def video(name):
            return {"fid": name, "file_name": name, "size": 700_000_000}

        main = video("Toy.Story.4.2019.2160p.mkv")
        other = video("Toy.Story.3.2010.1080p.mkv")
        bonus = video("玩具总动员4.2019.番外.mp4")
        pages = {"0": root, "1": [main, other, bonus], "2": [video("玩具总动员4.2019.mp4")]}
        def request(url, *args, **kwargs):
            if "/token?" in url:
                return {"data": {"stoken": "token"}}
            parent = url.split("pdir_fid=")[1].split("&")[0]
            return {"data": {"list": pages[parent]}}

        with patch.object(search, "request", side_effect=request):
            rows = search.files("quark", {"url": "https://pan.quark.cn/s/mixedextras"}, titles=titles, year="2019")
        codes = {row["name"]: grey_matcher.route_candidate(row, titles, "2019", None, None) for row in rows}
        self.assertEqual(codes, {main["file_name"]: "ok", bonus["file_name"]: "extra", "玩具总动员4.2019.mp4": "ok"})
        restored = next(row for row in rows if row["name"] == main["file_name"])
        self.assertEqual(restored["folders"], [folders[0]])

    def test_joined_episodes_keep_ranges_and_discrete_numbers_distinct(self):
        for marker, accepted in [
            ("S01E01-S01E03", {1, 2, 3}), ("S01E01~E03", {1, 2, 3}),
            ("S01.E01-S01.E03", {1, 2, 3}), ("S1 E1 — S1 E3", {1, 2, 3}),
            ("S01EP01-EP03", {1, 2, 3}), ("第1季 第1-3集", {1, 2, 3}),
            ("第一季第一集至第三集", {1, 2, 3}), ("S01E01~03", {1, 2, 3}),
            ("第1季 第1-3集.预告", set()), ("S01E01-1080p", {1}),
            ("S01E01+S01E03+S01E04", {1, 3, 4}), ("S01E01+E03+E04", {1, 3, 4}),
            ("S01E01+S01E03", {1, 3}), ("S01E01-S02E03", set()),
            ("S01E01.S01E03", set()), ("S01E01-S01E03.花絮", set()),
        ]:
            with self.subTest(marker=marker):
                row = {"name": f"怪诞小镇.{marker}.1080p.mkv"}
                self.assertEqual({ep for ep in range(1, 5)
                                  if grey_matcher.route_candidate(row, ["怪诞小镇"], "", 1, ep) == "ok"}, accepted)
                self.assertNotEqual(grey_matcher.route_candidate(row, ["怪诞小镇"], "", 2, 2), "ok")

    def test_episode_range_requires_an_unambiguous_season_folder(self):
        for folders, expected in [
            (["第一至三季", "第二季"], {1, 2, 3}), (["第一季"], set()),
            (["S01-S03"], set()), ([], set()),
        ]:
            with self.subTest(folders=folders):
                row = {"name": "怪诞小镇.第1集到第3集.mkv", "folders": folders}
                self.assertEqual({ep for ep in range(1, 5) if grey_matcher.route_candidate(
                    row, ["怪诞小镇"], "", 2, ep, multi=True) == "ok"}, expected)

    def test_numeric_release_tags_do_not_expand_episode_ranges(self):
        for tag in ("2024", "4K", "1080", "60fps", "10bit", "5.1", "2160p"):
            with self.subTest(tag=tag):
                row = {"name": f"怪诞小镇.S01E01-{tag}.mkv"}
                self.assertEqual([ep for ep in (1, 2, 4, 100)
                                  if grey_matcher.route_candidate(row, ["怪诞小镇"], "", 1, ep) == "ok"], [1])

    def test_movie_collection_needs_matching_folder_part_and_year(self):
        titles = ["玩具总动员5", "Toy Story 5"]
        name = "第5部.2026.1080p.CHS&ENG.mp4"
        folder = "[动漫]玩具总动员 1-5部"
        def route(filename, parent):
            item = {"name": filename, "folders": ["玩具总动员系列", parent]}
            code = grey_matcher.route_candidate(item, titles, "2026", None, None)
            self.assertEqual(item["name"], filename)
            return code

        self.assertEqual(route(name, folder), "ok")
        self.assertEqual(route("第五部.2026.mkv", "Toy Story 系列"), "ok")
        for filename, parent in (
            (name, "另一部电影 1-5部"), (name, "玩具总动员 1-4部"),
            ("第4部.2026.mp4", folder), ("第5部.2019.mp4", folder),
            ("第5部.1080p.mp4", folder), ("第5部.2026.花絮.mp4", folder),
            ("第5部.2026.Other.Movie.mp4", folder), ("第5部.2026.S01E02.mp4", folder),
        ):
            with self.subTest(filename=filename, parent=parent):
                self.assertNotEqual(route(filename, parent), "ok")

    def test_display_tag_on_exact_movie_share_requires_a_single_video(self):
        def route(note, count):
            item = {"name": "01.mkv", "video_count": count, "share_note": note, "share_notes": [note]}
            return grey_matcher.route_candidate(item, ["玩具总动员5"], "2026", None, None)

        self.assertEqual(route("玩具总动员5（真彩）", 1), "ok")
        self.assertNotEqual(route("玩具总动员5（真彩）", 2), "ok")
        self.assertNotEqual(route("玩具总动员4（真彩）", 1), "ok")
        self.assertNotEqual(route("玩具总动员5（预告）", 1), "ok")

    def test_release_names_preserve_episode_and_season_constraints(self):
        cases = [
            ("人间正道是沧桑", "人间正道是沧桑02.mp4"),
            ("小宝与康熙", "小宝与康熙02.mp4"),
            ("轩辕剑之天之痕", "轩辕剑之天之痕02 4K.mp4"),
            ("以你的心詮釋我的愛", "以你的心诠释我的爱 第一季 02.mp4"),
            ("花遊記", "花游记.Netflix.H265.1080P.WEB.02.mkv"),
            ("示例剧", "示例剧.S01EP02.mkv"),
            ("示例剧", "示例剧.第 02 集.mp4"),
            ("示例剧", "示例剧.S01E02.导演剪辑版.mkv"),
        ]
        for active in (False, True):
            grey_matcher.configure(runner=object())
            if not active:
                with patch.object(grey_matcher, "_resolve_bundle_dir", return_value=None):
                    self.assertFalse(grey_matcher.warm())
            else:
                self.assertTrue(grey_matcher.warm(), grey_matcher.status())
            for title, name in cases:
                with self.subTest(name=name, active=active):
                    item = {"name": name}
                    self.assertEqual(grey_matcher.route_candidate(item, [title], "", 1, 2), "ok")
                    self.assertEqual(grey_matcher.route_candidate(item, [title], "", 1, 3), "episode")
                    self.assertEqual(item["name"], name)
            for name, reason in [
                ("示例剧.S02EP02.mkv", "season"), ("示例剧 第二季 02.mp4", "season"),
                ("示例剧.S01EP03.02.mkv", "episode"), ("示例剧.第 03 集.02.mp4", "episode"),
                ("示例剧.S01EP02.第 3 集.mkv", "episode"), ("示例剧.中字外传.02.mkv", "episode"),
                ("示例剧.S01EP02.S01E03.mkv", "episode"),
                ("示例剧.S01E02.剪辑版.mkv", "extra"), ("示例剧.S01EP02.预告片.mkv", "extra"),
                ("示例剧2.mkv", "episode"), ("示例剧.2025.mkv", "episode"),
                ("示例剧.1080p.mkv", "episode"), ("示例剧外传02.mkv", "episode"),
                ("示例剧.5.02.mkv", "episode"), ("示例剧02.mkv", "season_ambiguous"),
            ]:
                with self.subTest(name=name, active=active):
                    self.assertEqual(grey_matcher.route_candidate({"name": name}, ["示例剧"], "", 1, 2,
                                                                  multi=True), reason)

    def test_partial_release_date_needs_an_independent_episode(self):
        for released, suffix, reason in [
            ("2025", "第2期", "ok"), ("2025-12", "S01EP02", "ok"),
            ("2025", "第3期", "episode"), ("2025", "", "date"),
            ("2024", "第2期", "date"), ("2025-11", "第2期", "date"),
            ("2025-12-27", "第2期", "date"), ("", "第2期", "date"),
            ("2025", "第2期.花絮", "extra"),
        ]:
            with self.subTest(released=released, suffix=suffix):
                item = {"name": f"节目名.2025-12-28.{suffix}.mkv"}
                self.assertEqual(grey_matcher.route_candidate(item, ["节目名"], "", 1, 2, released), reason)

    def test_dimensions_do_not_hide_movie_years_during_listing_or_routing(self):
        names = ["示例电影.1920x1080.mkv", "示例电影.2020.1920x1080.mkv", "示例电影.1920×1080.2024.mkv",
                 "示例电影.1920*1080.mkv", "示例电影.1080×1920.mkv", "示例电影.1920*1080.2020.mkv"]
        rows = [{"fid": str(i), "file_name": n, "size": 500_000_000} for i, n in enumerate(names)]
        with patch.object(search, "request", side_effect=[{"data": {"stoken": "t"}}, {"data": {"list": rows}}]):
            files = search.files("quark", {"url": "https://pan.quark.cn/s/dimensions"},
                                 titles=["示例电影"], year="2025")
        self.assertEqual([f["name"] for f in files], [names[0], names[2], names[3], names[4]])
        expected_codes = ["ok", "year", "year_adjacent", "ok", "ok", "year", "year"]
        for name, reason in zip(names + ["示例电影.1920.mkv"], expected_codes):
            self.assertEqual(grey_matcher.route_candidate({"name": name}, ["示例电影"], "2025", None, None), reason)
        for key, expected in (("folders", "ok"), ("share_notes", "title_missing")):
            item = {"name": "正片.mkv", key: ["示例电影.1920x1080"]}
            self.assertEqual(grey_matcher.route_candidate(item, ["示例电影"], "2025", None, None), expected)

    def test_build_record_strips_credentials_and_clamps_sibling_counts(self):
        item = {
            "provider": "quark",
            "share_id": "secret-share",
            "password": "abcd",
            "file_id": "f1",
            "file_token": "tok",
            "url": "https://pan.quark.cn/s/secret-share",
            "path": "aliyun:f1",
            "name": "Example.Film.2024.mkv",
            "folders": ["电影示例 (2024)"],
            "share_note": "电影示例 4K",
            "share_notes": ("电影示例 4K",),
            "size": 2 * 1024**3,
            "video_count": 3,
        }
        rec = grey_matcher.build_record(item, ("电影示例", "Example Film"), "2024", None, None, "", False,
                                        sibling_ok=5, sibling_total=2)
        self.assertTrue(grey_matcher.valid_item(rec))
        self.assertEqual(rec["sibling_ok"], 2)
        self.assertEqual(rec["sibling_total"], 2)
        self.assertEqual(rec["video_count"], 3)
        for forbidden in ("password", "share_id", "file_id", "file_token", "parent_id", "url", "path"):
            self.assertNotIn(forbidden, rec)

    def test_pack_helpers_and_fail_closed_when_bundle_missing(self):
        ids_b = grey_matcher._pack_i64_le([101, 202, 0])
        ev_b = grey_matcher._pack_f32_le([0.0, 1.5, -2.0])
        self.assertEqual(len(ids_b), 24)
        self.assertEqual(len(ev_b), 12)
        with tempfile.TemporaryDirectory() as empty_dir:
            grey_matcher.configure(None, bundle_dir=empty_dir)
            self.assertIsNone(grey_matcher.get_matcher())
            self.assertFalse(grey_matcher.status()["active"])

    def test_corrupt_router_is_never_loaded_or_used(self):
        grey_matcher.configure(runner=object())
        original = grey_matcher.pkgutil.get_data

        def altered(module, name):
            return b"corrupt" if name == "matcher613/router61.py" else original(module, name)

        with patch.object(grey_matcher.pkgutil, "get_data", side_effect=altered), \
             patch.object(grey_matcher, "_load_helpers") as load:
            item = {"name": "Example.2024.mkv"}
            args = item, ("Example",), "2024"
            self.assertEqual(grey_matcher.route_candidate(*args, None, None), matching.explain(*args))
            self.assertIn("router61.py", grey_matcher.status()["error"])
            load.assert_not_called()

    def test_engine_versions_rescues_grey_candidates_caches_and_isolates_hard_rejects(self):
        calls = []

        grey_matcher.configure(runner=object())
        self.assertTrue(grey_matcher.warm(), grey_matcher.status())

        def score_records(self, records, *, cancelled=None, pre_routed=None):
            calls.append([(r["name"], f, r["sibling_ok"], r["sibling_total"]) for r, f in zip(records, pre_routed)])
            out = []
            for r, f in zip(records, pre_routed):
                if "Alt.Name.2024" in r["name"]:
                    out.append({"route": f, "accepted": True, "p_match": 0.96, "error": None})
                elif "Broken.2024" in r["name"]:
                    out.append({"route": f, "accepted": False, "p_match": 0.0, "error": "nonfinite_logits"})
                else:
                    out.append({"route": f, "accepted": False, "p_match": 0.05, "error": None})
            return out

        files = [
            {"provider": "quark", "share_id": "s1", "file_id": "f_ok", "name": "电影示例.2024.4K.mkv",
             "folders": ["电影示例 (2024)"], "share_note": "电影示例", "size": 4 * 1024**3,
             "resolution": "4K", "label": "4K", "hdr": False, "video_count": 4},
            {"provider": "quark", "share_id": "s1", "file_id": "f_grey_yes", "name": "Alt.Name.2024.2160p.mkv",
             "folders": ["电影示例 (2024)"], "share_note": "电影示例", "size": 6 * 1024**3,
             "resolution": "4K", "label": "4K", "hdr": False, "video_count": 4},
            {"provider": "quark", "share_id": "s1", "file_id": "f_grey_no", "name": "Wrong.Movie.2024.1080p.mkv",
             "folders": ["电影示例 (2024)"], "share_note": "电影示例", "size": 3 * 1024**3,
             "resolution": "1080p", "label": "1080p", "hdr": False, "video_count": 4},
            {"provider": "quark", "share_id": "s1", "file_id": "f_grey_err", "name": "Broken.2024.1080p.mkv",
             "folders": ["电影示例 (2024)"], "share_note": "电影示例", "size": 2 * 1024**3,
             "resolution": "1080p", "label": "1080p", "hdr": False, "video_count": 4},
            {"provider": "quark", "share_id": "s1", "file_id": "f_hard", "name": "电影示例.2024.预告片.mp4",
             "folders": ["电影示例 (2024)"], "share_note": "电影示例", "size": 100 * 1024**2,
             "resolution": "1080p", "label": "1080p", "hdr": False, "video_count": 4},
        ]

        def fake_search(titles, access_task, season, max_videos, on_provider=None, *args, **kwargs):
            if on_provider:
                on_provider("quark", files)
            return {"files": files, "errors": [], "complete": True, "complete_providers": ["quark"]}

        stats = search.SearchStats()
        with patch.object(engine, "STATE", None), \
             patch.object(engine, "search_metadata", return_value={"name": "电影示例", "releaseInfo": "2024"}), \
             patch.object(search, "search", side_effect=fake_search), \
             patch.object(grey_matcher.ApprovedMatcher, "score_records", score_records):
            res = engine.versions("movie", "tmdb:999", None, None, 1, 1, providers=("quark",), preview_at=0, stats=stats)

        names = [x["name"] for x in res["files"]]
        self.assertEqual(names, ["Alt.Name.2024.2160p.mkv", "电影示例.2024.4K.mkv"])
        # Scored once during preview emit, then served from per-search cache on final emit.
        self.assertEqual(len(calls), 1)
        scored_names = {entry[0] for entry in calls[0]}
        self.assertEqual(scored_names, {"Alt.Name.2024.2160p.mkv", "Wrong.Movie.2024.1080p.mkv", "Broken.2024.1080p.mkv"})
        self.assertNotIn("电影示例.2024.预告片.mp4", scored_names)
        self.assertEqual(stats.funnel["grey_evaluated"], 3)
        self.assertEqual(stats.funnel["grey_accepted"], 1)
        self.assertEqual(stats.funnel["grey_rejected"], 1)
        self.assertEqual(stats.funnel["grey_errors"], 1)


if __name__ == "__main__":
    unittest.main()
