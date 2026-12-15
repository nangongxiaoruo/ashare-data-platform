"""网络层：只依赖标准库 urllib。

为什么不用 requests：
1. 教学环境/离线环境未必装了第三方库；
2. 自己实现令牌桶、重试、退避、UA 轮换，正好对应报告里"爬虫算法自己实现"。

注意：本模块只负责"礼貌地取字节"，JSON/HTML 的解析在 crawler 里自己做。
"""
from __future__ import annotations

import gzip
import io
import json
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

UA_POOL = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
)


class FetchError(RuntimeError):
    """所有可重试错误统一包装，便于上层统计失败类型。"""


@dataclass
class TokenBucket:
    """经典令牌桶：rate 个/秒，容量 burst。线程安全，供将来并发爬取复用。"""

    rate: float
    burst: int
    tokens: float = field(init=False)
    updated: float = field(init=False)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self.tokens = float(self.burst)
        self.updated = time.monotonic()

    def acquire(self, n: float = 1.0) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.burst, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= n:
                    self.tokens -= n
                    return
                wait = (n - self.tokens) / self.rate
            time.sleep(min(wait, 0.5))


@dataclass
class Fetcher:
    qps: float = 4.0
    burst: int = 6
    timeout: int = 15
    retries: int = 4
    backoff_base: float = 0.8
    jitter: float = 0.25
    stats: dict[str, int] = field(default_factory=dict)
    _bucket: TokenBucket = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._bucket = TokenBucket(self.qps, self.burst)

    def _bump(self, key: str) -> None:
        self.stats[key] = self.stats.get(key, 0) + 1

    def get(self, url: str, *, referer: str = "https://quote.eastmoney.com/") -> bytes:
        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 1):
            self._bucket.acquire()
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": random.choice(UA_POOL),
                    "Referer": referer,
                    "Accept": "*/*",
                    "Accept-Encoding": "gzip, deflate",
                    "Connection": "keep-alive",
                },
            )
            try:
                t0 = time.monotonic()
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = resp.read()
                    if resp.headers.get("Content-Encoding") == "gzip":
                        body = gzip.GzipFile(fileobj=io.BytesIO(body)).read()
                    self._bump("ok")
                    self.stats["bytes"] = self.stats.get("bytes", 0) + len(body)
                    self.stats["ms"] = self.stats.get("ms", 0) + int((time.monotonic() - t0) * 1000)
                    return body
            except urllib.error.HTTPError as exc:
                self._bump(f"http_{exc.code}")
                last_exc = exc
                if exc.code in (400, 401, 403, 404):
                    # 4xx 重试无意义，直接抛出
                    raise FetchError(f"HTTP {exc.code}: {url}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                self._bump("net_error")
                last_exc = exc
            # 指数退避 + 抖动，避免同步重试打爆服务端
            sleep = self.backoff_base * (2 ** (attempt - 1)) + random.uniform(0, self.jitter)
            time.sleep(sleep)
        raise FetchError(f"重试 {self.retries} 次仍失败: {url} ({last_exc})")

    def get_json(self, url: str, **kw: Any) -> dict:
        raw = self.get(url, **kw)
        try:
            return json.loads(raw.decode("utf-8", errors="strict"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FetchError(f"响应不是合法 JSON: {url}") from exc


def build_query(base: str, params: dict[str, Any]) -> str:
    return f"{base}?{urllib.parse.urlencode(params, safe=':,')}"
