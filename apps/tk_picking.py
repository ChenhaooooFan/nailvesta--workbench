"""
NailVesta 拣货单汇总工具（2026-12-02 更新版）
==========================================
将 TikTok Shop 导出的拣货 PDF 解析为按库位排序的产品汇总表,并自动对账。

【12-02 更新】
- 改为「按表格坐标逐行读」：修复把下一行序号当数量（10/15 NOJ046-L 1→43）、
  漏算单独一行的 NM001 盲盒、Seller SKU 为空的商品被丢掉、Auction2 不认识 等问题。
- Seller SKU 为空 → 按「SKU」列款式名反查；SKU 少一位（NOJ32-M）→ 补 0；都在汇报栏提示核对。
- 顾客留言（换款/指定赠品）单独列出。
- 上传图册后，sku_data.py 没收录的新款自动用图册款名，不再「❓未识别」。
- 页面上方统一「大汇报栏」（nv_report.py）。

【维护】新款上架仍可更新 sku_data.py；没来得及更新时，上传最新图册即可兜底。
【依赖】streamlit, pandas, pymupdf
"""
import html as html_lib
import io
import re
from collections import defaultdict
from dataclasses import dataclass, field

import fitz
import pandas as pd
import streamlit as st

import nv_core as C

import importlib

import sku_data as _sku_data

# 新款更新器提交新的 sku_data.py 后，线上进程可能还缓存着旧模块（9/28 出现过「更新了仍显示未识别」）
# → 每次运行都重新读一遍
_sku_data = importlib.reload(_sku_data)
SKU_NAMES, NEW_SKUS = _sku_data.SKU_NAMES, _sku_data.NEW_SKUS
SIZELESS_SKUS, B_CHAIN_SKU_MAP = _sku_data.SIZELESS_SKUS, _sku_data.B_CHAIN_SKU_MAP
from nv_report import Report

# ============================================================================
# 页面配置 + 全局样式
# ============================================================================

