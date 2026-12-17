# 12-08：达人换货标注
#   达人单 slip + 达人换货统计表 → slip 上原款式画红叉、要发的款式标绿（款式 ｜ 库位 尺码），
#   高姐只看 slip 打包，不用再翻换货表；同时读出每个换货达人的 Tracking 后四位，买单人员复制回换货表。
#   规则都在 kol_exchange_rules.py；这里只管页面。
import fitz  # PyMuPDF
import pandas as pd
import streamlit as st
from nv_core import stop_page
import workflow as W
import operations as O

import kol_exchange_rules as K
import nv_core as C
from nv_report import Report

pdf_file = C.file_input("达人单 Slip", "达人单 Packing Slip PDF", key="kx_pdf", types=["pdf"])
csv_file = C.file_input("达人换货统计表", "达人换货统计表（Lark 导出 CSV）", key="kx_csv", types=["csv"])
cat_file = C.file_input("产品图册", "产品图册（可选：表里「发货库位」没写时用它补）", key="kx_cat", types=["csv"], optional=True)
C.hint("按<b>达人Handle</b>（slip 上的 Buyer ID）找到那一单：slip 上<b>原款式那几行画红叉</b>，"
       "空白处<b>标绿写要发的款式 ｜ 库位 尺码</b>（表里「发货款式」列了几款就写几行，打包只看绿色）。"
       "对不上的不乱划，贴橙色「请核对」。")

if not (pdf_file and csv_file) or not C.run_button("开始标注达人换货"):
    stop_page()

raw_df = pd.read_csv(csv_file, dtype=str).fillna("")
try:
    table = K.read_table(raw_df)
except ValueError as e:
    st.error(str(e))
    stop_page()
if table.empty:
    st.warning("换货表里没有内容。")
    stop_page()

cat_locs = {}
if cat_file is not None:
    try:
        cat_locs = K.catalog_locations(pd.read_csv(cat_file, dtype=str, encoding="utf-8-sig", keep_default_na=False)
                                       .rename(columns=lambda c: str(c).strip()))
    except Exception:  # noqa: BLE001
        cat_locs = {}

with st.spinner("正在匹配并标注…"):
    pdf_out, res, info = K.run(pdf_file.getvalue(), table, catalog_locs=cat_locs)

chk = res[res["状态"].str.startswith("⚠️")]
none = res[res["状态"].str.startswith("➖")]
skip = res[res["状态"].str.startswith("ℹ️")]
show = ["状态", "表第几行", "达人Handle", "slip页码", "Tracking后四位", "需要核对的地方", "原款式（划掉）", "按此发货（标绿）"]

nvr = Report("达人换货标注")
if len(chk):
    nvr.check("这些换货要核对一下", "slip 对应页已贴橙色「请核对」。", detail=chk[show].reset_index(drop=True),
              fix="看「需要核对的地方」：表写错了就回 Lark 改对再跑一次；确认没问题就按绿色发。")
if info["no_oid"]:
    nvr.check(f"slip 有 {len(info['no_oid'])} 页读不到 Order ID", "这几页程序没法匹配。",
              detail=pd.DataFrame({"slip页码": info["no_oid"]}), fix="确认传的是 TikTok 导出的 slip 原件。")
nvr.done("已标注", f"{int(res['状态'].str.contains('已标注').sum())} 单换货（原款画叉 + 标绿）")
nvr.done("slip", f"{info['n_pages']} 页 / {info['n_orders']} 单")
if info.get("n_from_catalog"):
    nvr.info(f"换货表没写库位的 {info['n_from_catalog']} 款，已按产品图册补上",
             "slip 上这几款的库位后面写着「（图册）」。想以后不用补，可以在 Lark 换货表把「发货库位」填上。")
if len(none):
    nvr.info(f"换货表里有、但这批 slip 里没有的达人：{len(none)} 个", "多半是之前批次的记录，或这个达人的单不在这份 slip 里。",
             detail=none[["表第几行", "达人Handle", "按此发货（标绿）"]].reset_index(drop=True))
if len(skip):
    nvr.info(f"同一达人表里有几行，只用了日期最新的那行：跳过 {len(skip)} 行", "",
             detail=skip[["表第几行", "达人Handle"]].reset_index(drop=True))
