# NailVesta B 链库存扣减（中台工作台 ·「库存」）
#
# 每天算一次 B 链商品（工具包 / 折叠盒 / 美甲册 / 卸甲笔 / 灯胶套装 / 指甲剪 / 精华笔 / 小米胶）的库存：
#   核算后 = Lark「B 链当前库存」表里的数 + 加回 − 扣减
# 来源和取数规则跟 ① 库存扣减中心完全一样（同一批文件、同一套规则，见 inv_rules.py），只是只认 B 链商品：
#   · TikTok List / 独立站 Slip：按 SKU 认，工具包 1 件 = 10 个
#   · 水单 / B4 / 其它出库 / 换货 / 未发出包裹 / 退货：按表里写的商品名或 SKU 认
# 程序不保存历史：算完把「核算后」这一列粘回 Lark，Lark 是标准数据。结果会自动交给 ② TK 后台库存上传。
import hashlib
from datetime import datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from nv_core import stop_page
import workflow as W
import operations as O

import bchain_catalog as BC
import bchain_rules as B
import inv_ledger as L
import inv_rules as R
import ledger_ui as LUI
import nv_core as C
import nv_lark
import nv_parsers
from nv_report import Report

REPORT_SLOT = st.container()

# 刚点过「确认已核算」/ 撤销（页面重跑了，核算结果已收起）：在最上面显示结果和撤销；刚核算完的那一次，放在结果卡里
if not st.session_state.get("nv_run_开始核算 B 链库存"):
    LUI.panel("B", st.session_state.get("B_pending"), "top", "B 链退货入库 / 其它出库")


@st.cache_data(show_spinner="正在读 TikTok List…", max_entries=30)
def _parse_tk(raw: bytes):
    return nv_parsers.parse_tiktok_picking(raw)


@st.cache_data(show_spinner="正在读独立站 Slip…", max_entries=30)
def _parse_slip(raw: bytes):
    return nv_parsers.parse_shopify_slip(raw)


# ───────────────────────── 1. 核算日 ─────────────────────────
la_today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
c1, c2 = st.columns([1, 2.4], vertical_alignment="bottom")
with c1:
    T = st.date_input("核算日（洛杉矶时间）", value=la_today, key="bc_day")
Y = T - timedelta(days=1)
with c2:
    st.markdown(f"<div class='nv-dayline'>当天 <b>{T:%m/%d}</b>　·　前一天 <b>{Y:%m/%d}</b>（达人换货、深达水单按前一天）　·　只算 B 链商品，美甲不动</div>",
                unsafe_allow_html=True)
C.hint("取数规则和「库存核算」一样：当天 = 后台订单 · B4 · 普通水单；前一天 = 达人换货 · 深达水单；"
       "<b>其它出库 · 退货入库 = 核算日及以前、还没标「已扣减 / 已加库存」的记录</b>（更早日期漏掉的会补上，晚于核算日的不算）。"
       "核算前库存用「当前库存」这一列（盘货库存那一列不看），盘完库请直接改 Lark 的「当前库存」。", fold=True)

# ───────────────────────── 2. 文件 ─────────────────────────
f1, f2 = st.columns([1, 1.4], gap="medium")
with f1:
    inv_file = C.file_input("B链库存表", "B 链库存表（Lark 导出 CSV）", key="bc_inv", types=["csv"])
with f2:
    more = st.file_uploader("其它文件（和「库存核算」用的是同一批，传过的不用再传）",
                            type=["csv", "pdf"], accept_multiple_files=True, key="bc_files")
    unknown = []
    for f in more or []:
        _k = C.identify_file(f.name, f.getvalue())
        if _k:
            C.put_file(_k, f.name, f.getvalue())
        else:
            unknown.append(f.name)

shared = C.tables_today()
rows = []
for k in R.SPECIAL_SOURCES:
    v = shared.get(k)
    rows.append({"表": C.FILE_KINDS[k]["short"], "状态": "✓ 已有" if v else "○ 还没有",
                 "文件": v["fname"] if v else "", "时间": f"{v['at']:%H:%M}" if v else "", "谁": v["who"] if v else ""})
