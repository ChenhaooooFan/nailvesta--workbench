# 运行记录：全员共享；另存在 Lark「NailVesta 中台工作台 · 数据存档」，重启 / 重新部署不会丢
from datetime import timedelta

import streamlit as st

import nv_core as C

C.simple_header("运行记录", "其它")
st.caption("每个程序跑完、出汇报栏时自动记一笔：谁、几点、跑了哪个、结果。同一个工作台链接，大家看到的是同一份。")
now = C.now_la()
days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(14)]
c1, c2 = st.columns([1, 2])
day = c1.selectbox("哪天（洛杉矶时间）", days, format_func=lambda d: d[5:].replace("-", "/") + ("（今天）" if d == days[0] else ""))
entries = C.runlog(day)
tools = sorted({e["tool"] for e in entries})
pick = c2.multiselect("只看这些程序", tools)
if pick:
    entries = [e for e in entries if e["tool"] in pick]
if not entries:
    st.info("这天还没有运行记录。")
else:
    # 12-07：和其它页一样的清单（气泡 + 标题 + 小字），不再用 emoji 表格
    _b = {"ok": ("ok", "正常"), "bad": ("bad", "不能用")}
    rows = []
    for e in reversed(entries):
        lv, name = _b.get(e["status"], ("warn", f"{e.get('n_check') or ''} 项".strip()))
        sub = e["who"] + ("　" + "；".join(e["titles"][:3]) if e.get("titles") else "")
        rows.append(f"<div class='nv-lr'><div class='nv-lh' style='cursor:default'><span class='nv-bdg {lv}'>{C.esc(name)}</span>"
                    f"<span class='t'>{e['ts'][11:16]}　{C.esc(e['tool'])}<br>"
                    f"<span class='nv-s' style='font-weight:400'>{C.esc(sub)}</span></span></div></div>")
    st.markdown("<div class='nv-lst'>" + "".join(rows) + "</div>", unsafe_allow_html=True)
    st.download_button("下载这天的运行记录 CSV", C.runlog_df(entries).to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"运行记录_{day}.csv", mime="text/csv", type="tertiary", on_click="ignore")
st.caption("运行记录同时存在 Lark「NailVesta 中台工作台 · 数据存档」里，重启或重新部署不会丢。")