CSS = """
<style>
    
        /* === 主容器 === */
    /* === Hero 标题区 === */
    .hero-wrap {
        background: linear-gradient(135deg, #ffffff 0%, #FFFFFF 50%, #F3F5FB 100%);
        border-radius: 28px;
        padding: 40px 48px;
        margin-bottom: 28px;
        box-shadow:
            0 4px 24px rgba(232, 165, 180, 0.12),
            0 1px 3px rgba(232, 165, 180, 0.08);
        border: 1px solid rgba(232, 165, 180, 0.18);
        position: relative;
        overflow: hidden;
    }
    .hero-wrap::before {
        content: '';
        position: absolute;
        top: -50%;
        right: -10%;
        width: 300px;
        height: 300px;
        background: radial-gradient(circle, rgba(255, 200, 215, 0.25) 0%, transparent 70%);
        pointer-events: none;
    }
    .hero-title {
        font-size: 34px;
        font-weight: 700;
        background: linear-gradient(135deg, #3B5BDB 0%, #3B5BDB 50%, #5B6272 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        background-clip: text;
        margin: 0 0 8px 0;
        letter-spacing: -0.5px;
        position: relative;
    }
    .hero-subtitle {
        font-size: 15px;
        color: #6B7280;
        margin: 0;
        font-weight: 400;
        letter-spacing: 0.2px;
        position: relative;
    }
    .hero-tag {
        display: inline-block;
        background: linear-gradient(135deg, #DCE3F7 0%, #E8EDFB 100%);
        color: #2F49B3;
        padding: 4px 12px;
        border-radius: 12px;
        font-size: 11px;
        font-weight: 600;
        letter-spacing: 0.5px;
        margin-bottom: 14px;
        text-transform: uppercase;
    }
    /* === 卡片样式 === */
    .nv-card {
        background: white;
        border-radius: 20px;
        padding: 24px 28px;
        margin-bottom: 18px;
        box-shadow: 0 2px 12px rgba(232, 165, 180, 0.08);
        border: 1px solid rgba(232, 165, 180, 0.12);
    }
    /* === 维护提醒条 === */
    .reminder-bar {
        background: linear-gradient(90deg, #fef5e7 0%, #fef0f0 100%);
        border-left: 4px solid #e8a5a5;
        border-radius: 12px;
        padding: 12px 18px;
        margin-bottom: 22px;
        font-size: 13px;
        color: #7a5a5e;
        line-height: 1.6;
        display: flex;
        align-items: center;
        gap: 10px;
    }
    .reminder-bar code {
        background: rgba(212, 132, 154, 0.12);
        color: #2F49B3;
        padding: 1px 7px;
        border-radius: 5px;
        font-size: 12px;
        font-family: 'SF Mono', 'Monaco', 'Menlo', monospace;
    }
    /* === 文件上传区美化 === */
    [data-testid="stFileUploader"] {
        background: linear-gradient(135deg, #ffffff 0%, #FFFFFF 100%);
        border-radius: 16px;
        padding: 4px;
    }
    [data-testid="stFileUploader"] section {
        background: rgba(255, 245, 247, 0.5) !important;
        border: 2px dashed rgba(212, 132, 154, 0.35) !important;
        border-radius: 14px !important;
        padding: 24px !important;
        transition: all 0.3s ease;
    }
    [data-testid="stFileUploader"] section:hover {
        border-color: rgba(212, 132, 154, 0.6) !important;
        background: rgba(255, 235, 240, 0.4) !important;
    }
    [data-testid="stFileUploader"] button {
        background: linear-gradient(135deg, #e8a5a5 0%, #3B5BDB 100%) !important;
        color: white !important;
        border: none !important;
        border-radius: 10px !important;
        padding: 8px 18px !important;
        font-weight: 500 !important;
        font-size: 13px !important;
        box-shadow: 0 2px 6px rgba(212, 132, 154, 0.25) !important;
        transition: all 0.2s ease !important;
    }
    [data-testid="stFileUploader"] button:hover {
        transform: translateY(-1px);
        box-shadow: 0 4px 10px rgba(212, 132, 154, 0.35) !important;
    }
    [data-testid="stFileUploaderFile"] {
        background: linear-gradient(135deg, #F3F4F7 0%, #F7F8FA 100%);
        border-radius: 10px;
        padding: 8px 12px !important;
    }
    /* === Radio 美化 === */
    [data-testid="stRadio"] label {
        font-size: 14px !important;
        color: #1B2230 !important;
        font-weight: 500 !important;
    }
    [data-testid="stRadio"] [role="radiogroup"] {
        gap: 8px !important;
    }
    [data-testid="stRadio"] [role="radiogroup"] label {
        background: white;
        padding: 8px 16px;
        border-radius: 10px;
        border: 1px solid rgba(212, 132, 154, 0.2);
        transition: all 0.2s ease;
        cursor: pointer;
    }
    [data-testid="stRadio"] [role="radiogroup"] label:hover {
        border-color: rgba(212, 132, 154, 0.5);
        background: #FFFFFF;
    }
    /* === KPI 数字卡 === */
    .kpi-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
        gap: 14px;
        margin-bottom: 20px;
    }
    .kpi-card {
        background: white;
        border-radius: 16px;
        padding: 18px 22px;
        border: 1px solid rgba(232, 165, 180, 0.12);
        box-shadow: 0 2px 10px rgba(232, 165, 180, 0.06);
        transition: all 0.2s ease;
    }
    .kpi-card:hover {
        transform: translateY(-2px);
        box-shadow: 0 6px 18px rgba(232, 165, 180, 0.14);
    }
    .kpi-label {
        font-size: 11px;
        color: #8A90A0;
        text-transform: uppercase;
        letter-spacing: 1px;
        font-weight: 600;
        margin-bottom: 6px;
    }
    .kpi-value {
        font-size: 30px;
        font-weight: 700;
        color: #1B2230;
        line-height: 1;
        margin-bottom: 4px;
        letter-spacing: -0.5px;
    }
    .kpi-sub {
        font-size: 12px;
        color: #8A90A0;
        font-weight: 400;
    }
    .kpi-card.success { border-left: 4px solid #a8d5ba; }
    .kpi-card.success .kpi-value { color: #4a8061; }
    .kpi-card.primary { border-left: 4px solid #3B5BDB; }
    .kpi-card.primary .kpi-value { color: #2F49B3; }
    .kpi-card.muted { border-left: 4px solid #D1D5DB; }
    .kpi-card.warning { border-left: 4px solid #e8c587; }
    .kpi-card.warning .kpi-value { color: #b58a3a; }
    .kpi-card.bchain { border-left: 4px solid #a5c8e8; }
    .kpi-card.bchain .kpi-value { color: #3a6a8a; }
    /* === 对账状态条 === */
    .status-bar {
        border-radius: 16px;
        padding: 16px 22px;
        margin: 12px 0 22px 0;
        font-weight: 500;
        font-size: 14px;
        display: flex;
        align-items: center;
        gap: 12px;
    }
    .status-bar.success {
        background: linear-gradient(135deg, #f0f9f3 0%, #e6f5ec 100%);
        color: #4a8061;
        border: 1px solid rgba(168, 213, 186, 0.4);
    }
    .status-bar.error {
        background: linear-gradient(135deg, #fef0f0 0%, #fde6e6 100%);
        color: #b85a5a;
        border: 1px solid rgba(232, 165, 165, 0.4);
    }
    .status-bar.warning {
        background: linear-gradient(135deg, #fef9ec 0%, #fdf3d9 100%);
        color: #8a6a2a;
        border: 1px solid rgba(232, 197, 135, 0.4);
    }
    .status-bar.info {
        background: linear-gradient(135deg, #F3F4F7 0%, #E3E6EC 100%);
        color: #6a4f60;
        border: 1px solid rgba(180, 150, 170, 0.3);
    }
    .status-icon {
        font-size: 20px;
    }
    /* === 明细块小标题 === */
    .detail-section {
        background: linear-gradient(135deg, #FFFFFF 0%, #F7F8FA 100%);
        border-radius: 12px;
        padding: 14px 18px;
        margin: 12px 0;
        border: 1px solid rgba(232, 165, 180, 0.1);
    }
    .detail-row {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 5px 0;
        font-size: 13px;
        color: #1B2230;
    }
    .detail-row:not(:last-child) {
        border-bottom: 1px dashed rgba(212, 132, 154, 0.18);
    }
    .detail-label { color: #6B7280; }
    .detail-value { font-weight: 600; color: #1B2230; }
    .detail-value.pink { color: #2F49B3; }
    .detail-value.blue { color: #3a6a8a; }
    .detail-section-title {
        font-size: 12px;
        font-weight: 700;
        color: #2F49B3;
        text-transform: uppercase;
        letter-spacing: 1px;
        margin-bottom: 8px;
    }
    /* === DataFrame 表格美化 === */
    [data-testid="stDataFrame"] {
        border-radius: 16px;
        overflow: hidden;
        border: 1px solid rgba(232, 165, 180, 0.18);
        box-shadow: 0 2px 12px rgba(232, 165, 180, 0.06);
    }
    /* === 下载按钮 === */
    [data-testid="stDownloadButton"] button {
        background: linear-gradient(135deg, #3B5BDB 0%, #3B5BDB 100%) !important;
        color: white !important;
        border: none !important;
        border-radius: 12px !important;
        padding: 10px 24px !important;
        font-weight: 600 !important;
        font-size: 14px !important;
        box-shadow: 0 3px 10px rgba(196, 110, 137, 0.25) !important;
        transition: all 0.25s ease !important;
        letter-spacing: 0.3px;
    }
    [data-testid="stDownloadButton"] button:hover {
        transform: translateY(-2px);
        box-shadow: 0 6px 16px rgba(196, 110, 137, 0.35) !important;
    }
    /* === Streamlit 默认 alert 美化兜底 === */
    [data-testid="stAlert"] {
        border-radius: 14px !important;
        border: none !important;
    }
    /* === 分隔线 === */
    .nv-divider {
        height: 1px;
        background: linear-gradient(90deg, transparent 0%, rgba(212, 132, 154, 0.25) 50%, transparent 100%);
        margin: 28px 0;
        border: none;
    }
    /* === 段落小标题 === */
    .section-header {
        font-size: 18px;
        font-weight: 700;
        color: #1B2230;
        margin: 24px 0 14px 0;
        display: flex;
        align-items: center;
        gap: 10px;
    }
    .section-header::before {
        content: '';
        width: 4px;
        height: 18px;
        background: linear-gradient(180deg, #3B5BDB 0%, #3B5BDB 100%);
        border-radius: 2px;
    }
    /* === B链产品区域 === */
    .bchain-wrap {
        background: linear-gradient(135deg, #f0f6fb 0%, #e8f2f8 100%);
        border-radius: 20px;
        padding: 24px 28px;
        margin-top: 8px;
        border: 1px solid rgba(165, 200, 232, 0.35);
        box-shadow: 0 2px 12px rgba(100, 160, 210, 0.07);
    }
    .bchain-header {
        font-size: 18px;
        font-weight: 700;
        color: #2e5f80;
        margin: 0 0 16px 0;
        display: flex;
        align-items: center;
        gap: 10px;
    }
    .bchain-header::before {
        content: '';
        width: 4px;
        height: 18px;
        background: linear-gradient(180deg, #6baed4 0%, #3a82aa 100%);
        border-radius: 2px;
    }
</style>
"""

