"""Opt-in desktop media services. Secrets and playable URLs stay in the native process."""
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, CancelledError, ThreadPoolExecutor, wait
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPException
from ipaddress import ip_address
import base64
import json
import math
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cloudtv_macos.bridge import DesktopVault, VaultError
import engine

from . import VERSION
from .plugins import PluginError, Plugins, validate_stream


_SERVERS = {"jellyfin": "Jellyfin", "emby": "Emby"}
_TRACKERS = {"trakt": "Trakt", "simkl": "Simkl", "mdblist": "MDBList"}
_SCROBBLERS = ("trakt", "simkl")
_CLOUD = {"torbox": "Torbox", "premiumize": "Premiumize"}
_BASES = {
    "trakt": "https://api.trakt.tv", "simkl": "https://api.simkl.com",
    "mdblist": "https://api.mdblist.com", "torbox": "https://api.torbox.app/v1/api",
    "premiumize": "https://www.premiumize.me/api",
}
_LOCAL = "本机媒体库"
_SERVER_OPTIONS = {key for name in _SERVERS for key in
                   (name + "On", name + "Films", name + "Shows", "device" + name)}
_VIDEO = re.compile(r"\.(?:mkv|mp4|mov|avi|m2ts|ts|m4v|webm|flv|wmv|mpg|mpeg|vob|rmvb|ogv)$", re.I)
_NUMBER = re.compile(r"[0-9]{1,12}")
_MEDIA = re.compile(r"(?:tmdb:|tt)[0-9]{1,12}")
_INVALID = (AttributeError, TypeError, ValueError, LookupError, OverflowError, RecursionError)
_NETWORK = (HTTPException, OSError, TimeoutError)
_MAX_BYTES = 12 * 1024 * 1024


class ServiceError(Exception):
    """Messages are safe to present directly in the desktop UI."""
    code = "service"


def _check(cancel):
    if cancel.is_set():
        raise CancelledError()


def _text(value, limit=160):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _secret(value, label="访问令牌"):
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{1,4096}', value.strip()) or '"' in value or "\\" in value:
        raise ServiceError(f"请输入有效的{label}。")
    return value.strip()


def _key(value):
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", str(value or "")) or str(value) in (".", ".."):
        raise ServiceError("服务未返回有效的项目编号。")
    return str(value)


def _size(value):
    try:
        return max(0, min(int(value), 2**53 - 1))
    except (TypeError, ValueError, OverflowError):
        return 0


def _digest(*parts):
    return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()[:24]


def _lan(host):
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        addr = ip_address(host)
        return addr.is_private and not (addr.is_unspecified or addr.is_link_local or addr.is_multicast)
    except ValueError:
        return False


def _public_host(host):
    host = host.rstrip(".")
    try:
        addr = ip_address(host)
        return addr.is_global and not addr.is_multicast
    except ValueError:
        # A public add-on must not point the player at a local service or a numeric address alias.
        return ("." in host and not host.endswith((".local", ".localhost", ".internal")) and
                not re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host))


def _url(value, *, stream=False, local=True):
    try:
        if not isinstance(value, str) or not 1 <= len(value) <= 8192 or re.search(r"[\x00-\x20\\\x7f]", value):
            raise ValueError()
        parsed = urlsplit(value)
        host = parsed.hostname
        if not host or parsed.port == 0 or parsed.username is not None or parsed.fragment or "%" in host:
            raise ValueError()
        if parsed.scheme != "https" and not (parsed.scheme == "http" and (stream or _lan(host))):
            raise ServiceError("请使用 HTTPS 地址。仅本机或局域网服务支持 HTTP。")
        if stream and not local and not _public_host(host):
            raise ValueError()
        return parsed
    except ValueError:
        raise ServiceError("链接格式不正确，请检查地址。") from None


class _NoRedirect(HTTPRedirectHandler):
    # Never forward access tokens, user credentials or private manifest paths to another host.
    def redirect_request(self, *args, **kwargs):
        return None


def _request(url, cancel, *, query=None, headers=None, body=None, image=False, pagination=None):
    _check(cancel)
    if query:
        url += ("&" if "?" in url else "?") + urlencode(query)
    accept = "image/jpeg,image/png" if image else "application/json"
    opts = {"Accept": accept, "User-Agent": f"CloudTV/{VERSION}", **(headers or {})}
    if body is not None:
        opts["Content-Type"] = "application/json"
    data = json.dumps(body).encode() if body is not None else None
    try:
        req = Request(url, headers=opts, data=data)
        limit = 200 * 1024 if image else _MAX_BYTES
        with build_opener(_NoRedirect()).open(req, timeout=10) as response:
            raw = response.read(limit + 1)
            if pagination is not None:
                pagination["cursor"] = response.headers.get("X-Next-Cursor", "")
                pagination["pages"] = _size(response.headers.get("X-Pagination-Page-Count"))
        _check(cancel)
        if len(raw) > limit:
            raise ServiceError("服务数据过大，请缩小查询范围。")
        if image:
            if raw.startswith(b"\xff\xd8\xff"):
                kind = "jpeg"
            elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
                kind = "png"
            else:
                raise ValueError()
            return f"data:image/{kind};base64," + base64.b64encode(raw).decode("ascii")
        doc = json.loads(raw)
        if not isinstance(doc, (dict, list)):
            raise ValueError()
        return doc
    except HTTPError as exc:
        exc.close()
        _check(cancel)
        if exc.code == 409 and body is not None and url in (
            _BASES["trakt"] + "/scrobble/stop", _BASES["simkl"] + "/scrobble/stop"
        ):
            # Both services report a previously accepted stop as a conflict.
            return {"action": "scrobble", "duplicate": True}
        if exc.code in (401, 403):
            raise ServiceError("授权无效或权限不足，请检查账户后重新连接。") from None
        if exc.code == 429:
            raise ServiceError("请求过于频繁，请稍后再试。") from None
        if 300 <= exc.code <= 399:
            raise ServiceError("服务地址已重定向，请直接使用最终地址。") from None
        raise ServiceError(f"服务请求失败（HTTP {exc.code}），请检查配置。") from None
    except _NETWORK:
        _check(cancel)
        raise ServiceError("无法连接服务，请检查网络、服务地址及证书。") from None
    except _INVALID:
        raise ServiceError("服务返回的数据格式不正确。") from None


