"""Nuvio JS sources. Only a disposable, network-disabled WebEngine worker executes provider code."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import json
import os
import re
import secrets
import socket
import ssl
import sys
import threading
import time
from urllib.parse import urljoin, urlsplit

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
)

from . import VERSION


class PluginError(Exception):
    code = "plugin"


_MAX_RESPONSE = 1024 * 1024
_MAX_SCRIPT = 1024 * 1024
_TIMEOUT = 12.0
_SANDBOX = None
_INVALID = (ValueError, TypeError, AttributeError, LookupError, OverflowError, RecursionError)


def _check(cancel):
    if cancel.is_set():
        raise CancelledError()


def _url(value):
    try:
        if not isinstance(value, str) or not 1 <= len(value) <= 8192 or re.search(r"[\x00-\x20\\\x7f]", value):
            raise ValueError()
        url = urlsplit(value)
        host = (url.hostname or "").lower()
        if (url.scheme != "https" or not host or url.port not in (443, None) or
                url.username is not None or url.fragment or "%" in host):
            raise ValueError()
        try:
            addr = ip_address(host)
        except ValueError:
            if (not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z][a-z0-9-]*", host) or
                    host.endswith((".localhost", ".local", ".internal", ".home.arpa"))):
                raise ValueError() from None
        else:
            if not _public_ip(addr):
                raise ValueError()
        return url
    except ValueError:
        raise PluginError("插件仅支持公开的 HTTPS 地址和标准端口。") from None


def _public_ip(addr):
    return (addr.is_global and not addr.is_multicast and not addr.is_reserved and
            not addr.is_unspecified and not addr.is_loopback and not addr.is_link_local)


def _address(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or not all(_public_ip(ip_address(row[4][0])) for row in addresses):
        raise PluginError("插件不能访问本机或私有网络。")
    # Connect to exactly the approved address, retaining the original TLS server name.
    return addresses[0][4][0]


def validate_stream(url, cancel):
    _check(cancel)
    try:
        _address(_url(url).hostname)
        _check(cancel)
    except (OSError, ValueError):
        raise PluginError("无法验证此插件的播放地址。") from None
    return url


class _PublicConnection(HTTPSConnection):
    def connect(self):
        raw = socket.create_connection((_address(self.host), 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def _read(value, cancel, limit=_MAX_RESPONSE):
    _check(cancel)
    url = _url(value)
    conn = _PublicConnection(url.hostname, timeout=6, context=ssl.create_default_context())
    try:
        path = url.path or "/"
        if url.query:
            path += "?" + url.query
        conn.request("GET", path, headers={"User-Agent": f"CloudTV/{VERSION}", "Accept-Encoding": "identity"})
        reply = conn.getresponse()
        # Never follow redirections or reuse cookies, authentication headers, or application proxies.
        if reply.status != 200:
            raise PluginError(f"插件请求失败（HTTP {reply.status}），请检查最终地址。")
        if reply.getheader("Content-Encoding", "identity").lower() != "identity":
            raise PluginError("暂不支持此插件的响应编码。")
        data = reply.read(limit + 1)
        _check(cancel)
        if len(data) > limit:
            raise PluginError("插件响应超过大小限制。")
        return data.decode("utf-8")
    except (HTTPException, OSError, UnicodeError, ValueError):
        _check(cancel)
        raise PluginError("无法读取插件数据，请检查网络和服务器证书。") from None
    finally:
        conn.close()


# The host document contains no provider code. A blob worker inherits the document's
# CSP and has no window, native WebChannel, persistent storage or direct network access.
_DOCUMENT = """<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; connect-src 'none';
script-src 'none'; worker-src blob:; base-uri 'none'; form-action 'none'; frame-src 'none'">
<title>CloudTV</title>"""

_WORKER = r"""
const module={exports:{}},exports=module.exports;
const send=self.postMessage.bind(self), requests=new Map();
let serial=0;
self.addEventListener('message',({data})=>{
 const pending=requests.get(data.id);
 if(!pending)return;
 requests.delete(data.id);
 if(data.error)pending.reject(new Error("HTTPS request failed"));
 else pending.resolve(new Response(data.text,{status:200}));
});
for (const name of ['Worker','SharedWorker','XMLHttpRequest','WebSocket','WebTransport','EventSource','importScripts'])
 Object.defineProperty(self,name,{value:undefined,writable:false,configurable:false});
