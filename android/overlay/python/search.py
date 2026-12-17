"""Resolve PanSou results to real video files; never transfer during search."""
from collections import Counter, OrderedDict, deque
import concurrent.futures
from email.utils import parsedate_to_datetime
from email.message import Message
import io
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import unicodedata
from queue import SimpleQueue
import candidate_names
import episodes
import matching

ENGINE = None
NETWORK = None

VIDEO = re.compile(r"\.(mkv|mp4|m4v|ts|m2ts|avi|mov|webm)$", re.I)
HOSTS = {"quark": {"pan.quark.cn"}, "aliyun": {"aliyundrive.com", "www.aliyundrive.com", "www.alipan.com", "alipan.com"}}
# Ali can throttle bursts of share lookups across simultaneous searches.
SHARE_POOLS = {
    "quark": concurrent.futures.ThreadPoolExecutor(max_workers=12),
    "aliyun": concurrent.futures.ThreadPoolExecutor(max_workers=4),
}
SHARE_CACHE = OrderedDict()
SHARE_CACHE_LOCK = threading.Lock()
PAGE_CACHE = OrderedDict()
PAGE_CACHE_LOCK = threading.Lock()
SEARCH_CACHE = OrderedDict()
SEARCH_CACHE_LOCK = threading.Lock()
INDEX_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=4)
INDEX_LOCK = threading.Lock()
INDEX_TASKS = {}
SHARE_TIMEOUT = 18
QUERY_TIMEOUT = 26
INDEX_POLL_INTERVAL = 1
PREVIEW_DELAY = 1.8
ALI_SHARE_REQUEST_LOCK = threading.Lock()
ALI_SHARE_NEXT_REQUEST = 0
ALI_SHARE_REQUEST_INTERVAL = .5


CONTEXT = threading.local()
TOKEN_CACHE = OrderedDict()
QUARK_LOCK = threading.Lock()
QUARK_LIMIT = 12
QUARK_LAST_CHANGE = 0
QUARK_TIMEOUTS = deque()


class SearchStats:
    def __init__(self):
        self.start = time.monotonic()
        self.timing = {}
        self.index = Counter()
        self.sources = {}
        self.scan = {p: Counter() for p in HOSTS}
        self.funnel = Counter(rejected_hard=0, rejected_soft=0, rejected_year=0, rejected_year_adjacent=0,
                              rejected_season=0, rejected_season_ambiguous=0,
                              grey_evaluated=0, grey_accepted=0, grey_rejected=0, grey_errors=0)
        self.rejected_large = Counter()
        self.known = Counter()

    def count_video(self, reason, large, count=1):
        self.funnel["raw_videos"] += count
        self.funnel["matched" if reason == "ok" else "rejected_" + reason] += count
        if reason != "ok":
            self.funnel["rejected_soft" if reason in matching.REVIEWABLE else "rejected_hard"] += count
            if large:
                self.rejected_large[reason] += count

    def mark(self, name):
        self.timing.setdefault(name, int((time.monotonic() - self.start) * 1000))

    def report(self):
        self.mark("total")
        return json.dumps(dict(timing_ms=self.timing, index=self.index, sources=self.sources,
                               scan=self.scan, funnel={**self.funnel, "rejected_large": self.rejected_large},
                               known_shares=self.known))


def large_video(size, season):
    return int(size or 0) > (500 if season is None else 100) * 1024**2


def quark_concurrency(error=None):
    global QUARK_LIMIT, QUARK_LAST_CHANGE
    now = time.monotonic()
    with QUARK_LOCK:
        while QUARK_TIMEOUTS and QUARK_TIMEOUTS[0] < now - 30:
            QUARK_TIMEOUTS.popleft()
        if isinstance(error, TimeoutError):
            QUARK_TIMEOUTS.append(now)
        if getattr(error, "code", 0) == 429 or len(QUARK_TIMEOUTS) >= 3:
            QUARK_LIMIT = 8 if QUARK_LIMIT == 12 else 6
            QUARK_TIMEOUTS.clear()
            QUARK_LAST_CHANGE = now
        elif error is not None:
            QUARK_LAST_CHANGE = now
        elif QUARK_LIMIT < 12 and now - QUARK_LAST_CHANGE >= 60:
            QUARK_LIMIT = 8 if QUARK_LIMIT == 6 else 12
            QUARK_LAST_CHANGE = now
        return QUARK_LIMIT


class ShareUnavailable(RuntimeError):
    pass


class IncompleteListing(RuntimeError):
    def __init__(self, files):
        super().__init__("分享目录尚未完整读取")
        self.files = files


def check_cancelled(cancelled):
    if cancelled is not None and cancelled():
        raise concurrent.futures.CancelledError()


def await_result(task, deadline, cancelled=None):
    while True:
        check_cancelled(cancelled)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        try:
            return task.result(timeout=min(.1, remaining))
        except TimeoutError:
            if task.done():
                raise


def listing_page(key, fetch):
    with PAGE_CACHE_LOCK:
        cached = PAGE_CACHE.get(key)
        if cached and cached[0] > time.monotonic():
            PAGE_CACHE.move_to_end(key)
            return cached[1]
    result = quark_response(fetch(), listing=True) if key[0] == "quark" else fetch()
    items = result["data"]["list"] if key[0] == "quark" else result["items"]
    if not isinstance(items, list):
        raise ValueError("Invalid share listing")
    # Cache successful pages, never a failed or truncated traversal as a complete listing.
    with PAGE_CACHE_LOCK:
        PAGE_CACHE[key] = (time.monotonic() + 120, result)
        PAGE_CACHE.move_to_end(key)
        if len(PAGE_CACHE) > 512:
            PAGE_CACHE.popitem(last=False)
    return result


