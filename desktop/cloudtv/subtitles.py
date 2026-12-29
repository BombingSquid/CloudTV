"""Desktop subtitles. Only the native player can register files or set the current media."""
from __future__ import annotations

from array import array
from bisect import bisect_left
from collections import OrderedDict, defaultdict
from concurrent.futures import CancelledError, FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import suppress
from dataclasses import dataclass
from html import unescape
from http.client import HTTPException
import json
import math
from pathlib import Path
import re
import secrets
from statistics import median
import sys
from tempfile import TemporaryDirectory
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import url2pathname

import engine
from imdb_ratings import title_id
from . import subtitle_files as providers


_NAMES = {"pro": "OpenSubtitles PRO", "sv": "SubtitleVideo", "os": "OpenSubtitles"}
_LANGUAGE = {"zh-cn": "简体中文", "chs": "简体中文", "zh-hans": "简体中文", "chinese-simplified": "简体中文",
             "zh-tw": "繁体中文", "zht": "繁体中文", "cht": "繁体中文", "zh-hant": "繁体中文",
             "chinese-traditional": "繁体中文", "chinese-bilingual": "双语", "yue": "粤语",
             "en": "英语", "eng": "英语"}
_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="subtitles")
_NETWORK_ERRORS = (OSError, HTTPException, TypeError, ValueError, LookupError, OverflowError)
_STAMP = re.compile(r"(?:(\d{1,3}):)?(\d{1,2}):(\d{2})[,.](\d{1,3})")
_MARKUP = re.compile(r"<[^<>\n]*>|\{\\[^{}]*\}")
_FORMATS = {".ssa", ".ass", ".srt", ".vtt"}
_DIRECT_STREAM = re.compile(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/tvcloud/([A-Za-z0-9_-]+)/stream")
_SAMPLE_SECONDS = 120


@dataclass(frozen=True, slots=True)
class Cue:
    start: float
    end: float
    text: str


@dataclass(slots=True)
class _Choice:
    source: str
    language: str
    label: str
    url: str
    identity: str


@dataclass(slots=True)
class _Track:
    path: Path
    cues: list[Cue]
    choice: _Choice | None


def _seconds(text):
    m = _STAMP.fullmatch(text.strip())
    if not m or int(m[2]) >= 60 or int(m[3]) >= 60:
        return -1
    return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4].ljust(3, "0")) / 1000


def _parse(raw: bytes, hint: str = "") -> tuple[str, str, list[Cue]]:
    """Keep the original ASS styles for libmpv. Plain text is used only for cue matching."""
    if not raw or len(raw) > providers.LIMIT:
        raise ValueError("请选择非空且不超过 4 MB 的字幕。")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    elif re.search(r"繁|big5|zh-tw|hant|cht", hint, re.I):
        encodings = ("utf-8-sig", "big5", "gb18030")
    else:
        encodings = ("utf-8-sig", "gb18030", "big5")
    for encoding in encodings:
        try:
            text = raw.decode(encoding).replace("\r\n", "\n").replace("\r", "\n").strip()
            break
        except UnicodeError:
            continue
    else:
        raise ValueError("无法识别字幕编码，请另存为 UTF-8 后重试。")
    if "\0" in text or re.match(r"(?:<!doctype|<html)", text, re.I):
        raise ValueError("未能识别有效的字幕文本。")

    cues = []

    def append(start, end, caption):
        a, b = _seconds(start), _seconds(end)
        label = unescape(_MARKUP.sub("", caption)).strip()
        if b > a >= 0 and label:
            if len(cues) >= 20_000:
                raise ValueError("字幕的台词条数过多。")
            cues.append(Cue(a, b, label))

    if re.search(r"(?im)^[ \t]*\[events\][ \t]*$", text):
        suffix = ".ssa" if re.search(r"(?im)^[ \t]*\[v4 styles\]", text) else ".ass"
        for line in text.splitlines():
            if not line.lstrip().lower().startswith("dialogue:"):
                continue
            parts = line.split(",", 9)
            if len(parts) == 10:
                append(parts[1], parts[2], re.sub(r"\\[Nn]", "\n", parts[9]))
    else:
        suffix = ".vtt" if text.startswith("WEBVTT") else ".srt"
        for block in re.split(r"\n[ \t]*\n", text):
            lines = block.strip().splitlines()
            for i, line in enumerate(lines[:2]):
                if "-->" in line:
                    start, end = line.split("-->", 1)
                    append(start, end.strip().partition(" ")[0], "\n".join(lines[i + 1:]))
                    break
    if not cues:
        raise ValueError("未识别到有效台词，请选择 SRT、ASS、SSA 或 VTT 字幕。")
    return suffix, text + "\n", sorted(cues, key=lambda c: c.start)


