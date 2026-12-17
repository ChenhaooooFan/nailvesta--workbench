# NailVesta 促销巡检（中台工作台 ·「促销」）
#
# 两件事：
#   1. 上传产品图册 → 算出「该不该 5 折」的名单 → 一键复制，给书签用
#      该 5 折 = 上架状态是「待下架」，并且「【新】加入 Secret Collection 时间」已经到了（≤ 现在，洛杉矶时间）
#      名单里存的是每款的状态 + 时间，书签每次运行时按当时的时间现算，所以名单不用每小时换，图册改了才要重新复制
#   2. 安装「促销巡检」书签（promo_check.js）：员工在自己的 Chrome / Edge 打开 TikTok Flash Sale 活动页点一下，
#      自动展开、滚到底、读出每个 SKU 的折扣和 Action 开关，按名单核对，有问题的行标红。
#      只读员工屏幕上已经显示的内容，不改价格、不多发请求，用的是员工自己的浏览器和 IP。
import io
import json
import os
import re
import time
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import nv_core as C
import operations as O
import workflow as W
from nv_report import Report

LA = ZoneInfo("America/Los_Angeles")
_HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_HERE, "promo_check.js"), encoding="utf-8") as f:
    JS = f.read()
# 书签网址：javascript: + 整段代码（脚本里只用块注释，去掉注释、压成一行也不会断）
_SLIM = re.sub(r"/\*.*?\*/", "", JS, flags=re.S)
_SLIM = "\n".join(l.strip() for l in _SLIM.splitlines() if l.strip())
BOOKMARK = "javascript:" + quote(_SLIM, safe="")
_V = re.search(r'var VER = "([^"]+)"', JS)
BM_VER = _V.group(1) if _V else "?"


# ───────────────────────── 图册 → 名单 ─────────────────────────
def read_table(uploaded) -> pd.DataFrame:
    data = uploaded.getvalue()
    if uploaded.name.lower().endswith((".xlsx", ".xls")):
        return pd.read_excel(io.BytesIO(data))
    for enc in ["utf-8-sig", "utf-8", "gb18030", "latin1"]:
        try:
            return pd.read_csv(io.BytesIO(data), encoding=enc)
        except Exception:  # noqa: BLE001
            continue
    raise ValueError("产品图册读不出来，请上传 CSV 或 Excel。")


def _col(df, exact, contains=None, avoid=None):
    """找列：先按完整列名，再按「包含这几个词」。不分大小写、不看空格（Lark 里写成 secret collection 也认）。"""
    def k(x):
        return re.sub(r"\s+", "", str(x)).lower()
    cols = [k(c) for c in df.columns]
    for e in exact:
        if k(e) in cols:
            return df.columns[cols.index(k(e))]
    if contains:
        for i, c in enumerate(cols):
            if all(k(w) in c for w in contains) and not (avoid and any(k(a) in c for a in avoid)):
                return df.columns[i]
    return None


def to_ms(v):
    """图册里的时间 → 毫秒时间戳（按洛杉矶时间）。只写日期的，算那天 00:00 开始。空 / 认不出 → None。"""
    try:
        if v is None or pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, pd.Timestamp):
        v = v.strftime("%Y-%m-%d %H:%M:%S")
    s = str(v).strip()
    if not s or s.lower() in ("nan", "nat", "none", "-"):
        return None
    if re.fullmatch(r"\d{12,13}(\.0)?", s):          # Lark 导出有时给毫秒时间戳
        return int(float(s))
    try:
        t = pd.to_datetime(s.replace("年", "/").replace("月", "/").replace("日", ""), errors="raise")
    except Exception:  # noqa: BLE001
        return None
    if t.tzinfo is None:
        t = t.tz_localize(LA)
    return int(t.timestamp() * 1000)


