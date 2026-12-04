# NailVesta 中台工作台 · 入口
#
# 一个链接打开所有中台程序（Mac / Windows 浏览器都能用）。按流程分区，不按人分配：谁登录都能用全部程序。
#   · Lark 登录：每个人用自己的 Lark 账号；运行记录自动记到是谁；配置好表格链接后直接读 Lark，不用导出上传
#   · 首页「今天要你动手」：今天的流程做到哪一步、哪些表有问题、哪些事该处理
#   · 运行记录全员共享、存盘（谁、几点、跑了哪个、几项要核对）
import time

import streamlit as st

import nv_core as C
import nv_lark
import nv_report

import os

_HERE = os.path.dirname(os.path.abspath(__file__))
st.set_page_config(page_title="NailVesta 中台工作台", page_icon=os.path.join(_HERE, "assets/icon.svg"), layout="wide")
st.logo(os.path.join(_HERE, "assets/logo.svg"), size="large", icon_image=os.path.join(_HERE, "assets/icon.svg"))
C.inject_css()
nv_report.RUN_HOOKS[:] = [C.record_run]


# ───────────────────────── Lark 登录回调 ─────────────────────────
@st.cache_resource
def _login_states():
    return {}


qp = st.query_params
if "code" in qp and "state" in qp:
    states = _login_states()
    ok_state = states.pop(qp["state"], 0) > time.time() - 900
    code = qp["code"]
    st.query_params.clear()
    if not ok_state:
        st.session_state["nv_login_err"] = "登录链接过期了，请再点一次「用 Lark 登录」。"
    else:
        try:
            st.session_state["nv_lark"] = nv_lark.exchange_code(code)
            st.session_state.pop("nv_login_err", None)
        except Exception as e:  # noqa: BLE001
            st.session_state["nv_login_err"] = f"登录失败：{e}"

# ───────────────────────── 页面 ─────────────────────────
P = lambda path, title, icon, slug: st.Page(path, title=title, icon=icon, url_path=slug)  # noqa: E731

home = st.Page("home.py", title="今日工作台", icon="🏠", default=True)
SECTIONS = {
    "": [home],
    "📦 TK 订单履约": [
        P("apps/tk_picking.py", "TK 拣货单", "🧾", "tk-picking"),
        P("apps/b4_annotator.py", "B4 赠品标注", "🎁", "b4"),
    ],
    "🛍 独立站履约": [
        P("apps/shop_picking.py", "独立站拣货单", "🧾", "shop-picking"),
    ],
    "💧 水单履约": [
        P("apps/waterlabel.py", "水单", "💧", "waterlabel"),
    ],
    "📊 库存": [
        P("apps/inventory_center.py", "① 库存扣减中心", "📦", "inventory"),
        P("apps/bchain_stock.py", "B 链库存扣减", "🧰", "bchain"),
        P("apps/tk_stock.py", "② TK 后台库存上传", "⬆️", "tk-stock"),
        P("apps/shop_stock.py", "③ 独立站库存上传", "⬆️", "shop-stock"),
    ],
    "🆕 上新时": [
        P("apps/new_sku.py", "新款拣货程序更新", "🆕", "new-sku"),
    ],
    "⚙️ 其它": [
        P("pages_runlog.py", "运行记录", "🕘", "runlog"),
        P("pages_settings.py", "设置", "⚙️", "settings"),
    ],
}
st.session_state["nv_pages"] = {p.title: p for v in SECTIONS.values() for p in v}

nav = st.navigation(SECTIONS, position="sidebar")

# ───────────────────────── 侧栏：我是谁 ─────────────────────────
with st.sidebar:
    st.markdown("---")
    tok = C.lark_token()
    if tok:
        c1, c2 = st.columns([4, 2], vertical_alignment="center")
        c1.markdown(f"👤 **{tok['name']}**  \n<span style='opacity:.6;font-size:.8rem'>已用 Lark 登录</span>",
                    unsafe_allow_html=True)
        if c2.button("退出", key="nv_logout"):
            st.session_state.pop("nv_lark", None)
            st.rerun()
    elif nv_lark.configured():
        # 每个浏览器会话只发一个 state，过期（15 分钟）的顺手清掉，
        # 否则每次页面刷新都新增一条、只有登录成功才删，会越积越多
        _states, _now = _login_states(), time.time()
        for _k in [k for k, t in list(_states.items()) if t < _now - 900]:
            _states.pop(_k, None)
        state = st.session_state.get("nv_login_state")
        if not state or state not in _states:
            state = nv_lark.new_state()
            _states[state] = _now
            st.session_state["nv_login_state"] = state
        # Streamlit Cloud 把 App 装在 iframe 里：必须让整个页面（_top）跳去 Lark，
        # 否则 Lark 回跳时在 iframe 里加载，Streamlit 的访问验证会「redirected too many times」
        _url = nv_lark.login_url(state)
        st.markdown(f"<a href='{_url}' target='_top' style='display:block;text-align:center;"
                    "padding:8px;border-radius:8px;background:#3370ff;color:white;text-decoration:none;font-weight:600'>"
                    "用 Lark 登录</a>"
                    f"<div style='text-align:center;font-size:.75rem;margin-top:4px;opacity:.7'>点了没反应？"
                    f"<a href='{_url}' target='_blank' style='color:inherit'>在新标签页登录</a></div>",
                    unsafe_allow_html=True)
        st.caption("登录后运行记录自动记到你名下，并能直接读 Lark 表。")
    else:
        st.text_input("👤 你的名字（用于运行记录）", key="nv_operator",
                      help="管理员配置好 Lark 登录后，这里会变成「用 Lark 登录」。")
    if st.session_state.get("nv_login_err"):
        st.error(st.session_state["nv_login_err"])
    n_files = len(C.files_today())
    st.caption(f"今日文件 {n_files} 份 · 洛杉矶 {C.now_la():%m/%d %H:%M}")

C.page_header(nav.title, st.session_state["nv_pages"])
nav.run()
