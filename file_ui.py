import streamlit as st
import nv_core as C
import nv_lark

def upload():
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
           "程序自动认是什么文件，<b>各页会预选文件，确认后点按钮运行</b>。")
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
