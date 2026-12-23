# 12-22：B4 赠品标注两步流程的「匹配」部分（只管哪条 B4 记录对哪张 slip，不碰送不送、送几个）。
#   Step 1 identify()：Order ID + Handle 都一致 → 从 slip 读出 Tracking，给人工补表用。
#   Step 2 verify()  ：Order ID + Handle + Tracking 后四位三项都一致，而且只对得上一个包裹 → 才喷黄（12-23：不再要求填完整单号）。
#   纯计算，不依赖 Streamlit。
import re
from datetime import date, timedelta

import pandas as pd

import gift_rules
import inv_rules

OK, MISSING, BAD, OLD = "ok", "missing", "bad", "old"   # 一致 / Tracking 没填 / 异常 / 以前或别的批次
ANNOTATED_MARK = "NV-B4-ANNOTATED"                       # 写在标注后 PDF 的属性里，防止拿它再标一遍
_SCI = re.compile(r"^\d+(\.\d+)?[eE]\+\d+$")


# ───────────────────────── 规范化 ─────────────────────────
def norm_handle(s) -> str:
    return re.sub(r"\s+", "", str(s)).lstrip("@").lower()


def norm_tracking(s) -> str:
    """完整单号当文字比：只去掉空格、横线这类符号，不转数字，前导零照留。"""
    return re.sub(r"[^0-9A-Za-z]", "", str(s)).upper()


def last4(s) -> str:
    """表里填的 Tracking → 后四位（文字）。兼容 Excel 的写法：38、38.0、'0038、="0038" 都是 0038。填了完整单号也取后四位。"""
    s = re.sub(r"^(\d{1,4})\.0+$", r"\1", str(s).strip())
    t = norm_tracking(s)
    return t.zfill(4) if t.isdigit() and len(t) < 4 else t[-4:]


def tracking_fits(cell, trk: str) -> bool:
    """表里填的和 slip 的完整单号对不对得上：填后四位比后四位；填了完整单号（10 位以上）就整个比。"""
    if not trk or not last4(cell) or is_sci(cell):
        return False
    full = norm_tracking(cell)
    return full == trk if len(full) >= 10 and full == str(cell).strip().upper() else last4(cell) == trk[-4:]


def is_sci(s) -> bool:
    return bool(_SCI.match(str(s).strip()))


def split_oids(s) -> set:
    return {o.strip() for o in re.split(r"[\s,，]+", str(s)) if o.strip()}


# ───────────────────────── 读 slip ─────────────────────────
def extract_page_meta(text: str):
    """slip 一页的文字 → (Order ID, 完整 Tracking, Buyer ID)，读不到的是 None。

    Tracking 号可能带字母（如 1LSD96I001O7IFY），也可能折行（最后几位掉到下一行），
    所以：标签后的字母数字 + 紧跟着的单号尾巴拼起来。
    """
    order_id = tracking = buyer = None
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if "Order ID:" in line and order_id is None:
            m = re.search(r"Order ID:\s*(\d+)", line)
            if m:
                order_id = m.group(1)
        if "Tracking number:" in line:
            chars = re.sub(r"[^0-9A-Za-z]", "", line.split("Tracking number:", 1)[1])
            j = i + 1
            while chars and j < len(lines) and re.fullmatch(r"\d+|(?!SKU$|QTY$)[0-9A-Z]{1,4}", lines[j].strip()):
                chars += lines[j].strip()
                j += 1
            if len(chars) >= 4:
                tracking = chars.upper()
        if "Buyer ID:" in line and buyer is None:
            buyer = line.split("Buyer ID:", 1)[1].strip()
    return order_id, tracking, buyer


def read_orders(texts):
    """每页文字 → (orders, 读不到 Order ID 的页码, 这批 slip 上最早的 Created Time 日期)。
    一单多页时后续页没有 Tracking，归到同一单。trks = 这一单出现过的所有单号（正常只有 1 个）。"""
    orders, no_oid, days = {}, [], []
    for page_idx, text in enumerate(texts):
        oid, trk, buyer = extract_page_meta(text)
        m = re.search(r"Created Time:\s*(.+)", text)
        t = gift_rules.parse_time(m.group(1)) if m else None
        if t:
            days.append(t.date())
        if not oid:
            no_oid.append(page_idx + 1)
            continue
        o = orders.setdefault(oid, {"oid": oid, "pages": [], "trk": "", "trks": [], "t4": "", "buyer": "",
                                    "buyers": set(), "stamp_page": page_idx})
        o["pages"].append(page_idx)
        if trk and trk not in o["trks"]:
            o["trks"].append(trk)
        if trk and not o["trk"]:
            o["trk"], o["t4"] = trk, trk[-4:]
        if buyer:
            o["buyers"].add(norm_handle(buyer))
            o["buyer"] = o["buyer"] or buyer
    return orders, no_oid, (min(days) if days else None)


