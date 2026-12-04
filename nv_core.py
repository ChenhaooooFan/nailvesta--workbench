# 工作台公共层
#   · 外观（ERP 风格）· 当前用户
#   · 今日文件中心：任何页面传过的文件，今天全员、全部程序都能直接用（自动认出是什么文件）
#   · 页面登记表：每页要什么文件、产出什么、下一步去哪 → 统一页头 + 小提示
#   · 运行记录（全员共享、存盘）· 跨程序对账用的数字
import hashlib
import io
import json
import os
import re
import threading
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import nv_lark

LA = ZoneInfo("America/Los_Angeles")
RUNLOG_FILE = os.path.join(nv_lark.DATA_DIR, "runlog.jsonl")
METRICS_FILE = os.path.join(nv_lark.DATA_DIR, "metrics.json")
_lock = threading.RLock()


def now_la() -> datetime:
    return datetime.now(LA)


def today() -> str:
    return now_la().strftime("%Y-%m-%d")


# ───────────────────────── 文件种类 ─────────────────────────
# users = 会用到这份文件的页面（页面标题）
FILE_KINDS = {
    "TikTok List": dict(short="TikTok List PDF", how="TikTok 后台 → 订单 → 打印 Picking List",
                        users=["TK 拣货单", "① 库存扣减中心"]),
    "TikTok Slip": dict(short="TikTok Packing Slip PDF", how="TikTok 后台 → 订单 → 打印 Packing Slip",
                        users=["B4 赠品标注"]),
    "独立站 Slip": dict(short="独立站 Packing Slip PDF", how="Shopify → 订单 → Print packing slips",
                      users=["独立站拣货单", "① 库存扣减中心"]),
    "产品图册": dict(short="产品图册", how="Lark 产品图册 → 导出「当前数据表全部数据」",
                 users=["TK 拣货单", "独立站拣货单"]),
    "库存表": dict(short="库存表", how="Lark 产品库存表 → 导出 CSV",
                users=["① 库存扣减中心", "② TK 后台库存上传", "③ 独立站库存上传"]),
    "B4G1": dict(short="B4 表", how="Lark B4G1 表 → 导出 CSV（不用 filter）", users=["B4 赠品标注", "① 库存扣减中心"]),
    "新普通水单": dict(short="普通水单表", how="Lark 水单表「新普通水单」→ 导出 CSV",
                  users=["水单", "① 库存扣减中心"]),
    "深度达人单": dict(short="深达水单表", how="Lark 水单表「深度达人单」→ 导出 CSV",
                  users=["水单", "① 库存扣减中心"]),
    "达人换货统计表": dict(short="达人换货表", how="Lark 达人换货统计表 → 导出 CSV", users=["① 库存扣减中心"]),
    "其它出库扣减": dict(short="其它出库表", how="Lark 其它出库扣减 → 导出 CSV", users=["① 库存扣减中心"]),
    "未发出包裹信息记录表": dict(short="未发出包裹表", how="Lark 未发出包裹信息记录表 → 导出 CSV", users=["① 库存扣减中心"]),
    "退货入库明细": dict(short="退货入库表", how="Lark 退货入库明细 → 导出 CSV", users=["① 库存扣减中心"]),
    "核算后库存": dict(short="① 核算后库存", how="① 库存扣减中心算完自动生成，不用传",
                  users=["② TK 后台库存上传", "③ 独立站库存上传"]),
    "TikTok 库存模板": dict(short="TikTok 批量编辑模板", how="TikTok 后台 → 商品 → 批量编辑 → 下载模板（xlsx）",
                        users=["② TK 后台库存上传"]),
    "Shopify 库存导出": dict(short="Shopify Inventory 导出", how="Shopify → Products → Inventory → Export（CSV）",
                         users=["③ 独立站库存上传"]),
    "新款明细": dict(short="新款明细", how="新款明细 CSV（含 SKU、款式英文名称）", users=["新款拣货程序更新"]),
    "B链库存表": dict(short="B 链库存表", how="Lark「B 链产品库存」→ B链当前库存 → 导出 CSV",
                  users=["B 链库存扣减", "② TK 后台库存上传"]),
    "B链核算后库存": dict(short="B 链核算后库存", how="「B 链库存扣减」算完自动生成，不用传",
                    users=["② TK 后台库存上传"]),
}
LARK_TABLE_KINDS = nv_lark.TABLE_KINDS