def quality_hint(name):
    return matching.stream_quality({"name": name, **technical({"name": name})})


def configure_network(bridge):
    global NETWORK
    NETWORK = bridge.searchRequest if bridge is not None else None


def request(url, data=None, headers=None, timeout=12, raw=False):
    headers = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json", **(headers or {})}
    if NETWORK is not None:
        try:
            args = (url, None if data is None else json.dumps(data), json.dumps(headers), int(timeout * 1000))
            observer = getattr(CONTEXT, "observer", None)
            reply = json.loads(str(NETWORK(*args, observer) if observer is not None else NETWORK(*args)))
        except Exception as error:
            raise OSError("Search request failed") from error
        if reply.get("timeout"):
            raise TimeoutError("Search request timed out")
        if not 200 <= reply["status"] < 300:
            response_headers = Message()
            for name, value in reply["headers"].items():
                response_headers[name] = value
            raise urllib.error.HTTPError(url, reply["status"], "Search request failed", response_headers,
                                         io.BytesIO(reply["body"].encode()))
        return reply["body"] if raw else json.loads(reply["body"])
    body = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(url, body, headers)
    if "Authorization" in headers or "X-Share-Token" in headers:
        req.remove_header("Authorization")
        req.remove_header("X-share-token")
        for name in ("Authorization", "X-Share-Token"):
            if name in headers:
                req.add_unredirected_header(name, headers[name])
    with urllib.request.urlopen(req, timeout=timeout) as response:
        if raw:
            return response.read(2 * 1024 * 1024 + 1).decode("utf-8")
        return json.load(response)


def ali_share_request(url, data, headers, deadline, cancelled=None):
    global ALI_SHARE_NEXT_REQUEST
    for attempt in range(2):
        # Claim only a ready slot. Cancelled waiters never reserve future starts.
        while True:
            check_cancelled(cancelled)
            with ALI_SHARE_REQUEST_LOCK:
                now = time.monotonic()
                if max(now, ALI_SHARE_NEXT_REQUEST) >= deadline:
                    raise TimeoutError("Ali share lookup timed out")
                delay = ALI_SHARE_NEXT_REQUEST - now
                if delay <= 0:
                    ALI_SHARE_NEXT_REQUEST = now + ALI_SHARE_REQUEST_INTERVAL
                    break
            time.sleep(min(.05, delay))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Ali share lookup timed out")
        try:
            return request(url, data, headers, timeout=min(12, remaining))
        except urllib.error.HTTPError as error:
            if error.code != 429:
                raise
            after = error.headers.get("Retry-After", "") if error.headers else ""
            try:
                delay = int(after) if after.isdecimal() else parsedate_to_datetime(after).timestamp() - time.time()
            except (ValueError, OverflowError):
                delay = 1
            delay = max(1, delay)
            with ALI_SHARE_REQUEST_LOCK:
                ALI_SHARE_NEXT_REQUEST = max(ALI_SHARE_NEXT_REQUEST, time.monotonic() + delay)
            # shortcut: leave longer cooldowns to the next search to keep the current request responsive.
            if attempt or delay > 3 or time.monotonic() + delay >= deadline:
                raise
            error.close()


def parse_share(provider, share):
    parsed = urllib.parse.urlsplit(share["url"])
    match = re.fullmatch(r"/s/([A-Za-z0-9]+)(?:/folder/([A-Za-z0-9_-]+))?/?", parsed.path)
    if (parsed.scheme not in ("https", "http") or parsed.hostname not in HOSTS[provider]
            or parsed.port not in (None, 443 if parsed.scheme == "https" else 80)
            or parsed.username is not None or not match):
        raise ValueError("Invalid share URL")
    password = share.get("password") or next((v for k, v in urllib.parse.parse_qsl(parsed.query)
        if k in ("pwd", "passcode") and re.fullmatch("[a-zA-Z0-9]{4,8}", v)), "")
    return match[1], match[2], password


def share_id(provider, url):
    return parse_share(provider, {"url": url})[0]


class MissingFolder(ValueError):
    pass


def quark_response(result, listing=False):
    if result.get("code") not in (None, 0, "0"):
        message = str(result.get("message") or result.get("msg") or "")
        if not re.search(r"密码|提取码|token|登录|凭证", message, re.I) and re.search(r"失效|不存在|删除|违规|取消|已过期", message):
            if listing and not re.search(r"分享|链接", message):
                raise MissingFolder()
            raise ShareUnavailable()
        raise ValueError("Quark share unavailable")
    return result


