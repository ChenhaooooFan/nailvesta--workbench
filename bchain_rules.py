"""
NailVesta B 链库存扣减 · 规则
============================
B 链商品（工具包、折叠盒、美甲册、卸甲笔、灯胶套装、指甲剪、精华笔、小米胶）每天的加回 / 扣减。

取数规则和美甲库存完全共用 inv_rules.py 里的那一套（哪张表取哪天、看哪个状态），这里不再抄一份：
把 BChainInventory 交给同样的 rule_xxx 函数，它们遇到 B 链商品就记到这里，遇到美甲就跳过。

数量口径：
  · 后台订单（TikTok List / 独立站 Slip，按 SKU 卖出去的）：工具包 1 件 = 10 个，其它 1 件 = 1 个。
  · Lark 手写的表（水单、B4、其它出库、换货、未发出、退货）：表里写几个就是几个，工具包也不乘 10，
    但每条工具包记录都会列进「需要核对」，让人确认实际发了几个。
"""
from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, Optional, Tuple

import pandas as pd

import bchain_catalog as BC
import inv_rules as R
from nv_parsers import parse_shopify_slip, parse_tiktok_picking

BACKEND_NAME = "后台订单（TK List + 独立站 Slip）"
DATE_COL_RE = re.compile(r"^\s*\d{1,2}/\d{1,2}")


def _norm_col(c) -> str:
    return re.sub(r"\s+", "", str(c))


def is_bchain_table(df: pd.DataFrame) -> bool:
    cols = {_norm_col(c) for c in df.columns}
    return "产品英文名" in cols and "SKU编码" in cols


def stock_columns(df: pd.DataFrame) -> List[str]:
    return [c for c in df.columns if _norm_col(c) == "当前库存" or DATE_COL_RE.match(str(c))]


class BChainInventory:
    """Lark「B 链当前库存」表：一行一个商品。几个 SKU 共用一行（美甲册、工具包）。"""

    is_bchain = True

    def __init__(self, df: pd.DataFrame, stock_col: str, nail_keys=()):
        self.df = df.copy().reset_index(drop=True)
        self.stock_col = stock_col
        self.nail_keys = set(nail_keys)
        cols = {_norm_col(c): c for c in self.df.columns}
        self.sku_col = cols.get("SKU编码")
        self.name_col = cols.get("产品名称")
        self.en_col = cols.get("产品英文名")
        keys = []
        for _, r in self.df.iterrows():
            ks = BC.keys_in_sku(r.get(self.sku_col, ""), True) if self.sku_col else []
            k = ks[0] if ks else (BC.key_by_name(r.get(self.name_col, ""), True) if self.name_col else None) \
                or (BC.key_by_name(r.get(self.en_col, ""), True) if self.en_col else None)
            keys.append(k or "")
        self.df["__key"] = keys
        self.row_of: Dict[str, int] = {}
        self.dup_keys: List[str] = []
        for i, k in enumerate(keys):
            if not k:
                continue
            if k in self.row_of:
                self.dup_keys.append(k)
            else:
                self.row_of[k] = i
        self.missing = [p["key"] for p in BC.CATALOG if p["key"] not in self.row_of and not p.get("internal")]
        # 表里有内容、但认不出是哪个商品的行
        self.unknown_rows = [i for i, k in enumerate(keys) if not k and any(
            R.txt(self.df.iat[i, j]) for j, c in enumerate(self.df.columns) if c != "__key")]

    # inv_rules._add 在 B 链核算时会调到这里
    def add_move(self, res, row_no, order, style, size, qty, sku_hint="", note=""):
        base = {"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": style}
        if R.name_key(style) in self.nail_keys and not BC.keys_in_sku(sku_hint):
            return                                        # 美甲款：归 ① 库存扣减中心
        key = BC.identify(style, sku_hint)
        if not key:
            if BC.looks_like_accessory(style):
                res.bchain_rows.add(row_no)
                res.problems.append({**base, "数量": qty, "问题": "看起来是配件，但认不出是哪个 B 链商品 → 没算"})
            return
        p = BC.BY_KEY[key]
        res.bchain_rows.add(row_no)
        res.moves.append({**base, "商品": p["name"], "key": key, "数量": qty, "说明": note})
        if p["per_order"] > 1:
            res.problems.append({**base, "商品": p["name"], "数量": qty,
                                 "问题": f"{p['name']}：手写的表按写的数量算（这条算 {abs(qty)} {p['unit']}，不乘 {p['per_order']}）"
                                         "，请确认实际发了几个"})


