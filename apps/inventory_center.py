# NailVesta 库存扣减中心（中台工作台 ·「库存扣减」Tab）
#
# 一个页面完成每日库存核算：后台订单（TK List + 独立站 Slip）+ 特殊订单（B4 / 水单 / 深达 / 换货 /
# 其它出库 / 未发出包裹 / 退货入库）。规则以《NailVesta 库存核算规则》为准：
#   · 各张 Lark 总表直接导出（不用 filter），程序按规则自动挑出当天该算的记录
#   · 达人换货：前一天；原款+原款尺码加回，「发货款式【旧】」里每款按发货尺码扣
#   · 其它出库：日期 ≤ 核算日 + 扣减更新状态=未扣减（更早日期漏扣的会补上；晚于核算日不算）
#   · B4：履约时间=当天 + 已打包 + 有赠品
#   · 普通水单：当天（排除水单类型=深达（兼容旧名客诉类型））；深达水单：前一天
#   · 未发出包裹：处理状态=已发货 且 加库存状态=待减库存；只算有原款式+换货款式的（无原款式=Auction/Freebie/B4 追款，排除）
#   · 退货入库：处理日期 ≤ 核算日 + 是否加库存=待加库存（更早日期漏加的会补上；晚于核算日不算）
#   · 这两张表防重复：Lark 状态栏 + 页面上「确认已核算」记下的指纹（见 inv_ledger.py）
# 第一阶段只读 Lark：算完给出「请去 Lark 标记已处理」清单，人工勾。
# 以后接 Lark 用户身份后，「上传总表」换成自动读取，页面其余不变。
import hashlib
import re
from datetime import datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from nv_core import stop_page
import workflow as W
import operations as O

import inv_ledger as L
import inv_rules as R
import nv_core as C
from nv_report import Report

REPORT_SLOT = st.container()

def _confirm_cb(fps, day):
    batch, ok, err = L.confirm(fps, day, C.now_la(), C.current_user() or "")
    st.session_state["ic_confirm_msg"] = (len(fps), ok, err)


def _undo_cb(batch):
    ok, err = L.undo(batch, C.now_la(), C.current_user() or "")
    st.session_state["ic_confirm_msg"] = (-1, ok, err)


def _confirm_ui(pend, where):
    """退货入库 / 其它出库：把粘回库存之后的这批记录记成「已核算」。只有点这个按钮才记；上传、预览、重新算都不记。
    pend = {"fps": [...], "T": 核算日}，只在这次核算没有「不能直接用」的问题时才有。
    （点按钮会让页面重跑一遍，而「开始核算库存」只管点的那一次，所以核算结果会收起来，这里显示结果和撤销。）"""
    msg = st.session_state.pop("ic_confirm_msg", None)
    if msg:
        n, ok, err = msg
        if n < 0:
            st.info("已撤销那一批「已核算」记录，它们会重新参与核算。" + ("" if ok else f"（云端存档没写上：{err}）"))
        elif ok:
            st.success(f"已记下这 {n} 条退货入库 / 其它出库为「已核算」，以后不会再算。别忘了去 Lark 把状态也标上（清单在下载的 Excel 里）。")
        else:
            st.warning(f"已记在本机（{n} 条），但没存进 Lark 数据存档：{err}。重启服务器后这条记录会丢，"
                       "所以请务必去 Lark 把状态标成「已加库存 / 已扣减」。")
    fps = (pend or {}).get("fps") or []
    if fps:
        already = set(fps) <= L.confirmed()
        st.markdown("<div class='nv-flabel'>退货入库 / 其它出库：确认已核算</div>", unsafe_allow_html=True)
        C.hint(f"核算日 <b>{(pend or {}).get('T', '')}</b>。把核算后库存<b>粘回 Lark 库存表之后</b>再点。点了之后，这 {len(fps)} 条以后不会再被算"
               "（防止 Lark 状态标晚了、忘了而重复加减）；上传文件、看结果、重新算都不会记。点错了可以在下面撤销。")
        st.button(f"确认这 {len(fps)} 条已核算" if not already else f"这 {len(fps)} 条已确认过",
                  key=f"ic_confirm_{where}", disabled=already, on_click=_confirm_cb, args=(fps, (pend or {}).get("T")))
    bs = L.batches()
    if bs:
        with st.expander(f"已确认过的批次（{len(bs)} 批，点错了可以撤销）"):
            for b in bs[:10]:
                x, y = st.columns([4, 1], vertical_alignment="center")
                x.write(f"{b['ts'][5:16].replace('T', ' ')} · {b['who']} · 核算日 {b['T']} · {b['n']} 条")
                y.button("撤销", key=f"ic_undo_{where}_{b['batch']}", on_click=_undo_cb, args=(b["batch"],))


