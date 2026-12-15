## 第 8 章 `src/analysis.py`：所有"结论数字"的产地

269 行。它的产物 `reports/analysis_report.json` 是**报告、看板、答辩 PPT 三处的唯一数据源**——这是刻意的：如果图上是 0.25、正文写 0.35，答辩时会被当场戳穿。

### 8.1 结构

| 行 | 名字 | 作用 |
|---|---|---|
| 21–34 | `jsonable` | 把 numpy 类型转成 JSON 可序列化 |
| 37–39 | `max_drawdown` | 最大回撤 |
| 42–62 | `kmeans` | 手写 k-means++ |
| 65–101 | `factor_ic` | 逐日 Rank IC |
| 104–248 | `build` | 主分析流程（6 大块） |
| 251–266 | `main` | 入口 |

### 8.2 `jsonable`：为什么必须写这个（21–34）

```python
if isinstance(obj, (np.integer,)): return int(obj)
if isinstance(obj, (np.floating, float)):
    return None if not np.isfinite(obj) else round(float(obj), 6)
if isinstance(obj, (np.bool_,)): return bool(obj)
if isinstance(obj, pd.Timestamp): return obj.strftime("%Y-%m-%d")
```
`json.dumps` **不认识** numpy 类型，会抛 `TypeError: Object of type int64 is not JSON serializable`。

三个额外处理：

1. `np.float64` 里可能有 `NaN`/`inf`，而标准 JSON **不支持**这两个值（`json.dumps(float('nan'))` 会输出非法的 `NaN` 字面量，前端 `JSON.parse` 直接崩）→ 转成 `None`
2. `round(..., 6)`：浮点尾数（`0.25000000000000006`）很难看，也容易让人误以为精度很高
3. 递归处理 dict/list：**嵌套结构里也可能有 numpy 类型**，必须一路转到底

### 8.3 `max_drawdown`（37–39）

```python
peak = cum.cummax()
return float((cum / peak - 1).min())
```
`cummax()` 是"到目前为止的历史最高点"，`cum / peak - 1` 就是"相对历史最高点跌了多少"，取最小值即最大回撤。

一行代码但有一个前提：**`cum` 必须是累计净值（从 1 开始）**，不能是收益率序列。

### 8.4 `kmeans`：手写 k-means++（42–62）

为什么手写？因为只对 300 个点聚 6 类，numpy 十行就够，装 sklearn 不划算。

**① 初始化用 k-means++（44–51）**
```python
centers = [X[rng.integers(n)]]
for _ in range(1, k):
    d2 = np.min(((X[:, None, :] - np.array(centers)[None, :, :]) ** 2).sum(-1), axis=1)
    prob = d2 / d2.sum() if d2.sum() > 0 else np.ones(n) / n
    centers.append(X[rng.choice(n, p=prob)])
```
第一个中心随机选；之后每次选**离已有中心越远、概率越大**的点。

`X[:, None, :]` 把 `(n,d)` 变成 `(n,1,d)`，`centers[None]` 是 `(1,k,d)`，广播相减得 `(n,k,d)`，平方求和得 `(n,k)` 的距离矩阵。**这是 numpy 的"无循环距离计算"标准写法**。

**为什么不用纯随机初始化？** 两个中心可能挨在一起，最后分出一个空簇（某个 cluster 一个点都没有），结果不稳定。

**② 迭代（52–61）**
```python
for _ in range(iters):
    dist = ((X[:, None, :] - centers[None, :, :]) ** 2).sum(-1)
    new_labels = dist.argmin(1)
    if np.array_equal(new_labels, labels):
        break
    labels = new_labels
    for j in range(k):
        if (labels == j).any():
            centers[j] = X[labels == j].mean(0)
```
- `argmin(1)`：每个点选最近的簇
- `np.array_equal(...)`：**标签不再变化即收敛**，提前退出（否则固定跑 200 轮）
- `if (labels == j).any()`：**空簇保护**。如果某簇没点，`X[labels==j].mean(0)` 会得到 `NaN` 并污染后续所有距离

### 8.5 `factor_ic`：不装 scipy 算 Spearman（65–101）

Rank IC 的定义：**每个交易日**，把因子值和未来 5 日收益都转成排名，然后算这两组排名的 Pearson 相关；最后把所有交易日的 IC 汇总。

