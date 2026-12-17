"""Verified on-device v6.13 grey-zone neural matcher (pure stdlib + Kotlin ORT bridge).

Only reviews candidates routed to matching.REVIEWABLE. Hard rejections and direct rule
matches are never overridden. Fails closed (keeps deterministic rule behavior) whenever
assets are absent, integrity verification fails, or inference raises an error.
"""
from array import array
import concurrent.futures
import hashlib
import json
import math
from pathlib import Path
import pkgutil
import struct
import sys
import threading
import time

import candidate_names
import episodes
import matching

VERSION = "6.13"
TRUSTED_RELEASE_SHA256 = "18ee78de943561586a53558edf5ad39774b1512a93c6b3a95106f627b37b486e"
EXPECTED_CONDITIONS = frozenset({
    "precision", "recall", "pr_auc", "fpr", "latency", "size", "flips", "serialization", "gates",
})
INPUT_NAMES = ("input_ids", "attention_mask", "token_type_ids", "evidence")
DESKTOP_ONLY_SCRIPTS = frozenset({"scripts/approved613.py", "scripts/portable613.py"})
MAX_LENGTH = 160
PREFIX_LENGTH = 14
EVIDENCE_WIDTH = 1767
BATCH_SIZE = 16
MAX_GREY_PER_PROVIDER = 64

_PY_ROOT = Path(__file__).resolve().parent
_SCRIPT_DIR = _PY_ROOT / "matcher613"
_LOCK = threading.RLock()
_BRIDGE = None
_BUNDLE_OVERRIDE = None
_RUNNER_OVERRIDE = None
_INSTANCE = None
_INIT_ATTEMPTED = False
_LAST_ERROR = None


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _load_helpers():
    script_path = str(_SCRIPT_DIR)
    if script_path not in sys.path:
        sys.path.insert(0, script_path)
    import long_parent67
    import minimal_wordpiece
    import router61
    import sequence613
    import text62
    return {
        "route": router61.route,
        "safe_pair": long_parent67.safe_pair,
        "attrs": sequence613.attrs,
        "WordPiece": minimal_wordpiece.WordPiece,
        "ROUTES": text62.ROUTES,
        "WIDTH": text62.WIDTH,
    }


def _pack_i64_le(values):
    buf = array("q", values)
    if buf.itemsize == 8:
        if sys.byteorder != "little":
            buf.byteswap()
        return buf.tobytes()
    return struct.pack(f"<{len(values)}q", *values)


def _pack_f32_le(values):
    buf = array("f", values)
    if buf.itemsize == 4:
        if sys.byteorder != "little":
            buf.byteswap()
        return buf.tobytes()
    return struct.pack(f"<{len(values)}f", *values)


def valid_item(x):
    if not isinstance(x, dict):
        return False
    if not isinstance(x.get("name"), str) or not x["name"].strip():
        return False
    for k in ("titles", "folders", "share_notes"):
        arr = x.get(k, [])
        if not isinstance(arr, (list, tuple)) or any(not isinstance(s, str) for s in arr):
            return False
    if not x.get("titles") or not all(t.strip() for t in x["titles"]):
        return False
    if any(not isinstance(x.get(k, ""), str) for k in ("released", "share_note")):
        return False
    if type(x.get("year", "")) not in (str, int, type(None)):
        return False
    if any(type(x.get(k, False)) is not bool for k in ("multi", "multi_season")):
        return False
    season, episode = x.get("season"), x.get("episode")
    if episode is not None or season is not None or x.get("kind") == "series":
        if type(season) is not int or season < 0 or type(episode) is not int or episode < 1:
            return False
    for k in ("sibling_ok", "sibling_total", "ok_cnt", "video_count"):
        if type(x.get(k, 0)) is not int or x.get(k, 0) < 0:
            return False
    if x.get("sibling_ok", x.get("ok_cnt", 0)) > x.get("sibling_total", x.get("video_count", 0)):
        return False
    for k in ("size", "size_gb"):
        v = x.get(k, 0)
        if type(v) not in (int, float) or v < 0 or not math.isfinite(v):
            return False
    return True