# 刚点过确认 / 撤销（页面重跑了，核算结果已收起）：在最上面显示结果和撤销；刚核算完的那一次，同样的东西放在结果卡里
if not st.session_state.get("nv_run_开始核算库存"):
    _confirm_ui(st.session_state.get("ic_pending"), "top")

# ───────────────────────── 1. 核算日 ─────────────────────────
la_today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
c1, c2 = st.columns([1, 2.4], vertical_alignment="bottom")
with c1:
    T = st.date_input("核算日（洛杉矶时间）", value=la_today)
Y = T - timedelta(days=1)
with c2:
    st.markdown(f"<div class='nv-dayline'>当天 <b>{T:%m/%d}</b>　·　前一天 <b>{Y:%m/%d}</b>（达人换货、深达水单按前一天）</div>",
                unsafe_allow_html=True)

# ───────────────────────── 2. 文件 ─────────────────────────
if C.lark_token():
    lc1, lc2 = st.columns([1, 3], vertical_alignment="center")
    if lc1.button("从 Lark 读取全部表", type="primary"):
        with st.spinner("正在从 Lark 读表…"):
            _errs = C.fetch_all_from_lark()
        for _k, _m in _errs.items():
            st.error(f"{_k}：{_m}")
    lc2.caption("用你自己的 Lark 身份直接读此刻的总表，不用导出。PDF 还是要传。")

new_files = st.file_uploader("今天的文件（Lark 导出的表、TikTok List、独立站 Slip，可一次多选）",
                             type=["csv", "pdf"], accept_multiple_files=True, key="ic_files")
unknown = []
for f in new_files or []:
    _k = C.identify_file(f.name, f.getvalue())
    if _k:
        C.put_file(_k, f.name, f.getvalue())
    else:
        unknown.append(f.name)
C.hint("各张 Lark 总表直接导出、不用 filter，程序按《库存核算规则》自动挑：当天 = B4 · 普通水单；前一天 = 达人换货 · 深达水单；<b>其它出库 · 退货入库 = 核算日及以前、还没标「已扣减 / 已加库存」的记录</b>（更早日期漏掉的会补上，晚于核算日的不算）。"
       "传过的文件会存进今日文件，B4 标注、水单、拣货单也能直接用；同一张表传了好几次，用最新的那份。", fold=True)

shared = C.tables_today()
NEED = ["库存表"] + R.SPECIAL_SOURCES
rows = []
for k in NEED:
    v = shared.get(k)
    rows.append({"表": C.FILE_KINDS[k]["short"], "状态": "✓ 已有" if v else "○ 还没有",
                 "文件": v["fname"] if v else "", "时间": f"{v['at']:%H:%M}" if v else "", "谁": v["who"] if v else ""})
pdf_cands = C.files_today("TikTok List") + C.files_today("独立站 Slip")
tk_slips_today = C.files_today("TikTok Slip")

_pdf_rows = [{"表": "TikTok List / 独立站 Slip", "状态": "✓ 已有" if pdf_cands else "○ 还没有",
              "文件": "、".join(e["name"] for e in pdf_cands), "时间": f"{pdf_cands[-1]['at']:%H:%M}" if pdf_cands else ""}]
C.file_strip(rows + _pdf_rows)
if "B4G1" in shared:
    C.hint(f"B4 表是 <b>{shared['B4G1']['at']:%H:%M}</b> 那份。之后又打包了的话，回 Lark 重新导出再拖进来（要有「已打包」状态才算）。", fold=False)