pdf_cands = C.files_today("TikTok List") + C.files_today("独立站 Slip")

_pdf_rows = [{"表": "TikTok List / 独立站 Slip", "状态": "✓ 已有" if pdf_cands else "○ 还没有",
              "文件": "、".join(e["name"] for e in pdf_cands), "时间": f"{pdf_cands[-1]['at']:%H:%M}" if pdf_cands else ""}]
C.file_strip(rows + _pdf_rows)
chosen = []
if pdf_cands:
    st.markdown("<div class='nv-flabel'>参与扣减的 PDF</div>", unsafe_allow_html=True)
    for e in sorted(pdf_cands, key=lambda e: e["at"]):
        if st.checkbox(f"{e['kind']}　{e['name']}", value=True, key=f"bc_pdf_{e['md5']}",
                       help=f"{e['at']:%H:%M} {e['who']} 传的"):
            chosen.append(e)
    C.hint("勾选要和「库存核算」保持一致：同一批单只留一份，多批（CBT、USPS…）都勾上。", fold=False)

if inv_file is None:
    stop_page()

_scope = W.inventory_gate(shared, chosen, T, "bc")
if not C.run_button("开始核算 B 链库存", **_scope):
    stop_page()

nvr = Report("B链库存扣减")
inv_df = nv_lark.csv_to_df(inv_file.getvalue())
if inv_df is None or not B.is_bchain_table(inv_df):
    nvr.stop("这份不是 B 链库存表", "要有「产品英文名」和「SKU 编码」两列。",
             fix="Lark「B 链产品库存」→ B链当前库存 → 导出 CSV 再传。")
    with REPORT_SLOT:
        nvr.render()
    stop_page()

# 核算前只认「当前库存」这一列；盘货那几列（如 12/02（盘货库存））不看
stock_col = next((c for c in inv_df.columns if "".join(str(c).split()) == "当前库存"), None)
if stock_col is None:
    nvr.stop("B 链库存表里找不到「当前库存」这一列", "核算前库存只用这一列，盘货库存那几列不看。",
             fix="确认 Lark 表里这一列的名字是「当前库存」，重新导出再传。")
    with REPORT_SLOT:
        nvr.render()
    stop_page()

nail_keys = set()
if "库存表" in shared and "SKU编码" in shared["库存表"]["df"].columns:
    try:
        nail_keys = R.Inventory(shared["库存表"]["df"], "SKU编码").nail_keys
    except Exception:  # noqa: BLE001
        nail_keys = set()
inv = B.BChainInventory(inv_df, stock_col, nail_keys)

if unknown:
    nvr.check("这些文件认不出是哪张表，没用上", "、".join(unknown),
              fix="确认是从 Lark 对应总表直接导出的；如果表的列名改过，告诉管程序的人。")
if inv.dup_keys:
    nvr.stop("B 链库存表里同一个商品写了两行",
             "、".join(BC.BY_KEY[k]["name"] for k in dict.fromkeys(inv.dup_keys)) + "。不知道该扣哪一行。",
             fix="在 Lark 里合并成一行（几个 SKU 共用库存的写在同一格，如 NOB001/NOB002/NB001）。")
if inv.missing:
    nvr.check(f"B 链库存表里没有这 {len(inv.missing)} 个商品 → 它们今天的出入库算了但没地方记",
              "、".join(f"{BC.BY_KEY[k]['name']}（{' / '.join(BC.BY_KEY[k]['skus']) or '产品名称写「' + BC.BY_KEY[k]['name'] + '」'}）" for k in inv.missing),
              fix="在 Lark 的 B 链库存表补上这一行（SKU 编码要写对）后重跑。")
if inv.unknown_rows:
    _show = [c for c in inv.df.columns if c != "__key"]
    nvr.check(f"B 链库存表里有 {len(inv.unknown_rows)} 行认不出是哪个商品 → 这几行没算，核算后留空",
              detail=inv.df.loc[inv.unknown_rows, _show],
              fix="如果是新的 B 链商品，告诉管程序的人加进商品清单（bchain_catalog.py）。")