def same_last4(orders) -> dict:
    """{后四位: [不同的完整单号]}，只留撞号的（两个以上不同包裹）。"""
    out = {}
    for o in orders.values():
        for t in o["trks"]:
            out.setdefault(t[-4:], set()).add(t)
    return {k: sorted(v) for k, v in out.items() if len(v) > 1}


# ───────────────────────── 读 B4 表 ─────────────────────────
class MissingColumn(ValueError):
    pass


def read_table(file):
    """B4 表 CSV → (表, 去掉的重复行数)。全部按文字读。
    加的列：_row 表第几行 · _trk 表里填的 Tracking 原文 · _t4col 单独的后四位列 · _oids · _h · _gifts · _note · _size"""
    df = pd.read_csv(file, dtype=str).fillna("")
    df.columns = [c.lstrip("\ufeff").strip() for c in df.columns]

    def find(*keys, required=True):
        for c in df.columns:
            if any(k.lower() in c.lower() for k in keys):
                return c
        if required:
            raise MissingColumn(f"B4 表里找不到列：{' / '.join(keys)}。现有列：{list(df.columns)}")
        return None

    c_oid, c_trk, c_h = find("Order ID"), find("Tracking"), find("Handle")
    c_style = find("款式 + 库位", "款式+库位")
    c_size, c_note = find("尺码", "size", required=False), find("备注", required=False)
    # 完整单号可以直接填在原来的 Tracking 列里，也可以另外加一列；两列都有时，不带「Last 4」的那列是完整单号
    trk_cols = [c for c in df.columns if "tracking" in c.lower()]
    t4_cols = [c for c in trk_cols if re.search(r"last\s*4|后四位", c, re.I)]
    full = [c for c in trk_cols if c not in t4_cols]
    c_full = full[0] if full else c_trk
    c_last4 = t4_cols[0] if full and t4_cols else None

    df["_row"] = [str(i + 2) for i in range(len(df))]
    df = df[(df[c_oid].str.strip() != "") | (df[c_trk].str.strip() != "") | (df[c_full].str.strip() != "")
            | (df[c_h].str.strip() != "")].reset_index(drop=True)
    # 同一条记录被 Lark 导出两遍 → 去掉；但备注不同的（如「2 个 freebie 都要同一款」）保留
    n0 = len(df)
    keys = list(dict.fromkeys([c_trk, c_full, c_oid, c_h, c_style] + ([c_note] if c_note else [])))
    df = df.drop_duplicates(subset=keys).reset_index(drop=True)

    df["_trk"] = df[c_full].str.strip()
    df["_t4col"] = ""
    if c_last4:
        df["_t4col"] = df[c_last4].str.strip()
        # 新加的那列空着、完整单号填在了原来那列 → 用原来那列
        moved = (df["_trk"] == "") & (df["_t4col"].map(norm_tracking).str.len() > 4)
        df.loc[moved, "_trk"], df.loc[moved, "_t4col"] = df.loc[moved, "_t4col"], ""
        only4 = (df["_trk"] == "") & (df["_t4col"] != "")
        df.loc[only4, "_trk"], df.loc[only4, "_t4col"] = df.loc[only4, "_t4col"], ""
    df["_oid"], df["_handle"] = df[c_oid].str.strip(), df[c_h].str.strip()
    df["_h"], df["_oids"] = df[c_h].map(norm_handle), df[c_oid].map(split_oids)
    df["_note"] = df[c_note].str.strip() if c_note else ""
    df["_size"] = df[c_size].str.strip() if c_size else ""
    df["_gifts"] = [gift_lines(s, z) for s, z in zip(df[c_style], df["_size"])]
    # 只差 @、空格、换行的也是同一条记录 → 只留一条，免得同一个赠品贴两遍
    sig = [(last4(r["_trk"]), tuple(sorted(r["_oids"])), r["_h"], tuple(r["_gifts"]), r["_note"])
           for _, r in df.iterrows()]
    df = df[~pd.Series(sig, index=df.index, dtype=object).duplicated()].reset_index(drop=True)

    df["_packed"] = [inv_rules._packed(r) or str(r.get("履约时间", "")).strip() != "" for _, r in df.iterrows()]
    df["_day"] = [inv_rules.parse_day_any(r.get("日期")) for _, r in df.iterrows()]
    return df, n0 - len(df)