def technical(item):
    name = item.get("file_name", item.get("name", ""))
    height = int(item.get("video_height") or 0)
    width = int(item.get("video_width") or 0)
    if height > 0 or width > 0:
        if height >= 2000 or width >= 3800:
            resolution = "4K"
        elif height >= 1000 or width >= 1900:
            resolution = "1080p"
        elif height >= 700 or width >= 1200:
            resolution = "720p"
        else:
            resolution = f"{height}p" if height else "画质未标注"
    elif re.search(r"2160|(?<![A-Za-z0-9])(?:4k|uhd)(?![A-Za-z0-9])", name, re.I):
        resolution = "4K"
    elif "1080" in name:
        resolution = "1080p"
    elif "720" in name:
        resolution = "720p"
    else:
        resolution = "画质未标注"
    tags = [resolution]
    hdr = bool(re.search(r"(?<![A-Za-z0-9])HDR(?:10(?:\+|plus|p)?)?(?![A-Za-z0-9])", name, re.I))
    dv = bool(re.search(r"(?<![A-Za-z0-9])(?:Dolby[ ._-]?Vision|DV)(?![A-Za-z0-9])", name, re.I))
    if hdr:
        tags.append("HDR（文件名标注）")
    if dv:
        tags.append("杜比视界（文件名标注）")
    audio_names = {
        "DTSHDMA": "DTS-HD MA", "DTSHDMASTERAUDIO": "DTS-HD MA",
        "DTSHDHRA": "DTS-HD HRA", "DTSHD": "DTS-HD",
        "DTSX": "DTS:X", "DTS": "DTS", "TRUEHD": "TrueHD",
        "EAC3": "E-AC-3", "DDP": "E-AC-3", "DD+": "E-AC-3",
        "AC3": "AC-3", "DD": "AC-3", "AAC": "AAC", "HEAAC": "HE-AAC",
        "FLAC": "FLAC", "LPCM": "LPCM", "PCM": "PCM", "ALAC": "ALAC",
        "OPUS": "Opus", "MP3": "MP3", "ATMOS": "Atmos",
    }
    audio_pattern = (
        r"(?<![A-Za-z0-9])(?:DTS[ ._-]?HD[ ._-]?(?:MA|Master[ ._-]?Audio|HRA)|DTS[ .:_-]?X|DTS[ ._-]?HD|DTS|"
        r"True[ ._-]?HD|E[ ._-]?AC[ ._-]?3|DDP|DD\+|AC[ ._-]?3|DD|HE[ ._-]?AAC|AAC|"
        r"FLAC|LPCM|PCM|ALAC|OPUS|MP3|ATMOS)(?=$|[^A-Za-z])"
    )
    audio = list(dict.fromkeys(audio_names[re.sub(r"[ .:_-]", "", match[0]).upper()]
                               for match in re.finditer(audio_pattern, name, re.I)))
    channels = list(dict.fromkeys(match[0].replace("_", ".").replace("-", ".").replace(" ", ".")
                                  for match in re.finditer(r"(?<!(?:19|20)\d{2}[ ._-])(?<!\d)[1-9][ ._-][01](?:[ ._-][2-6])?(?![\dA-Za-z])", name)))
    if not channels:
        channels = [f"{match[1]}ch" for match in re.finditer(r"(?<!\d)([1-9]|1[0-6])[ ._-]?(?:ch(?:annels)?|声道)(?![A-Za-z0-9])", name, re.I)]
    audio_details = " / ".join(codec for codec in audio if codec != "Atmos")
    if "Atmos" in audio:
        audio_details = " ".join(filter(None, [audio_details, "Atmos"]))
    if channels:
        audio_details = " ".join(filter(None, [audio_details, " / ".join(channels)]))
    if audio_details:
        tags.append(f"{audio_details}（文件名标注）")
    return {"resolution": resolution, "hdr": hdr or dv, "label": " · ".join(tags), "size": int(item.get("size") or 0)}


SUBTITLE = re.compile(r"\.(srt|vtt|ass|ssa|ttml)$", re.I)
SUB_DIR = re.compile(r"(?:subs?|subtitles?|字幕|外挂字幕|外掛字幕|中文字幕)", re.I)
SUB_SUFFIX = re.compile(r"[ ._\-\[\(【]+(?:zh(?:[-_.](?:cn|tw|hans|hant))?|chi|chs|cht|zho|eng?|english|jpn?|ja|fr|de|es|kor?|简体(?:中文)?|繁体(?:中文)?|简中|繁中|中英(?:双语)?|双语|中文|英文|sdh|forced|default)[\]\)】]*$", re.I)
EPISODE_ID = re.compile(r"(?<![a-z0-9])s(\d{1,2})[ ._-]*e(\d{1,3})(?![a-z0-9]|-\d)", re.I)


def with_subtitles(videos, subtitles, complete=False, shared_root=False):
    """Associate files only within a video's own directory or its subtitle subdirectory."""
    if not subtitles:
        return list(videos)
    def stem(row):
        return unicodedata.normalize("NFKC", row["name"]).casefold().rsplit(".", 1)[0]
    def episode_key(folder, name):
        ep = EPISODE_ID.search(name)
        return (folder, matching.normalized(name[:ep.start()]), int(ep[1]), int(ep[2])) if ep else None

    by_name, by_episode, single_video = {}, {}, {}
    for video in videos:
        folder, name = tuple(video["folders"]), stem(video)
        by_name[folder, name] = video["file_id"]
        single_video[folder] = None if folder in single_video else video["file_id"]
        key = episode_key(folder, name)
        if key:
            by_episode[key] = None if key in by_episode else video["file_id"]
    attached = {}
    for sub in subtitles:
        folder, name = tuple(sub["folders"]), stem(sub)
        while (plain := SUB_SUFFIX.sub("", name)) != name:
            name = plain
        name = VIDEO.sub("", name)
        parent = folder[:-1] if folder and SUB_DIR.fullmatch(folder[-1]) else folder
        video_id = by_name.get((parent, name)) or by_episode.get(episode_key(parent, name))
        if complete and (parent or not shared_root) and not video_id and SUB_SUFFIX.fullmatch("." + name):
            video_id = single_video.get(parent)
        if not video_id and len(folder) >= 2 and SUB_DIR.fullmatch(folder[-2]) and SUB_SUFFIX.fullmatch("." + name):
            video_id = by_name.get((folder[:-2], folder[-1].casefold()))
        if video_id:
            attached.setdefault(video_id, []).append(sub)
    return [{**v, "subtitles": attached[v["file_id"]]} if v["file_id"] in attached else v for v in videos]


