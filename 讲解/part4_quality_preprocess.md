## 第 6 章 `src/quality.py`：质量闸门

177 行。它的作用不是"清洗数据"，而是**出一份可复核的问题清单**——这个区别是项目里反复强调的观点，答辩时会被问。

### 6.1 为什么不能"一手删掉异常值"

朴素做法是"high < close 就把这行删了"。问题是：

- 你**删掉了什么**没人知道，也就无法判断删得对不对；
- 有些"异常"是**真实行情**：新股上市首日不设涨跌幅、科创板 20% 涨跌幅、除权日跳空；
- 删完之后样本变了，报告里的数字和原始数据对不上，**无法复核**。

所以本项目的策略是：**标记（flag）而不是删除**，只有"结构缺失、日期无法解析"这种**无法用于计算**的行才真正丢弃。

### 6.2 结构

| 行 | 名字 | 作用 |
|---|---|---|
| 32–47 | `load_raw` | 读 301 个文件拼成一个大表，类型转换 |
| 50–153 | `run_checks` | 8 条检查 |
| 156–173 | `main` | 落盘两份产物 |

### 6.3 `load_raw`（32–47）

```python
files = sorted(C.KLINES.glob("*.csv.gz"))
if not files:
    raise SystemExit("原始层为空，请先运行 python -m src.crawler")
frames = []
for f in files:
    try:
        frames.append(pd.read_csv(f, encoding="utf-8-sig", dtype={"code": str}))
    except Exception as exc:
        log.warning("读取失败 %s: %s", f.name, exc)
df = pd.concat(frames, ignore_index=True)
```
- `glob("*.csv.gz")` 拿全部文件；`sorted` 保证每次读的顺序一致（可复现）
- `raise SystemExit`：**数据都没抓就想算，直接退出并给出一句可执行的提示**，比后面抛一堆 `KeyError` 友好
- `dtype={"code": str}`：**强制股票代码是字符串**。不指定的话 pandas 会把 `"000001"` 读成整数 `1`，补零后变 `"000001"` 看似没事，但 `"600519"` 会变成 `600519.0`（浮点），后面拼 URL 就出错
- `try/except` 里只 `log.warning`：**一个坏文件不该让整个流程停**，但必须留下警告

```python
df["code"] = df["code"].astype(str).str.zfill(6)
df["date"] = pd.to_datetime(df["date"], errors="coerce")
for col in ("open", "close", "high", "low", "volume", "amount", "amplitude"):
    df[col] = pd.to_numeric(df[col], errors="coerce")
```
- `errors="coerce"`：转不了的变成 `NaN`，**不抛异常**。这样 Q1 能统计出"有多少个日期解析失败"，而不是一遇到脏数据就崩
- 统一转 `datetime`/数值，后面所有比较都基于类型正确的前提

### 6.4 Q1 结构（54–60）

```python
required = ["code", "date", "open", "close", "high", "low", "volume", "amount"]
report["missing_columns"] = [c for c in required if c not in df.columns]
report["unparsed_dates"] = int(df["date"].isna().sum())
report["nan_values"] = {c: int(df[c].isna().sum()) for c in required if c in df.columns}
df = df.dropna(subset=["date", "open", "close", "high", "low", "volume"]).copy()
```
- 先记录缺哪些列、多少日期解析失败、每列多少空值
- 再**只丢弃关键字段为空的行**（`amount`/`amplitude` 允许为空——备用源早期就没有这两列）
- `.copy()` 避免 pandas 的 `SettingWithCopyWarning`

### 6.5 Q2 重复（62–65）

```python
dup_mask = df.duplicated(["code", "date"], keep="last")
report["duplicates"] = int(dup_mask.sum())
df = df[~dup_mask]
```
`keep="last"`：保留最后一条。为什么是"最后"？因为抓取时后写的覆盖先写的，最后那条才是最新数据。`~` 是取反掩码。

### 6.6 Q3 OHLC 不变式（67–81）

```python
q3a = df["high"] < df[["open", "close"]].max(axis=1)
q3b = df["low"] > df[["open", "close"]].min(axis=1)
q3c = df["high"] < df["low"]
```
**三条不等式是 K 线的基本物理约束**：

- 最高价不可能低于开盘或收盘（`q3a`）
- 最低价不可能高于开盘或收盘（`q3b`）
- 最高不可能低于最低（`q3c`）

