"""
NailVesta 库存扣减中心 · 规则引擎
==================================
严格按《NailVesta 库存核算规则》从「Lark 导出的总表（不做任何 filter）」里挑出当天该算的记录。

每个来源一个函数，统一返回 SourceResult：
    moves     每一件怎么加/减（正数=加回库存，负数=扣库存）
    problems  需要人工核对的记录（按「问题」分组显示在汇报栏）
    infos     正常跳过、不用管的记录（折叠显示）
    marks     算完后要去 Lark 改状态的记录（第一阶段只读，人工去改）
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

import bchain_catalog as BC
import waterlabel_type as WT
from nv_parsers import name_key as _nk, parse_shopify_slip, parse_tiktok_picking, resolve_nail_sku

SIZES = ("S", "M", "L")
NAIL_SKU_RE = re.compile(r"^[A-Z]{3}\d{3}-[SML]$")
ACCESSORY_RE = re.compile(r"\b(storage|binder|box|pen|glue|kit|clipper|toolkits?|organizer|oil|remover)\b", re.I)


# ───────────────────────── 小工具 ─────────────────────────
def name_key(s) -> str:
    return _nk(str(s).replace("’", "'").replace("‘", "'"))


def txt(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def parse_day(v) -> Optional[date]:
    s = txt(v)[:10].replace("-", "/")
    m = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def split_styles(v) -> List[str]:
    return [p.strip() for p in re.split(r"[,，]", txt(v)) if p.strip()]


def norm_size(v) -> str:
    s = txt(v).upper()
    return s if s in SIZES else ""


def to_int(v) -> Optional[int]:
    s = txt(v).replace(",", "")
    if s == "":
        return 0
    try:
        f = float(s)
    except ValueError:
        return None
    return int(f) if f == int(f) else None


# ───────────────────────── 库存表 ─────────────────────────
class Inventory:
    """库存表：SKU编码 一行一个尺码；产品名称 只在每款第一行 → 向下填充。"""

    def __init__(self, df: pd.DataFrame, stock_col: str):
        self.df = df.copy()
        self.df["SKU编码"] = self.df["SKU编码"].astype(str).str.strip().str.upper()
        self.stock_col = stock_col
        names = self.df["产品名称"].replace("", pd.NA).ffill().fillna("") if "产品名称" in self.df.columns else ""
        self.df["__name"] = names
        self.skus = set(self.df["SKU编码"])
        self.bases = {s.split("-")[0] for s in self.skus}
        self.by_name: Dict[Tuple[str, str], str] = {}
        self.name_to_base: Dict[str, str] = {}
        for nm, sku in zip(self.df["__name"], self.df["SKU编码"]):
            k = name_key(nm)
            if not k:
                continue
            m = re.match(r"^(.+)-([SML])$", sku)
            if m:
                self.by_name.setdefault((k, m.group(2)), sku)
                self.name_to_base.setdefault(k, m.group(1))
        self.sku_to_name = dict(zip(self.df["SKU编码"], self.df["__name"]))
        self.nail_keys = set(self.name_to_base)      # 库存表里有的美甲款名（判断一行是美甲还是 B 链用）

    def resolve(self, style: str, size: str, sku_hint: str = "") -> Tuple[str, str]:
        """返回 (SKU, 说明)。SKU 为空 = 找不到。说明以 ⚠️ 开头 = 要核对。规则：有完整 SKU 优先按 SKU。"""
        hint = txt(sku_hint).upper().replace(" ", "")
        if hint and not hint.endswith("-") and "-" not in hint and size:
            hint = f"{hint}-{size}"
        by_nm = self.by_name.get((name_key(style), size), "") if style and size else ""
        if hint and NAIL_SKU_RE.match(hint) and hint in self.skus:
            if by_nm and by_nm != hint:
                return hint, f"⚠️ SKU {hint} 和款名「{style}」（库存表是 {by_nm}）对不上，按 SKU 算"
            return hint, ""
        if by_nm:
            return by_nm, ""
        return "", ""


@dataclass
class SourceResult:
    name: str
    picked_rows: int = 0
    moves: List[dict] = field(default_factory=list)
    problems: List[dict] = field(default_factory=list)
    infos: List[dict] = field(default_factory=list)
    marks: List[dict] = field(default_factory=list)
    bchain_rows: set = field(default_factory=set)   # B 链核算时：哪些行里有 B 链商品


def is_bchain_item(inv, style, sku_hint="") -> bool:
    """这一格写的是不是 B 链商品（工具包、折叠盒、卸甲笔…）。美甲库存和 B 链库存分开算，两边都靠它分流：
    认得出具体商品 → 是；款名在美甲库存表里 → 不是；其余看起来像配件的 → 也归 B 链那边去核对。"""
    if BC.keys_in_sku(sku_hint):
        return True
    if name_key(style) in getattr(inv, "nail_keys", ()):
        return False
    if BC.identify(style):
        return True
    return BC.looks_like_accessory(style)


def _add(res: SourceResult, inv: Inventory, row_no, order, style, size, qty, sku_hint="", note=""):
    """把一件/几件加进 moves；找不到款或尺码 → problems / infos。qty 正=加回，负=扣。"""
    if getattr(inv, "is_bchain", False):      # B 链核算：同一套取数规则，只认 B 链商品（见 bchain_rules.py）
        return inv.add_move(res, row_no, order, style, size, qty, sku_hint, note)
    if is_bchain_item(inv, style, sku_hint):
        res.infos.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": style, "尺码": txt(size),
                          "数量": qty, "说明": "B 链商品 → 在「B 链库存扣减」页算，这里不扣"})
        return
    sz = norm_size(size)
    base = {"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": style, "尺码": txt(size)}
    if not sz:
        res.problems.append({**base, "数量": qty, "问题": "尺码没写或看不懂 → 没算"})
        return
    sku, why = inv.resolve(style, sz, sku_hint)
    if not sku:
        if ACCESSORY_RE.search(style or ""):
            res.infos.append({**base, "数量": qty, "说明": "配件（不在库存表），没算"})
        else:
            res.problems.append({**base, "数量": qty, "问题": "款名 + 尺码在库存表里找不到 → 没算"})
        return
    if why:
        res.problems.append({**base, "数量": qty, "SKU": sku, "问题": why[2:].strip()})
    res.moves.append({**base, "尺码": sz, "SKU": sku, "数量": qty, "说明": note})


# ───────────────────────── 认表 ─────────────────────────
TABLE_SIGNS = [
    ("库存表", {"SKU编码", "当前库存"}),
    ("B4G1", {"赠送款式 Style Names", "履约时间"}),
    ("达人换货统计表", {"原款式名称", "发货尺码"}),
    ("其它出库扣减", {"出库款式", "扣减更新状态"}),
    ("未发出包裹信息记录表", {"未发出款式", "加库存状态"}),
    ("退货入库明细", {"款式英文名", "是否加库存"}),
    ("深度达人单", {"达人Name", "款式", "Size"}),
    ("新普通水单", {"Product Name", "Size'", "水单类型"}),   # 旧「客诉类型」在 identify_table 里等同
]


def identify_table(df: pd.DataFrame) -> str:
    cols = {WT.norm_name(c) for c in df.columns}
    if WT.OLD_TYPE_COL in cols:          # 旧表头「客诉类型」当作「水单类型」（「客诉类型（客诉表）」不算）
        cols.add(WT.TYPE_COL)
    for name, need in TABLE_SIGNS:
        if need <= cols:
            return name
    return ""


# ───────────────────────── 一、特殊订单 ─────────────────────────
def rule_exchange(df, T: date, Y: date, inv: Inventory) -> SourceResult:
    """达人换货｜LA 前一天：原款+原款尺码加回；实际发货款式逐款按发货尺码扣。"""
    res = SourceResult("达人换货（前一天）")
    ship_col = "发货款式【旧】" if "发货款式【旧】" in df.columns else "发货款式"
    for i, r in df.iterrows():
        if parse_day(r.get("日期")) != Y:
            continue
        row_no = str(i + 2)
        order = txt(r.get("Order ID")) or txt(r.get("达人Handle"))
        orig, osize = txt(r.get("原款式名称")), txt(r.get("原款式尺码"))
        ships = split_styles(r.get(ship_col)) or split_styles(r.get("发货款式"))
        ssize = txt(r.get("发货尺码"))
        if not orig and not ships:
            res.infos.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "说明": "空行（只有日期），跳过"})
            continue
        res.picked_rows += 1
        if txt(r.get("是否打包")) != "1":
            res.problems.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": ", ".join(ships),
                                 "尺码": ssize, "问题": "还没勾「是否打包」，已按规则照算，请确认确实发出了"})
        if orig:
            _add(res, inv, row_no, order, orig, osize, +1, sku_hint=txt(r.get("原款 SKU")), note="换货原款加回")
        else:
            res.problems.append({"来源": res.name, "表第几行": row_no, "订单/记录": order,
                                 "问题": "原款式没填 → 原款没加回，只扣了发货款"})
        if not ships:
            res.problems.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": orig,
                                 "问题": f"发货款式（{ship_col}）没填 → 只加回了原款，发货款没扣"})
        for s in ships:
            _add(res, inv, row_no, order, s, ssize, -1, note="换货实际发货")
    return res


def parse_day_any(v) -> Optional[date]:
    """日期：兼容 2026/12/15、2026-12-15、12/15/2026（Lark 导出两种都有）。只给退货入库 / 其它出库用。"""
    d = parse_day(v)
    if d:
        return d
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", txt(v).replace("-", "/"))
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None


OUT_TODO, OUT_DONE = "未扣减", "已扣减"
RET_TODO, RET_DONE = "待加库存", "已加库存"


def _add_by_sku(res: SourceResult, inv: Inventory, base: dict, sku_base: str, size: str, qty: int, note: str) -> bool:
    """按「款式 SKU + 尺码」拼成库存表 SKU 做加减。库存表里没有这一行也照样记进 moves，
    由库存页归到「这些 SKU 库存表里没有这一行 → 没加减」。返回是否记了一条。"""
    sku = f"{sku_base}-{size}"
    nm = inv.sku_to_name.get(sku, "")
    style = base.get("款式", "")
    mv = {**base, "尺码": size, "SKU": sku, "数量": qty, "说明": note}
    if style and nm and name_key(style) != name_key(nm):
        res.problems.append({**base, "尺码": size, "数量": qty, "SKU": sku,
                             "问题": "款名和 SKU 对不上，按 SKU 算了，请确认"})
    res.moves.append(mv)
    return True


RET_FP_COLS = ("处理日期", "退货 Tracking", "款式 SKU", "款式英文名", "S", "M", "L", "父记录")
OUT_FP_COLS = ("日期", "扣减原因", "Order ID", "出库款式 SKU", "出库款式", "尺码", "出库数量", "父记录")


def row_fingerprints(df, tag: str, cols) -> List[str]:
    """退货入库 / 其它出库 的导出里没有记录 ID，所以用记录自己的内容（日期、SKU、尺码、数量、原因、单号…）当指纹。
    不含状态栏和行号（状态会改、行号会变）。内容完全一样的几行，按出现次序编号 #1 #2…，各算各的。"""
    import hashlib
    seen: Dict[str, int] = {}
    out = []
    for _, r in df.iterrows():
        parts = []
        for c in cols:
            v = txt(r.get(c))
            if c in ("处理日期", "日期"):
                d = parse_day_any(v)
                v = d.isoformat() if d else v
            parts.append(v.upper() if "SKU" in c else v)
        h = hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:16]
        seen[h] = seen.get(h, 0) + 1
        out.append(f"{tag}:{h}#{seen[h]}")
    return out


