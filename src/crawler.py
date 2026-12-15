"""行情爬虫：成分股发现 + 日线抓取。

算法要点（报告里可直接引用）：
1. 股票池发现：分页遍历东方财富板块接口，直到取满 total 或空页；
2. 去重：以 (code, date) 为唯一键，重复日期保留最后一条并计数；
3. 重试/退避/限速：net.Fetcher 的令牌桶 + 指数退避；
4. 断点续爬：checkpoint.json 记录已完成代码，进程被杀后跳过；
5. 可溯源：manifest.jsonl 记录每只票的 URL、抓取时刻、字节数、sha256、行数；
6. 原始数据落地：一票一文件 gzip CSV，保留原样，后续清洗不覆盖原始层。
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import logging
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from . import config as C
from .net import Fetcher, FetchError, build_query

log = logging.getLogger("crawler")

CLIST = "https://push2.eastmoney.com/api/qt/clist/get"
KLINE = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
TX_KLINE = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58"
COLUMNS = ["date", "open", "close", "high", "low", "volume", "amount", "amplitude"]


def setup_logging() -> None:
    C.LOGS.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in (
        logging.FileHandler(C.LOGS / "crawl.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ):
        handler.setFormatter(fmt)
        root.addHandler(handler)


def fetch_universe(fetcher: Fetcher, cfg: C.CrawlConfig) -> list[dict]:
    """分页抓沪深300成分。返回 [{code, market, secid, name, mktcap}]"""
    out: list[dict] = []
    page, page_size = 1, 100
    total = None
    while True:
        url = build_query(
            CLIST,
            {
                "pn": page,
                "pz": page_size,
                "po": 1,
                "np": 1,
                "fltt": 2,
                "invt": 2,
                "fid": "f3",
                "fs": cfg.universe_fs,
                "fields": "f12,f13,f14,f20",
            },
        )
        payload = fetcher.get_json(url)
        data = payload.get("data") or {}
        diff = data.get("diff") or []
        total = data.get("total", total)
        if not diff:
            break
        for item in diff:
            code = str(item.get("f12", "")).zfill(6)
            market = int(item.get("f13", 1))
            out.append(
                {
                    "code": code,
                    "market": market,
                    "secid": f"{market}.{code}",
                    "name": str(item.get("f14", "")).strip(),
                    "mktcap": float(item.get("f20") or 0),
                }
            )
        log.info("成分页 %d 完成，累计 %d / %s", page, len(out), total)
        if total and len(out) >= int(total):
            break
        if page > 20:  # 防御：接口异常时避免无限翻页
            break
        page += 1
    # 按代码去重（翻页期间成分变动可能重复）
    uniq = {x["code"]: x for x in out}
    result = list(uniq.values())
    result.sort(key=lambda x: -x["mktcap"])
    result = result[: cfg.universe_size]
    log.info("股票池最终 %d 只", len(result))
    return result


def load_universe_cache() -> list[dict]:
    """成分表接口不可用时，回退到上一次成功抓取落盘的快照 data/raw/universe.csv。"""
    path = C.RAW / "universe.csv"
    if not path.exists():
        raise FetchError("成分接口不可用且本地无 universe.csv 快照")
    out: list[dict] = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            out.append(
                {
                    "code": row["code"].zfill(6),
                    "market": int(row["market"]),
                    "secid": row["secid"],
                    "name": row["name"],
                    "mktcap": float(row["mktcap"] or 0),
                }
            )
    log.info("成分表回退到本地快照 %s（%d 只）", path.name, len(out))
    return out


def _probe_primary(fast: Fetcher, beg: str, end: str) -> bool:
    """开跑前用一次轻量请求探活主源：被限流/封禁时直接走备用源，不浪费重试时间。"""
    url = build_query(
        KLINE,
        {"secid": "1.000300", "fields1": "f1", "fields2": "f51,f53", "klt": 101,
         "fqt": 1, "beg": beg, "end": end, "lmt": 5},
    )
    try:
        fast.get(url)
        return True
    except Exception as exc:  # noqa: BLE001 - 探活失败即视为不可用
        log.warning("主源探活失败（%s），本轮直接使用备用源", str(exc)[:100])
        return False


def fetch_kline(fetcher: Fetcher, secid: str, beg: str, end: str) -> tuple[str, list[list[str]], bytes]:
    url = build_query(
        KLINE,
        {
            "secid": secid,
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": FIELDS2,
            "klt": 101,
            "fqt": 1,
            "beg": beg,
            "end": end,
            "lmt": 1000000,
        },
    )
    raw = fetcher.get(url)
    payload = json.loads(raw.decode("utf-8"))
    data = payload.get("data") or {}
    if not data or not data.get("klines"):
        raise FetchError(f"空行情: {secid}")
    rows = [line.split(",") for line in data["klines"]]
    return str(data.get("name", "")), rows, raw


def _tx_windows(beg: str, end: str, span_days: int = 700):
    """把 [beg, end] 切成若干个不超过 700 天的区间（腾讯接口单次最多返回 640 根 K 线）。"""
    cur = date.fromisoformat(beg)
    last = date.fromisoformat(end)
    while cur <= last:
        nxt = min(last, cur + timedelta(days=span_days - 1))
        yield cur, nxt
        cur = nxt + timedelta(days=1)


def fetch_kline_tx(fetcher: Fetcher, secid: str, beg: str, end: str) -> tuple[str, list[list[str]], bytes]:
    """备用数据源：腾讯财经前复权日线（东方财富 push2his 被限流/拦截时兜底）。

    newfqkline 返回 10 字段：date,open,close,high,low,volume(手),{},换手率%,成交额(万元),{}
    本函数把它对齐成东方财富的 8 列（date,open,close,high,low,volume,amount,amplitude）：
    成交额换算成元；振幅按 (high-low)/前收 *100 自行计算（腾讯只给换手率，不给振幅）。
    """
    market, code = secid.split(".")
    symbol = ("sh" if market == "1" else "sz") + code
    merged: dict[str, list[str]] = {}
    raw_all = b""
    for w_beg, w_end in _tx_windows(beg, end):
        url = (
            f"{TX_KLINE}?param={symbol},day,{w_beg.isoformat()},{w_end.isoformat()},640,qfq"
        )
        raw = fetcher.get(url)
        raw_all += raw
        payload = json.loads(raw.decode("utf-8"))
        block = (payload.get("data") or {}).get(symbol) or {}
        days = block.get("qfqday") or block.get("day") or []
        for d in days:
            if len(d) < 6:
                continue
            # 腾讯顺序：date,open,close,high,low,volume[,{},换手率,成交额(万元),{}]
            amount = ""
            if len(d) > 8 and d[8] not in (None, "", "-"):
                try:
                    amount = f"{float(d[8]) * 10000:.2f}"  # 万元 -> 元，与东方财富口径一致
                except (TypeError, ValueError):
                    amount = ""
            merged[d[0]] = [d[0], d[1], d[2], d[3], d[4], d[5], amount, ""]
    if not merged:
        raise FetchError(f"备用源空行情: {secid}")
    # 腾讯会返回窗口以外的数据（实测起始日早于 beg），必须按请求区间裁剪
    beg_iso = f"{beg[:4]}-{beg[4:6]}-{beg[6:8]}"
    end_iso = f"{end[:4]}-{end[4:6]}-{end[6:8]}"
    rows = [merged[k] for k in sorted(merged) if beg_iso <= k <= end_iso]
    if not rows:
        raise FetchError(f"备用源区间内无数据: {secid} {beg}-{end}")
    # 振幅 = (最高 - 最低) / 昨收 * 100，与东方财富 f58 同口径
    for idx in range(1, len(rows)):
        try:
            hi, lo = float(rows[idx][3]), float(rows[idx][4])
            prev = float(rows[idx - 1][2])
            if prev > 0:
                rows[idx][7] = f"{(hi - lo) / prev * 100:.4f}"
        except (TypeError, ValueError):
            rows[idx][7] = ""
    return "", rows, raw_all


def write_stock_csv(path: Path, rowdicts: list[dict]) -> None:
    """原子写：先写临时文件再替换，防止中断留下半截文件。"""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["code", "name"] + COLUMNS)
        writer.writeheader()
        writer.writerows(rowdicts)
    tmp.replace(path)


def load_checkpoint(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_checkpoint(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def crawl(
    limit: int | None = None,
    reset: bool = False,
    start: str | None = None,
    end: str | None = None,
    progress: Callable[[dict], None] | None = None,
    out_dir: Path | None = None,
    stop_event: "threading.Event | None" = None,
) -> dict:
    """抓取沪深300日线。

    progress: 每处理完一个标的回调一次，供看板做实时可视化；
    out_dir:  落盘目录，缺省写入 data/raw/klines，演示时可指向独立目录避免覆盖正式数据；
    stop_event: 每只开始前检查一次，置位即停止本轮（已落盘的个股保留）。
    """
    cfg = C.CrawlConfig()
    out = Path(out_dir) if out_dir else C.KLINES
    out.mkdir(parents=True, exist_ok=True)

    def emit(event: dict) -> None:
        if progress:
            try:
                progress(event)
            except Exception:  # noqa: BLE001 - 回调异常不影响抓取
                log.debug("progress 回调异常", exc_info=True)
    beg = (start or cfg.start).replace("-", "")
    fin = (end or cfg.end).replace("-", "")
    fetcher = Fetcher(cfg.qps, cfg.burst, cfg.timeout, cfg.retries, cfg.backoff_base, cfg.jitter)
    # 探活/成分表用"不重试"的轻量客户端：接口被封时快速失败，不卡在指数退避上
    fast = Fetcher(cfg.qps, cfg.burst, min(cfg.timeout, 8), 1, cfg.backoff_base, cfg.jitter)

    if reset:
        for p in out.glob("*.csv.gz"):
            p.unlink()
        # 注意：universe.csv 是成分快照，重抓行情时保留，否则接口被封时会连兜底都没有
        for name in ("checkpoint.json", "manifest.jsonl"):
            p = C.RAW / name
            if p.exists():
                p.unlink()
        log.info("已清空原始层，重新抓取")

    universe_source = "eastmoney"
    try:
        universe = fetch_universe(fast, cfg)
    except Exception as exc:  # noqa: BLE001 - 接口被限流/断网时用本地快照兜底
        log.warning("成分表抓取失败（%s），改用本地快照", str(exc)[:100])
        universe = load_universe_cache()
        universe_source = "cache"
    with open(C.RAW / "universe.csv", "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["code", "market", "secid", "name", "mktcap"])
        writer.writeheader()
        writer.writerows(universe)

    primary_ok = _probe_primary(fast, beg, fin)
    if not primary_ok:
        log.info("本轮行情源：腾讯财经（备用）")

    targets = [{"code": u["code"], "secid": u["secid"], "name": u["name"], "kind": "stock"} for u in universe]
    for secid, name in cfg.index_secids:
        targets.append({"code": secid.split(".")[1], "secid": secid, "name": name, "kind": "index"})
    if limit:
        targets = targets[:limit]

    # 正式抓取沿用 data/raw 下的 checkpoint；演示目录则自带一份，互不干扰
    meta_dir = C.RAW if out == C.KLINES else out
    ckpt_path = meta_dir / "checkpoint.json"
    ckpt = load_checkpoint(ckpt_path)
    manifest_path = meta_dir / "manifest.jsonl"
    started = time.time()
    done = failed = skipped = 0
    fallback_used = 0
    cancelled = False
    primary_fail_streak = 0   # 主源连续失败计数，达 3 次即熔断；primary_ok 由开跑前探活决定
    consecutive_fail = 0

    with open(manifest_path, "a", encoding="utf-8") as manifest:
        for i, t in enumerate(targets, 1):
            if stop_event is not None and stop_event.is_set():
                cancelled = True
                log.warning("收到停止信号，第 %d 只前中断", i)
                break
            code = t["code"]
            if code in ckpt and (out / f"{code}.csv.gz").exists():
                skipped += 1
                emit({"i": i, "total": len(targets), "code": code, "name": t["name"], "status": "skip",
                      "rows": 0, "elapsed": round(time.time() - started, 1), "ok": done, "skipped": skipped, "failed": failed})
                continue
            try:
                used_fallback = False
                try:
                    if not primary_ok:
                        raise FetchError("主源本轮已熔断")
                    try:
                        name, rows, raw = fetch_kline(fetcher, t["secid"], beg, fin)
                        source = "eastmoney"
                        primary_fail_streak = 0
                    except Exception as primary_exc:  # noqa: BLE001 - 主源失效时切备用源
                        primary_fail_streak += 1
                        if primary_fail_streak >= 3:
                            primary_ok = False
                            log.warning("主源连续失败 %d 次，本轮剩余标的一律走备用源", primary_fail_streak)
                        raise primary_exc
                except Exception as primary_exc:  # noqa: BLE001 - 主源失效时切备用源
                    if primary_ok:
                        log.warning(
                            "主源失败 %s %s（%s），切换备用源腾讯财经",
                            code, t["name"], str(primary_exc)[:80],
                        )
                    name, rows, raw = fetch_kline_tx(fetcher, t["secid"], beg, fin)
                    source = "tencent"
                    used_fallback = True
                name = name or t["name"]
                rowdicts, dups = [], 0
                seen: dict[str, int] = {}
                for r in rows:
                    if len(r) < 8:
                        continue
                    date = r[0]
                    if date in seen:  # 同一天重复：覆盖旧值
                        rowdicts[seen[date]] = _row(code, name, r)
                        dups += 1
                    else:
                        seen[date] = len(rowdicts)
                        rowdicts.append(_row(code, name, r))
                rowdicts.sort(key=lambda x: x["date"])
                write_stock_csv(out / f"{code}.csv.gz", rowdicts)
                record = {
                    "code": code,
                    "name": name,
                    "kind": t["kind"],
                    "secid": t["secid"],
                    "source": source,
                    "url": f"{TX_KLINE}?param={t['secid']}" if used_fallback
                    else f"{KLINE}?secid={t['secid']}&klt=101&fqt=1&beg={beg}&end={fin}",
                    "fetched_at": datetime.now().isoformat(timespec="seconds"),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "bytes": len(raw),
                    "rows": len(rowdicts),
                    "duplicates_removed": dups,
                }
                manifest.write(json.dumps(record, ensure_ascii=False) + "\n")
                manifest.flush()
                ckpt[code] = {"rows": len(rowdicts), "sha256": record["sha256"]}
                save_checkpoint(ckpt_path, ckpt)
                done += 1
                consecutive_fail = 0
                if used_fallback:
                    fallback_used += 1
                emit({"i": i, "total": len(targets), "code": code, "name": name, "status": "ok",
                      "rows": len(rowdicts), "bytes": len(raw), "dups": dups, "fb": used_fallback,
                      "source": source,
                      "elapsed": round(time.time() - started, 1), "ok": done, "skipped": skipped, "failed": failed,
                      "rows_total": sum(v.get("rows", 0) for v in ckpt.values())})
                if i % 10 == 0 or i == len(targets):
                    log.info(
                        "进度 %d/%d | 成功 %d 跳过 %d 失败 %d | %.1f 行/秒",
                        i, len(targets), done, skipped, failed, sum(v["rows"] for v in ckpt.values()) / max(1, time.time() - started),
                    )
            except Exception as exc:  # noqa: BLE001 - 单只失败不应中断整体
                failed += 1
                consecutive_fail += 1
                log.warning("抓取失败 %s %s: %s", code, t["name"], exc)
                emit({"i": i, "total": len(targets), "code": code, "name": t["name"], "status": "fail",
                      "rows": 0, "msg": str(exc)[:120], "elapsed": round(time.time() - started, 1),
                      "ok": done, "skipped": skipped, "failed": failed})
                manifest.write(json.dumps({"code": code, "error": str(exc), "at": datetime.now().isoformat()}, ensure_ascii=False) + "\n")
                if consecutive_fail >= cfg.max_consecutive_failures:
                    log.error("连续失败 %d 次，判定网络/接口异常，终止本轮", consecutive_fail)
                    break

    elapsed = time.time() - started
    summary = {
        "targets": len(targets),
        "ok": done,
        "skipped": skipped,
        "failed": failed,
        "fallback_used": fallback_used,
        "cancelled": cancelled,
        "universe_source": universe_source,
        "elapsed_s": round(elapsed, 1),
        "rows_total": sum(v.get("rows", 0) for v in ckpt.values()),
        "fetcher": fetcher.stats,
        "range": [beg, fin],
    }
    (C.RAW / "crawl_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("抓取结束: %s", summary)
    return summary


def _row(code: str, name: str, r: list[str]) -> dict:
    return {
        "code": code,
        "name": name,
        "date": r[0],
        "open": r[1],
        "close": r[2],
        "high": r[3],
        "low": r[4],
        "volume": r[5],
        "amount": r[6],
        "amplitude": r[7] if len(r) > 7 else "",
    }


def main() -> None:
    setup_logging()
    ap = argparse.ArgumentParser(description="沪深300日线爬虫（断点续爬）")
    ap.add_argument("--limit", type=int, default=None, help="只抓前 N 只，调试用")
    ap.add_argument("--reset", action="store_true", help="清空原始层后重抓")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    args = ap.parse_args()
    crawl(args.limit, args.reset, args.start, args.end)


if __name__ == "__main__":
    main()
