"""Use this installation's two provider sessions; share copies are made only on selection."""
import hashlib
import json
import secrets
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
import re
import threading
import time
import urllib.parse
import urllib.request

from search import ShareUnavailable, quark_response, request

BRIDGE = None
ALI_LOCK = threading.Lock()
TRANSFER_LOCK = threading.RLock()
ALI = {}
ALI_TV_LOCK = threading.Lock()
ALI_TV = {}
ALI_TV_QR_LOCK = threading.Lock()
ALI_TV_QR_RETRY_AT = 0
UA = "Mozilla/5.0"
QUARK_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) quark-cloud-drive/2.5.20 Chrome/100.0.4896.160 "
            "Electron/18.3.5.4-b478491100 Safari/537.36 Channel/pckk_other_ch")

class SessionExpired(RuntimeError):
    pass


class TransferPending(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None

def authenticated(url, body, headers, quark=False):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data, {"Content-Type": "application/json",
        "User-Agent": QUARK_UA if quark else UA, **headers})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as response:
            if quark:
                for value in response.headers.get_all("Set-Cookie", []):
                    BRIDGE.updateQuarkCookie(url, value)
            return json.load(response)
    except HTTPError as error:
        if error.code not in (401, 403):
            raise
        error.close()
        raise SessionExpired("网盘连接已失效") from None

def ali_access():
    with ALI_LOCK:
        refresh = str(BRIDGE.aliRefresh() or "")
        if not refresh:
            ALI.clear()
            raise SessionExpired("请先连接阿里云盘")
        if ALI.get("refresh_token") != refresh or ALI.get("valid_until", 0) < time.time() + 120:
            try:
                new = authenticated("https://auth.aliyundrive.com/v2/account/token",
                                    {"refresh_token": refresh, "grant_type": "refresh_token"}, {})
            except HTTPError as error:
                if error.code != 400:
                    raise
                error.close()
                raise SessionExpired("阿里云盘会话已失效") from None
            if not new.get("access_token"):
                raise SessionExpired("阿里云盘会话已失效")
            new["refresh_token"] = new.get("refresh_token") or refresh
            new["valid_until"] = time.time() + int(new.get("expires_in", 7200))
            if refresh != new["refresh_token"] and not BRIDGE.rotateAliRefresh(refresh, new["refresh_token"]):
                raise RuntimeError("阿里云盘连接已更改")
            ALI.clear()
            ALI.update(new)
        return ALI["access_token"]

def verify_ali(refresh):
    with ALI_LOCK:
        new = authenticated("https://auth.aliyundrive.com/v2/account/token",
                            {"refresh_token": refresh, "grant_type": "refresh_token"}, {})
        access = new["access_token"]
        drive = new.get("resource_drive_id") or new["default_drive_id"]
        files = authenticated("https://api.alipan.com/adrive/v3/file/list",
                              {"drive_id": drive, "parent_file_id": "root", "limit": 1},
                              {"Referer": "https://www.alipan.com/", "Authorization": "Bearer " + access})
        if not isinstance(files.get("items"), list):
            raise SessionExpired("阿里云盘会话已失效")
        new["refresh_token"] = new.get("refresh_token") or refresh
        new["valid_until"] = time.time() + int(new.get("expires_in", 7200))
        ALI.clear()
        ALI.update(new)
        return new["refresh_token"]


def drive_id():
    ali_access()
    return ALI.get("resource_drive_id") or ALI["default_drive_id"]

