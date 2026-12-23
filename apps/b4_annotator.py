# 12-22：分成两步。Step 1 只核对 Order ID + Handle，读出 Tracking 给人工补 B4 表，不标注、不存任何结果；
#   Step 2 用填好 Tracking 后四位的新版 B4 表，Order ID + Handle + Tracking 后四位三项全对才喷黄（12-23：不用填完整单号）。
#   匹配在 b4_match.py；标什么、标在哪、怎么画都没改。
# 12-02（中台统一优化）：
#   只是结果页最上面换成统一的「大汇报栏」，并补上几种以前不提示的情况：
#   slip 页读不到 Order ID / Tracking / Buyer ID、B4 表 Order ID 被 Excel 改成科学计数法、被去掉的重复行。
import streamlit as st
from nv_core import stop_page
import workflow as W
import operations as O

import nv_core as C
import pdfplumber
import fitz  # PyMuPDF
import pandas as pd
import re
import io
import os
import glob
import urllib.request
from PIL import Image, ImageDraw, ImageFont

from nv_report import Report
import b4_match as M
import importlib

# 线上更新代码时，已经载入的模块不会自己换新（要 Reboot，会清掉当天文件）→ 文件变了就在这里重新载入
if getattr(M, "_mtime", None) != os.path.getmtime(M.__file__):
    importlib.reload(M)
    M._mtime = os.path.getmtime(M.__file__)
import bundle_rules as BR
import xmas_gift_rules as XG

# ── Locate a CJK-capable TTF/TTC font ───────────────────────────────────────
@st.cache_resource(show_spinner="加载字体中…")
def get_cjk_font_path() -> str:
    # 0) Font bundled in the repo next to this file — most reliable on
    #    Streamlit Cloud (no apt / packages.txt, no network download needed).
    here = os.path.dirname(os.path.abspath(__file__))
    bundled = os.path.join(here, "NotoSansSC-Regular.otf")
    if os.path.exists(bundled):
        return bundled
    # 1) macOS local dev
    for p in ["/Library/Fonts/Arial Unicode.ttf",
               "/System/Library/Fonts/STHeiti Medium.ttc"]:
        if os.path.exists(p):
            return p
    # 2) Linux system font (only if fonts-noto-cjk happens to be installed)
    hits = glob.glob("/usr/share/fonts/**/Noto*CJK*.ttc", recursive=True)
    if hits:
        return hits[0]
    hits = glob.glob("/usr/share/fonts/**/Noto*CJK*.otf", recursive=True)
    if hits:
        return hits[0]
    # 3) Last resort: download a subset (GitHub redirects to notofonts org)
    dest = "/tmp/NotoSansSC.otf"
    if not os.path.exists(dest):
        urllib.request.urlretrieve(
            "https://github.com/googlefonts/noto-cjk/raw/main"
            "/Sans/SubsetOTF/SC/NotoSansSC-Regular.otf", dest)
    return dest


CJK_FONT_PATH = get_cjk_font_path()

YELLOW = (255, 243, 51)     # 赠品（三项全对上 → 喷黄）
ORANGE = (255, 110, 110)    # 未喷黄、需要人工核对的提醒（12-10 起改红色，跟 Bundle 的深橘色分开）
DEEP_ORANGE = (255, 120, 0)  # 12-10：Bundle 链接赠品（固定赠品 + 随机赠送一款），跟 B4 表的黄色区分开
PEN_BLUE = (176, 217, 255)   # 12-10：满额送卸甲笔（跟所有赠品放在同一块里，排最前）


def _font(px: int):
    try:
        return ImageFont.truetype(CJK_FONT_PATH, max(1, px))
    except Exception:
        return ImageFont.load_default()


def _wrap(text: str, font, max_px: float) -> list[str]:
    """按像素宽度折行（中英混排，逐字符贪心，优先在空格处断）。"""
    out, cur = [], ""
    for ch in text:
        trial = cur + ch
        if font.getlength(trial) <= max_px or not cur:
            cur = trial
            continue
        cut = cur.rfind(" ")
        if cut > len(cur) * 0.5:
            out.append(cur[:cut])
            cur = cur[cut + 1:] + ch
        else:
            out.append(cur)
            cur = ch
    if cur:
        out.append(cur)
    return out


DPI_SCALE = 150 / 72          # 1 pt → px


def layout_block(items, width_pt, font_pt):
    """items = [(text, rgb)] → [(visual_line, rgb)] after wrapping."""
    font = _font(int(font_pt * DPI_SCALE))
    pad = 3 * DPI_SCALE
    max_px = width_pt * DPI_SCALE - pad * 2
    vis = []
    for text, color in items:
        for ln in _wrap(text, font, max_px):
            vis.append((ln, color))
    return vis


def render_block(vis, width_pt, line_h_pt, font_pt) -> bytes:
    line_px = max(1, int(line_h_pt * DPI_SCALE))
    pad = int(3 * DPI_SCALE)
    img_w = int(width_pt * DPI_SCALE)
    img_h = len(vis) * line_px + pad * 2
    img = Image.new("RGB", (img_w, img_h), vis[0][1] if vis else YELLOW)
    draw = ImageDraw.Draw(img)
    font = _font(int(font_pt * DPI_SCALE))
    for j, (ln, color) in enumerate(vis):
        y0 = pad + j * line_px
        # 每行按自己的颜色铺底（黄=已喷赠品，橙=请核对）
        draw.rectangle([0, y0 - (pad if j == 0 else 0), img_w,
                        y0 + line_px + (pad if j == len(vis) - 1 else 0)], fill=color)
        draw.text((pad, y0), ln, font=font, fill=(13, 13, 13))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def blank_area(pl_page):
    """(stamp_y, available_h, footer_y)：页面内容下方还剩多少空白。"""
    words = pl_page.extract_words()
    footer_y = pl_page.height - 28
    content = [w for w in words if w["bottom"] < footer_y - 4]
    last_bottom = max((w["bottom"] for w in content), default=160)
    stamp_y = last_bottom + 4
    return stamp_y, footer_y - stamp_y - 4, footer_y


