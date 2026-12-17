import streamlit as st
import nv_core as C
import workflow as W
import home_extras as X
C.simple_header("交接班","团队","按洛杉矶工作日保留团队备注和操作时间线")
events=W.notes()
st.dataframe([{"任务":W.name(t),"进度":W.state(t,events),"交接":(W.latest("task:"+t,events) or {}).get("data",{}).get("reason","")} for t in C.STEP_ORDER],hide_index=True,width="stretch")
with st.form("note",clear_on_submit=True):
    who=st.text_input("交给谁")
    memo=st.text_area("待办与注意事项")
    if st.form_submit_button("记录交接") and memo.strip():
        W.note("handoff",owner=who,memo=memo)
        st.rerun()
for e in reversed(events):
    if e["event"]=="handoff":
        st.write(e["ts"][11:16],e["who"],"→",e["data"]["owner"],e["data"]["memo"])
X.handoff(C.runlog(C.today()))
X.vs_yesterday(C.now_la(),C.runlog(C.today()))