def _late_note(d: date, T: date, note: str) -> str:
    return note if d == T else f"{note}（补算：{d:%m/%d} 的记录）"


def rule_other_outbound(df, T: date, inv: Inventory, done=None) -> SourceResult:
    """其它出库｜日期 ≤ 核算日 + 扣减更新状态=未扣减 → 按「出库款式 SKU + 尺码」扣出库数量。
    （12/21 起：以前只认当天，更早日期还没扣的会漏。晚于核算日的不算。B 链页仍按当天，没动。）
    已扣减 → 已处理过，跳过；状态空 → 不算，要核对。子记录（有父记录）按独立一行算。
    done：本程序已确认核算过的记录指纹（见 inv_ledger.py）；Lark 里还没标「已扣减」的也不会再算。"""
    res = SourceResult("其它出库（当天·未扣减）")
    bmode = getattr(inv, "is_bchain", False)
    done = done or set()
    fps = [] if bmode else row_fingerprints(df, "out", OUT_FP_COLS)
    for n, (i, r) in enumerate(df.iterrows()):
        d = parse_day_any(r.get("日期"))
        style = txt(r.get("出库款式"))
        sku_base = txt(r.get("出库款式 SKU")).upper().replace(" ", "")
        status = txt(r.get("扣减更新状态"))
        row_no = str(i + 2)
        base = {"来源": res.name, "表第几行": row_no, "订单/记录": txt(r.get("扣减原因")), "款式": style,
                "尺码": txt(r.get("尺码"))}
        if not style and to_int(r.get("出库数量")) in (0, None):
            continue
        # 美甲和 B 链各算各的：不归这次核算的行整行跳过（也不进「待标记」清单，免得被提前标成已扣减）
        if is_bchain_item(inv, style, sku_base) != bmode:
            if d == T and status != OUT_DONE and not bmode:
                res.infos.append({**base, "说明": "B 链商品 → 在「B 链库存扣减」页扣，这里不算"})
            continue
        if bmode:                                    # B 链页：规则不变，只认当天
            if d is None or d != T:
                if d is not None and d < T and status == OUT_TODO:
                    res.problems.append({**base, "日期": txt(r.get("日期"))[:10],
                                         "问题": "更早日期还是「未扣减」→ 这次没算，请确认要不要补扣"})
                continue
        else:                                        # 美甲：≤核算日 + 未扣减
            if d is None:
                if status == OUT_TODO:
                    res.problems.append({**base, "问题": "日期没填或看不懂，状态是「未扣减」→ 没算，请补上日期"})
                continue
            if d > T:                                # 晚于核算日：不提前算
                continue
        if status == OUT_DONE:
            if d == T:
                res.infos.append({**base, "说明": "已处理过（已扣减），跳过"})
            continue
        if status != OUT_TODO:
            res.problems.append({**base, "日期": txt(r.get("日期"))[:10],
                                 "问题": f"扣减更新状态是{'空的' if not status else '「' + status + '」'}"
                                         " → 不算（是该扣的就改成「未扣减」后重跑；已扣过的就改成「已扣减」）"})
            continue
        if not bmode and fps[n] in done:
            res.infos.append({**base, "说明": "本程序已确认核算过（Lark 还没标「已扣减」）→ 不重复扣"})
            res.marks.append({"表": "其它出库扣减", "表第几行": row_no, "款式": style, "尺码": txt(r.get("尺码")),
                              "要改成": "扣减更新状态 = 已扣减（之前已核算过，只差标记）", "_fp": fps[n]})
            continue
        res.picked_rows += 1
        raw_q = txt(r.get("出库数量"))
        if raw_q == "":
            q = 1
            res.problems.append({**base, "数量": 1, "问题": "出库数量没填 → 按 1 件扣了，请确认"})
        else:
            q = to_int(raw_q)
            if not q or q < 0:
                res.problems.append({**base, "问题": f"出库数量「{raw_q}」不是有效数字 → 没算"})
                continue
        note = "其它出库" if bmode else _late_note(d, T, "其它出库")
        n0 = len(res.moves)
        if bmode:
            _add(res, inv, row_no, base["订单/记录"], style, r.get("尺码"), -q, sku_hint=sku_base, note=note)
        else:
            sz = norm_size(r.get("尺码"))
            miss = [w for w, v in (("出库款式 SKU", sku_base), ("尺码", sz)) if not v]
            if miss:
                res.problems.append({**base, "数量": q, "问题": f"缺少{' 和 '.join(miss)} → 没扣"})
                continue
            _add_by_sku(res, inv, base, sku_base, sz, -q, note)
        if len(res.moves) > n0:      # 真的扣了才让人去标；没算成的留着，下次还会提醒
            mk = {"表": "其它出库扣减", "表第几行": row_no, "款式": style, "尺码": txt(r.get("尺码")),
                  "要改成": "扣减更新状态 = 已扣减"}
            if not bmode:
                mk["_fp"] = fps[n]
            res.marks.append(mk)
    return res


