# 今日工作台：接下来做哪一步 · 要回头看的（含跨程序对账、表格体检）· 搜索
# 右边两栏点右上角图标开合：今日文件（默认开）、表格体检
import re
from datetime import timedelta

import pandas as pd
import streamlit as st

import inv_rules as R
import nv_core as C
import nv_lark
import home_extras as X
import workflow as W

now = C.now_la()
T, Y = now.date(), now.date() - timedelta(days=1)
DAY = C.today()
PAGES = st.session_state.get("nv_pages", {})
WEEK = "一二三四五六日"[now.weekday()]
user = C.current_user()
log_today = C.runlog(DAY)


def step_state(title):
    return C.step_state(title, log_today)


events=W.notes()
states={t:W.state(t,events) for t in C.STEP_ORDER}
next_step=next((t for t in C.STEP_ORDER if states[t] not in W.END),None)

# ───────────────────────── 特殊订单预算 ─────────────────────────
tabs_today = C.tables_today()


def _special():
    if "库存表" not in tabs_today:
        return None
    inv_df = tabs_today["库存表"]["df"]
    if "SKU编码" not in inv_df.columns:
        return None
    num_cols = [c for c in inv_df.columns if c == "当前库存" or re.match(r"^\s*\d{1,2}/\d{1,2}\s*$", c)]
    inv = R.Inventory(inv_df, num_cols[-1] if num_cols else "SKU编码")
    tables = {k: (v["fname"], v["df"]) for k, v in tabs_today.items() if k in R.SPECIAL_SOURCES}
    return R.run_special(tables, T, Y, inv)


try:
    special = _special() if st.session_state.pop("_check_tables",False) else None
except Exception as e:  # noqa: BLE001
    special = None
    st.warning(f"用今天的表预算特殊订单时出错：{e}")

# ───────────────────────── 要回头看的 ─────────────────────────
# 每条：(级别, 气泡上的字, 标题, 说明, 去哪页)。级别 bad / warn / idle / ok 只管气泡颜色和排序。
alerts = []
latest_run = {}
for e in log_today:
    latest_run[e["tool"]] = e
tool_page = {t: title for title, m in C.PAGE_META.items() for t in m["tools"]}
for tool, e in latest_run.items():
    pg = tool_page.get(tool)
    if pg and states.get(pg) in W.END:
        continue
    who = f"{e['ts'][11:16]} {e['who']}"
    if e["status"] == "bad":
        alerts.append(("bad", "不能用", f"{pg or tool}：结果不能直接用", "；".join(e["titles"][:2]) + f" · {who}", pg))
    elif e["status"] == "warn":
        alerts.append(("warn", f"{e['n_check']} 项", f"{pg or tool}：{e['n_check']} 项要核对", "；".join(e["titles"][:3]) + f" · {who}", pg))

# 跨程序对账：拣货单 vs 库存扣减
pick, ded, shop = C.metrics("TK拣货单"), C.metrics("库存扣减中心"), C.metrics("独立站拣货单")
if ded:
    for md5, m in pick.items():
        if md5 not in ded:
            alerts.append(("warn", "要核对", f"「{m['文件']}」拣过货，但库存扣减没算它",
                           "这批单发出去了却没扣库存。去「库存核算」把它勾上重算。", "① 库存扣减中心"))
        elif m.get("件数") and ded[md5].get("件数") and int(m["件数"]) != int(ded[md5]["件数"]):
            alerts.append(("bad", "一定要改", f"「{m['文件']}」拣货 {m['件数']} 件，库存扣减算了 {ded[md5]['件数']} 件",
                           "同一份 List 两边件数不一样，先查清楚再粘回库存。", "① 库存扣减中心"))
    for md5, m in shop.items():
        if md5 not in ded:
            alerts.append(("warn", "要核对", f"「{m['文件']}」出过 Shopify 拣货单，但库存核算没算它",
                           "去「库存核算」把它勾上重算。", "① 库存扣减中心"))
    for md5, m in ded.items():
        if md5 not in pick and md5 not in shop:
            alerts.append(("idle", "提醒", f"「{m['文件']}」扣了库存，但今天没用它出过拣货单",
                           "如果是别人在别处出的拣货单可以忽略；否则确认这批单是不是今天发的。", None))
    if pick and all(md5 in ded for md5 in pick) and not any(a[0] == "bad" for a in alerts):
        alerts.append(("ok", "正常", "拣货单和库存扣减对上了", f"今天 {len(pick)} 份 TikTok List 都已扣库存，件数一致。", None))