def _api(account, path, cancel, *, query=None, body=None, image=False, pagination=None):
    provider = account["provider"]
    query = dict(query or {})
    base = account.get("url") or _BASES[provider]
    token = account.get("token")
    if provider in _SERVERS:
        key = "X-Emby-Authorization" if provider == "emby" else "Authorization"
        value = f'MediaBrowser Client="CloudTV", Device="Desktop", DeviceId="{account["device"]}", Version="{VERSION}"'
        if token:
            value += f', Token="{token}"'
        headers = {key: value}
    elif provider == "mdblist":
        query["apikey"] = token
        headers = {}
    else:
        headers = {"Authorization": f"Bearer {token}"}
        if provider == "trakt":
            headers.update({"trakt-api-version": "2", "trakt-api-key": account["client"]})
        elif provider == "simkl":
            headers["simkl-api-key"] = account["client"]
    doc = _request(base + path, cancel, query=query, headers=headers, body=body, image=image, pagination=pagination)
    if provider == "torbox":
        if doc.get("success") is not True or doc.get("data") is None:
            raise ServiceError("Torbox 未返回可用数据，请检查授权和账户权限。")
        return doc["data"]
    if provider == "premiumize" and doc.get("status") != "success":
        raise ServiceError("Premiumize 未返回可用数据，请检查授权和账户权限。")
    return doc


def _identify(account, cancel):
    provider = account["provider"]
    if provider in _SERVERS:
        info = _api(account, "/Users/" + account["user"], cancel)
        valid = info.get("Id") == account["user"]
    elif provider == "trakt":
        info = _api(account, "/users/settings", cancel)
        valid = info.get("user", {}).get("username")
    elif provider == "simkl":
        info = _api(account, "/users/settings", cancel, body={})
        valid = info.get("user", {}).get("name") or info.get("account", {}).get("id")
    elif provider == "mdblist":
        valid = _size(_api(account, "/user", cancel).get("id"))
    elif provider == "torbox":
        valid = _api(account, "/user/me", cancel).get("id")
    else:
        valid = _api(account, "/account/info", cancel).get("customer_id")
    if not valid:
        raise ServiceError("服务未确认账户身份，请检查连接信息。")


def _connect(provider, params, cancel):
    account = {"provider": provider}
    if provider in _SERVERS:
        url = _url(params.get("url", "").strip())
        username = params.get("username", "").strip()
        password = params.get("password", "")
        if url.query or not username or len(username) > 256 or len(password) > 2048:
            raise ServiceError("请填写服务器根地址和用户名。")
        base = url.geturl().rstrip("/")
        if provider == "emby" and not base.lower().endswith("/emby"):
            base += "/emby"
        account.update(url=base, device=secrets.token_hex(16))
        auth = _api(account, "/Users/AuthenticateByName", cancel, body={"Username": username, "Pw": password})
        if not auth.get("AccessToken") or not auth.get("User", {}).get("Id"):
            raise ServiceError("服务器未确认账户身份，请检查用户名和密码。")
        account.update(user=_key(auth["User"]["Id"]), token=_secret(auth["AccessToken"]))
    elif provider in _BASES:
        account["token"] = _secret(params.get("token"))
        if provider in ("trakt", "simkl"):
            account["client"] = _secret(params.get("client"), "客户端 ID")
        _identify(account, cancel)
    else:
        raise ServiceError("请选择支持的服务。")
    return account


def _server_items(account, cancel, query):
    path = "/Users/" + account["user"] + "/Items" if account["provider"] == "emby" else "/Items"
    return _api(account, path, cancel, query={
        "UserId": account["user"], "Recursive": "true", "Fields": "ProviderIds,MediaSources,Overview",
        "EnableImages": "false", "EnableUserData": "false", "SortBy": "SortName", "SortOrder": "Ascending",
        **query,
    })


def _episodes(account, ref, cancel, season=None):
    params = {"UserId": account["user"], "Fields": "MediaSources", "EnableImages": "false",
              "EnableUserData": "false", "IsMissing": "false"}
    if season is not None:
        params["Season"] = season
    result = _api(account, f"/Shows/{_key(ref)}/Episodes", cancel, query=params)
    return [r for r in result["Items"] if r.get("Id") and r.get("LocationType") != "Virtual" and
            r.get("IndexNumber") is not None and r.get("ParentIndexNumber") is not None]


def _resolution(name, height=0):
    if _size(height):
        return f"{_size(height)}p"
    label = re.search(r"2160|1440|1080|720|576|480|360|4K|UHD", name, re.I)
    if label:
        return ("2160" if label[0].upper() in ("4K", "UHD") else label[0]) + "p"
    return ""