`df[["open","close"]].max(axis=1)`：按**行**取两列最大（`axis=1` 是行方向）。这是向量化写法，比 `for` 循环快几百倍。

```python
"examples": df.loc[q3a | q3b | q3c, ["code","date","open","close","high","low"]]
    .head(5).assign(date=lambda x: x["date"].dt.strftime("%Y-%m-%d")).to_dict("records")
```
`assign` 在链式调用里临时改一列（把 datetime 转字符串），`to_dict("records")` 转成"列表套字典"，方便写进 JSON。**报告里给 5 个例子**，比"有 303 行违规"更有说服力。

### 6.7 Q4 非正数（83–85）

```python
q4 = (df[["open","close","high","low"]] <= 0).any(axis=1) | (df["volume"] <= 0)
```
价格 ≤ 0 不可能；成交量为 0 表示**停牌**（保留，但标记）。注意这里只统计不删——停牌日的数据对"覆盖率"计算有意义。

### 6.8 Q5 量价一致性（87–97）——最容易被问的一条

```python
vwap = df["amount"] / (df["volume"] * 100.0)
avgpx = (df["high"] + df["low"] + df["close"]) / 3.0
ratio = vwap / avgpx
q5 = (~np.isfinite(ratio)) | (ratio < 0.75) | (ratio > 1.25)
```

推导一下：

- 成交额 = 成交量(手) × 100(股/手) × 成交均价
- 所以反推的均价 `vwap = amount / (volume × 100)`
- 另一头用 `(H+L+C)/3` 估计当天均价
- 两者比值应当接近 1

**为什么要 `×100`？** 东方财富的 `volume` 单位是**手**（1 手 = 100 股）。不乘 100，反推均价会大 100 倍——这正是旧版项目"均价 14.36 元 vs 收盘价 1700 元"的根因。

`~np.isfinite(ratio)`：把 `inf`（除零）和 `NaN` 也算作不一致。

**实测结果**：56,003 行判定不一致（约占 15%），但比值**中位数 1.05**、P99 约 2.56。这说明大部分不一致不是"数据错"，而是：

1. 前复权后的价格序列与原始成交额不同步（复权只改价格不改成交量）
2. 盘中大宗交易拉高均价

所以这条只能做**告警**，不能当错误删数据。这是"阈值要结合业务解释"的典型例子。

### 6.9 Q6 涨跌幅越界（99–110）

```python
df = df.sort_values(["code", "date"])
ret = df.groupby("code", sort=False)["close"].pct_change()
q6 = ret.abs() > 0.21
```

**关键在 `groupby("code")`**：如果直接 `df["close"].pct_change()`，每只股票的**第一行**会和上一只股票的**最后一行**做差，产生荒谬的收益率（比如 1700 → 12）。这种"跨股票串行"是新手最常犯的错之一。

阈值 21%：主板 10%、科创板/创业板 20%，再留 1% 容差（复权误差）。实测 72 行越界，最大 141.67%（新股首日，合法）。所以 Q6 也是**标记不删**。

### 6.10 Q7 交易日历（112–123）

```python
per_date = df.groupby("date")["code"].nunique()
n_stocks = df["code"].nunique()
valid_dates = per_date[per_date >= max(1, int(n_stocks * 0.5))].index
holidays = sorted(set(df["date"].unique()) - set(valid_dates))
df = df[df["date"].isin(valid_dates)]
```

思路：**如果某天有超过一半的股票有成交，那天就是交易日**。

为什么不用节假日表？因为（a）每年休市安排会变，（b）用数据自己判断更稳。实测得到 1,231 个有效交易日，和交易所日历完全一致，且"可疑日期"为 0（说明抓的数据里没有混进周末）。

**这一条是整个项目里唯一会真正删数据的地方**（`df = df[df["date"].isin(valid_dates)]`）——因为非交易日的行无法参与任何时间序列计算。

### 6.11 Q8 覆盖率（125–133）

```python
cov = df.groupby("code")["date"].nunique() / max(1, len(valid_dates))
low_cov = cov[cov < 0.85]
```
分母是"有效交易日总数"。某只股票只在 19% 的交易日里有数据（001280，2026 年才上市），覆盖率不足。

**为什么保留而不删？** 删掉会引入**幸存者偏差**：把"后来才上市/已退市"的股票剔掉，剩下的是"活到现在"的，回测收益会虚高。保留它们，缺失值在建模时自然被 `dropna` 处理。

### 6.12 软标记与汇总（135–153）

