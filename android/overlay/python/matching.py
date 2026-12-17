import hashlib
import html
import re
import unicodedata
from functools import lru_cache

from hanzi import TRAD_TO_SIMP

MATCH, UNKNOWN, CONFLICT = "match", "unknown", "conflict"
# Reviewable candidates stay rejected. Only "ok" reaches ranking or playback.
REVIEWABLE = frozenset({"title_missing", "title_mismatch", "year_adjacent", "season_ambiguous"})
YEAR = r"(?<!\d)(?:19\d{2}|20(?:[0-2]\d|3[0-5]))(?!\d)"
_EDITION = r"(?:修复|重制|重映|典藏|洗版|压制|翻新)版?"
_RELEASE_YEAR = YEAR + r"(?![ ._-]*年?\s*" + _EDITION + ")"
SPECIAL = r"(?<![a-z0-9])(?:sp|ova|oad)\d*(?![a-z0-9])|特典|特别篇|番外"
_ATTACHED = r"(?:附带?|包含|含|赠送?|[+&])\s*(?:预告片?|花絮|幕后|特典|番外|彩蛋|加更)"
_PROMO_TAG = re.compile(r"(?:豆瓣[\d.]+分?|高分|必看|推荐|收藏|经典|热门|最新|高清|高码|无水印|电影|剧集|影视|未删减|完整版)+")
VIDEO_EXT = re.compile(r"\.(mkv|mp4|m4v|ts|m2ts|avi|mov|webm)$", re.I)
EPISODE = (r"(?<![a-z0-9])(?:S[ ._-]*\d{1,3}[ ._-]*E[ ._-]*\d{1,4}|S\d{4,6}|\d{1,2}x\d{1,4}|"
           r"(?:EP?|SP|OVA|OAD)[ ._-]*\d{1,4}|S(?:eason[ ._-]*)?\d{1,2})(?!\d)|"
           r"第[零〇一二两三四五六七八九十百千\d]+[部季集期话]|(?:全)?\d{1,2}\s*[-~至到]\s*\d{1,2}季|全集|全\d+[季集]")
_TECH_TOKENS = (
    r"(?<![A-Za-z0-9])(?:2160p?|1080[pi]?|720p?|480p?|[48]k|[uf]?hd|hq|sdr|hdr(?:10(?:\+|plus|p)?)?|dv|dovi|"
    r"dolby[ ._-]?vision|hlg|edr|imax版?|\d{2,3}fps|\d{1,2}bit|hevc|avc|av1|vp9|[hx][ ._-]?26[45]|mpeg[24]?|vc-?1|"
    r"(?:bd)?remux|bdmv|blu[ ._-]?ray|b[dr]rip|web[ ._-]?(?:dl|rip)|web|hdtv|dvdrip|itunes|it|nf|netflix|"
    r"amzn|amazon|dsnp|atvp|hmax|max|baha|bilibili|iqiyi|youku|tencent|kk|repack|proper|extended|unrated|uncut|"
    r"theatrical|director(?:[ ._'’-]*s)?[ ._-]*cut|final[ ._-]*cut|complete|internal|multi[ ._-]?audio|pgs|"
    r"v\d+(?:\.\d+)?|atmos|true[ ._-]?hd|"
    r"dts[ .:_-]?x|dts(?:[ ._-]?hd)?(?:[ ._-]?(?:ma|hra|master[ ._-]?audio))?|(?:ddp|dd\+|aac|dts)(?:[ ._-]?[257][ ._-]?[01])?|"
    r"e[ ._-]?ac[ ._-]?3|ac[ ._-]?3|dd[257][ ._-]?[01]?|he[ ._-]?aac|flac|l?pcm|opus|mp3|[257]\.[01](?:\.[24])?|"
    r"\d+ch|\d+audio)(?![A-Za-z0-9])|杜比(?:视界)?|臻彩|高码率?|高帧率?|原盘|蓝光|高清|超清|完整版|[未无]删减版?|"
    r"重制版?|修复版?|加长版?|导演剪辑版?|[国粤英]语版?|(?:60|120)帧|\d+声道|国[英语粤日]{1,3}[双三多]语|[双三多]语|原音|"
    r"内[嵌封][\u3400-\u9fff]{0,6}|(?:官方|官中|简繁|简体|繁体|中英|中字|双字|特效|硬|软)[\u3400-\u9fff]{0,4}(?:字幕|双字|中字)?")
