## 第 3 章 `src/config.py`：所有可调参数的家

80 行，没有任何计算逻辑，但**整个项目的数字都从这里取**。新手最容易犯的错是把参数散落在各个脚本里，改一个忘一个。

### 3.1 结构

| 行 | 内容 | 作用 |
|---|---|---|
| 8–17 | `ROOT` 与 8 个路径常量 | 全项目唯一的路径真相 |
| 19–20 | 循环 `mkdir` | 目录不存在就建，避免每个脚本都写一遍 |
| 23–41 | `CrawlConfig` | 抓取参数（区间、限速、重试、熔断） |
| 44–54 | `ModelConfig` | 训练参数（窗口、正则、学习率、成本） |
| 57–65 | `AppConfig` | 服务参数（端口、证书、令牌时长、限流） |
| 68–73 | 三个实例 + 敏感字段 | 默认配置对象 |
| 76–80 | `env_flag` | 从环境变量读布尔开关 |

### 3.2 逐行

**第 2 行 `from __future__ import annotations`**
让类型注解变成"字符串"，不立即求值。好处是能写 `list[dict] | None` 这种新语法而不要求 Python 3.9 以下也能跑。**这一行必须放在文件最前面（docstring 之后）**，否则报 `SyntaxError`。

**第 8 行 `ROOT = Path(__file__).resolve().parent.parent`**
拆开看三层：
- `__file__`：当前文件的路径字符串（`.../src/config.py`）
- `.resolve()`：转成绝对路径，顺便解析 `..` 和符号链接
- `.parent.parent`：上两级目录 → 得到项目根目录

为什么不用 `os.getcwd()`？因为**工作目录会变**：你在项目根执行是根，你 `cd src` 再执行就是 `src`。用 `__file__` 定位，**不管从哪里运行都指向同一个地方**。这是"路径稳健"的第一条铁律。

**第 9–17 行**
```python
DATA = ROOT / "data"
RAW = DATA / "raw"
KLINES = RAW / "klines"
```
`/` 在这里不是除法，是 `pathlib` 的路径拼接运算符，等价于 `os.path.join`，但跨平台且不会因缺斜杠出错。新手常见写法 `ROOT + "/data"` 在 Windows 上路径分隔符是反斜杠，虽然 Python 多数情况能容忍，但和 `os.path` 混用时容易炸。

**第 19–20 行**
```python
for _p in (DATA, RAW, KLINES, PROCESSED, SECURE, REPORTS, FIGURES, LOGS, KEYS):
    _p.mkdir(parents=True, exist_ok=True)
```
- `parents=True`：父目录不存在时一并创建
- `exist_ok=True`：已存在不报错（否则第二次运行就 `FileExistsError`）

这行在 **import 时**就执行了——意味着只要 `import config`，目录结构就备好了，后面的模块不用再关心。

**第 23 行 `@dataclass(frozen=True)`**
`@dataclass` 自动生成 `__init__`、`__repr__`、`__eq__`；`frozen=True` 让实例**不可修改**（赋值会抛 `FrozenInstanceError`）。为什么冻结？配置是"全局常量"，谁都能改就会出"我这边跑出来不一样"的玄学问题。

**第 26–33 行**
```python
universe_fs: str = "b:BK0500"
start: str = "2021-11-17"
end: str = "2026-12-14"
```
`b:BK0500` 是东方财富接口的"板块代码"参数值，`b:` 表示板块，`BK0500` 是沪深 300。
日期用**字符串**而不是 `date` 对象：因为它只用于拼 URL 和比较，字符串最省事；真要做日期运算的地方（如 `_tx_windows`）再转成 `date`。

**第 34–35 行 `qps: float = 4.0` / `burst: int = 6`**
令牌桶的两个参数。`qps=4` 即每秒最多 4 个请求，`burst=6` 允许"攒着"最多 6 个令牌一次打出去（应对突然的连续调用）。**这两个数是被实测打过脸的**：早期用更高频率抓完 302 只后，对方的 WAF 直接封了 K 线接口（详见第 5 章）。

