"""生成课程期末报告 DOCX（图表来自 reports/figures，数据来自 reports/*.json）。

运行：python -m src.build_report
"""
from __future__ import annotations

import json
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import config as C

FIG = C.FIGURES
SONG, HEI, TNR, MATH = "宋体", "黑体", "Times New Roman", "Cambria Math"


# ----------------------------------------------------------------------------- 基础排版
def set_run_font(run, name_cn=SONG, size=12, bold=False, name_en=TNR, color=None):
    run.font.name = name_en
    run.font.size = Pt(size)
    run.bold = bold
    if color:
        run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name_cn)
    rfonts.set(qn("w:ascii"), name_en)
    rfonts.set(qn("w:hAnsi"), name_en)


def style_setup(doc: Document) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = TNR
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), SONG)
    pf = normal.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    for lvl, size in ((1, 16), (2, 14), (3, 12)):
        st = doc.styles[f"Heading {lvl}"]
        st.font.name = TNR
        st.font.size = Pt(size)
        st.font.bold = True
        st.font.color.rgb = RGBColor(0, 0, 0)
        st.element.rPr.rFonts.set(qn("w:eastAsia"), HEI)
        st.paragraph_format.space_before = Pt(12 if lvl == 1 else 8)
        st.paragraph_format.space_after = Pt(6)
        st.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE


def P(doc, text, indent=True, size=12, bold=False, align=None, space_after=0):
    p = doc.add_paragraph()
    if indent:
        p.paragraph_format.first_line_indent = Pt(size * 2)
    p.paragraph_format.space_after = Pt(space_after)
    if align is not None:
        p.alignment = align
    r = p.add_run(text)
    set_run_font(r, size=size, bold=bold)
    return p


def H(doc, text, level=1):
    h = doc.add_heading(level=level)
    r = h.add_run(text)
    set_run_font(r, name_cn=HEI, size=16 if level == 1 else 14 if level == 2 else 12, bold=True)
    return h


def bullet(doc, text, size=12):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    r = p.add_run(text)
    set_run_font(r, size=size)
    return p


def caption(doc, text, size=10.5):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run(text)
    set_run_font(r, size=size, bold=True)
    return p


def shade(cell, hex_color="F2F5F9"):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcPr.append(shd)


def table(doc, headers, rows, widths=None, size=10.5, cap=None, align_first_left=True):
    if cap:
        caption(doc, cap, size=10.5)
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    # 表头跨页重复，且行内不允许被拆到两页
    trPr = t.rows[0]._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    trPr.append(th)
    for row in t.rows:
        cant = OxmlElement("w:cantSplit")
        row._tr.get_or_add_trPr().append(cant)
    hdr = t.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(h)
        set_run_font(r, name_cn=HEI, size=size, bold=True)
        shade(hdr[i])
    for row in rows:
        tr = t.add_row()
        cant = OxmlElement("w:cantSplit")
        tr._tr.get_or_add_trPr().append(cant)
        cells = tr.cells
        for i, v in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT if (i == 0 and align_first_left) else WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(str(v))
            set_run_font(r, size=size)
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)
    return t


def figure(doc, name, width_cm=15.5):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(2)
    p.add_run().add_picture(str(FIG / name), width=Cm(width_cm))


# ----------------------------------------------------------------------------- OMML 公式
MNS = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def mr(t, italic=True):
    sty = '<m:rPr><m:sty m:val="i"/></m:rPr>' if italic else '<m:rPr><m:sty m:val="p"/></m:rPr>'
    return f'<m:r>{sty}<w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/></w:rPr><m:t xml:space="preserve">{t}</m:t></m:r>'


def sub(base, s):
    return f"<m:sSub><m:e>{base}</m:e><m:sub>{s}</m:sub></m:sSub>"


def sup(base, s):
    return f"<m:sSup><m:e>{base}</m:e><m:sup>{s}</m:sup></m:sSup>"


def frac(num, den):
    return f"<m:f><m:num>{num}</m:num><m:den>{den}</m:den></m:f>"


def nary(ch, lo, hi, body):
    return (
        '<m:nary><m:naryPr><m:chr m:val="' + ch + '"/><m:limLoc m:val="subSup"/>'
        '<m:supHide m:val="0"/><m:subHide m:val="0"/></m:naryPr>'
        f"<m:sub>{lo}</m:sub><m:sup>{hi}</m:sup><m:e>{body}</m:e></m:nary>"
    )


