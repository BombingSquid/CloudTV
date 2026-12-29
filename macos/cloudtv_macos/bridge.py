"""Adapters for the shared cloud engine. No account data goes to the search process."""
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import uuid

from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkCookie, QNetworkCookieJar


class VaultError(Exception):
    """Protection failed. Never substitute an unprotected file."""


class DesktopVault:
    """Per-user protection for application settings and download descriptors."""

    _lock = threading.RLock()

    def __init__(self, data_dir: Path):
        self.directory = data_dir.resolve()
        self.profile = hashlib.sha256(os.fsencode(self.directory)).hexdigest()
        self.persistent = sys.platform in ("win32", "darwin")
        self._memory = {}
        self._cipher = None

    def _fernet(self):
        from cryptography.fernet import Fernet

        with self._lock:
            if self._cipher is None:
                if sys.platform == "darwin":
                    # Only the native backend is acceptable. Never use a
                    # fallback from a developer's keyring configuration.
                    from keyring.backends.macOS import Keyring

                    store = Keyring()
                    label = "app.tvcloud.desktop.v1"
                    key = store.get_password(label, self.profile)
                    if not key:
                        key = Fernet.generate_key().decode("ascii")
                        store.set_password(label, self.profile, key)
                else:
                    # Non-distribution platforms can run offline tests. This
                    # key and any service configuration live in memory only.
                    key = Fernet.generate_key()
                self._cipher = Fernet(key)
            return self._cipher

    def seal(self, purpose: str, plaintext: str) -> str:
        try:
            payload = json.dumps([purpose, plaintext], ensure_ascii=False).encode()
            if sys.platform == "win32":
                import win32crypt

                blob = win32crypt.CryptProtectData(payload, "CloudTV", b"CloudTV.desktop.v1", None, None, 1)
                return base64.b64encode(blob).decode("ascii")
            return self._fernet().encrypt(payload).decode("ascii")
        except Exception:
            raise VaultError("无法使用系统安全存储，请检查当前用户权限。") from None

    def unseal(self, purpose: str, ciphertext: str) -> str:
        try:
            if sys.platform == "win32":
                import win32crypt

                blob = base64.b64decode(ciphertext, validate=True)
                _, data = win32crypt.CryptUnprotectData(blob, b"CloudTV.desktop.v1", None, None, 1)
            else:
                data = self._fernet().decrypt(ciphertext.encode("ascii"))
            label, value = json.loads(data)
            if label != purpose or not isinstance(value, str):
                raise ValueError()
            return value
        except Exception:
            raise VaultError("无法读取受保护的数据，请在原设备使用原系统账户重试。") from None

    def _path(self, name: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", name):
            raise VaultError("安全存储名称无效。")
        return self.directory / (name + ".vault")

    def save(self, name: str, value):
        path = self._path(name)
        with self._lock:
            tmp = None
            try:
                data = json.dumps(value, ensure_ascii=False, allow_nan=False)
                if not self.persistent:
                    self._memory[name] = data
                    return
                blob = self.seal("settings:" + name, data)
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
                    tmp = Path(output.name)
                    output.write(blob.encode("ascii"))
                tmp.replace(path)
            except (OSError, ValueError, TypeError):
                raise VaultError("保存受保护的数据失败，请检查磁盘空间和权限。") from None
            finally:
                if tmp:
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        raise VaultError("清理安全存储临时文件失败，请检查目录权限。") from None

    def load(self, name: str):
        path = self._path(name)
        with self._lock:
            try:
                if not self.persistent:
                    return json.loads(self._memory[name]) if name in self._memory else None
                return json.loads(self.unseal("settings:" + name, path.read_text("ascii")))
            except FileNotFoundError:
                return None
            except (OSError, ValueError, TypeError):
                raise VaultError("读取受保护的数据失败。") from None

    def delete(self, name: str):
        with self._lock:
            self._memory.pop(name, None)
            if self.persistent:
                try:
                    self._path(name).unlink(missing_ok=True)
                except OSError:
                    raise VaultError("移除已保存的授权失败，请检查目录权限。") from None


def is_quark(host: str) -> bool:
    return host == "quark.cn" or host.endswith(".quark.cn")


def trusted(url: QUrl) -> bool:
    return (url.isValid() and url.scheme() == "https" and url.port(443) == 443
            and not url.userInfo() and is_quark(url.host()))


class QuarkSession:
    """One scoped login. Cookie updates never cross an account change."""

    def __init__(self, cookies):
        self.remember = False
        self._cookies = [QNetworkCookie(c) for c in cookies if is_quark(c.domain().lstrip("."))]
        self._lock = threading.Lock()

    def header(self, url: str) -> str:
        target = QUrl(url)
        if not trusted(target):
            return ""
        # A QNetworkCookieJar (QObject) must stay on its creating thread. The
        # copied cookies are value objects, including their domain/path scope.
        jar = QNetworkCookieJar()
        with self._lock:
            jar.setAllCookies(self._cookies)
        return b"; ".join(bytes(c.toRawForm(QNetworkCookie.RawForm.NameAndValueOnly))
                          for c in jar.cookiesForUrl(target)).decode("latin-1")

    def update(self, url: str, header: str):
        target = QUrl(url)
        if not trusted(target):
            return
        jar = QNetworkCookieJar()
        with self._lock:
            if not self._cookies:
                return
            jar.setAllCookies(self._cookies)
            jar.setCookiesFromUrl(QNetworkCookie.parseCookies(header.encode("latin-1")), target)
            self._cookies = jar.allCookies()

    def revoke(self):
        with self._lock:
            self.remember = False
            self._cookies.clear()

    def export(self):
        with self._lock:
            return [bytes(cookie.toRawForm()).decode("latin-1") for cookie in self._cookies]


class AliSession:
    """One personal drive login. Original playback needs a separate grant."""

    def __init__(self, refresh: str):
        self.remember = False
        self.refresh = refresh
        self.drive = ""
        self.original = ""
        self.pending_original = ""
        self.consent = False
        self.validated = {}
        self.device = uuid.uuid4().hex

    def revoke(self):
        self.remember = False
        self.refresh = self.original = self.pending_original = self.drive = ""
        self.validated.clear()
        self.consent = False


class DesktopBridge:
    # Use the engine's Python HTTPS transport. No Android network callbacks.
    searchRequest = None

    @staticmethod
    def matcherAssetDir():
        from . import ROOT
        base = ROOT if getattr(sys, "frozen", False) else ROOT / "android" / "overlay"
        return str(base / "assets" / "tvcloud-matcher")

    def __init__(self, pansou: Path, cache: Path):
        self.pansou_path = pansou.resolve()
        self._cache = cache.resolve()
        self._cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.vault = DesktopVault(cache.parent)
        self.account_lock = threading.RLock()
        self.session: QuarkSession | None = None
        self.ali: AliSession | None = None
        if self.vault.persistent:
            self._restore_login("quark")
            self._restore_login("aliyun")
        self._local = threading.local()
        self._process_lock = threading.Lock()
        self._children = set()
        self._running = False

    @contextmanager
    def using(self, session: QuarkSession | AliSession, cancelled=None):
        # Login validation and a single transfer must keep using the same
        # session, even when the main window disconnects in the meantime.
        self._local.account = session
        self._local.cancelled = cancelled
        try:
            yield
        finally:
            del self._local.account
            del self._local.cancelled
            self._local.request_account = None

    def _restore_login(self, provider: str):
        try:
            raw = self.vault.load(provider)
            if not isinstance(raw, dict) or raw.get("profile") != self.vault.profile:
                return
            if provider == "quark":
                if not isinstance(raw.get("cookies"), list):
                    return
                session = QuarkSession(cookie for entry in raw["cookies"]
                                       for cookie in QNetworkCookie.parseCookies(entry.encode("latin-1")))
                if session.header("https://drive-pc.quark.cn/1/clouddrive/"):
                    session.remember = True
                    self.session = session
                return
            if not all(isinstance(raw.get(k), str) and raw[k] for k in ("refresh", "device", "drive")):
                return
            if not re.fullmatch("[0-9a-f]{32}", raw["device"]) or not isinstance(raw.get("original", ""), str):
                return
            account = AliSession(raw["refresh"])
            account.device, account.drive = raw["device"], raw["drive"]
            account.original = raw.get("original", "")
            account.consent = bool(account.original)
            account.remember = True
            self.ali = account
        except (VaultError, ValueError, AttributeError, TypeError):
            # A damaged or inaccessible vault must not block the other provider.
            return

    def save_login(self, session: QuarkSession | AliSession):
        """Call under account_lock after opt-in and on each successful rotation."""
        if not session.remember:
            return
        if not self.vault.persistent:
            raise VaultError("当前设备未提供系统安全存储。")
        data = {"profile": self.vault.profile}
        if isinstance(session, QuarkSession):
            self.vault.save("quark", {**data, "cookies": session.export()})
            return
        data.update(refresh=session.refresh, device=session.device, drive=session.drive)
        if session.consent and session.original:
            data["original"] = session.original
        self.vault.save("aliyun", data)

    def quarkCookie(self, url):
        account = getattr(self._local, "account", self.session)
        self._local.request_account = account
        return account.header(url) if account else ""

    def updateQuarkCookie(self, url, value):
        account = getattr(self._local, "request_account", None)
        if account:
            account.update(url, value)
            with self.account_lock:
                if account is self.session:
                    self.save_login(account)

    def _ali(self):
        account = getattr(self._local, "account", self.ali)
        return account if account is self.ali else None

    def aliRefresh(self):
        with self.account_lock:
            account = self._ali()
            return account.refresh if account else ""

    def aliTvRefresh(self):
        with self.account_lock:
            account = self._ali()
            return account.original if account and account.consent else ""

    def aliTvConsent(self):
        with self.account_lock:
            account = self._ali()
            return bool(account and account.consent)

    def aliTvDevice(self):
        with self.account_lock:
            account = self._ali()
            if not account or not account.consent:
                raise RuntimeError("请先同意原画播放授权。")
            return account.device

    def rotateAliRefresh(self, expected, updated):
        with self.account_lock:
            account = self._ali()
            if not account or account.refresh != expected:
                return False
            account.refresh = updated
            self.save_login(account)
            return True

    def rotateAliTvRefresh(self, expected, updated):
        with self.account_lock:
            account = self._ali()
            if not account or not account.consent or account.original != expected:
                return False
            account.original = updated
            self.save_login(account)
            return True

    def saveAliTv(self, value):
        with self.account_lock:
            account = self._ali()
            cancelled = getattr(self._local, "cancelled", None)
            if not account or not account.consent or (cancelled and cancelled()):
                raise RuntimeError("原画授权已取消。")
            # The outer poll must still confirm the grant is current before
            # making it active or saving it for this profile.
            account.pending_original = value

    @staticmethod
    def aliTvEncrypt(key, iv, plaintext):
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.padding import PKCS7

        # Match the TV transport's request and response IV encodings.
        cipher = Cipher(algorithms.AES(key.encode("ascii")), modes.CBC(iv.encode("ascii"))).encryptor()
        pad = PKCS7(128).padder()
        data = pad.update(plaintext.encode()) + pad.finalize()
        return base64.b64encode(cipher.update(data) + cipher.finalize()).decode("ascii")

    @staticmethod
    def aliTvDecrypt(key, iv, ciphertext):
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.padding import PKCS7

        cipher = Cipher(algorithms.AES(key.encode("ascii")), modes.CBC(bytes.fromhex(iv))).decryptor()
        data = cipher.update(base64.b64decode(ciphertext, validate=True)) + cipher.finalize()
        pad = PKCS7(128).unpadder()
        return (pad.update(data) + pad.finalize()).decode()

    def encryptSecret(self, password):
        if not self.vault.persistent:
            raise ValueError("不在当前环境保存分享口令")
        return self.vault.seal("share", password)

    def decryptSecret(self, ciphertext):
        return self.vault.unseal("share", ciphertext)

    @contextmanager
    def searching(self):
        with self._process_lock:
            self._running = True
        try:
            yield
        finally:
            self.stop_search()

    def stop_search(self):
        with self._process_lock:
            self._running = False
            for process in self._children:
                process.kill()

    def pansou(self, title):
        return self._query("search", title)

    def pansouSnapshot(self, title):
        return self._query("snapshot", title)

    def _query(self, action, title):
        with self._process_lock:
            if not self._running:
                raise OSError("查源已取消")
            process = subprocess.Popen(
                [self.pansou_path, action, self._cache, title], cwd=self._cache,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self._children.add(process)
        try:
            with process:
                try:
                    stdout, _ = process.communicate(timeout=25)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    raise TimeoutError("查源超时") from None
        finally:
            with self._process_lock:
                self._children.discard(process)
        if process.returncode:
            raise OSError("查源组件运行失败")
        for line in reversed(stdout.splitlines()):
            if line.startswith(b"{"):
                payload = json.loads(line)
                if isinstance(payload.get("merged_by_type"), dict):
                    return line.decode()
                break
        raise ValueError("查源结果无效")