def _anchors(cues):
    # Same criteria as the web player. Repeated dialogue is not an independent match.
    result = {}
    for i, cue in enumerate(cues):
        words = "".join(c for c in cue.text.casefold() if c.isalnum())
        keys = [words] if len(words) >= 4 else []
        if i + 3 < len(cues):
            gaps = [cues[n + 1].start - cues[n].start for n in range(i, i + 3)]
            if all(.6 < g < 18 for g in gaps):
                keys.append(tuple(round(g * 5) for g in gaps))
        for key in keys:
            result[key] = None if key in result else cue.start
    return result


def _correction(target, reference):
    """Find a single absolute delay. Reject partial matches, competing cuts and drifting rates."""
    if len(target) < 6 or len(reference) < 6:
        return None
    other = _anchors(reference)
    votes, dialogue = defaultdict(dict), {}
    for key, t in _anchors(target).items():
        r = other.get(key)
        if t is None or r is None:
            continue
        delta = r - t
        if isinstance(key, str):
            dialogue[t] = delta
        if abs(delta) <= 120:
            votes[round(2 * delta)][t] = delta
    groups = sorted(votes.values(), key=len, reverse=True)
    if not groups:
        return None
    best = groups[0]
    if len(best) < 6 or (len(groups) > 1 and len(best) < 2 * len(groups[1])):
        return None
    span = target[-1].start - target[0].start
    if (max(best) - min(best) < 35 or min(best) > target[0].start + span / 4
            or max(best) < target[-1].start - span / 4
            or len(best) < .85 * len({k for group in groups for k in group})):
        return None
    delta = median(best.values())
    if sum(abs(d - delta) > .75 for d in dialogue.values()) >= 2:
        return None
    return round(delta, 3)