def build_list(df):
    name_c = _col(df, ["款式英文名称", "英文名称"])
    status_c = _col(df, ["产品状态", "上架状态"])
    # Lark 里实际列名是「【新】加入 secret collection 日期」（12-08 导出），写成「时间」也认
    time_c = _col(df, ["【新】加入 secret collection 日期", "【新】加入 Secret Collection 时间"],
                  contains=["【新】", "secret collection"])
    miss = [n for n, c in (("款式英文名称", name_c), ("产品状态 / 上架状态", status_c),
                           ("【新】加入 Secret Collection 时间", time_c)) if c is None]
    if miss:
        old = _col(df, [], contains=["旧", "Secret Collection"])
        return None, miss, old
    items, seen, bad_time, dup = [], {}, [], []
    for _, r in df.iterrows():
        name = str(r[name_c]).strip() if pd.notna(r[name_c]) else ""
        if not name:
            continue
        status = str(r[status_c]).strip() if pd.notna(r[status_c]) else ""
        raw_t = r[time_c]
        t = to_ms(raw_t)
        if t is None and pd.notna(raw_t) and str(raw_t).strip():
            bad_time.append((name, str(raw_t)))
        key = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
        if key in seen:
            # 同名多行（比如多个 SKU 行）：有一行是待下架就按待下架，时间取最早的
            j = seen[key]
            o = items[j]
            if (o[1], o[2]) != (status, t):
                dup.append(name)
            if status == "待下架" and (o[1] != "待下架" or (t is not None and (o[2] is None or t < o[2]))):
                items[j] = [name, status, t]
            continue
        seen[key] = len(items)
        items.append([name, status, t])
    return dict(items=items, bad_time=bad_time, dup=sorted(set(dup)), cols=(name_c, status_c, time_c)), [], None


def fmt_la(ms):
    return datetime.fromtimestamp(ms / 1000, LA).strftime("%m/%d %H:%M").replace(" 00:00", "")


# ───────────────────────── 页面 ─────────────────────────
st.markdown("<div class='nv-h2' style='margin-top:14px'>① 今天的图册名单</div>", unsafe_allow_html=True)
cat_file = C.file_input("产品图册", "产品图册（CSV / Excel，Lark 导出全部数据）", key="pc_cat", types=["csv", "xlsx", "xls"])

if cat_file is not None and C.run_button("生成巡检名单"):
    rep = Report("促销巡检名单")
    try:
        res, miss, old = build_list(read_table(cat_file))
    except Exception as e:  # noqa: BLE001
        res, miss, old = None, [str(e)], None
    if res is None:
        st.error("这份图册里找不到：" + "、".join(miss)
                 + ("。\n\n只有「" + str(old) + "」这一列——这份可能是旧的导出，请重新从 Lark 导出图册。" if old else "。"))
    else:
        now = int(time.time() * 1000)
        items = res["items"]
        due = sorted([i for i in items if i[1] == "待下架" and i[2] is not None and i[2] <= now], key=lambda i: i[2])
        later = sorted([i for i in items if i[1] == "待下架" and i[2] is not None and i[2] > now], key=lambda i: i[2])
        notime = [i for i in items if i[1] == "待下架" and i[2] is None]
        for n, raw in res["bad_time"]:
            rep.check(f"{n}：时间「{raw}」认不出", "请在图册里改成 2026/12/05 或 2026/12/05 10:00 这样的格式，再重新导出。")
        for i in notime:
            rep.check(f"{i[0]}：待下架，但没填【新】加入 Secret Collection 时间", "书签会把这款标黄（没法判断该不该 5 折）。请在图册里补上时间。")
        if res["dup"]:
            rep.info(f"图册里有 {len(res['dup'])} 个款名出现了多行且内容不一样", "按「有一行是待下架就算待下架、时间取最早」处理：" + "、".join(res["dup"][:8]))
        payload = "NVPROMO:" + json.dumps({"v": 1, "made": now, "src": cat_file.name, "items": items},
                                          ensure_ascii=False, separators=(",", ":"))
        W.save_result("巡检名单.txt",payload)
        c1, c2, c3 = st.columns(3)
        c1.metric("现在该 5 折", f"{len(due)} 款")
        c2.metric("待下架、还没到时间", f"{len(later)} 款")
        c3.metric("待下架、没填时间", f"{len(notime)} 款")
        components.html(f"""
<!doctype html><html><head><meta charset="utf-8"><style>
body{{margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#2B2024}}
button{{background:#B4305F;color:#fff;border:0;border-radius:10px;padding:9px 18px;font-weight:700;cursor:pointer;font-size:14px}}
.s{{font-size:12.5px;color:#7B6A70;margin-left:10px}}
</style></head><body>
<button id="b">复制图册名单</button><span class="s" id="m">复制后去 TikTok 活动页点书签，第一次会让你粘贴；图册改过才需要重新复制。</span>
<textarea id="t" style="position:absolute;left:-9999px">{payload.replace("<", "&lt;")}</textarea>
<script>
document.getElementById('b').onclick=function(){{var t=document.getElementById('t');t.select();
var ok=function(){{document.getElementById('m').textContent='✅ 已复制（{len(items)} 款）。去 TikTok 活动页点书签 →「从剪贴板读取」或粘贴。';}};
try{{navigator.clipboard.writeText(t.value).then(ok,function(){{document.execCommand('copy');ok();}});}}catch(e){{document.execCommand('copy');ok();}}}};
</script></body></html>""", height=52)
        tomorrow=C.now_la().date()+__import__("datetime").timedelta(days=1)
        soon=[item[0] for item in later if __import__("datetime").datetime.fromtimestamp(item[2]/1000,C.LA).date()==tomorrow]
        if soon:st.info("明天开始五折　"+"、".join(soon))
        t1, t2 = st.tabs([f"现在该 5 折（{len(due)}）", f"还没到时间（{len(later)}）"])
        t1.dataframe(pd.DataFrame([{"款式": i[0], "开始 5 折（洛杉矶）": fmt_la(i[2])} for i in due]),
                     hide_index=True, width="stretch", height=min(420, 38 + 35 * max(1, len(due))))
        t2.dataframe(pd.DataFrame([{"款式": i[0], "开始 5 折（洛杉矶）": fmt_la(i[2])} for i in later]),
                     hide_index=True, width="stretch", height=min(420, 38 + 35 * max(1, len(later))))
    rep.render()

