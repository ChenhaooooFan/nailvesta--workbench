"""
NailVesta · 每日库存减少明细（给供应链看「每个 SKU 今天是怎么少的」）
=====================================================================
不重新算任何东西：直接拿 ① 库存扣减中心 / B 链库存扣减 已经算好的逐件明细（moves），
只挑「减少」的那些（数量 < 0），按 SKU × 来源 汇总成一张长表，给 Lark 电子表格「一天一列」用。

Lark 电子表格的样子（Sisley 12/13 看过预览定的）：
    第 1 行日期、第 2 行来源；A 列 SKU、B 列款名；一个 SKU（美甲 S/M/L 分开）/ 一个 B 链商品 只占一行，
    顺序 = 库存表（B 链库存表）的顺序，B 链接在美甲下面。每天新加一组列（ROWS 那 10 列，最后一列是合计减少），0 留空。
    每天复制一整块（美甲那块带两行表头），粘到第一个空列的第 1 行；B 链那块不带表头，粘到同一列 B 链第一行。

口径（Sisley 12/13 确认）：
    · 出单 = TK + 独立站 + Bundle 的客人单，全算一起
    · 达人寄样 = 文件名带「达人」的 List（达人 list，0 元样品单）
    · 重新发货 = 文件名带「重新发货」的 List / Slip
    · 加回的数（退货入库、换货原款加回）不放；日期跟 ① 一样（深达水单、达人换货是前一天）
    · B 链工具包按「个」算（后台订单 1 件 = 10 个，跟 B 链页一样）
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

ORDER, KOL, RESHIP = "出单（TK + 独立站 + Bundle）", "达人寄样", "重新发货"
GIFT, WATER, DEEP = "赠品（B4 / 满额送笔）", "客人水单", "深达水单"
EXCHANGE, OTHER, UNSHIPPED = "达人换货发出", "其它出库", "未发出改发"
TOTAL = "当日合计减少"
ROWS = [ORDER, KOL, RESHIP, GIFT, WATER, DEEP, EXCHANGE, OTHER, UNSHIPPED, TOTAL]
FILE_CLASSES = [ORDER, KOL, RESHIP]
SHORT = {ORDER: "出单", GIFT: "赠品", TOTAL: "合计减少"}     # 表头用的短名字

# 来源名（inv_rules / bchain_rules 里 SourceResult.name 的开头）→ 明细表的哪一行。后台订单按文件分，单独处理。
_SOURCE_ROW = [
    ("B4G1", GIFT), ("满额送笔", GIFT),
    ("普通水单", WATER), ("深达水单", DEEP),
    ("达人换货", EXCHANGE), ("其它出库", OTHER), ("未发出包裹", UNSHIPPED),
]
# 这些来源是按 TikTok List / 独立站 Slip 文件来的（出单 / 达人寄样 / 重新发货 看文件名）
_BY_FILE = ("后台订单", "圣诞礼盒订单", "CHRISTMAS GIFT BOX")


def classify_file(name: str) -> str:
    """List / Slip 文件名 → 出单 / 达人寄样 / 重新发货。"""
    n = str(name or "")
    if "重新发货" in n or "补发" in n:
        return RESHIP
    if "达人" in n:
        return KOL
    return ORDER


def file_of(where: str) -> str:
    """「xxx.pdf 第3页」→「xxx.pdf」。"""
    s = str(where or "")
    return re.sub(r"\s*第\d+页$", "", s).strip()


def row_of(move: dict, file_class: Dict[str, str]) -> Optional[str]:
    """一条扣减明细（moves 里的一条）属于明细表的哪一行；认不出返回 None。"""
    src = str(move.get("来源", ""))
    if src.startswith(_BY_FILE):
        f = file_of(move.get("表第几行", ""))
        return file_class.get(f) or classify_file(f)
    for head, row in _SOURCE_ROW:
        if src.startswith(head):
            return row
    return None


def bundle_moves_as_detail(bundle_moves: Iterable[dict]) -> List[dict]:
    """bundle_rules.moves_from_lists 的扣减（数量为正 = 要扣）→ 和 inv_rules 一样的格式（数量为负）。"""
    return [{"来源": "后台订单（Bundle）", "表第几行": m.get("来源", ""), "SKU": str(m["库存SKU"]).upper(),
             "数量": -int(m["数量"]), "说明": "Bundle"} for m in bundle_moves]


def _pivot(moves: Iterable[dict], key_field: str, file_class: Dict[str, str]):
    """→ ({(key, 行): 件数}, 认不出来源的 moves)。只看减少的（数量 < 0）。"""
    out: Dict[Tuple[str, str], int] = {}
    unknown = []
    for m in moves:
        q = m.get("数量")
        try:
            q = int(q)
        except (TypeError, ValueError):
            continue
        if q >= 0:
            continue
        k = m.get(key_field)
        if not k:
            continue
        row = row_of(m, file_class)
        if row is None:
            unknown.append(m)
            row = None
        if row:
            out[(k, row)] = out.get((k, row), 0) - q
        out[(k, TOTAL)] = out.get((k, TOTAL), 0) - q
    return out, unknown


def build(items: List[Tuple[str, str, str]], moves: Iterable[dict], key_field: str,
          file_class: Optional[Dict[str, str]] = None):
    """items: [(key, SKU 显示, 款名)]，按库存表顺序。返回 (宽表 DataFrame, 认不出来源的 moves)。
    宽表：一个 item 一行，列 = SKU / 款名 / ROWS 里的 10 个来源（件数，0 就是 0）。"""
    agg, unknown = _pivot(moves, key_field, file_class or {})
    recs = []
    for key, sku, name in items:
        rec = {"SKU": sku, "款名": name}
        for r in ROWS:
            rec[r] = int(agg.get((key, r), 0))
        recs.append(rec)
    return pd.DataFrame(recs, columns=["SKU", "款名"] + ROWS), unknown


def nail_items(inv) -> List[Tuple[str, str, str]]:
    """inv_rules.Inventory → [(SKU, SKU, 款名)]，按库存表顺序；SKU 空的行不要。"""
    out, seen = [], set()
    for sku, nm in zip(inv.df["SKU编码"], inv.df["__name"]):
        s = str(sku).strip().upper()
        if not s or s in ("NAN", "NONE") or s in seen:
            continue
        seen.add(s)
        out.append((s, s, str(nm or "").strip()))
    return out


def bchain_items(inv) -> List[Tuple[str, str, str]]:
    """bchain_rules.BChainInventory → [(key, SKU 显示, 商品名)]，按 B 链库存表顺序；认不出的行不要。"""
    import bchain_catalog as BC
    out = []
    for i, k in enumerate(inv.df["__key"]):
        if not k or inv.row_of.get(k) != i:
            continue
        p = BC.BY_KEY[k]
        out.append((k, " / ".join(p["skus"]) or p["name"], p["name"]))
    return out


def _cell(v) -> str:
    return str(int(v)) if v else ""


def block_text(df: pd.DataFrame, day_label: str = "", with_header: bool = True) -> str:
    """每天要粘的那一整块（10 列，0 留空）。with_header：前面加两行表头（第 1 行日期、第 2 行来源）。
    粘进 Lark / Excel 电子表格会自动分列分行。"""
    lines = []
    if with_header:
        lines.append("\t".join([day_label] + [""] * (len(ROWS) - 1)))
        lines.append("\t".join(SHORT.get(r, r) for r in ROWS))
    for _, r in df.iterrows():
        lines.append("\t".join(_cell(r[c]) for c in ROWS))
    return "\n".join(lines)


def names_text(df: pd.DataFrame, with_header: bool = True) -> str:
    """A、B 两列（SKU / 款名）：第一次建表，或上新款时加在最后。"""
    lines = ["SKU\t款名", "\t"] if with_header else []
    lines += [f"{str(r['SKU']).replace(chr(9), ' ')}\t{str(r['款名']).replace(chr(9), ' ')}" for _, r in df.iterrows()]
    return "\n".join(lines)


def layout_diff(prev_keys: List[str], keys: List[str]):
    """和上次的行顺序比：返回 (加在最后的新 key, 插在中间的新 key [(key, 前一个 key)], 不见了的 key, 换了位置的老 key)。"""
    prev = list(prev_keys or [])
    pset, cset = set(prev), set(keys)
    gone = [k for k in prev if k not in cset]
    new = [k for k in keys if k not in pset]
    # 旧的那些 key 在今天的顺序里排在哪：最后一个旧 key 之后出现的新 key 才算「加在最后」
    last_old = max((i for i, k in enumerate(keys) if k in pset), default=-1)
    tail, middle = [], []
    for i, k in enumerate(keys):
        if k in pset:
            continue
        if i > last_old:
            tail.append(k)
        else:
            before = next((keys[j] for j in range(i - 1, -1, -1) if keys[j] in pset), "")
            middle.append((k, before))
    # 老 key 之间的先后顺序变了（库存表里挪了行）→ 列出来，粘之前要先在 Lark 表里挪成一样
    cur_old = [k for k in keys if k in pset]
    prev_kept = [k for k in prev if k in cset]
    moved = [k for k, k0 in zip(cur_old, prev_kept) if k != k0]
    return tail, middle, gone, moved


# ───────────────────────── 页面上的那一块（① 页 / B 链页共用）─────────────────────────
def render(st, C, *, title: str, items, moves, key_field: str, files: List[dict], T, la_today, key: str,
           unit: str = "件", note: str = ""):
    """files: 这次勾上的 List / Slip（C.files_today 的 entry）。返回明细长表 DataFrame（给 Excel 用）。"""
    st.subheader(f"每日减少明细（{title}）")
    C.hint("给供应链看「今天每个 SKU 是怎么少的」。只放<b>减少</b>的数（退货、换货原款加回不放），"
           "日期跟上面的核算一样（深达水单、达人换货是前一天）。" + note)

    file_class = {}
    tk_like = list({e["name"]: e for e in sorted(files, key=lambda e: e["at"])}.values())   # 明细里只认文件名，同名的只给一个选择框
    if tk_like:
        st.markdown("<div class='nv-flabel'>每份 List / Slip 算哪一类（按文件名自动认，认错了在这里改）</div>",
                    unsafe_allow_html=True)
        cols = st.columns(min(3, len(tk_like)))
        for i, e in enumerate(sorted(tk_like, key=lambda e: e["at"])):
            auto = classify_file(e["name"])
            with cols[i % len(cols)]:
                file_class[e["name"]] = st.selectbox(e["name"], FILE_CLASSES, index=FILE_CLASSES.index(auto),
                                                     key=f"dd_{key}_{e['md5']}")

    df, unknown = build(items, moves, key_field, file_class)
    nail = key_field == "SKU"
    day = f"{T:%m/%d}"
    n_items = len(items)
    tot = int(df[TOTAL].sum())

    if unknown:
        st.warning(f"{len(unknown)} 条扣减认不出该放哪一列，只算进了「{TOTAL}」：请把这句话截图发给管程序的人。")

    # 行的顺序和上次比：上新 / 下架 / 挪位置都要先在 Lark 表里改成一样
    keys = [k for k, _, _ in items]
    tail, middle, gone, moved = [], [], [], []
    prev = _prev_layout(C, key)
    if prev is not None:
        tail, middle, gone, moved = layout_diff(prev, keys)
    if T == la_today:
        try:
            if (C.metrics("每日减少明细").get(f"layout_{key}") or {}).get("keys") != keys:   # 变了才存，免得每次刷新都写一条
                C.put_metric("每日减少明细", f"layout_{key}", {"keys": keys})
        except Exception:  # noqa: BLE001
            pass

    what = "SKU" if nail else "商品"
    C.action_card(f"粘到 Lark「每日减少明细」电子表格（{day}，{len(ROWS)} 列 × {n_items} 行）",
                  (f"点「复制 {day} 这一块」，在表里<b>第一个空列的第 1 行</b>粘贴，日期和来源表头会一起带上。"
                   if nail else
                   f"点「复制 B 链这一块」，粘到美甲那块<b>同一列、B 链第一行</b>（美甲 {day} 那块的正下方）。")
                  + f"一行一个{what}，顺序和{'库存表' if nail else ' B 链库存表'}一样；0 留空。"
                  f"今天一共减少 <b>{tot:,}</b> {unit}。"
                  + ("<br>第一次用：先点「复制 SKU 和款名」粘到 A1。" if nail else
                     "<br>第一次用：先点「复制商品名」粘到美甲最后一行下面的 A 列。"))
    if tail or middle or gone or moved:
        disp = dict((k, s_) for k, s_, _ in items)
        nm = lambda ks: "、".join(disp.get(k, k) for k in ks[:20]) + ("…" if len(ks) > 20 else "")  # noqa: E731
        msg = []
        if tail:
            msg.append(f"上新：比上次多了 {len(tail)} 个（{nm(tail)}）。粘今天这一块之前，先点「复制新款的 SKU 和款名」，"
                       "粘到 Lark 表最后一行下面。")
        if middle:
            msg.append("这几个新的插在库存表中间（Lark 表也要在同样位置插行，不然会错位）："
                       + "；".join(f"{disp.get(k, k)}（插在 {disp.get(b_, b_) or '最前面'} 后面）" for k, b_ in middle[:20]))
        if gone:
            msg.append(f"下架：这几个上次有、今天库存表里没有了，Lark 表也要删掉这几行：{'、'.join(gone[:20])}")
        if moved:
            msg.append(f"库存表里这几个的先后顺序和上次不一样了，Lark 表要挪成一样，不然会错位：{'、'.join(moved[:20])}"
                       f"{'…' if len(moved) > 20 else ''}")
        st.error("\n\n".join(msg))

    b1, b2, b3 = st.columns(3, vertical_alignment="center")
    with b1:
        C.copy_button(block_text(df, day, with_header=nail), f"复制 {day} 这一块" if nail else "复制 B 链这一块",
                      key=f"dd_col_{key}", primary=True)
    with b2:
        C.copy_button(names_text(df, with_header=nail), "复制 SKU 和款名（建表用）" if nail else "复制商品名（建表用）",
                      key=f"dd_head_{key}")
    with b3:
        if tail:
            C.copy_button(names_text(df[df["SKU"].isin(_display_of(items, tail))], with_header=False),
                          "复制新款的 SKU 和款名", key=f"dd_new_{key}")

    C.kpis([(f"{int(df[r].sum()):,}", SHORT.get(r, r)) for r in ROWS if r != TOTAL])
    only = st.checkbox("只看今天有减少的", value=True, key=f"dd_only_{key}")
    view = df.rename(columns=SHORT)
    st.dataframe(view[df[TOTAL] > 0] if only else view, hide_index=True, width="stretch",
                 height=min(420, 36 * (int((df[TOTAL] > 0).sum()) if only else len(df)) + 40))
    with st.expander("复制不了时，从这里手动复制"):
        st.code(block_text(df, day, with_header=nail), language="text", height=280)
    return df


def _display_of(items, keys):
    want = set(keys)
    return [sku for k, sku, _ in items if k in want]


def _prev_layout(C, key) -> Optional[List[str]]:
    """最近一次（今天之前）存下的行顺序；没有返回 None。"""
    try:
        mets = C._store()["metrics"]
    except Exception:  # noqa: BLE001
        return None
    for d in sorted(mets, reverse=True):
        if d >= C.today():
            continue
        v = mets[d].get("每日减少明细", {}).get(f"layout_{key}")
        if v and isinstance(v.get("keys"), list):
            return v["keys"]
    return None