def _packed(r) -> bool:
    return any("已打包" in txt(r.get(c)) or "packed" in txt(r.get(c)).lower()
               for c in ("状态_ (status)", "状态 (status)"))


def rule_b4(df, T: date, inv: Inventory) -> SourceResult:
    """B4G1｜履约时间=当天 + 已打包 + 有赠品明细；每行每款 1 件。"""
    res = SourceResult("B4G1（当天履约）")
    for i, r in df.iterrows():
        row_no = str(i + 2)
        order = txt(r.get("Order ID"))
        styles = split_styles(r.get("赠送款式 Style Names"))
        ful = parse_day(r.get("履约时间"))
        if ful is None and parse_day(r.get("日期")) == T and styles:
            res.problems.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": ", ".join(styles),
                                 "问题": "「日期」是今天但「履约时间」还没填 → 没算"})
            continue
        if ful != T:
            continue
        if not _packed(r):
            res.problems.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": ", ".join(styles),
                                 "尺码": txt(r.get("尺码 (size)")),
                                 "问题": "今天履约但还没标「已打包」→ 没算（打包后重跑，或之后走其它出库）"})
            continue
        if not styles:
            res.infos.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "说明": "已打包但赠品栏空白 → 按规则跳过"})
            continue
        res.picked_rows += 1
        skus = [s.strip() for s in txt(r.get("Full SKU")).split(",") if s.strip()]
        for k, s in enumerate(styles):
            hint = skus[k] if len(skus) == len(styles) else ""
            _add(res, inv, row_no, order, s, r.get("尺码 (size)"), -1, sku_hint=hint, note="B4 赠品")
    return res


