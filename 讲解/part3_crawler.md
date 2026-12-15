## 第 5 章 `src/crawler.py`：从接口到 301 个文件

462 行，是整个项目**最长也最值得读懂**的模块。它把"抓数据"这件听起来简单的事，拆成了 7 个必须处理的问题：**股票池从哪来、限速多少、被封了怎么办、断了怎么续、怎么保证不重复、怎么保证可追溯、写到哪一层**。

### 5.1 结构

| 行 | 名字 | 作用 |
|---|---|---|
| 31–35 | 4 个 URL 常量 + 列定义 | 数据源与字段口径 |
| 38–48 | `setup_logging` | 同时写文件与终端 |
| 51–101 | `fetch_universe` | 分页抓沪深 300 成分 |
| 104–122 | `load_universe_cache` | 成分接口挂了读本地快照 |
| 125–137 | `_probe_primary` | 开跑前探活主源 |
| 140–160 | `fetch_kline` | 抓单只（东方财富） |
| 163–170 | `_tx_windows` | 按 700 天切窗口 |
| 173–221 | `fetch_kline_tx` | 抓单只（腾讯备用源） |
| 224–231 | `write_stock_csv` | 原子写 gzip CSV |
| 234–243 | `load/save_checkpoint` | 断点文件读写 |
| 246–432 | `crawl` | 主流程（~190 行，逐段讲） |
| 435–447 | `_row` | 把一行列表转成 dict |
| 450–462 | `main` | 命令行入口 |

### 5.2 第 31–35 行：常量与"口径"

```python
CLIST = "https://push2.eastmoney.com/api/qt/clist/get"
KLINE = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
TX_KLINE = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58"
COLUMNS = ["date", "open", "close", "high", "low", "volume", "amount", "amplitude"]
```

- `CLIST`：成分股列表接口（板块成分）
- `KLINE`：历史 K 线接口（主源）
- `TX_KLINE`：腾讯前复权 K 线（备用源）
- `FIELDS2`：告诉接口"我要这 8 个字段"，顺序**就是**返回的列顺序：日期、开、收、高、低、成交量、成交额、振幅
- `COLUMNS`：本地落盘的列名，必须和 `FIELDS2` 一一对应

**"口径"这个词要理解**：`volume` 是"手"还是"股"？`amount` 是"元"还是"万元"？不同数据源不一样。本项目统一成：**volume 用股（东财的 f56 实际是手，但本项目按接口原样存，后续计算时区分）、amount 用元、amplitude 用百分比**。这种"约定"必须在代码里写死并记录，否则两源混用后数据会差 100 倍。

### 5.3 `fetch_universe`：分页抓成分（51–101）

```python
out: list[dict] = []
page, page_size = 1, 100
total = None
while True:
```
先猜"有多少页"是错的，因为接口的 `total` 可能变。正确做法是**循环翻页，直到返回空页或已够 total**。

**57–70 行：拼 URL**
```python
url = build_query(CLIST, {
    "pn": page, "pz": page_size, "po": 1, "np": 1, "fltt": 2,
    "invt": 2, "fid": "f3", "fs": cfg.universe_fs,
    "fields": "f12,f13,f14,f20",
})
```
- `pn` 页码、`pz` 每页数量
- `po=1` 升序、`np=1` 返回格式（1=带 `diff` 数组）
- `fltt=2` / `invt=2`：数值带小数、字段名用 `f` 编号（这两个参数的取值是抓包试出来的，没有文档）
- `fid=f3`：按涨跌幅排序（其实无所谓，只要稳定翻页即可）
- `fs=b:BK0500`：板块过滤器，来自 config
- `fields`：只要 4 个字段，`f12`代码 `f13`市场 `f14`名称 `f20`总市值

**第 71–74 行：解析**
```python
payload = fetcher.get_json(url)
data = payload.get("data") or {}
diff = data.get("diff") or []
total = data.get("total", total)
```
`or {}` 和 `or []` 是**防御式写法**：接口在出错时 `data` 可能是 `null`，`null.get()` 会崩。用 `or {}` 把 `None` 变成空字典，后续 `.get()` 就安全了。这个模式在整个项目的 JSON 解析里反复出现。

**第 75–76 行**
```python
if not diff:
    break
```
空页 = 没有更多数据 = 退出循环。**必须先判断空，再累加**，否则最后一页会把 `len(out)` 算错。

