## 第 13 章 其余模块：`figures.py` / `pipeline.py` / 测试 / `md2docx.py`

### 13.1 `src/figures.py`（401 行）：没有 matplotlib 怎么出图

**背景**：这台机器装不上 matplotlib（pip 卡死被杀），但报告需要 9 张出版级图。于是用 Pillow 手写了一个绘图类。

**核心：坐标映射（`Chart` 类）**
```python
def px(self, v):   # 数据 x → 像素 x
    return self.l + (v - self.x0) / (self.x1 - self.x0) * self.w
def py(self, v):   # 数据 y → 像素 y（注意翻转）
    return self.t + self.h - (v - self.y0) / (self.y1 - self.y0) * self.h
```
和前端 `lineChart` 里的 `X/Y` 是**完全相同的数学**。会了一个，另一个就懂了。

**`nice_ticks`（Python 版）**
```python
mag = 10 ** math.floor(math.log10(step0))
norm = step0 / mag
step = (1 if norm <= 1 else 2 if norm <= 2 else 5 if norm <= 5 else 10) * mag
```
前端是 `? :` 三元，Python 是 `if else` 表达式，算法一字不差。

**中文字体**
```python
FONT = "C:/Windows/Fonts/msyh.ttc"
font = lambda size, bold=False: ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc" if bold else FONT, size)
```
Pillow 默认字体**不含中文**，不显式加载就会画出一堆"口口口"。

**踩过的三个坑**
1. 累计收益已乘 100 又传给小数坐标轴 → 曲线飞出画布，看起来像"一堆竖线"
2. `hbars` 传了颜色**列表**给 `ImageDraw.rectangle` → `TypeError: color must be int or tuple`，PIL 只接受单色
3. 图例画在标题位置 → 把图例移到标题下方的独立一行

**9 张图的分工**

| 图 | 内容 | 用到的算法 |
|---|---|---|
| 图 1 | 系统架构与数据流 | 手工画框 + 箭头（`arrow()` 带白底标签） |
| 图 2 | 沪深300 vs 等权累计 | 折线 + 面积 |
| 图 3 | 日收益分布 | 60 箱直方图 + 统计标注 |
| 图 4 | 风险-收益散点 | 按聚类着色 |
| 图 5 | 40×40 相关热力图 | 白-红发散色 + 色条 |
| 图 6 | 因子 IC | 横向条形（正负双向） |
| 图 7 | ROC 曲线 | 折线 + 对角线 |
| 图 8 | 因子重要性 | 横向条形 |
| 图 9 | 组合净值 | 双折线（实线 + 虚线） |

### 13.2 `src/pipeline.py`（62 行）：一条命令跑完

```python
STEPS = [("crawl", ...), ("quality", ...), ("preprocess", ...), ("analysis", ...), ("model", ...)]
for name, cmd in steps:
    log.info("===== 步骤 %s 开始 =====", name)
    rc = subprocess.call([sys.executable, "-m", cmd])
    if rc != 0:
        log.error("步骤 %s 失败，退出码 %d，流水线中止", name, rc)
        return rc
```
- **用 `subprocess` 而不是 `import` 直接调函数**：每个脚本是独立进程，**一个崩了不会污染下一个的内存**；而且每个脚本本来就有 `main()`，可以单独跑
- `sys.executable`：用"当前这个 python"启动子进程，避免 PATH 里有别的 python
- **失败即中止**：质量校验没过就不该继续建模

参数：
```python
--skip-crawl   跳过采集（数据已有时用这个）
--only NAME    只跑某一步
```
这就是用户报错那次应该加的参数——当时他直接 `python -m src.pipeline`，第一步就去联网爬数，断网就挂了。

### 13.3 `tests/test_core.py`（114 行）：12 个测试

```python
class CryptoTest(unittest.TestCase):
    def test_roundtrip(self):
        c = FieldCipher(os.urandom(32))
        ct = c.encrypt("13800138000", "clients", "u1", "phone")
        self.assertEqual(c.decrypt(ct, "clients", "u1", "phone"), "13800138000")
        self.assertNotIn("13800138000", ct)   # 密文里不能出现明文
```
**最后那句 `assertNotIn` 才是重点**：只测"能解开"是不够的，还要测"确实加密了"。很多人写的加密测试只验证往返，结果实现是 base64 编码也能通过。

```python
def test_aad_binding(self):
    ct = c.encrypt("13800138000", "clients", "u1", "phone")
    with self.assertRaises(Exception):
        c.decrypt(ct, "clients", "u2", "phone")   # 换行号必须失败
```