def rule_normal_water(df, T: date, inv: Inventory) -> SourceResult:
    """新普通水单｜当天；排除水单类型含 深达/深度达人。每款 1 件。"""
    res = SourceResult("普通水单（当天）")
    for i, r in df.iterrows():
        if parse_day(r.get("日期")) != T:
            continue
        row_no = str(i + 2)
        order = txt(r.get("Order ID")) or txt(r.get("Handle"))
        if re.search("深达|深度达人", (WT.norm_val(r.get("水单类型")) or WT.norm_val(r.get("客诉类型")))):
            res.infos.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "说明": "水单类型是深达 → 归深达单算，这里跳过"})
            continue
        styles = split_styles(r.get("Product Name"))
        if not styles:
            res.problems.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "问题": "Product Name 是空的 → 没算"})
            continue
        res.picked_rows += 1
        for s in styles:
            _add(res, inv, row_no, order, s, r.get("Size'"), -1, note="普通水单")
    return res


def rule_deep_water(df, Y: date, inv: Inventory) -> SourceResult:
    """深度达人单｜前一天；按实发「款式」+ Size，每款 1 件。"""
    res = SourceResult("深达水单（前一天）")
    for i, r in df.iterrows():
        if parse_day(r.get("日期")) != Y:
            continue
        row_no = str(i + 2)
        order = txt(r.get("Handle")) or txt(r.get("达人Name"))
        styles = split_styles(r.get("款式")) or split_styles(r.get("Product Name"))
        if not styles:
            res.problems.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "问题": "款式是空的 → 没算"})
            continue
        res.picked_rows += 1
        for s in styles:
            _add(res, inv, row_no, order, s, r.get("Size"), -1, note="深达水单")
    return res