def stamp_block(fitz_page, pl_page, items):
    """把 items（黄色赠品行 + 橙色核对行）贴到页面内容下方的空白处。"""
    pw = pl_page.width
    stamp_y, available_h, footer_y = blank_area(pl_page)
    MARGIN = 6
    width_pt = pw - MARGIN * 2

    for line_h in (20, 18, 16, 14, 12, 11, 10, 9, 8):
        font_pt = line_h * 0.72
        vis = layout_block(items, width_pt, font_pt)
        if len(vis) * line_h + 6 <= available_h:
            break
    box_h = len(vis) * line_h + 6
    if box_h > available_h:                 # 实在放不下：往上盖住一点内容，也别出页面
        stamp_y = max(0, footer_y - 4 - box_h)
    png = render_block(vis, width_pt, line_h, font_pt)
    fitz_page.insert_image(fitz.Rect(MARGIN, stamp_y, pw - MARGIN, stamp_y + box_h),
                           stream=png)


# ── 小工具 ──────────────────────────────────────────────────────────────────
norm_handle = M.norm_handle
pages_str = M.pages_str


def short_id(oid: str) -> str:
    return "…" + oid[-6:] if len(oid) > 6 else oid


STEP1, STEP2 = "Step 1　识别订单，取 Tracking 后四位", "Step 2　上传填好后四位的 B4 表，标注 Slip"
_UPLOAD_NEW = "传一份新的…"        # nv_core.file_input 里「换一份」那个选项的字


def read_b4(file):
    try:
        return M.read_table(file)
    except M.MissingColumn as e:
        st.error(str(e))
        stop_page()


def step1_table(ms):
    """Step 1 明细表：对上的每行带复制按钮。放在一个组件里画，复制按钮才真的能用。"""
    import streamlit.components.v1 as components
    e = C.esc
    rows = []
    for m in ms:
        ok = m["kind"] == M.OK
        o = m["order"]
        clash = ok and m["clash"]
        state = ("匹配成功" + ("　后四位和别的包裹重复" if clash else "")) if ok else "匹配异常"
        why = "；".join(m["why"] + ([m["note"]] if m["note"] else [])
                       + ([f"同尾号的包裹：{'、'.join(m['clash'])}"] if clash else []))
        rows.append(
            f"<tr class='{'ok' if ok and not clash else 'warn'}'><td>{e(m['row'])}</td>"
            f"<td>{e(o['oid'] if ok else '、 '.join(sorted(m['r']['_oids'])) or '（空）')}</td><td>{e(m['r']['_handle'] or '（空）')}</td>"
            f"<td>{e('；'.join(m['gifts']) or '（空）')}</td><td>{e(m['trk'] if ok else '—')}</td>"
            f"<td class='t4'>{e(m['t4'] if ok else '—')}</td>"
            + (f"<td><button data-t='{e(m['t4'])}'>复制</button></td>" if ok else "<td></td>")
            + f"<td><b>{state}</b>{'<br>' + e(why) if why else ''}</td></tr>")
    components.html("""<style>
body{margin:0;font:13px -apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;color:#2B2024}
table{border-collapse:collapse;width:100%;min-width:880px;background:#fff}
th,td{padding:7px 9px;border-bottom:1px solid #F0E3E7;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{position:sticky;top:0;background:#FBE9EE;font-weight:600;white-space:nowrap}
td:nth-child(2),td:nth-child(5),td.t4{font-variant-numeric:tabular-nums;white-space:nowrap}td:nth-child(2){white-space:pre-line}
.t4{font-weight:700;font-size:15px}.ok td b{color:#1F7A4D}.warn td{background:#FFF9EF}.warn td b{color:#9A5600}
button{border:1px solid #E7D2D9;border-radius:7px;background:#fff;padding:4px 12px;cursor:pointer;font:600 13px inherit;white-space:nowrap}
</style><table><thead><tr><th>表第几行</th><th>ORDER ID</th><th>Handle</th><th>B4 标注内容</th><th>Slip Tracking Number</th>
<th>后四位</th><th>复制</th><th>匹配状态</th></tr></thead><tbody>""" + "".join(rows) + """</tbody></table><script>
document.querySelectorAll('button').forEach(b => b.onclick = async () => {
  let ok = false;
  try { await navigator.clipboard.writeText(b.dataset.t); ok = true; } catch (e) {
    const a = document.createElement('textarea'); a.value = b.dataset.t; document.body.appendChild(a); a.select();
    try { ok = document.execCommand('copy'); } catch (e2) {} a.remove();
  }
  b.textContent = ok ? '已复制' : '复制失败'; b.style.color = ok ? '#1F7A4D' : '#B42318';
  setTimeout(() => { b.textContent = '复制'; b.style.color = ''; }, 2000);
});
</script>""", height=min(620, 60 + 62 * len(rows)), scrolling=True)