SKIP_DIR = re.compile(r"extras?|ost|soundtrack|music|artbook|scans?|海报|剧照|原声|幕后|广告|说明", re.I)
GENERIC_DIR = re.compile(r"bdmv|stream|正片|电影|高码|(?:第?\d+)?季", re.I)


def directory_score(folders, titles, year, season):
    name = candidate_names.folder_context(folders[-1], season) if folders else ""
    exact = any(matching.normalized(t) in matching.normalized(name) for t in titles)
    dated = matching.years(name, titles)
    exact = exact and (not year or not dated or year in dated)
    known = episodes.seasons(name)
    target = season is not None and known == {season}
    generic = bool(known or GENERIC_DIR.fullmatch(name)
                   or not matching.normalized(matching._TECH.sub("", name)))
    tier = 3 if exact and target else 2 if exact or target else 1 if generic else 0
    return tier, target, exact, -len(folders), quality_hint(name)


def files(provider, share, ali_access="", deadline=None, season=None, max_videos=200, cancelled=None, on_files=None,
          titles=(), year="", initial_folder=None, target_parent=None):
    check_cancelled(cancelled)
    sid, folder, password = parse_share(provider, share)
    deadline = deadline or time.monotonic() + SHARE_TIMEOUT
    headers = {"Referer": "https://pan.quark.cn/" if provider == "quark" else "https://www.alipan.com/"}
    token_key = (provider, sid, password, share.get("generation", 0))
    with SHARE_CACHE_LOCK:
        expires, token = TOKEN_CACHE.get(token_key, (0, None))
    if expires <= time.monotonic():
        token = None
    if provider == "quark":
        base = "https://drive.quark.cn/1/clouddrive/"
        if not token:
            token = quark_response(request(base + "share/sharepage/token?pr=ucpro&fr=pc",
                {"pwd_id": sid, "passcode": password}, headers, timeout=max(.1, min(12, deadline - time.monotonic()))))["data"]["stoken"]
    else:
        base = "https://api.alipan.com/"
        headers["X-Canary"] = "client=web,app=share,version=v2.3.1"
        if not token:
            token = ali_share_request(base + "v2/share_link/get_share_token",
                {"share_id": sid, "share_pwd": password}, headers, deadline, cancelled)["share_token"]
        headers["X-Share-Token"] = token
        if ali_access:
            headers["Authorization"] = "Bearer " + ali_access
    with SHARE_CACHE_LOCK:
        if expires <= time.monotonic():
            TOKEN_CACHE[token_key] = (time.monotonic() + 900, token)
        if len(TOKEN_CACHE) > 512:
            TOKEN_CACHE.popitem(last=False)
    root = "0" if provider == "quark" else "root"
    direct = target_parent or initial_folder or folder
    queue = [(direct or root, share.get("folders", []) if target_parent else [])]
    deferred = deque()
    seen, videos, subtitles = set(), [], []
    truncated = False
    budget = 30 if direct or not titles else 16
    video_count = 0
    # An alias can arrive after this listing. A number shared by the Chinese
    # and English titles (e.g. 2001) must survive until the full title check.
    title_years = {y for t in titles for y in matching.years(t, ()) if y != year} if year else set()
    while (queue or deferred) and len(seen) < budget and len(videos) < max_videos and time.monotonic() < deadline:
        if not queue:
            queue.append(deferred.popleft())
        queue.sort(key=lambda row: directory_score(row[1], titles, year, season), reverse=True)
        parent, folders = queue.pop(0)
        if parent in seen:
            continue
        if len(folders) > 5 and parent != direct:
            truncated = True
            continue
        seen.add(parent)
        share["dirs"] = share.get("dirs", 0) + 1
        children = []
        page, marker, more = 1, "", True
        while time.monotonic() < deadline:
            check_cancelled(cancelled)
            try:
                page_key = (provider, sid, password, bool(ali_access), share.get("generation", 0), parent, page, marker)
                if provider == "quark":
                    query = urllib.parse.urlencode({"pr": "ucpro", "fr": "pc", "pwd_id": sid, "stoken": token, "pdir_fid": parent, "force": 0, "_page": page, "_size": 200, "_sort": "file_type:asc,file_name:asc"})
                    response = listing_page(page_key, lambda: request(base + "share/sharepage/detail?" + query, headers=headers, timeout=max(.1, min(12, deadline - time.monotonic()))))
                    items = response["data"]["list"]
                    more = page * 200 < response.get("metadata", {}).get("_total", 0)
                    page += 1
                else:
                    response = listing_page(page_key, lambda: ali_share_request(base + "adrive/v3/file/list", {"share_id": sid, "parent_file_id": parent, "limit": 200, "order_by": "name", "order_direction": "ASC", "marker": marker}, headers, deadline, cancelled))
                    items = response["items"]
                    marker = response.get("next_marker", "")
                    more = bool(marker)
            except (OSError, KeyError, ValueError, RuntimeError) as error:
                if parent == direct and direct != root and (isinstance(error, MissingFolder) or getattr(error, "code", 0) == 404):
                    queue.append((root, []))
                    more = False
                    break
                if isinstance(error, ShareUnavailable):
                    raise
                if videos:
                    raise IncompleteListing(with_subtitles(videos, subtitles)) from error
                raise
            for item in items:
                fid = item.get("fid", item.get("file_id"))
                name = item.get("file_name", item.get("name", ""))
                if item.get("dir") or item.get("type") == "folder":
                    subject = candidate_names.folder_context(name, season)
                    if season is not None and season > 0 and re.search(r"剧场版|电影版", subject):
                        continue
                    known = episodes.seasons(subject)
                    if season is not None and known and season not in known:
                        continue
                    if matching.normalized(subject) not in matching._known_titles(tuple(titles)):
                        if SKIP_DIR.fullmatch(subject) or matching.is_extra(subject, titles) or episodes.is_bonus(subject, titles):
                            continue
                        if season != 0 and matching._outside_title_matches(matching.SPECIAL, subject, titles):
                            continue
                    children.append((fid, folders + [name]))
                elif fid and SUBTITLE.search(name) and 0 < int(item.get("size") or 0) <= 4 * 1024**2 and not re.search(r"[/\\]", name):
                    subtitles.append({"provider": provider, "share_id": sid, "password": password, "parent_id": parent,
                                      "file_id": fid, "name": name, "size": int(item["size"]), "folders": folders})
                elif fid and VIDEO.search(name) and int(item.get("size") or 0) > 5 * 1024**2:
                    video_count += 1
                    reject = None
                    if season is not None:
                        known = episodes.seasons(name)
                        if known and season not in known:
                            reject = "season"
                    elif year:
                        dated = matching.years(candidate_names.context(name, season), titles)
                        if matching.year_rejection(year, dated - title_years) == "year":
                            reject = "year"
                    if reject:
                        # Merge the worker's counters once, alongside its directory count.
                        large = large_video(item.get("size"), season)
                        share.setdefault("rejected", Counter())[reject, large] += 1
                        continue
                    if len(videos) >= max_videos:
                        raise IncompleteListing(with_subtitles(videos, subtitles))
                    videos.append({"provider": provider, "share_id": sid, "password": password, "file_id": fid, "file_token": item.get("share_fid_token", ""), "parent_id": parent, "name": name, "folders": folders, "share_note": share.get("note", ""), **technical(item)})
            if len(videos) >= max_videos and more:
                raise IncompleteListing(with_subtitles(videos, subtitles))
            if on_files and videos:
                check_cancelled(cancelled)
                on_files(with_subtitles(videos, subtitles))
            if not more:
                break
        if more:
            raise IncompleteListing(with_subtitles(videos, subtitles))
        if parent == direct and parent != root and not children and not videos:
            queue.append((root, []))
        ranked = [(directory_score(path, titles, year, season), fid, path) for fid, path in children]
        has_target = any(score[2] and matching.classify_name(candidate_names.folder_context(path[-1], season), titles,
                                                              year, is_series=season is not None) == matching.MATCH
                         for score, _, path in ranked)
        if has_target:
            budget = 30
        unrelated = sum(score[0] == 0 and not SUB_DIR.fullmatch(path[-1]) for score, _, path in ranked)
        prune = (has_target and unrelated > 4
                 and any(re.search("[A-Za-z]", t) and not re.search(r"[\u3400-\u9fff]", t) for t in titles))
        for score, fid, path in ranked:
            if SUB_DIR.fullmatch(path[-1]):
                if not any(v["folders"] == folders for v in videos) and not directory_score(folders, titles, year, season)[2]:
                    continue
            elif has_target and score[0] == 0:
                if not prune:
                    deferred.append((fid, path))
                continue
            queue.append((fid, path))
    if queue or truncated or time.monotonic() >= deadline:
        raise IncompleteListing(with_subtitles(videos, subtitles))
    for row in videos:
        row["video_count"] = video_count
    return with_subtitles(videos, subtitles, complete=True)


