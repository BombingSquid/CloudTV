"""Normalize release notation for the frozen rules, never for playback or model features."""
import re

import episodes
import matching

_DIMENSIONS = re.compile(r"(?<!\d)(?:1920\s*[x×*]\s*\d{3,4}|1080\s*[x×*]\s*1920)(?!\d)", re.I)
_CN_NUMBER = r"[零〇一二两三四五六七八九十百千\d]+"
_CN_MARKER = re.compile(rf"第\s*({_CN_NUMBER})\s*([季集期话])")
_SEASON_EP = re.compile(r"(?<![A-Za-z0-9])(S\d{1,2})[ ._-]*EP?[ ._-]*(\d{1,4})(?!\d)", re.I)
_CN_EPISODE_RANGE = re.compile(rf"第({_CN_NUMBER})集?\s*[-–—~至到]\s*第?({_CN_NUMBER})集")
_EPISODE_TAG = re.compile(
    r"(?<![A-Za-z0-9])(S\d{1,2}E\d{1,4})-\s*(?=(?:(?:19|20)\d{2}|480|576|720|1080|1440|2160|4320|"
    r"\d{1,3}(?:fps|bit|帧|[kpi])|[257]\.[01])(?!\d))", re.I)
_EPISODE_LIST = re.compile(
    r"(?<![A-Za-z0-9])S(\d{1,2})E(\d{1,4})((?:\s*\+\s*(?:S\d{1,2})?EP?\d{1,4}(?!\d|[pi]))+)", re.I)
_EPISODE_RANGE = re.compile(
    r"(?<![A-Za-z0-9])S(\d{1,2})E(\d{1,4})\s*[-–—~至到]\s*"
    r"(?:(?:S(\d{1,2}))?EP?|(?=\d{1,3}(?![a-z0-9帧])))(\d{1,4})(?!\d|[pi])", re.I)
_COUNTED_EXTRAS = re.compile(
    rf"(?:\+|附带?|包含|含|赠送?)\s*{_CN_NUMBER}\s*[部个段集]\s*(?:番外|特典|特别篇|花絮|预告片?)")
_EXPLICIT = rf"第({_CN_NUMBER})[集期话]|(?<![a-z0-9])(?:S\d{{1,2}}[ ._-]*)?EP?[ ._-]*(\d{{1,4}})(?!\d)"
_SEASON = re.compile(rf"第{_CN_NUMBER}季|(?<![a-z0-9])S\d{{1,2}}(?!\d)", re.I)
_TRAILING_NUMBER = re.compile(r"(?<!\d)(\d{2,3})(?=(?:[ ._-]+(?:[48]K|(?:720|1080|2160)p))?$)", re.I)
_DATE = re.compile(r"(?<!\d)(?:(?:19|20)\d{2}[._/年-]\d{1,2}[._/月-]\d{1,2}日?|\d{6}|\d{8})(?!\d)")


def context(text, season):
    # A dimension of 1920 is also a plausible release year. Keep a separate year intact.
    text = _DIMENSIONS.sub(" HD ", matching.canonical_text(text))
    if season is None:
        return text
    return _CN_MARKER.sub(r"第\1\2", text).replace("导演剪辑版", "导演剪辑")


def folder_context(name, season):
    # A mixed collection such as "1-4部+2部番外" still contains the main films.
    # Strip the annotation only on folders, never on the videos inside.
    text = context(name, season).replace("导演剪辑版", "导演剪辑")
    bonus = _COUNTED_EXTRAS.search(text)
    if bonus and matching.normalized(text[:bonus.start()]):
        text = text[:bonus.start()] + " " + text[bonus.end():]
    return matching.strip_attached_extras(text)


def _episode_list(match):
    season, first, rest = match.groups()
    parts = re.findall(r"(?:S(\d+))?EP?(\d+)", rest, re.I)
    if any(s and int(s) != int(season) for s, _ in parts):
        return match[0]
    return f"S{season}E{first}" + "".join("E" + ep for _, ep in parts)


def _episode_range(match):
    season, first, end_season, last = match.groups()
    if (end_season and int(end_season) != int(season)) or int(last) <= int(first):
        return match[0]
    return f"S{season}E{first}-E{last}"


