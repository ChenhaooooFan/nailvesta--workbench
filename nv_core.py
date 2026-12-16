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
import sys
import threading
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import nv_lark
import nv_store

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
                        users=["TK 拣货单", "① 库存扣减中心", "Bundle 库存扣减"]),
    "TikTok Slip": dict(short="TikTok Packing Slip PDF", how="TikTok 后台 → 订单 → 打印 Packing Slip",
                        users=["B4 赠品标注"]),
    "TikTok 订单表": dict(short="TikTok 订单表", how="TikTok 后台 → 订单 → 导出 All orders（CSV / XLSX）",
                       users=["B4 赠品标注", "链接排序"]),
    "独立站 Slip": dict(short="独立站 Packing Slip PDF", how="Shopify → 订单 → Print packing slips",
                      users=["独立站拣货单", "① 库存扣减中心"]),
    "产品图册": dict(short="产品图册", how="Lark 产品图册 → 导出「当前数据表全部数据」",
                 users=["TK 拣货单", "独立站拣货单", "链接排序", "促销巡检"]),
    "库存表": dict(short="库存表", how="Lark 产品库存表 → 导出 CSV",
                users=["① 库存扣减中心", "② TK 后台库存上传", "③ 独立站库存上传"]),
    "B4G1": dict(short="B4 表", how="Lark B4G1 表 → 导出 CSV（不用 filter）", users=["B4 赠品标注", "① 库存扣减中心"]),
    "新普通水单": dict(short="普通水单表", how="Lark 水单表「新普通水单」→ 导出 CSV",
                  users=["水单", "① 库存扣减中心"]),
    "深度达人单": dict(short="深达水单表", how="Lark 水单表「深度达人单」→ 导出 CSV",
                  users=["水单", "① 库存扣减中心"]),
    "达人单 Slip": dict(short="达人单 Packing Slip PDF", how="TikTok 后台 → 达人单（CBT）→ 打印 Packing Slip",
                      users=["达人换货标注"]),
    "达人换货统计表": dict(short="达人换货表", how="Lark 达人换货统计表 → 导出 CSV", users=["达人换货标注", "① 库存扣减中心"]),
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
STEP_ORDER = ["TK 拣货单", "B4 赠品标注", "达人换货标注", "独立站拣货单", "水单",
              "① 库存扣减中心", "B 链库存扣减", "② TK 后台库存上传", "③ 独立站库存上传"]
PAGE_META = {
    "TK 拣货单": dict(section="TK 订单履约", needs=["TikTok List", "产品图册"], tools=["TK拣货单"],
                   makes="按库位排好的拣货单", tip="有几批 List（CBT、USPS…）就分别出几张。"),
    "B4 赠品标注": dict(section="TK 订单履约", needs=["TikTok Slip", "B4G1"], tools=["B4赠品标注"],
                    makes="喷好黄的 slip PDF + 核对清单（活动期再传订单表，同一份 PDF 右上角贴满额送笔）", tip="B4 表用打包前导出的就可以。"),
    "达人换货标注": dict(section="TK 订单履约", needs=["达人单 Slip", "达人换货统计表"], tools=["达人换货标注"],
                    makes="原款画叉、换货款标绿的达人单 slip + 换货达人的 Tracking 后四位",
                    tip="换货表用打包前导出的就可以；后四位复制回表后再勾「是否打包」。"),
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
    "Bundle 库存扣减": dict(section="Bundle 链接（限时）", needs=["核算后库存|库存表", "TikTok List"], tools=["Bundle库存扣减"],
                       makes="核算后库存（① 的结果再扣 Bundle，自动交给 ② ③）",
                       tip="只在 Bundle 链接在售期间用。先做 ①，再做这页；之后如果重新跑了 ①，要回来再点一次。"),
    "② TK 后台库存上传": dict(section="库存", needs=["核算后库存|库存表", "B链核算后库存|B链库存表", "TikTok 库存模板"],
                        tools=["TK库存上传"], makes="TikTok 模板的库存列（美甲 + B 链）"),
    "③ 独立站库存上传": dict(section="库存", needs=["核算后库存|库存表", "Shopify 库存导出"], tools=["独立站库存上传"],
                       makes="Shopify 可导入的库存文件"),
    "新款拣货程序更新": dict(section="上新时", needs=["新款明细"], tools=["新款更新器"],
                     makes="新的 sku_data.py（拣货单认得新款名）"),
    "链接排序": dict(section="每周链接维护", needs=["产品图册", "TikTok 订单表"], tools=["链接排序"],
                 makes="5 条总链接（Best Seller / Dreamwear / Top Trend / New Drop / LIVE POP UP & Last chance）各自的排序 Excel",
                 tip="每周做一次。Best Seller 每月传一次全年 All order 生成年度存档，之后每周把存档一起传上来。"),
}


def step_no(title):
    return STEP_ORDER.index(title) + 1 if title in STEP_ORDER else None