def _server_source(row):
    source = next((r for r in row.get("MediaSources") or [] if not r.get("IsPlaceholder")), {})
    height = next((r.get("Height") for r in source.get("MediaStreams") or [] if r.get("Type") == "Video"), 0)
    return {"ref": _key(row["Id"]), "mediaSource": _key(source["Id"]) if source.get("Id") else "",
            "name": _text(row.get("Name")) or "未命名视频", "size": _size(source.get("Size")),
            "resolution": _resolution(str(source.get("Name") or ""), height),
            "season": _size(row.get("ParentIndexNumber")), "episode": _size(row.get("IndexNumber"))}


def _manifest(value, cancel):
    value = value.strip()
    if value.lower().startswith("stremio://"):
        value = "https://" + value[10:]
    parsed = _url(value)
    if not parsed.path.endswith("/manifest.json"):
        raise ServiceError("请粘贴扩展提供的完整 manifest.json 安装链接。")
    doc = _request(value, cancel)
    if not doc.get("id") or not _text(doc.get("name")):
        raise ServiceError("无法识别此扩展的名称或编号。")
    if (doc.get("behaviorHints") or {}).get("configurationRequired"):
        raise ServiceError("请先在扩展网站完成配置，再粘贴配置后的安装链接。")
    streams = {}
    for resource in doc.get("resources", []):
        if resource == "stream":
            resource = {"name": "stream"}
        if not isinstance(resource, dict) or resource.get("name") != "stream":
            continue
        prefixes = resource.get("idPrefixes", doc.get("idPrefixes")) or [""]
        if not isinstance(prefixes, list) or not any(
                isinstance(s, str) and ("tt".startswith(s) or "tmdb:".startswith(s)) for s in prefixes):
            continue
        for kind in resource.get("types") or doc.get("types") or []:
            if kind in ("movie", "series"):
                streams[kind] = [s for s in prefixes if isinstance(s, str)]
    if not streams:
        raise ServiceError("此扩展未提供支持 IMDb 或 TMDB 编号的电影或剧集片源。")
    return {"id": _digest(value), "name": _text(doc["name"], 60), "version": _text(doc.get("version"), 30),
            "url": value, "enabled": True, "streams": streams}


def _streams(addon, kind, keys, season, episode, cancel):
    prefixes = tuple(addon["streams"].get(kind, ()))
    manifest = urlsplit(addon["url"])
    local = _lan(manifest.hostname)
    key = next((k for k in keys if k.startswith(prefixes)), "")
    if not key:
        return []
    video = key if kind == "movie" else f"{key}:{season}:{episode}"
    base = manifest.path.removesuffix("manifest.json")
    url = manifest._replace(path=f"{base}stream/{kind}/{quote(video, safe=':')}.json")
    doc = _request(url.geturl(), cancel)
    rows = []
    for item in doc["streams"][:100]:
        if not isinstance(item, dict):
            continue
        hints = item.get("behaviorHints") or {}
        if not item.get("url") or hints.get("proxyHeaders") or item.get("headers"):
            continue
        try:
            stream = _url(item["url"], stream=True, local=local)
        except ServiceError:
            continue
        label = _text(item.get("name"), 80)
        name = _text(item.get("description") or item.get("title") or hints.get("filename"))
        if "://" in label:
            label = ""
        if "://" in name:
            name = ""
        rows.append({"url": stream.geturl(), "name": name or label or addon["name"], "label": label,
                     "size": _size(hints.get("videoSize")), "resolution": _resolution(label + " " + name)})
    return rows


def _match_server(account, kind, keys, season, episode, cancel, titles):
    ids = {"imdb" if k.startswith("tt") else "tmdb": k.split(":")[-1] for k in keys}
    if account["provider"] == "jellyfin":
        # Jellyfin filters by title. Verify the external ID before offering a result.
        filters = [{"SearchTerm": name} for name in titles if name]
    else:
        filters = [{"AnyProviderIdEquals": ",".join(k + "." + v for k, v in ids.items())}]
    selected = []
    for match in filters:
        results = _server_items(account, cancel, {"IncludeItemTypes": kind.title(), "Limit": 40, **match})
        for item in results["Items"]:
            remote = {k.lower(): str(v) for k, v in (item.get("ProviderIds") or {}).items()}
            if not any(remote.get(k) == v for k, v in ids.items()):
                continue
            if kind == "series":
                selected.extend(_server_source(r) for r in _episodes(account, item["Id"], cancel, season)
                                if r["ParentIndexNumber"] == season and r["IndexNumber"] == episode)
            else:
                selected.append(_server_source(item))
        if selected:
            break
    return selected


def _lists(account, cancel):
    rows = _api(account, "/lists/user", cancel, query={"unified": "false", "sort": "ranked"})
    result = {}
    for row in rows:
        ident = str(row.get("id") or (row.get("ids") or [None])[0])
        name = _text(row.get("name"), 100)
        if _NUMBER.fullmatch(ident) and name:
            result[ident] = name
    return result


def _tracker_card(row, kind, provider):
    if kind not in ("movie", "series") or not isinstance(row, dict):
        return None
    name = _text(row.get("title") or row.get("name"))
    ids = row.get("ids") or {}
    tmdb = str(ids.get("tmdb") or (row.get("id") if provider == "mdblist" else ""))
    key = "tmdb:" + tmdb if _NUMBER.fullmatch(tmdb) else str(ids.get("imdb") or row.get("imdb_id"))
    if not name or not _MEDIA.fullmatch(key):
        return None
    year = str(row.get("year") or row.get("release_year") or "")
    poster = str(row.get("poster") or "")
    art = re.fullmatch(r"(?:https://image\.tmdb\.org/t/p/\w+/|/?)([\w-]+\.(?:jpg|png|webp))", poster)
    return {"id": kind[0] + "_" + key.replace(":", "_"), "key": key, "name": name, "en": "",
            "tv": kind == "series", "type": kind, "year": year if re.fullmatch(r"\d{4}", year) else "",
            "poster": "https://image.tmdb.org/t/p/w342/" + art[1] if art else "",
            "bg": "", "still": "", "desc": _text(row.get("description") or row.get("overview"), 600)}