def cached_files(provider, share, ali_access, season, max_videos, query_deadline, cancelled=None, on_files=None):
    check_cancelled(cancelled)
    sid, folder, password = parse_share(provider, share)
    titles, year = share.get("titles", ()), share.get("year", "")
    scope = share.get("generation", 0)
    parent = share.get("parent_id")
    key = (provider, sid, password, scope, bool(ali_access), season, share.get("work"), year, parent or folder)
    dead_key = (provider, sid, "dead", scope)
    with SHARE_CACHE_LOCK:
        if SHARE_CACHE.get(dead_key, (0,))[0] > time.monotonic():
            share["dead"] = True
            return []
        cached = SHARE_CACHE.get(key)
        if cached and cached[0] > time.monotonic():
            SHARE_CACHE.move_to_end(key)
            share["cached"] = True
            return [{**item, "share_note": share.get("note", "")} for item in cached[1]]
        SHARE_CACHE.pop(key, None)
    now = time.monotonic()
    if now >= query_deadline:
        raise TimeoutError("分享查询已超时")
    budget = SHARE_TIMEOUT if share.get("tier") or share.get("exact") else 12
    deadline = min(now + budget, query_deadline)
    try:
        items = files(provider, share, ali_access, deadline=deadline, season=season, max_videos=max_videos,
                      cancelled=cancelled, on_files=on_files, titles=titles, year=year, target_parent=parent)
    except (ShareUnavailable, urllib.error.HTTPError, KeyError, ValueError) as error:
        with SHARE_CACHE_LOCK:
            TOKEN_CACHE.pop((provider, sid, password, scope), None)
        dead = isinstance(error, ShareUnavailable)
        if isinstance(error, urllib.error.HTTPError) and error.code in (400, 404, 410):
            body = error.read(4096)
            error.close()
            try:
                data = json.loads(body)
                if provider == "aliyun":
                    dead = data.get("code") in {"ShareLink.Cancelled", "ShareLink.Expired",
                                                 "NotFound.ShareLink", "ShareLink.Forbidden"}
                else:
                    quark_response(data, listing="/token?" not in error.url)
            except ShareUnavailable:
                dead = True
            except (ValueError, AttributeError):
                pass
            if not dead and provider == "quark" and error.code == 404 and "/token?" in error.url:
                dead = True
            if not dead:
                raise urllib.error.HTTPError(error.url, error.code, error.msg, error.headers, io.BytesIO(body)) from error
        if not dead:
            raise
        share["dead"] = True
        items = []
    if share.get("dead") or (0 < len(items) <= 512 and time.monotonic() < deadline):
        with SHARE_CACHE_LOCK:
            if share.get("dead"):
                SHARE_CACHE[dead_key] = (time.monotonic() + 600, [])
            else:
                SHARE_CACHE[key] = (time.monotonic() + 900, items)
            if len(SHARE_CACHE) > 128:
                SHARE_CACHE.popitem(last=False)
    return items