# ───────────────────────── 外观 ─────────────────────────
# 12-06 新外观（预览稿：工作台UI预览 v10）。规矩：
#   · 深莓左边栏、淡粉内容区、白卡片；粉色只给「现在该点的按钮」和选中状态
#   · 每页只有两种块：一张结果卡 + 一张清单（每行：气泡 + 标题 + 小字）
#   · 字只有五级：28 标题 / 19 结论和区块标题 / 16 / 14 正文 / 12.5 小字
#   · 右边的栏点了才出现。开合是纯 CSS（隐藏的单选框 + :has），不会让页面重跑
CSS = """
<style>
:root{--nv-bg:#FCF4F6;--nv-ink:#2B2024;--nv-muted:#7B6A70;--nv-line:#F3E5E9;--nv-line2:#E7D2D9;--nv-chip:#F8ECF0;
 --nv-accent:#B4305F;--nv-tint:#FBE9EE;--nv-ok:#1F7A4D;--nv-okbg:#E7F4EC;--nv-warn:#9A5600;--nv-warnbg:#FFF1DB;--nv-bad:#B42318;
 --nv-sbg:#45202F;--nv-sline:#5E3044;--nv-sink:#F9EAEF;--nv-smuted:#C9A3B2;--nv-son:#643349;--nv-shover:#55293D;--nv-sacc:#F5A9C3;--nv-sok:#7FD4A6;
 --nv-serif:"Source Han Serif SC","Noto Serif SC","Songti SC",Georgia,serif;--nv-pw:420px;--nv-pw2:340px}
html, body, .stApp {font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;}
header[data-testid="stHeader"] {background:transparent; height:2.6rem;}
[data-testid="stMain"] {transition:padding .15s;}
[data-testid="stMainBlockContainer"] {max-width:1040px; padding:2.2rem 2.5rem 4rem;}
.nv-mi {font-family:"Material Symbols Rounded"; font-weight:400; font-style:normal; font-size:20px; line-height:1; letter-spacing:normal;
  text-transform:none; display:inline-block; white-space:nowrap; direction:ltr; -webkit-font-feature-settings:"liga"; font-feature-settings:"liga";
  -webkit-font-smoothing:antialiased; vertical-align:middle;}
.nv-s {font-size:12.5px; color:var(--nv-muted);}
/* Streamlit 给每段 markdown 留了 -16px 的下边距（配合 <p>），自己拼的块不需要 */
[data-testid="stMarkdownContainer"]:has(> :is(.nv-res,.nv-top,.nv-sub,.nv-h1,.nv-ver,.nv-lst,.nv-lr,.nv-h2,.nv-sec,.nv-grp,.nv-sbar,.nv-sdiv,.nv-me,
  .nv-lark2,.nv-pn,.nv-ph,.nv-prow,.nv-kline,.nv-action,style):last-child) {margin-bottom:0;}
.nv-r {position:absolute; opacity:0; pointer-events:none; width:0; height:0;}

/* ── 页头：小字 + 标题 + 右上角图标开关 ── */
.nv-top {display:flex; align-items:flex-end; gap:16px; margin:0 0 2px 0;}
.nv-top .tt {flex:1; min-width:0;}
.nv-h1 {font-family:var(--nv-serif); font-size:28px; font-weight:600; line-height:1.3; color:var(--nv-ink); margin:2px 0 0 0;}
.nv-sub {font-size:14px; color:var(--nv-muted); margin-top:4px;}
.nv-ibg {display:flex; gap:2px; padding:3px; border-radius:11px; background:#fff; border:1px solid var(--nv-line2);}
.nv-ib {position:relative; width:32px; height:32px; border-radius:8px; display:grid; place-items:center; color:var(--nv-muted); cursor:pointer;}
.nv-ib:hover {background:var(--nv-chip); color:var(--nv-ink);}
.nv-ib.on {display:none; background:var(--nv-tint); color:var(--nv-accent);}
.nv-ib .bd {position:absolute; top:0; right:-1px; min-width:15px; height:15px; border-radius:8px; background:#E9A23B; color:#fff; font-size:10px;
  font-weight:700; display:grid; place-items:center; padding:0 4px; border:1.5px solid #fff;}
body:has(#nvp-f:checked) .nv-ib.off[data-p="f"], body:has(#nvp-r:checked) .nv-ib.off[data-p="r"] {display:none;}
body:has(#nvp-f:checked) .nv-ib.on[data-p="f"], body:has(#nvp-r:checked) .nv-ib.on[data-p="r"] {display:grid;}
body:has(#nvc-f:checked) .nv-ib[data-p="hf"] {background:none; color:var(--nv-muted);}
.nv-ib[data-p="hf"] {background:var(--nv-tint); color:var(--nv-accent);}
body:has(#nvc-t:checked) .nv-ib[data-p="ht"] {background:var(--nv-tint); color:var(--nv-accent);}
body:has(#nvc-t:checked) .nv-ib[data-p="ht"] .bd {display:none;}

/* ── 结果卡 ── */
[class*="st-key-nvres"] {background:#fff; border:1px solid var(--nv-line2); border-radius:14px; padding:18px 20px; margin-top:14px;}
.nv-res {display:flex; gap:14px; align-items:center;}
.nv-ri {width:36px; height:36px; border-radius:50%; display:grid; place-items:center; flex:none;}
.nv-ri.ok {background:var(--nv-okbg); color:var(--nv-ok);} .nv-ri.warn {background:var(--nv-warnbg); color:var(--nv-warn);}
.nv-ri.bad {background:#FDECEA; color:var(--nv-bad);} .nv-ri.go {background:var(--nv-tint); color:var(--nv-accent);}
.nv-rt {flex:1; min-width:0; display:flex; flex-direction:column;}
.nv-rt > b {font-size:19px; font-weight:600; line-height:1.4; color:var(--nv-ink);}
.nv-rt .nv-s {line-height:1.6;}
.nv-tl {font-size:12.5px; color:var(--nv-muted); text-decoration:underline; text-decoration-color:var(--nv-line2); text-underline-offset:3px;
  cursor:pointer; margin-left:8px;}
.nv-tl:hover {color:var(--nv-ink);}
.nv-kline {font-size:12.5px; color:var(--nv-muted); margin:2px 0 4px 0;}
.nv-kline b {color:var(--nv-ink); font-weight:600;} .nv-kline .warn b {color:var(--nv-warn);} .nv-kline .bad b {color:var(--nv-bad);}
.nv-action {margin-top:10px;}
.nv-action .t {font-size:16px; font-weight:700; color:var(--nv-ink);}
.nv-action .d {font-size:12.5px; color:var(--nv-muted); margin-top:2px; line-height:1.6;}
.nv-action code {background:var(--nv-chip); color:var(--nv-ink); padding:1px 7px; border-radius:4px; font-weight:600;}

/* ── 清单：每一行长得一样 ── */
.nv-h2 {font-size:19px; font-weight:700; color:var(--nv-ink); margin:26px 0 10px 0; display:flex; gap:10px; align-items:baseline; flex-wrap:wrap;}
.nv-h2 .nv-s {font-weight:400;}
.nv-lst {background:#fff; border:1px solid var(--nv-line2); border-radius:14px; overflow:hidden;}
.nv-lr {position:relative; border-top:1px solid var(--nv-line);}
.nv-lst > .nv-r:first-child + .nv-lr, .nv-lst > .nv-lr:first-child {border-top:0;}
.nv-lh {display:flex; gap:12px; align-items:center; padding:13px 18px; cursor:pointer; margin:0;}
.nv-lh:hover {background:#FDF7F9;}
.nv-lh .t {flex:1; min-width:0; font-weight:600; font-size:14px; color:var(--nv-ink);}
.nv-lh .go {color:var(--nv-line2);} .nv-lh:hover .go {color:var(--nv-muted);}
.nv-lr .x {display:none; position:absolute; inset:0; cursor:pointer;}
.nv-r:checked + .nv-lr {background:var(--nv-tint);} .nv-r:checked + .nv-lr .nv-lh:hover {background:var(--nv-tint);}
.nv-r:checked + .nv-lr .x {display:block;} .nv-r:checked + .nv-lr .go {color:var(--nv-accent);}
.nv-bdg {font-size:12px; font-weight:700; width:68px; padding:2px 0; text-align:center; border-radius:99px; white-space:nowrap; flex:none; display:inline-block;}
.nv-bdg.bad {background:var(--nv-bad); color:#fff;} .nv-bdg.warn {background:var(--nv-warnbg); color:var(--nv-warn);}
.nv-bdg.idle {background:var(--nv-chip); color:var(--nv-muted);} .nv-bdg.ok {background:var(--nv-okbg); color:var(--nv-ok);}

/* ── 右边的栏：白底，点了才出现 ── */
.nv-pn, [class*="st-key-nvpanel"] {display:none; position:fixed; top:0; right:0; bottom:0; width:var(--nv-pw); background:#fff;
  border-left:1px solid var(--nv-line2); z-index:100; overflow-y:auto; padding:3.2rem 20px 28px 20px; box-sizing:border-box;}
.nv-r:checked + .nv-lr + .nv-pn {display:block;}
body:has(#nvp-r:checked) #nvpn-r {display:block;}
body:has(#nvp-f:checked) .st-key-nvpanel_files {display:flex;}
body:has(input[name="nvp"]:checked:not(#nvp-0)) [data-testid="stMain"] {padding-right:var(--nv-pw);}
.nv-ph {display:flex; align-items:center; gap:8px; font-weight:600; font-size:14px; color:var(--nv-ink); padding-bottom:12px;
  border-bottom:1px solid var(--nv-line); margin-bottom:4px;}
.nv-ph .sp {flex:1;} .nv-ph .nv-s {font-weight:400;}
.nv-x {width:30px; height:30px; border-radius:8px; display:grid; place-items:center; color:var(--nv-muted); cursor:pointer;}
.nv-x:hover {background:var(--nv-chip); color:var(--nv-ink);}
.nv-dt {padding-top:14px;}
.nv-dt .h3 {font-size:16px; font-weight:700; line-height:1.45; margin:12px 0 0 0; color:var(--nv-ink);}
.nv-dt .k {display:block; margin-top:18px; font-size:12.5px; color:var(--nv-muted);}
.nv-dt .p {margin:3px 0 0 0; font-size:14px; line-height:1.6; color:var(--nv-ink);}
.nv-tbw {overflow-x:auto; margin-top:6px; border:1px solid var(--nv-line2); border-radius:10px;}
.nv-tbw table {border-collapse:collapse; font-size:12.5px; white-space:nowrap; width:100%; margin:0;}
.nv-tbw th {text-align:left !important; font-weight:600; color:var(--nv-muted); background:#FDF8F9; padding:6px 10px !important; border:0 !important; border-bottom:1px solid var(--nv-line2) !important;}
.nv-tbw td {padding:6px 10px !important; border:0 !important; border-top:1px solid var(--nv-line) !important; color:var(--nv-ink);}
.nv-prow {display:flex; gap:10px; align-items:flex-start; padding:12px 0; border-bottom:1px solid var(--nv-line);}
.nv-prow .nv-mi {font-size:18px; color:var(--nv-ok); margin-top:2px;}
.nv-prow .dot {width:8px; height:8px; border-radius:50%; background:#E9A23B; margin:7px 5px 0 5px; flex:none;}
.nv-prow .pt {flex:1; min-width:0;} .nv-prow b {display:block; font-weight:600; font-size:14px; color:var(--nv-ink);}
.nv-prow .nv-s {display:block; overflow-wrap:anywhere;} .nv-prow .n {white-space:nowrap; padding-top:1px;}
/* 首页：今日文件（默认开）+ 表格体检，可以同时开 */
body:has(#nvc-f):not(:has(#nvc-f:checked)) .st-key-nvpanel_hfiles {display:flex; width:var(--nv-pw2);}
body:has(#nvc-t:checked) #nvpn-t {display:block; width:var(--nv-pw2);}
body:has(#nvc-f):not(:has(#nvc-f:checked)):has(#nvc-t:checked) #nvpn-t {right:var(--nv-pw2);}
body:has(#nvc-f):not(:has(#nvc-f:checked)) [data-testid="stMain"], body:has(#nvc-t:checked) [data-testid="stMain"] {padding-right:var(--nv-pw2);}
body:has(#nvc-f):not(:has(#nvc-f:checked)):has(#nvc-t:checked) [data-testid="stMain"] {padding-right:calc(var(--nv-pw2) * 2);}
/* 首页清单：page_link 也排成同样的行 */
.st-key-nvlist_home {background:#fff; border:1px solid var(--nv-line2); border-radius:14px; overflow:hidden; gap:0 !important;}
.st-key-nvlist_home > div {border-top:1px solid var(--nv-line);} .st-key-nvlist_home > div:first-child {border-top:0;}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"] {display:flex; gap:12px; align-items:center; padding:13px 18px; border-radius:0; margin:0; background:none;}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"]:hover {background:#FDF7F9;}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"] p {font-weight:600; font-size:14px; color:var(--nv-ink); white-space:normal;}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"] p span {font-weight:400; font-size:12.5px !important; color:var(--nv-muted);}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"] > span:last-of-type {flex:1; min-width:0;}
.st-key-nvlist_home [data-testid="stPageLink"], .st-key-nvlist_home [data-testid="stPageLink"] > div {width:100%;}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"] {width:100%; box-sizing:border-box;}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"]::after {margin-left:auto;}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"] > span:has([data-testid="stIconMaterial"]) {display:none;}
.st-key-nvlist_home [data-testid="stPageLink-NavLink"] p {line-height:1.5;}
.st-key-nvlist_home .nv-lr {border-top:0;}
.st-key-nvres_home [data-testid="stPageLink-NavLink"] {background:var(--nv-accent); border-radius:9px; padding:8px 16px; justify-content:center;}
.st-key-nvres_home [data-testid="stPageLink-NavLink"] p, .st-key-nvres_home [data-testid="stPageLink-NavLink"] [data-testid="stIconMaterial"] {color:#fff; font-weight:600; font-size:14px;}
.st-key-nvres_home [data-testid="stPageLink-NavLink"]:hover {filter:brightness(.92);}
[class*="st-key-nvres"]:not(.st-key-nvres_home) [data-testid="stPageLink-NavLink"] {background:#fff; border:1px solid var(--nv-line2); border-radius:9px; padding:7px 14px; justify-content:center;}
[class*="st-key-nvres"]:not(.st-key-nvres_home) [data-testid="stPageLink-NavLink"]:hover {border-color:var(--nv-muted);}
[class*="st-key-nvres"]:not(.st-key-nvres_home) [data-testid="stPageLink-NavLink"] p {font-weight:600; font-size:14px; color:var(--nv-ink);}
.st-key-nvnext [data-testid="stPageLink-NavLink"] {background:#fff; border:1px solid var(--nv-line2); border-radius:9px; padding:8px 16px; justify-content:center;}
.st-key-nvnext [data-testid="stPageLink-NavLink"]:hover {border-color:var(--nv-muted);}
.st-key-nvnext [data-testid="stPageLink-NavLink"] p {font-weight:600; font-size:14px; color:var(--nv-ink);}
.st-key-nvnext {margin-top:14px;}

/* ── 左边栏 ── */
section[data-testid="stSidebar"] {border-right:0;}
[data-testid="stSidebarUserContent"] {padding-top:.4rem;}
[data-testid="stSidebarUserContent"] > div > [data-testid="stVerticalBlock"] {gap:2px;}
/* Streamlit 默认给侧栏链接上下各 -6px 外边距，高亮框会压到上下两行 → 清掉 */
[data-testid="stSidebar"] [class*="st-key-nvnav_"] [data-testid="stElementContainer"] {margin:0 !important;}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] {display:flex; align-items:flex-start; gap:11px; padding:5px 10px; border-radius:8px; margin:0;
  color:var(--nv-sink); background:none;}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]:hover {background:var(--nv-shover);}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] p {font-size:13.5px; line-height:1.35; color:inherit; white-space:normal;}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] p span {font-size:11.5px !important; color:var(--nv-smuted); font-weight:400;}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] [data-testid="stIconMaterial"] {font-size:18px; color:inherit; margin-top:1px;}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] > span:last-of-type {flex:1; min-width:0;}
.nv-sprog {margin:12px 10px 0 10px; font-size:12px; color:var(--nv-smuted); display:flex; justify-content:space-between;}
.nv-sbar {height:4px; background:var(--nv-sline); border-radius:9px; margin:6px 10px 2px 10px; overflow:hidden;}
.nv-sbar i {display:block; height:100%; background:var(--nv-sacc); border-radius:9px;}
.nv-grp {display:flex; justify-content:space-between; align-items:baseline; margin:14px 10px 2px 10px; font-size:11px; letter-spacing:.12em;
  color:var(--nv-smuted); font-weight:700;}
.nv-grp span {font-weight:500; letter-spacing:0; font-size:11.5px;}
.nv-sdiv {border-top:1px solid var(--nv-sline); margin:12px 0 8px 0;}
.nv-ver {font-size:11px; color:var(--nv-smuted); opacity:.75; margin:14px 2px 0 2px;}
.nv-me {display:flex; align-items:center; gap:10px; font-size:13px; color:var(--nv-sink);}
.nv-me i {width:28px; height:28px; border-radius:50%; background:var(--nv-son); color:#fff; display:grid; place-items:center; font-style:normal; font-weight:700; font-size:12px; flex:none;}
.nv-me small {display:block; font-size:11.5px; color:var(--nv-smuted);}
.nv-lark {display:block; text-align:center; padding:8px; border-radius:9px; background:#fff; color:var(--nv-sbg) !important; text-decoration:none !important; font-weight:600; font-size:13.5px;}
.nv-lark2 {text-align:center; font-size:11.5px; margin-top:6px; color:var(--nv-smuted);} .nv-lark2 a {color:inherit !important;}

/* ── Streamlit 自带控件，统一成同一套 ── */
h2 {font-size:19px !important; font-weight:700 !important;} h3 {font-size:19px !important; font-weight:700 !important; padding-top:1.1rem !important;}
h4 {font-size:16px !important; font-weight:700 !important;}
.stButton button, .stDownloadButton button, [data-testid="stLinkButton"] a {border-radius:9px; font-weight:600;}
[data-testid="stExpander"] details {background:#fff; border-radius:12px; border-color:var(--nv-line2);}
[data-testid="stFileUploaderDropzone"] {background:#fff; background-image:none !important; border:1.5px dashed #DDB9C5; border-radius:14px; padding:14px 16px;}
[data-testid="stDataFrame"] {border:1px solid var(--nv-line2); border-radius:10px; overflow:hidden;}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {background:#fff; border-radius:14px;}
[data-testid="stAlert"] {border-radius:12px;}
[data-testid="stMetric"] {background:#fff; border:1px solid var(--nv-line2); border-radius:14px; padding:10px 16px;}
[data-testid="stMetricValue"] {font-size:19px; font-weight:600;} [data-testid="stMetricLabel"] p {font-size:12.5px; color:var(--nv-muted);}
hr {border-color:var(--nv-line2) !important;}
/* 沿用旧名字的小零件 */
.nv-crumb {font-size:12.5px; color:var(--nv-muted);} .nv-crumb b {font-weight:400;}
.nv-title .t {font-family:var(--nv-serif); font-size:28px; font-weight:600; color:var(--nv-ink);}
.nv-chip {display:inline-block; padding:1px 9px; border-radius:99px; font-size:12px; font-weight:700; white-space:nowrap;}
.nv-ok {background:var(--nv-okbg); color:var(--nv-ok);} .nv-warn {background:var(--nv-warnbg); color:var(--nv-warn);}
.nv-bad {background:#FDECEA; color:var(--nv-bad);} .nv-idle, .nv-info {background:var(--nv-chip); color:var(--nv-muted);}
.nv-hint {font-size:12.5px; color:var(--nv-muted); margin:-2px 0 6px 0; line-height:1.6;} .nv-hint b {color:var(--nv-ink); font-weight:600;}
.nv-flabel {font-size:14px; font-weight:600; color:var(--nv-ink); margin-bottom:2px;}
.nv-sec {font-size:19px; font-weight:700; color:var(--nv-ink); margin:26px 0 10px 0;}
.nv-alert {padding:12px 16px; border-radius:12px; margin-bottom:8px; border:1px solid var(--nv-line2); background:#fff;}
.nv-alert .t {font-weight:600; font-size:14px; color:var(--nv-ink);} .nv-alert .d {font-size:12.5px; color:var(--nv-muted); margin-top:2px;}
@media (max-width:1100px){:root{--nv-pw:340px;--nv-pw2:290px}}

/* ── 12-16 改版：数字卡、状态标签、上传框中文、首页进度条 ── */
.nv-kcards {display:flex; gap:10px; flex-wrap:wrap; margin:8px 0 6px 0;}
.nv-kc {flex:1; min-width:110px; background:#fff; border:1px solid var(--nv-line2); border-radius:12px; padding:10px 14px;}
.nv-kc b {display:block; font-size:24px; font-weight:700; line-height:1.25; color:var(--nv-ink);}
.nv-kc span {font-size:12.5px; color:var(--nv-muted);}
.nv-kc.warn {background:var(--nv-warnbg); border-color:#F3D9A8;} .nv-kc.warn b {color:var(--nv-warn);}
.nv-kc.bad {background:#FDECEA; border-color:#F3B4AE;} .nv-kc.bad b {color:var(--nv-bad);}
.nv-kc.ok b {color:var(--nv-ok);}
.nv-pill {display:inline-block; font-size:12px; font-weight:700; padding:3px 11px; border-radius:99px; white-space:nowrap; margin-right:10px;}
.nv-pill.ok {background:var(--nv-okbg); color:var(--nv-ok);} .nv-pill.warn {background:var(--nv-warnbg); color:var(--nv-warn);}
.nv-pill.bad {background:var(--nv-bad); color:#fff;} .nv-pill.idle {background:var(--nv-chip); color:var(--nv-muted);}
.nv-pill.go {background:var(--nv-tint); color:var(--nv-accent);}
.st-key-nvpill {margin:2px 0 -6px 0;}
.st-key-nvpill .nv-pill {margin:0;}
/* 上传框：英文改中文 */
[data-testid="stFileUploaderDropzone"] button [data-testid="stMarkdownContainer"] p {font-size:0 !important;}
[data-testid="stFileUploaderDropzone"] button [data-testid="stMarkdownContainer"] p::after {content:"选择文件"; font-size:14px; font-weight:600;}
[data-testid="stFileUploaderDropzoneInstructions"] span {font-size:0 !important;}
[data-testid="stFileUploaderDropzoneInstructions"] span::after {content:"把文件拖到这里，或点左边「选择文件」"; font-size:13px; color:var(--nv-muted);}
.nv-fs {background:#fff; border:1px solid var(--nv-line2); border-radius:12px; padding:10px 14px; margin:8px 0;}
.nv-fsh {display:flex; align-items:center; gap:8px; font-size:12.5px; color:var(--nv-muted); margin-bottom:6px;}
.nv-fsh b {color:var(--nv-ink); font-size:14px;} .nv-fsh .nv-pill {margin:0 0 0 4px;}
.nv-fcs {display:flex; flex-wrap:wrap; gap:6px;}
.nv-fc {font-size:12.5px; padding:3px 10px; border-radius:99px; border:1px solid var(--nv-line2); white-space:nowrap;}
.nv-fc i {font-style:normal; margin-left:6px; opacity:.7; font-size:11.5px;}
.nv-fc.ok {background:var(--nv-okbg); border-color:#BFE3CE; color:var(--nv-ok);}
.nv-fc.miss {background:var(--nv-warnbg); border:1px dashed #E6B766; color:var(--nv-warn); font-weight:600;}
.nv-dayline {font-size:12.5px; color:var(--nv-muted); padding-bottom:10px;} .nv-dayline b {color:var(--nv-ink);}
/* 提示框：不再用 Streamlit 默认的蓝/黄/绿大色块，统一成白底 + 左边一道色条 */
[data-testid="stAlertContainer"] {border-radius:10px !important; border:1px solid var(--nv-line2) !important; background:#fff !important;
  padding:10px 14px !important; color:var(--nv-ink) !important;}
[data-testid="stAlertContainer"] p {font-size:13.5px; line-height:1.6; color:var(--nv-ink) !important;}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) {border-left:4px solid var(--nv-sacc) !important;}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) {border-left:4px solid #E9A23B !important; background:#FFFAF0 !important;}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) {border-left:4px solid var(--nv-bad) !important; background:#FFF6F5 !important;}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) {border-left:4px solid var(--nv-ok) !important; background:#F4FBF7 !important;}
[data-testid="stAlertContainer"] [data-testid="stAlertDynamicIcon"] {display:none;}
/* 首页：今天的 9 步 */
.nv-steps {display:grid; grid-template-columns:repeat(9,1fr); gap:5px; margin:16px 0 4px 0;}
.nv-st {background:#fff; border:1px solid var(--nv-line2); border-radius:10px; padding:6px 3px; text-align:center;
  font-size:11.5px; word-break:keep-all; color:var(--nv-muted); line-height:1.35;}
.nv-st i {display:block; font-style:normal; font-size:11px; margin-bottom:1px; opacity:.8;}
.nv-st.ok {background:var(--nv-okbg); border-color:#BFE3CE; color:var(--nv-ok);}
.nv-st.warn {background:var(--nv-warnbg); border-color:#F3D9A8; color:var(--nv-warn);}
.nv-st.bad {background:#FDECEA; border-color:#F3B4AE; color:var(--nv-bad);}
.nv-st.now {border:2px solid var(--nv-accent); color:var(--nv-accent); font-weight:700; padding:6px 7px;}
.nv-fine {font-size:12.5px; color:var(--nv-muted); padding:10px 4px;}
</style>
"""

