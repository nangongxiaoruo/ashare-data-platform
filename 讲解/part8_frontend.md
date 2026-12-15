## 第 12 章 `app/static/app.js`：不用框架画图

937 行，手写了一个 SVG 图表库 + 7 个页面的渲染逻辑。**没有任何 npm 包、没有构建步骤**——浏览器直接执行。

### 12.1 为什么手写图表

第 4 章说过环境装不上 matplotlib，前端同理：没网、没 node_modules，Chart.js/ECharts 都拉不下来。手写 SVG 反而有三个好处：

1. **完全可控**：悬停十字线、图例点击隐藏、点击散点跳转，想要什么交互就写什么
2. **体积小**：整个 app.js 只有 30 KB
3. **可讲清楚**：答辩时老师问"这个折线图怎么画的"，你能指着 `path` 的 d 属性解释

代价是**要自己算坐标**——但这正是最容易讲出深度的地方。

### 12.2 全局状态（4–20）

```js
let TOKEN = sessionStorage.getItem('bd_token') || '';
let ROLE = sessionStorage.getItem('bd_role') || '';
let META = null, ANA = null, MODEL = null, QUAL = null;
let CHARTS = [];
let QUOTE_REQUEST = 0;
```
- `sessionStorage` 而不是 `localStorage`：关掉标签页令牌就失效，减少被盗用窗口
- `CHARTS` 存的是**重绘函数**，不是图表对象（后面解释）
- `QUOTE_REQUEST` 是**请求序号**，用来丢弃过期响应

### 12.3 工具函数（23–39）

```js
const fmtPct = (x, d = 2) => (x == null || !isFinite(x) ? '—' : (x * 100).toFixed(d) + '%');
```
`x == null` 同时匹配 `null` 和 `undefined`，`!isFinite(x)` 拦住 `NaN` 和 `Infinity`——**JSON 里的 `null` 会变成 `NaN` 参与运算**，所以每个格式化函数都要兜底。

```js
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({...}[c]));
```
**这个是防 XSS 的**。所有来自服务器的字符串（股票名、客户姓名）插入 HTML 前必须过 `esc`。虽然本项目数据是自己抓的，但**"数据可信"是危险的假设**——股票名里出现 `<img src=x onerror=...>` 一样会执行。

```js
function svgNode(tag, attrs = {}, parent) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (parent) parent.appendChild(n);
  return n;
}
```
SVG 元素必须用 `createElementNS`（带命名空间），用 `createElement('line')` 创建出来的是 HTML 未知元素，**不会显示**。这是新手最常见的坑。

### 12.4 `niceTicks`：让刻度变整齐（64–75）

如果数据范围是 0.0372 到 0.0614，直接 5 等分会得到 `0.0372, 0.0422, 0.0472...`，难看。

```js
const step0 = span / (n - 1);
const mag = Math.pow(10, Math.floor(Math.log10(step0)));
const norm = step0 / mag;
const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
```
思路：
1. 算"粗略步长" `step0`
2. 取出它的**数量级** `mag`（比如 step0=0.006 → mag=0.001）
3. 归一化到 1–10 之间，然后**向上取到 1/2/5/10** 这几个"好看"的数
4. 乘以数量级还原

结果步长变成 `0.005`，刻度就是 `0.040, 0.045, 0.050...`。这段逻辑和 Python 的 `figures.py` 里的 `nice_ticks` 是同一个算法——**前后端图表风格一致**。

### 12.5 `frame`：每次重绘都重建 SVG（56–62）

```js
function frame(host, height) {
  host.innerHTML = '';
  const w = Math.max(320, Math.floor(host.clientWidth || host.parentElement.clientWidth || 640));
  const svg = svgNode('svg', { viewBox: `0 0 ${w} ${height}`, width: '100%', height });
  ...
}
```
**为什么不复用 SVG、只更新元素？** 因为手写 diff 太复杂，而图表数据量很小（最多 1200 个点），直接清空重画**代码简单一百倍**，性能完全够用。这是"不要过早优化"的典型例子。

