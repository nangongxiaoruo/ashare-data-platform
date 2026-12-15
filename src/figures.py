"""用 Pillow 手工绘制报告图表（环境无 matplotlib）。

产出 reports/figures/*.png：
    fig_market.png        指数与等权组合累计收益
    fig_distribution.png  日收益分布
    fig_equity.png        风险预算组合 vs 等权基准
    fig_roc.png           模型 ROC
    fig_importance.png    因子重要性
    fig_ic.png            因子 IC 均值
    fig_risk.png          风险收益散点（按聚类着色）
    fig_corr.png          40 只股票相关系数热力图
    fig_arch.png          系统安全架构示意图
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import config as C

log = logging.getLogger("figures")

FONT = Path("C:/Windows/Fonts/msyh.ttc")
FONT_BOLD = Path("C:/Windows/Fonts/msyhbd.ttc")
INK = (31, 41, 55)
MUTED = (107, 114, 128)
GRID = (226, 232, 240)
BLUE = (47, 109, 246)
RED = (220, 57, 57)
GREEN = (5, 150, 105)
AMBER = (217, 119, 6)
PURPLE = (124, 58, 237)
SLATE = (148, 163, 184)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    p = FONT_BOLD if bold else FONT
    if p.exists():
        return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi <= lo:
        hi = lo + 1
    span = hi - lo
    raw = span / max(1, n - 1)
    mag = 10 ** __import__("math").floor(__import__("math").log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if span / step <= n:
            break
    start = __import__("math").floor(lo / step) * step
    ticks, v = [], start
    while v <= hi + step * 0.5:
        ticks.append(round(v, 10))
        v += step
    return ticks


class Chart:
    def __init__(self, w: int, h: int, title: str = "", pad: tuple[int, int, int, int] = (92, 100, 40, 72)) -> None:
        self.w, self.h = w, h
        self.img = Image.new("RGB", (w, h), "white")
        self.d = ImageDraw.Draw(self.img)
        self.l, self.t, self.r, self.b = pad
        self.title = title
        self.xmin, self.xmax, self.ymin, self.ymax = 0.0, 1.0, 0.0, 1.0
        self._legend: list[tuple[str, tuple[int, int, int], str]] = []

    # 坐标映射
    def px(self, x: float) -> float:
        return self.l + (x - self.xmin) / (self.xmax - self.xmin or 1) * (self.w - self.l - self.r)

    def py(self, y: float) -> float:
        return self.h - self.b - (y - self.ymin) / (self.ymax - self.ymin or 1) * (self.h - self.t - self.b)

    def set_range(self, xmin, xmax, ymin, ymax) -> "Chart":
        self.xmin, self.xmax, self.ymin, self.ymax = xmin, xmax, ymin, ymax
        return self

    def axes(self, xticks: list[float] | None = None, yticks: list[float] | None = None,
             xfmt=str, yfmt=str, xlabel: str = "", ylabel: str = "", show_y: bool = True) -> "Chart":
        if self.title:
            self.d.text((self.l, 18), self.title, font=font(26, True), fill=INK)
        yticks = yticks if yticks is not None else nice_ticks(self.ymin, self.ymax)
        for v in yticks:
            y = self.py(v)
            self.d.line([(self.l, y), (self.w - self.r, y)], fill=GRID, width=1)
            if show_y:
                self.d.text((self.l - 12, y), yfmt(v), font=font(18), fill=MUTED, anchor="rm")
        if xticks is None:
            xticks = nice_ticks(self.xmin, self.xmax, 6)
        for v in xticks:
            x = self.px(v)
            self.d.line([(x, self.t), (x, self.h - self.b)], fill=(248, 250, 252), width=1)
            self.d.text((x, self.h - self.b + 10), xfmt(v), font=font(18), fill=MUTED, anchor="ma")
        self.d.line([(self.l, self.h - self.b), (self.w - self.r, self.h - self.b)], fill=(203, 213, 225), width=2)
        self.d.line([(self.l, self.t), (self.l, self.h - self.b)], fill=(203, 213, 225), width=2)
        if xlabel:
            self.d.text(((self.l + self.w - self.r) / 2, self.h - 26), xlabel, font=font(18), fill=MUTED, anchor="ma")
        if ylabel:
            f = font(18)
            tw = int(self.d.textlength(ylabel, font=f)) + 8
            layer = Image.new("RGBA", (tw, 26), (0, 0, 0, 0))
            ImageDraw.Draw(layer).text((4, 3), ylabel, font=f, fill=MUTED)
            layer = layer.rotate(90, expand=True)
            self.img.paste(layer, (14, int((self.t + self.h - self.b - layer.height) / 2)), layer)
        return self

    def line(self, xs, ys, color=BLUE, width=3, dash: int = 0, name: str | None = None, area: bool = False) -> "Chart":
        pts = [(self.px(x), self.py(y)) for x, y in zip(xs, ys) if y is not None]
        if not pts:
            return self
        if area:
            base = self.py(max(self.ymin, 0))
            poly = pts + [(pts[-1][0], base), (pts[0][0], base)]
            overlay = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            od.polygon(poly, fill=color + (38,))
            self.img = Image.alpha_composite(self.img.convert("RGBA"), overlay).convert("RGB")
            self.d = ImageDraw.Draw(self.img)
        if dash:
            for i in range(0, len(pts) - 1, 2):
                self.d.line([pts[i], pts[i + 1]], fill=color, width=width)
        else:
            self.d.line(pts, fill=color, width=width, joint="curve")
        if name:
            self._legend.append((name, color, "dash" if dash else "line"))
        return self

    def bars(self, xs, heights, color=BLUE, width_ratio: float = 0.6, name: str | None = None) -> "Chart":
        if not heights:
            return self
        step = (self.xmax - self.xmin) / max(1, len(heights))
        bw = step * width_ratio
        for i, hv in enumerate(heights):
            if hv is None:
                continue
            x0, x1 = self.xmin + step * i + (step - bw) / 2, self.xmin + step * i + (step + bw) / 2
            y0, y1 = self.py(0), self.py(hv)
            self.d.rectangle([self.px(x0), min(y0, y1), self.px(x1), max(y0, y1)], fill=color)
        if name:
            self._legend.append((name, color, "bar"))
        return self

    def hbars(self, labels, values, colors=None, name: str | None = None, signed: bool = False,
              value_x: float | None = None) -> "Chart":
        n = len(values)
        if not n:
            return self
        row = (self.h - self.t - self.b) / n
        if signed:
            mx = max(max(abs(v) for v in values), 1e-9)
            origin = self.px(0)
            span = (self.w - self.l - self.r - 60) / 2
            for i, (lab, v) in enumerate(zip(labels, values)):
                y = self.t + row * (i + 0.5)
                self.d.text((self.l - 12, y), lab, font=font(18), fill=INK, anchor="rm")
                x1 = origin + (v / mx) * span
                col = colors[i] if isinstance(colors, list) else (colors or BLUE)
                self.d.rectangle([min(origin, x1), y - row * 0.3, max(origin, x1), y + row * 0.3], fill=col)
                tx = value_x if value_x is not None else x1 + (8 if v >= 0 else -8)
                anchor = "rm" if (value_x is not None or v < 0) else "lm"
                self.d.text((tx, y), f"{v:+.4f}", font=font(16), fill=MUTED, anchor=anchor)
            self.d.line([(origin, self.t), (origin, self.h - self.b)], fill=(203, 213, 225), width=2)
            return self
        mx = max(max(values), 1e-9)
        for i, (lab, v) in enumerate(zip(labels, values)):
            y = self.t + row * (i + 0.5)
            self.d.text((self.l - 12, y), lab, font=font(18), fill=INK, anchor="rm")
            w = (v / mx) * (self.w - self.l - self.r - 60)
            col = colors[i] if isinstance(colors, list) else (colors or BLUE)
            self.d.rectangle([self.l, y - row * 0.3, self.l + max(2, w), y + row * 0.3], fill=col)
            self.d.text((self.l + w + 8, y), f"{v:.3f}", font=font(17), fill=MUTED, anchor="lm")
        return self

    def scatter(self, xs, ys, color=BLUE, r: int = 6) -> "Chart":
        for x, y in zip(xs, ys):
            cx, cy = self.px(x), self.py(y)
            self.d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
        return self

    def heatmap(self, matrix, labels=None, lo=-0.2, hi=1.0) -> "Chart":
        n = len(matrix)
        size = min(self.w - self.l - self.r, self.h - self.t - self.b)
        cell = size / n
        for i in range(n):
            for j in range(n):
                v = max(lo, min(hi, matrix[i][j]))
                t = (v - lo) / (hi - lo)
                if v >= 0:
                    col = (int(255 - t * 180), int(250 - t * 210), int(255 - t * 120))
                else:
                    col = (int(250 - t * 120), int(250 - t * 200), int(255))
                x0 = self.l + j * cell
                y0 = self.t + i * cell
                self.d.rectangle([x0, y0, x0 + cell, y0 + cell], fill=col)
        # 颜色条
        bar_x = self.l + size + 16
        for k in range(0, 101, 2):
            t = 1 - k / 100
            if t >= (0 - lo) / (hi - lo):
                msg = (int(255 - t * 180), int(250 - t * 210), int(255 - t * 120))
                col = msg
            else:
                col = (int(250 - (1 - t) * 120), int(250 - (1 - t) * 200), int(255))
            y = self.t + k / 100 * size
            self.d.line([(bar_x, y), (bar_x + 14, y)], fill=col, width=3)
        self.d.text((bar_x + 6, self.t - 10), f"{hi:.1f}", font=font(16), fill=MUTED, anchor="ma")
        self.d.text((bar_x + 6, self.t + size + 18), f"{lo:.1f}", font=font(16), fill=MUTED, anchor="ma")
        return self

    def legend(self, x: int | None = None, y: int = 62) -> "Chart":
        """图例画在标题与绘图区之间的横排空白带里，避免压住曲线。"""
        if not self._legend:
            return self
        x = x if x is not None else self.l
        for i, (name, color, kind) in enumerate(self._legend):
            xx = x + i * 230
            yy = y
            if kind == "bar":
                self.d.rectangle([xx, yy - 7, xx + 20, yy + 7], fill=color)
            else:
                self.d.line([(xx, yy), (xx + 22, yy)], fill=color, width=5)
            self.d.text((xx + 30, yy), name, font=font(18), fill=INK, anchor="lm")
        return self

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.img.save(path, "PNG")

    # 便捷文本框
    def box(self, x0, y0, x1, y1, text, fill=(239, 246, 255), outline=BLUE, fs=18, bold=False) -> None:
        self.d.rounded_rectangle([x0, y0, x1, y1], radius=10, fill=fill, outline=outline, width=2)
        lines = text.split("\n")
        total = len(lines) * (fs + 8)
        cy = (y0 + y1) / 2 - total / 2 + fs / 2
        for ln in lines:
            self.d.text(((x0 + x1) / 2, cy), ln, font=font(fs, bold), fill=INK, anchor="ma")
            cy += fs + 8

    def arrow(self, x0, y0, x1, y1, text: str = "", color=MUTED) -> None:
        self.d.line([(x0, y0), (x1, y1)], fill=color, width=2)
        import math

        ang = math.atan2(y1 - y0, x1 - x0)
        for d in (0.5, -0.5):
            self.d.line([(x1, y1), (x1 - 14 * math.cos(ang - d), y1 - 14 * math.sin(ang - d))], fill=color, width=2)
        if text:
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            f = font(16)
            tw = self.d.textlength(text, font=f)
            self.d.rectangle([mx - tw / 2 - 5, my - 13, mx + tw / 2 + 5, my + 13], fill="white")
            self.d.text((mx, my), text, font=f, fill=color, anchor="mm")


def _load(name: str) -> dict:
    return json.loads((C.REPORTS / name).read_text(encoding="utf-8"))


def fig_market(ana: dict) -> None:
    m = ana["market"]
    xs = list(range(len(m["dates"])))
    c = Chart(1500, 720, "图 2  沪深300 与等权组合累计收益（2021-11 至 2026-12）")
    lo = min(min(m["benchmark_cum"]), min(x for x in m["equal_weight_cum"] if x is not None))
    hi = max(max(m["benchmark_cum"]), max(x for x in m["equal_weight_cum"] if x is not None))
    c.set_range(0, len(xs) - 1, min(0, lo) * 1.05, hi * 1.05)
    ticks = [i for i in range(0, len(xs), max(1, len(xs) // 6))]
    c.axes(xticks=ticks, xfmt=lambda i: m["dates"][int(i)][:7], yfmt=lambda v: f"{v * 100:.0f}%")
    c.line(xs, m["benchmark_cum"], BLUE, 3, name="沪深300")
    c.line(xs, m["equal_weight_cum"], RED, 3, name="等权组合")
    c.legend()
    c.save(C.FIGURES / "fig_market.png")


def fig_distribution(ana: dict) -> None:
    d = ana["distribution"]
    bins, counts = d["bins"], d["counts"]
    c = Chart(1500, 700, "图 3  全样本日收益率分布（% ）")
    c.set_range(bins[0], bins[-1], 0, max(counts) * 1.12)
    c.axes(yfmt=lambda v: f"{v / 1000:.0f}k" if v >= 1000 else f"{v:.0f}", xfmt=lambda v: f"{v:.0f}%", ylabel="日均股票数（只）")
    c.bars(list(range(len(counts))), counts, BLUE)
    c.d.text((c.w - c.r - 10, 40), f"均值 {d['mean_pct']:.3f}%  标准差 {d['std_pct']:.3f}%", font=font(18), fill=MUTED, anchor="ra")
    c.d.text((c.w - c.r - 10, 64), f"偏度 {d['skew']:.2f}  峰度 {d['kurt']:.1f}  VaR95 {d['var95_pct']:.2f}%", font=font(18), fill=MUTED, anchor="ra")
    c.save(C.FIGURES / "fig_distribution.png")


def fig_equity(mod: dict) -> None:
    e = mod["equity"]
    xs = list(range(len(e["dates"])))
    c = Chart(1500, 700, "图 9  风险预算组合与等权基准累计收益（样本外）")
    c.set_range(0, len(xs) - 1, min(min(e["strategy"]), min(e["benchmark"])) * 100 - 5, max(e["strategy"] + e["benchmark"]) * 100 + 5)
    c.axes(xticks=[i for i in range(0, len(xs), max(1, len(xs) // 6))], xfmt=lambda i: e["dates"][int(i)], yfmt=lambda v: f"{v:.0f}%")
    c.line(xs, [v * 100 for v in e["strategy"]], BLUE, 3, name="风险预算组合", area=True)
    c.line(xs, [v * 100 for v in e["benchmark"]], SLATE, 3, dash=1, name="等权基准")
    c.legend()
    c.save(C.FIGURES / "fig_equity.png")


def fig_roc(mod: dict) -> None:
    r = mod["roc"]
    c = Chart(1000, 800, "图 7  高波动识别模型 ROC 曲线")
    c.set_range(0, 1, 0, 1)
    c.axes(xticks=[i / 5 for i in range(6)], yticks=[i / 5 for i in range(6)], xfmt=lambda v: f"{v:.0%}", yfmt=lambda v: f"{v:.0%}", xlabel="假阳性率 FPR", ylabel="真阳性率 TPR")
    c.line([0, 1], [0, 1], SLATE, 2, dash=1, name="随机基线")
    c.line(r["fpr"], r["tpr"], BLUE, 3, name=f"ROC（AUC={mod['metrics']['auc']:.4f}）")
    c.legend()
    c.save(C.FIGURES / "fig_roc.png")


def fig_importance(mod: dict) -> None:
    items = mod["importance"]
    labels = [i["name"] for i in items][::-1]
    vals = [i["value"] for i in items][::-1]
    c = Chart(1100, 760, "图 8  逻辑回归各因子重要性（跨折平均 |系数| 归一化）", pad=(160, 100, 80, 72))
    c.set_range(0, 1, 0, len(vals))
    c.axes(xticks=[0, 0.2, 0.4, 0.6, 0.8, 1.0], xfmt=lambda v: f"{v:.1f}", show_y=False)
    c.hbars(labels, vals, BLUE)
    c.save(C.FIGURES / "fig_importance.png")


def fig_ic(ana: dict) -> None:
    items = sorted(ana["factor_ic"], key=lambda x: x["mean_ic"])
    labels = [i["factor"] for i in items]
    vals = [i["mean_ic"] for i in items]
    c = Chart(1100, 760, "图 6  因子日频 Rank IC 均值（2021-11 至 2026-12）", pad=(140, 100, 110, 72))
    mx = max(abs(v) for v in vals) * 1.1 or 1
    c.set_range(-mx, mx, 0, len(vals))
    c.axes(xticks=nice_ticks(-mx, mx, 5), xfmt=lambda v: f"{v:.3f}", show_y=False)
    colors = [RED if v < 0 else GREEN for v in vals]
    c.hbars(labels, vals, colors, signed=True, value_x=c.w - 18)
    c.save(C.FIGURES / "fig_ic.png")


def fig_risk(ana: dict) -> None:
    """风险-收益散点：用聚类结果着色，展示类间差异。"""
    palette = [BLUE, RED, GREEN, AMBER, PURPLE, SLATE]
    c = Chart(1400, 760, "图 4  个股年化波动率与年化收益（按 KMeans 聚类着色）")
    risks = ana["risk_table"]
    clusters = ana["clusters"]
    cmap = {}
    for cl in clusters:
        for m in cl["members"]:
            cmap[m["code"]] = cl["cluster"]
    xs = [r["ann_vol"] * 100 for r in risks]
    ys = [r["ann_ret"] * 100 for r in risks]
    c.set_range(min(xs) - 2, max(xs) + 2, min(ys) - 5, max(ys) + 5)
    c.axes(yfmt=lambda v: f"{v:.0f}%", xfmt=lambda v: f"{v:.0f}%", xlabel="年化波动率", ylabel="年化收益率")
    for cl in clusters:
        codes = {m["code"] for m in cl["members"]}
        px = [r["ann_vol"] * 100 for r in risks if r["code"] in codes]
        py = [r["ann_ret"] * 100 for r in risks if r["code"] in codes]
        c.scatter(px, py, palette[cl["cluster"] % len(palette)], 5)
        c._legend.append((f"类{cl['cluster']}（{cl['size']} 只）", palette[cl["cluster"] % len(palette)], "line"))
    c.legend()
    c.save(C.FIGURES / "fig_risk.png")


def _corr_color(v: float, lo: float = -0.2, hi: float = 1.0) -> tuple[int, int, int]:
    """白-红发散色：0 附近接近白，正相关越强越红，负相关偏蓝。"""
    v = max(lo, min(hi, v))
    if v >= 0:
        t = v / hi
        return (int(255 - t * 20), int(255 - t * 205), int(255 - t * 210))
    t = v / lo
    return (int(255 - t * 150), int(255 - t * 120), int(255 - t * 30))


def fig_corr(ana: dict) -> None:
    corr = ana["correlation"]
    mat, names = corr["matrix"], corr["names"]
    n = len(mat)
    c = Chart(1120, 960, "", pad=(0, 0, 0, 0))
    c.d = ImageDraw.Draw(c.img)
    c.d.text((40, 26), "图 5  40 只权重股日收益相关系数矩阵", font=font(26, True), fill=INK)
    left, top, size = 130, 110, 780
    cell = size / n
    for i in range(n):
        for j in range(n):
            x0, y0 = left + j * cell, top + i * cell
            c.d.rectangle([x0, y0, x0 + cell + 1, y0 + cell + 1], fill=_corr_color(mat[i][j]))
    c.d.rectangle([left, top, left + size, top + size], outline=(203, 213, 225), width=2)
    for k in range(0, n, 5):
        c.d.text((left - 10, top + k * cell + cell / 2), names[k], font=font(15), fill=MUTED, anchor="rm")
        c.d.text((left + k * cell + cell / 2, top + size + 8), names[k], font=font(15), fill=MUTED, anchor="ma")
    # 渐变色条
    bar_x = left + size + 24
    for k in range(200):
        v = 1.0 - k / 199 * 1.2
        y = top + k / 200 * size
        c.d.line([(bar_x, y), (bar_x + 18, y)], fill=_corr_color(v), width=4)
    for v in (1.0, 0.5, 0.0, -0.2):
        y = top + (1.0 - v) / 1.2 * size
        c.d.text((bar_x + 26, y), f"{v:+.1f}", font=font(15), fill=MUTED, anchor="lm")
    c.save(C.FIGURES / "fig_corr.png")


def fig_arch() -> None:
    c = Chart(1500, 900, "", pad=(0, 0, 0, 0))
    c.d = ImageDraw.Draw(c.img)
    c.d.text((50, 34), "图 1  系统安全架构与数据流", font=font(28, True), fill=INK)
    b, a = c.box, c.arrow
    b(40, 120, 320, 215, "东方财富公开接口\n(HTTPS)", fill=(248, 250, 252), outline=SLATE)
    b(380, 120, 690, 215, "采集层 crawler.py\n令牌桶限流 / 重试 / 断点续爬")
    b(750, 120, 1040, 215, "质量闸门 quality.py\n8 类校验 + 覆盖率")
    b(1100, 120, 1450, 215, "特征工程 preprocess.py\n10 个因子 + 截面标准化")
    a(320, 167, 376, 167, "JSON")
    a(690, 167, 746, 167, "panel")
    a(1040, 167, 1096, 167, "因子")

    b(380, 330, 690, 425, "密钥体系 KeyManager\nKEK 包裹 DEK（HKDF）", fill=(236, 253, 245), outline=GREEN)
    b(750, 330, 1040, 425, "安全存储 SecureStore\nAES-256-GCM 字段级加密", fill=(236, 253, 245), outline=GREEN)
    b(1100, 330, 1450, 425, "审计日志 AuditLog\nSHA-256 哈希链", fill=(236, 253, 245), outline=GREEN)
    a(690, 377, 746, 377, "DEK")

    b(380, 540, 690, 635, "权限分级\nviewer / analyst / admin")
    b(750, 540, 1040, 635, "Web 服务 server.py\nHTTPS + JWT + RBAC")
    b(1100, 540, 1450, 635, "浏览器互动看板\nSVG 图表 / 角色切换")
    a(895, 425, 895, 536, "密文")
    a(690, 587, 746, 587, "JWT")
    a(1040, 587, 1096, 587, "TLS")

    b(380, 730, 690, 825, "脱敏展示 138****8000\n假名化 HMAC", fill=(255, 251, 235), outline=AMBER)
    b(750, 730, 1040, 825, "限流 120 次/分 + 登录锁定\n错误不回显堆栈", fill=(255, 251, 235), outline=AMBER)
    b(1100, 730, 1450, 825, "传输加密 RSA-OAEP\n敏感字段二次加密", fill=(255, 251, 235), outline=AMBER)
    a(530, 635, 530, 726, "")
    a(895, 635, 895, 726, "")
    a(1275, 635, 1275, 726, "")
    c.save(C.FIGURES / "fig_arch.png")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    C.FIGURES.mkdir(parents=True, exist_ok=True)
    ana = _load("analysis_report.json")
    mod = _load("model_report.json")
    fig_market(ana)
    fig_distribution(ana)
    fig_equity(mod)
    fig_roc(mod)
    fig_importance(mod)
    fig_ic(ana)
    fig_risk(ana)
    fig_corr(ana)
    fig_arch()
    for p in sorted(C.FIGURES.glob("*.png")):
        log.info("已生成 %s (%.0f KB)", p.name, p.stat().st_size / 1024)


if __name__ == "__main__":
    main()
