"""Read-only catalogue RPCs and the desktop service's public score projection."""
from concurrent.futures import CancelledError, FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import lru_cache
from html.parser import HTMLParser
from http.client import HTTPException
import json
import re
import threading
import time
from urllib.parse import quote

from . import ROOT

import browse_catalog
import engine
import search
import tmdb_catalog


_TYPES = {"movie": "movie", "series": "tv"}
_SHELVES = {"tmdb.trending", "tmdb.recent-acclaimed", "tmdb.language"}
_KEY = re.compile(r"(?:tmdb:|tt)[0-9]{1,12}")
_UID = re.compile(r"([ms])_(tmdb_[0-9]{1,12}|tt[0-9]{1,12})")
_IMDB = re.compile(r"tt[0-9]{1,12}")
_LANGUAGES = ("zh", "zh-TW", "en", "ja", "ko", "fr", "de", "es", "it", "pt")
_MDB_MAX = {"imdb": 10, "trakt": 100, "tmdb": 100, "tomatoes": 100, "audience": 100,
            "letterboxd": 5, "metacritic": 100, "mal": 10}
_MDB_ALIAS = {"popcorn": "audience", "tomatoesaudience": "audience", "myanimelist": "mal"}
_MEDIA_ERRORS = (OSError, HTTPException, LookupError, ValueError, TypeError, AttributeError, RuntimeError, OverflowError)
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="catalog")
_GENRES = {"Sci-Fi & Fantasy": "科幻奇幻", "Action & Adventure": "动作冒险",
           "War & Politics": "战争政治", "Documentary": "纪录片", "Reality": "真人秀",
           "Animation": "动画", "Talk": "脱口秀"}


class _Invalid(ValueError):
    """Only literal, safe messages cross the bridge."""


def _check(cancel):
    if cancel.is_set():
        raise CancelledError()


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _strings(values):
    if isinstance(values, str):
        return [values.strip()] if values.strip() else []
    return [v.strip() for v in values if _text(v)] if isinstance(values, list) else []


def _image(value, size="w342"):
    match = tmdb_catalog.POSTER_PATH.fullmatch(_text(value))
    return f"https://image.tmdb.org/t/p/{size}/{match[1]}" if match else ""


def _minutes(value):
    if type(value) is int:
        return value if 0 < value < 1440 else 0
    match = re.fullmatch(r"(?:(\d{1,2})\s*(?:h|小时))?\s*(?:(\d{1,3})\s*(?:min|m|分钟)?)?",
                         _text(value), re.I)
    if not match:
        return 0
    return _minutes(int(match[1] or 0) * 60 + int(match[2] or 0))


def _score(row):
    for field, source in (("tmdbRating", "TMDB"), ("imdbRating", "IMDb")):
        if type(row.get(field)) is bool:
            continue
        try:
            value = float(row.get(field))
        except (TypeError, ValueError):
            continue
        if 0 < value <= 10:
            return f"{value:.1f}", source
    return "", ""


def _cast(row):
    extra = row.get("app_extras")
    people = (extra.get("cast") if isinstance(extra, dict) else None) or row.get("cast")
    result = []
    for person in people if isinstance(people, list) else ():
        if isinstance(person, str):
            person = {"name": person}
        if isinstance(person, dict) and (name := _text(person.get("name"))):
            result.append({"name": name, "character": _text(person.get("character")),
                           "photo": _image(person.get("photo"), "w185")})
    return result


def _seasons(videos):
    episodes = {}
    for video in videos if isinstance(videos, list) else ():
        if not isinstance(video, dict):
            continue
        season, ep = video.get("season"), video.get("episode", video.get("number"))
        if type(season) is not int or type(ep) is not int or season < 0 or ep < 1:
            continue
        date = _text(video.get("released") or video.get("firstAired"))[:10]
        episodes.setdefault((season, ep), {
            "episode": ep, "name": _text(video.get("name") or video.get("title")) or f"第 {ep} 集",
            "desc": _text(video.get("overview") or video.get("description")),
            "date": date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else "",
            "minutes": _minutes(video.get("runtime")), "still": _image(video.get("thumbnail"), "w500"),
        })
    result = {}
    for (season, _), item in sorted(episodes.items()):
        result.setdefault(str(season), []).append(item)
    return result