```python
df["flag_ohlc"] = (q3a | q3b | q3c).reindex(df.index).fillna(False).astype(bool)
df["flag_amount"] = q5.reindex(df.index).fillna(True).astype(bool)
df["flag_return"] = q6.reindex(df.index).fillna(False).astype(bool)
```
`.reindex(df.index)`：因为中间删过行，原来的布尔序列索引和现在的 `df` 不一致，必须对齐。`fillna` 给对齐后缺失的位置填默认值。

```python
report["hard_invariants_ok"] = bool(
    report["ohlc_violations"]["rows"] == 0 and report["duplicates"] == 0
    and report["nonpositive_rows"] == 0 and report["return_outliers"]["rows"] == 0)
```
**"硬不变式"**指"如果违反，数据一定不可用"的四条。注意 Q6 也被算进硬不变式——所以本项目这个值是 `False`（因为有 72 行新股/20% 板块的越界）。

这看起来"不好看"，但报告里把它解释成**"需要人工解释的告警"，而不是"数据不可用"**。答辩时这个解释很重要：数据质量工程的产出不是一句"数据已清洗"，而是**一份可复核的问题清单**。

### 6.13 `main`（156–173）

```python
clean.to_pickle(C.PROCESSED / "panel_clean.pkl")
(C.REPORTS / "quality_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
```
- `to_pickle`：pandas 的二进制格式，**保留 dtype**（`Int64`、`datetime64`），读回来不用再转类型，比 CSV 快几十倍
- `ensure_ascii=False`：中文不转成 `\u4e2d`，报告和看板直接可读

### 6.14 新手坑

1. **`pct_change` 不分组** → 跨股票算出 -99% 的假收益
2. **用 `==` 比较浮点** → `0.21` 这种阈值要用 `>`，且注意复权后首日收益
3. **删数据不留痕** → 后面所有数字都无法复核，答辩一问就露馅
4. **`dropna()` 无参数** → 会把 `amount`/`amplitude` 为空的行也删掉，样本量莫名少一截

---

## 第 7 章 `src/preprocess.py`：10 个因子和 1 个标签

166 行。整个项目的"原料加工厂"：输入清洗后的面板，输出 `364,509 × 56` 的长表。

### 7.1 原则（写在文件头，很重要）

```python
"""原则：
1. 所有特征只使用 t 日及以前的信息，前视信息只出现在 fwd_* 标签列；
2. 技术指标全部手写，不依赖 TA-Lib；
3. 标准化分两种：时序内滚动标准化用于风险指标，横截面 z-score 用于选股模型。
"""
```
**第 1 条是量化研究的第一纪律**：如果特征里混入了未来信息（比如用"未来 5 日"算均线），回测会漂亮得离谱，实盘立刻崩。本项目用命名区分：特征叫 `mom20`，标签叫 `fwd5`，**看到 `fwd` 就知道是"未来"**。

### 7.2 `rsi`：手写 Wilder RSI（22–30）

```python
delta = close.diff()
up = delta.clip(lower=0.0)
down = -delta.clip(upper=0.0)
avg_up = up.ewm(alpha=1/n, adjust=False, min_periods=n).mean()
avg_down = down.ewm(alpha=1/n, adjust=False, min_periods=n).mean()
rs = avg_up / avg_down.replace(0, np.nan)
return 100 - 100 / (1 + rs)
```
- `delta`：今日收盘 - 昨日收盘
- `clip(lower=0)`：只留上涨部分，下跌变 0；`-clip(upper=0)`：只留下跌部分取正
- **Wilder 平滑**的本质是 `alpha = 1/n` 的指数移动平均。用 `ewm` 而不是"先取前 n 个平均、再递推"，是为了**从第 n 个数据点就开始有值**（传统算法前面全是 NaN）
- `adjust=False`：递归式（`avg = avg_prev + alpha*(x - avg_prev)`），符合 Wilder 原始定义；`adjust=True` 会做归一化，结果略有不同
- `min_periods=n`：前 14 个点留空，不用不完整窗口
- `avg_down.replace(0, np.nan)`：**14 天全涨时下跌均值为 0，除零会得 inf**，替换成 NaN 后 RSI 变 NaN（合理：没有下跌就没有"强弱比"）
- `100 - 100/(1+rs)` 把比值映射到 0–100

### 7.3 `atr`：真实波幅（33–43）