**第 77–88 行：逐条转换**
```python
for item in diff:
    code = str(item.get("f12", "")).zfill(6)
    market = int(item.get("f13", 1))
    out.append({
        "code": code, "market": market,
        "secid": f"{market}.{code}",
        "name": str(item.get("f14", "")).strip(),
        "mktcap": float(item.get("f20") or 0),
    })
```
- `zfill(6)`：股票代码补足 6 位。接口有时返回 `"1"`、`"600519"` 混着，不补零会导致 `1.000001` 和 `1.1` 指向不同 URL。
- `secid` 是东方财富的"市场.代码"格式：`1.600519` = 上证，`0.000001` = 深证。
- `float(item.get("f20") or 0)`：**`or 0` 必须写**。若字段缺失 `get` 返回 `None`，`float(None)` 抛 `TypeError`；`None or 0` → `0` 就安全了。

**第 89–94 行：终止条件**
```python
log.info("成分页 %d 完成，累计 %d / %s", page, len(out), total)
if total and len(out) >= int(total):
    break
if page > 20:
    break
page += 1
```
- `if total and ...`：`total` 可能是 `None`，`None and x` 直接为假，短路避免 `int(None)` 崩溃
- `page > 20` 是**防御性上限**：万一接口返回的 `total` 异常大（比如 99999），没有这行就会无限翻页。这类"不可能的兜底"在爬虫里必须写。

**第 95–101 行：去重 + 排序 + 截断**
```python
uniq = {x["code"]: x for x in out}
result = list(uniq.values())
result.sort(key=lambda x: -x["mktcap"])
result = result[: cfg.universe_size]
```
- 字典推导去重：同一个 code 后出现的覆盖先出现的（成分在翻页期间可能变动）
- `key=lambda x: -x["mktcap"]`：负号实现**降序**（`sort` 默认升序）
- 截断到 300 只：防止接口多返回（有时会混进别的板块）

### 5.4 `load_universe_cache`：兜底快照（104–122）

```python
path = C.RAW / "universe.csv"
if not path.exists():
    raise FetchError("成分接口不可用且本地无 universe.csv 快照")
with open(path, encoding="utf-8-sig", newline="") as fh:
    for row in csv.DictReader(fh):
        out.append({...})
```
三个细节：

1. **`encoding="utf-8-sig"`**：Windows 上用 Excel 存过的 CSV 会带 BOM（文件开头三个看不见的字节），用 `utf-8` 读会让第一个字段名变成 `\ufeffcode`，`row["code"]` 直接 `KeyError`。
2. **`newline=""`**：交给 `csv` 模块自己处理换行，否则 Windows 的 `\r\n` 会在字段里多出空行。
3. **为什么允许"降级"而不是直接失败**：接口被封时若没有本地快照，整个项目就抓不了任何东西；有了快照，即使只拿到代码列表，K 线仍可从备用源抓。

### 5.5 `_probe_primary`：开跑前先探个路（125–137）

```python
url = build_query(KLINE, {"secid": "1.000300", ..., "lmt": 5})
try:
    fast.get(url)
    return True
except Exception:
    log.warning("主源探活失败（%s），本轮直接使用备用源", str(exc)[:100])
    return False
```
用 `lmt=5`（只要 5 根 K 线）发一个**极小请求**，成本 ≈ 0。如果主源已被封，整轮抓取直接走备用源，**省下每只 4 次重试 × 约 12 秒 = 每只 12 秒的浪费**（300 只要浪费一小时）。

注意 `except Exception` 在这里是合理的：探活只关心"能不能通"，任何异常都等价于"不通"。

### 5.6 `fetch_kline`：主源单只（140–160）

```python
url = build_query(KLINE, {
    "secid": secid, "fields1": "f1,f2,f3,f4,f5,f6", "fields2": FIELDS2,
    "klt": 101, "fqt": 1, "beg": beg, "end": end, "lmt": 1000000,
})
raw = fetcher.get(url)
payload = json.loads(raw.decode("utf-8"))
data = payload.get("data") or {}
if not data or not data.get("klines"):
    raise FetchError(f"空行情: {secid}")
rows = [line.split(",") for line in data["klines"]]
return str(data.get("name", "")), rows, raw
```
- `klt=101`：日线（102 周线、103 月线）
- `fqt=1`：**前复权**。为什么必须复权？因为分红送股会让价格跳空，不复权的话"2024 年某天跌 30%"其实是除权，会把模型教坏
- `lmt=1000000`：上限给足，不要分页
- `raise FetchError("空行情")`：**"返回 200 但内容为空"是最坑的情况**，不主动抛错会被当成"这只票没数据"静默跳过
- 返回 `(name, rows, raw)`：`raw` 原始字节保留下来算 sha256，用于溯源

