"""Season/episode and dated-program matching without guessing another episode."""
import datetime
import re

import matching


def number(value):
    value = matching.canonical_text(value)
    if value.isdigit():
        return int(value)
    digits = dict(zip("零〇一二两三四五六七八九", (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
    if value and all(char in digits for char in value):
        return int("".join(str(digits[char]) for char in value))
    total = current = 0
    for char in value:
        if char in "十百千":
            total += (current or 1) * {"十": 10, "百": 100, "千": 1000}[char]
            current = 0
        elif char in digits:
            current = digits[char]
        else:
            return -1
    return total + current


def seasons(text):
    text = matching.canonical_text(text)
    found = {int(x) for x in re.findall(r"(?<![A-Za-z0-9])S(?:eason[ ._-]*)?(\d{1,2})(?!\d)", text, re.I)}
    found.update(int(x) for x in re.findall(r"(?<![A-Za-z0-9])S(\d{2})\d{2,4}(?!\d)", text, re.I))
    found.update(number(x) for x in re.findall(r"第([零〇一二两三四五六七八九十百千\d]+)[季部]", text))
    ranges = re.findall(r"(?<![A-Za-z0-9])S(\d{1,2})\s*[-~至到]\s*S?(\d{1,2})(?!\d)", text, re.I)
    ranges += re.findall(r"(?<!\d)(\d{1,2})\s*[-~至到]\s*(\d{1,2})季", text)
    for start, end in ranges:
        if 0 <= int(start) <= int(end) <= 99:
            found.update(range(int(start), int(end) + 1))
    found.update(int(n) for n in re.findall(r"(?:^|[\s._\[【(])季(\d{1,2})(?!\d)", text))
    for n in re.findall(r"全(\d{1,2})季", text):
        found.update(range(1, int(n) + 1))
    return found


def dates(text, released=""):
    text = matching.canonical_text(text)
    matches = re.findall(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})(?!\d)", text)
    matches += re.findall(r"(?<!\d)((?:19|20)\d{2})[._/年-](\d{1,2})[._/月-](\d{1,2})(?:日)?(?!\d)", text)
    if released.startswith("20"):
        matches += [("20" + y, m, d) for y, m, d in re.findall(r"(?<!\d)(\d{2})(\d{2})(\d{2})(?!\d)", text)]
    result = set()
    for parts in matches:
        try:
            result.add(datetime.date(*(int(x) for x in parts)).isoformat())
        except ValueError:
            pass
    return result


BONUS = r"(?<![a-z0-9])(?:pv|cm|ncop|nced)\d*(?![a-z0-9])|先导片|彩蛋|纯享|加更|精简版|合剪版|剪辑版|速看版"


def is_bonus(text, titles):
    for marker in matching._outside_title_matches(BONUS, text, titles):
        if marker[0] == "加更" and re.search(r"(?:完整版?|正片|含)[ ._-]*$", text[:marker.start()]):
            continue
        return True
    return False


def _episode_number(name, titles, dated):
    if m := re.search(r"第([零〇一二两三四五六七八九十百千\d]+)[集期话]", name):
        return number(m[1])
    if m := re.search(r"(?<![A-Za-z0-9])(?:EP?|SP|OVA|OAD|特别篇|特典)[ ._-]*(\d{1,4})(?!\d)", name, re.I):
        return int(m[1])
    if dated:
        return None
    stem = matching.VIDEO_EXT.sub("", name)
    for pattern in matching._title_patterns(tuple(titles)):
        stem = pattern.sub("", stem)
    m = re.match(r"^[\W_]*(?:\[[^]]+\][\W_]*)*(\d{1,4})(?!\d|[a-z]|帧)", stem, re.I)
    if m and int(m[1]) not in (480, 720, 1080, 2160) and not 1900 <= int(m[1]) <= 2099:
        return int(m[1])
    return None


def explain(item, titles, season, episode, released="", multi_season=False, check_title=True):
    if season < 0 or episode < 1:
        return "episode"
    name = matching.canonical_text(item["name"])
    path = [name, *map(matching.strip_attached_extras, reversed(item.get("folders", [])))]
    if any(matching.is_extra(part, titles) or is_bonus(part, titles) for part in path):
        return "extra"
    special = any(matching._outside_title_matches(matching.SPECIAL, part, titles) for part in path)
    if season and special:
        return "season"
    if not season and not special and not re.search(r"(?<![a-z0-9])S00[ ._-]*E\d", name, re.I):
        return "season"

    # A collection range can exclude a season, but cannot identify one.
    # Ignore unrelated share captions when the file or path is explicit.
    folder_seasons = next((ids for part in path[1:] if (ids := seasons(part))), set())
    if season and folder_seasons and season not in folder_seasons:
        return "season"
    numbered = re.search(r"(?<![A-Za-z0-9])S(\d{1,2})[ ._-]*E(\d{1,4})((?:[ ._]*E\d{1,4}(?!\d|[pi]))*(?:-\s*E?\d{1,4}(?!\d|[pi]))?)(?!\d)", name, re.I)
    explicit = None
    if numbered:
        explicit, first, tail = int(numbered[1]), int(numbered[2]), numbered[3]
        others = [int(x) for x in re.findall(r"\d+", tail)]
        correct = first <= episode <= others[-1] if tail.startswith("-") and others else episode in [first, *others]
    else:
        for pattern in (r"(?<![A-Za-z0-9])S(\d{2})(\d{2,4})(?!\d)", r"(?<!\d)(\d{1,2})x(\d{1,4})(?!\d)"):
            if m := re.search(pattern, name, re.I):
                explicit, correct = int(m[1]), int(m[2]) == episode
                break
    if explicit is not None:
        if explicit != season:
            return "season"
        if not correct:
            return "episode"
        outside = name
        for pattern in matching._title_patterns(tuple(titles)):
            outside = pattern.sub(" ", outside)
        if any(s != season for s in seasons(outside)):
            return "season"
    else:
        known = seasons(name) or folder_seasons
        if not known:
            notes = item.get("share_notes") or [item.get("share_note", "")]
            known = next((ids for note in notes if len(ids := seasons(matching.strip_attached_extras(note))) == 1), set())
        if known and season not in known:
            return "season"
    dated = dates(name, released)
    if dated and (not released or released[:10] not in dated):
        return "date"
    if explicit is None:
        found = _episode_number(name, titles, dated)
        if (found is not None or not dated) and found != episode:
            return "episode"
        if len(known) != 1 and season and (multi_season or season != 1):
            return "season_ambiguous" if season == 1 else "season"
    return matching.explain(item, titles, "", check_title, is_series=True)


def matches(*args, **kwargs):
    return explain(*args, **kwargs) == "ok"
