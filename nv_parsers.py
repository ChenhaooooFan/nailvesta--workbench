"""
NailVesta 中台 · 公用 PDF 解析
================================
所有要读「TikTok 拣货单 PDF」「独立站 Packing Slip PDF」的程序都用这一份，
保证拣货单、扣库存、飞机袋测算等对同一份 PDF 读出来的数完全一样。

    parse_tiktok_picking(pdf_bytes)  → 按表格坐标逐行读（每个 Qty 格子 = 一行）
    parse_shopify_slip(pdf_bytes)    → 按「X of Y」切分每件商品
    resolve_nail_sku(...)            → 把一行的 Seller SKU 规整成可扣库存的 SKU（含空 SKU 反查、少一位补 0、bundle 拆分）

12-02 起由 TK 拣货单 / 独立站拣货单 / ColorFour 扣库存 共用。
"""
from __future__ import annotations

import html as html_lib
import re
from typing import Dict, Iterable, List, Optional, Tuple

import fitz  # PyMuPDF

# ───────────────────────── 通用 ─────────────────────────
ITEM_QTY_RE = re.compile(r"Item\s+quantity[:：]?\s*(\d+)", re.I)
MSG_RE = re.compile(r'Order ID:\s*(\d{15,20})\s*\n\s*Customer message:\s*(.+?)(?=\n\s*(?:Order ID:|No\s*\n|$))', re.S)
SKU_TOKEN_RE = re.compile(r'((?:[A-Z]{3}\d{3}|NM001|NF001){1,4}-[SML]|[A-Z]{3}\d{3}|[A-Z]{3}\d{2}-[SML])')
OF_RE = re.compile(r"^(\d+)\s+of\s+(\d+)$", re.I)
SHOPIFY_SKU_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}\d[A-Z0-9]*(?:-[SML])?$")
SIZES = ("S", "M", "L")


def normalize_text(t: str) -> str:
    return (t.replace("­", "").replace("​", "").replace("﻿", "")
             .replace(" ", " ").replace("–", "-").replace("—", "-"))


def parse_code_parts(code: str):
    """bundle 编码拆成单个款：NPF014NPJ016 → [NPF014, NPJ016]；不是合法 bundle 返回 None"""
    parts, i, n = [], 0, len(code)
    while i < n:
        if code.startswith('NM001', i):
            parts.append('NM001'); i += 5; continue
        seg = code[i: i + 6]
        if re.fullmatch(r'[A-Z]{3}\d{3}', seg):
            parts.append(seg); i += 6; continue
        return None
    return parts if 1 <= len(parts) <= 4 else None


# ───────────────────────── TikTok 拣货单 ─────────────────────────
def _table_words(page):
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
    msg_y = min([w[1] for w in ws if w[4] == "Customer"] or [1e9])
    return cols, head_y, msg_y, ws


def parse_tiktok_picking(raw: bytes) -> dict:
    """
    返回 {
      expected_total: PDF 标注的 Item quantity（0=没找到）,
      rows: [{页码, 商品, 款式(SKU列), Seller SKU, 数量, 订单号(list)}],
      messages: [{订单号, 顾客留言}],
      pages_without_table: [页码],
    }
    """
    doc = fitz.open(stream=raw, filetype="pdf")
    full = normalize_text("\n".join(p.get_text("text") for p in doc))
    m_total = ITEM_QTY_RE.search(full)
    out = {"expected_total": int(m_total.group(1)) if m_total else 0, "rows": [], "messages": [],
           "pages_without_table": []}
    for m in MSG_RE.finditer(full):
        out["messages"].append({"订单号": m.group(1),
                                "顾客留言": html_lib.unescape(re.sub(r"\s+", " ", m.group(2)).strip())})
    cols, product = None, ""
    for pno, page in enumerate(doc, start=1):
        c, head_y, msg_y, ws = _table_words(page)
        cols = c or cols
        if cols is None:
            out["pages_without_table"].append(pno)
            continue
        body = [w for w in ws if head_y < w[1] < msg_y - 1]
        qtys = sorted([w for w in body if cols["qty"] <= w[0] < cols["order"]
                       and re.fullmatch(r"\d{1,3}", w[4])], key=lambda w: w[1])
        nos = sorted([w for w in body if w[0] < cols["name"] - 40 and re.fullmatch(r"\d{1,3}", w[4])],
                     key=lambda w: w[1])

        def cell(x0, x1, y0, y1, sep=" "):
            got = sorted([w for w in body if x0 <= w[0] < x1 and y0 <= w[1] < y1],
                         key=lambda w: (round(w[1]), w[0]))
            return sep.join(w[4] for w in got).strip()

        for i, q in enumerate(qtys):
            y0 = q[1] - 2
            y1 = qtys[i + 1][1] - 2 if i + 1 < len(qtys) else msg_y
            started = [n for n in nos if n[1] <= q[1] + 2]
            if started:
                n = started[-1]
                nxt = [x for x in nos if x[1] > n[1]]
                product = cell(cols["name"], cols["var"], n[1] - 2, nxt[0][1] - 2 if nxt else msg_y)
            out["rows"].append({
                "页码": pno, "商品": product[:60],
                "款式(SKU列)": cell(cols["var"], cols["seller"], y0, y1),
                "Seller SKU": cell(cols["seller"], cols["qty"], y0, y1, sep=""),
                "数量": int(q[4]),
                "订单号": [w[4] for w in body if w[0] >= cols["order"] and y0 <= w[1] < y1
                         and re.fullmatch(r"\d{15,20}", w[4])],
            })
    doc.close()
    return out