def _mentions_bchain(inv: BChainInventory, text) -> bool:
    return any(R.is_bchain_item(inv, s) for s in R.split_styles(text))


def _keep_only_bchain(res: R.SourceResult, inv: BChainInventory) -> R.SourceResult:
    """共用规则跑出来的核对项里，和 B 链没关系的（美甲行的提醒）去掉。"""
    def keep(d):
        return d.get("表第几行") in res.bchain_rows or _mentions_bchain(inv, d.get("款式", ""))
    res.problems = [d for d in res.problems if keep(d)]
    res.infos = [d for d in res.infos if keep(d)]
    res.marks = [d for d in res.marks if keep(d)]
    res.picked_rows = len({m["表第几行"] for m in res.moves})
    return res


def rule_backend(tk_files: List[Tuple[str, bytes]], slip_files: List[Tuple[str, bytes]], inv: BChainInventory,
                 parse_tk=parse_tiktok_picking, parse_slip=parse_shopify_slip) -> R.SourceResult:
    """TikTok List + 独立站 Slip 里的 B 链商品。按 SKU 认；SKU 空着的才看商品名。数量 × 每单个数（工具包 ×10）。"""
    res = R.SourceResult(BACKEND_NAME)

    def take(base, keys, qty, note):
        for key in keys:
            p = BC.BY_KEY[key]
            res.moves.append({**base, "商品": p["name"], "key": key, "数量": -qty * p["per_order"],
                              "说明": note + (f"（{qty} 件 × {p['per_order']}）" if p["per_order"] > 1 else "")})

    for fname, raw in tk_files:
        for row in parse_tk(raw)["rows"]:
            seller = row["Seller SKU"]
            base = {"来源": res.name, "表第几行": f"{fname} 第{row['页码']}页", "订单/记录": ",".join(row["订单号"]),
                    "款式": row["商品"] or row["款式(SKU列)"], "Seller SKU": seller}
            keys = BC.keys_in_sku(seller)
            if not keys and not seller.strip():
                k = BC.key_by_name(row["商品"])
                if k:
                    keys = [k]
                    res.problems.append({**base, "数量": row["数量"], "商品": BC.BY_KEY[k]["name"],
                                         "问题": "Seller SKU 是空的 → 按商品名认成 B 链商品后已扣，请核对"})
            if keys:
                take(base, keys, row["数量"], "TikTok 订单")
    for fname, raw in slip_files:
        for row in parse_slip(raw)["rows"]:
            sku = row["SKU"]
            base = {"来源": res.name, "表第几行": f"{fname} 第{row['页码']}页", "订单/记录": row["订单号"],
                    "款式": row["款名"], "Seller SKU": sku}
            keys = BC.keys_in_sku(sku)
            if not keys and not sku.strip() and not row["尺码"]:
                k = BC.key_by_name(row["款名"])
                if k:
                    keys = [k]
                    res.problems.append({**base, "数量": row["数量"], "商品": BC.BY_KEY[k]["name"],
                                         "问题": "slip 没写 SKU → 按商品名认成 B 链商品后已扣，请核对"})
            if keys:
                take(base, keys, row["数量"], "独立站订单")
    res.picked_rows = len(res.moves)
    return res


XMAS_BOX_NAME = "圣诞礼盒订单（全买 Christmas bundle）"


