"""
NailVesta Bundle 链接 · 规则（12/10 上架的 3 个 bundle 链接：Christmas / Cute / Classic & Floral）
==============================================================================================
独立于 ① 库存扣减中心：① 遇到 bundle 的卖家 SKU（如 "Xmas A-S"）会当配件跳过，不扣；这里另外扣。
这样 bundle 活动结束后，整个文件和页面可以直接删掉，不会留在 ① 的逻辑里。

两件事：
  1. 减库存：每卖出 1 个 bundle SKU（如 Xmas A-S）→ 4 款同尺码的指甲 + 1 款固定赠品，各扣 1（数量 × 件数）。
     随机赠品（顾客不能指定）库存没法提前扣，只统计出来数量，由人工另行扣。
  2. 赠品标注：slip 上标「固定赠品 款名 尺码」+「随机赠送一款」（给 B4 赠品标注页用）。

数据：bundle_sku_mapping.json（Sisley 给的对照表，一行 = 一个卖家 SKU）。

12-11 加：CHRISTMAS GIFT BOX 链接（Ava 给的 christmas_giftbox_sku_mapping.json，原样放进仓库，不改）。
  卖家 SKU 是 Classic Red / Winter Frost / Cozy Christmas / Ruby Snow × S/M/L，跟产品图册的款号不一样。
  · 每卖出 1 个：4 副同尺码指甲各扣 1（数量 × 件数），在这里扣，跟上面的 bundle 一样。
  · 固定赠品是卸甲笔 NRP001（B 链库存）：不进美甲库存，由 B 链库存扣减页扣（bchain_rules.rule_giftbox_bchain）。
  · 包装是圣诞礼盒 NGB001（B 链），每件扣 1 个，也在 B 链库存扣减页扣。同一订单里卸甲笔自己有一行的，不重复扣。
  · 这个链接里的 4 副不算进「满 4 副含圣诞款 → 必须送一款圣诞款」（Ava 12-11）。
  · 没有随机赠品。
  · slip 上不标任何字（Ava 12-11：礼盒和精华笔 TK 会自动弹出，不用标），所以 scan_page 不返回这个链接。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from typing import Dict, List, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
MAPPING_PATH = os.path.join(_HERE, "bundle_sku_mapping.json")
GIFTBOX_MAPPING_PATH = os.path.join(_HERE, "christmas_giftbox_sku_mapping.json")
GIFTBOX_LINK = "CHRISTMAS GIFT BOX"
RANDOM_GIFT_TEXT = "随机赠送一款"


def _norm(s) -> str:
    """卖家 SKU 比对用：去掉所有空白和不可见字符、转大写。TikTok 里 "Xmas A-S" 折行时会变成 "Xmas" / "A-S"。"""
    s = re.sub(r"[​‌‍﻿]", "", str(s or ""))
    # 去掉重音符号：「Noël」和「Noel」当成同一个
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    return re.sub(r"\s+", "", s).upper()


def load_mapping(path: str = MAPPING_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


MAPPING = {**load_mapping(), **load_mapping(GIFTBOX_MAPPING_PATH)}

# 归一化后的卖家 SKU → 信息
SELLER: Dict[str, dict] = {}
for _link, _d in MAPPING.items():
    for _seller, _comps in _d["seller_skus"].items():
        SELLER[_norm(_seller)] = {"seller_sku": _seller, "link": _link, "fixed_gift": _d["fixed_gift"],
                                  "random_gift": _d.get("random_gift", ""), "components": _comps}

# 长得像 bundle 卖家 SKU、但对照表里没有的（如 Xmas E-S、Cute A-XL）：不能默默跳过
_BUNDLE_LIKE = re.compile(r"^(XMAS|CUTE|CLASSIC)[A-Z]?-?[A-Z0-9]{0,3}$")
_FIND = re.compile("(" + "|".join(sorted(map(re.escape, SELLER), key=len, reverse=True)) + ")")


def lookup(seller_sku) -> dict | None:
    """卖家 SKU（原样，空白不影响）→ 对照信息；不是 bundle 返回 None。"""
    return SELLER.get(_norm(seller_sku))


# CHRISTMAS GIFT BOX 的 4 个主题：对照表里没有的尺码 / 写法（如 Winter Frost-XL）也不能默默跳过
_GIFTBOX_THEMES = tuple(sorted({_norm(s.rsplit("-", 1)[0]) for s in MAPPING[GIFTBOX_LINK]["seller_skus"]}))


def looks_like_bundle(seller_sku) -> bool:
    n = _norm(seller_sku)
    if n in SELLER:
        return False
    if n.startswith(_GIFTBOX_THEMES):
        return True
    return bool(_BUNDLE_LIKE.match(n)) and n.startswith(("XMAS", "CUTE", "CLASSIC"))


def mentions_bundle_name(product_name) -> bool:
    """商品名里写着 BUNDLE 或 GIFT BOX（卖家 SKU 认不出时用来提醒，不用来扣）。"""
    t = re.sub(r"\s+", " ", str(product_name or "")).upper()
    return "BUNDLE" in t or "GIFT BOX" in t


def has_random_gift(info: dict) -> bool:
    """这个链接有没有随机赠品（CHRISTMAS GIFT BOX 写的是「无」）。"""
    r = str(info.get("random_gift") or "").strip()
    return bool(r) and r != "无"


def giftbox_bchain_items(info: dict) -> List[Tuple[str, int]]:
    """CHRISTMAS GIFT BOX 的一个卖家 SKU 每卖 1 件要扣的 B 链商品 [(key, 个数)]：对照表里的卸甲笔 NRP001 + 圣诞礼盒 NGB001。"""
    return [(bchain_key(c["sku"]), int(c["qty"])) for c in info["components"] if bchain_key(c["sku"])]


def bchain_key(sku) -> str | None:
    """组件 SKU 是不是 B 链商品（卸甲笔 NRP001、圣诞礼盒 NGB001）→ B 链 key；美甲款返回 None。B 链的组件由 B 链库存扣减页扣。"""
    import bchain_catalog as BC
    ks = BC.keys_in_sku(sku, include_internal=True)
    return ks[0] if ks else None


def size_of(info: dict) -> str:
    return info["seller_sku"].rsplit("-", 1)[-1].strip().upper()


# ───────────────────────── 减库存 ─────────────────────────
def expand_list_rows(rows: List[dict], fname: str = "") -> Tuple[List[dict], List[dict], List[dict]]:
    """TikTok List 的行（nv_parsers.parse_tiktok_picking()["rows"]）→ (扣减明细, 订单汇总, 认不出的行)。
    扣减明细每个组件一条：{卖家SKU, 链接, 库存SKU, 款名, 类型, 数量(正数=要扣的件数), 订单号, 来源}。
    订单汇总每个 bundle 行一条（含随机赠品件数）。"""
    moves, orders, unknown = [], [], []
    for row in rows:
        seller = row["Seller SKU"]
        info = lookup(seller)
        src = f"{fname} 第{row['页码']}页" if fname else f"第{row['页码']}页"
        oids = ",".join(row["订单号"])
        if info is None:
            # 卖家 SKU 认不出，但商品名写着 BUNDLE / GIFT BOX：宁可多报也不能默默漏扣
            if looks_like_bundle(seller) or mentions_bundle_name(row.get("商品", "")):
                unknown.append({"来源": src, "订单号": oids, "Seller SKU": seller, "数量": row["数量"]})
            continue
        qty = int(row["数量"])
        gift_txt = info["fixed_gift"] if info["link"] == GIFTBOX_LINK else f"{info['fixed_gift']} {size_of(info)}"
        orders.append({"来源": src, "订单号": oids, "链接": info["link"], "卖家SKU": info["seller_sku"], "件数": qty,
                       "固定赠品": gift_txt, "随机赠品": qty if has_random_gift(info) else 0})
        for c in info["components"]:
            if bchain_key(c["sku"]):
                continue                    # B 链商品（卸甲笔）不在美甲库存表里：B 链库存扣减页扣

            moves.append({"卖家SKU": info["seller_sku"], "链接": info["link"], "库存SKU": c["sku"].upper(), "款名": c["name"],
                          "类型": c["type"], "数量": int(c["qty"]) * qty, "订单号": oids, "来源": src})
    return moves, orders, unknown


def settle(inv_skus: Dict[str, float], moves: List[dict]) -> List[dict]:
    """按库存 SKU 汇总：库存SKU / 款名 / 类型 / 当前库存 / 减扣数量 / 减扣后库存 / 备注。inv_skus: SKU → 当前库存（None=读不出数字）。"""
    agg: Dict[str, dict] = {}
    for m in moves:
        a = agg.setdefault(m["库存SKU"], {"库存SKU": m["库存SKU"], "款名": m["款名"], "类型": m["类型"], "减扣数量": 0,
                                         "来源卖家SKU": []})
        a["减扣数量"] += m["数量"]
        if m["卖家SKU"] not in a["来源卖家SKU"]:
            a["来源卖家SKU"].append(m["卖家SKU"])
    out = []
    for sku in sorted(agg):
        a = agg[sku]
        cur = inv_skus.get(sku, "missing")
        if cur == "missing":
            note, before, after = "库存表里没有这个 SKU，没扣", None, None
        elif cur is None:
            note, before, after = "库存表里「当前库存」不是数字，没扣", None, None
        else:
            before, after = int(cur), int(cur) - a["减扣数量"]
            note = "⚠ 减扣后为负" if after < 0 else ""
        out.append({"库存SKU编码": sku, "款名称": a["款名"], "类型": a["类型"], "当前库存": before, "减扣数量": a["减扣数量"],
                    "减扣后库存": after, "备注": note, "来源卖家SKU": ", ".join(a["来源卖家SKU"])})
    return out


# ───────────────────────── slip 赠品标注 ─────────────────────────
def read_items(pl_page) -> List[dict] | None:
    """Packing Slip 一页上的商品行 [{cell: Seller SKU 原文（折行已拼回）, qty}]，按版面读（Seller SKU 列 + Qty 列）。
    读不到表头（版面不一样）返回 None——调用的人不能当作「这页没有商品」。"""
    words = pl_page.extract_words()
    qty_h = next((w for w in words if w["text"] == "Qty" and w["top"] < 120), None)
    seller_h = next((w for w in words if w["text"] == "Seller" and w["top"] < 120), None)
    if not (qty_h and seller_h):
        return None
    band = [w for w in words if abs(w["top"] - seller_h["top"]) < 12 and w["x0"] > seller_h["x0"] + 10 and w["x0"] < qty_h["x0"]]
    # Seller SKU 这一列的右边界：同一表头带上，Seller SKU 后面的下一个表头（Price）
    price = next((w for w in band if w["text"] in ("Price", "SKU") and w["x0"] > seller_h["x0"] + 40), None)
    left = seller_h["x0"] - 3
    right = (price["x0"] - 6) if price else qty_h["x0"] - 6
    total = next((w for w in words if w["text"] == "Qty" and w["top"] > qty_h["top"] + 5), None)
    bottom = total["top"] if total else pl_page.height
    # 一单跨页时，前一页没有「Qty Total」：最后一行下面就是页脚「Order ID: … Buyer ID …」，不能拼进卖家 SKU
    foot = next((w for i, w in enumerate(words) if w["text"] == "Order" and w["top"] > qty_h["top"] + 5
                 and i + 1 < len(words) and words[i + 1]["text"].startswith("ID")), None)
    if foot and foot["top"] < bottom:
        bottom = foot["top"]
    qtys = sorted([w for w in words if w["x0"] >= qty_h["x0"] - 10 and re.fullmatch(r"\d{1,3}", w["text"])
                   and qty_h["top"] + 2 < w["top"] < bottom - 2], key=lambda w: w["top"])
    items = []
    for i, q in enumerate(qtys):
        y0 = q["top"] - 2
        y1 = qtys[i + 1]["top"] - 2 if i + 1 < len(qtys) else bottom
        cell = "".join(w["text"] for w in sorted(
            (w for w in words if left <= w["x0"] < right and y0 <= w["top"] < y1), key=lambda w: (round(w["top"]), w["x0"])))
        items.append({"cell": cell, "qty": int(q["text"])})
    return items


def scan_page(pl_page) -> List[dict]:
    """TikTok Packing Slip 的一页（pdfplumber page）→ 这一页上的 bundle 行 [{info, qty, how}]。
    先按版面读（Seller SKU 列 + Qty 列，折行也能拼回来）；读不到表头才退回「整页文字里找」，数量按 1 算并标记。"""
    hits = [h for h in _scan_page_all(pl_page) if h["info"]["link"] != GIFTBOX_LINK]
    return hits


def _scan_page_all(pl_page) -> List[dict]:
    words = pl_page.extract_words()
    hits: List[dict] = []
    for it in read_items(pl_page) or []:
        info = lookup(it["cell"])
        if info:
            hits.append({"info": info, "qty": it["qty"], "how": "版面"})
    if hits:
        return hits
    # 退路（表头没认出来时）：逐词找。「Xmas A-S」同一行连着写，或折行成「Xmas」/「A-S」（下一行同一列）都拼得回来；
    # 数量读不到，按 1 算并标记，让人去看
    for w in words:
        if not re.match(r"(?i)^(xmas|cute|classic)", w["text"]):
            continue
        if _norm(w["text"]) in SELLER:
            hits.append({"info": SELLER[_norm(w["text"])], "qty": 1, "how": "整页文字（数量未读，按 1 算）"})
            continue
        for v in words:
            same_line = abs(v["top"] - w["top"]) < 2 and 0 < v["x0"] - w["x1"] < 8
            wrapped = abs(v["x0"] - w["x0"]) < 6 and 0 < v["top"] - w["top"] < 14
            if (same_line or wrapped) and _norm(w["text"] + v["text"]) in SELLER:
                hits.append({"info": SELLER[_norm(w["text"] + v["text"])], "qty": 1, "how": "整页文字（数量未读，按 1 算）"})
                break
    return hits


def mentions_bundle(pl_page) -> bool:
    """这一页的商品名里写着 BUNDLE（不管卖家 SKU 认不认得）——和 scan_page 没读到对不上时，要人工核对。"""
    return "BUNDLE" in (pl_page.extract_text() or "").upper()


def gift_base(info: dict) -> str:
    """这个 bundle 的固定赠品的款号（不带尺码），如 NPF021。"""
    g = next(c for c in info["components"] if c["type"] == "固定赠品")
    return g["sku"].rsplit("-", 1)[0].strip().upper()


def load_locations(catalog_df) -> Dict[str, str]:
    """产品图册（有 SKU、库位 两列）→ {款号: 库位}。库位没写的款号值是空字符串。"""
    out: Dict[str, str] = {}
    cols = {str(c).strip(): c for c in catalog_df.columns}
    if "SKU" not in cols or "库位" not in cols:
        raise ValueError("图册缺少「SKU」或「库位」列")
    for sku, loc in zip(catalog_df[cols["SKU"]], catalog_df[cols["库位"]]):
        k = str(sku).strip().upper().rsplit("-", 1)[0]
        if k:
            out[k] = "" if loc is None or str(loc) == "nan" else str(loc).strip()
    return out


def location_text(info: dict, locs: Dict[str, str] | None) -> str:
    """固定赠品的库位文字。locs=None：没传图册。"""
    if locs is None:
        return "（没传图册，库位未知）"
    loc = locs.get(gift_base(info))
    if loc is None:
        return "（图册里没有这款）"
    return loc or "（图册没写库位）"


def gift_lines(hits: List[dict], locs: Dict[str, str] | None = None) -> List[str]:
    """一单里的 bundle 行 → slip 上要标的文字行：每个 bundle 一条「固定赠品 款名 尺码 ｜ 库位：xx」（件数>1 写 ×N），
    最后合计一条「随机赠送一款」（总件数>1 写 ×N）。locs = 图册里的 {款号: 库位}（load_locations）。
    例：一页上有 2 个不同的 bundle → 2 条固定赠品 + 「随机赠送一款 ×2」。"""
    out, total = [], 0
    for h in hits:
        info, n = h["info"], h["qty"]
        out.append(f"固定赠品：{info['fixed_gift']}  {size_of(info)}" + (f" ×{n}" if n != 1 else ""))
        out.append(f"库位：{location_text(info, locs)}")      # slip 很窄，库位单独一行，不让一行折断
        total += n
    out.append(RANDOM_GIFT_TEXT + (f" ×{total}" if total != 1 else ""))
    return out


# ───────────────────────── 自动套用（不用记顺序）─────────────────────────
# 目的：① 和 Bundle 页谁先谁后都不会错。做法：不在 ① 里加逻辑，而是在「今日文件」存进文件的那一刻（nv_core.put_file）
# 触发 auto_sync：只要今天同时有「① 算好的库存」和 TikTok List，就用【① 的原始结果 + List 里的 bundle】算出一份
# 「含 Bundle 的核算后库存」存进去（更新，② ③ 默认用最新的）。永远从 ① 的原始结果算，不会叠在已经扣过的那份上，所以不会重复扣；
# 同样的输入（① 的文件 + bundle 明细）只会生成一次。
_PARSE_CACHE: Dict[str, dict] = {}


def parse_list(raw: bytes) -> dict:
    import nv_parsers
    k = hashlib.md5(raw).hexdigest()
    if k not in _PARSE_CACHE:
        _PARSE_CACHE[k] = nv_parsers.parse_tiktok_picking(raw)
    return _PARSE_CACHE[k]


def moves_from_lists(entries) -> Tuple[List[dict], List[dict], List[dict]]:
    """今天的 TikTok List 们 → (扣减明细, bundle 订单, 认不出的行)。同一份 PDF 只算一次；同一行（订单号+SKU+数量）出现在两份里也只算一次。"""
    moves, orders, unknown, seen_f, seen_r = [], [], [], set(), set()
    for e in entries:
        h = hashlib.md5(e["raw"]).hexdigest()
        if h in seen_f:
            continue
        seen_f.add(h)
        rows = []
        for row in parse_list(e["raw"])["rows"]:
            key = (tuple(sorted(row["订单号"])), _norm(row["Seller SKU"]), row["数量"])
            if row["订单号"] and key in seen_r and (lookup(row["Seller SKU"]) or looks_like_bundle(row["Seller SKU"])):
                continue
            seen_r.add(key)
            rows.append(row)
        m, o, u = expand_list_rows(rows, e["name"])
        moves += m
        orders += o
        unknown += u
    return moves, orders, unknown


def apply_to_inventory(inv_df, moves: List[dict]):
    """库存表 DataFrame（有 SKU编码 / 当前库存）+ 扣减明细 → (新的库存表, 汇总 list)。库存表有重复 SKU 返回 (None, 汇总)。"""
    import pandas as pd
    inv = inv_df.copy()
    sku = inv["SKU编码"].astype(str).str.strip().str.upper()
    nums = pd.to_numeric(inv["当前库存"].astype(str).str.replace(",", "").str.strip(), errors="coerce")
    stock = {s: (None if pd.isna(v) else float(v)) for s, v in zip(sku, nums) if s}
    summary = settle(stock, moves)
    if sku[sku.ne("")].duplicated().any():
        return None, summary
    red = {r["库存SKU编码"]: r["减扣数量"] for r in summary}
    inv["当前库存"] = ["" if pd.isna(v) else str(int(v) - int(red.get(s, 0))) for s, v in zip(sku, nums)]
    return inv, summary


def relay(C, base: dict, moves: List[dict], source: str = "① + Bundle 算好的"):
    """把「① 的原始结果 + bundle 扣减」存成含 Bundle 的核算后库存。同样的输入只存一次。返回 (新文件的 entry 或 None, 汇总, 说明)。"""
    inv_df = C._csv_df(base["raw"])
    if inv_df is None or "SKU编码" not in inv_df.columns or "当前库存" not in inv_df.columns:
        return None, [], "库存表里没有 SKU编码 / 当前库存"
    out, summary = apply_to_inventory(inv_df, moves)
    if out is None:
        return None, summary, "库存表里有重复的 SKU编码"
    sig = json.dumps(sorted((m["库存SKU"], m["数量"]) for m in moves))
    key = hashlib.md5((base["md5"] + sig).encode()).hexdigest()
    for e in C.files_today("核算后库存"):
        if e["meta"].get("bundle_key") == key:
            return e, summary, "已经算过"
    raw = out.to_csv(index=False).encode("utf-8-sig")
    e = C.put_file("核算后库存", f"①+Bundle核算后库存_{C.today()[5:].replace('-', '')}.csv", raw, source=source,
                   meta={"bundle": True, "bundle_key": key})
    return e, summary, ""


def auto_sync(C):
    """存文件时自动调用（见 nv_core.put_file）：① 的结果和 List 都在 → 自动出含 Bundle 的库存。任何错误都不影响存文件。"""
    base = next((e for e in C.files_today("核算后库存") if not e["meta"].get("bundle")), None)
    lists = C.files_today("TikTok List")
    if not base or not lists:
        return
    moves, _, _ = moves_from_lists(lists)
    if moves:
        relay(C, base, moves, source="① + Bundle 自动算好的")


# ───────────────────────── 12-11：圣诞礼盒装（Christmas bundle 专用）─────────────────────────
# 规则：一个订单里买的【全部】商品都是 Christmas bundle 链接的 SKU（Xmas A-S … Xmas D-L，任意组合、任意件数）→
#   · 发货：slip 上标「用圣诞礼盒装」「放 1 支美甲精华笔」
#   · 减库存：每个这样的订单（不是每个 bundle）扣 1 个圣诞礼盒 + 1 支美甲精华笔（B 链库存表里的两行）
# 订单里只要混了别的商品（普通款、Cute / Classic bundle、配件……）就不算。
# 12-11 Sisley：NF001（Buy N Get 1 FREE GIVEAWAY）是 TikTok 自动弹窗加进来的赠品链接，不是顾客买的 → 不算混买。
XMAS_LINK = "CHRISTMAS BUNDLE"
_AUTO_GIFT = re.compile(r"^NF001(-[SML])?$")


def is_auto_gift(seller_sku) -> bool:
    """TikTok 自动加的免费赠品行（NF001），判断「整单只买 Christmas bundle」时不看它。"""
    return bool(_AUTO_GIFT.match(_norm(seller_sku)))
XMAS_BOX_LINES = ["用圣诞礼盒装", "放 1 支美甲精华笔"]


def is_xmas(seller_sku) -> bool:
    info = lookup(seller_sku)
    return bool(info and info["link"] == XMAS_LINK)


def xmas_box_orders(rows: List[dict]) -> Tuple[Dict[str, List[str]], Dict[str, List[str]], List[dict]]:
    """TikTok List 的行 → (符合圣诞礼盒装的订单 {订单号: [卖家SKU…]}, 含 Xmas 但混了别的商品的订单 {订单号: [别的SKU…]},
    读不到订单号的 Xmas 行)。订单要看全部 List 才知道它买了什么，所以一次传进全部勾上的 List 的行。"""
    seen: Dict[str, set] = {}
    xmas_seen: Dict[str, set] = {}
    no_oid: List[dict] = []
    for row in rows:
        seller = row["Seller SKU"]
        oids = list(row["订单号"])
        if not oids:
            if is_xmas(seller):
                no_oid.append(row)
            continue
        for oid in oids:
            seen.setdefault(oid, set()).add(_norm(seller))
            if is_xmas(seller):
                xmas_seen.setdefault(oid, set()).add(lookup(seller)["seller_sku"])
    ok, mixed = {}, {}
    for oid, skus in seen.items():
        if oid not in xmas_seen:
            continue
        other = sorted(s for s in skus if not is_xmas(s) and not is_auto_gift(s))
        if other:
            mixed[oid] = other
        else:
            ok[oid] = sorted(xmas_seen[oid])
    return ok, mixed, no_oid


def slip_is_xmas_only(pl_pages) -> str:
    """一个订单的 slip 页们 → "yes"（买的全是 Christmas bundle）/ "no"（没有 Xmas，或混了别的商品）/
    "unsure"（版面读不了、或有商品行的卖家 SKU 读不到，不能确定——要人工看）。"""
    xmas = 0
    for pg in pl_pages:
        items = read_items(pg)
        if items is None:
            return "unsure" if scan_page(pg) else "no"
        for it in items:
            if not it["cell"].strip():
                return "unsure"
            if is_xmas(it["cell"]):
                xmas += 1
            elif is_auto_gift(it["cell"]):
                continue                    # NF001 自动赠品，不算混买
            else:
                return "no"
    return "yes" if xmas else "no"
