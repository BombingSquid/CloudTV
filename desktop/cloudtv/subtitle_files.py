"""Chinese subtitle catalogs used by the desktop app, accessed only through known services."""
import base64
import json
from urllib.parse import unquote, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

CONFIG = base64.b64encode(b'{"langs":["chinese-simplified","chinese-traditional","chinese-bilingual"],"source":"all","aiTranslated":false,"autoAdjustment":false}').decode()
PROVIDERS = {
    "pro": "https://opensubtitlesv3-pro.dexter21767.com/" + CONFIG,
    "sv": "https://subtitlevideo.com/stremio/zh-cn,zh-tw",
    "os": "https://opensubtitles-v3.strem.io",
}
HOSTS = {urlsplit(url).hostname for url in PROVIDERS.values()} | {
    "www.subtitlevideo.com", "sub.wyzie.io", "opensubtitles.stremio.homes", "subs5.strem.io",
}
LIMIT = 4 * 1024 * 1024


def trusted(url):
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and parsed.hostname in HOSTS and not parsed.username
            and not parsed.password and parsed.port in (None, 443))


class ProviderRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted(newurl):
            raise ValueError("Unexpected subtitle redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url):
    if not trusted(url):
        raise ValueError("Unknown subtitle host")
    with build_opener(ProviderRedirect()).open(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as reply:
        value = reply.read(LIMIT + 1)
    if len(value) > LIMIT:
        raise ValueError("Subtitle response too large")
    return value


def original_url(url):
    if urlsplit(url).hostname == "subtitlevideo.com" and "/stremio/file/" in url:
        try:
            token = unquote(urlsplit(url).path.split("/")[-1]).split(".")[0]
            fields = json.loads(base64.urlsafe_b64decode(token + "==="))
            if fields[0] == "wyzie" and isinstance(fields[2], str) and fields[2].startswith("https://sub.wyzie.io/c/"):
                return fields[2]
        except (ValueError, IndexError, TypeError, KeyError):
            pass
    return url