def gift_lines(style: str, size: str) -> list:
    return [f"{p.strip()}  {size}".strip() for p in str(style).split(",") if p.strip()]


# ───────────────────────── 匹配 ─────────────────────────
def pages_str(o):
    return "、".join(str(p + 1) for p in o["pages"])


def _where(o):
    return f"slip 第{pages_str(o)}页"


RECENT = timedelta(days=14)


def _identity(r, orders, since):
    """Order ID + Handle 两项核对。返回 (kind, 原因列表, 对上 Order ID 的单, 其它可疑的单)。"""
    hits = [o for oid, o in orders.items() if oid in r["_oids"]]
    if hits:
        why = []
        for o in hits:
            if not o["buyer"]:
                why.append(f"{_where(o)}读不到 Buyer ID，没法核对 Handle（Order ID {o['oid']}）")
            elif not r["_h"] or o["buyers"] != {r["_h"]}:
                why.append(f"Handle 不一致（表={r['_handle'] or '空'}｜slip={o['buyer']}，Order ID {o['oid']}，{_where(o)}）")
            if len(o["trks"]) > 1:
                why.append(f"同一个 Order ID {o['oid']} 在 slip 上有 {len(o['trks'])} 个不同的 Tracking（{'、'.join(o['trks'])}），没法确认是哪个包裹")
            elif not o["trk"]:
                why.append(f"{_where(o)}读不到 Tracking（Order ID {o['oid']}）")
        return (BAD if why else OK), why, hits, []

    # Order ID 一个都没对上：绝不确认，只决定列进异常，还是当成以前 / 别的批次的记录
    trk = norm_tracking(r["_trk"])
    same_h = [o for o in orders.values() if r["_h"] and r["_h"] in o["buyers"]]
    same_t = [o for o in orders.values() if trk and trk in o["trks"]]
    both = [o for o in same_h if trk and any(t[-4:] == last4(r["_trk"]) for t in o["trks"])]
    # 「这一批该有、却没找到」：没打包、有赠品，而且是最近登记的（slip 上的 Created Time 是出面单那天，会比下单晚几天）
    current = not r["_packed"] and bool(r["_gifts"]) and (since is None or r["_day"] is None or r["_day"] >= since - RECENT)
    shown = "、".join(sorted(r["_oids"])) or "空"
    if is_sci(r["_oid"]):
        shown += "（被 Excel 改成了科学计数法，请从 Lark 重新导出）"
    near = both or same_t or (same_h if current else [])
    if near:
        why = []
        for o in near:
            miss = f"Order ID 不一致（表={shown}｜slip={o['oid']}，{_where(o)}）"
            if o not in same_h:
                miss += f"，Handle 也不一致（表={r['_handle'] or '空'}｜slip={o['buyer'] or '读不到'}）"
            elif o in both:
                miss += "。Handle 和 Tracking 尾号都一致，可能是合并包裹（slip 只印其中一个 Order ID）：确认是同一个包裹的话，把 slip 上的 Order ID 也加进这条记录"
            why.append(miss)
        return BAD, why, [], (both or same_t)
    if current:
        return BAD, [f"找不到对应 Slip：这批 slip 里没有这个 Order ID（表={shown}），也没有这个 Handle"], [], []
    return OLD, [], [], []


def _base(r):
    return {"row": r["_row"], "r": r, "gifts": r["_gifts"], "hits": [], "near": [], "order": None, "why": [], "note": ""}


def _extra_oids(r, hits):
    miss = sorted(r["_oids"] - {o["oid"] for o in hits})
    miss = [x for x in miss if re.fullmatch(r"\d{10,}", x)]
    return f"合并记录里另有 {len(miss)} 个 Order ID 不在这批 slip：{'、'.join(miss)}" if miss else ""