def show_step1(res):
    ms = [m for m in res["ms"] if m["kind"] != M.OLD]
    ms.sort(key=lambda m: m["kind"] != M.OK)            # 对上的排前面（仍按 B4 表顺序），异常的排后面
    good = [m for m in ms if m["kind"] == M.OK]
    clash = [m for m in good if m["clash"]]
    n = M.counts(ms)
    C.kpis([(n["packages"], "待标注包裹", ""), (len(good), "匹配成功（条）", "ok"),
            (len(ms) - len(good), "匹配异常（条）", "warn" if len(ms) > len(good) else ""),
            (len({m["t4"] for m in clash}), "重复的后四位", "bad" if clash else "")])
    if res["n_sci"]:
        st.error(f"B4 表里 {res['n_sci']} 行 Order ID 变成了科学计数法，永远对不上。请回 Lark 重新导出 CSV 直接上传，不要用 Excel 打开后另存。")
    if res["no_oid"]:
        st.warning(f"slip 第 {'、'.join(map(str, res['no_oid']))} 页读不到 Order ID，这几页没法匹配，请人工看一下。")
    if clash:
        st.error("后四位重复：" + "、".join(sorted({m["t4"] for m in clash}))
                 + "。不同包裹的尾号一样，填表时请对着 Order ID 和 Handle 填；Step 2 也会按这两项区分。")
    if not ms:
        st.info("这批 slip 里没有需要按 B4 表标注的订单。")
        return
    if good:
        C.copy_button("\n".join(m["t4"] for m in good), f"复制全部匹配成功的后四位（{len(good)} 个，每行一个）", key="b4_copy_all", primary=True)
        C.hint("顺序和下面的明细表一致，异常的不会复制进去。", fold=False)
    step1_table(ms)
    n_old = len(res["ms"]) - len(ms)
    st.caption(f"slip {res['n_pages']} 页 / {res['n_orders']} 单。"
               + (f"B4 表另有 {n_old} 条不在这批 slip 里（已打包的、没填款式的，或两周前的旧记录），没有列出。" if n_old else ""))
    st.info("下一步：在 Lark 的 B4 表的 Tracking 列填上后四位，重新导出 CSV，再到 Step 2 上传。")


pdf_file = C.file_input("TikTok Slip", "TikTok Packing Slip PDF", key="b4_pdf", types=["pdf"])
step = st.radio("步骤", [STEP1, STEP2], horizontal=True, key="b4_step", label_visibility="collapsed")

if step == STEP1:
    csv1 = C.file_input("B4G1", "B4 表（Lark 导出 CSV，Tracking 还没填也可以）", key="b4_csv", types=["csv"])
    C.hint("只核对 <b>Order ID + Handle</b>，两项都一致才给出 Tracking 后四位。这一步不标注 slip、不改 B4 表、不扣库存。", fold=False)
    if not (pdf_file and csv1):
        stop_page()
    _key = (pdf_file.file_id, csv1.file_id)
    if st.button("识别待标注订单", type="primary", key="nv_run_b4_step1"):
        with st.spinner("正在读 slip 并核对…"):
            _df, _ = read_b4(csv1)
            with pdfplumber.open(io.BytesIO(pdf_file.getvalue())) as _p:
                _texts = [pg.extract_text() or "" for pg in _p.pages]
            _orders, _no_oid, _since = M.read_orders(_texts)
            st.session_state["b4_step1"] = dict(
                key=_key, ms=M.identify(_df, _orders, _since), no_oid=_no_oid, n_pages=len(_texts),
                n_orders=len(_orders), n_sci=int(_df["_oid"].map(M.is_sci).sum()))
    _res = st.session_state.get("b4_step1")
    if _res and _res["key"] == _key:
        show_step1(_res)
    elif _res:
        st.caption("换过文件了，点上面的按钮重新识别。")
    stop_page()

# ════════════════════════ Step 2 ════════════════════════
# 12-10：Bundle 固定赠品要写库位 → 读产品图册（和 TK 拣货单用同一份；今天传过就自动带过来）
# 今天最新的 B4 表还是 Step 1 用的那份 → 直接打开上传框，不默认沿用旧版
_newest, _s1 = C.latest("B4G1"), st.session_state.get("b4_step1")
if _newest and _s1 and _newest["md5"] == _s1["key"][1] and "b4_csv2__pick" not in st.session_state:
    st.session_state["b4_csv2__pick"] = _UPLOAD_NEW
csv_file = C.file_input("B4G1", "B4 表（已填 Tracking 后四位，从 Lark 重新导出的 CSV）", key="b4_csv2", types=["csv"])
if csv_file and _s1 and csv_file.file_id == _s1["key"][1]:
    st.warning("选的还是 Step 1 用的那份 B4 表。如果后来又在 Lark 填了后四位，请重新导出再传。")
col3, col4 = st.columns(2, gap="medium")
with col3:
    catalog_file = C.file_input("产品图册", "产品图册 CSV（Bundle 固定赠品要写库位；没有 Bundle 订单时不用）", key="b4_catalog", types=["csv"], optional=True)
import gift_ui   # noqa: E402  12-07：满额送笔（可选，跟 B4 叠加；12-10 起标签跟其它赠品放在同一块里）
gift_files, gift_camp = gift_ui.inputs(order_slot=col4)
C.hint("喷黄规则：<b>Order ID + Handle + Tracking 后四位三项全对</b>才喷黄；对不上的不喷，列进异常清单，slip 上贴「未喷黄·请核对」。", fold=False)

if not (pdf_file and csv_file):
    stop_page()

if not C.run_button("开始标注 B4 赠品", 活动=str(gift_camp)):
    stop_page()

pdf_bytes = pdf_file.getvalue()
with fitz.open(stream=pdf_bytes, filetype="pdf") as _d:
    if M.ANNOTATED_MARK in ((_d.metadata or {}).get("keywords") or ""):
        st.error("这份 slip 是已经标注过的 PDF，再标一次会叠两层，所以没有处理。请换成 TikTok 导出的原始 slip。")
        stop_page()

bundle_locs, bundle_loc_err = None, ""
if catalog_file is not None:
    try:
        import io as _io
        _cat = pd.read_csv(_io.BytesIO(catalog_file.getvalue()), dtype=str, encoding="utf-8-sig", keep_default_na=False)
        bundle_locs = BR.load_locations(_cat)
    except Exception as _e:  # noqa: BLE001
        bundle_loc_err = f"{type(_e).__name__}: {_e}"

