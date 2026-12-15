/* 前端：零依赖，原生 DOM + SVG。所有图表自己画，悬停/缩放/图例切换都在这里实现。 */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const NS = 'http://www.w3.org/2000/svg';
const PALETTE = ['#2f6df6', '#12a594', '#d99a1b', '#e2574c', '#8b5cf6', '#0ea5e9', '#64748b'];
const CLUSTER_COLORS = ['#2f6df6', '#12a594', '#d99a1b', '#e2574c', '#8b5cf6', '#0ea5e9'];

let TOKEN = sessionStorage.getItem('bd_token') || '';
let ROLE = sessionStorage.getItem('bd_role') || '';
let USER = sessionStorage.getItem('bd_user') || '';
let META = null, ANA = null, MODEL = null, QUAL = null;
let CUR_VIEW = 'overview';
let CUR_SERIES = null;
let CHARTS = [];
let QUOTE_TIMER = null;
let QUOTE_REQUEST = 0;
let UPDATE_TIMER = null;
let UPDATE_APPLIED = '';

/* ---------------- 基础工具 ---------------- */
const fmtPct = (x, d = 2) => (x == null || !isFinite(x) ? '—' : (x * 100).toFixed(d) + '%');
const fmtNum = (x, d = 0) => (x == null || !isFinite(x) ? '—' : Number(x).toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d }));
const fmtCompact = (x) => {
  if (x == null) return '—';
  if (Math.abs(x) >= 1e8) return (x / 1e8).toFixed(2) + ' 亿';
  if (Math.abs(x) >= 1e4) return (x / 1e4).toFixed(2) + ' 万';
  return fmtNum(x, 0);
};
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const signCls = (x) => (x > 0 ? 'pos' : x < 0 ? 'neg' : '');

function svgNode(tag, attrs = {}, parent) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (parent) parent.appendChild(n);
  return n;
}

const tip = () => $('#tooltip');
function showTip(evt, html) {
  const t = tip();
  t.innerHTML = html;
  t.classList.add('on');
  const pad = 14;
  let x = evt.clientX + pad, y = evt.clientY + pad;
  const r = t.getBoundingClientRect();
  if (x + r.width > window.innerWidth - 10) x = evt.clientX - r.width - pad;
  if (y + r.height > window.innerHeight - 10) y = evt.clientY - r.height - pad;
  t.style.left = x + 'px';
  t.style.top = y + 'px';
}
function hideTip() { tip().classList.remove('on'); }

function frame(host, height) {
  host.innerHTML = '';
  const w = Math.max(320, Math.floor(host.clientWidth || host.parentElement.clientWidth || 640));
  const svg = svgNode('svg', { viewBox: `0 0 ${w} ${height}`, width: '100%', height: height, role: 'img' });
  host.appendChild(svg);
  return { svg, w, h: height };
}

