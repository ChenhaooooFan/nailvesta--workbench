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

now = C.now_la()
T, Y = now.date(), now.date() - timedelta(days=1)
DAY = C.today()
PAGES = st.session_state.get("nv_pages", {})
WEEK = "一二三四五六日"[now.weekday()]
user = C.current_user()
log_today = C.runlog(DAY)


def step_state(title):
    return C.step_state(title, log_today)


next_step = next((t for t in C.STEP_ORDER if not step_state(t)), None)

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

# ───────────────────────── 要回头看的 ─────────────────────────
# 每条：(级别, 气泡上的字, 标题, 说明, 去哪页)。级别 bad / warn / idle / ok 只管气泡颜色和排序。
alerts = []
latest_run = {}
for e in log_today:
    latest_run[e["tool"]] = e
tool_page = {t: title for title, m in C.PAGE_META.items() for t in m["tools"]}
for tool, e in latest_run.items():
    pg = tool_page.get(tool)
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
                           "这批单发出去了却没扣库存。去 ① 库存扣减中心把它勾上重算。", "① 库存扣减中心"))
        elif m.get("件数") and ded[md5].get("件数") and int(m["件数"]) != int(ded[md5]["件数"]):
            alerts.append(("bad", "一定要改", f"「{m['文件']}」拣货 {m['件数']} 件，库存扣减算了 {ded[md5]['件数']} 件",
                           "同一份 List 两边件数不一样，先查清楚再粘回库存。", "① 库存扣减中心"))
    for md5, m in shop.items():
        if md5 not in ded:
            alerts.append(("warn", "要核对", f"「{m['文件']}」出过独立站拣货单，但库存扣减没算它",
                           "去 ① 库存扣减中心把它勾上重算。", "① 库存扣减中心"))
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
        alerts.append(("idle", "提醒", "今天的特殊订单已经能算了", "、".join(todo) + "。打包完成后去 ① 库存扣减中心。", "① 库存扣减中心"))
    marks = sum(len(r.marks) for r in results)
    if marks:
        alerts.append(("idle", "提醒", f"算完后要去 Lark 标记已处理：{marks} 条", "库存扣减中心里有逐条清单，不标的话下次会被重复算。",
                       "① 库存扣减中心"))
relay = C.latest("核算后库存")
if relay and step_state("① 库存扣减中心"):
    for t in ["② TK 后台库存上传", "③ 独立站库存上传"]:
        if not step_state(t):
            alerts.append(("idle", "提醒", f"① 已算好库存（{relay['at']:%H:%M}），{t[2:]} 还没做", "那一页会直接用 ① 的结果，不用再导出库存表。", t))
alerts.sort(key=lambda a: ("bad", "warn", "idle", "ok").index(a[0]))

probs = pd.DataFrame([p for r in special[0] for p in r.problems]) if special else pd.DataFrame()
files = C.files_today()
done = [t for t in C.STEP_ORDER if step_state(t)]

# ───────────────────────── 页头 ─────────────────────────
greet = "早上好" if now.hour < 12 else "下午好" if now.hour < 18 else "晚上好"
_bd = f"<span class='bd'>{len(probs)}</span>" if len(probs) else ""
st.markdown(
    "<input class='nv-r' type='checkbox' id='nvc-f'><input class='nv-r' type='checkbox' id='nvc-t'>"
    f"<div class='nv-top'><div class='tt'><div class='nv-crumb'>{now:%m/%d} 周{WEEK} · 「昨天」按 {Y:%m/%d} 算（达人换货、深达水单）</div>"
    f"<div class='nv-h1'>{greet}{('，' + C.esc(user)) if user else ''}</div></div>"
    "<div class='nv-ibg'>"
    f"<label class='nv-ib' data-p='hf' for='nvc-f' title='今日文件'>{C.mi('folder')}</label>"
    f"<label class='nv-ib' data-p='ht' for='nvc-t' title='表格体检'>{C.mi('fact_check')}{_bd}</label>"
    "</div></div>"
    f"<div class='nv-sub'>今天做完 {len(done)} 步，还有 {len(C.STEP_ORDER) - len(done)} 步。"
    + ("" if user else ("先点左边栏的「用 Lark 登录」，运行记录才知道是谁做的。" if nv_lark.configured()
                        else "先在左边栏填上你的名字，运行记录才知道是谁做的。")) + "</div>",
    unsafe_allow_html=True)

