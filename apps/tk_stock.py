# NailVesta TikTok 库存列生成器（TikTok-Stock-Updater）
#
# 12-02 更新（中台程序统一优化）：
#   · 页面最上方加「大汇报栏」：需要人工核对的逐条列出（哪个款、为什么、怎么处理），可下载核对清单
#   · 修「从第 4 行开始粘贴」→ 实际是第 6 行：模板第 1-2 行是隐藏行，旧版读的时候跳过了没算行号，
#     所以提示的行号、清单里的 Excel Row 都少了 2。现在行号和 Excel 里看到的一致。
#     （顺带修好：表头被改名时「按仓库 ID 找库存列」的兜底以前读不到隐藏的第 1 行，从来没生效过）
#   · 库存表「当前库存」是空的/写了文字：旧版会当 0 写进 TikTok（变成售罄），
#     现在改为保留 TikTok 原库存，并列入核对（9/29 库存表就有 15 个新款没填数，当天碰巧还没上 TikTok）
#   · 库存表是负数：旧版原样写进 TikTok（-1、-3），现在写 0 并列入核对（10/22、10/25、11/11 都出现过）
#   · 不在库存表属正常的名单加 NMF004（方形 4 套盲盒）
#   · 不带尺码的商品（如 NVP001 推杆笔、NAG001 甲胶）是正常要核库存的商品：库存表里没有时列入核对
#   · 库存表同一个 SKU 写了两行且数不一样、TikTok 上 SKU 写法不对（如 NOX043-S-M）→ 列入核对
#   · 其余计算（单品、bundle 取最小、B链配件/拍卖/盲盒/赠品保留原值）与旧版完全一致
import html

import streamlit as st
import workflow as W
import operations as O

import nv_core as C
import pandas as pd
import re
import tempfile
from xlsx2csv import Xlsx2csv

import bchain_catalog as BC
import bchain_rules
import bundle_rules as BR
import tk_link_check as LC
import nv_lark
from nv_report import Report

_c1 = _c2 = _c3 = st.container()   # 12-06：不分列了
with _c1:
    inventory_file = C.file_input(["核算后库存", "库存表"], "美甲库存（优先用「库存核算」算好的）", key="tks_inv", types=["csv"])
with _c2:
    bchain_file = C.file_input(["B链核算后库存", "B链库存表"], "B 链库存（优先用 B 链页算好的）", key="tks_binv",
                               types=["csv"], optional=True)
with _c3:
    tiktok_file = C.file_input("TikTok 库存模板", "TikTok 批量编辑模板（xlsx）", key="tks_tpl", types=["xlsx"])
for _f, _k in ((inventory_file, "tks_inv"), (bchain_file, "tks_binv")):    # 12-17：算好的库存过时了先拦一下
    W.stale_guard(getattr(_f, "entry", None), _k)
C.hint("生成 <b>Quantity in Pick Up Warehouse</b> 这一列，复制粘回模板。按表头名找列，模板换列也不影响。")
REPORT_SLOT = st.container()

SKU_HEADER = "Seller SKU"
QTY_HEADER = "Quantity in Pick Up Warehouse"
# Pick Up Warehouse 在模板第 1 行的字段名（仓库 ID 固定），表头文字被改名时用它兜底定位
QTY_WAREHOUSE_KEY = "warehouse_quantity/7687925160398046990"

# 本来就不在库存表里的 SKU（库存表只有美甲库存）：未匹配时保留 TikTok 原库存，不提醒。
# 按 "-" 前面的款号比对，不分大小写；以后有新的配件 / 拍卖款，加到这里即可。
EXPECTED_UNMATCHED_SKUS = {
    "NVT001": "B链配件",  # 10 PCs TOOLKITS
    "NOB002": "B链配件",  # Organizer Binder
    "NSB001": "B链配件",  # Nail Art Storage Box
    "NRP001": "B链配件",  # Nail Glue Remover Pen
    "NPK001": "B链配件",  # ProTouch Kit
    "NTC001": "B链配件",  # Nail Tip Clipper
    "NF001": "赠品",  # Buy 4 Get 1 FREE GIVEAWAY
    "NMX002": "盲盒",  # Almond 2-Set Mystery Box
    "NMJ002": "盲盒",  # Stiletto 2-Set Mystery Box
    "NMX004": "盲盒",  # Almond 4-Set Mystery Box
    "NMJ004": "盲盒",  # Stiletto 4-Set Mystery Box
    "NMF004": "盲盒",  # Square 4-Set Mystery Box（12-02 加；注意 NMF002 等是真美甲款，别按前缀忽略）
}
# B 链商品清单只有一份（bchain_catalog.py）：有 B 链库存时按它更新；没传 B 链库存时保留 TikTok 原库存并提醒
for _s in BC.ALL_SKUS:
    EXPECTED_UNMATCHED_SKUS[_s] = "B链配件"
# 以这些前缀开头的 SKU 同样处理（AUCTION / Auction2 / AUCTION3 ...）
EXPECTED_UNMATCHED_PREFIXES = {"AUCTION": "拍卖"}