def rule_xmas_box(tk_files: List[Tuple[str, bytes]], parse_tk=parse_tiktok_picking) -> R.SourceResult:
    """TikTok List 里「整单只买 Christmas bundle」的订单：每单扣 1 个圣诞礼盒 + 1 支美甲精华笔。
    订单要看全部 List 才知道有没有混别的商品，所以这里一次读完所有勾上的 List。同一个订单号只算一次。"""
    import bundle_rules as BR
    res = R.SourceResult(XMAS_BOX_NAME)
    rows = []
    for fname, raw in tk_files:
        for row in parse_tk(raw)["rows"]:
            rows.append({**row, "_f": fname})
    ok, mixed, no_oid = BR.xmas_box_orders(rows)
    where = {}
    for row in rows:
        for oid in row["订单号"]:
            where.setdefault(oid, f"{row['_f']} 第{row['页码']}页")
    for oid in sorted(ok):
        base = {"来源": res.name, "表第几行": where.get(oid, ""), "订单/记录": oid, "款式": "、".join(ok[oid])}
        for key in ("xmas_box", "oil_pen"):
            res.moves.append({**base, "商品": BC.BY_KEY[key]["name"], "key": key, "数量": -1, "说明": "整单只买 Christmas bundle"})
    for oid, other in sorted(mixed.items()):
        res.infos.append({"来源": res.name, "表第几行": where.get(oid, ""), "订单/记录": oid, "款式": "、".join(other),
                          "说明": "订单里有 Christmas bundle，但还买了别的商品 → 不用圣诞礼盒装，不扣礼盒和精华笔"})
    for row in no_oid:
        res.problems.append({"来源": res.name, "表第几行": f"{row['_f']} 第{row['页码']}页", "订单/记录": "", "款式": row["Seller SKU"],
                             "数量": row["数量"], "问题": "Xmas bundle 行读不到订单号 → 判断不了是不是整单只买 Christmas bundle，没扣礼盒和精华笔"})
    res.picked_rows = len(ok)
    return res


GIFTBOX_NAME = "CHRISTMAS GIFT BOX 链接（卸甲笔 + 圣诞礼盒）"


def rule_giftbox_bchain(tk_files: List[Tuple[str, bytes]], parse_tk=parse_tiktok_picking) -> R.SourceResult:
    """TikTok List 里 CHRISTMAS GIFT BOX 链接的卖家 SKU（Classic Red-S 等）：每卖 1 件扣 1 支卸甲笔 + 1 个圣诞礼盒（× 件数）。
    4 副指甲不在这里扣（Bundle 库存扣减页 / ① 一键复制那一列扣）。

    每样只扣一遍（Ava 12-11）：同一个订单里如果卸甲笔（NRP001）自己也占了一行，rule_backend 已经按那一行扣过了，
    这里就少扣那么多，并列进「说明」让人知道。圣诞礼盒 NGB001 是内部耗材，订单行里出现也不会被 rule_backend 扣，所以这里照扣。
    同一份 PDF 只算一次；同一行（订单号 + 卖家 SKU + 数量）出现在两份 List 里也只算一次。"""
    import hashlib

    import bundle_rules as BR
    res = R.SourceResult(GIFTBOX_NAME)
    seen_f, seen_r = set(), set()
    rows = []
    for fname, raw in tk_files:
        h = hashlib.md5(raw).hexdigest()
        if h in seen_f:
            continue
        seen_f.add(h)
        for row in parse_tk(raw)["rows"]:
            key = (tuple(sorted(row["订单号"])), BR._norm(row["Seller SKU"]), row["数量"])
            if row["订单号"] and key in seen_r:
                continue
            seen_r.add(key)
            rows.append({**row, "_f": fname})
    # 同一订单里，B 链商品自己那一行已经被 rule_backend 扣了多少（按 key）
    already: Dict[str, Dict[str, int]] = {}
    for row in rows:
        oid = ",".join(sorted(row["订单号"]))
        if not oid:
            continue
        for k in BC.keys_in_sku(row["Seller SKU"]):
            already.setdefault(oid, {})
            already[oid][k] = already[oid].get(k, 0) + int(row["数量"]) * BC.BY_KEY[k]["per_order"]
    for row in rows:
        info = BR.lookup(row["Seller SKU"])
        if not info or info["link"] != BR.GIFTBOX_LINK:
            continue
        oid = ",".join(sorted(row["订单号"]))
        qty = int(row["数量"])
        base = {"来源": res.name, "表第几行": f"{row['_f']} 第{row['页码']}页", "订单/记录": oid,
                "款式": info["seller_sku"], "Seller SKU": row["Seller SKU"]}
        for k, per in BR.giftbox_bchain_items(info):
            need = per * qty
            done = min(need, already.get(oid, {}).get(k, 0)) if oid else 0
            if done:
                already[oid][k] -= done
            name = BC.BY_KEY[k]["name"]
            if need - done:
                res.moves.append({**base, "商品": name, "key": k, "数量": -(need - done),
                                  "说明": f"CHRISTMAS GIFT BOX 链接（{qty} 件 × {per}）"
                                          + (f"，订单里{name}自己那一行已扣 {done}，这里少扣 {done}" if done else "")})
            if done:
                res.infos.append({**base, "数量": done, "说明": f"这单里{name}自己也有一行，已按那一行扣 {done}，没有重复扣"})
        res.picked_rows += 1
    return res


