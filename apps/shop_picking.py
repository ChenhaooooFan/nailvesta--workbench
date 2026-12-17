# 独立站 Slip 拣货单生成器（2026-12-02 更新版）
#
# 本次更新：
# 1. 解析改成「每件商品都以 'X of Y' 结尾」来切分 —— 修复两类漏件/错件：
#    · slip 上没写 SKU 的商品（Shopify 没填 SKU）以前会被跳过或和下一件拼成一行，现在按款式名匹配并提示核对；
#    · 单个单词的款名（如 Afterglow）以前会被当成 SKU，导致 1 件算成 2 件。
# 2. 自动对账：slip 上所有「X of Y」的件数之和 = 拣货单总件数，对不上直接红色提示。
# 3. 图册里一格写多个 SKU（如 "NOB001 / NOB002"）现在都能匹配。
# 4. 美甲配件 / B 链耗材（图册「甲型」）单独归类，不再混在「未识别库位」里。
# 5. 页面最上方统一「大汇报栏」：需要人工核对的逐条列出 + 可下载核对清单。

import io
import re
import unicodedata
from collections import Counter
from typing import Dict, List, Tuple

import fitz  # PyMuPDF
import pandas as pd
import streamlit as st
from nv_core import stop_page
import workflow as W
import operations as O

import bchain_catalog as BC
import nv_core as C

from nv_report import Report

SIZE_SET = {"S", "M", "L"}
ACCESSORY_TYPES = {"美甲配件", "B 链耗材", "B链耗材"}
SPECIAL_KEYWORDS = ["choose", "free giveaway", "giveaway", "mystery", "gift card", "混合", "赠品"]
OF_RE = re.compile(r"^(\d+)\s+of\s+(\d+)$", re.I)
SKU_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}\d[A-Z0-9]*(?:-[SML])?$")   # 必须大写、带数字：NPJ021-L / NB001 / NOJ046-S


# ───────────────────────── 基础工具 ─────────────────────────
def norm_text(x) -> str:
    if x is None or (not isinstance(x, str) and pd.isna(x)):
        return ""
    s = unicodedata.normalize("NFKC", str(x))
    s = s.replace("’", "'").replace("‘", "'").replace("`", "'")
    return re.sub(r"\s+", " ", s).strip().lower()


def clean_cell(x) -> str:
    if x is None or (not isinstance(x, str) and pd.isna(x)):
        return ""
    return str(x).strip()


def base_sku(sku: str) -> str:
    return re.sub(r"-(S|M|L)$", "", clean_cell(sku), flags=re.I).upper()


def find_col(df: pd.DataFrame, candidates: List[str]) -> str:
    cols = {norm_text(c): c for c in df.columns}
    for c in candidates:
        if norm_text(c) in cols:
            return cols[norm_text(c)]
    for c in candidates:
        for k, real in cols.items():
            if norm_text(c) and norm_text(c) in k:
                return real
    return ""


def read_table(uploaded) -> pd.DataFrame:
    data = uploaded.getvalue()
    if uploaded.name.lower().endswith((".xlsx", ".xls")):
        return pd.read_excel(io.BytesIO(data))
    for enc in ["utf-8-sig", "utf-8", "gb18030", "latin1"]:
        try:
            return pd.read_csv(io.BytesIO(data), encoding=enc)
        except Exception:
            continue
    raise ValueError("产品图册读不出来，请上传 CSV 或 Excel。")


# ───────────────────────── 产品图册 ─────────────────────────
def build_catalog(df: pd.DataFrame):
    sku_col = find_col(df, ["SKU", "Variant SKU", "变体SKU"])
    name_col = find_col(df, ["款式英文名称", "Product Name", "产品英文名", "英文名称"])
    loc_col = find_col(df, ["库位", "Location", "Bin", "货位"])
    type_col = find_col(df, ["甲型"])
    missing = [n for n, c in (("SKU", sku_col), ("款式英文名称", name_col), ("库位", loc_col)) if not c]
    if missing:
        raise ValueError("产品图册缺少列：" + "、".join(missing) + "。请导出图册「当前数据表全部数据」，不要加筛选。")

    sku_map: Dict[str, dict] = {}
    name_map: Dict[str, dict] = {}
    dup_rows = []
    for _, r in df.iterrows():
        name = clean_cell(r.get(name_col))
        loc = clean_cell(r.get(loc_col))
        typ = clean_cell(r.get(type_col)) if type_col else ""
        skus = [base_sku(s) for s in re.split(r"[/,，;；\s]+", clean_cell(r.get(sku_col))) if s.strip()]
        info = {"name": name, "loc": loc, "type": typ, "sku": skus[0] if skus else ""}
        for s in skus:
            if s in sku_map and sku_map[s]["loc"] != loc and loc:
                dup_rows.append({"SKU": s, "图册里的库位": f"{sku_map[s]['loc'] or '空'} / {loc}"})
            if s not in sku_map or (loc and not sku_map[s]["loc"]):
                sku_map[s] = info
        if name and (norm_text(name) not in name_map or (loc and not name_map[norm_text(name)]["loc"])):
            name_map[norm_text(name)] = info
    return sku_map, name_map, pd.DataFrame(dup_rows)


