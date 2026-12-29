"""TMDB browsing and featured lists used by Android and desktop clients."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import lru_cache
from html.parser import HTMLParser
import json
import re
import time
from urllib.parse import urlencode

from imdb_ratings import TITLE_LINK, rated_page
from search import request


TMDB = "https://www.themoviedb.org"
ADDON = "https://tmdb.elfhosted.com/zh"
TITLE_PATH = re.compile(r"^/(movie|tv)/(\d{1,12})(?:[-?/#]|$)")
POSTER_PATH = re.compile(r"https://(?:media\.themoviedb\.org|image\.tmdb\.org)/t/p/[^/]+/([\w.-]+)")
YEAR = re.compile(r"\b\d{4}\b")
TITLE_ID = re.compile(r"tmdb:[0-9]{1,12}")
GENRE_SECTION = re.compile(r'<span class="genres">(.+?)</span>', re.DOTALL)
GENRE_LINK = re.compile(r'href="/genre/(\d+)')
KEYWORD_LINK = re.compile(r'href="/keyword/(\d+)')
SCORE = re.compile(r'class="user_score_chart"[^>]+data-percent="(\d+)"')
JSON_LD = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)
TITLE_STATUS = re.compile(r'<bdi>状态</bdi>\s*</strong>\s*([^<\n]+)')
HTML_HEADERS = {"Accept-Language": "zh-CN", "User-Agent": "TVCloud/1.0"}
DETAILS = ThreadPoolExecutor(max_workers=20)
QUERIES = ThreadPoolExecutor(max_workers=6)
LIGHT_COMEDY = (27, 53, 99)
TV_HORROR = (315058, 50009, 239680, 178647, 351957)
TV_THRILLER = (316362, 12565, 226769, 319190, 351957)
MOVIE_GENRES = {"冒险": 12, "剧情": 18, "动作": 28, "动画": 16, "历史": 36, "喜剧": 35, "奇幻": 14,
                "家庭": 10751, "恐怖": 27, "悬疑": 9648, "惊悚": 53, "战争": 10752, "爱情": 10749,
                "犯罪": 80, "电视电影": 10770, "科幻": 878, "纪录": 99, "西部": 37, "音乐": 10402}
TV_GENRES = {"科幻与奇幻": 10765, "战争与政治": 10768, "儿童": 10762, "剧情": 18, "动作冒险": 10759,
             "动画": 16, "喜剧": 35, "家庭": 10751, "恐怖": 0, "悬疑": 9648, "惊悚": 0, "新闻": 10763,
             "犯罪": 80, "真人秀": 10764, "纪录": 99, "肥皂剧": 10766, "脱口秀": 10767, "西部": 37}
LANGUAGES = {
    "Mandarin": "zh", "Afrikaans": "af", "Albanian": "sq", "Arabic": "ar", "Armenian": "hy", "Basque": "eu",
    "Belarusian": "be", "Bengali": "bn", "Breton": "br", "Bulgarian": "bg", "Catalan": "ca", "Chamorro": "ch",
    "Croatian": "hr", "Czech": "cs", "Danish": "da", "Dutch": "nl", "English": "en", "Esperanto": "eo",
    "Estonian": "et", "Finnish": "fi", "French": "fr", "Gaelic": "gd", "Galician": "gl", "Georgian": "ka",
    "German": "de", "Greek": "el", "Hebrew": "he", "Hindi": "hi", "Hungarian": "hu", "Indonesian": "id",
    "Irish": "ga", "Italian": "it", "Japanese": "ja", "Kannada": "kn", "Kazakh": "kk", "Kirghiz": "ky",
    "Korean": "ko", "Kurdish": "ku", "Latvian": "lv", "Lithuanian": "lt", "Malay": "ms", "Malayalam": "ml",
    "Marathi": "mr", "Nepali": "ne", "Norwegian": "no", "Norwegian Bokmål": "nb", "Occitan": "oc", "Persian": "fa",
    "Polish": "pl", "Portuguese": "pt", "Punjabi": "pa", "Romanian": "ro", "Russian": "ru", "Serbian": "sr",
    "Sinhalese": "si", "Slovak": "sk", "Slovenian": "sl", "Somali": "so", "Spanish": "es", "Swahili": "sw",
    "Swedish": "sv", "Tagalog": "tl", "Tamil": "ta", "Telugu": "te", "Thai": "th", "Turkish": "tr",
    "Ukrainian": "uk", "Urdu": "ur", "Uzbek": "uz", "Vietnamese": "vi", "Welsh": "cy", "Zulu": "zu",
}
RULES = {
    'rated-movie': {'minVotes': 10000},
    'rated-tv': {'minVotes': 2000},
    'classic-movie': {'minVotes': 1000, 'classic': True},
    'classic-tv': {'minVotes': 200, 'classic': True},
    'action-movie': {'genres': '28|12'},
    'fantasy-movie': {'genres': '878|14'},
    'crime-movie': {'genres': '9648|80', 'exclude': (99,)},
    'comedy-movie': {'genres': '35', 'exclude': LIGHT_COMEDY},
    'romance-movie': {'genres': '10749'},
    'family-movie': {'genres': '10751', 'exclude': (27, 53)},
    'crime-tv': {'genres': '9648|80', 'exclude': (99,)},
    'fantasy-tv': {'genres': '10765'},
    'action-tv': {'genres': '10759'},
    'romance-tv': {'genres': '18', 'keywords': '5768|326110'},
    'history-tv': {'genres': '18', 'keywords': '15012|192772', 'exclude': (16, 99, 10765)},
    'comedy-tv': {'genres': '35', 'exclude': LIGHT_COMEDY},
    'popular-variety': {'genres': '10764|10767', 'exclude': (16,)},
    'music-variety': {'genres': '10764|10767', 'keywords': '6383|378103', 'exclude': (16,)},
    'comedy-variety': {'genres': '10767|35', 'keywords': '9716', 'exclude': (16, 18, 27, 53)},
    'travel-variety': {'genres': '10764|10767', 'keywords': '257098|295152', 'exclude': (16,)},
    'game-variety': {'genres': '10764|10767', 'keywords': '4325|360736|358457|310294', 'exclude': (16,)},
    'animation-movie': {'genres': '16', 'exclude': (99,)},
    'animation-cn': {'genres': '16', 'countries': 'CN|HK|TW|MO', 'language': 'zh'},
    'animation-jp': {'genres': '16', 'countries': 'JP'},
    'animation-us': {'genres': '16', 'countries': 'US'},
    'animation-other': {'genres': '16', 'countries': 'AD|AE|AF|AG|AI|AL|AM|AO|AQ|AR|AS|AT|AU|AW|AX|AZ|BA|BB|BD|BE|BF|BG|BH|BI|BJ|BL|BM|BN|BO|BQ|BR|BS|BT|BV|BW|BY|BZ|CA|CC|CD|CF|CG|CH|CI|CK|CL|CM|CO|CR|CU|CV|CW|CX|CY|CZ|DE|DJ|DK|DM|DO|DZ|EC|EE|EG|EH|ER|ES|ET|FI|FJ|FK|FM|FO|FR|GA|GB|GD|GE|GF|GG|GH|GI|GL|GM|GN|GP|GQ|GR|GS|GT|GU|GW|GY|HM|HN|HR|HT|HU|ID|IE|IL|IM|IN|IO|IQ|IR|IS|IT|JE|JM|JO|KE|KG|KH|KI|KM|KN|KP|KR|KW|KY|KZ|LA|LB|LC|LI|LK|LR|LS|LT|LU|LV|LY|MA|MC|MD|ME|MF|MG|MH|MK|ML|MM|MN|MP|MQ|MR|MS|MT|MU|MV|MW|MX|MY|MZ|NA|NC|NE|NF|NG|NI|NL|NO|NP|NR|NU|NZ|OM|PA|PE|PF|PG|PH|PK|PL|PM|PN|PR|PS|PT|PW|PY|QA|RE|RO|RS|RU|RW|SA|SB|SC|SD|SE|SG|SH|SI|SJ|SK|SL|SM|SN|SO|SR|SS|ST|SV|SX|SY|SZ|TC|TD|TF|TG|TH|TJ|TK|TL|TM|TN|TO|TR|TT|TV|TZ|UA|UG|UM|UY|UZ|VA|VC|VE|VG|VI|VN|VU|WF|WS|YE|YT|ZA|ZM|ZW'},
    'nature': {'genres': '99', 'keywords': '221355|324404|9902|5647'},
    'history': {'genres': '99', 'keywords': '321490|282633|239635|383073'},
    'science': {'genres': '99', 'keywords': '325892|213773|287067'},
    'society': {'genres': '99', 'keywords': '194451|3679|204173'},
}


class CatalogCards(HTMLParser):
    def __init__(self, kind, page):
        super().__init__()
        self.kind, self.page = kind, page
        self.has_catalog = self.has_more = self.empty = False
        self.depth = 0
        self.card = None
        self.field = None
        self.pagination_depth = None
        self.results_depth = None
        self.items = {}

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        classes = (attrs.get("class") or "").split()
        if attrs.get("id") == "media_results":
            self.has_catalog = True
        if tag == "div":
            self.depth += 1
            if attrs.get("id") == "media_results" or "media-card-list" in classes:
                self.has_catalog = True
                if self.results_depth is None:
                    self.results_depth = self.depth
            if attrs.get("id") == f"pagination_page_{self.page}":
                self.pagination_depth = self.depth
            if self.results_depth is not None and self.card is None and (
                ("data-object-id" in attrs and "data-id" not in attrs) or "card" in classes
            ):
                self.card = {}
                self.card_depth = self.depth
        if tag == "a" and self.pagination_depth is not None and attrs.get("data-next-page") == str(self.page + 1):
            self.has_more = True
        if self.card is None:
            return
        if tag == "a" and (match := TITLE_PATH.match(attrs.get("href", ""))) and match[1] == self.kind:
            self.card["id"] = "tmdb:" + match[2]
        if tag == "h2":
            self.field = "name"
        if tag == "span" and ("release_date" in classes or "release-date" in classes):
            self.field = "year"
        if tag == "img" and "poster" in classes and (match := POSTER_PATH.fullmatch(attrs.get("src", ""))):
            self.card["poster"] = "https://image.tmdb.org/t/p/w342/" + match[1]
        if (score := attrs.get("data-percent", "")).isdigit() and 0 < int(score) <= 100:
            self.card["tmdbRating"] = int(score) / 10

    def handle_endtag(self, tag):
        if tag in ("h2", "span"):
            self.field = None
        if tag == "div":
            if self.card is not None and self.depth == self.card_depth:
                card, self.card = self.card, None
                name = card.get("name", "").strip()
                if name and "id" in card:
                    year = YEAR.search(card.get("year", ""))
                    release = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", card.get("year", ""))
                    self.items.setdefault(card["id"], {**card, "name": name, "year": year[0] if year else "",
                                                       "released": "-".join(value.zfill(2) for value in release.groups()) if release else None,
                                                       "type": "series" if self.kind == "tv" else "movie"})
            if self.depth == self.results_depth:
                self.results_depth = None
            if self.depth == self.pagination_depth:
                self.pagination_depth = None
            self.depth -= 1

    def handle_data(self, data):
        if "找不到和您查询相符的条目" in data or "No items were found that match your query" in data:
            self.empty = True
        if self.card is not None and self.field:
            self.card[self.field] = self.card.get(self.field, "") + data


def parse_page(html, kind, page):
    parser = CatalogCards(kind, page)
    parser.feed(html)
    parser.close()
    if not parser.has_catalog or not parser.items and not parser.empty:
        raise ValueError("TMDB discovery response is not a catalog page")
    return list(parser.items.values()), parser.has_more


def html(url, timeout=6):
    content = request(url, headers=HTML_HEADERS, timeout=timeout, raw=True)
    if len(content) > 2 * 1024 * 1024:
        raise ValueError("TMDB response exceeded 2 MiB")
    return content


@lru_cache(maxsize=768)
def title_facts(kind, identifier, bucket):
    content = html(f"{TMDB}/{kind}/{identifier.removeprefix('tmdb:')}?language=zh-CN")
    score = SCORE.search(content)
    genres = GENRE_SECTION.search(content)
    data = next((json.loads(script) for script in JSON_LD.findall(content)
                 if re.search(r'"@type"\s*:\s*"(?:Movie|TVSeries)"', script)), {})
    if score is None and not data:
        raise ValueError("TMDB title detail is unavailable")
    rating = int(score[1]) if score else 0
    status = TITLE_STATUS.search(content)
    links = data.get("sameAs")
    if isinstance(links, str):
        links = [links]
    imdb = next((match[1] for link in links if isinstance(link, str)
                 and (match := TITLE_LINK.fullmatch(link))), None) if isinstance(links, list) else None
    return {"rating": rating / 10 if 0 < rating <= 100 else None,
            "genres": set(map(int, GENRE_LINK.findall(genres[1]))) if genres else set(),
            "keywords": set(map(int, KEYWORD_LINK.findall(content))) if kind == "tv" else set(),
            "aggregate": data.get("aggregateRating") or {}, "description": data.get("description"),
            "released": data.get("startDate" if kind == "tv" else "datePublished"),
            "status": status[1].strip() if status else None, "imdb_id": imdb}


def with_details(rows, kind, excluded, minimum):
    def decorate(row):
        try:
            facts = title_facts(kind, row["id"], int(time.time() // 43200))
        except (OSError, ValueError):
            return None if excluded or minimum else row
        score, genres, keywords = facts["rating"], facts["genres"], facts["keywords"]
        if genres.intersection(excluded):
            return False
        if kind == "tv" and (27 in excluded and keywords.intersection(TV_HORROR)
                             or 53 in excluded and keywords.intersection(TV_THRILLER)):
            return False
        if minimum and (score is None or score < minimum):
            return False
        return {**row, "tmdbRating": score, "imdb_id": facts["imdb_id"]}
    decorated = list(DETAILS.map(decorate, rows))
    if decorated and all(row is None for row in decorated):
        raise OSError("TMDB title details are unavailable")
    return [row for row in decorated if row]


def discover_query(identifier, kind, today, option, region, decade, released):
    genres = MOVIE_GENRES if kind == "movie" else TV_GENRES
    query = {"sort_by": "popularity.desc"}
    lower = date(decade, 1, 1) if decade else None
    upper = date(decade + 9, 12, 31) if decade else None
    excluded = ()
    if identifier in ("tmdb.top", "tmdb.latest") and option:
        genre = genres[option]
        if genre:
            query["with_genres"] = genre
        elif kind == "tv":
            query["with_keywords"] = "|".join(map(str, TV_HORROR if option == "恐怖" else TV_THRILLER))
        if option == "喜剧":
            excluded = LIGHT_COMEDY
        elif option in ("家庭", "儿童"):
            excluded = (27, 53)
    if identifier == "tmdb.language" and option:
        query["with_original_language"] = LANGUAGES[option]
    if identifier == "tmdb.year" and option:
        year = int(option)
        lower = max(lower or date.min, date(year, 1, 1))
        upper = min(upper or date.max, date(year, 12, 31))
    if released or identifier == "tmdb.latest":
        upper = min(upper or date.max, today)
    date_field = "primary_release_date" if kind == "movie" else "first_air_date"
    if identifier == "tmdb.latest":
        query["sort_by"] = date_field + ".desc"
    if lower and upper and lower > upper:
        return None, excluded
    if lower:
        query[date_field + ".gte"] = lower
    if upper:
        query[date_field + ".lte"] = upper
        if kind == "movie":
            query["release_date.lte"] = upper
    if region:
        query["with_origin_country"] = region
    return query, excluded


def featured_query(rule, kind, today):
    cutoff = today.replace(year=today.year - 10, day=28 if (today.month, today.day) == (2, 29) else today.day) if rule.get("classic") else today
    query, _ = discover_query("tmdb.top", kind, cutoff, "", "", None, True)
    if votes := rule.get("minVotes"):
        query.update(sort_by="vote_average.desc", **{"vote_average.gte": 8, "vote_count.gte": votes})
    for name, key in (("genres", "with_genres"), ("keywords", "with_keywords"),
                      ("countries", "with_origin_country"), ("language", "with_original_language")):
        if rule.get(name):
            query[key] = rule[name]
    return query


def recently_acclaimed_query(kind, today):
    field = "primary_release_date" if kind == "movie" else "first_air_date"
    return {"sort_by": "popularity.desc", "vote_average.gte": 7,
            "vote_count.gte": 200 if kind == "movie" else 100,
            field + ".gte": today - timedelta(days=365), field + ".lte": today - timedelta(days=60)}


@lru_cache(maxsize=192)
def public_page(kind, query, page, bucket):
    return parse_page(html(f"{TMDB}/{kind}?" + urlencode({"language": "zh-CN", "view": "list",
        "include_adult": "false", "page": page}) + "&" + query, timeout=12), kind, page)


def catalog_page(kind, query, page, excluded, minimum, bucket):
    rows, more = public_page(kind, urlencode(query), page, bucket)
    lower = query.get("primary_release_date.gte") or query.get("first_air_date.gte")
    upper = query.get("primary_release_date.lte") or query.get("first_air_date.lte")
    if lower or upper:
        start, end = lower.year if lower else 0, upper.year if upper else 9999
        rows = [row for row in rows if not row["year"] or start <= int(row["year"]) <= end]
    return with_details(rows, kind, excluded, minimum), str(page + 1) if more else None


def page_index(cursor):
    if not re.fullmatch(r"[1-9][0-9]{0,2}", cursor):
        raise ValueError("Invalid TMDB page")
    return int(cursor)


def packet(rows, cursor):
    return {"items": rows, "nextCursor": cursor, "hasMore": cursor is not None}


def page(identifier, kind, cursor="", refresh=False):
    rule = RULES[identifier]
    today = date.today()
    bucket = time.time_ns() if refresh else int(time.time() // (43200 if rule.get("minVotes") else 10800))
    if kind == "all":
        positions = cursor.split(":") if cursor else ["1", "1"]
        if len(positions) != 2:
            raise ValueError("Invalid TMDB page")
        queries = [QUERIES.submit(page, identifier, media, position, refresh) if position else None
                   for media, position in zip(("movie", "tv"), positions)]
        results = [work.result() if work else packet([], None) for work in queries]
        batches = [result["items"] for result in results]
        rows = [batch[i] for i in range(max(map(len, batches))) for batch in batches if i < len(batch)]
        cursor = ":".join(result["nextCursor"] or "" for result in results)
        return packet(rows, cursor if cursor != ":" else None)
    rows, next_page = catalog_page(kind, featured_query(rule, kind, today), page_index(cursor or "1"),
                                   rule.get("exclude", ()), 8 if rule.get("minVotes") else None, bucket)
    return packet(rows, next_page)


@lru_cache(maxsize=128)
def addon_page(identifier, kind, page, option, bucket):
    media = "series" if kind == "tv" else kind
    args = "&".join(part for part in (f"genre={option}" if option else "", f"skip={(page - 1) * 20}" if page > 1 else "") if part)
    data = request(f"{ADDON}/catalog/{media}/{identifier}{'/' + args if args else ''}.json", timeout=9)["metas"]
    # The add-on uses the Stremio field name for its TMDB catalog vote average.
    rows = [{**row, "tmdbRating": row.get("imdbRating"), "type": media} for row in data
            if row.get("name") and TITLE_ID.fullmatch(row.get("id", ""))]
    return packet(rows, str(page + 1) if rows else None)


def discover_page(identifier, kind, cursor="", option="", region="", decade=None, released=False, refresh=False):
    bucket = time.time_ns() if refresh else int(time.time() // 3600)
    index = page_index(cursor or "1")
    if identifier == "tmdb.recent-acclaimed":
        rows, next_page = catalog_page(kind, recently_acclaimed_query(kind, date.today()), index, (), 7, bucket)
        return packet(rows, next_page)
    if not region and decade is None and not released:
        if identifier == "tmdb.trending":
            return addon_page(identifier, kind, index, "Week", bucket)
        if identifier in ("tmdb.top", "tmdb.latest") and not option:
            return addon_page(identifier, kind, index, option, bucket)
    query, excluded = discover_query(identifier, kind, date.today(), option, region, decade, released)
    if query is None:
        return packet([], None)
    for _ in range(3):
        rows, cursor = catalog_page(kind, query, index, excluded, None, bucket)
        if rows or not cursor:
            break
        index = page_index(cursor)
    return packet(rows, cursor)


def page_json(identifier, kind, cursor="", refresh=False):
    return json.dumps(rated_page(page(identifier, kind, cursor, refresh)), ensure_ascii=False)


def discover_page_json(identifier, kind, cursor, option, region, decade, released, refresh):
    return json.dumps(rated_page(discover_page(identifier, kind, cursor, option, region, decade, released, refresh)), ensure_ascii=False)
