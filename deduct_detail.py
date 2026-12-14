# 每日扣减来源明细（给 Lark「每日扣减明细」表）
#
# 只做「整理」：拿 ① 库存扣减中心 / B 链库存扣减 两页已经算好的加减明细（moves），按来源分列汇总，
# 每个当天有扣减的 SKU 一行，顺序跟当天库存表一致。不重新算任何数，也不改任何计算文件。
#
# Lark 表一张，A 链 B 链都在里面，字段顺序 = 下面 FIELDS（粘贴的列顺序）。
# 自检：每行各来源之和 = 合计减少 = 原页面这个 SKU 的扣减数（① 再加上 Bundle）。对不上 → 不给复制。
from __future__ import annotations

import re
from datetime import date
from typing import Dict, Iterable, List, Optional, Tuple

SOURCE_COLS = ["出单", "达人寄样", "重新发货", "赠品", "客人水单", "深达水单", "达人换货发出", "其它出库", "未发出改发"]
FIELDS = ["记录", "日期", "链", "序号", "SKU编码", "款号", "款名", "尺码", "单位"] + SOURCE_COLS + ["合计减少"]

# 程序里的「来源」名 → Lark 列。后台订单类的再按 PDF 文件名分（见 _by_file）。
BACKEND = "__后台订单__"
SOURCE_MAP = {
    "后台订单（TK List + 独立站 Slip）": BACKEND,
    "圣诞礼盒订单（买了 Christmas bundle）": BACKEND,           # B 链：圣诞礼盒 + 精华笔，跟着客人单出去 → 出单
    "CHRISTMAS GIFT BOX 链接（卸甲笔 + 圣诞礼盒）": BACKEND,      # B 链：卸甲笔 + 圣诞礼盒，同上
    "B4G1（当天履约）": "赠品",
    "满额送笔（B4 页判定）": "赠品",
    "普通水单（当天）": "客人水单",
    "深达水单（前一天）": "深达水单",
    "达人换货（前一天）": "达人换货发出",
    "其它出库（当天·未扣减）": "其它出库",
    "未发出包裹（已发货·待减库存）": "未发出改发",
}
BUNDLE_GIFT_TYPE = "固定赠品"       # Bundle 里固定送的那副 → 赠品；Bundle 里买的款 → 按文件名（一般是出单）


def file_of(where) -> str:
    """「xxx.pdf 第3页」→「xxx.pdf」。"""
    s = str(where or "")
    return re.split(r"\s+第\d+页", s, maxsplit=1)[0]


def by_file(fname: str) -> str:
    """后台订单按 PDF 文件名分：含「重新发货」→ 重新发货；含「达人」且含「list」→ 达人寄样；其余 → 出单。"""
    n = re.sub(r"\s+", "", str(fname)).lower()
    if "重新发货" in n:
        return "重新发货"
    if "达人" in n and "list" in n:
        return "达人寄样"
    return "出单"


def column_of(source: str, where) -> Optional[str]:
    col = SOURCE_MAP.get(str(source))
    if col == BACKEND:
        return by_file(file_of(where))
    return col


def _blank():
    return {c: 0 for c in SOURCE_COLS}


def collect(moves: Iterable[dict], key_field: str, bundle_moves: Iterable[dict] = ()) -> Tuple[Dict[str, dict], List[dict]]:
    """moves（数量为负 = 扣减）+ Bundle 扣减（数量为正 = 扣减）→ ({SKU/key: {列: 数}}, 认不出来源的扣减)。
    加回（数量 > 0 的 moves）不记。"""
    per: Dict[str, dict] = {}
    unknown: List[dict] = []
    for m in moves:
        q = m.get("数量", 0)
        if not q or q >= 0:
            continue
        k = str(m.get(key_field, "")).strip()
        col = column_of(m.get("来源", ""), m.get("表第几行", ""))
        if col is None:
            unknown.append({"来源": m.get("来源", ""), "SKU": k, "数量": -q})
            continue
        per.setdefault(k, _blank())[col] += -int(q)
    for m in bundle_moves:
        q = int(m.get("数量", 0))
        if q <= 0:
            continue
        k = str(m.get("库存SKU", "")).strip().upper()
        col = "赠品" if m.get("类型") == BUNDLE_GIFT_TYPE else by_file(file_of(m.get("来源", "")))
        per.setdefault(k, _blank())[col] += q
    return per, unknown


def _row(T: date, chain: str, no: int, sku: str, base: str, name: str, size: str, unit: str, cnt: dict) -> dict:
    r = {"记录": f"{T:%Y-%m-%d}·{sku}", "日期": f"{T:%Y/%m/%d}", "链": chain, "序号": no, "SKU编码": sku,
         "款号": base, "款名": name, "尺码": size, "单位": unit}
    r.update({c: int(cnt.get(c, 0)) for c in SOURCE_COLS})
    r["合计减少"] = sum(r[c] for c in SOURCE_COLS)
    return r


