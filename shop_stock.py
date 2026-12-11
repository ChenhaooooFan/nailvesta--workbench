# NailVesta 独立站库存上传（Shopify Inventory CSV Tool）
#
# 12-02 更新（中台程序统一优化）：
#   · 页面最上方加「大汇报栏」：需要人工核对的逐条列出（哪个款、为什么没更新、怎么处理），可下载核对清单
#   · 以前只在英文异常报告里出现的情况全部翻译成核对项：
#       Shopify 同一个 SKU 多行（分清「同款上架两次」和「两个不同款共用 SKU」）、库存格为空/不是数字、
#       库存表同一 SKU 数不一样、负数、网站还有货但库存表里没有（会超卖）、两边 SKU 写法不一样（NOJ32 vs NOJ032）
#   · 两个文件传反了、右边不是 Shopify 导出 → 直接拦下
#   · 点下载按钮后结果不再消失
#   · 生成逻辑与旧版完全一致 → 导入文件逐行相同
import io
import re
from datetime import datetime
from typing import Dict, List, Tuple

import pandas as pd
import html

import streamlit as st

import nv_core as C

from nv_report import Report



def read_csv_auto(uploaded_file) -> pd.DataFrame:
    """Read CSV with common encodings and keep values as strings."""
    raw = uploaded_file.getvalue()
    encodings = ["utf-8-sig", "utf-8", "gb18030", "latin1"]
    last_error = None

    for encoding in encodings:
        try:
            df = pd.read_csv(
                io.BytesIO(raw),
                encoding=encoding,
                dtype=str,
                keep_default_na=False,
            )
            df.columns = [str(c).strip() for c in df.columns]
            return df
        except Exception as exc:
            last_error = exc

    raise ValueError(f"CSV 读取失败，请检查文件编码或格式。错误：{last_error}")


def excel_col_name(index_zero_based: int) -> str:
    """Convert 0-based index to Excel column letter: 0 -> A, 8 -> I."""
    n = index_zero_based + 1
    letters = ""
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def labeled_columns(df: pd.DataFrame) -> List[str]:
    return [f"{excel_col_name(i)} - {col}" for i, col in enumerate(df.columns)]


def label_to_column(label: str) -> str:
    return label.split(" - ", 1)[1]


def find_default_label(df: pd.DataFrame, preferred_names: List[str], preferred_letter: str = "") -> int:
    labels = labeled_columns(df)
    columns = list(df.columns)

    for name in preferred_names:
        if name in columns:
            return columns.index(name)

    if preferred_letter:
        preferred_letter = preferred_letter.upper().strip()
        for i, _ in enumerate(columns):
            if excel_col_name(i) == preferred_letter:
                return i

    lower_cols = [c.lower() for c in columns]
    for keyword in preferred_names:
        keyword = keyword.lower()
        for i, col in enumerate(lower_cols):
            if keyword and keyword in col:
                return i

    return 0


def clean_sku(series: pd.Series) -> pd.Series:
    return (
        series.astype(str)
        .str.strip()
        .str.upper()
        .str.replace("\u3000", "", regex=False)
    )


def parse_stock(series: pd.Series) -> pd.Series:
    """Parse stock values into nullable Int64. Invalid values become <NA>."""
    cleaned = (
        series.astype(str)
        .str.strip()
        .str.replace(",", "", regex=False)
        .str.replace(" ", "", regex=False)
    )
    numeric = pd.to_numeric(cleaned, errors="coerce")
    is_integer_or_na = numeric.isna() | (numeric % 1 == 0)
    numeric = numeric.where(is_integer_or_na)
    return numeric.astype("Int64")


def add_exception(records: List[Dict], issue_type: str, sku: str, detail: str, **kwargs) -> None:
    row = {
        "Issue Type": issue_type,
        "SKU": sku,
        "Detail": detail,
    }
    row.update(kwargs)
    records.append(row)