# 清洗不可见字符（零宽空格等）
def clean_sku(s: str) -> str:
    return (
        str(s)
        .strip()
        .replace('​', '')
        .replace('‌', '')
        .replace('‍', '')
        .replace('﻿', '')
    )


# 单元格转字符串，空单元格（NaN）返回 ""
def cell_str(v) -> str:
    if pd.isna(v):
        return ""
    return str(v).strip()


# 表头比对用：去掉多余空格、不分大小写
def norm_header(v) -> str:
    return " ".join(cell_str(v).split()).casefold()


# 列序号（从 0 开始）转 Excel 列字母：16 -> Q
def col_letter(idx: int) -> str:
    letters = ""
    n = idx + 1
    while n:
        n, r = divmod(n - 1, 26)
        letters = chr(65 + r) + letters
    return letters


# 属于"本来就不在库存表"的 SKU 时返回类别，否则返回 None
def expected_unmatched_category(sku: str):
    base = clean_sku(sku).split("-", 1)[0].strip().upper()
    for prefix, category in EXPECTED_UNMATCHED_PREFIXES.items():
        if base.startswith(prefix):
            return category
    return EXPECTED_UNMATCHED_SKUS.get(base)


# Bundle 拆分
def split_bundle(sku_with_size: str):
    s = clean_sku(sku_with_size)

    if "-" not in s:
        return [s], False

    code, size = s.split("-", 1)
    code = code.strip()
    size = size.strip()

    if len(code) % 6 == 0 and 6 <= len(code) <= 24:
        parts = [code[i:i + 6] for i in range(0, len(code), 6)]
        if all(re.fullmatch(r"[A-Z]{3}\d{3}", p) for p in parts):
            return [f"{p}-{size}" for p in parts], (len(parts) >= 2)

    return [s], False


# 计算库存
def compute_stock_result(sku_with_size: str, stock_map: dict):
    skus, is_bundle = split_bundle(sku_with_size)

    if not is_bundle:
        sku = skus[0]
        if sku in stock_map:
            return {
                "computed_qty": str(int(stock_map[sku])),
                "is_bundle": False,
                "missing_skus": [],
                "matched_skus": [sku],
                "action": "matched_single"
            }
        return {
            "computed_qty": "",
            "is_bundle": False,
            "missing_skus": [sku],
            "matched_skus": [],
            "action": "unmatched_single_keep_original"
        }

    missing = [k for k in skus if k not in stock_map]
    if missing:
        return {
            "computed_qty": "0",
            "is_bundle": True,
            "missing_skus": missing,
            "matched_skus": [k for k in skus if k in stock_map],
            "action": "bundle_missing_set_zero"
        }

    return {
        "computed_qty": str(min(int(stock_map[k]) for k in skus)),
        "is_bundle": True,
        "missing_skus": [],
        "matched_skus": skus,
        "action": "matched_bundle"
    }



NAIL_SKU_RE = re.compile(r"^[A-Z]{3}\d{3}-[SML]$")
BUNDLE_SKU_RE = re.compile(r"^(?:[A-Z]{3}\d{3}){2,4}-[SML]$")


def read_inventory(file):
    """库存表按文字读入，分出：能用的库存 / 空或不是数字 / 同 SKU 多行数不同。"""
    raw = file.getvalue()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            import io
            df = pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False, encoding=enc)
            break
        except Exception:
            df = None
    if df is None:
        raise ValueError("库存文件读不出来，请确认是 Lark 导出的 CSV。")
    df.columns = [str(c).strip() for c in df.columns]
    return df