O.activity()

# 下半页：② 装书签（方法二收起来）③ 每天怎么做；规则收进折叠，安全说明和版本号放最下面一行
_CSS = """<style>
.pc-steps{background:#fff;border:1px solid var(--nv-line2);border-radius:14px;overflow:hidden}
.pc-step{display:flex;gap:14px;align-items:flex-start;padding:12px 18px;border-top:1px solid var(--nv-line)}
.pc-step:first-child{border-top:0}
.pc-n{flex:none;width:24px;height:24px;border-radius:50%;background:var(--nv-tint);color:var(--nv-accent);
  font-weight:700;font-size:13px;display:grid;place-items:center;margin-top:1px}
.pc-n.e{background:none;font-size:15px}
.pc-step b{display:block;font-size:14px;font-weight:600;color:var(--nv-ink);line-height:1.5}
.pc-step .nv-s{display:block;line-height:1.6;margin-top:1px}
</style>"""


def _rows(rows):
    return "<div class='pc-steps'>" + "".join(
        f"<div class='pc-step'><span class='pc-n{' e' if not k.isdigit() else ''}'>{k}</span>"
        f"<div><b>{t}</b><span class='nv-s'>{d}</span></div></div>" for k, t, d in rows) + "</div>"


st.markdown(_CSS + "<div class='nv-h2' style='margin-top:26px'>② 第一次用：装书签"
            "<span class='nv-s'>每台电脑装一次，Chrome / Edge、Mac / Windows 都一样</span></div>", unsafe_allow_html=True)