def run(tables: Dict[str, Tuple[str, pd.DataFrame]], T: date, Y: date, inv: BChainInventory):
    """特殊订单各表里的 B 链商品。返回 (results, overview, missing)，格式同 inv_rules.run_special。"""
    results, _, missing = R.run_special(tables, T, Y, inv)
    results = [_keep_only_bchain(r, inv) for r in results]
    overview, it = [], iter(results)
    for kind in R.SPECIAL_SOURCES:
        if kind in missing:
            overview.append({"来源": kind, "文件": "—（没放）", "B 链记录": "", "加回": "", "扣减": "", "要核对": ""})
        else:
            overview.append(overview_row(next(it), tables[kind][0]))
    return results, overview, missing


def overview_row(r: R.SourceResult, fname: str) -> dict:
    return {"来源": r.name, "文件": fname, "B 链记录": r.picked_rows,
            "加回": sum(m["数量"] for m in r.moves if m["数量"] > 0),
            "扣减": -sum(m["数量"] for m in r.moves if m["数量"] < 0),
            "要核对": len(r.problems)}


def settle(inv: BChainInventory, moves: pd.DataFrame) -> pd.DataFrame:
    """按库存表原顺序算出每行：核算前 / 加回 / 扣减 / 核算后。认不出商品的行原样留空。"""
    out = inv.df.copy()
    out["核算前"] = pd.to_numeric(out[inv.stock_col].astype(str).str.replace(",", "").str.strip(), errors="coerce")
    add = moves[moves["数量"] > 0].groupby("key")["数量"].sum() if len(moves) else pd.Series(dtype=int)
    sub = -moves[moves["数量"] < 0].groupby("key")["数量"].sum() if len(moves) else pd.Series(dtype=int)
    out["加回"] = out["__key"].map(add).fillna(0).astype(int)
    out["扣减"] = out["__key"].map(sub).fillna(0).astype(int)
    out["核算后"] = out["核算前"] + out["加回"] - out["扣减"]
    out.loc[out["__key"].eq(""), ["加回", "扣减"]] = 0
    return out


# ───────────────────────── 给 ② TK 后台库存上传用 ─────────────────────────
def tk_stock_map(df: pd.DataFrame, stock_col: Optional[str] = None):
    """B 链库存表 → {Seller SKU: 写进 TikTok 的可售数量}。工具包按「库存个数 ÷ 10，向下取整」。
    返回 (map, 明细 list, 读不出数字的商品名 list)。"""
    cols = {_norm_col(c): c for c in df.columns}
    stock_col = stock_col or cols.get("当前库存")      # 只认「当前库存」，盘货那几列不看
    if not stock_col or stock_col not in df.columns:
        return {}, [], []
    inv = BChainInventory(df, stock_col)
    nums = pd.to_numeric(inv.df[stock_col].astype(str).str.replace(",", "").str.strip(), errors="coerce")
    out, detail, bad = {}, [], []
    for key, i in inv.row_of.items():
        p = BC.BY_KEY[key]
        if p.get("internal"):
            continue                                        # 圣诞礼盒这类内部耗材不上 TikTok
        if pd.isna(nums.iat[i]):
            bad.append(p["name"])
            continue
        stock = int(nums.iat[i])
        sellable = stock // p["per_order"] if stock >= 0 else stock
        for sku in p["skus"]:
            out[sku] = sellable
        detail.append({"商品": p["name"], "SKU": " / ".join(p["skus"]), "B 链库存": stock,
                       "写进 TikTok": max(sellable, 0),
                       "换算": f"÷ {p['per_order']}（1 单 = {p['per_order']} {p['unit']}）" if p["per_order"] > 1 else ""})
    return out, detail, bad