def main():
    nvr = Report("TK库存上传")

    with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
        tmp.write(tiktok_file.getvalue())
        excel_path = tmp.name
    csv_temp = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
    # 不跳过隐藏行：模板第 1-2 行是隐藏的字段名行，跳过会让行号少 2
    Xlsx2csv(excel_path, outputencoding="utf-8", skip_hidden_rows=False).convert(csv_temp.name)
    df_tiktok = pd.read_csv(csv_temp.name, header=None, dtype=str, keep_default_na=False, low_memory=False)

    sku_col = qty_col = product_name_col = header_row_index = pid_col = var_col = None
    qty_located_by_key = False
    head = df_tiktok.iloc[:min(20, len(df_tiktok))]

    for i in range(len(head)):
        row = head.iloc[i].map(norm_header)
        if norm_header(SKU_HEADER) in row.values:
            sku_col = row[row == norm_header(SKU_HEADER)].index[0]
            header_row_index = i
            qty_matches = row[row == norm_header(QTY_HEADER)].index
            if len(qty_matches) > 0:
                qty_col = qty_matches[0]
            for idx, val in row.items():
                if val in ["product name", "product name*", "product title", "product"]:
                    product_name_col = idx
                    break
            for idx, val in row.items():          # 链接核对要用的两列
                if val == "product id" and pid_col is None:
                    pid_col = idx
                elif val in ("variation option", "variation value", "variation") and var_col is None:
                    var_col = idx
            break

    if sku_col is not None and qty_col is None:
        for i in range(len(head)):
            row = head.iloc[i].map(norm_header)
            key_matches = row[row == norm_header(QTY_WAREHOUSE_KEY)].index
            if len(key_matches) > 0:
                qty_col = key_matches[0]
                qty_located_by_key = True
                break

    if sku_col is None:
        nvr.stop(f"「TikTok 批量编辑模板」这一格的文件里找不到 `{SKU_HEADER}` 表头",
                 "看起来不是 TikTok 批量编辑模板（或者和库存表传反了）。",
                 fix="TikTok 后台 → 商品 → 批量编辑 → 下载「全部信息」模板，上传到「TikTok 批量编辑模板」那一格。")
        return nvr, None
    if qty_col is None:
        header_row = df_tiktok.iloc[header_row_index]
        qty_like = [f"{col_letter(idx)} 列：{cell_str(val)}" for idx, val in header_row.items()
                    if norm_header(val).startswith("quantity in")]
        nvr.stop(f"模板里找不到 `{QTY_HEADER}` 这一列",
                 "本次模板里的库存列有：" + ("；".join(qty_like) if qty_like else "（没有任何 Quantity in ... 列）"),
                 fix="确认下载的是「全部信息」模板；如果 TikTok 改了仓库名，把截图发给管程序的人。")
        return nvr, None

    qty_header_text = cell_str(df_tiktok.iat[header_row_index, qty_col])

    # ── 库存表 ──
    inv = read_inventory(inventory_file)
    if "SKU编码" not in inv.columns or "当前库存" not in inv.columns:
        nvr.stop("库存文件里没有 `SKU编码` 和 `当前库存` 两列",
                 "可能传错了文件（比如传成了图册或 TikTok 导出）。",
                 fix="从 Lark 产品库存表导出 CSV，上传到「美甲库存」那一格（或者先做「库存核算」，这里会自动带上）。")
        return nvr, None

    inv["SKU"] = inv["SKU编码"].astype(str).apply(clean_sku).str.upper()
    inv["库存表第几行"] = range(2, len(inv) + 2)
    inv["款名"] = inv["产品名称"].replace("", pd.NA).ffill().fillna("") if "产品名称" in inv.columns else ""
    inv["写的"] = inv["当前库存"].astype(str).str.strip()
    inv["数"] = pd.to_numeric(inv["写的"].str.replace(",", "", regex=False), errors="coerce")
    inv = inv[inv["SKU"].ne("") & inv["SKU"].ne("NAN")]

    bad_stock = inv[inv["数"].isna()]
    good = inv[inv["数"].notna()]
    # 同 SKU 多行：沿用旧版「后面那行为准」，但数不一样时列出来
    nun = good.groupby("SKU")["数"].nunique()
    conflict = sorted(nun[nun > 1].index)
    stock_map = dict(zip(good["SKU"], good["数"]))
    bad_set = set(bad_stock["SKU"]) - set(stock_map)

    # ── B 链库存：并进同一张对照表（工具包 = 库存个数 ÷ 10，向下取整；几个 SKU 共用库存的都填同一个数）──
    b_detail, b_bad, b_skus = [], [], set()
    if bchain_file is not None:
        _bdf = nv_lark.csv_to_df(bchain_file.getvalue())
        if _bdf is None or not bchain_rules.is_bchain_table(_bdf):
            nvr.check("B 链库存这份文件不是 B 链库存表 → B 链商品这次没更新",
                      fix="Lark「B 链产品库存」→ B链当前库存 → 导出 CSV 再传，或先去「B 链库存扣减」页算一遍。")
        else:
            _bmap, b_detail, b_bad = bchain_rules.tk_stock_map(_bdf)
            b_skus = set(_bmap)
            for _k, _v in _bmap.items():
                stock_map.setdefault(_k, _v)

    start_row = header_row_index + 1
    while start_row < len(df_tiktok):
        val = cell_str(df_tiktok.iat[start_row, qty_col])
        if val.replace(".", "", 1).isdigit() or val == "":
            break
        start_row += 1

    result_list = []
    rows_bchain, rows_bchain_kept = [], []
    rows_bundle, rows_bundle_unknown = [], []
    rows_kept, rows_ignored, rows_bundle_missing, rows_blank_stock, rows_neg, rows_badfmt = [], [], [], [], [], []
    changes = []
    n_sku_rows = 0

    for i in range(start_row, len(df_tiktok)):
        raw_sku = clean_sku(df_tiktok.iat[i, sku_col])
        original_qty = cell_str(df_tiktok.iat[i, qty_col])
        if raw_sku == "" or raw_sku.lower() == "nan":
            result_list.append(original_qty)
            continue
        n_sku_rows += 1
        product_name = cell_str(df_tiktok.iat[i, product_name_col]) if product_name_col is not None else ""
        base = {"Excel 行": i + 1, "商品": product_name[:60], "Seller SKU": raw_sku}

        # 12-16 Bundle 链接（Xmas / Cute / Classic / CHRISTMAS GIFT BOX）：卖家 SKU 不在库存表里，
        # 按对照表把每个组件（含固定赠品）的库存 ÷ 每套用量，取最少的那个写进 TikTok。其它 SKU 的算法一点没动。
        _binfo = BR.lookup(raw_sku)
        if _binfo is not None:
            _bq0, _per, _miss = BR.sellable_from_stock(_binfo, stock_map)
            if _miss:                      # 有组件查不到库存：不猜，保留 TikTok 原库存
                result_list.append(original_qty)
                rows_bundle_unknown.append({**base, "缺库存的组件": "、".join(_miss), "保留原库存": original_qty})
                continue
            _bq = str(_bq0)
            result_list.append(_bq)
            changes.append({**base, "TikTok 原来": original_qty, "改成": _bq})
            _low = min(_per, key=lambda x: x[4])
            rows_bundle.append({**base, "TikTok 原来": original_qty, "写进 TikTok": _bq,
                                "卡住的组件": f"{_low[0]}（{_low[1]}）库存 {_low[2]}" + (f" ÷ {_low[3]}" if _low[3] > 1 else ""),
                                "组件数": len(_per)})
            continue

        result = compute_stock_result(raw_sku.upper(), stock_map)
        computed = result["computed_qty"]
        if computed != "" and int(computed) < 0:
            rows_neg.append({**base, "库存表里是": computed, "写进 TikTok": "0"})
            computed = "0"
        final_qty = computed if computed != "" else original_qty
        result_list.append(final_qty)
        if computed != "":
            changes.append({**base, "TikTok 原来": original_qty, "改成": final_qty})
            if raw_sku.upper() in b_skus:
                rows_bchain.append({**base, "TikTok 原来": original_qty, "改成": final_qty})

        if result["action"] == "unmatched_single_keep_original":
            sku_u = raw_sku.upper()
            category = expected_unmatched_category(raw_sku)
            if category == "B链配件":
                rows_bchain_kept.append({**base, "保留原库存": original_qty})
            elif category:
                rows_ignored.append({**base, "类别": category, "保留原库存": original_qty})
            elif sku_u in bad_set:
                rows_blank_stock.append({**base, "库存表里写的": bad_stock.loc[bad_stock["SKU"].eq(sku_u), "写的"].iloc[0] or "（空）",
                                         "保留原库存": original_qty})
            elif not (NAIL_SKU_RE.match(sku_u) or BUNDLE_SKU_RE.match(sku_u)):
                rows_badfmt.append({**base, "保留原库存": original_qty})
            else:
                rows_kept.append({**base, "保留原库存": original_qty})
        elif result["action"] == "bundle_missing_set_zero":
            rows_bundle_missing.append({**base, "缺的组件": ", ".join(result["missing_skus"]),
                                        "原来": original_qty, "改成": final_qty})

    n_filled = len(changes)
    paste_from = start_row + 1
    paste_to = start_row + len(result_list)

    # ── 汇报栏 ──
    if n_sku_rows and n_filled == 0:
        nvr.stop("一个 SKU 都没对上，生成的这一列全是 TikTok 原数",
                 "常见原因：库存表传错了（不是当天的产品库存表）。", fix="重新从 Lark 导出产品库存表再上传。")
    else:
        nvr.done(f"已生成库存列：{len(result_list)} 行，其中 {n_filled} 行按库存表更新",
                 f"粘贴到 **{col_letter(qty_col)} 列（{qty_header_text}）第 {paste_from} 行 ~ 第 {paste_to} 行**。")

    if qty_located_by_key:
        nvr.check(f"模板里没有叫 `{QTY_HEADER}` 的表头，这一列是按仓库 ID 找到的（{col_letter(qty_col)} 列）",
                  "TikTok 可能改了表头文字。", fix=f"粘贴前看一眼 {col_letter(qty_col)} 列确实是 Pick Up Warehouse 那一列。")

    if rows_blank_stock:
        det = pd.DataFrame(rows_blank_stock)
        nvr.check(f"{det['Seller SKU'].nunique()} 个 SKU 库存表里「当前库存」是空的/不是数字 → 保留了 TikTok 原库存",
                  f"例如 {det.iloc[0]['Seller SKU']} 库存表写的是「{det.iloc[0]['库存表里写的']}」。"
                  "（旧版会当 0 写进去，网站显示售罄）",
                  detail=det, fix="去 Lark 库存表补上数字；补完重新跑，或在 TikTok 后台手动改这几个。")

    if rows_neg:
        det = pd.DataFrame(rows_neg)
        nvr.check(f"{det['Seller SKU'].nunique()} 个 SKU 库存表里是负数 → 已写成 0",
                  "库存不可能是负数，一般是扣多了。旧版会把负数原样写进 TikTok。", detail=det,
                  fix="去 Lark 库存表查清楚这几个款到底还有几件，改对后下次就正常了。")

    if conflict:
        det = good[good["SKU"].isin(conflict)][["库存表第几行", "款名", "SKU", "写的"]].rename(columns={"写的": "当前库存"})
        nvr.check(f"库存表里 {len(conflict)} 个 SKU 写了好几行、数还不一样 → 用的是最后一行",
                  f"例如 {conflict[0]}。", detail=det, fix="去 Lark 库存表删掉多余那行，确认哪个数是对的。")

    if rows_kept:
        det = pd.DataFrame(rows_kept)
        n = det["Seller SKU"].nunique()
        nvr.check(f"{n} 个指甲 SKU 库存表里没有 → 保留了 TikTok 原库存",
                  f"例如 {det.iloc[0]['商品'][:30]}（{det.iloc[0]['Seller SKU']}）。"
                  "一般是新款还没加进库存表，或者已经从库存表删掉的下架款。",
                  detail=det, fix="新款 → 让库存表补上这个 SKU；下架款 → TikTok 后台下架或改 0。")

    acc = [r for r in rows_badfmt if re.fullmatch(r"[A-Z]{3}\d{3}", r["Seller SKU"].upper())]
    rows_badfmt = [r for r in rows_badfmt if r not in acc]
    if acc:
        det = pd.DataFrame(acc)
        nvr.check(f"{det['Seller SKU'].nunique()} 个不带尺码的商品库存表里没有 → 保留了 TikTok 原库存",
                  f"例如 {det.iloc[0]['商品'][:40]}（{det.iloc[0]['Seller SKU']}）。这些是要核库存的正常商品，"
                  "TikTok 现在显示的数没有按库存表更新。",
                  detail=det, fix="让库存表补上这些 SKU（写清当前库存）；补上之前，在 TikTok 后台手动核对它们的库存。")
    if rows_badfmt:
        det = pd.DataFrame(rows_badfmt)
        nvr.check(f"{det['Seller SKU'].nunique()} 个 TikTok 上的 SKU 写法不对 → 对不上，保留了原库存",
                  f"例如 {det.iloc[0]['Seller SKU']}（正常应该是 3 个字母 + 3 位数字 + -S/-M/-L）。",
                  detail=det, fix="去 TikTok 后台把这个商品的 Seller SKU 改成正确写法。")

    if rows_bundle_missing:
        det = pd.DataFrame(rows_bundle_missing)
        nvr.check(f"{det['Seller SKU'].nunique()} 个 Bundle 有组件在库存表里找不到 → Bundle 库存写成了 0",
                  f"例如 {det.iloc[0]['Seller SKU']} 缺 {det.iloc[0]['缺的组件']}。", detail=det,
                  fix="让库存表补上缺的组件款；补完重新跑。")

    if rows_bundle_unknown:
        det = pd.DataFrame(rows_bundle_unknown)
        nvr.check(f"{det['Seller SKU'].nunique()} 个 Bundle 链接有组件查不到库存 → 没更新，保留了 TikTok 原库存",
                  f"例如 {det.iloc[0]['Seller SKU']} 缺 {det.iloc[0]['缺库存的组件']}。", detail=det,
                  fix="让库存表补上缺的组件（B 链组件要先在 B 链库存页算好或传 B 链库存表）；补完重新跑。")
    if rows_bundle:
        det = pd.DataFrame(rows_bundle)
        nvr.info(f"Bundle 链接 {len(det)} 行按组件库存更新（Xmas / Cute / Classic / 圣诞礼盒）",
                 "每个 Bundle 的可售数 = 各组件（含固定赠品）库存 ÷ 每套用量，取最少的那个；这几行不需要改 TikTok 上的 SKU。",
                 detail=det)

    if rows_bchain:
        nvr.done(f"B 链商品 {len(rows_bchain)} 行按 B 链库存更新", "（工具包 = 库存个数 ÷ 10）")
        nvr.info(f"B 链商品 {len(rows_bchain)} 行按 B 链库存更新（用的是「{bchain_file.name}」）",
                 "工具包 1 单发 10 个，所以 TikTok 可售数量 = 库存个数 ÷ 10（向下取整）。",
                 detail=pd.DataFrame(b_detail))
    if rows_bchain_kept:
        det = pd.DataFrame(rows_bchain_kept)
        why = ("没有放 B 链库存" if bchain_file is None else
               ("B 链库存表里「当前库存」不是数字：" + "、".join(b_bad) if b_bad else "B 链库存表里没有这个商品"))
        nvr.check(f"{det['Seller SKU'].nunique()} 个 B 链商品没更新 → 保留了 TikTok 原库存", why + "。",
                  detail=det, fix="先去「B 链库存扣减」页算一遍（结果会自动带过来），或在上面第二个框传 B 链库存表。")

    if rows_ignored:
        nvr.info(f"{len(rows_ignored)} 行是拍卖 / 盲盒 / 赠品，本来就不在库存表里，保留 TikTok 原库存",
                 detail=pd.DataFrame(rows_ignored))

    # ── 链接核对：库存表的款名 + SKU 对 TikTok 后台每个链接、每个 SKU（只报告，不改库存数字）──
    link_df = None
    if product_name_col is None or var_col is None or "产品名称" not in inv.columns:
        nvr.check("这次没法核对链接名字",
                  "模板里找不到 Product name / Variation Option 列，或者库存表没有「产品名称」列。",
                  fix="确认 TikTok 下载的是「全部信息」模板、库存表是从 Lark 产品库存表直接导出的。")
    else:
        tk_rows = [{"row": i + 1,
                    "pid": cell_str(df_tiktok.iat[i, pid_col]) if pid_col is not None else cell_str(df_tiktok.iat[i, product_name_col]),
                    "title": cell_str(df_tiktok.iat[i, product_name_col]),
                    "variation": cell_str(df_tiktok.iat[i, var_col]),
                    "sku": str(df_tiktok.iat[i, sku_col])}
                   for i in range(start_row, len(df_tiktok)) if cell_str(df_tiktok.iat[i, sku_col])]
        inv_names = {s.rsplit("-", 1)[0]: n.strip() for s, n in zip(inv["SKU"], inv["款名"]) if str(n).strip()}
        lc = LC.check_links(tk_rows, inv_names, {s: q for s, q in zip(inv["SKU"], inv["数"])},
                            skip_bases=list(EXPECTED_UNMATCHED_SKUS))
        link_df = pd.DataFrame(lc["findings"], columns=LC.COLS)
        ls = lc["stats"]
        _show = [c for c in LC.COLS if c != "问题"]
        _fix = {
            "SKU 可能填错了（名字是库存表里另一款）": "去 TikTok 后台打开这个链接，把这一项的 Seller SKU 改成对的；改之前这一项卖出去扣的是另一款的库存。",
            "尺码和 SKU 对不上": "去 TikTok 后台把这一项的 Seller SKU 尾巴改成和尺码一样。",
            "单链标题和款名对不上": "去 TikTok 后台改这个链接的标题；如果是库存表的名字写错了，改 Lark 库存表。",
            "款名和库存表对不上": "确认这个链接到底卖的是哪一款：SKU 填错了就改 SKU；是故意共用库存的，告诉管程序的人以后不再提醒。",
            "同一个链接里 Seller SKU 重复": "去 TikTok 后台看这两个选项，把填错的那个 SKU 改掉。",
            "款名拼写和库存表不一样": "看哪边拼错了：后台错 → 改后台这一项的名字；库存表错 → 改 Lark 库存表。",
            "同一个 SKU 在不同链接里名字不一样": "先把这款补进 Lark 库存表，再把后台名字统一。",
            "一款里缺尺码": "故意下掉的不用管；不是的话去后台把缺的码补上。",
            "Seller SKU 里有看不见的字符或空格": "去 TikTok 后台把这个 Seller SKU 删掉、重新手打一遍（不要复制粘贴）。",
        }
        # 清单里显示成哪种气泡：会扣错库存 / 顾客看到错名字的 → 一定要改；不影响卖货的 → 不急；其它 → 先确认
        _lvl = {"SKU 可能填错了（名字是库存表里另一款）": "bad", "尺码和 SKU 对不上": "bad", "单链标题和款名对不上": "bad",
                "同一个链接里 Seller SKU 重复": "bad", "Seller SKU 里有看不见的字符或空格": "idle", "一款里缺尺码": "idle"}
        for prob, g in link_df.groupby("问题", sort=False):
            n_link = g["Product ID"].nunique()
            eg = g.iloc[0]
            nvr.check(f"链接核对：{prob}（{len(g)} 处，涉及 {n_link} 个链接）",
                      f"例如「{eg['链接']}」{eg['款 / SKU']}：后台写的是「{eg['后台写的']}」，库存表里是「{eg['库存表里是']}」。{eg['说明']}。",
                      detail=g[_show].reset_index(drop=True), fix=_fix.get(prob, ""), level=_lvl.get(prob, "warn"))
        if link_df.empty:
            nvr.done("链接核对通过", f"{ls['links']} 个链接、{ls['styles_checked']} 处款名、{ls['single_checked']} 个单链标题都和库存表一致")
        else:
            nvr.info(f"链接核对范围：{ls['links']} 个链接（单链 {ls['single']} 个、总链 {ls['multi']} 个），"
                     f"核对了 {ls['styles_checked']} 处款名、{ls['single_checked']} 个单链标题",
                     "名字不分大小写，不看空格、标点和重音符号。配件 / 盲盒 / 赠品 / 拍卖不在美甲库存表里，不核对名字。")
        _no = pd.DataFrame(lc["not_on_tiktok"], columns=["SKU", "款名", "库存表当前库存"])
        _has = _no[pd.to_numeric(_no["库存表当前库存"], errors="coerce").fillna(0) > 0]
        if len(_has):
            nvr.check(f"{len(_has)} 个 SKU 库存表里有库存，但 TikTok 后台任何链接里都没有",
                      f"例如 {_has.iloc[0]['款名']}（{_has.iloc[0]['SKU']}）库存 {int(_has.iloc[0]['库存表当前库存'])}。这些货在 TikTok 上卖不出去。",
                      detail=_has.reset_index(drop=True),
                      fix="还要卖 → 去 TikTok 后台把它加回链接（或检查是不是 Seller SKU 填成了别的）；不卖了 → 不用管。")
        _zero = _no.drop(_has.index)
        if len(_zero):
            nvr.info(f"{len(_zero)} 个 SKU 库存表里有、TikTok 后台没有，但库存是 0 或空", detail=_zero.reset_index(drop=True))

    stats = {"rows": len(result_list), "filled": n_filled, "diff": 0, "zero": 0, "same": 0,
             "link_df": link_df, "link_bad": 0 if link_df is None else int(link_df["Product ID"].nunique())}
    if changes:
        ch = pd.DataFrame(changes)
        o = pd.to_numeric(ch["TikTok 原来"], errors="coerce")
        n_ = pd.to_numeric(ch["改成"], errors="coerce")
        ch["变化"] = n_ - o
        was_blank = o.isna()
        diff = ch[~was_blank & (ch["变化"] != 0)]
        to_zero = ch[(n_ == 0) & (o > 0)]
        stats.update(diff=len(diff), zero=int(to_zero["Seller SKU"].nunique()),
                     same=int((~was_blank).sum()) - len(diff))
        # 变化明细不再放进「不用管」，改在页面下方用两个标签页显示（库存有变化 / 会变成 0）
        stats["diff_df"] = diff.assign(_a=diff["变化"].abs()).sort_values("_a", ascending=False).drop(columns="_a")
        stats["zero_df"] = to_zero

    return nvr, {
        "text": "\n".join(result_list),
        "col": col_letter(qty_col), "header": qty_header_text,
        "from": paste_from, "to": paste_to,
        "stats": stats,
        "xlsx": fill_template(tiktok_file.getvalue(), result_list, paste_from, qty_col, df_tiktok),
        "export": pd.DataFrame({
            "SKU": df_tiktok.iloc[start_row:, sku_col].astype(str).apply(clean_sku).values,
            "Updated Quantity": result_list,
        }),
    }