NAV_ICON = {"今日工作台": ":material/home:", "TK 拣货单": ":material/format_list_bulleted:", "B4 赠品标注": ":material/redeem:",
            "达人换货标注": ":material/swap_horiz:",
            "独立站拣货单": ":material/shopping_bag:", "水单": ":material/water_drop:", "① 库存扣减中心": ":material/inventory_2:",
            "B 链库存扣减": ":material/home_repair_service:", "Bundle 库存扣减": ":material/redeem:", "② TK 后台库存上传": ":material/cloud_upload:",
            "③ 独立站库存上传": ":material/storefront:", "新款拣货程序更新": ":material/auto_awesome:", "链接排序": ":material/sort:", "促销巡检": ":material/sell:",
            "运行记录": ":material/history:", "设置": ":material/settings:"}
NAV_GROUPS = [("订单履约", STEP_ORDER[:5]), ("库存", STEP_ORDER[5:])]


def esc(text) -> str:
    """放进自己拼的 HTML 里用：转义，去掉换行（st.markdown 里空行会把 HTML 打断），$ 不让它变成公式。"""
    import html as _h
    return re.sub(r"\s*\n\s*", " ", _h.escape(str(text))).replace("$", "&#36;")


def mi(name, cls=""):
    """细线小图标（Streamlit 自带的 Material Symbols 字体）。"""
    return f"<span class='nv-mi {cls}'>{name}</span>"