Object.defineProperty(self,'fetch',{value:(input,options={})=>new Promise((resolve,reject)=>{
 const url=typeof input==='string'?input:input?.url||input?.href;
 if(typeof url!=='string'||url.length>8192||String(options.method||input?.method||'GET').toUpperCase()!=='GET'||
    options.body||options.credentials==='include'||serial>=8)return reject(new Error('Unsupported request'));
 requests.set(++serial,{resolve,reject});
 send(JSON.stringify({op:'fetch',id:serial,url}));
}),writable:false,configurable:false});
(async function(){
"""
_END = r"""
 const entry=module.exports.getStreams||globalThis.getStreams||(typeof getStreams==='function'&&getStreams);
 if(typeof entry!=='function')throw new Error();
 const data=await entry(...__arguments);
 send(JSON.stringify({op:'done',rows:Array.isArray(data)?data.slice(0,100):[]}));
})().catch(()=>send('{"op":"error"}'));
"""

_BOOT = r"""
(source=>{
 const messages=[];
 const worker=new Worker(URL.createObjectURL(new Blob([source],{type:'text/javascript'})));
 worker.onerror=e=>{e.preventDefault();messages.push('{"op":"error"}')};
 worker.onmessage=({data})=>{
  if(typeof data==='string'&&data.length<=256*1024&&messages.length<12)messages.push(data);
  else {worker.terminate();messages.splice(0,messages.length,'{"op":"error"}')}
 };
 window.poll=()=>messages.shift()||'';
 window.deliver=data=>worker.postMessage(data);
 window.stopPlugin=()=>worker.terminate();
 return true;
})
"""


class _DenyNetwork(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, request):
        scheme = request.requestUrl().scheme()
        types = QWebEngineUrlRequestInfo.ResourceType
        permitted = (scheme == "data" and request.resourceType() == types.ResourceTypeMainFrame or
                     scheme == "blob" and request.resourceType() == types.ResourceTypeWorker)
        request.block(not permitted)


class _PrivatePage(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, main_frame):
        return main_frame and url.scheme() == "data"

    def createWindow(self, kind):
        return None

    def javaScriptConsoleMessage(self, *args):
        # Never log provider output, which could contain signed addresses.
        pass


class _Work:
    def __init__(self, code, args, cancel, timeout):
        self.source = "const __arguments=" + json.dumps(args) + ";\n" + _WORKER + code + "\n" + _END
        self.deadline = time.monotonic() + timeout
        self.cancel = cancel
        self.done = threading.Event()
        self.rows = None
        self.error = None


class _Invocation(QObject):
    def __init__(self, owner, work):
        super().__init__(owner)
        self.owner = owner
        self.work = work
        self.ready = self.polling = False
        self.requests = {}
        self.serial = 0
        self.profile = QWebEngineProfile(self)
        if not self.profile.isOffTheRecord():
            raise PluginError("无法创建独立的插件环境。")
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self.profile.downloadRequested.connect(lambda request: request.cancel())
        self.interceptor = _DenyNetwork(self.profile)
        self.profile.setUrlRequestInterceptor(self.interceptor)
        self.page = _PrivatePage(self.profile, self)
        settings = self.page.settings()
        settings.setUnknownUrlSchemePolicy(QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes)
        for name in ("AutoLoadImages", "AutoLoadIconsForPage", "JavascriptCanOpenWindows", "JavascriptCanPaste",
                     "JavascriptCanAccessClipboard", "LocalStorageEnabled", "LocalContentCanAccessRemoteUrls",
                     "LocalContentCanAccessFileUrls", "HyperlinkAuditingEnabled", "PluginsEnabled", "WebGLEnabled",
                     "ScreenCaptureEnabled", "DnsPrefetchEnabled", "AllowRunningInsecureContent", "PdfViewerEnabled",
                     "NavigateOnDropEnabled", "FullScreenSupportEnabled", "ReadingFromCanvasEnabled"):
            settings.setAttribute(getattr(QWebEngineSettings.WebAttribute, name), False)
        self.page.permissionRequested.connect(lambda permission: permission.deny())
        self.page.renderProcessTerminated.connect(lambda *_: self.finish(error=PluginError("插件运行已中止。")))
        self.page.loadFinished.connect(self._load)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(35)
        self.page.setHtml(_DOCUMENT)

    def _load(self, ok):
        if self.work.done.is_set():
            return
        if not ok:
            self.finish(error=PluginError("无法载入插件环境。"))
            return
        # Provider source is transported as a JSON string. Only the isolated worker parses it as code.
        self.page.runJavaScript(_BOOT + "(" + json.dumps(self.work.source) + ")", self._started)

    def _started(self, ok):
        if self.work.done.is_set():
            return
        if ok is not True:
            self.finish(error=PluginError("无法启动插件进程。"))
        else:
            self.ready = True

    def tick(self):
        if self.work.cancel.is_set():
            self.finish(error=CancelledError())
        elif time.monotonic() >= self.work.deadline:
            self.finish(error=PluginError("插件执行超时。"))
        elif self.ready:
            for key, future in list(self.requests.items()):
                if future.done():
                    del self.requests[key]
                    try:
                        reply = {"id": key, "text": future.result()}
                    except (CancelledError, PluginError):
                        reply = {"id": key, "error": True}
                    self.page.runJavaScript("window.deliver(" + json.dumps(reply) + ")")
            if not self.polling:
                self.polling = True
                self.page.runJavaScript("window.poll()", self._receive)

    def _receive(self, raw):
        self.polling = False
        if self.work.done.is_set() or not raw:
            return
        try:
            doc = json.loads(raw)
            if doc["op"] == "done" and isinstance(doc["rows"], list):
                self.finish(rows=doc["rows"][:100])
                return
            if doc["op"] == "fetch" and self.serial < 8 and doc.get("id") == self.serial + 1:
                self.serial += 1
                self.requests[self.serial] = self.owner.pool.submit(_read, doc["url"], self.work.cancel)
                return
        except _INVALID:
            pass
        self.finish(error=PluginError("插件未返回有效结果，或使用了不支持的接口。"))

    def finish(self, rows=None, error=None):
        if self.work.done.is_set():
            return
        self.timer.stop()
        self.work.rows, self.work.error = rows, error
        self.work.done.set()
        self.owner.active.discard(self)
        for future in self.requests.values():
            future.cancel()
        if self.ready:
            self.page.runJavaScript("window.stopPlugin()")
        self.page.destroyed.connect(self.deleteLater)
        self.page.deleteLater()


class _Sandbox(QObject):
    start = Signal(object)

    def __init__(self, app):
        super().__init__(app)
        self.active = set()
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="plugin-https")
        self.start.connect(self._start, Qt.ConnectionType.QueuedConnection)
        app.aboutToQuit.connect(self.close)

    @Slot(object)
    def _start(self, work):
        if work.cancel.is_set() or time.monotonic() >= work.deadline:
            work.error = CancelledError()
            work.done.set()
            return
        try:
            self.active.add(_Invocation(self, work))
        except (RuntimeError, PluginError):
            work.error = PluginError("插件环境不可用。")
            work.done.set()

    @Slot()
    def close(self):
        global _SANDBOX
        _SANDBOX = None
        for invocation in list(self.active):
            invocation.finish(error=CancelledError())
        self.pool.shutdown(wait=False, cancel_futures=True)


def register_sandbox(app):
    """Called once on the QApplication thread before creating the desktop window."""
    global _SANDBOX
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "") + " " + " ".join(sys.argv)
    if os.environ.get("QTWEBENGINE_DISABLE_SANDBOX") or any(
            flag in flags for flag in ("--no-sandbox", "--single-process", "--disable-web-security")):
        return
    if _SANDBOX is None:
        _SANDBOX = _Sandbox(app)


def _run(code, args, cancel, timeout=_TIMEOUT):
    _check(cancel)
    sandbox = _SANDBOX
    if sandbox is None or QThread.currentThread() == sandbox.thread():
        raise PluginError("插件隔离环境不可用，请检查桌面运行环境。")
    work = _Work(code, args, cancel, timeout)
    sandbox.start.emit(work)
    while not work.done.wait(0.05):
        _check(cancel)
        if time.monotonic() > work.deadline + 0.5:
            raise PluginError("插件执行超时。")
    if work.error:
        raise work.error
    return work.rows


def _digest(value):
    return sha256(value.encode()).hexdigest()


def _name(value, limit=80):
    if not isinstance(value, str) or "://" in value:
        return ""
    return " ".join(value.split())[:limit]


def _manifest_url(value):
    url = _url(value.strip())
    path = url.path.rstrip("/")
    if not path.lower().endswith(".json"):
        path += "/manifest.json"
    return url._replace(path=path).geturl()


def _provider(repo, entry, cancel):
    src = entry["filename"]
    if not isinstance(src, str) or not src:
        raise PluginError("提供者脚本地址为空。")
    address = _url(urljoin(repo["url"], src))
    if not address.path.lower().endswith(".js"):
        raise PluginError("此仓库包含不支持的脚本格式，仅支持 Nuvio JS。")
    code = _read(address.geturl(), cancel, _MAX_SCRIPT)
    digest = _digest(code)
    if not code.strip() or code.lstrip().startswith("<"):
        raise PluginError("仓库没有返回有效的 JavaScript 文件。")
    if "sha256" in entry and str(entry["sha256"]).lower() != digest:
        raise PluginError("脚本与仓库声明的 SHA-256 不匹配，已停止安装。")
    types = {v.lower() for v in entry.get("supportedTypes", ["movie", "tv"])}
    modes = {}
    if "movie" in types:
        modes["movie"] = "movie"
    if types.intersection(("tv", "series", "show", "other")):
        modes["series"] = "series" if "series" in types else "tv"
    platforms = {"desktop", "all", "macos" if sys.platform == "darwin" else "windows" if sys.platform == "win32" else "linux"}
    supported = {k.lower() for k in entry.get("supportedPlatforms") or []}
    disabled = {k.lower() for k in entry.get("disabledPlatforms") or []}
    compatible = bool(modes and (not supported or platforms & supported) and not platforms & disabled)
    return {"id": "js_" + _digest(repo["id"] + ":" + entry["id"])[:24],
            "name": _name(entry["name"]), "version": _name(entry.get("version"), 32),
            "modes": modes, "origin": address.hostname, "sha256": digest,
            "available": compatible and entry.get("enabled", True) is True, "enabled": False, "source": code}


def _repository(value, cancel):
    url = _manifest_url(value)
    data = json.loads(_read(url, cancel, 256 * 1024))
    if not isinstance(data, dict) or "pluginLists" in data:
        raise PluginError("此仓库不是 Nuvio JS 格式，桌面端不支持 Android DEX。")
    entries = data.get("scrapers")
    if not _name(data.get("name")) or not isinstance(entries, list) or not entries:
        raise PluginError("仓库清单无效或没有提供者。")
    if len(entries) > 64:
        raise PluginError("单个仓库最多支持 64 个提供者。")
    ids = [_name(x.get("id"), 120) for x in entries]
    if any(not k for k in ids) or len(ids) != len(set(ids)) or not all(_name(r.get("name")) for r in entries):
        raise PluginError("提供者没有名称或编号重复。")
    repo = {"id": _digest(url)[:24], "url": url, "origin": urlsplit(url).hostname,
            "name": _name(data["name"]), "version": _name(data.get("version"), 32),
            "author": _name(data.get("author")), "providers": []}
    total = 0
    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="plugin-install")
    try:
        requests = [pool.submit(_provider, repo, entry, cancel) for entry in entries]
        for request in requests:
            _check(cancel)
            provider = request.result()
            total += len(provider["source"].encode())
            if total > 8 * _MAX_SCRIPT:
                raise PluginError("仓库脚本总量超过 8 MB，已停止安装。")
            repo["providers"].append(provider)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return repo


def _summary(repo):
    public = {k: repo[k] for k in ("id", "name", "version", "author", "origin")}
    public["providers"] = [{k: p[k] for k in ("id", "name", "version", "available", "enabled", "sha256", "origin")}
                           for p in repo["providers"]]
    return public


def _bytes(size):
    if type(size) in (int, float) and 0 < size < 2**53:
        return int(size)
    match = re.fullmatch(r"(\d{1,12}(?:\.\d{1,5})?)\s*([KMGT]?)I?B", str(size).strip(), re.I)
    if not match:
        return 0
    return min(int(float(match[1]) * 1024 ** "_KMGT".index(match[2].upper() or "_")), 2**53 - 1)


def _results(rows, provider):
    result = []
    for data in rows:
        if not isinstance(data, dict) or data.get("headers") or data.get("infoHash"):
            continue
        try:
            stream = _url(data.get("url")).geturl()
        except PluginError:
            continue
        result.append({"name": _name(data.get("title")) or _name(data.get("name")) or provider["name"],
                       "label": _name(data.get("language")) or _name(data.get("name")),
                       "resolution": _name(str(data.get("quality") or ""), 24), "size": _bytes(data.get("size")),
                       "url": stream, "pluginHash": provider["sha256"]})
    return result


class Plugins:
    """A confirmed snapshot, not a remote script URL, defines what the user authorized."""
    def __init__(self, vault):
        self.vault = vault
        self._lock = threading.RLock()
        self._cfg = None
        self._preview = None
        self._closed = threading.Event()

    def close(self):
        self._closed.set()
        with self._lock:
            self._cfg = self._preview = None

    def _load(self):
        _check(self._closed)
        if self._cfg is None:
            self._cfg = self.vault.load("NuvioPlugins") or {"enabled": False, "group": True, "repos": []}
        return self._cfg

    def state(self):
        with self._lock:
            cfg = self._load()
            return {"enabled": cfg["enabled"], "group": cfg["group"], "available": _SANDBOX is not None,
                    "repos": [_summary(repo) for repo in cfg["repos"]]}

    def execute(self, method, params, cancel):
        try:
            return self._execute(method, params, cancel)
        except _INVALID:
            raise PluginError("仓库信息不完整，请检查清单和脚本地址。") from None

    def _execute(self, method, params, cancel):
        _check(cancel)
        with self._lock:
            current = self._load()
            repos = list(current["repos"])
            existing = next((r for r in repos if r["id"] == params.get("id")), None)
        if method == "preview":
            if params.get("id") and not existing:
                raise PluginError("仓库已移除。")
            repo = _repository(existing["url"] if existing else params["url"], cancel)
            if not existing and any(r["id"] == repo["id"] for r in repos):
                raise PluginError("仓库已安装，请使用检查更新。")
            if existing:
                previous = {p["id"]: p for p in existing["providers"]}
                for p in repo["providers"]:
                    old = previous.get(p["id"])
                    if old and old["sha256"] == p["sha256"] and old["modes"] == p["modes"] and p["available"]:
                        p["enabled"] = old["enabled"]
            with self._lock:
                _check(cancel)
                if current is not self._load():
                    raise PluginError("插件设置已变化，请重新检查仓库。")
                token = secrets.token_urlsafe(24)
                self._preview = token, time.monotonic() + 600, repo
                return {"token": token, "repo": _summary(repo), "update": bool(existing)}
        with self._lock:
            _check(cancel)
            if current is not self._load():
                raise PluginError("插件设置已变化，请刷新重试。")
            new = {**current, "repos": repos}
            if method == "confirm":
                if (not self._preview or self._preview[0] != params.get("token") or
                        self._preview[1] < time.monotonic() or params.get("confirmed") is not True):
                    raise PluginError("仓库确认已失效，请重新读取。")
                repo = self._preview[2]
                index = next((i for i, r in enumerate(repos) if r["id"] == repo["id"]), len(repos))
                repos[index:index + 1] = [repo]
            elif method == "remove" and existing and params.get("confirmed") is True:
                repos.remove(existing)
            elif method in ("enabled", "group", "provider") and type(params.get("value")) is bool:
                value = params["value"]
                if method != "group" and value and (params.get("consent") is not True or _SANDBOX is None):
                    raise PluginError("启用插件需要运行环境可用并明确同意。")
                if method == "provider":
                    found = False
                    for index, repo in enumerate(repos):
                        for p in repo["providers"]:
                            if p["id"] == params["id"] and p["available"]:
                                if value and (not new["enabled"] or p["sha256"] != params.get("sha256")):
                                    raise PluginError("请启用插件后确认当前脚本的校验值。")
                                providers = [{**a, "enabled": value} if a is p else a for a in repo["providers"]]
                                repos[index] = {**repo, "providers": providers}
                                found = True
                    if not found:
                        raise PluginError("此提供者不可用。")
                else:
                    new[method] = value
            else:
                raise PluginError("请检查插件操作并确认更改。")
            self.vault.save("NuvioPlugins", new)
            self._cfg = new
            self._preview = None

    def active(self, kind):
        with self._lock:
            cfg = self._load()
            if not cfg["enabled"] or not _SANDBOX:
                return []
            return [p for repo in cfg["repos"] for p in repo["providers"]
                    if p["enabled"] and p["available"] and kind in p["modes"]]

    def allowed(self, owner, item):
        return any(p["id"] == owner and p["sha256"] == item["pluginHash"] for p in self.active(item["kind"]))

    def streams(self, provider, kind, key, season, episode, cancel):
        if not re.fullmatch(r"tmdb:[0-9]{1,12}", key):
            return []
        if not any(p is provider for p in self.active(kind)):
            return []
        if _digest(provider["source"]) != provider["sha256"]:
            raise PluginError("脚本校验失败，请重新检查仓库。")
        args = [key[5:], provider["modes"][kind], season if kind == "series" else None,
                episode if kind == "series" else None]
        rows = _run(provider["source"], args, cancel)
        _check(self._closed)
        if not any(p is provider for p in self.active(kind)):
            return []
        return _results(rows, provider)