# ───────────────────────── 页面登记表 ─────────────────────────
STEP_ORDER = ["TK 拣货单", "B4 赠品标注", "独立站拣货单", "水单",
              "① 库存扣减中心", "B 链库存扣减", "② TK 后台库存上传", "③ 独立站库存上传"]
PAGE_META = {
    "TK 拣货单": dict(section="TK 订单履约", needs=["TikTok List", "产品图册"], tools=["TK拣货单"],
                   makes="按库位排好的拣货单", tip="有几批 List（CBT、USPS…）就分别出几张。"),
    "B4 赠品标注": dict(section="TK 订单履约", needs=["TikTok Slip", "B4G1"], tools=["B4赠品标注"],
                    makes="喷好黄的 slip PDF + 核对清单", tip="B4 表用打包前导出的就可以。"),
    "独立站拣货单": dict(section="独立站履约", needs=["独立站 Slip", "产品图册"], tools=["独立站拣货单"],
                   makes="按库位排好的拣货单"),
    "水单": dict(section="水单履约", needs=["新普通水单", "深度达人单"],
                                 tools=["水单", "深达水单BeeShip", "拣货单&发货单"],
                                 makes="BeeShip 模板 → 拣货单 CSV + 发货单 PDF",
                                 tip="第二步要用填好 Tracking 的表：打完 label 后重新导出一次再传。"),
    "① 库存扣减中心": dict(section="库存", needs=["库存表", "TikTok List", "独立站 Slip", "B4G1", "新普通水单", "深度达人单",
                                           "达人换货统计表", "其它出库扣减", "未发出包裹信息记录表", "退货入库明细"],
                      tools=["库存扣减中心"], makes="核算后库存（自动交给 ② ③）",
                      tip="打包全部完成后再做。B4 表要用打包后重新导出的（要有「已打包」状态）。"),
    "B 链库存扣减": dict(section="库存", needs=["B链库存表", "TikTok List", "独立站 Slip", "B4G1", "新普通水单", "深度达人单",
                                         "达人换货统计表", "其它出库扣减", "未发出包裹信息记录表", "退货入库明细"],
                    tools=["B链库存扣减"], makes="B 链核算后库存（自动交给 ②）",
                    tip="和 ① 用同一批文件，只多传一份 B 链库存表。"),
    "② TK 后台库存上传": dict(section="库存", needs=["核算后库存|库存表", "B链核算后库存|B链库存表", "TikTok 库存模板"],
                        tools=["TK库存上传"], makes="TikTok 模板的库存列（美甲 + B 链）"),
    "③ 独立站库存上传": dict(section="库存", needs=["核算后库存|库存表", "Shopify 库存导出"], tools=["独立站库存上传"],
                       makes="Shopify 可导入的库存文件"),
    "新款拣货程序更新": dict(section="上新时", needs=["新款明细"], tools=["新款更新器"],
                     makes="新的 sku_data.py（拣货单认得新款名）"),
}


def step_no(title):
    return STEP_ORDER.index(title) + 1 if title in STEP_ORDER else None


