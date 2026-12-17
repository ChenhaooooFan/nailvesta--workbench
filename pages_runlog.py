import streamlit as st
from nv_core import stop_page
import nv_core as C
import workflow as W
C.simple_header("运行历史","团队","查看该次使用的版本、参数和可下载结果")
day=st.date_input("日期",C.now_la().date(),max_value=C.now_la().date()).isoformat()
entries=C.runlog(day)
tools=st.multiselect("程序",sorted({e["tool"] for e in entries}))
entries=[e for e in reversed(entries) if not tools or e["tool"] in tools]
if not entries:
    st.info("这一天没有可用的运行记录。")
    stop_page()
st.download_button("导出记录 CSV",C.runlog_df(entries).to_csv(index=False).encode("utf-8-sig"),file_name=f"运行记录_{day}.csv",on_click="ignore")
st.dataframe(C.runlog_df(list(reversed(entries))),hide_index=True,width="stretch")
e=entries[st.selectbox("查看一次运行",range(len(entries)),format_func=lambda i:"　".join([entries[i]["ts"][11:19],entries[i]["tool"],entries[i]["who"],entries[i].get("id","")[:6]]))]
for line in e.get("summary",[]):st.write(line)
for title in e["titles"]:st.warning(title)
if e.get("params"):st.write(e["params"])
if e.get("selected"):
    st.dataframe([{"类型":v[0],"文件":v[1],"指纹":v[2]} for v in e["selected"].values()],hide_index=True,width="stretch")
if e.get("page") and e["day"]==C.today() and e.get("inputs")!=W.signature(e["page"]):
    st.warning("文件列表已经变化。这次结果仅供追溯。")
W.result_files(e)
st.caption("旧版记录可能不含附件。跨日期或更换服务器后可先从文件中心恢复该日文件。")
st.page_link(st.session_state.nv_pages["文件中心"],label="打开文件中心")
