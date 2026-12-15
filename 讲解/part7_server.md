## 第 11 章 `app/server.py`：不给框架的 Web 服务

784 行，用标准库 `http.server` 手写了一个**带 HTTPS、JWT、三级 RBAC、限流、审计、字段级加密、后台任务**的服务。不用 Flask 的理由和不用 `requests` 一样：零依赖、断网能跑、每一行安全控制都看得见。

### 11.1 结构

| 行 | 块 | 作用 |
|---|---|---|
| 52–135 | `State` | 进程内单例：数据、密钥、限流、登录失败计数 |
| 141–250 | `CrawlJob` | 演示采集后台任务（写 `data/raw/live/`） |
| 253–314 | `UpdateJob` | 正式数据增量更新任务 |
| 322–380 | `Handler` 基础工具 | `_send/_json/_err/_auth/_body` |
| 384–437 | 路由与静态文件 | `_dispatch/_static` |
| 440–459 | `_login` | 口令校验 + 令牌签发 |
| 462–632 | `_api` | 17 个接口的分发 |
| 635–689 | `_series/_stock_stats` | 个股行情切片 |
| 692–743 | `_security_demo` | 四类安全演示 |
| 745–761 | `_export` | CSV 导出 |
| 764–784 | `run` | 起 HTTPS 服务 |

### 11.2 `State`：一个进程只有一份数据（52–135）

```python
class State:
    def __init__(self) -> None:
        self.panel: pd.DataFrame | None = None
        self.analysis: dict = {}
        ...
        self.db_lock = threading.Lock()
        self.quote_lock = threading.Lock()
        self.rate: dict[str, deque] = defaultdict(deque)
        self.login_fail: dict[str, deque] = defaultdict(deque)
        self.rate_lock = threading.Lock()
```
所有请求共享同一个 `STATE`。为什么把 36 万行的面板放在内存而不是每次查数据库？因为**读一次 150 MB、查一次 0.1 秒**，比反复查 SQLite 快得多，而且数据是只读的（更新时整体重载）。

三个锁的分工：
- `db_lock`：SQLite 连接不能并发用（`check_same_thread=False` 后需要自己串行化）
- `quote_lock`：实时行情缓存的读写
- `rate_lock`：限流计数器

**限流用 `deque` 滑动窗口（115–125）**
```python
now = time.time()
with self.rate_lock:
    q = self.rate[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True
```
这个 IP 的请求时间戳排队；超过 60 秒的从**左边**弹出（`popleft` 是 O(1)，`pop(0)` 是 O(n)）；剩下的长度就是"最近 1 分钟请求数"。

**登录失败锁（127–133）**：5 分钟窗口内失败 ≥ 6 次即锁定。注意它只记录**失败**，成功登录不占用配额。

### 11.3 `CrawlJob`：一个能停的后台任务（141–250）

```python
def start(self, limit: int) -> None:
    with self.lock:
        if self.running:
            raise RuntimeError("已有采集任务在运行")
        ...
        self.stop_event.clear()
    for p in LIVE_DIR.glob("*.csv.gz"):
        p.unlink()
    threading.Thread(target=self._run, args=(limit,), daemon=True, name="crawl-job").start()
```
- **并发保护**：`running` 为真时直接抛错（接口层转成 409）
- **每次开始先清空**演示目录，保证进度从 0 开始
- `daemon=True`：主进程退出时这个线程跟着死，不会挂住
- `name="crawl-job"`：调试时在 `threading.enumerate()` 里能认出来

**停止（201–208）**
```python
def stop(self) -> bool:
    with self.lock:
        if not self.running:
            return False
        self.cancelling = True
        self.stop_event.set()
        return True
```
只是**置一个标志**，真正的退出发生在抓取循环的下一轮（`crawler.crawl` 里每只开始前检查 `stop_event.is_set()`）。这叫**协作式取消**——Python 没有安全的方式从外部强杀线程，只能让线程自己发现"该停了"。

**`on_event`：把回调转成状态（210–220）**
```python
self.last = ev
self.done = ev.get("ok", 0)
...
if ev.get("status") == "ok":
    self.rows += int(ev.get("rows", 0))
    self.samples.append((round(time.time() - self.started_at, 1), self.rows))
self.events.appendleft(ev)
```
- `appendleft` + `deque(maxlen=300)`：**最新的在前**，只留 300 条，内存有界
- `samples` 记 `(秒, 累计行数)`，前端画折线图用

**`status`：给前端的一次性快照（222–247）**
```python
elapsed = (self.finished_at or time.time()) - self.started_at if self.started_at else 0.0
processed = self.done + self.skipped + self.failed
eta = (total - processed) / max(1e-6, processed / elapsed) if processed and elapsed else 0.0
```
**ETA 的算法**：已处理速度 = `processed / elapsed`（只/秒），剩余 = `(total - processed) / 速度`。`max(1e-6, ...)` 防止刚开始时除零。

`"finished": not self.running and self.started_at > 0`：**区分"没开始过"和"跑完了"**——两者 `running` 都是 False。

