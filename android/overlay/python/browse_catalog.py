"""The discovery catalog, shared by TV, phone and web clients."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import lru_cache
import json
import re
import time
from urllib.parse import urlencode

from imdb_ratings import rated_page
from tmdb_catalog import (
    DETAILS, QUERIES, LANGUAGES, LIGHT_COMEDY, RULES, TV_HORROR, TV_THRILLER, packet, public_page, title_facts,
)


CARD_DETAILS = ThreadPoolExecutor(max_workers=4)
CATEGORIES = {"movie": "电影", "series": "剧集", "variety": "综艺", "animation": "动画", "documentary": "纪录片"}
FORMS = {"": "全部", "movie": "电影", "series": "剧集"}
REGIONS = {
    "CN": ("中国大陆", "CN"), "HK": ("中国香港", "HK"), "TW": ("中国台湾", "TW"), "JP": ("日本", "JP"),
    "KR": ("韩国", "KR"), "US": ("美国", "US"), "GB": ("英国", "GB"),
    "europe": ("欧洲", "AL|AD|AT|BE|BA|BG|BY|CH|CY|CZ|DE|DK|EE|ES|FI|FR|GB|GR|HR|HU|IE|IS|IT|LI|LT|LU|LV|"
               "MC|MD|ME|MK|MT|NL|NO|PL|PT|RO|RS|RU|SE|SI|SK|SM|UA|VA"),
    "IN": ("印度", "IN"), "sea": ("东南亚", "BN|KH|ID|LA|MY|MM|PH|SG|TH|TL|VN"),
    "FR": ("法国", "FR"), "DE": ("德国", "DE"), "CA": ("加拿大", "CA"), "AU": ("澳大利亚", "AU"),
}
LANGUAGE_LABELS = {"Mandarin": "普通话", "English": "英语", "Japanese": "日语", "Korean": "韩语", "French": "法语",
                   "German": "德语", "Spanish": "西班牙语", "Italian": "意大利语", "Hindi": "印地语", "Thai": "泰语",
                   "Russian": "俄语", "Portuguese": "葡萄牙语", "Arabic": "阿拉伯语", "Vietnamese": "越南语"}
STATUS = {"": "全部", "returning": "连载中", "ended": "已完结"}
TV_STATUS = {"returning": {"回归剧集", "正在播出", "连载中", "Returning Series"}, "ended": {"已完结", "Ended"}}
ORDERS = {"popular": "热度", "rated": "高分", "new": "最新"}
FILTER_KEYS = ("category", "form", "topic", "region", "period", "language", "status", "sort")
BASE = {"variety": RULES["popular-variety"]["genres"], "animation": "16", "documentary": "99"}


TOPICS = {
    "movie": {
        "剧情": {"genres": "18"}, "动作冒险": RULES["action-movie"], "喜剧": RULES["comedy-movie"],
        "爱情": RULES["romance-movie"], "科幻奇幻": RULES["fantasy-movie"], "犯罪悬疑": RULES["crime-movie"],
        "恐怖惊悚": {"genres": "27|53"}, "家庭": RULES["family-movie"], "历史战争": {"genres": "36|10752"},
        "传记": {"keywords": "5565"}, "音乐歌舞": {"genres": "10402"}, "体育": {"keywords": "6075"},
        "西部": {"genres": "37"},
    },
    "series": {
        "都市情感": RULES["romance-tv"], "家庭生活": {"genres": "10751", "exclude": (27, 53)},
        "青春校园": {"keywords": "6270|10683|190116"}, "职场": {"keywords": "6282|210605|212796"},
        "悬疑犯罪": RULES["crime-tv"], "古装历史": RULES["history-tv"], "动作冒险": RULES["action-tv"],
        "科幻奇幻": RULES["fantasy-tv"], "喜剧": RULES["comedy-tv"],
        "恐怖惊悚": {"keywords": "|".join(map(str, dict.fromkeys(TV_HORROR + TV_THRILLER)))},
        "战争政治": {"genres": "10768"}, "儿童": {"genres": "10762", "exclude": (27, 53)},
    },
    "variety": {
        "音乐舞台": RULES["music-variety"], "喜剧脱口秀": RULES["comedy-variety"],
        "旅行生活": RULES["travel-variety"], "美食": {"keywords": "10637|295152"},
        "竞技挑战": RULES["game-variety"], "恋爱观察": {"keywords": "215119"},
        "亲子家庭": {"keywords": "15025|157955"}, "访谈": {"genres": "10767"},
        "选秀": {"keywords": "8290"},
    },
    "animation": {
        "动作冒险": {"movie": RULES["action-movie"], "tv": RULES["action-tv"]},
        "喜剧": {"genres": "35", "exclude": LIGHT_COMEDY},
        "科幻奇幻": {"movie": RULES["fantasy-movie"], "tv": RULES["fantasy-tv"]},
        "热血竞技": {"keywords": "6075|271"}, "校园青春": {"keywords": "6270|10683|190116"},
        "家庭亲子": {"genres": "10751", "exclude": (27, 53)},
    },
    "documentary": {
        "自然地理": RULES["nature"], "历史考古": RULES["history"],
        "科学技术": RULES["science"], "人物传记": {"keywords": "5565|345747"}, "社会纪实": RULES["society"],
        "真实犯罪": {"keywords": "33722"}, "美食旅行": {"keywords": "10637|310315"},
        "艺术文化": {"keywords": "14893|162710"}, "体育": {"keywords": "6075"},
    },
}


def options(today=None):
    today = today or date.today()
    periods = {"": "不限", "year": "近一年"}
    periods.update({f"d{year}": f"{year}年代" for year in range(today.year // 10 * 10, 1899, -10)})
    periods.update({f"y{year}": str(year) for year in range(today.year, 1899, -1)})
    languages = {**{LANGUAGES[key]: label for key, label in LANGUAGE_LABELS.items()},
                 **{code: name for name, code in LANGUAGES.items() if name not in LANGUAGE_LABELS}}
    return {"category": CATEGORIES, "form": FORMS, "region": {"": "不限"} | {k: v[0] for k, v in REGIONS.items()},
            "period": periods, "language": {"": "不限"} | languages, "status": STATUS, "sort": ORDERS,
            **{"topic." + key: {"": "全部"} | {name: name for name in topics} for key, topics in TOPICS.items()}}


def options_json():
    return json.dumps(options(), ensure_ascii=False)


def query_for(selection, kind, today):
    category = selection["category"]
    topic = TOPICS[category].get(selection.get("topic"), {})
    topic = topic.get(kind, topic)
    base = BASE.get(category, "")
    genres = topic.get("genres", "")
    matches = ()
    if not genres or genres == base:
        genres = base or genres
    elif base and "|" not in base and "|" not in genres:
        genres = base + "," + genres
    elif base and base != genres:
        matches = tuple(map(int, genres.split("|")))
        genres = base
    field = "primary_release_date" if kind == "movie" else "first_air_date"
    order = selection.get("sort", "popular")
    query = {"sort_by": {"popular": "popularity.desc", "rated": "vote_average.desc", "new": field + ".desc"}[order],
             field + ".lte": today}
    if genres:
        query["with_genres"] = genres
    if keywords := topic.get("keywords"):
        query["with_keywords"] = keywords
    if region := selection.get("region"):
        query["with_origin_country"] = REGIONS[region][1]
    if language := selection.get("language"):
        query["with_original_language"] = language
    if period := selection.get("period"):
        if period == "year":
            query[field + ".gte"] = today - timedelta(days=365)
        else:
            start = int(period[1:])
            end = start + (9 if period.startswith("d") else 0)
            query[field + ".gte"] = date(start, 1, 1)
            query[field + ".lte"] = min(today, date(end, 12, 31))
    if kind == "movie":
        query["release_date.lte"] = query[field + ".lte"]
    if order == "rated":
        query["vote_average.gte"] = 8
        query["vote_count.gte"] = {"movie": 10000, "series": 2000}.get(category, 200 if kind == "movie" else 100)
    if kind == "tv" and selection.get("status"):
        query["with_status"] = "3" if selection["status"] == "ended" else "0"
    return query, matches, topic.get("exclude", (16,) if category == "variety" else ())


def normalize(filters, today):
    if any(key not in FILTER_KEYS or not isinstance(value, str) for key, value in filters.items()):
        raise ValueError("Invalid discovery filters")
    selection = {"category": "movie"} | {k: v for k, v in filters.items() if v}
    allowed = options(today)
    for key, value in selection.items():
        source = "topic." + selection["category"] if key == "topic" else key
        if value not in allowed.get(source, ()):
            raise ValueError("Invalid discovery filter")
    if selection["category"] not in ("animation", "documentary") and "form" in selection:
        raise ValueError("Invalid discovery form")
    if "status" in selection and selection["category"] != "series" and selection.get("form") != "series":
        raise ValueError("Invalid discovery status")
    return selection


@lru_cache(maxsize=96)
def source_page(kind, query_items, matches, excluded, status, index, bucket, preview=False):
    query = dict(query_items)
    rows, more = public_page(kind, urlencode(query), index, bucket)
    vote_floor = query.get("vote_count.gte", 0)
    required_genres = tuple(set(map(int, group.split("|"))) for group in query.get("with_genres", "").split(",") if group)
    requires_facts = bool(required_genres or matches or excluded or status or vote_floor)

    dates_need_details = query["sort_by"].endswith("_date.desc") or any(k.endswith("_date.gte") for k in query)
    use_list_dates = preview and not requires_facts and not dates_need_details

    def decorate(row):
        if use_list_dates and row.get("released"):
            return row
        try:
            facts = title_facts(kind, row["id"], bucket // 12)
        except (ValueError, OSError):
            return None if requires_facts else row
        scores = facts["aggregate"]
        score, votes = scores.get("ratingValue"), scores.get("ratingCount", 0)
        score = score if isinstance(score, (int, float)) else facts.get("rating")
        votes = votes if isinstance(votes, int) else 0
        if vote_floor and (score is None or not query["vote_average.gte"] <= score <= query.get("vote_average.lte", 10)
                           or votes < vote_floor):
            return False
        genres = facts["genres"]
        if (matches and not genres.intersection(matches)) or genres.intersection(excluded) or any(
                not genres.intersection(group) for group in required_genres):
            return False
        if status and facts["status"] not in TV_STATUS[status]:
            return False
        if kind == "tv" and (27 in excluded and facts["keywords"].intersection(TV_HORROR)
                             or 53 in excluded and facts["keywords"].intersection(TV_THRILLER)):
            return False
        released = facts["released"] or row.get("released")
        # Group films by the same one-decimal score shown on their cards.
        return {**row, "tmdbRating": int(score * 10 + 0.5) / 10 if score is not None else None,
                "imdb_id": facts["imdb_id"],
                "votes": votes, "description": facts["description"],
                "released": released[:10] if released else None}

    # Read list ratings and dates from actual TMDB facts before presenting filtered cards.
    enriched = (rows if use_list_dates and all(row.get("released") for row in rows)
                else list(DETAILS.map(decorate, rows)))
    if enriched and all(row is None for row in enriched):
        raise OSError("TMDB title facts unavailable")
    source = [row for row in enriched if row]
    field = "primary_release_date" if kind == "movie" else "first_air_date"
    lower, upper = query.get(field + ".gte"), query[field + ".lte"]
    source = [row for row in source if row.get("released") and
              (not lower or row["released"] >= lower.isoformat()) and row["released"] <= upper.isoformat()]
    if vote_floor:
        source.sort(key=rating_key, reverse=True)
    elif query["sort_by"].endswith("_date.desc"):
        source.sort(key=lambda row: row.get("released") or row.get("year") or "", reverse=True)
    return source, more and index < 500


def rating_key(row):
    return row.get("tmdbRating") or 0, row.get("votes") or 0


@lru_cache(maxsize=96)
def ranked_page(kind, query, matches, excluded, status, index, bucket):
    # Each one-decimal score is its own vote-count-ordered TMDB result set.
    # A cursor identifies both the score bucket and the page within that bucket.
    band, page_offset = divmod(index - 1, 500)
    filters = dict(query)
    if index == 1:
        leaders, more = public_page(kind, urlencode(filters), 1, bucket)
        if not leaders and not more:
            return [], 0
        # The first upstream card gives the highest displayed score for this query.
        if leaders:
            top = leaders[0].get("tmdbRating")
            if top is None:
                try:
                    facts = title_facts(kind, leaders[0]["id"], bucket // 12)
                    top = facts["aggregate"].get("ratingValue") or facts.get("rating")
                except (ValueError, OSError):
                    pass
            if isinstance(top, (float, int)):
                band = max(0, min(20, 100 - int(top * 10 + 0.5)))
    score = (100 - band) / 10
    lower = max(8, round(score - 0.05, 2))
    upper = min(10, round(score + 0.05 - 0.000001, 6))
    filters.update({"sort_by": "vote_count.desc", "vote_average.gte": lower, "vote_average.lte": upper})
    rows, more = source_page(kind, tuple(filters.items()), matches, excluded, status, page_offset + 1, bucket)
    if more:
        next_index = band * 500 + page_offset + 2
    else:
        next_index = (band + 1) * 500 + 1 if score > 8 else 0
    return rows, next_index


def page(filters, cursor="", preview=False):
    today = date.today()
    selection = normalize(filters, today)
    category = selection["category"]
    order = selection.get("sort", "popular")
    form = selection.get("form")
    kinds = ["movie"] if category == "movie" or form == "movie" else ["tv"] if category in ("series", "variety") or form == "series" else ["movie", "tv"]
    if cursor and not re.fullmatch(r"\d{1,5}\.\d{1,2}(?::\d{1,5}\.\d{1,2})?", cursor):
        raise ValueError("Invalid discovery cursor")
    positions = [list(map(int, part.split("."))) for part in cursor.split(":")] if cursor else [[1, 0] for _ in kinds]
    if len(positions) != len(kinds) or any(not 0 <= index <= (10500 if order == "rated" else 500) or offset > 20 for index, offset in positions):
        raise ValueError("Invalid discovery cursor")
    bucket = int(time.time() // 3600)
    queries = [query_for(selection, kind, today) for kind in kinds]
    buffers = [None for _ in kinds]
    scanned = [0 for _ in kinds]
    rows = []

    def load(lane):
        kind, index = kinds[lane], positions[lane][0]
        query, matches, excluded = queries[lane]
        args = (kind, tuple(query.items()), matches, excluded, selection.get("status"), index, bucket)
        if order == "rated":
            return ranked_page(*args)
        items, more = source_page(*args, preview=True) if preview else source_page(*args)
        return items, index + 1 if more else 0

    def key(lane):
        index, offset = positions[lane]
        row = buffers[lane][0][offset]
        if order == "rated":
            return rating_key(row)
        if order == "new":
            return row.get("released") or row.get("year") or ""
        return -index, -offset

    # Continue past sparse filtered pages while keeping work per request bounded.
    while len(rows) < 20:
        missing = [i for i, (index, _) in enumerate(positions) if index and buffers[i] is None]
        if any(scanned[i] >= 3 for i in missing):
            break
        for lane, work in [(i, QUERIES.submit(load, i)) for i in missing]:
            buffers[lane] = work.result()
            scanned[lane] += 1
        available = []
        for lane, position in enumerate(positions):
            if not position[0]:
                continue
            items, next_index = buffers[lane]
            if position[1] < len(items):
                available.append(lane)
            else:
                position[:] = [next_index, 0]
                buffers[lane] = None
        if any(index and buffers[i] is None for i, (index, _) in enumerate(positions)):
            continue
        if not available:
            break
        lane = max(available, key=key)
        rows.append(buffers[lane][0][positions[lane][1]])
        positions[lane][1] += 1
    more = any(index and (buffers[i] is None or offset < len(buffers[i][0]) or buffers[i][1])
               for i, (index, offset) in enumerate(positions))
    return packet(rows, ":".join(f"{index}.{offset}" for index, offset in positions) if more else None)


def page_json(filters, cursor):
    return json.dumps(rated_page(page(json.loads(filters), cursor)), ensure_ascii=False)


def preview_json(filters, cursor):
    return json.dumps(page(json.loads(filters), cursor, preview=True), ensure_ascii=False)


def card_details_json(keys):
    """Enrich cards already on the phone screen without changing their membership or order."""
    wanted = json.loads(keys)
    bucket = int(time.time() // 43200)

    def details(key):
        kind, identifier = key.split(":", 1)
        try:
            facts = title_facts("tv" if kind == "series" else "movie", identifier, bucket)
        except (OSError, ValueError):
            return None
        return {"key": key, "imdb_id": facts["imdb_id"], "description": facts["description"]}

    rows = [row for row in CARD_DETAILS.map(details, wanted) if row]
    return json.dumps(rated_page({"items": rows})["items"], ensure_ascii=False)
