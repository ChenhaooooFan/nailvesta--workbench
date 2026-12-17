# 首页和全站的「看」的功能：只读今天已经有的文件和运行记录，不改任何计算、不改存的数据。
#   · 交接班：今天谁几点做了什么
#   · 和上个工作日比：每一步的结果有没有变差
#   · 低库存预警：核算后库存（没有就用库存表）里数量偏低的 SKU
#   · 发到 Lark 群：点了才发（需要在 Secrets 里配 LARK_ALERT_WEBHOOK）
#   · 全站搜索：左边栏搜索框，在今天所有的表里找
import re
from datetime import timedelta

import pandas as pd
import requests
import streamlit as st

import nv_core as C


def _webhook() -> str:
    try:
        return str(C.nv_lark._st_secrets().get("LARK_ALERT_WEBHOOK", "") or "")
    except Exception:  # noqa: BLE001
        return ""


def webhook_configured() -> bool:
    return bool(_webhook())


# ───────────────────────── 交接班 ─────────────────────────
def handoff(log_today):
    if not log_today:
        st.markdown("<div class='nv-fine'>今天还没有人跑过程序。</div>", unsafe_allow_html=True)
        return
    tone = {"ok": ("ok", "正常"), "bad": ("bad", "不能用")}
    rows = []
    for e in reversed(log_today):
        lv, name = tone.get(e["status"], ("warn", f"{e.get('n_check') or ''} 项".strip()))
        sub = e["who"] + ("　" + "；".join(e["titles"][:2]) if e.get("titles") else "")
        rows.append(f"<div class='nv-lr'><div class='nv-lh' style='cursor:default'><span class='nv-bdg {lv}'>{C.esc(name)}</span>"
                    f"<span class='t'>{e['ts'][11:16]}　{C.esc(e['tool'])}<br>"
                    f"<span class='nv-s' style='font-weight:400'>{C.esc(sub)}</span></span></div></div>")
    st.markdown("<div class='nv-lst'>" + "".join(rows[:30]) + "</div>", unsafe_allow_html=True)
    n_files = len(C.files_today())
    st.caption(f"今天共跑了 {len(log_today)} 次；已传 {n_files} 份文件。换人接手：看上面最新一条，再看「要回头看的」。")


# ───────────────────────── 和上个工作日比 ─────────────────────────
def _prev_day_log(now):
    for i in range(1, 8):
        d = (now - timedelta(days=i)).strftime("%Y-%m-%d")
        lg = C.runlog(d)
        if lg:
            return d, lg
    return None, []


def vs_yesterday(now, log_today):
    d, prev = _prev_day_log(now)
    if not prev:
        st.markdown("<div class='nv-fine'>最近 7 天没有运行记录，没法对比。</div>", unsafe_allow_html=True)
        return

    def last(log, step):
        tools = C.PAGE_META[step]["tools"]
        h = [e for e in log if e["tool"] in tools]
        return h[-1] if h else None

    def txt(e):
        if not e:
            return "没做"
        return "正常" if e["status"] == "ok" else ("不能用" if e["status"] == "bad" else f"{e.get('n_check', 0)} 项要核对")

    rows = []
    for step in C.STEP_ORDER:
        a, b = last(prev, step), last(log_today, step)
        if b is None:
            trend = "今天还没做"
        elif a is None:
            trend = "—"
        else:
            sa = {"ok": 0, "warn": 1, "bad": 2}[a["status"]] * 1000 + a.get("n_check", 0)
            sb = {"ok": 0, "warn": 1, "bad": 2}[b["status"]] * 1000 + b.get("n_check", 0)
            trend = "比上次好" if sb < sa else ("比上次差" if sb > sa else "和上次一样")
        rows.append({"步骤": step, f"上个工作日 {d[5:].replace('-', '/')}": txt(a), "今天": txt(b), "对比": trend})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


# ───────────────────────── 低库存预警 ─────────────────────────
def _stock_df():
    for kind in ("核算后库存", "库存表"):
        e = C.latest(kind)
        if e:
            df = e.get("df") if e.get("df") is not None else C._csv_df(e["raw"])
            return kind, e, df
    return None, None, None


