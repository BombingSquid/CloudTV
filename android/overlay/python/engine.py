"""On-device catalog-to-playback path. No requests to a TVCloud or Stremio server."""
from collections import OrderedDict, deque
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import ExitStack, contextmanager, nullcontext
from functools import lru_cache
import hashlib
import os
from http.client import HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import select
import socket
import sqlite3
import ssl
import sys
import threading
import unicodedata
import time
from urllib.error import HTTPError
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import Request, build_opener, getproxies, proxy_bypass

import candidate_names
import cloud
import dialogue_tap
import episodes
import grey_matcher
import matching
import magnet
import search
import search_memory as memory

META = "https://tmdb.elfhosted.com/zh"
TMDB_EN = "https://tmdb.elfhosted.com/en"
ALIASES = "https://v3-cinemeta.strem.io"
TTL = 7 * 86400
OWNED_BUDGET = 20
OWNED_POOL = ThreadPoolExecutor(max_workers=2)
ALI_POOL = ThreadPoolExecutor(max_workers=1)
ALIAS_POOL = ThreadPoolExecutor(max_workers=4)
STATE = None
LOCK = threading.RLock()
TICKETS = {}
ACTIVE = {}
SEARCH_LOCKS = [threading.Lock() for _ in range(32)]
LAST_CLEANUP = 0
CLEANUP_ENABLED = True
LINKS = {}
LINK_REFRESHES = {}
SEGMENTS = {}
READERS = {}
RECORDED = set()
RECORD_POOL = ThreadPoolExecutor(max_workers=1)
HISTORY_LOCK = threading.Lock()
ACCOUNT_EPOCHS = dict.fromkeys(search.HOSTS, 0)
MEDIA_IDLE = deque()
MEDIA_LOCK = threading.Lock()
SERVER = None
MEDIA_CHUNK_SIZE = 2 * 1024 * 1024

def init(path, bridge, *, cleanup_enabled=True):
    global STATE, CLEANUP_ENABLED
    STATE = path
    CLEANUP_ENABLED = cleanup_enabled
    search.ENGINE = cloud.BRIDGE = bridge
    search.configure_network(bridge)
    grey_matcher.configure(bridge)
    with database() as db:
        memory.init(db)
        db.execute("""CREATE TABLE IF NOT EXISTS transfers (
          version TEXT NOT NULL, provider TEXT NOT NULL, file TEXT NOT NULL,
          folder TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL, touched REAL NOT NULL,
          PRIMARY KEY (provider, folder, version))""")
        db.execute("""CREATE TABLE IF NOT EXISTS pending (
          provider TEXT NOT NULL, folder TEXT NOT NULL, version TEXT NOT NULL, task TEXT NOT NULL,
          touched REAL NOT NULL, PRIMARY KEY (provider, folder, version))""")
        db.execute("CREATE TABLE IF NOT EXISTS choices (media TEXT PRIMARY KEY, version TEXT NOT NULL, touched REAL NOT NULL)")
        due = db.execute("SELECT 1 FROM transfers WHERE touched < ? LIMIT 1", (time.time() - TTL,)).fetchone()
    if due and CLEANUP_ENABLED:
        start_cleanup()

def database():
    return sqlite3.connect(STATE + "/cloud-v2.db", timeout=15)

def verify_ali(refresh):
    return cloud.verify_ali(refresh)


def ali_tv_qr():
    return cloud.ali_tv_qr()


def ali_tv_poll(sid):
    status = cloud.ali_tv_poll(sid)
    if status == "LoginSuccess":
        invalidate_media_links()
    return status


def ali_tv_ready():
    try:
        cloud.ali_tv_access()
    except cloud.SessionExpired:
        return False
    return True


def warm_matcher():
    return grey_matcher.warm()


def is_connected(provider):
    try:
        return cloud.connected(provider)
    except (OSError, RuntimeError, KeyError, ValueError):
        return False

@lru_cache(maxsize=128)
def metadata(base, kind, key, bucket):
    return search.request(f"{base}/meta/{kind}/{quote(key, safe='')}.json", timeout=8 if base == META else 5)["meta"]


PREPARED_META = OrderedDict()
PREPARED_LOCK = threading.Lock()
PRELOAD_ALIAS = None