def ali_tv_request(path, body):
    # The TV authorization protocol requires the provider clock and an AES-CBC envelope.
    if not BRIDGE.aliTvConsent():
        raise SessionExpired("请先确认阿里 TV 播放授权服务")
    base = "https://api.extscreen.com"
    stamp = str(int(authenticated(base + "/timestamp", None, {})["data"]["timestamp"]))
    headers = {"akv": "2.8.1496", "apv": "1.4.1", "b": "vivo", "d": str(BRIDGE.aliTvDevice()),
               "m": "V2329A", "n": "V2329A", "mac": "", "wifiMac": "00db00200063", "nonce": "", "t": stamp}
    shift = int(stamp[7:]) % 127 + 1
    unique = dict.fromkeys("".join(headers[k] for k in sorted(headers) if k != "t"))
    transformed = [abs(ord(c) - shift) for c in unique]
    key = hashlib.md5("".join(chr(n + 33 if n < 33 else n) for n in transformed).encode()).hexdigest()
    iv = secrets.token_hex(8)
    headers["sign"] = hashlib.sha256(f"POST-/api{path}-{stamp}-{headers['d']}-{key}".encode()).hexdigest()
    encrypted = str(BRIDGE.aliTvEncrypt(key, iv, json.dumps(body)))
    result = authenticated(base + "/aliyundrive" + path, {"iv": iv, "ciphertext": encrypted}, headers)
    data = result.get("data") or {}
    if not data.get("ciphertext") or not data.get("iv"):
        raise RuntimeError("阿里 TV 授权服务未返回有效结果")
    return json.loads(str(BRIDGE.aliTvDecrypt(key, data["iv"], data["ciphertext"])))


def ali_tv_qr():
    global ALI_TV_QR_RETRY_AT
    with ALI_TV_QR_LOCK:
        if time.monotonic() < ALI_TV_QR_RETRY_AT:
            raise RuntimeError("阿里 TV 授权请求受限（429）")
        try:
            result = ali_tv_request("/v2/qrcode", {"scopes": "user:base,file:all:read", "width": 500, "height": 500})
        except HTTPError as error:
            if error.code != 429:
                raise
            retry = error.headers.get("Retry-After", "") if error.headers else ""
            try:
                seconds = float(int(retry)) if retry.isdecimal() else parsedate_to_datetime(retry).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                seconds = 60
            ALI_TV_QR_RETRY_AT = time.monotonic() + max(1, seconds)
            error.close()
            raise RuntimeError("阿里 TV 授权请求受限（429）") from None
    return json.dumps({"sid": result["sid"], "image": result["qrCodeUrl"]})


def ali_tv_open(path, access, body):
    result = authenticated("https://openapi.alipan.com/adrive/v1.0/" + path, body,
                           {"Authorization": "Bearer " + access})
    if result.get("code"):
        if "token" in str(result["code"]).lower():
            raise SessionExpired("阿里 TV 授权已失效")
        raise RuntimeError("阿里云盘暂不可用")
    return result


def ali_tv_session(tokens):
    access, refresh = tokens.get("access_token"), tokens.get("refresh_token")
    if not access or not refresh:
        raise SessionExpired("阿里 TV 授权已失效")
    return {"access": access, "refresh": refresh,
            "valid_until": time.monotonic() + int(tokens.get("expires_in") or 3600)}


def check_ali_tv_drive(access, web_drive):
    drives = ali_tv_open("user/getDriveInfo", access, {})
    if web_drive not in (drives.get("resource_drive_id"), drives.get("default_drive_id"), drives.get("backup_drive_id")):
        raise SessionExpired("阿里 TV 扫码账号与网页登录账号不同")


def ali_tv_poll(sid):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,511}", sid):
        raise ValueError("无效的阿里 TV 扫码会话")
    result = authenticated(f"https://openapi.alipan.com/oauth/qrcode/{sid}/status", None, {})
    status = result.get("status", "")
    if status == "LoginSuccess":
        web_drive = drive_id()
        with ALI_TV_LOCK:
            session = ali_tv_session(ali_tv_request("/v4/token", {"code": result["authCode"]}))
            check_ali_tv_drive(session["access"], web_drive)
            BRIDGE.saveAliTv(session["refresh"])
            ALI_TV.clear()
            ALI_TV.update(session, drive=web_drive)
    return status


def ali_tv_access():
    web_drive = drive_id()
    with ALI_TV_LOCK:
        refresh = str(BRIDGE.aliTvRefresh() or "")
        if not refresh:
            raise SessionExpired("请先扫码连接阿里 TV 播放")
        if ALI_TV.get("refresh") != refresh or ALI_TV["valid_until"] < time.monotonic() + 120:
            try:
                session = ali_tv_session(ali_tv_request("/v4/token", {"refresh_token": refresh}))
            except HTTPError as error:
                if error.code != 400:
                    raise
                error.close()
                raise SessionExpired("阿里 TV 授权已失效") from None
            # The old refresh token may already be invalid before the drive check returns.
            if session["refresh"] != refresh and not BRIDGE.rotateAliTvRefresh(refresh, session["refresh"]):
                raise SessionExpired("阿里 TV 授权已更改")
            ALI_TV.clear()
            ALI_TV.update(session)
        if ALI_TV.get("drive") != web_drive:
            check_ali_tv_drive(ALI_TV["access"], web_drive)
            ALI_TV["drive"] = web_drive
        return ALI_TV["access"], web_drive