**① 先算一次"未来收益的排名"（71）**
```python
fwd_rank = panel.groupby("date")["fwd5"].rank()
```
**为什么按 date 分组？** 因为"截面"意味着同一天内比较。如果全局排名，跨日期比较毫无意义。

**② 逐因子算秩相关（72–83）**
```python
r = panel.groupby("date")[col].rank()
tmp = pd.DataFrame({"date": panel["date"], "a": r, "b": fwd_rank}).dropna()
g = tmp.groupby("date")
ma, mb = g["a"].transform("mean"), g["b"].transform("mean")
cov = ((tmp["a"] - ma) * (tmp["b"] - mb)).groupby(tmp["date"]).sum()
va = ((tmp["a"] - ma) ** 2).groupby(tmp["date"]).sum()
vb = ((tmp["b"] - mb) ** 2).groupby(tmp["date"]).sum()
ic = (cov / np.sqrt(va * vb)).replace([np.inf, -np.inf], np.nan).dropna()
```
这是**相关系数公式的逐日手写版**：

```
ρ = Σ(x-x̄)(y-ȳ) / sqrt( Σ(x-x̄)² · Σ(y-ȳ)² )
```

`transform("mean")` 返回与分组等长的均值序列，所以 `tmp["a"] - ma` 是逐行减去"当日均值"。

**③ 统计量（84–99）**
```python
mean_ic = float(ic.mean())
std_ic = float(ic.std())
"icir": mean_ic / std_ic
"t_stat": mean_ic / std_ic * np.sqrt(len(ic))
"positive_ratio": float((ic > 0).mean())
"days": int(len(ic))
```
- **IC 均值**：因子方向与强度。|IC| > 0.03 在这个样本里就算显著
- **ICIR** = IC 均值 / IC 标准差：稳定性。同样的均值，波动越小越可靠
- **t 值** = ICIR × sqrt(天数)：`|t| > 2` 表示"不是运气"
- **正比例**：IC > 0 的天数占比，看方向是否稳定

`if len(ic) < 30: continue`：不到 30 天算 IC 没意义，直接跳过。

### 8.6 `build`：六大块（104–248）

**① 市场概览（109–116）**
```python
ret_wide = stock_only.pivot_table(index="date", columns="code", values="ret1")
market_ret = ret_wide.mean(axis=1).dropna()
idx = panel[panel["code"] == "000300"].sort_values("date")
benchmark = idx.set_index("date")["close"]
bench_cum = benchmark / benchmark.iloc[0] - 1
eq_cum = (1 + market_ret).cumprod() - 1
```
- `pivot_table`：长表 → **宽表**（行=日期，列=股票）。之后所有"横向"运算（均值、相关）都基于这个矩阵
- `market_ret = 每行均值` = **等权组合**的日收益
- `bench_cum`：沪深 300 的累计收益（`/第一个值 - 1` 即归一到 0）
- `eq_cum`：等权组合的累计收益（逐日复利）

**为什么要有两条曲线？** 报告里的关键洞察是"等权基准长期跑赢沪深 300"——因为沪深 300 是市值加权，被大市值股票拖累，而等权给小盘股同样权重，在 2021–2025 的小盘行情里更占优。

**② 收益分布（118–133）**
```python
hist_counts, hist_edges = np.histogram(r * 100, bins=60, range=(-8, 8))
```
`r * 100` 转成百分比，`range=(-8, 8)` 固定区间（截掉极值，否则 60 个箱全挤在中间）。

`counts` 之和 = 1,209 ≈ 交易日数——**这说明"counts"实际是"每个箱里有几个交易日"**，画图时 y 轴要标"日均股票数"是不对的，应该是"交易日数"。这一点在画图时踩过坑（见第 12 章）。

**③ 个股风险表（135–162）**
```python
cum = (1 + rr).cumprod()
ann_ret = cum.iloc[-1] ** (TRADING_DAYS / len(rr)) - 1
ann_vol = rr.std() * np.sqrt(TRADING_DAYS)
sharpe = ann_ret / ann_vol
```
- **年化收益**用复利反推：`(最终净值)^(252/天数) - 1`。注意不是"总收益 / 年数"
- **年化波动**用 `日标准差 × sqrt(252)`（波动按平方根时间缩放）
- **夏普**这里用"年化收益 / 年化波动"，**没有减无风险利率**（简化处理，报告里说明了）

`if len(rr) < 120: continue`：不足半年数据的股票不进风险表（统计量不可靠）。