def _identity(p):
    m = p.get("media")
    if not isinstance(m, dict) or m.get("type") not in ("movie", "series"):
        raise ValueError("缺少影片资料，请从影片详情重新打开。")
    kind = m["type"]
    key = str(m.get("key", ""))
    suffix = ""
    if kind == "series":
        s, e = p.get("season"), p.get("episode")
        if type(s) is not int or type(e) is not int or not (0 <= s <= 999 and 1 <= e <= 9999):
            raise ValueError("请选择正确的季和集。")
        suffix = f":{s}:{e}"
    if not re.fullmatch(r"(?:tmdb:|tt)[0-9]{1,12}", key):
        raise ValueError("缺少可查询的影片编号。")
    if key.startswith("tmdb:"):
        try:
            key = title_id(engine.metadata(engine.META, kind, key, int(time.time() // 1800)))
        except (*_NETWORK_ERRORS, AttributeError):
            raise ValueError("暂时无法查询影片的 IMDb 编号，请稍后重试。") from None
        if not key:
            raise ValueError("此影片尚无对应的 IMDb 编号。")
    return kind, key + suffix


def _fetch_choices(source, kind, ident):
    # Reuse the project's fixed HTTPS catalogue, redirect policy and size cap.
    endpoint = f"{providers.PROVIDERS[source]}/subtitles/{kind}/{quote(ident, safe='')}.json"
    try:
        data = json.loads(providers.fetch(endpoint))
    except HTTPError as exc:
        if exc.code == 404:
            return []
        raise
    if not isinstance(data, dict) or not isinstance(data.get("subtitles"), list):
        raise ValueError("字幕来源返回了错误的格式。")
    items = []
    for row in data["subtitles"]:
        if not isinstance(row, dict):
            continue
        lang = str(row.get("lang_code") or row.get("lang") or "").lower()
        if lang not in ("eng", "en") and not re.match(r"^(?:zh|chi|cht|chs|cmn|yue)", lang):
            continue
        try:
            url = providers.original_url(str(row.get("url") or ""))
            if not providers.trusted(url):
                continue
        except ValueError:
            continue
        title = row.get("movieReleaseName") or row.get("subtitleFileName") or row.get("title")
        label = " ".join(str(title or "").split())[:180]
        if not label or "://" in label:
            label = "版本 " + str(len(items) + 1)
        items.append(_Choice(source, _LANGUAGE.get(lang, "中文"), label, url, ident))
    return items


def _download(choice):
    try:
        raw = providers.fetch(choice.url)
    except _NETWORK_ERRORS:
        raise ValueError("该版本下载失败，请稍后重试或改选其他版本。") from None
    # Unlike the browser, libmpv accepts ASS/SSA natively, with no ffmpeg conversion.
    return _parse(raw, choice.language + " " + choice.label)


def _number(p, key, low, high):
    value = p.get(key, 0)
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError("字幕时间超出可调整范围。")
    return float(value)


def _same_release(filename, label):
    def stem(s):
        return "".join(ch for ch in re.sub(r"\.(mkv|mp4|ass|ssa|srt|vtt)$", "", s.lower()) if ch.isalnum())
    release = stem(label)
    return (len(release) >= 12 and release in stem(filename)
            and re.search(r"2160|1080|720|bluray|webdl|webrip|remux", release))


def _waveform_shift(samples: array, cues: list[Cue], check):
    """Windows player's 8 kHz / 50 ms activity match, using bit masks for Pearson correlation."""
    frames = len(samples) // 400
    if frames < 400:
        return None
    energy = []
    for i in range(frames):
        if i % 256 == 0:
            check()
        frame = samples[i * 400:(i + 1) * 400]
        energy.append(math.sqrt(sum(x * x for x in frame) / 400))
    levels = sorted(energy)
    quiet, loud = levels[frames // 5], levels[frames * 9 // 10]
    if loud < 98 or loud <= quiet:
        return None
    threshold = max(49, quiet + (loud - quiet) * .18)
    speech = sum(1 << i for i, e in enumerate(energy) if e > threshold)
    subtitles = lines = 0
    for cue in cues:
        first, end = int(cue.start * 20), min(frames, math.ceil(cue.end * 20))
        if first < end:
            subtitles |= ((1 << (end - first)) - 1) << first
            lines += 1
    if lines < 6 or subtitles.bit_count() < 20:
        return None

    limit = min(6000, frames // 2)
    def score(lag):
        n = frames - abs(lag)
        mask = (1 << n) - 1
        a = (speech >> max(0, lag)) & mask
        b = (subtitles >> max(0, -lag)) & mask
        x, y = a.bit_count(), b.bit_count()
        if min(x, y, n - x, n - y) < .02 * n:
            return 0
        return (n * (a & b).bit_count() - x * y) / math.sqrt(x * y * (n - x) * (n - y))

    matches = []
    for lag in range(-limit, limit + 1):
        if lag % 256 == 0:
            check()
        matches.append((score(lag), lag))
    best, lag = max(matches)
    competitor = max(s for s, l in matches if abs(l - lag) > 20)
    if best < .3 or best - competitor < .045 or abs(lag) == limit:
        return None
    return lag / 20


def _audio_input(url):
    """Only the native player's current file or an active, direct drive proxy."""
    if not url:
        return None
    if match := _DIRECT_STREAM.fullmatch(url):
        ticket = match[1]
        # HLS is normally /stream.m3u8. A CDN can also identify it via MIME type
        # after the URL is minted, in which case the proxy has registered segments.
        with engine.LOCK:
            if (engine.provider_for_playback(url) and ticket in engine.ACTIVE
                    and ticket not in engine.SEGMENTS):
                return url
        return None
    path = Path(url)
    if not path.is_absolute():
        parsed = urlsplit(url)
        if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
            return None
        path = Path(url2pathname(parsed.path))
    return str(path) if path.is_absolute() and path.is_file() else None


def _audio_shift(url, aid, cues, position, check):
    start = max(0, int(position) - _SAMPLE_SECONDS // 2)
    end = start + _SAMPLE_SECONDS
    window = [Cue(max(0, c.start - start), c.end - start, c.text) for c in cues
              if c.start < end and c.end > start]
    if len(window) < 6 or not (source := _audio_input(url)):
        return None
    import mpv

    check()
    # Independent of the subtitle folder, which can be deleted as the app shuts down.
    with TemporaryDirectory(prefix="cloudtv-audio-") as folder:
        output = Path(folder) / "audio.pcm"
        done = threading.Event()
        decoder = mpv.MPV(config=False, load_scripts=False, ytdl=False, vid="no", sid="no", autoload_files=False,
                          audio_display="no", aid=aid or "auto", ao="pcm", ao_pcm_waveheader=False,
                          ao_pcm_file=str(output), audio_format="s16", audio_channels="mono",
                          audio_samplerate=8000, start=str(start), end=str(end), really_quiet=True,
                          cache=False, demuxer_readahead_secs=0, demuxer_max_bytes=1024 * 1024,
                          demuxer_max_back_bytes=0, network_timeout=4, access_references=False)
        try:
            @decoder.event_callback("end-file")
            def finished(_):
                done.set()

            check()
            decoder.play(source)
            deadline = time.monotonic() + 20
            while not done.wait(.05):
                check()
                if time.monotonic() > deadline:
                    return None
        finally:
            decoder.terminate()
        check()
        pcm = array("h")
        with output.open("rb") as f:
            pcm.frombytes(f.read(_SAMPLE_SECONDS * 8000 * 2))
        if sys.byteorder != "little":
            pcm.byteswap()
        return _waveform_shift(pcm, window, check)


class Subtitles:
    def __init__(self, data: Path):
        data.mkdir(parents=True, exist_ok=True)
        self._folder = TemporaryDirectory(prefix="subtitles-", dir=data)
        self._lock = threading.RLock()
        self._url, self._aid = "", None
        self._generation = 0
        self._choices: OrderedDict[str, _Choice] = OrderedDict()
        self._tracks: OrderedDict[str, _Track] = OrderedDict()
        self._undo = {}
        self._closed = False

    def set_media(self, url, aid=None):
        """Called by the native player only. A newly opened episode owns its own tickets."""
        url = str(url)
        with self._lock:
            if self._url != url or self._aid != aid:
                self._generation += 1
            if self._url != url:
                self._undo.clear()
                self._choices.clear()
                while self._tracks:
                    self._remove_oldest()
            self._url, self._aid = url, aid

    def close(self):
        with self._lock:
            self._closed = True
            self.set_media("")
            self._tracks.clear()
            self._choices.clear()
            self._undo.clear()
            self._folder.cleanup()

    def _remove_oldest(self):
        key, old = self._tracks.popitem(last=False)
        self._undo.pop(key, None)
        # On Windows a player may still hold a handle until stop() completes.
        # The private TemporaryDirectory removes any such file at shutdown.
        with suppress(OSError):
            old.path.unlink()

    def _save(self, parsed, label, choice=None):
        suffix, text, cues = parsed
        ticket = secrets.token_urlsafe(18)
        file = Path(self._folder.name) / (ticket + suffix)
        try:
            file.write_text(text, encoding="utf-8", newline="\n")
        except OSError:
            raise ValueError("无法写入字幕临时文件，请检查本机存储空间。") from None
        self._tracks[ticket] = _Track(file, cues, choice)
        while len(self._tracks) > 16:
            self._remove_oldest()
        return {"ticket": ticket, "label": label}

    def register_local(self, path: Path):
        """Only a native file picker can supply this path; it is never an RPC parameter."""
        path = Path(path)
        if not path.is_absolute() or path.suffix.lower() not in _FORMATS or not path.is_file():
            raise ValueError("请选择可读取的 SRT、ASS、SSA 或 VTT 字幕文件。")
        try:
            with path.open("rb") as stream:
                parsed = _parse(stream.read(providers.LIMIT + 1), path.name)
        except OSError:
            raise ValueError("无法读取字幕，请检查文件是否仍可访问。") from None
        with self._lock:
            return self._save(parsed, " ".join(path.name.split()))

    def _track(self, ticket):
        with self._lock:
            track = self._tracks.get(ticket) if isinstance(ticket, str) else None
            if not track or not track.path.is_file():
                raise ValueError("字幕已过期，请重新加载。")
            self._tracks.move_to_end(ticket)
            return track

    def resolve(self, ticket) -> Path:
        return self._track(ticket).path

    def _choice(self, key):
        with self._lock:
            choice = self._choices.get(key) if isinstance(key, str) else None
        if not choice:
            raise ValueError("字幕版本已失效，请重新搜索。")
        return choice

    def _loaded(self, choice):
        with self._lock:
            for ticket, track in self._tracks.items():
                if track.choice == choice and track.path.is_file():
                    return ticket, track
        return None

    def _reference(self, choice):
        loaded = self._loaded(choice)
        return loaded[1].cues if loaded else _download(choice)[2]

    def _search(self, p, check):
        kind, ident = _identity(p)
        check()
        jobs = [_POOL.submit(_fetch_choices, source, kind, ident) for source in _NAMES]
        pending = set(jobs)
        try:
            while pending:
                _, pending = wait(pending, timeout=.1, return_when=FIRST_COMPLETED)
                check()
        finally:
            for future in pending:
                future.cancel()
        failed = 0
        choices = {}
        for job in jobs:
            try:
                for row in job.result():
                    choices.setdefault(row.url, row)
            except _NETWORK_ERRORS:
                failed += 1
        if failed == len(jobs):
            raise ValueError("字幕来源暂时无法连接，请稍后重试。")
        ordered = sorted(choices.values(), key=lambda row: row.language == "英语")
        items = []
        with self._lock:
            check()
            for row in ordered[:80]:
                key = secrets.token_urlsafe(18)
                self._choices[key] = row
                items.append({"id": key, "label": row.label, "provider": _NAMES[row.source], "language": row.language})
            while len(self._choices) > 320:
                self._choices.popitem(last=False)
        message = f"找到 {len(items)} 条字幕" if items else "未找到可用字幕"
        if failed:
            message += f"，{failed} 个来源暂不可用"
        return {"items": items, "message": message}

    def _compare(self, track, p, position, check):
        if key := p.get("referenceId"):
            other = self._choice(key)
            if track.choice and other.url == track.choice.url:
                raise ValueError("请选用另一份字幕作为参考。")
            if other.identity != _identity(p)[1]:
                raise ValueError("参考字幕与当前影片或集数不符。")
            check()
            delta = _correction(track.cues, self._reference(other))
            if delta is not None:
                return delta, "参考字幕 · " + other.label
        else:
            with self._lock:
                check()
                url, aid = self._url, self._aid
            try:
                delta = _audio_shift(url, aid, track.cues, position, check)
            except (ImportError, OSError, ValueError, RuntimeError):
                delta = None
            check()
            if delta is not None:
                return delta, "当前音轨" if _DIRECT_STREAM.fullmatch(url) else "本机音轨"
            source = str(p.get("sourceName", ""))[:512]
            if not source or not isinstance(p.get("media"), dict) or not p["media"].get("key"):
                raise ValueError("缺少可匹配的片源版本，请指定参考字幕或按台词校准。")
            ident = _identity(p)[1]
            with self._lock:
                candidates = [r for r in self._choices.values() if r.identity == ident]
            if not candidates:
                candidates = [self._choice(r["id"]) for r in self._search(p, check)["items"]]
            # Automatic online comparison needs a release match. Other editions require an explicit choice.
            same = {r.url: r for r in candidates if _same_release(source, r.label)
                    and (not track.choice or r.url != track.choice.url)}
            for row in list(same.values())[:4]:
                check()
                try:
                    delta = _correction(track.cues, self._reference(row))
                except ValueError:
                    continue
                if delta is not None:
                    return delta, "同版本字幕 · " + row.label
        raise ValueError("没有可靠匹配，时间未变。请指定同版本参考字幕或按台词校准。")

    def dispatch(self, method, p, cancel):
        generation = self._generation

        def check():
            if self._closed or cancel.is_set() or generation != self._generation:
                raise CancelledError()

        check()
        if method == "sub.search":
            return self._search(p, check)
        if method == "sub.download":
            choice = self._choice(p.get("id"))
            with self._lock:
                check()
                if loaded := self._loaded(choice):
                    self._tracks.move_to_end(loaded[0])
                    return {"ticket": loaded[0], "label": choice.label}
            parsed = _download(choice)
            with self._lock:
                check()
                return self._save(parsed, choice.label, choice)

        if method not in ("sub.cues", "sub.line", "sub.align", "sub.undo"):
            raise ValueError("未知的字幕操作。")
        ticket = p.get("ticket")
        track = self._track(ticket)
        delay = _number(p, "delay", -600, 600)
        position = _number(p, "position", 0, 10_000_000)
        if method == "sub.cues":
            query = str(p.get("query") or "").strip().casefold()
            rows = [(i, c) for i, c in enumerate(track.cues) if not query or query in c.text.casefold()]
            index = bisect_left(rows, position - delay, key=lambda row: row[1].start)
            if index and (index == len(rows) or position - delay < rows[index - 1][1].end):
                index -= 1
            first = max(0, min(index - 30, len(rows) - 61))
            check()
            return {"items": [{"index": i, "start": c.start, "end": c.end, "text": c.text[:280]}
                              for i, c in rows[first:first + 61]],
                    "current": rows[index][0] if rows else -1, "total": len(rows)}
        if method == "sub.undo":
            with self._lock:
                check()
                undo = self._undo.get(ticket)
                if not undo or undo[0] != p.get("undo"):
                    raise ValueError("没有可撤销的字幕校准。")
                del self._undo[ticket]
                return {"delay": undo[1], "message": "已撤销字幕校准"}
        if method == "sub.line":
            index = p.get("index")
            if type(index) is not int or not 0 <= index < len(track.cues) or "position" not in p:
                raise ValueError("请选取与当前画面对应的台词。")
            delta = round(position - track.cues[index].start, 3)
            label = "台词校准"
        else:
            delta, label = self._compare(track, p, position, check)
        if abs(delta) > 600:
            raise ValueError("时间差超过 10 分钟，请检查台词或字幕版本。")
        undo = secrets.token_urlsafe(16)
        with self._lock:
            check()
            self._undo[ticket] = (undo, delay)
        return {"delay": delta, "message": f"{label} · 字幕延迟 {delta:+.3f} 秒", "undo": undo}
