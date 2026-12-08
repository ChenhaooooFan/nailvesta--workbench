# 12-08：达人换货标注
#   达人单 slip + 达人换货统计表 → slip 上原款式画红叉、要发的款式标绿（款式 ｜ 库位 尺码），
#   高姐只看 slip 打包，不用再翻换货表；同时读出每个换货达人的 Tracking 后四位，买单人员复制回换货表。
#   规则都在 kol_exchange_rules.py；这里只管页面。
import fitz  # PyMuPDF
import pandas as pd
import streamlit as st

import kol_exchange_rules as K
import nv_core as C
from nv_report import Report

pdf_file = C.file_input("达人单 Slip", "达人单 Packing Slip PDF", key="kx_pdf", types=["pdf"])
csv_file = C.file_input("达人换货统计表", "达人换货统计表（Lark 导出 CSV）", key="kx_csv", types=["csv"])
C.hint("按<b>达人Handle</b>（slip 上的 Buyer ID）找到那一单：slip 上<b>原款式那几行画红叉</b>，"
       "空白处<b>标绿写要发的款式 ｜ 库位 尺码</b>（表里「发货款式」列了几款就写几行，打包只看绿色）。"
       "对不上的不乱划，贴橙色「请核对」。")

if not (pdf_file and csv_file):
    st.stop()

raw_df = pd.read_csv(csv_file, dtype=str).fillna("")
try:
    table = K.read_table(raw_df)
except ValueError as e:
    st.error(str(e))
    st.stop()
if table.empty:
    st.warning("换货表里没有内容。")
    st.stop()

with st.spinner("正在匹配并标注…"):
    pdf_out, res, info = K.run(pdf_file.getvalue(), table)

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
if len(none):
    nvr.info(f"换货表里有、但这批 slip 里没有的达人：{len(none)} 个", "多半是之前批次的记录，或这个达人的单不在这份 slip 里。",
             detail=none[["表第几行", "达人Handle", "按此发货（标绿）"]].reset_index(drop=True))
if len(skip):
    nvr.info(f"同一达人表里有几行，只用了日期最新的那行：跳过 {len(skip)} 行", "",
             detail=skip[["表第几行", "达人Handle"]].reset_index(drop=True))
nvr.render()

c1, c2 = st.columns(2)
c1.download_button("下载标注后的 slip PDF", data=pdf_out, file_name=f"达人单slip_换货已标注_{C.today()}.pdf",
                   mime="application/pdf", type="primary")
c2.download_button("下载核对清单 CSV", data=res.to_csv(index=False).encode("utf-8-sig"),
                   file_name=f"达人换货_核对清单_{C.today()}.csv", mime="text/csv")

# ── 给买单人员：Tracking 后四位 ──
C.sec("Tracking 后四位（复制回换货表）")
C.hint("按换货表导出的行顺序排，<b>一行对一行</b>：在 Lark「Tracking ID (Last 4 digital)」列第一格粘贴即可（找不到的留空行）。"
       "打包完记得在表里勾「是否打包」。")
t4 = res[["表第几行", "达人Handle", "Tracking后四位", "表里原来的后四位", "状态"]]
C.copy_button("\n".join(t4["Tracking后四位"].fillna("")), "复制 Tracking 后四位（整列）", key="kx_copy_t4", primary=True)
st.dataframe(t4, hide_index=True, width="stretch")

# ── 预览 ──
if info["stamped_pages"]:
    st.markdown("---")
    st.subheader(f"已标注的页面预览（共 {len(info['stamped_pages'])} 页）")
    by_page = {}
    for _, r in res.iterrows():
        for p in str(r["slip页码"]).split("、"):
            if p:
                by_page.setdefault(int(p) - 1, []).append(r)
    doc = fitz.open(stream=pdf_out, filetype="pdf")
    for p in info["stamped_pages"]:
        rows = by_page.get(p, [])
        warn = any(str(r["状态"]).startswith("⚠️") for r in rows)
        who = "、".join(r["达人Handle"] for r in rows)
        with st.expander(f"第 {p + 1} 页　{who}　{'⚠️ 需核对' if warn else '✅'}", expanded=warn):
            pix = doc[p].get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False)
            st.image(pix.tobytes("png"), width="stretch")
    doc.close()
