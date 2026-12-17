# 12-08：链接排序（每周链接维护）
#   传 Lark 产品图册 + TikTok All order → 5 条总链接各自该挂哪些款、按什么顺序。
#   Best Seller 每月多传一份全年 All order，生成「年度存档」Excel；之后每周把存档一起传上来。
#   规则都在 link_sort_rules.py；这里只管页面。
from datetime import date

import pandas as pd
import streamlit as st
from nv_core import stop_page
import workflow as W
import ranking_ui

import link_sort_rules as L
import nv_core as C
from nv_report import Report

top = st.container()        # 结果卡放最上面，算完再填

cat_file = C.file_input("产品图册", "产品图册（Lark 导出 CSV）", key="ls_cat", types=["csv", "xlsx"])
ord_file = C.file_input("TikTok 订单表", "TikTok All order（近 30 天；每月做 Best Seller 年度榜时传全年的）", key="ls_ord",
                        types=["csv", "xlsx"])
more = st.file_uploader("再加几份订单表（可选：分批导出的，一起算，重复的行只算一次）", type=["csv", "xlsx"],
                        accept_multiple_files=True, key="ls_more")
run = st.date_input("运行日（洛杉矶）", value=C.now_la().date(), key="ls_run", format="YYYY/MM/DD",
                    help="最近 7 天 = 运行日前一天往前数 7 天。补跑上周的就改成当时的日期。")
C.hint("只算 TikTok 订单；排除取消单、整单 0 元的达人样品单、0 元赠品行。"
       "能入选 = 美甲款且「主推中 / 在售中」，待下架按各链接规则；待上架、已下架不入选。")

if not (cat_file and ord_file):
    stop_page()

mode = st.radio("这次是", ["每周更新（用年度存档）", "每月更新（传的是全年 All order，重建年度榜）"], key="ls_bs_mode",
                horizontal=True)
monthly = mode.startswith("每月")
archive = None
if not monthly:
    af = st.file_uploader("年度存档 Excel（上次每月更新时下载的）", type=["xlsx"], key="ls_bs_arc")

c1, c2 = st.columns([1, 2])
auth = c1.checkbox("本次已授权：不足 100 款时从销量第 51 名起补足", key="ls_dw_auth")
who = c2.text_input("授权人", key="ls_dw_who", disabled=not auth)
if auth and not who.strip():
    st.warning("填上授权人才会补足。")

if not C.run_button("生成链接排序", 运行日=run,模式=mode,授权人=who):
    stop_page()
if not monthly:
    if af is not None:
        try:
            archive = L.read_archive(af.getvalue())
        except ValueError as e:
            st.error(str(e))

try:
    catalog = L.load_catalog(L.read_table(cat_file.getvalue(), cat_file.name))
    tables = [(ord_file.name, L.read_table(ord_file.getvalue(), ord_file.name))]
    for f in more or []:
        tables.append((f.name, L.read_table(f.getvalue(), f.name)))
    orders = L.load_orders(tables, catalog)
except ValueError as e:
    st.error(str(e))
    stop_page()

if orders.first_day is None:
    st.error("订单表里没有有效订单（全是取消单或 0 元单？）。")
    stop_page()

today = run if isinstance(run, date) else C.now_la().date()
results = {}
SHEETS = {"Best Seller": ["Best Seller最终25款"], "Dreamwear": ["Dreamwear 排序表"], "Top Trend": ["Top Trend 排序表"],
          "New Drop": ["New Drop 排序表"],
          "LIVE POP UP SALE & Last chance": ["LIVE POP UP SALE 排序表", "Last chance 排序表"]}
TAB_NAMES = ["Best Seller", "Dreamwear", "Top Trend", "New Drop", "LIVE POP UP & Last chance"]