@st.cache_data(show_spinner="正在生成已填好的模板…", max_entries=4)
def fill_template(raw: bytes, values, first_row: int, qty_col: int, df_orig: pd.DataFrame):
    """把算好的库存直接写进 TikTok 模板，返回 xlsx 字节；失败或核对不通过返回 None。

    TikTok 模板的样式表不规范，openpyxl 打不开，所以直接改 xlsx 里第一张表的 XML：
    只改库存列里「数字有变化」的格子，其它内容（隐藏行、格式、下拉框）原封不动。
    写完再用 xlsx2csv 读一遍：库存列必须等于算好的结果、其它所有格子必须和原模板一模一样，否则不提供下载。
    """
    import io
    import posixpath
    import zipfile

    try:
        zin = zipfile.ZipFile(io.BytesIO(raw))
        wb_xml = zin.read("xl/workbook.xml").decode("utf-8")
        rels = zin.read("xl/_rels/workbook.xml.rels").decode("utf-8")
        rid = re.search(r'<sheet\b[^>]*\br:id="([^"]+)"', wb_xml).group(1)
        target = re.search(r'<Relationship\b[^>]*Id="%s"[^>]*Target="([^"]+)"' % re.escape(rid), rels) or \
            re.search(r'<Relationship\b[^>]*Target="([^"]+)"[^>]*Id="%s"' % re.escape(rid), rels)
        tgt = target.group(1)
        sheet_path = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join("xl", tgt))
        xml = zin.read(sheet_path).decode("utf-8")

        col = col_letter(qty_col)
        want = {}
        for k, v in enumerate(values):
            r = first_row + k
            old = cell_str(df_orig.iat[r - 1, qty_col]) if r - 1 < len(df_orig) else ""
            if v != "" and v != old and re.fullmatch(r"-?\d+", str(v)):
                want[r] = str(int(v))
        if not want:
            return raw

        def col_num(letters):
            n = 0
            for ch in letters:
                n = n * 26 + ord(ch) - 64
            return n

        qn = col_num(col)
        done = set()

        def fix_row(m):
            rnum = int(m.group(1))
            if rnum not in want:
                return m.group(0)
            head, body = m.group(2), m.group(3)
            v = want[rnum]
            ref = f"{col}{rnum}"
            cm = re.search(r'<c r="%s"(?P<a>[^>]*?)(?:/>|>.*?</c>)' % ref, body, re.S)
            if cm:
                attrs = re.sub(r'\s+t="[^"]*"', "", cm.group("a")).rstrip("/")
                body = body[:cm.start()] + f'<c r="{ref}"{attrs}><v>{v}</v></c>' + body[cm.end():]
            else:
                new = f'<c r="{ref}"><v>{v}</v></c>'
                pos = len(body)
                for c2 in re.finditer(r'<c r="([A-Z]+)\d+"', body):
                    if col_num(c2.group(1)) > qn:
                        pos = c2.start()
                        break
                body = body[:pos] + new + body[pos:]
            done.add(rnum)
            return f'<row r="{rnum}"{head}>{body}</row>'

        xml2 = re.sub(r'<row r="(\d+)"([^>]*?)>(.*?)</row>', fix_row, xml, flags=re.S)
        if done != set(want):
            return None

        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = xml2.encode("utf-8") if info.filename == sheet_path else zin.read(info.filename)
                zout.writestr(info, data)
        new_raw = out.getvalue()

        # ── 写完读回来核对 ──
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f1:
            f1.write(new_raw)
        f2 = tempfile.NamedTemporaryFile(suffix=".csv", delete=False).name
        Xlsx2csv(f1.name, outputencoding="utf-8", skip_hidden_rows=False).convert(f2)
        chk = pd.read_csv(f2, header=None, dtype=str, keep_default_na=False, low_memory=False)
        if chk.shape != df_orig.shape:
            return None
        exp = df_orig.copy()
        for r, v in want.items():
            exp.iat[r - 1, qty_col] = v
        if not exp.equals(chk):
            return None
        return new_raw
    except Exception:  # noqa: BLE001
        return None