def build_record(item, titles, year, season, episode, released, multi, sibling_ok=0, sibling_total=0):
    """Build a sanitized v6.13 input record containing zero credentials or share URLs."""
    size = max(0, int(item.get("size") or 0))
    sib_tot = max(0, int(sibling_total or 0))
    sib_ok = min(sib_tot, max(0, int(sibling_ok or 0)))
    video_count = max(sib_tot, int(item.get("video_count") or 0))
    raw_notes = item.get("share_notes")
    share_notes = [str(n) for n in raw_notes if isinstance(n, str) and n] if isinstance(raw_notes, (list, tuple)) else []
    share_note = item.get("share_note")
    if not isinstance(share_note, str):
        share_note = share_notes[0] if share_notes else ""
    folders = [str(f) for f in (item.get("folders") or ()) if isinstance(f, str)]
    rec = {
        "kind": "movie" if season is None else "series",
        "titles": [str(t) for t in titles if isinstance(t, str) and t.strip()],
        "name": str(item.get("name") or ""),
        "folders": folders,
        "share_note": share_note,
        "share_notes": share_notes,
        "size": size,
        "size_gb": round(size / 1073741824.0, 3),
        "video_count": video_count,
        "sibling_ok": sib_ok,
        "sibling_total": sib_tot,
    }
    if season is None:
        rec["year"] = str(year or "")
    else:
        rec["year"] = ""
        rec["season"] = int(season)
        rec["episode"] = int(episode)
        rec["released"] = str(released or "")
        rec["multi_season"] = bool(multi)
    return rec


def route_candidate(item, titles, year, season, episode, released="", multi=False):
    """Route via verified router61 when available, falling back to matching/episodes."""
    folders = [candidate_names.folder_context(f, season) for f in item.get("folders") or () if isinstance(f, str)]
    name = candidate_names.for_rules(item["name"], titles, season, released, folders)
    if season is not None and candidate_names.conflicting_episodes(name, titles):
        return "episode"
    item = {**item, "name": name, "folders": folders}
    if year and season is None:
        item["name"] = candidate_names.movie_part_name(name, item["folders"], titles, year)
        single_video = item.get("video_count") == 1
        if isinstance(item.get("share_note"), str):
            item["share_note"] = candidate_names.movie_note(item["share_note"], single_video)
        item["share_notes"] = [candidate_names.movie_note(n, single_video) for n in item.get("share_notes") or ()
                               if isinstance(n, str) and n]
    matcher = get_matcher()
    if matcher is not None:
        rec = build_record(item, titles, year, season, episode, released, multi)
        if valid_item(rec):
            return matcher.helpers["route"](rec)
    if season is None:
        return matching.explain(item, titles, year)
    return episodes.explain(item, titles, season, episode, released, multi)


def _bridge_runner(bridge):
    fn = getattr(bridge, "matcherRunBatch", None)
    if fn is None:
        return None

    def run(model_path, batch_size, ids_b, mask_b, type_b, ev_b):
        raw = fn(str(model_path), int(batch_size), ids_b, mask_b, type_b, ev_b)
        return [float(v) for v in raw]

    return run


def _local_ort_runner(model_path, threads=2):
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError:
        return None
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model_path), opts, providers=["CPUExecutionProvider"])
    if tuple(v.name for v in session.get_inputs()) != INPUT_NAMES or [v.name for v in session.get_outputs()] != ["logits"]:
        raise ValueError("wrong graph")
    if session.get_inputs()[-1].shape[-1] != EVIDENCE_WIDTH:
        raise ValueError("wrong evidence width")

    def run(_path, batch_size, ids_b, mask_b, type_b, ev_b):
        feed = {
            "input_ids": np.frombuffer(ids_b, dtype="<i8").reshape(batch_size, MAX_LENGTH),
            "attention_mask": np.frombuffer(mask_b, dtype="<i8").reshape(batch_size, MAX_LENGTH),
            "token_type_ids": np.frombuffer(type_b, dtype="<i8").reshape(batch_size, MAX_LENGTH),
            "evidence": np.frombuffer(ev_b, dtype="<f4").reshape(batch_size, EVIDENCE_WIDTH),
        }
        out = session.run(["logits"], feed)[0]
        if out.shape != (batch_size, 3):
            raise ValueError("wrong logits shape")
        return [float(v) for v in out.reshape(-1)]

    return run