_TECH = re.compile(_TECH_TOKENS, re.I)
_GENERIC = {"", "movie", "video", "main", "feature", "stream", "unknown", "untitled", "正片", "电影", "影片", "未命名", "全片"}


def _fold_latin_accents(value):
    if value.isascii():
        return value
    out = []
    for ch in value:
        if ord(ch) > 127:
            decomp = unicodedata.normalize("NFKD", ch)
            if decomp and decomp[0].isascii() and decomp[0].isalpha():
                out.append("".join(c for c in decomp if unicodedata.category(c) != "Mn"))
                continue
        out.append(ch)
    return "".join(out)


def canonical_text(value):
    return _fold_latin_accents(unicodedata.normalize("NFKC", html.unescape(value)).translate(TRAD_TO_SIMP))


def identifier(item):
    identity = item.get("path") or item["provider"] + ":" + item["share_id"] + ":" + item["file_id"]
    return hashlib.sha256(identity.encode()).hexdigest()[:24]


def normalized(value):
    return re.sub(r"[\W_丨]", "", canonical_text(value)).lower()


@lru_cache(maxsize=128)
def _known_titles(titles):
    variants = set()
    for title in titles:
        if not title:
            continue
        text = canonical_text(title)
        variants.add(text)
        if "&" in text:
            variants.add(re.sub(r"\s*&\s*", " and ", text))
        if re.search(r"(?<![A-Za-z])and(?![A-Za-z])", text, re.I):
            variants.add(re.sub(r"(?<![A-Za-z])and(?![A-Za-z])", "&", text, flags=re.I))
        if m := re.fullmatch(r"(?:the|an?)\s+(.+)", text, re.I):
            if len(normalized(m[1])) >= 6:
                variants.add(m[1])
    expected = {normalized(v) for v in variants}
    expected.discard("")
    return frozenset(expected | {first + second for first in expected for second in expected if first != second})


@lru_cache(maxsize=128)
def _title_patterns(titles):
    patterns = []
    for title in sorted(_known_titles(titles), key=len, reverse=True):
        title_pattern = r"(?<![A-Za-z0-9])" + r"[\W_丨]*".join(re.escape(char) for char in title)
        patterns.append(re.compile(title_pattern + r"(?=$|[^A-Za-z0-9]|S\d{1,3}[ ._-]*E\d)", re.I))
    return patterns


def _outside_title_matches(pattern, value, titles):
    matches = list(re.finditer(pattern, value, re.I))
    if not matches:
        return matches
    spans = [match.span() for pattern in _title_patterns(tuple(titles)) if (match := pattern.search(value))]
    return [match for match in matches
            if not any(start <= match.start() and match.end() <= end for start, end in spans)]


def strip_attached_extras(text):
    """Remove bonus annotations from context only, never from a video filename."""
    text = canonical_text(text)
    text = re.sub(r"[(【\[]\s*" + _ATTACHED + r"[^)】\]]*[)】\]]", " ", text)
    return re.split(_ATTACHED, text, maxsplit=1)[0].strip()


def is_extra(value, titles):
    return bool(_outside_title_matches(
        r"(?<![A-Za-z0-9])(?:trailers?|samples?|extras?|featurettes?|behind[ ._-]+the[ ._-]+scenes)(?![A-Za-z0-9])|预告|花絮|样片|宣传片|幕后",
        canonical_text(value), titles))


def years(value, titles):
    return {m[0] for m in _outside_title_matches(_RELEASE_YEAR, canonical_text(value), titles)}


def year_rejection(year, dated):
    if not year or not dated or str(year) in dated:
        return None
    if str(year).isdecimal() and any(abs(int(value) - int(year)) == 1 for value in dated):
        return "year_adjacent"
    return "year"


def _stem(value, titles):
    value = VIDEO_EXT.sub("", canonical_text(value)).strip()
    while tag := re.match(r"^[\s._-]*[\[【]([^\]】]*)[\]】][\s._-]*", value):
        if normalized(title_name(tag[1], titles)) in _known_titles(tuple(titles)):
            return tag[1] + " " + value[tag.end():]
        value = value[tag.end():]
    return re.sub(r"^(?:Top\s*\d{1,3}[ ._-]+|(?:动画|电影|剧集)\s*:\s*)", "", value, flags=re.I)