# ───────────────────────── 3. 特殊订单各表 ─────────────────────────
tables = {k: (f"{v['fname']}（{v['at']:%H:%M} {v['who']}）", v["df"]) for k, v in shared.items()}
results, overview, missing = B.run(tables, T, Y, inv, done=L.confirmed())
_LABEL = {"其它出库（当天·未扣减）": "其它出库（≤核算日·未扣减）", "退货入库（当天·未加库存）": "退货入库（≤核算日·待加库存）"}
for _o in overview:
    _o["来源"] = _LABEL.get(_o["来源"], _o["来源"])
if missing:
    nvr.check(f"这 {len(missing)} 张表没放进来 → 里面的 B 链商品完全没算", "、".join(missing),
              fix="从 Lark 导出补上（和「库存核算」用同一份）。")

# ───────────────────────── 4. 后台订单 ─────────────────────────
tk, slips, seen = [], [], {}
for e in chosen:
    raw = e["raw"]
    h = hashlib.md5(raw).hexdigest()
    if h in seen:
        continue
    seen[h] = e["name"]
    k = R.identify_pdf(raw)
    if k == "TikTok List":
        tk.append((e["name"], raw))
    elif k == "独立站 Slip":
        slips.append((e["name"], raw))
if tk or slips:
    try:
        bres = B.rule_backend(tk, slips, inv, parse_tk=_parse_tk, parse_slip=_parse_slip)
        results.insert(0, bres)
        overview.insert(0, B.overview_row(bres, f"{len(tk)} 份 List + {len(slips)} 份 Slip"))
    except Exception as ex:  # noqa: BLE001
        nvr.stop("后台订单 PDF 读不出来", f"{type(ex).__name__}: {ex}", fix="把这句话截图发给管程序的人。")
else:
    nvr.check("没有放后台订单 PDF → TK / 独立站订单里的 B 链商品这次没扣",
              fix="把当天的 TikTok List 和独立站 Slip 拖进来（和「库存核算」用同一批）。")

# ───────────────────────── 4a. 圣诞礼盒装 ─────────────────────────
# 买了 Christmas bundle（Xmas A–D）任意 SKU 的订单：用圣诞礼盒装 + 放 1 支美甲精华笔 → 每单扣 1 个礼盒 + 1 支精华笔
if tk:
    try:
        xres = B.rule_xmas_box(tk, parse_tk=_parse_tk)
        results.append(xres)
        overview.append(B.overview_row(xres, f"{len(tk)} 份 List"))
        if xres.picked_rows:
            nvr.done(f"圣诞礼盒装：{xres.picked_rows} 单，扣 {xres.picked_rows} 个圣诞礼盒 + {xres.picked_rows} 支美甲精华笔",
                     "买了 Christmas bundle 的订单（不管还买了什么），每单各扣 1（B4 赠品标注页同一规则标在 slip 上）。")
    except Exception as ex:  # noqa: BLE001
        nvr.stop("圣诞礼盒装订单读不出来", f"{type(ex).__name__}: {ex}", fix="把这句话截图发给管程序的人。")

# ───────────────────────── 4a2. CHRISTMAS GIFT BOX 链接的固定赠品 ─────────────────────────
# 卖家 SKU Classic Red / Winter Frost / Cozy Christmas / Ruby Snow × S/M/L：每卖 1 件扣 1 支卸甲笔 + 1 个圣诞礼盒
# （同一订单里卸甲笔自己有一行的，上面「后台订单」已经扣了，这里不重复扣）
if tk:
    try:
        gres = B.rule_giftbox_bchain(tk, parse_tk=_parse_tk)
        results.append(gres)
        overview.append(B.overview_row(gres, f"{len(tk)} 份 List"))
        if gres.moves:
            _pen = -sum(m["数量"] for m in gres.moves if m["key"] == "remover_pen")
            _box = -sum(m["数量"] for m in gres.moves if m["key"] == "xmas_box")
            nvr.done(f"CHRISTMAS GIFT BOX 链接：{gres.picked_rows} 行订单，扣 {_pen} 支卸甲笔 + {_box} 个圣诞礼盒",
                     "这个链接每卖 1 件扣 1 支卸甲笔 + 1 个圣诞礼盒（订单里卸甲笔自己有一行的不重复扣）；4 副指甲在 Bundle 库存扣减页扣。")
    except Exception as ex:  # noqa: BLE001
        nvr.stop("CHRISTMAS GIFT BOX 订单读不出来", f"{type(ex).__name__}: {ex}", fix="把这句话截图发给管程序的人。")

