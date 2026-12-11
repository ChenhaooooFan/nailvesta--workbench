"""满额赠品（卸甲笔）：判定 + 在 TikTok slip 上贴标签。

规则（12/08 起这一档，Sisley 定）：
  · 下单时间在活动期内（洛杉矶时间，按 TikTok 订单表 Created Time，起止两天都算）
  · 实付 = Order Amount − Shipping Fee After Discount（含税、不含运费；Order Amount 本身已含税，不再加税）
  · 实付 ≥ 门槛（正好等于也送）→ 送 1 支卸甲笔
  · 不分直播 / 非直播，不分档，没有买三赠一的特殊规则
  · 已取消的订单不送；订单表里找不到的订单不猜，贴「待核对」

合包（同一个物流单号下有几单，12/07 Sisley 定）：按包裹算。包裹里活动期内、没取消的订单实付加起来 ≥ 门槛
→ 这个包裹送 1 支（不按单数叠加），标签贴在包裹第一单那页；包裹里其它单不再贴。

这里只放计算，不碰 Streamlit，方便单独测试（tests/test_gift_rules.py）。
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional

import pandas as pd

# ───────────────────────── 活动设置 ─────────────────────────


@dataclass
class Campaign:
    start: date = date(2026, 12, 8)
    end: date = date(2026, 12, 14)
    threshold: Decimal = Decimal("54.99")
    gift: str = "卸甲笔"

    def describe(self) -> str:
        return (f"{self.start:%m/%d}–{self.end:%m/%d}（洛杉矶时间）下单，实付（含税、不含运费）≥ ${self.threshold} "
                f"送 1 支{self.gift}")


SEND, NO, CHECK = "送", "不送", "待核对"

# ───────────────────────── 订单表 ─────────────────────────
COL_OID = "Order ID"
COL_AMOUNT = "Order Amount"
COL_SHIP = "Shipping Fee After Discount"
COL_CREATED = "Created Time"
COL_STATUS = "Order Status"
COL_TAX = "Taxes"
COL_BUYER = "Buyer Username"
COL_TRACK = "Tracking ID"
REQUIRED = (COL_OID, COL_AMOUNT, COL_SHIP, COL_CREATED)


def is_order_export(cols) -> bool:
    cols = {str(c).strip() for c in cols}
    return {COL_OID, COL_AMOUNT, COL_CREATED} <= cols


def money(v) -> Optional[Decimal]:
    s = re.sub(r"[\s$,]|USD", "", str(v if v is not None else ""))
    if s in ("", "-", "nan", "None"):
        return None
    try:
        return Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


_TIME_FMTS = ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M",
              "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M", "%m/%d/%Y", "%Y-%m-%d")


def parse_time(v) -> Optional[datetime]:
    s = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()
    if not s:
        return None
    for f in _TIME_FMTS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            continue
    return None


def clean_id(v) -> str:
    return re.sub(r"\D", "", str(v if v is not None else ""))


def read_table(raw: bytes, name: str = "") -> pd.DataFrame:
    """CSV 或 XLSX，全部按文字读（订单号 18 位，不能变成科学计数法）。"""
    if name.lower().endswith((".xlsx", ".xls")) or raw[:2] == b"PK":
        df = pd.read_excel(io.BytesIO(raw), dtype=str)
    else:
        df = None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                df = pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False, encoding=enc)
                break
            except Exception:  # noqa: BLE001
                continue
        if df is None:
            raise ValueError("读不了这份订单表（不是 CSV / XLSX？）")
    df = df.fillna("")
    df.columns = [str(c).lstrip("﻿").strip() for c in df.columns]
    return df


@dataclass
class Order:
    oid: str
    status: str = ""
    created: Optional[datetime] = None
    amount: Optional[Decimal] = None
    shipping: Optional[Decimal] = None
    tax: Optional[Decimal] = None
    buyer: str = ""
    tracking: str = ""
    rows: int = 0
    conflict: bool = False
    problems: List[str] = field(default_factory=list)

    @property
    def paid(self) -> Optional[Decimal]:
        if self.amount is None:
            return None
        return self.amount - (self.shipping or Decimal("0"))

    @property
    def cancelled(self) -> bool:
        return "cancel" in self.status.lower()


def parse_orders(frames: List[pd.DataFrame]) -> Dict[str, Order]:
    """一份或几份订单表 → 每个唯一 Order ID 一条。订单级金额在每个商品行上重复，只算一次；
    几行写得不一样就记成问题（不取第一行蒙混）。"""
    out: Dict[str, Order] = {}
    vals: Dict[str, Dict[str, set]] = {}
    for df in frames:
        miss = [c for c in REQUIRED if c not in df.columns]
        if miss:
            raise ValueError(f"订单表缺列：{'、'.join(miss)}")
        for _, r in df.iterrows():
            oid = clean_id(r[COL_OID])
            if len(oid) < 10:           # TikTok 导出第二行是列说明，不是订单
                continue
            o = out.setdefault(oid, Order(oid))
            o.rows += 1
            v = vals.setdefault(oid, {})
            for k, col in (("status", COL_STATUS), ("created", COL_CREATED), ("amount", COL_AMOUNT),
                           ("shipping", COL_SHIP), ("tax", COL_TAX), ("buyer", COL_BUYER), ("tracking", COL_TRACK)):
                if col in df.columns:
                    s = str(r[col]).replace("\t", "").strip()
                    if s:
                        v.setdefault(k, set()).add(s)
    for oid, o in out.items():
        v = vals.get(oid, {})

        def one(k):
            s = v.get(k, set())
            if len(s) > 1:
                o.problems.append(f"{k} 在几行里写得不一样：{' / '.join(sorted(s))}")
            return sorted(s)[0] if s else ""

        o.status = one("status")
        o.buyer = one("buyer")
        o.tracking = one("tracking")
        o.created = parse_time(one("created"))
        if v.get("created") and o.created is None:
            o.problems.append(f"下单时间读不懂：{one('created')}")
        o.amount = money(one("amount"))
        o.shipping = money(one("shipping"))
        o.tax = money(one("tax"))
        if o.amount is None:
            o.problems.append("Order Amount 是空的 / 读不懂")
        if any(len(v.get(k, ())) > 1 for k in ("amount", "shipping", "created", "status")):
            o.conflict = True     # 金额 / 时间 / 状态几行不一致：不判，交给人核对
    return out


# ───────────────────────── slip ─────────────────────────


@dataclass
class SlipOrder:
    oid: str
    pages: List[int] = field(default_factory=list)      # 0 起
    tracking: str = ""
    buyer: str = ""
    created: Optional[datetime] = None                  # slip 上印的 Created Time（订单表里没有时兜底）
    stamp_page: Optional[int] = None                    # 有 Tracking 那一页（第一页）


def norm_tracking(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(s)).upper()


def parse_slip(pdf_bytes: bytes):
    """→ (orders: {oid: SlipOrder}（按 slip 顺序）, pages_no_oid: [页码 1 起], n_pages)"""
    import fitz
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    orders: Dict[str, SlipOrder] = {}
    no_oid = []
    for i, page in enumerate(doc):
        text = page.get_text("text")
        lines = text.split("\n")
        m = re.search(r"Order ID:\s*(\d{10,})", text)
        if not m:
            no_oid.append(i + 1)
            continue
        so = orders.setdefault(m.group(1), SlipOrder(m.group(1)))
        so.pages.append(i)
        for j, ln in enumerate(lines):
            if "Tracking number:" in ln and not so.tracking:
                chars = re.sub(r"[^0-9A-Za-z]", "", ln.split("Tracking number:", 1)[1])
                k = j + 1
                while k < len(lines) and re.fullmatch(r"[0-9A-Za-z]{1,4}", lines[k].strip()):
                    chars += lines[k].strip()           # 单号太长折行
                    k += 1
                so.tracking = chars.upper()
                if so.stamp_page is None:
                    so.stamp_page = i
            if "Buyer ID:" in ln and not so.buyer:
                so.buyer = ln.split("Buyer ID:", 1)[1].strip()
            if "Created Time:" in ln and so.created is None:
                so.created = parse_time(ln.split("Created Time:", 1)[1])
        if so.stamp_page is None and len(so.pages) == 1:
            so.stamp_page = i
    doc.close()
    for so in orders.values():
        if so.stamp_page is None:
            so.stamp_page = so.pages[0]
    return orders, no_oid, len(no_oid) + sum(len(o.pages) for o in orders.values())


# ───────────────────────── 判定 ─────────────────────────


@dataclass
class Decision:
    oid: str
    verdict: str            # 送 / 不送 / 待核对
    reason: str
    label: str = ""         # 贴在 slip 上的字；空 = 不贴
    paid: Optional[Decimal] = None
    created: Optional[datetime] = None
    created_src: str = ""
    in_window: Optional[bool] = None
    group: List[str] = field(default_factory=list)   # 同包裹的其它订单


def decide(slip: Dict[str, SlipOrder], orders: Dict[str, Order], camp: Campaign) -> Dict[str, Decision]:
    out: Dict[str, Decision] = {}
    th = camp.threshold
    for oid, so in slip.items():
        o = orders.get(oid)
        if o is None:
            # 12-11 修：slip 上自己写着下单时间、而且不在活动期 → 不管订单表有没有这单都不送，不用贴「请核对」
            if so.created is not None and not (camp.start <= so.created.date() <= camp.end):
                d = Decision(oid, NO, f"不在活动期（slip 上 {so.created:%m/%d %H:%M} 下单；订单表里没这单）",
                             created=so.created, created_src="slip")
                d.in_window = False
                out[oid] = d
                continue
            out[oid] = Decision(oid, CHECK, "订单表里找不到这一单（订单表时间范围没盖住？）",
                                label=f"{camp.gift}？订单表里没这单，请核对", created=so.created, created_src="slip")
            continue
        created, src = (o.created, "订单表") if o.created else (so.created, "slip")
        d = Decision(oid, NO, "", paid=o.paid, created=created, created_src=src)
        d.in_window = None if created is None else (camp.start <= created.date() <= camp.end)
        if o.conflict:
            d.verdict, d.reason = CHECK, "；".join(o.problems)
        elif o.cancelled:
            d.verdict, d.reason = NO, f"订单已取消（{o.status}）"
        elif created is None:
            d.verdict, d.reason = CHECK, "读不到下单时间"
        elif not d.in_window:
            d.verdict, d.reason = NO, f"不在活动期（{created:%m/%d %H:%M} 下单）"
        elif o.paid is None:
            d.verdict, d.reason = CHECK, "；".join(o.problems) or "金额读不到"
        elif o.paid >= th:
            d.verdict, d.reason = SEND, f"实付 ${o.paid} ≥ ${th}"
        else:
            d.verdict, d.reason = NO, f"实付 ${o.paid} < ${th}"
        if d.verdict == CHECK:
            d.label = f"{camp.gift}？请核对"
        elif d.verdict == SEND:
            d.label = f"满额赠：{camp.gift}"
        out[oid] = d

    # 合包：同一个完整物流单号下有几单
    groups: Dict[str, List[str]] = {}
    for oid, so in slip.items():
        t = norm_tracking(so.tracking)
        if t:
            groups.setdefault(t, []).append(oid)
    for t, oids in groups.items():
        if len(oids) < 2:
            continue
        for oid in oids:
            out[oid].group = [x for x in oids if x != oid]
        ds = [out[x] for x in oids]
        ok = [d for d in ds if d.in_window and d.paid is not None and d.verdict != CHECK
              and not orders.get(d.oid, Order(d.oid)).cancelled]
        total = sum((d.paid for d in ok), Decimal("0"))
        if total >= th:
            first = ds[0]
            for d in ds:
                if d in ok or d.verdict == SEND:
                    d.verdict = SEND
                    d.reason = f"合包 {len(oids)} 单合计 ${total} ≥ ${th}，整个包裹送 1 支"
                    d.label = ""
                elif d.verdict == CHECK:          # 包裹已经达标：这单查不查都不影响送不送
                    d.reason += f"（包裹其它单合计已达标，已送 1 支）"
                    d.label = ""
            first.label = f"满额赠：{camp.gift}" if first.verdict == SEND else first.label
            if first.verdict != SEND:             # 第一单本身查不到：标签贴在第一个达标的单上
                next(d for d in ds if d.verdict == SEND).label = f"满额赠：{camp.gift}"
            for d in ds:
                if d.verdict == SEND and not d.label:
                    d.reason += f"（标签贴在同包裹 {next(x.oid for x in ds if x.label and x.verdict == SEND)} 那页）"
        else:
            for d in ds:
                if d.verdict == NO and d in ok:
                    d.reason = f"合包 {len(oids)} 单合计 ${total} < ${th}"
    return out


def outside_slip(orders: Dict[str, Order], slip: Dict[str, SlipOrder], camp: Campaign) -> List[Order]:
    """订单表里达标、但这批 slip 没有的（多半是别的批次）。"""
    res = []
    for oid, o in orders.items():
        if oid in slip or o.cancelled or o.created is None or o.paid is None:
            continue
        if camp.start <= o.created.date() <= camp.end and o.paid >= camp.threshold:
            res.append(o)
    return res


# ───────────────────────── 贴标签 ─────────────────────────
BLUE = (0.69, 0.85, 1.0)
ORANGE = (1.0, 0.70, 0.35)


def _label_rect(page):
    """标签放在「Tracking number」那一行右边（条形码下面、表头上面）。这里不挡字，
    也不跟 B4 程序抢位置（B4 贴在页面最下面的空白处）。"""
    import fitz
    pw = page.rect.width
    hits = page.search_for("Tracking number")
    if not hits:
        return fitz.Rect(pw * 0.45, 4, pw - 6, 26)
    h = hits[0]
    words = page.get_text("words")
    same = [w for w in words if abs((w[1] + w[3]) / 2 - (h.y0 + h.y1) / 2) < 3 and w[0] >= h.x0]
    x_end = max([w[2] for w in same] + [h.x1])
    y_mid = (h.y0 + h.y1) / 2
    x0 = max(x_end + 6, pw * 0.5)
    if pw - 6 - x0 < 70:                # 单号太长，右边放不下：放到页面顶部左边的空白（标题右边）
        top = page.search_for("Packing Slip")
        y = top[0].y1 if top else 22
        return fitz.Rect(pw * 0.42, max(2, y - 20), pw * 0.42 + 120, y)
    y0 = y_mid - 10
    for dr in page.get_drawings():        # 条形码在上面：别压到它
        b = dr["rect"]
        if b.y1 <= y_mid and b.x1 > x0 and b.y1 > y0 - 1:
            y0 = max(y0, b.y1 + 1.5)
    for im in page.get_image_info():
        b = fitz.Rect(im["bbox"])
        if b.y1 <= y_mid and b.x1 > x0 and b.y1 > y0 - 1:
            y0 = max(y0, b.y1 + 1.5)
    return fitz.Rect(x0, y0, pw - 6, max(y0 + 16, y_mid + 10))


def annotate(pdf_bytes: bytes, slip: Dict[str, SlipOrder], decisions: Dict[str, Decision], font_path: str) -> bytes:
    import fitz
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    for oid, d in decisions.items():
        if not d.label:
            continue
        page = doc[slip[oid].stamp_page]
        r = _label_rect(page)
        color = BLUE if d.verdict == SEND else ORANGE
        page.draw_rect(r, color=(0.1, 0.1, 0.1), fill=color, width=0.8, overlay=True)
        page.insert_font(fontname="nvcjk", fontfile=font_path)
        inner = fitz.Rect(r.x0 + 3, r.y0, r.x1 - 3, r.y1)
        for fs in (13, 12, 11, 10, 9, 8, 7, 6, 5):
            # 先量一下能不能一行放下（insert_textbox 放不下返回负数、什么也不画）
            fnt = fitz.Font(fontfile=font_path)
            if fnt.text_length(d.label, fontsize=fs) <= inner.width - 2 or fs == 5:
                break
        y = r.y0 + (r.height + fs * 0.72) / 2
        page.insert_text((inner.x0 + 1, y), d.label, fontname="nvcjk", fontsize=fs, color=(0, 0, 0))
    doc.subset_fonts()
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out


# ───────────────────────── 结果表 ─────────────────────────


def result_rows(slip, orders, decisions) -> pd.DataFrame:
    rows = []
    for oid, so in slip.items():
        o, d = orders.get(oid), decisions[oid]
        rows.append({
            "结论": d.verdict,
            "slip页码": "、".join(str(p + 1) for p in so.pages),
            "Order ID": oid,
            "买家 Handle": so.buyer or (o.buyer if o else ""),
            "物流单号": so.tracking,
            "下单时间（洛杉矶）": d.created.strftime("%Y-%m-%d %H:%M") if d.created else "",
            "时间来源": d.created_src,
            "订单状态": o.status if o else "",
            "Order Amount": float(o.amount) if o and o.amount is not None else None,
            "运费（Shipping Fee After Discount）": float(o.shipping) if o and o.shipping is not None else None,
            "税（已含在 Order Amount 里）": float(o.tax) if o and o.tax is not None else None,
            "实付（含税不含运费）": float(d.paid) if d.paid is not None else None,
            "原因": d.reason,
            "slip 上贴的字": d.label,
            "同包裹的其它订单": " / ".join(d.group),
        })
    return pd.DataFrame(rows)


def to_excel(df: pd.DataFrame, camp: Campaign) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        df.to_excel(xw, sheet_name="全部订单", index=False, startrow=1)
        wb, ws = xw.book, xw.sheets["全部订单"]
        ws.write(0, 0, "规则：" + camp.describe())
        txt = wb.add_format({"num_format": "@"})
        mny = wb.add_format({"num_format": "0.00"})
        fills = {SEND: wb.add_format({"bg_color": "#B0D9FF"}), CHECK: wb.add_format({"bg_color": "#FFB35A"})}
        for i, c in enumerate(df.columns):
            w = max(10, min(40, int(df[c].astype(str).str.len().max() if len(df) else 10) + 2))
            ws.set_column(i, i, w, mny if df[c].dtype.kind == "f" else txt)
        for r, v in enumerate(df["结论"] if len(df) else []):
            if v in fills:
                ws.write(r + 2, 0, v, fills[v])
        ws.freeze_panes(2, 0)
        if len(df):
            ws.autofilter(1, 0, len(df) + 1, len(df.columns) - 1)
    return buf.getvalue()


# ───────────────────────── 送出去的笔 → 库存扣减 ─────────────────────────
# B4 页判定完，把「今天哪些订单送了笔」存成一份记录（kind=PEN_KIND）；「B 链库存扣减」页读它扣卸甲笔库存。
# 合包的一个包裹只在第一张订单上有标签 → 一个包裹只记 1 支。
PEN_KIND = "满额送笔记录"
PEN_COLS = ["Order ID", "物流单号", "买家 Handle"]


def pen_record(slip, decisions) -> bytes:
    rows = [{"Order ID": oid, "物流单号": slip[oid].tracking, "买家 Handle": slip[oid].buyer}
            for oid, d in decisions.items() if d.verdict == SEND and d.label]
    return pd.DataFrame(rows, columns=PEN_COLS).to_csv(index=False).encode("utf-8-sig")


def pens_from_records(raws) -> Dict[str, dict]:
    """今天所有记录（同一单重跑多次、多份 slip 都只算一次）→ {Order ID: 行}。"""
    import io as _io
    out: Dict[str, dict] = {}
    for raw in raws:
        df = pd.read_csv(_io.BytesIO(raw), dtype=str, keep_default_na=False, encoding="utf-8-sig")
        for r in df.to_dict("records"):
            if r.get("Order ID"):
                out.setdefault(r["Order ID"], r)
    return out
