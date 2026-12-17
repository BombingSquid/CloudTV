"""Free public torrent search; downloading starts only after selecting a stream."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
import json
import re
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import candidate_names
import episodes
import matching
import search

API = "https://api.knaben.org/v2/search"
POOL = ThreadPoolExecutor(max_workers=3)


@lru_cache(maxsize=64)
def query(title, suffix, bucket):
    params = urlencode({"q": f"{title} {suffix}".strip(), "o": "seeders", "d": "desc",
                        "s": 150, "c": "2000000,3000000,6000000"})
    response = search.request(API + "?" + params, timeout=10)
    hits = response.get("hits") if isinstance(response, dict) else None
    if not isinstance(hits, list):
        raise ValueError("磁力索引返回了无效数据")
    return hits


@lru_cache(maxsize=64)
def torrentio_query(kind, imdb, season, episode, bucket):
    video_id = imdb if kind == "movie" else f"{imdb}:{season}:{episode}"
    response = search.request(f"https://torrentio.strem.fun/stream/{kind}/{video_id}.json", timeout=10)
    streams = response.get("streams") if isinstance(response, dict) else None
    if not isinstance(streams, list):
        raise ValueError("磁力索引返回了无效数据")
    hits = []
    for stream in streams:
        if not isinstance(stream, dict) or not isinstance(stream.get("title"), str):
            continue
        hints = stream.get("behaviorHints")
        hints = hints if isinstance(hints, dict) else {}
        title = stream["title"]
        seeds = re.search(r"👤\s*(\d+)", title)
        size = re.search(r"💾\s*(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB)\b", title)
        file_index = stream.get("fileIdx")
        if file_index is not None and (type(file_index) is not int or not 0 <= file_index < 2**31):
            continue
        if not seeds or not size:
            continue
        try:
            unit_power = ("KB", "MB", "GB", "TB").index(size[2]) + 1
            size_bytes = int(float(size[1]) * 1024 ** unit_power)
        except (ValueError, OverflowError):
            continue
        filename = hints.get("filename")
        name = filename if isinstance(filename, str) and filename else title.splitlines()[0]
        hits.append({"title": name, "hash": stream.get("infoHash"), "bytes": size_bytes,
                     "seeders": seeds[1], "fileIdx": file_index,
                     "sources": stream.get("sources")})
    return hits


def tracker_sources(row):
    raw_sources = row.get("sources")
    sources = []
    if isinstance(raw_sources, list):
        sources = [source[8:] for source in raw_sources if isinstance(source, str) and source.startswith("tracker:")]
    magnet_url = row.get("magnetUrl")
    if isinstance(magnet_url, str):
        try:
            sources += parse_qs(urlsplit(magnet_url).query, max_num_fields=256).get("tr", [])
        except ValueError:
            pass
    trackers = []
    for source in sources:
        try:
            url = urlsplit(source)
            if (len(source) <= 2048 and url.scheme in ("http", "https", "udp") and url.hostname
                    and (url.port is None or 1 <= url.port <= 65535)):
                trackers.append("tracker:" + source)
        except ValueError:
            continue
    return list(dict.fromkeys(trackers))[:64]


EPISODE_MARKER = re.compile(r"(?i)(?<![A-Za-z0-9])S\d{1,2}[ ._-]*E\d{1,4}(?!\d)")


def has_more_episodes(tail):
    return bool(re.match(r"(?i)[ ._]*(?:EP?|[-+&,][ ._]*(?:EP?)?)\d{1,4}(?!\d|[pi])", tail)
                or EPISODE_MARKER.search(tail))


def version_id(info_hash, file_index):
    return f"bt-{info_hash}-{file_index if file_index is not None else 'auto'}"


def streams(meta, titles, kind, season, episode, catalog_task=None, preferred=None):
    year = str(meta.get("releaseInfo", ""))[:4]
    suffix = year if kind == "movie" else f"S{season:02d}E{episode:02d}"
    bucket = int(time.time() // 300)
    futures = [POOL.submit(query, title, suffix, bucket) for title in titles[:2]]
    imdb = meta.get("imdb_id")
    if isinstance(imdb, str) and re.fullmatch(r"tt\d+", imdb):
        futures.append(catalog_task if catalog_task is not None else
                       POOL.submit(torrentio_query, kind, imdb, season, episode, bucket))
    found, errors = {}, []

    for future in as_completed(futures):
        try:
            rows = future.result()
        except (OSError, ValueError, KeyError) as error:
            errors.append(error)
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            name, info_hash = row.get("title"), row.get("hash")
            if not isinstance(name, str) or not isinstance(info_hash, str):
                continue
            if len(name) > 1024 or not re.fullmatch(r"[0-9a-fA-F]{40}", info_hash):
                continue
            if matching.is_extra(name, titles):
                continue
            try:
                size = int(row.get("bytes") or 0)
                seeds = int(row["seeders"]) if row.get("seeders") is not None else None
            except (ValueError, TypeError, OverflowError):
                continue
            if not 5 * 1024**2 < size < 2**63 or (seeds is not None and not 0 <= seeds < 2**31):
                continue
            subject = candidate_names.for_rules(name, titles, season if kind == "series" else None)
            item = {"name": subject, "size": size}
            if kind == "movie":
                if not matching.matches(item, titles, year):
                    continue
            else:
                # shortcut: accept single-episode releases; season packs need a separate search query.
                numbered = EPISODE_MARKER.search(subject)
                if (not numbered or has_more_episodes(subject[numbered.end():])
                        or candidate_names.conflicting_episodes(subject, titles)):
                    continue
                prefix = subject[:numbered.start()].rstrip(" ._-([")
                if not matching.matches({"name": prefix}, titles, ""):
                    continue
                if not episodes.matches(item, titles, season, episode):
                    continue
            info_hash = info_hash.lower()
            candidate = {"hash": info_hash, "name": name, "size": size, "seeders": seeds,
                         "filename": name if kind == "movie" else f"{titles[0]}.S{season:02d}E{episode:02d}.mkv",
                         "fileIdx": row.get("fileIdx"), "sources": tracker_sources(row),
                         **search.technical({"name": name, "size": size})}
            previous = found.get(info_hash)
            if previous:
                seed_count = max((count for count in (seeds, previous["seeders"]) if count is not None), default=None)
                sources = list(dict.fromkeys(previous["sources"] + candidate["sources"]))[:64]
                candidate = max((previous, candidate), key=lambda row: (
                    row["fileIdx"] is not None, matching.stream_quality(row)
                )).copy()
                candidate.update(seeders=seed_count, sources=sources)
            found[info_hash] = candidate
    if errors and len(errors) == len(futures):
        raise RuntimeError("磁力搜索暂不可用，请稍后重试") from errors[0]
    if not found:
        query.cache_clear()
        torrentio_query.cache_clear()
    def priority(row):
        row["wasLastWatched"] = version_id(row["hash"], row["fileIdx"]) == preferred
        return (row["wasLastWatched"], row["seeders"] if row["seeders"] is not None else -1, matching.stream_quality(row))

    ranked = sorted(found.values(), key=priority, reverse=True)
    return json.dumps(ranked[:5], ensure_ascii=False)