def _card(row, media=None, key=None, *, full=False):
    if not isinstance(row, dict):
        return None
    media = media or row.get("type")
    key = key or _text(row.get("id"))
    name = _text(row.get("name"))
    if media not in _TYPES or not _KEY.fullmatch(key) or not name:
        return None
    year = str(row.get("year") or row.get("releaseInfo") or row.get("released") or "")[:4]
    genres = _strings(row.get("genres") or row.get("genre"))
    poster = _image(row.get("poster"))
    backdrop = _image(row.get("background"), "w1280")
    directors = _strings(row.get("director"))
    score, source = _score(row)
    imdb = _text(row.get("imdb_id"))
    return {
        "id": media[0] + "_" + key.replace(":", "_"), "key": key, "type": media, "tv": media == "series",
        "imdbId": imdb if _IMDB.fullmatch(imdb) else "",
        "name": name, "en": _text(row.get("originalName") or row.get("originalTitle") or row.get("en")),
        "poster": poster, "bg": backdrop, "still": _image(row.get("background"), "w780") or poster,
        "year": year if year.isascii() and year.isdigit() and len(year) == 4 else "",
        "released": _text(row.get("released"))[:10],
        "score": score, "scoreSource": source, "duration": _minutes(row.get("runtime")),
        "genre": " / ".join(_GENRES.get(g, g) for g in genres), "desc": _text(row.get("description")),
        "director": directors[0] if directors else "", "cast": _cast(row) if full else [],
        "seasons": _seasons(row.get("videos")) if full and media == "series" else {},
        "country": _text(row.get("country")), "language": _text(row.get("language")),
        "status": _text(row.get("status")),
    }


def _cards(rows, media=None):
    if not isinstance(rows, list):
        raise ValueError("Invalid catalogue")
    cards = {}
    for row in rows:
        item = _card(row, media)
        if item:
            cards.setdefault(item["id"], item)
    return list(cards.values())


@lru_cache(maxsize=1)
def _collections():
    categories = json.loads((ROOT / "assets" / "featured.json").read_text(encoding="utf-8"))
    for category in categories:
        category["cover"] = "https://image.tmdb.org/t/p/w780/" + category["cover"]
        for entry in category["lists"]:
            rule = tmdb_catalog.RULES[entry["id"]]
            entry["types"] = ["series" if t == "tv" else t for t in entry.get("types", ["movie"])]
            if votes := rule.get("minVotes"):
                classic = "上映或首播满十年 · " if rule.get("classic") else ""
                entry["description"] = f"{classic}TMDB 评分 ≥ 8.0 · 至少 {votes} 人评价"
            else:
                entry["description"] = "按 TMDB 热度排序"
    return categories


def _packet(page):
    return {"items": _cards(page["items"]), "next": page.get("nextCursor") or ""}


def _featured(p, cursor):
    entry = next((entry for c in _collections() for entry in c["lists"] if entry["id"] == p.get("list")), None)
    if not entry:
        raise _Invalid("请选择有效的片单。")
    kinds = entry["types"]
    kind = p.get("type") or ("all" if len(kinds) > 1 else kinds[0])
    if kind not in kinds and not (kind == "all" and len(kinds) > 1):
        raise _Invalid("片单类型无效。")
    return _packet(tmdb_catalog.page(entry["id"], _TYPES.get(kind, kind), cursor))


def _mixed_browse(filters, cursor, preview, cancel):
    positions = cursor.split("|") if cursor else ["", ""]
    order = filters.get("sort")
    ordered = order in ("rated", "new")
    if len(positions) != 2 or filters.get("form") or filters.get("status"):
        raise _Invalid("筛选条件无效，请重新选择。")

    def load(media, position):
        _check(cancel)
        if cursor and not position:
            return {"items": [], "next": "", "offset": 0}
        # Each sorted lane can resume partway through a cached TV page.
        base, mark, offset = position.partition("@")
        if mark and (not ordered or not re.fullmatch(r"[0-9]|1[0-9]", offset)):
            raise _Invalid("分页信息无效，请重新打开页面。")
        args = {**filters, "category": media}
        if media == "movie" and args.get("topic") == "悬疑犯罪":
            args["topic"] = "犯罪悬疑"
        page = _packet(browse_catalog.page(args, base, preview=preview))
        return {**page, "base": base, "offset": int(offset or 0)}

    jobs = [_POOL.submit(load, media, pos) for media, pos in zip(_TYPES, positions)]
    lanes = [job.result() for job in jobs]
    if ordered:
        def key(lane):
            card = lane["items"][lane["offset"]]
            return float(card["score"] or 0) if order == "rated" else card["released"] or card["year"]

        items = []
        while len(items) < 20:
            available = [lane for lane in lanes if lane["offset"] < len(lane["items"])]
            if not available or any(lane["next"] and lane["offset"] >= len(lane["items"]) for lane in lanes):
                break
            selected = max(available, key=key)
            items.append(selected["items"][selected["offset"]])
            selected["offset"] += 1
        for lane in lanes:
            if lane["offset"] < len(lane["items"]):
                lane["next"] = f'{lane["base"]}@{lane["offset"]}'
    else:
        items = [lane["items"][i] for i in range(max(len(l["items"]) for l in lanes))
                 for lane in lanes if i < len(lane["items"])]
    next_cursor = "|".join(l["next"] for l in lanes)
    return {"items": items, "next": "" if next_cursor == "|" else next_cursor}


