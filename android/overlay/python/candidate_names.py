"""Normalize release notation for the frozen rules, never for playback or model features."""
import re

import episodes
import matching

_DIMENSIONS = re.compile(r"(?<!\d)1920\s*[x×]\s*\d{3,4}(?!\d)", re.I)
_CN_NUMBER = r"[零〇一二两三四五六七八九十百千\d]+"
_CN_MARKER = re.compile(rf"第\s*({_CN_NUMBER})\s*([季集期话])")
_SEASON_EP = re.compile(r"(?<![A-Za-z0-9])(S\d{1,2})[ ._-]*EP[ ._-]*(\d{1,4})(?!\d)", re.I)
_EXPLICIT = rf"第({_CN_NUMBER})[集期话]|(?<![a-z0-9])(?:S\d{{1,2}}[ ._-]*)?EP?[ ._-]*(\d{{1,4}})(?!\d)"
_SEASON = re.compile(rf"第{_CN_NUMBER}季|(?<![a-z0-9])S\d{{1,2}}(?!\d)", re.I)
_TRAILING_NUMBER = re.compile(r"(?<!\d)(\d{2,3})(?=(?:[ ._-]+(?:[48]K|(?:720|1080|2160)p))?$)", re.I)
_DATE = re.compile(r"(?<!\d)(?:(?:19|20)\d{2}[._/年-]\d{1,2}[._/月-]\d{1,2}日?|\d{6}|\d{8})(?!\d)")


def context(text, season):
    # A width of 1920 is also a plausible release year. Keep a separate year intact.
    text = _DIMENSIONS.sub(" HD ", matching.canonical_text(text))
    if season is None:
        return text
    return _CN_MARKER.sub(r"第\1\2", text).replace("导演剪辑版", "导演剪辑")


def conflicting_episodes(text, titles):
    # A second label such as "第 3 集" must not be hidden by a leading S01EP02.
    # Keep the router's range semantics for a single S01E01-E03 marker.
    if not re.search(rf"第{_CN_NUMBER}[集期话]", text) and len(re.findall(r"S\d{1,2}[ ._-]*E\d", text, re.I)) < 2:
        return False
    return len({episodes.number(m[1] or m[2])
                for m in matching._outside_title_matches(_EXPLICIT, text, titles)}) > 1


def for_rules(name, titles, season, released=""):
    text = context(name, season)
    if season is None:
        return text
    text = _SEASON_EP.sub(r"\1E\2", text)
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
