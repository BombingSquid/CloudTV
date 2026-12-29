"""Opt-in Anime-Skip timestamps for desktop playback. Credentials stay in the profile vault."""
from collections import OrderedDict
from concurrent.futures import CancelledError
from http.client import HTTPSConnection, HTTPException
import json
import math
from pathlib import Path
import re
import threading
import time
import unicodedata

from cloudtv_macos.bridge import DesktopVault, VaultError
import engine


_BY_ID = """query ($id:String!) {
  findShowsByExternalId(service:ANILIST,serviceId:$id) { id }
}"""
_SEARCH = "query ($name:String!) { searchShows(search:$name) { id name } }"
_EPISODES = """query ($id:ID!) {
  findEpisodesByShowId(showId:$id) { season number baseDuration timestamps { at type { name } } }
}"""
_TYPES = {"intro": "intro", "new intro": "intro", "mixed intro": "intro",
          "credits": "credits", "new credits": "credits", "mixed credits": "credits"}
_ANIMATION = re.compile(r"动画|动漫|番剧|動畫|動漫|\b(?:animation|anime)\b", re.I)
_CLIENT = re.compile(r"[!-~]{1,128}")
_MAX_RESPONSE = 2 * 1024 * 1024


def _check(cancel):
    if cancel.is_set():
        raise CancelledError


