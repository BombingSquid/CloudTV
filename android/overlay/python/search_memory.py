"""Local title and share references. Never persist a transfer credential or playback URL."""
import json
import re
import time

import matching

TTL = 30 * 86400


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS title_aliases (
            media_key TEXT PRIMARY KEY, imdb_id TEXT, aliases_json TEXT NOT NULL,
            source TEXT NOT NULL, updated REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS title_imdb ON title_aliases(imdb_id);
        CREATE TABLE IF NOT EXISTS known_shares (
            work_key TEXT, imdb_id TEXT, season INTEGER, episode INTEGER, provider TEXT, share_id TEXT,
            password_enc TEXT, parent_id TEXT, file_id TEXT, folders_json TEXT, share_note TEXT,
            tier INTEGER, quality_score INTEGER, fail_streak INTEGER, last_verified REAL, last_played REAL,
            PRIMARY KEY(work_key,season,episode,provider,share_id,tier));
        CREATE INDEX IF NOT EXISTS known_imdb ON known_shares(imdb_id,season,provider);
        CREATE INDEX IF NOT EXISTS known_work ON known_shares(work_key,season,provider);
    """)


def identity(kind, key, meta):
    canonical = meta.get("id") or key
    if not isinstance(canonical, str) or not re.fullmatch(r"(?:tt|tmdb:)\d+", canonical):
        canonical = key
    imdb = next((v for v in (meta.get("imdb_id"), key, canonical) if v and re.fullmatch("tt[0-9]+", v)), "")
    return kind + "/" + canonical, imdb


def aliases(db, work, imdb):
    row = db.execute("""SELECT media_key,imdb_id,aliases_json,updated,source FROM title_aliases
        WHERE media_key=? OR (?<>'' AND imdb_id=? AND media_key LIKE ?)
        ORDER BY updated DESC LIMIT 1""", (work, imdb, imdb, work.split('/')[0] + '/%')).fetchone()
    if not row:
        return work, imdb, (), False
    if "/tmdb:" in row[0]:
        work = row[0]
    fresh = row[3] > time.time() - TTL
    return work, imdb or row[1], tuple(json.loads(row[2])) if fresh else (), fresh and row[4] != "detail"


def choice(db, work, raw, imdb, season, episode):
    keys = (work, raw, work.split("/")[0] + "/" + imdb)
    choices = [f"{key}/{season}/{episode}" for key in keys]
    row = db.execute("SELECT version FROM choices WHERE media IN (?,?,?) ORDER BY touched DESC LIMIT 1",
                     choices).fetchone()
    return row[0] if row else None


def save_aliases(db, work, imdb, names, source):
    db.execute("INSERT OR REPLACE INTO title_aliases VALUES (?,?,?,?,?)",
               (work, imdb, json.dumps(names, ensure_ascii=False), source, time.time()))


def load(db, bridge, work, imdb, season, episode, providers=None):
    rows = db.execute("""SELECT rowid,provider,share_id,password_enc,parent_id,file_id,folders_json,share_note,
        tier,last_verified FROM known_shares WHERE (work_key=? OR (?<>'' AND imdb_id=? AND work_key LIKE ?))
        AND season IN (-1,?) AND episode IN (-1,?) AND last_verified>?
        ORDER BY tier,last_played DESC,quality_score DESC,last_verified DESC""",
        (work, imdb, imdb, work.split('/')[0] + '/%', season, episode, time.time() - TTL))
    result = {}
    for rowid, provider, sid, secret, parent, fid, path, note, tier, verified_at in rows:
        if providers is not None and provider not in providers:
            continue
        try:
            password = str(bridge.decryptSecret(secret)) if secret else ""
        except Exception:
            continue  # Missing keystore key must not break fresh searches.
        host = "pan.quark.cn" if provider == "quark" else "www.alipan.com"
        share = result.setdefault((provider, sid, password), dict(
            url=f"https://{host}/s/{sid}", password=password, note=note, tier=tier,
            parent_id=parent, file_id=fid, folders=json.loads(path), records=[]))
        share["records"].append((rowid, verified_at, fid))
    return result


def record(db, bridge, work, imdb, season, episode, items, played=False):
    now = time.time()
    tier = 1 if played else 2
    seen = set()
    for item in items:
        provider, sid = item["provider"], item.get("share_id")
        if not sid or item.get("path") or (provider, sid) in seen:
            continue
        if sum(p == provider for p, _ in seen) >= 3:
            continue
        seen.add((provider, sid))
        password = item.get("password") or ""
        try:
            secret = str(bridge.encryptSecret(password)) if password else ""
        except Exception:
            continue
        def clean(value):
            value = re.split(r"https?://|提取码|密码|口令|passcode|password|pwd[=:]", value, flags=re.I)[0]
            return (value.replace(password, "") if password else value)[:256]
        folders = [clean(v) for v in item.get("folders", ())]
        note = clean(item.get("share_note", ""))
        quality = matching.stream_quality(item)
        score = quality[0] * 100000 + quality[1] * 10 + quality[2]
        db.execute("""INSERT OR REPLACE INTO known_shares VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (work, imdb, season, episode if played else -1, provider, sid, secret,
                    item.get("parent_id", ""), item["file_id"] if played else "", json.dumps(folders),
                    note, tier, score, 0, now, now if played else 0))
    if not seen:
        return
    for provider in {p for p, _ in seen}:
        db.execute("""DELETE FROM known_shares WHERE rowid IN (SELECT rowid FROM known_shares
            WHERE work_key=? AND season=? AND provider=? AND tier=?
            ORDER BY last_played DESC, quality_score DESC, last_verified DESC LIMIT -1 OFFSET 3)""",
                   (work, season, provider, tier))
    db.execute("DELETE FROM known_shares WHERE last_verified<?", (now - TTL,))
    db.execute("""DELETE FROM known_shares WHERE rowid IN (SELECT rowid FROM known_shares
        ORDER BY last_played DESC,last_verified DESC LIMIT -1 OFFSET 2000)""")


def verified(db, checked, matched):
    for (provider, sid, _), share in checked.items():
        if share.get("dead"):
            db.execute("DELETE FROM known_shares WHERE provider=? AND share_id=?", (provider, sid))
        elif share.get("scanned"):
            for rowid, stamp, fid in share["records"]:
                ok = any(x.get("share_id") == sid and x["provider"] == provider
                         and (not fid or x["file_id"] == fid) for x in matched)
                if ok:
                    db.execute("UPDATE known_shares SET fail_streak=0,last_verified=? WHERE rowid=? AND last_verified=?",
                               (time.time(), rowid, stamp))
                elif fid or not share.get("same_season"):
                    # A missing episode says nothing about the rest of an ongoing season.
                    db.execute("UPDATE known_shares SET fail_streak=fail_streak+1 WHERE rowid=? AND last_verified=?",
                               (rowid, stamp))
    db.execute("DELETE FROM known_shares WHERE fail_streak>=2")