`viewBox` + `width:100%`：**坐标系固定，显示尺寸自适应**。窗口变宽时图形自动拉伸，但坐标计算不用改。

### 12.6 `lineChart`：核心的 70 行（94–171）

**（1）隐藏序列的状态**
```js
const hidden = new Set();
const draw = () => { ... };
```
`hidden` 保存被点击隐藏的序列下标。`draw` 是个**闭包**，能访问 `hidden`——点图例改 `hidden` 后调 `draw()` 就重画了，不需要全局变量。

**（2）坐标映射**
```js
const Y = (v) => pad.t + ih - ((v - lo) / (hi - lo)) * ih;
const X = (i) => pad.l + (n <= 1 ? iw / 2 : (i * iw) / (n - 1));
```
SVG 的 y 轴**向下为正**，而数据 y 轴向上为正，所以要用 `ih - ...` 翻转。`pad.t` 是顶部留白，`ih` 是绘图区高度。

**（3）留 8% 边距**
```js
const padv = (hi - lo) * 0.08;
lo -= padv; hi += padv;
```
否则最高点会紧贴顶部，看起来"被切掉了"。

**（4）折线怎么变成 path**
```js
let d = '', open = false;
s.data.forEach((v, i) => {
  if (v == null || !isFinite(v)) { open = false; return; }
  d += (open ? 'L' : 'M') + X(i).toFixed(1) + ' ' + Y(v).toFixed(1) + ' ';
  open = true;
});
```
- 第一个有效点用 `M`（move to），后面用 `L`（line to）
- **遇到空值把 `open` 置 false**，下一个有效点重新用 `M`——这样缺失数据处是**断开的**，而不是错误地连一条直线过去
- `.toFixed(1)` 减少字符串长度（1200 个点，小数点后 10 位会让 path 变得巨大）

**（5）面积渐变**
```js
const grad = svgNode('linearGradient', { id: gid, x1: 0, y1: 0, x2: 0, y2: 1 }, svg);
const gid = 'g' + Math.random().toString(36).slice(2, 8);
```
`linearGradient` 的 `id` 必须**全页唯一**，否则后画的会覆盖前面的。用随机 6 位字符串保证唯一。

`x1=0,y1=0 → x2=0,y2=1` 表示"从上到下"渐变（`gradientUnits` 默认是 `objectBoundingBox`，即相对图形自身）。

```js
svgNode('path', { d: `${d}L${X(last)} ${pad.t + ih}L${X(first)} ${pad.t + ih}Z`, ... })
```
在折线路径后面**补两段直线到图表底部**，再 `Z` 闭合——就变成了一个填充区域。

**（6）悬停十字线（146–167）**
```js
overlay.addEventListener('mousemove', (e) => {
  const box = svg.getBoundingClientRect();
  const mx = ((e.clientX - box.left) / box.width) * w;
  let idx = Math.round(((mx - pad.l) / iw) * (n - 1));
```
**关键在换算**：鼠标位置是屏幕像素，但 `viewBox` 让 SVG 可能被缩放。所以要用 `box.width`（实际显示宽度）和 `w`（viewBox 宽度）的**比例**换算回内部坐标。

如果直接 `e.clientX - box.left` 当坐标，窗口一缩放就全错位了。

```js
overlay = svgNode('rect', { ..., fill: 'transparent', style: 'cursor:crosshair' }, svg);
```
`fill: 'transparent'` 的矩形**负责捕获鼠标事件**——因为 `fill:none` 的元素在 SVG 里**不接收事件**（这是 SVG 的规定）。这个坑很多人在写图表时踩过。

### 12.7 `barChart` 与 `hBarChart`（174–233）

柱状图处理了**负值**：
```js
let lo = Math.min(0, ...values), hi = Math.max(0, ...values);
const y = v >= 0 ? Y(v) : Y(0);
const bh = Math.abs(Y(v) - Y(0));
```
从上往下画时，负值柱的起点是 0 轴而不是数据值——必须单独算。

