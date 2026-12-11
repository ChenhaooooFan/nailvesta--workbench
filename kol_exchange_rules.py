# 达人换货标注（12-08 加）
# 输入：达人单 Packing Slip PDF + Lark「达人换货统计表」CSV
# 做的事：
#   1) 按「达人Handle」找到 slip 上对应的那一单（Buyer ID）
#   2) slip 上「原款式名称」那几行商品画红叉（不发）
#   3) 页面空白处标绿：「达人换货：款式 ｜ 库位：xx  尺码」——发货款式表里列几款就写几行，打包只看绿色
#   4) 读出这单的 Tracking 后四位，给买单人员复制回换货表
# 对不上的（找不到 handle / 一个 handle 有几单 / slip 上找不到原款式 / 表里后四位跟 slip 不一样）
# 不瞎标，贴橙色「请核对」，并列进核对清单。
# 本模块不碰库存计算（库存扣减仍在 inv_rules.rule_exchange）。
from __future__ import annotations

import io
import os
import re
from datetime import date
from typing import Dict, List, Optional

import fitz  # PyMuPDF
import pandas as pd
import pdfplumber
from PIL import Image, ImageDraw, ImageFont

try:
    import sku_data
    _SKU_NAMES = dict(sku_data.SKU_NAMES)
except Exception:  # noqa: BLE001
    _SKU_NAMES = {}

GREEN = (150, 230, 150)    # 换货发货：浅绿（达人单专用，跟顾客单 B4 的黄色、送笔标签区分开）
ORANGE = (255, 178, 90)     # 请核对
RED = (0.86, 0.1, 0.1)      # 红叉
DPI_SCALE = 150 / 72

_HERE = os.path.dirname(os.path.abspath(__file__))


def _font_path() -> str:
    for p in (os.path.join(_HERE, "apps", "NotoSansSC-Regular.otf"),
              os.path.join(_HERE, "apps", "NotoSansSC-Regular.ttf"),
              "/Library/Fonts/Arial Unicode.ttf", "/System/Library/Fonts/STHeiti Medium.ttc"):
        if os.path.exists(p):
            return p
    return ""


_FONT_PATH = _font_path()


def _font(px: int):
    try:
        return ImageFont.truetype(_FONT_PATH, max(1, px))
    except Exception:  # noqa: BLE001
        return ImageFont.load_default()


# ───────────────────────── 规范化 ─────────────────────────
def txt(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def norm_handle(s) -> str:
    return re.sub(r"\s+", "", txt(s)).lstrip("@").lower()


def norm_name(s) -> str:
    return re.sub(r"[^0-9a-z一-鿿]", "", txt(s).lower())


def norm_t4(s) -> str:
    s = re.sub(r"[^0-9A-Za-z]", "", txt(s)).upper()
    if s.isdigit() and len(s) < 4:
        s = s.zfill(4)
    return s[-4:] if s else ""


def split_styles(v) -> List[str]:
    return [p.strip() for p in re.split(r"[,，]", txt(v)) if p.strip()]


def parse_day(v) -> Optional[date]:
    m = re.match(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})", txt(v))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


_NAIL_NAMES = {norm_name(v) for v in _SKU_NAMES.values()}


def is_nail(name: str, loc: str) -> bool:
    """甲片款才写尺码；卸甲笔、手机链、甲册这类不写。"""
    if norm_name(name) in _NAIL_NAMES:
        return True
    return bool(re.match(r"^[A-Z]-\d", loc or ""))


def parse_locations(v) -> Dict[str, str]:
    """「Bakery Kitty ｜ 库位：B-02-02,手机链 ｜ 库位：」→ {norm(款式): 库位}"""
    out = {}
    for part in re.split(r"[,，](?=[^,，]*[｜|])", txt(v)):
        if not part.strip():
            continue
        m = re.match(r"\s*(.*?)\s*[｜|]\s*库位[:：]?\s*(.*)$", part)
        if m:
            out[norm_name(m.group(1))] = m.group(2).strip()
        else:
            out.setdefault(norm_name(part), "")
    return out


# ───────────────────────── 换货表 ─────────────────────────
def find_col(df, *keys):
    for c in df.columns:
        if any(k.lower() in str(c).lower() for k in keys):
            return c
    return None