if any(m["key"] == "xmas_box" for r in results for m in r.moves) and "xmas_box" not in inv.row_of:
    nvr.check("B 链库存表里没有「圣诞礼盒」这一行 → 礼盒今天的扣减没地方记（美甲精华笔照扣）",
              "程序按 SKU 编码 NGB001 认这一行（SKU 编码空着时按产品名称「圣诞礼盒」认）。",
              fix="在 Lark 的 B 链库存表加一行：产品名称写「圣诞礼盒」、SKU 编码写 NGB001，当前库存填数字，重新导出再跑。", level="bad")

# ───────────────────────── 4b. 满额送笔（B4 页判定的）─────────────────────────
# 免费送的卸甲笔不在订单里、也没人登记，所以这里按 B4 页存的记录扣：一个包裹 1 支
import gift_rules as _G
_pen_recs = C.files_today(_G.PEN_KIND)
if T == la_today and _pen_recs:
    _pens = _G.pens_from_records([e["raw"] for e in _pen_recs])
    if _pens:
        _pr = R.SourceResult("满额送笔（B4 页判定）")
        for _oid, _row in _pens.items():
            _pr.moves.append({"来源": _pr.name, "表第几行": "B4 页", "订单/记录": _oid, "款式": "卸甲笔", "商品": "卸甲笔",
                              "key": "remover_pen", "数量": -1, "说明": f"满额送笔（物流单号 {_row.get('物流单号', '')}）"})
        _pr.picked_rows = len(_pens)
        results.append(_pr)
        overview.append(B.overview_row(_pr, f"{len(_pen_recs)} 份 B4 记录"))
        nvr.done(f"满额送笔：扣 {len(_pens)} 支卸甲笔", "来自 B4 赠品标注页今天判定要送的（一个包裹 1 支，同一单重跑不会重复扣）。")
    else:
        nvr.info("满额送笔：B4 页今天判定要送的是 0 支", "没有要扣的。")
elif T != la_today and _pen_recs:
    nvr.check("核算日不是今天 → 满额送笔的卸甲笔这次没扣", "送笔记录只按今天的 B4 判定存。", fix="今天的日期核算时才会扣笔。")
elif _G.Campaign().start <= la_today <= _G.Campaign().end:
    nvr.check("今天没有满额送笔记录 → 送出去的卸甲笔这次没扣",
              "满额送笔活动期间，要先在「B4 赠品标注」页传订单表跑一遍，这里才知道今天送了几支。",
              fix="如果今天确实没有送笔的订单，可以不管；否则回 B4 页补跑。")

# ───────────────────────── 5. 汇总 ─────────────────────────
moves = pd.DataFrame([m for r in results for m in r.moves])
out = B.settle(inv, moves)
known = out[out["__key"].ne("")]

bad_stock = known[known["核算前"].isna()]
if len(bad_stock):
    nvr.check(f"{len(bad_stock)} 个商品「{stock_col}」不是数字 → 核算后算不出来（空着）",
              "、".join(BC.BY_KEY[k]["name"] for k in bad_stock["__key"]), fix="去 Lark 补上数字后重跑。")
neg = known[known["核算后"] < 0]
if len(neg):
    nvr.check(f"{len(neg)} 个商品算完是负数", "说明库存表本来就不准，或者有记录被重复算了。",
              detail=pd.DataFrame({"商品": [BC.BY_KEY[k]["name"] for k in neg["__key"]], "核算前": neg["核算前"].values,
                                   "加回": neg["加回"].values, "扣减": neg["扣减"].values, "核算后": neg["核算后"].values}),
              fix="去仓库盘点这几个商品，核对后再粘回。")

