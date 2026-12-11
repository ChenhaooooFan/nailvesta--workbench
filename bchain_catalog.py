"""
NailVesta B 链商品清单（唯一的一份，拣货单 / 库存扣减 / TK 库存上传 都从这里读）
==========================================================================
B 链 = 有独立 SKU、单独卖或单独送的配件商品。包装耗材（飞机袋、飞机盒、随甲片附送的工具包）不在这里。

    skus       这个商品的全部 SKU 写法。几个 SKU 共用同一堆库存时都写在一起（美甲册、工具包）。
    per_order  订单里卖 1 件 = 实际发出几个库存单位。工具包 1 单 = 10 个，其它都是 1。
    pats       表里只写名字、没写 SKU 时，用这些关键词认（不分大小写）。越具体越好，别用 pen / kit / box 这种单词。
    tiktok_ids TikTok 后台的 Product ID 和 SKU ID（12-03 批量编辑模板里抄的）。SKU 空着时可以用它认。
               独立站（Shopify）的 Handle / Variant SKU：12-04 手上的导出里还没有这几个商品，拿到后加一个 shopify 字段即可。

认商品的顺序：SKU → TikTok ID → 名字。SKU 认得出就不看名字，所以同一个商品挂在哪个链接下都一样。

以后加新的 B 链商品：在 CATALOG 里加一段，Lark 的 B 链库存表里加一行，就行了。
"""
from __future__ import annotations

import re
from typing import List, Optional

CATALOG = [
    dict(key="toolkit", name="工具包", en="Toolkits", unit="个", per_order=10,
         skus=["NVT001", "NVT002"], pats=[r"tool\s*kits?", r"工具包"],
         tiktok_ids=["1731972013492244909", "1731976158907109805"]),
    dict(key="storage_box", name="折叠美甲盒", en="Storage Box", unit="个", per_order=1,
         skus=["NSB001"], pats=[r"storage\s*box", r"折叠"],
         tiktok_ids=["1732449413398761901", "1732449423644070317"]),
    dict(key="binder", name="美甲册", en="Organizer Binder", unit="本", per_order=1,
         skus=["NOB001", "NOB002", "NB001", "NOB0001"],
         pats=[r"binder", r"organi[sz]er", r"organzier", r"美甲册", r"收纳册"],
         tiktok_ids=["1732445775375077805", "1732445778441834925"]),
    # 卸甲笔要排在小米胶前面：它的英文名是 Nail Glue Remover Pen，里面也有 glue
    dict(key="remover_pen", name="卸甲笔", en="Remover Pen", unit="支", per_order=1,
         skus=["NRP001"], pats=[r"remover", r"卸甲笔"],
         tiktok_ids=["1732569018563989933", "1732569149993816493"]),
    dict(key="protouch_kit", name="灯胶套装", en="ProTouch Kit", unit="套", per_order=1,
         skus=["NPK001"], pats=[r"pro\s*touch", r"灯胶"],
         tiktok_ids=["1732569188025602477", "1732570226619814317"]),
    dict(key="clipper", name="指甲剪", en="Nail Tip Clipper", unit="个", per_order=1,
         skus=["NTC001"], pats=[r"clipper", r"指甲剪"],
         tiktok_ids=["1732732393091010989", "1732732398994559405"]),
    dict(key="oil_pen", name="美甲精华笔", en="Cuticle Oil Pusher Pen", unit="支", per_order=1,
         skus=["NVP001"], pats=[r"cuticle", r"oil\s*(pusher\s*)?pen", r"pusher\s*pen", r"精华笔"],
         tiktok_ids=["1732889816188096941", "1732889933210948013"]),
    dict(key="glue", name="小米胶", en="Air-Dry Nail Glue", unit="件", per_order=1,
         skus=["NAG001"], pats=[r"air[\s-]*dry", r"nail\s*glue", r"^\s*glue\s*$", r"小米胶"],
         tiktok_ids=["1732890040479486381", "1732890101581910445"]),
    # 12-11：圣诞礼盒（Christmas bundle 订单的包装盒，不单独卖，SKU NGB001）。internal=True：不上 TikTok，
    # 只在 B 链库存表里占一行。库存表按 SKU 编码 NGB001 认；SKU 编码空着时按产品名称「圣诞礼盒」认
    # （名字只在读库存表时认；订单、水单、拣货单里出现的名字不会被当成它）。
    dict(key="xmas_box", name="圣诞礼盒", en="Christmas Gift Box", unit="个", per_order=1, internal=True,
         skus=["NGB001"], pats=[r"圣诞礼盒", r"christmas\s*gift\s*box"], tiktok_ids=[]),
]