chosen = []
if pdf_cands:
    st.markdown("<div class='nv-flabel'>参与扣减的 PDF</div>", unsafe_allow_html=True)
    for e in sorted(pdf_cands, key=lambda e: e["at"]):
        if st.checkbox(f"{e['kind']}　{e['name']}", value=True, key=f"ic_pdf_{e['md5']}",
                       help=f"{e['at']:%H:%M} {e['who']} 传的"):
            chosen.append(e)
    C.hint("勾上的 PDF 都会扣库存。同一批单只留一份，多批（CBT、USPS…）都勾上。", fold=False)
if tk_slips_today:
    C.hint(f"TikTok Packing Slip（{len(tk_slips_today)} 份）不参与扣减：TK 订单只按 List 算，两份都算会扣两次。")

if "库存表" not in shared:
    stop_page()

nvr = Report("库存扣减中心")
if unknown:
    nvr.check("这些文件认不出是哪张表，没用上", "、".join(unknown),
              fix="确认是从 Lark 对应总表直接导出的；如果表的列名改过，告诉管程序的人。")
tables = {k: (f"{v['fname']}（{v['at']:%H:%M} {v['who']}）", v["df"]) for k, v in shared.items()}
pdf_files = [C.HubFile(e) for e in chosen]
seen = {}

inv_name, inv_df = tables["库存表"]
num_cols = [c for c in inv_df.columns if c == "当前库存" or re.match(r"^\s*\d{1,2}/\d{1,2}\s*$", c)]
stock_col = st.selectbox("核算前库存用哪一列", num_cols, index=len(num_cols) - 1,
                         help="一般是最后一个日期列或「当前库存」。核算后库存 = 这一列 + 加回 − 扣减。")
_scope = W.inventory_gate(shared, chosen, T, "ic")
if not C.run_button("开始核算库存", 库存列=stock_col, **_scope):
    stop_page()

dup = inv_df["SKU编码"].str.strip().str.upper()
dup = dup[dup.ne("") & dup.duplicated(keep=False)]
if len(dup):
    nvr.stop("库存表里有重复的 SKU编码", "同一个 SKU 两行，不知道扣哪行。", fix="先在 Lark 库存表删掉重复行。",
             detail=pd.DataFrame({"SKU编码": sorted(set(dup))}))
inv = R.Inventory(inv_df, stock_col)

# ───────────────────────── 3. 特殊订单 ─────────────────────────
# 其它出库 / 退货入库：已在页面上「确认已核算」过、但 Lark 还没标状态的记录不再算（见 inv_ledger.py）。
results, overview, missing = R.run_special(tables, T, Y, inv, done=L.confirmed())
_LABEL = {"其它出库（当天·未扣减）": "其它出库（≤核算日·未扣减）", "退货入库（当天·未加库存）": "退货入库（≤核算日·待加库存）"}
for _o in overview:
    _o["来源"] = _LABEL.get(_o["来源"], _o["来源"])
if missing:
    nvr.check(f"这 {len(missing)} 张表没放进来 → 这部分完全没算", "、".join(missing),
              fix="从 Lark 导出补上；如果今天确实没有这类记录，也建议照样导出放进来，程序会显示「0 条」。")

# ───────────────────────── 4. 后台订单 ─────────────────────────
tk, slips, bad_pdf, tk_slip = [], [], [], []
for f in pdf_files or []:
    h = hashlib.md5(f.getvalue()).hexdigest()
    if h in seen:
        nvr.stop(f"同一份 PDF 放了两次：{f.name}", f"和「{seen[h]}」一模一样，会扣两次。", fix="删掉一份。")
        continue
    seen[h] = f.name
    k = R.identify_pdf(f.getvalue())
    if k == "TikTok Slip":
        tk_slip.append(f.name)
        continue
    (tk if k == "TikTok List" else slips if k == "独立站 Slip" else bad_pdf).append((f.name, f.getvalue()))
if tk_slip:
    nvr.check("这些是 TikTok 的 Packing Slip，没算", "、".join(tk_slip) + "。按规则 TK 订单只按 List 算（slip 和 List 是同一批单，两份都算会扣两次）。",
              fix="确认同一批单的 TikTok List 已经放进来了。")