def _css_str(s):
    return str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("<", "‹")


def kpis(items):
    """结果区最上面一排数字卡：几个数一眼看完。items: [(数字, 说明, 语气)]，语气 = ''/'ok'/'warn'/'bad'。
    颜色只有三种含义：绿 正常 / 橙 要核对 / 红 不能用。"""
    parts = []
    for it in items:
        v, label, tone = (list(it) + [""])[:3]
        parts.append(f"<div class='nv-kc {tone if tone in ('ok', 'warn', 'bad') else ''}'><b>{v}</b><span>{label}</span></div>")
    st.markdown("<div class='nv-kcards'>" + "".join(parts) + "</div>", unsafe_allow_html=True)


def action_card(title, desc_html=""):
    """结果区的主操作说明（下面紧跟按钮）。"""
    title = re.sub(r"^[^\w（(「【①-⑳]+\s*", "", str(title))      # 开头的 emoji 不要了
    st.markdown(f"<div class='nv-action'><div class='t'>{title}</div>"
                + (f"<div class='d'>{desc_html}</div>" if desc_html else "") + "</div>", unsafe_allow_html=True)


def copy_button(text: str, label: str, key: str = "", primary: bool = False):
    """真正能用的复制按钮。st.markdown 里的 <button onclick> 会被 Streamlit 去掉，所以用组件。
    primary=True 是粉底主按钮（这一页最主要的操作），否则是白底次按钮。"""
    import json
    import streamlit.components.v1 as components
    label = re.sub(r"^[^\w（(「【]+\s*", "", str(label))
    bg, fg, bd = ("#B4305F", "#fff", "#B4305F") if primary else ("#fff", "#2B2024", "#E7D2D9")
    components.html(f"""
<style>html,body{{margin:0;padding:0;overflow:hidden}}</style>
<button id="b" style="width:100%;height:40px;border:1px solid {bd};border-radius:9px;background:{bg};color:{fg};
 font:600 14px -apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;cursor:pointer">{label}</button>
<script>
const t = {json.dumps(text)};
const b = document.getElementById('b');
b.onclick = async () => {{
  let ok = false;
  try {{ await navigator.clipboard.writeText(t); ok = true; }} catch (e) {{
    const a = document.createElement('textarea'); a.value = t; document.body.appendChild(a); a.select();
    try {{ ok = document.execCommand('copy'); }} catch (e2) {{}} a.remove();
  }}
  b.textContent = ok ? '已复制，去表格里粘贴' : '复制失败，请展开下面手动复制';
  b.style.background = ok ? '#1F7A4D' : '#B42318'; b.style.borderColor = b.style.background; b.style.color = '#fff';
  setTimeout(() => {{ b.textContent = {json.dumps(label)}; b.style.background = '{bg}'; b.style.borderColor = '{bd}'; b.style.color = '{fg}'; }}, 3000);
}};
</script><!-- {key} -->""", height=40)


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def chip(text, kind="idle"):
    return f"<span class='nv-chip nv-{kind}'>{text}</span>"