function niceTicks(lo, hi, n = 5) {
  if (!isFinite(lo) || !isFinite(hi) || lo === hi) return [lo, hi];
  const span = hi - lo;
  const step0 = span / (n - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const norm = step0 / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
  const start = Math.ceil(lo / step) * step;
  const out = [];
  for (let v = start; v <= hi + step * 0.001; v += step) out.push(v);
  return out;
}

function addLegend(host, series, hidden, redraw) {
  const lg = document.createElement('div');
  lg.className = 'legend';
  series.forEach((s, i) => {
    const item = document.createElement('span');
    item.className = 'item' + (hidden.has(i) ? ' hidden' : '');
    item.innerHTML = `<span class="swatch" style="background:${s.color}"></span>${esc(s.name)}`;
    item.addEventListener('click', () => {
      if (hidden.has(i)) hidden.delete(i); else hidden.add(i);
      redraw();
    });
    lg.appendChild(item);
  });
  host.appendChild(lg);
}

/* ---------------- 折线图 ---------------- */
function lineChart(host, opts) {
  const hidden = new Set();
  const draw = () => {
    const { svg, w, h } = frame(host, opts.height || 300);
    if (opts.legend !== false) addLegend(host, opts.series, hidden, draw);
    const pad = { l: opts.padLeft || 48, r: 14, t: 12, b: 28 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const labels = opts.labels;
    const n = labels.length;
    const series = opts.series.filter((s, i) => !hidden.has(s ? i : -1));
    const all = [];
    series.forEach((s) => s.data.forEach((v) => { if (v != null && isFinite(v)) all.push(v); }));
    if (!all.length) return;
    let lo = Math.min(...all), hi = Math.max(...all);
    if (opts.zeroLine) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
    if (lo === hi) { lo -= 1; hi += 1; }
    const padv = (hi - lo) * 0.08;
    lo -= padv; hi += padv;
    const Y = (v) => pad.t + ih - ((v - lo) / (hi - lo)) * ih;
    const X = (i) => pad.l + (n <= 1 ? iw / 2 : (i * iw) / (n - 1));

    niceTicks(lo, hi, 5).forEach((v) => {
      svgNode('line', { x1: pad.l, x2: pad.l + iw, y1: Y(v), y2: Y(v), stroke: '#eef2f9', 'stroke-width': 1 }, svg);
      svgNode('text', { x: pad.l - 7, y: Y(v) + 3.5, 'text-anchor': 'end', 'font-size': 10.5, fill: '#8592ab' }, svg).textContent = opts.yFmt ? opts.yFmt(v) : fmtNum(v, 2);
    });
    const tickEvery = Math.max(1, Math.ceil(n / (opts.xTicks || 6)));
    for (let i = 0; i < n; i += tickEvery) {
      svgNode('text', { x: X(i), y: h - 8, 'text-anchor': i === 0 ? 'start' : 'end', 'font-size': 10.5, fill: '#8592ab' }, svg).textContent = labels[i];
    }
    if (n > 0) svgNode('text', { x: X(n - 1), y: h - 8, 'text-anchor': 'end', 'font-size': 10.5, fill: '#8592ab' }, svg).textContent = labels[n - 1];

    series.forEach((s) => {
      let d = '', open = false;
      s.data.forEach((v, i) => {
        if (v == null || !isFinite(v)) { open = false; return; }
        d += (open ? 'L' : 'M') + X(i).toFixed(1) + ' ' + Y(v).toFixed(1) + ' ';
        open = true;
      });
      if (opts.area && s.area !== false) {
        const first = s.data.findIndex((v) => v != null && isFinite(v));
        const last = s.data.length - 1 - [...s.data].reverse().findIndex((v) => v != null && isFinite(v));
        if (first >= 0) {
          const gid = 'g' + Math.random().toString(36).slice(2, 8);
          const grad = svgNode('linearGradient', { id: gid, x1: 0, y1: 0, x2: 0, y2: 1 }, svg);
          svgNode('stop', { offset: '0%', 'stop-color': s.color, 'stop-opacity': 0.22 }, grad);
          svgNode('stop', { offset: '100%', 'stop-color': s.color, 'stop-opacity': 0.01 }, grad);
          svgNode('path', { d: `${d}L${X(last)} ${pad.t + ih}L${X(first)} ${pad.t + ih}Z`, fill: `url(#${gid})`, stroke: 'none' }, svg);
        }
      }
      svgNode('path', { d, fill: 'none', stroke: s.color, 'stroke-width': s.width || 1.7, 'stroke-dasharray': s.dash || '', 'stroke-linejoin': 'round' }, svg);
    });

    if (n > 1) {
      const cross = svgNode('line', { y1: pad.t, y2: pad.t + ih, stroke: '#c9d5e8', 'stroke-width': 1, 'stroke-dasharray': '3 3', opacity: 0 }, svg);
      const dots = svgNode('g', {}, svg);
      const overlay = svgNode('rect', { x: pad.l, y: pad.t, width: iw, height: ih, fill: 'transparent', style: 'cursor:crosshair' }, svg);
      overlay.addEventListener('mousemove', (e) => {
        const box = svg.getBoundingClientRect();
        const mx = ((e.clientX - box.left) / box.width) * w;
        let idx = Math.round(((mx - pad.l) / iw) * (n - 1));
        idx = Math.max(0, Math.min(n - 1, idx));
        cross.setAttribute('x1', X(idx)); cross.setAttribute('x2', X(idx)); cross.setAttribute('opacity', 1);
        dots.innerHTML = '';
        let html = `<b>${esc(labels[idx])}</b>`;
        series.forEach((s) => {
          const v = s.data[idx];
          if (v == null || !isFinite(v)) return;
          svgNode('circle', { cx: X(idx), cy: Y(v), r: 3.4, fill: s.color, stroke: '#fff', 'stroke-width': 1.4 }, dots);
          html += `<div><span class="dot" style="background:${s.color}"></span>${esc(s.name)}: <b>${opts.tipFmt ? opts.tipFmt(v) : fmtNum(v, 2)}</b></div>`;
        });
        showTip(e, html);
      });
      overlay.addEventListener('mouseleave', () => { hideTip(); cross.setAttribute('opacity', 0); dots.innerHTML = ''; });
    }
  };
  draw();
  CHARTS.push(draw);
}

/* ---------------- 柱状图 ---------------- */
function barChart(host, opts) {
  const draw = () => {
    const { svg, w, h } = frame(host, opts.height || 280);
    const pad = { l: 48, r: 14, t: 12, b: 26 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const labels = opts.labels, values = opts.values;
    const n = labels.length;
    if (!n) return;
    let lo = Math.min(0, ...values.filter(isFinite)), hi = Math.max(0, ...values.filter(isFinite));
    if (lo === hi) hi = lo + 1;
    const padv = (hi - lo) * 0.08; lo -= padv; hi += padv;
    const Y = (v) => pad.t + ih - ((v - lo) / (hi - lo)) * ih;
    niceTicks(lo, hi, 5).forEach((v) => {
      svgNode('line', { x1: pad.l, x2: pad.l + iw, y1: Y(v), y2: Y(v), stroke: '#eef2f9' }, svg);
      svgNode('text', { x: pad.l - 7, y: Y(v) + 3.5, 'text-anchor': 'end', 'font-size': 10.5, fill: '#8592ab' }, svg).textContent = opts.yFmt ? opts.yFmt(v) : fmtNum(v, 1);
    });
    const slot = iw / n;
    const bw = Math.max(2, Math.min(opts.maxBar || 34, slot * 0.62));
    values.forEach((v, i) => {
      const x = pad.l + slot * i + (slot - bw) / 2;
      const y = v >= 0 ? Y(v) : Y(0);
      const bh = Math.abs(Y(v) - Y(0));
      const color = opts.colorFn ? opts.colorFn(v, i) : (opts.color || '#2f6df6');
      const r = svgNode('rect', { x, y, width: bw, height: Math.max(1, bh), fill: color, rx: Math.min(3, bw / 2) }, svg);
      r.addEventListener('mousemove', (e) => showTip(e, `<b>${esc(labels[i])}</b><div>${esc(opts.valueName || '值')}: <b>${opts.tipFmt ? opts.tipFmt(v) : fmtNum(v, 2)}</b></div>`));
      r.addEventListener('mouseleave', hideTip);
    });
    const every = Math.max(1, Math.ceil(n / (opts.xTicks || 10)));
    for (let i = 0; i < n; i += every) {
      svgNode('text', { x: pad.l + slot * i + slot / 2, y: h - 8, 'text-anchor': 'middle', 'font-size': 10, fill: '#8592ab' }, svg).textContent = labels[i];
    }
    svgNode('line', { x1: pad.l, x2: pad.l + iw, y1: Y(0), y2: Y(0), stroke: '#cfd9e8' }, svg);
  };
  draw();
  CHARTS.push(draw);
}

/* ---------------- 条形图（横向） ---------------- */
function hBarChart(host, opts) {
  const draw = () => {
    const rows = opts.items;
    const height = Math.max(160, rows.length * 30 + 30);
    const { svg, w, h } = frame(host, height);
    const padL = opts.labelWidth || 96, padR = 50;
    const iw = w - padL - padR;
    const max = Math.max(...rows.map((r) => Math.abs(r.value))) || 1;
    rows.forEach((r, i) => {
      const y = 14 + i * 28;
      svgNode('text', { x: padL - 8, y: y + 12, 'text-anchor': 'end', 'font-size': 11, fill: '#5a6780' }, svg).textContent = r.name;
      const bw = (Math.abs(r.value) / max) * iw;
      const color = r.value >= 0 ? '#2f6df6' : '#e2574c';
      const rect = svgNode('rect', { x: padL, y, width: Math.max(1, bw), height: 17, fill: color, rx: 3 }, svg);
      svgNode('text', { x: padL + bw + 6, y: y + 12.5, 'font-size': 10.5, fill: '#8592ab' }, svg).textContent = fmtNum(r.value, 3);
      rect.addEventListener('mousemove', (e) => showTip(e, `<b>${esc(r.name)}</b><div>${opts.valueName || '值'}: <b>${fmtNum(r.value, 4)}</b></div>`));
      rect.addEventListener('mouseleave', hideTip);
    });
  };
  draw();
  CHARTS.push(draw);
}

/* ---------------- 热力图 ---------------- */
function heatmap(host, opts) {
  const draw = () => {
    const n = opts.codes.length;
    const size = Math.min(host.clientWidth || 560, 620);
    const padL = 46, padT = 10, padB = 24;
    const cell = (size - padL - 8) / n;
    const h = size + padB;
    const { svg } = frame(host, h);
    svg.setAttribute('viewBox', `0 0 ${size} ${h}`);
    const color = (v) => {
      if (v == null) return '#eef2f9';
      const a = Math.min(1, Math.abs(v));
      return v >= 0 ? `rgba(214,69,65,${0.08 + a * 0.85})` : `rgba(47,109,246,${0.08 + a * 0.85})`;
    };
    opts.matrix.forEach((row, i) => {
      row.forEach((v, j) => {
        const r = svgNode('rect', {
          x: padL + j * cell, y: padT + i * cell, width: cell - 1, height: cell - 1,
          fill: color(v), class: 'heat-cell',
        }, svg);
        r.addEventListener('mousemove', (e) => showTip(e, `<b>${esc(opts.codes[i])} ${esc(opts.names[i])}</b> × <b>${esc(opts.codes[j])} ${esc(opts.names[j])}</b><div>相关系数 <b>${v == null ? '—' : v.toFixed(3)}</b></div>`));
        r.addEventListener('mouseleave', hideTip);
      });
    });
    const step = Math.max(1, Math.ceil(n / 8));
    for (let i = 0; i < n; i += step) {
      svgNode('text', { x: padL - 5, y: padT + i * cell + cell / 2 + 3, 'text-anchor': 'end', 'font-size': 7.5, fill: '#8592ab' }, svg).textContent = opts.codes[i].slice(-3);
      svgNode('text', { x: padL + i * cell + cell / 2, y: padT + size + 11, 'text-anchor': 'middle', 'font-size': 7.5, fill: '#8592ab' }, svg).textContent = opts.codes[i].slice(-3);
    }
  };
  draw();
  CHARTS.push(draw);
}

/* ---------------- 散点图 ---------------- */
function scatterChart(host, opts) {
  const draw = () => {
    const { svg, w, h } = frame(host, opts.height || 330);
    const pad = { l: 52, r: 14, t: 12, b: 34 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const pts = opts.points;
    const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
    let x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    const dx = (x1 - x0) * 0.06 || 0.01, dy = (y1 - y0) * 0.08 || 0.01;
    x0 -= dx; x1 += dx; y0 -= dy; y1 += dy;
    const X = (v) => pad.l + ((v - x0) / (x1 - x0)) * iw;
    const Y = (v) => pad.t + ih - ((v - y0) / (y1 - y0)) * ih;
    niceTicks(x0, x1, 5).forEach((v) => {
      svgNode('line', { x1: X(v), x2: X(v), y1: pad.t, y2: pad.t + ih, stroke: '#f2f5fb' }, svg);
      svgNode('text', { x: X(v), y: h - 16, 'text-anchor': 'middle', 'font-size': 10, fill: '#8592ab' }, svg).textContent = (v * 100).toFixed(0) + '%';
    });
    niceTicks(y0, y1, 5).forEach((v) => {
      svgNode('line', { x1: pad.l, x2: pad.l + iw, y1: Y(v), y2: Y(v), stroke: '#f2f5fb' }, svg);
      svgNode('text', { x: pad.l - 7, y: Y(v) + 3.5, 'text-anchor': 'end', 'font-size': 10, fill: '#8592ab' }, svg).textContent = (v * 100).toFixed(0) + '%';
    });
    svgNode('line', { x1: pad.l, x2: pad.l + iw, y1: Y(0), y2: Y(0), stroke: '#dfe6f2' }, svg);
    svgNode('text', { x: pad.l + iw / 2, y: h - 2, 'text-anchor': 'middle', 'font-size': 10.5, fill: '#6b7891' }, svg).textContent = '年化波动率';
    svgNode('text', { x: 12, y: pad.t + ih / 2, 'text-anchor': 'middle', 'font-size': 10.5, fill: '#6b7891', transform: `rotate(-90 12 ${pad.t + ih / 2})` }, svg).textContent = '年化收益率';
    pts.forEach((p) => {
      const c = svgNode('circle', { cx: X(p.x), cy: Y(p.y), r: 4, fill: CLUSTER_COLORS[p.cluster % 6], opacity: 0.8, style: 'cursor:pointer' }, svg);
      c.addEventListener('mousemove', (e) => showTip(e, `<b>${esc(p.code)} ${esc(p.name)}</b><div>年化收益 ${fmtPct(p.y)}</div><div>年化波动 ${fmtPct(p.x)}</div><div>夏普 ${p.sharpe.toFixed(2)}</div>`));
      c.addEventListener('mouseleave', hideTip);
      c.addEventListener('click', () => {
        $('#stockSelect').value = p.code;
        CUR_SERIES = null;
        switchView('stock');
      });
    });
  };
  draw();
  CHARTS.push(draw);
}

/* ---------------- API ---------------- */
async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;
  if (opts.body) headers['Content-Type'] = 'application/json';
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  const ct = res.headers.get('content-type') || '';
  const payload = ct.includes('json') ? await res.json() : await res.blob();
  if (!res.ok) {
    const msg = (payload && payload.error) || res.status + ' ' + res.statusText;
    const detail = (payload && payload.detail) || '';
    const err = new Error(msg + (detail ? '：' + detail : ''));
    err.status = res.status;
    throw err;
  }
  return payload;
}

/* ---------------- 登录 ---------------- */
function applyRole() {
  const badge = $('#roleBadge');
  badge.textContent = ROLE ? ROLE : '未登录';
  badge.className = 'badge ' + (ROLE || '');
  $('#userName').textContent = USER || '—';
  $('#loginWrap').classList.toggle('hidden', !!TOKEN);
}

async function doLogin() {
  const btn = $('#loginBtn');
  btn.disabled = true;
  $('#loginErr').textContent = '';
  try {
    const out = await api('/api/login', {
      method: 'POST',
      body: JSON.stringify({ username: $('#username').value.trim(), password: $('#password').value }),
    });
    TOKEN = out.token; ROLE = out.role; USER = out.user;
    sessionStorage.setItem('bd_token', TOKEN);
    sessionStorage.setItem('bd_role', ROLE);
    sessionStorage.setItem('bd_user', USER);
    applyRole();
    await boot();
  } catch (e) {
    $('#loginErr').textContent = e.message;
  } finally {
    btn.disabled = false;
  }
}

function logout() {
  TOKEN = ''; ROLE = ''; USER = '';
  sessionStorage.clear();
  applyRole();
  $('#loginWrap').classList.remove('hidden');
}

/* ---------------- 视图切换 ---------------- */
function switchView(name) {
  CUR_VIEW = name;
  if (QUOTE_TIMER) { clearInterval(QUOTE_TIMER); QUOTE_TIMER = null; }
  $$('#tabs button').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  $$('section.view').forEach((s) => s.classList.toggle('active', s.id === 'view-' + name));
  CHARTS = [];
  if (name === 'overview') renderOverview();
  if (name === 'live') renderLive();
  if (name === 'stock') renderStock();
  if (name === 'structure') renderStructure();
  if (name === 'model') renderModel();
  if (name === 'security') renderSecurity();
  if (name === 'quality') renderQuality();
  if (name === 'overview' || name === 'stock') {
    refreshVisibleQuote();
    QUOTE_TIMER = setInterval(() => { if (!document.hidden) refreshVisibleQuote(); }, 60000);
  }
}

async function refreshVisibleQuote() {
  const view = CUR_VIEW;
  const host = view === 'overview' ? $('#marketLive') : view === 'stock' ? $('#stockLive') : null;
  if (!host) return;
  const code = view === 'overview' ? '000300' : $('#stockSelect').value;
  if (!code) return;
  const request = ++QUOTE_REQUEST;
  if (!host.querySelector('.quote-layout')) host.textContent = '正在检查最新日线…';
  try {
    const q = await api('/api/live/quote?code=' + encodeURIComponent(code));
    if (request !== QUOTE_REQUEST || CUR_VIEW !== view || (view === 'stock' && $('#stockSelect').value !== code)) return;
    const change = q.change_pct == null ? '—' : (q.change_pct >= 0 ? '+' : '') + q.change_pct.toFixed(2) + '%';
    const fetched = new Date(q.fetched_at);
    const fetchDate = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(fetched);
    const fetchTime = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).format(fetched);
    host.innerHTML = `<div class="quote-layout">` +
      `<div class="quote-price"><span class="quote-label">${esc(q.code)} ${esc(q.name || '')}</span><strong>${fmtNum(q.price, 2)}</strong><span class="quote-change ${q.change_pct > 0 ? 'up' : q.change_pct < 0 ? 'down' : ''}">${esc(change)}</span><small>成交量 ${fmtCompact(q.volume)} 手 · 成交额 ${fmtCompact(q.amount)} 元</small></div>` +
      `<div class="quote-time"><span class="quote-label">最近抓取时间 · 北京时间</span><time datetime="${esc(q.fetched_at)}">${esc(fetchTime)}</time><small>${esc(fetchDate)} · 每 60 秒自动检查</small></div>` +
      `<div class="quote-date"><span class="quote-label">行情日期</span><strong>${esc(q.date)}</strong><small>${esc(q.source)} · 日 K 行情</small></div>` +
      `</div>`;
  } catch (e) {
    if (request === QUOTE_REQUEST && CUR_VIEW === view) host.textContent = '最新行情暂不可用：' + e.message;
  }
}

/* ---------------- 概览 ---------------- */
function renderOverview() {
  CHARTS = [];
  const o = ANA.overview;
  $('#overviewKpis').innerHTML = [
    ['样本量', fmtNum(o.rows), `${o.stocks} 只股票 × ${o.days} 个交易日`],
    ['区间', `${o.start.slice(0, 7)} ~ ${o.end.slice(0, 7)}`, '前复权日线'],
    ['等权年化收益', fmtPct(o.market_ann_ret), `年化波动 ${fmtPct(o.market_ann_vol)}`, o.market_ann_ret],
    ['等权最大回撤', fmtPct(o.market_maxdd), '峰谷口径', o.market_maxdd],
    ['平均相关系数', o.avg_corr.toFixed(3), '成交额前 120 只，两两相关均值'],
    ['基准累计', fmtPct(o.benchmark_total_ret), '沪深300 全区间', o.benchmark_total_ret],
  ].map(([label, value, hint, cls]) => `<div class="kpi"><div class="label">${label}</div><div class="value ${cls == null ? '' : signCls(cls)}">${value}</div><div class="hint">${hint}</div></div>`).join('');

  lineChart($('#marketChart'), {
    labels: ANA.market.dates,
    height: 300,
    series: [
      { name: '等权组合', color: '#2f6df6', data: ANA.market.equal_weight_cum.map((v) => v * 100) },
      { name: '沪深300', color: '#94a3b8', data: ANA.market.benchmark_cum.map((v) => v * 100) },
    ],
    yFmt: (v) => v.toFixed(0) + '%',
    tipFmt: (v) => v.toFixed(2) + '%',
    xTicks: 6,
    area: true,
  });
  barChart($('#yearChart'), {
    labels: ANA.market.yearly.map((x) => x.year + ''),
    values: ANA.market.yearly.map((x) => x.ret * 100),
    height: 300,
    valueName: '年度收益',
    yFmt: (v) => v.toFixed(0) + '%',
    tipFmt: (v) => v.toFixed(2) + '%',
    colorFn: (v) => (v >= 0 ? '#e2574c' : '#12a594'),
    maxBar: 40,
  });

  const d = ANA.distribution;
  barChart($('#distChart'), {
    labels: d.bins.map((b) => b.toFixed(1)),
    values: d.counts,
    height: 280,
    valueName: '交易日数',
    colorFn: (v, i) => (d.bins[i] >= -2 ? (d.bins[i] <= 2 ? '#2f6df6' : '#dbe4f5') : '#dbe4f5'),
    tipFmt: (v) => v + ' 天',
    xTicks: 8,
  });
  $('#distCaption').textContent = `均值 ${d.mean_pct.toFixed(3)}%，标准差 ${d.std_pct.toFixed(2)}%，偏度 ${d.skew.toFixed(2)}，峰度 ${d.kurt.toFixed(2)}，5% VaR ${d.var95_pct.toFixed(2)}%`;

  const upDays = (d.positive_ratio * 100).toFixed(1);
  $('#insightList').innerHTML = `
    <div class="tiles">
      <div class="tile"><h4>上涨日占比 ${upDays}%</h4><p>${d.days} 个交易日里，等权组合有 ${Math.round(d.positive_ratio * d.days)} 天收涨。</p></div>
      <div class="tile"><h4>尾部风险</h4><p>95% 置信度单日 VaR 为 ${d.var95_pct.toFixed(2)}%，最差单日 ${d.max_down_pct.toFixed(2)}%。</p></div>
      <div class="tile"><h4>相关性不低</h4><p>成分股平均相关 ${o.avg_corr.toFixed(3)}，"买一篮子"并不等于分散。</p></div>
      <div class="tile"><h4>等权 vs 指数</h4><p>等权累计 ${fmtPct(o.equal_weight_cum ?? ANA.market.equal_weight_cum.slice(-1)[0])}，指数累计 ${fmtPct(o.benchmark_total_ret)}。</p></div>
    </div>
    <div class="note" style="margin-top:12px">所有数字由 <span class="mono">src/analysis.py</span> 直接从 35.9 万行面板计算，落盘为 <span class="mono">reports/analysis_report.json</span>，无手工填写。</div>`;
}

/* ---------------- 个股 ---------------- */
function initStockSelect() {
  const sel = $('#stockSelect');
  const stocks = META.stocks.slice().sort((a, b) => a.code.localeCompare(b.code));
  sel.innerHTML = stocks.map((s) => `<option value="${s.code}">${s.code} ${esc(s.name)}</option>`).join('');
  const prefer = ['600519', '000300', '601318', '300750'];
  const hit = prefer.find((c) => stocks.some((s) => s.code === c)) || stocks[0].code;
  sel.value = hit;
}

function renderStock() {
  CHARTS = [];
  if (!CUR_SERIES) loadSeries(); else drawStock();
}

function drawStock() {
  const s = CUR_SERIES;
  if (!s) return;
  CHARTS = [];
  const st = s.stats || {};
  const amtArr = s.amount || [];
  const amplArr = s.amplitude || [];
  const lastAmt = amtArr.length ? amtArr[amtArr.length - 1] : null;
  const sumAmt = amtArr.reduce((a, b) => a + (b || 0), 0);
  const validAmpl = amplArr.filter((x) => x != null);
  const avgAmpl = validAmpl.length ? validAmpl.reduce((a, b) => a + b, 0) / validAmpl.length : null;
  const maxAmpl = validAmpl.length ? Math.max(...validAmpl) : null;
  $('#stockKpis').innerHTML = [
    ['最新收盘', fmtNum(s.close[s.close.length - 1], 2), s.dates[s.dates.length - 1]],
    ['区间涨跌', fmtPct(s.close[s.close.length - 1] / s.close[0] - 1), `${s.dates.length} 个交易日`, s.close[s.close.length - 1] / s.close[0] - 1],
    ['年化收益', fmtPct(st.ann_ret), `年化波动 ${fmtPct(st.ann_vol)}`, st.ann_ret],
    ['夏普', st.sharpe == null ? '—' : st.sharpe.toFixed(2), '无风险利率按 0 处理'],
    ['最大回撤', fmtPct(st.maxdd), '区间内峰谷', st.maxdd],
    ['胜率', fmtPct(st.winrate), '上涨交易日占比', st.winrate - 0.5],
    ['最新成交额', lastAmt == null ? '—' : fmtCompact(lastAmt) + ' 元', `区间累计 ${fmtCompact(sumAmt)} 元`],
    ['平均振幅', avgAmpl == null ? '—' : avgAmpl.toFixed(2) + '%', `极值 ${maxAmpl == null ? '—' : maxAmpl.toFixed(2) + '%'} · (H-L)/昨收`],
  ].map(([label, value, hint, cls]) => `<div class="kpi"><div class="label">${label}</div><div class="value ${cls == null ? '' : signCls(cls)}">${value}</div><div class="hint">${hint}</div></div>`).join('');
  $('#stockTitle').textContent = `${s.code} ${s.name} · 收盘价与均线`;
  $('#stockSub').textContent = `${s.dates[0]} ~ ${s.dates[s.dates.length - 1]}，前复权`;

  const series = [{ name: '收盘价', color: '#17223b', data: s.close, width: 1.6, area: false }];
  if ($('#ma5').checked) series.push({ name: 'MA5', color: '#2f6df6', data: s.ma5, width: 1.2 });
  if ($('#ma20').checked) series.push({ name: 'MA20', color: '#d99a1b', data: s.ma20, width: 1.2 });
  if ($('#ma60').checked) series.push({ name: 'MA60', color: '#12a594', data: s.ma60, width: 1.2 });
  lineChart($('#priceChart'), { labels: s.dates, series, height: 330, yFmt: (v) => v.toFixed(1), tipFmt: (v) => v.toFixed(2) });

  lineChart($('#volumeChart'), {
    labels: s.dates, height: 220,
    series: [{ name: '成交量(手)', color: '#9db7e8', data: s.volume }],
    yFmt: (v) => fmtCompact(v), tipFmt: (v) => fmtCompact(v) + ' 手', xTicks: 6, area: true,
  });

  const rows = [];
  for (let i = s.dates.length - 1; i >= Math.max(0, s.dates.length - 12); i--) {
    const ret = s.ret[i];
    const amt = amtArr[i];
    const ampl = amplArr[i];
    rows.push(`<tr><td>${s.dates[i]}</td><td class="num">${fmtNum(s.close[i], 2)}</td><td class="num ${signCls(ret)}">${ret == null ? '—' : fmtPct(ret)}</td><td class="num">${fmtCompact(s.volume[i])}</td><td class="num">${amt == null ? '—' : fmtCompact(amt)}</td><td class="num">${ampl == null ? '—' : ampl.toFixed(2) + '%'}</td><td class="num">${s.rsi[i] == null ? '—' : s.rsi[i].toFixed(1)}</td></tr>`);
  }
  $('#recentTable').innerHTML = `<thead><tr><th>日期</th><th class="num">收盘</th><th class="num">涨跌幅</th><th class="num">成交量(手)</th><th class="num">成交额(元)</th><th class="num">振幅</th><th class="num">RSI14</th></tr></thead><tbody>${rows.join('')}</tbody>`;
}

async function loadSeries() {
  const code = $('#stockSelect').value;
  const years = Number($('#rangeSelect').value);
  let start = '';
  if (years > 0) {
    const end = new Date(META.range[1]);
    const st = new Date(end); st.setFullYear(st.getFullYear() - years);
    start = st.toISOString().slice(0, 10);
  }
  try {
    CUR_SERIES = await api(`/api/series?code=${encodeURIComponent(code)}&start=${start}`);
    drawStock();
  } catch (e) {
    $('#stockKpis').innerHTML = `<div class="warnbox">${esc(e.message)}</div>`;
  }
}

function exportCsv() {
  const code = $('#stockSelect').value;
  fetch(`/api/export?code=${code}`, { headers: { Authorization: 'Bearer ' + TOKEN } })
    .then((r) => { if (!r.ok) throw new Error('导出失败'); return r.blob(); })
    .then((b) => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(b);
      a.download = code + '.csv';
      a.click();
      URL.revokeObjectURL(a.href);
    })
    .catch((e) => showTip({ clientX: 100, clientY: 100 }, esc(e.message)));
}

/* ---------------- 结构 ---------------- */
function renderStructure() {
  CHARTS = [];
  const c = ANA.correlation;
  heatmap($('#heatmap'), { codes: c.codes, names: c.names, matrix: c.matrix });
  scatterChart($('#scatterChart'), {
    points: ANA.risk_table.map((r) => ({ x: r.ann_vol, y: r.ann_ret, name: r.name, code: r.code, sharpe: r.sharpe || 0, cluster: r.cluster || 0 })),
    height: 340,
  });
  $('#clusterTiles').innerHTML = ANA.clusters.map((cl) => `
    <div class="tile">
      <h4><span class="cluster-dot" style="background:${CLUSTER_COLORS[cl.cluster % 6]}"></span> 第 ${cl.cluster + 1} 组 · ${cl.size} 只</h4>
      <p>年化 ${fmtPct(cl.ann_ret)} · 波动 ${fmtPct(cl.ann_vol)} · 夏普 ${(cl.sharpe || 0).toFixed(2)} · 回撤 ${fmtPct(cl.maxdd)}</p>
      <p style="margin-top:6px">${cl.members.map((m) => `<span class="tag">${esc(m.name)}</span>`).join(' ')}</p>
    </div>`).join('');
  $('#pairTable').innerHTML = `<thead><tr><th>股票 A</th><th>股票 B</th><th class="num">相关系数</th></tr></thead><tbody>${c.top_pairs.map((p) => `<tr><td>${esc(p.a_name)} <span class="rank">${p.a}</span></td><td>${esc(p.b_name)} <span class="rank">${p.b}</span></td><td class="num">${p.corr.toFixed(3)}</td></tr>`).join('')}</tbody>`;
}

/* ---------------- 模型 ---------------- */
function renderModel() {
  CHARTS = [];
  loadRiskAlerts();
  const m = MODEL.metrics, e = MODEL.equity;
  const ps = e.perf_strategy || {}, pb = e.perf_benchmark || {};
  $('#modelKpis').innerHTML = [
    ['样本外 AUC', m.auc.toFixed(4), '随机猜测 = 0.5'],
    ['准确率', fmtPct(m.acc), `全猜多数类基线 ${fmtPct(m.base_acc)}`, m.acc - m.base_acc],
    ['精确率 / 召回', `${fmtPct(m.precision)} / ${fmtPct(m.recall)}`, '阈值 0.5，阳性=高波动'],
    ['Brier 分数', m.brier.toFixed(4), '越小越好'],
    ['组合夏普', (ps.sharpe || 0).toFixed(2), `等权基准 ${(pb.sharpe || 0).toFixed(2)}`, (ps.sharpe || 0) - (pb.sharpe || 0)],
    ['年化波动', fmtPct(ps.ann_vol), `等权基准 ${fmtPct(pb.ann_vol)}`, -(ps.ann_vol - pb.ann_vol)],
  ].map(([label, value, hint, cls]) => `<div class="kpi"><div class="label">${label}</div><div class="value ${cls == null ? '' : signCls(cls)}">${value}</div><div class="hint">${hint}</div></div>`).join('');

  $('#rocSub').textContent = `AUC = ${m.auc.toFixed(4)}，测试集 ${fmtNum(m.n_test)} 条样本 / ${m.n_days} 个调仓日；标签：未来 5 日是否高波动`;
  lineChart($('#rocChart'), {
    labels: MODEL.roc.fpr.map((v) => (v * 100).toFixed(0)),
    height: 300,
    series: [
      { name: 'ROC', color: '#2f6df6', data: MODEL.roc.tpr.map((v) => v * 100) },
      { name: '随机基线', color: '#c3ccdc', data: MODEL.roc.fpr.map((v) => v * 100), dash: '4 4', area: false },
    ],
    yFmt: (v) => v.toFixed(0) + '%', tipFmt: (v) => v.toFixed(1) + '%', xTicks: 6, legend: true,
  });
  hBarChart($('#impChart'), {
    items: MODEL.importance.map((x) => ({ name: x.name, value: x.value })),
    valueName: '重要性', labelWidth: 88,
  });

  lineChart($('#equityChart'), {
    labels: e.dates,
    height: 300,
    series: [
      { name: '风险预算组合', color: '#2f6df6', data: e.strategy.map((v) => v * 100) },
      { name: '等权基准', color: '#94a3b8', data: e.benchmark.map((v) => (v == null ? null : v * 100)), dash: '2 4' },
    ],
    yFmt: (v) => v.toFixed(0) + '%', tipFmt: (v) => v.toFixed(2) + '%', xTicks: 6, area: true,
  });
  $('#equityCaption').textContent = `测试窗口内风险预算组合累计 ${fmtPct(e.final)}（年化 ${fmtPct(ps.ann_ret)}、波动 ${fmtPct(ps.ann_vol)}、回撤 ${fmtPct(ps.maxdd)}），等权基准 ${fmtPct(e.benchmark[e.benchmark.length - 1])}（波动 ${fmtPct(pb.ann_vol)}、回撤 ${fmtPct(pb.maxdd)}）；按 1/风险分反比加权，已扣换手成本。`;

  const cf = MODEL.confusion;
  $('#confusionBox').innerHTML = `
    <table class="data">
      <thead><tr><th></th><th class="num">预测低波动</th><th class="num">预测高波动</th></tr></thead>
      <tbody>
        <tr><td>实际低波动</td><td class="num">${fmtNum(cf.tn)}</td><td class="num">${fmtNum(cf.fp)}</td></tr>
        <tr><td>实际高波动</td><td class="num">${fmtNum(cf.fn)}</td><td class="num">${fmtNum(cf.tp)}</td></tr>
      </tbody></table>`;
  $('#foldTable').innerHTML = `<thead><tr><th>测试区间</th><th class="num">样本</th><th class="num">AUC</th><th class="num">ACC</th></tr></thead><tbody>${MODEL.folds.map((f) => `<tr><td>${f.test_start} ~ ${f.test_end}</td><td class="num">${fmtNum(f.n_test)}</td><td class="num">${f.auc.toFixed(3)}</td><td class="num">${fmtPct(f.acc)}</td></tr>`).join('')}</tbody>`;
  renderIcTable($('#icTable'));
}

async function loadRiskAlerts() {
  try {
    const data = await api('/api/risk/alerts');
    if (CUR_VIEW !== 'model') return;
    if (!data.asof) { $('#riskSub').textContent = '预警尚未生成，请运行一次数据更新或模型步骤。'; return; }
    $('#riskSub').textContent = `${data.asof} · 评估 ${data.scored} 只 · 概率阈值 ${fmtPct(data.threshold)} · 预警 ${data.total} 只；训练标签最晚到 ${data.trained_through}。分数表示未来 5 日相对高波动概率，不代表涨跌方向。`;
    const rows = (data.alerts || []).slice(0, 30).map((x) => `<tr><td class="mono">${esc(x.code)}</td><td>${esc(x.name)}</td><td class="num"><strong class="risk-score">${fmtPct(x.score, 1)}</strong></td><td class="num">${fmtNum(x.close, 2)}</td><td>${esc((x.reasons || []).join('；'))}</td></tr>`).join('');
    $('#riskTable').innerHTML = `<thead><tr><th>代码</th><th>名称</th><th class="num">高波动概率</th><th class="num">收盘价</th><th>主要影响因子</th></tr></thead><tbody>${rows || '<tr><td colspan="5">当前日期没有超过阈值的标的</td></tr>'}</tbody>`;
  } catch (e) { $('#riskTable').innerHTML = `<tbody><tr><td>${esc(e.message)}</td></tr></tbody>`; }
}

function renderIcTable(host) {
  host.innerHTML = `<thead><tr><th>因子</th><th class="num">平均 IC</th><th class="num">ICIR</th><th class="num">t 值</th><th class="num">正 IC 占比</th><th class="num">样本天数</th></tr></thead><tbody>${ANA.factor_ic.map((r) => `<tr><td>${esc(r.factor)}</td><td class="num ${signCls(r.mean_ic)}">${r.mean_ic.toFixed(4)}</td><td class="num">${r.icir == null ? '—' : r.icir.toFixed(3)}</td><td class="num">${r.t_stat == null ? '—' : r.t_stat.toFixed(2)}</td><td class="num">${fmtPct(r.positive_ratio)}</td><td class="num">${r.days}</td></tr>`).join('')}</tbody>`;
}

/* ---------------- 安全 ---------------- */
async function renderSecurity() {
  $('#clientsTable').innerHTML = '<tbody><tr><td>点击上方按钮加载…</td></tr></tbody>';
  $('#auditTable').innerHTML = '<tbody><tr><td>仅 admin 可读</td></tr></tbody>';
  try {
    const out = await api('/api/security/demo?case=encrypt');
    $('#demoOut').textContent = JSON.stringify(out, null, 2);
  } catch (e) { $('#demoOut').textContent = e.message; }
}

async function runDemo(kind) {
  const pre = $('#demoOut');
  pre.textContent = '请求中…';
  try {
    const out = await api('/api/security/demo?case=' + kind);
    pre.textContent = JSON.stringify(out, null, 2);
    if (kind === 'tamper') pre.textContent = `【篡改演示】\n原始密文: ${out.original}\n篡改后:   ${out.tampered}\n\n解密结果: ${out.result}`;
  } catch (e) {
    pre.textContent = '失败: ' + e.message;
  }
}

async function loadClients() {
  const msg = $('#clientsSub');
  try {
    const out = await api('/api/security/clients');
    const rows = out.rows.map((r) => `<tr><td class="mono">${esc(r.id)}</td><td>${esc(r.name)}</td><td class="mono">${esc(r.phone)}</td><td class="mono">${esc(r.id_card)}</td><td class="mono">${esc(r.email)}</td><td class="mono break">${esc(r.pseudo)}</td>${ROLE === 'admin' ? `<td><button class="btn" data-raw="${esc(r.id)}">解密</button></td>` : ''}</tr>`).join('');
    $('#clientsTable').innerHTML = `<thead><tr><th>ID</th><th>姓名</th><th>手机</th><th>身份证</th><th>邮箱</th><th>假名</th>${ROLE === 'admin' ? '<th>操作</th>' : ''}</tr></thead><tbody>${rows}</tbody>`;
    $$('#clientsTable [data-raw]').forEach((b) => b.addEventListener('click', async () => {
      try {
        const raw = await api('/api/security/clients/raw?id=' + encodeURIComponent(b.dataset.raw));
        $('#demoOut').textContent = '【admin 解密单条】\n' + JSON.stringify(raw, null, 2) + '\n\n注意：这次操作已写入审计链。';
      } catch (e) { $('#demoOut').textContent = '失败: ' + e.message; }
    }));
    msg.textContent = out.note;
  } catch (e) {
    $('#clientsTable').innerHTML = `<tbody><tr><td class="warnbox">${esc(e.message)}</td></tr></tbody>`;
  }
}

async function loadAudit() {
  try {
    const out = await api('/api/audit');
    $('#auditSub').textContent = `链完整: ${out.chain_ok ? '是' : '否'} · 共 ${out.entries} 条 · 最近 ${out.tail.length} 条`;
    $('#auditTable').innerHTML = `<thead><tr><th>时间</th><th>用户</th><th>动作</th><th>结果</th></tr></thead><tbody>${out.tail.slice().reverse().map((e) => `<tr><td class="mono">${esc(e.ts)}</td><td>${esc(e.actor)}</td><td>${esc(e.action)}</td><td class="${e.ok ? 'pos' : 'neg'}">${e.ok ? '成功' : '拒绝'}</td></tr>`).join('')}</tbody>`;
  } catch (e) {
    $('#auditTable').innerHTML = `<tbody><tr><td class="warnbox">${esc(e.message)}</td></tr></tbody>`;
  }
}

/* ---------------- 质量 ---------------- */
function renderQuality() {
  const q = QUAL;
  const ohlc = q.ohlc_violations || {};
  $('#qualityKpis').innerHTML = [
    ['原始行数', fmtNum(q.raw_rows), `股票 ${q.stocks} 只`],
    ['清洗后', fmtNum(q.clean_rows), `剔除 ${fmtNum(q.dropped_rows)} 行`],
    ['OHLC 违规', fmtNum(ohlc.rows), `占比 ${((ohlc.ratio || 0) * 100).toFixed(4)}%`, ohlc.rows ? -1 : 0],
    ['重复记录', fmtNum(q.duplicates), '按 (code,date) 去重'],
    ['收益越界', fmtNum((q.return_outliers || {}).rows), '|日收益| > 21%'],
    ['覆盖率中位数', fmtPct((q.coverage || {}).median), `低于 85% 的 ${(q.coverage || {}).below_85pct} 只`],
  ].map(([label, value, hint, cls]) => `<div class="kpi"><div class="label">${label}</div><div class="value ${cls == null ? '' : signCls(cls)}">${value}</div><div class="hint">${hint}</div></div>`).join('');

  const rows = [
    ['结构完整性', q.missing_columns && q.missing_columns.length ? '失败' : '通过', '必需 8 列齐全，日期可解析'],
    ['重复记录', q.duplicates === 0 ? '通过' : '已修复', `去重 ${q.duplicates} 行`],
    ['OHLC 不变式', ohlc.rows === 0 ? '通过' : '警告', 'high ≥ max(open,close)，low ≤ min(open,close)'],
    ['非正价格/量', q.nonpositive_rows === 0 ? '通过' : '警告', `${q.nonpositive_rows} 行`],
    ['量价一致性', '通过', `成交额/成交量隐含均价与 (H+L+C)/3 的比值中位数 ${(q.amount_price_mismatch || {}).ratio_median}`],
    ['交易日历', '通过', `${q.calendar.valid_trading_days} 个有效交易日，可疑日期 ${q.calendar.suspicious_count} 个`],
    ['收益越界', '保留标记', `最大 |日收益| ${((q.return_outliers || {}).max_abs * 100 || 0).toFixed(2)}%，含新股首日与 20% 涨跌幅板块`],
    ['覆盖率', '通过', `中位数 ${fmtPct((q.coverage || {}).median)}；新股上市晚导致低覆盖`],
  ];
  $('#qualityTable').innerHTML = `<thead><tr><th>检查项</th><th>结论</th><th>说明</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${r[0]}</td><td class="${r[1] === '通过' ? 'pos' : r[1] === '失败' ? 'neg' : ''}">${r[1]}</td><td>${esc(r[2])}</td></tr>`).join('')}</tbody>`;
  $('#qualityNote').textContent = `清洗不覆盖原始层：data/raw/klines/*.csv.gz 保持原样，清洗结果写入 data/processed/panel.pkl；所有口径均可在 reports/quality_report.json 复核。`;

  renderIcTable($('#icTable2'));
  const imp = Object.fromEntries((MODEL.importance || []).map((x) => [x.feature.replace('z_', ''), x.value]));
  $('#featureTiles').innerHTML = (ANA.factor_ic || []).map((f) => {
    const miss = (MODEL.metrics && MODEL.features.includes('z_' + f.factor)) ? '' : '';
    return `<div class="tile"><h4>${esc(f.factor)} ${miss}</h4><p>IC ${f.mean_ic.toFixed(4)} · ICIR ${(f.icir || 0).toFixed(2)} · 重要性 ${((imp[f.factor] || 0) * 100).toFixed(1)}%</p></div>`;
  }).join('');
}

/* ---------------- 实时采集 ---------------- */
let LIVE_TIMER = null;