def low_stock():
    kind, e, df = _stock_df()
    if df is None or "SKU编码" not in df.columns:
        st.markdown("<div class='nv-fine'>今天还没有库存表。传了库存表（或做完 ① 库存扣减）后，这里会列出库存偏低的 SKU。</div>",
                    unsafe_allow_html=True)
        return
    nums = [c for c in df.columns if c == "当前库存" or re.match(r"^\s*\d{1,2}/\d{1,2}\s*$", str(c))]
    col = nums[-1] if nums else None
    if col is None:
        st.caption("库存表里没找到库存数那一列。")
        return
    thr = st.number_input("库存 ≤ 多少算偏低", min_value=0, max_value=200, value=5, step=1, key="low_thr")
    d = df.copy()
    d["_n"] = pd.to_numeric(d[col], errors="coerce")
    d["款式"] = d["产品名称"].replace("", pd.NA).ffill().fillna("") if "产品名称" in d.columns else ""
    low = d[d["_n"].notna() & (d["_n"] <= thr)]
    src = "① 核算后" if kind == "核算后库存" else "库存表（还没扣今天的）"
    if low.empty:
        st.markdown(f"<div class='nv-fine'>{C.mi('check_circle')} 没有库存 ≤ {thr} 的 SKU。（数据：{src}，{e['at']:%H:%M}）</div>",
                    unsafe_allow_html=True)
        return
    st.markdown(f"<div class='nv-fine'><b>{len(low)}</b> 个 SKU 库存 ≤ {thr}（数据：{src}，{e['at']:%H:%M}）。负数 = 已经超卖。</div>",
                unsafe_allow_html=True)
    out = low[["SKU编码", "款式", "_n"]].rename(columns={"_n": "库存"}).sort_values("库存")
    out["库存"] = out["库存"].astype(int)
    st.dataframe(out.head(300), hide_index=True, width="stretch")


# ───────────────────────── 发到 Lark 群 ─────────────────────────
def lark_alert(alerts, done, total):
    bad = [a for a in alerts if a[0] in ("bad", "warn")]
    if not webhook_configured():
        st.markdown("<div class='nv-fine'>还没配 Lark 群机器人。在 Streamlit Secrets 里加一行 <code>LARK_ALERT_WEBHOOK = \"群机器人的 Webhook 地址\"</code> "
                    "就能用。配好之前这个按钮不会发任何东西。</div>", unsafe_allow_html=True)
        return
    now = C.now_la()
    lines = [f"【NailVesta 中台】{now:%m/%d %H:%M} 今天做完 {done}/{total} 步"]
    lines += [f"· {a[2]}：{a[3]}" for a in bad[:10]] or ["· 目前没有要核对的问题"]
    msg = "\n".join(lines)
    st.code(msg, language=None)
    if st.button("发到 Lark 群", key="send_lark_alert"):
        try:
            r = requests.post(_webhook(), json={"msg_type": "text", "content": {"text": msg}}, timeout=10)
            ok = r.ok and (r.json().get("code", 0) == 0 if r.headers.get("content-type", "").startswith("application/json") else True)
            st.success("已发到群里。") if ok else st.error(f"没发成功：{r.text[:200]}")
        except Exception as e:  # noqa: BLE001
            st.error(f"没发成功：{e}")


# ───────────────────────── 全站搜索 ─────────────────────────
def search_slot():
    """左边栏最上面的搜索框；返回要找的字。结果由 render_search 画在页面最上面。"""
    return st.text_input("搜索", key="nv_gsearch", placeholder="搜索 款名 / SKU / 订单号 / 达人名",
                         label_visibility="collapsed").strip()


def render_search(q):
    if not q:
        return
    ql = q.lower()
    tabs = C.tables_today()
    hits = 0
    with st.container(key="nvres_search"):
        st.markdown(f"<div class='nv-rt'><b>搜「{C.esc(q)}」</b><span class='nv-s'>在今天已有的所有表里找</span></div>", unsafe_allow_html=True)
        for k, v in tabs.items():
            df = v["df"]
            m = df[df.astype(str).apply(lambda s: s.str.lower().str.contains(re.escape(ql))).any(axis=1)]
            if len(m):
                hits += 1
                keep = [c for c in m.columns if m[c].astype(str).str.strip().ne("").any()][:12]
                with st.expander(f"{C.FILE_KINDS[k]['short']}：{len(m)} 行", expanded=len(m) <= 5):
                    st.dataframe(m[keep].head(200), width="stretch")
        if not hits:
            st.caption("今天的表里没找到。" + ("" if tabs else "（今天还没有任何表。）"))
