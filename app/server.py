"""Web 服务：HTTPS + 令牌鉴权 + RBAC + 限流 + 审计 + 字段级加密数据接口。

只用标准库 http.server，不引入 Flask/FastAPI：
- 依赖为零，答辩现场断网也能起；
- 每一层安全控制都看得见源码，便于报告逐条对应评分点。
"""
from __future__ import annotations

import csv
import io
import json
import logging
import mimetypes
import os
import ssl
import sys
import threading
import time
import traceback
import urllib.parse
from collections import defaultdict, deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pandas as pd

from src import config as C
from src.crypto_layer import (
    AuditLog,
    FieldCipher,
    KeyManager,
    SecureStore,
    TokenIssuer,
    generate_self_signed_cert,
    hash_password,
    mask,
    pseudonymize,
    rsa_hybrid_demo,
    verify_password,
)

log = logging.getLogger("server")
STATIC = C.ROOT / "app" / "static"

# --------------------------------------------------------------------------- #
# 运行时状态（进程内单例）
# --------------------------------------------------------------------------- #


class State:
    def __init__(self) -> None:
        self.panel: pd.DataFrame | None = None
        self.stocks: list[dict] = []
        self.analysis: dict = {}
        self.model: dict = {}
        self.quality: dict = {}
        self.alerts: dict = {}
        self.cipher: FieldCipher | None = None
        self.store: SecureStore | None = None
        self.audit: AuditLog | None = None
        self.tokens: TokenIssuer | None = None
        self.users: dict[str, dict] = {}
        self.db_lock = threading.Lock()
        self.quote_lock = threading.Lock()
        self.quote_cache: dict[str, tuple[float, dict]] = {}
        self.rate: dict[str, deque] = defaultdict(deque)
        self.login_fail: dict[str, deque] = defaultdict(deque)
        self.rate_lock = threading.Lock()
        self.started = time.time()
        self.requests = 0

    def load(self) -> None:
        t0 = time.time()
        self.reload_data()

        km = KeyManager()
        self.cipher = FieldCipher(km.dek)
        pepper = km.mk[:16]
        self.store = SecureStore(C.SECURE / "clients.db", self.cipher, pepper)
        self.store.seed()
        self.audit = AuditLog(C.LOGS / "audit.jsonl")

        secret = os.environ.get("BIGDATA_TOKEN_SECRET", "").encode() or os.urandom(32)
        self.tokens = TokenIssuer(secret, C.APP_CFG.token_ttl)
        demo = {
            "admin": ("Admin@2026", "admin"),
            "analyst": ("Analyst@2026", "analyst"),
            "viewer": ("Viewer@2026", "viewer"),
        }
        for user, (pwd, role) in demo.items():
            salt, digest = hash_password(pwd)
            self.users[user] = {"salt": salt, "hash": digest, "role": role}
        log.info("状态加载完成 %.2fs: %d 行 / %d 只 / 客户 %d 条", time.time() - t0, len(self.panel), len(self.stocks), self.store.count())

    def reload_data(self) -> None:
        self.panel = pd.read_pickle(C.PROCESSED / "panel.pkl")
        self.panel["date"] = pd.to_datetime(self.panel["date"])
        stocks = pd.read_csv(C.PROCESSED / "stocks.csv", dtype={"code": str})
        self.stocks = stocks.to_dict("records")
        for name, path in (
            ("analysis", C.REPORTS / "analysis_report.json"),
            ("model", C.REPORTS / "model_report.json"),
            ("quality", C.REPORTS / "quality_report.json"),
        ):
            p = Path(path)
            setattr(self, name, json.loads(p.read_text(encoding="utf-8")) if p.exists() else {})
        p = C.REPORTS / "risk_alerts.json"
        self.alerts = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        with self.quote_lock:
            self.quote_cache.clear()

    # -- 限流：滑动窗口 --
    def allow(self, ip: str, limit: int | None = None) -> bool:
        limit = limit or C.APP_CFG.rate_limit_per_min
        now = time.time()
        with self.rate_lock:
            q = self.rate[ip]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def login_allowed(self, ip: str) -> bool:
        now = time.time()
        with self.rate_lock:
            q = self.login_fail[ip]
            while q and now - q[0] > 300:
                q.popleft()
            return len(q) < 6