def hint(html_text, fold=None):
    """灰色小字说明。fold=None：太长的（>70 个字）自动折成「说明」，点开才看；fold=False：一定直接显示
    （放结果相关的、要对一下的提醒）；fold=True：一定折叠。"""
    plain = re.sub(r"<[^>]+>", "", str(html_text))
    if fold is None:
        fold = len(plain) > 70
    if fold:
        with st.expander("规则说明（点开看）", expanded=False):
            st.markdown(f"<div class='nv-hint' style='margin:0'>{html_text}</div>", unsafe_allow_html=True)
    else:
        st.markdown(f"<div class='nv-hint'>{html_text}</div>", unsafe_allow_html=True)


def file_strip(rows, title="这次用到的文件"):
    """紧凑的文件状态：缺的排前面用橙色标出来，已有的用绿色小标签（鼠标放上去看文件名）。
    rows: [{"表": 名字, "状态": "✓ 已有"/"○ 还没有", "文件": 文件名, "时间": "09:15", "谁": 名字}]"""
    have = [r for r in rows if str(r.get("状态", "")).startswith("✓")]
    miss = [r for r in rows if r not in have]
    chips = [f"<span class='nv-fc miss'>缺　{esc(r['表'])}</span>" for r in miss]
    chips += [f"<span class='nv-fc ok' title='{esc(r.get('文件', ''))}'>{esc(r['表'])}<i>{esc(r.get('时间', ''))}</i></span>" for r in have]
    tone = "ok" if not miss else "warn"
    head = (f"<span class='nv-pill {tone}'>{len(have)} / {len(rows)} 份</span>"
            + ("全部齐了" if not miss else f"还缺 {len(miss)} 份（没有的话那部分就没算）"))
    st.markdown(f"<div class='nv-fs'><div class='nv-fsh'><b>{esc(title)}</b>{head}</div><div class='nv-fcs'>{''.join(chips)}</div></div>",
                unsafe_allow_html=True)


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
# 12-07：服务器重启会清空本地文件，所以运行记录 / 对账数 / 今日文件 / 设置都另存一份到 Lark（nv_store），
# 程序重启后第一次打开时从 Lark 读回来。Lark 连不上时退回读本地（和以前一样）。
@st.cache_resource(show_spinner="正在从 Lark 读回今天的文件和运行记录…")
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
    files = {}
    if nv_store.enabled():
        try:
            lark_log = nv_store.load_runlog()
            if len(lark_log) >= len(log):
                log = lark_log
        except Exception as e:  # noqa: BLE001
            nv_store._mark(False, str(e)[:300])
        try:
            days = [(now_la() - pd.Timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
            for d, v in nv_store.load_metrics(days).items():
                for tool, m in v.items():
                    mets.setdefault(d, {}).setdefault(tool, {}).update(m)
        except Exception as e:  # noqa: BLE001
            nv_store._mark(False, str(e)[:300])
        try:
            for e in nv_store.load_files(now_la().strftime("%Y-%m-%d")):
                if e["kind"] in LARK_TABLE_KINDS:
                    e["df"] = _csv_df(e["raw"])
                e["at"] = e["at"].astimezone(LA)
                lst = files.setdefault(e["kind"], [])
                if all(x["md5"] != e["md5"] for x in lst):
                    lst.append(e)
            for k in files:
                files[k] = files[k][-20:]
        except Exception as e:  # noqa: BLE001
            nv_store._mark(False, str(e)[:300])
    return {"runlog": log[-3000:], "files": files, "metrics": mets}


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
                if "Order Amount" in ss and "Created Time" in ss:
                    return "TikTok 订单表"
                if "Seller SKU" in ss or "warehouse_quantity" in ss:
                    return "TikTok 库存模板"
            except Exception:  # noqa: BLE001
                pass
            df = pd.read_excel(io.BytesIO(raw), dtype=str, nrows=5)
        else:
            df = _csv_df(raw)
        if df is None:
            return ""
        import gift_rules
        if gift_rules.is_order_export(df.columns):
            return "TikTok 订单表"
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
        nv_store.save_file(e)          # 另存一份到 Lark，重启不丢
    # 12-10 Bundle：① 的库存和 TikTok List 谁先存都行，两样齐了就自动出一份含 Bundle 扣减的库存（见 bundle_rules.auto_sync）
    if kind in ("核算后库存", "TikTok List") and not (meta or {}).get("bundle"):
        try:
            import bundle_rules
            bundle_rules.auto_sync(sys.modules[__name__])
        except Exception:  # noqa: BLE001
            pass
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


ACCEPTS_AS = {"新款明细": {"产品图册"},          # 这个输入框也收哪些「长得像别的」的文件
              "达人单 Slip": {"TikTok Slip"}}    # 达人单 slip 和顾客 slip 长得一样，在达人换货页传的就按达人单收
ACCEPTS_COLS = {"新款明细": {"SKU", "款式英文名称"}, "达人单 Slip": set()}  # 前提：必须有这些列


def _cols(raw):
    try:
        df = _csv_df(raw)
        return {str(c).strip() for c in df.columns} if df is not None else set()
    except Exception:  # noqa: BLE001
        return set()


def file_input(kinds, label, key, types=None, optional=False, auto=True):
    """文件输入框：今天已有的文件直接用（可换），没有才让传。返回 HubFile 或 None。
    kinds: 可接受的文件种类（按优先顺序）；也接受单个字符串。

    放在哪：今天已经有这份文件 → 选择框收进右边「这一步用的文件」栏（点右上角文件夹图标打开），
    页面上只在结果卡里写一句「用了几份文件」；今天还没有 → 上传框留在页面中间。"""
    kinds = [kinds] if isinstance(kinds, str) else list(kinds)
    cands = [e for k in kinds for e in files_today(k)]
    panel = st.session_state.get("_nv_fpanel")
    # 进右边栏的：今天已有的；可选、今天还没有的（不占页面中间的位置，文件夹图标上有数字提醒）
    box = panel if (panel is not None and auto and (cands or optional)) else st.container()
    with box:
        f = _file_input(kinds, cands, label, key, types, optional, auto)
    if f is not None:
        e = getattr(f, "entry", None)
        st.session_state.setdefault("_nv_used", []).append(
            (re.sub(r"（.*?）", "", label), describe(e) if e else getattr(f, "name", "")))
    return f


def _file_input(kinds, cands, label, key, types, optional, auto):
    users = []
    for k in kinds:
        users += [u for u in FILE_KINDS.get(k, {}).get("users", []) if u not in users]
    here = st.session_state.get("nv_page_title", "")
    others = [u for u in users if u != here]
    opt = " <span style='font-weight:400;color:#7B6A70'>（可选）</span>" if optional else ""
    st.markdown(f"<div class='nv-flabel'>{label}{opt}</div>", unsafe_allow_html=True)
    UP = "传一份新的…"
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
            msg = f"今天已有，直接用。" + (f"这份也给 <b>{'、'.join(others)}</b> 用。" if others else "")
            if k == "核算后库存":
                msg = "用 ① 库存扣减中心刚算好的结果。<b>记得也把它粘回 Lark 库存表</b>。"
                if cands[pick]["meta"].get("bundle"):
                    msg = "用 ① 算好的结果，<b>已经扣过 Bundle</b>（① 页一键复制的就是这一份）。"
            if k == "B链核算后库存":
                msg = "用「B 链库存扣减」刚算好的结果。<b>记得也把它粘回 Lark 的 B 链库存表</b>。"
            hint(msg)
            return chosen
    f = st.file_uploader(label, type=types, key=key, label_visibility="collapsed")
    how = FILE_KINDS.get(kinds[0], {}).get("how", "")
    if f is None:
        hint((f"从哪来：{how}。" if how else "") + (f"传一次，<b>{'、'.join(others)}</b> 也会自动用。" if others else ""), fold=False)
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


# ───────────────────────── 今天做到哪一步 ─────────────────────────
def step_state(title, log=None):
    """这一步今天最后一次运行的记录；没跑过是 None。"""
    log = runlog(today()) if log is None else log
    tools = PAGE_META[title]["tools"]
    hits = [e for e in log if e["tool"] in tools]
    return hits[-1] if hits else None


def needs_status(title):
    """这一页要的每份文件：[(名字, 今天最新那份 或 None, 从哪来)]。"""
    out = []
    for need in PAGE_META.get(title, {}).get("needs", []):
        alts = need.split("|")
        e = next((latest(a) for a in alts if latest(a)), None)
        k = e["kind"] if e else alts[-1]
        out.append((FILE_KINDS.get(k, {}).get("short", k), e, FILE_KINDS.get(alts[-1], {}).get("how", "")))
    return out


# ───────────────────────── 左边栏 ─────────────────────────
def sidebar(pages, current):
    """8 步分两组；每步下面写几点、谁做的；右边是状态（✓ / 几项要核对 / 接下来）。"""
    log = runlog(today())
    states = {t: step_state(t, log) for t in STEP_ORDER}
    nxt = next((t for t in STEP_ORDER if not states[t]), None)
    n_done = sum(1 for t in STEP_ORDER if states[t])
    css = []
    mark_base = "margin-left:auto;flex:none;margin-top:1px;font-size:11px;font-weight:700;"

    def link(title, k, sub=""):
        if title not in pages:
            return
        sub = str(sub).replace("[", "［").replace("]", "］")
        with st.container(key=f"nvnav_{k}"):
            st.page_link(pages[title], label=f"{title}  \n:small[{sub}]" if sub else title, icon=NAV_ICON.get(title))
        if title == current:
            css.append(f".st-key-nvnav_{k} a{{background:var(--nv-son) !important;color:#fff !important}}"
                       f".st-key-nvnav_{k} a p{{font-weight:700}}.st-key-nvnav_{k} a p span{{color:inherit !important;opacity:.72}}")

    with st.sidebar:
        link("今日工作台", "home")
        now = now_la()
        st.markdown(f"<div class='nv-sprog'><span>{now:%m/%d} 周{'一二三四五六日'[now.weekday()]} · 洛杉矶 {now:%H:%M}</span>"
                    f"<span>{n_done} / {len(STEP_ORDER)}</span></div>"
                    f"<div class='nv-sbar'><i style='width:{100 * n_done // len(STEP_ORDER)}%'></i></div>", unsafe_allow_html=True)
        for gname, titles in NAV_GROUPS:
            g_done = sum(1 for t in titles if states[t])
            st.markdown(f"<div class='nv-grp'>{gname}<span>做完 {g_done} / {len(titles)}</span></div>", unsafe_allow_html=True)
            for t in titles:
                k, e = STEP_ORDER.index(t), states[t]
                if e:
                    sub = f"{e['ts'][11:16]} · {e['who']}"
                    if e["status"] == "ok":
                        css.append(f'.st-key-nvnav_{k} a::after{{content:"✓";{mark_base}font-size:14px;color:var(--nv-sok)}}')
                    else:
                        n = "!" if e["status"] == "bad" else str(e.get("n_check") or "!")
                        bg = "#D9534F" if e["status"] == "bad" else "#E9A23B"
                        css.append(f'.st-key-nvnav_{k} a::after{{content:"{_css_str(n)}";{mark_base}min-width:18px;height:18px;'
                                   f'border-radius:9px;background:{bg};color:#fff;display:grid;place-items:center;padding:0 5px}}')
                elif t == nxt:
                    miss = [n for n, have, _ in needs_status(t) if not have]
                    sub = ("文件齐了，可以做" if not miss else f"还缺 {miss[0]}" if len(miss) == 1 and len(miss[0]) <= 18
                           else f"还缺 {len(miss)} 份文件")   # 太长会折成两行，把下面的行往下推
                    css.append(f'.st-key-nvnav_{k} a::after{{content:"接下来";{mark_base}color:var(--nv-sacc)}}')
                else:
                    sub = "还没做"
                    if t != current:
                        css.append(f".st-key-nvnav_{k} a{{color:var(--nv-smuted) !important}}")
                link(t, k, sub)
        _keys = {"Bundle 库存扣减": "bundle", "新款拣货程序更新": "new", "链接排序": "sort", "促销巡检": "promo", "运行记录": "log", "设置": "set"}
        st.markdown("<div class='nv-sdiv'></div><div class='nv-grp'>每周 / 不定期<span></span></div>", unsafe_allow_html=True)
        for t in ("Bundle 库存扣减", "链接排序", "促销巡检", "新款拣货程序更新"):
            link(t, _keys[t])
        st.markdown("<div class='nv-sdiv'></div><div class='nv-grp'>系统<span></span></div>", unsafe_allow_html=True)
        for t in ("运行记录", "设置"):
            link(t, _keys[t])
        st.markdown("<div class='nv-sdiv'></div><style>" + "".join(css) + "</style>", unsafe_allow_html=True)


@st.cache_resource
def app_version() -> str:
    """线上跑的是哪一版：每次发布时写进 version.txt；没有就看 git 最后一次提交时间。"""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "version.txt"), encoding="utf-8") as f:
            v = f.read().strip()
            if v:
                return v
    except Exception:  # noqa: BLE001
        pass
    try:
        import subprocess
        ts = subprocess.run(["git", "log", "-1", "--format=%ct"], cwd=here, capture_output=True, text=True,
                            timeout=5).stdout.strip()
        if ts:
            return datetime.fromtimestamp(int(ts), LA).strftime("%m/%d %H:%M")
    except Exception:  # noqa: BLE001
        pass
    return "本地版本"