if bad_pdf:
    nvr.check("这些 PDF 认不出是 TikTok List 还是独立站 Slip，没算", "、".join(n for n, _ in bad_pdf))
recon = []
if tk or slips:
    bres, recon, fatal = R.rule_backend(tk, slips, inv)
    results.insert(0, bres)
    overview.insert(0, {"来源": bres.name, "文件": f"{len(tk)} 份 List + {len(slips)} 份 Slip", "取到几条": bres.picked_rows,
                        "加回": 0, "扣减": -sum(m["数量"] for m in bres.moves), "要核对": len(bres.problems)})
    for msg in fatal:
        nvr.stop(msg, "这份 PDF 的扣减数不可信。", fix="把 PDF 发给管程序的人；今天先不要粘回结果。")
else:
    nvr.check("没有放后台订单 PDF → TK / 独立站订单这次没扣", fix="把当天的 TikTok List 和独立站 Slip 拖进上面的拖放框，并在右边勾上。")

# ───────────────────────── 5. 汇总 ─────────────────────────
moves = pd.DataFrame([m for r in results for m in r.moves])
inv_out = inv.df.copy()
inv_out["核算前"] = pd.to_numeric(inv_out[stock_col].str.replace(",", "").str.strip(), errors="coerce")
bad_stock = inv_out[inv_out["核算前"].isna() & inv_out["SKU编码"].ne("")]
net = moves.groupby("SKU")["数量"].sum() if len(moves) else pd.Series(dtype=int)
add = moves[moves["数量"] > 0].groupby("SKU")["数量"].sum() if len(moves) else pd.Series(dtype=int)
sub = -moves[moves["数量"] < 0].groupby("SKU")["数量"].sum() if len(moves) else pd.Series(dtype=int)
inv_out["加回"] = inv_out["SKU编码"].map(add).fillna(0).astype(int)
inv_out["扣减"] = inv_out["SKU编码"].map(sub).fillna(0).astype(int)
inv_out["核算后"] = inv_out["核算前"] + inv_out["加回"] - inv_out["扣减"]

if len(bad_stock):
    touched = bad_stock[bad_stock["SKU编码"].isin(net.index)]
    nvr.stop(f"库存表里 {len(bad_stock)} 行「{stock_col}」不是数字",
              f"其中 {len(touched)} 行今天有加减，核算后也算不出来（空着）。",
              detail=bad_stock[["__name", "SKU编码", stock_col]].rename(columns={"__name": "款名"}),
              fix="去 Lark 库存表补上数字后重跑。")
neg = inv_out[inv_out["核算后"] < 0]
if len(neg):
    nvr.check(f"{len(neg)} 个 SKU 算完是负数", "说明库存表本来就不准，或者有记录被重复算了。",
              detail=neg[["__name", "SKU编码", "核算前", "加回", "扣减", "核算后"]].rename(columns={"__name": "款名"}),
              fix="去仓库盘点这几款实物，核对后再粘回。")

# 各来源的核对项：按「问题」分组成一条一条
for r in results:
    if not r.problems:
        continue
    p = pd.DataFrame(r.problems)
    for q, g in p.groupby("问题", sort=False):
        cols = [c for c in ["表第几行", "订单/记录", "日期", "款式", "尺码", "数量", "SKU"] if c in g.columns]
        nvr.check(f"{_LABEL.get(r.name, r.name)}：{q}", detail=g[cols])

_new_fps = [m["_fp"] for r in results for m in r.marks if m.get("_fp") and "只差标记" not in m["要改成"]]
marks = pd.DataFrame([{k: v for k, v in m.items() if k != "_fp"} for r in results for m in r.marks])
if len(marks):
    nvr.check(f"算完后请去 Lark 把这 {len(marks)} 条记录标成已处理（程序目前只读，不会自动改）",
              "不标的话，下次核算会被当成还没处理、再算一次。",
              detail=marks, fix="粘回库存之后，按清单逐条去对应的 Lark 表里改状态。")

