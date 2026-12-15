"""按需读取最新日 K，不修改历史面板和分析报告。"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import CrawlConfig
from .crawler import fetch_kline, fetch_kline_tx
from .net import Fetcher

SHANGHAI = ("5", "6", "9")


def latest_quote(code: str, *, now: datetime | None = None, fetcher: Fetcher | None = None) -> dict:
    """取最近两根日 K；主源不可用时沿用爬虫的腾讯备用源。"""
    if not (len(code) == 6 and code.isdigit()):
        raise ValueError("股票代码必须是 6 位数字")
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    cfg = CrawlConfig()
    fetcher = fetcher or Fetcher(cfg.qps, cfg.burst, min(cfg.timeout, 8), 1, cfg.backoff_base, cfg.jitter)
    secid = "1.000300" if code == "000300" else f"{1 if code.startswith(SHANGHAI) else 0}.{code}"
    beg = (now.date() - timedelta(days=14)).strftime("%Y%m%d")
    end = now.date().strftime("%Y%m%d")
    errors = []
    for source, load in (("东方财富", fetch_kline), ("腾讯财经", fetch_kline_tx)):
        try:
            name, rows, _ = load(fetcher, secid, beg, end)
            rows = sorted((r for r in rows if len(r) >= 8 and beg <= r[0].replace("-", "") <= end), key=lambda r: r[0])
            if not rows:
                raise ValueError("最近 14 天无日线")
            last = rows[-1]
            close = float(last[2])
            prev = float(rows[-2][2]) if len(rows) > 1 else None
            if close <= 0 or (prev is not None and prev <= 0):
                raise ValueError("价格无效")
            return {
                "code": code, "name": name, "date": last[0], "price": close,
                "change_pct": round((close / prev - 1) * 100, 2) if prev else None,
                "volume": float(last[5]), "amount": float(last[6]),
                "source": source, "fetched_at": now.isoformat(timespec="seconds"),
            }
        except Exception as exc:  # 主源失败时继续尝试备用源
            errors.append(f"{source}: {str(exc)[:100]}")
    raise RuntimeError("两个行情源均不可用；" + "；".join(errors))