def a_chain_rows(T: date, inv_df, moves: Iterable[dict], expected: Dict[str, int], bundle_moves: Iterable[dict] = ()):
    """① 库存扣减中心。inv_df：R.Inventory(...).df（有 SKU编码 / __name，库存表原顺序）。
    expected：{SKU: 原页面这个 SKU 的扣减数（含 Bundle）}。返回 (rows, 问题 list)。只出有扣减的 SKU。"""
    per, unknown = collect(moves, "SKU", bundle_moves)
    rows, problems = [], []
    seen = set()
    for i, (sku, name) in enumerate(zip(inv_df["SKU编码"], inv_df["__name"]), start=1):
        sku = str(sku).strip().upper()
        if not sku or sku in seen:
            continue
        seen.add(sku)
        cnt = per.get(sku)
        exp = int(expected.get(sku, 0) or 0)
        if not cnt and not exp:
            continue
        m = re.match(r"^(.+)-([SML])$", sku)
        r = _row(T, "A", i, sku, m.group(1) if m else sku, str(name), m.group(2) if m else "", "副", cnt or {})
        if r["合计减少"] != exp:
            problems.append({"SKU": sku, "明细合计": r["合计减少"], "原页面扣减": exp})
        if r["合计减少"]:
            rows.append(r)
    for u in unknown:
        problems.append({"SKU": u["SKU"], "问题": f"来源「{u['来源']}」程序不认识，没归到任何一列", "数量": u["数量"]})
    return rows, problems


def b_chain_rows(T: date, settled, sku_col: Optional[str], name_col: Optional[str], moves: Iterable[dict], catalog: dict):
    """B 链库存扣减。settled：B.settle(...) 的结果（库存表原顺序，有 __key / 扣减）。catalog：BC.BY_KEY。"""
    per, unknown = collect(moves, "key")
    rows, problems = [], []
    for i, (_, r0) in enumerate(settled.iterrows(), start=1):
        k = r0["__key"]
        if not k:
            continue
        cnt = per.get(k)
        exp = int(r0["扣减"] or 0)
        if not cnt and not exp:
            continue
        p = catalog[k]
        sku = str(r0.get(sku_col, "") if sku_col else "").strip() or " / ".join(p["skus"])
        name = str(r0.get(name_col, "") if name_col else "").strip() or p["name"]
        r = _row(T, "B", i, sku, sku, name, "", p.get("unit", ""), cnt or {})
        if r["合计减少"] != exp:
            problems.append({"SKU": sku, "明细合计": r["合计减少"], "原页面扣减": exp})
        if r["合计减少"]:
            rows.append(r)
    for u in unknown:
        problems.append({"SKU": u["SKU"], "问题": f"来源「{u['来源']}」程序不认识，没归到任何一列", "数量": u["数量"]})
    return rows, problems


def _cell(v) -> str:
    return re.sub(r"[\t\r\n]+", " ", str(v))


def to_tsv(rows: List[dict], header: bool = False) -> str:
    lines = (["\t".join(FIELDS)] if header else []) + ["\t".join(_cell(r[f]) for f in FIELDS) for r in rows]
    return "\n".join(lines)


def to_csv_bytes(rows: List[dict]) -> bytes:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(FIELDS)
    for r in rows:
        w.writerow([r[f] for f in FIELDS])
    return buf.getvalue().encode("utf-8-sig")


# ───────────────────────── 页面上的卡片 ─────────────────────────
def render(T: date, chain: str, rows: List[dict], problems: List[dict], key: str):
    """在页面上画「今日扣减来源明细（粘到 Lark）」卡片。只显示，不改任何结果。"""
    import pandas as pd
    import streamlit as st

    import nv_core as C

    unit = "副" if chain == "A" else "个 / 支 / 件"
    total = sum(r["合计减少"] for r in rows)
    gift = sum(r["赠品"] for r in rows)
    st.markdown("<div style='height:4px'></div>", unsafe_allow_html=True)
    C.action_card(f"今日扣减来源明细（粘到 Lark 每日扣减明细表）：{T:%m/%d} · {chain} 链 {len(rows)} 行",
                  f"只列今天有扣减的 SKU，顺序和库存表一致；没出现的 SKU = 今天没扣。共减 <b>{total:,}</b> {unit}，其中赠品 <b>{gift:,}</b>。"
                  "<br>点「复制明细」，到 Lark 表最下面第一个空行的「记录」格粘贴（复制的是 Tab 分隔的纯文字，不带表头）。")
    if problems:
        st.error("明细和本页算出来的扣减数对不上，这次先不给复制（本页的库存结果不受影响）。请把下面截图发给管程序的人。")
        st.dataframe(pd.DataFrame(problems), hide_index=True, width="stretch")
        return
    if not rows:
        st.caption("今天没有任何扣减，没有要粘的行。")
        return
    b1, b2 = st.columns([1.2, 1], vertical_alignment="center")
    with b1:
        C.copy_button(to_tsv(rows), f"复制明细（{len(rows)} 行）", key=f"dd_{key}")
    with b2:
        C.copy_button("\t".join(FIELDS), "复制表头（第一次建表用）", key=f"dd_{key}_hdr")
    with st.expander(f"查看明细（{len(rows)} 行）· 复制不了时从这里手动复制"):
        st.dataframe(pd.DataFrame(rows, columns=FIELDS), hide_index=True, width="stretch")
        st.code(to_tsv(rows), language="text", height=200)
