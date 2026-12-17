"""IMDb display scores for titles selected by the TMDB catalog."""
from collections import OrderedDict
import json
import re
from threading import Lock
import time
from urllib.parse import quote

from search import request


ID = re.compile(r"tt[0-9]{1,12}")
TITLE_LINK = re.compile(r"https?://(?:www\.)?imdb\.com/title/(tt[0-9]{1,12})/?(?:[?#].*)?")
HEADERS = {"Content-Type": "application/json", "Origin": "https://www.imdb.com", "X-Imdb-Client-Name": "imdb-web-next"}
RATINGS = OrderedDict()
RATINGS_LOCK = Lock()


def title_id(item):
    for value in (item.get("imdb_id"), item.get("id")):
        if isinstance(value, str) and ID.fullmatch(value):
            return value
    for link in item.get("links") or []:
        url = link.get("url") if isinstance(link, dict) and link.get("category") == "imdb" else None
        if isinstance(url, str) and (match := TITLE_LINK.fullmatch(url)):
            return match[1]
    return None


def rating_batch(ids):
    fields = " ".join(f't{i}:title(id:"{identifier}"){{id ratingsSummary{{aggregateRating}}}}'
                      for i, identifier in enumerate(ids))
    query = quote("{" + fields + "}", safe="")
    reply = request("https://caching.graphql.imdb.com/?query=" + query, headers=HEADERS, timeout=2)
    titles = reply.get("data")
    if not isinstance(titles, dict):
        raise ValueError("IMDb ratings unavailable")
    ratings = {}
    for i, identifier in enumerate(ids):
        key = f"t{i}"
        if key not in titles:
            continue
        title = titles[key] or {}
        value = (title.get("ratingsSummary") or {}).get("aggregateRating")
        if title.get("id") == identifier and (value is None or type(value) in (int, float) and 0 < value <= 10):
            ratings[identifier] = value
    return ratings


def ratings_for(values):
    ids = sorted({value for value in values if isinstance(value, str) and ID.fullmatch(value)})
    now = time.monotonic()
    with RATINGS_LOCK:
        ratings = {identifier: RATINGS[identifier][1] for identifier in ids
                   if identifier in RATINGS and RATINGS[identifier][0] > now}
    missing = [identifier for identifier in ids if identifier not in ratings]
    for start in range(0, len(missing), 32):
        try:
            recent = rating_batch(missing[start:start + 32])
        except (OSError, KeyError, TypeError, ValueError):
            break
        deadline = time.monotonic() + 21600
        with RATINGS_LOCK:
            for identifier, rating in recent.items():
                RATINGS[identifier] = (deadline, rating)
                RATINGS.move_to_end(identifier)
            while len(RATINGS) > 2048:
                RATINGS.popitem(last=False)
        ratings.update(recent)
    return ratings


def ratings_json(ids):
    return json.dumps(ratings_for(json.loads(ids)))


def verified_ratings(items):
    ids = [title_id(item) for item in items]
    ratings = ratings_for(ids)
    return [{**item, "imdbRating": ratings.get(identifier)} for item, identifier in zip(items, ids)]


def rated_page(page):
    return {**page, "items": verified_ratings(page["items"])}
