"""数据质量闸门：在进入分析前把"一眼假"的问题挡住。

检查项与判定：
Q1 结构：必需列齐全、类型可转数值、日期可解析；
Q2 重复：同一 (code, date) 出现多次；
Q3 OHLC 不变式：high >= max(open, close)，low <= min(open, close)，high >= low；
Q4 非正价格/成交量；
Q5 量价一致性：成交额 ≈ 成交量(手) × 100 × 均价，允许 ±25% 误差（均价取 (high+low+close)/3）；
Q6 涨跌幅越界：|日收益| > 21% 视为可疑（主板 10%、双创 20%，留 1% 容差）；
Q7 交易日历：以"当日有 ≥ 50% 股票成交"的日期为有效交易日；
Q8 覆盖率：单只股票在有效交易日中的覆盖率应 ≥ 85%。

输出两份：
- reports/quality_report.json：结构化结果，供报告和看板读取；
- data/processed/panel_clean.pkl：清洗后的面板（供 preprocess 使用）。
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C

log = logging.getLogger("quality")


def load_raw() -> pd.DataFrame:
    files = sorted(C.KLINES.glob("*.csv.gz"))
    if not files:
        raise SystemExit("原始层为空，请先运行 python -m src.crawler")
    frames = []
    for f in files:
        try:
            frames.append(pd.read_csv(f, encoding="utf-8-sig", dtype={"code": str}))
        except Exception as exc:  # noqa: BLE001
            log.warning("读取失败 %s: %s", f.name, exc)
    df = pd.concat(frames, ignore_index=True)
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    for col in ("open", "close", "high", "low", "volume", "amount", "amplitude"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def run_checks(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    n0 = len(df)
    report: dict = {"raw_rows": int(n0), "stocks": int(df["code"].nunique())}

    # Q1 结构
    required = ["code", "date", "open", "close", "high", "low", "volume", "amount"]
    report["missing_columns"] = [c for c in required if c not in df.columns]
    report["unparsed_dates"] = int(df["date"].isna().sum())
    report["nan_values"] = {c: int(df[c].isna().sum()) for c in required if c in df.columns}

    df = df.dropna(subset=["date", "open", "close", "high", "low", "volume"]).copy()

    # Q2 重复
    dup_mask = df.duplicated(["code", "date"], keep="last")
    report["duplicates"] = int(dup_mask.sum())
    df = df[~dup_mask]

    # Q3 OHLC 不变式
    q3a = df["high"] < df[["open", "close"]].max(axis=1)
    q3b = df["low"] > df[["open", "close"]].min(axis=1)
    q3c = df["high"] < df["low"]
    report["ohlc_violations"] = {
        "high_lt_open_or_close": int(q3a.sum()),
        "low_gt_open_or_close": int(q3b.sum()),
        "high_lt_low": int(q3c.sum()),
        "rows": int((q3a | q3b | q3c).sum()),
        "ratio": round(float((q3a | q3b | q3c).mean()), 6),
        "examples": df.loc[q3a | q3b | q3c, ["code", "date", "open", "close", "high", "low"]]
        .head(5)
        .assign(date=lambda x: x["date"].dt.strftime("%Y-%m-%d"))
        .to_dict("records"),
    }

    # Q4 非正数
    q4 = (df[["open", "close", "high", "low"]] <= 0).any(axis=1) | (df["volume"] <= 0)
    report["nonpositive_rows"] = int(q4.sum())

    # Q5 量价一致性
    vwap = df["amount"] / (df["volume"] * 100.0)
    avgpx = (df["high"] + df["low"] + df["close"]) / 3.0
    ratio = vwap / avgpx
    q5 = (~np.isfinite(ratio)) | (ratio < 0.75) | (ratio > 1.25)
    report["amount_price_mismatch"] = {
        "rows": int(q5.sum()),
        "ratio_median": round(float(ratio.replace([np.inf, -np.inf], np.nan).median()), 4),
        "ratio_p01": round(float(ratio.quantile(0.01)), 4),
        "ratio_p99": round(float(ratio.quantile(0.99)), 4),
    }

    # Q6 涨跌幅越界（按票分组，避免跨股票串行）
    df = df.sort_values(["code", "date"])
    ret = df.groupby("code", sort=False)["close"].pct_change()
    q6 = ret.abs() > 0.21
    report["return_outliers"] = {
        "rows": int(q6.sum()),
        "max_abs": round(float(ret.abs().max()), 4),
        "examples": df.loc[q6, ["code", "date", "close"]]
        .assign(ret=ret[q6].round(4), date=lambda x: x["date"].dt.strftime("%Y-%m-%d"))
        .head(5)
        .to_dict("records"),
    }

    # Q7 交易日历
    per_date = df.groupby("date")["code"].nunique()
    n_stocks = df["code"].nunique()
    valid_dates = per_date[per_date >= max(1, int(n_stocks * 0.5))].index
    holidays = sorted(set(df["date"].unique()) - set(valid_dates))
    report["calendar"] = {
        "unique_dates": int(df["date"].nunique()),
        "valid_trading_days": int(len(valid_dates)),
        "suspicious_dates": [pd.Timestamp(d).strftime("%Y-%m-%d") for d in holidays][:20],
        "suspicious_count": len(holidays),
    }
    df = df[df["date"].isin(valid_dates)]

    # Q8 覆盖率
    cov = df.groupby("code")["date"].nunique() / max(1, len(valid_dates))
    low_cov = cov[cov < 0.85]
    report["coverage"] = {
        "median": round(float(cov.median()), 4),
        "min": round(float(cov.min()), 4),
        "below_85pct": int(len(low_cov)),
        "examples": {k: round(float(v), 4) for k, v in low_cov.head(5).items()},
    }

    # 软标记：可疑行不立即删除，交给清洗层决定（保留可追溯性）
    df["flag_ohlc"] = (q3a | q3b | q3c).reindex(df.index).fillna(False).astype(bool)
    df["flag_amount"] = q5.reindex(df.index).fillna(True).astype(bool)
    df["flag_return"] = q6.reindex(df.index).fillna(False).astype(bool)

    report["clean_rows"] = int(len(df))
    report["dropped_rows"] = int(n0 - len(df))
    report["clean_stocks"] = int(df["code"].nunique())
    report["date_range"] = [
        df["date"].min().strftime("%Y-%m-%d"),
        df["date"].max().strftime("%Y-%m-%d"),
    ]
    report["hard_invariants_ok"] = bool(
        report["ohlc_violations"]["rows"] == 0
        and report["duplicates"] == 0
        and report["nonpositive_rows"] == 0
        and report["return_outliers"]["rows"] == 0
    )
    return df, report


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s | %(message)s", stream=sys.stdout)
    df = load_raw()
    log.info("载入原始数据 %d 行 / %d 只", len(df), df["code"].nunique())
    clean, report = run_checks(df)
    C.PROCESSED.mkdir(parents=True, exist_ok=True)
    clean.to_pickle(C.PROCESSED / "panel_clean.pkl")
    (C.REPORTS / "quality_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info(
        "质量闸门: %d 行 -> %d 行 | OHLC 违规 %d | 重复 %d | 越界 %d | 有效交易日 %d | %s",
        report["raw_rows"],
        report["clean_rows"],
        report["ohlc_violations"]["rows"],
        report["duplicates"],
        report["return_outliers"]["rows"],
        report["calendar"]["valid_trading_days"],
        "通过" if report["hard_invariants_ok"] else "有告警",
    )


if __name__ == "__main__":
    main()