def preload_index(kind, key, payload):
    global PRELOAD_ALIAS
    if kind not in ("movie", "series") or not re.fullmatch(r"(?:tmdb:|tt)\d+", key):
        raise ValueError("Invalid metadata identity")
    meta = json.loads(payload)
    if not isinstance(meta.get("name"), str) or not meta["name"].strip() or not isinstance(meta.get("videos", []), list):
        raise ValueError("Invalid search metadata")
    with PREPARED_LOCK:
        PREPARED_META[(kind, key)] = (time.monotonic() + 1800, meta)
        PREPARED_META.move_to_end((kind, key))
        if len(PREPARED_META) > 64:
            PREPARED_META.popitem(last=False)
        imdb = meta.get("imdb_id") or (key if key.startswith("tt") else None)
        if imdb and re.fullmatch(r"tt\d+", imdb) and (PRELOAD_ALIAS is None or PRELOAD_ALIAS.done()):
            PRELOAD_ALIAS = ALIAS_POOL.submit(metadata, ALIASES, kind, imdb, int(time.time() // 1800))
    search.index_task(meta["name"], prefetch=True)


def search_metadata(kind, key, bucket):
    with PREPARED_LOCK:
        cached = PREPARED_META.get((kind, key))
        if cached and cached[0] > time.monotonic():
            return cached[1]
    return metadata(META, kind, key, bucket)


def magnet_streams(kind, key, season, episode):
    if kind not in ("movie", "series") or not re.fullmatch(r"(?:tmdb:|tt)\d+", key):
        return "[]"
    if kind == "series" and (season < 0 or episode < 1):
        return "[]"
    bucket = int(time.time() // 1800)
    alias_task = catalog_task = None
    imdb = key if key.startswith("tt") else None
    if imdb:
        alias_task = magnet.POOL.submit(metadata, ALIASES, kind, imdb, bucket)
        catalog_task = magnet.POOL.submit(magnet.torrentio_query, kind, imdb, season, episode, int(time.time() // 300))
    meta = metadata(META, kind, key, bucket)
    titles = [meta["name"]]
    imdb = imdb or meta.get("imdb_id")
    if isinstance(imdb, str) and re.fullmatch(r"tt\d+", imdb):
        if catalog_task is None:
            catalog_task = magnet.POOL.submit(magnet.torrentio_query, kind, imdb, season, episode, int(time.time() // 300))
            alias_task = magnet.POOL.submit(metadata, ALIASES, kind, imdb, bucket)
        try:
            english = alias_task.result()["name"]
            if english and english not in titles:
                titles.insert(0, english)
        except (OSError, KeyError, ValueError):
            pass
    media = f"{kind}/{key}/{season}/{episode}"
    previous = last_version(media)
    return magnet.streams({**meta, "imdb_id": imdb}, titles, kind, season, episode, catalog_task, previous)

def last_version(media):
    with database() as db:
        row = db.execute("SELECT version FROM choices WHERE media=?", (media,)).fetchone()
    return row[0] if row else None

def remember_magnet(kind, key, season, episode, info_hash, file_index, watched_at):
    if not re.fullmatch(r"[0-9a-f]{40}", info_hash):
        return
    version = magnet.version_id(info_hash, file_index if file_index >= 0 else None)
    with database() as db:
        db.execute("""INSERT INTO choices VALUES (?,?,?) ON CONFLICT(media) DO UPDATE SET
                   version=excluded.version, touched=excluded.touched WHERE choices.touched < excluded.touched""",
                   (f"{kind}/{key}/{season}/{episode}", version, watched_at / 1000))


def access_for_search():
    try:
        return cloud.ali_access()
    except (OSError, RuntimeError, KeyError, ValueError):
        return ""


def owned_after_access(access_task, titles, year, season, deadline, cancelled=None, on_files=None):
    access = search.await_result(access_task, deadline, cancelled)
    if access:
        names = list(titles)
        return owned(names, year, season, deadline, cancelled, access, on_files)
    return []


def owned_listing(parent, deadline, account, cancelled):
    search.check_cancelled(cancelled)
    key = (account, parent)
    with OWNED_CACHE_LOCK:
        cached = OWNED_CACHE.get(key)
        if cached and cached[0] > time.monotonic():
            OWNED_CACHE.move_to_end(key)
            return cached[1]
    rows = []
    for row in cloud.listing("aliyun", parent, deadline):
        search.check_cancelled(cancelled)
        rows.append(row)
    if time.monotonic() >= deadline:
        raise TimeoutError("Personal directory read timed out")
    with OWNED_CACHE_LOCK:
        OWNED_CACHE[key] = (time.monotonic() + 120, rows)
        if len(OWNED_CACHE) > 64:
            OWNED_CACHE.popitem(last=False)
    return rows


def owned(titles, year, season, deadline, cancelled=None, account="", on_files=None):
    search.check_cancelled(cancelled)
    source = next((cloud.fid(row) for row in owned_listing(cloud.root("aliyun"), deadline, account, cancelled)
                   if cloud.isdir(row) and cloud.name(row) == "影视"), None)
    if not source:
        return []
    names = [matching.normalized(t) for t in titles if matching.normalized(t)]
    root_videos = 0
    queue = deque([(source, [])])
    items, subtitles = [], []
    for _ in range(31):
        search.check_cancelled(cancelled)
        if not queue or time.monotonic() >= deadline:
            break
        parent, parents = queue.popleft()
        for file in owned_listing(parent, deadline, account, cancelled):
            name = cloud.name(file)
            if cloud.isdir(file):
                if not parents and not any(n in matching.normalized(name) for n in names):
                    continue
                known = episodes.seasons(candidate_names.folder_context(name, season))
                if len(parents) <= 3 and (season is None or not known or season in known):
                    queue.append((cloud.fid(file), [*parents, name]))
            elif search.SUBTITLE.search(name) and 0 < int(file.get("size") or 0) <= 4 * 1024**2 and not re.search(r"[/\\]", name):
                fid = cloud.fid(file)
                subtitles.append({"provider": "aliyun", "file_id": fid, "path": "aliyun:" + fid, "name": name,
                                  "folders": parents, "size": int(file["size"])})
            elif search.VIDEO.search(name) and int(file.get("size") or 0) > 5 * 1024**2:
                if not parents:
                    root_videos += 1
                    # Limit a flat personal library to this work. Apply years,
                    # extras and episode checks once in the final candidate funnel.
                    subject = candidate_names.for_rules(name, titles, season)
                    if matching.classify_name(subject, titles, year, is_series=season is not None) != matching.MATCH:
                        continue
                file_id = cloud.fid(file)
                items.append({"provider": "aliyun", "name": name, "path": "aliyun:" + file_id,
                              "file_id": file_id, "folders": parents, **search.technical(file)})
        if on_files and items:
            on_files(search.with_subtitles(items, subtitles))
    if queue:
        raise search.IncompleteListing(search.with_subtitles(items, subtitles))
    return search.with_subtitles(items, subtitles, complete=True, shared_root=root_videos > 1)

def ranked(found, preferred=None, limit=None):
    def previous(item):
        return bool(preferred and matching.identifier(item) == preferred)

    def best_copy(item):
        return (bool(item.get("path")), previous(item), bool(item.get("subtitles")),
                item.get("tier") == 1, -len(item["name"]))

    copies = {}
    for item in found:
        name, size = item["name"], item["size"]
        if not name or name in (".", "..") or re.search(r"[/\\]", name):
            continue
        stem = matching.normalized(matching.VIDEO_EXT.sub("", name))
        signature = item["provider"], size, stem if size <= 100 * 1024**2 else None
        if signature not in copies or best_copy(item) > best_copy(copies[signature]):
            copies[signature] = item
    def priority(item):
        quality = matching.stream_quality(item)
        return previous(item), quality[:-1], bool(item.get("path")), quality[-1]

    result, counts = [], {}
    for item in sorted(copies.values(), key=priority, reverse=True):
        provider = item["provider"]
        if counts.get(provider, 0) < (25 if limit is None else limit):
            result.append(item)
            counts[provider] = counts.get(provider, 0) + 1
    return result


def meta_names(meta):
    fields = ("name", "originalTitle", "originalName", "original_title", "original_name")
    return [meta[k].strip() for k in fields if isinstance(meta.get(k), str) and meta[k].strip()]


def clear_search(provider):
    with HISTORY_LOCK, database() as db:
        ACCOUNT_EPOCHS[provider] += 1
        db.execute("DELETE FROM known_shares WHERE provider=?", (provider,))
    with LOCK:
        VERSIONS.clear()
    for lock, cache in ((search.SHARE_CACHE_LOCK, search.SHARE_CACHE), (search.SHARE_CACHE_LOCK, search.TOKEN_CACHE),
                        (search.PAGE_CACHE_LOCK, search.PAGE_CACHE), (search.SEARCH_CACHE_LOCK, search.SEARCH_CACHE)):
        with lock:
            for key in list(cache):
                if key[0] == provider:
                    del cache[key]
    if provider == "aliyun":
        with OWNED_CACHE_LOCK:
            OWNED_CACHE.clear()


VERSIONS = {}
OWNED_CACHE = OrderedDict()
OWNED_CACHE_LOCK = threading.Lock()

def versions(kind, key, season, episode, generation, bucket, publish=None, preferred=None, cancelled=None,
             providers=None, preview_at=None, observer=None, stats=None, on_complete=None):
    providers = tuple(search.HOSTS if providers is None else providers)
    preview_at = time.monotonic() + search.PREVIEW_DELAY if preview_at is None else preview_at
    search.check_cancelled(cancelled)
    if kind not in ("movie", "series") or not re.fullmatch(r"(?:tmdb:|tt)\d+", key):
        return {"files": [], "complete": True}
    if kind == "series" and (season is None or season < 0 or episode is None or episode < 1):
        return {"files": [], "complete": True}
    stats = stats or search.SearchStats()
    epochs = ACCOUNT_EPOCHS.copy()
    meta = search_metadata(kind, key, bucket // 6)
    stats.mark("meta")
    work, imdb = memory.identity(kind, key, meta)
    persistent = STATE and os.path.isfile(STATE + "/cloud-v2.db")
    season_key = season if season is not None else -1
    episode_key = episode if episode is not None else -1
    cached, fresh, known = (), False, {}
    if persistent:
        with database() as db:
            work, imdb, cached, fresh = memory.aliases(db, work, imdb)
            known = memory.load(db, search.ENGINE, work, imdb, season_key, episode_key, providers)
            preferred = memory.choice(db, work, kind + "/" + key, imdb, season_key, episode_key) or preferred
    titles = tuple(dict.fromkeys([*meta_names(meta), *cached]))
    simple = matching.canonical_text(meta["name"])
    if simple != unicodedata.normalize("NFKC", meta["name"]) and simple not in titles:
        titles += (simple,)
    initial_titles = titles
    year = str(meta.get("releaseInfo") or "")[:4] if season is None else ""
    released, multi = "", False
    if season is not None:
        videos = meta.get("videos", [])
        video = next((v for v in videos if v.get("season") == season and v.get("episode") == episode), {})
        released = video.get("released") or ""
        multi = len({v.get("season") for v in videos if (v.get("season") or 0) > 0}) > 1

    def reason(item):
        return grey_matcher.route_candidate(item, titles, year, season, episode, released, multi)

    def item_uid(item):
        return item["provider"], item.get("share_id") or item.get("path") or "", item.get("file_id") or ""

    def share_key(item):
        return item["provider"], item.get("share_id") or item.get("path") or ""

    grey_decisions = {}
    grey_accepted_ids = set()

    def matching_versions(items, final):
        evaluated = []
        sibling_ok, sibling_total, seen_share_item = {}, {}, set()
        for item in items:
            code = reason(item)
            evaluated.append((item, code))
            sg = share_key(item)
            dedup = (sg, item.get("name") or "", tuple(item.get("folders") or ()))
            if dedup not in seen_share_item:
                seen_share_item.add(dedup)
                sibling_total[sg] = sibling_total.get(sg, 0) + 1
                if code == "ok":
                    sibling_ok[sg] = sibling_ok.get(sg, 0) + 1

        review_rows = []
        uncached = {}
        for idx, (item, code) in enumerate(evaluated):
            if code not in matching.REVIEWABLE:
                review_rows.append(None)
                continue
            sg = share_key(item)
            rec = grey_matcher.build_record(
                item, titles, year, season, episode, released, multi,
                sibling_ok=sibling_ok.get(sg, 0),
                sibling_total=sibling_total.get(sg, 0),
            )
            ckey = (
                titles, code, rec["name"], tuple(rec["folders"]), rec["share_note"],
                tuple(rec["share_notes"]), rec["size"], rec["video_count"],
                rec["sibling_ok"], rec["sibling_total"],
            )
            review_rows.append(ckey)
            if ckey not in grey_decisions and ckey not in uncached:
                uncached[ckey] = (rec, code, rec["size"])

        if uncached and grey_matcher.get_matcher() is not None:
            ordered = sorted(uncached.items(), key=lambda kv: (-kv[1][2], kv[1][0]["name"]))[:grey_matcher.MAX_GREY_PER_PROVIDER]
            batch_keys = [ckey for ckey, _ in ordered]
            batch_recs = [val[0] for _, val in ordered]
            batch_flags = [val[1] for _, val in ordered]
            scored = grey_matcher.evaluate_grey_batch(batch_recs, batch_flags, cancelled=cancelled, stats=stats)
            if scored:
                for ckey, res in zip(batch_keys, scored):
                    grey_decisions[ckey] = bool(res.get("accepted"))

        accepted = []
        for (item, code), ckey in zip(evaluated, review_rows):
            accepted_grey = bool(ckey is not None and grey_decisions.get(ckey, False))
            if final:
                if season is not None and code in ("episode", "date") and item.get("tier"):
                    key = (item["provider"], item["share_id"], item.get("password", ""))
                    if key in known and matching.explain(item, titles, "", is_series=True) == "ok":
                        known[key]["same_season"] = True
                stats.count_video("ok" if accepted_grey else code, search.large_video(item.get("size"), season))
            if code == "ok" or accepted_grey:
                accepted.append(item)
                if accepted_grey:
                    grey_accepted_ids.add(item_uid(item))
        if final:
            matched.extend(accepted)
        return ranked(accepted, preferred)

    matched = []
    results_lock = threading.Lock()
    public, displayed = {}, {}
    owned_rows = []
    owned_done = "aliyun" not in providers
    owned_complete = True

    def provider_complete(provider):
        with results_lock:
            if on_complete and (provider != "aliyun" or owned_done and owned_complete):
                on_complete(provider)

    last_rows = []
    revision, last_emission = 0, None

    def emit(final=False):
        nonlocal last_rows, last_emission
        preview = final or time.monotonic() >= preview_at
        state = (revision, preview, owned_done)
        if not final and state == last_emission:
            return
        last_emission = state
        for provider in providers:
            if not preview and provider not in public and not (provider == "aliyun" and owned_rows):
                continue
            rows = [*public.get(provider, []), *(owned_rows if provider == "aliyun" else [])]
            selected = matching_versions(rows, final)
            if not preview and provider == "aliyun" and not owned_done and not owned_rows and not any(
                    x.get("tier") == 1 or (preferred and matching.identifier(x) == preferred) for x in selected):
                continue
            if selected or provider in displayed:
                displayed[provider] = selected
        rows = [row for batch in displayed.values() for row in batch]
        if rows != last_rows:
            last_rows = rows
            if publish:
                search.check_cancelled(cancelled)
                if rows:
                    stats.mark("first_emit")
                publish(rows)

    def on_provider(provider, items):
        nonlocal revision
        with results_lock:
            public[provider] = items
            revision += 1
            emit()

    def on_owned(items):
        nonlocal owned_rows, revision
        with results_lock:
            if owned_done:
                return
            owned_rows = items
            revision += 1
            emit()

    source = "detail"

    def add_alias(meta):
        nonlocal titles, revision, source, imdb
        with results_lock:
            if not imdb and re.fullmatch(r"tt\d+", meta.get("imdb_id") or ""):
                imdb = meta["imdb_id"]
            expanded = tuple(dict.fromkeys((*titles, *meta_names(meta))))
            if expanded != titles:
                titles = expanded
                grey_accepted_ids.clear()
                source = "tmdb_en" if (meta.get("id") or "").startswith("tmdb:") else "cinemeta"
                revision += 1
                emit()
            return titles

    with ThreadPoolExecutor(max_workers=1) as pool:
        if "aliyun" in providers:
            access_task = ALI_POOL.submit(access_for_search)
        else:
            access_task = Future()
            access_task.set_result("")
        alias_tasks = []
        if not fresh:
            if imdb:
                alias_tasks.append(ALIAS_POOL.submit(metadata, ALIASES, kind, imdb, bucket // 6))
            if work.split("/")[1].startswith("tmdb:") or not imdb:
                alias_tasks.append(ALIAS_POOL.submit(metadata, TMDB_EN, kind, work.split("/")[1], bucket // 6))
        owned_deadline = time.monotonic() + OWNED_BUDGET
        def scan_owned(names):
            return OWNED_POOL.submit(owned_after_access, access_task, names, year, season,
                                     owned_deadline, cancelled, on_owned)
        owned_task = scan_owned(titles) if not owned_done else None
        rescanned = False
        search_task = pool.submit(search.search, titles, access_task, season,
                                  max(512 if season is not None else 200, min(4000, len(meta.get("videos", [])) * 3)), on_provider, alias_tasks, cancelled,
                                  providers=providers, preview_at=preview_at, known=known, year=year, work=work,
                                  generation=generation, stats=stats, on_alias=add_alias, observer=observer,
                                  accepts=lambda x: reason(x) == "ok" or item_uid(x) in grey_accepted_ids, preferred=preferred, episode=episode,
                                  on_complete=provider_complete)
        while True:
            search.check_cancelled(cancelled)
            if not owned_done and (owned_task.done() or time.monotonic() >= owned_deadline):
                try:
                    personal = owned_task.result(timeout=0)
                    with results_lock:
                        owned_rows = personal
                except (TimeoutError, OSError, RuntimeError, KeyError, ValueError):
                    owned_task.cancel()
                    owned_complete = False
                owned_done = True
            if search_task.done() and owned_done:
                for task in alias_tasks:
                    try:
                        add_alias(task.result(timeout=.25))
                    except (OSError, KeyError, ValueError, RuntimeError, StopIteration):
                        pass
                alias_tasks.clear()
            if (owned_task and owned_done and not rescanned and owned_complete and titles != initial_titles
                    and time.monotonic() < owned_deadline and access_task.done() and access_task.result()):
                rescanned = True
                owned_done = False
                owned_task = scan_owned(titles)
            elif search_task.done() and owned_done:
                break
            with results_lock:
                emit()
            waiting = [task for task in (search_task, owned_task if not owned_done else None) if task is not None and not task.done()]
            if waiting:
                wait(waiting, timeout=.1, return_when=FIRST_COMPLETED)
        try:
            result = search_task.result()
        except (OSError, KeyError, ValueError, RuntimeError) as error:
            if not owned_rows:
                raise RuntimeError("网盘搜索暂不可用") from error
            result = {"files": [], "complete": False, "complete_providers": []}
    with results_lock:
        for provider in providers:
            public[provider] = [item for item in result["files"] if item["provider"] == provider]
        emit(final=True)
    stats.index["alias_count"] = len(titles) - 1
    stats.funnel["after_dedup"] = len(last_rows)
    for provider in providers:
        stats.funnel[provider + "_displayed"] = min(5, len(displayed.get(provider, ())))
    if persistent:
        search.check_cancelled(cancelled)
        with database() as db:
            if not fresh or titles != cached:
                memory.save_aliases(db, work, imdb, titles, source if not fresh else "cached")
        # Serialize writes with playback and disconnect. A delayed search from an
        # old session must never restore references cleared on account change.
        state, bridge = STATE, search.ENGINE
        def save_shares():
            with HISTORY_LOCK:
                if state != STATE:
                    return
                current = {p for p in providers if epochs[p] == ACCOUNT_EPOCHS[p]}
                try:
                    with database() as db:
                        memory.verified(db, {k: v for k, v in known.items() if k[0] in current}, matched)
                        memory.record(db, bridge, work, imdb, season_key, episode_key,
                                      [x for x in last_rows if x["provider"] in current])
                except sqlite3.Error:
                    return  # Optional history must never prevent playback.
        if known or any(x.get("share_id") for x in last_rows):
            RECORD_POOL.submit(save_shares)
    complete_providers = list(providers) if result["complete"] else result.get("complete_providers", [])
    if not owned_complete:
        complete_providers = [p for p in complete_providers if p != "aliyun"]
    return {"files": last_rows, "preferred": preferred, "complete": len(complete_providers) == len(providers),
            "complete_providers": complete_providers}


@contextmanager
def search_lock(lock, cancelled):
    while not lock.acquire(timeout=.1):
        search.check_cancelled(cancelled)
    try:
        search.check_cancelled(cancelled)
        yield
    finally:
        lock.release()

def streams(profile, kind, key, season, episode, generation, observer=None, cancelled=None, limit=5, only_provider=None):
    if only_provider is not None and only_provider not in search.HOSTS:
        raise ValueError("Invalid drive")
    providers = (only_provider,) if only_provider is not None else tuple(search.HOSTS)
    if observer is not None:
        cancelled = observer.isCancelled
    stats = search.SearchStats()
    try:
        return _streams(profile, kind, key, season, episode, generation, observer, cancelled, limit, stats, providers)
    finally:
        report = getattr(search.ENGINE, "searchStats", None)
        if report:
            report(stats.report())


def _streams(profile, kind, key, season, episode, generation, observer, cancelled, limit, stats, providers):
    media = f"{kind}/{key}/{season}/{episode}"
    with database() as db:
        work, imdb, _, _ = memory.aliases(db, *memory.identity(kind, key, {}))
        preferred = memory.choice(db, work, kind + "/" + key, imdb, season, episode)
    cache_key = (kind, key, season, episode, generation, preferred)
    tickets = {}
    last_payload = None

    def serialize(rows):
        counts = {}
        visible = []
        for row in rows:
            p = row["provider"]
            if counts.get(p, 0) < limit:
                visible.append(row)
                counts[p] = counts.get(p, 0) + 1
        if visible:
            stats.mark("first_emit")
        return stream_rows(profile, media, visible, tickets, preferred)

    preview_at = time.monotonic() + search.PREVIEW_DELAY
    with search_lock(SEARCH_LOCKS[hash((kind, key)) % len(SEARCH_LOCKS)], cancelled):
        now = time.monotonic()
        batches, pending, completed = {}, [], set()
        with LOCK:
            for provider in providers:
                deadline, rows, complete = VERSIONS.get((*cache_key, provider), (0, [], False))
                if deadline > now:
                    batches[provider] = rows
                    if complete:
                        completed.add(provider)
                else:
                    pending.append(provider)
        def on_complete(provider):
            if observer is not None and provider not in completed:
                completed.add(provider)
                observer.publishCompletion(json.dumps(sorted(completed)))

        def update(rows):
            nonlocal last_payload
            for provider in pending:
                batch = [item for item in rows if item["provider"] == provider]
                if batch or provider in batches:
                    batches[provider] = batch
            if observer is not None:
                payload = serialize([item for batch in batches.values() for item in batch])
                if payload != last_payload:
                    last_payload = payload
                    observer.publish(payload)
        if batches and observer is not None:
            update([])
            if completed:
                observer.publishCompletion(json.dumps(sorted(completed)))
        if pending:
            result = versions(kind, key, None if season < 0 else season, None if episode < 0 else episode,
                              generation, int(time.time() // 300), update, preferred=preferred, cancelled=cancelled,
                              providers=pending, preview_at=preview_at, stats=stats, observer=observer, on_complete=on_complete)
            preferred = result.get("preferred", preferred)
            search.check_cancelled(cancelled)
            update(result["files"])
            complete_providers = pending if result["complete"] else result.get("complete_providers", [])
            completed.difference_update(pending)
            completed.update(complete_providers)
            with LOCK:
                for provider in pending:
                    batch = [item for item in result["files"] if item["provider"] == provider]
                    complete = provider in completed
                    VERSIONS[(*cache_key, provider)] = (time.monotonic() + (300 if batch and complete else 2), batch, complete)
                while len(VERSIONS) > 128:
                    VERSIONS.pop(next(iter(VERSIONS)))
        if observer is not None:
            observer.publishCompletion(json.dumps(sorted(completed)))
        for provider in batches.keys() - set(pending):
            stats.scan[provider]["versions_cache_hit"] += 1
            stats.funnel[provider + "_displayed"] = min(5, len(batches[provider]))
        return serialize([item for batch in batches.values() for item in batch])

def stream_rows(profile, media, found, tickets, preferred=None):
    result = []
    with LOCK:
        prune()
        for position, item in enumerate(found):
            if profile != "all" and not matching.selected(profile, item):
                continue
            identity = matching.identifier(item)
            ticket = tickets.get(identity)
            if ticket is None:
                tickets[identity] = ticket = secrets.token_urlsafe(24)
            TICKETS[ticket] = (time.monotonic(), {**item, "media": media})
            label = item["label"]
            if item.get("subtitles"):
                label = f"{label} · 外挂字幕 {len(item['subtitles'])} 条".strip(" ·")
            result.append({"ticket": ticket, "provider": item["provider"], "name": item["name"],
                           "label": label, "size": item["size"], "resolution": item["resolution"],
                           "owned": bool(item.get("path")), "rank": position, "id": identity,
                           "wasLastWatched": identity == preferred})
    return json.dumps(result, ensure_ascii=False)

def prune():
    now = time.monotonic()
    for ticket, (created, _) in list(TICKETS.items()):
        if now - max(created, ACTIVE.get(ticket, (0, ""))[0]) > 7200:
            if READERS.get(ticket):
                continue
            TICKETS.pop(ticket, None)
            LINKS.pop(ticket, None)
            SEGMENTS.pop(ticket, None)
            ACTIVE.pop(ticket, None)
            RECORDED.discard(ticket)

def resolve_drive_file(item, ticket=None, check_active=lambda: None):
    if item["provider"] == "aliyun" and not item.get("path"):
        cloud.ali_tv_access()
    # Owned library files are outside the app's transfer-cleanup folders.
    with nullcontext() if item.get("path") else cloud.TRANSFER_LOCK:
        key = matching.identifier(item)
        if item.get("path"):
            file = item["file_id"]
        else:
            provider = item["provider"]

            def journal(parent, phase):
                with database() as db:
                    if phase == "load":
                        row = db.execute("SELECT task,touched FROM pending WHERE provider=? AND folder=? AND version=?",
                                         (provider, parent, key)).fetchone()
                        return row[0] if row and row[1] > time.time() - (90 if row[0] == "starting" else 3600) else None
                    db.execute("INSERT OR REPLACE INTO pending VALUES (?,?,?,?,?)",
                               (provider, parent, key, phase, time.time()))

            check_active()
            file, parent, created = cloud.transfer(item, key, journal, check_active)
            with database() as db:
                if created:
                    db.execute("INSERT OR REPLACE INTO transfers VALUES (?,?,?,?,?,?,?)",
                               (key, provider, file, parent, item["name"], item["size"], time.time()))
                else:
                    db.execute("UPDATE transfers SET touched=? WHERE provider=? AND version=? AND file=? AND folder=?",
                               (time.time(), provider, key, file, parent))
                db.execute("DELETE FROM pending WHERE provider=? AND folder=? AND version=?",
                           (provider, parent, key))
        # Reserve the copy before releasing the cleanup lock; URL lookup can run independently.
        if ticket is not None:
            with LOCK:
                ACTIVE[ticket] = (time.monotonic(), file)
        return file


def mint(ticket, progress=lambda stage=None: None):
    global SERVER
    with LOCK:
        _, item = TICKETS[ticket]
    if not item.get("path"):
        progress("transfer")
    file = resolve_drive_file(item, ticket, progress)
    progress("link")
    _, url, _, _ = media_link(ticket, item, file)
    progress()
    with LOCK:
        now = time.monotonic()
        TICKETS[ticket] = (now, TICKETS.get(ticket, (now, item))[1])
        ACTIVE[ticket] = (now, file)
        RECORDED.discard(ticket)
        if SERVER is None:
            SERVER = ThreadingHTTPServer(("127.0.0.1", 0), Playback)
            threading.Thread(target=SERVER.serve_forever, daemon=True).start()
        if CLEANUP_ENABLED and (now - LAST_CLEANUP > 6 * 3600 or LAST_CLEANUP == 0):
            start_cleanup()
        suffix = ".m3u8" if urlsplit(url).path.lower().endswith(".m3u8") else ""
        return f"http://127.0.0.1:{SERVER.server_port}/tvcloud/{ticket}/stream{suffix}"


def open_playback(ticket, observer):
    """Return only the local URL or a fixed status. Never forward provider errors to the UI."""
    stage = "source"

    def progress(next_stage=None):
        nonlocal stage
        if not observer.active():
            raise CancelledError()
        if next_stage:
            stage = next_stage
            observer.stage(stage)

    try:
        return mint(ticket, progress)
    except CancelledError:
        return "cancelled"
    except cloud.SessionExpired:
        return "auth"
    except search.ShareUnavailable:
        return "source"
    except cloud.TransferPending:
        return "pending"
    except HTTPError as error:
        error.close()
        if error.code in (404, 410):
            return "source"
        if error.code == 429:
            return "limited"
        return "network" if error.code == 408 or error.code >= 500 else stage
    except (OSError, HTTPException):
        return "network"
    except (RuntimeError, KeyError, ValueError, IndexError):
        return stage


def mint_if_connected(ticket):
    try:
        return mint(ticket)
    except cloud.SessionExpired:
        return ""


def download_snapshot(ticket):
    with LOCK:
        item = dict(TICKETS[ticket][1])
    item.pop("media", None)
    return json.dumps(item, ensure_ascii=False)


def mint_download(snapshot):
    item = json.loads(snapshot)
    if item.get("provider") not in ("aliyun", "quark"):
        raise ValueError("Unsupported download provider")
    item.pop("media", None)
    ticket = secrets.token_urlsafe(24)
    with LOCK:
        TICKETS[ticket] = (time.monotonic(), item)
    return mint_if_connected(ticket)

def provider_for_playback(local):
    parsed = urlsplit(local)
    parts = parsed.path.strip("/").split("/")
    if SERVER is None or parsed.netloc != f"127.0.0.1:{SERVER.server_port}" or len(parts) != 3 or parts[0] != "tvcloud":
        return ""
    with LOCK:
        entry = TICKETS.get(parts[1])
        return entry[1]["provider"] if entry else ""


def subtitle_resource(sub):
    return "sub-" + matching.identifier(sub) + "." + sub["name"].rsplit(".", 1)[1].lower()


def playback_subtitles(local):
    if not provider_for_playback(local):
        return "[]"
    with LOCK:
        ticket = urlsplit(local).path.split("/")[2]
        item = TICKETS.get(ticket)
        subs = item[1].get("subtitles", []) if item and ticket in ACTIVE else []
        return json.dumps([{"name": sub["name"], "url": urljoin(local, subtitle_resource(sub))}
                           for sub in subs], ensure_ascii=False)


def renew(local):
    if not provider_for_playback(local):
        return False
    with LOCK:
        ticket = urlsplit(local).path.split("/")[2]
        LINKS.pop(ticket, None)
        if ticket in ACTIVE:
            LINK_REFRESHES.pop((ticket, ACTIVE[ticket][1]), None)
    return True


def invalidate_media_links():
    with LOCK:
        LINKS.clear()
        LINK_REFRESHES.clear()
        VERSIONS.clear()
    with OWNED_CACHE_LOCK:
        OWNED_CACHE.clear()


def start_cleanup():
    global LAST_CLEANUP
    LAST_CLEANUP = time.monotonic()
    threading.Thread(target=cleanup, daemon=True).start()

def cleanup():
    # Startup cleanup must not sign in to a hidden provider. Keep its copies queued.
    only_drive = getattr(search.ENGINE, "onlyDrive", lambda: None)
    selected = only_drive()
    with database() as db:
        due = db.execute("""SELECT version,provider,file,folder,name,size FROM transfers
                         WHERE touched<? AND (? IS NULL OR provider=?) ORDER BY touched, rowid LIMIT 15""",
                         (time.time() - TTL, selected, selected)).fetchall()
    for key, provider, file, parent, name, size in due:
        try:
            with cloud.TRANSFER_LOCK, database() as db:
                if only_drive() != selected:
                    return
                current = db.execute("SELECT touched FROM transfers WHERE provider=? AND folder=? AND version=? AND file=?",
                                     (provider, parent, key, file)).fetchone()
                if not current or current[0] > time.time() - TTL:
                    continue
                # Rotate the batch before remote I/O, including protected or unreachable copies.
                db.execute("UPDATE transfers SET touched=? WHERE provider=? AND folder=? AND version=? AND file=?",
                           (time.time() - TTL + 6 * 3600, provider, parent, key, file))
                db.commit()
                with LOCK:
                    prune()
                    if any(entry[1] == file for entry in ACTIVE.values()):
                        continue
                if cloud.remove_copy(provider, key, parent, file, name, size):
                    db.execute("DELETE FROM transfers WHERE provider=? AND folder=? AND version=? AND file=?",
                               (provider, parent, key, file))
        except (OSError, KeyError, ValueError, RuntimeError):
            pass


def allowed_download(url):
    target = urlsplit(url)
    host = target.hostname or ""
    return target.scheme == "https" and target.port in (None, 443) and target.username is None and any(
        host == domain or host.endswith("." + domain)
        for domain in ("quark.cn", "alipan.com", "aliyundrive.com", "aliyundrive.net", "aliyundrive.cloud",
                       "alicloudccp.com", "aliyuncs.com"))

@lru_cache(maxsize=1)
def media_tls():
    return ssl.create_default_context()


@contextmanager
def request_media(url, headers, method):
    target = urlsplit(url)
    host = target.hostname
    if getproxies().get("https") and not proxy_bypass(host):
        try:
            reply = build_opener(cloud.NoRedirect()).open(Request(url, headers=headers, method=method), timeout=25)
        except HTTPError as error:
            reply = error
        with reply:
            yield reply
        return
    path = target.path or "/"
    if target.query:
        path += "?" + target.query
    if not any(name.lower() == "user-agent" for name in headers):
        headers = {"User-Agent": f"Python-urllib/{sys.version_info.major}.{sys.version_info.minor}", **headers}
    connection = None
    with MEDIA_LOCK:
        while MEDIA_IDLE and time.monotonic() - MEDIA_IDLE[0][0] > 20:
            MEDIA_IDLE.popleft()[2].close()
        for entry in reversed(MEDIA_IDLE):
            if entry[1] == host:
                connection = entry[2]
                MEDIA_IDLE.remove(entry)
                break
    reused = connection is not None
    for attempt in range(2 if reused else 1):
        if connection is None:
            connection = HTTPSConnection(host, timeout=25, context=media_tls())
        try:
            connection.request(method, path, headers=headers)
            reply = connection.getresponse()
            break
        except (OSError, HTTPException, ValueError) as error:
            connection.close()
            connection = None
            if not reused or attempt or isinstance(error, ValueError):
                raise
    complete = False
    try:
        yield reply
        complete = reply.length == 0 or (reply.chunked and reply.isclosed())
    finally:
        reply.close()
        if complete and not reply.will_close and connection.sock is not None:
            with MEDIA_LOCK:
                if len(MEDIA_IDLE) >= 4:
                    MEDIA_IDLE.popleft()[2].close()
                MEDIA_IDLE.append((time.monotonic(), host, connection))
        else:
            connection.close()


@contextmanager
def open_media(url, headers, method):
    for _ in range(4):
        if not allowed_download(url):
            raise ValueError(f"Unexpected media host ({urlsplit(url).hostname})")
        with request_media(url, headers, method) as reply:
            if 200 <= reply.status < 300:
                reply.url = url
                yield reply
                return
            location = reply.headers.get("Location")
            if reply.status not in (301, 302, 303, 307, 308) or not location:
                raise HTTPError(url, reply.status, reply.reason, reply.headers, None)
            next_url = urljoin(url, location)
            if urlsplit(next_url).hostname != urlsplit(url).hostname:
                headers = {k: v for k, v in headers.items() if k.lower() != "cookie"}
            url = next_url
    raise ValueError("Too many media redirects")

def media_link(ticket, item, file, rejected=None):
    with LOCK:
        cached = LINKS.get(ticket)
        if cached is not None and cached[3] == file and cached is not rejected and time.monotonic() - cached[0] < 600:
            return cached
        key = (ticket, file)
        pending = LINK_REFRESHES.get(key)
        owner = pending is None or pending.done()
        if owner:
            pending = LINK_REFRESHES[key] = Future()
    if not owner:
        return pending.result()
    try:
        url, headers = cloud.playback(item["provider"], file)
        if not allowed_download(url):
            raise ValueError(f"Unexpected media host ({urlsplit(url).hostname})")
        link = (time.monotonic(), url, headers, file)
        with LOCK:
            if LINK_REFRESHES.get(key) is pending and ACTIVE.get(ticket, (0, file))[1] == file:
                LINKS[ticket] = link
        pending.set_result(link)
        return link
    except BaseException as error:
        pending.set_exception(error)
        raise
    finally:
        with LOCK:
            if LINK_REFRESHES.get(key) is pending:
                LINK_REFRESHES.pop(key, None)


def discard_media_link(ticket, rejected):
    with LOCK:
        if LINKS.get(ticket) is rejected:
            LINKS.pop(ticket)


@contextmanager
def playback_media(ticket, item, file, segment, byte_range, method, validator=None):
    with ExitStack() as stack:
        cached = media_link(ticket, item, file)
        for attempt in range(2):
            _, url, headers, _ = cached
            target = segment or url
            if segment and urlsplit(segment).hostname != urlsplit(url).hostname:
                headers = {k: v for k, v in headers.items() if k.lower() != "cookie"}
            extra = {"Range": byte_range} if byte_range else {}
            if validator:
                extra["If-Range"] = validator[1]
            try:
                reply = stack.enter_context(open_media(target, {**headers, **extra}, method))
                break
            except HTTPError as error:
                if error.code not in (401, 403, 404, 410):
                    raise
                # Never retry identical, rejected credentials, or evict a
                # newer link already accepted by a concurrent reader.
                discard_media_link(ticket, cached)
                if attempt or error.code not in (401, 403):
                    raise
                error.close()
                refreshed = media_link(ticket, item, file, rejected=cached)
                if refreshed[1:] == cached[1:]:
                    discard_media_link(ticket, refreshed)
                    raise
                cached = refreshed
        yield reply, target


def verify_media_range(reply, offset, end, total=None, validator=None):
    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", reply.headers.get("Content-Range", ""))
    if reply.status != 206 or not match:
        raise ValueError("Missing media byte range")
    first, last, size = map(int, match.groups())
    if offset is None:
        offset = end = size - 1  # A one-byte suffix probe.
    if first != offset or last != min(end, size - 1) or first < 0 or last < first or (total is not None and size != total):
        raise ValueError("Unexpected media byte range")
    length = reply.headers.get("Content-Length")
    if length is not None and (not length.isdecimal() or int(length) != last - first + 1):
        raise ValueError("Unexpected media length")
    if reply.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ValueError("Encoded media byte range")
    if validator and reply.headers.get(validator[0]) != validator[1]:
        raise ValueError("Media changed while reading")
    return last, size


class MediaRangeWindow:
    """One transfer at a time after an open/seek. Only keep lanes that improve useful throughput."""
    def __init__(self):
        self.lanes = 1
        self.rates = {}
        self.probe_after = 0

    def part_size(self, remaining):
        # Compare the same amount of data on one lane and then two. A short
        # probe limits both startup cost and the bytes wasted on a quick seek.
        if not self.rates:
            return min(MEDIA_CHUNK_SIZE, 1024**2)
        if self.lanes == 2 and 2 not in self.rates:
            return min(MEDIA_CHUNK_SIZE, 512 * 1024)
        if self.lanes == 1:
            # The foreground streams without holding the whole part in RAM.
            # Avoid repeated round trips on a shared bottleneck.
            return 2 * MEDIA_CHUNK_SIZE
        if remaining > MEDIA_CHUNK_SIZE:
            # Split the tail evenly so the final lane doesn't run alone.
            return min(MEDIA_CHUNK_SIZE, (remaining + self.lanes - 1) // self.lanes)
        return MEDIA_CHUNK_SIZE

    def observe(self, size, elapsed, writing, now):
        # The proxy can't see player buffer depth. A blocked local write means
        # the player is already receiving more data than it currently wants.
        rate = size / max(elapsed, 1e-6)
        self.rates[self.lanes] = rate
        if writing > 0.05 and writing > elapsed / 4:
            self.lanes = 1
        # Require 10% gain from each extra lane. Don't open more
        # connections when already sustaining 16 MiB/s.
        elif self.lanes > 1 and rate < self.rates[self.lanes - 1] * 1.1:
            self.lanes -= 1
        elif self.lanes < 3 and now >= self.probe_after and rate < 16 * 1024**2:
            self.lanes += 1
            return
        else:
            return
        if self.lanes == 1:
            # When the cooldown expires, probe with two short parts again.
            # A full-size second lane would compete with playback for 2 MiB.
            self.rates.pop(2, None)
        # Don't repeatedly fight for the same last-mile bandwidth on every part.
        self.probe_after = now + 10


class MediaRangeReader:
    """One Quark GET. Other readers of this ticket may be seeks, downloads or subtitle analysis."""

    def __init__(self, connection, ticket, item, file, offset, requested_end):
        self.connection = connection
        self.window = MediaRangeWindow()
        self.media = ticket, item, file
        self.offset = offset
        self.requested_end = requested_end
        self.cancelled = threading.Event()
        self.next_poll = time.monotonic() + 0.1

    def check_cancelled(self):
        if self.cancelled.is_set():
            raise CancelledError()
        now = time.monotonic()
        if now < self.next_poll:
            return
        self.next_poll = now + 0.1
        # While a later range is pending we have no writes to reveal a seek.
        # Don't consume bytes belonging to the player's next keep-alive request.
        try:
            poller = select.poll()
            poller.register(self.connection, select.POLLIN)
            if not poller.poll(0) or self.connection.recv(1, socket.MSG_PEEK):
                return
        except (OSError, ValueError):
            pass
        self.cancelled.set()
        raise CancelledError()

    @staticmethod
    def retry(error, attempt):
        if attempt >= 2 or isinstance(error, ssl.SSLCertVerificationError):
            return False
        if isinstance(error, HTTPError):
            if error.code not in (408, 500, 502, 503, 504) or (error.headers and error.headers.get("Retry-After")):
                return False
            error.close()
        return True

    def open(self, stack):
        self.first_end = self.offset + self.window.part_size(None) - 1
        if self.requested_end is not None:
            self.first_end = min(self.first_end, self.requested_end)
        byte_range = f"bytes={self.offset}-{self.first_end}"
        started = time.monotonic()
        for attempt in range(3):
            self.check_cancelled()
            try:
                self.first_attempt = attempt
                self.first_started = time.monotonic()
                return stack.enter_context(playback_media(*self.media, None, byte_range, "GET"))
            except (OSError, HTTPException) as error:
                # Don't triple a slow connection timeout when trying to start playback.
                if time.monotonic() - started >= 5 or not self.retry(error, attempt):
                    raise

    def validate(self, reply):
        _, self.total = verify_media_range(reply, self.offset, self.first_end)
        self.end = min(self.requested_end, self.total - 1) if self.requested_end is not None else self.total - 1
        etag = reply.headers.get("ETag")
        self.validator = None
        if etag and not etag.startswith("W/"):
            self.validator = ("ETag", etag)
        elif reply.headers.get("Last-Modified"):
            self.validator = ("Last-Modified", reply.headers["Last-Modified"])
        return self.total

    def chunks(self, begin, part_size, reply=None):
        # Resume only the missing bytes. Never splice a changed file or full response into a range.
        end = min(begin + part_size - 1, self.end)
        for attempt in range(self.first_attempt if reply is not None else 0, 3):
            self.check_cancelled()
            try:
                with ExitStack() as stack:
                    part = reply
                    if part is None:
                        part, _ = stack.enter_context(playback_media(
                            *self.media, None, f"bytes={begin}-{end}", "GET", self.validator))
                        verify_media_range(part, begin, end, self.total, self.validator)
                    while begin <= end:
                        self.check_cancelled()
                        block = part.read1(min(256 * 1024, end - begin + 1))
                        if not block:
                            raise OSError("Truncated media byte range")
                        begin += len(block)
                        yield block
                return
            except (OSError, HTTPException) as error:
                if not self.retry(error, attempt):
                    raise
                if reply is not None:
                    reply.close()
                    reply = None

    def prefetch(self, begin, part_size):
        data = bytearray()
        for block in self.chunks(begin, part_size):
            data.extend(block)
        return data

    def stream(self, reply, stack, send):
        offset = self.offset
        window = self.window
        pool = ThreadPoolExecutor(max_workers=2)
        try:
            while offset <= self.end:
                self.check_cancelled()
                started = self.first_started if reply is not None else time.monotonic()
                writing = 0
                part_size = window.part_size(self.end - offset + 1)
                stop = min(offset + window.lanes * part_size, self.end + 1)
                # The foreground part streams directly. The first window has
                # one lane so the player gets all bandwidth after an open/seek.
                pending = [pool.submit(self.prefetch, begin, part_size)
                           for begin in range(offset + part_size, stop, part_size)]
                for part in self.chunks(offset, part_size, reply):
                    before = time.monotonic()
                    send(part)
                    writing += time.monotonic() - before
                if reply is not None:
                    stack.close()
                    reply = None
                while pending:
                    task = pending.pop(0)
                    while not task.done():
                        wait((task,), timeout=0.1)
                        self.check_cancelled()
                    before = time.monotonic()
                    send(task.result())
                    writing += time.monotonic() - before
                    del task  # Don't retain a prefetched part after falling back to one lane.
                now = time.monotonic()
                window.observe(stop - offset, now - started, writing, now)
                offset = stop
        finally:
            self.cancelled.set()
            pool.shutdown(wait=False, cancel_futures=True)


def manifest_path(ticket, url):
    if not allowed_download(url):
        raise ValueError(f"Unexpected HLS host ({urlsplit(url).hostname})")
    key = hashlib.blake2b(url.encode(), key=ticket.encode(), digest_size=18).hexdigest()
    parts = SEGMENTS.setdefault(ticket, OrderedDict())
    parts[key] = url
    parts.move_to_end(key)
    if len(parts) > 8192:
        parts.popitem(last=False)
    suffix = ".m3u8" if urlsplit(url).path.lower().endswith(".m3u8") else ""
    return f"/tvcloud/{ticket}/{key}{suffix}"


def rewrite_manifest(data, base, ticket):
    def map_uri(value):
        return manifest_path(ticket, urljoin(base, value))
    with LOCK:
        return ("\n".join(
            re.sub(r'URI="([^"]+)"', lambda match: 'URI="' + map_uri(match[1]) + '"', line)
            if line.startswith("#") else map_uri(line) if line.strip() else line
            for line in data.decode("utf-8-sig").splitlines()
        ) + "\n").encode()


def record_playback(ticket, item, file, first_byte_ms=None):
    if "media" not in item:
        return
    with LOCK:
        if ticket in RECORDED:
            return
        RECORDED.add(ticket)

    report = getattr(cloud.BRIDGE, "playbackStats", None)
    if report and first_byte_ms is not None:
        report(f"stage=first_byte elapsedMs={first_byte_ms}")

    epoch = ACCOUNT_EPOCHS[item["provider"]]
    def save():
        try:
            identity, now = matching.identifier(item), time.time()
            with HISTORY_LOCK, database() as db:
                if epoch != ACCOUNT_EPOCHS[item["provider"]]:
                    return
                db.execute("INSERT OR REPLACE INTO choices VALUES (?,?,?)", (item["media"], identity, now))
                kind, key, s, e = item["media"].split("/")
                work, imdb, _, _ = memory.aliases(db, *memory.identity(kind, key, {}))
                db.execute("INSERT OR REPLACE INTO choices VALUES (?,?,?)", (f"{work}/{s}/{e}", identity, now))
                if imdb:
                    db.execute("INSERT OR REPLACE INTO choices VALUES (?,?,?)", (f"{kind}/{imdb}/{s}/{e}", identity, now))
                memory.record(db, search.ENGINE, work, imdb, int(s), int(e), [item], played=True)
                db.execute("UPDATE transfers SET touched=? WHERE provider=? AND version=? AND file=?",
                           (now, item["provider"], identity, file))
        except sqlite3.Error:
            with LOCK:
                RECORDED.discard(ticket)

    RECORD_POOL.submit(save)


class Playback(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def handle_one_request(self):
        self.connection.settimeout(30)
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.proxy()

    def do_HEAD(self):
        self.proxy()

    def proxy(self):
        parts = urlsplit(self.path).path.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "tvcloud":
            self.send_error(404)
            return
        _, ticket, resource = parts
        with LOCK:
            if ticket not in ACTIVE or ticket not in TICKETS:
                self.send_error(404)
                return
            item = TICKETS[ticket][1]
            file = ACTIVE[ticket][1]
            segment = None if resource in ("stream", "stream.m3u8") else SEGMENTS.get(ticket, {}).get(resource.removesuffix(".m3u8"))
            subtitle = next((s for s in item.get("subtitles", ()) if subtitle_resource(s) == resource), None) if resource.startswith("sub-") else None
            if resource not in ("stream", "stream.m3u8") and not segment and not subtitle:
                self.send_error(404)
                return
            ACTIVE[ticket] = (time.monotonic(), file)
            READERS[ticket] = READERS.get(ticket, 0) + 1
        try:
            if subtitle:
                self.serve_subtitle(subtitle)
            else:
                self.serve_media(ticket, item, file, segment)
        finally:
            with LOCK:
                if READERS[ticket] == 1:
                    READERS.pop(ticket)
                else:
                    READERS[ticket] -= 1

    def serve_subtitle(self, item):
        try:
            file = resolve_drive_file(item)
            url, headers = cloud.playback(item["provider"], file)
            with open_media(url, headers, "GET") as reply:
                body = reply.read(4 * 1024**2 + 1)
            if not body or len(body) > 4 * 1024**2:
                raise ValueError("Invalid subtitle size")
        except cloud.SessionExpired:
            self.send_error(401)
            return
        except (OSError, HTTPException, RuntimeError, KeyError, ValueError):
            self.send_error(502)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def serve_media(self, ticket, item, file, segment):
        started = time.monotonic()
        start = self.headers.get("Range")
        offset, requested_end, part_range = 0, None, start
        suffix = None
        if start:
            match = re.fullmatch(r"bytes=([0-9]{0,19})-([0-9]{0,19})", start)
            if not match or not any(match.groups()):
                self.send_error(416)
                return
            begin, end = match.groups()
            if begin:
                offset, requested_end = int(begin), int(end) if end else None
            else:
                suffix = int(end)
            if suffix == 0 or (requested_end is not None and requested_end < offset):
                self.send_error(416)
                return
        # Download signatures may authorize GET only (Ali returns 403 for HEAD).
        ranges = None
        head_probe = self.command == "HEAD"
        if head_probe:
            part_range = "bytes=-1" if suffix is not None else f"bytes={offset}-{offset}"
        # Quark's open-ended CDN response was much slower than bounded ranges on the TV.
        elif item["provider"] == "quark" and not segment and suffix is None:
            ranges = MediaRangeReader(self.connection, ticket, item, file, offset, requested_end)
        headers_sent = False
        try:
            with ExitStack() as stack:
                if ranges:
                    reply, target = ranges.open(stack)
                else:
                    reply, target = stack.enter_context(playback_media(ticket, item, file, segment, part_range, "GET"))
                mime = reply.headers.get("Content-Type", "").lower()
                final_url = getattr(reply, "url", target)
                hls = "mpegurl" in mime or urlsplit(final_url).path.lower().endswith(".m3u8")
                data = None
                if hls and self.command == "GET":
                    raw = reply.read(2**20 + 1)
                    if len(raw) > 2**20 or not raw.lstrip().startswith(b"#EXTM3U"):
                        raise ValueError("Invalid HLS manifest")
                    # A bounded read can end early without raising IncompleteRead.
                    length = reply.headers.get("Content-Length")
                    if length is not None and (not length.isdecimal() or int(length) != len(raw)):
                        raise ValueError("Unexpected HLS manifest length")
                    if reply.status == 206:
                        verify_media_range(reply, 0, len(raw) - 1, len(raw))
                    data = rewrite_manifest(raw, final_url, ticket)
                probed = head_probe and reply.status == 206
                ranged = ranges is not None and not hls and reply.status == 206
                if probed:
                    _, total = verify_media_range(reply, None if suffix is not None else offset, offset)
                    if len(reply.read1(1)) != 1:
                        raise OSError("Truncated media probe")
                    if suffix is not None:
                        offset = max(0, total - suffix)
                elif ranged:
                    total = ranges.validate(reply)
                self.send_response(200 if data is not None or ((probed or ranged) and not start) else reply.status)
                etag = reply.headers.get("ETag", "")
                if not hls and re.fullmatch(r'"[^"\r\n]*"', etag):
                    self.send_header("ETag", etag)
                if probed or ranged:
                    end = min(requested_end, total - 1) if requested_end is not None else total - 1
                    self.send_header("Content-Length", str(end - offset + 1))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Type", reply.headers.get("Content-Type", "application/octet-stream"))
                    if start:
                        self.send_header("Content-Range", f"bytes {offset}-{end}/{total}")
                elif data is not None:
                    self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                    self.send_header("Content-Length", str(len(data)))
                else:
                    length = None if getattr(reply, "chunked", False) else reply.headers.get("Content-Length")
                    if self.command == "GET" and (not length or not length.isdecimal()):
                        self.close_connection = True
                        self.send_header("Connection", "close")
                    for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                        value = length if name == "Content-Length" else reply.headers.get(name)
                        if value and (name != "Content-Length" or value.isdecimal()):
                            self.send_header(name, value)
                headers_sent = True
                self.end_headers()
                position = offset if reply.status == 206 else 0

                first = True

                def send_chunk(chunk):
                    nonlocal position, first
                    if first:
                        elapsed_ms = int((time.monotonic() - started) * 1000)
                    self.wfile.write(chunk)
                    if first and not segment:
                        record_playback(ticket, item, file, elapsed_ms)
                    first = False
                    if not segment and not hls and suffix is None:
                        dialogue_tap.observe(ticket, position, chunk)
                    position += len(chunk)

                if data is not None:
                    send_chunk(data)
                elif ranged:
                    ranges.stream(reply, stack, send_chunk)
                elif self.command == "GET":
                    for part in iter(lambda: reply.read1(256 * 1024), b""):
                        send_chunk(part)
                    if getattr(reply, "length", None):
                        self.close_connection = True
        except cloud.SessionExpired:
            if headers_sent:
                self.close_connection = True
            else:
                self.send_error(401)
        except HTTPError as error:
            if headers_sent:
                error.close()
                self.close_connection = True
                return
            code, upstream_headers = error.code, error.headers or {}
            error.close()
            self.send_response(code if code in (401, 404, 410, 416, 429) else 502)
            if code == 416 and upstream_headers.get("Content-Range"):
                self.send_header("Content-Range", upstream_headers["Content-Range"])
            if code == 429 and re.fullmatch(r"[0-9]+", upstream_headers.get("Retry-After", "")):
                self.send_header("Retry-After", upstream_headers["Retry-After"])
            self.send_header("Content-Length", "0")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, CancelledError):
            self.close_connection = True
        except (OSError, HTTPException, KeyError, ValueError, RuntimeError):
            if headers_sent:
                self.close_connection = True
            else:
                self.send_error(502)