**第 36–41 行**
```python
timeout: int = 15
retries: int = 4
backoff_base: float = 0.8
jitter: float = 0.25
max_consecutive_failures: int = 12
```
- `timeout`：单次请求最多等 15 秒
- `retries`：失败后再试 4 次（总共最多 5 次请求）
- `backoff_base` 与 `jitter`：第 n 次重试等 `0.8 × 2^(n-1) + 随机(0, 0.25)` 秒。**为什么要随机？** 如果所有客户端都用同样的退避曲线，被限流时会"同步重试"再次打爆对方，加抖动把重试时间打散。
- `max_consecutive_failures`：连续 12 只失败 → 判定网络/接口整体异常，直接终止本轮。**防止"全站挂了还傻乎乎跑 300 次重试"**。

**第 44–54 行 ModelConfig**
```python
train_days=480, test_days=60, step_days=60
l2=1e-3, lr=0.03, epochs=120
cost_bps=10.0, horizon=5, rebalance_days=5
```
- 480 个交易日 ≈ 2 年，是"训练窗口"；60 天测试窗、60 天滚动步长 → 5 年数据能切出 12 折
- `l2` 是正则强度，`lr` 学习率，`epochs` 迭代轮数（手写 Adam，不用 sklearn）
- `cost_bps=10` 即单边万分之十 = 0.1%，回测要扣成本，否则高频调仓的收益是假的
- `horizon=5`：预测"未来 5 日"，这是**换了三次才定下来**的目标（见第 8 章 8.1）

**第 57–65 行 AppConfig**
```python
host="127.0.0.1", port=8848
cert_dir=ROOT/"app"/"certs"
master_key_env="BIGDATA_MASTER_KEY"
token_ttl=3600, rate_limit_per_min=120
roles=("viewer","analyst","admin")
```
- `127.0.0.1` 只监听本机：**不设成 0.0.0.0 是安全选择**，否则同一局域网的人都能连你的演示服务
- `8848`：固定端口。好处是老师点开固定网址就行；坏处是"端口占用"（`WinError 10048`）——见附录 B
- `token_ttl=3600`：登录令牌 1 小时过期，过期后前端自动跳回登录页

**第 68–73 行**
```python
CFG = CrawlConfig()
MODEL_CFG = ModelConfig()
APP_CFG = AppConfig()
SENSITIVE_FIELDS = ("phone", "id_card", "email", "client_name")
```
在模块级实例化，别的模块 `from . import config as C` 之后直接用 `C.CFG.qps`。
`SENSITIVE_FIELDS` 是敏感字段清单，加密层与脱敏层共用这一份，**避免"加密了 phone 但漏了 email"**。

**第 76–80 行 `env_flag`**
```python
raw = os.environ.get(name)
if raw is None:
    return default
return raw.strip().lower() in {"1", "true", "yes", "on"}
```
读环境变量并容错：`"TRUE"`、`" true "`、`"1"`、`"on"` 都算开启。`set` 查找是 O(1)，比 `if raw == "1" or raw == "true"` 干净。

### 3.3 新手坑

1. **改完配置没生效**：`dataclass` 的默认值在**类定义时**求值，实例已创建就不会变。改了文件要重启进程。
2. **把 `ROOT` 写成 `Path(".")`**：那样在别的目录运行就找不到数据，症状是"明明文件在，却报 FileNotFoundError"。
3. **在 config 里 import 了别的业务模块**：会造成循环导入（config ← crawler ← config）。配置模块应当**零依赖**，只 import 标准库。

---

## 第 4 章 `src/net.py`：礼貌地取字节

128 行，是整个项目的"水管"。所有对外请求都从这里走，所以限速、重试、UA、解压都在这一层做一次，业务代码只管调 `fetcher.get(url)`。

### 4.1 为什么不直接用 `requests`

三句大实话：

1. 机房/评卷电脑不一定装了 `requests`，`pip install` 卡住能让人崩溃；
2. 课程要"算法自己实现"，用现成库反而少了一个得分点；
3. `urllib` 够用——本项目只需要 GET + 超时 + 重试，不需要连接池。

代价是 `urllib` 的异常层级更乱（`HTTPError` 是 `URLError` 的子类），所以要显式分类处理，这正好是第 4.3 节讲的重点。

### 4.2 结构

