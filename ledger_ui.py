"""「确认已核算」面板（退货入库 / 其它出库）。① 库存核算页和 B 链库存扣减页共用，规则见 inv_ledger.py。"""
import streamlit as st

import inv_ledger as L
import nv_core as C


def _confirm_cb(scope, fps, day):
    batch, ok, err = L.confirm(fps, day, C.now_la(), C.current_user() or "", scope)
    st.session_state[f"{scope}_confirm_msg"] = (len(fps), ok, err)


def _undo_cb(scope, batch):
    ok, err = L.undo(batch, C.now_la(), C.current_user() or "")
    st.session_state[f"{scope}_confirm_msg"] = (-1, ok, err)


def panel(scope, pend, where, name="退货入库 / 其它出库"):
    """scope：A = ① 库存核算，B = B 链库存扣减；where：top / card（同一页里放两处时按钮 key 不重复）。
    pend = {"fps": [...], "T": 核算日}，只在这次核算没有「不能直接用」的问题时才有。
    只有点按钮才记；上传、预览、重新算都不记。
    （点按钮会让页面重跑一遍，而「开始核算」只管点的那一次，所以核算结果会收起来，这里显示结果和撤销。）"""
    msg = st.session_state.pop(f"{scope}_confirm_msg", None)
    if msg:
        n, ok, err = msg
        if n < 0:
            st.info("已撤销那一批「已核算」记录，它们会重新参与核算。" + ("" if ok else f"（云端存档没写上：{err}）"))
        elif ok:
            st.success(f"已记下这 {n} 条{name}为「已核算」，以后不会再算。别忘了去 Lark 把状态也标上（清单在下载的 Excel 里）。")
        else:
            st.warning(f"已记在本机（{n} 条），但没存进 Lark 数据存档：{err}。重启服务器后这条记录会丢，"
                       "所以请务必去 Lark 把状态标成「已加库存 / 已扣减」。")
    fps = (pend or {}).get("fps") or []
    if fps:
        already = set(fps) <= L.confirmed()
        st.markdown(f"<div class='nv-flabel'>{name}：确认已核算</div>", unsafe_allow_html=True)
        C.hint(f"核算日 <b>{(pend or {}).get('T', '')}</b>。把核算后库存<b>粘回 Lark 库存表之后</b>再点。点了之后，这 {len(fps)} 条以后不会再被算"
               "（防止 Lark 状态标晚了、忘了而重复加减）；上传文件、看结果、重新算都不会记。点错了可以在下面撤销。")
        st.button(f"确认这 {len(fps)} 条已核算" if not already else f"这 {len(fps)} 条已确认过",
                  key=f"{scope}_confirm_{where}", disabled=already, on_click=_confirm_cb,
                  args=(scope, fps, (pend or {}).get("T")))
    bs = L.batches(scope=scope)
    if bs:
        with st.expander(f"已确认过的批次（{len(bs)} 批，点错了可以撤销）"):
            for b in bs[:10]:
                x, y = st.columns([4, 1], vertical_alignment="center")
                x.write(f"{b['ts'][5:16].replace('T', ' ')} · {b['who']} · 核算日 {b['T']} · {b['n']} 条")
                y.button("撤销", key=f"{scope}_undo_{where}_{b['batch']}", on_click=_undo_cb, args=(scope, b["batch"]))
