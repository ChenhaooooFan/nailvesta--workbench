"""链接排序：每周给 5 条总链接排款（Best Seller / Dreamwear / Top Trend / New Drop / LIVE POP UP SALE & Last chance）。

只要传：Lark 产品图册 + TikTok All order（Best Seller 每月多传一份全年 All order，生成「年度存档」）。
规则来自 5 份排序 SOP（Lark wiki），以及 Sisley 12/08 定的口径：
  · 只算 TikTok 订单，独立站不算
  · 销量 = 有效销售件数：排除取消单、整单 0 元的单（= 寄给达人的样品单）、0 元商品行（赠品）
  · 能入选 = 美甲款 且 上架状态 主推中 / 在售中；待下架 按各链接 SOP（Best Seller 不要，其它可以）；
    待上架 / 已下架 / 空白都不入选
  · 「最近 7 天」= 运行日前一天往前数 7 天（周二跑 → 上周二到这周一）
  · New Drop Top 15 = 上架 30 天内的新款按最近 7 天收入排；非美甲款跳过；不够 15 款从其它在架款按收入补
  · LIVE POP UP / Last chance：图册【新】加入 Secret Collection 日期早于运行日的款；
    待下架款按最近 7 天销量排在前，其余按图册行序接在后面
  · Secret Collection 日期用图册【新】那列
这里只放计算，不碰 Streamlit，方便单独测试（tests/test_link_sort.py）。
"""
from __future__ import annotations

import calendar
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

import pandas as pd

# ───────────────────────── 口径常量 ─────────────────────────
NAIL_SHAPES = ("Square", "Almond", "Stiletto", "duck", "Coffin", "Oval", "Round")   # 甲型列里出现这些 = 美甲款
NON_NAIL_SHAPES = ("美甲配件", "B 链耗材", "B链耗材")
FORCE_EXCLUDE = {"nail glue remover pen", "nail tip clipper"}       # Dreamwear SOP：品类标错也排除
ON_SHELF = {"主推中", "在售中"}
PENDING = "待下架"
_HIDDEN = re.compile(r"[​-‏⁠﻿ ]")
_PREFIX = re.compile(r"[A-Z]{2,4}\d{3}")

LINKS = ["Best Seller", "Dreamwear", "Top Trend", "New Drop", "LIVE POP UP SALE & Last chance"]
YES, NO_ = "是", "否"