def rule_unshipped(df, inv: Inventory) -> SourceResult:
    """未发出包裹｜处理状态=已发货 且 加库存状态=待减库存；只算「有原款式、也有换货款式」的，扣换货款式。
    排除：Auction / Freebie / B4 追款（这类没有原款式，B4 后补的会同步到其它出库，在那边扣）。"""
    res = SourceResult("未发出包裹（已发货·待减库存）")
    for i, r in df.iterrows():
        if not (txt(r.get("处理状态")) == "已发货" and txt(r.get("加库存状态")) == "待减库存"):
            continue
        row_no = str(i + 2)
        order = txt(r.get("Order ID"))
        reason = txt(r.get("未发出原因"))
        orig = split_styles(r.get("未发出款式"))
        swap = split_styles(r.get("换货款式"))
        size = r.get("换货尺码")
        # BIS = B4 追款
        if not orig or re.search(r"auction|freebie|bis|b4", reason, re.I):
            why = "没有原款式（Auction / Freebie / BIS·B4 追款）" if not orig else f"未发出原因是「{reason}」"
            res.infos.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": ", ".join(swap),
                              "说明": f"{why} → 走其它出库，这里不扣"})
            continue
        if not swap:
            res.problems.append({"来源": res.name, "表第几行": row_no, "订单/记录": order, "款式": ", ".join(orig),
                                 "问题": "有原款式但没写换货款式 → 没扣（如果是原款补货后发出，请手动扣）"})
            continue
        styles = swap
        res.picked_rows += 1
        for s in styles:
            _add(res, inv, row_no, order, s, size, -1, note="改发款")
        res.marks.append({"表": "未发出包裹信息记录表", "表第几行": row_no, "款式": ", ".join(styles),
                          "尺码": txt(size), "要改成": "加库存状态 = 库存已更新"})
    return res


