# NailVesta Bundle 库存扣减（中台工作台 ·「库存」）—— 12/10 上架的 3 个 bundle 链接专用
#
# 为什么单独一页：这 3 个链接只在活动期卖，① 库存扣减中心遇到 "Xmas A-S" 这类卖家 SKU 会当配件跳过（不扣）。
# 单独写一页，活动结束后整页（apps/bundle_stock.py + bundle_rules.py + bundle_sku_mapping.json）删掉就行，不会留在 ① 的逻辑里。
#
# 做法：TikTok List 里每一行 bundle 卖家 SKU（Xmas A-S …）→ 查对照表 → 4 款同尺码指甲 + 1 款固定赠品，各扣「件数」个。
#   · 在 ① 算好的「核算后库存」上继续扣（不重复扣 ① 已经算过的），结果仍叫「核算后库存」、自动交给 ② ③
#   · 随机赠品（顾客不能指定）没法提前扣：只统计数量，人工挑完款后另行扣
#   · 程序只读 Lark、不保存历史：算完把这一列粘回 Lark 库存表（代替 ① 那一列）
import hashlib
import io

import pandas as pd
import streamlit as st
from nv_core import stop_page
import workflow as W

import bundle_rules as BR
import inv_rules as R
import nv_core as C
import nv_parsers
from nv_report import Report

REPORT_SLOT = st.container()


@st.cache_data(show_spinner="正在读 TikTok List…", max_entries=30)
def _parse_tk(raw: bytes):
    return nv_parsers.parse_tiktok_picking(raw)


C.hint("只处理 <b>Christmas / Cute / Classic & Floral</b> 三个 bundle 链接（卖家 SKU 如 <b>Xmas A-S、Cute B-M、Classic C-L</b>）"
       "和 <b>CHRISTMAS GIFT BOX</b> 链接（卖家 SKU 如 <b>Classic Red-S、Winter Frost-M、Cozy Christmas-L、Ruby Snow-S</b>）。"
       "每卖 1 个：4 款同尺码指甲 + 1 款固定赠品各扣 1；随机赠品另行扣。CHRISTMAS GIFT BOX 链接这页只扣 4 款指甲，"
       "卸甲笔和圣诞礼盒是 B 链商品，在「B 链库存扣减」页扣，没有随机赠品。"
       "库存核算会包含选中的 Bundle。追加 List 后请重新核算，上传文件不会触发扣减。")

# ───────────────────────── 1. 文件 ─────────────────────────
st.markdown("<div class='nv-flabel'>TikTok List（和「库存核算」用同一批，勾上的都会算）</div>", unsafe_allow_html=True)
more = st.file_uploader("今天还没传的 List 拖到这里（传过的不用再传）", type=["pdf"], accept_multiple_files=True, key="bd_files")
for f in more or []:
    if R.identify_pdf(f.getvalue()) == "TikTok List":
        C.put_file("TikTok List", f.name, f.getvalue())
    else:
        st.warning(f"「{f.name}」不是 TikTok List，没用。")
chosen = []
for e in sorted(C.files_today("TikTok List"), key=lambda e: e["at"]):
    if st.checkbox(f"{e['name']}", value=True, key=f"bd_pdf_{e['md5']}", help=f"{e['at']:%H:%M} {e['who']} 传的"):
        chosen.append(e)
if not chosen:
    st.info("今天还没有 TikTok List。拖进上面的框，或者先在「TikTok 拣货」页传。")
    stop_page()

st.markdown("<div class='nv-flabel'>库存表（用「库存核算」算好的「核算后库存」）</div>", unsafe_allow_html=True)
# 已经扣过 Bundle 的那份不能再当底（会扣两遍）→ 不列出来；只列 ① 的结果和 Lark 原始库存表
cands = ([e for e in C.files_today("核算后库存") if not e["meta"].get("bundle")] + C.files_today("库存表"))
up = st.file_uploader("或者传一份库存表 CSV", type=["csv"], key="bd_inv_up")
if up is not None:
    k = C.identify_file(up.name, up.getvalue())
    if k == "库存表":
        C.put_file(k, up.name, up.getvalue())
        st.rerun()
    st.warning("这份不像库存表（要有「SKU编码」「当前库存」两列）。")
if not cands:
    st.info("先去「库存核算」算一遍；或者在上面传 Lark 导出的库存表。")
    stop_page()
pick = st.selectbox("库存表", range(len(cands)), label_visibility="collapsed",
                    format_func=lambda i: f"{'核算后库存（库存核算算好的）' if cands[i]['kind'] == '核算后库存' else '库存表（Lark 原始）'}　{C.describe(cands[i])}")
W.stale_guard(cands[pick], "bd_inv")   # 12-17：① 算好的库存过时了先拦一下
if not C.run_button("开始核算 Bundle 库存"):
    stop_page()

base = cands[pick]
from_step1 = base["kind"] == "核算后库存"
inv_df = C._csv_df(base["raw"])