STATE = State()
ROLE_LEVEL = {"viewer": 1, "analyst": 2, "admin": 3}
LIVE_DIR = C.RAW / "live"


class CrawlJob:
    """把 src.crawler.crawl 包成一个可观测的后台任务。

    只做演示抓取：写入 data/raw/live/，不动正式原始层；
    进度通过 emit 回调进入内存队列，前端用 1s 轮询拉取（比 SSE 简单且能穿代理）。
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self._clear()

    def _clear(self) -> None:
        self.running = False
        self.cancelling = False
        self.total = 0
        self.done = 0
        self.skipped = 0
        self.failed = 0
        self.rows = 0
        self.started_at = 0.0
        self.finished_at = 0.0
        self.error = ""
        self.last = {}
        self.events: deque = deque(maxlen=300)
        self.samples: deque = deque(maxlen=240)  # (elapsed_s, rows_total)

    def start(self, limit: int) -> None:
        with self.lock:
            if self.running:
                raise RuntimeError("已有采集任务在运行")
            self._clear()
            self.running = True
            self.cancelling = False
            self.stop_event.clear()
            self.total = limit
            self.started_at = time.time()
        for p in LIVE_DIR.glob("*.csv.gz"):
            p.unlink()
        for name in ("checkpoint.json", "manifest.jsonl"):
            p = LIVE_DIR / name
            if p.exists():
                p.unlink()
        threading.Thread(target=self._run, args=(limit,), daemon=True, name="crawl-job").start()

    def _run(self, limit: int) -> None:
        from src.crawler import crawl

        try:
            crawl(limit=limit, progress=self.on_event, out_dir=LIVE_DIR, stop_event=self.stop_event)
        except Exception as exc:  # noqa: BLE001
            with self.lock:
                self.error = f"{type(exc).__name__}: {exc}"
            log.error("演示采集失败: %s", traceback.format_exc())
        finally:
            with self.lock:
                self.running = False
                self.cancelling = False
                self.finished_at = time.time()

    def stop(self) -> bool:
        """请求停止：设置事件后，抓取线程会在处理下一个标的前退出。"""
        with self.lock:
            if not self.running:
                return False
            self.cancelling = True
            self.stop_event.set()
            return True

    def on_event(self, ev: dict) -> None:
        with self.lock:
            self.last = ev
            self.total = ev.get("total", self.total)
            self.done = ev.get("ok", 0)
            self.skipped = ev.get("skipped", 0)
            self.failed = ev.get("failed", 0)
            if ev.get("status") == "ok":
                self.rows += int(ev.get("rows", 0))
                self.samples.append((round(time.time() - self.started_at, 1), self.rows))
            self.events.appendleft(ev)

    def status(self) -> dict:
        with self.lock:
            elapsed = (self.finished_at or time.time()) - self.started_at if self.started_at else 0.0
            processed = self.done + self.skipped + self.failed
            total = max(self.total, processed)
            qps = self.rows / elapsed if elapsed > 0 else 0.0
            eta = (total - processed) / max(1e-6, processed / elapsed) if processed and elapsed else 0.0
            return {
                "running": self.running,
                "cancelling": self.cancelling,
                "total": total,
                "processed": processed,
                "done": self.done,
                "skipped": self.skipped,
                "failed": self.failed,
                "rows": self.rows,
                "pct": round(100.0 * processed / total, 1) if total else 0.0,
                "elapsed": round(elapsed, 1),
                "eta": round(eta, 1) if self.running else 0.0,
                "rows_per_s": round(qps, 1),
                "stocks_per_s": round(processed / elapsed, 2) if elapsed else 0.0,
                "error": self.error,
                "finished": not self.running and self.started_at > 0,
                "events": [dict(e) for e in list(self.events)[:40]],
                "series": [{"t": t, "rows": r} for t, r in self.samples],
            }


STATE.crawl = CrawlJob()


class UpdateJob:
    """正式数据增量更新；同一时间只允许一个任务。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.phase = "未开始"
        self.processed = 0
        self.total = 0
        self.added_rows = 0
        self.failed = 0
        self.error = ""
        self.result: dict = {}
        self.finished_at = ""

    def start(self, actor: str, ip: str) -> None:
        with self.lock:
            if self.running or STATE.crawl.status()["running"]:
                raise RuntimeError("采集或更新任务正在运行")
            self.running = True
            self.phase = "准备采集"
            self.processed = self.total = self.added_rows = self.failed = 0
            self.error = self.finished_at = ""
            self.result = {}
        threading.Thread(target=self._run, args=(actor, ip), daemon=True, name="update-job").start()

    def _progress(self, event: dict) -> None:
        with self.lock:
            for key in ("phase", "processed", "total", "added_rows", "failed"):
                if key in event:
                    setattr(self, key, event[key])

    def _run(self, actor: str, ip: str) -> None:
        try:
            from src.incremental_update import update
            result = update(progress=self._progress)
            if result["changed"]:
                self._progress({"phase": "重新加载看板"})
                STATE.reload_data()
            with self.lock:
                self.result = result
                self.phase = "完成"
            STATE.audit.append(actor, "admin", ip, "DATA_UPDATE", True, result["message"])
        except Exception as exc:
            log.error("数据更新失败: %s", traceback.format_exc())
            with self.lock:
                self.error = str(exc)[:500]
                self.phase = "失败"
            STATE.audit.append(actor, "admin", ip, "DATA_UPDATE", False, str(exc)[:200])
        finally:
            with self.lock:
                self.running = False
                self.finished_at = time.strftime("%Y-%m-%d %H:%M:%S")

    def status(self) -> dict:
        with self.lock:
            return {"running": self.running, "phase": self.phase, "processed": self.processed,
                    "total": self.total, "added_rows": self.added_rows, "failed": self.failed,
                    "error": self.error, "result": self.result, "finished_at": self.finished_at}