# ============================================================================
# UI 小组件(替代散落各处的重复 HTML 块)
# ============================================================================
def html(s: str):
    st.markdown(s, unsafe_allow_html=True)


def section_header(title: str):
    html(f'<div class="section-header">{title}</div>')


def status_bar(kind: str, icon: str, body: str):
    """kind: success / error / warning / info"""
    html(
        f'<div class="status-bar {kind}">'
        f'<span class="status-icon">{icon}</span><div>{body}</div></div>'
    )


def kpi_grid(cards):
    """cards: [(css_class, label, value, sub), ...]"""
    inner = "".join(
        f'<div class="kpi-card {cls}">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-value">{value}</div>'
        f'<div class="kpi-sub">{sub}</div></div>'
        for cls, label, value, sub in cards
    )
    html(f'<div class="kpi-grid">{inner}</div>')


def detail_section(title: str, rows):
    """rows: [(label, value_html_class, value_text), ...]"""
    inner = "".join(
        f'<div class="detail-row"><span class="detail-label">{label}</span>'
        f'<span class="detail-value {cls}">{value}</span></div>'
        for label, cls, value in rows
    )
    html(
        f'<div class="detail-section">'
        f'<div class="detail-section-title">{title}</div>{inner}</div>'
    )


# ============================================================================
# PDF 解析（2026-12 改为「按表格坐标读」）
# ----------------------------------------------------------------------------
# 旧版把整份 PDF 拼成一长串文字、在 SKU 后面 50 个字符里找第一个数字当数量，
# 会把下一行的「序号」当成数量（10/15：NOJ046-L 1 件被算成 43 件）。
# 新版：按表头「Seller SKU / Qty / Order ID」的横坐标切列，每个 Qty 格子 = 一行，
# 这一行的 Seller SKU、款式(SKU 列)、订单号都从同一行的格子里取。
# ============================================================================
ITEM_QTY_RE = re.compile(r"Item\s+quantity[:：]?\s*(\d+)", re.I)
CHOOSE_SETS_RE = re.compile(r'Choose\s+\d+\s+Sets', re.I)
SKU_TOKEN_RE = re.compile(r'((?:[A-Z]{3}\d{3}|NM001|NF001){1,4}-[SML]|[A-Z]{3}\d{3}|[A-Z]{3}\d{2}-[SML])')
MSG_RE = re.compile(r'Order ID:\s*(\d{15,20})\s*\n\s*Customer message:\s*(.+?)(?=\n\s*(?:Order ID:|No\s*\n|$))', re.S)
CHOOSE_SETS_KEY = "__CHOOSE_SETS__"
AUCTION_KEY = "__AUCTION__"