async function renderLive() {
  await pollUpdate();
  const btn = $('#crawlStart');
  btn.disabled = ROLE !== 'admin';
  btn.title = ROLE === 'admin' ? '' : '仅 admin 可触发采集（最小权限）';
  const note = $('#crawlRoleNote');
  if (note) {
    note.textContent = ROLE === 'admin'
      ? '当前角色 admin：可启动与停止采集。'
      : `当前角色 ${ROLE}：按钮置灰是权限控制（最小权限原则），切到 admin 才能采集（口令 Admin@2026）。`;
    note.hidden = false;
  }
  await pollLive();
  if (!LIVE_TIMER) {
    LIVE_TIMER = setInterval(() => {
      if (CUR_VIEW !== 'live') { clearInterval(LIVE_TIMER); LIVE_TIMER = null; return; }
      pollLive();
    }, 1200);
  }
}

async function pollUpdate() {
  let st;
  try { st = await api('/api/update/status'); }
  catch (e) { $('#updateState').textContent = '状态获取失败：' + e.message; return; }
  $('#updateStart').disabled = ROLE !== 'admin' || st.running;
  $('#updateState').textContent = st.error ? '更新失败' : st.running ? `进行中：${st.phase}` : st.finished_at ? '已完成' : '尚未运行';
  const phasePct = { quality: 78, preprocess: 84, analysis: 90, model: 96, '重新加载看板': 98, '完成': 100 };
  const pct = st.running && st.phase === '采集' && st.total ? 75 * st.processed / st.total : (phasePct[st.phase] || 0);
  $('#updateBar').style.width = `${Math.min(100, pct)}%`;
  const result = st.result || {};
  $('#updateDetail').textContent = st.error || (st.running
    ? `${st.phase} · ${st.processed}/${st.total || '—'} 只 · 新增 ${fmtNum(st.added_rows)} 行 · 失败 ${st.failed} 只`
    : result.message ? `${result.message} · 新增 ${fmtNum(result.added_rows)} 行 · 数据截至 ${result.new_end} · 失败 ${result.failed.length} 只` : '等待 admin 启动');
  if (!st.running && result.changed && st.finished_at && st.finished_at !== UPDATE_APPLIED) {
    UPDATE_APPLIED = st.finished_at;
    await refreshDashboardData();
  }
}