### 11.4 `Handler._auth`：所有接口的门卫（355–368）

```python
header = self.headers.get("Authorization", "")
if not header.startswith("Bearer "):
    self._err(401, "未登录或令牌缺失")
    return None
payload = STATE.tokens.verify(header[7:])
if not payload:
    self._err(401, "令牌无效或已过期")
    return None
if ROLE_LEVEL.get(payload.get("role", ""), 0) < ROLE_LEVEL[need]:
    STATE.audit.append(payload["sub"], payload["role"], self._ip(), f"RBAC:{self.path}", False, f"需要 {need}")
    self._err(403, "权限不足", f"该接口需要 {need} 角色")
    return None
return payload
```
三件事按顺序做：**有没有令牌 → 令牌真不真 → 权限够不够**。

- `header[7:]`：`"Bearer "` 正好 7 个字符
- `ROLE_LEVEL.get(role, 0)`：未知角色按 0 处理（**默认拒绝**，而不是默认放行）
- 越权时**写审计**：`RBAC:/api/audit` 这种记录是答辩演示"越权会被留痕"的证据

**返回值是 `None` 或 payload**：调用方统一写 `if not user: return`，天然处理"已经发过响应"的情况。

### 11.5 `_dispatch`：一个入口分发所有请求（393–419）

```python
parsed = urllib.parse.urlparse(self.path)
path = parsed.path
query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
try:
    if not STATE.allow(self._ip()):
        self._err(429, "请求过于频繁，请稍后再试")
        return
    if method == "GET" and not path.startswith("/api/"):
        self._static(path)
        return
    ...
except BrokenPipeError:
    pass
except Exception:
    log.error("未处理异常 %s\n%s", self.path, traceback.format_exc())
    self._err(500, "服务器内部错误")
```
- **限流在最前面**：连静态文件也算配额
- `parse_qs(..., keep_blank_values=True)`：`?code=` 这种空值也保留，否则会变成"参数不存在"
- `except BrokenPipeError: pass`：用户刷新页面导致连接断开，这是**正常现象**，不该记错误日志
- 兜底 `except Exception`：**对外只说"服务器内部错误"，堆栈只写日志**——不能把文件路径、变量名泄露给攻击者

### 11.6 `_static`：目录穿越防护（421–437）

```python
rel = urllib.parse.unquote(path.lstrip("/"))
target = (STATIC / rel).resolve()
if not str(target).startswith(str(STATIC.resolve())):
    self._err(403, "非法路径")
    return
```
攻击者会请求 `/../../src/config.py` 或 `/%2e%2e/%2e%2e/keys/master.key`。

- `unquote`：先解码 `%2e%2e`，否则只检查字面量 `..` 会漏
- `resolve()`：把所有 `..` 和符号链接**真实解析**成绝对路径
- `startswith(STATIC.resolve())`：解析后必须仍在静态目录内

**这条检查必须在 `is_file()` 之前**，否则等于先告诉攻击者"这个文件存在"。

**CSP 响应头（437）**
```
default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline';
script-src 'self'; connect-src 'self'
```
`script-src 'self'` 意味着**页面里不能写内联 `<script>`**。这就是为什么前端 `app.js` 全部用 `addEventListener` 绑定事件，而不是 `onclick="..."` 属性——后者会被 CSP 拦掉。

### 11.7 `_login`（440–459）

```python
if not STATE.login_allowed(ip):
    STATE.audit.append("-", "-", ip, "LOGIN_LOCKED", False, "连续失败过多")
    self._err(429, "登录失败次数过多，请 5 分钟后再试")
    return
body = self._body()
user = str(body.get("username", ""))[:32]
pwd = str(body.get("password", ""))[:128]
```
- `[:32]` / `[:128]`：**长度截断**，防止有人发 10 MB 的用户名把内存打满
- 失败时 `time.sleep(0.25)`：抬高在线爆破的尝试成本（每秒最多 4 次而不是上万次）
- 错误信息统一为"用户名或口令错误"，**不区分"用户不存在"和"密码错"**（否则会泄露哪些账号存在）

### 11.8 `_api`：17 个接口（462–632）

**为什么先判 `POST` 再统一判 `GET`（463–528）**
```python
if path == "/api/crawl/start":
    if method != "POST":
        self._err(405, "方法不允许")
        return
```
几个"动作型"接口（更新、采集、停止）先把 `POST` 判掉；剩下的全是 GET，在 526 行统一 `if method != "GET": 405`。这样**新增一个 GET 接口不用重复写方法判断**。

**权限分层一目了然**

| 接口 | 需要角色 | 说明 |
|---|---|---|
| `/api/health` | 无 | 健康检查（不鉴权，便于监控） |
| `/api/login` | 无 | 登录 |
| `/api/meta` `/api/analysis` `/api/model` `/api/quality` `/api/series` | viewer | 只读分析 |
| `/api/risk/alerts` `/api/live/quote` | viewer | 风险预警、实时价 |
| `/api/crawl/status` | viewer | 看进度 |
| `/api/security/clients` `/api/export` | analyst | 脱敏数据、导出 |
| `/api/security/clients/raw` `/api/audit` | admin | 明文单条、审计日志 |
| `/api/crawl/start` `/api/crawl/stop` `/api/update/start` | admin | 触发任务 |

