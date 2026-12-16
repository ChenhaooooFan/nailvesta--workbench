"""
B4 赠品标注 · 买 4 送 1 的圣诞款提醒（12-11 Ava）
================================================
规则：一单买了 4 副（及以上）指甲，且至少有 1 副是圣诞款 → slip 上标「必须送一款圣诞款」。
  · 只数指甲：配件 / B 链商品（卸甲笔、工具包……）不算；NF001（TikTok 自动加的 Buy N Get 1 赠品行）不算。
  · 件数按 slip 的 Qty 算（同一款 Qty 2 = 2 副）；组合 SKU（NPF014NPJ016-M）按拆开的款数算。
  · Bundle 链接（Xmas / Cute / Classic）里的指甲不算：bundle 自带固定赠品 + 随机赠品（Christmas bundle 整单还有礼盒装），
    由 bundle_rules.py 负责，这里不重复送。
  · 跟 B4 表（顾客指定赠品）二选一：顾客在 B4 表指定了赠品 → 只标指定的那款，不标这条（判断在 apps/b4_annotator.py）。
圣诞款清单：Ava 12-11 给的「圣诞款.csv」（按款号 base 比对，-S / -M / -L 都算）。活动结束后整个文件可以删掉。
"""
from __future__ import annotations

import re
from typing import List

import bchain_catalog as BC
import bundle_rules as BR
from sku_data import B_CHAIN_SKU_MAP

NOTE_TEXT = "必须送一款圣诞款"
MIN_NAILS = 4

XMAS_BASES = frozenset({
    "NPX022", "NPX021", "NOX013", "NOX044", "NPF022", "NOF017", "NPF021", "NOF018", "NOF019", "NOF020",
    "NIF002", "NOF067", "NOF066", "NPJ015", "NOJ008", "NOJ010", "NOJ009", "NPJ014", "NPJ018", "NOJ011",
    "NOJ050",
})

# B 链商品：老表 B_CHAIN_SKU_MAP + 现在的 B 链目录（精华笔 NVP001、小米胶 NAG001 等只在目录里）都不算指甲
_NOT_NAIL = {"NF001"} | set(B_CHAIN_SKU_MAP) | {s for p in BC.CATALOG for s in p["skus"]}
_SIZED = re.compile(r"((?:[A-Z]{3}\d{3}|NM001|NF001){1,4})-([SML])(?![A-Z0-9])")


def nail_bases(cell) -> List[str] | None:
    """slip 上一格 Seller SKU → 这一行里每件指甲的款号（组合 SKU 拆开，配件 / NF001 去掉）。
    不带尺码的（配件、赠品、B 链）→ []；格子是空的（读不到）→ None。"""
    s = re.sub(r"[\s​‌‍﻿]", "", str(cell or "")).upper()
    if not s:
        return None
    m = _SIZED.search(s)
    if not m:
        return []
    code = m.group(1)
    parts = re.findall(r"NM001|NF001|[A-Z]{3}\d{3}", code)
    return [p for p in parts if p not in _NOT_NAIL]


def check_order(pl_pages) -> dict:
    """一个订单的 slip 页们 → {verdict: "yes" / "no" / "unsure", nails: 副数, xmas: [圣诞款款号]}。
    unsure = 有一页版面读不了、或有商品行的卖家 SKU 是空的，数不准——且这单看得到圣诞款，才报（不然每单都报，太吵）。"""
    nails, xmas, unread = 0, [], False
    for pg in pl_pages:
        items = BR.read_items(pg)
        if items is None:
            unread = True
            text = re.sub(r"\s+", "", (pg.extract_text() or "")).upper()
            xmas += [b for b in XMAS_BASES if b in text]
            continue
        for it in items:
            if BR.lookup(it["cell"]):           # bundle 里的指甲不算（bundle 有自己的赠品）
                continue
            bases = nail_bases(it["cell"])
            if bases is None:
                unread = True
                continue
            nails += len(bases) * it["qty"]
            xmas += [b for b in bases if b in XMAS_BASES]
    xmas = sorted(set(xmas))
    if nails >= MIN_NAILS and xmas:
        verdict = "yes"
    elif unread and xmas:
        verdict = "unsure"
    else:
        verdict = "no"
    return {"verdict": verdict, "nails": nails, "xmas": xmas}
