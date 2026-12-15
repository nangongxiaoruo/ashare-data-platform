"""探索性分析与因子有效性检验。

输出全部落到 reports/analysis_report.json，看板与报告共用同一份数字，避免"图上一个数、正文另一个数"。
"""
from __future__ import annotations

import json
import logging
import sys

import numpy as np
import pandas as pd

from . import config as C
from .preprocess import FACTORS

log = logging.getLogger("analysis")
TRADING_DAYS = 252


def jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        return None if not np.isfinite(obj) else round(float(obj), 6)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, pd.Timestamp):
        return obj.strftime("%Y-%m-%d")
    return obj


def max_drawdown(cum: pd.Series) -> float:
    peak = cum.cummax()
    return float((cum / peak - 1).min())


def kmeans(X: np.ndarray, k: int, iters: int = 200, seed: int = 7) -> tuple[np.ndarray, np.ndarray]:
    """手写 k-means++：返回 (labels, centers)。样本量只有几百，纯 numpy 足够。"""
    rng = np.random.default_rng(seed)
    n = len(X)
    centers = [X[rng.integers(n)]]
    for _ in range(1, k):
        d2 = np.min(((X[:, None, :] - np.array(centers)[None, :, :]) ** 2).sum(-1), axis=1)
        prob = d2 / d2.sum() if d2.sum() > 0 else np.ones(n) / n
        centers.append(X[rng.choice(n, p=prob)])
    centers = np.array(centers, dtype=float)
    labels = np.zeros(n, dtype=int)
    for _ in range(iters):
        dist = ((X[:, None, :] - centers[None, :, :]) ** 2).sum(-1)
        new_labels = dist.argmin(1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for j in range(k):
            if (labels == j).any():
                centers[j] = X[labels == j].mean(0)
    return labels, centers


def factor_ic(panel: pd.DataFrame) -> list[dict]:
    """Rank IC：每个交易日横截面上因子值与未来 5 日收益的 Spearman 相关。

    Spearman = 秩变换后的 Pearson，逐日分组计算即可，不需要 scipy。
    """
    out = []
    fwd_rank = panel.groupby("date")["fwd5"].rank()
    for f in FACTORS:
        col = f"z_{f}"
        if col not in panel:
            continue
        r = panel.groupby("date")[col].rank()
        tmp = pd.DataFrame({"date": panel["date"], "a": r, "b": fwd_rank}).dropna()
        g = tmp.groupby("date")
        ma, mb = g["a"].transform("mean"), g["b"].transform("mean")
        cov = ((tmp["a"] - ma) * (tmp["b"] - mb)).groupby(tmp["date"]).sum()
        va = ((tmp["a"] - ma) ** 2).groupby(tmp["date"]).sum()
        vb = ((tmp["b"] - mb) ** 2).groupby(tmp["date"]).sum()
        ic = (cov / np.sqrt(va * vb)).replace([np.inf, -np.inf], np.nan).dropna()
        if len(ic) < 30:
            continue
        mean_ic = float(ic.mean())
        std_ic = float(ic.std())
        out.append(
            {
                "factor": f,
                "mean_ic": mean_ic,
                "std_ic": std_ic,
                "icir": mean_ic / std_ic if std_ic else None,
                "t_stat": mean_ic / std_ic * np.sqrt(len(ic)) if std_ic else None,
                "positive_ratio": float((ic > 0).mean()),
                "days": int(len(ic)),
                "series": [round(float(x), 4) for x in ic.tail(60)],
            }
        )
    out.sort(key=lambda x: -(abs(x["mean_ic"]) if x["mean_ic"] is not None else 0))
    return out


def build(panel: pd.DataFrame, stocks: pd.DataFrame) -> dict:
    panel = panel.copy()
    panel["date"] = pd.to_datetime(panel["date"])
    stock_only = panel[~panel["code"].isin(["000300", "000001"])]

    # ---- 市场概览 ----
    ret_wide = stock_only.pivot_table(index="date", columns="code", values="ret1")
    market_ret = ret_wide.mean(axis=1).dropna()
    idx = panel[panel["code"] == "000300"].sort_values("date")
    benchmark = idx.set_index("date")["close"]
    bench_cum = benchmark / benchmark.iloc[0] - 1
    eq_cum = (1 + market_ret).cumprod() - 1
    yearly = market_ret.groupby(market_ret.index.year).apply(lambda x: (1 + x).prod() - 1)

    # ---- 收益分布 ----
    r = market_ret.dropna()
    hist_counts, hist_edges = np.histogram(r * 100, bins=60, range=(-8, 8))
    distribution = {
        "bins": [round(float(x), 3) for x in hist_edges[:-1]],
        "counts": [int(x) for x in hist_counts],
        "mean_pct": float(r.mean() * 100),
        "std_pct": float(r.std() * 100),
        "skew": float(r.skew()),
        "kurt": float(r.kurt()),
        "positive_ratio": float((r > 0).mean()),
        "var95_pct": float(r.quantile(0.05) * 100),
        "max_up_pct": float(r.max() * 100),
        "max_down_pct": float(r.min() * 100),
        "days": int(len(r)),
    }

    # ---- 个股风险表 ----
    rows = []
    for code, g in stock_only.groupby("code", sort=False):
        g = g.sort_values("date")
        rr = g["ret1"].dropna()
        if len(rr) < 120:
            continue
        cum = (1 + rr).cumprod()
        ann_ret = cum.iloc[-1] ** (TRADING_DAYS / len(rr)) - 1
        ann_vol = rr.std() * np.sqrt(TRADING_DAYS)
        sharpe = ann_ret / ann_vol if ann_vol else np.nan
        rows.append(
            {
                "code": code,
                "name": str(g["name"].iloc[-1]),
                "ann_ret": float(ann_ret),
                "ann_vol": float(ann_vol),
                "sharpe": float(sharpe),
                "maxdd": max_drawdown(cum),
                "var95": float(rr.quantile(0.05)),
                "winrate": float((rr > 0).mean()),
                "beta": float(g["beta60"].mean()) if g["beta60"].notna().any() else np.nan,
                "last_close": float(g["close"].iloc[-1]),
                "total_ret": float(cum.iloc[-1] - 1),
            }
        )
    risk = pd.DataFrame(rows)
    risk = risk.replace([np.inf, -np.inf], np.nan).dropna(subset=["ann_ret", "ann_vol"])

    # ---- 相关性 ----
    liquid = stock_only.groupby("code")["amount"].mean().sort_values(ascending=False)
    top_codes = list(liquid.head(40).index)
    corr = ret_wide[top_codes].corr()
    full_corr = ret_wide[list(liquid.head(120).index)].corr()
    iu = np.triu_indices_from(full_corr.values, k=1)
    avg_corr = float(np.nanmean(full_corr.values[iu]))
    pairs = []
    for i in range(len(corr)):
        for j in range(i + 1, len(corr)):
            v = corr.iloc[i, j]
            if np.isfinite(v):
                pairs.append((corr.index[i], corr.index[j], float(v)))
    pairs.sort(key=lambda x: -x[2])
    name_map = dict(zip(stocks["code"], stocks["name"]))
    top_pairs = [
        {"a": a, "b": b, "a_name": name_map.get(a, a), "b_name": name_map.get(b, b), "corr": v}
        for a, b, v in pairs[:8]
    ]

    # ---- 聚类：按风险收益特征分 6 组 ----
    feat_cols = ["ann_ret", "ann_vol", "sharpe", "maxdd", "beta"]
    X = risk[feat_cols].to_numpy(dtype=float)
    X = (X - X.mean(0)) / X.std(0)
    labels, _ = kmeans(X, k=6, seed=11)
    risk["cluster"] = labels
    clusters = []
    for cl in sorted(set(labels)):
        sub = risk[risk["cluster"] == cl]
        clusters.append(
            {
                "cluster": int(cl),
                "size": int(len(sub)),
                "ann_ret": float(sub["ann_ret"].mean()),
                "ann_vol": float(sub["ann_vol"].mean()),
                "sharpe": float(sub["sharpe"].mean()),
                "maxdd": float(sub["maxdd"].mean()),
                "members": [
                    {"code": c, "name": n}
                    for c, n in sub.sort_values("sharpe", ascending=False)[["code", "name"]].head(8).values
                ],
            }
        )

    # ---- 因子 IC ----
    ic = factor_ic(panel)

    # ---- 质量报告 ----
    quality_path = C.REPORTS / "quality_report.json"
    quality = json.loads(quality_path.read_text(encoding="utf-8")) if quality_path.exists() else {}

    return jsonable(
        {
            "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
            "overview": {
                "rows": int(len(panel)),
                "stocks": int(stock_only["code"].nunique()),
                "days": int(panel["date"].nunique()),
                "start": panel["date"].min().strftime("%Y-%m-%d"),
                "end": panel["date"].max().strftime("%Y-%m-%d"),
                "avg_corr": avg_corr,
                "market_ann_ret": float((1 + market_ret.mean()) ** TRADING_DAYS - 1),
                "market_ann_vol": float(market_ret.std() * np.sqrt(TRADING_DAYS)),
                "market_maxdd": max_drawdown((1 + market_ret).cumprod()),
                "benchmark_total_ret": float(bench_cum.iloc[-1]) if len(bench_cum) else None,
            },
            "market": {
                "dates": [d.strftime("%Y-%m-%d") for d in bench_cum.index],
                "benchmark_cum": [round(float(x), 4) for x in bench_cum.values],
                "equal_weight_cum": [round(float(eq_cum.get(d, np.nan)), 4) for d in bench_cum.index],
                "yearly": [{"year": int(y), "ret": float(v)} for y, v in yearly.items()],
            },
            "distribution": distribution,
            "risk_table": risk.sort_values("sharpe", ascending=False).to_dict("records"),
            "correlation": {
                "codes": [str(c) for c in corr.columns],
                "names": [name_map.get(c, c) for c in corr.columns],
                "matrix": [[None if not np.isfinite(v) else round(float(v), 3) for v in row] for row in corr.values],
                "top_pairs": top_pairs,
            },
            "clusters": clusters,
            "factor_ic": ic,
            "quality": quality,
        }
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s | %(message)s", stream=sys.stdout)
    panel = pd.read_pickle(C.PROCESSED / "panel.pkl")
    stocks = pd.read_csv(C.PROCESSED / "stocks.csv", dtype={"code": str})
    report = build(panel, stocks)
    (C.REPORTS / "analysis_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    log.info(
        "分析完成: %d 行 / %d 只 / 平均相关 %.3f / 最强因子 %s",
        report["overview"]["rows"],
        report["overview"]["stocks"],
        report["overview"]["avg_corr"],
        report["factor_ic"][0]["factor"] if report["factor_ic"] else "-",
    )


if __name__ == "__main__":
    main()