**实时行情缓存（536–550）**
```python
with STATE.quote_lock:
    cached = STATE.quote_cache.get(code)
if cached and time.monotonic() - cached[0] < 60:
    self._json(cached[1])
    return
```
**60 秒缓存**：行情源被限流很凶，前端每次刷新都打一次接口必然被封。缓存键是代码，值是 `(时间戳, 数据)`。

**为什么用 `time.monotonic()` 不用 `time.time()`**：系统时钟可能被校准跳动，`monotonic` 只增不减，适合算"过了多久"。

**`_api` 里为什么用局部 import（542）**
```python
from src.live_quote import latest_quote
```
放在函数里而不是文件顶部，是为了**服务启动时不依赖这个模块**——如果 `live_quote.py` 有语法错误，分析页仍然能打开，只有实时行情接口报错。属于"故障隔离"。

### 11.9 `_series`：一次只返回需要的字段（635–670）

```python
sub = df[df["code"] == code].sort_values("date")
if start: sub = sub[sub["date"] >= pd.Timestamp(start)]
if end: sub = sub[sub["date"] <= pd.Timestamp(end)]
if len(sub) > 3000: self._err(400, "时间范围过大")
```
- **服务端过滤**：不让前端拉全量再筛（36 万行传给浏览器要几十秒）
- 3000 行上限：5 年日线约 1,220 行，3000 足够，同时防止有人传 `1970-01-01` 拉全量
- 均线在**服务端算**（660–662）：`rolling(5).mean()`，返回 `None` 表示"数据不足"（JSON 里不能有 NaN）

`_stock_stats`（672–689）：年化收益、波动、夏普、回撤、胜率、VaR，和 `analysis.py` 里的算法一致——**同一个指标在报告和看板里必须用同一个公式**。

### 11.10 `_security_demo`：四类演示（692–743）

| case | 展示什么 |
|---|---|
| `encrypt` | 同一手机号的明文、密文、掩码三者对照 |
| `tamper` | 翻转密文一个字节 → 解密抛 `InvalidTag` |
| `transport` | RSA-OAEP 包裹 AES 会话密钥的报文 |
| `pseudonym` | 假名化的客户列表 + 说明 |

**`tamper` 的实现（712–725）**
```python
bad = FieldCipher.flip_byte(sample["phone_enc"])
try:
    FieldCipher(STATE.cipher.dek).decrypt(bad, "clients", sample["id"], "phone")
    result = "意外：篡改后仍能解密"
except Exception as exc:
    result = f"{type(exc).__name__}: GCM 校验失败，拒绝返回明文"
```
**它真的去解密**，而不是返回一句写死的话。所以页面上显示的 `InvalidTag` 是真实异常——这种"不是演的"细节在答辩现场很加分。

### 11.11 `_export`：CSV 为什么要加 BOM（745–761）

```python
w.writerow(["date","code","name","close","volume","amount","amplitude","ret1"])
data = ("\ufeff" + buf.getvalue()).encode("utf-8")
self._send(200, data, "text/csv; charset=utf-8", {"Content-Disposition": f'attachment; filename="{code}.csv"'})
```
`\ufeff` 是 BOM。没有它，Excel 双击打开会把中文显示成乱码（Excel 默认按 GBK 解释 UTF-8）。这是 Windows 上"能用"和"不能用"的差别。

### 11.12 `run`：把 socket 包成 TLS（764–784）

```python
httpd = ThreadingHTTPServer((host or C.APP_CFG.host, port or C.APP_CFG.port), Handler)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.minimum_version = ssl.TLSVersion.TLSv1_2
ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
```
- `ThreadingHTTPServer`：**每个请求一个线程**，慢请求不会阻塞其他请求
- `minimum_version = TLSv1_2`：禁掉 TLS 1.0/1.1（已有已知漏洞）
- `wrap_socket`：**在 socket 层加密**，所以 HTTP 层代码完全不用改——这就是"传输层加密"的含义

**端口占用问题**：`OSError: [WinError 10048]` 表示 8848 已被占用。用 `netstat -ano | findstr :8848` 找到 PID，`taskkill /PID xxx /F` 杀掉即可（或者换个端口）。

### 11.13 新手坑

1. **`do_GET` 里没写 `Content-Length`** → 浏览器一直转圈（HTTP/1.1 要求明确长度）
2. **静态文件直接拼接路径** → 目录穿越漏洞，能读到 `keys/master.key`
3. **把 `str(e)` 返回给前端** → 泄露文件路径和内部结构
4. **`time.sleep` 放在锁里** → 一个登录失败会把所有请求卡 0.25 秒
5. **线程里改了共享 dict 不加锁** → 偶发 `RuntimeError: dictionary changed size during iteration`