@dataclass
class ParseResult:
    """一份拣货 PDF 的全部提取结果"""
    expected_total: int = 0                                # PDF 标注 Item quantity
    row_total: int = 0                                     # 表格里所有 Qty 加总（应 = 标注）
    sku_counts: dict = field(default_factory=lambda: defaultdict(int))
    bundle_extra: int = 0
    mystery_units: int = 0                                 # NF001 赠品
    binder_units: int = 0                                  # NB001 收纳册
    nm_units: int = 0                                      # NM001 盲盒
    choose_sets_units: int = 0
    auction_units: int = 0
    auction_orders: dict = field(default_factory=lambda: defaultdict(int))
    b_chain_counts: dict = field(default_factory=lambda: defaultdict(int))
    rows: list = field(default_factory=list)               # 每一行明细（页码/商品/款式/SellerSKU/数量/订单号/处理方式）
    messages: list = field(default_factory=list)           # 顾客留言
    pages_without_table: list = field(default_factory=list)

    @property
    def auction_order_total(self) -> int:
        return sum(self.auction_orders.values())

    @property
    def b_chain_total(self) -> int:
        return sum(self.b_chain_counts.values())

    @property
    def b_chain_agg(self) -> dict:
        agg = defaultdict(int)
        for sku, qty in self.b_chain_counts.items():
            agg[B_CHAIN_SKU_MAP[sku]] += qty
        return dict(agg)

    @property
    def total_qty(self) -> int:
        return sum(self.sku_counts.values()) + self.b_chain_total

    @property
    def expected_with_bundle(self) -> int:
        return self.expected_total + self.bundle_extra


def normalize_text(t: str) -> str:
    """清理软连字符/零宽空格/不换行空格,统一破折号"""
    return (t.replace("­", "").replace("​", "").replace("﻿", "")
             .replace(" ", " ").replace("–", "-").replace("—", "-"))


def parse_code_parts(code: str):
    """把 bundle 编码拆成单个 SKU 列表,如 NPF014NPJ016 → [NPF014, NPJ016]"""
    parts, i, n = [], 0, len(code)
    while i < n:
        if code.startswith('NM001', i):
            parts.append('NM001'); i += 5; continue
        seg = code[i: i + 6]
        if re.fullmatch(r'[A-Z]{3}\d{3}', seg):
            parts.append(seg); i += 6; continue
        return None
    return parts if 1 <= len(parts) <= 4 else None


def _table_words(page):
    """返回 (列边界, 表头底部 y, 留言起始 y, 本页单词) ；本页没有表头时列边界为 None"""
    ws = [(w[0], w[1], w[2], w[3], normalize_text(w[4])) for w in page.get_text("words")]
    cols, head_y = None, 0
    for w in ws:
        if w[4] != "Qty":
            continue
        same = [x for x in ws if abs(x[1] - w[1]) < 4]
        seller = [x for x in same if x[4] == "Seller"]
        order = [x for x in same if x[4] == "Order" and x[0] > w[0]]
        skuh = [x for x in same if x[4] == "SKU" and x[0] < (seller[0][0] if seller else 0)]
        nameh = [x for x in same if x[4] == "Product" and x[0] > 110]
        if seller and order:
            cols = {"name": (nameh[0][0] - 4) if nameh else 120,
                    "var": (skuh[0][0] - 4) if skuh else seller[0][0] - 70,
                    "seller": seller[0][0] - 4, "qty": w[0] - 4, "order": order[0][0] - 4}
            head_y = max(x[3] for x in same)
    # 页面底部的「Order ID: xxx / Customer message: ...」不属于表格
    msg_y = min([w[1] for w in ws if w[4] == "Customer"] or [1e9])
    return cols, head_y, msg_y, ws


def parse_pdf(raw: bytes) -> ParseResult:
    doc = fitz.open(stream=raw, filetype="pdf")
    r = ParseResult()
    full = normalize_text("\n".join(p.get_text("text") for p in doc))
    m_total = ITEM_QTY_RE.search(full)
    r.expected_total = int(m_total.group(1)) if m_total else 0
    for m in MSG_RE.finditer(full):
        r.messages.append({"订单号": m.group(1), "顾客留言": html_lib.unescape(re.sub(r"\s+", " ", m.group(2)).strip())})

    cols = None
    product = ""
    for pno, page in enumerate(doc, start=1):
        c, head_y, msg_y, ws = _table_words(page)
        cols = c or cols                      # 续页没有表头时沿用上一页的列
        if cols is None:
            r.pages_without_table.append(pno)
            continue
        body = [w for w in ws if head_y < w[1] < msg_y - 1]
        qtys = sorted([w for w in body if cols["qty"] <= w[0] < cols["order"]
                       and re.fullmatch(r"\d{1,3}", w[4])], key=lambda w: w[1])
        # 「No」列的序号 → 商品名分段
        nos = sorted([w for w in body if w[0] < cols["name"] - 40 and re.fullmatch(r"\d{1,3}", w[4])],
                     key=lambda w: w[1])

        def cell(x0, x1, y0, y1, sep=" "):
            got = sorted([w for w in body if x0 <= w[0] < x1 and y0 <= w[1] < y1], key=lambda w: (round(w[1]), w[0]))
            return sep.join(w[4] for w in got).strip()

        for i, q in enumerate(qtys):
            y0 = q[1] - 2
            y1 = qtys[i + 1][1] - 2 if i + 1 < len(qtys) else msg_y
            started = [n for n in nos if n[1] <= q[1] + 2]
            if started:
                n = started[-1]
                nxt = [x for x in nos if x[1] > n[1]]
                product = cell(cols["name"], cols["var"], n[1] - 2, nxt[0][1] - 2 if nxt else msg_y)
            seller_raw = cell(cols["seller"], cols["qty"], y0, y1, sep="")
            variation = cell(cols["var"], cols["seller"], y0, y1)
            ids = [w[4] for w in body if w[0] >= cols["order"] and y0 <= w[1] < y1
                   and re.fullmatch(r"\d{15,20}", w[4])]
            qty = int(q[4])
            r.row_total += qty
            _classify_row(r, pno, product, variation, seller_raw, qty, ids)
    doc.close()
    return r