`beta: float(g["beta60"].mean())`：用 60 日滚动 beta 的**均值**代表长期 beta。

**④ 相关性（164–182）**
```python
liquid = stock_only.groupby("code")["amount"].mean().sort_values(ascending=False)
top_codes = list(liquid.head(40).index)
corr = ret_wide[top_codes].corr()
full_corr = ret_wide[list(liquid.head(120).index)].corr()
iu = np.triu_indices_from(full_corr.values, k=1)
avg_corr = float(np.nanmean(full_corr.values[iu]))
```
- 按**平均成交额**取前 40 只画热力图（流动性好的才有代表性）
- 取 40 只而不是 300 只：热力图 300×300 在网页上没法看；平均相关用 120 只算，兼顾代表性
- `np.triu_indices_from(..., k=1)`：**上三角索引**（不含对角线）。相关系数矩阵是对称的，只取一半避免重复计数，`k=1` 排除对角线上的 1

`pairs.sort(key=lambda x: -x[2])` 取相关性最高的 8 对——报告里"半导体/算力链内部相关 0.5 以上"就是这么来的。

**⑤ 聚类（184–206）**
```python
feat_cols = ["ann_ret", "ann_vol", "sharpe", "maxdd", "beta"]
X = risk[feat_cols].to_numpy(dtype=float)
X = (X - X.mean(0)) / X.std(0)
labels, _ = kmeans(X, k=6, seed=11)
```
**必须先标准化**：年化收益是 0.2 量级、回撤是 -0.5 量级、beta 是 1 量级，不标准化的话距离完全由 beta 主导。

`k=6` 是试出来的：k=4 太粗（把"高波低效"和"极端弹性"混在一起），k=8 出现只有 2 只的小簇。

**⑥ 汇总（215–248）**
```python
return jsonable({... "market": {...}, "distribution": ..., "risk_table": ..., "correlation": {...}, "clusters": ..., "factor_ic": ic, "quality": quality})
```
`quality` 是从 `quality_report.json` 读进来的——**看板"数据治理"页签直接展示这份内容**，所以质量报告必须能被 JSON 化。

### 8.7 新手坑

1. **`pivot_table` 后忘记 `dropna`** → 某只股票早期没有数据，整行变 NaN，均值被污染
2. **年化收益写成"总收益 × 252 / 天数"** → 线性外推，长期高估
3. **相关系数用全部 300 只画热力图** → 网页渲染 90,000 个格子，浏览器直接卡死
4. **聚类不标准化** → 结果只反映量纲最大的那个特征
5. **JSON 里出现 `NaN`** → 前端 `JSON.parse` 崩，页面白屏（本项目在 `jsonable` 里统一转 `None`）

---

## 第 9 章 `src/model.py`：从"猜涨跌"改成"测风险"

358 行，是整个项目**最曲折**的部分——因为它推翻重来过两次。

### 9.1 为什么要改目标（重要）

最初的目标是**预测次日涨跌**（二分类）。实测结果：

| 尝试 | 样本外 AUC |
|---|---|
| 次日方向 | 0.487–0.502 |
| 5 日方向 | 0.495–0.509 |
| 20 日方向 | 约 0.50 |
| 单因子（任选一个） | 0.495–0.509 |

**结论：日频 A 股的方向，线性模型基本不可预测。** 这不是"调参不够"，而是"这个信号在这套特征下不存在"。

于是换目标：**预测"未来 5 日波动率是否进入高波动区间"**。理由是：

1. 波动率有强自相关（GARCH 效应），今天的波动能预测明天的波动；
2. 对风控/仓位管理是真需求（把高波动股票剔掉），比"猜涨跌"更有业务意义；
3. 可以得到**显著且稳定**的样本外 AUC。

最终结果：**AUC 0.8294、准确率 0.7503（基线 0.5009）、12 折 AUC 0.745–0.884**。

**这段"失败史"不要删**——答辩时讲"我先试了 A，发现不行，证据是 B，于是改成 C"，比"我做了个模型 AUC 0.83"有说服力得多。

### 9.2 结构