def build_inventory_file(
    real_inventory_df: pd.DataFrame,
    shopify_df: pd.DataFrame,
    real_sku_col: str,
    real_stock_col: str,
    shopify_sku_col: str,
    target_location: str,
    location_col: str,
    target_update_cols: List[str],
    allow_duplicate_shopify_sku: bool,
    output_only_updated_rows: bool,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict]:
    exceptions: List[Dict] = []
    real = real_inventory_df.copy()
    shopify = shopify_df.copy()

    real["__SKU_CLEAN__"] = clean_sku(real[real_sku_col])
    real["__STOCK_PARSED__"] = parse_stock(real[real_stock_col])
    shopify["__SKU_CLEAN__"] = clean_sku(shopify[shopify_sku_col])
    shopify["__LOCATION_CLEAN__"] = shopify[location_col].astype(str).str.strip()

    # Validate real inventory file.
    for _, row in real[real["__SKU_CLEAN__"].eq("")].iterrows():
        add_exception(
            exceptions,
            "Real inventory blank SKU",
            "",
            "真实库存文件这一行 SKU 为空，无法匹配。",
            StockValue=row.get(real_stock_col, ""),
        )

    bad_stock = real[real["__SKU_CLEAN__"].ne("") & real["__STOCK_PARSED__"].isna()]
    for _, row in bad_stock.iterrows():
        add_exception(
            exceptions,
            "Real inventory invalid stock",
            row["__SKU_CLEAN__"],
            "真实库存不是有效整数，已跳过。",
            StockValue=row.get(real_stock_col, ""),
        )

    real_valid = real[real["__SKU_CLEAN__"].ne("") & real["__STOCK_PARSED__"].notna()].copy()

    # If same SKU appears multiple times with different stock values, skip it.
    stock_count = (
        real_valid.groupby("__SKU_CLEAN__")["__STOCK_PARSED__"]
        .nunique()
        .reset_index(name="unique_stock_count")
    )
    conflict_skus = set(stock_count.loc[stock_count["unique_stock_count"] > 1, "__SKU_CLEAN__"])
    for sku in sorted(conflict_skus):
        rows = real_valid[real_valid["__SKU_CLEAN__"].eq(sku)]
        stocks = sorted(str(x) for x in rows["__STOCK_PARSED__"].dropna().unique())
        add_exception(
            exceptions,
            "Real inventory duplicate SKU conflict",
            sku,
            "真实库存文件中同一个 SKU 出现多次且库存不一致，已跳过。",
            StockValues="; ".join(stocks),
            Rows=len(rows),
        )

    real_valid = real_valid[~real_valid["__SKU_CLEAN__"].isin(conflict_skus)]
    real_map = (
        real_valid.drop_duplicates("__SKU_CLEAN__", keep="first")
        .set_index("__SKU_CLEAN__")["__STOCK_PARSED__"]
        .to_dict()
    )

    # Target Shopify location.
    target_mask = shopify["__LOCATION_CLEAN__"].eq(target_location)
    shopify_target = shopify[target_mask].copy()

    shopify_blank_sku = shopify_target[shopify_target["__SKU_CLEAN__"].eq("")]
    for _, row in shopify_blank_sku.iterrows():
        add_exception(
            exceptions,
            "Shopify blank SKU",
            "",
            "Shopify 目标 Location 中有 SKU 为空的行，无法匹配。",
            Title=row.get("Title", ""),
            Handle=row.get("Handle", ""),
        )

    shopify_target_with_sku = shopify_target[shopify_target["__SKU_CLEAN__"].ne("")].copy()
    sku_counts = shopify_target_with_sku["__SKU_CLEAN__"].value_counts()
    duplicate_shopify_skus = set(sku_counts[sku_counts > 1].index)

    if duplicate_shopify_skus and not allow_duplicate_shopify_sku:
        for sku in sorted(duplicate_shopify_skus):
            rows = shopify_target_with_sku[shopify_target_with_sku["__SKU_CLEAN__"].eq(sku)]
            titles = rows.get("Title", pd.Series(dtype=str)).drop_duplicates().astype(str).tolist()
            add_exception(
                exceptions,
                "Shopify duplicate SKU",
                sku,
                "Shopify 目标 Location 中同一个 SKU 对应多行。为避免误更新，默认跳过。",
                Titles="; ".join(titles[:5]),
                Rows=len(rows),
            )

    real_skus = set(real_map.keys())
    shopify_skus = set(shopify_target_with_sku["__SKU_CLEAN__"])

    not_found = sorted(real_skus - shopify_skus)
    for sku in not_found:
        add_exception(
            exceptions,
            "Real inventory SKU not found in Shopify target location",
            sku,
            "真实库存文件里有这个 SKU，但 Shopify 目标 Location 找不到，已跳过。",
            StockValue=real_map.get(sku, ""),
        )

    shopify_not_in_real = sorted(shopify_skus - real_skus)
    for sku in shopify_not_in_real:
        add_exception(
            exceptions,
            "Shopify SKU not found in real inventory",
            sku,
            "Shopify 目标 Location 有这个 SKU，但真实库存文件里找不到，库存未更新。",
        )

    eligible_skus = real_skus & shopify_skus
    if not allow_duplicate_shopify_sku:
        eligible_skus = eligible_skus - duplicate_shopify_skus

    update_mask = target_mask & shopify["__SKU_CLEAN__"].isin(eligible_skus)

    output = shopify.copy()
    for col in target_update_cols:
        output.loc[update_mask, col] = (
            output.loc[update_mask, "__SKU_CLEAN__"]
            .map(real_map)
            .astype("Int64")
            .astype(str)
        )

    if output_only_updated_rows:
        output = output[update_mask].copy()

    helper_cols = [c for c in output.columns if c.startswith("__")]
    output = output.drop(columns=helper_cols)

    exceptions_df = pd.DataFrame(exceptions)
    if exceptions_df.empty:
        exceptions_df = pd.DataFrame(columns=["Issue Type", "SKU", "Detail"])

    summary = {
        "real_inventory_rows": len(real_inventory_df),
        "real_inventory_valid_unique_skus": len(real_map),
        "shopify_total_rows": len(shopify_df),
        "shopify_target_location_rows": int(target_mask.sum()),
        "updated_rows": int(update_mask.sum()),
        "updated_unique_skus": len(eligible_skus),
        "exception_rows": len(exceptions_df),
        "duplicate_shopify_skus": len(duplicate_shopify_skus),
        "real_inventory_conflict_skus": len(conflict_skus),
        "real_inventory_skus_not_found_in_shopify": len(not_found),
        "shopify_skus_not_found_in_real_inventory": len(shopify_not_in_real),
    }

    return output, exceptions_df, summary