nvr = Report("Bundle库存扣减")
if inv_df is None or "SKU编码" not in inv_df.columns or "当前库存" not in inv_df.columns:
    nvr.stop("这份库存表里没有 `SKU编码` 和 `当前库存` 两列", fix="从 Lark 产品库存表导出 CSV，或用「库存核算」算好的结果。")
    with REPORT_SLOT:
        nvr.render()
    stop_page()
if not from_step1:
    nvr.check("用的是 Lark 原始库存表，不是「库存核算」算好的结果",
              "结果里只含 Bundle 的扣减，没有「库存核算」的加减，所以<b>不会</b>自动交给 TikTok / Shopify 库存同步，也不能直接粘回 Lark。",
              fix="先去「库存核算」算完，再回来选「核算后库存（库存核算算好的）」。")

# ───────────────────────── 2. 读 List、扣 ─────────────────────────
moves, orders, unknown, recon = [], [], [], []
seen_pdf, seen_order = {}, {}
for e in chosen:
    h = hashlib.md5(e["raw"]).hexdigest()
    if h in seen_pdf:
        continue
    seen_pdf[h] = e["name"]
    r = _parse_tk(e["raw"])
    row_total = sum(x["数量"] for x in r["rows"])
    ok = bool(r["expected_total"]) and row_total == r["expected_total"]
    recon.append({"文件": e["name"], "PDF 标注件数": r["expected_total"], "程序读到": row_total, "对账": "✅" if ok else "❌"})
    if not ok:
        nvr.stop(f"TikTok List「{e['name']}」对账不平：PDF 标注 {r['expected_total']} 件，程序读到 {row_total} 件",
                 "这份 PDF 里 bundle 的数可能读漏了，扣减数不可信。", fix="把 PDF 发给管程序的人；今天先不要粘回结果。")
    for row in r["rows"]:
        for oid in row["订单号"]:
            seen_order.setdefault((oid, BR._norm(row["Seller SKU"])), set()).add(e["name"])
    m, o, u = BR.expand_list_rows(r["rows"], e["name"])
    moves += m
    orders += o
    unknown += u
dups = [(k, v) for k, v in seen_order.items() if len(v) > 1 and BR.lookup(k[1])]
if dups:
    nvr.check("同一个 bundle 订单出现在不止一份 List 里 → 都扣了，请确认",
              detail=pd.DataFrame([{"订单号": k[0], "卖家SKU": BR.lookup(k[1])["seller_sku"], "出现在": "、".join(sorted(v))} for k, v in dups]),
              fix="规则：同一批订单只取一份。重复的那份取消勾选后重新算。")
if unknown:
    nvr.check(f"{len(unknown)} 行看起来是 bundle，但对照表里没有这个卖家 SKU → 没扣",
              detail=pd.DataFrame(unknown), fix="确认 TikTok 上的卖家 SKU 写法；是新的 bundle 的话告诉管程序的人加进对照表。", level="bad")

inv = inv_df.copy()
inv["SKU"] = inv["SKU编码"].astype(str).str.strip().str.upper()
nums = pd.to_numeric(inv["当前库存"].astype(str).str.replace(",", "").str.strip(), errors="coerce")
_d = inv["SKU"][inv["SKU"].ne("") & inv["SKU"].duplicated(keep=False)]
if len(_d):
    nvr.stop("库存表里有重复的 SKU编码", "同一个 SKU 两行，不知道扣哪行。", fix="先在 Lark 库存表删掉重复行。",
             detail=pd.DataFrame({"SKU编码": sorted(set(_d))}))
stock = {}
for s, v in zip(inv["SKU"], nums):
    if s:
        stock[s] = None if pd.isna(v) else float(v)
summary = BR.settle(stock, moves)
sdf = pd.DataFrame(summary, columns=["库存SKU编码", "款名称", "类型", "当前库存", "减扣数量", "减扣后库存", "备注", "来源卖家SKU"])

no_row = sdf[sdf["备注"].str.startswith("库存表里没有")]
if len(no_row):
    nvr.check(f"{len(no_row)} 个 SKU 库存表里没有这一行 → 没扣", detail=no_row[["库存SKU编码", "款名称", "减扣数量", "备注"]],
              fix="库存表补上这个 SKU 后重跑。", level="bad")
bad_num = sdf[sdf["备注"].str.startswith("库存表里「当前库存」")]
if len(bad_num):
    nvr.check(f"{len(bad_num)} 个 SKU 的「当前库存」不是数字 → 没扣", detail=bad_num[["库存SKU编码", "款名称", "减扣数量", "备注"]],
              fix="去 Lark 补上数字后重跑。", level="bad")
neg = sdf[sdf["备注"].str.startswith("⚠")]
if len(neg):
    nvr.check(f"{len(neg)} 个 SKU 扣完是负数", "说明库存不够（bundle 已经卖出去了），或库存表本来就不准。",
              detail=neg[["库存SKU编码", "款名称", "当前库存", "减扣数量", "减扣后库存"]], fix="去仓库盘点这几款，核对后再粘回；该补货的补货。")