| 行 | 名字 | 作用 |
|---|---|---|
| 31–54 | `FEATURES` / `FEATURE_CN` | 10 个因子与其中文名 |
| 57–59 | `sigmoid` | 数值稳定的 sigmoid |
| 62–79 | `fit_logistic` | Adam 优化 |
| 82–90 | `auc_score` | Mann-Whitney 形式 AUC |
| 93–106 | `roc_curve` | ROC 曲线点 |
| 109–113 | `forward_vol` | 未来 5 日已实现波动 |
| 116–147 | `latest_risk_alerts` | 最新交易日的风险预警 |
| 150–334 | `walk_forward` | 12 折滚动训练 + 评估 + 回测 |
| 337–358 | `main` | 入口 |

### 9.3 `sigmoid`：为什么要 clip（57–59）

```python
z = np.clip(z, -35, 35)
return 1.0 / (1.0 + np.exp(-z))
```
`sigmoid(z) = 1/(1+e^-z)`。当 `z = -800` 时 `np.exp(800)` 溢出成 `inf`，得到 `1/inf = 0` 但会打警告；当 `z` 是 `inf` 时 `1/(1+inf)` 也有问题。`clip` 到 ±35 后 `e^35 ≈ 1.6e15`，还在 float64 范围内，结果仍是 0/1（数值上没区别），但**不会溢出**。

### 9.4 `fit_logistic`：手写 Adam（62–79）

```python
n, d = X.shape
Xb = np.c_[np.ones(n), X]      # 加一列 1，把偏置并入矩阵
w = np.zeros(d + 1)
m = np.zeros_like(w)           # 一阶动量
v = np.zeros_like(w)           # 二阶动量
b1, b2, eps = 0.9, 0.999, 1e-8
for t in range(1, epochs + 1):
    p = sigmoid(Xb @ w)                 # 预测概率
    grad = Xb.T @ (p - y) / n           # 交叉熵梯度
    grad[1:] += l2 * w[1:]              # L2 正则（不对偏置正则）
    m = b1 * m + (1 - b1) * grad        # 动量
    v = b2 * v + (1 - b2) * grad**2     # 二阶矩
    mhat = m / (1 - b1**t)              # 偏差修正
    vhat = v / (1 - b2**t)
    w -= lr * mhat / (np.sqrt(vhat) + eps)
return w
```

**逐行解释：**

- `np.c_[np.ones(n), X]`：`c_` 是"按列拼接"。把偏置变成 `w[0]`，这样整个模型就是一次矩阵乘法 `Xb @ w`，不用单独处理 `b`
- `p = sigmoid(Xb @ w)`：假设概率 `p = σ(w·x + b)`
- `grad = Xb.T @ (p - y) / n`：**逻辑回归的梯度公式**，推导见下
- `grad[1:] += l2 * w[1:]`：L2 正则的梯度是 `2λw`，这里把常数 2 吸收进 `l2`；`[1:]` 跳过偏置（正则化偏置会让模型偏向 0.5，是错的）
- `m/v` 的更新：**指数移动平均**，`beta1` 平滑梯度方向，`beta2` 平滑梯度平方
- `mhat/vhat`：**偏差修正**。因为 `m/v` 初始化是 0，刚开始会严重偏小；除以 `1-β^t` 补偿
- `w -= lr * mhat / (sqrt(vhat)+eps)`：**自适应步长**——梯度大的参数步子小，梯度小的参数步子大

**梯度公式怎么来的？** 交叉熵损失

```
L = -(1/n) Σ [ y·log p + (1-y)·log(1-p) ]
```

对 `w` 求导，用 `dp/dz = p(1-p)` 化简，得到 `∂L/∂w = (1/n) Xᵀ(p - y)`。**这个化简是逻辑回归最漂亮的地方**：梯度就是"预测减真值"乘特征。

**为什么用 Adam 而不是 SGD？** 本项目特征是 z-score，不同因子的梯度尺度差异不大，但 Adam 能自动适配学习率，`lr=0.03` 在 120 轮内稳定收敛；纯 SGD 需要更细致的调参。

### 9.5 `auc_score`：不用 sklearn 算 AUC（82–90）

```python
y = np.asarray(y).astype(int)
n_pos = int(y.sum()); n_neg = len(y) - n_pos
if n_pos == 0 or n_neg == 0: return float("nan")
ranks = pd.Series(p).rank(method="average").to_numpy()
return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))
```

**AUC 的几何意义**：随机取一个正样本、一个负样本，正样本得分更高的概率。

**U 统计量形式**：把所有样本按预测概率排序，正样本的"秩和"记作 `R`，则

```
AUC = (R - n_pos(n_pos+1)/2) / (n_pos · n_neg)
```