```js
const r = svgNode('rect', { x, y, width: bw, height: Math.max(1, bh), rx: Math.min(3, bw / 2) }, svg);
```
`height: Math.max(1, bh)`：值为 0 时柱高为 0 就看不见了，留 1px 让"有一个点"这件事可见。

`rx: Math.min(3, bw / 2)`：圆角不能超过宽度的一半，否则形状会变形。

### 12.8 `heatmap`：40×40 = 1600 个矩形（236–268）

```js
const color = (v) => {
  const a = Math.min(1, Math.abs(v));
  return v >= 0 ? `rgba(214,69,65,${0.08 + a * 0.85})` : `rgba(47,109,246,${0.08 + a * 0.85})`;
};
```
- 正相关红色、负相关蓝色，**透明度表示强度**
- `0.08 + a*0.85`：`0.08` 保证最弱的格子也有一点点颜色（不然白底上看不出格子边界）

`const cell = (size - padL - 8) / n`：格子边长随 n 自适应。

1600 个 `<rect>` 在浏览器里性能没问题；如果画 300×300 就该换成 `<canvas>` 了。

### 12.9 `api`：统一处理令牌与错误（310–325）

```js
async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  const ct = res.headers.get('content-type') || '';
  const payload = ct.includes('json') ? await res.json() : await res.blob();
  if (!res.ok) {
    const err = new Error(msg + (detail ? '：' + detail : ''));
    err.status = res.status;
    throw err;
  }
```
- **自动带令牌**：所有请求不用重复写 Authorization
- **根据 content-type 决定解析方式**：JSON 走 `json()`，CSV 走 `blob()`（导出的响应是二进制流）
- 错误对象上挂 `status`：调用方能区分 401（登出）和 403（权限不足）

`Object.assign({}, opts, { headers })`：**headers 必须放最后**，否则 `opts` 里原有的 headers 会把它覆盖掉。

### 12.10 视图懒渲染（366–383）

```js
function switchView(name) {
  CUR_VIEW = name;
  if (QUOTE_TIMER) { clearInterval(QUOTE_TIMER); QUOTE_TIMER = null; }
  ...
  CHARTS = [];
  if (name === 'overview') renderOverview();
```
**切走时必须清定时器**：否则在"模型"页时，行情定时器还在后台每 60 秒请求一次，白烧流量。

`CHARTS = []` 也要清：旧页面的重绘函数还指向已经不存在的 DOM，resize 时调用会抛错。

### 12.11 防竞态：`QUOTE_REQUEST`（385–408）

```js
const request = ++QUOTE_REQUEST;
const q = await api('/api/live/quote?code=' + code);
if (request !== QUOTE_REQUEST || CUR_VIEW !== view || $('#stockSelect').value !== code) return;
```
场景：用户快速从"茅台"切到"平安"，两个请求同时在飞。如果茅台的响应后到，就会**把平安的数据画成茅台的标题**。

`++QUOTE_REQUEST` 每次都产生新号；**发出时记下自己的号，回来时比对最新号**，不是最新的就丢弃。这叫"用序号丢弃过期响应"，比取消请求简单得多。

### 12.12 渲染函数的结构（411–730）

每个 `renderXxx` 都是同一个套路：

```js
function renderStock() {
  CHARTS = [];
  if (!CUR_SERIES) loadSeries(); else drawStock();
}
```

**KPI 用数组 + map 批量生成**（496–505）：
```js
[
  ['最新收盘', fmtNum(...), s.dates[...], /* cls */],
  ...
].map(([label, value, hint, cls]) => `<div class="kpi">...`).join('');
```
比写 8 遍相同 HTML 强得多——改样式只改一处。

**表格用 `innerHTML` 拼字符串**：数据量小（12 行、30 行），比 createElement 快且短。但**必须 `esc()`**。

### 12.13 实时采集页（733–881）

**定时器安全（748–753）**
```js
if (!LIVE_TIMER) {
  LIVE_TIMER = setInterval(() => {
    if (CUR_VIEW !== 'live') { clearInterval(LIVE_TIMER); LIVE_TIMER = null; return; }
    pollLive();
  }, 1200);
}
```
每次轮询**先检查还在不在这个页面**，不在就自己关掉。这叫"自清理定时器"。