# ───────────────────────── 独立站 Packing Slip ─────────────────────────
def parse_shopify_slip(raw: bytes) -> dict:
    """
    返回 {
      rows: [{页码, 订单号, 款名, SKU(可能为空), 尺码, 数量, 客人买了}],
      pages: [{页码, 订单号, slip上件数, 程序识别件数, 没读懂的文字, 跨页}],
    }
    每件商品以「X of Y」结尾：[款名…] [尺码] [SKU(可能没有)] [X of Y]
    """
    doc = fitz.open(stream=raw, filetype="pdf")
    rows, pages, last_order = [], [], ""
    for pno, page in enumerate(doc, start=1):
        lines = [x.strip() for x in normalize_text(page.get_text("text")).splitlines() if x.strip()]
        om = next((re.search(r"Order\s*#\s*([A-Z]*\d+)", l, re.I) for l in lines
                   if re.search(r"Order\s*#\s*([A-Z]*\d+)", l, re.I)), None)
        order = ("#" + om.group(1)) if om else ""
        start = 0
        for i, l in enumerate(lines):
            up = l.upper()
            if up == "QUANTITY" or ("ITEMS" in up and "QUANTITY" in up):
                start = i + 1
                break
        end = len(lines)
        for i in range(start, len(lines)):
            t = lines[i].lower()
            if t.startswith("thank you") or t == "nailvesta" or "nailvesta.com" in t:
                end = i
                break
        raw_of = [l for l in lines if OF_RE.match(l)]
        continued = False
        if not order and raw_of:
            order, continued = last_order, True
        if order:
            last_order = order
        buf, page_qty = [], 0
        for l in lines[start:end]:
            mm = OF_RE.match(l)
            if not mm:
                buf.append(l)
                continue
            qty, ordered = int(mm.group(1)), int(mm.group(2))
            sku = buf.pop() if buf and SHOPIFY_SKU_RE.match(buf[-1]) else ""
            size = ""
            if buf and buf[-1].upper() in SIZES:
                size = buf.pop().upper()
            elif sku:
                ms = re.search(r"-(S|M|L)$", sku)
                size = ms.group(1) if ms else ""
            rows.append({"页码": pno, "订单号": order, "款名": " ".join(buf).strip(), "SKU": sku,
                         "尺码": size, "数量": qty, "客人买了": ordered})
            page_qty += qty
            buf = []
        pages.append({"页码": pno, "订单号": order,
                      "slip上件数": sum(int(OF_RE.match(l).group(1)) for l in raw_of),
                      "程序识别件数": page_qty, "没读懂的文字": " ".join(buf), "跨页": continued})
    doc.close()
    return {"rows": rows, "pages": pages}


# ───────────────────────── SKU 规整 ─────────────────────────
def name_key(s: str) -> str:
    return re.sub(r"\s+", " ", normalize_text(str(s))).strip().lower()


def resolve_nail_sku(seller_raw: str, variation: str, known_bases: Iterable[str],
                     name_to_base: Dict[str, str]) -> Tuple[List[str], str]:
    """
    把一行 TikTok 拣货单的 Seller SKU 规整成「可扣库存的带尺码 SKU 列表」。
    返回 (sku 列表, 说明)；说明为空=正常，以「⚠️」开头=需要人工核对；sku 列表为空=不是美甲款或认不出来。
      · 带尺码的 bundle 拆开：NPF014NPJ016-M → [NPF014-M, NPJ016-M]
      · Seller SKU 为空 → 按「款式(SKU列)」的款名 + 尺码反查
      · 少一位数字（NOJ32-M）且补 0 后存在 → 按补齐的算
      · Seller SKU 后面粘了别的字 → 只取 SKU 部分
    """
    known = set(known_bases)
    s = normalize_text(seller_raw or "").replace(" ", "").upper()
    m = SKU_TOKEN_RE.search(s)
    token = m.group(1) if m else ""
    note = ""
    if not token:
        parts = [p.strip() for p in (variation or "").split(",") if p.strip()]
        size = next((p.upper() for p in reversed(parts) if p.upper() in SIZES), "")
        base = name_to_base.get(name_key(parts[0])) if parts else None
        if base and size and not s:
            return [f"{base}-{size}"], f"⚠️ Seller SKU 为空 → 按款式名「{parts[0]}」反查成 {base}-{size}"
        return [], ("⚠️ Seller SKU 为空，按款式名也反查不到" if not s else "")
    if token != s:
        note = f"⚠️ Seller SKU「{seller_raw}」有多余文字，按 {token} 计"
    mt = re.fullmatch(r"([A-Z]{3})(\d{2})-([SML])", token)
    if mt:
        short, fixed = f"{mt.group(1)}{mt.group(2)}", f"{mt.group(1)}0{mt.group(2)}"
        if short not in known and fixed in known:
            return [f"{fixed}-{mt.group(3)}"], f"⚠️ SKU 少一位（{token}）→ 按 {fixed}-{mt.group(3)} 算"
        return [], f"⚠️ SKU 格式不对（{token}），认不出是哪款"
    if "-" not in token:
        if note and token in known:
            # 款号在库存表里，但尺码粘在后面（如 NPF027L-）：程序不扣，提示要手动扣哪个 SKU
            rest = s[m.end():]
            ms = re.match(r"-?([SML])", rest)
            parts = [p.strip().upper() for p in (variation or "").split(",") if p.strip()]
            size = ms.group(1) if ms else next((p for p in reversed(parts) if p in SIZES), "")
            want = f"{token}-{size}" if size else f"{token}（尺码看不出，请看订单）"
            return [], f"⚠️ Seller SKU「{seller_raw}」格式不对，程序没扣 → 请手动扣 {want}"
        return [], note                      # 无尺码：配件 / 赠品 / B链等
    code, size = token.split("-", 1)
    parts = parse_code_parts(code)
    if not parts:
        return [token], note
    return [f"{p}-{size}" for p in parts], note