def _query(client, query, variables, cancel):
    _check(cancel)
    # A fixed HTTPS origin with no redirect handling keeps X-Client-ID at Anime-Skip.
    conn = HTTPSConnection("api.anime-skip.com", timeout=6)
    try:
        body = json.dumps({"query": query, "variables": variables}).encode()
        conn.request("POST", "/graphql", body, {"Content-Type": "application/json", "X-Client-ID": client})
        response = conn.getresponse()
        _check(cancel)
        if response.status in (401, 403):
            raise ValueError("客户端 ID 无效或没有访问权限，请检查后重试。")
        if response.status == 429:
            raise ValueError("Anime-Skip 请求过于频繁，请稍后重试。")
        if response.status != 200:
            raise ValueError("Anime-Skip 暂时不可用，请稍后重试。")
        raw = response.read(_MAX_RESPONSE + 1)
        _check(cancel)
        if len(raw) > _MAX_RESPONSE:
            raise ValueError("Anime-Skip 返回的数据过大。")
        result = json.loads(raw)
    except (HTTPException, OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("无法读取 Anime-Skip 数据，请检查网络后重试。") from None
    finally:
        conn.close()
    if not isinstance(result, dict) or result.get("errors") or not isinstance(result.get("data"), dict):
        raise ValueError("Anime-Skip 查询失败，请检查客户端 ID 后重试。")
    return result["data"]


def _positive(value):
    return int(value) if re.fullmatch(r"[0-9]{1,10}", str(value)) else 0


def _seconds(value):
    return type(value) in (int, float) and 0 <= value <= 86400 and math.isfinite(value)


def _intervals(episode):
    """The next marker, including a non-skippable scene, ends a skip interval."""
    markers = {}
    for stamp in episode.get("timestamps") or []:
        if not isinstance(stamp, dict) or not _seconds(at := stamp.get("at")):
            continue
        kind = stamp.get("type")
        label = kind.get("name") if isinstance(kind, dict) else None
        action = _TYPES.get(label.strip().lower()) if isinstance(label, str) else None
        markers[at] = action if markers.get(at, action) == action else None

    times = sorted(markers)
    result = []
    for i, at in enumerate(times):
        kind = markers[at]
        end = times[i + 1] if i + 1 < len(times) else None
        # Never treat an unterminated opening as permission to skip the entire episode.
        if not kind or end is None and kind != "credits":
            continue
        result.append({"time": at, "end": end, "type": kind})
    return result


def _episode_index(rows):
    episodes = {}
    for item in rows:
        if not isinstance(item, dict) or not isinstance(item.get("timestamps"), list):
            continue
        season = 1 if item.get("season") in (None, "") else _positive(item["season"])
        number = _positive(item.get("number"))
        if not season or not number:
            continue
        key = (season, number)
        duration = item.get("baseDuration")
        if key in episodes:  # Multiple editions with the same numbering are ambiguous.
            episodes[key] = None
        else:
            episodes[key] = {"duration": duration if _seconds(duration) else None,
                             "segments": _intervals(item)}
    return episodes


def _title(value):
    if isinstance(value, str) and 0 < len(value) <= 200:
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    return ""


def _find_show(client, anilist, titles, cancel):
    if anilist:
        rows = _query(client, _BY_ID, {"id": str(anilist)}, cancel).get("findShowsByExternalId")
    else:
        # The desktop catalogue supplies IMDb/TMDB keys, not season-specific AniList IDs.
        # Use the service's own title search without requiring a second (Simkl) account.
        rows = []
        for title in titles:
            matches = _query(client, _SEARCH, {"name": title}, cancel).get("searchShows")
            if isinstance(matches, list):
                rows = [x for x in matches if isinstance(x, dict) and _title(x.get("name")) == _title(title)]
            if rows:
                break
    if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
        value = rows[0].get("id")
        if isinstance(value, str) and 0 < len(value) <= 128:
            return value
    return None


class AnimeSkip:
    def __init__(self, path: Path):
        self._vault = DesktopVault(path)
        self._lock = threading.Lock()
        self._revision = 0
        self._shows = OrderedDict()

    def dispatch(self, method, params, cancel):
        _check(cancel)
        if not isinstance(params, dict):
            raise ValueError("Anime-Skip 参数无效。")
        try:
            with self._lock:
                cfg = self._vault.load("AnimeSkip") or {}
                revision = self._revision
            if method == "anime.skips":
                if not cfg.get("enabled") or not cfg.get("client"):
                    return {"segments": []}
                return self._lookup(cfg["client"], revision, params, cancel)
            if method == "anime.save":
                client = params.get("client")
                if not isinstance(client, str) or not _CLIENT.fullmatch(client.strip()):
                    raise ValueError("请输入有效的 Anime-Skip 客户端 ID。")
                client = client.strip()
                # Same validation query as the TV client. Keep the old ID on failure.
                result = _query(client, _BY_ID, {"id": "1"}, cancel)
                if not isinstance(result.get("findShowsByExternalId"), list):
                    raise ValueError("未能验证客户端 ID。")
                cfg["client"] = client
            elif method == "anime.toggle" and type(params.get("enabled")) is bool:
                cfg["enabled"] = params["enabled"]
            elif method == "anime.remove":
                cfg = {}
            elif method != "anime.state":
                raise ValueError("Anime-Skip 操作无效。")
            if method != "anime.state":
                with self._lock:
                    _check(cancel)
                    if revision != self._revision:
                        raise ValueError("设置已变更，请重新打开 Anime-Skip。")
                    if cfg:
                        self._vault.save("AnimeSkip", cfg)
                    else:
                        self._vault.delete("AnimeSkip")
                    self._shows.clear()
                    self._revision += 1
            return {"enabled": bool(cfg.get("enabled")), "configured": bool(cfg.get("client")),
                    "persistent": self._vault.persistent}
        except VaultError as exc:
            raise ValueError(str(exc)) from None

    def _lookup(self, client, revision, params, cancel):
        media = params.get("media")
        season, episode = _positive(params.get("season")), _positive(params.get("episode"))
        empty = {"segments": []}
        if not isinstance(media, dict) or media.get("type") != "series" or not season or not episode:
            return empty
        anilist = _positive(media.get("anilist"))
        if not anilist and not _ANIMATION.search(_title(media.get("genre"))):
            return empty
        titles = tuple(dict.fromkeys(t.strip() for t in (media.get("en"), media.get("name")) if _title(t)))
        key = str(media.get("key") or "")
        identity = (key, anilist, titles)
        with self._lock:
            cached = self._shows.get(identity)
            if revision != self._revision:
                return empty
            if cached and time.monotonic() < cached[0]:
                self._shows.move_to_end(identity)
                return cached[1].get((season, episode)) or empty
        if (not anilist and not any(re.search("[a-zA-Z]", t) for t in titles)
                and re.fullmatch(r"(?:tmdb:|tt)[0-9]{1,12}", key)):
            # Some TMDB rows only carry Chinese and original Japanese titles.
            try:
                en = engine.metadata(engine.TMDB_EN, "series", key, int(time.time() // 1800)).get("name")
                if _title(en) and en not in titles:
                    titles = (en, *titles)
            except (HTTPException, OSError, LookupError, ValueError, TypeError, AttributeError, RuntimeError):
                pass
        _check(cancel)
        show = _find_show(client, anilist, titles, cancel)
        episodes = {}
        if show:
            result = _query(client, _EPISODES, {"id": show}, cancel)
            rows = result.get("findEpisodesByShowId")
            if isinstance(rows, list):
                episodes = _episode_index(rows)
        _check(cancel)
        with self._lock:
            if revision != self._revision:
                return empty
            self._shows[identity] = (time.monotonic() + 1800, episodes)
            if len(self._shows) > 12:
                self._shows.popitem(last=False)
        return episodes.get((season, episode)) or empty