def show(res: L.Result, key: str):
    tone = "ok" if res.status == "已生成" else "warn"
    st.markdown(f"{C.chip(res.status, tone)}　共 <b>{len(res.table)}</b> 款", unsafe_allow_html=True)
    for title, df in res.checks:
        if df is None or df.empty:
            st.warning(title)
        else:
            with st.expander(f"⚠️ {title}（{len(df)}）"):
                st.dataframe(df, hide_index=True, width="stretch")
    W.download(st, f"下载 {res.link} 排序 Excel", data=L.to_xlsx(res, SHEETS[res.link]),
                       file_name=f"{res.link.replace(' & ', '_').replace(' ', '_')}_排序_{today:%Y%m%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary",
                       on_click="ignore", key=f"ls_dl_{key}")
    sty = res.table.style.format(precision=2)
    if res.highlight_col and res.highlight_col in res.table.columns:
        sty = sty.apply(lambda r: ["background-color:#FFF2CC" if r[res.highlight_col] == res.highlight_val else ""
                                         for _ in r], axis=1)
    st.dataframe(sty, hide_index=True, width="stretch", height=min(38 + 35 * len(res.table), 720))
    for name, df in res.extra.items():
        if name in ("每周 Top 10",):
            continue
        with st.expander(f"{name}（{len(df)}）"):
            st.dataframe(df, hide_index=True, width="stretch")
    with st.expander("拖动调序、锁定位置与上次对比"):
        ranking_ui.adjust(res,key,SHEETS[res.link],st.session_state["_job"]["id"])
    with st.expander("核对说明"):
        st.dataframe(pd.DataFrame([("状态", res.status)] + res.notes, columns=["项目", "内容"]),
                     hide_index=True, width="stretch")


ranking_ui.analysis(catalog,orders,today,L.read_table(cat_file.getvalue(),cat_file.name))
tabs = st.tabs(TAB_NAMES)

with tabs[0]:
    res, new_arc = L.best_seller(catalog, orders, today, archive=archive, monthly=monthly)
    results["Best Seller"] = res
    if new_arc is not None:
        C.hint(f"年度榜已按全年订单重建（{C.esc(new_arc.meta['年度范围'])}）。"
               "<b>下载年度存档保存好</b>，下个月更新前每周做 Best Seller 都要把它一起传上来。", fold=False)
        W.download(st, "下载年度存档 Excel", data=L.archive_to_xlsx(new_arc),
                           file_name=f"BestSeller_年度存档_{today:%Y%m%d}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", on_click="ignore", key="ls_bs_arc_dl")
    show(res, "bs")

with tabs[1]:
    results["Dreamwear"] = L.dreamwear(catalog, orders, today, authorized=bool(auth and who.strip()),
                                       approver=who.strip())
    show(results["Dreamwear"], "dw")

with tabs[2]:
    results["Top Trend"] = L.top_trend(catalog, orders, today)
    show(results["Top Trend"], "tt")

with tabs[3]:
    results["New Drop"] = L.new_drop(catalog, orders, today)
    show(results["New Drop"], "nd")

with tabs[4]:
    C.hint("两条链接用同一个顺序。前段 = 待下架款按最近 7 天销量；后段 = 其余加入 Secret Collection 的款，按图册行序。")
    results["LIVE POP UP SALE & Last chance"] = L.live_popup(catalog, orders, today)
    show(results["LIVE POP UP SALE & Last chance"], "lp")

# ── 结果卡 + 要处理的事（放在最上面）──
with top:
    nvr = Report("链接排序")
    nvr.verdict = "5 条链接排好了"
    fresh = L.new_styles_this_week(catalog, today)
    if fresh:
        nvr.check(f"本周有 {len(fresh)} 款新款，记得更新 Promotion", "、".join(s.name for s in fresh),
                  detail=pd.DataFrame([{"款式": s.name, "SKU": s.key, "上架时间": s.launch_raw, "上架状态": s.status}
                                       for s in fresh]), fix="去后台把新款加进 Promotion。")
    for link, res in results.items():
        if res.status != "已生成":
            nvr.check(f"{link}：{res.status}", "；".join(t for t, _ in res.checks), fix="点开下面这条链接的栏看明细。")
    miss = L.missing_styles(orders)
    if len(miss):
        nvr.check(f"订单里有 {len(miss)} 个款号图册里没有，销量没算进排名", detail=miss,
                  fix="图册漏了这款就去 Lark 补上再导出；是盲盒 / 套装之类的就不用管。")
    if len(catalog.issues):
        nvr.check(f"图册有 {len(catalog.issues)} 处要看一下", detail=catalog.issues, fix="去 Lark 产品图册改对再导出。")
    nvr.done("订单", f"{orders.first_day:%m/%d}–{orders.last_day:%m/%d}，有效 {orders.stats['used']} 行"
                   f"（排除取消 {orders.stats['cancel']}、达人样品 {orders.stats['sample']}、赠品行 {orders.stats['zero_line']}）")
    nvr.done("各链接款数", "，".join(f"{k} {len(v.table)}" for k, v in results.items()))
    nvr.render()