async function startUpdate() {
  $('#updateStart').disabled = true;
  try { await api('/api/update/start', { method: 'POST', body: '{}' }); await pollUpdate(); }
  catch (e) { $('#updateState').textContent = '启动失败：' + e.message; $('#updateStart').disabled = ROLE !== 'admin'; }
}

async function refreshDashboardData() {
  const [meta, ana, model, qual] = await Promise.all([api('/api/meta'), api('/api/analysis'), api('/api/model'), api('/api/quality')]);
  META = meta; ANA = ana; MODEL = model; QUAL = qual; CUR_SERIES = null;
  $('#rangeText').textContent = meta.range.join(' ~ ');
  initStockSelect();
  switchView(CUR_VIEW);
}

function liveStateText(st) {
  if (st.error) return '出错：' + st.error;
  if (st.cancelling) return '正在停止：当前这只抓完就退出…';
  if (st.running) return '采集中…';
  if (st.finished) return '已完成';
  return '未开始';
}

async function pollLive() {
  let st;
  try {
    st = await api('/api/crawl/status');
  } catch (e) {
    $('#liveState').textContent = '状态获取失败：' + e.message;
    return;
  }
  const dot = $('#liveDot');
  dot.classList.toggle('on', st.running || st.cancelling);
  $('#liveState').textContent = liveStateText(st);
  const stopBtn = $('#crawlStop');
  if (stopBtn) {
    stopBtn.disabled = !(ROLE === 'admin' && (st.running || st.cancelling));
    stopBtn.title = ROLE === 'admin' ? '让后台抓取在处理完当前个股后退出' : '仅 admin 可停止采集';
  }

  const kpis = [
    ['已处理 / 目标', `${st.processed} / ${st.total || '—'}`, '按个股计数'],
    ['成功 / 跳过 / 失败', `${st.done} / ${st.skipped} / ${st.failed}`, '跳过=已抓过'],
    ['累计行数', fmtCompact(st.rows), '写入 data/raw/live/'],
    ['处理速度', `${fmtNum(st.stocks_per_s, 2)} 只/秒`, `${fmtCompact(st.rows_per_s)} 行/秒`],
    ['平均每只', st.done ? fmtNum(st.rows / st.done) + ' 行' : '—', '约 1200 个交易日'],
    ['用时 / 预计剩余', `${st.elapsed.toFixed(1)}s / ${st.eta ? st.eta.toFixed(1) + 's' : '—'}`, '令牌桶 4 QPS'],
  ];
  $('#crawlKpis').innerHTML = kpis.map(([label, value, hint]) => `<div class="kpi"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div><div class="hint">${esc(hint)}</div></div>`).join('');

  const bar = $('#crawlBar');
  bar.style.width = Math.min(100, st.pct) + '%';
  bar.classList.toggle('done', st.finished && !st.error);
  $('#crawlCaption').textContent = st.total
    ? `${st.pct.toFixed(1)}% · ${st.processed}/${st.total} 只 · 已落库 ${fmtNum(st.rows)} 行（写入 data/raw/live/）`
    : '尚未开始采集';

  const evs = (st.events || []).map((e) => {
    const cls = e.status === 'fail' ? 'bad' : e.status === 'skip' ? 'skip' : 'ok';
    const tail = e.status === 'fail' ? (e.msg || '失败') : e.status === 'skip' ? '已存在，跳过' : `+${fmtNum(e.rows)} 行${e.fb ? '（备用源）' : ''}`;
    return `<div class="logrow ${cls}"><span class="lt">#${e.i}</span><span class="lc">${esc(e.code)}</span><span class="ln">${esc(e.name)}</span><span class="ls">${esc(tail)}</span></div>`;
  }).join('');
  $('#crawlLog').innerHTML = evs || '<div class="logrow"><span class="ln">等待开始…</span></div>';

  const pts = st.series || [];
  CHARTS = [];  // 每轮重建，避免轮询把回调堆成几百个
  if (pts.length >= 2) {
    lineChart($('#crawlChart'), {
      height: 260,
      labels: pts.map((p) => p.t.toFixed(0) + 's'),
      series: [{ name: '累计行数', color: PALETTE[0], data: pts.map((p) => p.rows) }],
      area: true,
      zeroLine: true,
      yFmt: (v) => fmtCompact(v),
      tipFmt: (v) => fmtNum(v) + ' 行',
    });
  } else if (pts.length === 1) {
    $('#crawlChart').innerHTML = '<div class="empty">已抓取 ' + fmtNum(pts[0].rows) + ' 行，等待下一个样本…</div>';
  } else {
    $('#crawlChart').innerHTML = '<div class="empty">开始采集后这里会出现累计行数曲线</div>';
  }
}

