# 满额赠品标注（12/08 新加）：TikTok 订单满额送卸甲笔。
#   slip PDF + TikTok 订单表 → 判定每一单送不送 → 在 slip 上贴标签（右上角，Tracking 那一行右边）
#   规则写在 gift_rules.py 最上面；活动日期 / 门槛 / 赠品名在页面「活动设置」里改，下一次活动不用改代码。
#   跟黑五那套的区别：不分直播 / 非直播、只有一档；实付一律 = Order Amount − 运费（含税）；
#   合包（同物流单号）按包裹合计算、够了送 1 支；订单表里没有的、金额对不上的 → 不猜，贴橙色「请核对」。
import os
from datetime import date
from decimal import Decimal

import pandas as pd
import streamlit as st

import gift_rules as G
import nv_core as C
from nv_report import Report

_HERE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(_HERE, "NotoSansSC-Regular.ttf")

# ── 活动设置 ──────────────────────────────────────────────
_d = G.Campaign()
with st.expander(f"活动设置：{_d.describe()}", expanded=False):
    c1, c2, c3, c4 = st.columns(4)
    start = c1.date_input("开始（含）", _d.start, key="gp_start")
    end = c2.date_input("结束（含）", _d.end, key="gp_end")
    th = c3.number_input("门槛 $（含税不含运费，等于也送）", value=float(_d.threshold), step=1.0, format="%.2f", key="gp_th")
    gift = c4.text_input("送什么", _d.gift, key="gp_gift")
    C.hint("下一次活动只改这里。日期按洛杉矶时间、TikTok 订单表的 Created Time 算。")
camp = G.Campaign(start=start, end=end, threshold=Decimal(f"{th:.2f}"), gift=gift.strip() or _d.gift)

pdf_file = C.file_input("TikTok Slip", "TikTok Packing Slip PDF", key="gp_pdf", types=["pdf"])
ord_file = C.file_input("TikTok 订单表", "TikTok 订单导出表（All orders）", key="gp_orders", types=["csv", "xlsx"])
more = st.file_uploader("还有别的订单表就一起传（可选，可多份）", type=["csv", "xlsx"], accept_multiple_files=True,
                        key="gp_more")
C.hint("为什么要订单表：slip 上印的是原价，没有实付和运费。订单表的时间范围要盖住这批 slip 的下单日期，多拉几天没关系。<br>"
       "仓库只打一份 PDF：满额标签贴在<b>右上角</b>，B4 赠品贴在<b>页面下面</b>，不会叠在一起。"
       "先跑 B4，再把 B4 下载的 PDF 在上面「传一份新的…」传进来就行。")

if not (pdf_file and ord_file):
    st.stop()

pdf_bytes = pdf_file.getvalue()
nvr = Report("满额赠品标注")

# ── 读订单表 ──────────────────────────────────────────────
frames = []
for f in [ord_file] + list(more or []):
    try:
        df = G.read_table(f.getvalue(), getattr(f, "name", ""))
    except Exception as e:  # noqa: BLE001
        nvr.stop(f"订单表读不了：{getattr(f, 'name', '')}", str(e), fix="从 TikTok 后台重新导出，直接上传，不要用 Excel 另存。")
        continue
    if not G.is_order_export(df.columns):
        nvr.stop(f"这份不像 TikTok 订单表：{getattr(f, 'name', '')}",
                 f"要有 Order ID、Order Amount、Shipping Fee After Discount、Created Time 这几列。现在的列：{list(df.columns)[:12]}…",
                 fix="TikTok 后台 → 订单 → 导出（All orders）。")
        continue
    frames.append(df)
if not frames:
    nvr.render()
    st.stop()
try:
    orders = G.parse_orders(frames)
except ValueError as e:
    nvr.stop("订单表少了要用的列", str(e), fix="TikTok 后台 → 订单 → 导出（All orders），不要删列。")
    nvr.render()
    st.stop()

# ── 读 slip ───────────────────────────────────────────────
with st.spinner("读 slip、判定、贴标签…"):
    slip, pages_no_oid, n_pages = G.parse_slip(pdf_bytes)
    import fitz
    _doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    already = [i + 1 for i, p in enumerate(_doc)
               if any(k in p.get_text() for k in ("满额赠：", "？请核对", "？合包合计达标", "？订单表里没这单"))]
    _doc.close()
    if already:
        nvr.stop(f"这份 slip 已经贴过满额赠品标签（第 {'、'.join(map(str, already[:10]))} 页…）",
                 "再贴一次会叠两层。", fix="在上面换成没贴过的原始 slip（或 B4 程序下载的那份）。")
        nvr.render()
        st.stop()
    dec = G.decide(slip, orders, camp)
    out_pdf = G.annotate(pdf_bytes, slip, dec, FONT)