### 5.7 `_tx_windows`：按 700 天切窗（163–170）

```python
cur = date.fromisoformat(beg)
last = date.fromisoformat(end)
while cur <= last:
    nxt = min(last, cur + timedelta(days=span_days - 1))
    yield cur, nxt
    cur = nxt + timedelta(days=1)
```
这是一个**生成器**（`yield`）：每次 `for` 迭代吐出一个 `(起, 止)` 区间，不把所有区间先攒在内存里。

为什么是 700 天？腾讯接口单次最多返回 **640 根** K 线。700 个自然日 ≈ 480 个交易日，安全落在 640 以内。**这是实测出来的边界**：如果直接请求 5 年，它不会报错，而是**从尾部截断**——你以为是 5 年，实际只有 2 年多，且不报错。

`min(last, ...)` 保证最后一段不会超出 `end`；`+ timedelta(days=1)` 保证下一段从上一段结束的**次日**开始，**不重叠**（重叠会造成重复日期，虽然后面会去重，但白白多抓）。

### 5.8 `fetch_kline_tx`：备用源与两个坑（173–221）

**第 180–183 行**
```python
market, code = secid.split(".")
symbol = ("sh" if market == "1" else "sz") + code
merged: dict[str, list[str]] = {}
raw_all = b""
```
`secid` 是 `"1.600519"` 格式，腾讯要 `"sh600519"` 格式。`split(".")` 拆成市场和代码，`market=="1"` 判上交所（深交所是 0）。

`merged` 用**字典按日期存**：多窗口抓回来的数据直接按日期合并，天然去重。

**第 184–191 行**
```python
for w_beg, w_end in _tx_windows(beg, end):
    url = f"{TX_KLINE}?param={symbol},day,{w_beg.isoformat()},{w_end.isoformat()},640,qfq"
    raw = fetcher.get(url)
    raw_all += raw
    payload = json.loads(raw.decode("utf-8"))
    block = (payload.get("data") or {}).get(symbol) or {}
    days = block.get("qfqday") or block.get("day") or []
```
- `param=sh600519,day,2021-11-17,2023-10-17,640,qfq`：代码、周期、起、止、数量、复权方式
- `raw_all += raw`：把每段的原始字节拼起来，最后一起算 sha256（溯源用）
- `qfqday` 是前复权数据，`day` 是不复权。**两个都取，优先 qfq**：某些停牌股票没有 qfq 字段，退回不复权总比没有强。

**第 192–203 行：把 10 字段压成 8 列**
```python
for d in days:
    if len(d) < 6:
        continue
    amount = ""
    if len(d) > 8 and d[8] not in (None, "", "-"):
        try:
            amount = f"{float(d[8]) * 10000:.2f}"
        except (TypeError, ValueError):
            amount = ""
    merged[d[0]] = [d[0], d[1], d[2], d[3], d[4], d[5], amount, ""]
```
腾讯的顺序是 `date, open, close, high, low, volume`，第 9 个（索引 8）是**成交额（万元）**。乘 10000 换成元，和东方财富口径对齐——**这就是"两源可以混用"的前提**。

`f"{...:.2f}"` 保留两位小数并转字符串：整个项目统一用字符串存原始值，避免浮点精度在不同机器上不一致。

`except (TypeError, ValueError)`：`float("")`、`float(None)`、`float("-")` 都会抛这两种之一，兜住后留空串。

**第 204–211 行：区间裁剪（第二个坑）**
```python
if not merged:
    raise FetchError(f"备用源空行情: {secid}")
beg_iso = f"{beg[:4]}-{beg[4:6]}-{beg[6:8]}"
end_iso = f"{end[:4]}-{end[4:6]}-{end[6:8]}"
rows = [merged[k] for k in sorted(merged) if beg_iso <= k <= end_iso]
```
**腾讯会返回请求区间之外的数据**。实测请求 `2021-11-17 起`，它从 `2021-02-26` 开始返回，一只票 1388 行。如果不裁剪，同一只票用东财抓 1212 行、用腾讯抓 1388 行，**两源数据行数不一致，质量报告立刻自相矛盾**。

裁剪后 1212 行，与东财交易日数完全对齐。`sorted(merged)` 保证日期升序（字典本身无序）。