```python
prev_close = df["close"].shift(1)
tr = pd.concat([df["high"] - df["low"],
                (df["high"] - prev_close).abs(),
                (df["low"] - prev_close).abs()], axis=1).max(axis=1)
return tr.ewm(alpha=1/n, adjust=False, min_periods=n).mean()
```
真实波幅取三者最大：当日振幅、今日最高与昨收的跳空、今日最低与昨收的跳空。**为什么要考虑昨收？** 因为跳空缺口（今天开在昨天收盘上方）的波动不在"当日最高-最低"里体现。

`pd.concat(..., axis=1).max(axis=1)`：把三列拼成表，再按行取最大，一次算完，不用循环。

### 7.4 `add_features`：一次算完一只股票（46–97）

函数签名的第二个参数 `mkt` 是**市场收益率序列**（沪深 300 的日收益），用于算 beta。注意它是**按日期索引的 Series**，不是按股票。

**① 收益（49–50）**
```python
g["ret1"] = close.pct_change()
g["log_ret"] = np.log(close / close.shift(1))
```
简单收益 vs 对数收益。本项目主要用 `ret1`（简单收益），对数收益只作辅助。

**② 均线与乖离（52–54）**
```python
for n in (5, 10, 20, 60):
    g[f"ma{n}"] = close.rolling(n, min_periods=n).mean()
    g[f"bias{n}"] = close / g[f"ma{n}"] - 1
```
`rolling(n).mean()`：滚动均值。`min_periods=n` 保证"不满 n 天就留空"，**避免用 3 天数据算出的"60 日均线"**。

`bias` = 价格相对均线的偏离度，是常用的均值回归指标。

**③ 量能（56–59）**
```python
g["vol_ma5"] = g["volume"].rolling(5, min_periods=5).mean()
g["vol_ma20"] = g["volume"].rolling(20, min_periods=20).mean()
g["volratio"] = g["vol_ma5"] / g["vol_ma20"]
```
量比 = 5 日均量 / 20 日均量，>1 表示放量。

**④ MACD（62–66）**
```python
ema12 = close.ewm(span=12, adjust=False).mean()
ema26 = close.ewm(span=26, adjust=False).mean()
g["macd_dif"] = ema12 - ema26
g["macd_dea"] = g["macd_dif"].ewm(span=9, adjust=False).mean()
g["macd_hist"] = 2 * (g["macd_dif"] - g["macd_dea"])
```
- DIF = 快线(12) - 慢线(26)
- DEA = DIF 的 9 日 EMA
- 柱 = 2 × (DIF - DEA)，国内软件普遍乘 2，这里跟随习惯

注意 `ewm(span=...)` 与 `ewm(alpha=...)` 的区别：`span=12` 等价于 `alpha = 2/(12+1)`，是**标准 EMA**；ATR/RSI 用的 `alpha=1/n` 是 **Wilder 平滑**。两者公式不同，别混。

**⑤ 布林带（68–73）**
```python
mid = g["ma20"]
sd20 = close.rolling(20, min_periods=20).std()
g["boll_up"] = mid + 2 * sd20
g["boll_low"] = mid - 2 * sd20
g["boll_width"] = (g["boll_up"] - g["boll_low"]) / mid
g["boll_pos"] = (close - g["boll_low"]) / (g["boll_up"] - g["boll_low"])
```
- 带宽 `width` 衡量波动：带宽收窄往往预示变盘
- 位置 `pos`：0 = 贴下轨，1 = 贴上轨

**⑥ 波动与动量（75–82）**
```python
g["atr14"] = atr(g, 14)
g["atr_pct"] = g["atr14"] / close
g["vol20"] = g["ret1"].rolling(20, min_periods=20).std() * np.sqrt(252)
g["mom5"] = close / close.shift(5) - 1
g["mom20"] = close / close.shift(20) - 1
g["mom60"] = close / close.shift(60) - 1
g["reversal1"] = -g["ret1"]
```
`vol20 × sqrt(252)`：**把日波动年化**。252 是 A 股一年的交易日数。不年化的话，波动率都是 1%~3% 的小数，和其他因子放在一起不好解释。

`reversal1 = -ret1`：**取负号就是"短期反转因子"**——昨天跌得多的，今天可能反弹。这是 A 股非常有效的因子之一（在本项目的 IC 表里也是唯一正号之一）。