def dataframe_to_csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8-sig")


# ─────────────────────────────────────────────────────────────
# 12-02 新增：把「生成结果」翻译成大汇报栏（不改上面的生成逻辑 → 导入文件与旧版完全一致）
# ─────────────────────────────────────────────────────────────
NAIL_SKU_RE = re.compile(r"^[A-Z]{3}\d{3}-[SML]$")


def _norm_loose(sku: str) -> str:
    """宽松写法：去掉空格/横杠、字母 O 当 0、数字段补成 3 位。用来找『写法不一样但其实是同一款』。"""
    s = re.sub(r"[^A-Z0-9]", "", str(sku).upper())
    m = re.match(r"^([A-Z]+?)([0-9O]+)([SML]?)$", s)
    if not m:
        return s
    head, num, size = m.groups()
    num = num.replace("O", "0")
    return f"{head}{num.zfill(3)}{size}"


def _to_int(x):
    try:
        return int(float(str(x).replace(",", "").strip()))
    except Exception:
        return None


def build_report(nvr, real_df, shopify_df, real_sku_col, real_stock_col, shopify_sku_col,
                 target_location, target_update_cols, allow_dup, only_updated, summary, output_df):
    real = real_df.copy()
    real["SKU"] = clean_sku(real[real_sku_col])
    real["库存表里写的"] = real[real_stock_col].astype(str).str.strip()
    real["库存数"] = parse_stock(real[real_stock_col])
    real["库存表第几行"] = range(2, len(real) + 2)
    if "产品名称" in real.columns:
        real["款名"] = real["产品名称"].replace("", pd.NA).ffill().fillna("")
    else:
        real["款名"] = ""

    shop = shopify_df.copy()
    shop["SKU_C"] = clean_sku(shop[shopify_sku_col])
    shop = shop[shop["Location"].astype(str).str.strip().eq(target_location)].copy()
    shop["网站现在库存"] = shop.get("On hand (current)", pd.Series("", index=shop.index)).map(_to_int)
    title = shop.get("Title", pd.Series("", index=shop.index)).astype(str)
    opt = shop.get("Option1 Value", pd.Series("", index=shop.index)).astype(str)
    shop["网站商品"] = (title + " / " + opt).str.strip(" /")

    real_valid = real[real["SKU"].ne("") & real["库存数"].notna()]
    real_map = real_valid.drop_duplicates("SKU").set_index("SKU")["库存数"].to_dict()
    shop_skus = set(shop.loc[shop["SKU_C"].ne(""), "SKU_C"])

    # ── 致命：一个都没对上 ──
    if summary["updated_rows"] == 0:
        nvr.stop("一个 SKU 都没对上，生成的文件是空的",
                 "常见原因：两个文件传反了 / 上面「SKU 列」选错了 / Shopify 目标 Location 选错了。",
                 fix="检查第 2 步的 4 个下拉框，或者把两个文件对调重新上传。")

    # ── 已处理 ──
    nvr.done(f"已生成 Shopify 导入文件：{summary['updated_rows']} 行（{summary['updated_unique_skus']} 个 SKU）",
             f"写入列：{'、'.join(target_update_cols)}　·　仓库：{target_location}。"
             "导入后网站库存会变成库存表里的数。")

    # ── 1. Shopify 里同一个 SKU 有多行 ──
    vc = shop.loc[shop["SKU_C"].ne(""), "SKU_C"].value_counts()
    dup_skus = sorted(vc[vc > 1].index)
    if dup_skus:
        rows = []
        for sku in dup_skus:
            g = shop[shop["SKU_C"].eq(sku)]
            same = g.get("Title", pd.Series(dtype=str)).astype(str).str.strip().nunique() <= 1
            for _, r in g.iterrows():
                rows.append({
                    "SKU": sku,
                    "网站商品": r["网站商品"],
                    "Handle": r.get("Handle", ""),
                    "网站现在库存": r["网站现在库存"],
                    "库存表里的数": str(real_map.get(sku, "（库存表没有）")),
                    "判断": "同一款在网站上架了两次" if same else "⚠️ 两个不同的款用了同一个 SKU",
                })
        det = pd.DataFrame(rows)
        n_diff = int((det["判断"].str.startswith("⚠️")).sum())
        if allow_dup:
            nvr.check(f"Shopify 里有 {len(dup_skus)} 个 SKU 对应多行，已按你的勾选全部写成同一个数",
                      (f"其中 {n_diff} 行是「两个不同的款用了同一个 SKU」，两个款会被写成一样的库存。" if n_diff else
                       "都是同一款上架了两次，写成同一个数没问题。"),
                      detail=det, fix="不同款共用 SKU 的，去 Shopify 后台把其中一个改成正确的 SKU。")
        else:
            nvr.check(f"{len(dup_skus)} 个 SKU 在 Shopify 里有多行 → 这些款这次没更新库存",
                      "网站会继续按旧库存卖。"
                      + (f"其中有「两个不同的款用了同一个 SKU」（例如 {det.loc[det['判断'].str.startswith('⚠️'), '网站商品'].iloc[0]}），要先在 Shopify 改 SKU。"
                         if n_diff else "看下来是同一款在网站上架了两次（复制商品留下的），确认后可以勾选「允许重复 SKU」一起更新。"),
                      detail=det,
                      fix="同一款上架两次 → 下架多余那条或勾选「允许重复 SKU」；不同款共用 SKU → 去 Shopify 改成正确 SKU 后重新导出。")

    # ── 2. 库存表里这一格不是数字（空/文字/小数） ──
    bad = real[real["SKU"].ne("") & real["库存数"].isna()]
    if len(bad):
        det = bad[["库存表第几行", "款名", "SKU", "库存表里写的"]].copy()
        det["库存表里写的"] = det["库存表里写的"].replace("", "（空）")
        nvr.check(f"库存表里 {len(bad)} 个 SKU 的库存格不是整数 → 这些款没更新",
                  f"例如 {det.iloc[0]['SKU']} 写的是「{det.iloc[0]['库存表里写的']}」。网站会继续按旧库存卖。",
                  detail=det, fix="去 Lark 库存表把这一格补成数字，重新导出库存表再跑一次。")

    # ── 3. 库存表里同一个 SKU 出现多次且数不一样 ──
    rv = real[real["SKU"].ne("") & real["库存数"].notna()]
    cnt = rv.groupby("SKU")["库存数"].nunique()
    conf = sorted(cnt[cnt > 1].index)
    if conf:
        det = rv[rv["SKU"].isin(conf)][["库存表第几行", "款名", "SKU", "库存数"]].sort_values(["SKU", "库存表第几行"])
        nvr.check(f"库存表里 {len(conf)} 个 SKU 出现了好几次、数还不一样 → 不知道用哪个，没更新",
                  f"例如 {conf[0]}。", detail=det, fix="去 Lark 库存表删掉多余那行，或确认哪个数是对的。")

    # ── 4. 库存表里是负数 ──
    neg = real_valid[real_valid["库存数"] < 0]
    neg = neg[neg["SKU"].isin(shop_skus)]
    if len(neg):
        nvr.check(f"{len(neg)} 个 SKU 库存表里是负数，会原样写进 Shopify",
                  "负数一般是扣多了。Shopify 里会显示负库存、不能下单。",
                  detail=neg[["库存表第几行", "款名", "SKU", "库存数"]],
                  fix="先在 Lark 库存表查清楚改对，再重新导出库存表跑一次。")

    # ── 5. 网站上有货、但库存表里找不到 → 不会更新 ──
    not_in_real = shop[shop["SKU_C"].ne("") & ~shop["SKU_C"].isin(real_map.keys())].copy()
    # 库存表这格是坏的 / 冲突的，上面已经单独列过，这里不重复
    not_in_real = not_in_real[~not_in_real["SKU_C"].isin(set(bad["SKU"]) | set(conf))]
    is_nail = not_in_real["SKU_C"].str.match(NAIL_SKU_RE)
    nails = not_in_real[is_nail]
    others = not_in_real[~is_nail]

    # 写法不一样但其实是同一款（NOJ32-S vs NOJ032-S、字母 O 写成 0 等）
    real_loose = {}
    for s in real_map:
        real_loose.setdefault(_norm_loose(s), s)
    typo_rows = []
    for _, r in not_in_real.iterrows():
        k = _norm_loose(r["SKU_C"])
        if k in real_loose and real_loose[k] not in shop_skus:
            typo_rows.append({"网站商品": r["网站商品"], "网站上的 SKU": r["SKU_C"],
                              "库存表里像是这个": real_loose[k], "库存表里的数": real_map[real_loose[k]]})
    if typo_rows:
        det = pd.DataFrame(typo_rows)
        nvr.check(f"{len(det)} 个 SKU 两边写法不一样，没对上 → 没更新",
                  f"例如网站写 {det.iloc[0]['网站上的 SKU']}，库存表写 {det.iloc[0]['库存表里像是这个']}。",
                  detail=det, fix="以图册为准，把写错的那边改过来（Shopify 后台或 Lark 库存表），重新导出再跑。")
    typo_set = {r["网站上的 SKU"] for r in typo_rows}
    nails = nails[~nails["SKU_C"].isin(typo_set)]

    has_stock = nails[nails["网站现在库存"].fillna(0) > 0]
    if len(has_stock):
        det = has_stock[["网站商品", "SKU_C", "网站现在库存"]].rename(columns={"SKU_C": "SKU"})
        det = det.sort_values("网站现在库存", ascending=False)
        nvr.check(f"{len(det)} 个指甲 SKU 网站上还有货，但库存表里没有 → 没更新，网站继续按旧数卖",
                  f"一共 {int(det['网站现在库存'].sum())} 件。如果是已经下架/卖完、从库存表删掉的款，网站上就可能超卖。"
                  f" 例如 {det.iloc[0]['网站商品']}（{det.iloc[0]['SKU']}）网站还显示 {det.iloc[0]['网站现在库存']} 件。",
                  detail=det,
                  fix="确认这些款还卖不卖：不卖了 → Shopify 里下架或手动改 0；还在卖 → 让库存表补上这个 SKU。")
    zero = nails[nails["网站现在库存"].fillna(0) <= 0]
    if len(zero):
        nvr.info(f"{len(zero)} 个指甲 SKU 库存表里没有，但网站上本来就是 0，不影响",
                 detail=zero[["网站商品", "SKU_C", "网站现在库存"]].rename(columns={"SKU_C": "SKU"}))
    if len(others):
        nvr.info(f"{len(others)} 个非指甲 SKU（盲盒/收纳盒/工具等）不在库存表里，本程序不管，库存照旧",
                 "例如 " + "、".join(others["SKU_C"].head(4)),
                 detail=others[["网站商品", "SKU_C", "网站现在库存"]].rename(columns={"SKU_C": "SKU"}))

    # ── 6. 库存表里有、网站上没有 ──
    real_only = sorted(set(real_map) - shop_skus - {r["库存表里像是这个"] for r in typo_rows})
    if real_only:
        det = real_valid[real_valid["SKU"].isin(real_only)].drop_duplicates("SKU")[["款名", "SKU", "库存数"]]
        nvr.info(f"{len(real_only)} 个 SKU 库存表里有、Shopify 里没有（一般是独立站还没上架的款），跳过",
                 "如果其中有独立站已经在卖的款，说明 Shopify 那边 SKU 写错了。", detail=det)

    # ── 7. Shopify 里 SKU 为空的行 ──
    blank = shop[shop["SKU_C"].eq("")]
    if len(blank):
        nvr.check(f"Shopify 里有 {len(blank)} 行商品没填 SKU → 没法更新",
                  detail=blank[["网站商品", "网站现在库存"]],
                  fix="去 Shopify 后台给这些商品补上 SKU。")

    # ── 8. 自定义写入了不可编辑列 ──
    risky = {"Available (not editable)", "Committed (not editable)", "Unavailable (not editable)",
             "Incoming (not editable)", "On hand (current)"}
    bad_cols = [c for c in target_update_cols if c in risky]
    if bad_cols:
        nvr.check("你选择写入的列 Shopify 不会读取：" + "、".join(bad_cols),
                  "这些列导入时会被忽略，网站库存不会变。只适合自己看对比。",
                  fix="正式导入请回到「推荐」模式（只写 On hand (new)）。")

    # ── 参考：这次库存变化 ──
    if "On hand (current)" in shopify_df.columns and summary["updated_rows"]:
        col = target_update_cols[0]
        ch = output_df[[c for c in ["Title", "Option1 Value", shopify_sku_col, "On hand (current)", col] if c in output_df.columns]].copy()
        ch["网站现在"] = ch["On hand (current)"].map(_to_int)
        ch["改成"] = ch[col].map(_to_int)
        ch["变化"] = ch["改成"] - ch["网站现在"]
        to_zero = ch[(ch["改成"] == 0) & (ch["网站现在"].fillna(0) > 0)]
        changed = ch[ch["变化"].fillna(0) != 0]
        nvr.info(f"这次 {len(changed)} 个 SKU 库存有变化，{len(ch) - len(changed)} 个没变；其中 {len(to_zero)} 个会从有货变成 0（网站显示售罄）",
                 "按变化大小排序，可以快速扫一眼有没有离谱的数。",
                 detail=changed.assign(_a=changed["变化"].abs()).sort_values("_a", ascending=False).drop(columns="_a"))

    if not only_updated:
        nvr.info("你取消了「只输出更新的行」：导出文件包含整个 Shopify 表，没对上的行 On hand (new) 保持原样（空=不改）。")