def version_footer():
    """左边栏最下面一行小字：版本。用来确认线上是不是最新版。"""
    with st.sidebar:
        st.markdown(f"<div class='nv-ver'>版本 {esc(app_version())}</div>", unsafe_allow_html=True)


# ───────────────────────── 页头 ─────────────────────────
def _panel_head(title, close_for, extra=""):
    return (f"<div class='nv-ph'>{title}" + (f"<span class='nv-s'>{extra}</span>" if extra else "")
            + f"<span class='sp'></span><label class='nv-x' for='{close_for}' title='收起'>{mi('close')}</label></div>")


def _status_pill(title):
    """页头右上角的状态标签：今天这一步做没做、有没有问题。"""
    e = step_state(title) if title in STEP_ORDER else None
    if not e:
        return "<span class='nv-pill idle'>今天还没做</span>" if title in STEP_ORDER else ""
    hm = f"{e['ts'][11:16]} · {esc(e['who'])}"
    if e["status"] == "bad":
        return f"<span class='nv-pill bad'>结果不能直接用 · {hm}</span>"
    if e["status"] == "warn":
        return f"<span class='nv-pill warn'>{e.get('n_check') or ''} 项要核对 · {hm}</span>"
    return f"<span class='nv-pill ok'>已完成 · {hm}</span>"