res = G.result_rows(slip, orders, dec)
n_send = int((res["结论"] == G.SEND).sum())
n_chk = int((res["结论"] == G.CHECK).sum())
n_no = int((res["结论"] == G.NO).sum())
show = ["slip页码", "买家 Handle", "Order ID", "下单时间（洛杉矶）", "实付（含税不含运费）", "原因", "同包裹的其它订单"]

if n_chk:
    nvr.check("这些单程序没法定，slip 上贴了橙色「请核对」",
              "订单表里找不到、同一单几行写得不一样，或者读不到下单时间。",
              detail=res[res["结论"] == G.CHECK][show].reset_index(drop=True),
              fix="按「原因」处理：订单表没盖住就重新导出更长的时间段再跑；其它的去 TikTok 后台看这一单，送的话在 slip 上手写。")
bad = [o for o in orders.values() if o.oid in slip and o.problems]
if bad:
    nvr.check("订单表里有几单数据对不上", "同一单的几行商品写了不一样的金额 / 时间 / 状态，这几单没自动判，slip 上贴了橙色「请核对」。",
              detail=pd.DataFrame([{"Order ID": o.oid, "问题": "；".join(o.problems)} for o in bad]),
              fix="去 TikTok 后台看这一单的实付和运费。")
if pages_no_oid:
    nvr.check(f"slip 有 {len(pages_no_oid)} 页读不到 Order ID", "这几页没判，也没贴标签。",
              detail=pd.DataFrame({"slip页码": pages_no_oid}), fix="确认传的是 TikTok 导出的 slip 原件，这几页人工对一下。")
canc = res[(res["订单状态"].str.lower().str.contains("cancel")) & res["订单状态"].astype(bool)]
if len(canc):
    nvr.check("slip 里有已取消的订单", "取消的单不送，也不该发货。", detail=canc[show].reset_index(drop=True),
              fix="确认这几单是不是真的不用发。", level="idle")

n_pens = sum(1 for d in dec.values() if d.verdict == G.SEND and d.label)
nvr.done(f"送{camp.gift}", f"{n_pens} 支（{n_send} 单，合包的一个包裹只送 1 支；slip 右上角已贴蓝色「满额赠：{camp.gift}」）")
nvr.done("slip", f"{n_pages} 页 / {len(slip)} 单")
in_win = res["下单时间（洛杉矶）"].str[:10].between(f"{camp.start:%Y-%m-%d}", f"{camp.end:%Y-%m-%d}")
nvr.info(f"不送：{n_no} 单", f"活动期内没到 ${camp.threshold} 的 {int(((res['结论'] == G.NO) & in_win).sum())} 单，"
         f"活动期外 {int(((res['结论'] == G.NO) & ~in_win).sum())} 单。",
         detail=res[res["结论"] == G.NO][show].reset_index(drop=True))
others = G.outside_slip(orders, slip, camp)
if others:
    nvr.info(f"订单表里达标、但这批 slip 没有的：{len(others)} 单", "多半是别的批次。最后一批打完对一下，别漏。",
             detail=pd.DataFrame([{"Order ID": o.oid, "买家 Handle": o.buyer,
                                   "下单时间（洛杉矶）": f"{o.created:%Y-%m-%d %H:%M}", "实付（含税不含运费）": float(o.paid),
                                   "订单状态": o.status} for o in others]))
nvr.verdict = f"送 {n_pens} 支{camp.gift}" + (f"，{n_chk} 单要你核对" if n_chk else "")
nvr.render()

c1, c2 = st.columns(2)
base = os.path.splitext(getattr(pdf_file, "name", "packing_slip"))[0]
c1.download_button("下载贴好标签的 slip PDF", data=out_pdf, file_name=f"{base}_满额赠品.pdf",
                   mime="application/pdf", type="primary")
c2.download_button("下载核对表 Excel（每单一行）", data=G.to_excel(res, camp),
                   file_name=f"满额赠品核对_{C.today()}.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

st.subheader(f"送{camp.gift}：{n_send} 单")
st.dataframe(res[res["结论"] == G.SEND][show], hide_index=True, width="stretch")

# ── 预览 ─────────────────────────────────────────────────
labelled = sorted({slip[o].stamp_page for o, d in dec.items() if d.label})
if labelled:
    with st.expander(f"贴了标签的页面预览（{len(labelled)} 页）"):
        doc2 = fitz.open(stream=out_pdf, filetype="pdf")
        oid_of = {slip[o].stamp_page: o for o in slip}
        for p in labelled[:60]:
            d = dec[oid_of[p]]
            st.markdown(f"**第 {p + 1} 页** · {d.verdict} · {d.reason}")
            pix = doc2[p].get_pixmap(matrix=fitz.Matrix(1.6, 1.6), clip=fitz.Rect(0, 0, doc2[p].rect.width, 90))
            st.image(pix.tobytes("png"), width="stretch")
        if len(labelled) > 60:
            st.caption(f"只显示前 60 页，其余 {len(labelled) - 60} 页在下载的 PDF 里。")
        doc2.close()
