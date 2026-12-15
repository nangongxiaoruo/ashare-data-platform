"""特征工程：从清洗后的日线面板构造收益、波动、技术指标与监督学习标签。

原则：
1. 所有特征只使用 t 日及以前的信息，前视信息只出现在 fwd_* 标签列；
2. 技术指标全部手写，不依赖 TA-Lib（离线环境也跑得动，且报告里能讲清公式）；
3. 标准化分两种：时序内滚动标准化用于风险指标，横截面 z-score 用于选股模型。
"""
from __future__ import annotations

import json
import logging
import sys

import numpy as np
import pandas as pd

from . import config as C

log = logging.getLogger("preprocess")


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder RSI：用 ewm(alpha=1/n) 近似 Wilder 平滑，避免早期窗口全 NaN。"""
    delta = close.diff()
    up = delta.clip(lower=0.0)
    down = -delta.clip(upper=0.0)
    avg_up = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    avg_down = down.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = avg_up / avg_down.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def add_features(g: pd.DataFrame, mkt: pd.Series) -> pd.DataFrame:
    g = g.sort_values("date").copy()
    close, high, low = g["close"], g["high"], g["low"]
    g["ret1"] = close.pct_change()
    g["log_ret"] = np.log(close / close.shift(1))

    for n in (5, 10, 20, 60):
        g[f"ma{n}"] = close.rolling(n, min_periods=n).mean()
        g[f"bias{n}"] = close / g[f"ma{n}"] - 1

    g["vol_ma5"] = g["volume"].rolling(5, min_periods=5).mean()
    g["vol_ma20"] = g["volume"].rolling(20, min_periods=20).mean()
    g["volratio"] = g["vol_ma5"] / g["vol_ma20"]
    g["amount_ma20"] = g["amount"].rolling(20, min_periods=20).mean()

    g["rsi14"] = rsi(close, 14)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    g["macd_dif"] = ema12 - ema26
    g["macd_dea"] = g["macd_dif"].ewm(span=9, adjust=False).mean()
    g["macd_hist"] = 2 * (g["macd_dif"] - g["macd_dea"])

    mid = g["ma20"]
    sd20 = close.rolling(20, min_periods=20).std()
    g["boll_up"] = mid + 2 * sd20
    g["boll_low"] = mid - 2 * sd20
    g["boll_width"] = (g["boll_up"] - g["boll_low"]) / mid
    g["boll_pos"] = (close - g["boll_low"]) / (g["boll_up"] - g["boll_low"])

    g["atr14"] = atr(g, 14)
    g["atr_pct"] = g["atr14"] / close
    g["vol20"] = g["ret1"].rolling(20, min_periods=20).std() * np.sqrt(252)

    g["mom5"] = close / close.shift(5) - 1
    g["mom20"] = close / close.shift(20) - 1
    g["mom60"] = close / close.shift(60) - 1
    g["reversal1"] = -g["ret1"]

    # 市场 beta：60 日滚动 cov(r_i, r_m) / var(r_m)
    m = mkt.reindex(g["date"]).to_numpy()
    r = g["ret1"].to_numpy()
    s = pd.Series(r, index=g.index)
    ms = pd.Series(m, index=g.index)
    cov = s.rolling(60, min_periods=40).cov(ms)
    var = ms.rolling(60, min_periods=40).var()
    g["beta60"] = cov / var.replace(0, np.nan)

    # 标签：未来 1 日 / 5 日收益（只做监督信号，不入特征）
    g["fwd1"] = close.shift(-1) / close - 1
    g["fwd5"] = close.shift(-5) / close - 1
    g["y_next_up"] = (g["fwd1"] > 0).astype("Int64")
    return g


FACTORS = [
    "mom5",
    "mom20",
    "reversal1",
    "vol20",
    "volratio",
    "rsi14",
    "macd_hist",
    "boll_width",
    "atr_pct",
    "beta60",
]


def build(clean: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    clean = clean.sort_values(["code", "date"]).copy()
    # 市场收益：优先用沪深300，没有则用全样本等权平均
    if (clean["code"] == "000300").any():
        idx = clean[clean["code"] == "000300"].sort_values("date").set_index("date")["close"]
        mkt = idx.pct_change()
    else:
        tmp = clean.copy()
        tmp["_r"] = tmp.groupby("code", sort=False)["close"].pct_change()
        mkt = tmp.groupby("date")["_r"].mean()

    out = [
        add_features(g, mkt)
        for _, g in clean.groupby("code", sort=False)
    ]
    panel = pd.concat(out, ignore_index=True).sort_values(["date", "code"])

    # 横截面 z-score：同日全部股票内标准化，消除市场整体涨跌的共模影响
    for f in FACTORS:
        mu = panel.groupby("date")[f].transform("mean")
        sd = panel.groupby("date")[f].transform("std")
        panel[f"z_{f}"] = (panel[f] - mu) / sd.replace(0, np.nan)

    stocks = (
        panel.groupby("code")
        .agg(name=("name", "last"), rows=("date", "size"), first=("date", "min"), last=("date", "max"))
        .reset_index()
    )
    stocks["name"] = stocks["name"].astype(str)
    return panel, stocks


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s | %(message)s", stream=sys.stdout)
    clean = pd.read_pickle(C.PROCESSED / "panel_clean.pkl")
    panel, stocks = build(clean)
    panel.to_pickle(C.PROCESSED / "panel.pkl")
    panel.to_csv(C.PROCESSED / "panel.csv.gz", index=False, encoding="utf-8-sig", compression="gzip")
    stocks.to_csv(C.PROCESSED / "stocks.csv", index=False, encoding="utf-8-sig")
    meta = {
        "rows": int(len(panel)),
        "stocks": int(panel["code"].nunique()),
        "dates": int(panel["date"].nunique()),
        "features": FACTORS,
        "range": [panel["date"].min().strftime("%Y-%m-%d"), panel["date"].max().strftime("%Y-%m-%d")],
        "nan_ratio": {c: round(float(panel[c].isna().mean()), 4) for c in FACTORS},
    }
    (C.REPORTS / "feature_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("特征完成: %d 行 × %d 只 × %d 因子 -> panel.pkl", meta["rows"], meta["stocks"], len(FACTORS))


if __name__ == "__main__":
    main()