def _variation_to_sku(variation: str):
    """Seller SKU 为空时，从「SKU」列的款式名（如 'Aqua Blush, 50 g, M'）反查 SKU"""
    parts = [p.strip() for p in variation.split(",") if p.strip()]
    if not parts:
        return "", ""
    name = parts[0].lower()
    size = next((p.upper() for p in reversed(parts) if p.upper() in ("S", "M", "L")), "")
    hits = [k for k, v in SKU_NAMES.items() if v.strip().lower() == name and re.fullmatch(r"[A-Z]{3}\d{3}", k)]
    return (hits[0] if len(hits) == 1 else ""), size


def _classify_row(r: ParseResult, pno, product, variation, seller_raw, qty, ids):
    rec = {"页码": pno, "商品": product[:60], "款式(SKU列)": variation, "Seller SKU": seller_raw,
           "数量": qty, "订单号": "、".join(ids), "处理方式": ""}
    s = seller_raw.upper()

    if s.startswith("AUCTION"):
        r.auction_units += qty
        r.auction_orders[seller_raw] += max(len(ids), 1)
        r.sku_counts[AUCTION_KEY] += qty
        rec["处理方式"] = "拍卖单（看直播记录配货）"
    elif CHOOSE_SETS_RE.search(product) and not SKU_TOKEN_RE.search(s):
        r.choose_sets_units += qty
        r.sku_counts[CHOOSE_SETS_KEY] += qty
        rec["处理方式"] = "Choose Sets 混合套装"
    elif s in B_CHAIN_SKU_MAP:
        r.b_chain_counts[s] += qty
        rec["处理方式"] = "B链产品"
    elif s in ("NF001", "NB001", "NM001"):
        r.sku_counts[s] += qty
        if s == "NF001":
            r.mystery_units += qty
        elif s == "NB001":
            r.binder_units += qty
        else:
            r.nm_units += qty
        rec["处理方式"] = "无尺寸特殊款"
    else:
        m = SKU_TOKEN_RE.search(s)
        token = m.group(1) if m else ""
        if not token:
            guess, size = _variation_to_sku(variation)
            if guess and size:
                token = f"{guess}-{size}"
                rec["处理方式"] = f"⚠️ Seller SKU 为空 → 按款式名反查成 {token}"
            else:
                key = f"__EMPTY__{variation or product[:30]}"
                r.sku_counts[key] += qty
                rec["处理方式"] = "⚠️ Seller SKU 为空且反查不到（已计数，款式待人工确认）"
                r.rows.append(rec)
                return
        elif token != s:
            rec["处理方式"] = f"⚠️ Seller SKU 有多余文字，按 {token} 计"
        # 少一位数字的 SKU（如 NOJ32-M）→ 补 0 后在 SKU 表里存在就按补齐的算
        mt = re.fullmatch(r"([A-Z]{3})(\d{2})-([SML])", token)
        if mt and f"{mt.group(1)}{mt.group(2)}" not in SKU_NAMES:   # 本身已被登记过的（如 NOX42）不补
            fixed = f"{mt.group(1)}0{mt.group(2)}"
            if fixed in SKU_NAMES:
                rec["处理方式"] = f"⚠️ SKU 少一位（{token}）→ 按 {fixed}-{mt.group(3)} 算"
                token = f"{fixed}-{mt.group(3)}"
        if "-" in token:
            code, size = token.split("-", 1)
            parts = parse_code_parts(code)
            if parts and len(parts) > 1:
                for p_ in parts:
                    r.sku_counts[f"{p_}-{size}"] += qty
                    if p_ == "NF001":
                        r.mystery_units += qty
                r.bundle_extra += (len(parts) - 1) * qty
                rec["处理方式"] = rec["处理方式"] or f"bundle 拆成 {len(parts)} 件"
            else:
                r.sku_counts[token] += qty
        else:
            r.sku_counts[token] += qty
        rec["处理方式"] = rec["处理方式"] or "正常"
    r.rows.append(rec)


# ============================================================================
# 汇总表构建
# ============================================================================
LOC_SPECIAL = "无库位(特殊款)"
LOC_UNKNOWN = "未识别库位"
CATALOG_NAMES: dict = {}          # 上传图册后填入：SKU 前缀 → 款式英文名称（sku_data 没收录的新款用它兜底）


def is_special_key(prefix: str) -> bool:
    return prefix in SIZELESS_SKUS or prefix in ("NM001", CHOOSE_SETS_KEY, AUCTION_KEY) or prefix.startswith("__EMPTY__")


def sku_name(prefix: str) -> str:
    if prefix == CHOOSE_SETS_KEY:
        return "Choose 2 Sets(混合套装)"
    if prefix == AUCTION_KEY:
        return "Auction 拍卖单(款式看直播记录)"
    if prefix.startswith("__EMPTY__"):
        return "❗Seller SKU 为空：" + prefix[len("__EMPTY__"):]
    if prefix in SKU_NAMES:
        return SKU_NAMES[prefix]
    if prefix in CATALOG_NAMES:
        return CATALOG_NAMES[prefix]
    return "❓未识别"


def location_sort_key(loc: str):
    if not loc or loc == LOC_UNKNOWN:
        return ("~~", 99, 99)
    # 区(字母) → 排 → 格,如 A-01-01 < A-02-05 < C-01-01 < D-01-01;任意字母区都认
    m = re.match(r'^([A-Za-z]+)\s*-\s*(\d+)\s*-\s*(\d+)$', loc.strip())
    if not m:
        return ("~", 0, 0)
    return (m.group(1).upper(), int(m.group(2)), int(m.group(3)))