def index_task(title, prefetch=False, snapshot=False):
    key = (title, snapshot)
    with INDEX_LOCK:
        if key in INDEX_TASKS:
            return INDEX_TASKS[key]
        if prefetch and INDEX_TASKS:
            return None
        query = ENGINE.pansouSnapshot if snapshot else ENGINE.pansou
        task = INDEX_POOL.submit(lambda: json.loads(str(query(title))))
        INDEX_TASKS[key] = task

    def forget(_):
        with INDEX_LOCK:
            INDEX_TASKS.pop(key, None)

    task.add_done_callback(forget)
    return task


def search(titles, access_task, season, max_videos, on_provider=None, alias_task=None, cancelled=None,
           providers=None, preview_at=None, *, known=None, year="", work=None, generation=0, stats=None,
           on_alias=None, accepts=None, observer=None, preferred=None, episode=None, on_complete=None):
    check_cancelled(cancelled)
    stats = stats or SearchStats()
    providers = tuple(HOSTS if providers is None else providers)
    started = time.monotonic()
    preview_at = started + PREVIEW_DELAY if preview_at is None else preview_at
    deadline = started + QUERY_TIMEOUT
    aliases = set(alias_task if isinstance(alias_task, (list, tuple)) else [alias_task] if alias_task else [])
    titles = tuple(titles)
    main = titles[0]
    simple = matching.canonical_text(main)
    keywords = [main]
    if simple != unicodedata.normalize("NFKC", main):
        keywords.append(simple)
    if subtitle := re.fullmatch(r"[A-Za-z0-9]{1,4}:\s*([\u3400-\u9fff]{3,})", simple):
        keywords.append(subtitle[1])
    elif re.search(r"[:·]", simple):
        keywords.append(re.sub(r"\s*[:·]\s*", " ", simple))
    if not work and not aliases:
        keywords.extend(titles[1:])
    keywords = tuple(dict.fromkeys(keywords))
    bucket = int(time.time() // 300)

    def cache_key(provider):
        return (provider, work or main, generation, bool(access_task.result()) if provider == "aliyun" else False,
                season, year, max_videos, bucket)

    found, errors, positions = [], [], {}
    reused, announced = set(), set()
    snapshots = {}
    for provider in providers:
        if provider == "aliyun" and not access_task.done():
            continue
        with SEARCH_CACHE_LOCK:
            cached = SEARCH_CACHE.get(cache_key(provider))
            if cached and cached[0] > time.monotonic():
                SEARCH_CACHE.move_to_end(cache_key(provider))
            else:
                cached = None
        if cached:
            stats.mark(provider + "_done")
            stats.scan[provider]["cache_hit"] += 1
            reused.add(provider)
            found.extend(cached[1])
            if on_provider:
                on_provider(provider, cached[1])
            if on_complete:
                on_complete(provider)
    needed = set(providers) - reused
    positions.update(((v["provider"], v["share_id"], v["file_id"]), i) for i, v in enumerate(found))
    indexes = {index_task(keyword): keyword for keyword in keywords} if needed else {}
    stats.index["queries"] = len(indexes)
    polls, tasks, shares = {}, {}, {}
    queues = {p: [] for p in providers}
    published, dirty, auxiliary = set(), set(), set()
    updates = SimpleQueue()
    indexed = bool(reused)
    next_update = preview_at
    stopped = threading.Event()
    def abort():
        return stopped.is_set() or (cancelled and cancelled())

    def lookup(provider, share):
        CONTEXT.observer = observer
        try:
            access = await_result(access_task, deadline, abort) if provider == "aliyun" else ""
            return cached_files(provider, share, access, season, max_videos, deadline, abort,
                                lambda rows: updates.put((provider, share, rows)))
        finally:
            CONTEXT.observer = None

    def add_items(provider, share, items):
        nonlocal next_update
        for item in items:
            key = (item["provider"], item["share_id"], item["file_id"])
            if share.get("notes") and "name" in item:
                notes = tuple(share["notes"])
                best = max(notes, key=lambda n: (any(matching.normalized(t) in matching.normalized(n)
                                                      for t in titles), year in n, len(n)))
                item = {**item, "share_notes": notes, "share_note": best}
            if share.get("tier"):
                item = {**item, "tier": share["tier"]}
            if key not in positions:
                positions[key] = len(found)
                found.append(item)
            elif item != found[positions[key]]:
                found[positions[key]] = item
            else:
                continue
            dirty.add(provider)
            if (preferred and matching.identifier(item) == preferred) or (
                    share.get("tier") == 1 and item.get("resolution") in ("4K", "1080p")) or share.get("cached"):
                next_update = 0

    def enqueue(provider, share, keyword):
        try:
            sid, folder, password = parse_share(provider, share)
        except (ValueError, KeyError, TypeError):
            stats.index["invalid_urls"] += 1
            return
        key = (provider, sid, password)
        note = share.get("note") or ""
        notes = list(dict.fromkeys(n for n in (note, *(share.get("notes") or [])) if isinstance(n, str) and n))
        if key in shares:
            current = shares[key]
            extra = [n for n in notes if n not in current["notes"]]
            if extra:
                current["notes"].extend(extra)
                add_items(provider, current, [x for x in found if x["provider"] == provider and x["share_id"] == sid])
            return
        stats.index[provider + "_unique"] += 1
        shares[key] = share
        share.update(notes=notes, year=year, work=work, generation=generation,
                     exact=bool(re.search(re.escape(keyword) + r"(?:$|[\s（(]|国语版|全集)", note, re.I)))
        queues[provider].append(share)

    def dispatch():
        for provider in providers:
            queue = queues[provider]
            if not queue:
                continue
            counters = stats.scan[provider]
            limit = 24 if provider == "quark" else 16
            slots = (quark_concurrency() if provider == "quark" else 4) - sum(p == provider for p, _ in tasks.values())
            queue.sort(key=lambda row: (-row.get("tier", 3), row["exact"], quality_hint(row.get("note") or ""),
                                        row.get("datetime") or ""), reverse=True)
            while slots > 0 and queue and counters["queued"] < limit:
                check_cancelled(cancelled)
                share = queue.pop(0)
                share["titles"] = titles
                share["episode"] = episode
                counters["queued"] += 1
                tasks[SHARE_POOLS[provider].submit(lookup, provider, share)] = (provider, share)
                slots -= 1
            if counters["queued"] >= limit:
                counters["skipped"] += len(queue)
                queue.clear()

    for (provider, sid, _), share in (known or {}).items():
        if provider in needed:
            enqueue(provider, share, main)
            stats.known["checked"] += 1
    dispatch()

    def order(item):
        return -item["size"], item["provider"], item["share_id"], item["file_id"] or ""

    def drain_updates():
        while not updates.empty():
            add_items(*updates.get())

    def publish_ready():
        nonlocal next_update
        drain_updates()
        if not on_provider:
            return
        now = time.monotonic()
        indexes_done = not aliases and not indexes and not polls
        pending = {p for p, _ in tasks.values()} | {p for p in queues if queues[p]}
        for provider in providers:
            if provider in reused:
                continue
            ready = indexes_done and provider not in pending
            if ready:
                stats.mark(provider + "_done")
            if (ready or now >= next_update) and (provider in dirty or provider not in published):
                rows = sorted((item for item in found if item["provider"] == provider), key=order)
                if ready or rows:
                    published.add(provider)
                    dirty.discard(provider)
                    on_provider(provider, rows)
            if ready and on_complete and provider not in announced and complete(provider):
                announced.add(provider)
                on_complete(provider)
        if now >= next_update:
            # Throttle improvements only after a genuine match has reached the UI.
            next_update = now + .6 if "first_emit" in stats.timing else preview_at

    def sufficient(provider, count):
        return sum(1 for x in found if x["provider"] == provider and (not accepts or accepts(x))
                   and (count < 5 or x.get("resolution") in ("4K", "1080p"))) >= count

    def complete(provider):
        if any(e["provider"] == "index" for e in errors):
            return False
        counters = stats.scan[provider]
        return counters["done"] >= .8 * counters["queued"] or (
            counters["done"] > 0 and counters["rate_limited"] < counters["queued"] / 2 and sufficient(provider, 5))

    def supplement():
        for task in list(aliases):
            if not task.done():
                continue
            aliases.remove(task)
            try:
                meta = task.result()
            except (OSError, KeyError, ValueError, RuntimeError, StopIteration):
                continue
            apply_alias(meta)
        if (main not in indexes.values() and main not in polls and not tasks and not any(queues.values())) or time.monotonic() - started >= 4:
            for name in titles[1:]:
                if name in keywords or name in auxiliary or not re.search("[a-zA-Z]", name):
                    continue
                if needed and (main.isascii() or any(not sufficient(p, 3) for p in needed)):
                    indexes[index_task(name)] = name
                    auxiliary.add(name)
                    stats.index["auxiliary"] += 1
                    break
        if time.monotonic() - started > 5 or (not needed and time.monotonic() - started > .5):
            aliases.clear()

    def apply_alias(meta):
        nonlocal titles, next_update
        if on_alias:
            names = on_alias(meta)
        else:
            names = [meta["name"]] if meta.get("name") else []
        expanded = tuple(dict.fromkeys((*titles, *names)))
        if titles != expanded:
            titles = expanded
            dirty.update(providers)
            if found and time.monotonic() >= preview_at:
                next_update = 0
        stats.mark("alias")

    try:
        while True:
            check_cancelled(cancelled)
            drain_updates()
            supplement()
            dispatch()
            publish_ready()
            if not (indexes or tasks or polls or aliases):
                break
            now = time.monotonic()
            if now >= deadline:
                break
            for keyword, due in list(polls.items()):
                if due <= now:
                    indexes[index_task(keyword, snapshot=True)] = keyword
                    polls.pop(keyword)
            waiting = [*indexes, *tasks, *aliases]
            timeout = max(0, min(.06, min(polls.values(), default=deadline) - now, deadline - now))
            if not waiting:
                time.sleep(timeout)
                continue
            done, _ = concurrent.futures.wait(waiting, timeout=timeout,
                                              return_when=concurrent.futures.FIRST_COMPLETED)
            for task in done:
                if task in aliases:
                    continue
                if task in indexes:
                    keyword = indexes.pop(task)
                    try:
                        response = task.result()
                        if response.get("error"):
                            raise RuntimeError("片源搜索暂时不可用")
                        groups = response.get("merged_by_type") or {}
                        stats.mark("pansou_first")
                        sources = response.get("sources") or {}
                        for name, count in sources.items():
                            stats.sources[name] = max(stats.sources.get(name, -1), count)
                        snapshots[keyword] = {p: len(groups.get(p) or []) for p in needed}
                        if keyword == main and (response["complete"] or not response["pending"]):
                            stats.mark("pansou_done")
                        if not response["complete"]:
                            if response["pending"]:
                                polls[keyword] = time.monotonic() + INDEX_POLL_INTERVAL
                            elif any(count > 0 for count in sources.values()) and any(groups.values()):
                                stats.index["partial"] += 1
                            elif keyword == main or not work and keyword in keywords:
                                errors.append({"provider": "index", "error": "IncompleteIndex"})
                    except (OSError, ValueError, RuntimeError, KeyError) as error:
                        if keyword == main or not work and keyword in keywords:
                            errors.append({"provider": "index", "error": type(error).__name__})
                        continue
                    indexed = True
                    for provider in needed:
                        rows = groups.get(provider) or []
                        stats.index[provider + "_raw"] = sum(row[provider] for row in snapshots.values())
                        for share in rows:
                            enqueue(provider, dict(share), keyword)
                    continue
                provider, share = tasks.pop(task)
                counters = stats.scan[provider]
                counters["dirs"] += share.get("dirs", 0)
                for (code, large), count in share.get("rejected", {}).items():
                    stats.count_video(code, large, count)
                try:
                    items = task.result()
                    counters["done"] += 1
                    share["scanned"] = not share.get("cached")
                    counters["dead"] += int(bool(share.get("dead")))
                    if share.get("tier"):
                        stats.known["expired"] += int(bool(share.get("dead")))
                        stats.known["hit_files"] += len(items)
                except Exception as error:
                    items = error.files if isinstance(error, IncompleteListing) else []
                    reason = ("incomplete" if isinstance(error, IncompleteListing) else
                              "rate_limited" if getattr(error, "code", 0) == 429 else
                              "timeout" if isinstance(error, TimeoutError) else "failed")
                    counters[reason] += 1
                    if provider == "quark":
                        quark_concurrency(error)
                    errors.append({"provider": provider, "error": type(error).__name__})
                drain_updates()
                add_items(provider, share, items)
        check_cancelled(cancelled)
        publish_ready()
        if main in indexes.values() or main in polls:
            errors.append({"provider": "index", "error": "TimeoutError"})
        for provider, _ in tasks.values():
            stats.scan[provider]["timeout"] += 1
            errors.append({"provider": provider, "error": "TimeoutError"})
    finally:
        stopped.set()
        for task in tasks:
            task.cancel()
    if not indexed and not found and not known:
        raise RuntimeError("片源搜索暂时不可用")
    found.sort(key=order)
    complete_providers = []
    for p in providers:
        if p in reused or complete(p):
            complete_providers.append(p)
        stats.mark(p + "_done")
    for provider in complete_providers:
        if provider in reused:
            continue
        rows = [item for item in found if item["provider"] == provider]
        if provider != "aliyun" or access_task.done():
            with SEARCH_CACHE_LOCK:
                SEARCH_CACHE[cache_key(provider)] = (time.monotonic() + (300 if rows else 2), rows)
                if len(SEARCH_CACHE) > 64:
                    SEARCH_CACHE.popitem(last=False)
    return {"files": found, "errors": errors, "complete": len(complete_providers) == len(providers),
            "complete_providers": complete_providers}