stock=C.latest("库存表")
if stock:
    st.caption("换货备货检查 · "+stock["name"]+" · 仅参考打包前账面库存，不扣库存。")
    try:
        shortages=O.exchange_stock(table,res.loc[res["slip页码"].fillna("").astype(str).ne(""),"表第几行"],C._csv_df(stock["raw"]))
        if not shortages.empty:
            nvr.check("部分换货款库存不足或无法确认",detail=shortages,fix="请核对库存、尺码及重复 SKU 后再打包。")
    except (KeyError,ValueError,TypeError):
        nvr.check("无法读取换货库存",fix="请检查库存表的 SKU编码、产品名称和当前库存列。")
else:
    st.caption("今天还没有库存表，未核对换货款库存。")
nvr.render()
O.compare_slips(res[show],pdf_file.getvalue(),pdf_out,"达人")
repeat=res[res["达人Handle"].duplicated(keep=False)]
if len(repeat):
    st.warning("同一达人对应多行，请核对订单。")
    st.dataframe(repeat[show],hide_index=True)
st.caption(f"未取得 Tracking 后四位 {res['Tracking后四位'].fillna('').eq('').sum()} 行")

c1, c2 = st.columns(2)
W.download(c1, "下载标注后的 slip PDF", data=pdf_out, file_name=f"达人单slip_换货已标注_{C.today()}.pdf",
                   mime="application/pdf", on_click="ignore", type="primary")
W.download(c2, "下载核对清单 CSV", data=res.to_csv(index=False).encode("utf-8-sig"),
                   file_name=f"达人换货_核对清单_{C.today()}.csv", on_click="ignore", mime="text/csv")

# ── 给买单人员：Tracking 后四位 ──
C.sec("Tracking 后四位（复制回换货表）")
C.hint("按换货表导出的行顺序排，<b>一行对一行</b>：在 Lark「Tracking ID (Last 4 digital)」列第一格粘贴即可（找不到的留空行）。"
       "打包完记得在表里勾「是否打包」。")
t4 = res[["表第几行", "达人Handle", "Tracking后四位", "表里原来的后四位", "状态"]]
C.copy_button("\n".join(t4["Tracking后四位"].fillna("")), "复制 Tracking 后四位（整列）", key="kx_copy_t4", primary=True)
st.dataframe(t4, hide_index=True, width="stretch")

# ── 预览 ──
# 12-11：只画「需核对」的页（以前每页都画 2.5 倍大图，单多时卡）；其余的挑一页看
if info["stamped_pages"]:
    st.markdown("---")
    st.subheader(f"已标注的页面预览（共 {len(info['stamped_pages'])} 页）")
    by_page = {}
    for _, r in res.iterrows():
        for p in str(r["slip页码"]).split("、"):
            if p:
                by_page.setdefault(int(p) - 1, []).append(r)

    def _warn(p):
        return any(str(r["状态"]).startswith("⚠️") for r in by_page.get(p, []))

    def _title(p):
        who = "、".join(r["达人Handle"] for r in by_page.get(p, []))
        return f"第 {p + 1} 页　{who}　{'⚠️ 需核对' if _warn(p) else '✅'}"

    warn_pages = [p for p in info["stamped_pages"] if _warn(p)]
    rest_pages = [p for p in info["stamped_pages"] if not _warn(p)]
    if warn_pages:
        C.hint(f"下面先列出 <b>{len(warn_pages)} 页需核对</b>的；其余 {len(rest_pages)} 页在最下面挑着看。", fold=False)
    for p in warn_pages:
        with st.expander(_title(p), expanded=True):
            st.image(C.pdf_page_png(pdf_out, p), width="stretch")
    if rest_pages:
        @st.fragment
        def preview_page():
            _pick = st.selectbox(f"看其它页（{len(rest_pages)} 页）", [None] + rest_pages, key="kx_prev_pick",
                                 format_func=lambda i: "— 选一页 —" if i is None else _title(i))
            if _pick is not None:
                st.image(C.pdf_page_png(pdf_out, _pick), width="stretch")

        preview_page()