def _tracker_pages(account, list_id, cancel):
    provider = account["provider"]
    if provider == "trakt":
        for key in ("movies", "shows"):
            page = 1
            while True:
                info = {}
                rows = _api(account, "/sync/watchlist/" + key, cancel, pagination=info,
                            query={"page": page, "limit": 100})
                yield {key: rows}
                if not rows or page >= info.get("pages", 0):
                    break
                page += 1
    elif provider == "simkl":
        yield _api(account, "/sync/all-items", cancel) or {}
    else:
        params = {"limit": 1000, "unified": "true", "append_to_response": "poster,description"}
        next_page = {}
        seen = set()
        while True:
            info = {}
            doc = _api(account, f"/lists/{list_id}/items", cancel, query={**params, **next_page}, pagination=info)
            if isinstance(doc, list):
                doc = {"items": doc}
            yield doc
            page = doc.get("pagination") or doc
            cursor = page.get("next_cursor") or info.get("cursor")
            offset = _size(page.get("offset")) + _size(page.get("limit"))
            if cursor:
                next_page = {"cursor": cursor}
            elif offset and page.get("has_more", offset < _size(page.get("total"))):
                next_page = {"offset": offset}
            else:
                break
            marker = tuple(next_page.items())
            if marker in seen:
                raise ServiceError("片单分页信息重复，请稍后刷新。")
            seen.add(marker)


def _tracker_items(account, list_id, cancel):
    result = {}
    for data in _tracker_pages(account, list_id, cancel):
        for bucket, default in (("movies", "movie"), ("shows", "show"), ("anime", "show"), ("items", "")):
            for row in data.get(bucket) or []:
                kind = row.get("mediatype") or row.get("type") or default
                if bucket == "anime" and row.get("anime_type") == "movie":
                    kind = "movie"
                elif kind in ("show", "tv", "anime"):
                    kind = "series"
                item = _tracker_card(row.get("movie") or row.get("show") or row, kind, account["provider"])
                if item:
                    result[item["id"]] = item
    return list(result.values())


def _tracker_history(account, mode, cancel):
    provider = account["provider"]
    rows = []
    if provider == "trakt":
        path = "/sync/playback/" if mode == "progress" else "/sync/history/"
        for kind in ("movies", "episodes"):
            rows.extend(_api(account, path + kind, cancel, query={"limit": 100}))
    elif mode == "progress":
        rows = _api(account, "/sync/playback", cancel)
    else:
        data = _api(account, "/sync/all-items", cancel) or {}
        for bucket in ("movies", "shows", "anime"):
            rows.extend(r for r in data.get(bucket) or [] if r.get("last_watched_at"))
    results = []
    for row in rows:
        is_movie = bool(row.get("movie")) or row.get("anime_type") == "movie"
        kind = "movie" if is_movie else "series"
        card = _tracker_card(row.get("movie") or row.get("show") or row.get("anime"), kind, provider)
        if not card:
            continue
        episode = row.get("episode") or {}
        season_no, number = _size(episode.get("season")), _size(episode.get("number"))
        if not number and (last := re.fullmatch(r"S(\d{1,4})E(\d{1,5})", str(row.get("last_watched")), re.I)):
            season_no, number = int(last[1]), int(last[2])
        date = _text(row.get("paused_at") or row.get("watched_at") or row.get("last_watched_at"), 35)
        progress = row.get("progress")
        if mode == "progress" and not (isinstance(progress, (int, float)) and 0 < progress < 100):
            continue
        results.append({"media": card, "season": season_no, "episode": number, "date": date,
                        "progress": round(progress, 1) if mode == "progress" else 100})
    results.sort(key=lambda item: item["date"], reverse=True)
    return results[:100]


def _tracking_target(params):
    media = params["media"]
    key, kind = media["key"], media["type"]
    if kind not in ("movie", "series") or not _MEDIA.fullmatch(key):
        raise ServiceError("此影片没有可用的追踪编号。")
    ids = {"imdb": key} if key.startswith("tt") else {"tmdb": int(key[5:])}
    return ("show" if kind == "series" else "movie"), {"ids": ids}


def _watchlist(account, params, cancel):
    kind, item = _tracking_target(params)
    action = params["action"]
    if action not in ("add", "remove") or params.get("confirmed") is not True:
        raise ServiceError("请确认本次片单更改。")
    if account["provider"] == "simkl":
        # Simkl's removal API also deletes history. Never use it for a list edit.
        if action != "add":
            raise ServiceError("Simkl 仅支持加入计划观看。")
        path = "/sync/add-to-list"
        item["to"] = "plantowatch"
    else:
        path = "/sync/watchlist" + ("/remove" if action == "remove" else "")
    bucket = kind + "s"
    response = _api(account, path, cancel, body={bucket: [item]})
    if (response.get("not_found") or {}).get(bucket):
        raise ServiceError("服务没有匹配到这部影片。")
    fields = ("added", "existing", "updated") if action == "add" else ("deleted",)
    for field in fields:
        count = (response.get(field) or {}).get(bucket)
        if isinstance(count, list) and count or _size(count):
            return {"result": field}
    raise ServiceError("服务未确认片单变更，请刷新后查看。")