def title_name(value, titles):
    value = _stem(value, titles)
    if normalized(value) in _known_titles(tuple(titles)):
        return value
    start = 0
    for marker in _outside_title_matches(YEAR + "|" + EPISODE + "|" + _TECH_TOKENS, value, titles):
        if (re.fullmatch(YEAR, marker[0]) and marker.start() > start
                and value[marker.start() - 1].isalnum() and re.search(_RELEASE_YEAR, value[marker.end():])):
            continue
        if normalized(value[start:marker.start()]):
            return value[start:marker.start()]
        start = marker.end()
    return value[start:].strip()


def classify_name(value, titles, year="", *, is_series=False):
    if not is_series and (part_m := re.search(r"第([2-9]|[二两三四五六七八九])部", canonical_text(value))):
        digit_map = {"2": "2二两", "二": "2二两", "两": "2二两", "3": "3三", "三": "3三",
                     "4": "4四", "四": "4四", "5": "5五", "五": "5五", "6": "6六", "六": "6六",
                     "7": "7七", "七": "7七", "8": "8八", "八": "8八", "9": "9九", "九": "9九"}
        if not any(any(ch in canonical_text(t) for ch in digit_map[part_m[1]]) for t in titles):
            return CONFLICT
    stem = _stem(value, titles)
    expected = _known_titles(tuple(titles))
    if is_series:
        markers = _outside_title_matches(EPISODE + r"|(?<!\d)(?:19|20)\d{6}(?!\d)", stem, titles)
        if markers:
            stem = stem[:markers[0].start()]
        if re.match(r"^[\W_]*(?:\d{6,8}|\d{1,4})(?!\d|[a-z])", stem, re.I) and normalized(stem) not in expected:
            return UNKNOWN
        for pattern in _title_patterns(tuple(titles)):
            if not markers and (m := pattern.match(stem)) and re.match(r"^[\W_]+\d{1,4}(?!\d|[a-z])", stem[m.end():], re.I):
                return MATCH
    identity = title_name(stem, titles)
    key = normalized(identity)
    if key in expected:
        return MATCH
    if is_series and re.fullmatch(r"(?:季\d{1,2}|第[零〇一二两三四五六七八九十\d]+部)", stem):
        return UNKNOWN
    # A release label may precede the title; never discard an unrecognized word.
    tail = re.sub(YEAR + r"[ ._-]*年?\s*" + _EDITION, " ", stem)
    all_tail_years = re.findall(YEAR, tail)
    def _strip_year(m):
        if m.start() > 0 and tail[m.start() - 1].isalnum() and m[0] != year and (year or len(all_tail_years) > 1):
            return m[0]
        return " "
    tail = re.sub(YEAR, _strip_year, tail)
    if _TECH.search(tail):
        tail = re.sub(r"[-@](?:[a-z0-9]{2,24}(?:\[[^\]]+\])?|[\u3400-\u9fff]{1,6})(?:\s*\(\d+\))?$", "", tail, flags=re.I)
        tail = _TECH.sub(" ", tail.replace("中英双字歌词注释版本", " ").replace("AAC-LC", "AAC"))
        tail = re.sub(r"(?:歌词注释版本|[\u3400-\u9fff]{1,10}压制组(?:@\w+)?)", "", tail)
    rest = normalized(tail)
    if rest in expected:
        return MATCH
    if rest in _GENERIC or re.fullmatch(r"\d+|[0-9a-f]{16,64}", rest):
        # A bracketed title may be the only identity on an otherwise technical file.
        for tag in re.findall(r"[【\[]([^】\]]+)[】\]]", canonical_text(value)):
            stripped = re.sub(EPISODE, "", re.sub(YEAR, "", tag), flags=re.I)
            label = normalized(_TECH.sub("", stripped))
            if _PROMO_TAG.fullmatch(label) or re.fullmatch(r"p\d+", label):
                continue
            if is_series and re.fullmatch(r"[A-Za-z0-9]{2,8}|[A-Za-z0-9_-]+(?:raws?|sub|subs|studio)", tag.strip(), re.I):
                continue
            if label and label not in expected and not re.search(r"体积|转载|压制组|字幕组|资源|网盘|站点|https?://", tag, re.I):
                return CONFLICT
        return UNKNOWN
    if is_series and not normalized(stem):
        return UNKNOWN
    file_years = years(value, titles)
    if not is_series and year and year in file_years:
        clean_movie_id = _TECH.sub(" ", identity).strip(" ._-|丨")
        if (m := re.fullmatch(r"(.+?)[\s._-]*(?:真人版|(?<![0-9])1)", clean_movie_id)) and normalized(m[1]) in expected:
            if not (m[0].endswith("1") and re.search(r"\d$", normalized(m[1]))):
                return MATCH
    # Bilingual filenames may pair an alternate CJK translation or part-1 prefix with the exact English title.
    if is_series or (year and year in file_years):
        clean_id = _TECH.sub(" ", identity).strip(" ._-|丨")
        en_aliases = {v for v in expected if re.fullmatch(r"[a-z0-9]{5,}", v) and re.search(r"[a-z]{3}", v)}
        if en_aliases:
            for alias in sorted(en_aliases, key=len, reverse=True):
                pat = re.compile(r"(?<![A-Za-z0-9])" + r"[\W_丨]*".join(re.escape(c) for c in alias) + r"[\W_丨]*$", re.I)
                if m := pat.search(clean_id):
                    before = clean_id[:m.start()].strip()
                    if not before or re.search(r"[A-Za-z]{2,}", before):
                        continue
                    part_m = re.search(r"第([2-9]|[二两三四五六七八九])部", canonical_text(value))
                    if part_m and not any(part_m[0] in canonical_text(t) or part_m[1] in canonical_text(t) for t in titles):
                        continue
                    before_norm = normalized(before)
                    conflict = any(
                        normalized(t) and re.search(re.escape(normalized(t)) + r"(?:\d+|前传|外传|续集)", before_norm)
                        for t in titles
                    )
                    if not conflict:
                        return MATCH
    # Initials need independent evidence. Neither a prefix nor a number alone identifies a film.
    compact = re.sub(r"[\W_]", "", identity)
    for title in titles:
        title = canonical_text(title)
        if re.fullmatch(r"[\u3400-\u9fff]{3,}", title):
            prefix, suffix = compact[:len(title)], compact[len(title):]
            if (len(prefix) == len(title) and re.search("[A-Z]", prefix)
                    and sum(a == b for a, b in zip(prefix, title)) >= 2
                    and all(a == b or "A" <= a <= "Z" for a, b in zip(prefix, title))):
                if suffix and normalized(suffix) in expected:
                    return MATCH
                if not suffix and year in file_years:
                    return UNKNOWN
        if year in file_years and key:
            if len(key) >= 4 and re.fullmatch(re.escape(key) + r"\d+", normalized(title)):
                return UNKNOWN
            parts = re.split(r"[:—–]| - ", title, maxsplit=1)
            if len(parts) == 2 and key in map(normalized, parts):
                return UNKNOWN
    return CONFLICT