# ───────────────────────── 外观 ─────────────────────────
CSS = """
<style>
html, body, .stApp {
  font-family: Inter, -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif;
}
.stApp {background:#F3F4F7;}
header[data-testid="stHeader"] {background:#F3F4F7; height:2.6rem;}
.block-container {padding-top:1.6rem; padding-bottom:3rem; max-width:1360px;}
h1 {font-size:1.45rem !important; font-weight:700 !important; letter-spacing:-.01em;}
h2 {font-size:1.15rem !important;} h3 {font-size:1.02rem !important;} h4 {font-size:.95rem !important;}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {background:#FFFFFF;}
[data-testid="stExpander"] details {background:#FFFFFF; border-radius:8px;}
[data-testid="stFileUploaderDropzone"] {background:#FAFBFC; border:1px dashed #C9CED8; padding:10px 14px;}
[data-testid="stDataFrame"] {border:1px solid #E3E6EC; border-radius:6px;}
.stButton button, .stDownloadButton button, [data-testid="stLinkButton"] a {border-radius:6px; font-weight:600;}
section[data-testid="stSidebar"] {border-right:1px solid #1E2633;}
section[data-testid="stSidebar"] [data-testid="stSidebarNav"] a {border-radius:6px; margin:1px 6px;}
section[data-testid="stSidebar"] [data-testid="stSidebarNav"] a span {font-size:.9rem;}
section[data-testid="stSidebar"] header, section[data-testid="stSidebar"] [data-testid="stNavSectionHeader"] {
  font-size:.7rem !important; letter-spacing:.06em; text-transform:uppercase; opacity:.55;}
/* 页头 */
.nv-crumb {font-size:.78rem; color:#7A8190; margin-bottom:2px;}
.nv-crumb b {color:#4B5262; font-weight:600;}
.nv-title {display:flex; align-items:center; gap:10px; margin:0 0 4px 0;}
.nv-title .t {font-size:1.45rem; font-weight:700; color:#1B2230;}
.nv-badge {font-size:.72rem; font-weight:700; padding:2px 8px; border-radius:4px; background:#E8EDFB; color:#3B5BDB;}
.nv-needs {display:flex; flex-wrap:wrap; gap:6px; margin:6px 0 2px 0;}
.nv-need {font-size:.78rem; padding:3px 9px; border-radius:4px; border:1px solid #E1E4EA; background:#FFFFFF; color:#4B5262;}
.nv-need.have {border-color:#BFE6D3; background:#F1FAF5; color:#17734E;}
.nv-need.miss {border-style:dashed; color:#8A90A0;}
.nv-need small {opacity:.75; margin-left:4px;}
.nv-meta {font-size:.8rem; color:#6B7280; margin-top:4px;}
.nv-headbar {background:#FFFFFF; border:1px solid #E3E6EC; border-radius:10px; padding:14px 18px 12px 18px; margin-bottom:14px;}
/* 通用 */
.nv-chip {display:inline-block; padding:2px 8px; border-radius:4px; font-size:.74rem; font-weight:600; white-space:nowrap;}
.nv-ok {background:#E7F6EE; color:#17734E;} .nv-warn {background:#FFF3E0; color:#A85F00;}
.nv-bad {background:#FDECEC; color:#B42318;} .nv-idle {background:#EEF0F4; color:#5B6272;}
.nv-info {background:#E8EDFB; color:#3B5BDB;}
.nv-hint {font-size:.78rem; color:#7A8190; margin:-2px 0 6px 0;}
.nv-hint b {color:#4B5262;}
.nv-flabel {font-size:.85rem; font-weight:650; color:#1B2230; margin-bottom:2px;}
.nv-kpi {font-size:1.55rem; font-weight:750; line-height:1.15; color:#1B2230;}
.nv-kpi-l {font-size:.78rem; color:#7A8190;}
.nv-step {display:flex; gap:12px; align-items:center; padding:9px 2px;}
.nv-step .no {flex:0 0 24px; height:24px; border-radius:50%; display:flex; align-items:center; justify-content:center;
  font-size:.75rem; font-weight:700; background:#EEF0F4; color:#5B6272;}
.nv-step.done .no {background:#12B76A; color:#fff;} .nv-step.warn .no {background:#F79009; color:#fff;}
.nv-step.bad .no {background:#F04438; color:#fff;} .nv-step.next .no {background:#3B5BDB; color:#fff;}
.nv-step .t {font-weight:650; font-size:.92rem; color:#1B2230;} .nv-step .d {font-size:.8rem; color:#7A8190;}
.nv-alert {padding:9px 12px; border-radius:6px; margin-bottom:8px; border:1px solid; background:#fff;}
.nv-alert.warn {border-color:#F5C98B; background:#FFFAF2;} .nv-alert.bad {border-color:#F3B2AC; background:#FFF6F5;}
.nv-alert.info {border-color:#C7D3F8; background:#F6F8FE;} .nv-alert.ok {border-color:#BFE6D3; background:#F3FBF7;}
.nv-alert .t {font-weight:650; font-size:.88rem; color:#1B2230;} .nv-alert .d {font-size:.8rem; color:#5B6272; margin-top:2px;}
.nv-sec {font-size:.95rem; font-weight:700; color:#1B2230; margin:14px 0 6px 0;}
/* 结果区：数字卡片 + 主操作卡（各页统一） */
.nv-kcard {background:#fff; border:1px solid #E3E6EC; border-radius:10px; padding:12px 16px; height:100%;}
.nv-kcard .v {font-size:1.6rem; font-weight:750; line-height:1.2; color:#1B2230; font-variant-numeric:tabular-nums;}
.nv-kcard .l {font-size:.78rem; color:#7A8190; margin-top:2px;}
.nv-kcard.warn .v {color:#B54708;} .nv-kcard.bad .v {color:#B42318;} .nv-kcard.ok .v {color:#067647;}
.nv-action {background:#fff; border:1px solid #E3E6EC; border-left:4px solid #3B5BDB; border-radius:10px;
  padding:14px 18px; margin:14px 0 8px 0;}
.nv-action .t {font-size:1.02rem; font-weight:700; color:#1B2230;}
.nv-action .d {font-size:.85rem; color:#4B5262; margin-top:4px; line-height:1.6;}
.nv-action code {background:#EEF2FF; color:#3B5BDB; padding:1px 7px; border-radius:4px; font-weight:700; font-size:.9rem;}
/* st.metric 也做成卡片，和上面一致 */
[data-testid="stMetric"] {background:#fff; border:1px solid #E3E6EC; border-radius:10px; padding:10px 16px;}
[data-testid="stMetricValue"] {font-size:1.6rem; font-weight:750;}
[data-testid="stMetricLabel"] p {font-size:.78rem; color:#7A8190;}
/* 上传框统一 */
[data-testid="stFileUploaderDropzone"] {background-image:none !important;}
/* 页头「下一步」链接：允许换行，不截断 */
[data-testid="stPageLink"] a {background:#fff; border:1px solid #C7D3F8; border-radius:8px;}
[data-testid="stPageLink"] p {white-space:normal !important; overflow:visible !important; text-overflow:clip !important;
  font-weight:600; color:#3B5BDB;}
.nv-next-l {font-size:.72rem; color:#7A8190; text-align:left; margin:0 0 2px 4px;}
</style>
"""


