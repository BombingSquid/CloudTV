"""Exercise the real desktop vault, GraphQL requests and timing logic without an account."""
from concurrent.futures import CancelledError
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from cloudtv import animeskip


def marker(at, kind):
    return {"at": at, "type": {"name": kind}}


def episode(season, number, *stamps):
    return {"season": season, "number": number, "baseDuration": 1440.0, "timestamps": list(stamps)}


class AnimeSkipTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.service = animeskip.AnimeSkip(self.path)
        # Never involve a developer's system keychain in these tests.
        self.service._vault.persistent = False
        self.cancel = threading.Event()
        self.media = {"type": "series", "name": "测试动画", "en": "Show", "key": "tmdb:99", "genre": "冒险 / 动画"}
        self.episode = {"media": self.media, "season": 2, "episode": 1}
        self.http = self.enterContext(patch.object(animeskip, "HTTPSConnection"))
        self.response = self.http.return_value.getresponse.return_value
        self.response.status = 200

    def replies(self, *data):
        self.response.read.side_effect = [json.dumps({"data": row}).encode() for row in data]

    def call(self, method, **params):
        return self.service.dispatch("anime." + method, params, self.cancel)

    def enable(self):
        self.call("toggle", enabled=True)
        self.replies({"findShowsByExternalId": []})
        result = self.call("save", client="PRIVATE_TEST_ID")
        self.assertTrue(result["configured"])
        self.assertNotIn("PRIVATE_TEST_ID", json.dumps(result))
        self.http.reset_mock()

    def test_config_is_opt_in_and_never_exposed(self):
        self.assertFalse(self.call("state")["enabled"])
        self.assertEqual(self.call("skips", **self.episode)["segments"], [])
        self.call("toggle", enabled=True)
        self.assertEqual(self.call("skips", **self.episode)["segments"], [])
        with self.assertRaises(ValueError):
            self.call("save", client="injected\nheader")
        self.http.assert_not_called()
        self.enable()
        self.assertFalse(list(self.path.glob("*")))
        self.call("toggle", enabled=False)
        self.assertEqual(self.call("skips", **self.episode)["segments"], [])
        self.assertTrue(self.call("state")["configured"])
        self.assertFalse(self.call("remove")["configured"])
        self.assertFalse(self.call("state")["enabled"])
        self.http.assert_not_called()

    def test_bad_id_cannot_replace_verified_id_or_expose_remote_errors(self):
        self.enable()
        for status in (302, 403, 429):
            self.response.status = status
            with self.assertRaises(ValueError):
                self.call("save", client="REJECTED_ID")
        self.response.status = 200
        self.response.read.side_effect = [b'{"errors":[{"message":"REJECTED_ID"}],"data":{}}']
        with self.assertRaises(ValueError) as caught:
            self.call("save", client="REJECTED_ID")
        self.assertNotIn("REJECTED_ID", str(caught.exception))
        self.assertEqual(self.service._vault.load("AnimeSkip")["client"], "PRIVATE_TEST_ID")

    def test_exact_title_season_and_next_scene_boundary(self):
        self.enable()
        self.replies({"searchShows": [{"id": "bad", "name": "Show II"}, {"id": "right", "name": "SHOW"}]},
                     {"findEpisodesByShowId": [
                         episode("1", "1", marker(0, "Intro"), marker(100, "Canon")),
                         episode("2", "1", marker(1340, "Mixed Credits"), marker(120, "Canon"),
                                 marker(30.5, "New Intro"), marker(1425, "After Credits")),
                         episode("2", "2", marker(1320, "Credits")),
                     ]})
        result = self.call("skips", **self.episode)
        self.assertEqual(result["segments"], [
            {"time": 30.5, "end": 120, "type": "intro"},
            {"time": 1340, "end": 1425, "type": "credits"},
        ])
        self.assertEqual(result["duration"], 1440.0)
        self.episode["episode"] = 2
        self.assertEqual(self.call("skips", **self.episode)["segments"][0]["end"], None)
        self.assertEqual(self.http.call_count, 2)  # The entire show was already fetched.
        self.http.assert_called_with("api.anime-skip.com", timeout=6)
        method, path, body, headers = self.http.return_value.request.call_args.args
        self.assertEqual((method, path), ("POST", "/graphql"))
        self.assertEqual(headers["X-Client-ID"], "PRIVATE_TEST_ID")
        self.assertEqual(json.loads(body)["variables"], {"id": "right"})
        self.assertNotIn(b"PRIVATE_TEST_ID", body)

    def test_anilist_mapping_rejects_incomplete_intro_and_ambiguous_episodes(self):
        self.enable()
        self.media.update(anilist=77, genre="")
        self.replies({"findShowsByExternalId": [{"id": "x"}]}, {"findEpisodesByShowId": [
            episode("2", "1", marker(-1, "intro"), marker(10, "mixed intro")),
            episode("2", "2", marker(0, "intro"), marker(9, "canon")),
            episode("2", "2", marker(0, "intro"), marker(19, "canon")),
            episode("1", "3", marker(0, "intro"), marker(20, "canon")),
        ]})
        for number in (1, 2, 3):
            self.episode["episode"] = number
            self.assertEqual(self.call("skips", **self.episode)["segments"], [])
        body = self.http.return_value.request.call_args_list[0].args[2]
        self.assertEqual(json.loads(body)["variables"], {"id": "77"})

    def test_no_request_for_unrelated_media_and_ambiguous_titles(self):
        self.enable()
        for item in ({"type": "movie"}, {"genre": "动作"}, {"type": "local"}):
            params = dict(self.episode, media=self.media | item)
            self.assertEqual(self.call("skips", **params)["segments"], [])
        self.http.assert_not_called()
        self.media["en"] = "原題"
        self.replies({"searchShows": [{"id": "a", "name": "Show"}, {"id": "b", "name": "Show"}]})
        with patch.object(animeskip.engine, "metadata", return_value={"name": "Show"}):
            self.assertEqual(self.call("skips", **self.episode)["segments"], [])
        self.assertEqual(self.http.call_count, 1)

    def test_cancel_during_validation_preserves_prior_settings(self):
        self.enable()
        def cancel_read(_limit):
            self.cancel.set()
            return b'{"data":{"findShowsByExternalId":[]}}'
        self.response.read.side_effect = cancel_read
        with self.assertRaises(CancelledError):
            self.call("save", client="NEW_ID")
        self.assertEqual(self.service._vault.load("AnimeSkip")["client"], "PRIVATE_TEST_ID")
        with self.assertRaises(CancelledError):
            self.call("remove")
        self.http.return_value.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