| 行 | 内容 | 作用 |
|---|---|---|
| 23–30 | `UA_POOL` | 三个真实浏览器 UA，随机轮换 |
| 33–34 | `FetchError` | 统一异常类型 |
| 37–61 | `TokenBucket` | 令牌桶限速 |
| 64–117 | `Fetcher.get` | 核心：限速 → 请求 → 解压 → 退避重试 |
| 119–124 | `Fetcher.get_json` | 在 `get` 之上加 JSON 解析 |
| 127–128 | `build_query` | 拼查询串 |

### 4.3 逐行

**第 33–34 行**
```python
class FetchError(RuntimeError):
    """所有可重试错误统一包装，便于上层统计失败类型。"""
```
继承 `RuntimeError` 而不是 `Exception`：语义上表示"运行期出了错"，且 `RuntimeError` 通常不是程序员写错语法，而是环境/网络问题。上层 `except FetchError` 就能把"网络问题"和"我代码有 bug"分开。

**第 37–45 行：令牌桶的字段**
```python
@dataclass
class TokenBucket:
    rate: float
    burst: int
    tokens: float = field(init=False)
    updated: float = field(init=False)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
```
- `field(init=False)`：这个字段**不放进 `__init__` 参数**，由 `__post_init__` 自己算。因为外部不该传"当前令牌数"。
- `default_factory=threading.Lock`：**必须用 factory 不能用 `default=threading.Lock()`**。后者在类定义时创建一把锁，所有实例共享同一个锁（可变默认值陷阱）。`repr=False` 只是让打印对象时不显示 `<unlocked _thread.lock>`。

**第 47–49 行**
```python
self.tokens = float(self.burst)
self.updated = time.monotonic()
```
初始时桶是满的（允许启动瞬间连发 burst 个），时间基准用 `monotonic()`。

**为什么不用 `time.time()`？** 因为系统时钟可能被 NTP 校准往回跳，`time.time()` 算差值会变成负数，导致限速逻辑抽风。`monotonic()` 只增不减，专门用于测量间隔。

**第 51–61 行 `acquire`——最需要理解的一段**

```python
while True:
    with self.lock:
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if self.tokens >= n:
            self.tokens -= n
            return
        wait = (n - self.tokens) / self.rate
    time.sleep(min(wait, 0.5))
```

逐句：

1. `while True` + 末尾 `sleep`：**不忙等**。拿不到就睡，醒来再试。
2. `with self.lock`：加锁，保证多线程下"读-改-写"是一个原子操作。如果没锁，两个线程可能同时看到 `tokens=1` 都判断够用，结果发了 2 个请求。
3. `self.tokens + (now - self.updated) * self.rate`：距上次更新过了 `dt` 秒，按速率补 `dt × rate` 个令牌。`min(self.burst, ...)` 是桶容量上限——不能无限攒。
4. `if self.tokens >= n`：够了就扣掉并返回（`return` 在 `with` 里，会自动释放锁）。
5. `wait = (n - self.tokens) / self.rate`：还差多少令牌，按速率换算成还要等几秒。
6. **锁外 `sleep`**：这是关键设计——**睡觉时不持锁**，否则一个线程睡 0.5 秒会把其他线程全堵住。
7. `min(wait, 0.5)`：最多睡 0.5 秒就醒来重新检查，避免"参数很大时一睡睡死"、也避免精度误差导致多睡。

**第 64–76 行 `Fetcher` 的初始化**
```python
@dataclass
class Fetcher:
    qps: float = 4.0
    burst: int = 6
    timeout: int = 15
    retries: int = 4
    ...
    stats: dict[str, int] = field(default_factory=dict)
    _bucket: TokenBucket = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._bucket = TokenBucket(self.qps, self.burst)
```
`stats` 收集运行统计（成功次数、字节数、总耗时、各类错误码），最后写进 `crawl_summary.json`——**这是"可测量"的体现**，答辩时说"本次抓取命中 3 次 403"比"好像有点被限流"有力得多。