def api(provider, path, body=None, extra=None):
    if provider == "aliyun":
        result = authenticated("https://api.alipan.com/" + path, body,
                               {"Referer": "https://www.alipan.com/", "Authorization": "Bearer " + ali_access(), **(extra or {})})
        if result.get("code"):
            if any(part in str(result["code"]).lower() for part in ("token", "unauthorized", "login")):
                raise SessionExpired("阿里云盘会话已失效")
            raise RuntimeError("阿里云盘暂不可用")
        return result
    host = "drive.quark.cn" if path.startswith(("share/", "task?")) else "drive-pc.quark.cn"
    url = "https://" + host + "/1/clouddrive/" + path + ("&" if "?" in path else "?") + "pr=ucpro&fr=pc"
    cookie = str(BRIDGE.quarkCookie(url) or "")
    if not cookie:
        raise SessionExpired("请先连接夸克网盘")
    result = authenticated(url, body, {"Referer": "https://pan.quark.cn/", "Cookie": cookie}, quark=True)
    if result.get("code") != 0:
        if result.get("status") in (401, 403) or any(part in str(result.get("message", "")).lower() for part in ("登录", "login", "token")):
            raise SessionExpired("夸克网盘会话已失效")
        if path.startswith("share/"):
            quark_response(result)
        raise RuntimeError("夸克网盘暂不可用")
    return result["data"]

def root(provider):
    return "root" if provider == "aliyun" else "0"

def fid(item):
    return item.get("file_id") or item.get("fid")

def name(item):
    return item.get("name") or item.get("file_name") or ""

def isdir(item):
    return item.get("type") == "folder" or item.get("dir") is True

def listing(provider, parent, deadline=None):
    marker = ""
    for page in range(1, 21):
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("Directory listing timed out")
        if provider == "aliyun":
            result = api(provider, "adrive/v3/file/list",
                         {"drive_id": drive_id(), "parent_file_id": parent, "limit": 200, "marker": marker})
            yield from result["items"]
            marker = result.get("next_marker")
            if not marker:
                break
        else:
            items = api(provider, "file/sort?" + urllib.parse.urlencode({"pdir_fid": parent, "_page": page, "_size": 200}))["list"]
            yield from items
            if len(items) < 200:
                break
    else:
        raise RuntimeError("Directory listing is incomplete")

def folder(provider, parent, label, create=False, deadline=None):
    for item in listing(provider, parent, deadline):
        if isdir(item) and name(item) == label:
            return fid(item)
    if not create:
        return None
    if provider == "aliyun":
        return api(provider, "adrive/v2/file/createWithFolders", {"check_name_mode": "refuse", "drive_id": drive_id(),
                   "name": label, "parent_file_id": parent, "type": "folder"})["file_id"]
    return api(provider, "file", {"pdir_fid": parent, "file_name": label, "dir_path": "", "dir_init_lock": False})["fid"]

