# 运行记录：全员共享，存在服务器上（重启 / 重新部署会清空；接 Lark 后可以写进 Lark 表长期保存）
from datetime import timedelta

import streamlit as st

import nv_core as C

st.markdown("<div class='nv-crumb'>中台工作台 › <b>其它</b></div><div class='nv-title'><span class='t'>运行记录</span></div>", unsafe_allow_html=True)
st.divider()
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
    st.dataframe(C.runlog_df(entries), hide_index=True, width="stretch")
st.caption("⚠️ 记录存在工作台服务器上：Streamlit 重启或重新部署后会清空。")