**每轮重建 CHARTS（839）**
```js
CHARTS = [];  // 每轮重建，避免轮询把回调堆成几百个
```
如果不加这句，每 1.2 秒 `lineChart` 就往 `CHARTS` 里 push 一个 `draw`，跑 10 分钟就是 500 个——下次 resize 会同时画 500 次，浏览器直接卡死。**这是真实踩过的坑**。

**按钮禁用逻辑（808–812）**
```js
stopBtn.disabled = !(ROLE === 'admin' && (st.running || st.cancelling));
```
三个条件同时满足才可点：是 admin、正在跑、且还没在停止中。

### 12.14 权限在界面上的体现

| 位置 | 逻辑 | 目的 |
|---|---|---|
| 开始采集按钮 | `btn.disabled = ROLE !== 'admin'` | 前端不给点 |
| 停止按钮 | 同上 + 运行中 | 避免误点 |
| 客户表"解密"列 | `ROLE === 'admin' ? '<th>...' : ''` | 列都不渲染 |
| 越权测试按钮 | 任何角色都能点 | **故意让它失败**，演示 403 |

**前端隐藏不是安全措施**——真正的拦截在服务端 `_auth`。前端只是"不让人误点"，同时演示"最小权限原则"。

### 12.15 `bind`：为什么不用 `onclick`（900–932）

```js
$('#crawlStart').addEventListener('click', startCrawl);
```
因为 **CSP 里写了 `script-src 'self'`**，页面内的 `onclick="..."` 属性被视为内联脚本，会被浏览器拦掉。所以必须用 `addEventListener` 在外部 JS 里绑定。

**`bind()` 在最后调用，而不是在渲染函数里**：渲染会执行很多次（切页面、resize），如果在里面 `addEventListener`，同一个按钮会绑上几十个监听器，点一次触发几十次。**绑定只做一次**是基本原则。

**resize 防抖（927–931）**
```js
let timer = null;
window.addEventListener('resize', () => {
  clearTimeout(timer);
  timer = setTimeout(() => { CHARTS.forEach((f) => { try { f(); } catch (e) {} }); }, 180);
});
```
拖动窗口会触发几十次 resize 事件，每次都重画 4 张图会卡。`setTimeout` 180ms 内的连续触发只保留最后一次——**防抖（debounce）**。

`try/catch` 包住每个重绘：某张图数据为空时不该让其他图也不画。

### 12.16 `index.html`（317 行）与 `style.css`（278 行）

**index.html 的结构**
```
<div id="loginWrap"> 登录遮罩（三个快捷填充按钮）
<div class="topbar"> 品牌 + 区间 + 角色徽章 + 退出
<div id="tabs"> 7 个 data-view 按钮
<section class="view" id="view-overview"> ... 7 个 section
<div id="tooltip"> 全局悬浮提示
<script src="/app.js" defer>
```

**用 `data-view` 而不是 `id` 做路由**：按钮和 section 通过 `data-view` ↔ `id="view-xxx"` 的命名约定关联，新增页面只要加一个按钮 + 一个 section。

**`style.css` 的要点**
- CSS 变量集中管理颜色：`--ink: #17223b; --blue: #2f6df6;`
- `.view { display: none }` + `.view.active { display: block }`：切页只改 class
- `.kpi` 用 `grid` 布局，`repeat(auto-fill, minmax(160px, 1fr))` 自适应列数
- `.logrow` 用 `grid-template-columns: 52px 74px 1fr auto` 保证四列对齐

### 12.17 新手坑

1. **SVG 用 `createElement`** → 元素不显示
2. **`fill: none` 的元素收不到鼠标事件** → 用 `fill: transparent`
3. **插入服务器字符串不转义** → XSS
4. **切页不清定时器** → 后台一直请求
5. **渲染函数里绑定事件** → 监听器越积越多
6. **resize 不防抖** → 拖动窗口卡成幻灯片
7. **轮询重画不重置 CHARTS** → 内存和 CPU 双爆