class ApprovedMatcher:
    """Verified v6.13 matcher enforcing release_status, verification, lock, and runtime SHA-256."""

    def __init__(self, bundle_dir, runner=None):
        d = Path(bundle_dir).resolve()
        status_path = d / "release_status.json"
        stamp_path = d / "verification.json"
        lock_path = d / "lock.json"
        meta_path = d / "model_meta.json"
        model_path = d / "matcher_int8.onnx"
        vocab_path = d / "vocab.txt"
        runtime_path = d / "runtime.sha256"

        if _sha256(status_path) != TRUSTED_RELEASE_SHA256:
            raise ValueError("untrusted release_status digest")
        status = json.loads(status_path.read_text(encoding="utf-8"))
        stamp = json.loads(stamp_path.read_text(encoding="utf-8"))
        if not (
            status.get("version") == VERSION
            and status.get("mode") == "approved"
            and status.get("approved_for_auto_accept") is True
            and status.get("unmet") == []
            and status.get("observed_targets_met") is True
            and set(status.get("conditions") or ()) == EXPECTED_CONDITIONS
            and all(v is True for v in status["conditions"].values())
            and _sha256(stamp_path) == status.get("verification_sha256")
            and stamp.get("replay_passed") is True
            and stamp.get("checksums_passed") is True
            and status.get("locked") == stamp.get("locked") == _sha256(lock_path)
            and status.get("gold_hash") == stamp.get("gold_hash")
            and status.get("model") == stamp.get("model")
        ):
            raise ValueError("release not approved")

        # Chaquopy serves Python sources from app.imy. Verify the loader's bytes
        # before importing matcher613, including the router and reading table.
        runtime = stamp["runtime"]
        for rel, digest in runtime.items():
            if not rel.startswith("scripts/"):
                if _sha256(d / rel) != digest:
                    raise ValueError(f"runtime digest mismatch: {rel}")
                continue
            if rel in DESKTOP_ONLY_SCRIPTS:
                continue
            name = rel.split("/", 1)[1]
            if name not in ("matching.py", "episodes.py", "hanzi.py"):
                name = "matcher613/" + name
            data = pkgutil.get_data(__name__, name)
            if data is None or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"runtime digest mismatch: {rel}")

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        reading_path = _SCRIPT_DIR / "reading.tsv"
        if _sha256(reading_path) != meta.get("reading_sha256"):
            raise ValueError("reading.tsv digest mismatch")
        helpers = _load_helpers()
        if meta.get("mode") != "shadow" or meta.get("version") != VERSION or meta.get("approved_for_auto_accept") is not False:
            raise ValueError("v6.13 frozen model_meta required")
        if meta.get("do_lower_case") is not True or meta.get("max_length") != MAX_LENGTH or meta.get("prefix_length") != helpers["WIDTH"]:
            raise ValueError("tokenizer contract mismatch")
        if meta.get("labels") != ["mismatch", "unknown", "match"] or tuple(meta.get("input_names") or ()) != INPUT_NAMES:
            raise ValueError("model contract mismatch")
        if meta.get("arch") != "evidence" or meta.get("evidence_width") != EVIDENCE_WIDTH:
            raise ValueError("model variant mismatch")

        temp = meta.get("temperature")
        if type(temp) not in (int, float) or not 0.7 <= temp <= 2.5:
            raise ValueError("invalid temperature")
        cuts = meta.get("thresholds")
        if not isinstance(cuts, dict) or set(cuts) != set(helpers["ROUTES"]):
            raise ValueError("missing scene threshold")
        for flag, cut in cuts.items():
            low = 0.85 if flag in ("season_ambiguous", "year_adjacent") else 0.55
            if type(cut) not in (int, float) or not low <= cut <= 1.0:
                raise ValueError("invalid threshold")

        model_sha = runtime["matcher_int8.onnx"]
        vocab_sha = runtime["vocab.txt"]
        if meta.get("sha256") != model_sha or status["model"] != model_sha or meta.get("vocab_sha256") != vocab_sha:
            raise ValueError("binary digest mismatch")
        expected_rt = [
            f"{runtime['model_meta.json']}  model_meta.json",
            f"{model_sha}  matcher_int8.onnx",
            f"{vocab_sha}  vocab.txt",
        ]
        if runtime_path.read_text(encoding="utf-8").splitlines() != expected_rt:
            raise ValueError("runtime.sha256 mismatch")

        if runner is None:
            runner = _local_ort_runner(model_path)
        if runner is None:
            raise RuntimeError("no ONNX Runtime inference backend available")

        self.bundle_dir = d
        self.model_path = model_path
        self.vocab_path = vocab_path
        self.meta = meta
        self.temperature = float(temp)
        self.cuts = {k: float(v) for k, v in cuts.items()}
        self.helpers = helpers
        self.wp = helpers["WordPiece"](vocab_path, True)
        self.runner = runner

    def encode_record(self, record, flag):
        r, compressed = self.helpers["safe_pair"](record, flag, self.vocab_path)
        a, b = r["a"], r["b"]
        prefix = self.wp.ids(a[:PREFIX_LENGTH])
        if len(prefix) != PREFIX_LENGTH or 100 in prefix or len(self.wp.ids(a)) + len(self.wp.ids(b)) + 3 > MAX_LENGTH:
            raise ValueError("token budget")
        enc = self.wp.encode(a, b, MAX_LENGTH)
        ev = self.helpers["attrs"](r, record)
        if len(ev) != EVIDENCE_WIDTH:
            raise ValueError("attribute dimension")
        enc["evidence"] = ev
        return r, enc, compressed

    def score_records(self, items, *, cancelled=None, pre_routed=None):
        """Score sanitized candidate records. Returns list of {route, accepted, p_match, error}."""
        routes = self.helpers["ROUTES"]
        out = []
        pending = []
        for i, rec in enumerate(items):
            if cancelled is not None and cancelled():
                raise concurrent.futures.CancelledError()
            try:
                if not valid_item(rec):
                    raise ValueError("invalid record")
                flag = pre_routed[i] if pre_routed is not None else self.helpers["route"](rec)
            except (KeyError, TypeError, ValueError, IndexError, OverflowError, AttributeError):
                out.append({"route": "invalid", "accepted": False, "p_match": 0.0, "error": "invalid_input"})
                continue
            direct = flag == "ok"
            out.append({"route": flag, "accepted": direct, "p_match": float(direct), "error": None})
            if flag not in routes:
                continue
            try:
                _, enc, compressed = self.encode_record(rec, flag)
                if compressed:
                    out[i]["parent_compacted"] = True
                pending.append((i, flag, enc))
            except (KeyError, TypeError, ValueError, IndexError, OverflowError, AttributeError):
                out[i] = {"route": flag, "accepted": False, "p_match": 0.0, "error": "serialization_error"}

        for start in range(0, len(pending), BATCH_SIZE):
            if cancelled is not None and cancelled():
                raise concurrent.futures.CancelledError()
            block = pending[start:start + BATCH_SIZE]
            bs = len(block)
            ids_flat = [v for _, _, enc in block for v in enc["input_ids"]]
            mask_flat = [v for _, _, enc in block for v in enc["attention_mask"]]
            type_flat = [v for _, _, enc in block for v in enc["token_type_ids"]]
            ev_flat = [v for _, _, enc in block for v in enc["evidence"]]
            try:
                logits = self.runner(
                    self.model_path,
                    bs,
                    _pack_i64_le(ids_flat),
                    _pack_i64_le(mask_flat),
                    _pack_i64_le(type_flat),
                    _pack_f32_le(ev_flat),
                )
                if len(logits) != bs * 3:
                    raise ValueError("shape")
            except Exception:
                for i, flag, _ in block:
                    out[i] = {"route": flag, "accepted": False, "p_match": 0.0, "error": "inference_error"}
                continue

            for idx, (i, flag, _) in enumerate(block):
                z0, z1, z2 = logits[idx * 3], logits[idx * 3 + 1], logits[idx * 3 + 2]
                if not (math.isfinite(z0) and math.isfinite(z1) and math.isfinite(z2)):
                    out[i] = {"route": flag, "accepted": False, "p_match": 0.0, "error": "nonfinite_logits"}
                    continue
                peak = max(z0, z1, z2)
                m0 = math.exp((z0 - peak) / self.temperature)
                m1 = math.exp((z1 - peak) / self.temperature)
                m2 = math.exp((z2 - peak) / self.temperature)
                p_match = m2 / (m0 + m1 + m2)
                cut = self.cuts[flag]
                out[i].update(accepted=cut < 1.0 and p_match >= cut, p_match=p_match)
        return out