def build_summary(sku_counts: dict, sku_to_location: dict) -> pd.DataFrame:
    """把 SKU 计数汇总成 库位/产品名/S/M/L/Total 表"""
    df = pd.DataFrame(list(sku_counts.items()), columns=["Seller SKU", "Qty"])
    special = df["Seller SKU"].str.startswith("__")
    df["SKU Prefix"] = df["Seller SKU"].where(special, df["Seller SKU"].str.split("-").str[0])
    df["Size"] = df["Seller SKU"].str.split("-").str[1].where(~special, None)
    df["Product Name"] = df["SKU Prefix"].map(sku_name)

    sized = df[df["Size"].notna()]
    if not sized.empty:
        pivot = sized.pivot_table(
            index=["SKU Prefix", "Product Name"], columns="Size",
            values="Qty", aggfunc="sum", fill_value=0,
        ).reset_index()
        for sz in ["S", "M", "L"]:
            if sz not in pivot.columns:
                pivot[sz] = 0
        pivot["Total"] = pivot["S"] + pivot["M"] + pivot["L"]
    else:
        pivot = pd.DataFrame(columns=["SKU Prefix", "Product Name", "S", "M", "L", "Total"])

    nosized = df[df["Size"].isna()]
    if not nosized.empty:
        extra = pd.DataFrame({
            "SKU Prefix": nosized["SKU Prefix"].values,
            "Product Name": nosized["Product Name"].values,
            "S": 0, "M": 0, "L": 0,
            "Total": nosized["Qty"].values,
        })
        pivot = pd.concat([pivot, extra], ignore_index=True)

    def map_location(prefix):
        if is_special_key(prefix):
            return LOC_SPECIAL
        return sku_to_location.get(prefix, LOC_UNKNOWN)

    pivot["库位"] = pivot["SKU Prefix"].map(map_location)
    return pivot[["库位", "Product Name", "SKU Prefix", "S", "M", "L", "Total"]]


def sort_summary(pivot: pd.DataFrame, by_location: bool) -> pd.DataFrame:
    """特殊款永远排在最后;其余按库位动线或产品名 A-Z 排"""
    p = pivot.copy()
    p["_special"] = p["SKU Prefix"].map(is_special_key).astype(int)
    if by_location:
        p["_key"] = p["库位"].map(location_sort_key)
    else:
        p["_key"] = p["Product Name"].str.lower()
    p = p.sort_values(["_special", "_key", "Product Name"]).reset_index(drop=True)
    return p.drop(columns=["_special", "_key"])


def build_csv(pivot: pd.DataFrame, b_chain_agg: dict) -> bytes:
    """合并 CSV:美甲拣货 + 空行 + B链产品段"""
    if not b_chain_agg:
        return pivot.to_csv(index=False).encode("utf-8-sig")
    cols = pivot.columns.tolist()
    empty = pd.DataFrame([[""] * len(cols)], columns=cols)
    label = pd.DataFrame([["─── B链产品 ───"] + [""] * (len(cols) - 1)], columns=cols)
    b_rows = pd.DataFrame(
        [[name] + [""] * (len(cols) - 2) + [qty] for name, qty in sorted(b_chain_agg.items())],
        columns=cols,
    )
    combined = pd.concat([pivot, empty, label, b_rows], ignore_index=True)
    return combined.to_csv(index=False).encode("utf-8-sig")


# ============================================================================
# 页面渲染
# ============================================================================
def render_header():
    html(CSS)



def render_uploaders():
    """文件上传区,返回 (库位映射 dict, 图册是否已上传, PDF 文件)"""
    col1, col2 = st.columns(2)
    with col1:
        pdf_file = C.file_input("TikTok List", "TikTok List PDF（Picking List）", key="tkp_pdf", types=["pdf"])
    with col2:
        catalog_file = C.file_input("产品图册", "产品图册 CSV（有它才有库位）", key="catalog", types=["csv"], optional=True)

    sku_to_location = {}
    CATALOG_NAMES.clear()
    catalog_error = ""
    if catalog_file:
        try:
            catalog = pd.read_csv(io.BytesIO(catalog_file.getvalue()), dtype=str, encoding="utf-8-sig")
            catalog.columns = [str(c).strip() for c in catalog.columns]
            if 'SKU' in catalog.columns and '库位' in catalog.columns:
                name_col = '款式英文名称' if '款式英文名称' in catalog.columns else None
                for _, row in catalog.iterrows():
                    loc = str(row['库位']).strip() if pd.notna(row['库位']) else ''
                    nm = str(row[name_col]).strip() if name_col and pd.notna(row[name_col]) else ''
                    # 一格写多个 SKU 的情况：NOB001 / NOB002
                    for sku in re.split(r"[/,，;；\s]+", str(row['SKU']) if pd.notna(row['SKU']) else ''):
                        sku = sku.strip().upper()
                        if not sku:
                            continue
                        if loc and sku not in sku_to_location:
                            sku_to_location[sku] = loc
                        if nm and sku not in CATALOG_NAMES:
                            CATALOG_NAMES[sku] = nm
                status_bar("success", "✅",
                           f"已加载图册:<strong>{len(sku_to_location)}</strong> 个 SKU 有库位,"
                           f"<strong>{len(CATALOG_NAMES)}</strong> 个 SKU 有款名")
            else:
                catalog_error = "图册缺少「SKU」或「库位」列"
        except Exception as e:
            catalog_error = f"读取图册失败: {e}"
    return sku_to_location, bool(catalog_file) and not catalog_error, catalog_error, pdf_file