# ── Parse CSV ──────────────────────────────────────────────────────────────
df, n_dedup = read_b4(csv_file)
n_sci_oid = int(df["_oid"].map(M.is_sci).sum())


def find_qty_highlight_rects(page):
    """Product rows whose Qty != 1 → list of fitz.Rect."""
    words = page.extract_words()
    if not words:
        return []
    page_width = page.width
    qty_header = next((w for w in words if w["text"] == "Qty" and w["top"] < 100), None)
    if qty_header is None:
        return []
    qty_col_x = qty_header["x0"]
    qty_total = next(
        (w for w in words if w["text"] == "Qty" and w["top"] > qty_header["top"] + 5), None)
    qty_total_top = qty_total["top"] if qty_total else page.height
    table_words = [w for w in words
                   if qty_header["top"] + 2 < w["top"] < qty_total_top - 2]
    qty_words = [w for w in table_words
                 if w["x0"] >= qty_col_x - 10 and re.fullmatch(r"\d+", w["text"])]
    rects = []
    for i, qw in enumerate(qty_words):
        if qw["text"] == "1":
            continue
        row_bottom = qty_words[i + 1]["top"] if i + 1 < len(qty_words) else qty_total_top
        rects.append(fitz.Rect(0, qw["top"] - 1, page_width, row_bottom - 1))
    return rects


# ── Match & annotate ────────────────────────────────────────────────────────
nvr = Report("B4赠品标注")
gift_plan = None
if gift_files:                      # 满额送笔：先判定（标签稍后跟其它赠品一起贴）
    with st.spinner("满额赠品：判定…"):
        gift_plan = gift_ui.plan(pdf_bytes, gift_files, gift_camp, nvr)

if gift_plan:                       # 送了几支笔 → 存一份记录，「B 链库存扣减」页据此扣卸甲笔库存
    import gift_rules as _G0
    C.put_file(_G0.PEN_KIND, f"满额送笔_{C.now_la():%H%M%S}.csv", _G0.pen_record(gift_plan["slip"], gift_plan["dec"]),
               source="B4 页判定")