def kpis(items):
    """一排数字卡片。items: [(数字, 说明, 语气)]，语气 = ''/'ok'/'warn'/'bad'。"""
    cols = st.columns(len(items))
    for col, it in zip(cols, items):
        v, label, tone = (list(it) + [""])[:3]
        col.markdown(f"<div class='nv-kcard {tone}'><div class='v'>{v}</div><div class='l'>{label}</div></div>",
                     unsafe_allow_html=True)


def action_card(title, desc_html=""):
    """结果区的主操作说明卡（下面紧跟按钮）。"""
    st.markdown(f"<div class='nv-action'><div class='t'>{title}</div>"
                + (f"<div class='d'>{desc_html}</div>" if desc_html else "") + "</div>", unsafe_allow_html=True)


def copy_button(text: str, label: str, key: str = "", primary: bool = False):
    """真正能用的复制按钮。st.markdown 里的 <button onclick> 会被 Streamlit 去掉，所以用组件。
    primary=True 是蓝底主按钮（这一页最主要的操作），否则是白底次按钮。"""
    import json
    import streamlit.components.v1 as components
    bg, fg, bd = ("#3B5BDB", "#fff", "#3B5BDB") if primary else ("#fff", "#1B2230", "#D5D9E0")
    components.html(f"""
<style>html,body{{margin:0;padding:0;overflow:hidden}}</style>
<button id="b" style="width:100%;height:40px;border:1px solid {bd};border-radius:6px;background:{bg};color:{fg};
 font:600 14px Inter,-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;cursor:pointer">{label}</button>
<script>
const t = {json.dumps(text)};
const b = document.getElementById('b');
b.onclick = async () => {{
  let ok = false;
  try {{ await navigator.clipboard.writeText(t); ok = true; }} catch (e) {{
    const a = document.createElement('textarea'); a.value = t; document.body.appendChild(a); a.select();
    try {{ ok = document.execCommand('copy'); }} catch (e2) {{}} a.remove();
  }}
  b.textContent = ok ? '✓ 已复制，去表格里粘贴' : '复制失败，请展开下面手动复制';
  b.style.background = ok ? '#12B76A' : '#F04438'; b.style.borderColor = b.style.background; b.style.color = '#fff';
  setTimeout(() => {{ b.textContent = {json.dumps(label)}; b.style.background = '{bg}'; b.style.borderColor = '{bd}'; b.style.color = '{fg}'; }}, 3000);
}};
</script><!-- {key} -->""", height=40)


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def chip(text, kind="idle"):
    return f"<span class='nv-chip nv-{kind}'>{text}</span>"