```python
def test_audit_chain_tamper(self):
    log = AuditLog(tmp / "a.jsonl")
    log.append("u", "r", "1.2.3.4", "A", True)
    log.append("u", "r", "1.2.3.4", "B", True)
    # 篡改第一条
    lines = path.read_text().splitlines()
    ev = json.loads(lines[0]); ev["action"] = "HACK"
    lines[0] = json.dumps(ev); path.write_text("\n".join(lines) + "\n")
    ok, n = log.verify()
    self.assertFalse(ok)
```
**先制造攻击，再验证检测**——这才是"安全功能"的测试方式。

**跑法**
```powershell
python -m unittest discover -s tests -v
# 期望：Ran 12 tests ... OK
```
PowerShell 里可能显示 `exit code 1`，那是 unittest 往 stderr 写用例名导致的，不是真失败。

### 13.4 `src/md2docx.py`（193 行）：Markdown 转 Word

因为环境没有 pandoc，写了这个转换器。支持：标题（1–4 级）、段落（含 `**粗体**` 和 `` `代码` ``）、表格（表头灰底、`w:tblHeader` 跨页重复、`w:cantSplit` 行不拆分）、代码块（灰底等宽）、引用、有序/无序列表。

**踩的坑**：Markdown 表格的分隔行 `|---|---|` 一开始被当成数据行渲染进去了。判定条件是
```python
if not set(raw) <= set("-: |"):   # 必须包含 |，否则 "---|---" 不通过
```
少写那个 `|`，表格里就多出一行 `---`。

### 13.5 各模块之间的依赖关系

```
config.py ──┬─> net.py ──> crawler.py ──> incremental_update.py
            ├─> quality.py ──> preprocess.py ──> analysis.py ──> model.py
            ├─> crypto_layer.py ──> server.py
            └─> figures.py / build_report.py / md2docx.py
```
**没有循环依赖**，所以每个模块都能单独 `python -m src.xxx` 跑。这是分层设计的基本要求：**下层不知道上层的存在**。

---

## 第 14 章 如果你想改，该动哪里

给组员和未来自己的"修改指南"。

### 14.1 常见需求对照表

| 想做的事 | 改哪个文件 | 关键位置 |
|---|---|---|
| 换股票池（比如换成中证500） | `src/config.py` | `CrawlConfig.universe_fs`（改成 `b:BK0701` 之类） |
| 改时间区间 | `src/config.py` | `CrawlConfig.start` / `end` |
| 加一个技术因子 | `src/preprocess.py` | `add_features()` 里加一列 + `FACTORS` 列表 + `src/model.py` 的 `FEATURES` |
| 换模型（逻辑回归 → 梯度提升） | `src/model.py` | `fit_logistic()` 换成别的训练函数，保持 `predict(X) → 概率` 接口 |
| 改回测规则 | `src/model.py` | `walk_forward()` 里的权重和成本计算 |
| 改页面配色 | `app/static/style.css` | 顶部 `:root` 的 CSS 变量 |
| 加一个页签 | `index.html` 加按钮 + section；`app.js` 加 `renderXxx()` 并在 `switchView` 里挂 |
| 加一个接口 | `app/server.py` | `_api()` 里加分支 + `_auth("角色")` |
| 改角色权限 | `app/server.py` | `ROLE_LEVEL` 字典 |
| 改报告内容 | `src/build_report.py` | 各章的 `add_heading` / `par()` 调用 |
| 改图表样式 | `src/figures.py` | `Chart` 类的 `axes()` / `line()` |

### 14.2 加因子的完整步骤（最容易出错的地方）

1. `src/preprocess.py` 的 `add_features()` 里算出新列，比如 `df["my_factor"] = ...`
2. 把它加进 `FACTORS` 列表（这是"要参与标准化和建模的因子"白名单）
3. 如果它是**新的信号源**（不是从价格衍生），可能要在 `groupby("code")` 里面算，避免跨股票污染
4. `src/model.py` 的 `FEATURES` 里加 `"z_my_factor"`
5. 重跑 `python -m src.pipeline --skip-crawl`
6. 看 `reports/feature_meta.json` 和 `analysis_report.json` 里新因子的 IC

**必须重跑的原因**：`panel.pkl` 里存的是**算好的特征**，只改代码不重跑，模型用的还是旧列。

### 14.3 改数据源

`src/crawler.py` 里三个常量：
```python
CLIST = "https://push2.eastmoney.com/api/qt/clist/get"
KLINE = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
TX_KLINE = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
```
换源要做的事：
1. 写一个 `fetch_kline_xxx()`，**返回 `(name, rows, raw)` 三元组**，`rows` 是 8 列字典的列表
2. 在 `crawl()` 的抓取循环里加分支
3. 保持列名仍是 `date/open/close/high/low/volume/amount/amplitude`——**下游全部依赖这 8 列**