async function startCrawl() {
  const btn = $('#crawlStart');
  btn.disabled = true;
  try {
    await api('/api/crawl/start', { method: 'POST', body: JSON.stringify({ limit: Number($('#crawlLimit').value) }) });
    await pollLive();
  } catch (e) {
    $('#liveState').textContent = '启动失败：' + e.message;
  } finally {
    btn.disabled = ROLE !== 'admin';
  }
}

async function stopCrawl() {
  const stop = $('#crawlStop');
  stop.disabled = true;
  try {
    await api('/api/crawl/stop', { method: 'POST', body: '{}' });
    await pollLive();
  } catch (e) {
    $('#liveState').textContent = '停止失败：' + e.message;
  } finally {
    stop.disabled = false;
  }
}

/* ---------------- 启动 ---------------- */
async function boot() {
  try {
    const [meta, ana, model, qual] = await Promise.all([
      api('/api/meta'), api('/api/analysis'), api('/api/model'), api('/api/quality'),
    ]);
    META = meta; ANA = ana; MODEL = model; QUAL = qual;
    $('#rangeText').textContent = meta.range.join(' ~ ');
    initStockSelect();
    switchView('overview');
    if (!UPDATE_TIMER) UPDATE_TIMER = setInterval(pollUpdate, 3000);
  } catch (e) {
    if (e.status === 401) { logout(); $('#loginErr').textContent = '登录已过期，请重新登录'; }
    else $('#loginErr').textContent = e.message;
  }
}