def hint(html_text):
    st.markdown(f"<div class='nv-hint'>{html_text}</div>", unsafe_allow_html=True)


def sec(title):
    st.markdown(f"<div class='nv-sec'>{title}</div>", unsafe_allow_html=True)


# ───────────────────────── 当前用户 ─────────────────────────
def current_user() -> str:
    tok = st.session_state.get("nv_lark")
    if tok and tok.get("name"):
        return tok["name"]
    return st.session_state.get("nv_operator") or ""


def lark_token():
    tok = st.session_state.get("nv_lark")
    if not tok:
        return None
    try:
        tok = nv_lark.refresh(tok)
        st.session_state["nv_lark"] = tok
        return tok
    except Exception:  # noqa: BLE001
        st.session_state.pop("nv_lark", None)
        return None


# ───────────────────────── 共享存储 ─────────────────────────
@st.cache_resource
def _store():
    log = []
    try:
        with open(RUNLOG_FILE, encoding="utf-8") as f:
            log = [json.loads(x) for x in f if x.strip()]
    except Exception:  # noqa: BLE001
        pass
    try:
        with open(METRICS_FILE, encoding="utf-8") as f:
            mets = json.load(f)
    except Exception:  # noqa: BLE001
        mets = {}
    return {"runlog": log[-3000:], "files": {}, "metrics": mets}


# ───────────────────────── 认文件 ─────────────────────────
def _csv_df(raw):
    return nv_lark.csv_to_df(raw)


def identify_file(name: str, raw: bytes) -> str:
    n = (name or "").lower()
    try:
        if n.endswith(".pdf"):
            import inv_rules as R
            return R.identify_pdf(raw)
        if n.endswith((".xlsx", ".xls")):
            try:
                z = zipfile.ZipFile(io.BytesIO(raw))
                ss = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore") if "xl/sharedStrings.xml" in z.namelist() else ""
                if "Seller SKU" in ss or "warehouse_quantity" in ss:
                    return "TikTok 库存模板"
            except Exception:  # noqa: BLE001
                pass
            df = pd.read_excel(io.BytesIO(raw), dtype=str, nrows=5)
        else:
            df = _csv_df(raw)
        if df is None:
            return ""
        import bchain_rules
        if bchain_rules.is_bchain_table(df):
            return "B链库存表"
        import inv_rules as R
        k = R.identify_table(df)
        if k:
            return k
        cols = {str(c).strip() for c in df.columns}
        if {"SKU", "库位"} <= cols:
            return "产品图册"
        if "Location" in cols and ("On hand (new)" in cols or "Handle" in cols):
            return "Shopify 库存导出"
        if {"SKU", "款式英文名称"} <= cols:
            return "新款明细"
    except Exception:  # noqa: BLE001
        return ""
    return ""