_FRAME_CSS = """
body{margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#2B2024;background:transparent}
.s{font-size:12.5px;color:#7B6A70}
"""
components.html(f"""
<!doctype html><html><head><meta charset="utf-8"><style>{_FRAME_CSS}
.card{{background:#fff;border:1px solid #E7D2D9;border-radius:14px;padding:14px 18px;display:flex;gap:18px;align-items:center;box-sizing:border-box}}
a.bm{{flex:none;display:inline-block;background:#B4305F;color:#fff;text-decoration:none;font-weight:700;padding:9px 20px;border-radius:10px;cursor:grab}}
.t{{font-weight:600}}
</style></head><body><div class="card">
<a class="bm" href="{BOOKMARK}" onclick="alert('不要在这里点：按住它，拖到浏览器上方的书签栏里。');return false;">促销巡检</a>
<div><div class="t">按住左边的粉色按钮，拖到浏览器顶部的书签栏，松手就装好了。</div>
<div class="s">看不到书签栏：Mac 按 Cmd+Shift+B，Windows 按 Ctrl+Shift+B。</div></div>
</div></body></html>
""", height=84)
with st.expander("拖不动？手动添加书签"):
    components.html(f"""
<!doctype html><html><head><meta charset="utf-8"><style>{_FRAME_CSS}
ol{{margin:0 0 10px 0;padding-left:20px}}
textarea{{width:100%;height:34px;font-size:11px;border:1px solid #E7D2D9;border-radius:8px;resize:none;color:#7B6A70;box-sizing:border-box}}
button{{background:#B4305F;color:#fff;border:0;border-radius:8px;padding:6px 14px;cursor:pointer;font-size:13px;font-weight:700;margin-top:6px}}
</style></head><body>
<ol><li>点下面的「复制书签代码」</li><li>右键书签栏 →「添加网页 / 添加收藏」</li>
<li>名称写「促销巡检」，网址粘贴刚才复制的代码 → 保存</li></ol>
<textarea id="code" readonly>{BOOKMARK}</textarea>
<button onclick="var t=document.getElementById('code');t.select();try{{navigator.clipboard.writeText(t.value).then(function(){{ok()}},function(){{document.execCommand('copy');ok()}})}}catch(e){{document.execCommand('copy');ok()}}">复制书签代码</button>
<span id="ok" class="s"></span>
<script>function ok(){{document.getElementById('ok').textContent=' 已复制';}}</script></body></html>
""", height=160)

st.markdown("<div class='nv-h2'>③ 每天巡检怎么做</div>" + _rows([
    ("1", "复制图册名单", "在上面传今天的产品图册（别的程序今天已经传过就直接用），点「生成巡检名单」，再点「复制图册名单」。图册没改过就不用重新复制。"),
    ("2", "逐个打开活动，点书签", "Main Flash Sale、Top Trend、POSTLIVE、50% 那个活动……打开活动详情页（能看到 Product name / Deal price / "
                         "Action 那张表），点书签。第一次会让你粘贴名单；之后直接开始读，读的时候不要动页面。"),
    ("3", "只改标红的", "右边面板列出要改的款，点一行跳到那个 SKU；红底要改，黄底请确认。改完点「重新巡检」，看到「✅ 全部正确」就是这个活动查完了。"),
    ("4", "需要报给别人时", "点「复制问题清单」，直接粘贴到 Lark。"),
]), unsafe_allow_html=True)

st.markdown("<div style='height:14px'></div>", unsafe_allow_html=True)
with st.expander("标红 / 标黄是什么意思？（它按什么规则查）"):
    st.markdown(_rows([
        ("🔴", "应该 5 折", "图册里是待下架、【新】加入 Secret Collection 时间已经到了，但不是 50% off。"),
        ("🔴", "不该 5 折 / 还没到 5 折时间", "是 50% off，但图册里不是待下架，或者是待下架但时间还没到。"),
        ("🔴", "和本链正常折扣不一样", "不该 5 折的款，要和这个链接里其它不该 5 折的款一样（比如 Main 里都是 20% off）。"),
        ("🔴", "开关关了 / 同一款尺码折扣不一样", "Action 开关必须开；同一款的 S / M / L 折扣必须一样。"),
        ("🟡", "图册里找不到 / 待下架但没填时间", "TikTok 上的款名在图册「款式英文名称」里对不上，或者图册没填时间，没法判断，请人看一眼。"),
        ("⚠️", "没读全", "面板会写「读到 几 / 几」。没读全的话结果不算数，再点一次书签。"),
    ]), unsafe_allow_html=True)

st.markdown("<div class='nv-s' style='margin-top:18px;line-height:1.7'>"
            "🔒 书签只读你屏幕上已经显示的内容，不会改任何价格，也不会另外访问 TikTok；用的是你自己的浏览器和网络，和你平时手动看一样。"
            "图册名单只存在你这台电脑的浏览器里。<br>"
            f"书签版本 v{BM_VER}：书签面板底部也写着版本号，不一样就删掉旧书签重新拖一次。</div>", unsafe_allow_html=True)