def _scrobble_body(params):
    kind, item = _tracking_target(params)
    progress = params["progress"]
    if type(progress) not in (int, float) or not math.isfinite(progress) or not 0 <= progress <= 100:
        raise ServiceError("播放进度无效。")
    body = {kind: item, "progress": round(progress, 2)}
    if kind == "show":
        season, episode = params["season"], params["episode"]
        if type(season) is not int or type(episode) is not int or not 0 <= season <= 9999 or not 1 <= episode <= 99999:
            raise ServiceError("剧集编号无效。")
        body["episode"] = {"season": season, "number": episode}
    return body


_TORBOX = {"torrents": ("torrent_id", "BT"), "usenet": ("usenet_id", "Usenet"), "webdl": ("web_id", "Web")}


def _cloud_items(account, cancel):
    rows = []
    if account["provider"] == "premiumize":
        data = _api(account, "/item/listall", cancel)
        groups = [("Premiumize", "", "", data["files"])]
    else:
        groups = []
        for category, (_, label) in _TORBOX.items():
            data = _api(account, f"/{category}/mylist", cancel)
            groups.extend((label, category, _key(r["id"]), r.get("files") or []) for r in data if r.get("files"))
    for label, category, owner, files in groups:
        for f in files:
            raw = f.get("short_name") or f.get("name") or f.get("path") or f.get("absolute_path")
            name = _text(raw, 500).replace("\\", "/").split("/")[-1]
            mime = str(f.get("mimetype") or f.get("mime_type") or "")
            if not name or f.get("id") is None or not (_VIDEO.search(name) or mime.startswith("video/")):
                continue
            rows.append({"name": name, "size": _size(f.get("size")), "ref": _key(str(f["id"])),
                         "serviceType": label, "category": category, "owner": owner})
    return rows


def _file_url(account, source, cancel):
    provider = account["provider"]
    if provider in _SERVERS:
        query = {"static": "true", "api_key": account["token"], "deviceId": account["device"]}
        if source.get("mediaSource"):
            query["mediaSourceId"] = source["mediaSource"]
        return f'{account["url"]}/Videos/{source["ref"]}/stream?' + urlencode(query)
    if provider == "premiumize":
        info = _api(account, "/item/details", cancel, query={"id": source["ref"]})
        url = info.get("link")
    else:
        category = source["category"]
        url = _api(account, f"/{category}/requestdl", cancel, query={
            "token": account["token"], _TORBOX[category][0]: source["owner"], "file_id": source["ref"],
            "zip_link": "false", "redirect": "false", "append_name": "false",
        })
    if not url:
        raise ServiceError("暂时无法生成播放地址，请检查文件状态和账户权限。")
    return _url(url, stream=True, local=False).geturl()


def _server_enabled(cfg, provider, kind=None):
    names = [provider + "On", "device" + provider]
    if kind:
        names.append(provider + ("Shows" if kind == "series" else "Films"))
    return provider in cfg["accounts"] and all(cfg.get(key, True) for key in names)


def _state(cfg, persistent):
    selected = cfg["lists"]
    return {
        "persistent": persistent, "library": cfg.get("library", _LOCAL),
        "tracking": {provider: {scope: cfg["accounts"][provider].get(scope, False)
                                for scope in ("progress", "watchlist")}
                     for provider in _SCROBBLERS if provider in cfg["accounts"]},
        "cloudLibrary": cfg.get("cloudLibrary", False),
        **{key: key in cfg["accounts"] for key in (*_BASES, *_SERVERS)},
        **{key: cfg.get(key, True) for key in _SERVER_OPTIONS},
        "lists": [{"id": key, "name": name} for key, name in selected.items()],
        "addons": [{key: item[key] for key in ("id", "name", "version", "enabled")} for item in cfg["addons"]],
    }


