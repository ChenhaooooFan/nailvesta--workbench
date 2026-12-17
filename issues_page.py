import streamlit as st
import nv_core as C
import workflow as W
C.simple_header("异常中心","工作空间","按各程序最近一次运行汇总。阻断项需要修正数据并重新运行。")
events=W.notes()
runs={e["tool"]:e for e in C.runlog(C.today())}
items=[]
for e in runs.values():
    for i,title in enumerate(e["titles"]):
        key=W.issue_id(e,i)
        hist=[v for v in events if v["event"]==key]
        data=hist[-1]["data"] if hist else {}
        blocked=i<e.get("n_block",0)
        state="已处理" if data.get("closed") else "阻断" if blocked else "待核对"
        items.append((state,title,e,i,key,data,hist))
C.kpis([(sum(x[0]==s for x in items),s,c) for s,c in [("阻断","bad"),("待核对","warn"),("已处理","ok")]])
status=st.segmented_control("处理进度",["全部","阻断","待核对","已处理"],default="全部")
q=st.text_input("查找问题、程序或负责人")
if not items:
    st.info("今天尚无运行异常。")
for state,title,e,i,key,data,hist in sorted(items,key=lambda x:["阻断","待核对","已处理"].index(x[0])):
    owner=data.get("owner",e["who"])
    if status not in ("全部",None,state) or q not in title+e["tool"]+owner:
        continue
    with st.expander(f"{state}　·　{e['tool']}　/　{title}　·　{owner}"):
        if i<len(e.get("fixes",[])):
            st.write(e["fixes"][i])
        for h in hist:
            st.caption(h["ts"][11:16]+" "+h["who"]+" → "+h["data"]["owner"]+"　"+h["data"]["memo"])
        if e.get("page") in st.session_state.nv_pages:
            st.page_link(st.session_state.nv_pages[e["page"]],label="返回原程序复查")
        with st.form(key):
            who=st.text_input("负责人",owner)
            memo=st.text_input("处理备注")
            closed=st.checkbox("已核对并处理",value=bool(data.get("closed")),disabled=state=="阻断")
            if st.form_submit_button("保存处理记录"):
                if closed and not memo.strip():
                    st.warning("请填写核对结论")
                else:
                    W.note(key,owner=who,memo=memo,closed=closed)
                    st.rerun()