for r in results:
    if not r.problems:
        continue
    p = pd.DataFrame(r.problems)
    for q, g in p.groupby("问题", sort=False):
        cols = [c for c in ["表第几行", "订单/记录", "日期", "款式", "Seller SKU", "商品", "数量"] if c in g.columns]
        nvr.check(f"{_LABEL.get(r.name, r.name)}：{q}", detail=g[cols])

_new_fps = [m["_fp"] for r in results for m in r.marks if m.get("_fp") and "只差标记" not in m["要改成"]]
marks = pd.DataFrame([{k: v for k, v in m.items() if k != "_fp"} for r in results for m in r.marks])
if len(marks):
    nvr.check(f"算完后请去 Lark 把这 {len(marks)} 条 B 链记录标成已处理（程序只读，不会自动改）",
              "不标的话，下次核算会被当成还没处理、再算一次。",
              detail=marks, fix="粘回 B 链库存之后，按清单逐条去对应的 Lark 表里改状态。")

infos = pd.DataFrame([i for r in results for i in r.infos])
if len(infos):
    infos["来源"] = infos["来源"].replace(_LABEL)
    nvr.info(f"{len(infos)} 条 B 链记录按规则正常跳过（已处理过的 / Auction·Freebie 走其它出库…）",
             detail=infos[[c for c in ["来源", "表第几行", "订单/记录", "款式", "说明"] if c in infos.columns]])

lost = moves[~moves["key"].isin(inv.row_of)] if len(moves) else moves
n_add, n_sub = int(known["加回"].sum()), int(known["扣减"].sum())
n_touch = int(((known["加回"] > 0) | (known["扣减"] > 0)).sum())
nvr.done(f"核算完成：{T:%m/%d}　加回 {n_add}　扣减 {n_sub}　涉及 {n_touch} 个 B 链商品",
         "· 核算后 = 核算前 + 加回 − 扣减（工具包按「个」算，后台订单 1 件 = 10 个）")

# 结果接力：交给 ② TK 后台库存上传（只在算的是今天、且没有「不能直接用」的问题时）
relay_ok = T == la_today and not nvr.blocked
if relay_ok:
    _o = inv_df.copy()
    _cur = next((c for c in _o.columns if "".join(str(c).split()) == "当前库存"), stock_col)
    _o[_cur] = ["" if pd.isna(v) else str(int(v)) for v in out["核算后"]]
    _o.loc[out["__key"].eq("").values, _cur] = inv_df.loc[out["__key"].eq("").values, _cur]
    C.put_file("B链核算后库存", f"B链核算后库存_{T:%m%d}.csv", _o.to_csv(index=False).encode("utf-8-sig"),
               source="B 链页算好的")

# 粘回 Lark 的那一列：按库存表原顺序；表尾的空行不带
_vals = ["" if (k == "" or pd.isna(v)) else str(int(v)) for k, v in zip(out["__key"], out["核算后"])]
_last = max((i for i, k in enumerate(out["__key"]) if k), default=-1)
col_text = "\n".join(_vals[:_last + 1])

view = pd.DataFrame({
    "商品": [BC.BY_KEY[k]["name"] for k in known["__key"]],
    "SKU": [" / ".join(BC.BY_KEY[k]["skus"][:3]) or "（无 SKU）" for k in known["__key"]],
    "核算前": known["核算前"].values, "加回": known["加回"].values, "扣减": known["扣减"].values,
    "核算后": known["核算后"].values,
    "TikTok 可售": [None if pd.isna(v) or BC.BY_KEY[k].get("internal") else max(int(v), 0) // BC.BY_KEY[k]["per_order"]
                  for k, v in zip(known["__key"], known["核算后"])],
})

O.ledger("B",T,moves)
xls = BytesIO()
with pd.ExcelWriter(xls, engine="openpyxl") as w:
    view.to_excel(w, index=False, sheet_name="B链核算后库存")
    if len(moves):
        moves.drop(columns=["key"]).assign(核算日=T.strftime("%Y/%m/%d")).to_excel(w, index=False, sheet_name="加减明细")
    if len(marks):
        marks.to_excel(w, index=False, sheet_name="请去Lark标记已处理")
    ck = nvr.checklist_df()
    if len(ck):
        ck.to_excel(w, index=False, sheet_name="需要核对")
    pd.DataFrame(overview).astype(str).to_excel(w, index=False, sheet_name="各来源取数")