class Services:
    """One instance per desktop profile. Configuration objects are replaced atomically."""

    def __init__(self, data: Path):
        self._vault = DesktopVault(data)
        self._plugins = Plugins(self._vault)
        self._lock = threading.RLock()
        self._config = None
        self._closed = False
        self._tickets = OrderedDict()
        self._cache = OrderedDict()
        self._scrobbles = OrderedDict()
        self._write_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="services")

    def close(self):
        with self._lock:
            self._closed = True
            self._plugins.close()
            self._tickets.clear()
            self._cache.clear()
            self._scrobbles.clear()
            self._config = None
            self._pool.shutdown(wait=False, cancel_futures=True)

    def _snapshot(self, cancel):
        _check(cancel)
        with self._lock:
            if self._closed:
                raise CancelledError()
            if self._config is None:
                self._config = self._vault.load("Services") or {"accounts": {}, "addons": [], "lists": {}}
            return self._config

    def _save(self, cfg, new, cancel, revoke=None):
        with self._lock:
            if cfg is not self._snapshot(cancel):
                raise ServiceError("服务配置已变更，请重试。")
            self._vault.save("Services", new)
            self._config = new
            self._cache.clear()
            for key in list(self._scrobbles):
                if key[0] == revoke or not new["accounts"].get(key[0], {}).get("progress"):
                    del self._scrobbles[key]
            for key, (_, owner, source) in list(self._tickets.items()):
                if (owner == revoke or owner in _SERVERS and not _server_enabled(new, owner, source.get("kind"))
                        or owner in _CLOUD and not new.get("cloudLibrary")):
                    del self._tickets[key]
            return self._state(new)

    def _state(self, cfg):
        return {**_state(cfg, self._vault.persistent), "plugins": self._plugins.state()}

    def _ticket(self, provider, item, cfg, cancel):
        with self._lock:
            if cfg is not self._snapshot(cancel):
                raise CancelledError()
            ticket = "svc_" + secrets.token_urlsafe(24)
            self._tickets[ticket] = (time.monotonic() + 7200, provider, item)
            if len(self._tickets) > 4096:
                self._tickets.popitem(last=False)
            return ticket

    def _lookup(self, ticket, cfg, cancel):
        with self._lock:
            _check(cancel)
            if ticket not in self._tickets or self._closed:
                raise ServiceError("播放信息已失效，请刷新媒体库或重新查源。")
            expiry, owner, source = self._tickets[ticket]
            allowed = (owner in _SERVERS and _server_enabled(cfg, owner, source.get("kind"))) or (
                owner in _CLOUD and owner in cfg["accounts"] and cfg.get("cloudLibrary")) or any(
                addon["id"] == owner and addon["enabled"] for addon in cfg["addons"]) or (
                owner.startswith("js_") and self._plugins.allowed(owner, source))
            if expiry < time.monotonic() or not allowed:
                self._tickets.pop(ticket, None)
                raise ServiceError("来源已关闭或过期，请刷新后重试。")
            return owner, source

    def resolve(self, ticket, cancel):
        try:
            cfg = self._snapshot(cancel)
            owner, source = self._lookup(ticket, cfg, cancel)
            if source.get("tv"):
                raise ServiceError("请先选择要播放的剧集。")
            if owner.startswith("js_"):
                stream = validate_stream(source["url"], cancel)
                self._lookup(ticket, cfg, cancel)
                return stream
            if "url" in source:
                return source["url"]
            result = _file_url(cfg["accounts"][owner], source, cancel)
            self._lookup(ticket, cfg, cancel)
            return result
        except (VaultError, PluginError) as exc:
            raise ServiceError(str(exc)) from None
        except _INVALID:
            raise ServiceError("无法解析此片源，请尝试其他来源。") from None

    def dispatch(self, method, p, cancel):
        try:
            cfg = self._snapshot(cancel)
            if method == "svc.state":
                return self._state(cfg)
            if method.startswith("svc.plugin."):
                result = self._plugins.execute(method.removeprefix("svc.plugin."), p, cancel)
                if result is not None:
                    return result
                with self._lock:
                    self._cache.clear()
                    for key, (_, owner, _) in list(self._tickets.items()):
                        if owner.startswith("js_"):
                            del self._tickets[key]
                    return self._state(self._snapshot(cancel))
            if method == "svc.sources":
                return self._sources(cfg, p, cancel)
            if method == "svc.library":
                return self._library(cfg, p, cancel)
            if method == "svc.ratings":
                from . import catalog
                account = cfg["accounts"].get("mdblist")
                if not account:
                    raise ServiceError("请先连接 MDBList。")
                return catalog.ratings(p, cancel, lambda path: _api(account, path, cancel,
                                                                    query={"append_to_response": "keyword"}))
            if method in ("svc.history", "svc.watchlist", "svc.scrobble"):
                return self._tracking(cfg, method, p, cancel)
            if method in ("svc.files", "svc.poster"):
                owner, source = self._lookup(p["id"], cfg, cancel)
                if owner not in _SERVERS:
                    raise ServiceError("此操作仅适用于媒体服务器。")
                if method == "svc.poster":
                    return _api(cfg["accounts"][owner], f'/Items/{source["ref"]}/Images/Primary', cancel, image=True,
                                query={"MaxWidth": 300, "Quality": 80, "Format": "Jpg"})
                if not source.get("tv"):
                    raise ServiceError("请选择一部剧集。")
                rows = _episodes(cfg["accounts"][owner], source["ref"], cancel)
                return [self._source(cfg, owner, _SERVERS[owner], _server_source(r), "series", cancel) for r in rows]
            return self._settings(cfg, method, p, cancel)
        except (VaultError, PluginError) as exc:
            raise ServiceError(str(exc)) from None
        except _INVALID:
            raise ServiceError("服务配置或返回数据无效，请检查后重试。") from None

    def _settings(self, cfg, method, p, cancel):
        updated = deepcopy(cfg)
        accounts, addons = updated["accounts"], updated["addons"]
        provider = p.get("provider")
        account = accounts.get(provider)
        revoke = None
        if method == "svc.connect":
            if provider in _CLOUD and not _CLOUD.keys() & accounts.keys():
                updated["cloudLibrary"] = True
            accounts[provider] = _connect(provider, p, cancel)
            if provider == "mdblist":
                updated["lists"] = {}
            revoke = provider
        elif method == "svc.disconnect" and account:
            del accounts[provider]
            if provider in _SERVERS:
                for key in _SERVER_OPTIONS:
                    if provider in key:
                        updated.pop(key, None)
            if provider == "mdblist":
                updated["lists"] = {}
            if provider in _CLOUD and not _CLOUD.keys() & accounts.keys():
                updated["cloudLibrary"] = False
            if provider in _TRACKERS and updated.get("library") == _TRACKERS[provider]:
                updated["library"] = _LOCAL
            revoke = provider
        elif method == "svc.test" and account:
            _identify(account, cancel)
            return self._state(cfg)
        elif method == "svc.sharing" and account and provider in _SCROBBLERS:
            scope, enabled = p["scope"], p["enabled"]
            if (scope not in ("progress", "watchlist") or type(enabled) is not bool or
                    enabled and p.get("consent") is not True):
                raise ServiceError("请先确认开启此项追踪功能。")
            account[scope] = enabled
        elif method in ("svc.lists", "svc.select") and "mdblist" in accounts:
            available = _lists(accounts["mdblist"], cancel)
            if method == "svc.lists":
                return [{"id": key, "name": name} for key, name in available.items()]
            if not isinstance(p["ids"], list) or not set(p["ids"]).issubset(available):
                raise ServiceError("片单已变更，请重新选择。")
            updated["lists"] = {key: available[key] for key in p["ids"]}
        elif method == "svc.set":
            key, value = p["key"], p["value"]
            if key == "library" and (value == _LOCAL or any(
                    value == name and name_id in accounts for name_id, name in _TRACKERS.items())):
                updated[key] = value
            elif key == "cloudLibrary" and _CLOUD.keys() & accounts.keys() and isinstance(value, bool):
                updated[key] = value
            elif key in _SERVER_OPTIONS and isinstance(value, bool):
                server = next(k for k in _SERVERS if k in key)
                if server not in accounts:
                    raise ServiceError("请先连接媒体服务器。")
                updated[key] = value
                if not (updated.get(server + "Films", True) or updated.get(server + "Shows", True)):
                    raise ServiceError("请至少保留一种媒体类型，也可以直接关闭服务器。")
            else:
                raise ServiceError("请先连接相应服务。")
        elif method == "svc.install":
            addon = _manifest(p.get("url", ""), cancel)
            if any(a["id"] == addon["id"] for a in addons):
                raise ServiceError("此扩展已经安装。")
            if len(addons) >= 20:
                raise ServiceError("最多可安装 20 个扩展，请先移除不需要的扩展。")
            addons.append(addon)
        elif method in ("svc.enable", "svc.uninstall"):
            found = next((a for a in addons if a["id"] == p.get("id")), None)
            if not found:
                raise ServiceError("扩展已移除。")
            if method == "svc.uninstall":
                addons.remove(found)
            elif isinstance(p.get("enabled"), bool):
                found["enabled"] = p["enabled"]
            else:
                raise ServiceError("无效的扩展状态。")
            revoke = found["id"]
        elif method == "svc.clear":
            with self._lock:
                self._cache.clear()
            return self._state(cfg)
        else:
            raise ServiceError("请先连接有效的服务。")
        return self._save(cfg, updated, cancel, revoke)

    def _tracking(self, cfg, method, p, cancel):
        provider = p["provider"]
        account = cfg["accounts"].get(provider)
        if provider not in _SCROBBLERS or not account:
            raise ServiceError("请先连接追踪账户。")
        if method == "svc.history":
            if p["mode"] not in ("history", "progress"):
                raise ServiceError("请选择有效的历史记录类型。")
            return _tracker_history(account, p["mode"], cancel)
        scope = "watchlist" if method == "svc.watchlist" else "progress"
        with self._write_lock:
            if cfg is not self._snapshot(cancel) or account.get(scope) is not True:
                raise ServiceError("请先在追踪设置中开启相应的写入权限。")
            if scope == "watchlist":
                result = _watchlist(account, p, cancel)
                with self._lock:
                    self._cache.pop((provider, ""), None)
                return result
            phase = p["phase"]
            if phase not in ("start", "pause", "stop"):
                raise ServiceError("无法识别此播放状态。")
            if phase == "pause" and provider == "trakt":
                phase = "stop"
            key = (provider, _key(p["session"]))
            body = _scrobble_body(p)
            with self._lock:
                previous = self._scrobbles.get(key)
                if previous and (previous["complete"] or previous["phase"] == phase and
                                 (phase == "start" or previous["progress"] == body["progress"])):
                    return {"duplicate": True, "complete": previous["complete"]}
            response = _api(account, "/scrobble/" + phase, cancel, body=body)
            if response.get("action") not in ("start", "pause", "scrobble", "stop"):
                raise ServiceError("服务未确认本次进度上报。")
            complete = response["action"] == "scrobble" or (phase == "stop" and body["progress"] >= 80)
            with self._lock:
                if cfg is self._snapshot(cancel):
                    self._scrobbles[key] = {"phase": phase, "progress": body["progress"], "complete": complete}
                    if len(self._scrobbles) > 64:
                        self._scrobbles.popitem(last=False)
                    self._cache.pop((provider, ""), None)
            return {"complete": complete}

    def _cached(self, key, cfg, cancel, refresh, fetch):
        with self._lock:
            hit = self._cache.get(key)
            if not refresh and hit and hit[0] > time.monotonic():
                return hit[1]
        result = fetch()
        with self._lock:
            if cfg is not self._snapshot(cancel):
                raise CancelledError()
            self._cache[key] = (time.monotonic() + 90, result)
            if len(self._cache) > 24:
                self._cache.popitem(last=False)
        return result

    def _source(self, cfg, owner, name, item, kind, cancel):
        return {"provider": "extension", "ticket": self._ticket(owner, {**item, "kind": kind}, cfg, cancel),
                "id": _digest(owner, item.get("ref") or item.get("url")), "addonName": name,
                **{k: item[k] for k in ("name", "label", "size", "resolution", "season", "episode") if k in item}}

    def _sources(self, cfg, p, cancel):
        media = p["media"]
        key, kind = media["key"], media["type"]
        season, episode = int(p.get("season", 1)), int(p.get("episode", 1))
        if (not _MEDIA.fullmatch(key) or kind not in ("movie", "series")
                or kind == "series" and (not 0 <= season <= 9999 or not 1 <= episode <= 99999)):
            raise ServiceError("请选择有效的影片和集数。")
        jobs = [(k, v, cfg["accounts"][k]) for k, v in _SERVERS.items() if _server_enabled(cfg, k, kind)]
        jobs.extend((a["id"], a["name"], a) for a in cfg["addons"] if a["enabled"] and kind in a["streams"])
        plugins = self._plugins.active(kind) if key.startswith("tmdb:") else []
        jobs.extend((p["id"], p["name"], p) for p in plugins)
        if not jobs:
            return []

        def fetch():
            keys = [key]
            if key.startswith("tmdb:") and any("streams" in obj and
                    any("tt".startswith(s) for s in obj["streams"][kind]) for owner, _, obj in jobs):
                try:
                    meta = engine.metadata(engine.META, kind, key, int(time.time() // 1800))
                    imdb = meta.get("imdb_id")
                    if isinstance(imdb, str) and re.fullmatch(r"tt[0-9]{1,12}", imdb):
                        keys.insert(0, imdb)
                except _INVALID + _NETWORK + (RuntimeError,):
                    pass
            _check(cancel)
            with self._lock:
                if self._closed:
                    raise CancelledError()
                titles = tuple(dict.fromkeys(_text(media.get(k)) for k in ("name", "en")))
                tasks = {}
                for owner, name, obj in jobs:
                    args = (obj, kind, keys, season, episode, cancel)
                    if owner in _SERVERS:
                        future = self._pool.submit(_match_server, *args, titles)
                    elif owner.startswith("js_"):
                        future = self._pool.submit(self._plugins.streams, obj, kind, key, season, episode, cancel)
                    else:
                        future = self._pool.submit(_streams, *args)
                    tasks[future] = (owner, name)
            results, errors, pending = {}, [], set(tasks)
            try:
                while pending:
                    if cfg is not self._snapshot(cancel):
                        raise CancelledError()
                    done, pending = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                    for task in done:
                        owner, name = tasks[task]
                        try:
                            results[owner] = [self._source(cfg, owner, name, row, kind, cancel) for row in task.result()]
                        except (ServiceError, PluginError) as exc:
                            errors.append(ServiceError(str(exc)))
                        except _INVALID:
                            errors.append(ServiceError("扩展返回了无效的片源数据。"))
            finally:
                for task in pending:
                    task.cancel()
            items = [r for owner, _, _ in jobs for r in results.get(owner, [])]
            if not items and errors:
                raise errors[0]
            return items

        snapshot = tuple((p["id"], p["sha256"]) for p in plugins)
        return self._cached(("sources", kind, key, season, episode, snapshot), cfg, cancel, p.get("refresh"), fetch)

    def _media(self, cfg, provider, source, cancel):
        ident = _digest(provider, source.get("category"), source.get("owner"), source["ref"])
        tv = bool(source.get("tv"))
        return {"id": "service_" + provider + "_" + ident, "key": "", "provider": provider, "tv": tv,
                "serviceId": self._ticket(provider, source, cfg, cancel), "serviceType": source.get("serviceType", ""),
                "type": "series" if tv else "movie", "name": source["name"], "year": source.get("year", ""),
                "size": source.get("size", 0), "en": "", "poster": "", "bg": "", "still": "",
                "hasPoster": source.get("hasPoster", False), "desc": source.get("desc", "")}

    def _library(self, cfg, p, cancel):
        provider = p["provider"]
        account = cfg["accounts"].get(provider)
        kind = p.get("type", "all")
        query = _text(p.get("query"), 80)
        start = min(_size(p.get("offset")), 1000000)
        limit = min(100, max(1, _size(p.get("limit", 48))))
        if not account or kind not in ("all", "movie", "series"):
            raise ServiceError("请先选择已连接的服务。")
        if provider in _SERVERS:
            kinds = [k for k in ("movie", "series") if kind in ("all", k) and _server_enabled(cfg, provider, k)]
            if not kinds:
                raise ServiceError("请先启用对应的服务器和媒体类型。")
            params = {"IncludeItemTypes": ",".join(k.title() for k in kinds), "StartIndex": start, "Limit": limit,
                      "EnableImages": "true", "ImageTypeLimit": 1, "EnableImageTypes": "Primary"}
            if query:
                params["SearchTerm"] = query
            data = _server_items(account, cancel, params)
            items = []
            for row in data["Items"]:
                actual = row["Type"].lower()
                if actual not in kinds:
                    continue
                source = _server_source(row)
                source.update(tv=actual == "series", kind=actual, year=str(row.get("ProductionYear") or "")[:4],
                              hasPoster=bool((row.get("ImageTags") or {}).get("Primary")),
                              desc=_text(row.get("Overview"), 600), serviceType="剧集" if actual == "series" else "电影")
                items.append(self._media(cfg, provider, source, cancel))
            return {"items": items, "total": _size(data.get("TotalRecordCount", len(items)))}

        list_id = p.get("list", "")
        refresh = not start and not query
        if provider in _CLOUD:
            if not cfg.get("cloudLibrary"):
                raise ServiceError("请先启用云媒体库。")
            rows = self._cached((provider,), cfg, cancel, refresh, lambda: _cloud_items(account, cancel))
            if p.get("category"):
                rows = [r for r in rows if r["serviceType"] == p["category"]]
        else:
            if provider == "mdblist" and list_id not in cfg["lists"]:
                raise ServiceError("请先选择要显示的 MDBList 片单。")
            rows = self._cached((provider, list_id), cfg, cancel, refresh,
                                lambda: _tracker_items(account, list_id, cancel))
        filtered = [row for row in rows if (provider in _CLOUD or kind in ("all", row["type"])) and
                    query.casefold() in row["name"].casefold()]
        page = filtered[start:start + limit]
        if provider in _CLOUD:
            page = [self._media(cfg, provider, row, cancel) for row in page]
        return {"items": page, "total": len(filtered)}