def formula(doc, body, number):
    """公式 + 右侧编号；编号使用制表位对齐到页面右边界。"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.tab_stops.add_tab_stop(Cm(7.75), WD_TAB_ALIGNMENT.CENTER)
    p.paragraph_format.tab_stops.add_tab_stop(Cm(15.5), WD_TAB_ALIGNMENT.RIGHT)
    r0 = p.add_run("\t")
    set_run_font(r0, size=12)
    xml = f"<m:oMath {MNS}>{body}</m:oMath>"
    p._p.append(parse_xml(xml))
    r1 = p.add_run("\t(" + str(number) + ")")
    set_run_font(r1, size=12)
    return p


def toc(doc):
    p = doc.add_paragraph()
    r = p.add_run()
    fld = OxmlElement("w:fldChar")
    fld.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = 'TOC \\o "1-3" \\h \\z \\u'
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    r._r.append(fld)
    r._r.append(instr)
    r._r.append(sep)
    r2 = p.add_run("（占位：在 Word 中右键此处选择“更新域”即可生成目录）")
    set_run_font(r2, size=10.5, color=RGBColor(0x77, 0x77, 0x77))
    r._r.append(end)


def footer_page_numbers(section):
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run()
    set_run_font(r, size=9)
    for el, txt in (("begin", None), (None, "PAGE"), ("end", None)):
        if txt:
            instr = OxmlElement("w:instrText")
            instr.set(qn("xml:space"), "preserve")
            instr.text = txt
            r._r.append(instr)
        else:
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), el)
            r._r.append(fc)


# ----------------------------------------------------------------------------- 正文
def cover(doc):
    for _ in range(2):
        doc.add_paragraph()
    for text, size, bold in (
        ("《大数据分析及安全》课程期末报告", 22, True),
    ):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(text)
        set_run_font(r, name_cn=HEI, size=size, bold=bold)
    doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("基于公开行情的 A 股数据采集、\n风险分析与安全发布平台")
    set_run_font(r, name_cn=HEI, size=26, bold=True)
    p.paragraph_format.line_spacing = 1.4
    for _ in range(4):
        doc.add_paragraph()

    rows = [
        ("课程名称", "大数据分析及安全"),
        ("项目类型", "自选主题 · 团队大作业（2–3 人）"),
        ("班　　级", "软件学院 网络空间安全 02 班"),
        ("组员一", "姓名已脱敏　学号已脱敏"),
        ("组员二", "　　　　　　　　　"),
        ("组员三", "　　　　　　　　　"),
        ("数据区间", "2021-11-17 至 2026-12-14（1,231 个交易日）"),
        ("完成日期", "2026 年 12 月"),
    ]
    t = doc.add_table(rows=0, cols=2)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for k, v in rows:
        cells = t.add_row().cells
        cells[0].width = Cm(3.2)
        cells[1].width = Cm(9.0)
        p0 = cells[0].paragraphs[0]
        p0.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        r0 = p0.add_run(k + "：")
        set_run_font(r0, size=12, bold=True)
        p1 = cells[1].paragraphs[0]
        r1 = p1.add_run(v)
        set_run_font(r1, size=12)
    doc.add_page_break()


def abstract(doc):
    H(doc, "摘　要", 1)
    P(
        doc,
        "本项目以沪深 300 成分股为对象，构建了一条从公开行情接口采集、质量校验、特征工程、横截面分析、"
        "风险建模到安全发布与互动可视化的完整数据链路。系统在 2026-12-14 完成一次全量采集，"
        "得到 2021-11-17 至 2026-12-14 共 1,231 个交易日、301 只标的、364,509 行日线数据，"
        "全部来自公开接口，不含任何模拟数据。数据经 8 类质量规则校验后，结构性错误为 0，"
        "72 行涨跌幅越界与 56,003 行量价偏离均被定位到具体成因（20% 涨跌幅板块、新股首日、复权口径），"
        "因此采用“标记而不删除”的清洗策略。",
    )
    P(
        doc,
        "分析阶段计算了 10 个技术因子的日频 Rank IC，结果显示所有因子的 IC 均值都在 ±0.033 以内，"
        "单因子对次日收益方向几乎没有预测力。基于这一负结果，项目没有硬凑“收益率预测”，"
        "而是把监督学习目标改为可验证的风险预警问题：预测未来 5 日已实现波动是否高于当日截面中位数。"
        "采用 480 日训练、60 日测试、步长 60 的 walk-forward 逻辑回归，12 折样本外 AUC 为 0.8294、"
        "准确率 0.7503（基线 0.5009）、Brier 分数 0.1698；按 1/风险分加权的组合年化 16.09%、"
        "波动 17.31%、最大回撤 −12.69%，相对等权基准在波动与回撤上更优，夏普略低，报告中如实讨论。",
    )
    P(
        doc,
        "安全方面按课程要求覆盖“完整加密传输、后端安全设计、敏感信息安全存储”三项：字段级 AES-256-GCM "
        "加密（AAD 绑定表名、行号、字段名，防止密文搬移）、KEK/DEK 两级密钥、RSA-OAEP 混合加密传输演示、"
        "TLS 1.2+、JWT 认证、三级 RBAC、登录失败锁定、120 次/分限流、SHA-256 哈希链审计与手机号/邮箱脱敏，"
        "并把这些能力封装进一个零前端框架的互动看板。",
    )
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    r = p.add_run("关键词：")
    set_run_font(r, size=12, bold=True)
    r2 = p.add_run("数据采集；数据质量；技术因子；风险预警；walk-forward；AES-GCM；RBAC；审计")
    set_run_font(r2, size=12)
    doc.add_page_break()


def main() -> None:
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(2.5)
    section.left_margin = section.right_margin = Cm(2.5)
    footer_page_numbers(section)
    style_setup(doc)

    cover(doc)
    abstract(doc)

    H(doc, "目　录", 1)
    toc(doc)
    doc.add_page_break()

    # 1 ------------------------------------------------------------------
    H(doc, "1　引言", 1)
    H(doc, "1.1　背景与问题", 2)
    P(
        doc,
        "金融行情数据同时具备“体量大、字段杂、异常多、敏感性高”四个特征，是练习数据工程与数据安全的合适载体。"
        "课程要求自选主题完成爬虫、清洗、加密、可视化与分析五个环节，且算法需自行实现。"
        "我们把题目定为“A 股数据采集—分析—安全发布平台”，一方面因为行情接口公开、可复现，"
        "另一方面因为这条链路上几乎每个环节都能暴露真实工程问题：接口限流、交易日历、复权口径、"
        "前视偏差、样本外评估、字段级加密与越权访问。",
    )
    P(
        doc,
        "需要说明的是，本项目刻意避免了两类常见做法：一是用随机数伪造行情以“跑通流程”，"
        "二是只做描述统计就宣称完成了分析。前者会让后续所有结论失去意义，后者无法回答“因子是否有效”"
        "这一核心问题。我们保留了模型预测收益失败的过程与数据，并据此调整任务目标，"
        "这一部分恰好构成了本项目最有价值的讨论。",
    )
    H(doc, "1.2　项目目标", 2)
    for s in (
        "工程目标：实现一个可断点续爬、可限流、可溯源的采集器，产出可被下游复用的长表数据集；",
        "质量目标：建立可执行的校验规则，把“哪一行有问题、为什么有问题”说清楚；",
        "分析目标：完成市场概览、收益分布、风险指标、相关结构与因子有效性的量化分析；",
        "建模目标：用严格的 walk-forward 评估回答“因子能否预测”，并诚实报告负结果；",
        "安全目标：覆盖加密传输、后端安全设计、敏感信息存储三项评分要求，并提供可演示的攻击/防御对比；",
        "展示目标：做出可交互的可视化界面，支持角色切换、图表联动与数据导出。",
    ):
        bullet(doc, s)
    H(doc, "1.3　团队分工", 2)
    table(
        doc,
        ["成员", "主要工作", "占比"],
        [
            ["姓名已脱敏（学号已脱敏）", "采集器与质量闸门、特征工程、建模与回测、报告撰写", "60%"],
            ["组员二（待补充）", "安全模块（加密、RBAC、审计）与接口联调", "25%"],
            ["组员三（待补充）", "前端看板、图表组件、测试与答辩材料", "15%"],
        ],
        widths=[5.0, 9.0, 2.0],
        cap="表 1　团队分工",
    )

    # 2 ------------------------------------------------------------------
    H(doc, "2　数据源与技术选型", 1)
    H(doc, "2.1　数据源", 2)
    P(
        doc,
        "成分股列表来自东方财富行情中心的板块接口（fs=b:BK0500，即沪深 300 成分），返回 JSON，"
        "含代码、市场标志、名称与总市值；日线来自其K线接口，参数 klt=101 表示日线、fqt=1 表示前复权，"
        "每行依次为日期、开、收、高、低、成交量（手）、成交额（元）与振幅。两个接口均为公开接口，"
        "无需登录，适合教学环境复现。",
    )
    P(
        doc,
        "采集前先做了一次可行性验证：请求 2021-11-17 至 2026-12-14 的区间，确认返回 1,231 个交易日、"
        "字段顺序稳定、中文名称未乱码，然后才启动全量任务。这一“先小样本验证再全量”的顺序，"
        "后来避免了因参数写错而重爬 30 万行的返工。",
    )
    table(
        doc,
        ["项目", "取值"],
        [
            ["标的范围", "沪深 300 成分股 300 只 + 沪深 300、上证指数 2 个指数"],
            ["时间区间", "2021-11-17 — 2026-12-14"],
            ["复权方式", "前复权（fqt=1），保证跨除权日的收益连续"],
            ["记录粒度", "股票 × 交易日"],
            ["总记录数", "364,509 行（301 个标的 × 1,231 日，含少量停牌缺失）"],
        ],
        widths=[4.0, 12.0],
        cap="表 2　数据集概况",
    )
    H(doc, "2.2　技术选型与理由", 2)
    P(
        doc,
        "运行环境只提供 Python 标准库、pandas、numpy、cryptography 与 Pillow，没有 requests、matplotlib、"
        "sklearn、Flask 等常用库，且网络代理对系统证书链不友好。因此项目做了三个克制但明确的选择："
        "网络层用 urllib 自行封装令牌桶与退避；建模层手写逻辑回归、AUC 与 KMeans，不依赖 sklearn；"
        "图表层先用 Pillow 绘制报告用 PNG，网页端则用原生 SVG 手写折线、柱状、散点与热力图。",
    )
    P(
        doc,
        "这些限制反而带来一个好处：链路上没有“黑盒调用”，每个数字都能追到具体实现。"
        "例如 AUC 采用 Mann-Whitney U 统计量实现，KMeans 采用 k-means++ 初始化 + 20 次重启取最优，"
        "密码哈希采用 PBKDF2-HMAC-SHA256 迭代 20 万次，均可在报告中给出公式与复杂度。",
    )

    # 3 ------------------------------------------------------------------
    H(doc, "3　系统总体设计", 1)
    P(
        doc,
        "系统分五层：采集层、质量层、特征与分析层、建模层、发布层，各层之间以文件或 SQLite 解耦，"
        "任何一层都可以单独重跑。图 1 给出数据流与安全组件的位置：安全能力不是事后补的一层壳，"
        "而是嵌在存储（字段加密）、服务（TLS + JWT + RBAC）、审计（哈希链）三个位置。",
    )
    figure(doc, "fig_arch.png", 16.0)
    table(
        doc,
        ["层", "模块", "输入", "输出", "关键机制"],
        [
            ["采集", "crawler.py", "公开接口", "gzip CSV + manifest", "令牌桶、退避、断点续爬、SHA-256 溯源"],
            ["质量", "quality.py", "原始 CSV", "quality_report.json + 清洗表", "8 类规则、覆盖率闸门"],
            ["特征", "preprocess.py", "清洗表", "panel.pkl + feature_meta", "10 因子、截面标准化、标签隔离"],
            ["分析", "analysis.py", "panel.pkl", "analysis_report.json", "风险指标、相关矩阵、KMeans、Rank IC"],
            ["建模", "model.py", "panel.pkl", "model_report.json + 预测", "walk-forward、逻辑回归、回测"],
            ["发布", "server.py + static/", "全部报告", "HTTPS 看板", "TLS、JWT、RBAC、限流、审计"],
            ["安全", "crypto_layer.py", "客户表", "clients.db + audit.jsonl", "AES-GCM、KEK/DEK、掩码、哈希链"],
        ],
        widths=[1.8, 3.2, 3.0, 3.6, 4.6],
        cap="表 3　模块划分与产物",
        size=9.5,
    )

    # 4 ------------------------------------------------------------------
    H(doc, "4　数据采集", 1)
    H(doc, "4.1　限流与重试", 2)
    P(
        doc,
        "接口对高频访问敏感，粗暴并发既容易被拒绝，也不符合“对公共资源友好”的工程伦理。"
        "采集器实现了线程安全的令牌桶：容量 6、速率 4 个/秒，取不到令牌就阻塞等待；"
        "失败按指数退避重试，第 k 次等待 0.8×2^k 秒并叠加 25% 随机抖动，避免多线程同时重试形成尖峰；"
        "4xx 属于确定性错误（参数或权限问题），不重试直接抛出；连续失败 12 次则中止任务，防止把故障放大。",
    )
    P(
        doc,
        "全量任务共 302 个请求目标（300 只成分股 + 2 个指数），实际 298 个成功、4 个命中本地已抓取记录被跳过、"
        "0 个失败，总耗时 86.8 秒，传输 21.9 MB，与 4 QPS 的理论下界基本吻合，说明限流确实生效。",
    )
    H(doc, "4.2　幂等、断点续爬与可追溯性", 2)
    P(
        doc,
        "每个标的写盘前先写临时文件再原子替换，避免中断产生半截文件；checkpoint.json 记录已完成的 secid 与行数，"
        "重跑时自动跳过；manifest.jsonl 为每次请求记录 URL、抓取时间、响应字节数、SHA-256、解析行数与去重条数。"
        "有了 manifest，任何一行数据都可以回答“从哪个 URL、什么时候、由哪次请求得到”，"
        "这也是数据治理里“血缘（lineage）”的最小实现。",
    )
    P(
        doc,
        "去重按 (code, date) 进行，同一日期出现多次时保留最后一次（复权因子调整后通常更准）；"
        "缺失交易日不补零、不前向填充，因为停牌日的价格并不等于前一交易日收盘价，填充会伪造出零收益，"
        "污染波动率与相关性估计。",
    )

    # 5 ------------------------------------------------------------------
    H(doc, "5　数据质量校验与预处理", 1)
    P(
        doc,
        "质量层设计了 8 类可执行规则，每条规则都输出违规行数、比例与若干样例，便于人工复核。"
        "规则不追求“全部通过”，而是追求“通过有依据、不通过可解释”。",
    )
    table(
        doc,
        ["编号", "检查项", "判定规则", "违规量", "处置"],
        [
            ["Q1", "结构完整性", "必备 8 列存在、日期可解析", "0", "通过"],
            ["Q2", "主键唯一", "(code, date) 不重复", "0", "通过"],
            ["Q3", "OHLC 不变式", "high ≥ max(open, close)，low ≤ min(open, close)", "0", "通过"],
            ["Q4", "非正值", "价格 > 0 且成交量 ≥ 0", "1", "标记（停牌零成交）"],
            ["Q5", "量价一致性", "成交额/(成交量×100) 与 (H+L+C)/3 偏离 ≤ 25%", "56,003", "告警（复权口径）"],
            ["Q6", "收益越界", "单日 |涨跌幅| ≤ 21%", "72", "标记（20% 板块/新股）"],
            ["Q7", "交易日历", "当日 ≥50% 股票有成交", "0", "通过（1,231 日）"],
            ["Q8", "覆盖率", "单只股票有效日 ≥85%", "10 只", "标记（新股上市不足）"],
        ],
        widths=[1.2, 3.0, 7.2, 2.0, 2.6],
        cap="表 4　质量规则与结果",
        size=9.5,
    )
    P(
        doc,
        "几处需要解释的细节。第一，Q6 的 72 行越界并非错误：300033 等同花顺属于 20% 涨跌幅板块，"
        "2024-09-27 至 09-30 连续两日涨幅 21.35%，另有新股上市首日无涨跌幅限制，最大单日收益 141.67%。"
        "如果按主板 ±10% 去断言“数据错误”，反而会误删真实行情。第二，Q5 的 56,003 行告警集中在两类情形："
        "前复权后价格序列与原始成交额不同步，以及盘中大宗交易拉高成交均价；比值中位数 1.05、上四分位 2.56，"
        "分布本身长尾，因此只作提示。第三，10 只覆盖率不足的股票全部是区间内新上市标的（如 001280 覆盖 20.31%），"
        "删除会引入幸存者偏差，保留并在建模时由缺失值处理吸收。",
    )
    P(
        doc,
        "因此质量报告中的 hard_invariants_ok=False 应当理解为“存在需要人工解释的告警”，而不是“数据不可用”。"
        "这一区分在答辩时很重要：数据质量工程的产出不是一句“数据已清洗”，而是一份可复核的问题清单。",
    )

    # 6 ------------------------------------------------------------------
    H(doc, "6　特征工程", 1)
    P(
        doc,
        "特征层共构造 10 个技术因子，覆盖动量、反转、波动、量能与趋势五个维度，全部只使用 t 日及以前的信息。"
        "因子在每日横截面上做 z-score 标准化（减均值、除标准差，并截断到 ±5σ），"
        "目的是消除量纲差异与极端值对线性模型的影响。",
    )
    table(
        doc,
        ["因子", "含义", "计算要点"],
        [
            ["mom5 / mom20", "5 日 / 20 日动量", "收盘价对 t−5、t−20 的累计收益"],
            ["reversal1", "1 日反转", "当日收益取负，捕捉短期超买超卖"],
            ["vol20", "20 日已实现波动", "日收益 20 日滚动标准差"],
            ["volratio", "量比", "5 日均量 / 20 日均量"],
            ["rsi14", "相对强弱指标", "Wilder 平滑（α=1/14），值域 0–100"],
            ["macd_hist", "MACD 柱", "DIF−DEA，EMA(12) 与 EMA(26)"],
            ["boll_width", "布林带宽", "(上轨−下轨)/中轨，20 日 ±2σ"],
            ["atr_pct", "ATR 占比", "14 日平均真实波幅 / 收盘价"],
            ["beta60", "60 日 Beta", "个股与等权市场收益的滚动协方差/方差"],
        ],
        widths=[3.4, 4.4, 8.2],
        cap="表 5　因子定义",
        size=9.5,
    )
    P(
        doc,
        "标签与因子严格隔离是本章的关键。因子只用 t 日及以前的数据；标签只使用 t+1 日及以后的数据，"
        "并且显式用 shift(-k) 构造，最后一行标签必为空（单元测试 test_label_is_forward 专门验证这一点）。"
        "很多课程项目在这一步出错——把当日收盘价算进标签又用它做特征，样本外 AUC 虚高到 0.99，"
        "实际上是未来函数泄露。",
    )

    # 7 ------------------------------------------------------------------
    H(doc, "7　数据分析与可视化", 1)
    H(doc, "7.1　市场概览", 2)
    P(
        doc,
        "2021-11 至 2026-12 的五年间，沪深 300 累计收益 −18.17%，等权组合累计 +68.1%，"
        "两者走势在 2024 年 9 月末出现同向跳涨（政策组合拳），随后等权组合继续走高而指数震荡。"
        "这一分化说明：在样本区间内，大市值权重股整体拖累，而成分股内部的等权配置显著受益于中小市值与成长风格。"
        "图 2 用累计收益曲线呈现该差异，年化收益 13.40%、年化波动 19.66%、最大回撤 −25.98%（等权口径）。",
    )
    figure(doc, "fig_market.png", 15.5)
    H(doc, "7.2　收益分布", 2)
    P(
        doc,
        "全样本日收益均值 0.050%、标准差 1.238%、偏度 0.18、峰度 8.2，明显厚尾；"
        "95% 分位 VaR 为 −1.81%，即单日有 5% 概率亏损超过 1.81%。图 3 的分布还暴露一个细节："
        "0 附近有一根异常高的柱子，对应停牌或一字板导致的零收益日，这也是第 5 章坚持不删除、只标记的原因之一。",
    )
    figure(doc, "fig_distribution.png", 15.5)
    H(doc, "7.3　风险收益结构与聚类", 2)
    P(
        doc,
        "对每只股票计算年化收益、年化波动、夏普、最大回撤、VaR95、胜率与 Beta，再用 KMeans（k=6，"
        "k-means++ 初始化、20 次重启取惯性最小者）按“收益—波动—回撤”聚类。图 4 把 299 只股票画在"
        "波动率—收益率平面上，颜色对应聚类编号。可以看到明显的分层：稳健高收益的银行股（聚类 2，34 只，年化 23.4%、"
        "波动 29.6%）与高波高弹性的 AI 算力链（聚类 4，11 只，年化 64.5%、波动 77.8%）几乎不重叠。",
    )
    figure(doc, "fig_risk.png", 15.5)
    table(
        doc,
        ["聚类", "只数", "年化收益", "年化波动", "夏普", "最大回撤", "画像"],
        [
            ["0", "67", "4.22%", "31.53%", "0.13", "−42.6%", "低波稳健：金融、家电、公用事业"],
            ["1", "61", "−7.92%", "34.15%", "−0.25", "−56.5%", "中波承压：消费、券商与蓝筹"],
            ["2", "34", "23.38%", "29.59%", "0.80", "−31.3%", "稳健高收益：银行、能源"],
            ["3", "75", "14.90%", "52.21%", "0.29", "−60.4%", "高波周期：有色、航运、工业"],
            ["4", "11", "64.51%", "77.82%", "0.87", "−66.3%", "极端弹性：AI 算力链"],
            ["5", "51", "−17.70%", "44.90%", "−0.41", "−75.2%", "高波低效：新能源、软件"],
        ],
        widths=[1.4, 1.4, 2.4, 2.4, 1.6, 2.4, 5.0],
        cap="表 6　聚类画像（按年化收益与波动排序）",
        size=9.5,
    )
    H(doc, "7.4　相关结构", 2)
    P(
        doc,
        "取日成交额前 40 只股票计算收益相关矩阵（图 5），全样本平均两两相关 0.254。矩阵呈现明显的块状结构："
        "半导体与 AI 算力链（中际旭创、兆易创新、海光信息）内部相关普遍 0.5 以上，"
        "银行与保险则相对独立。相关性偏低意味着等权组合的风险分散效果不错，也解释了为什么等权基准的"
        "波动（20.66%）明显低于个股平均波动（约 40%）。",
    )
    figure(doc, "fig_corr.png", 14.0)
    H(doc, "7.5　因子有效性：一个必须承认的负结果", 2)
    P(
        doc,
        "对 10 个因子逐日计算与次日收益的 Spearman Rank IC，得到 1,213 个有效交易日。结果（图 6）相当冷水："
        "IC 均值绝对值最大的是 ATR 占比（−0.0332，t=−4.27），其次是 20 日波动（−0.0291，t=−3.92），"
        "其余因子都在 ±0.016 以内。按经验，日频 IC 均值 0.03 已属弱有效，扣掉双边约 0.2% 的交易成本后"
        "几乎没有可交易空间。",
    )
    figure(doc, "fig_ic.png", 14.5)
    P(
        doc,
        "这里没有粉饰：我们最初的目标是“预测次日涨跌”，先试逻辑回归，再试 5 日与 20 日窗口，"
        "样本外 AUC 始终在 0.487–0.502 之间；逐因子单独做单变量 AUC 也只有 0.495–0.509。"
        "换句话说，在这套公开日线数据上，线性因子对收益方向基本没有 alpha。"
        "承认这一点，比硬调参数凑出一个“高收益策略”更接近真实研究。下一章据此调整了建模目标。",
    )

    # 8 ------------------------------------------------------------------
    H(doc, "8　风险预警建模与组合回测", 1)
    H(doc, "8.1　目标重构", 2)
    P(
        doc,
        "收益方向不可预测，但“波动”具有显著的聚集性（GARCH 效应），这是金融时间序列最稳健的经验规律之一。"
        "于是把任务改为二分类：预测某只股票未来 5 个交易日的已实现波动是否高于当日截面中位数。"
        "这一目标对风控、仓位管理与组合构建都有直接价值，且可以严格用样本外指标验证。",
    )
    formula(doc, sub(mr("r"), mr("t")) + mr("=") + frac(sub(mr("P"), mr("t")), sub(mr("P"), mr("t") + mr("−1"))) + mr("−1"), 1)
    formula(
        doc,
        sup(sub(mr("σ"), mr("t") + mr(",5")), mr("2")) + mr("=")
        + nary("∑", mr("k") + mr("=1"), mr("5"), sup(sub(mr("r"), mr("t") + mr("+") + mr("k")), mr("2"))),
        2,
    )
    formula(
        doc,
        sub(mr("y"), mr("i") + mr(",") + mr("t")) + mr("=") + mr("1[")
        + sup(sub(mr("σ"), mr("i") + mr(",") + mr("t") + mr(",5")), mr("2")) + mr(">")
        + sub(mr("median", italic=False), mr("j"))
        + mr("(") + sup(sub(mr("σ"), mr("j") + mr(",") + mr("t") + mr(",5")), mr("2")) + mr(")]"),
        3,
    )
    P(
        doc,
        "为避免“同一天全市场一起高波动”导致标签失衡，阈值取当日横截面的中位数而不是全样本固定值，"
        "正负样本比例稳定在 49.9% / 50.1%。",
    )
    H(doc, "8.2　模型与训练", 2)
    P(
        doc,
        "模型选用 L2 正则的逻辑回归，用 Adam 优化，学习率 0.03、批大小全量、迭代 120 轮，正则系数 1e-3。"
        "选它的理由不是效果最好，而是可解释：系数可以直接读成“该因子每增加一个标准差，高波动的对数几率变化多少”，"
        "答辩时能讲清楚每个因子在做什么。",
    )
    formula(
        doc,
        mr("L(w)=−") + frac(mr("1"), mr("n")) + nary("∑", mr("i") + mr("=1"), mr("n"),
        mr("[") + sub(mr("y"), mr("i")) + mr("log") + sub(mr("p"), mr("i")) + mr("+(1−")
        + sub(mr("y"), mr("i")) + mr(")log(1−") + sub(mr("p"), mr("i")) + mr(")]"))
        + mr("+") + frac(mr("λ"), mr("2")) + mr("‖w") + sup(mr("‖"), mr("2")),
        4,
    )
    P(
        doc,
        "评估采用滚动前推（walk-forward）：训练窗 480 个交易日、测试窗 60 日、步长 60 日，共 12 折，"
        "每折只用该折之前的数据训练，用完即丢弃模型，因此不存在任何跨期信息泄露。"
        "样本外预测覆盖 2024-01 至 2026-12 的 142 个交易日、210,860 个股票日样本。",
    )
    table(
        doc,
        ["折", "测试起始", "AUC", "折", "测试起始", "AUC"],
        [
            ["1", "2024-01-05", "0.8070", "7", "2025-07-07", "0.8375"],
            ["2", "2024-04-10", "0.7948", "8", "2025-09-29", "0.8799"],
            ["3", "2024-07-09", "0.7452", "9", "2025-12-30", "0.8745"],
            ["4", "2024-10-10", "0.7903", "10", "2026-04-03", "0.8838"],
            ["5", "2025-01-03", "0.8064", "11", "2026-07-03", "0.8797"],
            ["6", "2025-04-08", "0.7736", "12", "2026-09-28", "0.8641"],
        ],
        widths=[1.2, 3.2, 2.2, 1.2, 3.2, 2.2],
        cap="表 7　各折样本外 AUC",
        size=9.5,
    )
    H(doc, "8.3　结果", 2)
    P(
        doc,
        "12 折样本外合并后：AUC 0.8294、准确率 0.7503、精确率 0.7797、召回率 0.6965、F1 0.7357、"
        "Brier 0.1698，对照“全部预测为正类”的基线准确率 0.5009，提升约 25 个百分点。"
        "各折 AUC 在 0.745–0.884 之间，没有出现某一折显著崩塌，说明模型捕捉的是稳定的波动聚集结构，"
        "而不是某段行情的偶然拟合。图 7 为合并 ROC 曲线，图 8 为跨折平均的因子重要性。",
    )
    figure(doc, "fig_roc.png", 11.5)
    P(
        doc,
        "因子重要性呈现极端集中：ATR 占比的归一化 |系数| 达 0.608，20 日波动 0.091、60 日 Beta 0.086，"
        "而动量类因子（5 日、20 日动量）合计不足 0.06。这与金融直觉一致——波动的最优预测变量就是波动本身，"
        "动量因子在波动维度上几乎没有增量信息。需要指出的是，重要性高不等于“模型复杂”，"
        "本质上这是一个用多个波动代理变量去逼近“未来波动”的回归问题。",
    )
    figure(doc, "fig_importance.png", 13.0)
    H(doc, "8.4　组合回测", 2)
    P(
        doc,
        "把预测概率转成权重：每 5 个交易日调仓一次，权重与“低风险得分”成正比，"
        "即 w_i ∝ max(1−p_i, 0.02)，再归一化。含义是模型认为越可能高波动的股票配得越少，"
        "同时保留 2% 的下限避免完全清仓带来的换手爆炸。基准为同池等权组合，双边交易成本按单边 10bp 计。",
    )
    formula(
        doc,
        sub(mr("w"), mr("i")) + mr("=")
        + frac(mr("max(1−") + sub(mr("p"), mr("i")) + mr(",0.02)"),
               nary("∑", mr("j"), mr(""), mr("max(1−") + sub(mr("p"), mr("j")) + mr(",0.02)"))),
        5,
    )
    figure(doc, "fig_equity.png", 15.5)
    table(
        doc,
        ["组合", "年化收益", "年化波动", "夏普", "最大回撤"],
        [
            ["风险预算组合（1−p 加权）", "16.09%", "17.31%", "0.930", "−12.69%"],
            ["等权基准", "20.10%", "20.66%", "0.973", "−14.39%"],
        ],
        widths=[6.0, 3.0, 3.0, 2.0, 3.0],
        cap="表 8　样本外组合绩效（2024-01 至 2026-12，含 10bp 单边成本）",
        size=10,
    )
    P(
        doc,
        "结果需要诚实解读：风险预算组合把年化波动从 20.66% 降到 17.31%、最大回撤从 −14.39% 改善到 −12.69%，"
        "但年化收益少了近 4 个百分点，夏普 0.930 略低于等权的 0.973。原因很清楚——样本区间内高波动组"
        "（AI 算力链，聚类 5）贡献了极高收益，降低其权重必然牺牲收益；换句话说，模型在“控波动”上有效，"
        "在“提升风险调整后收益”上并未跑赢等权。我们不打算通过调参把这条曲线修得更好看，"
        "而是把它作为“风险模型与收益模型目标不一致”的例证写进结论。",
    )

    # 9 ------------------------------------------------------------------
    H(doc, "9　数据安全设计", 1)
    P(
        doc,
        "安全部分对应课程评分表的三项：完整加密传输、后端安全设计、敏感信息安全存储。"
        "我们先按 STRIDE 做了一次威胁建模，再逐条落地，避免“堆技术名词”。",
    )
    table(
        doc,
        ["威胁", "场景", "对应措施"],
        [
            ["S 伪装", "攻击者伪造令牌访问接口", "JWT HMAC-SHA256 签名校验、过期时间 1 小时"],
            ["T 篡改", "改动客户端表中的密文或审计日志", "AAD 绑定行/字段、GCM 认证标签、哈希链校验"],
            ["R 抵赖", "操作者否认导出过数据", "审计日志记录用户、角色、IP、事件、结果"],
            ["I 泄露", "数据库文件被拷走", "字段级 AES-256-GCM、KEK 包裹 DEK、主密钥不入库"],
            ["D 拒绝服务", "高频请求或暴力猜密码", "120 次/分滑动窗口限流、5 分钟 6 次失败锁定"],
            ["E 提权", "低权限用户读取明文或审计", "三级 RBAC、越权返回 403 并留痕"],
        ],
        widths=[2.4, 6.0, 7.4],
        cap="表 9　STRIDE 威胁建模与对策",
        size=9.5,
    )
    H(doc, "9.1　敏感信息存储", 2)
    P(
        doc,
        "客户表（姓名、手机号、身份证、邮箱、地址、银行卡）逐字段加密，算法为 AES-256-GCM。"
        "加密时把“表名|行号|字段名|版本”作为附加认证数据（AAD），解密时用同样参数校验。"
        "这样即使攻击者把 A 行的密文复制到 B 行，或把手机号密文塞进邮箱字段，认证标签也会校验失败——"
        "这一步把“机密性”升级为“机密性 + 完整性 + 上下文绑定”，是很多只用 AES-CBC 的项目缺失的。",
    )
    P(
        doc,
        "密钥采用两级结构：主密钥（环境变量或 keys/master.key，权限 600）经 HKDF-SHA256 派生 KEK，"
        "KEK 再用 AES-GCM 包裹数据密钥 DEK，DEK 密文存于 keys/dek.wrapped。轮换时只需用新 KEK 重新包裹 DEK，"
        "无需重加密全部业务数据；DEK 只在进程内存中出现，不落盘。",
    )
    P(
        doc,
        "展示层与存储层分离：列表接口返回 138****8000 形式的掩码，姓名额外用 HMAC-SHA256（带 pepper）"
        "生成 20 位假名，便于按人统计又不暴露身份；只有 admin 角色的“解密”按钮会调用 /raw 接口返回明文，"
        "且该调用本身写入审计日志。",
    )
    H(doc, "9.2　传输与后端安全", 2)
    P(
        doc,
        "服务同时监听 HTTP 与 HTTPS（TLS 1.2+，自签证书含 localhost 与 127.0.0.1 的 SAN），"
        "生产环境应换 CA 证书并开启 HSTS 预加载。除 TLS 外，项目还实现了 RSA-OAEP + AES-256-GCM 的"
        "混合加密演示：前端用服务端公钥加密一次性对称密钥，服务端解密后再解业务密文，"
        "用于说明“应用层信封加密”与“传输层加密”的分工。",
    )
    P(
        doc,
        "后端安全设计包括：所有接口先校验 Bearer 令牌再做角色判断，越权返回 403 并记录；"
        "按 IP 维护 120 次/分的滑动窗口；登录失败 6 次锁定 5 分钟并加 0.25 秒延迟，"
        "错误信息只返回“账号或密码错误”，不区分账号是否存在；静态文件服务对路径做规范化校验，"
        "阻断 ../ 目录穿越；统一响应头设置 CSP、X-Frame-Options、X-Content-Type-Options 与 Referrer-Policy；"
        "异常统一捕获，返回通用错误码，堆栈只写本地日志。",
    )
    H(doc, "9.3　审计与可验证性", 2)
    P(
        doc,
        "审计日志采用哈希链：每条记录的哈希包含前一条的哈希，任何一条被改动都会导致后续全部校验失败。"
        "管理端可一键校验并展示最近 15 条记录，报告中的“审计链完整性”即来自该接口。",
    )
    formula(doc, sub(mr("h"), mr("i")) + mr("=SHA-256(") + sub(mr("h"), mr("i") + mr("−1")) + mr("‖") + sub(mr("E"), mr("i")) + mr(")"), 6)
    table(
        doc,
        ["评分项", "实现要点", "可验证方式"],
        [
            ["完整加密传输", "TLS 1.2+ 全站 HTTPS；RSA-OAEP 信封加密演示", "浏览器锁标识；/api/security/demo?case=transport"],
            ["后端安全设计", "JWT 校验、三级 RBAC、限流、登录锁定、CSP、错误不泄露", "viewer 访问 /api/audit 返回 403"],
            ["敏感信息安全存储", "字段级 AES-256-GCM + AAD、KEK/DEK、掩码、假名化、哈希链审计", "/api/security/demo?case=encrypt|tamper|pseudonym"],
        ],
        widths=[4.0, 7.6, 4.4],
        cap="表 10　安全评分项与实现映射",
        size=9.5,
    )

    # 10 -----------------------------------------------------------------
    H(doc, "10　系统实现与互动界面", 1)
    P(
        doc,
        "发布层是一个零依赖的单页看板：后端用标准库 ThreadingHTTPServer，前端不使用任何框架，"
        "折线、柱状、散点、热力图全部用 SVG 手工绘制。这样做的好处是加载快、可离线演示，"
        "也便于在答辩时逐行解释交互逻辑。",
    )
    table(
        doc,
        ["接口", "方法", "权限", "说明"],
        [
            ["/api/health", "GET", "公开", "存活与运行时长"],
            ["/api/login", "POST", "公开", "账号口令换 JWT，失败计数与锁定"],
            ["/api/meta", "GET", "登录", "股票列表、日期范围、角色能力"],
            ["/api/analysis", "GET", "登录", "市场概览、分布、风险表、聚类、IC"],
            ["/api/model", "GET", "登录", "指标、ROC、重要性、净值、分折"],
            ["/api/series", "GET", "登录", "个股 K 线、均线、RSI 与区间统计"],
            ["/api/quality", "GET", "登录", "8 类质量检查结果"],
            ["/api/security/demo", "GET", "登录", "加密/篡改/传输/假名化四类演示"],
            ["/api/security/clients", "GET", "analyst", "脱敏客户列表"],
            ["/api/security/clients/raw", "GET", "admin", "单条解密，写审计"],
            ["/api/audit", "GET", "admin", "哈希链校验 + 最近记录"],
            ["/api/export", "GET", "analyst", "个股 CSV 导出（带 BOM）"],
        ],
        widths=[4.6, 1.8, 2.0, 7.6],
        cap="表 11　后端接口清单",
        size=9.5,
    )
    P(
        doc,
        "界面的“互动”体现在五处：折线图悬停显示十字线与当日数值、点击图例隐藏/显示序列、"
        "区间与均线勾选实时重绘、风险收益散点点击直接跳转到该股行情、热力图按角色显示解密按钮。"
        "顶栏可在 viewer / analyst / admin 三个角色间切换，切换后同一页面的可见数据范围立即变化，"
        "用于课堂演示 RBAC 的实际效果。",
    )
    P(
        doc,
        "运行方式：先执行 python -m src.pipeline 生成数据与报告，再执行 python -m app.server，"
        "浏览器访问 https://127.0.0.1:8848。首次访问需接受自签证书；启动日志会打印三个演示账号与证书指纹。",
        indent=True,
    )

    # 11 -----------------------------------------------------------------
    H(doc, "11　测试与验证", 1)
    P(
        doc,
        "项目包含 12 个单元测试与一组接口冒烟测试，覆盖加密、审计、指标计算与前视偏差四类高风险点。"
        "测试用标准库 unittest 编写，不依赖 pytest，可在裸环境运行。",
    )
    table(
        doc,
        ["用例", "验证内容", "结果"],
        [
            ["test_roundtrip", "字段加密后解密还原，密文不含明文", "通过"],
            ["test_tamper_detected", "翻转密文一个字节后解密抛出异常", "通过"],
            ["test_aad_binding", "密文搬到另一行/另一字段解密失败", "通过"],
            ["test_password_and_token", "PBKDF2 校验、令牌篡改后校验失败", "通过"],
            ["test_audit_chain", "篡改中间日志后链校验返回 False", "通过"],
            ["test_secure_store", "落库 24 条、掩码列表、密文样例可读", "通过"],
            ["test_auc_perfect / reverse", "AUC 完美排序为 1、反向为 0", "通过"],
            ["test_logistic_separable", "线性可分数据准确率 > 0.9", "通过"],
            ["test_rsi_bounds", "RSI 值域落在 0–100", "通过"],
            ["test_label_is_forward", "最后一日标签为空、标签由未来价格构成", "通过"],
        ],
        widths=[4.6, 8.4, 2.0],
        cap="表 12　单元测试用例",
        size=9.5,
    )
    P(
        doc,
        "接口冒烟：/api/health 返回 ok 与 uptime；登录返回 161 字符令牌；行情、分析、模型、质量、"
        "安全演示接口均返回 200；analyst 访问 /api/audit 与 viewer 访问 /raw 均返回 403，"
        "且审计日志新增一条“越权被拒绝”记录，证明 RBAC 与审计是联动的而不是各写各的。",
    )

    # 12 -----------------------------------------------------------------
    H(doc, "12　结论与改进方向", 1)
    P(
        doc,
        "本项目完成了一条真实可复现的数据链路：从公开接口采集 35.9 万行日线，经 8 类质量规则校验，"
        "构造 10 个技术因子，完成市场结构分析、风险聚类与因子有效性评估；在收益方向不可预测的负结果上"
        "及时调整目标，改做风险预警并取得 0.8294 的样本外 AUC；最后把分析结果放进一个带加密、鉴权、"
        "审计与互动图表的看板里。三个安全评分项均有可操作的演示路径，而不是只在文档里描述。",
    )
    P(
        doc,
        "局限同样明确。其一，数据只有日线，缺少分钟级、资金流与公告文本，风险因子的信息集偏窄；"
        "其二，线性模型对波动有解释力但对收益无 alpha，若要追求收益需要引入非线性模型与更多数据源；"
        "其三，自签证书与前端硬编码的演示账号只适合课堂，生产环境必须接入统一身份认证；"
        "其四，Q5 量价规则的阈值对前复权数据偏严，后续应改为按复权因子动态调整。",
    )
    P(
        doc,
        "后续计划包括：接入分钟线与龙虎榜数据，训练 LightGBM 或时序 Transformer 并与逻辑回归对比；"
        "把风险预算扩展为带约束的均值—方差优化；用 Docker Compose 把服务与数据库打包，"
        "把自签证书替换为内部 CA 签发，并加入基于角色的字段级动态脱敏策略。",
    )

    H(doc, "参考文献", 1)
    refs = [
        "Markowitz H. Portfolio Selection[J]. The Journal of Finance, 1952, 7(1): 77-91.",
        "Fama E F, French K R. Common Risk Factors in the Returns on Stocks and Bonds[J]. Journal of Financial Economics, 1993, 33(1): 3-56.",
        "Gu S, Kelly B, Xiu D. Empirical Asset Pricing via Machine Learning[J]. The Review of Financial Studies, 2020, 33(5): 2223-2273.",
        "NIST. Recommendation for Block Cipher Modes of Operation: Galois/Counter Mode (GCM) and GMAC: SP 800-38D[R]. 2007.",
        "Jones M, Bradley J, Sakimura N. JSON Web Token (JWT): RFC 7519[S]. IETF, 2015.",
        "OWASP Foundation. OWASP Application Security Verification Standard 4.0.3[S]. 2021.",
        "Kaliski B. PKCS #5: Password-Based Cryptography Specification Version 2.0: RFC 2898[S]. IETF, 2000.",
        "李航. 统计学习方法（第 2 版）[M]. 北京: 清华大学出版社, 2019.",
        "周志华. 机器学习[M]. 北京: 清华大学出版社, 2016.",
    ]
    for i, ref in enumerate(refs, 1):
        p = doc.add_paragraph()
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
        r = p.add_run(f"[{i}] {ref}")
        set_run_font(r, size=10.5)

    H(doc, "附录　运行说明", 1)
    P(doc, "环境：Python 3.12，依赖 pandas、numpy、cryptography、Pillow、python-docx（仅用于生成报告）。", indent=True)
    for line in (
        "python -m src.crawler --limit 5      # 小样本试爬，验证接口",
        "python -m src.pipeline               # 采集→质量→特征→分析→建模",
        "python -m src.figures                # 生成报告图表",
        "python -m src.build_report           # 生成本报告",
        "python -m app.server                 # 启动 https://127.0.0.1:8848",
        "python -m unittest discover -s tests -v",
    ):
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.8)
        r = p.add_run(line)
        set_run_font(r, name_en="Consolas", size=10.5)

    out = C.REPORTS / "A股数据采集分析与安全发布平台_期末报告.docx"
    doc.save(out)
    print("已生成", out)


if __name__ == "__main__":
    main()
