# 今日工作台：下一步 · 今天的流程 · 要你动手（含跨程序对账）· 今日文件 · 表格体检 · 搜索
import re
from datetime import timedelta

import pandas as pd
import streamlit as st

import inv_rules as R
import nv_core as C
import nv_lark

now = C.now_la()
T, Y = now.date(), now.date() - timedelta(days=1)
DAY = C.today()
PAGES = st.session_state.get("nv_pages", {})
WEEK = "一二三四五六日"[now.weekday()]
user = C.current_user()
log_today = C.runlog(DAY)


def step_state(title):
    tools = C.PAGE_META[title]["tools"]
    hits = [e for e in log_today if e["tool"] in tools]
    return hits[-1] if hits else None


next_step = next((t for t in C.STEP_ORDER if not step_state(t)), None)

# ───────────────────────── 页头 ─────────────────────────
greet = "早上好" if now.hour < 12 else "下午好" if now.hour < 18 else "晚上好"
c1, c2 = st.columns([5, 1.6], vertical_alignment="bottom")
c1.markdown(f"<div class='nv-crumb'>中台工作台 › <b>今日工作台</b></div>"
            f"<div class='nv-title'><span class='t'>{greet}{('，' + user) if user else ''}</span>"
            f"<span class='nv-badge'>洛杉矶 {now:%m/%d} 周{WEEK} {now:%H:%M}</span></div>"
            f"<div class='nv-meta'>昨天 = {Y:%m/%d}（达人换货、深达水单按昨天算）</div>", unsafe_allow_html=True)
if next_step and next_step in PAGES:
    c2.markdown("<div class='nv-next-l'>下一步</div>", unsafe_allow_html=True)
    c2.page_link(PAGES[next_step], label=next_step, icon="➡️")
elif not next_step:
    c2.markdown(C.chip(f"今天 {len(C.STEP_ORDER)} 步都做完了 ✓", "ok"), unsafe_allow_html=True)
if not user:
    if nv_lark.configured():
        C.hint("👈 先点左边栏的「用 Lark 登录」，运行记录才知道是谁做的。")
    else:
        C.hint("👈 先在左下角填上你的名字，运行记录才知道是谁做的。")
st.divider()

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
    special = _special()
except Exception as e:  # noqa: BLE001
    special = None
    st.warning(f"用今天的表预算特殊订单时出错：{e}")

# ───────────────────────── 要你动手 ─────────────────────────
alerts = []  # (级别, 标题, 说明, 去哪页)
latest_run = {}
for e in log_today:
    latest_run[e["tool"]] = e
tool_page = {t: title for title, m in C.PAGE_META.items() for t in m["tools"]}
for tool, e in latest_run.items():
    pg = tool_page.get(tool)
    if e["status"] == "bad":
        alerts.append(("bad", f"{pg or tool}：结果不能直接用", f"{e['ts'][11:16]} {e['who']}　" + "；".join(e["titles"][:2]), pg))
    elif e["status"] == "warn":
        alerts.append(("warn", f"{pg or tool}：{e['n_check']} 项要核对", "；".join(e["titles"][:3]), pg))

# 跨程序对账：拣货单 vs 库存扣减
pick, ded, shop = C.metrics("TK拣货单"), C.metrics("库存扣减中心"), C.metrics("独立站拣货单")
if ded:
    for md5, m in pick.items():
        if md5 not in ded:
            alerts.append(("warn", f"「{m['文件']}」拣过货，但库存扣减没算它",
                           "这批单发出去了却没扣库存。去 ① 库存扣减中心把它勾上重算。", "① 库存扣减中心"))
        elif m.get("件数") and ded[md5].get("件数") and int(m["件数"]) != int(ded[md5]["件数"]):
            alerts.append(("bad", f"「{m['文件']}」拣货 {m['件数']} 件，库存扣减算了 {ded[md5]['件数']} 件",
                           "同一份 List 两边件数不一样，先查清楚再粘回库存。", "① 库存扣减中心"))
    for md5, m in shop.items():
        if md5 not in ded:
            alerts.append(("warn", f"「{m['文件']}」出过独立站拣货单，但库存扣减没算它",
                           "去 ① 库存扣减中心把它勾上重算。", "① 库存扣减中心"))
    for md5, m in ded.items():
        if md5 not in pick and md5 not in shop:
            alerts.append(("info", f"「{m['文件']}」扣了库存，但今天没用它出过拣货单",
                           "如果是别人在别处出的拣货单可以忽略；否则确认这批单是不是今天发的。", None))
    if pick and all(md5 in ded for md5 in pick) and not any(a[0] == "bad" for a in alerts):
        alerts.append(("ok", "拣货单和库存扣减对上了", f"今天 {len(pick)} 份 TikTok List 都已扣库存，件数一致。", None))

if special:
    results, overview, missing = special
    todo = [f"{o['来源']} {o['取到几条']} 条" for o in overview if o.get("取到几条")]
    if todo and not step_state("① 库存扣减中心"):
        alerts.append(("info", "今天的特殊订单已经能算了", "、".join(todo) + "。打包完成后去 ① 库存扣减中心。", "① 库存扣减中心"))
    marks = sum(len(r.marks) for r in results)
    if marks:
        alerts.append(("info", f"算完后要去 Lark 标记已处理：{marks} 条", "库存扣减中心里有逐条清单，不标的话下次会被重复算。",
                       "① 库存扣减中心"))
relay = C.latest("核算后库存")
if relay and step_state("① 库存扣减中心"):
    for t in ["② TK 后台库存上传", "③ 独立站库存上传"]:
        if not step_state(t):
            alerts.append(("info", f"① 已算好库存（{relay['at']:%H:%M}），{t[2:]} 还没做", "那一页会直接用 ① 的结果，不用再导出库存表。", t))