**第 81–94 行：构造请求**
```python
def get(self, url: str, *, referer: str = "https://quote.eastmoney.com/") -> bytes:
    ...
    req = urllib.request.Request(url, headers={
        "User-Agent": random.choice(UA_POOL),
        "Referer": referer,
        "Accept": "*/*",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
    })
```
- `*` 后面全部是**仅限关键字参数**（keyword-only）：调用时必须写 `referer=...`，防止把 referer 误传到第二个位置参数。
- `User-Agent` 随机换：同一 UA 高频访问特征明显，轮换能降低被识别为脚本的概率。
- `Referer`：很多站点校验来源页，不带会被当成盗链。
- `Accept-Encoding: gzip`：主动要求压缩。36 万行数据的响应体积从 ~90 MB 降到 ~22 MB，**这是省流量的关键一行**。

**第 95–104 行：成功路径**
```python
t0 = time.monotonic()
with urllib.request.urlopen(req, timeout=self.timeout) as resp:
    body = resp.read()
    if resp.headers.get("Content-Encoding") == "gzip":
        body = gzip.GzipFile(fileobj=io.BytesIO(body)).read()
```
- `with urlopen(...)`：上下文管理器负责关闭连接，**不写 `with` 就会泄漏 socket**，抓几百次后报 `Too many open files`。
- `resp.read()` 一次性读完整包（本项目响应都不大，最大约 1 MB）。
- 手动解压：`urllib` 不会自动解 gzip，必须检查响应头。`io.BytesIO(body)` 把字节串包装成"文件对象"，`GzipFile` 才能从内存里读。

**第 105–113 行：异常分类——全篇最重要的一段**
```python
except urllib.error.HTTPError as exc:
    self._bump(f"http_{exc.code}")
    last_exc = exc
    if exc.code in (400, 401, 403, 404):
        raise FetchError(f"HTTP {exc.code}: {url}") from exc
except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
    self._bump("net_error")
    last_exc = exc
```
两类错误的区别是**重试有没有意义**：

| 情况 | 该不该重试 | 原因 |
|---|---|---|
| 400 参数错 / 401 未授权 / 403 被拒 / 404 不存在 | **不重试** | 再试 100 次结果一样，只是浪费 100 次 |
| 5xx / 连接被重置 / 超时 / DNS 失败 | 重试 | 可能是瞬时的 |

`raise ... from exc` 会保留原始异常链，报错时能看到 `The above exception was the direct cause of...`，方便定位。

**第 114–117 行：指数退避**
```python
sleep = self.backoff_base * (2 ** (attempt - 1)) + random.uniform(0, self.jitter)
time.sleep(sleep)
raise FetchError(f"重试 {self.retries} 次仍失败: {url} ({last_exc})")
```
第 1 次失败睡 0.8 秒，第 2 次 1.6，第 3 次 3.2，第 4 次 6.4（再加 0~0.25 随机）。**4 次重试总共最多耽误约 12 秒**，这就是为什么"接口被封时整轮抓取会拖很久"——后来在 `crawler.py` 里加了一个 `retries=1` 的"快速失败"客户端专门用于探活（见 5.5 节）。

**第 119–124 行 `get_json`**
```python
raw = self.get(url, **kw)
try:
    return json.loads(raw.decode("utf-8", errors="strict"))
except (UnicodeDecodeError, json.JSONDecodeError) as exc:
    raise FetchError(f"响应不是合法 JSON: {url}") from exc
```
`errors="strict"`：**故意严格**。如果接口返回 GBK 或带乱码，严格模式会抛错让我们立刻发现；用 `errors="ignore"` 会悄悄丢掉字符，最后得到"字段莫名其妙为空"的怪问题。

**第 127–128 行 `build_query`**
```python
return f"{base}?{urllib.parse.urlencode(params, safe=':,')}"
```
`safe=':,'` 让冒号和逗号不被转义。为什么需要？东方财富的 `secid=1.000300`、`fields=f12,f13` 用的就是这两个字符，转义成 `%3A`/`%2C` 有些服务端会认不出。

### 4.4 新手坑

1. **不用 `with` 打开 urlopen** → 连接泄漏，跑几百次后卡死。
2. **把所有异常都 `except Exception: pass`** → 被限流了还在跑，最后得到一堆空文件且不知道为什么。
3. **重试间隔写死 1 秒** → 对方看到"每 1 秒一次重试"的规律流量，封得更快。
4. **以为 `urlopen` 会抛 `requests.exceptions`** → 两个库异常体系完全不同，`except requests.RequestException` 在 urllib 里永远不触发。