def _browse(p, cursor, cancel):
    filters = p.get("filters", {})
    if not isinstance(filters, dict) or p.get("rating", "") not in ("", "7.0", "8.0", "8.5", "9.0"):
        raise _Invalid("筛选条件无效，请重新选择。")
    preview = not p.get("rating")
    if filters.get("category") == "all":
        result = _mixed_browse(filters, cursor, preview, cancel)
    else:
        result = _packet(browse_catalog.page(filters, cursor, preview=preview))
    if p.get("rating"):
        result["items"] = [m for m in result["items"] if float(m["score"] or 0) >= float(p["rating"])]
    return result


class _PeopleParser(HTMLParser):
    """Read TMDB's public people results and the poster links in the known-for rail."""

    def __init__(self, people):
        super().__init__()
        self.people = people
        self.results = {}
        self.current = None
        self.link = None
        self.subtitle = False
        self.found = False

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        classes = (attrs.get("class") or "").split()
        if attrs.get("id") == "person_results" or "horizontal_media_list" in classes or "credits_list" in classes:
            self.found = True
        if tag == "p" and self.people and "sub" in classes:
            self.subtitle = True
        if tag == "a":
            href = attrs.get("href") or ""
            if self.people and attrs.get("data-media-type") == "person":
                match = re.match(r"^/person/([0-9]{1,12})(?:[-?/]|$)", href)
                name = _text(attrs.get("title"))
                if match and name and attrs.get("data-media-adult") != "true":
                    self.current = self.results.setdefault(match[1], {
                        "id": match[1], "name": name, "photo": "", "role": "", "titles": [],
                    })
                    self.link = self.current
            elif match := tmdb_catalog.TITLE_PATH.match(href):
                if self.people and self.current and self.subtitle and attrs.get("title"):
                    self.current["titles"].append(attrs["title"])
                elif not self.people and "tooltip" not in classes and "tv" not in classes:
                    self.link = self.results.setdefault(match.groups(), {
                        "id": "tmdb:" + match[2], "type": "series" if match[1] == "tv" else "movie",
                    })
        if tag == "img" and self.link:
            if self.people:
                self.link["photo"] = _image(attrs.get("src"), "w185")
            elif "poster" in classes:
                self.link.update(poster=_image(attrs.get("src")), name=_text(attrs.get("alt")))

    def handle_data(self, data):
        if self.people and self.subtitle and self.current and not self.current["role"]:
            self.current["role"] = data.strip()
        if not self.people and self.link and not self.link.get("name") and data.strip():
            self.link["name"] = data.strip()

    def handle_endtag(self, tag):
        if tag == "a":
            self.link = None
        if tag == "p":
            self.subtitle = False


@lru_cache(maxsize=48)
def _people(query, bucket):
    parser = _PeopleParser(True)
    parser.feed(tmdb_catalog.html(tmdb_catalog.TMDB + "/search/person?language=zh-CN&query=" + quote(query, safe="")))
    if not parser.found:
        raise ValueError("Unexpected person catalogue")
    return list(parser.results.values())


@lru_cache(maxsize=64)
def _titles(query, media, bucket):
    path = f"/catalog/{media}/tmdb.search/search={quote(query, safe='')}.json"
    return _cards(search.request(engine.META + path, timeout=10)["metas"], media)


@lru_cache(maxsize=64)
def _title_preview(query, media, bucket):
    kind = _TYPES[media]
    url = tmdb_catalog.TMDB + f"/search/{kind}?language=zh-CN&query=" + quote(query, safe="")
    rows, _ = tmdb_catalog.parse_page(tmdb_catalog.html(url), kind, 1)
    return _cards(rows, media)