def configure(bridge=None, bundle_dir=None, runner=None):
    """Configure bridge/bundle for lazy matcher initialization (resets cached state)."""
    global _BRIDGE, _BUNDLE_OVERRIDE, _RUNNER_OVERRIDE, _INSTANCE, _INIT_ATTEMPTED, _LAST_ERROR
    with _LOCK:
        _BRIDGE = bridge
        _BUNDLE_OVERRIDE = Path(bundle_dir) if bundle_dir is not None else None
        _RUNNER_OVERRIDE = runner
        _INSTANCE = None
        _INIT_ATTEMPTED = False
        _LAST_ERROR = None


def _resolve_bundle_dir():
    if _BUNDLE_OVERRIDE is not None:
        return _BUNDLE_OVERRIDE
    if _BRIDGE is not None:
        getter = getattr(_BRIDGE, "matcherAssetDir", None)
        if getter is not None:
            path = str(getter() or "").strip()
            if path:
                return Path(path)
    default_assets = _PY_ROOT.parent / "assets" / "tvcloud-matcher"
    if (default_assets / "model_meta.json").is_file():
        return default_assets
    return None


def get_matcher():
    """Return verified ApprovedMatcher instance or None (fail-closed fallback to rules)."""
    global _INSTANCE, _INIT_ATTEMPTED, _LAST_ERROR
    with _LOCK:
        if _INIT_ATTEMPTED:
            return _INSTANCE
        _INIT_ATTEMPTED = True
        try:
            bundle = _resolve_bundle_dir()
            if bundle is None:
                _LAST_ERROR = "bundle_unavailable"
                return None
            runner = _RUNNER_OVERRIDE
            if runner is None and _BRIDGE is not None:
                runner = _bridge_runner(_BRIDGE)
            _INSTANCE = ApprovedMatcher(bundle, runner=runner)
            _LAST_ERROR = None
            return _INSTANCE
        except Exception as err:
            _INSTANCE = None
            _LAST_ERROR = f"{type(err).__name__}: {err}"
            return None


def warm():
    """Background warmup helper; returns True iff the verified neural matcher is active."""
    return get_matcher() is not None


def status():
    """Return lightweight status snapshot for diagnostics/tests."""
    with _LOCK:
        return {
            "initialized": _INIT_ATTEMPTED,
            "active": _INSTANCE is not None,
            "version": VERSION if _INSTANCE is not None else None,
            "error": _LAST_ERROR,
        }


def evaluate_grey_batch(records, flags, *, cancelled=None, stats=None):
    """Score already-routed REVIEWABLE records, updating optional SearchStats."""
    matcher = get_matcher()
    if matcher is None or not records:
        return None
    started = time.monotonic()
    results = matcher.score_records(records, cancelled=cancelled, pre_routed=flags)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if stats is not None:
        stats.timing["grey_ms"] = stats.timing.get("grey_ms", 0) + elapsed_ms
        stats.funnel["grey_evaluated"] += len(results)
        for row in results:
            if row.get("error"):
                stats.funnel["grey_errors"] += 1
            elif row.get("accepted"):
                stats.funnel["grey_accepted"] += 1
            else:
                stats.funnel["grey_rejected"] += 1
    return results