STATE.update = UpdateJob()


# --------------------------------------------------------------------------- #
# Handler
# --------------------------------------------------------------------------- #


class Handler(BaseHTTPRequestHandler):
    server_version = "BigDataFinal/2.0"
    protocol_version = "HTTP/1.1"

    # ---- 基础工具 ----
    def log_message(self, fmt: str, *args) -> None:  # 覆盖默认 stderr 日志
        log.info("%s %s", self.address_string(), fmt % args)

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if self.headers.get("X-Forwarded-Proto", "https") == "https":
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _err(self, code: int, msg: str, detail: str = "") -> None:
        # 对外只给稳定错误码文案，不泄露堆栈
        self._json({"error": msg, "detail": detail}, code)

    def _ip(self) -> str:
        return self.client_address[0]

    def _auth(self, need: str = "viewer") -> dict | None:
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

    def _body(self, limit: int = 16 * 1024) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return {}
        if n <= 0 or n > limit:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    # ---- 路由 ----
    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        STATE.requests += 1
        try:
            if not STATE.allow(self._ip()):
                self._err(429, "请求过于频繁，请稍后再试")
                return
            if method == "GET" and not path.startswith("/api/"):
                self._static(path)
                return
            if path == "/api/login" and method == "POST":
                self._login()
                return
            if path == "/api/health":
                self._json({"ok": True, "uptime": round(time.time() - STATE.started, 1)})
                return
            if path.startswith("/api/"):
                self._api(path, query, method)
                return
            self._err(404, "接口不存在")
        except BrokenPipeError:
            pass
        except Exception:  # noqa: BLE001
            log.error("未处理异常 %s\n%s", self.path, traceback.format_exc())
            self._err(500, "服务器内部错误")

    def _static(self, path: str) -> None:
        if path in ("/", "/index.html"):
            target = STATIC / "index.html"
        else:
            rel = urllib.parse.unquote(path.lstrip("/"))
            target = (STATIC / rel).resolve()
            if not str(target).startswith(str(STATIC.resolve())):  # 目录穿越防护
                self._err(403, "非法路径")
                return
        if not target.is_file():
            self._err(404, "文件不存在")
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix in {".js", ".css"}:
            ctype += "; charset=utf-8"
        body = target.read_bytes()
        self._send(200, body, ctype, {"Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'"})

    # ---- 登录 ----
    def _login(self) -> None:
        ip = self._ip()
        if not STATE.login_allowed(ip):
            STATE.audit.append("-", "-", ip, "LOGIN_LOCKED", False, "连续失败过多")
            self._err(429, "登录失败次数过多，请 5 分钟后再试")
            return
        body = self._body()
        user = str(body.get("username", ""))[:32]
        pwd = str(body.get("password", ""))[:128]
        rec = STATE.users.get(user)
        if not rec or not verify_password(pwd, rec["salt"], rec["hash"]):
            with STATE.rate_lock:
                STATE.login_fail[ip].append(time.time())
            STATE.audit.append(user or "-", "-", ip, "LOGIN", False, "用户名或口令错误")
            time.sleep(0.25)  # 轻微延迟，抬高在线爆破成本
            self._err(401, "用户名或口令错误")
            return
        token, exp = STATE.tokens.issue(user, rec["role"])
        STATE.audit.append(user, rec["role"], ip, "LOGIN", True)
        self._json({"token": token, "role": rec["role"], "user": user, "exp": exp})

    # ---- API ----
    def _api(self, path: str, q: dict, method: str) -> None:
        if path == "/api/update/start":
            if method != "POST":
                self._err(405, "方法不允许")
                return
            user = self._auth("admin")
            if not user:
                return
            try:
                STATE.update.start(user["sub"], self._ip())
            except RuntimeError as exc:
                self._err(409, str(exc))
                return
            STATE.audit.append(user["sub"], "admin", self._ip(), "DATA_UPDATE_START", True)
            self._json({"ok": True})
            return
        if path == "/api/update/status":
            if not self._auth("viewer"):
                return
            self._json(STATE.update.status())
            return
        if path == "/api/crawl/start":
            if method != "POST":
                self._err(405, "方法不允许")
                return
            user = self._auth("admin")
            if not user:
                return
            if STATE.update.status()["running"]:
                self._err(409, "正式数据更新中，暂不能启动演示采集")
                return
            body = self._body()
            try:
                limit = int(body.get("limit") or 30)
            except (TypeError, ValueError):
                limit = 30
            limit = max(5, min(limit, 60))
            try:
                STATE.crawl.start(limit)
            except RuntimeError as exc:
                self._err(409, str(exc))
                return
            STATE.audit.append(user["sub"], user["role"], self._ip(), "CRAWL_START", True, f"limit={limit}")
            self._json({"ok": True, "limit": limit})
            return
        if path == "/api/crawl/stop":
            if method != "POST":
                self._err(405, "方法不允许")
                return
            user = self._auth("admin")
            if not user:
                return
            ok = STATE.crawl.stop()
            STATE.audit.append(user["sub"], user["role"], self._ip(), "CRAWL_STOP", ok)
            if not ok:
                self._err(409, "当前没有正在运行的采集任务")
                return
            self._json({"ok": True, "cancelling": True})
            return
        if path == "/api/crawl/status":
            if not self._auth("viewer"):
                return
            self._json(STATE.crawl.status())
            return
        if method != "GET":
            self._err(405, "方法不允许")
            return
        if path == "/api/live/quote":
            if not self._auth("viewer"):
                return
            code = str(q.get("code", [""])[0])
            if code != "000300" and code not in {s["code"] for s in STATE.stocks}:
                self._err(400, "标的不在当前股票池")
                return
            with STATE.quote_lock:
                cached = STATE.quote_cache.get(code)
            if cached and time.monotonic() - cached[0] < 60:
                self._json(cached[1])
                return
            try:
                from src.live_quote import latest_quote
                quote = latest_quote(code)
            except Exception as exc:  # 行情源错误只影响实时卡片
                log.warning("最新日线获取失败 %s: %s", code, exc)
                self._err(503, "行情源暂不可用", str(exc)[:240])
                return
            with STATE.quote_lock:
                STATE.quote_cache[code] = (time.monotonic(), quote)
            self._json(quote)
            return
        if path == "/api/meta":
            if not self._auth("viewer"):
                return
            panel = STATE.panel
            self._json(
                {
                    "stocks": sorted(STATE.stocks, key=lambda x: x["code"]),
                    "range": [panel["date"].min().strftime("%Y-%m-%d"), panel["date"].max().strftime("%Y-%m-%d")],
                    "rows": int(len(panel)),
                    "stocks_count": int(panel["code"].nunique()),
                    "days": int(panel["date"].nunique()),
                    "generated_at": STATE.analysis.get("generated_at", ""),
                }
            )
            return
        if path == "/api/analysis":
            if not self._auth("viewer"):
                return
            self._json(STATE.analysis)
            return
        if path == "/api/model":
            if not self._auth("viewer"):
                return
            self._json(STATE.model)
            return
        if path == "/api/risk/alerts":
            if not self._auth("viewer"):
                return
            self._json(STATE.alerts)
            return
        if path == "/api/quality":
            if not self._auth("viewer"):
                return
            self._json(STATE.quality)
            return
        if path == "/api/series":
            if not self._auth("viewer"):
                return
            self._series(q)
            return
        if path == "/api/security/demo":
            if not self._auth("viewer"):
                return
            self._security_demo(q)
            return
        if path == "/api/security/clients":
            user = self._auth("analyst")
            if not user:
                return
            with STATE.db_lock:
                page = STATE.store.masked_page(10, 0)
            STATE.audit.append(user["sub"], user["role"], self._ip(), "READ_CLIENTS_MASKED", True, f"{len(page)} rows")
            self._json({"rows": page, "note": "服务端解密后立即掩码，前端拿不到明文"})
            return
        if path == "/api/security/clients/raw":
            user = self._auth("admin")
            if not user:
                return
            rid = str(q.get("id", [""])[0])[:32]
            with STATE.db_lock:
                row = STATE.store.raw(rid)
            if not row:
                self._err(404, "记录不存在")
                return
            STATE.audit.append(user["sub"], user["role"], self._ip(), "READ_CLIENTS_RAW", True, f"id={rid}")
            self._json(row)
            return
        if path == "/api/audit":
            user = self._auth("admin")
            if not user:
                return
            ok, n = STATE.audit.verify()
            self._json({"chain_ok": ok, "entries": n, "tail": STATE.audit.tail(15)})
            return
        if path == "/api/export":
            user = self._auth("analyst")
            if not user:
                return
            self._export(user, q)
            return
        self._err(404, "接口不存在")

    # ---- 行情序列 ----
    def _series(self, q: dict) -> None:
        code = str(q.get("code", ["000300"])[0])[:6]
        if not code.isdigit():
            self._err(400, "code 必须是 6 位数字")
            return
        df = STATE.panel
        sub = df[df["code"] == code].sort_values("date")
        if sub.empty:
            self._err(404, "无该代码数据")
            return
        start = str(q.get("start", [""])[0])[:10]
        end = str(q.get("end", [""])[0])[:10]
        if start:
            sub = sub[sub["date"] >= pd.Timestamp(start)]
        if end:
            sub = sub[sub["date"] <= pd.Timestamp(end)]
        if len(sub) > 3000:
            self._err(400, "时间范围过大")
            return
        close = sub["close"]
        payload = {
            "code": code,
            "name": str(sub["name"].iloc[-1]),
            "dates": [d.strftime("%Y-%m-%d") for d in sub["date"]],
            "close": [round(float(x), 3) for x in close],
            "ma5": [None if pd.isna(x) else round(float(x), 3) for x in close.rolling(5).mean()],
            "ma20": [None if pd.isna(x) else round(float(x), 3) for x in close.rolling(20).mean()],
            "ma60": [None if pd.isna(x) else round(float(x), 3) for x in close.rolling(60).mean()],
            "volume": [round(float(x), 1) for x in sub["volume"]],
            "amount": [None if pd.isna(x) else round(float(x), 2) for x in sub["amount"]],
            "amplitude": [None if pd.isna(x) else round(float(x), 4) for x in sub["amplitude"]],
            "ret": [None if pd.isna(x) else round(float(x), 5) for x in sub["ret1"]],
            "rsi": [None if pd.isna(x) else round(float(x), 2) for x in sub["rsi14"]],
            "stats": self._stock_stats(sub),
        }
        self._json(payload)

    @staticmethod
    def _stock_stats(sub: pd.DataFrame) -> dict:
        r = sub["ret1"].dropna()
        if len(r) < 2:
            return {}
        cum = (1 + r).cumprod()
        ann = cum.iloc[-1] ** (252 / len(r)) - 1
        vol = r.std() * np.sqrt(252)
        peak = cum.cummax()
        return {
            "ann_ret": round(float(ann), 4),
            "ann_vol": round(float(vol), 4),
            "sharpe": round(float(ann / vol), 3) if vol else None,
            "maxdd": round(float((cum / peak - 1).min()), 4),
            "winrate": round(float((r > 0).mean()), 4),
            "var95": round(float(r.quantile(0.05)), 4),
            "days": int(len(r)),
        }

    # ---- 安全演示 ----
    def _security_demo(self, q: dict) -> None:
        case = str(q.get("case", ["encrypt"])[0])[:16]
        user = self._auth("viewer")
        if not user:
            return
        if case == "encrypt":
            sample = STATE.store.ciphertext_sample()
            with STATE.db_lock:
                row = STATE.store.raw(sample["id"]) if sample else None
            STATE.audit.append(user["sub"], user["role"], self._ip(), "DEMO_ENCRYPT", True, sample["id"] if sample else "")
            self._json(
                {
                    "case": "encrypt",
                    "plaintext": {"phone": row["phone"], "id_card": row["id_card"]} if row else {},
                    "ciphertext": {"phone": sample["phone_enc"], "id_card": STATE.store.raw(sample["id"])["id_card"] if sample else ""},
                    "masked": {"phone": mask(row["phone"], "phone"), "id_card": mask(row["id_card"], "id_card")} if row else {},
                    "algo": "AES-256-GCM，随机 96-bit nonce，AAD=表|行|字段|版本",
                }
            )
            return
        if case == "tamper":
            sample = STATE.store.ciphertext_sample()
            if not sample:
                self._err(404, "无样本")
                return
            bad = FieldCipher.flip_byte(sample["phone_enc"])
            try:
                FieldCipher(STATE.cipher.dek).decrypt(bad, "clients", sample["id"], "phone")
                result = "意外：篡改后仍能解密"
            except Exception as exc:  # InvalidTag
                result = f"{type(exc).__name__}: GCM 校验失败，拒绝返回明文"
            STATE.audit.append(user["sub"], user["role"], self._ip(), "DEMO_TAMPER", True, sample["id"])
            self._json({"case": "tamper", "original": sample["phone_enc"], "tampered": bad, "result": result})
            return
        if case == "transport":
            demo = rsa_hybrid_demo("phone=13800138000&code=600519")
            STATE.audit.append(user["sub"], user["role"], self._ip(), "DEMO_TRANSPORT", True)
            self._json({"case": "transport", **demo})
            return
        if case == "pseudonym":
            with STATE.db_lock:
                page = STATE.store.masked_page(3, 0)
            STATE.audit.append(user["sub"], user["role"], self._ip(), "DEMO_PSEUDONYM", True)
            self._json(
                {
                    "case": "pseudonym",
                    "rows": page,
                    "note": "pseudonym = HMAC-SHA256(pepper, name|phone) 截断 20 hex；不可逆，跨表关联仍可用",
                }
            )
            return
        self._err(400, "未知演示类型")

    def _export(self, user: dict, q: dict) -> None:
        code = str(q.get("code", ["000300"])[0])[:6]
        if not code.isdigit():
            self._err(400, "code 非法")
            return
        sub = STATE.panel[STATE.panel["code"] == code].sort_values("date")
        if sub.empty:
            self._err(404, "无数据")
            return
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["date", "code", "name", "close", "volume", "amount", "amplitude", "ret1"])
        for _, r in sub.iterrows():
            w.writerow([r["date"].strftime("%Y-%m-%d"), r["code"], r["name"], r["close"], r["volume"], r["amount"], r["amplitude"], round(float(r["ret1"]), 6)])
        data = ("\ufeff" + buf.getvalue()).encode("utf-8")
        STATE.audit.append(user["sub"], user["role"], self._ip(), "EXPORT", True, f"code={code} rows={len(sub)}")
        self._send(200, data, "text/csv; charset=utf-8", {"Content-Disposition": f'attachment; filename="{code}.csv"'})


def run(host: str | None = None, port: int | None = None, with_http: bool = True) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s", stream=sys.stdout)
    STATE.load()
    cert, key = generate_self_signed_cert(C.APP_CFG.cert_dir)
    httpd = ThreadingHTTPServer((host or C.APP_CFG.host, port or C.APP_CFG.port), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    log.info("HTTPS 已启动: https://%s:%d", host or C.APP_CFG.host, port or C.APP_CFG.port)
    log.info("演示账号: admin/Admin@2026  analyst/Analyst@2026  viewer/Viewer@2026")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("收到中断，正在退出")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    run()