def _search(query, cancel, progress=None):
    if not 2 <= len(query) <= 80:
        raise _Invalid("请输入 2 至 80 个字符。")
    bucket = int(time.time() // 300)
    jobs = {_POOL.submit(_titles, query, media, bucket): media for media in _TYPES}
    jobs[_POOL.submit(_people, query, bucket)] = "person"
    result, failed, previews = {}, [], {}
    preview_at = time.monotonic() + 1.5
    try:
        while jobs:
            _check(cancel)
            # Only fetch a lightweight first page when the richer index is slow.
            if preview_at and time.monotonic() >= preview_at:
                preview_at = None
                for group in jobs.values():
                    if group in _TYPES:
                        previews[_POOL.submit(_title_preview, query, group, bucket)] = group
            done, _ = wait([*jobs, *previews], timeout=.15, return_when=FIRST_COMPLETED)
            for job in done:
                if job in previews:
                    group = previews.pop(job)
                    if group in result:
                        continue
                    try:
                        if cards := job.result():
                            result[group] = cards
                            if group in failed:
                                failed.remove(group)
                    except _MEDIA_ERRORS:
                        pass
                    continue
                group = jobs.pop(job)
                try:
                    result[group] = job.result() or result.get(group, [])
                except _MEDIA_ERRORS:
                    if group not in result:
                        failed.append(group)
            if done and jobs and progress and any(result.values()):
                progress({"items": result.get("movie", []) + result.get("series", []),
                          "people": result.get("person", []), "failed": list(failed),
                          "waiting": [k for k in jobs.values() if k not in result]})
    finally:
        for job in [*jobs, *previews]:
            job.cancel()
    if len(failed) == 3:
        raise _Invalid("搜索暂不可用，请检查网络后重试。")
    return {"items": result.get("movie", []) + result.get("series", []),
            "people": result.get("person", []), "failed": failed}


def _person(p, cancel):
    name, person_id = _text(p.get("name")), _text(p.get("id"))
    if not 1 <= len(name) <= 100 or person_id and not re.fullmatch(r"[0-9]{1,12}", person_id):
        raise _Invalid("人物资料无效。")
    if not person_id:
        matches = _people(name, int(time.time() // 300))
        if not matches:
            return {"items": []}
        person_id = next((r["id"] for r in matches if r["name"] == name), matches[0]["id"])
    _check(cancel)
    parser = _PeopleParser(False)
    parser.feed(tmdb_catalog.html(f"{tmdb_catalog.TMDB}/person/{person_id}?language=zh-CN", timeout=9))
    if not parser.found:
        raise ValueError("Unexpected person page")
    return {"items": _cards(list(parser.results.values()))}


def ratings(p, cancel, fetch):
    """Resolve a public media ID for the authenticated service. Return only display scores."""
    _check(cancel)
    match = _UID.fullmatch(_text(p.get("id")))
    imdb = p.get("imdbId", "")
    if not match or not isinstance(imdb, str) or imdb and not _IMDB.fullmatch(imdb):
        raise ValueError("评分查询编号无效。")
    kind = "movie" if match[1] == "m" else "show"
    key = match[2] if match[2].startswith("tt") else imdb or match[2]
    provider = "imdb" if key.startswith("tt") else "tmdb"
    path = f'/{provider}/{kind}/{key.removeprefix("tmdb_")}'
    try:
        response = fetch(path)
    except _MEDIA_ERRORS:
        _check(cancel)
        raise ValueError("暂时无法读取 MDBList 评分。") from None
    _check(cancel)
    if not isinstance(response, dict) or not isinstance(response.get("ratings") or [], list):
        raise ValueError("MDBList 评分数据无效。")
    result = {}
    for row in response.get("ratings") or []:
        if not isinstance(row, dict):
            continue
        raw = _text(row.get("source"))
        source = _MDB_ALIAS.get(raw, raw)
        value = row.get("value")
        if source not in _MDB_MAX or source in result or type(value) not in (float, int) or value < 0:
            continue
        if source == "letterboxd" and type(row.get("score")) in (float, int):
            if not 0 <= row["score"] <= 100:
                continue
            value = row["score"] / 20
        if 0 <= value <= _MDB_MAX[source]:
            result[source] = value
    keywords = response.get("keywords")
    tags = {_text(tag.get("name") if isinstance(tag, dict) else tag).split(".")[-1]
            for tag in keywords} if isinstance(keywords, list) else set()
    certified = []
    if result.get("tomatoes", 0) >= 70 and "certified-fresh" in tags:
        certified.append("tomatoes")
    if result.get("audience", 0) >= 80 and "certified-hot" in tags:
        certified.append("audience")
    return {"ratings": result, "certified": certified}


def _translation(language, media, key, bucket):
    try:
        base = engine.META.rsplit("/", 1)[0] + "/" + language
        data = engine.metadata(base, media, key, bucket)
        return data if isinstance(data, dict) else {}
    except _MEDIA_ERRORS:
        return {}  # An unavailable translation must not block the episode list.


def _localize(item, translated, info, images):
    localized = _card(translated, item["type"], item["key"], full=True)
    if not localized:
        return
    if info:
        for field in ("name", "desc", "genre", "director", "cast", "country", "language", "status"):
            if localized[field]:
                item[field] = localized[field]
    if images:
        if localized["poster"]:
            item["poster"] = localized["poster"]
            if not item["bg"]:
                item["still"] = localized["poster"]
        if localized["bg"]:
            item.update(bg=localized["bg"], still=localized["still"])
    # Never replace the episode inventory with a partial translation or rely on list order.
    for season, episodes in item["seasons"].items():
        lookup = {ep["episode"]: ep for ep in localized["seasons"].get(season, [])}
        for ep in episodes:
            other = lookup.get(ep["episode"])
            if not other:
                continue
            if info:
                if other["name"] != f'第 {ep["episode"]} 集':
                    ep["name"] = other["name"]
                ep["desc"] = other["desc"] or ep["desc"]
            if images:
                ep["still"] = other["still"] or ep["still"]


def _details(p, cancel):
    match = _UID.fullmatch(_text(p.get("id")))
    if not match:
        raise _Invalid("影片编号无效，请重新选择。")
    language = p.get("language", "zh")
    info, images = p.get("useBasicInfo", True), p.get("useArtwork", True)
    if language not in _LANGUAGES or not isinstance(info, bool) or not isinstance(images, bool):
        raise _Invalid("影片资料语言设置无效。")
    media = "movie" if match[1] == "m" else "series"
    key = match[2].replace("_", ":")
    bucket = int(time.time() // 1800)
    meta = engine.metadata(engine.META, media, key, bucket)
    item = _card(meta, media, key, full=True)
    if not item:
        raise _Invalid("影片详情暂时不可用。")
    _check(cancel)
    item["metaLanguage"] = language
    translated = None
    if language != "zh" and (info or images):
        translated = _POOL.submit(_translation, language, media, key, bucket)
    if not item["en"] and (language != "en" or not translated):
        item["en"] = _text(_translation("en", media, key, bucket).get("name"))
    if translated:
        _check(cancel)
        data = translated.result()
        _localize(item, data, info, images)
        if language == "en":
            item["en"] = _text(data.get("name")) or item["en"]
    return item


def dispatch(method: str, p: dict, cancel: threading.Event, progress=None):
    _check(cancel)
    if not isinstance(p, dict):
        raise ValueError("片库参数无效。")
    cursor = p.get("cursor", "")
    if not isinstance(cursor, str) or len(cursor) > 40:
        raise ValueError("分页信息无效，请重新打开页面。")
    try:
        if method == "catalog.seed":
            result = {"options": browse_catalog.options(), "collections": _collections()}
        elif method == "catalog.home":
            shelf, media = p.get("shelf"), p.get("type")
            if shelf not in _SHELVES or media not in _TYPES:
                raise _Invalid("首页分类无效。")
            option = "Mandarin" if shelf == "tmdb.language" else ""
            result = _packet(tmdb_catalog.discover_page(shelf, _TYPES[media], cursor, option=option))
        elif method == "catalog.browse":
            result = _browse(p, cursor, cancel)
        elif method == "catalog.featured":
            result = _featured(p, cursor)
        elif method == "catalog.search":
            result = _search(_text(p.get("query")), cancel, progress)
        elif method == "catalog.person":
            result = _person(p, cancel)
        elif method == "catalog.details":
            result = _details(p, cancel)
        else:
            raise _Invalid("未知的片库操作。")
    except _Invalid as error:
        raise ValueError(str(error)) from None
    except _MEDIA_ERRORS:
        _check(cancel)
        if method == "catalog.details":
            raise ValueError("加载影片详情失败，请稍后重试。") from None
        raise ValueError("片库暂时无法加载，请检查网络后重试。") from None
    _check(cancel)
    return result
