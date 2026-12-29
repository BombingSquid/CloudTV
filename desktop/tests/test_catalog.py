import json
import threading
import unittest
from concurrent.futures import CancelledError
from unittest.mock import call, patch

from cloudtv import catalog


def request(method, **params):
    return catalog.dispatch("catalog." + method, params, threading.Event())


def page(*rows, cursor=None):
    return {"items": list(rows), "nextCursor": cursor}


class CatalogTest(unittest.TestCase):
    def setUp(self):
        catalog._people.cache_clear()
        catalog._titles.cache_clear()

    def test_seed_uses_all_tv_lists_and_live_discovery_options(self):
        seed = request("seed")
        collections = seed["collections"]
        self.assertEqual(len(collections), 6)
        entries = [entry["id"] for group in collections for entry in group["lists"]]
        self.assertEqual(len(entries), 30)
        self.assertEqual(set(entries), set(catalog.tmdb_catalog.RULES))
        self.assertEqual(seed["options"]["category"]["animation"], "动画")
        self.assertTrue(all(g["cover"].startswith("https://image.tmdb.org/") for g in collections))

    def test_home_routes_chinese_shelf_and_rejects_bad_rows(self):
        title = {"type": "series", "name": "剧", "id": "tmdb:100", "poster": "file:///home/private"}
        response = page(title, title, {**title, "id": "x:1"}, None, cursor="3")
        with patch.object(catalog.tmdb_catalog, "discover_page", return_value=response) as load:
            result = request("home", type="series", shelf="tmdb.language", cursor="2")
            load.assert_called_once_with("tmdb.language", "tv", "2", option="Mandarin")
        self.assertEqual(result["next"], "3")
        self.assertEqual([m["id"] for m in result["items"]], ["s_tmdb_100"])
        self.assertEqual(result["items"][0]["poster"], "")

    def test_complete_details_keep_requested_identity_and_episode_numbers(self):
        photo = "https://image.tmdb.org/t/p/original/test.jpg"
        meta = {
            "id": "tmdb:112", "imdb_id": "tt123", "name": "标题", "year": "2018-2021",
            "runtime": "1h5min", "genres": ["剧情", "Sci-Fi & Fantasy"], "imdbRating": "8.1",
            "director": ["导演甲"], "app_extras": {"cast": [{"name": "张三", "character": "小林", "photo": photo}]},
            "videos": [
                {"season": 1, "episode": 4, "name": "四", "runtime": "55min", "thumbnail": photo,
                 "overview": "剧情简介", "released": "2019-03-02T00:00:00Z"},
                {"season": 1, "number": 1, "title": "一"}, {"season": 1, "number": 1},
                {"season": 0, "episode": 2}, {"season": -1, "episode": 3}, {"episode": 0}, {},
            ],
        }
        with patch.object(catalog.engine, "metadata", side_effect=[meta, {"name": "Title"}]) as load:
            item = request("details", id="s_tt123")
        self.assertEqual(load.call_args_list[0].args[:3], (catalog.engine.META, "series", "tt123"))
        self.assertEqual((item["id"], item["key"], item["type"]), ("s_tt123", "tt123", "series"))
        self.assertEqual((item["en"], item["year"], item["duration"], item["director"]), ("Title", "2018", 65, "导演甲"))
        self.assertEqual(item["genre"], "剧情 / 科幻奇幻")
        self.assertEqual(item["cast"][0]["photo"], photo.replace("original", "w185"))
        self.assertEqual(list(item["seasons"]), ["0", "1"])
        self.assertEqual([e["episode"] for e in item["seasons"]["1"]], [1, 4])
        self.assertEqual(item["seasons"]["1"][1], {"episode": 4, "name": "四", "minutes": 55,
                         "desc": "剧情简介", "date": "2019-03-02", "still": photo.replace("original", "w500")})
        json.dumps(item, allow_nan=False)

    def test_localized_text_and_pictures_are_separate_and_preserve_episode_inventory(self):
        def art(name):
            return "https://image.tmdb.org/t/p/original/" + name + ".jpg"
        zh = {"name": "剧集", "description": "中文简介", "poster": art("zh"), "background": art("zh-bg"),
              "imdb_id": "tt456", "videos": [
                  {"season": 1, "episode": 1, "name": "第一集"},
                  {"season": 1, "episode": 2, "name": "第二集", "thumbnail": art("zh-2")},
              ]}
        ja = {"name": "ドラマ", "description": "", "poster": art("ja"),
              "videos": [{"season": 1, "episode": 2, "name": "第二話", "thumbnail": art("ja-2")}]}
        translations = {"zh": zh, "ja": ja, "en": {"name": "Series"}}
        with patch.object(catalog.engine, "metadata", side_effect=lambda url, *_: translations[url.rsplit("/", 1)[1]]):
            words = request("details", id="s_tmdb_45", language="ja", useArtwork=False)
            images = request("details", id="s_tmdb_45", language="ja", useBasicInfo=False)
        self.assertEqual((words["name"], words["en"], words["desc"]), ("ドラマ", "Series", "中文简介"))
        self.assertEqual(words["imdbId"], "tt456")
        self.assertTrue(words["poster"].endswith("zh.jpg"))
        self.assertEqual([e["name"] for e in words["seasons"]["1"]], ["第一集", "第二話"])
        self.assertEqual(images["name"], "剧集")
        self.assertTrue(images["bg"].endswith("zh-bg.jpg"))
        self.assertTrue(images["poster"].endswith("ja.jpg"))
        self.assertTrue(images["seasons"]["1"][1]["still"].endswith("ja-2.jpg"))

    def test_detail_language_is_allowlisted_and_translation_is_optional(self):
        with patch.object(catalog.engine, "metadata", side_effect=[{"name": "电影"}, TimeoutError()]) as load:
            with self.assertRaisesRegex(ValueError, "语言"):
                request("details", id="m_tt123", language="en/other")
            load.assert_not_called()
            item = request("details", id="m_tt123", language="en")
            self.assertEqual(item["name"], "电影")
            self.assertEqual(load.call_count, 2)
            self.assertEqual(load.call_args.args[0], catalog.engine.TMDB_EN)

    def test_ratings_match_tv_provider_names_scales_and_certification(self):
        payload = {"ratings": [
            {"source": "imdb", "value": 8.1}, {"source": "imdb", "value": 5},
            {"source": "trakt", "value": 82}, {"source": "tmdb", "value": 8.4},
            {"source": "tomatoes", "value": 80}, {"source": "popcorn", "value": 85},
            {"source": "letterboxd", "score": 88, "value": 4},
            {"source": "myanimelist", "value": 7.9}, {"source": "metacritic", "value": 101},
            {"source": "other", "value": 9}, None,
        ], "keywords": ["status.certified-fresh", {"name": "certified-hot"}], "private": "not forwarded"}
        paths = []
        def fetch(path):
            paths.append(path)
            return payload
        cancel = threading.Event()
        data = catalog.ratings({"id": "m_tmdb_123", "imdbId": "tt246"}, cancel, fetch)
        catalog.ratings({"id": "s_tmdb_34"}, cancel, fetch)
        catalog.ratings({"id": "s_tt2"}, cancel, fetch)
        self.assertEqual(paths, ["/imdb/movie/tt246", "/tmdb/show/34", "/imdb/show/tt2"])
        self.assertEqual(data, {"ratings": {"imdb": 8.1, "trakt": 82, "tmdb": 8.4, "tomatoes": 80,
                           "audience": 85, "letterboxd": 4.4, "mal": 7.9}, "certified": ["tomatoes", "audience"]})

    def test_ratings_validate_identifiers_before_using_service(self):
        with patch.object(catalog.engine, "metadata", side_effect=OSError("not for display")) as fetch:
            cancel = threading.Event()
            for params in ({"id": "m_tmdb_1/next"}, {"id": "m_tt12", "imdbId": "tt1?extra"}):
                with self.assertRaisesRegex(ValueError, "编号"):
                    catalog.ratings(params, cancel, fetch)
            fetch.assert_not_called()
            with self.assertRaises(ValueError) as error:
                catalog.ratings({"id": "m_tmdb_1"}, cancel, fetch)
            self.assertNotIn("not for display", str(error.exception))
            cancel.set()
            with self.assertRaises(CancelledError):
                catalog.ratings({"id": "m_tmdb_1"}, cancel, fetch)

    def test_browse_uses_verified_scores_and_resumes_only_remaining_lane(self):
        title = {"name": "剧", "id": "tmdb:2", "type": "series", "tmdbRating": 8.4}
        with patch.object(catalog.browse_catalog, "page", return_value=page(title, {**title, "id": "tt3", "tmdbRating": 7})) as load:
            result = request("browse", filters={"category": "all"}, cursor="|2.0", rating="8.0")
            load.assert_called_once_with({"category": "series"}, "2.0", preview=False)
        self.assertEqual(result["next"], "")
        self.assertEqual([m["id"] for m in result["items"]], ["s_tmdb_2"])
        self.assertEqual(result["items"][0]["scoreSource"], "TMDB")

    def test_mixed_rating_order_spans_page_boundary_without_repeats(self):
        def load(filters, cursor, preview):
            def title(number, score):
                return {"id": f"tmdb:{number}", "name": f"作品{number}", "type": filters["category"],
                        "tmdbRating": score}
            if filters["category"] == "series":
                return page(title(3, 9.1), title(4, 8.1))
            return page(title(2, 8.7)) if cursor else page(title(1, 9.0), cursor="2.0")

        filters = {"category": "all", "sort": "rated"}
        with patch.object(catalog.browse_catalog, "page", side_effect=load):
            first = request("browse", filters=filters)
            second = request("browse", filters=filters, cursor=first["next"])
        self.assertEqual([m["score"] for m in first["items"] + second["items"]], ["9.1", "9.0", "8.7", "8.1"])
        self.assertEqual(second["next"], "")

    def test_documentary_supports_both_forms_and_rejects_wrong_type(self):
        with patch.object(catalog.tmdb_catalog, "page", return_value=page()) as load:
            request("featured", list="nature")
            request("featured", list="nature", type="series", cursor="2")
            with self.assertRaisesRegex(ValueError, "片单类型"):
                request("featured", list="rated-tv", type="movie")
        self.assertEqual(load.call_args_list, [call("nature", "all", ""), call("nature", "tv", "2")])

    def test_parallel_search_and_person_works_use_real_response_shapes(self):
        def lookup(url, timeout):
            self.assertIn("search=A%26B%20C.json", url)
            if "/series/" in url:
                raise TimeoutError("upstream private information")
            return {"metas": [{"id": "tmdb:101", "name": "片名"}]}

        people = """<div id="person_results"><a data-media-type="person" href="/person/21-a" title="A &amp; B">
        <img src="https://media.themoviedb.org/t/p/w90_and_h90_face/test.jpg"></a>
        <p class="sub"><span>导演</span> • <a href="/movie/101-title" title="片名">片名</a></p></div>"""
        works = """<ul class="horizontal_media_list"><li><a href="/movie/101-a">
        <img class="poster" src="https://media.themoviedb.org/t/p/w130_and_h195_face/test.jpg" alt="片名"></a>
        <a class="title" href="/movie/101-a">片名</a></li></ul>"""
        with patch.object(catalog.search, "request", side_effect=lookup), patch.object(
                catalog.tmdb_catalog, "html", side_effect=[people, works]) as load:
            found = request("search", query="A&B C")
            self.assertEqual(found["failed"], ["series"])
            self.assertEqual(found["people"][0]["name"], "A & B")
            self.assertEqual(found["people"][0]["titles"], ["片名"])
            person = request("person", name="A & B", id="21")
            self.assertIn("/person/21?", load.call_args.args[0])
        self.assertEqual([m["id"] for m in person["items"]], [found["items"][0]["id"]])

    def test_validation_error_redaction_and_cancellation(self):
        event = threading.Event()
        with patch.object(catalog.engine, "metadata", side_effect=OSError("https://example.org/secret")) as load:
            with self.assertRaisesRegex(ValueError, "编号"):
                request("details", id="m_tmdb_12/other")
            event.set()
            with self.assertRaises(CancelledError):
                catalog.dispatch("catalog.details", {"id": "m_tt123"}, event)
            load.assert_not_called()
            with self.assertRaises(ValueError) as error:
                request("details", id="m_tmdb_12")
            self.assertNotIn("secret", str(error.exception))
            self.assertIn("失败", str(error.exception))


if __name__ == "__main__":
    unittest.main()
