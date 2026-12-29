"""Service contract tests use a loopback MediaBrowser/Stremio origin and isolated provider fixtures."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cloudtv import VERSION, services


class Origin(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, data, status=200):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(self.path)
        if self.path not in ("/Users/AuthenticateByName", "/emby/Users/AuthenticateByName"):
            return self.respond({}, 404)
        key = "X-Emby-Authorization" if self.path.startswith("/emby") else "Authorization"
        if (self.headers.get("User-Agent") != f"CloudTV/{VERSION}"
                or f'Version="{VERSION}"' not in self.headers.get(key, "")):
            return self.respond({"message": "Client version mismatch"}, 400)
        if "MediaBrowser" not in self.headers.get(key, "") or data != {"Username": "tester", "Pw": "PRIVATE_PASS"}:
            return self.respond({"message": "PRIVATE_DATA"}, 401)
        self.respond({"AccessToken": "PRIVATE_TOKEN", "User": {"Id": "42"}})

    def do_GET(self):
        url = urlsplit(self.path)
        self.server.requests.append(self.path)
        query = parse_qs(url.query)
        if url.path == "/PRIVATE_MANIFEST/manifest.json":
            return self.respond({"id": "org.test", "name": "扩展", "version": "1.0",
                                 "resources": [{"name": "stream", "types": ["series"], "idPrefixes": ["tt"]}]})
        if url.path == "/PRIVATE_MANIFEST/stream/series/tt123:2:4.json":
            return self.respond({"streams": [{"url": "file:///private"}, {"infoHash": "invalid"},
                                             {"url": "https://example.invalid/a", "behaviorHints": {"proxyHeaders": {1: 2}}},
                                             {"url": "https://example.invalid/b?sign=PRIVATE_URL",
                                              "name": "4K", "title": "扩展片源", "behaviorHints": {"videoSize": 512}}]})
        key = "X-Emby-Authorization" if self.path.startswith("/emby") else "Authorization"
        if 'Token="PRIVATE_TOKEN"' not in self.headers.get(key, ""):
            return self.respond({}, 403)
        if url.path in ("/Items", "/emby/Users/42/Items"):
            rows = [{"Name": "影片", "Type": "Movie", "Id": "13", "ProviderIds": {"Imdb": "tt567"},
                     "ProductionYear": 2022, "ImageTags": {"Primary": "tag"}, "MediaSources": [{"Id": "main"}]},
                    {"Name": "剧集", "Type": "Series", "Id": "15", "ProviderIds": {"Imdb": "tt123"}}]
            kinds = query["IncludeItemTypes"][0].split(",")
            rows = [r for r in rows if r["Type"] in kinds]
            return self.respond({"Items": rows, "TotalRecordCount": len(rows)})
        if url.path.endswith("/Shows/15/Episodes"):
            return self.respond({"Items": [{"Name": "第四集", "Id": "16", "ParentIndexNumber": 2, "IndexNumber": 4},
                                           {"Name": "第六集", "Id": "17", "ParentIndexNumber": 2, "IndexNumber": 6}]})
        if url.path.endswith("/Items/13/Images/Primary"):
            return self.respond(b"\xff\xd8\xfftest")
        if url.path.endswith("/Users/42"):
            return self.respond({"Id": "42"})
        return self.respond({}, 404)


class ServicesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
        cls.server.requests = []
        cls.url = "http://127.0.0.1:" + str(cls.server.server_port)
        worker = threading.Thread(target=cls.server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.server.requests.clear()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cancel = threading.Event()
        self.svc = services.Services(Path(temp.name))
        self.svc._vault.persistent = False
        self.addCleanup(self.svc.close)

    def call(self, name, **params):
        return self.svc.dispatch("svc." + name, params, self.cancel)

    def media_server(self, provider):
        return self.call("connect", provider=provider, url=self.url, username="tester", password="PRIVATE_PASS")

    def test_real_http_server_signin_catalog_episode_source_and_disconnect(self):
        for provider in ("jellyfin", "emby"):
            with self.subTest(provider=provider):
                state = self.media_server(provider)
                self.assertTrue(state[provider])
                self.assertNotIn("PRIVATE", json.dumps(state))
                self.assertNotIn("PRIVATE_PASS", json.dumps(self.svc._vault.load("Services")))
                self.assertTrue(self.call("test", provider=provider)[provider])
                page = self.call("library", provider=provider, query="剧集")
                self.assertNotIn("PRIVATE", json.dumps(page))
                self.assertEqual(page["total"], 2)
                movie, series = page["items"]
                self.assertTrue(movie["hasPoster"])
                self.assertTrue(self.call("poster", id=movie["serviceId"]).startswith("data:image/jpeg;base64,"))
                stream = urlsplit(self.svc.resolve(movie["serviceId"], self.cancel))
                self.assertEqual(stream.path, ("/emby" if provider == "emby" else "") + "/Videos/13/stream")
                self.assertEqual(parse_qs(stream.query)["api_key"], ["PRIVATE_TOKEN"])
                self.assertEqual(parse_qs(stream.query)["mediaSourceId"], ["main"])
                files = self.call("files", id=series["serviceId"])
                self.assertEqual([(x["season"], x["episode"]) for x in files], [(2, 4), (2, 6)])
                self.assertNotIn("PRIVATE", json.dumps(files))
                media = {"key": "tt123", "type": "series", "name": "剧集"}
                sources = self.call("sources", media=media, season=2, episode=4)
                self.assertEqual(len(sources), 1)
                self.assertIn("/Videos/16/stream?", self.svc.resolve(sources[0]["ticket"], self.cancel))
                self.call("set", key=provider + "Shows", value=False)
                self.assertEqual([], self.call("sources", media=media, season=2, episode=4))
                with self.assertRaises(services.ServiceError):
                    self.svc.resolve(files[0]["ticket"], self.cancel)
                self.call("disconnect", provider=provider)
                with self.assertRaises(services.ServiceError):
                    self.svc.resolve(movie["serviceId"], self.cancel)

    def test_http_extension_filters_unsupported_sources_and_revokes_after_disable(self):
        state = self.call("install", url=self.url + "/PRIVATE_MANIFEST/manifest.json")
        self.assertNotIn("PRIVATE", json.dumps(state))
        addon = state["addons"][0]
        params = {"media": {"type": "series", "key": "tmdb:23"}, "season": 2, "episode": 4}
        with patch.object(services.engine, "metadata", return_value={"imdb_id": "tt123"}):
            first = self.call("sources", **params)
            self.assertEqual(first, self.call("sources", **params))
            self.assertEqual(len(self.server.requests), 2)
            self.call("sources", refresh=True, **params)
            self.assertEqual(len(self.server.requests), 3)
        self.assertEqual(len(first), 1)
        row = first[0]
        self.assertNotIn("PRIVATE", json.dumps(row))
        self.assertEqual((row["provider"], row["resolution"], row["size"]), ("extension", "2160p", 512))
        self.assertTrue(row["ticket"].startswith("svc_"))
        self.assertIn("PRIVATE_URL", self.svc.resolve(row["ticket"], self.cancel))
        self.call("enable", id=addon["id"], enabled=False)
        self.assertEqual(self.call("sources", **params), [])
        with self.assertRaises(services.ServiceError):
            self.svc.resolve(row["ticket"], self.cancel)
        self.assertEqual(self.call("uninstall", id=addon["id"])["addons"], [])

    def test_network_errors_and_vault_failure_never_commit_unverified_access(self):
        for url in ("file:///x", "https://name:password@example.com/manifest.json", "http://example.com/manifest.json"):
            with self.assertRaises(services.ServiceError):
                self.call("install", url=url)
        with self.assertRaises(services.ServiceError) as failed:
            self.call("connect", provider="jellyfin", url=self.url, username="tester", password="bad")
        self.assertNotIn("PRIVATE", str(failed.exception))
        with patch.object(self.svc._vault, "save", side_effect=services.VaultError("系统拒绝访问。")):
            with self.assertRaises(services.ServiceError):
                self.media_server("jellyfin")
        self.assertFalse(self.call("state")["jellyfin"])
        self.cancel.set()
        with self.assertRaises(CancelledError):
            self.media_server("jellyfin")

    def test_source_picker_cancellation_does_not_wait_for_a_slow_extension(self):
        self.call("install", url=self.url + "/PRIVATE_MANIFEST/manifest.json")
        ready, release = threading.Event(), threading.Event()

        def slow_extension(*args):
            ready.set()
            release.wait(3)
            return []

        with patch.object(services, "_streams", side_effect=slow_extension), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.call, "sources", media={"type": "series", "key": "tt123"})
            try:
                self.assertTrue(ready.wait(1))
                self.cancel.set()
                with self.assertRaises(CancelledError):
                    future.result(timeout=1)
            finally:
                release.set()

    @patch.object(services, "_request")
    def test_public_extensions_reject_unsafe_targets_and_keep_signatures_native(self, request):
        request.side_effect = [
            {"id": "test", "name": "测试", "types": ["movie"], "resources": ["stream"]},
            {"streams": [{"url": "http://127.0.0.1:1234/video"}, {"url": "http://169.254.1.1/"},
                         {"url": "https://example.invalid/signed?token=PRIVATE",
                          "title": "https://example.invalid/signed?token=PRIVATE"}]},
        ]
        self.call("install", url="https://example.invalid/provider/manifest.json?access=PRIVATE")
        items = self.call("sources", media={"type": "movie", "key": "tt123"})
        self.assertEqual(len(items), 1)
        self.assertNotIn("PRIVATE", json.dumps(items))
        self.assertEqual(request.call_args.args[0], "https://example.invalid/provider/stream/movie/tt123.json?access=PRIVATE")

    @patch.object(services, "_request")
    def test_mdb_list_selection_is_profile_scoped_and_disconnect_resets_library(self, get):
        lists = [{"name": "周末", "ids": [27]}]
        get.side_effect = [{"id": 123}, lists, lists,
                           {"items": [{"mediatype": "movie", "id": 71, "title": "影片", "poster": "/movie.jpg"}],
                            "pagination": {"next_cursor": "page2"}},
                           {"items": [{"mediatype": "show", "title": "剧集", "imdb_id": "tt22"}]}]
        provider = "mdblist"
        self.call("connect", provider=provider, token="PRIVATE_KEY")
        self.assertEqual(get.call_args.kwargs["query"], {"apikey": "PRIVATE_KEY"})
        self.assertEqual(self.call("lists"), [{"id": "27", "name": "周末"}])
        self.call("select", ids=["27"])
        self.call("set", key="library", value="MDBList")
        page = self.call("library", provider=provider, list="27")
        self.assertEqual(get.call_args.kwargs["query"]["cursor"], "page2")
        self.assertEqual([i["id"] for i in page["items"]], ["m_tmdb_71", "s_tt22"])
        self.assertNotIn("PRIVATE", json.dumps(page))
        with self.assertRaises(services.ServiceError):
            self.call("library", provider=provider, list="26")
        state = self.call("disconnect", provider=provider)
        self.assertEqual((state["lists"], state["library"]), ([], "本机媒体库"))

    @patch.object(services, "_request")
    def test_trackers_use_client_specific_headers_and_real_id_fields(self, get):
        movie = {"movie": {"title": "电影", "ids": {"tmdb": 87}}}
        show = {"show": {"title": "剧", "ids": {"imdb": "tt32"}}}
        get.side_effect = [{"user": {"username": "test"}}, [movie], [show],
                           {"account": {"id": 11}}, {"movies": [movie], "shows": [show]}]
        for provider in ("trakt", "simkl"):
            self.call("connect", provider=provider, token="PRIVATE_TOKEN", client="PRIVATE_CLIENT")
            headers = get.call_args.kwargs["headers"]
            self.assertEqual(headers[provider + "-api-key"], "PRIVATE_CLIENT")
            self.assertEqual(headers["Authorization"], "Bearer PRIVATE_TOKEN")
            page = self.call("library", provider=provider, type="series")
            self.assertEqual(page["items"][0]["key"], "tt32")
            self.assertNotIn("PRIVATE", json.dumps(page))

    @patch.object(services, "_request")
    def test_cloud_files_are_resolved_only_after_selection(self, get):
        def envelope(data):
            return {"success": True, "data": data}

        cloud = {"id": 4, "files": [{"id": 0, "name": "movie.mp4", "size": 230}, {"id": 1, "name": "doc.txt"}]}
        url = "https://example.invalid/v?signature=PRIVATE"
        get.side_effect = [envelope({"id": 10}), envelope([cloud]), envelope([]), envelope([cloud]), envelope(url),
                           {"status": "success", "customer_id": "7"}, {"status": "success", "files": cloud["files"]},
                           {"status": "success", "link": url}]
        self.assertTrue(self.call("connect", provider="torbox", token="PRIVATE_TOKEN")["cloudLibrary"])
        page = self.call("library", provider="torbox", category="Web")
        self.assertEqual((page["total"], page["items"][0]["size"]), (1, 230))
        self.assertNotIn("PRIVATE", json.dumps(page))
        self.assertEqual(self.svc.resolve(page["items"][0]["serviceId"], self.cancel), url)
        self.assertEqual(get.call_args.kwargs["query"]["web_id"], "4")
        self.assertEqual(get.call_args.kwargs["query"]["file_id"], "0")
        self.call("connect", provider="premiumize", token="PRIVATE_KEY")
        ticket = self.call("library", provider="premiumize")["items"][0]["serviceId"]
        self.assertEqual(self.svc.resolve(ticket, self.cancel), url)
        self.call("set", key="cloudLibrary", value=False)
        with self.assertRaises(services.ServiceError):
            self.svc.resolve(ticket, self.cancel)


    @patch.object(services, "_request")
    def test_tracking_permissions_are_independent_and_reset_on_reconnect(self, get):
        get.side_effect = [{"user": {"username": "tester"}}, {"action": "start"},
                           {"added": {"movies": 1}}, {"deleted": {"movies": 1}}, {"user": {"username": "other"}}]
        auth = {"provider": "trakt", "token": "PRIVATE", "client": "APP"}
        media = {"type": "movie", "key": "tmdb:98"}
        play = {"provider": "trakt", "media": media, "progress": 5, "session": "s1", "phase": "start"}
        watch = {"provider": "trakt", "media": media, "action": "add", "confirmed": True}
        permission = {"provider": "trakt", "scope": "progress", "enabled": True}
        initial = self.call("connect", **auth)["tracking"]["trakt"]
        self.assertEqual(initial, {"progress": False, "watchlist": False})
        for name, params in (("scrobble", play), ("watchlist", watch), ("sharing", permission)):
            with self.assertRaises(services.ServiceError):
                self.call(name, **params)
        self.assertEqual(get.call_count, 1)
        self.call("sharing", **permission, consent=True)
        self.call("scrobble", **play)
        self.assertEqual(get.call_args.kwargs["body"], {"movie": {"ids": {"tmdb": 98}}, "progress": 5})
        with self.assertRaises(services.ServiceError):
            self.call("watchlist", **watch)
        self.call("sharing", provider="trakt", scope="watchlist", enabled=True, consent=True)
        with self.assertRaises(services.ServiceError):
            self.call("watchlist", **{**watch, "confirmed": False})
        self.call("watchlist", **watch)
        self.assertTrue(get.call_args.args[0].endswith("/sync/watchlist"))
        self.call("watchlist", **{**watch, "action": "remove"})
        self.assertTrue(get.call_args.args[0].endswith("/sync/watchlist/remove"))
        self.assertEqual(self.call("connect", **auth)["tracking"]["trakt"], initial)

    @patch.object(services, "_request")
    def test_trakt_pause_resume_and_finished_do_not_repeat_watched_history(self, get):
        get.side_effect = [{"user": {"username": "test"}}, {"action": "start"}, {"action": "pause"},
                           {"action": "start"}, {"action": "scrobble"}]
        self.call("connect", provider="trakt", token="PRIVATE", client="APP")
        self.call("sharing", provider="trakt", scope="progress", enabled=True, consent=True)
        params = {"provider": "trakt", "session": "desktop-1", "season": 2, "episode": 7,
                  "media": {"type": "series", "key": "tt7744"}}
        events = [("start", 1), ("start", 10), ("pause", 42), ("pause", 42), ("start", 42),
                  ("stop", 96), ("stop", 100), ("start", 100)]
        for phase, progress in events:
            self.call("scrobble", phase=phase, progress=progress, **params)
        self.assertEqual([req.args[0].split("/")[-1] for req in get.call_args_list[1:]],
                         ["start", "stop", "start", "stop"])
        self.assertEqual(get.call_args.kwargs["body"], {"show": {"ids": {"imdb": "tt7744"}},
                                                        "episode": {"season": 2, "number": 7}, "progress": 96})
        self.call("sharing", provider="trakt", scope="progress", enabled=False)
        with self.assertRaises(services.ServiceError):
            self.call("scrobble", phase="start", progress=50, **params)
        self.assertEqual(get.call_count, 5)

    @patch.object(services, "_request")
    def test_simkl_add_only_and_scrobble_pause(self, get):
        get.side_effect = [{"account": {"id": 44}}, {"added": {"shows": [{"to": "plantowatch"}]}},
                           {"action": "pause"}]
        self.call("connect", provider="simkl", token="PRIVATE", client="APP")
        for scope in ("progress", "watchlist"):
            self.call("sharing", provider="simkl", scope=scope, enabled=True, consent=True)
        media = {"type": "series", "key": "tmdb:981"}
        self.call("watchlist", provider="simkl", media=media, confirmed=True, action="add")
        self.assertEqual(get.call_args.kwargs["body"], {"shows": [{"ids": {"tmdb": 981}, "to": "plantowatch"}]})
        with self.assertRaises(services.ServiceError):
            self.call("watchlist", provider="simkl", media=media, confirmed=True, action="remove")
        self.call("scrobble", provider="simkl", media=media, session="s3", season=1, episode=9, progress=15, phase="pause")
        self.assertTrue(get.call_args.args[0].endswith("/scrobble/pause"))
        self.assertEqual(get.call_count, 3)

    @patch.object(services, "_request")
    def test_reading_remote_history_is_independent_of_writes(self, get):
        movie = {"title": "电影", "ids": {"tmdb": 12}}
        show = {"title": "剧集", "ids": {"imdb": "tt7788"}}
        get.side_effect = [
            {"account": {"id": 44}},
            {"shows": [{"show": show, "last_watched_at": "2026-07-03T20:10:30Z", "last_watched": "S02E03"},
                       {"show": show, "status": "plantowatch"}]},
            [{"movie": movie, "progress": 63, "paused_at": "2026-07-02T10:10:20Z"}],
            {"user": {"username": "tester"}}, [{"movie": movie, "watched_at": "2026-07-01T00:00:00Z"}],
            [{"show": show, "episode": {"season": 1, "number": 7}, "watched_at": "2026-07-03T12:00:00Z"}],
        ]
        self.call("connect", provider="simkl", token="PRIVATE", client="APP")
        entries = self.call("history", provider="simkl", mode="history")
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]["season"], entries[0]["episode"]), (2, 3))
        progress = self.call("history", provider="simkl", mode="progress")[0]
        self.assertEqual(progress["progress"], 63)
        self.call("connect", provider="trakt", token="PRIVATE", client="APP")
        entries = self.call("history", provider="trakt", mode="history")
        self.assertEqual([row["media"]["id"] for row in entries], ["s_tt7788", "m_tmdb_12"])
        self.assertTrue(all(req.kwargs["body"] is None for req in get.call_args_list[1:]))
        self.assertNotIn("PRIVATE", json.dumps(entries))

    @patch.object(services, "_request")
    def test_mdb_ratings_use_server_credentials_and_return_only_display_fields(self, get):
        get.side_effect = [{"id": 22}, {"ratings": [{"source": "imdb", "value": 8.1}], "private": "PRIVATE_DATA"}]
        with self.assertRaises(services.ServiceError):
            self.call("ratings", id="m_tmdb_9")
        self.call("connect", provider="mdblist", token="PRIVATE")
        result = self.call("ratings", id="m_tmdb_9")
        self.assertEqual(result, {"ratings": {"imdb": 8.1}, "certified": []})
        self.assertTrue(get.call_args.args[0].endswith("/tmdb/movie/9"))
        self.assertEqual(get.call_args.kwargs["query"]["apikey"], "PRIVATE")