infos = pd.DataFrame([i for r in results for i in r.infos])
if len(infos):
    infos["来源"] = infos["来源"].replace(_LABEL)
    nvr.info(f"{len(infos)} 条按规则正常跳过（已处理过的 / 配件 / 空行 / 深达归深达表…）",
             detail=infos[[c for c in ["来源", "表第几行", "订单/记录", "款式", "说明"] if c in infos.columns]])

_late = moves[moves["说明"].astype(str).str.contains("补算")] if len(moves) and "说明" in moves else moves.iloc[0:0]
if len(_late):
    nvr.done(f"补算了 {len(_late)} 条更早日期的退货入库 / 其它出库记录（Lark 里还是「待加库存 / 未扣减」）",
             "这是新规则：核算日及以前还没标已处理的都会算。请确认这些确实还没加减过库存；已经处理过的，去 Lark 把状态改成已处理，不要用本次结果。",
             detail=_late[[c for c in ["来源", "表第几行", "款式", "尺码", "SKU", "数量", "说明"] if c in _late.columns]]
             .assign(来源=lambda x: x["来源"].replace(_LABEL)))

no_sku = moves[~moves["SKU"].isin(inv.skus)] if len(moves) else moves
if len(no_sku):
    nvr.check("这些 SKU 库存表里没有这一行 → 没加减", detail=no_sku, fix="库存表补上这个 SKU 后重跑。")

# 12-10 Bundle：List 里有 Bundle 订单时，一键复制的那一列用「① 的结果 + Bundle 扣减」（① 自己的计算一点没动，见下面 _col_text）
_bm, _bo, _bu = [], [], []
try:
    import bundle_rules as _BR
    _bm, _bo, _bu = _BR.moves_from_lists([e for e in chosen if e["kind"] == "TikTok List"])
except Exception as exc:
    nvr.stop('Bundle 解析失败，已停止传递库存',type(exc).__name__)
    _BR = None
_n_tkl = sum(1 for e in chosen if e["kind"] == "TikTok List")
# 12-11：这两条只是告知（Bundle 已经自动并进去了 / 今天没有 Bundle），以前用红色「一定要改」/ 黄色「先确认」，
#   几乎天天亮、还算进首页的「要核对」数，把真正的问题淹掉了。改成「不用管」里的普通信息；认不出的 Bundle 照旧红色。
if _bo:
    nvr.done(f"Bundle：{sum(o['件数'] for o in _bo)} 个，已含在一键复制的这一列里",
             "4 款指甲 + 固定赠品各扣 1，TikTok / Shopify 库存同步用的也是这一份。明细去「Bundle 库存扣减」页看；随机赠品不扣，登记「其它出库」。")
elif not _bu:
    nvr.info("今天的 TikTok List 里没有 Bundle 订单", f"这次用了 {_n_tkl} 份 TikTok List，里面没有 Bundle 链接的卖家 SKU（Xmas / Cute / Classic / CHRISTMAS GIFT BOX）。"
             "如果今天其实有 Bundle 订单，确认 TikTok List 都放进来、勾上了。")
if _bu:
    nvr.stop(f"{len(_bu)} 行看起来是 Bundle，但认不出卖家 SKU → Bundle 没扣", "请去「Bundle 库存扣减」页看明细。",
              detail=pd.DataFrame(_bu), fix="确认 TikTok 上的卖家 SKU 写法，或告诉管程序的人。")

n_add, n_sub = int(inv_out["加回"].sum()), int(inv_out["扣减"].sum())
nvr.done(f"核算完成：{T:%m/%d}　加回 {n_add} 件　扣减 {n_sub} 件　涉及 {int((net != 0).sum())} 个 SKU",
         "· 核算后库存 = 核算前 + 加回 − 扣减")

# 给首页对账：每份 PDF 这次扣了几件
_byname = {r["文件"]: r for r in recon}
for _f in pdf_files:
    _r = _byname.get(_f.name, {})
    C.put_metric("库存扣减中心", _f.file_id, {"文件": _f.name, "件数": _r.get("PDF 标注件数", _r.get("程序读到"))})