def transfer(item, key, journal=None, check_active=lambda: None):
    provider = item["provider"]
    if not re.fullmatch("[0-9a-f]{24}", key):
        raise ValueError("Invalid version ID")
    with TRANSFER_LOCK:
        destination = folder(provider, folder(provider, root(provider), "TVCloud", create=True), key, create=True)
        def saved():
            return next((f for f in listing(provider, destination) if not isdir(f) and
                         name(f) == item["name"] and int(f.get("size", 0)) == item["size"]), None)
        check_active()
        task_id = journal(destination, "load") if journal else None
        prior = saved()
        if prior and not (provider == "quark" and task_id and task_id != "starting"):
            return fid(prior), destination, False
        if task_id == "starting":
            raise TransferPending("上一次转存仍在确认，请稍后重试")
        check_active()
        if provider == "aliyun":
            token = request("https://api.alipan.com/v2/share_link/get_share_token",
                            {"share_id": item["share_id"], "share_pwd": item["password"]}).get("share_token")
            if not token:
                raise ShareUnavailable("无法访问分享文件")
            check_active()
            if journal:
                journal(destination, "starting")
            result = api(provider, "adrive/v2/file/copy", {"file_id": item["file_id"], "share_id": item["share_id"],
                         "auto_rename": False, "to_parent_file_id": destination, "to_drive_id": drive_id()},
                         {"X-Share-Token": token})
            return result["file_id"], destination, True
        if not task_id:
            token = api(provider, "share/sharepage/token", {"pwd_id": item["share_id"], "passcode": item["password"]})["stoken"]
            current = None
            for page in range(1, 21):
                check_active()
                rows = api(provider, "share/sharepage/detail?" + urllib.parse.urlencode(
                    {"pwd_id": item["share_id"], "stoken": token, "pdir_fid": item["parent_id"], "_page": page, "_size": 200, "force": 0}))["list"]
                current = next((f for f in rows if f["fid"] == item["file_id"]), None)
                if current or len(rows) < 200:
                    break
            if not current:
                raise ShareUnavailable("分享文件已失效")
            check_active()
            if journal:
                journal(destination, "starting")
            result = api(provider, "share/sharepage/save", {"fid_list": [item["file_id"]],
                         "fid_token_list": [current["share_fid_token"]], "to_pdir_fid": destination,
                         "pwd_id": item["share_id"], "stoken": token, "pdir_fid": item["parent_id"], "scene": "link"})
            task_id = result.get("task_id")
            copied = result.get("save_as_top_fids") or result.get("save_as", {}).get("save_as_top_fids") or []
            if copied:
                return copied[0], destination, True
            if task_id and journal:
                journal(destination, str(task_id))
        for i in range(10) if task_id else ():
            check_active()
            task = api(provider, "task?" + urllib.parse.urlencode({"task_id": task_id, "retry_index": i}))
            copied = task.get("save_as", {}).get("save_as_top_fids") or []
            if copied:
                return copied[0], destination, True
            if task.get("status") == 2:
                break
            time.sleep(1)
        for _ in range(5):
            check_active()
            file = saved()
            if file:
                return fid(file), destination, False  # No provider-confirmed copy ID; do not auto-delete.
            time.sleep(1)
        raise TransferPending("网盘尚未完成转存")

def playback(provider, file):
    if provider == "aliyun":
        access, drive = ali_tv_access()
        try:
            result = ali_tv_open("openFile/getDownloadUrl", access, {"drive_id": drive, "file_id": file, "expire_sec": 14400})
        except SessionExpired:
            with ALI_TV_LOCK:
                if ALI_TV.get("access") == access:
                    ALI_TV.clear()
            raise
        url = result.get("url")
        if not isinstance(url, str) or not url:
            raise RuntimeError("阿里 TV 未返回原文件播放地址")
        return url, {}
    data = api(provider, "file/download", {"fids": [file]})
    url = data[0]["download_url"]
    headers = {"Referer": "https://pan.quark.cn/", "User-Agent": QUARK_UA}
    target = urllib.parse.urlsplit(url)
    if target.scheme == "https" and target.hostname and target.hostname.endswith(".quark.cn"):
        cookie = str(BRIDGE.quarkCookie(url) or "")
        if cookie:
            headers["Cookie"] = cookie
    return url, headers

def connected(provider):
    if provider == "aliyun":
        result = api(provider, "adrive/v3/file/list", {"drive_id": drive_id(), "parent_file_id": "root", "limit": 1})
        return isinstance(result.get("items"), list)
    next(listing(provider, root(provider)), None)
    return True

def remove_copy(provider, key, parent, file, label, size):
    if provider not in ("aliyun", "quark") or not re.fullmatch("[0-9a-f]{24}", key):
        return False
    dedicated = folder(provider, root(provider), "TVCloud")
    if not dedicated or folder(provider, dedicated, key) != parent:
        return False
    copy = next((item for item in listing(provider, parent) if fid(item) == file), None)
    if not copy:
        return True
    if isdir(copy) or name(copy) != label or int(copy.get("size", 0)) != size:
        return False
    if provider == "aliyun":
        api(provider, "v2/recyclebin/trash", {"drive_id": drive_id(), "file_id": file})
    else:
        api(provider, "file/delete", {"action_type": 1, "exclude_fids": [], "filelist": [file]})
    return True