def build_report(r: ParseResult, pivot: pd.DataFrame, has_catalog: bool, catalog_error: str) -> Report:
    rep = Report("TK拣货单")
    rows = pd.DataFrame(r.rows)

    # ① 对账：表格逐行数量 = PDF 标注
    if r.expected_total == 0:
        rep.stop("PDF 里没有找到「Item quantity」总件数，无法对账",
                 "可能传错了文件（比如传成了 Packing slip），或 TikTok 导出格式变了。",
                 fix="确认上传的是 TikTok 后台导出的 Picking list；格式变了请联系程序维护人。")
    elif r.row_total != r.expected_total:
        rep.stop("对账不平：表格逐行数量加起来 ≠ PDF 标注",
                 f"PDF 标注 **{r.expected_total}** 件，程序逐行读到 **{r.row_total}** 件，差 {r.row_total - r.expected_total:+d}。",
                 fix="先按 PDF 原件人工拣货；把 PDF 发给程序维护人排查。")
    else:
        bundle_note = f"（bundle 拆分后 {r.total_qty} 件）" if r.bundle_extra else ""
        rep.done("对账通过", f"PDF 标注 {r.expected_total} 件 = 逐行读到 {r.row_total} 件{bundle_note}")
    if r.pages_without_table:
        rep.check("有几页没认出表格", "第 " + "、".join(map(str, r.pages_without_table)) + " 页没有表头，已跳过。",
                  fix="打开 PDF 看一下这几页有没有商品；有的话联系维护人。")

    # ② 顾客留言
    if r.messages:
        rep.check("顾客留言（可能要换款 / 指定赠品）",
                  "TikTok 拣货单底部有顾客留言，程序 **没有** 按留言改拣货单。",
                  fix="逐条看留言，需要换款/指定赠品的，按留言拣货并告诉打包同事。",
                  detail=pd.DataFrame(r.messages))

    # ③ Seller SKU 有问题的行
    if len(rows):
        odd = rows[rows["处理方式"].str.startswith("⚠️")]
        if len(odd):
            rep.check("Seller SKU 不规范的商品（程序已按推断计入）",
                      "包括：Seller SKU 为空、少一位数字（如 NOJ32-M）、带了多余文字。",
                      fix="按「款式(SKU列)」核对实际要拣的款；长期解决：请运营在 TikTok 后台把这些商品的 Seller SKU 改对。",
                      detail=odd[["页码", "商品", "款式(SKU列)", "Seller SKU", "数量", "处理方式"]])

    # ④ 未识别款
    unknown = pivot[pivot["Product Name"].isin(["❓未识别"]) | pivot["Product Name"].str.startswith("❗")]
    if len(unknown):
        rep.check("认不出是哪一款的商品",
                  "sku_data.py 和产品图册里都没有这个 SKU（或 Seller SKU 为空且反查不到）。件数已计入对账。",
                  fix="对照 PDF 找到实际款式人工拣货；新款请让负责人在图册补上 SKU。",
                  detail=unknown[["SKU Prefix", "Product Name", "S", "M", "L", "Total"]])
    fb = sorted(p for p in pivot["SKU Prefix"] if p not in SKU_NAMES and p in CATALOG_NAMES)
    if fb:
        rep.info("这些款 sku_data.py 还没收录，已用图册里的款名", "、".join(f"{p} {CATALOG_NAMES[p]}" for p in fb)
                 + "。不影响拣货；有空在「新款拣货程序更新」里补上即可。")

    # ⑤ 库位
    if not has_catalog:
        rep.check("没有上传产品图册" if not catalog_error else catalog_error,
                  "所有款都没有库位，拣货单只能按字母排。",
                  fix="去 Lark 导出最新产品图册（当前数据表全部数据）上传。")
    else:
        no_loc = pivot[pivot["库位"] == LOC_UNKNOWN]
        no_loc = no_loc[~no_loc["Product Name"].isin(["❓未识别"])]
        if len(no_loc):
            rep.check("图册里这些款的「库位」是空的",
                      "拣货单上标黄、排在最后。",
                      fix="今天先人工找货；然后在 Lark 产品图册补上库位。",
                      detail=no_loc[["SKU Prefix", "Product Name", "S", "M", "L", "Total"]])

    # ⑥ 拍卖单
    if r.auction_units:
        breakdown = "、".join(f"{sku} {n} 单" for sku, n in sorted(r.auction_orders.items()))
        rep.check(f"本批有 {r.auction_order_total} 个 Auction 拍卖单（{r.auction_units} 件）",
                  f"PDF 只写了 AUCTION，没写客人选了哪几款：{breakdown}。已计入对账，不在库位拣货里。",
                  fix="按直播记录配货。",
                  detail=rows[rows["处理方式"].str.startswith("拍卖")][["页码", "Seller SKU", "数量", "订单号"]]
                  if len(rows) else None)

    # 参考
    special = pivot[(pivot["库位"] == LOC_SPECIAL) & (pivot["SKU Prefix"] != AUCTION_KEY)
                    & ~pivot["SKU Prefix"].str.startswith("__EMPTY__")]
    if len(special):
        rep.info("无尺寸/特殊款（赠品、收纳册、盲盒、混合套装）",
                 f"{int(special['Total'].sum())} 件，排在拣货单最后、单独处理。",
                 detail=special[["Product Name", "Total"]])
    if r.b_chain_total:
        rep.done("B链产品", f"{r.b_chain_total} 件（见下方蓝色区）")
    return rep