# 结果接力：核算后库存交给 ② ③（只在算的是今天、且没有「不能直接用」的问题时）
relay_ok = T == la_today and not nvr.blocked and len(inv_out) == len(inv_df)
if relay_ok:
    _out = inv_df.copy()
    _out["当前库存"] = ["" if pd.isna(v) else str(int(v)) for v in inv_out["核算后"]]
    _base = C.put_file("核算后库存", f"①核算后库存_{T:%m%d}.csv", _out.to_csv(index=False).encode("utf-8-sig"),
                       source="库存核算算好的")

_col_text = "\n".join("" if pd.isna(v) else str(int(v)) for v in inv_out["核算后"])
_n_bundle = sum(o["件数"] for o in _bo)
if _bm and _BR is not None:                  # 有 Bundle：一键复制 = ① 的结果再扣 Bundle（和 ② ③ 用的是同一份）
    try:
        _o2 = inv_df.copy()
        _o2["当前库存"] = ["" if pd.isna(v) else str(int(v)) for v in inv_out["核算后"]]
        _with, _ = _BR.apply_to_inventory(_o2, _bm)
        if _with is not None:
            _col_text = "\n".join(_with["当前库存"].astype(str))
            if relay_ok:
                _BR.relay(C, _base, _bm)
        else:
            _n_bundle = 0
            nvr.check("有 Bundle 订单，但库存表里有重复的 SKU → 复制的这一列不含 Bundle", level="bad")
    except Exception as _ex:  # noqa: BLE001
        _n_bundle = 0
        nvr.check("有 Bundle 订单，但 Bundle 扣减出错 → 复制的这一列不含 Bundle", f"{type(_ex).__name__}: {_ex}", level="bad")
_detail = pd.concat([moves,pd.DataFrame([{"SKU":m["库存SKU"],"数量":-m["数量"],"来源":"Bundle","订单/记录":m["订单号"],"表第几行":m["来源"]} for m in _bm])],ignore_index=True)
O.ledger("A",T,_detail)
_n_neg = int((inv_out["核算后"] < 0).sum())
_n_chg = int((net != 0).sum())

# 只有这次核算没有「不能直接用」的问题，才允许之后点「确认已核算」；有问题的这次什么都不记
_pend = None if nvr.blocked or not _new_fps else {"fps": _new_fps, "T": T.isoformat()}
if _pend:
    st.session_state["ic_pending"] = _pend
else:
    st.session_state.pop("ic_pending", None)

with REPORT_SLOT:
    if not nvr.blocked:
        nvr.verdict = "算好了，可以粘回 Lark 库存表"
        with nvr.card():
            C.kpis([(f"{n_sub:,}", "件扣减"),
                    (f"{n_add:,}", "件加回"),
                    (f"{_n_chg:,}", "个 SKU 有变化"),
                    (f"{_n_neg}", "个 SKU 算完是负数", "bad" if _n_neg else "ok"),
                    (f"{len(marks)}", "条要去 Lark 标已处理", "warn" if len(marks) else "ok")])
            C.action_card(f"把核算后库存粘回 Lark（{len(inv_out)} 行）",
                          "复制下面这一列，粘到 Lark 库存表的「当前库存」列第一行，<b>顺序和库存表一致</b>。"
                          + (f"<br>今天有 <b>{_n_bundle} 个 Bundle</b>，这一列已经<b>含 Bundle 的扣减</b>（明细在「Bundle 库存扣减」页）。" if _n_bundle else "")
                          + ("<br>已经自动交给「TikTok 库存同步」和「Shopify 库存同步」，那两页直接用，不用再导出库存表。"
                             if relay_ok else
                             ("<br>核算日不是今天，这次结果<b>不会</b>自动交给 TikTok / Shopify 库存同步。" if T != la_today else "")))
            _confirm_ui(_pend, "card")
            b1, b2, b3 = st.columns([1.2, 1.2, 1], vertical_alignment="center")
            with b1:
                C.copy_button(_col_text, f"复制核算后库存（{len(inv_out)} 行）", key="inv", primary=True)
            _xlsx_slot = b2.empty()
            _p = st.session_state.get("nv_pages", {})
            if relay_ok and "② TK 后台库存上传" in _p:
                b3.page_link(_p["② TK 后台库存上传"], label="去 TikTok 库存同步", icon=":material/arrow_forward:")
            with st.expander(f"查看这一列（{len(inv_out)} 行，复制不了时用右上角图标手动复制）"):
                st.code(_col_text, language="text", height=280)
            st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
        # 12-14 每日扣减来源明细（只整理上面已经算好的明细，不改任何结果）
        try:
            import deduct_detail as _DD
            _bmv = _bm if _n_bundle else []
            _exp = dict(zip(inv_out["SKU编码"], inv_out["扣减"].astype(int)))
            for _m in _bmv:
                _s = str(_m.get("库存SKU", "")).strip().upper()
                if _s in _exp:
                    _exp[_s] += int(_m.get("数量", 0))
            _dd_rows, _dd_prob = _DD.a_chain_rows(T, inv.df, moves.to_dict("records"), _exp,
                                                  [_m for _m in _bmv if str(_m.get("库存SKU", "")).strip().upper() in _exp])
            _DD.render(T, "A", _dd_rows, _dd_prob, key="inv")
        except Exception as _ex:  # noqa: BLE001
            st.warning(f"扣减来源明细没生成出来（库存结果不受影响）：{type(_ex).__name__}: {_ex}")
    nvr.render()