def _empty_gift(r):
    return "B4 表「款式 + 库位」是空的，没有可标注的内容" + (f"（备注：{r['_note']}）" if r["_note"] else "")


def identify(df, orders, since: date = None):
    """Step 1：Order ID + Handle 都一致才读 Tracking。返回每条记录一个 dict（按 B4 表顺序）。"""
    out = []
    clash = same_last4(orders)
    for _, r in df.iterrows():
        m = _base(r)
        m["kind"], m["why"], m["hits"], m["near"] = _identity(r, orders, since)
        if m["kind"] == OK:
            trks = list(dict.fromkeys(o["trk"] for o in m["hits"]))
            if len(trks) > 1:
                m["kind"] = BAD
                m["why"] = ["这条记录的几个 Order ID 在不同包裹里，没法确认标哪一个：" + "；".join(
                    f"{o['oid']} → {o['trk']}（{_where(o)}）" for o in m["hits"])]
            elif not r["_gifts"]:
                m["kind"], m["why"] = BAD, [_empty_gift(r)]
            else:
                m["order"], m["trk"], m["t4"] = m["hits"][0], trks[0], trks[0][-4:]
                m["note"] = _extra_oids(r, m["hits"])
                m["clash"] = [t for t in clash.get(m["t4"], []) if t != m["trk"]]
        out.append(m)
    return out


def verify(df, orders, since: date = None):
    """Step 2：Order ID + Handle + Tracking 后四位三项都一致 → kind=ok，order=要喷黄的那一单。
    只在 Order ID 对上的那几单里比尾号，所以别的包裹尾号相同也不会标错。"""
    out = []
    for _, r in df.iterrows():
        m = _base(r)
        m["kind"], m["why"], m["hits"], m["near"] = _identity(r, orders, since)
        if m["hits"]:
            raw = r["_trk"]
            slip = "、".join(dict.fromkeys(o["t4"] or "读不到" for o in m["hits"]))
            same = [o for o in m["hits"] if len(o["trks"]) == 1 and tracking_fits(raw, o["trk"])]
            bad = None
            if not last4(raw):
                bad = (MISSING, f"Tracking 后四位没填（slip={slip}）")
            elif is_sci(raw):
                bad = (BAD, f"Tracking 被改成了科学计数法（表={raw}），请在 Lark 里按文本重新填（slip={slip}）")
            elif not same:
                bad = (BAD, f"Tracking 后四位不一致（表={raw}｜slip={slip}）")
            elif r["_t4col"] and last4(r["_t4col"]) != last4(raw):
                bad = (BAD, f"表里两列 Tracking 对不上（{r['_t4col']}｜{raw}）")
            elif len({o["trk"] for o in same}) > 1:
                bad = (BAD, "这条记录的几个 Order ID 在不同包裹里，后四位又相同，没法确认标哪一个：" + "；".join(
                    f"{o['oid']} → {o['trk']}（{_where(o)}）" for o in same))
            if bad:
                m["kind"] = bad[0] if m["kind"] == OK else BAD
                m["why"] = m["why"] + [bad[1]]
            elif m["kind"] == OK and not r["_gifts"]:
                m["kind"], m["why"], m["empty"] = BAD, [_empty_gift(r)], same[0]
            elif m["kind"] == OK:
                m["order"], m["trk"] = same[0], same[0]["trk"]
                notes = [_extra_oids(r, m["hits"])]
                if len(same) > 1:
                    notes.append("同一个包裹里另有 slip 第" + "、".join(pages_str(o) for o in same[1:]) + "页，只喷第一张")
                m["note"] = "；".join(x for x in notes if x)
        out.append(m)
    return out


def package_key(m):
    """数包裹用：对上 slip 的按 Tracking，其它按表里的 Order ID。"""
    o = m["order"] or next(iter(m["hits"] or m["near"]), None)
    return (o["trk"] or o["oid"]) if o else ("表", tuple(sorted(m["r"]["_oids"])) or m["row"])


def counts(ms):
    todo = [m for m in ms if m["kind"] != OLD]
    return dict(packages=len({package_key(m) for m in todo}), rows=len(todo),
                **{k: sum(m["kind"] == k for m in todo) for k in (OK, MISSING, BAD)})