# ───────────────────────── 解析 slip ─────────────────────────
def parse_slip(pdf_bytes: bytes):
    """
    返回 (明细 DataFrame, 每页统计 list)。
    切分规则：ITEMS/QUANTITY 表头之后，每遇到一行 'X of Y' 就是一件商品的结尾；
    这一件的行 = 上一件结尾之后 ~ 这一行之前：[款名…] [尺码] [SKU(可能没有)]。
    """
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    rows, pages = [], []
    last_order = ""
    for pno, page in enumerate(doc, start=1):
        lines = [x.strip() for x in page.get_text("text").splitlines() if x.strip()]
        m = next((re.search(r"Order\s*#\s*([A-Z]*\d+)", l, re.I) for l in lines
                  if re.search(r"Order\s*#\s*([A-Z]*\d+)", l, re.I)), None)
        order = ("#" + m.group(1)) if m else ""
        has_header = False
        start = 0
        for i, l in enumerate(lines):
            up = l.upper()
            if up == "QUANTITY" or ("ITEMS" in up and "QUANTITY" in up):
                has_header, start = True, i + 1
                break
        end = len(lines)
        for i in range(start, len(lines)):
            t = norm_text(lines[i])
            if t.startswith("thank you") or t == "nailvesta" or "nailvesta.com" in t:
                end = i
                break
        raw_of = [l for l in lines if OF_RE.match(l)]
        continued = False
        if not order and raw_of:          # 跨页订单：沿用上一页订单号
            order, continued = last_order, True
        if order:
            last_order = order

        block = lines[start:end]
        buf: List[str] = []
        page_qty = 0
        for l in block:
            mm = OF_RE.match(l)
            if not mm:
                buf.append(l)
                continue
            qty, ordered = int(mm.group(1)), int(mm.group(2))
            sku = ""
            if buf and SKU_RE.match(buf[-1]):
                sku = buf.pop()
            size = ""
            if buf and buf[-1].upper() in SIZE_SET:
                size = buf.pop().upper()
            elif sku:
                ms = re.search(r"-(S|M|L)$", sku)
                size = ms.group(1) if ms else ""
            name = " ".join(buf).strip()
            rows.append({"Order #": order, "Page": pno, "Slip Product Name": name, "Full SKU": sku,
                         "Base SKU": base_sku(sku) if sku else "", "Size": size, "Qty": qty,
                         "Ordered": ordered})
            page_qty += qty
            buf = []
        pages.append({"page": pno, "order": order, "has_header": has_header, "continued": continued,
                      "raw_qty": sum(int(OF_RE.match(l).group(1)) for l in raw_of),
                      "parsed_qty": page_qty, "leftover": " ".join(buf)})
    doc.close()
    return pd.DataFrame(rows), pages


def is_special(name: str, size: str) -> bool:
    return (not size) or any(k in norm_text(name) for k in SPECIAL_KEYWORDS)