def rule_returns(df, T: date, inv: Inventory, done=None) -> SourceResult:
    """退货入库｜处理日期 ≤ 核算日 + 是否加库存=待加库存 → 「款式 SKU」拼 S/M/L 各栏数量加回（一行可多个尺码）。
    （12/21 起：以前只认当天，更早日期还没加的会漏。晚于核算日的不算。B 链页仍按当天，没动。）
    已加库存 → 已处理过，跳过；状态空 → 不算，要核对。
    done：本程序已确认核算过的记录指纹（见 inv_ledger.py）；Lark 里还没标「已加库存」的也不会再算。"""
    res = SourceResult("退货入库（当天·未加库存）")
    bmode = getattr(inv, "is_bchain", False)
    done = done or set()
    fps = [] if bmode else row_fingerprints(df, "ret", RET_FP_COLS)
    for n, (i, r) in enumerate(df.iterrows()):
        row_no = str(i + 2)
        style = txt(r.get("款式英文名"))
        sku_base = txt(r.get("款式 SKU")).upper().replace(" ", "")
        status = txt(r.get("是否加库存"))
        d = parse_day_any(r.get("处理日期"))
        qtys = {s: to_int(r.get(s)) for s in SIZES}
        if not style and not sku_base and not any(qtys.values()):
            continue
        base = {"来源": res.name, "表第几行": row_no, "订单/记录": txt(r.get("退货 Tracking")), "款式": style}
        if is_bchain_item(inv, style, sku_base) != bmode:
            if d == T and status != RET_DONE and not bmode:
                res.infos.append({**base, "说明": "B 链商品 → 在「B 链库存扣减」页加回，这里不算"})
            continue
        if bmode:                                    # B 链页：规则不变，只认当天
            if d is None or d != T:
                if d is not None and d < T and status == RET_TODO:
                    res.problems.append({**base, "日期": txt(r.get("处理日期"))[:10],
                                         "问题": "更早日期还是「待加库存」→ 这次没算，请确认要不要补加"})
                continue
        else:                                        # 美甲：≤核算日 + 待加库存
            if d is None:
                if status == RET_TODO:
                    res.problems.append({**base, "问题": "处理日期没填或看不懂，状态是「待加库存」→ 没加回，请补上日期"})
                continue
            if d > T:                                # 晚于核算日：不提前算
                continue
        if status == RET_DONE:
            if d == T:
                res.infos.append({**base, "说明": "已处理过（已加库存），跳过"})
            continue
        if status != RET_TODO:
            if d == T or any(qtys.values()):
                res.problems.append({**base, "日期": txt(r.get("处理日期"))[:10],
                                     "问题": f"是否加库存是{'空的' if not status else '「' + status + '」'}"
                                             " → 不算（是该加的就改成「待加库存」后重跑；已加过的就改成「已加库存」）"})
            continue
        if not bmode and fps[n] in done:
            res.infos.append({**base, "说明": "本程序已确认核算过（Lark 还没标「已加库存」）→ 不重复加"})
            res.marks.append({"表": "退货入库明细", "表第几行": row_no, "款式": style, "尺码": "",
                              "要改成": "是否加库存 = 已加库存（之前已核算过，只差标记）", "_fp": fps[n]})
            continue
        res.picked_rows += 1
        if bmode and not any(qtys.values()):
            res.problems.append({**base, "问题": "B 链商品退货，但 S / M / L 三栏都没写数量 → 没加回（在任意一栏写上数量后重跑）"})
            continue
        if not bmode and not sku_base:
            res.problems.append({**base, "问题": "缺少款式 SKU → 没加回"})
            continue
        note = "退货入库" if bmode else _late_note(d, T, "退货入库")
        n0 = len(res.moves)
        for s in SIZES:
            q = qtys[s]
            if q is None or q < 0:
                res.problems.append({**base, "尺码": s, "问题": f"{s} 栏「{txt(r.get(s))}」不是有效数字 → 没算"})
            elif q:
                if bmode:
                    _add(res, inv, row_no, base["订单/记录"], style, s, +q, sku_hint=sku_base, note=note)
                else:
                    _add_by_sku(res, inv, base, sku_base, s, +q, note)
        if not any(qtys.values()) and None not in qtys.values():
            res.problems.append({**base, "问题": "S / M / L 三栏都没写数量 → 没加回"})
        if len(res.moves) > n0:      # 真的加回了才让人去标
            mk = {"表": "退货入库明细", "表第几行": row_no, "款式": style, "尺码": "",
                  "要改成": "是否加库存 = 已加库存"}
            if not bmode:
                mk["_fp"] = fps[n]
            res.marks.append(mk)
    return res