REPORT_SLOT = st.container()

with st.expander("匹配和写入规则", expanded=False):
    st.markdown(
        """
- **真实库存文件**：用 `SKU编码` 匹配 SKU，用 `当前库存` 或你选择的库存列作为正确库存。
- **Shopify 文件**：默认用 **I 列 / SKU** 匹配。
- **正式导入 Shopify 推荐写入**：`On hand (new)`，也就是你这份 Shopify CSV 里的 **S 列**。
- **Q/R 列** 在 Shopify 文件里分别是 `Available (not editable)` 和 `On hand (current)`，通常不建议作为正式导入修改列；如确实需要，可在下方选择"自定义写入列"。
        """
    )

col1 = col2 = st.container()   # 12-06：不分列了
with col1:
    real_file = C.file_input(["核算后库存", "库存表"], "库存（优先用 ① 算好的）", key="real_inventory_file", types=["csv"])
with col2:
    shopify_file = C.file_input("Shopify 库存导出", "Shopify 导出的 Inventory CSV", key="shopify_file", types=["csv"])

if real_file and shopify_file:
    try:
        real_df = read_csv_auto(real_file)
        shopify_df = read_csv_auto(shopify_file)

        _shop_like = lambda df: {"Location", "On hand (new)"} <= set(df.columns) or {"Location", "Handle"} <= set(df.columns)
        if _shop_like(real_df) and not _shop_like(shopify_df):
            _r = Report("独立站库存上传")
            _r.stop("两个文件传反了", "「库存」那一格应该传 Lark 导出的库存表（或 ① 算好的），「Shopify 导出的 Inventory CSV」那一格传 Shopify 的导出。",
                    fix="把两个文件对调后重新上传。")
            with REPORT_SLOT:
                _r.render()
            st.stop()
        if "Location" not in shopify_df.columns:
            _r = Report("独立站库存上传")
            _r.stop("「Shopify 导出的 Inventory CSV」这一格传的不是 Shopify 的 Inventory 导出", "里面没有 Location 列。",
                    fix="Shopify 后台 → Products → Inventory → Export → 选 All states / CSV，下载后上传到「Shopify 导出的 Inventory CSV」那一格。")
            with REPORT_SLOT:
                _r.render()
            st.stop()

        with st.expander("高级设置（程序已经自动选好，一般不用动）", expanded=False):
            st.markdown("<div class='nv-sec'>文件预览</div>", unsafe_allow_html=True)
            _pv1, _pv2 = st.tabs(["库存表", "Shopify 文件"])
            _pv1.dataframe(real_df.head(20), width="stretch")
            _pv2.dataframe(shopify_df.head(20), width="stretch")

            st.markdown("<div class='nv-sec'>匹配规则</div>", unsafe_allow_html=True)
            real_labels = labeled_columns(real_df)
            shopify_labels = labeled_columns(shopify_df)

            c1, c2, c3, c4 = st.columns(4)

            with c1:
                real_sku_label = st.selectbox(
                    "真实库存 SKU 列",
                    real_labels,
                    index=find_default_label(real_df, ["SKU编码", "SKU", "sku"], preferred_letter="C"),
                )
                real_sku_col = label_to_column(real_sku_label)

            with c2:
                real_stock_label = st.selectbox(
                    "真实库存数量列",
                    real_labels,
                    index=find_default_label(real_df, ["当前库存", "库存", "Stock", "Quantity", "Qty"], preferred_letter="E"),
                )
                real_stock_col = label_to_column(real_stock_label)

            with c3:
                shopify_sku_label = st.selectbox(
                    "Shopify SKU 列",
                    shopify_labels,
                    index=find_default_label(shopify_df, ["SKU"], preferred_letter="I"),
                )
                shopify_sku_col = label_to_column(shopify_sku_label)

            if "Location" not in shopify_df.columns:
                st.error("Shopify 文件缺少 Location 列，无法按仓库更新。")
                st.stop()

            with c4:
                locations = (
                    shopify_df["Location"]
                    .astype(str)
                    .str.strip()
                    .replace("", pd.NA)
                    .dropna()
                    .drop_duplicates()
                    .tolist()
                )
                default_location_index = locations.index("515 S Flower St") if "515 S Flower St" in locations else 0
                target_location = st.selectbox("Shopify 目标 Location", locations, index=default_location_index)

            st.markdown("<div class='nv-sec'>写入哪一列</div>", unsafe_allow_html=True)
            mode = st.radio(
                "写入模式",
                [
                    "推荐：只写入 On hand (new) / S列，用于 Shopify Import",
                    "自定义：手动选择要写入的 Shopify 列（例如 Q/R）",
                ],
                index=0,
            )

            if mode.startswith("推荐"):
                if "On hand (new)" not in shopify_df.columns:
                    st.error("Shopify 文件里没有 `On hand (new)` 列。请确认你导出的是 Inventory CSV 的 All states 格式。")
                    st.stop()
                target_update_cols = ["On hand (new)"]
            else:
                default_custom_indexes = []
                for i, col in enumerate(shopify_df.columns):
                    if excel_col_name(i) in ["Q", "R"]:
                        default_custom_indexes.append(i)
                selected_labels = st.multiselect(
                    "选择要被真实库存覆盖的 Shopify 列",
                    shopify_labels,
                    default=[shopify_labels[i] for i in default_custom_indexes],
                )
                target_update_cols = [label_to_column(label) for label in selected_labels]
                risky_cols = {"Available (not editable)", "Committed (not editable)", "Unavailable (not editable)", "Incoming (not editable)", "On hand (current)"}
                if any(col in risky_cols for col in target_update_cols):
                    st.warning("你选择了 Shopify 标注为 not editable/current 的列。用于视觉核对可以，但正式导入 Shopify 建议只写 `On hand (new)`。")
                if not target_update_cols:
                    st.error("请至少选择一个要写入的 Shopify 列。")
                    st.stop()

            adv1, adv2 = st.columns(2)
            with adv1:
                allow_duplicate_shopify_sku = st.checkbox(
                    "允许 Shopify 重复 SKU 也更新到所有相同行",
                    value=False,
                    help="默认不勾选。重复 SKU 容易导致库存更新到多个不同 variant。",
                )
            with adv2:
                output_only_updated_rows = st.checkbox(
                    "只输出成功匹配并更新的行",
                    value=True,
                    help="建议保持勾选，上传 Shopify 的文件更干净。",
                )


        # 设置一变就自动重新生成，不用再点按钮
        _sig = (hash(real_file.getvalue()), hash(shopify_file.getvalue()), real_sku_col, real_stock_col,
                shopify_sku_col, target_location, tuple(target_update_cols), allow_duplicate_shopify_sku, output_only_updated_rows)
        if st.session_state.get("siu_sig") != _sig:
            st.session_state["siu_sig"] = _sig
            st.session_state["siu_result"] = build_inventory_file(
                real_inventory_df=real_df,
                shopify_df=shopify_df,
                real_sku_col=real_sku_col,
                real_stock_col=real_stock_col,
                shopify_sku_col=shopify_sku_col,
                target_location=target_location,
                location_col="Location",
                target_update_cols=target_update_cols,
                allow_duplicate_shopify_sku=allow_duplicate_shopify_sku,
                output_only_updated_rows=output_only_updated_rows,
            )
            st.session_state["siu_time"] = C.now_la().strftime("%Y%m%d_%H%M")

        output_df, exceptions_df, summary = st.session_state["siu_result"]
        nvr = Report("独立站库存上传")
        build_report(nvr, real_df, shopify_df, real_sku_col, real_stock_col, shopify_sku_col, target_location,
                     target_update_cols, allow_duplicate_shopify_sku, output_only_updated_rows, summary, output_df)
        date_str = st.session_state.get("siu_time", C.now_la().strftime("%Y%m%d_%H%M"))
        with REPORT_SLOT:
            if not nvr.blocked:
                nvr.verdict = "算好了，可以上传到 Shopify"
                with nvr.card():
                    C.kpis([(f"{summary['updated_rows']:,}", "行会更新"),
                            (f"{summary['updated_unique_skus']:,}", "个 SKU"),
                            (f"{summary['exception_rows']:,}", "行异常", "warn" if summary["exception_rows"] else "ok"),
                            (f"{summary['duplicate_shopify_skus']:,}", "个 Shopify 重复 SKU",
                             "warn" if summary["duplicate_shopify_skus"] else ""),
                            (f"{summary['shopify_skus_not_found_in_real_inventory']:,}", "个 Shopify 有、库存表没有")])
                    C.action_card("上传到 Shopify",
                                  f"下载导入文件 → Shopify 后台 <b>Products → Inventory → Import</b> 上传。"
                                  f"写入的是 <code>{html.escape(', '.join(target_update_cols))}</code>，"
                                  f"Location：<code>{html.escape(str(target_location))}</code>。")
                    d1, d2, _ = st.columns([1.3, 1, 1])
                    d1.download_button("下载 Shopify 导入 CSV", dataframe_to_csv_bytes(output_df), type="primary",
                                       width="stretch", on_click="ignore",
                                       file_name=f"shopify_inventory_import_{date_str}.csv", mime="text/csv")
                    d2.download_button("异常报告 CSV", dataframe_to_csv_bytes(exceptions_df), width="stretch",
                                       on_click="ignore",
                                       file_name=f"shopify_inventory_exception_report_{date_str}.csv", mime="text/csv")
                    st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
            nvr.render()

        t1, t2 = st.tabs([f"导入文件预览（{len(output_df)} 行）", f"异常明细（{len(exceptions_df)} 行，英文原版）"])
        with t1:
            st.dataframe(output_df.head(200), width="stretch", hide_index=True, height=360)
        with t2:
            st.dataframe(exceptions_df.head(500).astype(str), width="stretch", hide_index=True, height=360)

    except Exception as exc:
        st.exception(exc)
else:
    st.info("请先上传两个 CSV：第一个上传真实库存，第二个上传 Shopify 导出的 Inventory CSV。")