def nk(s) -> str:
    """比名字用：去首尾空格、小写、空格合一。"""
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def minus_month(d: date) -> date:
    """往前推一个自然月的同一天；前一个月没有这一天就取那个月最后一天（3/31 → 2/28）。"""
    y, m = (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


# ───────────────────────── 读表 ─────────────────────────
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
            raise ValueError(f"读不了这份文件（{name}）：不是 CSV / XLSX？")
    df = df.fillna("")
    df.columns = [str(c).lstrip("﻿").strip() for c in df.columns]
    return df


def _date(v) -> Optional[date]:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    if not s or s.lower() in ("nan", "none", "nat"):
        return None
    for f in ("%Y/%m/%d", "%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
              "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    try:                                   # Excel 里存成日期数值 / 带时区的写法
        t = pd.to_datetime(s)
        return None if pd.isna(t) else t.date()
    except Exception:  # noqa: BLE001
        return None


def _num(v) -> Optional[float]:
    s = re.sub(r"[\s$,]|USD", "", str(v if v is not None else ""))
    if s in ("", "-", "nan", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


# ───────────────────────── 产品图册 ─────────────────────────
@dataclass
class Style:
    key: str                 # 图册 SKU 的第一个款号（NOX044）
    name: str                # 图册英文名（去首尾空格）
    row: int                 # 图册里第几行（Excel 行号，表头是第 1 行）
    shape: str
    status: str
    launch: Optional[date]
    secret: Optional[date]   # 【新】加入 Secret Collection 日期
    secret_raw: str = ""
    launch_raw: str = ""
    nail: bool = True
    skus: Tuple[str, ...] = ()

    @property
    def square(self) -> bool:
        return "square" in self.shape.lower()

    @property
    def pending(self) -> bool:
        return self.status == PENDING

    def eligible(self, allow_pending: bool) -> bool:
        if not self.nail:
            return False
        return self.status in ON_SHELF or (allow_pending and self.pending)


CATALOG_COLS = ("SKU", "款式英文名称", "甲型", "上架状态", "上架时间")


def is_catalog(cols) -> bool:
    return set(CATALOG_COLS) <= {str(c).strip() for c in cols}


def _secret_col(cols) -> Optional[str]:
    for c in cols:
        s = str(c).lower()
        if "secret" in s and "新" in s and "旧" not in s:
            return c
    return None


@dataclass
class Catalog:
    styles: List[Style]
    by_key: Dict[str, Style]
    by_prefix: Dict[str, Style]
    issues: pd.DataFrame
    has_secret: bool


def load_catalog(df: pd.DataFrame) -> Catalog:
    miss = [c for c in CATALOG_COLS if c not in df.columns]
    if miss:
        raise ValueError(f"产品图册缺这些列：{'、'.join(miss)}。请从 Lark 产品图册导出「当前数据表全部数据」。")
    sc = _secret_col(df.columns)
    styles, by_key, by_prefix, issues = [], {}, {}, []
    for i, r in df.reset_index(drop=True).iterrows():
        skus = tuple(dict.fromkeys(_PREFIX.findall(str(r["SKU"]).upper())))
        name = re.sub(r"\s+", " ", str(r["款式英文名称"])).strip()
        if not skus or not name:
            continue                                  # 包材（N1…N9）、空行
        shape = str(r["甲型"]).strip()
        nail = (any(s.lower() in shape.lower() for s in NAIL_SHAPES) and shape not in NON_NAIL_SHAPES
                and nk(name) not in FORCE_EXCLUDE)
        launch_raw = str(r["上架时间"]).strip()
        secret_raw = str(r[sc]).strip() if sc else ""
        st_ = Style(key=skus[0], name=name, row=i + 2, shape=shape, status=str(r["上架状态"]).strip(),
                    launch=_date(launch_raw), secret=_date(secret_raw), secret_raw=secret_raw,
                    launch_raw=launch_raw, nail=nail, skus=skus)
        if launch_raw and st_.launch is None:
            issues.append({"图册行": st_.row, "款式": name, "问题": f"上架时间读不出来：{launch_raw}"})
        if secret_raw and st_.secret is None:
            issues.append({"图册行": st_.row, "款式": name, "问题": f"Secret Collection 日期读不出来：{secret_raw}"})
        dup = [p for p in skus if p in by_prefix]
        if dup:
            issues.append({"图册行": st_.row, "款式": name,
                           "问题": f"SKU {dup[0]} 和第 {by_prefix[dup[0]].row} 行（{by_prefix[dup[0]].name}）重复，用前一行"})
        if st_.key in by_prefix:
            continue                                  # 同一个款号出现两次：只用前一行，后一行不参加排名
        styles.append(st_)
        by_key.setdefault(st_.key, st_)
        for p in skus:
            by_prefix.setdefault(p, st_)
    names = {}
    for s in styles:
        if s.nail and nk(s.name) in names and names[nk(s.name)].key != s.key:
            issues.append({"图册行": s.row, "款式": s.name, "问题": f"英文名和第 {names[nk(s.name)].row} 行重名（SKU 不同）"})
        names.setdefault(nk(s.name), s)
    return Catalog(styles, by_key, by_prefix, pd.DataFrame(issues, columns=["图册行", "款式", "问题"]), bool(sc))


# ───────────────────────── 订单 ─────────────────────────
ORDER_COLS = ("Order ID", "Order Status", "Seller SKU", "Quantity", "Order Amount", "Created Time")


@dataclass
class Orders:
    lines: pd.DataFrame          # 有效行：key, day, units, revenue
    unmatched: pd.DataFrame      # 有效但对不上图册的行（按 SKU 汇总）
    stats: Dict[str, int]
    first_day: Optional[date]
    last_day: Optional[date]


def load_orders(tables: List[Tuple[str, pd.DataFrame]], catalog: Catalog) -> Orders:
    """多份 All order 合并。同一份文件里的行全部算；后面的文件里和前面文件完全相同的行（同一订单、同一 SKU ID、
    同一 Seller SKU、同数量、同下单时间）当作重复导出，只算一次。"""
    keep, seen = [], set()
    st = dict(rows=0, dup=0, cancel=0, sample=0, zero_line=0, bad_date=0, used=0)
    for fname, df in tables:
        miss = [c for c in ORDER_COLS if c not in df.columns]
        if miss:
            raise ValueError(f"{fname} 不像 TikTok All order（缺 {'、'.join(miss)}）。")
        here = set()
        for _, r in df.iterrows():
            oid = re.sub(r"\D", "", str(r["Order ID"]))
            if not oid:
                continue                               # TikTok 导出第二行是列说明
            st["rows"] += 1
            sku = re.sub(r"\s+", "", _HIDDEN.sub("", str(r["Seller SKU"]))).upper()
            sig = (oid, re.sub(r"\D", "", str(r.get("SKU ID", ""))), sku, str(r["Quantity"]).strip(),
                   str(r["Created Time"]).strip())
            if sig in seen:
                st["dup"] += 1
                continue
            here.add(sig)
            status = f"{r['Order Status']} {r.get('Order Substatus', '')}".lower()
            if "cancel" in status:
                st["cancel"] += 1
                continue
            amt = _num(r["Order Amount"])
            if amt is not None and amt <= 0:
                st["sample"] += 1                      # 整单 0 元 = 寄给达人的样品
                continue
            sub = _num(r.get("SKU Subtotal After Discount", ""))
            if sub is not None and sub <= 0:
                st["zero_line"] += 1                   # 付费单里的 0 元行 = 赠品
                continue
            day = _date(r["Created Time"])
            if day is None:
                st["bad_date"] += 1
                continue
            q = _num(r["Quantity"]) or 0
            m = _PREFIX.match(sku)
            style = catalog.by_prefix.get(m.group(0)) if m else None
            keep.append(dict(key=style.key if style else "", pfx=m.group(0) if m else sku, day=day, units=q, revenue=sub or 0.0,
                             sku=sku, variation=str(r.get("Variation", "")).strip(), file=fname))
        seen |= here
    lines = pd.DataFrame(keep, columns=["key", "pfx", "day", "units", "revenue", "sku", "variation", "file"])
    st["used"] = len(lines)
    um = lines[lines["key"] == ""]
    unmatched = (um.groupby("pfx", as_index=False)
                 .agg(件数=("units", "sum"), 例子=("variation", "first"), 最早=("day", "min"), 最晚=("day", "max"))
                 .rename(columns={"pfx": "款号 / Seller SKU"}).sort_values("件数", ascending=False))
    return Orders(lines[lines["key"] != ""].reset_index(drop=True), unmatched.reset_index(drop=True), st,
                  lines["day"].min() if len(lines) else None, lines["day"].max() if len(lines) else None)


def missing_styles(orders: Orders) -> pd.DataFrame:
    """订单里像美甲款号（三个字母 + 三位数）、但图册里没有的：销量没算进任何排名。"""
    u = orders.unmatched
    return u[u["款号 / Seller SKU"].str.fullmatch(r"[A-Z]{3}\d{3}")].reset_index(drop=True)


def sales(orders: Orders, start: date, end: date, what: str = "units") -> Dict[str, float]:
    """[start, end] 两端都算，按款汇总件数（或收入）。"""
    d = orders.lines
    d = d[(d["day"] >= start) & (d["day"] <= end)]
    return d.groupby("key")[what].sum().to_dict()


def coverage_gap(orders: Orders, start: date, end: date) -> str:
    """订单文件没覆盖到统计范围时，返回一句提醒；覆盖到了返回空字符串。"""
    if orders.first_day is None:
        return "订单表里没有有效订单"
    gaps = []
    if orders.first_day > start:
        gaps.append(f"订单最早只到 {orders.first_day:%m/%d}，统计要从 {start:%m/%d} 开始")
    if orders.last_day < end:
        gaps.append(f"订单最晚只到 {orders.last_day:%m/%d}，统计要到 {end:%m/%d}")
    return "；".join(gaps)


# ───────────────────────── 通用 ─────────────────────────
@dataclass
class Result:
    link: str
    table: pd.DataFrame                       # 主表（最终排序）
    status: str = "已生成"                    # 已生成 / 待核对 / 待补足授权 …
    notes: List[Tuple[str, str]] = field(default_factory=list)          # 核对说明：(项目, 内容)
    checks: List[Tuple[str, pd.DataFrame]] = field(default_factory=list)  # 要人看的：(标题, 明细)
    extra: Dict[str, pd.DataFrame] = field(default_factory=dict)          # 其它工作表
    highlight_col: str = ""                   # 这一列 == highlight_val 的行标浅黄
    highlight_val: str = ""

    def note(self, k, v):
        self.notes.append((k, str(v)))


def _order_key(s: Style, sold: Dict[str, float]):
    return (-sold.get(s.key, 0), nk(s.name))


def _period(a: date, b: date) -> str:
    return f"{a:%Y-%m-%d} 至 {b:%Y-%m-%d}（两天都算，洛杉矶日期）"


def _common_notes(res: Result, orders: Orders, catalog: Catalog):
    s = orders.stats
    res.note("订单文件", "、".join(sorted(set(orders.lines["file"]))) or "（无）")
    res.note("订单覆盖", f"{orders.first_day} 至 {orders.last_day}" if orders.first_day else "无有效订单")
    res.note("订单行处理", f"读到 {s['rows']} 行；排除 取消 {s['cancel']}、整单 0 元（达人样品）{s['sample']}、"
                        f"0 元商品行（赠品）{s['zero_line']}、重复导出 {s['dup']}、日期读不出 {s['bad_date']}；"
                        f"有效 {s['used']} 行")
    if len(orders.unmatched):
        res.note("对不上图册的订单", f"{len(orders.unmatched)} 个 SKU、{int(orders.unmatched['件数'].sum())} 件"
                                   "（工具包 / 赠品 / AUCTION 等，不参加排名）")
    res.note("入选口径", "美甲款且上架状态为 主推中 / 在售中（待下架按本链接规则）；待上架、已下架、空白不入选；"
                      "非美甲（美甲配件、B 链耗材、卸甲笔、指甲剪等）不入选")


def _yn(b) -> str:
    return YES if b else NO_


# ───────────────────────── Dreamwear ─────────────────────────
def dreamwear(catalog: Catalog, orders: Orders, run: date, authorized: bool = False, approver: str = "",
              target: int = 100) -> Result:
    end = run - timedelta(days=1)
    start = end - timedelta(days=29)
    sold = sales(orders, start, end)
    pool = [s for s in catalog.styles if s.eligible(allow_pending=True)]
    board = sorted([s for s in pool if sold.get(s.key, 0) > 0], key=lambda s: _order_key(s, sold))
    rank = {s.key: i + 1 for i, s in enumerate(board)}
    new = sorted([s for s in pool if s.launch and start <= s.launch <= end], key=lambda s: _order_key(s, sold))
    pend = sorted([s for s in pool if s.pending], key=lambda s: _order_key(s, sold))
    groups = [("销量 Top 10", board[:10]), ("近一个月新款", new), ("销量第 11–50 名", board[10:50]),
              ("方形且待下架款式", [s for s in pend if s.square]), ("待下架销量 Top 10", pend[:10])]
    rows, seen, counts = [], set(), {}

    def add(cands, cat, supplement=False):
        n = 0
        for s in cands:
            if len(rows) >= target:
                break
            if s.key in seen:
                continue
            seen.add(s.key)
            n += 1
            rows.append(dict(排名=len(rows) + 1, 英文款式名称=s.name,
                             入选状态="待人工核对" if supplement else "确定入选",
                             核对原因=f"授权补足候选，原销量排名 {rank.get(s.key)}" if supplement else "",
                             所属排序类别=cat, 有效销量=int(sold.get(s.key, 0)), 原销量名次=rank.get(s.key, ""),
                             是否为近一个月新款=_yn(s.launch and start <= s.launch <= end),
                             是否为方形款=_yn(s.square), 是否待下架=_yn(s.pending), SKU=s.key))
        counts[cat] = n

    for cat, cands in groups:
        add(cands, cat)
    base = len(rows)
    res_status = "已生成"
    if base < target:
        if authorized:
            add(board[50:], "销量排名51名以后补足（本次授权）", supplement=True)
            if len(rows) < target:
                res_status = "合格候选不足"
        else:
            res_status = "待补足授权"
    for r in rows:                     # 没有甲型就判断不了方形 → 待核对
        s = catalog.by_key[r["SKU"]]
        if r["入选状态"] == "确定入选" and s.pending and not s.shape:
            r["入选状态"], r["核对原因"] = "待人工核对", "图册没有甲型，无法确认是否方形"
    table = pd.DataFrame(rows, columns=["排名", "英文款式名称", "入选状态", "核对原因", "所属排序类别", "有效销量",
                                        "原销量名次", "是否为近一个月新款", "是否为方形款", "是否待下架", "SKU"])
    res = Result("Dreamwear", table, res_status, highlight_col="入选状态", highlight_val="待人工核对")
    gap = coverage_gap(orders, start, end)
    if gap:
        res.status = "待核对" if res.status == "已生成" else res.status
        res.checks.append((f"订单没覆盖满 30 天：{gap}", pd.DataFrame()))
    res.note("订单统计范围 / 新款范围", _period(start, end))
    for cat, _ in groups:
        res.note(f"入选数：{cat}", counts.get(cat, 0))
    if "销量排名51名以后补足（本次授权）" in counts:
        res.note("入选数：授权补足", counts["销量排名51名以后补足（本次授权）"])
    res.note("五段合计", base)
    res.note("确定入选", int((table["入选状态"] == "确定入选").sum()))
    res.note("待人工核对", int((table["入选状态"] == "待人工核对").sum()))
    res.note("去重后款式总数", len(table))
    res.note("补足授权", f"已授权（{approver or '未填授权人'}）" if authorized else "未授权")
    if len(table) < target:
        res.note("缺口", f"{target - len(table)} 款")
        res.checks.append((f"只排出 {len(table)} 款，还差 {target - len(table)} 款（{res_status}）", pd.DataFrame()))
    res.note("强制排除", "Nail Glue Remover Pen、Nail Tip Clipper 及所有非美甲款")
    _common_notes(res, orders, catalog)
    return res


# ───────────────────────── Top Trend ─────────────────────────
def top_trend(catalog: Catalog, orders: Orders, run: date) -> Result:
    start, end = minus_month(run), run
    sold = sales(orders, start, end)
    pool = [s for s in catalog.styles if s.eligible(allow_pending=True)]
    board = sorted([s for s in pool if sold.get(s.key, 0) > 0], key=lambda s: _order_key(s, sold))
    rank = {s.key: i + 1 for i, s in enumerate(board)}
    is_new = lambda s: bool(s.launch and start <= s.launch <= end)  # noqa: E731
    new = sorted([s for s in pool if is_new(s)], key=lambda s: _order_key(s, sold))
    pend5 = sorted([s for s in pool if s.pending], key=lambda s: _order_key(s, sold))[:5]
    groups = [("销量 Top 10", board[:10]), ("近一个月新款", new), ("销量第11–30名", board[10:30]),
              ("待下架销量 Top 5", pend5)]
    rows, seen, counts = [], set(), {}
    for cat, cands in groups:
        n = 0
        for s in cands:
            if s.key in seen:
                continue
            seen.add(s.key)
            n += 1
            rows.append({"最终排序": len(rows) + 1, "英文款式名称": s.name, "所属排序类别": cat,
                         "近一个月销量": int(sold.get(s.key, 0)), "销量总排名": rank.get(s.key, ""),
                         "是否为近一个月新款": _yn(is_new(s)), "是否待下架": _yn(s.pending), "SKU": s.key})
        counts[cat] = n
    res = Result("Top Trend", pd.DataFrame(rows, columns=["最终排序", "英文款式名称", "所属排序类别", "近一个月销量",
                                                          "销量总排名", "是否为近一个月新款", "是否待下架", "SKU"]))
    gap = coverage_gap(orders, start, end - timedelta(days=1))   # 运行当天的单通常还没导出，不算缺
    if gap:
        res.status = "待核对"
        res.checks.append((f"订单没覆盖满统计范围：{gap}", pd.DataFrame()))
    res.note("销量 / 上新统计范围", _period(start, end))
    for cat, _ in groups:
        res.note(f"入选数：{cat}", counts[cat])
    res.note("总款数", len(rows))
    _common_notes(res, orders, catalog)
    return res


# ───────────────────────── New Drop ─────────────────────────
def new_drop(catalog: Catalog, orders: Orders, run: date, top_n: int = 15) -> Result:
    w_end = run - timedelta(days=1)
    w_start = w_end - timedelta(days=6)
    rev = sales(orders, w_start, w_end, "revenue")
    units = sales(orders, w_start, w_end, "units")
    n_start = run - timedelta(days=30)                       # Top 15 的「30 天内新款」
    m_start = minus_month(run)                               # 后段「近一个月新款」
    pool = [s for s in catalog.styles if s.eligible(allow_pending=True)]
    in30 = lambda s: bool(s.launch and n_start <= s.launch <= run)    # noqa: E731
    inm = lambda s: bool(s.launch and m_start <= s.launch <= run)     # noqa: E731
    by_rev = lambda s: (-rev.get(s.key, 0), -units.get(s.key, 0), nk(s.name))  # noqa: E731
    new30 = sorted([s for s in pool if in30(s)], key=by_rev)
    top = new30[:top_n]
    filled = []
    if len(top) < top_n:                                       # 12/08 卡片推荐：从其它在架款按收入补
        rest = sorted([s for s in pool if s.key not in {t.key for t in top}], key=by_rev)
        filled = rest[:top_n - len(top)]
    rows = []
    for s in top + filled:
        rows.append({"最终位置": len(rows) + 1, "英文款式名称": s.name, "上架时间": s.launch_raw,
                     "最近7天收入($)": round(rev.get(s.key, 0), 2), "最近7天销量": int(units.get(s.key, 0)),
                     "是否近一个月新款": _yn(inm(s)), "是否属于 Top 15": YES,
                     "排序类别": "Top 15" if s in top else "Top 15（新款不足，按收入补位）", "备注": "", "SKU": s.key})
    seen = {r["SKU"] for r in rows}
    tail = [s for s in pool if inm(s) and s.key not in seen]
    tail.sort(key=lambda s: (-(s.launch.toordinal()), s.row))
    for s in tail:
        rows.append({"最终位置": len(rows) + 1, "英文款式名称": s.name, "上架时间": s.launch_raw,
                     "最近7天收入($)": round(rev.get(s.key, 0), 2), "最近7天销量": int(units.get(s.key, 0)),
                     "是否近一个月新款": YES, "是否属于 Top 15": NO_, "排序类别": "近月榜外新款", "备注": "",
                     "SKU": s.key})
    res = Result("New Drop", pd.DataFrame(rows), highlight_col="排序类别",
                 highlight_val="Top 15（新款不足，按收入补位）")
    # 待核对：日期有问题的在架美甲款
    bad = [{"图册行": s.row, "款式": s.name, "上架时间": s.launch_raw or "（空白）",
            "问题": "上架时间是空的" if not s.launch_raw else ("读不出日期" if not s.launch else "上架时间在运行日之后")}
           for s in pool if (not s.launch) or s.launch > run]
    if bad:
        res.checks.append(("这些在架款上架时间有问题，没算进新款", pd.DataFrame(bad)))
    gap = coverage_gap(orders, w_start, w_end)
    if gap:
        res.status = "待核对"
        res.checks.append((f"订单没覆盖满最近 7 天：{gap}", pd.DataFrame()))
    if len(top) + len(filled) < top_n:
        res.status = "待核对"
        res.checks.append((f"Top 15 只排出 {len(top) + len(filled)} 款", pd.DataFrame()))
    res.note("收入 / 销量统计范围（最近 7 天）", _period(w_start, w_end))
    res.note("Top 15 新款范围（30 天内上架）", _period(n_start, run))
    res.note("后段近一个月新款范围", _period(m_start, run))
    res.note("Top 15 排法", "30 天内上架的美甲新款按最近 7 天收入从高到低；非美甲款（工具套装等）跳过；"
                          "新款不够 15 款时从其它在架美甲款按收入补位")
    res.note("Top 15 新款数", len(top))
    res.note("Top 15 补位款数", len(filled))
    res.note("近月榜外新款数", len(tail))
    res.note("最终款数", len(rows))
    _common_notes(res, orders, catalog)
    return res


# ───────────────────────── LIVE POP UP SALE & Last chance ─────────────────────────
def latest_batch_date(run: date) -> date:
    """运行日所在周（周一为一周起点）的上一周四。"""
    return run - timedelta(days=run.weekday()) - timedelta(days=4)


def live_popup(catalog: Catalog, orders: Orders, run: date) -> Result:
    w_end = run - timedelta(days=1)
    w_start = w_end - timedelta(days=6)
    sold = sales(orders, w_start, w_end)
    batch = latest_batch_date(run)
    skipped = []
    elig = []
    for s in catalog.styles:
        if not s.secret_raw:
            continue
        if not s.nail:
            skipped.append((s, "不是美甲款"))
        elif s.secret is None:
            skipped.append((s, f"加入日期读不出来：{s.secret_raw}"))
        elif s.secret >= run:
            skipped.append((s, f"加入日期 {s.secret:%m/%d} 不早于运行日"))
        elif not s.eligible(allow_pending=True):
            skipped.append((s, f"上架状态「{s.status or '空白'}」不入选"))
        else:
            elig.append(s)
    front = sorted([s for s in elig if s.pending], key=lambda s: _order_key(s, sold))
    tail = [s for s in elig if not s.pending]                 # 图册行序
    rows = []
    for seg, lst in (("待下架销量排序", front), ("图册补充", tail)):
        for s in lst:
            lab = "最新一期" if s.secret == batch else ("历史款" if s.secret < batch else "其他符合日期款式")
            rows.append({"最终位置": len(rows) + 1, "英文款式名称": s.name, "SKU": s.key,
                         "最近7天销量": int(sold.get(s.key, 0)), "加入日期": f"{s.secret:%Y/%m/%d}", "批次": lab,
                         "排序段": seg, "上架状态": s.status, "图册行": s.row})
    res = Result("LIVE POP UP SALE & Last chance", pd.DataFrame(rows))
    if not catalog.has_secret:
        res.status = "待核对"
        res.checks.append(("图册里没找到【新】加入 Secret Collection 日期这一列", pd.DataFrame()))
    if skipped:
        res.extra["跳过的款式"] = pd.DataFrame([{"款式": s.name, "SKU": s.key, "加入日期": s.secret_raw,
                                              "上架状态": s.status, "原因": why, "图册行": s.row}
                                             for s, why in skipped])
    gap = coverage_gap(orders, w_start, w_end)
    if gap:
        res.status = "待核对"
        res.checks.append((f"订单没覆盖满最近 7 天：{gap}", pd.DataFrame()))
    res.note("运行日", f"{run:%Y-%m-%d}")
    res.note("最新一期日期（上周四）", f"{batch:%Y-%m-%d}")
    res.note("销量统计范围（最近 7 天）", _period(w_start, w_end))
    res.note("排法", "图册【新】加入 Secret Collection 日期早于运行日的款：待下架款按最近 7 天销量从高到低排在前，"
                   "其余按图册行序接在后面。两条链接用同一个顺序")
    for lab in ("最新一期", "历史款", "其他符合日期款式"):
        res.note(f"款数：{lab}", sum(1 for r in rows if r["批次"] == lab))
    res.note("跳过款数", len(skipped))
    res.note("最终款数", len(rows))
    _common_notes(res, orders, catalog)
    return res


# ───────────────────────── Best Seller ─────────────────────────
ARCHIVE_SHEET = "年度存档"
ARCHIVE_META = "存档说明"


@dataclass
class Archive:
    table: pd.DataFrame          # 年度排名, SKU, 英文款式名称, 年度累计有效销量, 名单（基础 / 候补）
    meta: Dict[str, str]


def build_archive(catalog: Catalog, orders: Orders, run: date, weekly_keys: List[str]) -> Archive:
    start, end = date(run.year, 1, 1), run - timedelta(days=1)
    if end < start:                      # 1 月 1 日运行：用上一年整年
        start, end = date(run.year - 1, 1, 1), date(run.year - 1, 12, 31)
    sold = sales(orders, start, end)
    pool = [s for s in catalog.styles if s.eligible(allow_pending=False)]
    annual = sorted([s for s in pool if sold.get(s.key, 0) > 0], key=lambda s: _order_key(s, sold))
    base, rows = [], []
    for i, s in enumerate(annual):
        is_base = len(base) < 15 and s.key not in weekly_keys
        if is_base:
            base.append(s.key)
        rows.append({"年度排名": i + 1, "SKU": s.key, "英文款式名称": s.name, "年度累计有效销量": int(sold[s.key]),
                     "名单": "基础" if is_base else "候补", "与当周 Top10 重复": _yn(s.key in weekly_keys)})
    meta = {"年度范围": f"{start:%Y-%m-%d} 至 {end:%Y-%m-%d}", "年度": str(start.year),
            "生成日期": f"{run:%Y-%m-%d}", "订单覆盖": f"{orders.first_day} 至 {orders.last_day}"}
    return Archive(pd.DataFrame(rows, columns=["年度排名", "SKU", "英文款式名称", "年度累计有效销量", "名单",
                                               "与当周 Top10 重复"]), meta)


def archive_to_xlsx(a: Archive) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        a.table.to_excel(w, sheet_name=ARCHIVE_SHEET, index=False)
        pd.DataFrame(list(a.meta.items()), columns=["项目", "内容"]).to_excel(w, sheet_name=ARCHIVE_META, index=False)
    return buf.getvalue()


def read_archive(raw: bytes) -> Archive:
    try:
        xl = pd.read_excel(io.BytesIO(raw), sheet_name=None, dtype=str)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"读不了年度存档：{e}") from e
    if ARCHIVE_SHEET not in xl:
        raise ValueError("这份不是 Best Seller「年度存档」Excel（没有「年度存档」工作表）。")
    t = xl[ARCHIVE_SHEET].fillna("")
    t["年度排名"] = pd.to_numeric(t["年度排名"], errors="coerce")
    t["年度累计有效销量"] = pd.to_numeric(t["年度累计有效销量"], errors="coerce").fillna(0).astype(int)
    meta = {}
    if ARCHIVE_META in xl:
        meta = dict(zip(xl[ARCHIVE_META]["项目"].astype(str), xl[ARCHIVE_META]["内容"].astype(str)))
    return Archive(t.sort_values("年度排名").reset_index(drop=True), meta)


def best_seller(catalog: Catalog, orders: Orders, run: date, archive: Optional[Archive] = None,
                monthly: bool = False) -> Tuple[Result, Optional[Archive]]:
    """monthly=True：orders 要是全年订单，顺带生成新的年度存档；否则用传入的 archive。"""
    w_end = run - timedelta(days=1)
    w_start = w_end - timedelta(days=6)
    wk = sales(orders, w_start, w_end)
    pool = [s for s in catalog.styles if s.eligible(allow_pending=False)]
    weekly = sorted([s for s in pool if wk.get(s.key, 0) > 0], key=lambda s: _order_key(s, wk))[:10]
    wkeys = [s.key for s in weekly]
    new_archive = None
    if monthly:
        archive = new_archive = build_archive(catalog, orders, run, wkeys)
    annual, dropped = [], []
    if archive is not None:
        t = archive.table
        order = pd.concat([t[t["名单"] == "基础"], t[t["名单"] != "基础"]])
        chosen = set(wkeys)
        for _, r in order.iterrows():
            if len(annual) >= 15:
                break
            s = catalog.by_key.get(str(r["SKU"])) or catalog.by_prefix.get(str(r["SKU"]))
            if s is None or not s.eligible(allow_pending=False):
                if r["名单"] == "基础":
                    dropped.append({"款式": r["英文款式名称"], "SKU": r["SKU"], "年度排名": int(r["年度排名"]),
                                    "原因": "图册里找不到" if s is None else f"现在是「{s.status or '空白'}」"})
                continue
            if s.key in chosen:
                continue
            chosen.add(s.key)
            annual.append((s, int(r["年度排名"]), int(r["年度累计有效销量"]), r["名单"]))
        annual.sort(key=lambda x: x[1])
    rank_map = {} if archive is None else dict(zip(archive.table["SKU"].astype(str), archive.table["年度排名"]))
    sale_map = {} if archive is None else dict(zip(archive.table["SKU"].astype(str), archive.table["年度累计有效销量"]))
    rows = []
    for s in weekly:
        rk = rank_map.get(s.key)
        rows.append({"最终排名": len(rows) + 1, "分类": "每周Top10", "英文款式名称": s.name,
                     "每周有效销量": int(wk.get(s.key, 0)), "年度累计有效销量": sale_map.get(s.key, ""),
                     "年度原始排名": "" if rk is None or pd.isna(rk) else int(rk), "图册上架状态": s.status,
                     "是否待下架": _yn(s.pending), "备注": "", "SKU": s.key})
    for i, (s, rk, sv, lst) in enumerate(annual):
        rows.append({"最终排名": 11 + i, "分类": "年度Top15", "英文款式名称": s.name,
                     "每周有效销量": int(wk.get(s.key, 0)), "年度累计有效销量": sv, "年度原始排名": rk,
                     "图册上架状态": s.status, "是否待下架": _yn(s.pending),
                     "备注": "" if lst == "基础" else "候补补位", "SKU": s.key})
    res = Result("Best Seller", pd.DataFrame(rows, columns=["最终排名", "分类", "英文款式名称", "每周有效销量",
                                                           "年度累计有效销量", "年度原始排名", "图册上架状态",
                                                           "是否待下架", "备注", "SKU"]))
    res.extra["每周 Top 10"] = res.table[res.table["分类"] == "每周Top10"].drop(columns=["分类"])
    if archive is not None:
        t = archive.table.copy()
        final = set(res.table["SKU"])
        t["是否进入最终 25 款"] = t["SKU"].astype(str).map(lambda k: _yn(k in final))
        res.extra["年度完整排名及候补"] = t
    gap = coverage_gap(orders, w_start, w_end)
    if gap:
        res.status = "待核对"
        res.checks.append((f"订单没覆盖满最近 7 天：{gap}", pd.DataFrame()))
    if monthly and new_archive is not None:
        y0 = date(int(new_archive.meta["年度"]), 1, 1)
        g2 = coverage_gap(orders, y0, w_end)
        if g2:
            res.status = "待核对"
            res.checks.append((f"全年订单没覆盖满年度范围：{g2}", pd.DataFrame()))
    if archive is None:
        res.status = "待核对"
        res.checks.append(("没有年度存档，11–25 位空着：每月传一次全年 All order 生成存档，之后每周把存档一起传上来",
                           pd.DataFrame()))
    elif str(archive.meta.get("年度", run.year)) != str(run.year if run.month != 1 or run.day != 1 else run.year - 1):
        res.status = "待核对"
        res.checks.append((f"年度存档是 {archive.meta.get('年度')} 年的，该做今年的月度更新了", pd.DataFrame()))
    if len(weekly) < 10:
        res.status = "待核对"
        res.checks.append((f"每周 Top 10 只有 {len(weekly)} 款", pd.DataFrame()))
    if archive is not None and len(annual) < 15:
        res.status = "待核对"
        res.checks.append((f"年度梯队只有 {len(annual)} 款，缺 {15 - len(annual)} 款", pd.DataFrame()))
    if dropped:
        res.checks.append(("年度基础名单里这些款现在不能入选，已用候补顶上", pd.DataFrame(dropped)))
    res.note("运行模式", "每月更新（用全年订单重建年度榜）" if monthly else "每周更新（用年度存档）")
    res.note("周榜统计范围（最近 7 天）", _period(w_start, w_end))
    if archive is not None:
        for k, v in archive.meta.items():
            res.note(f"年度存档 · {k}", v)
    res.note("每周 Top 10 实得", len(weekly))
    res.note("年度 Top 15 实得", len(annual))
    res.note("口径", "两张榜都只算正常上架、未待下架的美甲款；按有效销售件数降序，同销量按英文名 A–Z")
    _common_notes(res, orders, catalog)
    return res, new_archive


# ───────────────────────── 新款提醒 ─────────────────────────
def new_styles_this_week(catalog: Catalog, run: date) -> List[Style]:
    """运行日往前 7 天（含当天）上架的美甲款：提醒更新 Promotion。"""
    return [s for s in catalog.styles if s.nail and s.launch and run - timedelta(days=7) <= s.launch <= run
            and s.status != "已下架"]


# ───────────────────────── Excel ─────────────────────────
def to_xlsx(res: Result, sheet_names: List[str]) -> bytes:
    """sheet_names：主表要放进哪几张工作表（LIVE POP UP / Last chance 是同一张表放两份）。"""
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    buf = io.BytesIO()
    yellow = PatternFill("solid", fgColor="FFF2CC")
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for name in sheet_names:
            res.table.to_excel(w, sheet_name=name[:31], index=False)
        for name, df in res.extra.items():
            df.to_excel(w, sheet_name=name[:31], index=False)
        chk = []
        for title, df in res.checks:
            if df is None or df.empty:
                chk.append({"问题": title, "明细": ""})
            else:
                for _, r in df.iterrows():
                    chk.append({"问题": title, "明细": "；".join(f"{k}={v}" for k, v in r.items() if str(v) != "")})
        notes = [("状态", res.status)] + res.notes
        pd.DataFrame(notes, columns=["项目", "内容"]).to_excel(w, sheet_name="核对说明", index=False)
        if chk:
            pd.DataFrame(chk).to_excel(w, sheet_name="待核对", index=False)
        for ws in w.book.worksheets:
            for c in ws[1]:
                c.font = Font(bold=True)
            for i, col in enumerate(ws.iter_cols(values_only=True), 1):
                width = max((len(str(v)) * (2 if re.search(r"[一-鿿]", str(v)) else 1) for v in col if v),
                            default=6)
                ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 8), 60)
            ws.freeze_panes = "A2"
        if res.highlight_col and res.highlight_col in res.table.columns:
            ci = list(res.table.columns).index(res.highlight_col) + 1
            for name in sheet_names:
                ws = w.book[name[:31]]
                for row in ws.iter_rows(min_row=2):
                    if str(row[ci - 1].value) == res.highlight_val:
                        for c in row:
                            c.fill = yellow
    return buf.getvalue()