# ───────────────────────── 6. 页面 ─────────────────────────
st.subheader("各来源取数一览")
st.dataframe(pd.DataFrame(overview), hide_index=True, width="stretch")
if recon or tk_slip or bad_pdf:
    st.subheader("后台订单 PDF：份数和件数")
    _rc = pd.DataFrame(recon) if recon else pd.DataFrame(columns=["文件", "类型", "PDF 标注件数", "程序读到", "对账"])
    _parts = []
    for _t in ("TikTok List", "独立站 Slip"):
        _g = _rc[_rc["类型"] == _t]
        _parts.append(f"<b>{_t}</b> {len(_g)} 份 · 共 {int(pd.to_numeric(_g['程序读到'], errors='coerce').fillna(0).sum())} 件")
    if tk_slip:
        _parts.append(f"TikTok Packing Slip {len(tk_slip)} 份（不扣）")
    if bad_pdf:
        _parts.append(f"认不出的 PDF {len(bad_pdf)} 份（没扣）")
    C.hint("这次扣库存用了：" + "　｜　".join(_parts) + "。<b>和今天实际导出的份数对一下</b>，少了或多了就回去检查勾选。", fold=False)
    if len(_rc):
        st.dataframe(_rc, hide_index=True, width="stretch")

st.subheader("库存变化明细")
view = inv_out[["__name", "SKU编码", "核算前", "加回", "扣减", "核算后"]].rename(columns={"__name": "款名"})
@st.fragment
def show_changes():
    only = st.checkbox("只看今天有变化的", value=True)
    st.dataframe(view[(view["加回"] > 0) | (view["扣减"] > 0)] if only else view, hide_index=True, width="stretch", height=360)

show_changes()

if len(moves):
    with st.expander(f"每一件是怎么算的（{len(moves)} 条明细）"):
        st.dataframe(moves.assign(来源=moves["来源"].replace(_LABEL)), hide_index=True, width="stretch")

out = BytesIO()
with pd.ExcelWriter(out, engine="openpyxl") as w:
    view.to_excel(w, index=False, sheet_name="核算后库存")
    if len(moves):
        moves.assign(核算日=T.strftime("%Y/%m/%d"), 来源=moves["来源"].replace(_LABEL)).to_excel(w, index=False, sheet_name="加减明细")
    if len(marks):
        marks.to_excel(w, index=False, sheet_name="请去Lark标记已处理")
    ck = nvr.checklist_df()
    if len(ck):
        ck.to_excel(w, index=False, sheet_name="需要核对")
    pd.DataFrame(overview).to_excel(w, index=False, sheet_name="各来源取数")
_dl = dict(file_name=f"库存核算_{T:%m%d}.xlsx", on_click="ignore",
           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
if not nvr.blocked:
    W.download(_xlsx_slot, "下载核算记录 Excel", out.getvalue(), width="stretch", **_dl)
W.download(st, "下载本次核算记录 Excel（库存 · 明细 · 待标记 · 核对）", out.getvalue(), key="inv_xlsx_bottom", **_dl)