def _note_reason(note, titles, year, evidence, count=None):
    text = strip_attached_extras(note)
    if is_extra(text, titles) or re.search(r"(?:OST|原声带)(?:合集)?$", text, re.I):
        return "extra"
    dated = years(text, titles)
    expected = _known_titles(tuple(titles))
    clean = re.sub(r"^(?:(?:19|20)\d{2}\s*)?(?:最新|热门|高分|豆瓣[\d.]+分?|电影|剧集|美剧|韩剧|日剧|国剧|动漫|动画|综艺|纪录片|资源|分享|推荐|免费)[:\s]*", "", text)
    clean = re.sub(r"(?:夸克|阿里云?|百度|迅雷|天翼|UC|115|123)?(?:网盘|云盘)?(?:资源|链接|合集|下载|分享|地址|在线观看|免费看|全集|高清版|完整版|未删减).*$", "", clean)
    candidates = [text, clean, *re.findall(r"[《【「“]([^》】」”]+)[》】」”](?!\s*(?:\d|第|续集))", clean)]
    if not any(normalized(title_name(v, titles)) in expected for v in candidates):
        return "title_missing"
    if not year or dated or evidence:
        return year_rejection(year, dated or evidence) or "ok"
    precise = count is not None and 0 < count <= 3 and any(
        (len(re.findall(r"[\u3400-\u9fff]", t)) >= 4 or len(t.split()) >= 2)
        and any(normalized(v) == normalized(t) for v in candidates) for t in titles)
    return "ok" if precise else "title_missing"


def note_matches(note, titles, year, evidence, count=None):
    return _note_reason(note, titles, year, evidence, count) == "ok"