def read_table(df: pd.DataFrame) -> pd.DataFrame:
    """标准化换货表：每行一条换货记录（保留表里原来的行号）。"""
    df = df.copy().fillna("")
    df.columns = [str(c).lstrip("﻿").strip() for c in df.columns]
    c_h = find_col(df, "Handle")
    c_ship = "发货款式【旧】" if "发货款式【旧】" in df.columns else find_col(df, "发货款式")
    c_ship2 = "发货款式" if "发货款式" in df.columns and c_ship != "发货款式" else None   # 旧列空时退回新列（同 inv_rules）
    need = {"达人Handle": c_h, "发货款式": c_ship, "原款式名称": find_col(df, "原款式名称")}
    miss = [k for k, v in need.items() if v is None]
    if miss:
        raise ValueError(f"换货表里找不到列：{'、'.join(miss)}。现有列：{list(df.columns)}")
    g = lambda *k: find_col(df, *k)  # noqa: E731
    cols = dict(handle=c_h, ship=c_ship, size=g("发货尺码"), loc=g("发货库位"), orig=need["原款式名称"],
                osize=g("原款式尺码"), t4=g("Tracking"), day=g("日期"), oid=g("Order ID"), packed=g("是否打包"))
    rows = []
    for i, r in df.iterrows():
        get = lambda k: txt(r[cols[k]]) if cols[k] else ""  # noqa: E731
        if not get("handle") and not get("ship") and not get("orig"):
            continue
        rows.append(dict(row_no=i + 2, handle=get("handle"), h=norm_handle(get("handle")), ship=split_styles(get("ship")) or (split_styles(r[c_ship2]) if c_ship2 else []),
                         size=get("size"), locs=parse_locations(get("loc")), orig=split_styles(get("orig")),
                         osize=get("osize"), t4_table=get("t4"), day=get("day"), oid=get("oid"), packed=get("packed")))
    return pd.DataFrame(rows)


# ───────────────────────── slip ─────────────────────────
def _page_meta(text: str):
    order_id = t4 = buyer = None
    tracking = ""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if "Order ID:" in line and order_id is None:
            m = re.search(r"Order ID:\s*(\d+)", line)
            if m:
                order_id = m.group(1)
        if "Tracking number:" in line:
            chars = re.sub(r"[^0-9A-Za-z]", "", line.split("Tracking number:", 1)[1])
            j = i + 1
            # 单号太长折行：下一行是纯数字，或 1–4 位字母数字（字母单号最后几位）
            while j < len(lines) and re.fullmatch(r"\d+|[0-9A-Za-z]{1,4}", lines[j].strip()):
                chars += lines[j].strip()
                j += 1
            if len(chars) >= 4:
                tracking, t4 = chars, chars[-4:].upper()
        if "Buyer ID:" in line and buyer is None:
            buyer = line.split("Buyer ID:", 1)[1].strip()
    return order_id, tracking, t4, buyer


def _product_rows(pl_page):
    """商品行：[(top, bottom, 款式文字(SKU 列), seller_sku)]，按 Qty 列的数字切行。"""
    words = pl_page.extract_words()
    hdr = [w for w in words if w["top"] < 100]
    qty_h = next((w for w in hdr if w["text"] == "Qty"), None)
    if qty_h is None:
        return []
    sku_h = next((w for w in hdr if w["text"] == "SKU"), None)
    seller_h = next((w for w in hdr if w["text"] == "Seller"), None)
    total = next((w for w in words if w["text"] == "Qty" and w["top"] > qty_h["top"] + 5), None)
    end = total["top"] if total else pl_page.height
    body = [w for w in words if qty_h["bottom"] + 2 < w["top"] < end - 2]
    qtys = [w for w in body if w["x0"] >= qty_h["x0"] - 10 and re.fullmatch(r"\d+", w["text"])]
    rows = []
    for i, q in enumerate(qtys):
        top = q["top"] - 2
        bottom = (qtys[i + 1]["top"] - 3) if i + 1 < len(qtys) else end - 3
        band = [w for w in body if top <= w["top"] < bottom]
        if sku_h and seller_h:
            sku_txt = " ".join(w["text"] for w in band if sku_h["x0"] - 3 <= w["x0"] < seller_h["x0"] - 3)
            seller = " ".join(w["text"] for w in band
                              if seller_h["x0"] - 3 <= w["x0"] < seller_h["x0"] + 60 and re.match(r"^[A-Z]{2,}\d", w["text"]))
        else:
            sku_txt, seller = " ".join(w["text"] for w in band), ""
        rows.append(dict(top=top, bottom=bottom, sku_txt=sku_txt, seller=seller))
    return rows