# 只有这次核算没有「不能直接用」的问题，才允许之后点「确认已核算」；有问题的这次什么都不记
_pend = None if nvr.blocked or not _new_fps else {"fps": _new_fps, "T": T.isoformat()}
if _pend:
    st.session_state["B_pending"] = _pend
else:
    st.session_state.pop("B_pending", None)

with REPORT_SLOT:
    if not nvr.blocked:
        nvr.verdict = "算好了，可以粘回 Lark 的 B 链库存表"
        with nvr.card():
            C.kpis([(f"{n_sub:,}", "扣减（个 / 支 / 件）"),
                    (f"{n_add:,}", "加回"),
                    (f"{n_touch} / {len(known)}", "个商品有变化"),
                    (f"{len(neg)}", "个商品算完是负数", "bad" if len(neg) else "ok"),
                    (f"{len(marks)}", "条要去 Lark 标已处理", "warn" if len(marks) else "ok")])
            C.action_card(f"把核算后库存粘回 Lark 的 B 链库存表（{_last + 1} 行）",
                          "复制下面这一列，粘到「当前库存」列第一行，<b>顺序和 B 链库存表一致</b>。"
                          + ("<br>已经自动交给「TikTok 库存同步」，那一页会用它更新 B 链商品的 TikTok 库存。" if relay_ok else
                             ("<br>核算日不是今天，这次结果<b>不会</b>自动交给 TikTok 库存同步。" if T != la_today else "")))
            LUI.panel("B", _pend, "card", "B 链退货入库 / 其它出库")
            b1, b2, b3 = st.columns([1.2, 1.2, 1], vertical_alignment="center")
            with b1:
                C.copy_button(col_text, f"复制核算后库存（{_last + 1} 行）", key="bc", primary=True)
            W.download(b2, "下载核算记录 Excel", xls.getvalue(), width="stretch", on_click="ignore",
                               file_name=f"B链库存核算_{T:%m%d}.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            _p = st.session_state.get("nv_pages", {})
            if relay_ok and "② TK 后台库存上传" in _p:
                b3.page_link(_p["② TK 后台库存上传"], label="去 TikTok 库存同步", icon=":material/arrow_forward:")
            st.dataframe(view, hide_index=True, width="stretch", height=36 * (len(view) + 1) + 4)
            with st.expander("复制不了时，从这里手动复制这一列"):
                st.code(col_text, language="text")
            st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
        # 12-14 每日扣减来源明细（只整理上面已经算好的明细，不改任何结果）
        try:
            import deduct_detail as _DD
            _dd_rows, _dd_prob = _DD.b_chain_rows(T, out, inv.sku_col, inv.name_col, moves.to_dict("records"), BC.BY_KEY)
            _DD.render(T, "B", _dd_rows, _dd_prob, key="bc")
        except Exception as _ex:  # noqa: BLE001
            st.warning(f"扣减来源明细没生成出来（库存结果不受影响）：{type(_ex).__name__}: {_ex}")
    nvr.render()

# ───────────────────────── 6. 明细 ─────────────────────────
if len(lost):
    st.warning("下面这些出入库对应的商品在 B 链库存表里没有这一行，没有记进任何一行：")
    st.dataframe(lost.drop(columns=["key"]), hide_index=True, width="stretch")

st.subheader("各来源取数一览")
st.dataframe(pd.DataFrame(overview).astype(str), hide_index=True, width="stretch")

if len(moves):
    st.subheader(f"每一条是怎么算的（{len(moves)} 条）")
    _mc = [c for c in ["来源", "表第几行", "订单/记录", "款式", "Seller SKU", "商品", "数量", "说明"] if c in moves.columns]
    st.dataframe(moves[_mc], hide_index=True, width="stretch", height=min(420, 36 * (len(moves) + 1) + 4))
else:
    st.caption("今天这些文件里没有找到任何 B 链商品的出入库。")