with st.spinner("正在匹配并标注..."):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    highlighted_qty = 0
    qty_pages = set()

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as plumber_pdf:
        pl_pages = list(plumber_pdf.pages)

        # Pass 1: Qty != 1 红框（每页都看）
        for page_idx, pl_page in enumerate(pl_pages):
            rects = find_qty_highlight_rects(pl_page)
            if rects:
                qty_pages.add(page_idx)
            for rect in rects:
                highlighted_qty += 1
                ann = doc[page_idx].add_rect_annot(rect)
                ann.set_colors(stroke=(1, 0.2, 0.2), fill=(1, 0.85, 0.85))
                ann.set_border(width=1.5)
                ann.set_opacity(0.6)
                ann.update()

        # 按订单归组：一单多页时，后续页没有 tracking，继承第一页的
        orders, pages_no_oid, slip_since = M.read_orders([p.extract_text() or "" for p in pl_pages])

        # 一单多页时，标签贴在空白最多的那页（第一页常被商品占满）
        for o in orders.values():
            if len(o["pages"]) > 1:
                o["stamp_page"] = max(o["pages"], key=lambda p: blank_area(pl_pages[p])[1])

        page_items = {}        # page_idx -> [(text, color)]
        report = []
        b4_gift_oids, b4_check_oids = set(), set()   # 12-11：圣诞款提醒跟 B4 表指定赠品二选一

        matches = M.verify(df, orders, slip_since)
        STATUS = {M.OK: "✅ 已标注（喷黄）", M.MISSING: "⚠️ 未标注 · 后四位没填", M.BAD: "⚠️ 未标注 · 匹配异常",
                  M.OLD: "➖ 本批 slip 里没有这单"}
        for m in matches:
            r, gifts, note = m["r"], m["gifts"], m["note"]
            gift_txt = "；".join(gifts) if gifts else "（B4 表款式为空）"
            o_ref = [m["order"]] if m["order"] else m["hits"] or m["near"]
            if m["kind"] == M.OK:
                o = m["order"]
                b4_gift_oids.add(o["oid"])
                page_items.setdefault(o["stamp_page"], []).extend((g, YELLOW) for g in gifts)
            elif m.get("empty"):
                o = m["empty"]
                b4_check_oids.add(o["oid"])
                page_items.setdefault(o["stamp_page"], []).append(
                    ("未喷黄·请核对：B4表有这单但款式为空" + (f"｜备注：{r['_note']}" if r["_note"] else ""), ORANGE))
            else:
                for o in o_ref:
                    b4_check_oids.add(o["oid"])
                    bad = [n for n, ok in (("Tracking尾号", M.tracking_fits(r["_trk"], o["trk"])),
                                           ("Handle", o["buyers"] == {r["_h"]}), ("Order ID", o["oid"] in r["_oids"])) if not ok]
                    page_items.setdefault(o["stamp_page"], []).append((
                        f"未喷黄·请核对B4表（{'、'.join(bad)}不一致，表{short_id(sorted(r['_oids'])[0]) if r['_oids'] else ''}）：{gift_txt}",
                        ORANGE))
            report.append({
                "状态": STATUS[m["kind"]], "slip页码": "、".join(pages_str(o) for o in o_ref),
                "需要核对的地方": "；".join(m["why"] + ([note] if note else [])),
                "表第几行": m["row"], "B4 Order ID": " / ".join(sorted(r["_oids"])),
                "B4 Tracking后四位": r["_trk"], "slip Tracking": "、".join(dict.fromkeys(o["trk"] or "读不到" for o in o_ref)),
                "B4 Handle": r["_handle"], "赠品(款式+库位 尺码)": gift_txt, "备注": r["_note"],
            })

        # 12-10：Bundle 链接（Xmas / Cute / Classic）固定赠品 + 随机赠送一款。只看 slip 上的 Seller SKU，
        #   跟 B4 表无关；slip 上没有 bundle SKU 时什么都不加。规则在 bundle_rules.py（活动结束后可整个删掉）。
        bundle_orders, bundle_unread, bundle_multi = [], [], []
        xmas_box_done = []
        for o in orders.values():
            page_hits = {p: BR.scan_page(pl_pages[p]) for p in o["pages"]}
            hits = [h for hs in page_hits.values() for h in hs]
            if hits:
                bundle_orders.append((o, hits))
                # 12-11 圣诞礼盒装：这单买了 Christmas bundle 任意 SKU（不管还买了什么）→ 用圣诞礼盒装 + 放 1 支美甲精华笔，一单标一次
                if any(BR.is_xmas(h["info"]["seller_sku"]) for h in hits):
                    xmas_box_done.append(o)
                    page_items.setdefault(o["stamp_page"], []).extend((t, DEEP_ORANGE) for t in BR.XMAS_BOX_LINES)
                page_items.setdefault(o["stamp_page"], []).extend((t, DEEP_ORANGE) for t in BR.gift_lines(hits, bundle_locs))
                if sum(1 for hs in page_hits.values() if hs) > 1:
                    bundle_multi.append(o)
            elif any(BR.mentions_bundle(pl_pages[p]) for p in o["pages"]):
                # 商品名写着 BUNDLE，但卖家 SKU 没认出 → 不能默默漏标
                bundle_unread.append(o)
                page_items.setdefault(o["stamp_page"], []).append(
                    ("未标赠品·请核对：这单有 Bundle 商品，但卖家 SKU 程序没认出来（固定赠品 + 随机赠送一款 请手动标）", ORANGE))

        # 读不到 Order ID 的页：B4 匹配不了，但 bundle 只看 Seller SKU，照样标在这一页上，并提醒人工看
        bundle_noid = []
        for pno in pages_no_oid:
            hits = BR.scan_page(pl_pages[pno - 1])
            if hits:
                bundle_noid.append((pno, hits))
                if any(BR.is_xmas(h["info"]["seller_sku"]) for h in hits):
                    page_items.setdefault(pno - 1, []).extend((t, DEEP_ORANGE) for t in BR.XMAS_BOX_LINES)
                page_items.setdefault(pno - 1, []).extend((t, DEEP_ORANGE) for t in BR.gift_lines(hits, bundle_locs))
            elif BR.mentions_bundle(pl_pages[pno - 1]):
                bundle_noid.append((pno, []))
                page_items.setdefault(pno - 1, []).append(
                    ("未标赠品·请核对：这页有 Bundle 商品，但卖家 SKU 程序没认出来（固定赠品 + 随机赠送一款 请手动标）", ORANGE))

        # 12-11：买 4 副指甲且有圣诞款 → 「必须送一款圣诞款」（规则在 xmas_gift_rules.py）。
        #   跟 B4 表指定赠品二选一：B4 表已喷黄的单不标；B4 表有记录但没对上的单只贴核对提醒。
        xmas_note, xmas_note_unsure, xmas_note_b4 = [], [], []
        for o in orders.values():
            if o["oid"] in b4_gift_oids:
                continue
            xv = XG.check_order([pl_pages[p] for p in o["pages"]])
            if xv["verdict"] == "no":
                continue
            if o["oid"] in b4_check_oids:
                xmas_note_b4.append((o, xv))
                page_items.setdefault(o["stamp_page"], []).append(
                    (f"请核对：这单满 4 副且有圣诞款；B4 表那条确认是这单 → 只放 B4 表的赠品，不是 → {XG.NOTE_TEXT}", ORANGE))
            elif xv["verdict"] == "yes":
                xmas_note.append((o, xv))
                page_items.setdefault(o["stamp_page"], []).append((XG.NOTE_TEXT, YELLOW))
            else:
                xmas_note_unsure.append((o, xv))
                page_items.setdefault(o["stamp_page"], []).append(
                    (f"请核对：这单有圣诞款，但程序数不准几副指甲；满 4 副的话{XG.NOTE_TEXT}", ORANGE))

        # 满额送笔：标签放进同一块里（蓝色），贴在各订单的赠品页上
        if gift_plan:
            import gift_rules as _G
            for _oid, _d in gift_plan["dec"].items():
                if _d.label and _oid in orders:
                    page_items.setdefault(orders[_oid]["stamp_page"], []).append(
                        (_d.label, PEN_BLUE if _d.verdict == _G.SEND else ORANGE))

        # 贴标签（顺序：蓝=满额笔 → 黄=B4 表赠品 → 深橘=Bundle 赠品 → 浅橙=请核对）
        _rank = {PEN_BLUE: 0, YELLOW: 1, DEEP_ORANGE: 2, ORANGE: 3}
        for page_idx, items in page_items.items():
            items = sorted(items, key=lambda x: _rank.get(x[1], 9))
            stamp_block(doc[page_idx], pl_pages[page_idx], items)

    # 记号写在 PDF 属性里（页面上看不到）：这份再被当成原始 slip 传进来时能认出来，不会叠着标两遍
    _meta = dict(doc.metadata or {})
    _meta["keywords"] = " ".join(x for x in (_meta.get("keywords"), M.ANNOTATED_MARK) if x)
    doc.set_metadata(_meta)
    output = io.BytesIO()
    doc.save(output)
    doc.close()