### 14.4 改完怎么验证没改坏

```powershell
python -m unittest discover -s tests -v      # 单元测试 12 项
python -m src.pipeline --skip-crawl          # 全流程 2 分钟
python -m app.server                         # 打开看板点一遍
```
三条都过，基本就是好的。**报告数字变了要同步改 `build_report.py` 里的硬编码**（比如 AUC 0.8294 是写在正文里的）。

---

## 第 15 章 附录

### 15.1 命令速查

| 目的 | 命令 | 需要联网 |
|---|---|---|
| 起看板 | `python -m app.server` | 否 |
| 一键重建（不采集） | `python -m src.pipeline --skip-crawl` | 否 |
| 全量重爬 | `python -m src.pipeline` | 是 |
| 只跑某一步 | `python -m src.pipeline --only model` | 否 |
| 重新出图 | `python -m src.figures` | 否 |
| 重新出报告 | `python -m src.build_report` | 否 |
| 单元测试 | `python -m unittest discover -s tests -v` | 否 |
| Markdown 转 Word | `python -m src.md2docx 输入.md 输出.docx` | 否 |

### 15.2 常见报错对照表

| 报错 | 原因 | 解决 |
|---|---|---|
| `getaddrinfo failed` | 断网/DNS 失败 | 检查网络，或改用 `--skip-crawl` |
| `Remote end closed connection` | 数据源按 IP 限流 | 等几分钟；程序会自动切备用源 |
| `[WinError 10048]` 端口占用 | 已有一个实例在跑 | 用 netstat 找到 8848 端口的 PID，再 taskkill |
| `[WinError 32] 文件被占用` | SQLite 连接未关闭 | 重启服务 |
| `FileNotFoundError: panel.pkl` | 没有跑过预处理 | 先 `python -m src.pipeline --skip-crawl` |
| `ImportError: attempted relative import` | 用 `python src/xxx.py` 直接跑 | 必须 `python -m src.xxx` |
| 浏览器 `NET::ERR_CERT_AUTHORITY_INVALID` | 自签证书 | 点"高级 → 继续前往" |
| 看板 401 | 令牌过期（1 小时） | 重新登录 |
| 看板 403 | 角色权限不足 | 切 admin |
| unittest 显示 exit code 1 | unittest 往 stderr 写用例名 | 看 `OK` 就行 |
| 中文在 Excel 里乱码 | CSV 没 BOM | 本项目已加 `\ufeff` |

### 15.3 名词表

| 术语 | 一句话解释 |
|---|---|
| 前复权 | 把分红送股的影响从历史价格里扣掉，让 K 线连续 |
| 涨跌幅 | `(今收 - 昨收) / 昨收` |
| 振幅 | `(最高 - 最低) / 昨收` |
| 夏普比率 | 每承担一份波动能换多少超额收益 |
| 最大回撤 | 从历史最高点跌下来的最大幅度 |
| VaR | 在给定置信度下的最大可能损失 |
| Rank IC | 因子值与未来收益的"排名相关性" |
| walk-forward | 用过去训练、未来测试，不断向前滚动的验证方式 |
| AUC | 分类器把正负样本分开的能力，0.5 是瞎猜 |
| Brier 分数 | 预测概率与实际结果的偏差，越小越好 |
| AAD | 附加认证数据：不加密但参与完整性校验 |
| nonce | 一次性随机数，加密时保证密文不重复 |
| KEK/DEK | 密钥加密密钥 / 数据密钥 |
| JWT | 一种自包含的令牌格式 |
| RBAC | 基于角色的访问控制 |
| 哈希链 | 每条记录包含前一条的哈希，任何改动都会被发现 |
| 令牌桶 | 一种限流算法：桶里有令牌才能发请求 |

### 15.4 推荐阅读顺序（新手）

如果你是第一次读这个项目，按这个顺序看，**每看一个文件就把它单独跑一遍**：

1. `src/config.py`（80 行，全是常量，最容易看懂）
2. `src/net.py`（128 行，学限流和重试）
3. `src/crawler.py`（462 行，最长但最"像爬虫"）
4. `src/quality.py`（177 行，学数据校验）
5. `src/preprocess.py`（166 行，学 pandas 分组计算）
6. `src/analysis.py`（269 行，学 numpy 向量化）
7. `src/model.py`（358 行，学梯度下降和回测）
8. `src/crypto_layer.py`（443 行，学密码学工程）
9. `app/server.py`（784 行，学 Web 服务和权限）
10. `app/static/app.js`（937 行，学 DOM 和 SVG）

**不要一开始就看 `build_report.py`（887 行）和 `analysis.py`**——前者是纯排版体力活，后者数学密度最高。先建立"数据怎么流动"的整体感，再抠细节。