**⑦ beta（84–91）**
```python
m = mkt.reindex(g["date"]).to_numpy()
r = g["ret1"].to_numpy()
s = pd.Series(r, index=g.index)
ms = pd.Series(m, index=g.index)
cov = s.rolling(60, min_periods=40).cov(ms)
var = ms.rolling(60, min_periods=40).var()
g["beta60"] = cov / var.replace(0, np.nan)
```
beta = 个股与市场的协方差 / 市场方差，衡量"大盘涨 1% 它涨多少"。

- `mkt.reindex(g["date"])`：**把市场收益按这只股票的日期对齐**。如果直接赋值，日期错位会让 beta 变成噪声
- `min_periods=40`：60 天窗口只要 40 天有效数据就出值，容忍停牌
- `var.replace(0, np.nan)`：市场方差为 0（极端不动市）时避免除零

**⑧ 标签（93–96）**
```python
g["fwd1"] = close.shift(-1) / close - 1
g["fwd5"] = close.shift(-5) / close - 1
g["y_next_up"] = (g["fwd1"] > 0).astype("Int64")
```
`shift(-1)`：**向上移一行** = 取"下一天"的值。这是唯一使用未来信息的三个字段，命名以 `fwd`/`y_` 开头。

`astype("Int64")`（大写 I）：可空整数类型，能表示 `NaN`；普通 `int64` 遇到 NaN 会报错或变成奇怪的负数。

### 7.5 `FACTORS` 与横截面标准化（100–135）

```python
FACTORS = ["mom5","mom20","reversal1","vol20","volratio","rsi14","macd_hist","boll_width","atr_pct","beta60"]
```
10 个因子覆盖 4 类：动量（mom5/mom20）、反转（reversal1）、波动（vol20/atr_pct/boll_width）、技术形态（rsi14/macd_hist/volratio）+ 系统性风险（beta60）。

```python
for f in FACTORS:
    mu = panel.groupby("date")[f].transform("mean")
    sd = panel.groupby("date")[f].transform("std")
    panel[f"z_{f}"] = (panel[f] - mu) / sd.replace(0, np.nan)
```
**横截面 z-score**：同一天、所有股票之间标准化。这一步的意义是：

- 不同的因子量纲不同（动量是百分比、RSI 是 0–100），不能直接比较
- 更关键的是**消除市场整体波动**：某天全市场大涨，所有股票的动量都变高，标准化后变成"相对强弱"
- `transform("mean")` 而不是 `groupby().mean()`：**返回与原表等长的序列**，可以直接做减法

### 7.6 `build` 与 `main`（114–162）

```python
if (clean["code"] == "000300").any():
    idx = clean[clean["code"] == "000300"].sort_values("date").set_index("date")["close"]
    mkt = idx.pct_change()
else:
    tmp = clean.copy()
    tmp["_r"] = tmp.groupby("code", sort=False)["close"].pct_change()
    mkt = tmp.groupby("date")["_r"].mean()
```
**优先用沪深 300 当市场基准**，没有指数数据就用"全样本等权平均"替代。这个兜底很重要：交付包里的 `data/raw` 含指数文件，但别人只用部分股票时也能跑。

```python
out = [add_features(g, mkt) for _, g in clean.groupby("code", sort=False)]
panel = pd.concat(out, ignore_index=True).sort_values(["date", "code"])
```
**按股票分组，逐只算特征**。为什么必须分组？因为 `pct_change`、`rolling` 都是"按行顺序"算的，如果按日期排序后直接算，会把不同股票的数据混在一起。

`groupby("code", sort=False)`：`sort=False` 保持原始顺序，省一次排序（5 万行级别差异不大，但习惯好）。

```python
panel.to_pickle(C.PROCESSED / "panel.pkl")
panel.to_csv(C.PROCESSED / "panel.csv.gz", index=False, encoding="utf-8-sig", compression="gzip")
```
同时落两种格式：`.pkl` 给程序读（快、保留类型），`.csv.gz` 给人看（Excel 能打开）。

### 7.7 新手坑

1. **在 `groupby` 外面算 `pct_change`** → 跨股票算出假收益
2. **用 `rolling` 不加 `min_periods`** → 前几行用 1~4 个数据点算"20 日均线"，是噪声
3. **特征里混入未来数据** → 回测漂亮、实盘崩盘；本项目用 `fwd_` 前缀隔离
4. **不对齐市场收益的日期** → beta 全是噪声
5. **`std()` 用默认 ddof=1 还是 0** → pandas 默认 ddof=1（样本标准差），与 numpy 默认 ddof=0 不同，跨工具对比时要统一