# 实际标注成功数：打开生成的 PDF，看要喷黄的那一页是不是真的多了一张标签图
with fitz.open(stream=pdf_bytes, filetype="pdf") as _a, fitz.open(stream=output.getvalue(), filetype="pdf") as _b:
    n_stamped = sum(len(_b[m["order"]["stamp_page"]].get_image_info()) > len(_a[m["order"]["stamp_page"]].get_image_info())
                    for m in matches if m["kind"] == M.OK)

rep = pd.DataFrame(report)
n_ok = (rep["状态"].str.startswith("✅")).sum() if len(rep) else 0
n_chk = (rep["状态"].str.startswith("⚠️")).sum() if len(rep) else 0
n_none = (rep["状态"].str.startswith("➖")).sum() if len(rep) else 0

# ── Results ─────────────────────────────────────────────────────────────────
show_cols = ["状态", "需要核对的地方", "slip页码", "表第几行", "B4 Order ID", "B4 Handle", "B4 Tracking后四位", "slip Tracking",
             "赠品(款式+库位 尺码)", "备注"]
_empty = pd.DataFrame(columns=show_cols)


def _rows(prefix):
    return rep[rep["状态"].str.startswith(prefix)][show_cols].reset_index(drop=True) if len(rep) else _empty


# 12-11：达人单 slip 和顾客 slip 长得一样，在首页一起拖进来时会被当成顾客 slip。
#   这批 slip 的 Buyer ID 大半是今天达人换货表里的达人、又一条 B4 都没对上 → 多半传错了，先拦下来。
try:
    _ex = C.tables_today().get("达人换货统计表")
    _hcol = next((c for c in _ex["df"].columns if "handle" in str(c).lower()), None) if _ex else None
    _kol = {norm_handle(h) for h in _ex["df"][_hcol] if str(h).strip()} if _hcol else set()
except Exception:  # noqa: BLE001
    _kol = set()
