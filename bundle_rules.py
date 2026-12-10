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
"""
from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
MAPPING_PATH = os.path.join(_HERE, "bundle_sku_mapping.json")
RANDOM_GIFT_TEXT = "随机赠送一款"


def _norm(s) -> str:
    """卖家 SKU 比对用：去掉所有空白和不可见字符、转大写。TikTok 里 "Xmas A-S" 折行时会变成 "Xmas" / "A-S"。"""
    s = re.sub(r"[​‌‍﻿]", "", str(s or ""))
    return re.sub(r"\s+", "", s).upper()


def load_mapping(path: str = MAPPING_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


MAPPING = load_mapping()

# 归一化后的卖家 SKU → 信息
SELLER: Dict[str, dict] = {}
for _link, _d in MAPPING.items():
    for _seller, _comps in _d["seller_skus"].items():
        SELLER[_norm(_seller)] = {"seller_sku": _seller, "link": _link, "fixed_gift": _d["fixed_gift"],
                                  "components": _comps}

# 长得像 bundle 卖家 SKU、但对照表里没有的（如 Xmas E-S、Cute A-XL）：不能默默跳过
_BUNDLE_LIKE = re.compile(r"^(XMAS|CUTE|CLASSIC)[A-Z]?-?[A-Z0-9]{0,3}$")
_FIND = re.compile("(" + "|".join(sorted(map(re.escape, SELLER), key=len, reverse=True)) + ")")


def lookup(seller_sku) -> dict | None:
    """卖家 SKU（原样，空白不影响）→ 对照信息；不是 bundle 返回 None。"""
    return SELLER.get(_norm(seller_sku))


def looks_like_bundle(seller_sku) -> bool:
    n = _norm(seller_sku)
    return n not in SELLER and bool(_BUNDLE_LIKE.match(n)) and n.startswith(("XMAS", "CUTE", "CLASSIC"))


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
            # 卖家 SKU 认不出，但商品名写着 BUNDLE：宁可多报也不能默默漏扣
            if looks_like_bundle(seller) or "BUNDLE" in str(row.get("商品", "")).upper():
                unknown.append({"来源": src, "订单号": oids, "Seller SKU": seller, "数量": row["数量"]})
            continue
        qty = int(row["数量"])
        orders.append({"来源": src, "订单号": oids, "链接": info["link"], "卖家SKU": info["seller_sku"], "件数": qty,
                       "固定赠品": f"{info['fixed_gift']} {size_of(info)}", "随机赠品": qty})
        for c in info["components"]:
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
def scan_page(pl_page) -> List[dict]:
    """TikTok Packing Slip 的一页（pdfplumber page）→ 这一页上的 bundle 行 [{info, qty, how}]。
    先按版面读（Seller SKU 列 + Qty 列，折行也能拼回来）；读不到表头才退回「整页文字里找」，数量按 1 算并标记。"""
    words = pl_page.extract_words()
    hits: List[dict] = []
    qty_h = next((w for w in words if w["text"] == "Qty" and w["top"] < 120), None)
    seller_h = next((w for w in words if w["text"] == "Seller" and w["top"] < 120), None)
    if qty_h and seller_h:
        band = [w for w in words if abs(w["top"] - seller_h["top"]) < 12 and w["x0"] > seller_h["x0"] + 10 and w["x0"] < qty_h["x0"]]
        # Seller SKU 这一列的右边界：同一表头带上，Seller SKU 后面的下一个表头（Price）
        price = next((w for w in band if w["text"] in ("Price", "SKU") and w["x0"] > seller_h["x0"] + 40), None)
        left = seller_h["x0"] - 3
        right = (price["x0"] - 6) if price else qty_h["x0"] - 6
        total = next((w for w in words if w["text"] == "Qty" and w["top"] > qty_h["top"] + 5), None)
        bottom = total["top"] if total else pl_page.height
        qtys = sorted([w for w in words if w["x0"] >= qty_h["x0"] - 10 and re.fullmatch(r"\d{1,3}", w["text"])
                       and qty_h["top"] + 2 < w["top"] < bottom - 2], key=lambda w: w["top"])
        for i, q in enumerate(qtys):
            y0 = q["top"] - 2
            y1 = qtys[i + 1]["top"] - 2 if i + 1 < len(qtys) else bottom
            cell = "".join(w["text"] for w in sorted(
                (w for w in words if left <= w["x0"] < right and y0 <= w["top"] < y1), key=lambda w: (round(w["top"]), w["x0"])))
            info = lookup(cell)
            if info:
                hits.append({"info": info, "qty": int(q["text"]), "how": "版面"})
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


def gift_lines(hits: List[dict]) -> List[str]:
    """一单里的 bundle 行 → slip 上要标的文字行：固定赠品 + 随机赠送一款（件数>1 时写 ×N）。"""
    out = []
    for h in hits:
        info, n = h["info"], h["qty"]
        x = f" ×{n}" if n != 1 else ""
        out.append(f"固定赠品：{info['fixed_gift']}  {size_of(info)}{x}")
        out.append(f"{RANDOM_GIFT_TEXT}{x}")
    return out