**第 212–221 行：自己算振幅**
```python
for idx in range(1, len(rows)):
    try:
        hi, lo = float(rows[idx][3]), float(rows[idx][4])
        prev = float(rows[idx - 1][2])
        if prev > 0:
            rows[idx][7] = f"{(hi - lo) / prev * 100:.4f}"
    except (TypeError, ValueError):
        rows[idx][7] = ""
```
振幅 = `(最高 - 最低) / 昨收 × 100`。腾讯**只给换手率不给振幅**，所以只能自己算。

- `range(1, ...)` 从 1 开始：第 0 行没有"昨收"，振幅留空
- `if prev > 0`：防止除零
- 精度 `.4f`：与东财 f58 的四位小数对齐

### 5.9 `write_stock_csv`：原子写（224–231）

```python
tmp = path.with_suffix(path.suffix + ".tmp")
with gzip.open(tmp, "wt", encoding="utf-8-sig", newline="") as fh:
    writer = csv.DictWriter(fh, fieldnames=["code", "name"] + COLUMNS)
    writer.writeheader()
    writer.writerows(rowdicts)
tmp.replace(path)
```
**"先写临时文件，再改名"** 是文件写入的黄金模式：

- 直接 `open(path, "w")` 写到一半被 Ctrl+C，会留下**半截文件**。下次启动时 `checkpoint.json` 说"这只已完成"，但文件其实是坏的 → 数据永久缺失且不报错。
- 先写 `.tmp`，写完整了 `replace`（同磁盘上是原子操作），要么是完整的新文件，要么是完整的旧文件，**不存在中间态**。

`gzip.open(..., "wt")`：`w` 写、`t` 文本模式（自动编码）。`encoding="utf-8-sig"` 带 BOM，方便老师用 Excel 直接双击打开。

### 5.10 `crawl` 主流程（246–432）——逐段拆

**① 签名与三个可选开关（246–263）**
```python
def crawl(limit=None, reset=False, start=None, end=None,
          progress=None, out_dir=None, stop_event=None) -> dict:
    out = Path(out_dir) if out_dir else C.KLINES
    out.mkdir(parents=True, exist_ok=True)
```
- `limit`：只抓前 N 只（调试用，也用于看板演示）
- `reset`：清空重抓
- `progress`：**回调函数**。爬虫每处理完一只就调用它一次，把"第几/共几、成功/跳过/失败、行数、耗时"传出去。看板就是靠这个把进度条画出来的。**爬虫不关心谁在听**——这是"解耦"的典型手法。
- `out_dir`：落盘目录。演示时写 `data/raw/live/`，**不污染正式的 `data/raw/klines/`**
- `stop_event`：`threading.Event`，置位表示"请停"。每只开始前检查一次。

**② 回调包装（265–270）**
```python
def emit(event: dict) -> None:
    if progress:
        try:
            progress(event)
        except Exception:
            log.debug("progress 回调异常", exc_info=True)
```
**回调里的异常绝不能冒泡**。如果看板的显示逻辑有 bug 抛了异常，而它没被兜住，整个抓取会因为这些"显示问题"中断——这是典型的"辅助功能拖垮主功能"。`log.debug(..., exc_info=True)` 保留堆栈但不影响主流程。

**③ 日期规范化与两个客户端（271–275）**
```python
beg = (start or cfg.start).replace("-", "")
fin = (end or cfg.end).replace("-", "")
fetcher = Fetcher(cfg.qps, cfg.burst, cfg.timeout, cfg.retries, cfg.backoff_base, cfg.jitter)
fast = Fetcher(cfg.qps, cfg.burst, min(cfg.timeout, 8), 1, cfg.backoff_base, cfg.jitter)
```
接口要 `20211117` 格式，配置里写 `2021-11-17` 更好读，所以这里去掉横线。

**两个 Fetcher 的区别就是 `retries`**：正式抓取 4 次重试（值得等），探活/成分表 1 次（要快）。这叫"同一份代码，两套策略"。

**④ 清空逻辑（277–285）**
```python
if reset:
    for p in out.glob("*.csv.gz"):
        p.unlink()
    for name in ("checkpoint.json", "manifest.jsonl"):
        p = C.RAW / name
        if p.exists():
            p.unlink()
```
**这里踩过坑**：早期版本把 `universe.csv` 也删了，结果接口一封，连兜底快照都没了。现在**只删行情文件和断点，保留成分快照**。

**⑤ 股票池：主源失败就降级（287–297）**
```python
try:
    universe = fetch_universe(fast, cfg)
except Exception:
    universe = load_universe_cache()
    universe_source = "cache"
```
`universe_source` 会写进 summary，答辩时能说清"这次用的是实时成分还是快照"。