if special:
    results, overview, missing = special
    todo = [f"{o['来源']} {o['取到几条']} 条" for o in overview if o.get("取到几条")]
    if todo and not step_state("① 库存扣减中心"):
        alerts.append(("idle", "提醒", "今天的特殊订单已经能算了", "、".join(todo) + "。打包完成后去「库存核算」。", "① 库存扣减中心"))
    marks = sum(len(r.marks) for r in results)
    if marks:
        alerts.append(("idle", "提醒", f"算完后要去 Lark 标记已处理：{marks} 条", "「库存核算」页里有逐条清单，不标的话下次会被重复算。",
                       "① 库存扣减中心"))
relay = C.latest("核算后库存")
if relay and step_state("① 库存扣减中心"):
    for t in ["② TK 后台库存上传", "③ 独立站库存上传"]:
        if not step_state(t):
            alerts.append(("idle", "提醒", f"「库存核算」已算好库存（{relay['at']:%H:%M}），「{W.name(t)}」还没做", "那一页会直接用「库存核算」的结果，不用再导出库存表。", t))
alerts.sort(key=lambda a: ("bad", "warn", "idle", "ok").index(a[0]))

probs = pd.DataFrame([p for r in special[0] for p in r.problems]) if special else pd.DataFrame()
files = C.files_today()
done = [t for t in C.STEP_ORDER if states[t] in W.END]
C.simple_header("今日概览",f"运营工作台　 /　 {T:%m 月 %d 日}　周{WEEK}　 ·　洛杉矶")
_, _, stock = X._stock_df()
low="—"
if stock is not None and "当前库存" in stock:
    low=int((pd.to_numeric(stock["当前库存"],errors="coerce")<=5).sum())
tasks=[e for e in latest_run.values() if e["status"]!="ok"]
n_issues=sum(len(W.remaining(e,events)) for e in tasks)
units=sum(int(v.get("件数") or 0) for v in pick.values())
orders={o for m in pick.values() for o in m.get("orders",[])}
C.kpis([(len(orders) or "—","TikTok 订单 · 已读批次"),(units if pick else "—","TikTok 拣货件数"),
        (n_issues,"待核对问题","warn" if n_issues else ""),(low,"库存 ≤ 5 的 SKU")])
with st.container(key="priority"):
    a,b=st.columns([3,1],vertical_alignment="center")
    if next_step:
        missing=[n for n,e,_ in C.needs_status(next_step) if not e]
        a.subheader(W.name(next_step)+"　·　"+states[next_step])
        a.write(("待准备　"+"、".join(missing)) if missing else C.PAGE_META[next_step]["makes"])
        b.page_link(PAGES[next_step],label="打开任务",icon=":material/arrow_forward:")
    else:
        a.subheader("今日任务已全部确认")
        b.page_link(PAGES["运行记录"],label="查看记录")
left,right=st.columns([1.45,1],gap="medium")
with left,st.container(border=True,key="day_tasks"):
    st.subheader(f"今日任务　{len(done)} / {len(states)}")
    st.progress(len(done)/len(states))
    for title, status in states.items():
        e=step_state(title)
        a,b=st.columns([1.6,1],vertical_alignment="center")
        a.page_link(PAGES[title],label=W.name(title),icon=C.NAV_ICON.get(title))
        color="green" if status in W.END else "red" if status=="无法完成" else "orange" if status in ("待核对","需要重算") else "gray"
        b.markdown(f":{color}-badge[{status}]")
        if e:
            a.caption(e["ts"][11:16]+"　"+e["who"])
with right,st.container(border=True,key="day_files"):
    st.subheader("今日文件")
    if not files and log_today:
        import nv_store
        st.warning("今天已有运行记录，但未恢复原件。请勿重复扣减库存。")
        if DAY in nv_store._archive_health:
            total,attached=nv_store._archive_health[DAY]
            st.caption(f"Lark 文件表可见 {total} 条历史记录，含附件 {attached} 条，今天匹配 0 条。请检查原件及应用写入权限。")
    import file_ui
    file_ui.upload()
    for f in files[:5]:
        st.caption(f"{f['at']:%H:%M}　{f['who']}　·　{f['name']}")
    st.page_link(PAGES["文件中心"],label=f"查看全部 {len(files)} 份及历史" if files else "查看历史文件",icon=":material/folder_open:")
    st.divider()
    st.markdown("**最近操作**")
    if not log_today: st.caption("今天还没有运行记录。")
    for e in reversed(log_today[-3:]):
        st.caption(f"{e['ts'][11:16]}　{e['who']}　·　{e['tool']}")
    st.page_link(PAGES["交接班"],label="查看交接",icon=":material/assignment_ind:")
C.sec("需要处理")
st.page_link(PAGES["异常中心"],label="分配负责人、查看处理进度",icon=":material/rule:")
def request_check():
    st.session_state["_check_tables"]=True