# ───────────────────────── 今日文件中心 ─────────────────────────
class HubFile(io.BytesIO):
    """像 Streamlit 的上传文件一样用：.name .getvalue() .read() .seek()，pandas 能直接读。"""

    def __init__(self, entry):
        super().__init__(entry["raw"])
        self.name = entry["name"]
        self.size = len(entry["raw"])
        self.type = ""
        self.file_id = entry["md5"]
        self.entry = entry


def put_file(kind, name, raw, source="上传", meta=None):
    md5 = hashlib.md5(raw).hexdigest()
    with _lock:
        lst = _store()["files"].setdefault(kind, [])
        for e in lst:
            if e["md5"] == md5 and e["day"] == today():
                return e
        t = now_la()
        e = {"kind": kind, "name": name, "raw": raw, "md5": md5, "at": t, "day": t.strftime("%Y-%m-%d"),
             "who": current_user() or "（没填名字）", "source": source, "meta": meta or {}}
        if kind in LARK_TABLE_KINDS:
            e["df"] = _csv_df(raw)
        lst.append(e)
        lst[:] = [x for x in lst if x["day"] == e["day"]][-20:]
        return e


def files_today(kind=None):
    d = today()
    out = []
    for k, lst in _store()["files"].items():
        if kind is None or k == kind:
            out += [e for e in lst if e["day"] == d]
    return sorted(out, key=lambda e: e["at"], reverse=True)


def latest(kind):
    f = files_today(kind)
    return f[0] if f else None


def tables_today():
    """今天每张 Lark 表最新的一份：kind → {df, source, fname, who, at}。"""
    out = {}
    for k in LARK_TABLE_KINDS:
        e = latest(k)
        if e and e.get("df") is not None:
            out[k] = {"df": e["df"], "source": e["source"], "fname": e["name"], "who": e["who"], "at": e["at"]}
    return out


def put_table(kind, df, source, fname=""):
    """兼容旧调用：把 DataFrame 当文件放进中心。"""
    raw = df.to_csv(index=False).encode("utf-8-sig")
    put_file(kind, fname or f"{kind}.csv", raw, source=source)


def describe(e, with_name=True):
    src = "" if e["source"] == "上传" else f"{e['source']} · "
    nm = f"{e['name']} · " if with_name else ""
    return f"{nm}{src}{e['at']:%H:%M} {e['who']}"


ACCEPTS_AS = {"新款明细": {"产品图册"}}          # 这个输入框也收哪些「长得像别的」的文件
ACCEPTS_COLS = {"新款明细": {"SKU", "款式英文名称"}}  # 前提：必须有这些列


def _cols(raw):
    try:
        df = _csv_df(raw)
        return {str(c).strip() for c in df.columns} if df is not None else set()
    except Exception:  # noqa: BLE001
        return set()