**⑥ 探活（299–301）**
```python
primary_ok = _probe_primary(fast, beg, fin)
```
**这一行的位置很关键**。曾经把它写在计数器初始化**之前**，后面又有 `primary_ok = True` 把结果覆盖了，导致探活白做、每只仍先试主源（4 只票花 66 秒）。移到后面、删掉覆盖的那行后，同样 4 只只要 6.5 秒。

**⑦ 目标列表（303–307）**
```python
targets = [{"code": u["code"], "secid": u["secid"], "name": u["name"], "kind": "stock"} for u in universe]
for secid, name in cfg.index_secids:
    targets.append({"code": secid.split(".")[1], "secid": secid, "name": name, "kind": "index"})
if limit:
    targets = targets[:limit]
```
300 只股票 + 2 个指数 = 302 个目标。`kind` 字段区分"股票"和"指数"，下游（如相关矩阵、等权组合）要排除指数。

**⑧ 断点与元数据目录（309–313）**
```python
meta_dir = C.RAW if out == C.KLINES else out
ckpt_path = meta_dir / "checkpoint.json"
ckpt = load_checkpoint(ckpt_path)
manifest_path = meta_dir / "manifest.jsonl"
```
**元数据跟随数据目录走**：演示目录自带断点文件，互不干扰。如果写死 `C.RAW`，演示抓 10 只会把正式层的断点改掉，下一次正式抓取会以为"已完成 10 只"。

**⑨ 主循环（321–332）**
```python
with open(manifest_path, "a", encoding="utf-8") as manifest:
    for i, t in enumerate(targets, 1):
        if stop_event is not None and stop_event.is_set():
            cancelled = True
            break
        if code in ckpt and (out / f"{code}.csv.gz").exists():
            skipped += 1
            emit({...})
            continue
```
- `enumerate(targets, 1)`：`i` 从 1 开始，直接用于"进度 1/302"
- 停止检查放在**每只开始前**：正在抓的那只不会被腰斩（数据是原子写的，中断也不会坏）
- 跳过条件是 **"断点里有 + 文件也在"**。两个条件缺一不可：断点可能残留（文件被删但记录还在），此时应重抓

**⑩ 三级容错：主源 → 熔断 → 备用源（333–356）**
```python
try:
    used_fallback = False
    try:
        if not primary_ok:
            raise FetchError("主源本轮已熔断")
        try:
            name, rows, raw = fetch_kline(fetcher, t["secid"], beg, fin)
            source = "eastmoney"
            primary_fail_streak = 0
        except Exception as primary_exc:
            primary_fail_streak += 1
            if primary_fail_streak >= 3:
                primary_ok = False
            raise primary_exc
    except Exception as primary_exc:
        name, rows, raw = fetch_kline_tx(fetcher, t["secid"], beg, fin)
        source = "tencent"
        used_fallback = True
```
三层 `try` 看着绕，逻辑其实是：

1. 主源没熔断 → 试主源；成功则 `primary_fail_streak` 归零
2. 主源失败 → 连续失败计数 +1，**到 3 次就把 `primary_ok` 永久置 False**
3. 外层捕获 → 无论"刚才失败"还是"一开始就熔断"，都走腾讯备用源

**为什么要熔断？** 主源封的是**IP**，不封某一只票。第一只失败后，剩下 299 只必然全失败。不熔断的话每只都要等 4 次退避（约 12 秒），300 只要白等一小时。

**第 357 行 `name = name or t["name"]`**：备用源可能返回空名字（腾讯的 `newfqkline` 里没有名称字段），此时用成分表里的名字兜底。

**⑪ 去重、排序、落盘（358–371）**
```python
rowdicts, dups = [], 0
seen: dict[str, int] = {}
for r in rows:
    if len(r) < 8:
        continue
    date = r[0]
    if date in seen:
        rowdicts[seen[date]] = _row(code, name, r)
        dups += 1
    else:
        seen[date] = len(rowdicts)
        rowdicts.append(_row(code, name, r))
rowdicts.sort(key=lambda x: x["date"])
write_stock_csv(out / f"{code}.csv.gz", rowdicts)
```
`seen` 存"日期 → 在列表里的下标"。遇到重复日期时**覆盖原位置**（保留后到的值），并记 `dups`。

为什么不直接 `list(dict.fromkeys())`？因为要**保留后到的值**而不是先到的。这个 `seen` 下标法比"先判断再 append"省一次查找。