def page_header(title, pages):
    """每个程序页最上面：小字（第几步）+ 标题 + 右上角两个图标开关（文件 / 说明）。
    右边的两栏在这里建好：文件栏是 Streamlit 容器（file_input 的选择框会放进去），说明栏是纯 HTML。"""
    st.session_state["nv_page_title"] = title
    st.session_state["_nvr_n"] = 0
    st.session_state["_nv_used"] = []
    st.session_state["_nv_fpanel"] = None
    meta = PAGE_META.get(title)
    if not meta:
        return
    no = step_no(title)
    needs = needs_status(title)
    n_miss = sum(1 for _, e, _ in needs if not e)
    crumb = f"{esc(meta['section'])} · 第 {no} 步，共 {len(STEP_ORDER)} 步" if no else esc(meta["section"])
    bd = f"<span class='bd'>{n_miss}</span>" if n_miss else ""
    st.markdown(
        "<input class='nv-r' type='radio' name='nvp' id='nvp-0'><input class='nv-r' type='radio' name='nvp' id='nvp-f'>"
        "<input class='nv-r' type='radio' name='nvp' id='nvp-r'>"
        f"<div class='nv-top'><div class='tt'><div class='nv-crumb'>{crumb}</div><div class='nv-h1'>{esc(title)}</div></div>"
        "<div class='nv-ibg'>"
        f"<label class='nv-ib off' data-p='f' for='nvp-f' title='这一步用的文件'>{mi('folder')}{bd}</label>"
        f"<label class='nv-ib on' data-p='f' for='nvp-0' title='收起'>{mi('folder')}</label>"
        f"<label class='nv-ib off' data-p='r' for='nvp-r' title='这一步的说明'>{mi('menu_book')}</label>"
        f"<label class='nv-ib on' data-p='r' for='nvp-0' title='收起'>{mi('menu_book')}</label>"
        "</div></div>"
        # 说明栏
        "<div class='nv-pn' id='nvpn-r'>" + _panel_head("这一步的说明", "nvp-0")
        + f"<div class='nv-prow'><div class='pt'><b>做完会得到</b><span class='nv-s'>{esc(meta['makes'])}</span></div></div>"
        + (f"<div class='nv-prow'><div class='pt'><b>小提示</b><span class='nv-s'>{esc(meta['tip'])}</span></div></div>" if meta.get("tip") else "")
        + "".join(f"<div class='nv-prow'><div class='pt'><b>{esc(n)}</b><span class='nv-s'>从哪来：{esc(how)}</span></div></div>"
                  for n, _, how in needs if how)
        + "</div>", unsafe_allow_html=True)
    with st.container(key="nvpill"):          # 页头右上角的状态标签：页面跑完再填，才是最新的
        st.session_state["_nv_pill"] = st.empty()
    # 文件栏
    panel = st.container(key="nvpanel_files")
    with panel:
        dot = "<i class='dot'></i>"
        rows = "".join(
            f"<div class='nv-prow'>{mi('check_circle') if e else dot}<div class='pt'><b>{esc(n)}</b>"
            f"<span class='nv-s'>{esc(e['name']) if e else '今天还没有'}</span></div>"
            + (f"<span class='nv-s n'>{e['at']:%H:%M} {esc(e['who'])}</span>" if e else "") + "</div>"
            for n, e, _ in needs)
        st.markdown(_panel_head("这一步用的文件", "nvp-0", f"{len(needs) - n_miss} / {len(needs)} 份") + rows
                    + "<div class='nv-s' style='margin-top:12px'>要换成别的版本，在下面选；今天还没有的，页面中间会有上传框。</div>",
                    unsafe_allow_html=True)
    st.session_state["_nv_fpanel"] = panel