if tiktok_file and inventory_file:
    O.check_source([inventory_file,bchain_file])
if tiktok_file and inventory_file and C.run_button("生成 TikTok 库存模板"):
    try:
        nvr, out = main()
        if out and not nvr.blocked:W.save_result('TikTok_预期库存.csv',out['export'].to_csv(index=False).encode('utf-8-sig'))
    except Exception as e:
        nvr = Report("TK库存上传")
        nvr.stop("程序出错了", f"{type(e).__name__}: {e}", fix="把这句话截图发给管程序的人。")
        out = None

    with REPORT_SLOT:
        if out is not None and not nvr.blocked:
            nvr.verdict = "算好了，可以上传到 TikTok"
            with nvr.card():
                s = out["stats"]
                C.kpis([(f"{s['rows']:,}", "模板里的行"),
                        (f"{s['filled']:,}", "按库存表更新"),
                        (f"{s['diff']:,}", "这次库存有变化", "warn" if s["diff"] else ""),
                        (f"{s['zero']:,}", "个 SKU 会变成 0（售罄）", "bad" if s["zero"] else ""),
                        (f"{s['link_bad']}", "个链接名字 / SKU 有问题", "bad" if s["link_bad"] else "ok"),
                        (f"{len(nvr.checks)}", "项要人工核对", "warn" if nvr.checks else "ok")])

                # ── 主操作：把结果放回 TikTok 模板 ──
                C.action_card("把库存放回 TikTok 模板",
                              f"推荐 <b>直接下载已填好的模板</b>，上传到 TikTok 批量编辑即可。"
                              f"<br>或者复制库存列，粘到模板 <code>{out['col']}{out['from']}</code> 格子"
                              f"（{out['col']} 列 {html.escape(out['header'])}，第 {out['from']} ~ {out['to']} 行）。")
                b1, b2, b3 = st.columns([1.3, 1.2, 1], vertical_alignment="center")
                with b1:
                    if out["xlsx"]:
                        W.download(st, "下载已填好的 TikTok 模板", out["xlsx"], type="primary", width="stretch", on_click="ignore",
                                           file_name=f"TikTok_库存已填_{C.now_la():%m%d_%H%M}.xlsx",
                                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                    else:
                        st.button("已填好的模板（这份模板生成不了，请用复制）", disabled=True, width="stretch")
                with b2:
                    C.copy_button(out["text"], f"复制库存列（{s['rows']:,} 行）")
                with b3:
                    W.download(st, "库存列 CSV", out["export"].to_csv(index=False).encode("utf-8-sig"),
                                       file_name=f"TikTok库存列_{C.now_la():%m%d_%H%M}.csv", mime="text/csv", width="stretch", on_click="ignore")
                with st.expander(f"查看这一列（{s['rows']:,} 行，复制不了时用右上角图标手动复制）"):
                    st.code(out["text"], language="text", height=280)
                st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)

        nvr.render()

        if out is not None and out["stats"].get("diff_df") is not None:
            s = out["stats"]
            _ldf = s.get("link_df")
            _n_l = 0 if _ldf is None else len(_ldf)
            t0, t1, t2 = st.tabs([f"链接核对（{_n_l} 处）", f"库存有变化（{s['diff']}）", f"会变成 0 的（{len(s['zero_df'])} 行）"])
            with t0:
                if _ldf is None:
                    st.caption("这次没有做链接核对（原因见上面汇报栏）。")
                elif _ldf.empty:
                    st.success("库存表里的款名、SKU 和 TikTok 后台所有链接都对得上。")
                else:
                    st.caption("「Excel 行」是 TikTok 模板里的行号；在后台搜 Product ID 可以直接找到这个链接。")
                    st.dataframe(_ldf, hide_index=True, width="stretch", height=min(420, 36 * (len(_ldf) + 1) + 4))
                    W.download(st, "下载链接核对清单（发给改后台的同事）", _ldf.to_csv(index=False).encode("utf-8-sig"),
                                       file_name=f"TikTok链接核对_{C.now_la():%m%d}.csv", mime="text/csv", on_click="ignore")
            with t1:
                O.changes(s["diff_df"])
            with t2:
                st.dataframe(s["zero_df"], hide_index=True, width="stretch", height=320)
else:
    st.info("请准备：1. 美甲库存（「库存核算」算好后会自动带过来）　2. B 链库存（B 链库存扣减页算好后自动带过来）　3. TikTok 批量编辑模板（xlsx）。")