# ───────────────────────── 二、后台订单 ─────────────────────────
def identify_pdf(raw: bytes) -> str:
    import fitz
    doc = fitz.open(stream=raw, filetype="pdf")
    head = " ".join(doc[i].get_text("text") for i in range(min(2, len(doc))))
    doc.close()
    if "Picking List" in head or "Item quantity" in head:
        return "TikTok List"
    if "Packing Slip" in head and "Seller SKU" in head:
        return "TikTok Slip"          # TikTok 的 packing slip：TK 订单按 List 算，不用放
    if re.search(r"\b\d+\s+of\s+\d+\b", head) or "Order #" in head:
        return "独立站 Slip"
    return ""


def rule_backend(tk_files: List[Tuple[str, bytes]], slip_files: List[Tuple[str, bytes]], inv: Inventory):
    """TikTok List + 独立站 Slip → 扣库存。返回 (SourceResult, 对账表 list, 致命问题 list)。"""
    res = SourceResult("后台订单（TK List + 独立站 Slip）")
    recon, fatal, order_files = [], [], {}
    for fname, raw in tk_files:
        r = parse_tiktok_picking(raw)
        row_total = sum(x["数量"] for x in r["rows"])
        for row in r["rows"]:
            for oid in row["订单号"]:
                order_files.setdefault(oid, set()).add(fname)
            seller = row["Seller SKU"]
            base = {"来源": res.name, "表第几行": f"{fname} 第{row['页码']}页", "订单/记录": ",".join(row["订单号"]),
                    "款式": row["款式(SKU列)"], "尺码": ""}
            if seller.upper().startswith("AUCTION"):
                res.infos.append({**base, "数量": row["数量"], "说明": "拍卖单（不知道选了哪款，不扣）"})
                continue
            skus, note = resolve_nail_sku(seller, row["款式(SKU列)"], inv.bases, inv.name_to_base)
            if note:
                msg = note.replace("⚠️", "").strip()
                if "请手动扣" in msg:
                    msg += f" ×{row['数量']}"
                elif skus:
                    msg += "（已按推断扣）"
                else:
                    msg += "（没扣）"
                res.problems.append({**base, "数量": row["数量"], "SKU": ",".join(skus), "问题": msg})
            if not skus:
                if not note:
                    res.infos.append({**base, "数量": row["数量"], "说明": f"配件/赠品/B链 {seller}（库存表没有，不扣）"})
                continue
            res.picked_rows += 1
            for s in skus:
                res.moves.append({**base, "尺码": s[-1], "SKU": s, "数量": -row["数量"], "说明": "TikTok 订单"})
        ok = bool(r["expected_total"]) and row_total == r["expected_total"]
        recon.append({"文件": fname, "类型": "TikTok List", "PDF 标注件数": r["expected_total"], "程序读到": row_total,
                      "对账": "✅" if ok else "❌"})
        if not ok:
            fatal.append(f"TikTok List「{fname}」对账不平：PDF 标注 {r['expected_total']} 件，程序读到 {row_total} 件")
    for fname, raw in slip_files:
        r = parse_shopify_slip(raw)
        slip_total = sum(p["slip上件数"] for p in r["pages"])
        got = sum(x["数量"] for x in r["rows"])
        for row in r["rows"]:
            base = {"来源": res.name, "表第几行": f"{fname} 第{row['页码']}页", "订单/记录": row["订单号"],
                    "款式": row["款名"], "尺码": row["尺码"]}
            sku = row["SKU"].upper()
            if sku and NAIL_SKU_RE.match(sku):
                res.picked_rows += 1
                res.moves.append({**base, "SKU": sku, "数量": -row["数量"], "说明": "独立站订单"})
            elif not sku and row["尺码"]:
                tgt = inv.by_name.get((name_key(row["款名"]), row["尺码"]), "")
                if tgt:
                    res.picked_rows += 1
                    res.moves.append({**base, "SKU": tgt, "数量": -row["数量"], "说明": "独立站订单（slip 没写 SKU，按款名）"})
                    res.problems.append({**base, "数量": row["数量"], "SKU": tgt,
                                         "问题": "slip 没写 SKU → 按款名反查后已扣"})
                else:
                    res.problems.append({**base, "数量": row["数量"], "问题": "slip 没写 SKU，按款名也反查不到 → 没扣"})
            elif sku and not BC.keys_in_sku(sku) and not BC.identify(row["款名"], sku) and not ACCESSORY_RE.search(row["款名"] or ""):
                # 12-16：SKU 写了、但不是标准美甲 SKU，也认不出是 B 链配件 → 可能是写错了（NOJ32-M、NOJ048、NOJ048-XL…），不能静默跳过
                res.problems.append({**base, "数量": row["数量"], "SKU": sku,
                                     "问题": "slip 上的 SKU 不是标准写法，也认不出是配件 / 赠品 → 没扣，请核对是不是写错了"})
            else:
                res.infos.append({**base, "数量": row["数量"], "说明": f"配件/赠品 {sku or row['款名']}（不扣）"})
        recon.append({"文件": fname, "类型": "独立站 Slip", "PDF 标注件数": slip_total, "程序读到": got,
                      "对账": "✅" if slip_total == got else "❌"})
        if slip_total != got:
            fatal.append(f"独立站 Slip「{fname}」对账不平：slip 上 {slip_total} 件，程序读到 {got} 件")
    multi = {o: fs for o, fs in order_files.items() if len(fs) > 1}
    for o, fs in multi.items():
        res.problems.append({"来源": res.name, "订单/记录": o, "表第几行": "、".join(sorted(fs)),
                             "问题": "同一个订单出现在不止一份 TikTok List 里（规则：同一批订单只取一份）→ 都扣了，请确认"})
    return res, recon, fatal


