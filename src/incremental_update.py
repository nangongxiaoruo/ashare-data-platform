"""正式原始层的增量更新：抓新增日线、按代码日期去重、重算分析。"""
from __future__ import annotations

import csv
import gzip
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from . import config as C
from .crawler import _probe_primary, fetch_kline, fetch_kline_tx, load_universe_cache, write_stock_csv, _row
from .net import Fetcher


def merge_rows(old: list[dict], incoming: list[dict]) -> tuple[list[dict], int]:
    """(code,date) 唯一；新数据覆盖同日旧值。"""
    by_date = {r["date"]: r for r in old}
    before = len(by_date)
    by_date.update({r["date"]: r for r in incoming})
    return [by_date[d] for d in sorted(by_date)], len(by_date) - before


def _read_stock(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def update(progress: Callable[[dict], None] | None = None,
           now: datetime | None = None,
           fetcher: Fetcher | None = None) -> dict:
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    # 日 K 在收盘前仍会变化；正式面板只纳入已收盘交易日。
    end_date = now.date() if (now.hour, now.minute) >= (15, 30) else now.date() - timedelta(days=1)
    end = end_date.strftime("%Y%m%d")
    cfg = C.CrawlConfig()
    fetcher = fetcher or Fetcher(cfg.qps, cfg.burst, min(cfg.timeout, 8), 1, cfg.backoff_base, cfg.jitter)
    fast = Fetcher(cfg.qps, cfg.burst, min(cfg.timeout, 5), 1, cfg.backoff_base, cfg.jitter)
    universe = {r["code"]: r for r in load_universe_cache()}
    targets = [(p.stem.split(".")[0], p) for p in sorted(C.KLINES.glob("*.csv.gz"))]
    targets = [(code, p) for code, p in targets if code in universe or code == "000300"]
    if not targets or not any(code == "000300" for code, _ in targets):
        raise RuntimeError("正式原始层缺少沪深300指数或股票文件")
    old_end = max(_read_stock(C.KLINES / "000300.csv.gz"), key=lambda r: r["date"])["date"]
    beg = (datetime.fromisoformat(old_end).date() - timedelta(days=7)).strftime("%Y%m%d")
    primary_ok = _probe_primary(fast, beg, end)
    primary_failures = 0
    staged: list[tuple[Path, list[dict], int, str]] = []
    failed = []
    skipped = 0
    for i, (code, path) in enumerate(targets, 1):
        old = _read_stock(path)
        last_date = max(r["date"] for r in old)
        if last_date >= end_date.isoformat():
            skipped += 1
            if progress:
                progress({"phase": "采集", "processed": i, "total": len(targets),
                          "added_rows": sum(t[2] for t in staged), "failed": len(failed)})
            continue
        target_beg = (datetime.fromisoformat(last_date).date() - timedelta(days=7)).strftime("%Y%m%d")
        secid = "1.000300" if code == "000300" else universe[code]["secid"]
        name = "沪深300" if code == "000300" else universe[code]["name"]
        try:
            source = "东方财富"
            try:
                if not primary_ok:
                    raise RuntimeError("主源探活失败")
                remote_name, rows, _ = fetch_kline(fetcher, secid, target_beg, end)
                primary_failures = 0
            except Exception:
                primary_failures += 1
                if primary_failures >= 3:
                    primary_ok = False
                source = "腾讯财经"
                remote_name, rows, _ = fetch_kline_tx(fetcher, secid, target_beg, end)
            incoming = [_row(code, remote_name or name, r) for r in rows
                        if len(r) >= 8 and target_beg <= r[0].replace("-", "") <= end]
            if not incoming:
                raise ValueError("返回区间内无有效日线")
            merged, added = merge_rows(old, incoming)
            staged.append((path, merged, added, source))
        except Exception as exc:
            failed.append({"code": code, "error": str(exc)[:120]})
        if progress:
            progress({"phase": "采集", "processed": i, "total": len(targets),
                      "added_rows": sum(t[2] for t in staged), "failed": len(failed)})
    if any(x["code"] == "000300" for x in failed) or len(staged) + skipped < int(len(targets) * 0.9):
        raise RuntimeError(f"采集成功或已最新 {len(staged) + skipped}/{len(targets)}，未达到 90% 门槛或指数失败；正式原始层未修改")
    added_rows = sum(t[2] for t in staged)
    if not added_rows:
        return {"changed": False, "old_end": old_end, "new_end": old_end,
                "added_rows": 0, "checked": len(targets), "failed": failed, "message": "行情源尚无新交易日"}
    for path, merged, _, _ in staged:
        write_stock_csv(path, merged)
    manifest = C.RAW / "update_manifest.jsonl"
    with manifest.open("a", encoding="utf-8") as fh:
        for path, _, added, source in staged:
            if added:
                fh.write(json.dumps({"code": path.name[:6], "added": added, "source": source,
                                     "updated_at": now.isoformat(timespec="seconds")}, ensure_ascii=False) + "\n")
    for phase in ("quality", "preprocess", "analysis", "model"):
        if progress:
            progress({"phase": phase, "processed": len(targets), "total": len(targets),
                      "added_rows": added_rows, "failed": len(failed)})
        result = subprocess.run([sys.executable, "-m", f"src.{phase}"], cwd=C.ROOT,
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode:
            raise RuntimeError(f"{phase} 重算失败：{(result.stderr or result.stdout)[-500:]}")
    new_end = json.loads((C.REPORTS / "quality_report.json").read_text(encoding="utf-8"))["date_range"][1]
    return {"changed": True, "old_end": old_end, "new_end": new_end, "added_rows": added_rows,
            "checked": len(targets), "failed": failed, "message": "采集、去重、质量校验与模型重算完成"}