_buyers = [norm_handle(o["buyer"]) for o in orders.values() if o.get("buyer")]
_kol_hit = sum(1 for b in _buyers if b in _kol)
if _kol and not n_ok and _kol_hit >= max(2, len(_buyers) // 2):
    nvr.stop(f"这份 slip 看起来是「达人单」slip：{_kol_hit} / {len(_buyers)} 单的 Buyer ID 是达人换货表里的达人",
             "B4 一条都没对上。达人单 slip 应该在「达人换货标注」页用。",
             fix="上面「TikTok Packing Slip PDF」换成顾客订单的 slip 再跑；这份拿去「达人换货标注」页。")

if n_sci_oid:
    nvr.stop(f"B4 表里 {n_sci_oid} 行 Order ID 变成了科学计数法（如 5.77E+17）",
             "这份 CSV 被 Excel 打开保存过，订单号末尾已经丢了，这些行的 Order ID 永远对不上 → 不会喷黄。",
             fix="回 Lark 重新导出 CSV 直接上传，不要用 Excel 打开后另存。")
_n = M.counts(matches)
if _n[M.MISSING]:
    nvr.check("Tracking 后四位没填，没有标注", "Order ID 和 Handle 对得上，但表里的 Tracking 是空的。",
              detail=_rows(STATUS[M.MISSING]), fix="在 Lark 的 B4 表填上 Tracking 后四位，重新导出再到 Step 2 上传。")
if _n[M.BAD]:
    nvr.check("匹配异常，没有标注", "Order ID、Handle、Tracking 后四位至少有一项对不上，或没法确认是哪个包裹（也包括款式为空的）。",
              detail=_rows(STATUS[M.BAD]),
              fix="看「需要核对的地方」：把 Lark 里写错的改对，重新导出再到 Step 2 上传；确认不是这一单的不用放。")
if n_stamped != n_ok:
    nvr.stop(f"有 {int(n_ok) - n_stamped} 条赠品没有真的贴到 PDF 上", "生成的 PDF 和核对结果不一致。", fix="这份 PDF 先不要用，重新跑一次；还是这样就联系管程序的人。")
_no_t4 = [o for o in orders.values() if not o["t4"]]
_no_buyer = [o for o in orders.values() if not o["buyer"]]
if _no_t4 or _no_buyer:
    nvr.check("slip 上有订单读不到 Tracking 或 Buyer ID",
              "读不到的那一项永远对不上，这些单就算有赠品也不会喷黄。",
              detail=pd.DataFrame([{"slip页码": pages_str(o), "Order ID": o["oid"],
                                    "读不到": "、".join(x for x, miss in (("Tracking", not o["t4"]), ("Buyer ID", not o["buyer"])) if miss)}
                                   for o in orders.values() if not o["t4"] or not o["buyer"]]),
              fix="打开 slip 这几页看一下：如果 B4 表里有这单，手动放赠品。")
if pages_no_oid:
    nvr.check(f"slip 有 {len(pages_no_oid)} 页读不到 Order ID",
              "这几页程序没法匹配，不会喷黄，也不会画数量红框以外的任何标注。",
              detail=pd.DataFrame({"slip页码": pages_no_oid}),
              fix="确认上传的是 TikTok 导出的 packing slip 原件（不是扫描件 / 截图）；这几页人工对一下 B4 表。")

if not (bundle_orders or bundle_unread or bundle_noid):
    nvr.check("本次 slip 没有识别到 Bundle 订单", f"这份 slip（{len(pl_pages)} 页）上没有 Bundle 链接的卖家 SKU（Xmas / Cute / Classic），没有标 Bundle 赠品。",
              fix="如果这批其实有 Bundle 订单，确认上传的是 TikTok Packing Slip 原件。")
if bundle_noid:
    nvr.check(f"Bundle：slip 有 {len(bundle_noid)} 页读不到 Order ID，但上面有 Bundle 商品",
              "赠品已按这一页的卖家 SKU 标上（读不到卖家 SKU 的贴了橙色提醒），但订单对不上，页面可能不完整。", level="bad",
              detail=pd.DataFrame([{"slip页码": pno, "读到的 bundle": "、".join(h["info"]["seller_sku"] for h in hs) or "（没认出来）"}
                                   for pno, hs in bundle_noid]),
              fix="打开这几页确认赠品标得对；这页如果是上一单的续页，赠品可能标重了，手动改。")
if bundle_unread:
    nvr.check(f"Bundle：{len(bundle_unread)} 单商品名写着 BUNDLE，但卖家 SKU 没认出来 → 没标赠品",
              "可能是 TikTok 上的卖家 SKU 写法和对照表不一样，或这页版面不一样。slip 对应页已贴橙色提醒。", level="bad",
              detail=pd.DataFrame([{"slip页码": pages_str(o), "Order ID": o["oid"]} for o in bundle_unread]),
              fix="打开这几页：手动放固定赠品 + 随机赠送一款；并把 slip 上的卖家 SKU 发给管程序的人。")
if bundle_multi:
    nvr.check(f"Bundle：{len(bundle_multi)} 单的 bundle 分在好几页上", "可能是订单跨页，也可能是同一单 slip 打印了两遍，赠品数量可能多算。",
              detail=pd.DataFrame([{"slip页码": pages_str(o), "Order ID": o["oid"]} for o in bundle_multi]),
              fix="看这几单实际买了几个 bundle，赠品标得不对的手动改。")
if xmas_box_done:
    nvr.done(f"圣诞礼盒装：{len(xmas_box_done)} 单买了 Christmas bundle，已标「{'」「'.join(BR.XMAS_BOX_LINES)}」",
             "一单标一次（不管这单还买了什么）。库存：B 链库存扣减页同一规则，每单扣 1 个圣诞礼盒 + 1 支美甲精华笔。",
             detail=pd.DataFrame([{"slip页码": pages_str(o), "Order ID": o["oid"]} for o in xmas_box_done]))
if bundle_orders or bundle_noid:
    _gifts = {h["info"]["seller_sku"]: h["info"] for _, hs in bundle_orders for h in hs}
    for _, hs in bundle_noid:
        for h in hs:
            _gifts[h["info"]["seller_sku"]] = h["info"]
    _bad = [(i["fixed_gift"], BR.location_text(i, bundle_locs)) for i in _gifts.values()
            if BR.location_text(i, bundle_locs).startswith("（")]
    if bundle_loc_err:
        nvr.check("Bundle 固定赠品的库位没写：产品图册读不了", bundle_loc_err, level="bad",
                  fix="从 Lark 产品图册重新导出 CSV（要有 SKU、库位 两列）。")
    elif bundle_locs is None:
        nvr.check("Bundle 固定赠品的库位没写：没有传产品图册", "slip 上的固定赠品库位写的是「（没传图册，库位未知）」。", level="bad",
                  fix="把产品图册 CSV 传进来（TikTok 拣货那份也行）后重新生成。")
    elif _bad:
        nvr.check("Bundle 固定赠品在图册里没有库位", "；".join(f"{n}：{t}" for n, t in sorted(set(_bad))), level="bad",
                  fix="去 Lark 产品图册补上这几款的库位，重新导出后再生成；或者手写库位。")
if bundle_orders:
    _fb = [(o, h) for o, hs in bundle_orders for h in hs if h["how"] != "版面"]
    if _fb:
        nvr.check(f"Bundle：{len(_fb)} 行是按整页文字找到的，件数没读到、按 1 件标了",
                  "slip 版面和平时不一样，Seller SKU 那一列没定位到。", level="warn",
                  detail=pd.DataFrame([{"slip页码": pages_str(o), "Order ID": o["oid"], "卖家SKU": h["info"]["seller_sku"]} for o, h in _fb]),
                  fix="看这几页的数量，件数不是 1 的手动改。")
    nvr.done(f"本次识别到 {sum(h['qty'] for _, hs in bundle_orders for h in hs)} 个 Bundle（{len(bundle_orders)} 单），赠品已标注", f"{len(bundle_orders)} 单：每个 bundle 1 条「固定赠品」+ 合计 1 条「{BR.RANDOM_GIFT_TEXT}」（随机款由人工挑，库存另行扣）",
             detail=pd.DataFrame([{"slip页码": pages_str(o), "Order ID": o["oid"], "链接": h["info"]["link"],
                                   "卖家SKU": h["info"]["seller_sku"], "件数": h["qty"],
                                   "固定赠品": f"{h['info']['fixed_gift']} {BR.size_of(h['info'])}"}
                                  for o, hs in bundle_orders for h in hs]))
def _xmas_rows(lst):
    return pd.DataFrame([{"slip页码": pages_str(o), "Order ID": o["oid"], "读到的指甲副数": v["nails"],
                          "圣诞款": "、".join(v["xmas"])} for o, v in lst])


if xmas_note:
    nvr.done(f"圣诞款提醒：{len(xmas_note)} 单买满 {XG.MIN_NAILS} 副且有圣诞款，已标「{XG.NOTE_TEXT}」",
             "顾客在 B4 表指定了赠品的单不标（只放指定的那款）；Bundle 里的指甲、配件、NF001 不算副数。",
             detail=_xmas_rows(xmas_note))
if xmas_note_unsure:
    nvr.check(f"圣诞款提醒：{len(xmas_note_unsure)} 单有圣诞款，但数不准几副指甲 → 没标", level="warn",
              detail=_xmas_rows(xmas_note_unsure),
              fix=f"打开这几页数一下：满 {XG.MIN_NAILS} 副指甲（不算配件）→ 手写「{XG.NOTE_TEXT}」。")
if xmas_note_b4:
    nvr.check(f"圣诞款提醒：{len(xmas_note_b4)} 单满 {XG.MIN_NAILS} 副且有圣诞款，但 B4 表那条没对上 → 没标", level="warn",
              detail=_xmas_rows(xmas_note_b4),
              fix=f"先按上面「赠品没喷黄」核对 B4 表：确认顾客指定了赠品 → 只放指定的那款；不是这单 → 手写「{XG.NOTE_TEXT}」。")
nvr.done("已喷黄", f"{n_stamped} 条赠品")
nvr.done("slip", f"{len(pl_pages)} 页 / {len(orders)} 单")
if highlighted_qty:
    nvr.info(f"商品数量 > 1 的 {highlighted_qty} 处已画红框", "打包时注意多拿。")
if n_none:
    nvr.info(f"B4 表里有、但本批 slip 里没有的：{int(n_none)} 条", "已打包、没填款式，或两周前的旧记录，不用管。", detail=_rows("➖"))
if n_dedup:
    nvr.info(f"B4 表里完全重复的 {n_dedup} 行已去掉", "Lark 导出时同一条记录会被导两遍；备注不同的重复行会保留。")
gift_res = gift_plan["res"] if gift_plan else None
C.kpis([(_n["packages"], "待标注包裹", ""), (_n[M.OK], "匹配成功（条）", "ok"),
        (_n[M.MISSING], "后四位没填（条）", "warn" if _n[M.MISSING] else ""),
        (_n[M.BAD], "匹配异常（条）", "warn" if _n[M.BAD] else ""), (n_stamped, "实际标注成功（条）", "ok")])
nvr.render()
if len(rep):
    O.compare_slips(rep[show_cols],pdf_bytes,output.getvalue(),"B4")
    gifts=rep.loc[rep["状态"].str.startswith("✅"),"赠品(款式+库位 尺码)"]
    st.dataframe(gifts.value_counts().rename_axis("赠品").reset_index(name="标注条数"),hide_index=True)
    repeated=rep[rep["B4 Order ID"].ne("") & rep["B4 Order ID"].duplicated(keep=False)]
    if len(repeated):
        st.warning("这些订单有多行赠品记录，请核对叠加或重复赠送。")
        st.dataframe(repeated[show_cols],hide_index=True)

# 单号后面加一个制表符：用 Excel 打开时当文字显示，不会变成科学计数法
_csv = rep.assign(**{c: rep[c].map(lambda x: f"{x}\t" if x else x) for c in ("B4 Tracking后四位", "slip Tracking")}) if len(rep) else rep
c1, c2 = st.columns(2)
if gift_res is not None:
    import gift_rules as G
    W.download(c2, "下载满额送笔核对表 Excel（每单一行）", data=G.to_excel(gift_res, gift_camp),
                       file_name=f"满额赠品核对_{C.today()}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", on_click="ignore", key="gp_xlsx")
W.download(c1, "下载标注后的 PDF", data=output.getvalue(),
                   file_name=f"B4赠品已标注_{C.today()}.pdf", mime="application/pdf", on_click="ignore", type="primary")
W.download(c2, "下载完整对照表 CSV（所有 B4 记录）", data=_csv.to_csv(index=False).encode("utf-8-sig"),
                   file_name=f"B4_核对清单_{C.today()}.csv", on_click="ignore", mime="text/csv")

st.subheader(f"程序已标注（喷黄）：{n_ok} 条")
st.dataframe(_rows("✅"), hide_index=True, width="stretch")

# ── Page Previews ────────────────────────────────────────────────────────────
# 12-11：以前每一页都画成 2.5 倍大图（折叠里也照画），单多时整页很卡。
# 现在默认只画「需核对」的页；其余的页用下拉框挑一页看，看哪页才画哪页。
if page_items:
    st.markdown("---")
    _pdf_out = output.getvalue()

    def _tags(page_idx):
        items = page_items[page_idx]
        tags = []
        if any(c == PEN_BLUE for _, c in items):
            tags.append("🖊 满额送笔")
        if any(c == YELLOW for _, c in items):
            tags.append("🎁 已喷黄")
        if any(c == DEEP_ORANGE for _, c in items):
            tags.append("🎄 Bundle 赠品")
        if any(c == ORANGE for _, c in items):
            tags.append("⚠️ 需核对")
        if page_idx in qty_pages:
            tags.append("🔴 数量>1")
        oid = next((o["oid"] for o in orders.values() if page_idx in o["pages"]), "")
        return f"第 {page_idx + 1} 页　Order {oid}　{'　'.join(tags)}"

    def _show_page(page_idx):
        for text, color in page_items[page_idx]:
            (st.warning if color == ORANGE else st.markdown)(text if color == ORANGE else f"🎁 {text}")
        st.image(C.pdf_page_png(_pdf_out, page_idx), width="stretch")

    warn_pages = [i for i in sorted(page_items) if any(c == ORANGE for _, c in page_items[i])]
    rest_pages = [i for i in sorted(page_items) if i not in warn_pages]
    st.subheader(f"已贴标签的页面预览（共 {len(page_items)} 页）")
    if warn_pages:
        C.hint(f"下面先列出 <b>{len(warn_pages)} 页需核对</b>的；其余 {len(rest_pages)} 页在最下面挑着看。", fold=False)
        for page_idx in warn_pages:
            with st.expander(_tags(page_idx), expanded=True):
                _show_page(page_idx)
    else:
        C.hint("没有需核对的页。想抽查哪页，在下面挑。")
    if rest_pages:
        @st.fragment
        def preview_page():
            _pick = st.selectbox(f"看其它页（{len(rest_pages)} 页，选哪页才画哪页）", [None] + rest_pages, key="b4_prev_pick",
                                 format_func=lambda i: "— 选一页 —" if i is None else _tags(i))
            if _pick is not None:
                _show_page(_pick)

        preview_page()