BY_KEY = {p["key"]: p for p in CATALOG}
# 订单 / 水单 / 拣货单里认 SKU 用：不含内部耗材（圣诞礼盒 NGB001 只在 B 链库存表里认）
SKU_TO_KEY = {s: p["key"] for p in CATALOG for s in p["skus"] if not p.get("internal")}
_ALL_SKU_TO_KEY = {s: p["key"] for p in CATALOG for s in p["skus"]}
ALL_SKUS = sorted(SKU_TO_KEY)
# 拣货单「B链产品」分区用的显示名
PICKING_NAMES = {s: f"{BY_KEY[k]['name']} {BY_KEY[k]['en']}" for s, k in SKU_TO_KEY.items()}

_SKU_TOKEN = re.compile(r"[A-Z]{2,3}\d{3,4}")
_PATS = [(p["key"], re.compile("|".join(p["pats"]), re.I)) for p in CATALOG if not p.get("internal")]
_ALL_PATS = [(p["key"], re.compile("|".join(p["pats"]), re.I)) for p in CATALOG]
# 「看起来像配件」的宽松判断：认不出具体是哪个时，用来提醒人工看一眼，不用来扣库存
ACCESSORY_RE = re.compile(r"\b(storage|binder|box|pen|glue|kit|clipper|toolkits?|organizer|oil|remover)\b", re.I)


def keys_in_sku(text, include_internal: bool = False) -> List[str]:
    """一段 SKU 文字里出现的全部 B 链商品（组合 SKU 也能拆，如 NPF027NRP001-M → 卸甲笔）。
    include_internal=True 才会认内部耗材的 SKU（圣诞礼盒 NGB001）——只有 B 链库存表读行时用。"""
    out = []
    m = _ALL_SKU_TO_KEY if include_internal else SKU_TO_KEY
    for tok in _SKU_TOKEN.findall(str(text or "").upper()):
        k = m.get(tok)
        if k:
            out.append(k)
    return out


ID_TO_KEY = {i: p["key"] for p in CATALOG for i in p.get("tiktok_ids", [])}


def key_by_id(*ids) -> Optional[str]:
    """按 TikTok Product ID / SKU ID 认。"""
    for i in ids:
        k = ID_TO_KEY.get(str(i or "").strip())
        if k:
            return k
    return None


def key_by_name(text, include_internal: bool = False) -> Optional[str]:
    """按名字认。include_internal=True 才会认内部耗材（圣诞礼盒）——只有 B 链库存表读行时用。"""
    s = str(text or "")
    if not s.strip():
        return None
    for key, pat in (_ALL_PATS if include_internal else _PATS):
        if pat.search(s):
            return key
    return None


def identify(style="", sku_hint="", ids=()) -> Optional[str]:
    """认出是哪个 B 链商品，返回 key；不是 B 链返回 None。先看 SKU，再看 TikTok ID，最后才看名字。"""
    ks = keys_in_sku(sku_hint) or keys_in_sku(style)
    if ks:
        return ks[0]
    return key_by_id(*ids) or key_by_name(style)


def looks_like_accessory(style) -> bool:
    return bool(ACCESSORY_RE.search(str(style or "")))