def _row_style(row) -> str:
    pre = re.sub(r"-[A-Z]{1,3}$", "", row["seller"].split(" ")[0]) if row["seller"] else ""
    return _SKU_NAMES.get(pre, "")


def _row_has(row, style: str) -> bool:
    n = norm_name(style)
    if not n:
        return False
    return n in norm_name(row["sku_txt"]) or (n == norm_name(_row_style(row)) and bool(_row_style(row)))


def blank_area(pl_page):
    words = pl_page.extract_words()
    footer_y = pl_page.height - 28
    content = [w for w in words if w["bottom"] < footer_y - 4]
    last_bottom = max((w["bottom"] for w in content), default=160)
    stamp_y = last_bottom + 4
    return stamp_y, footer_y - stamp_y - 4, footer_y


def read_slip(pdf_bytes: bytes):
    """→ (orders: {oid: {...}}, pages_no_oid, pl_pages 数)"""
    orders, no_oid = {}, []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        n_pages = len(pdf.pages)
        for idx, pg in enumerate(pdf.pages):
            oid, tracking, t4, buyer = _page_meta(pg.extract_text() or "")
            if not oid:
                no_oid.append(idx + 1)
                continue
            o = orders.setdefault(oid, dict(oid=oid, pages=[], tracking="", t4="", buyer="", rows=[], blank={}))
            o["pages"].append(idx)
            if t4 and not o["t4"]:
                o["tracking"], o["t4"] = tracking, t4
            if buyer and not o["buyer"]:
                o["buyer"] = buyer
            for r in _product_rows(pg):
                r["page"] = idx
                o["rows"].append(r)
            sy, avail, fy = blank_area(pg)
            o["blank"][idx] = (sy, avail, fy, pg.width)
    for o in orders.values():
        o["stamp_page"] = max(o["pages"], key=lambda p: o["blank"][p][1])
    return orders, no_oid, n_pages


# ───────────────────────── 画图 ─────────────────────────
def _wrap(text: str, font, max_px: float) -> List[str]:
    out, cur = [], ""
    for ch in text:
        trial = cur + ch
        if font.getlength(trial) <= max_px or not cur:
            cur = trial
            continue
        cut = cur.rfind(" ")
        if cut > len(cur) * 0.5:
            out.append(cur[:cut])
            cur = cur[cut + 1:] + ch
        else:
            out.append(cur)
            cur = ch
    if cur:
        out.append(cur)
    return out


def _render(items, width_pt, line_h, font_pt) -> bytes:
    font = _font(int(font_pt * DPI_SCALE))
    pad = int(3 * DPI_SCALE)
    max_px = width_pt * DPI_SCALE - pad * 2
    vis = [(ln, c) for t, c in items for ln in _wrap(t, font, max_px)]
    line_px = max(1, int(line_h * DPI_SCALE))
    img_w = int(width_pt * DPI_SCALE)
    img = Image.new("RGB", (img_w, len(vis) * line_px + pad * 2), vis[0][1])
    d = ImageDraw.Draw(img)
    for j, (ln, c) in enumerate(vis):
        y0 = pad + j * line_px
        d.rectangle([0, y0 - (pad if j == 0 else 0), img_w, y0 + line_px + (pad if j == len(vis) - 1 else 0)], fill=c)
        d.text((pad, y0), ln, font=font, fill=(13, 13, 13))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), len(vis)