def enrich(details: pd.DataFrame, sku_map, name_map) -> pd.DataFrame:
    out = details.copy()
    names, locs, how, cat = [], [], [], []
    for _, r in out.iterrows():
        bsku, slip_name, size = r["Base SKU"], r["Slip Product Name"], r["Size"]
        by_sku = sku_map.get(bsku) if bsku else None
        by_name = name_map.get(norm_text(slip_name)) if slip_name else None
        if by_sku:
            m = by_sku
            if by_name and by_name["sku"] and by_name["sku"] != bsku and bsku not in [by_name["sku"]]:
                h = "SKU匹配（款名在图册里对应另一个 SKU）"
            else:
                h = "SKU匹配"
        elif by_name:
            m = by_name
            h = "slip 没写 SKU → 按款式名匹配" if not bsku else "SKU 不在图册 → 按款式名匹配"
        else:
            m, h = None, "未匹配（图册里找不到）"
        pname = (m["name"] if m and m["name"] else slip_name or bsku)
        loc = m["loc"] if m else ""
        typ = m["type"] if m else ""
        # B 链配件（精华笔、小米胶、工具包…）：图册里没登记也能认。有 SKU 只看 SKU；slip 没写 SKU 才看名字
        bkey = (BC.keys_in_sku(bsku) or [None])[0] or (BC.key_by_name(slip_name) if not bsku else None)
        if bkey and m is None:
            pname = f"{BC.BY_KEY[bkey]['name']} {BC.BY_KEY[bkey]['en']}"
            h = "图册里没有 → 按 B 链商品清单认出" + ("" if bsku else "（slip 没写 SKU，按名字认的）")
        if not loc:
            if typ in ACCESSORY_TYPES or bkey:
                loc = "配件/B链（无库位）"
            elif is_special(pname, size):
                loc = "无库位(特殊款)"
            else:
                loc = "未识别库位"
        names.append(pname)
        locs.append(loc)
        how.append(h)
        cat.append(m["sku"] if m else "")
    out["Product Name"], out["库位"], out["匹配方式"], out["图册SKU"] = names, locs, how, cat
    return out


def loc_key(loc: str):
    m = re.match(r"^([A-Za-z]+)-(\d+)-(\d+)$", clean_cell(loc))
    if m:
        return (0, m.group(1).upper(), int(m.group(2)), int(m.group(3)), loc)
    order = {"未识别库位": 8, "配件/B链（无库位）": 9, "无库位(特殊款)": 10}
    return (order.get(loc, 7), loc, 0, 0, loc)


def summarize(enriched: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (loc, pname), g in enriched.groupby(["库位", "Product Name"], dropna=False):
        q = lambda s: int(g.loc[g["Size"] == s, "Qty"].sum())
        rows.append({"库位": loc, "Product Name": pname, "S": q("S"), "M": q("M"), "L": q("L"),
                     "Total": int(g["Qty"].sum())})
    df = pd.DataFrame(rows, columns=["库位", "Product Name", "S", "M", "L", "Total"])
    return df.sort_values("库位", key=lambda c: c.map(loc_key), kind="stable").reset_index(drop=True)


def make_excel(summary, detail, checklist) -> bytes:
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="xlsxwriter") as w:
        summary.to_excel(w, index=False, sheet_name="拣货单")
        detail.to_excel(w, index=False, sheet_name="订单明细")
        if len(checklist):
            checklist.to_excel(w, index=False, sheet_name="需要核对")
        wb = w.book
        hdr = wb.add_format({"bold": True, "bg_color": "#D9EAF7", "border": 1, "align": "center"})
        warn = wb.add_format({"bg_color": "#FFF2CC"})
        ws = w.sheets["拣货单"]
        for i, v in enumerate(summary.columns):
            ws.write(0, i, v, hdr)
        ws.set_column("A:A", 18)
        ws.set_column("B:B", 30)
        ws.set_column("C:F", 9)
        ws.freeze_panes(1, 0)
        if len(summary):
            for kw in ("未识别", "无库位"):
                ws.conditional_format(1, 0, len(summary), 5, {"type": "text", "criteria": "containing",
                                                             "value": kw, "format": warn})
        w.sheets["订单明细"].freeze_panes(1, 0)
        w.sheets["订单明细"].set_column("A:L", 16)
        if len(checklist):
            w.sheets["需要核对"].set_column("A:D", 30)
    return out.getvalue()


# ───────────────────────── 页面 ─────────────────────────

_c1 = _c2 = st.container()   # 12-06：不分列了
O.batch_upload("独立站 Slip")
with _c1:
    slip_file = C.file_input("独立站 Slip", "独立站 Packing Slip PDF", key="sp_slip", types=["pdf"])
with _c2:
    catalog_file = C.file_input("产品图册", "产品图册（CSV / Excel）", key="sp_cat", types=["csv", "xlsx", "xls"])
C.hint("Labels PDF 不用传。规则：SKU 优先；slip 没写 SKU 时按款名匹配，并在汇报栏提示核对。")

if not (catalog_file and slip_file):
    stop_page()
batch=O.batches("独立站 Slip",slip_file)
if not C.run_button("生成 Shopify 拣货单",批次=[(f.name,f.file_id) for f in batch]):
    stop_page()