- `n_pos(n_pos+1)/2` 是把正样本"自己内部"可能贡献的配对扣掉
- `method="average"`：概率相同的样本取**平均秩**，避免平局被系统性判给某一方

**为什么不用 sklearn？** 离线装不上；而且这个公式十行就能讲清楚，答辩时是加分项。

### 9.6 `forward_vol`：未来波动怎么算（109–113）

```python
g = data.groupby("code")["ret1"]
sq = sum(g.shift(-k) ** 2 for k in range(1, horizon + 1))
return np.sqrt(sq / horizon)
```
未来 5 日的已实现波动 = `sqrt( (r_{t+1}² + r_{t+2}² + ... + r_{t+5}²) / 5 )`。

- `groupby("code")["ret1"]` 拿到分组对象
- `g.shift(-k)`：**向上移 k 行 = 取未来第 k 天**。这是全项目唯一合法使用未来数据的地方，因为它算的是**标签**
- `sum(...)`：Python 内建的 `sum` 会从 0 开始累加 Series，结果仍是 Series

**为什么用"波动"而不是"涨跌"？** 因为 `r²` 丢掉了方向，只留下幅度。方向难预测（见 9.1），幅度容易预测。

### 9.7 `latest_risk_alerts`：给最新一天出预警（116–147）

```python
data = panel[~panel["code"].isin(["000300"])].dropna(subset=FEATURES + ["ret1"]).copy()
data["fvol"] = forward_vol(data, C.MODEL_CFG.horizon)
labeled = data.dropna(subset=["fvol"])
labeled["y"] = (labeled["fvol"] > labeled.groupby("date")["fvol"].transform("median")).astype(int)
train_dates = sorted(labeled["date"].unique())[-C.MODEL_CFG.train_days:]
```
- 只保留**有完整标签**的样本训练（`dropna(subset=["fvol"])` 去掉了最后 5 天）
- `train_dates` 取**最近 480 个交易日**训练，然后预测**最新一天**（那天没有标签，正好是"未来"）

**第 137–139 行：可解释的预警理由**
```python
contributions = [(float(row[f] * w[i + 1]), f, float(row[f])) for i, f in enumerate(FEATURES)]
reasons = [f"{FEATURE_CN[f]}{'偏高' if z > 0 else '偏低'}（贡献 {effect:+.2f}）"
           for effect, f, z in sorted(contributions, reverse=True) if effect > 0][:2]
```
这是**线性模型的最大好处**：`w_i × x_i` 就是该因子对"风险分数"的贡献，直接可以翻译成人话——"ATR占比偏高（贡献 +0.42）"。

看板"实时采集"旁的预警面板就用这个，比"模型说它风险高"可信得多。

### 9.8 `walk_forward`：12 折滚动（150–214）

**① 数据准备（151–173）**
```python
lab = f"fwd{horizon}"
data = panel.dropna(subset=FEATURES + ["ret1"]).copy()
data = data.sort_values(["code", "date"])
data["fvol"] = forward_vol(data, horizon)
data = data.dropna(subset=["fvol", lab]).sort_values(["date", "code"])
```
**排序顺序要注意**：算 `forward_vol` 时必须**按 code 分组**（`forward_vol` 内部已 groupby），但这里先 `sort_values(["code","date"])` 保证 `shift(-k)` 不会跨股票。之后再改成按日期排序，方便切片。

**② 标签（164–167）**
```python
data["is_risky"] = (data["fvol"] > data.groupby("date")["fvol"].transform("median")).astype(int)
```
**用"当日截面中位数"当阈值，而不是固定值 0.02**。原因：牛市里全市场波动都低，熊市里都高，固定阈值会让某一年全是正样本、另一年全是负样本。用中位数保证**每天正负样本各约一半**（实测 49.9% / 50.1%）。

**③ 日期转整数（168–170）——本项目最重要的性能修复**
```python
d_code = pd.factorize(data["date"], sort=True)[0]
```
`factorize(sort=True)` 把日期映射成 `0,1,2,...` 的整数。

**为什么？** 原来写的是 `np.isin(d_all, train_dates)`：`d_all` 是长度为 20 万的 object 数组，`train_dates` 是 480 个日期，`np.isin` 内部是 O(n×m) 的逐元素比较——**单次调用实测 155 秒**，13 折就是半小时。