n_orders = sum(o["件数"] for o in orders)
n_rand = sum(o["随机赠品"] for o in orders)
if not moves:
    nvr.check("本次没有识别到 Bundle 订单", f"这次用了 {len(recon)} 份 TikTok List，里面没有 Bundle 链接的卖家 SKU（Xmas / Cute / Classic / CHRISTMAS GIFT BOX），库存不变。",
              fix="如果今天其实有 Bundle 订单，确认 TikTok List 都放进来、勾上了。")
else:
    nvr.done(f"Bundle 扣减完成：{n_orders} 个 bundle，共扣 {int(sdf['减扣数量'].sum())} 件，涉及 {len(sdf)} 个 SKU",
             "每个 bundle = 4 款同尺码指甲 + 1 款固定赠品；CHRISTMAS GIFT BOX 链接 = 4 款同尺码指甲（卸甲笔、圣诞礼盒在 B 链页扣）")
if n_rand:
    nvr.check(f"{n_rand} 个随机赠品还没扣库存", "顾客不能指定，送哪款由仓库挑。挑完后按平时的「其它出库」登记，由「库存核算」扣。",
              fix="随机赠品算在「库存核算」的「其它出库扣减」里（登记款式 + 尺码），别在这页重复扣。", level="idle")

# ───────────────────────── 3. 结果 ─────────────────────────
# 含 Bundle 的库存：永远从 ① 的原始结果算（不会叠在已经扣过的那份上）；同样的输入只存一次
out_df, _ = BR.apply_to_inventory(inv_df, moves) if moves else (inv_df, [])
col_text = "\n".join(out_df["当前库存"].astype(str)) if out_df is not None else ""
relay_ok = from_step1 and bool(moves) and not nvr.blocked and out_df is not None
if relay_ok:
    BR.relay(C, base, moves)

xls = io.BytesIO()
with pd.ExcelWriter(xls, engine="openpyxl") as w:
    sdf.to_excel(w, index=False, sheet_name="汇总减扣")
    pd.DataFrame(moves).to_excel(w, index=False, sheet_name="订单明细")
    pd.DataFrame(orders).to_excel(w, index=False, sheet_name="bundle订单（含赠品）")
    ck = nvr.checklist_df()
    if len(ck):
        ck.to_excel(w, index=False, sheet_name="需要核对")

with REPORT_SLOT:
    if not nvr.blocked and moves:
        nvr.verdict = "算好了，可以粘回 Lark 库存表（代替「库存核算」那一列）" if from_step1 else "只算了 Bundle，不能直接粘回（见下面核对）"
        with nvr.card():
            C.kpis([(f"{n_orders:,}", "个 bundle"), (f"{int(sdf['减扣数量'].sum()):,}", "件扣减"), (f"{len(sdf)}", "个 SKU 有变化"),
                    (f"{len(neg)}", "个 SKU 算完是负数", "bad" if len(neg) else "ok"),
                    (f"{n_rand}", "个随机赠品要另扣", "warn" if n_rand else "ok")])
            if from_step1:
                C.action_card(f"把核算后库存粘回 Lark（{len(inv_df)} 行）",
                              "这一列 =「库存核算」的结果再扣 Bundle，和「库存核算」页一键复制的那一列<b>是同一份</b>，粘哪边都行。"
                              "<br>已经自动交给 TikTok / Shopify 库存同步。之后重新跑「库存核算」也没关系，程序会自动重新套上 Bundle。")
                b1, b2 = st.columns([1.2, 1.2], vertical_alignment="center")
                with b1:
                    C.copy_button(col_text, f"复制核算后库存（{len(inv_df)} 行）", key="bd", primary=True)
                W.download(b2, "下载 Bundle 扣减记录 Excel", xls.getvalue(), width="stretch", on_click="ignore",
                                   file_name=f"Bundle库存扣减_{C.today()}.xlsx",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
    nvr.render()

if moves:
    st.subheader("每个 SKU 扣了多少")
    st.dataframe(sdf, hide_index=True, width="stretch", height=min(520, 36 * (len(sdf) + 1) + 4))
    st.subheader("bundle 订单")
    st.dataframe(pd.DataFrame(orders), hide_index=True, width="stretch")
    W.download(st, "下载 Bundle 扣减记录 Excel（汇总 · 订单明细）", xls.getvalue(), key="bd_xlsx2",
                       file_name=f"Bundle库存扣减_{C.today()}.xlsx",
                       on_click="ignore", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if from_step1:
        with st.expander("复制不了时，从这里手动复制这一列"):
            st.code(col_text, language="text")
st.subheader("TikTok List 对账")
st.dataframe(pd.DataFrame(recon), hide_index=True, width="stretch")