def file_input(kinds, label, key, types=None, optional=False, auto=True):
    """文件输入框：今天已有的文件直接用（可换），没有才让传。返回 HubFile 或 None。
    kinds: 可接受的文件种类（按优先顺序）；也接受单个字符串。"""
    kinds = [kinds] if isinstance(kinds, str) else list(kinds)
    cands = [e for k in kinds for e in files_today(k)]
    users = []
    for k in kinds:
        users += [u for u in FILE_KINDS.get(k, {}).get("users", []) if u not in users]
    here = st.session_state.get("nv_page_title", "")
    others = [u for u in users if u != here]
    opt = " <span style='font-weight:400;color:#8A90A0'>（可选）</span>" if optional else ""
    st.markdown(f"<div class='nv-flabel'>{label}{opt}</div>", unsafe_allow_html=True)
    UP = "⬆️ 传一份新的…"
    chosen = None
    if cands:
        NO = "— 先不用 —"
        opts = ([] if auto else [NO]) + list(range(len(cands))) + [UP]
        pick = st.selectbox(label, opts, key=f"{key}__pick", label_visibility="collapsed",
                            format_func=lambda i: i if isinstance(i, str) else f"✓ {describe(cands[i])}")
        if pick == NO:
            hint(f"今天已有 {len(cands)} 份，确认是对的版本再选上。")
            return None
        if pick != UP:
            chosen = HubFile(cands[pick])
            k = cands[pick]["kind"]
            tip = FILE_KINDS.get(k, {})
            msg = f"今天已有，直接用。" + (f"这份也给 <b>{'、'.join(others)}</b> 用。" if others else "")
            if k == "核算后库存":
                msg = "用 ① 库存扣减中心刚算好的结果。<b>记得也把它粘回 Lark 库存表</b>。"
            if k == "B链核算后库存":
                msg = "用「B 链库存扣减」刚算好的结果。<b>记得也把它粘回 Lark 的 B 链库存表</b>。"
            hint(msg)
            return chosen
    f = st.file_uploader(label, type=types, key=key, label_visibility="collapsed")
    how = FILE_KINDS.get(kinds[0], {}).get("how", "")
    if f is None:
        hint((f"从哪来：{how}。" if how else "") + (f"传一次，<b>{'、'.join(others)}</b> 也会自动用。" if others else ""))
        return None
    raw = f.getvalue()
    k = identify_file(f.name, raw)
    base = [x for x in kinds if x not in ("核算后库存", "B链核算后库存")]
    # 新款明细本来就是从产品图册筛出来导出的，列和图册一样（有 SKU、库位、款式英文名称），
    # 在新款输入框里传进来就按新款明细收，不当成传错
    for want in kinds:
        if k in ACCEPTS_AS.get(want, ()) and ACCEPTS_COLS[want] <= _cols(raw):
            k = want
            break
    if k and k not in kinds:
        put_file(k, f.name, raw)
        st.warning(f"这份看起来是「{FILE_KINDS.get(k, {}).get('short', k)}」，不是这里要的「{label}」。"
                   f"已经帮你存到今日文件里，换一份对的再传。")
        return None
    e = put_file(k or base[0], f.name, raw) if (k or base) else None
    return HubFile(e) if e else f


# ───────────────────────── 页头 ─────────────────────────
def page_header(title, pages):
    meta = PAGE_META.get(title)
    st.session_state["nv_page_title"] = title
    if not meta:
        return
    no = step_no(title)
    nxt = STEP_ORDER[no] if no and no < len(STEP_ORDER) else None
    chips = []
    for need in meta["needs"]:
        alts = need.split("|")
        e = next((latest(a) for a in alts if latest(a)), None)
        nm = FILE_KINDS.get(alts[-1] if not e else e["kind"], {}).get("short", alts[0])
        if e:
            chips.append(f"<span class='nv-need have'>✓ {nm}<small>{e['at']:%H:%M} {e['who']}</small></span>")
        else:
            nm0 = " / ".join(FILE_KINDS.get(a, {}).get("short", a) for a in alts)
            chips.append(f"<span class='nv-need miss' title='{FILE_KINDS.get(alts[-1], {}).get('how', '')}'>○ {nm0}</span>")
    last = [e for e in runlog(today()) if e["tool"] in meta["tools"]]
    status = ""
    if last:
        e = last[-1]
        status = {"ok": chip(f"今天 {e['ts'][11:16]} 已跑 · 正常", "ok"),
                  "warn": chip(f"今天 {e['ts'][11:16]} 已跑 · {e['n_check']} 项要核对", "warn"),
                  "bad": chip(f"今天 {e['ts'][11:16]} 已跑 · 不能直接用", "bad")}[e["status"]]
    step_txt = f"<span class='nv-badge'>第 {no} / {len(STEP_ORDER)} 步</span>" if no else ""
    with st.container():
        c1, c2 = st.columns([5, 1.6], vertical_alignment="bottom")
        c1.markdown(
            f"<div class='nv-crumb'>中台工作台 › <b>{meta['section']}</b></div>"
            f"<div class='nv-title'><span class='t'>{title}</span>{step_txt}{status}</div>"
            f"<div class='nv-needs'>{''.join(chips)}</div>"
            f"<div class='nv-meta'>产出：{meta['makes']}" + (f"　·　💡 {meta['tip']}" if meta.get("tip") else "") + "</div>",
            unsafe_allow_html=True)
        if nxt and nxt in pages:
            c2.markdown("<div class='nv-next-l'>下一步</div>", unsafe_allow_html=True)
            c2.page_link(pages[nxt], label=nxt, icon="➡️")
    st.divider()