def _stamp(page, blank, items):
    stamp_y, avail, footer_y, pw = blank
    margin = 6
    width = pw - margin * 2
    def lines_at(lh):
        font = _font(int(lh * 0.72 * DPI_SCALE))
        return [len(_wrap(t, font, width * DPI_SCALE - 6 * DPI_SCALE)) for t, _ in items]

    sizes = (20, 18, 16, 14, 12, 11, 10, 9, 8)
    # 先找「每款一行、不折行」放得下的最大字号；不行再允许折行
    line_h = next((lh for lh in sizes if all(n == 1 for n, (_, c) in zip(lines_at(lh), items) if c == GREEN)
                   and sum(lines_at(lh)) * lh + 6 <= avail), None)
    if line_h is None:
        line_h = next((lh for lh in sizes if sum(lines_at(lh)) * lh + 6 <= avail), sizes[-1])
    font_pt = line_h * 0.72
    png, n = _render(items, width, line_h, font_pt)
    h = n * line_h + 6
    if h > avail:
        stamp_y = max(0, footer_y - 4 - h)
    page.insert_image(fitz.Rect(margin, stamp_y, pw - margin, stamp_y + h), stream=png)


def _cross(page, row):
    pw = page.rect.width
    x0, x1, y0, y1 = 8, pw - 8, row["top"], row["bottom"]
    page.draw_line(fitz.Point(x0, y0), fitz.Point(x1, y1), color=RED, width=2.2)
    page.draw_line(fitz.Point(x0, y1), fitz.Point(x1, y0), color=RED, width=2.2)
    page.draw_rect(fitz.Rect(x0, y0, x1, y1), color=RED, width=0.8)


def ship_lines(rec) -> List[str]:
    out = []
    for s in rec["ship"]:
        loc = rec["locs"].get(norm_name(s), "")
        if is_nail(s, loc):
            out.append(f"达人换货：{s} ｜ 库位：{loc or '表里没写'}  {rec['size'].upper()}".rstrip())
        else:   # 卸甲笔、手机链、甲册：没有尺码，表里一般也没库位
            out.append(f"达人换货：{s}" + (f" ｜ 库位：{loc}" if loc else ""))
    return out


# ───────────────────────── 主流程 ─────────────────────────
def catalog_locations(df: Optional[pd.DataFrame]) -> Dict[str, str]:
    """产品图册 → {norm(款式英文名称): 库位}。换货表「发货库位」没写时拿它补。"""
    out: Dict[str, str] = {}
    if df is None or "款式英文名称" not in df.columns or "库位" not in df.columns:
        return out
    for nm, loc in zip(df["款式英文名称"], df["库位"]):
        k, loc = norm_name(txt(nm)), txt(loc)
        if k and loc:
            out.setdefault(k, loc)
    return out