try:
    sku_map, name_map, cat_dups = build_catalog(read_table(catalog_file))
    frames,pages,seen,downloads=[],[],set(),[]
    for f in batch:
        rows,info=parse_slip(f.getvalue())
        ids={p["order"] for p in info if p["order"]}
        if seen & ids or (rows.empty and len(batch)>1):
            st.error(f"{f.name} 存在重复订单或空批次，请检查。")
            stop_page()
        seen.update(ids)
        if not rows.empty:
            rows["批次"]=f.name
            downloads.append((f.name+".csv",summarize(enrich(rows,sku_map,name_map)).to_csv(index=False).encode("utf-8-sig")))
        frames.append(rows)
        pages.extend(info)
    details=pd.concat(frames,ignore_index=True)
    for f in batch:C.put_metric("独立站拣货单",f.file_id,{"文件":f.name})
    if len(downloads)>1:O.pack(downloads,"Shopify分批拣货")
except Exception as e:
    st.error(f"{e}")
    stop_page()

rep = Report("独立站拣货单")
if details.empty:
    rep.stop("没有从 PDF 里识别到任何商品",
             "可能传成了 Label PDF、扫描件，或不是独立站的 Packing Slip。",
             fix="回 Shopify 后台重新导出 Packing Slip PDF 再传。")
    rep.render()
    stop_page()

enriched = enrich(details, sku_map, name_map)
summary = summarize(enriched)
orders = [o for o in enriched["Order #"].unique() if o]
total_raw = sum(p["raw_qty"] for p in pages)
total = int(enriched["Qty"].sum())

# ① 对账
bad_pages = [p for p in pages if p["raw_qty"] != p["parsed_qty"] or p["leftover"]]
if total_raw != total or bad_pages:
    rep.stop("对账不平：slip 上的件数和拣货单件数对不上",
             f"slip 上「X of Y」合计 **{total_raw}** 件，拣货单只算出 **{total}** 件。",
             fix="先按 slip 原件人工拣货；把 PDF 发给程序维护人排查。",
             detail=pd.DataFrame([{"slip页码": p["page"], "订单号": p["order"], "slip上件数": p["raw_qty"],
                                   "程序识别件数": p["parsed_qty"], "没读懂的文字": p["leftover"]}
                                  for p in bad_pages]))
else:
    rep.done("对账通过", f"slip {total_raw} 件 = 拣货单 {total} 件")
rep.done("订单", f"{len(orders)} 单 / {len(pages)} 页")

# ② 没写 SKU / SKU 不在图册 → 按款名匹配
fb = enriched[enriched["匹配方式"].str.contains("按款式名匹配")]
if len(fb):
    rep.check("slip 上没写 SKU（或 SKU 不在图册），程序按款式名匹配了",
              "款名能在图册里找到，所以已经算进拣货单，但请对一下款式和尺码是不是对的。",
              fix="拣货时照 slip 核对这几件；长期解决：让负责 Shopify 的同事给这些商品补上 SKU。",
              detail=fb[["Page", "Order #", "Slip Product Name", "Full SKU", "Size",
                         "Qty", "图册SKU", "库位"]].rename(columns={"Page": "slip页码"}))

# ③ 图册里找不到
nm = enriched[enriched["匹配方式"].str.startswith("未匹配")]
if len(nm):
    rep.check("图册里找不到的商品（SKU 和款名都对不上）",
              "这些件数已经算进拣货单，但没有库位、款名是 slip 上原样的。",
              fix="查一下是不是新款还没进图册、或款名改过；今天先按 slip 人工找货。",
              detail=nm[["Page", "Order #", "Slip Product Name", "Full SKU", "Size", "Qty"]]
              .rename(columns={"Page": "slip页码"}))

# ④ SKU 和款名指向不同 SKU
conflict = enriched[enriched["匹配方式"].str.contains("对应另一个 SKU")]
if len(conflict):
    rep.check("slip 的 SKU 和款名在图册里对应的不是同一个款",
              "拣货单按 **SKU** 走（SKU 优先），但有可能是 Shopify 上 SKU 填错了。",
              fix="打开 slip 对应页看图/款名，确认要拣哪一款；SKU 填错的话通知 Shopify 负责人改。",
              detail=conflict[["Page", "Order #", "Slip Product Name", "Full SKU", "Product Name"]]
              .rename(columns={"Page": "slip页码", "Product Name": "按SKU拣的款"}))

# ⑤ 缺库位
noloc = summary[summary["库位"] == "未识别库位"]
if len(noloc):
    rep.check("图册里有这个款、但「库位」是空的",
              "拣货单上这些行排在最后、标黄。",
              fix="今天先人工找货；然后在 Lark 产品图册里给这些款补上库位。",
              detail=noloc[["Product Name", "S", "M", "L", "Total"]])