def _chinese_range(text, folders):
    match = _CN_EPISODE_RANGE.search(text)
    if not match:
        return text
    # Only the file or its nearest season folder can supply a missing season.
    known = episodes.seasons(text)
    for folder in reversed(folders):
        if known:
            break
        known = episodes.seasons(folder)
    first, last = map(episodes.number, match.groups())
    if len(known) != 1 or not 1 <= first < last <= 9999:
        return text
    return text[:match.start()] + f" S{next(iter(known))}E{first}-E{last} " + text[match.end():]


def movie_part_name(name, folders, titles, year):
    """A series folder can supply the missing title for 第5部.2026.1080p.mp4."""
    if not folders or not year or not name.startswith("第"):
        return name
    part = re.fullmatch(rf"第({_CN_NUMBER})部[ ._-]+(\d{{4}})(?!\d)(.*)", matching.VIDEO_EXT.sub("", name))
    if not part or part[2] != str(year):
        return name
    # Never replace another title, a bonus label or an additional part number.
    tags = re.sub(r"\b(?:chs|cht|eng)\b", "", part[3], flags=re.I)
    if matching.normalized(matching._TECH.sub("", tags)):
        return name
    folder = re.sub(r"^\[(?:动漫|动画|电影)\]\s*", "", folders[-1])
    collection = re.fullmatch(r"(.+?)(?:系列|合集|(\d{1,2})\s*[-~至]\s*(\d{1,2})部)", folder)
    number = episodes.number(part[1])
    if not collection or not 1 <= number <= 99:
        return name
    if collection[2] and not int(collection[2]) <= number <= int(collection[3]):
        return name
    base = matching.normalized(collection[1])
    if not base or base[-1].isdigit():
        return name
    for title in titles:
        if matching.normalized(title) == base + str(number):
            return title + name[name.index("部") + 1:]
    return name


def movie_note(text, single_video):
    text = context(text, None)
    # A display-format tag adds no title information. Leave years and other suffixes intact.
    return re.sub(r"\s*\(真彩\)\s*$", "", text) if single_video else text


def conflicting_episodes(text, titles):
    # A second label such as "第 3 集" must not be hidden by a leading S01EP02.
    # Keep the router's range semantics for a single S01E01-E03 marker.
    if not re.search(rf"第{_CN_NUMBER}[集期话]", text) and len(re.findall(r"S\d{1,2}[ ._-]*E\d", text, re.I)) < 2:
        return False
    return len({episodes.number(m[1] or m[2])
                for m in matching._outside_title_matches(_EXPLICIT, text, titles)}) > 1


def for_rules(name, titles, season, released="", folders=()):
    text = context(name, season)
    if season is None:
        return text
    text = _chinese_range(text, folders)
    text = _SEASON_EP.sub(r"\1E\2", text)
    # Keep the tag, but don't let the range parser treat e.g. -4K as episodes 1 through 4.
    text = _EPISODE_TAG.sub(r"\1 ", text)
    text = _EPISODE_LIST.sub(_episode_list, text)
    text = _EPISODE_RANGE.sub(_episode_range, text)
    stem = matching.VIDEO_EXT.sub("", text)
    if number := _TRAILING_NUMBER.search(stem):
        # Only the exact show name may be followed by an unmarked episode.
        # Leave sequels, ranges, existing episode numbers and technical digits alone.
        prefix = stem[:number.start()]
        known = matching._known_titles(tuple(titles))
        # The generic subtitle regex also consumes arbitrary CJK words after 中字.
        # Only strip ASCII technical tags here to preserve title suffixes.
        clean = matching._TECH.sub(lambda m: "" if m[0].isascii() else m[0], prefix)
        if (matching.normalized(_SEASON.sub("", clean)) in known
                and matching.normalized(stem[:number.end()]) not in known
                and int(number[1]) not in (0, 480, 720)):
            text = prefix + "第" + number[1] + "集" + text[number.end():]

    # Partial metadata can check a year/month, but cannot identify an episode by date.
    if released and re.fullmatch(r"\d{4}(?:-\d{2})?", released):
        dates = episodes.dates(text, released)
        if (len(dates) == 1 and next(iter(dates)).startswith(released + "-")
                and matching._outside_title_matches(_EXPLICIT, text, titles)):
            text = _DATE.sub(lambda m: " " if episodes.dates(m[0], released) == dates else m[0], text)
    return text