# ───────────────────────── 今天的 9 步 ─────────────────────────
SHORT = {'TK 拣货单': 'TK 拣货', 'B4 赠品标注': 'B4 标注', '达人换货标注': '达人换货', '独立站拣货单': '独立站拣货', '水单': '水单',
         '① 库存扣减中心': '库存扣减', 'B 链库存扣减': 'B 链扣减', '② TK 后台库存上传': 'TK 库存上传', '③ 独立站库存上传': '独立站库存'}
_sp = []
for _i, _t in enumerate(C.STEP_ORDER, 1):
    _e = step_state(_t)
    _cls = "now" if (_t == next_step) else (("ok" if _e["status"] == "ok" else _e["status"]) if _e else "")
    _sp.append(f"<div class='nv-st {_cls}'><i>{_i}{' · 现在' if _t == next_step else ''}</i>{C.esc(SHORT.get(_t, _t))}</div>")
st.markdown("<div class='nv-steps'>" + "".join(_sp) + "</div>", unsafe_allow_html=True)

# ───────────────────────── 接下来 ─────────────────────────
with st.container(key="nvres_home"):
    if next_step:
        _needs = C.needs_status(next_step)
        _miss = [n for n, e, _ in _needs if not e]
        _have = [n for n, e, _ in _needs if e]
        _sub = f"第 {C.step_no(next_step)} 步 · 做完会得到：{C.PAGE_META[next_step]['makes']}"
        _sub2 = ("文件都齐了。" if not _miss else
                 (f"已有 {'、'.join(_have[:3])}{'…' if len(_have) > 3 else ''}，" if _have else "")
                 + f"还缺 {'、'.join(_miss[:3])}{' 等 ' + str(len(_miss)) + ' 份' if len(_miss) > 3 else ''}（到那一页可以直接传）。")
        a, b = st.columns([3.2, 1], vertical_alignment="center")
        a.markdown(f"<div class='nv-res'><div class='nv-ri go'>{C.mi('arrow_forward')}</div><div class='nv-rt'>"
                   f"<b>接下来：{C.esc(next_step)}</b><span class='nv-s'>{C.esc(_sub)}</span><span class='nv-s'>{C.esc(_sub2)}</span></div></div>",
                   unsafe_allow_html=True)
        if next_step in PAGES:
            b.page_link(PAGES[next_step], label="去做这一步", icon=":material/arrow_forward:")
    else:
        st.markdown(f"<div class='nv-res'><div class='nv-ri ok'>{C.mi('check')}</div><div class='nv-rt'>"
                    f"<b>今天 {len(C.STEP_ORDER)} 步都做完了</b><span class='nv-s'>有要回头看的，见下面。</span></div></div>",
                    unsafe_allow_html=True)

# ───────────────────────── 清单：要回头看的 ─────────────────────────
st.markdown("<div class='nv-h2'>要回头看的<span class='nv-s'>前面做过的步骤里还没核对完的，和几张表之间对不上的</span></div>",
            unsafe_allow_html=True)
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
            st.markdown(f"<div class='nv-lr'><label class='nv-lh' for='nvc-t'><span class='nv-bdg warn'>{len(probs)} 条</span>"
                        "<span class='t'>表格体检<br><span class='nv-s' style='font-weight:400'>这些记录程序算不了或者没把握，点开看是哪些</span></span>"
                        f"{C.mi('chevron_right', 'go')}</label></div>", unsafe_allow_html=True)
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

# ───────────────────────── 右边：表格体检 ─────────────────────────
_pn = ["<div class='nv-pn' id='nvpn-t'><div class='nv-ph'>表格体检<span class='nv-s'>"
       + (f"{len(probs)} 条" if len(probs) else "") + "</span><span class='sp'></span>"
       f"<label class='nv-x' for='nvc-t' title='收起'>{C.mi('close')}</label></div>"]