def explain(item, titles, year, check_title=True, *, is_series=False):
    titles = tuple(titles)
    name = canonical_text(item["name"])
    folders = [strip_attached_extras(v) for v in reversed(item.get("folders", []))]
    if any(is_extra(v, titles) for v in [name, *folders]):
        return "extra"
    if not is_series and any(_outside_title_matches(SPECIAL, v, titles) for v in [name, *folders]):
        return "extra"
    if not is_series and _outside_title_matches(r"S\d{1,3}[ ._-]*E\d", name, titles):
        return "episode"
    if not is_series and re.match(r"^(?:0\d|EP?\d{1,3}|第[零〇一二两三四五六七八九十\d]+[集期])[\s._-]+(?:4k|2160p?|1080p?|720p?|hdr|web|hd|bd)", name, re.I):
        notes_text = " ".join(n for n in (item.get("share_notes") or [item.get("share_note", "")]) if n)
        context_text = canonical_text(" ".join([*folders, notes_text]))
        if (item.get("video_count") or 0) > 3 or re.search(r"剧集|美剧|韩剧|日剧|国剧|全\d+集|第[零〇一二两三四五六七八九十\d]+季|(?<![a-z0-9])S\d{1,2}(?![a-z0-9])|分集|季全", context_text, re.I):
            return "episode"
    evidence = years(name, titles)
    if rejection := year_rejection(year, evidence):
        return rejection
    if not check_title:
        return "ok"
    state = classify_name(name, titles, year, is_series=is_series)
    if state == MATCH:
        return "ok"
    expected = _known_titles(titles)
    if state == CONFLICT:
        group, sep, film = title_name(name, titles).partition("-")
        if (sep and year in evidence and normalized(film) in expected
                and re.fullmatch(r"[A-Za-z0-9]{2,16}", group)
                and any(re.search(r"-" + re.escape(group) + r"(?:\[[^\]]+\])?$", folder, re.I)
                        and normalized(title_name(folder, titles)) in expected for folder in folders)):
            return "ok"
        return "title_mismatch"
    for folder in folders:
        dated = years(folder, titles)
        if normalized(title_name(folder, titles)) in expected:
            return year_rejection(year, dated) or "ok"
        if dated and not evidence:
            evidence = dated
    notes = [n for n in (item.get("share_notes") or [item.get("share_note", "")]) if n]
    reason = "title_missing"
    all_extra = bool(notes)
    for note in notes:
        code = _note_reason(note, titles, year, evidence, item.get("video_count"))
        if code == "ok":
            return "ok"
        if code != "extra":
            all_extra = False
            if code == "year_adjacent" or reason == "title_missing":
                reason = code
    return "extra" if all_extra else reason


def matches(item, titles, year, check_title=True):
    return explain(item, titles, year, check_title) == "ok"


def selected(profile, item):
    return item["provider"] == profile


def stream_quality(item):
    # File names are the only source and audio evidence available before transfer.
    name = item["name"].lower().replace("_", " ")
    source = 1
    if re.search(r"\bremux\b|原盘|原盤|\b(?:uhd|bd)mv\b", name):
        source = 3
    elif re.search(r"\b(?:blu[ ._-]?ray|web[ ._-]?dl)\b", name):
        source = 2
    elif re.search(r"\b(?:cam|telesync|hdtv|web[ ._-]?rip)\b", name):
        source = 0
    hdr = 2 if re.search(r"\b(?:dv|dolby[ ._-]?vision)\b|\bhdr10(?:\+|plus\b|p\b)", name) else int(item.get("hdr", False))
    lossless = re.search(r"\b(?:true[ ._-]?hd|dts[ ._-]?hd[ ._-]?ma|flac|l?pcm)", name)
    if re.search(r"\bdts[ .:_-]?x\b", name) or lossless and "atmos" in name:
        audio = 4
    elif lossless:
        audio = 3
    elif re.search(r"\b(?:atmos|ddp|dd\+|e[ ._-]?ac[ ._-]?3)", name):
        audio = 2
    else:
        audio = int(bool(re.search(r"\b(?:dts|ac[ ._-]?3|aac|dd[257])", name)))
    channels = 2 if re.search(r"(?<!\d)7[ .-]1(?!\d)", name) else int(bool(re.search(r"(?<!\d)5[ .-]1(?!\d)", name)))
    legit = not re.search(r"\b(?:hdcam|cam|camrip|telesync|ts|hdtv)\b|枪版", VIDEO_EXT.sub("", name))
    resolution = {"4K": 2160, "1080p": 1080, "720p": 720}.get(item.get("resolution"), 0)
    return int(legit), resolution, source, hdr, audio, channels, int(bool(item.get("subtitles"))), item["size"]
