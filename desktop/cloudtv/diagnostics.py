"""On-demand catalog transport check, independent of player and account traffic."""
from concurrent.futures import CancelledError
from http.client import HTTPSConnection, HTTPException
import re
import time

from . import VERSION


def measure(params, cancel):
    # The user selects a test, never a destination. No account, search text or profile data.
    candidates = params.get("images")
    if not isinstance(candidates, list):
        raise ValueError("需要首页海报后才能测速")
    pattern = re.compile(r"https://image\.tmdb\.org(/t/p/w[0-9]+/[a-zA-Z0-9_-]+\.(?:jpg|png|webp))")
    paths = [m[1] for url in candidates[:4] if isinstance(url, str) and (m := pattern.fullmatch(url))]
    if not paths:
        raise ValueError("请先打开首页，加载推荐图片后再试")
    conn = HTTPSConnection("image.tmdb.org", timeout=8)
    received = 0
    latency = None
    start = time.monotonic()
    try:
        for path in paths:
            if cancel.is_set():
                raise CancelledError
            conn.request("GET", path, headers={"User-Agent": f"CloudTV/{VERSION}"})
            with conn.getresponse() as response:
                if response.status != 200 or not response.getheader("Content-Type", "").startswith("image/"):
                    raise ValueError("海报服务暂时无法读取，请稍后重试")
                if latency is None:
                    latency = time.monotonic() - start
                while received < 4 * 1024 * 1024:
                    if cancel.is_set():
                        raise CancelledError
                    data = response.read(65536)
                    if not data:
                        break
                    received += len(data)
                    if time.monotonic() - start > 12:
                        raise ValueError("海报加载超时，请检查网络")
            if received >= 4 * 1024 * 1024:
                break
    except (HTTPException, OSError):
        raise ValueError("无法连接海报服务，请检查网络") from None
    finally:
        conn.close()
    if not received:
        raise ValueError("服务器未返回图片")
    return {"latency": round(latency * 1000), "bytes": received,
            "rate": round(received / max(.001, time.monotonic() - start))}