st.button("检查特殊订单与库存表",on_click=request_check,disabled="库存表" not in tabs_today)
_css = []
_bdg = ("font-size:12px;font-weight:700;width:68px;padding:2px 0;text-align:center;border-radius:99px;flex:none;line-height:1.5;")
_tone = {"bad": "background:var(--nv-bad);color:#fff", "warn": "background:var(--nv-warnbg);color:var(--nv-warn)",
         "idle": "background:var(--nv-chip);color:var(--nv-muted)", "ok": "background:var(--nv-okbg);color:var(--nv-ok)"}
import contextlib
with (st.container(key="nvlist_home") if (alerts or special) else contextlib.nullcontext()):
    for i, (lvl, badge, t, desc, pg) in enumerate(alerts):
        if pg and pg in PAGES:
            with st.container(key=f"nvhr_{i}"):
                st.page_link(PAGES[pg], label=t.replace("[", "［").replace("]", "］") + "  \n:small["
                             + desc.replace("[", "［").replace("]", "］") + "]")
            _css.append(f'.st-key-nvhr_{i} a::before{{content:"{C._css_str(badge)}";{_bdg}{_tone[lvl]}}}'
                        f'.st-key-nvhr_{i} a::after{{content:"chevron_right";font-family:"Material Symbols Rounded";font-size:20px;'
                        f'color:var(--nv-line2);font-feature-settings:"liga"}}')
        else:
            st.markdown(f"<div class='nv-lr'><div class='nv-lh' style='cursor:default'><span class='nv-bdg {lvl}'>{C.esc(badge)}</span>"
                        f"<span class='t'>{C.esc(t)}<br><span class='nv-s' style='font-weight:400'>{C.esc(desc)}</span></span></div></div>",
                        unsafe_allow_html=True)
    if special:
        if probs.empty:
            st.markdown("<div class='nv-lr'><div class='nv-lh' style='cursor:default'><span class='nv-bdg ok'>正常</span>"
                        "<span class='t'>表格体检：今天要算的记录都能对上库存表</span></div></div>", unsafe_allow_html=True)
        else:
            st.warning(f"{len(probs)} 条记录需要核对")
            st.dataframe(probs.astype(str),hide_index=True,width="stretch")
    elif not alerts:
        st.markdown("<div class='nv-fine'>" + C.mi('check_circle') + " 眼下没有要回头看的。传了文件、跑了程序之后，问题和提醒会出现在这里。</div>",
                    unsafe_allow_html=True)
st.markdown("<style>" + "".join(_css) + "</style>", unsafe_allow_html=True)

# ───────────────────────── 更多：低库存 · 交接班 · 对比 · 发群 ─────────────────────────
st.markdown("<div class='nv-h2'>更多<span class='nv-s'>低库存预警、交接班、和上个工作日比、发到 Lark 群</span></div>", unsafe_allow_html=True)
_t1, _t2, _t3, _t4 = st.tabs(["低库存预警", "交接班", "和上个工作日比", "发到 Lark 群"])
with _t1:
    X.low_stock()
with _t2:
    X.handoff(log_today)
with _t3:
    X.vs_yesterday(now, log_today)
with _t4:
    X.lark_alert(alerts, len(done), len(C.STEP_ORDER))

# ───────────────────────── 搜索 ─────────────────────────
C.sec("在今天的表里找")
q = st.text_input("搜索", placeholder="款名 / SKU / 订单号 / 达人名，比如 Golden Hour、NOJ046、5779…",
                  label_visibility="collapsed").strip()
if q:
    ql = q.lower()
    hit_any = False
    if special:
        mv = pd.DataFrame([m for r in special[0] for m in r.moves])
        if len(mv):
            m = mv[mv.astype(str).apply(lambda s: s.str.lower().str.contains(re.escape(ql))).any(axis=1)]
            if len(m):
                hit_any = True
                st.markdown(f"**今天特殊订单的加减里：{len(m)} 条**（正数加回，负数扣减）")
                st.dataframe(m.astype(str), hide_index=True, width="stretch")
    for k, v in tabs_today.items():
        df = v["df"]
        m = df[df.astype(str).apply(lambda s: s.str.lower().str.contains(re.escape(ql))).any(axis=1)]
        if len(m):
            hit_any = True
            keep = [c for c in m.columns if m[c].astype(str).str.strip().ne("").any()][:12]
            with st.expander(f"{C.FILE_KINDS[k]['short']}：{len(m)} 行", expanded=len(m) <= 5):
                st.dataframe(m[keep].head(200), width="stretch")
    if not hit_any:
        st.caption("今天的表里没找到。" + ("" if tabs_today else "（今天还没有任何表。）"))
else:
    C.hint("在今天所有的表和加减明细里找。")