**⑫ 溯源记录（372–389）**
```python
record = {
    "code": code, "name": name, "kind": t["kind"], "secid": t["secid"],
    "source": source, "url": ...,
    "fetched_at": datetime.now().isoformat(timespec="seconds"),
    "sha256": hashlib.sha256(raw).hexdigest(),
    "bytes": len(raw), "rows": len(rowdicts), "duplicates_removed": dups,
}
manifest.write(json.dumps(record, ensure_ascii=False) + "\n")
manifest.flush()
ckpt[code] = {"rows": len(rowdicts), "sha256": record["sha256"]}
save_checkpoint(ckpt_path, ckpt)
```
`manifest.jsonl` 是**审计型日志**：每行一个 JSON，记录"什么时候、从哪个 URL、拿到了多少字节、内容指纹是什么"。

- `sha256`：内容的数字指纹。以后 5 年数据对不上时，可以证明"我拿到的原始字节就是这个"，**没有事后篡改**
- `flush()`：立刻刷盘。不然 Python 缓冲着，进程被杀时最后几条记录会丢
- `jsonl`（每行一个 JSON）而不是大 JSON 数组：**可以边写边追加**，进程中断也不损坏整个文件

**⑬ 进度事件与日志（390–403）**
```python
emit({"i": i, "total": len(targets), "code": code, "name": name, "status": "ok",
      "rows": len(rowdicts), "bytes": len(raw), "dups": dups, "fb": used_fallback,
      "source": source, "elapsed": ..., "ok": done, "skipped": skipped, "failed": failed,
      "rows_total": sum(v.get("rows", 0) for v in ckpt.values())})
```
`rows_total` 每次都重算所有代码的行数和——数据量小（302 条记录），这么做最省事；如果代码几千只，应该维护一个累加器。

**⑭ 失败处理与"连续失败熔断"（404–415）**
```python
except Exception as exc:
    failed += 1
    consecutive_fail += 1
    manifest.write(json.dumps({"code": code, "error": str(exc), "at": ...}) + "\n")
    if consecutive_fail >= cfg.max_consecutive_failures:
        log.error("连续失败 %d 次，判定网络/接口异常，终止本轮", consecutive_fail)
        break
```
**单只失败不中断整体**（289 只成功 + 2 只失败仍然可用），但**连续 12 只失败**说明整体网络有问题，继续跑没意义。

注意失败也要写 manifest：错误也是数据，下次能看出"那天接口挂了"。

**⑮ 汇总（416–432）**
```python
summary = {
    "targets": len(targets), "ok": done, "skipped": skipped, "failed": failed,
    "fallback_used": fallback_used, "cancelled": cancelled,
    "universe_source": universe_source, "elapsed_s": round(elapsed, 1),
    "rows_total": sum(v.get("rows", 0) for v in ckpt.values()),
    "fetcher": fetcher.stats, "range": [beg, fin],
}
(C.RAW / "crawl_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
```
`fetcher.stats` 里有 `ok`、`bytes`、`ms`、`http_403` 等计数，**能证明"我确实限速了、确实遇到了几次限流但恢复了"**。

### 5.11 `_row` 与 `main`（435–462）

```python
def _row(code, name, r):
    return {"code": code, "name": name, "date": r[0], "open": r[1], "close": r[2],
            "high": r[3], "low": r[4], "volume": r[5], "amount": r[6],
            "amplitude": r[7] if len(r) > 7 else ""}
```
`r[7] if len(r) > 7 else ""`：**防御长度不足**。东财有时只返回 7 个字段（没有振幅），直接 `r[7]` 会 `IndexError`。

`main()` 用 `argparse` 提供 `--limit/--reset/--start/--end`，最后一行 `crawl(...)`。`if __name__ == "__main__": main()` 是"只有直接运行才执行"，被 `import` 时不跑。

### 5.12 新手坑

1. **把 `total` 当 int 直接用** → `None >= 300` 在 Python 3 会抛 `TypeError`，必须 `if total and ...`
2. **`json.loads(raw)` 不 decode** → `json.loads` 接受 bytes，但带 BOM 的响应会报 `Unexpected UTF-8 BOM`
3. **重试次数越多越好** → 被封时重试只会加重封禁，正确做法是"快速失败 + 熔断"
4. **抓完直接解析、不存原始数据** → 以后发现问题想重算，只能重抓（而接口已经封了你）
5. **`out_dir` 与 `data/raw` 混用** → 演示数据覆盖正式数据，报告数字全变（本项目的 `（改）` 副本就因为重跑过一次而漂移了 3,612 行）
