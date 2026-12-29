"""Desktop subtitle RPCs against fixed provider replies and local libmpv, without account access."""
import json
from concurrent.futures import CancelledError
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch
import wave

from cloudtv import subtitles as sub


STARTS = (1, 6, 14, 23, 32, 45, 51, 63, 68, 74, 82, 93)
MEDIA = {"type": "series", "key": "tmdb:123", "id": "s_tmdb_123", "name": "测试节目"}
PARAMS = {"media": MEDIA, "season": 1, "episode": 2}
URL = "https://subs5.strem.io/example.srt"
RELEASE = "Example.S01E02.1080p.WEB-DL"


def _srt(shift=0, drift=0):
    def stamp(sec):
        return f"00:{sec // 60:02d}:{sec % 60:02d},000"
    lines = []
    for i, t in enumerate(STARTS):
        t += shift + drift * i
        lines.append(f"{i + 1}\n{stamp(t)} --> {stamp(t + 2)}\n示例台词第{i + 1}句\n")
    return "\n".join(lines)


def _provider(url):
    if url == URL:
        return _srt(3).encode()
    if url.startswith(sub.providers.PROVIDERS["sv"] + "/"):
        raise OSError("provider offline")
    if not url.endswith("/series/tt12345%3A1%3A2.json"):
        raise AssertionError("Only the IMDb episode identifier may leave the machine")
    return json.dumps({"subtitles": [
        {"lang": "zh-cn", "url": URL, "movieReleaseName": RELEASE},
        {"lang": "zh", "url": "https://other.invalid/not-allowed.srt"},
        {"lang": "en", "url": "http://localhost/private.txt"}
    ]}).encode()


class SubtitlesTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.subs = sub.Subtitles(self.root)
        self.addCleanup(self.subs.close)
        self.cancel = Event()
        self.subs.set_media("http://127.0.0.1:1/tvcloud/local/stream")

    def local(self, text=None):
        path = self.root / "私有 台词.srt"
        path.write_text(text or _srt(), encoding="utf-8")
        return self.subs.register_local(path)["ticket"]

    def call(self, name, **p):
        return self.subs.dispatch("sub." + name, p, self.cancel)

    def test_local_cue_lookup_delay_and_undo_are_bound_to_the_track(self):
        with patch.object(sub.providers, "fetch", side_effect=AssertionError("Unexpected request")):
            ticket = self.local()
            staged = self.subs.resolve(ticket)
            self.assertNotIn("私有", staged.name)
            rows = self.call("cues", ticket=ticket, position=16.3, delay=2, query="台词第3")
            self.assertEqual(rows["current"], 2)
            self.assertEqual(rows["items"], [{"index": 2, "start": 14, "end": 16, "text": "示例台词第3句"}])
            result = self.call("line", ticket=ticket, index=2, position=12.75, delay=2)
            self.assertEqual(result["delay"], -1.25)
            with self.assertRaises(ValueError):
                self.call("undo", ticket=self.local(), undo=result["undo"])
            self.assertEqual(self.call("undo", ticket=ticket, undo=result["undo"])["delay"], 2)
            with self.assertRaises(ValueError):
                self.call("undo", ticket=ticket, undo=result["undo"])
            self.subs.set_media("http://127.0.0.1:1/tvcloud/next/stream")
            with self.assertRaises(ValueError):
                self.subs.resolve(ticket)
            self.assertFalse(staged.exists())
            self.assertTrue((self.root / "私有 台词.srt").exists())

    def test_encoding_multiline_and_styled_subtitles_preserve_original(self):
        ass = ("[Script Info]\nScriptType: v4.00+\n[Events]\n"
               "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
               "Dialogue: 0,0:00:01.25,0:00:05.50,Default,,0,0,0,,{\\b1}中文\\NEnglish, again\n")
        for filename, data, expected in (
            ("双语.ass", ass.encode(), "中文\nEnglish, again"),
            ("双语.SSA", ass.replace("0,0:", "Marked=0,0:").encode("utf-16"), "中文\nEnglish, again"),
            ("双语.vtt", b"WEBVTT\n\n00:01.250 --> 00:05.500 align:start\n<i>Hello</i>\n", "Hello"),
            ("简体.srt", "1\r\n00:00:01,250 --> 00:00:05,500\r\n中文".encode("gb18030"), "中文"),
            ("繁体.srt", "1\n00:00:01,250 --> 00:00:05,500\n臺灣".encode("big5"), "臺灣"),
        ):
            with self.subTest(filename):
                original = self.root / filename
                original.write_bytes(data)
                info = self.subs.register_local(original)
                row = self.call("cues", ticket=info["ticket"])["items"][0]
                self.assertEqual((row["start"], row["end"], row["text"]), (1.25, 5.5, expected))
                self.assertEqual(info["label"], filename)
                file = self.subs.resolve(info["ticket"])
                self.assertIn(expected.split("\n")[0], file.read_text("utf-8"))
                if filename.endswith(".ass"):
                    self.assertIn("{\\b1}", file.read_text("utf-8"))
                self.assertEqual(original.read_bytes(), data)

    @patch.object(sub.engine, "metadata", return_value={"imdb_id": "tt12345"})
    @patch.object(sub.providers, "fetch", side_effect=_provider)
    def test_series_search_load_reference_and_rollback(self, fetch, metadata):
        results = self.call("search", **PARAMS)
        self.assertEqual(len(results["items"]), 1)
        self.assertIn("1 个来源", results["message"])
        self.assertNotIn("https://", json.dumps(results))
        self.assertEqual(metadata.call_args.args[:3], (sub.engine.META, "series", MEDIA["key"]))
        key = results["items"][0]["id"]
        selected = self.call("download", id=key)
        calls = fetch.call_count
        self.assertEqual(self.call("download", id=key), selected)
        self.assertEqual(fetch.call_count, calls)
        self.assertEqual(selected["label"], RELEASE)
        self.assertTrue(self.subs.resolve(selected["ticket"]).is_file())
        self.assertNotIn("https://", json.dumps(selected))
        with self.assertRaises(ValueError):
            self.call("align", **PARAMS, ticket=selected["ticket"], referenceId=key)
        local = self.local()
        aligned = self.call("align", **PARAMS, ticket=local, referenceId=key, delay=-.75)
        self.assertEqual(aligned["delay"], 3)
        self.assertEqual(self.call("undo", ticket=local, undo=aligned["undo"])["delay"], -.75)
        auto = self.call("align", **PARAMS, ticket=local, sourceName=RELEASE + ".mkv")
        self.assertEqual(auto["delay"], 3)
        self.assertEqual(fetch.call_count, calls)
        with self.assertRaises(ValueError):
            self.call("align", **{**PARAMS, "episode": 3}, ticket=local, referenceId=key)
        with self.assertRaises(ValueError):
            self.call("align", **PARAMS, ticket=local, sourceName="Different cut")
        self.assertTrue(all("私有" not in str(c) for c in fetch.call_args_list))

    def test_imdb_movie_and_unavailable_providers(self):
        movie = {"type": "movie", "key": "tt0816692"}
        with patch.object(sub.engine, "metadata", side_effect=AssertionError("Unexpected lookup")), \
                patch.object(sub.providers, "fetch", return_value=b'{"subtitles": []}') as fetch:
            self.assertEqual(self.call("search", media=movie)["items"], [])
            self.assertTrue(all(c.args[0].endswith("/movie/tt0816692.json") for c in fetch.call_args_list))
            with self.assertRaises(ValueError):
                self.call("search", media={**movie, "key": "../bad"})
            with self.assertRaises(ValueError):
                self.call("search", media=MEDIA, season=1, episode=-1)
        with patch.object(sub.providers, "fetch", side_effect=OSError("private error details")):
            with self.assertRaisesRegex(ValueError, "无法连接"):
                self.call("search", media=movie)

    def test_drift_ambiguous_and_insufficient_references_are_rejected(self):
        original = sub._parse(_srt().encode())[2]
        shifted = sub._parse(_srt(3).encode())[2]
        self.assertEqual(sub._correction(shifted, original), -3)
        self.assertIsNone(sub._correction(shifted, original[:3]))
        self.assertIsNone(sub._correction(shifted, sub._parse(_srt(drift=1).encode())[2]))
        repeated = [sub.Cue(i * 5, i * 5 + 2, "完全重复的台词") for i in range(40)]
        self.assertIsNone(sub._correction(repeated, repeated))

    def test_cancel_expired_or_invalid_data_cannot_replace_the_current_selection(self):
        current = self.local()
        with patch.object(sub.providers, "fetch", side_effect=AssertionError("Unexpected request")):
            for value in ("file:///etc/passwd", "https://other.invalid/movie.srt", "../other", None):
                with self.assertRaises(ValueError):
                    self.call("download", id=value)
                with self.assertRaises(ValueError):
                    self.subs.resolve(value)
            with self.assertRaises(ValueError):
                self.call("register_local", path=str(self.root / "私有 台词.srt"))
            for data in (b"", b"invalid", b"\0" * 8, b" " * (sub.providers.LIMIT + 1)):
                bad = self.root / "bad.srt"
                bad.write_bytes(data)
                with self.assertRaises(ValueError):
                    self.subs.register_local(bad)
            self.cancel.set()
            with self.assertRaises(CancelledError):
                self.call("search", **PARAMS)
            self.assertTrue(self.subs.resolve(current).is_file())

    def test_new_media_while_downloading_discards_the_late_result(self):
        with patch.object(sub.engine, "metadata", return_value={"imdb_id": "tt12345"}), \
                patch.object(sub.providers, "fetch", side_effect=_provider):
            key = self.call("search", **PARAMS)["items"][0]["id"]

        def switch_episode(_):
            self.subs.set_media("another episode")
            return _srt().encode()

        with patch.object(sub.providers, "fetch", side_effect=switch_episode):
            with self.assertRaises(CancelledError):
                self.call("download", id=key)
        self.assertFalse(list(self.root.rglob("*.srt")))

    def test_offline_libmpv_audio_alignment_including_delay_sign(self):
        try:
            import mpv
        except (ImportError, OSError):
            self.skipTest("libmpv unavailable")
        # Non-musical synthetic activity windows, delayed exactly two seconds after each cue.
        media = self.root / "speech.wav"
        samples = bytearray(8000 * 100 * 2)
        for t in STARTS:
            samples[(t + 2) * 16000:(t + 4) * 16000] = b"\0\x10" * 16000
        with wave.open(str(media), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(samples)
        self.subs.set_media(str(media), 1)
        ticket = self.local()
        with patch.object(sub.providers, "fetch", side_effect=AssertionError("Unexpected request")):
            result = self.call("align", ticket=ticket, delay=-2.5)
        self.assertAlmostEqual(result["delay"], 2, places=2)
        self.assertIn("本机音轨", result["message"])
        player = mpv.MPV(config=False, vid="no", ao="null", pause=True, load_scripts=False, sub_auto="no")
        try:
            player.play(str(media))
            player.wait_for_property("duration", timeout=5)
            player.sub_add(str(self.subs.resolve(ticket)), "select", "选中的字幕")
            self.assertTrue(any(t["type"] == "sub" and t["selected"] for t in player.track_list))
            player.sub_delay = result["delay"]
            self.assertAlmostEqual(player.sub_delay, 2)
        finally:
            player.terminate()

    def test_audio_source_is_native_only_and_excludes_hls_and_credential_urls(self):
        base = "http://127.0.0.1:4357/tvcloud/play/stream"
        with patch.object(sub.engine, "provider_for_playback", return_value="aliyun"), \
                patch.object(sub.engine, "ACTIVE", {"play": (0, "file")}), \
                patch.object(sub.engine, "SEGMENTS", {}):
            self.assertEqual(sub._audio_input(base), base)
            for url in (base + ".m3u8", base + "?key=private", base + "#part",
                        base.replace("127.0.0.1", "user:pass@127.0.0.1"),
                        base.replace("127.0.0.1", "example.com"),
                        base.replace("/play/", "/expired/"), "https://example.com/media"):
                self.assertIsNone(sub._audio_input(url))
            sub.engine.SEGMENTS["play"] = {"part": "segment"}
            self.assertIsNone(sub._audio_input(base))
        self.subs.set_media("https://example.com/stream?token=private")
        with patch.object(sub, "_audio_input", wraps=sub._audio_input) as source:
            with self.assertRaisesRegex(ValueError, "片源版本"):
                self.call("align", ticket=self.local(), url=base)
            source.assert_called_once_with("https://example.com/stream?token=private")

    def test_proxy_libmpv_samples_only_around_playhead_and_preserves_tickets(self):
        try:
            import mpv
        except (ImportError, OSError):
            self.skipTest("libmpv unavailable")
        # The first ten minutes are silent. Only the window around 12:00 has dialogue.
        raw = BytesIO()
        samples = bytearray(8000 * 830 * 2)
        for start in STARTS:
            offset = (660 + start + 3) * 16000
            samples[offset:offset + 32000] = b"\0\x10" * 16000
        with wave.open(raw, "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(samples)
        data = raw.getvalue()
        requested = []

        @contextmanager
        def media(ticket, item, file, segment, byte_range, method):
            begin = int(byte_range[6:].split("-")[0]) if byte_range else 0
            requested.append((ticket, begin))
            reply = BytesIO(data[begin:])
            reply.status = 206 if byte_range else 200
            reply.headers = {"Content-Length": str(len(data) - begin), "Accept-Ranges": "bytes",
                             "Content-Type": "audio/wav"}
            if byte_range:
                reply.headers["Content-Range"] = f"bytes {begin}-{len(data) - 1}/{len(data)}"
            yield reply, "https://origin.invalid/audio.wav"

        server = ThreadingHTTPServer(("127.0.0.1", 0), sub.engine.Playback)
        self.addCleanup(server.server_close)
        tickets = {key: (0, {"provider": "aliyun"}) for key in ("player", "download")}
        active = {key: (0, "file") for key in tickets}
        with patch.multiple(sub.engine, SERVER=server, ACTIVE=active, TICKETS=tickets,
                            SEGMENTS={}, READERS={}, playback_media=media), \
                patch.object(sub, "_waveform_shift", wraps=sub._waveform_shift) as measured:
            Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
            try:
                self.subs.set_media(f"http://127.0.0.1:{server.server_port}/tvcloud/player/stream", 1)
                ticket = self.local(_srt(660))
                result = self.call("align", ticket=ticket, position=720, delay=-1)
                self.assertAlmostEqual(result["delay"], 3, places=2)
                self.assertIn("当前音轨", result["message"])
                self.assertEqual(self.call("undo", ticket=ticket, undo=result["undo"])["delay"], -1)
                self.assertLessEqual(len(measured.call_args.args[0]), 120 * 8000)
                self.assertEqual(measured.call_args.args[1][0].start, STARTS[0])
                self.assertTrue(any(offset > 600 * 16000 for _, offset in requested))
                self.assertEqual({key for key, _ in requested}, {"player"})
                self.assertEqual(set(active), {"player", "download"})
                self.assertEqual(active["download"], (0, "file"))
            finally:
                server.shutdown()