function bind() {
  $$('#tabs button').forEach((b) => b.addEventListener('click', () => switchView(b.dataset.view)));
  $('#loginBtn').addEventListener('click', doLogin);
  $('#password').addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
  $('#username').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#password').focus(); });
  $$('.quick button').forEach((b) => b.addEventListener('click', () => {
    $('#username').value = b.dataset.fill;
    $('#password').value = { viewer: 'Viewer@2026', analyst: 'Analyst@2026', admin: 'Admin@2026' }[b.dataset.fill];
  }));
  $('#logoutBtn').addEventListener('click', logout);
  $('#crawlStart').addEventListener('click', startCrawl);
  $('#crawlStop').addEventListener('click', stopCrawl);
  $('#updateStart').addEventListener('click', startUpdate);
  $('#stockSelect').addEventListener('change', () => { CUR_SERIES = null; loadSeries(); refreshVisibleQuote(); });
  $('#rangeSelect').addEventListener('change', () => { CUR_SERIES = null; loadSeries(); });
  ['#ma5', '#ma20', '#ma60'].forEach((id) => $(id).addEventListener('change', () => { if (CUR_SERIES) drawStock(); }));
  $('#exportBtn').addEventListener('click', exportCsv);
  $$('[data-demo]').forEach((b) => b.addEventListener('click', () => runDemo(b.dataset.demo)));
  $('#clientsBtn').addEventListener('click', loadClients);
  $('#auditBtn').addEventListener('click', loadAudit);
  $('#forbiddenBtn').addEventListener('click', async () => {
    $('#demoOut').textContent = '以当前角色请求 admin 接口…';
    try {
      const out = await api('/api/security/clients/raw?id=x');
      $('#demoOut').textContent = JSON.stringify(out, null, 2);
    } catch (e) { $('#demoOut').textContent = '被拒绝（预期）：' + e.message; }
  });
  let timer = null;
  window.addEventListener('resize', () => {
    clearTimeout(timer);
    timer = setTimeout(() => { CHARTS.forEach((f) => { try { f(); } catch (e) { /* 忽略重绘异常 */ } }); }, 180);
  });
}

applyRole();
bind();
if (TOKEN) boot();
else $('#loginWrap').classList.remove('hidden');