def render_kpis(r: ParseResult, pivot: pd.DataFrame):
    special = pivot["库位"] == LOC_SPECIAL
    kpi_grid([
        ("primary", "PDF 标注", r.expected_total, "Item quantity"),
        ("success", "实际提取", r.total_qty, "含 bundle + B链"),
        ("", "普通甲片", int(pivot.loc[~special, "Total"].sum()), "有库位"),
        ("muted", "特殊款", int(pivot.loc[special, "Total"].sum()), "无尺寸/无库位"),
        ("bchain", "B链产品", r.b_chain_total, "工具包/折叠盒/册/指甲剪"),
    ])
    detail_section("📋 提取明细", [
        ("🎁 Free Giveaway (NF001)", "pink", f"{r.mystery_units} 件"),
        ("📒 Organizer Binder (NB001)", "pink", f"{r.binder_units} 件"),
        ("🎲 Mystery Set (NM001)", "pink", f"{r.nm_units} 件"),
        ("🎀 Choose Sets(混合套装)", "pink", f"{r.choose_sets_units} 件"),
        ("🔨 Auction 拍卖单", "pink", f"{r.auction_order_total} 单 / {r.auction_units} 件"),
        ("🔗 bundle 拆分多出件数", "", f"+{r.bundle_extra} 件"),
        ("🛍️ B链产品合计", "blue", f"{r.b_chain_total} 件"),
    ])


def render_table(r: ParseResult, pivot: pd.DataFrame):
    """排序选择 + 明细表 + 图例 + 下载按钮"""
    html('<div class="nv-divider"></div>')
    section_header("📋 拣货明细表")
    sort_mode = st.radio(
        "排序方式",
        ["📦 按库位顺序(拣货模式)", "🔤 按字母顺序(A-Z)"],
        horizontal=True, label_visibility="collapsed",
        help="拣货模式:从 A-01-01 顺着货架走一遍即可。字母顺序:按产品名 A-Z 排列,方便查找",
    )
    pivot = sort_summary(pivot, by_location=sort_mode.startswith("📦"))
    new_names = {SKU_NAMES[p] for p in NEW_SKUS if p in SKU_NAMES}
    display = pivot[["库位", "Product Name", "S", "M", "L", "Total"]]

    def highlight_row(row):
        if row["库位"] == LOC_UNKNOWN:
            color = '#fef5e7'
        elif row["库位"] == LOC_SPECIAL:
            color = '#f5f0f5'
        elif row["Product Name"] in new_names:
            color = '#fff0f5'
        else:
            return [''] * len(row)
        return [f'background-color: {color}'] * len(row)

    styled = display.style.apply(highlight_row, axis=1).set_properties(**{
        'font-size': '13px', 'color': '#6b4f55',
    })
    st.dataframe(styled, width="stretch", hide_index=True,
                 height=min(600, 50 + len(display) * 35))

    legend = [("#fff0f5", "rgba(212,132,154,0.3)", "新款"),
              ("#fef5e7", "rgba(232,197,135,0.4)", "缺库位信息"),
              ("#f5f0f5", "rgba(180,150,170,0.3)", "无尺寸特殊款")]
    items = "".join(
        f'<div style="display:flex; align-items:center; gap:6px;">'
        f'<span style="width:14px; height:14px; background:{bg}; border:1px solid {bd}; '
        f'border-radius:3px;"></span><span>{name}</span></div>'
        for bg, bd, name in legend
    )
    html(f'<div style="display:flex; gap:18px; flex-wrap:wrap; padding:10px 0; '
         f'font-size:12px; color:#8a7170;">{items}</div>')

    html('<div style="margin-top:18px;"></div>')
    b_chain_agg = r.b_chain_agg
    st.download_button(
        "📥 下载拣货明细 CSV（含 B链）" if b_chain_agg else "📥 下载产品明细 CSV",
        data=build_csv(display, b_chain_agg),
        file_name="product_summary_named.csv",
        mime="text/csv",
    )


def render_b_chain(b_chain_agg: dict):
    if not b_chain_agg:
        return
    html('<div class="nv-divider"></div>')
    html('<div class="bchain-wrap"><div class="bchain-header">🛍️ B链产品</div>')
    b_df = pd.DataFrame(sorted(b_chain_agg.items()), columns=["产品名称", "数量"])
    st.dataframe(b_df, width="stretch", hide_index=True,
                 height=50 + len(b_df) * 38)
    html('</div>')


def main():
    render_header()
    sku_to_location, has_catalog, catalog_error, pdf_file = render_uploaders()

    if not pdf_file:
        return

    result = parse_pdf(pdf_file.getvalue())
    C.put_metric("TK拣货单", getattr(pdf_file, "file_id", ""), {"文件": pdf_file.name, "件数": result.expected_total})
    if not result.rows:
        rep = Report("TK拣货单")
        rep.stop("没有从 PDF 里读到任何商品",
                 "可能是扫描件/截图转的 PDF，或者传错了文件。",
                 fix="回 TikTok 后台重新导出原始 Picking list PDF。")
        rep.render()
        return

    pivot = build_summary(result.sku_counts, sku_to_location)
    section_header("📊 本次结果汇报")
    build_report(result, pivot, has_catalog, catalog_error).render()
    render_kpis(result, pivot)
    render_table(result, pivot)
    render_b_chain(result.b_chain_agg)
    with st.expander("🔍 逐行明细（PDF 每一行是怎么读的）"):
        st.dataframe(pd.DataFrame(result.rows), width="stretch", hide_index=True)


if __name__ == "__main__":
    main()