# ⑥ 部分发货
partial = enriched[enriched["Qty"] < enriched["Ordered"]]
if len(partial):
    rep.check("部分发货的商品（slip 写的是「1 of 2」这种）",
              "客人买了多件，这次 slip 只发其中几件；拣货单按 **这次要发的件数** 算。",
              fix="确认剩下的件是否另有安排（缺货/分批发）。",
              detail=partial[["Page", "Order #", "Product Name", "Size", "Qty", "Ordered"]]
              .rename(columns={"Page": "slip页码", "Qty": "这次发", "Ordered": "客人买了"}))

# ⑦ 同一订单出现在不连续的页 → 可能重复导出
pg_by_order: Dict[str, List[int]] = {}
for p in pages:
    if p["order"]:
        pg_by_order.setdefault(p["order"], []).append(p["page"])
dup = [(o, ps) for o, ps in pg_by_order.items() if len(ps) > 1 and ps != list(range(ps[0], ps[0] + len(ps)))]
if dup:
    rep.check("同一个订单在 slip 里出现了不止一次",
              "可能是 slip 重复导出，拣货单会把这单的商品算两遍。",
              fix="确认 PDF 有没有重复页；有的话删掉重复页重新跑。",
              detail=pd.DataFrame([{"订单号": o, "出现在第几页": "、".join(map(str, ps))} for o, ps in dup]))

# 参考信息
special = summary[summary["库位"].isin(["无库位(特殊款)", "配件/B链（无库位）"])]
if len(special):
    rep.info("配件 / 赠品 / 特殊款（本来就没有库位）", f"{int(special['Total'].sum())} 件，已列在拣货单最后。",
             detail=special[["库位", "Product Name", "Total"]])
cont = [p for p in pages if p["continued"]]
if cont:
    rep.info("跨页订单", "这些页没有订单号，按上一页的订单号计算：第 " + "、".join(str(p["page"]) for p in cont) + " 页")
if len(cat_dups):
    rep.info("图册里同一个 SKU 出现多次且库位不同（程序取第一个有库位的）", detail=cat_dups.drop_duplicates())

rep.render()

# ── 结果 ──
c1, c2, c3 = st.columns(3)
c1.metric("总件数", total)
c2.metric("订单数", len(orders))
c3.metric("款式行数", len(summary))

c1.caption(f"SKU 直接匹配率 {enriched['匹配方式'].str.startswith('SKU匹配').mean():.1%}")
if len(nm):
    import difflib
    @st.fragment
    def manual_match():
        choices={}
        for idx,row in nm.iterrows():
            names=difflib.get_close_matches(norm_text(row["Slip Product Name"]),list(name_map),3,0.4)
            suggest=[name_map[k]["sku"] for k in names if name_map[k]["sku"] in sku_map]
            choices[idx]=st.selectbox(str(row["Slip Product Name"]),[""]+list(dict.fromkeys(suggest+sorted(sku_map))),key=f"match_{idx}",format_func=lambda k:k+" "+sku_map[k]["name"] if k else "选择 SKU")
        if st.button("生成手工核对版"):
            corrected=enriched.copy()
            for idx,k in choices.items():
                if k:
                    corrected.loc[idx,["Product Name","库位","图册SKU","匹配方式"]]=[sku_map[k]["name"],sku_map[k]["loc"],k,"人工核对"]
            st.caption("仅用于拣货，不改源订单或库存。")
            st.download_button("下载核对版",summarize(corrected).to_csv(index=False).encode("utf-8-sig"),file_name="核对版.csv",on_click="ignore")
    manual_match()
O.picking(summary,st.session_state["_job"]["id"])
checklist = rep.checklist_df()
d1, d2 = st.columns(2)
W.download(d1, "下载 Excel 拣货单", make_excel(summary, enriched, checklist),
                   file_name=f"独立站拣货单_{C.today()}.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", on_click="ignore", type="primary")
W.download(d2, "下载 CSV 拣货单", summary.to_csv(index=False).encode("utf-8-sig"),
                   file_name=f"独立站拣货单_{C.today()}.csv", on_click="ignore", mime="text/csv")

st.subheader("拣货单（按库位顺序）")
st.dataframe(summary, width="stretch", hide_index=True)
with st.expander("查看订单明细 / 每件是怎么匹配的"):
    st.dataframe(enriched, width="stretch", hide_index=True)
