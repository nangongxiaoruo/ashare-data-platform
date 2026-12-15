"""风险预警模型：手写逻辑回归 + 严格 walk-forward 验证 + 风险过滤组合回测。

建模目标不是"猜涨跌"，而是"预测未来 5 日波动率是否进入高波动区间"。
实测中收益方向在日/周频上的线性可预测性接近 0（AUC≈0.49），而波动率有很强的
持续性，线性模型即可取得显著 AUC——这也更贴近"风控"这一真实业务目标：
把高波动股票从组合里剔掉，换取更低的回撤和更高的夏普。

刻意不用 sklearn：
1. 离线环境装不上；
2. 作业要求"算法自己实现"，梯度下降与 AUC 都自己写，报告里能逐行解释。

防泄漏的三条硬约束：
- 特征只用 t 日及以前（preprocess 已保证），标签是 t+1..t+5 的未来波动；
- 训练集永远在测试集之前，不做随机打乱；
- 标准化参数只用训练折统计（横截面 z-score 本身不跨时间，无泄漏）。
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import config as C

log = logging.getLogger("model")
FEATURES = [
    "z_mom5",
    "z_mom20",
    "z_reversal1",
    "z_vol20",
    "z_volratio",
    "z_rsi14",
    "z_macd_hist",
    "z_boll_width",
    "z_atr_pct",
    "z_beta60",
]
FEATURE_CN = {
    "z_mom5": "5日动量",
    "z_mom20": "20日动量",
    "z_reversal1": "1日反转",
    "z_vol20": "20日波动率",
    "z_volratio": "量比",
    "z_rsi14": "RSI14",
    "z_macd_hist": "MACD柱",
    "z_boll_width": "布林带宽",
    "z_atr_pct": "ATR占比",
    "z_beta60": "60日Beta",
}


def sigmoid(z: np.ndarray) -> np.ndarray:
    z = np.clip(z, -35, 35)
    return 1.0 / (1.0 + np.exp(-z))


def fit_logistic(X: np.ndarray, y: np.ndarray, l2: float, lr: float, epochs: int) -> np.ndarray:
    """Adam 优化的小批量全量梯度下降；返回 [bias, w...]。"""
    n, d = X.shape
    Xb = np.c_[np.ones(n), X]
    w = np.zeros(d + 1)
    m = np.zeros_like(w)
    v = np.zeros_like(w)
    b1, b2, eps = 0.9, 0.999, 1e-8
    for t in range(1, epochs + 1):
        p = sigmoid(Xb @ w)
        grad = Xb.T @ (p - y) / n
        grad[1:] += l2 * w[1:]
        m = b1 * m + (1 - b1) * grad
        v = b2 * v + (1 - b2) * grad**2
        mhat = m / (1 - b1**t)
        vhat = v / (1 - b2**t)
        w -= lr * mhat / (np.sqrt(vhat) + eps)
    return w


def auc_score(y: np.ndarray, p: np.ndarray) -> float:
    """Mann-Whitney U 形式，平局用平均秩。"""
    y = np.asarray(y).astype(int)
    n_pos = int(y.sum())
    n_neg = len(y) - n_pos
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    ranks = pd.Series(p).rank(method="average").to_numpy()
    return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def roc_curve(y: np.ndarray, p: np.ndarray, n_points: int = 80) -> tuple[list[float], list[float]]:
    qs = np.unique(np.quantile(p, np.linspace(0, 1, n_points)))
    fpr, tpr = [], []
    for th in qs:
        pred = p >= th
        tp = int((pred & (y == 1)).sum())
        fp = int((pred & (y == 0)).sum())
        fn = int((~pred & (y == 1)).sum())
        tn = int((~pred & (y == 0)).sum())
        fpr.append(fp / max(1, fp + tn))
        tpr.append(tp / max(1, tp + fn))
    # 排序保证曲线单调，便于前端直接画
    pairs = sorted(zip(fpr, tpr))
    return [round(x, 4) for x, _ in pairs], [round(y_, 4) for _, y_ in pairs]


def forward_vol(data: pd.DataFrame, horizon: int) -> pd.Series:
    """未来 horizon 日已实现波动率（年化前），直接用 shift(-k) 构造，保证不含 t 日信息以外的未来。"""
    g = data.groupby("code")["ret1"]
    sq = sum(g.shift(-k) ** 2 for k in range(1, horizon + 1))
    return np.sqrt(sq / horizon)


def latest_risk_alerts(panel: pd.DataFrame, threshold: float = 0.65) -> dict:
    """只用已知未来 5 日结果的旧样本训练，对最新交易日生成预警。"""
    data = panel[~panel["code"].isin(["000300"])].dropna(subset=FEATURES + ["ret1"]).copy()
    data["date"] = pd.to_datetime(data["date"])
    data = data.sort_values(["code", "date"])
    data["fvol"] = forward_vol(data, C.MODEL_CFG.horizon)
    labeled = data.dropna(subset=["fvol"])
    labeled = labeled.copy()
    labeled["y"] = (labeled["fvol"] > labeled.groupby("date")["fvol"].transform("median")).astype(int)
    train_dates = sorted(labeled["date"].unique())[-C.MODEL_CFG.train_days:]
    train = labeled[labeled["date"].isin(train_dates)]
    if len(train_dates) < C.MODEL_CFG.train_days or len(train) < 1000:
        raise ValueError("可用于预警训练的历史交易日不足")
    w = fit_logistic(train[FEATURES].to_numpy(float), train["y"].to_numpy(int),
                     C.MODEL_CFG.l2, C.MODEL_CFG.lr, C.MODEL_CFG.epochs)
    asof = data["date"].max()
    latest = data[data["date"] == asof].copy()
    X = latest[FEATURES].to_numpy(float)
    latest["risk_score"] = sigmoid(np.c_[np.ones(len(X)), X] @ w)
    alerts = []
    for _, row in latest[latest["risk_score"] >= threshold].sort_values("risk_score", ascending=False).iterrows():
        contributions = [(float(row[f] * w[i + 1]), f, float(row[f])) for i, f in enumerate(FEATURES)]
        reasons = [f"{FEATURE_CN[f]}{'偏高' if z > 0 else '偏低'}（贡献 {effect:+.2f}）"
                   for effect, f, z in sorted(contributions, reverse=True) if effect > 0][:2]
        alerts.append({"code": str(row["code"]), "name": str(row["name"]),
                       "score": round(float(row["risk_score"]), 4), "reasons": reasons,
                       "close": round(float(row["close"]), 2)})
    return {"asof": asof.strftime("%Y-%m-%d"),
            "trained_through": pd.Timestamp(train_dates[-1]).strftime("%Y-%m-%d"),
            "generated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
            "threshold": threshold, "scored": int(len(latest)), "total": len(alerts),
            "alerts": alerts}


def walk_forward(panel: pd.DataFrame) -> dict:
    cfg = C.MODEL_CFG
    horizon = cfg.horizon
    lab = f"fwd{horizon}"
    data = panel.dropna(subset=FEATURES + ["ret1"]).copy()
    data["date"] = pd.to_datetime(data["date"])
    data = data.sort_values(["code", "date"])
    data["fvol"] = forward_vol(data, horizon)
    data = data.dropna(subset=["fvol", lab]).sort_values(["date", "code"])
    dates = np.sort(pd.Index(data["date"].unique()))
    if len(dates) < cfg.train_days + cfg.test_days:
        raise SystemExit("可用交易日不足，无法做 walk-forward")

    X_all = data[FEATURES].to_numpy(dtype=float)
    # 标签：未来 5 日波动率是否高于当日截面中位数（高波动 = 1）。
    # 用截面中位数而不是绝对阈值，避免牛熊切换时正负样本比例失衡。
    data["is_risky"] = (data["fvol"] > data.groupby("date")["fvol"].transform("median")).astype(int)
    y_all = data["is_risky"].to_numpy()
    # 日期转整数编号后做区间切片：np.isin 对 object/datetime 数组是 O(n*m)，
    # 之前 13 折各调用一次会把训练拖到半小时以上。
    d_code = pd.factorize(data["date"], sort=True)[0]
    r_all = data[lab].to_numpy(dtype=float)
    code_all = data["code"].to_numpy()
    name_map = dict(zip(data["code"], data["name"].astype(str)))

    preds = np.full(len(data), np.nan)
    fold_rows, weights = [], []
    i = cfg.train_days
    while i < len(dates):
        train_dates = dates[max(0, i - cfg.train_days) : i]
        test_dates = dates[i : i + cfg.test_days]
        tr = (d_code >= i - cfg.train_days) & (d_code < i)
        te = (d_code >= i) & (d_code < i + cfg.test_days)
        if te.sum() < 100 or tr.sum() < 1000:
            i += cfg.step_days
            continue
        w = fit_logistic(X_all[tr], y_all[tr], cfg.l2, cfg.lr, cfg.epochs)
        p = sigmoid(np.c_[np.ones(te.sum()), X_all[te]] @ w)
        idx = np.where(te)[0]
        preds[idx] = p
        fold_auc = round(auc_score(y_all[te], p), 4)
        log.info(
            "折 %d/%d 训练 %s~%s 测试 %s~%s | AUC %.4f",
            len(fold_rows) + 1,
            int(np.ceil((len(dates) - cfg.train_days) / cfg.step_days)),
            pd.Timestamp(train_dates[0]).strftime("%Y-%m"),
            pd.Timestamp(train_dates[-1]).strftime("%Y-%m"),
            pd.Timestamp(test_dates[0]).strftime("%Y-%m"),
            pd.Timestamp(test_dates[-1]).strftime("%Y-%m"),
            fold_auc,
        )
        fold_rows.append(
            {
                "train_start": pd.Timestamp(train_dates[0]).strftime("%Y-%m-%d"),
                "train_end": pd.Timestamp(train_dates[-1]).strftime("%Y-%m-%d"),
                "test_start": pd.Timestamp(test_dates[0]).strftime("%Y-%m-%d"),
                "test_end": pd.Timestamp(test_dates[-1]).strftime("%Y-%m-%d"),
                "n_train": int(tr.sum()),
                "n_test": int(te.sum()),
                "auc": round(auc_score(y_all[te], p), 4),
                "acc": round(float(((p >= 0.5) == y_all[te]).mean()), 4),
            }
        )
        weights.append(w)
        i += cfg.step_days

    mask = ~np.isnan(preds)
    y, p = y_all[mask], preds[mask]
    dtest = pd.to_datetime(dates[d_code[mask]])
    rtest = r_all[mask]
    codes = code_all[mask]

    acc = float(((p >= 0.5) == y).mean())
    tp = int(((p >= 0.5) & (y == 1)).sum())
    fp = int(((p >= 0.5) & (y == 0)).sum())
    fn = int(((p < 0.5) & (y == 1)).sum())
    tn = int(((p < 0.5) & (y == 0)).sum())
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    f1 = 2 * precision * recall / max(1e-12, precision + recall)
    brier = float(((p - y) ** 2).mean())
    base_up = float(y.mean())
    base_acc = max(base_up, 1 - base_up)

    # ---- 回测：每 5 个交易日调仓，按"1/风险分"反比加权（风险预算），等权作基准 ----
    # 成本口径：cost_bps 单边（佣金+印花税+滑点），换手率按权重变化的 L1/2 计。
    # 周频而非日频，避免 0.1% 的单边成本把收益吃光（日频版本实测年化 -30% 以上）。
    bt = pd.DataFrame({"date": dtest, "p": p, "r": rtest, "code": codes})
    trade_dates = list(pd.Index(bt["date"].unique()))[:: cfg.rebalance_days]
    rows = []
    prev_w = pd.Series(dtype=float)
    for d in trade_dates:
        g = bt[bt["date"] == d].set_index("code")
        raw = (1.0 - g["p"]).clip(lower=0.02)  # 风险分越低权重越高，下限防止权重爆炸
        w = raw / raw.sum()
        gross = float((w * g["r"]).sum())
        mkt = float(g["r"].mean())
        idx = w.index.union(prev_w.index)
        turnover = float((w.reindex(idx, fill_value=0) - prev_w.reindex(idx, fill_value=0)).abs().sum() / 2)
        cost = cfg.cost_bps / 1e4 * turnover * 2  # 卖出旧仓 + 买入新仓
        rows.append(
            {
                "date": d,
                "gross": gross,
                "market": mkt,
                "net": gross - cost,
                "turnover": turnover,
                "n": len(g),
            }
        )
        prev_w = w
    daily_df = pd.DataFrame(rows)
    daily_df["strat_cum"] = (1 + daily_df["net"]).cumprod() - 1
    daily_df["mkt_cum"] = (1 + daily_df["market"]).cumprod() - 1

    excess = float(daily_df["strat_cum"].iloc[-1] - daily_df["mkt_cum"].iloc[-1])
    # 年化指标：每周一条记录，一年按 52 周折算
    def perf(cum: pd.Series, weekly: pd.Series) -> dict:
        n = len(weekly)
        ann = float((1 + cum.iloc[-1]) ** (52 / max(1, n)) - 1)
        vol = float(weekly.std() * np.sqrt(52))
        mdd = float((cum + 1).div((cum + 1).cummax()).sub(1).min())
        return {
            "ann_ret": round(ann, 4),
            "ann_vol": round(vol, 4),
            "sharpe": round(ann / vol, 3) if vol > 1e-9 else 0.0,
            "maxdd": round(mdd, 4),
        }

    perf_strat = perf(daily_df["strat_cum"], daily_df["net"])
    perf_bench = perf(daily_df["mkt_cum"], daily_df["market"])

    # 因子重要性：各折 |系数| 归一化后平均
    W = np.array([w[1:] for w in weights])
    imp = np.abs(W).mean(0)
    imp = imp / imp.sum() if imp.sum() > 0 else imp

    detail = pd.DataFrame(
        {
            "date": [d.strftime("%Y-%m-%d") for d in dtest],
            "code": codes,
            "name": [name_map.get(c, c) for c in codes],
            "p": np.round(p, 5),
            "y": y,
            "fwd5": np.round(rtest, 6),
        }
    )
    detail.to_csv(C.REPORTS / "model_predictions.csv", index=False, encoding="utf-8-sig")

    return {
        "horizon": horizon,
        "rebalance_days": cfg.rebalance_days,
        "label_cn": f"未来{horizon}个交易日是否进入高波动区间（高于截面中位数）",
        "features": FEATURES,
        "feature_cn": FEATURE_CN,
        "folds": fold_rows,
        "metrics": {
            "auc": round(auc_score(y, p), 4),
            "acc": round(acc, 4),
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "brier": round(brier, 4),
            "base_up_ratio": round(base_up, 4),
            "base_acc": round(base_acc, 4),
            "n_test": int(mask.sum()),
            "n_days": int(len(daily_df)),
        },
        "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "roc": dict(zip(("fpr", "tpr"), roc_curve(y, p))),
        "importance": [
            {"feature": FEATURES[i], "name": FEATURE_CN[FEATURES[i]], "value": round(float(imp[i]), 4)}
            for i in np.argsort(-imp)
        ],
        "equity": {
            "dates": [d.strftime("%Y-%m-%d") for d in daily_df["date"]],
            "strategy": [round(float(x), 4) for x in daily_df["strat_cum"]],
            "benchmark": [round(float(x), 4) for x in daily_df["mkt_cum"]],
            "excess": round(excess, 4),
            "avg_turnover": round(float(daily_df["turnover"].mean()), 4),
            "final": round(float(daily_df["strat_cum"].iloc[-1]), 4),
            "perf_strategy": perf_strat,
            "perf_benchmark": perf_bench,
        },
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s | %(message)s", stream=sys.stdout)
    panel = pd.read_pickle(C.PROCESSED / "panel.pkl")
    report = walk_forward(panel)
    alerts = latest_risk_alerts(panel)
    (C.REPORTS / "model_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    (C.REPORTS / "risk_alerts.json").write_text(json.dumps(alerts, ensure_ascii=False, indent=2), encoding="utf-8")
    m = report["metrics"]
    log.info(
        "模型完成: AUC %.4f | ACC %.4f (基线 %.4f) | 测试 %d 条 / %d 天 | 策略 %.2f%% vs 基准 %.2f%%",
        m["auc"],
        m["acc"],
        m["base_acc"],
        m["n_test"],
        m["n_days"],
        report["equity"]["final"] * 100,
        report["equity"]["benchmark"][-1] * 100,
    )


if __name__ == "__main__":
    main()