改成整数编号后，训练集就是 `(d_code >= i-480) & (d_code < i)`，**一次布尔运算 0.01 秒**。整个训练从 30 分钟降到 7 秒。

**这条经验值得单独记住**：当你在循环里反复做"大数组是否在小集合里"，先把集合映射成整数区间。

**④ 主循环（177–214）**
```python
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
    preds[np.where(te)[0]] = p
    i += cfg.step_days
```
- 从第 480 天开始，训练 `[i-480, i)`，测试 `[i, i+60)`
- 测完把 `i` 前移 60 天 → **训练窗跟着滚动**
- `preds` 用 `np.full(len(data), nan)` 预分配，只填测试段 → 最后 `mask = ~np.isnan(preds)` 就是"所有样本外预测"
- `if te.sum() < 100 or tr.sum() < 1000: continue`：样本太少跳过，防止某一折用 3 只股票训练

**⑤ 评估指标（216–232）**
```python
acc = float(((p >= 0.5) == y).mean())
tp = int(((p >= 0.5) & (y == 1)).sum())
...
base_up = float(y.mean())
base_acc = max(base_up, 1 - base_up)
```
**`base_acc` 是"全猜多数类"的准确率**。如果正样本占 50.09%，全猜"高风险"也能得 0.5009 的准确率。所以报告里必须同时给 `acc` 和 `base_acc`，否则 0.7503 看起来只是比瞎猜好一点。

`brier = ((p - y)²).mean()`：**Brier 分数**，衡量概率校准。0.1698 表示"预测的概率与实际频率平均偏差约 0.17"，比只看 AUC 更严格。

**⑥ 回测（234–260）**
```python
trade_dates = list(pd.Index(bt["date"].unique()))[:: cfg.rebalance_days]
for d in trade_dates:
    g = bt[bt["date"] == d].set_index("code")
    raw = (1.0 - g["p"]).clip(lower=0.02)
    w = raw / raw.sum()
    gross = float((w * g["r"]).sum())
    ...
    turnover = float((w.reindex(idx, fill_value=0) - prev_w.reindex(idx, fill_value=0)).abs().sum() / 2)
    cost = cfg.cost_bps / 1e4 * turnover * 2
```
- `[::5]`：每 5 个交易日取一个调仓日
- `(1 - p)`：**风险分越低权重越高**。`clip(lower=0.02)` 防止某只股票风险分接近 1 时权重变 0（全押一只）
- `w / w.sum()`：归一化到总权重 1
- `turnover`：**换手率的 L1/2 定义**。`w - prev_w` 的绝对值之和除以 2，表示"卖掉了一半的仓位"
- `cost × 2`：一次调仓既要卖出旧仓又要买入新仓，双边成本

**为什么周频而不是日频？** 日频实测年化 **-30% 以上**——0.1% 的成本 × 每天换手 ≈ 每年 25% 的摩擦成本，任何策略都扛不住。

**⑦ 绩效（262–280）**
```python
def perf(cum, weekly):
    n = len(weekly)
    ann = float((1 + cum.iloc[-1]) ** (52 / max(1, n)) - 1)
    vol = float(weekly.std() * np.sqrt(52))
    mdd = float((cum + 1).div((cum + 1).cummax()).sub(1).min())
```
- `52/n`：**周频数据按 52 周/年折算**
- `(cum+1).div((cum+1).cummax()).sub(1)`：净值曲线的回撤（`cum` 是"累计收益率"，+1 才是净值）

**结果**：策略年化 16.09%、波动 17.31%、夏普 0.930、最大回撤 -12.69%；等权基准 20.10% / 20.66% / 0.973 / -14.39%。

**要如实说**：策略**降低了波动和回撤**，但夏普略低于基准。因为等权基准吃到了小盘股的高波动红利。这不是失败，而是"风险预算"策略的预期行为——用一点收益换更稳的净值曲线。

### 9.9 新手坑

1. **`np.isin` 大数组** → O(n×m)，几十分钟级别
2. **用随机打乱做训练/测试划分** → 未来信息泄漏，AUC 虚高到 0.95+
3. **标签用固定阈值** → 牛熊切换时正负样本比例失衡
4. **回测不扣成本** → 高频调仓的收益全是假的
5. **只报准确率不报基线** → 0.75 的准确率在 50/50 样本里其实只比瞎猜好一点
6. **`shift(-k)` 前不按股票排序** → 把别的股票的未来收益当成自己的