def run(pdf_bytes: bytes, table: pd.DataFrame, catalog_locs: Optional[Dict[str, str]] = None):
    """→ (标注后的 PDF bytes, 结果表 DataFrame（换货表原顺序）, slip 信息 dict)
    catalog_locs：产品图册的库位（可选）。表里「发货库位」没写的款，用图册的库位补上，标「（图册）」。"""
    orders, no_oid, n_pages = read_slip(pdf_bytes)
    by_handle: Dict[str, list] = {}
    for o in orders.values():
        by_handle.setdefault(norm_handle(o["buyer"]), []).append(o)

    # 同一个达人在表里有几行：只用日期最新的那行（老的多半是之前批次）
    latest = {}
    for _, r in table.iterrows():
        d = parse_day(r["day"]) or date.min
        if r["h"] and (r["h"] not in latest or d >= latest[r["h"]][0]):
            latest[r["h"]] = (d, r["row_no"])

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    n_from_catalog = 0
    stamps: Dict[int, list] = {}
    crosses = []
    res = []
    for _, r in table.iterrows():
        rec = dict(r)
        if catalog_locs:            # 12-11：表里没写库位的，用产品图册补（只补空的，表里写了的不动）
            add = {norm_name(x): catalog_locs[norm_name(x)] + "（图册）" for x in r["ship"]
                   if not r["locs"].get(norm_name(x)) and catalog_locs.get(norm_name(x))}
            if add:
                rec["locs"] = {**r["locs"], **add}
                n_from_catalog += len(add)
        out = {"表第几行": r["row_no"], "达人Handle": r["handle"], "Tracking后四位": "", "状态": "", "slip页码": "",
               "需要核对的地方": "", "原款式（划掉）": ", ".join(r["orig"]), "按此发货（标绿）": "；".join(
                   x.replace("达人换货：", "") for x in ship_lines(rec)), "表里原来的后四位": r["t4_table"]}
        cands = by_handle.get(r["h"], []) if r["h"] else []
        if not r["h"]:
            out["状态"] = "⚠️ 需核对"
            out["需要核对的地方"] = "这行没填达人Handle"
        elif latest.get(r["h"], (None, None))[1] != r["row_no"] and cands:
            out["状态"] = "ℹ️ 跳过：同一达人有更新的一行"
        elif not cands:
            out["状态"] = "➖ 本批 slip 里没有这个达人"
        else:
            # 一个达人有几单：挑含原款式的那单；挑不出来就都贴橙色请核对
            if len(cands) > 1:
                hit = [o for o in cands if any(_row_has(row, s) for row in o["rows"] for s in r["orig"])]
                cands = hit if len(hit) == 1 else cands
            o = cands[0] if len(cands) == 1 else None
            if o is None:
                out["状态"] = "⚠️ 需核对"
                out["slip页码"] = "、".join(str(p + 1) for x in cands for p in x["pages"])
                out["需要核对的地方"] = f"这个达人在 slip 上有 {len(cands)} 单，程序分不出换哪一单，都没划"
                for x in cands:
                    stamps.setdefault(x["stamp_page"], []).append(
                        (f"请核对·达人换货：{r['handle']} 有 {len(cands)} 单，不确定换哪单 → " + "；".join(
                            ln.replace("达人换货：", "") for ln in ship_lines(rec)), ORANGE))
                res.append(out)
                continue
            out["slip页码"] = "、".join(str(p + 1) for p in o["pages"])
            out["Tracking后四位"] = o["t4"] or ""
            issues = []
            hit_rows = [row for row in o["rows"] if any(_row_has(row, s) for s in r["orig"])]
            found = {s for s in r["orig"] if any(_row_has(row, s) for row in o["rows"])}
            miss = [s for s in r["orig"] if s not in found]
            if not r["orig"]:
                issues.append("表里原款式没填，slip 上没划任何一行")
            if miss:
                issues.append(f"slip 上找不到原款式：{', '.join(miss)}（这几款没划）")
            other = [row for row in o["rows"] if row not in hit_rows]
            if hit_rows and other:
                issues.append("slip 上还有没在原款式里的商品（没划，照常发）：" + "、".join(
                    _row_style(x) or x["sku_txt"] for x in other))
            if not o["t4"]:
                issues.append("slip 上读不到 Tracking")
            elif r["t4_table"] and norm_t4(r["t4_table"]) != o["t4"]:
                issues.append(f"表里 Tracking 后四位是 {r['t4_table']}，slip 上是 {o['t4']}")
            if not r["ship"]:
                issues.append("表里发货款式没填，没标绿")
            no_loc = [s for s in r["ship"] if is_nail(s, "") and not rec["locs"].get(norm_name(s))]
            if no_loc:
                issues.append(f"表里「发货库位」没写 {', '.join(no_loc)} 的库位"
                              + ("（产品图册里也没有）" if catalog_locs else "（传了产品图册就能自动补）"))
            for row in hit_rows:
                crosses.append((row["page"], row))
            items = [(ln, GREEN) for ln in ship_lines(rec)]
            if issues:
                items.append(("请核对：" + "；".join(issues), ORANGE))
            stamps.setdefault(o["stamp_page"], []).extend(items)
            out["状态"] = "⚠️ 已标注 · 需核对" if issues else "✅ 已标注"
            out["需要核对的地方"] = "；".join(issues)
        res.append(out)

    for p, row in crosses:
        _cross(doc[p], row)
    blank_of = {p: b for o in orders.values() for p, b in o["blank"].items()}
    for p, items in stamps.items():
        items = sorted(items, key=lambda x: x[1] != GREEN)
        _stamp(doc[p], blank_of[p], items)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    info = dict(n_pages=n_pages, n_orders=len(orders), no_oid=no_oid, stamped_pages=sorted(stamps),
                no_buyer=[o["oid"] for o in orders.values() if not o["buyer"]], n_from_catalog=n_from_catalog)
    return buf.getvalue(), pd.DataFrame(res), info