def fill_status_pill(title):
    slot = st.session_state.get("_nv_pill")
    if slot is not None and title in STEP_ORDER:
        slot.markdown(_status_pill(title), unsafe_allow_html=True)


def simple_header(title, crumb="", sub=""):
    """没有步骤的页面（运行记录、设置）用的页头。"""
    st.markdown((f"<div class='nv-crumb'>{esc(crumb)}</div>" if crumb else "") + f"<div class='nv-h1'>{esc(title)}</div>"
                + (f"<div class='nv-sub'>{esc(sub)}</div>" if sub else ""), unsafe_allow_html=True)


def page_footer(title, pages):
    """每个步骤页最下面：下一步。"""
    no = step_no(title)
    nxt = STEP_ORDER[no] if no and no < len(STEP_ORDER) else None
    if nxt and nxt in pages:
        _, c = st.columns([2, 1])
        with c, st.container(key="nvnext"):
            st.page_link(pages[nxt], label=f"下一步：{nxt}", icon=":material/arrow_forward:")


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
        nv_store.save_run(entry)       # 另存一份到 Lark，重启不丢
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
    icon = {"ok": "正常", "warn": "要核对", "bad": "不能直接用"}
    return pd.DataFrame([{"时间(LA)": e["ts"][5:16].replace("T", " "), "谁": e["who"], "程序": e["tool"],
                          "结果": icon[e["status"]] + (f" {e['n_check']} 项" if e["status"] == "warn" else ""),
                          "要核对的事": "；".join(e["titles"][:3])} for e in reversed(entries)])


# ───────────────────────── 跨程序对账用的数 ─────────────────────────
def put_metric(tool, md5, data):
    """对账用的数（哪份文件、多少件），存盘，重启不丢；只留最近 7 天。"""
    with _lock:
        mets = _store()["metrics"]
        mets.setdefault(today(), {}).setdefault(tool, {})[md5] = dict(data, at=now_la().strftime("%H:%M"))
        nv_store.save_metric(today(), tool, md5, mets[today()][tool][md5])   # 另存一份到 Lark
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


@st.cache_data(show_spinner=False, max_entries=400)
def pdf_page_png(pdf_bytes: bytes, page_idx: int, zoom: float = 1.8) -> bytes:
    """预览用：把 PDF 的某一页画成 PNG（同一份 PDF 同一页只画一次）。"""
    import fitz
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        return doc[page_idx].get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).tobytes("png")
    finally:
        doc.close()


def fmt_time(dt) -> str:
    return dt.strftime("%H:%M")
