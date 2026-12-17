import streamlit as st
from nv_core import stop_page
import archive
import file_ui
import nv_core as C
import nv_store
import workflow as W

C.simple_header("文件中心","工作空间","按洛杉矶日期查找原件和结果。恢复历史文件不会启动程序。")
day=st.date_input("存档日期",C.now_la().date(),max_value=C.now_la().date()).isoformat()
if day==C.today():
    file_ui.upload()
if not nv_store.enabled():
    st.warning("仅本机保存。当前目录可保留进程重启前的文件，云服务器更换后需要远程备份。")
else:
    a,b=st.columns(2)
    if a.button("从 Lark 恢复这一天"):
        errors=[]
        try:
            files=nv_store.load_files(day,errors)
            st.success(f"已下载并校验 {len(files)} 份文件")
            if day==C.today():
                with C._lock:
                    for e in files:
                        if e["kind"]==W.RESULT:
                            continue
                        if e["kind"] in C.LARK_TABLE_KINDS:
                            e["df"]=C._csv_df(e["raw"])
                        lst=C._store()["files"].setdefault(e["kind"],[])
                        if not any(archive.identity(x)==archive.identity(e) for x in lst):
                            lst.append(e)
                C._store()["failures"]=errors
        except Exception as exc:
            st.error("无法读取存档，请检查应用访问权限。"+type(exc).__name__)
        if day!=C.today():
            for msg in errors:
                st.warning(msg)
    if b.button("重试未同步文件",disabled=bool(nv_store.status()["queued"])):
        for e in archive.entries(day):
            if e["state"] not in ("已写入云端","已从云端校验"):
                nv_store.save_file(archive.read(e))
        nv_store.flush(3)
    if day==C.today():
        for msg in C._store().get("failures",[]):
            st.warning(msg)
    st.caption(f"正在同步 {nv_store.status()['queued']} 项。已写入表示云端接受了记录，已校验表示下载后内容一致。")
    st.button("刷新同步状态")
rows=sorted(archive.entries(day),key=lambda f:f["at"])
versions={}
for f in rows:
    k=f["kind"]
    versions[k]=versions.get(k,0)+1
    f["version"]=versions[k]
if not rows:
    st.info("本机没有该日文件。已配置 Lark 时可尝试从云端恢复。")
    stop_page()
kinds=st.multiselect("筛选文件类型",sorted(versions))
q=st.text_input("文件名、上传人或批次").strip().casefold()
rows=[e for e in reversed(rows) if (not kinds or e["kind"] in kinds) and q in (e["name"]+e["who"]+e["source"]).casefold()]
if rows:
    def desc(e):
        return f"{e['at']:%H:%M}　{e['kind']} · V{e['version']}　{e['name']}"
    frame=[{"文件":f["name"],"类型":f["kind"],"版本":"V"+str(f["version"]),"时间":f["at"].strftime("%H:%M"),
            "操作人":f["who"],"大小 MB":round(f["size"]/1048576,2),"来源":f["source"],"存档":f["state"]} for f in rows]
    st.dataframe(frame,hide_index=True,width="stretch")
    f=rows[st.selectbox("选择文件",range(len(rows)),format_func=lambda i:desc(rows[i]))]
    try:
        raw=archive.read(f)["raw"]
    except ValueError:
        st.error("校验失败，请重新从云端恢复这一天。")
        stop_page()
    st.caption("内容指纹　"+f["md5"]+"　·　使用范围　"+"、".join(W.name(x) for x in C.FILE_KINDS.get(f["kind"],{}).get("users",[])))
    st.download_button("下载原件",raw,file_name=f["name"],on_click="ignore")
    if f["kind"]!=W.RESULT:
        used=[e for e in C.runlog(day) if f["md5"] in e.get("inputs",{}).get(f["kind"],[])]
        st.caption("该版本在以下运行时可用，实际选择请查看运行记录")
        for e in used:
            st.write(e["ts"][11:16],e["tool"],e["who"])
    if f["kind"] in ("B4G1","新普通水单","深度达人单"):
        key="stage:"+f["md5"]
        stage=W.latest(key,W.notes(day))
        st.caption("阶段　"+(stage["data"]["label"] if stage else "未标记"))
        if day==C.today():
            label=st.radio("文件用途",["打包前","打包后","已填 Tracking"],horizontal=True)
            if st.button("保存阶段"):
                W.note(key,label=label)
                st.rerun()
    if day!=C.today() and f["kind"] in ("产品图册","库存表","B链库存表") and st.button("将此版本复制到今天的候选文件"):
        C.put_file(f["kind"],f["name"],raw,source="历史复用 "+day)
        st.success("已加入今日文件，请到任务页核实版本。")