# ───────────────────────── 运行记录 ─────────────────────────
def record_run(report):
    titles = [i.title for i in report.blocked + report.checks]
    status = "bad" if report.blocked else ("warn" if report.checks else "ok")
    t = now_la()
    who = current_user() or "（没填名字）"
    entry = {"ts": t.isoformat(timespec="seconds"), "day": t.strftime("%Y-%m-%d"), "who": who,
             "tool": report.tool_name, "status": status, "n_check": len(report.checks),
             "n_block": len(report.blocked), "titles": titles[:8]}
    with _lock:
        log = _store()["runlog"]
        for e in reversed(log[-30:]):
            if (e["who"], e["tool"], e["status"], e["titles"]) == (who, entry["tool"], status, entry["titles"]) and \
                    (t - datetime.fromisoformat(e["ts"])).total_seconds() < 600:
                return
        log.append(entry)
        try:
            os.makedirs(nv_lark.DATA_DIR, exist_ok=True)
            with open(RUNLOG_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass


def runlog(day: str = None):
    log = _store()["runlog"]
    return [e for e in log if day is None or e["day"] == day]


def runlog_df(entries):
    icon = {"ok": "✅ 正常", "warn": "⚠️ 要核对", "bad": "🔴 不能直接用"}
    return pd.DataFrame([{"时间(LA)": e["ts"][5:16].replace("T", " "), "谁": e["who"], "程序": e["tool"],
                          "结果": icon[e["status"]] + (f" {e['n_check']} 项" if e["status"] == "warn" else ""),
                          "要核对的事": "；".join(e["titles"][:3])} for e in reversed(entries)])


# ───────────────────────── 跨程序对账用的数 ─────────────────────────
def put_metric(tool, md5, data):
    """对账用的数（哪份文件、多少件），存盘，重启不丢；只留最近 7 天。"""
    with _lock:
        mets = _store()["metrics"]
        mets.setdefault(today(), {}).setdefault(tool, {})[md5] = dict(data, at=now_la().strftime("%H:%M"))
        for d in sorted(mets)[:-7]:
            mets.pop(d, None)
        try:
            os.makedirs(nv_lark.DATA_DIR, exist_ok=True)
            with open(METRICS_FILE, "w", encoding="utf-8") as f:
                json.dump(mets, f, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            pass


def metrics(tool):
    return _store()["metrics"].get(today(), {}).get(tool, {})


def fetch_all_from_lark(kinds=None):
    tok = lark_token()
    links = nv_lark.table_links()
    errs = {}
    if not tok:
        return {"*": "还没用 Lark 登录"}
    for kind in kinds or LARK_TABLE_KINDS:
        if kind not in links:
            continue
        try:
            raw = nv_lark.export_csv(tok, links[kind])
            put_file(kind, f"{kind}（Lark）.csv", raw, source="Lark")
        except Exception as e:  # noqa: BLE001
            errs[kind] = str(e)
    return errs


def fmt_time(dt) -> str:
    return dt.strftime("%H:%M")