# ───────────────────────── 第一行：几个数 ─────────────────────────
done = [t for t in C.STEP_ORDER if step_state(t)]
n_prob = sum(len(r.problems) for r in special[0]) if special else None
k1, k2, k3, k4 = st.columns(4)
for col, val, lab in [
    (k1, f"{len(done)} / {len(C.STEP_ORDER)}", "今天流程完成"),
    (k2, sum(1 for a in alerts if a[0] in ("warn", "bad")), "件事要你处理"),
    (k3, "—" if n_prob is None else n_prob, "条表格记录有问题"),
    (k4, len(C.files_today()), "份今日文件"),
]:
    with col.container(border=True):
        st.markdown(f"<div class='nv-kpi'>{val}</div><div class='nv-kpi-l'>{lab}</div>", unsafe_allow_html=True)

left, right = st.columns([1.1, 1], gap="large")

# ───────────────────────── 左：今天的流程 ─────────────────────────
with left:
    C.sec("今天的流程")
    with st.container(border=True):
        for i, title in enumerate(C.STEP_ORDER, 1):
            e = step_state(title)
            if e:
                cls = {"ok": "done", "warn": "warn", "bad": "bad"}[e["status"]]
                res = {"ok": C.chip("正常", "ok"), "warn": C.chip(f"{e['n_check']} 项要核对", "warn"),
                       "bad": C.chip("不能直接用", "bad")}[e["status"]]
                d = f"{e['ts'][11:16]} · {e['who']}　{res}"
            else:
                cls = "next" if title == next_step else ""
                d = C.PAGE_META[title]["makes"]
            a, b = st.columns([5, 1.25], vertical_alignment="center")
            a.markdown(f"<div class='nv-step {cls}'><div class='no'>{'✓' if cls == 'done' else i}</div>"
                       f"<div><div class='t'>{title}</div><div class='d'>{d}</div></div></div>", unsafe_allow_html=True)
            if title in PAGES:
                b.page_link(PAGES[title], label="打开" if e or title != next_step else "去做")
    C.hint("每个程序跑完会自动记在这里。没有水单的日子，水单那步空着是正常的。")

# ───────────────────────── 右：要你动手 ─────────────────────────
with right:
    C.sec("要你动手")
    if not alerts:
        st.markdown("<div class='nv-alert ok'><div class='t'>眼下没有要处理的事</div>"
                    "<div class='d'>传了文件、跑了程序之后，问题和提醒会出现在这里。</div></div>", unsafe_allow_html=True)
    order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
    for lvl, t, d, pg in sorted(alerts, key=lambda a: order[a[0]]):
        st.markdown(f"<div class='nv-alert {lvl}'><div class='t'>{t}</div><div class='d'>{d}</div></div>",
                    unsafe_allow_html=True)
        if pg and pg in PAGES:
            st.page_link(PAGES[pg], label=f"去 {pg}", icon="↪️")

# ───────────────────────── 今日文件 ─────────────────────────
C.sec("今日文件")
with st.container(border=True):
    ups = st.file_uploader("今天的文件都可以拖到这里", type=["csv", "pdf", "xlsx", "xls"], accept_multiple_files=True,
                           key="home_files", label_visibility="collapsed")
    unknown = []
    for f in ups or []:
        k = C.identify_file(f.name, f.getvalue())
        if k:
            C.put_file(k, f.name, f.getvalue())
        else:
            unknown.append(f.name)
    C.hint("Lark 导出的表、TikTok List / Slip、独立站 Slip、产品图册、TikTok 模板、Shopify 导出……一次全拖进来，"
           "程序自动认是什么文件，<b>每个程序打开就直接用</b>，不用再挨个传。")
    if unknown:
        st.warning("这些文件认不出是什么，没存：" + "、".join(unknown))
    files = C.files_today()
    if files:
        st.dataframe(pd.DataFrame([{
            "是什么": C.FILE_KINDS.get(e["kind"], {}).get("short", e["kind"]),
            "文件": e["name"], "时间": f"{e['at']:%H:%M}", "谁": e["who"],
            "给哪些程序用": "、".join(C.FILE_KINDS.get(e["kind"], {}).get("users", [])),
        } for e in files]), hide_index=True, width="stretch")
    missing_kinds = [C.FILE_KINDS[k]["short"] for k in ["TikTok List", "产品图册", "库存表"] if not C.latest(k)]
    if missing_kinds:
        C.hint("今天还没有：" + "、".join(missing_kinds) + "。")
    if C.lark_token() and nv_lark.table_links():
        if st.button("🔄 从 Lark 读取全部表", type="primary"):
            with st.spinner("正在从 Lark 读表…"):
                errs = C.fetch_all_from_lark()
            for k, m in errs.items():
                st.error(f"{k}：{m}")
            if not errs:
                st.rerun()

# ───────────────────────── 表格体检 ─────────────────────────
if special:
    probs = pd.DataFrame([p for r in special[0] for p in r.problems])
    C.sec("表格体检")
    if probs.empty:
        st.markdown("<div class='nv-alert ok'><div class='t'>今天要算的记录都能对上库存表</div></div>", unsafe_allow_html=True)
    else:
        C.hint("这些记录程序算不了或者没把握：去 Lark 改（补尺码、改款名、标已打包…），改完重新导出拖进来，这里就会消失。")
        for (src, q), g in probs.groupby(["来源", "问题"], sort=False):
            with st.expander(f"**{src}**　{q}　·　{len(g)} 条"):
                cols = [c for c in ["表第几行", "订单/记录", "款式", "尺码", "数量", "SKU"] if c in g.columns]
                st.dataframe(g[cols].astype(str), hide_index=True, width="stretch")

# ───────────────────────── 搜索 ─────────────────────────
C.sec("搜索")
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