if not special:
    _pn.append("<div class='nv-s' style='margin-top:14px'>今天还没有库存表，体检不了。把 Lark 产品库存表导出拖进「今日文件」就会开始。</div>")
elif probs.empty:
    _pn.append("<div class='nv-s' style='margin-top:14px'>今天要算的记录都能对上库存表。</div>")
else:
    _pn.append("<div class='nv-s' style='margin:12px 0 2px 0'>去 Lark 改（补尺码、改款名、标已打包…），改完重新导出拖进来，这里就会消失。</div>")
    for (src, q), g in probs.groupby(["来源", "问题"], sort=False):
        cols = [c for c in ["表第几行", "订单/记录", "款式", "尺码", "数量", "SKU"] if c in g.columns]
        _t = re.sub(r"\s*\n\s*", " ", g[cols].astype(str).head(100).to_html(index=False, border=0, escape=True)).replace("$", "&#36;")
        _pn.append(f"<div class='nv-prow'><i class='dot'></i><div class='pt'><b>{C.esc(src)}</b><span class='nv-s'>{C.esc(q)}</span>"
                   f"<details><summary class='nv-s' style='cursor:pointer;margin-top:4px'>看这 {len(g)} 条</summary>"
                   f"<div class='nv-tbw'>{_t}</div></details></div><span class='nv-s n'>{len(g)} 条</span></div>")
_pn.append("</div>")
st.markdown("".join(_pn), unsafe_allow_html=True)

# ───────────────────────── 右边：今日文件 ─────────────────────────
with st.container(key="nvpanel_hfiles"):
    _rows = "".join(
        f"<div class='nv-prow'>{C.mi('check_circle')}<div class='pt'><b>{C.esc(C.FILE_KINDS.get(e['kind'], {}).get('short', e['kind']))}</b>"
        f"<span class='nv-s'>{C.esc(e['name'])}</span></div><span class='nv-s n'>{e['at']:%H:%M} {C.esc(e['who'])}</span></div>"
        for e in files)
    missing_kinds = [C.FILE_KINDS[k]["short"] for k in ["TikTok List", "产品图册", "库存表"] if not C.latest(k)]
    st.markdown(f"<div class='nv-ph'>今日文件<span class='nv-s'>{len(files)} 份</span><span class='sp'></span>"
                f"<label class='nv-x' for='nvc-f' title='收起'>{C.mi('close')}</label></div>" + _rows
                + ("<div class='nv-s' style='margin-top:12px'>今天还没有：" + "、".join(missing_kinds) + "。</div>" if missing_kinds else ""),
                unsafe_allow_html=True)
    ups = st.file_uploader("今天的文件都可以拖到这里", type=["csv", "pdf", "xlsx", "xls"], accept_multiple_files=True,
                           key="home_files", label_visibility="collapsed")
    unknown, _added = [], False
    for f in ups or []:
        k = C.identify_file(f.name, f.getvalue())
        if k:
            _n0 = len(C.files_today())
            C.put_file(k, f.name, f.getvalue())
            _added = _added or len(C.files_today()) > _n0
        else:
            unknown.append(f.name)
    C.hint("Lark 导出的表、TikTok List / Slip、独立站 Slip、产品图册、TikTok 模板、Shopify 导出……一次全拖进来，"
           "程序自动认是什么文件，<b>每个程序打开就直接用</b>。")
    if unknown:
        st.warning("这些文件认不出是什么，没存：" + "、".join(unknown))
    if C.lark_token() and nv_lark.table_links():
        if st.button("从 Lark 读取全部表", type="primary"):
            with st.spinner("正在从 Lark 读表…"):
                errs = C.fetch_all_from_lark()
            for k, m in errs.items():
                st.error(f"{k}：{m}")
            if not errs:
                st.rerun()
    if _added:          # 刚传进来的文件：重画一遍，让上面的清单和「接下来」马上用上
        st.rerun()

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