# ───────────────────────── 特殊订单一次算完（库存扣减中心 + 首页提醒共用） ─────────────────────────
SPECIAL_SOURCES = ["达人换货统计表", "其它出库扣减", "B4G1", "新普通水单", "深度达人单", "未发出包裹信息记录表", "退货入库明细"]


def run_special(tables: Dict[str, Tuple[str, pd.DataFrame]], T: date, Y: date, inv: Inventory, done=None):
    """tables: 表名 → (文件名/来源说明, DataFrame)。返回 (results, overview, missing)。
    done：退货入库 / 其它出库 已确认核算过的记录指纹（只这两张表用，见 inv_ledger.py）。"""
    fns = {
        "达人换货统计表": lambda d: rule_exchange(d, T, Y, inv),
        "其它出库扣减": lambda d: rule_other_outbound(d, T, inv, done),
        "B4G1": lambda d: rule_b4(d, T, inv),
        "新普通水单": lambda d: rule_normal_water(d, T, inv),
        "深度达人单": lambda d: rule_deep_water(d, Y, inv),
        "未发出包裹信息记录表": lambda d: rule_unshipped(d, inv),
        "退货入库明细": lambda d: rule_returns(d, T, inv, done),
    }
    results, overview, missing = [], [], []
    for kind in SPECIAL_SOURCES:
        if kind not in tables:
            missing.append(kind)
            overview.append({"来源": kind, "文件": "—（没放）", "取到几条": "", "加回": "", "扣减": "", "要核对": ""})
            continue
        fname, d = tables[kind]
        res = fns[kind](d)
        results.append(res)
        overview.append({"来源": res.name, "文件": fname, "取到几条": res.picked_rows,
                         "加回": sum(m["数量"] for m in res.moves if m["数量"] > 0),
                         "扣减": -sum(m["数量"] for m in res.moves if m["数量"] < 0),
                         "要核对": len(res.problems)})
    return results, overview, missing
