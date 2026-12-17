# 满额赠品（送卸甲笔）：放在「B4 赠品标注」页里的可选一段。
#   跟 B4 完全叠加：送笔只看金额，跟 B4 送不送指甲无关。笔的标签贴右上角，B4 贴页面下面，同一份 PDF。
#   规则在 gift_rules.py；活动日期 / 门槛 / 赠品名在页面「满额赠品设置」里改。
import os
from decimal import Decimal

import pandas as pd
import streamlit as st

import gift_rules as G
import nv_core as C

FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "apps", "NotoSansSC-Regular.ttf")


def inputs(order_slot=None):
    """在页面上画：订单表上传框（可选）+ 活动设置。返回 (订单表文件列表, Campaign)。
    order_slot：订单表上传框放在哪（B4 页传一列进来，和产品图册并排）；不传就接着往下画。"""
    import workflow as W
    import archive
    from datetime import date
    rule=W.latest("campaign",archive.events())
    d=G.Campaign()
    if rule:
        cfg=rule["data"]
        d=G.Campaign(start=date.fromisoformat(cfg["start"]),end=date.fromisoformat(cfg["end"]),threshold=Decimal(str(cfg["amount"])))
    with (order_slot if order_slot is not None else st.container()):
        ord_file = C.file_input("TikTok 订单表", "TikTok 订单导出表（满额送笔用；不在活动期可以不传）", key="gp_orders",
                                types=["csv", "xlsx"], optional=True)
    # 12-17：活动已经结束 / 还没开始，标题上写明，免得以为还在进行（判定照旧按日期，不受这句影响）
    _today = C.now_la().date()
    _when = "（已结束，下次活动记得改日期）" if d.end < _today else "（还没开始）" if d.start > _today else ""
    with st.expander(f"满额赠品设置：{d.describe()}{_when}", expanded=False):
        c1, c2, c3, c4 = st.columns(4)
        start = c1.date_input("开始（含）", d.start, key="gp_start")
        end = c2.date_input("结束（含）", d.end, key="gp_end")
        th = c3.number_input("门槛 $（含税不含运费，等于也送）", value=float(d.threshold), step=1.0, format="%.2f", key="gp_th")
        gift = c4.text_input("送什么", d.gift, key="gp_gift")
        more = st.file_uploader("还有别的订单表就一起传（可选，可多份）", type=["csv", "xlsx"],
                                accept_multiple_files=True, key="gp_more")
        C.hint("下一次活动只改这里。日期按洛杉矶时间、TikTok 订单表的 Created Time 算。"
               "订单表的时间范围要盖住这批 slip 的下单日期，多拉几天没关系。")
    files = ([ord_file] if ord_file else []) + list(more or [])
    return files, G.Campaign(start=start, end=end, threshold=Decimal(f"{th:.2f}"), gift=gift.strip() or d.gift)


def plan(pdf_bytes, files, camp, nvr):
    """只做判定，不贴标签（12-10：笔的标签改成跟 B4 赠品放在同一块里，由 B4 页统一贴）。问题写进同一个汇报栏 nvr。
    返回 dict(dec=每单的判定, res=结果表, slip=...) ；订单表读不了 / 已经贴过 → None，汇报栏里说明。"""
    frames = []
    for f in files:
        name = getattr(f, "name", "")
        try:
            df = G.read_table(f.getvalue(), name)
        except Exception as e:  # noqa: BLE001
            nvr.check(f"满额赠品：订单表读不了（{name}），这次没贴笔", str(e), level="bad",
                      fix="从 TikTok 后台重新导出，直接上传，不要用 Excel 另存。")
            continue
        if not G.is_order_export(df.columns):
            nvr.check(f"满额赠品：这份不像 TikTok 订单表（{name}），这次没贴笔",
                      "要有 Order ID、Order Amount、Shipping Fee After Discount、Created Time 这几列。", level="bad",
                      fix="TikTok 后台 → 订单 → 导出（All orders）。")
            continue
        frames.append(df)
    if not frames:
        return None
    try:
        orders = G.parse_orders(frames)
    except ValueError as e:
        nvr.check("满额赠品：订单表少了要用的列，这次没贴笔", str(e), level="bad", fix="导出时不要删列。")
        return None

    slip, _, _ = G.parse_slip(pdf_bytes)
    import fitz
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    already = [i + 1 for i, p in enumerate(doc)
               if any(k in p.get_text() for k in ("满额赠：", "？请核对", "？订单表里没这单"))]
    doc.close()
    if already:
        nvr.check(f"满额赠品：这份 slip 已经贴过笔的标签（第 {'、'.join(map(str, already[:10]))} 页…），这次没再贴",
                  "再贴一次会叠两层。", level="bad", fix="换成没贴过的原始 slip 再跑。")
        return None

    # 12-11：订单表和这批 slip 一单都对不上 → 多半传的是旧的订单表（比如上周给「链接排序」传的那份）。
    #   以前会给每一页都贴「订单表里没这单，请核对」，几十张 slip 全是橙签；现在整批不贴，只在汇报栏说一次。
    hit = [oid for oid in slip if oid in orders]
    if slip and not hit and len(slip) >= 3:
        times = [o.created for o in orders.values() if o.created]
        span = f"这份订单表的下单时间是 {min(times):%m/%d}–{max(times):%m/%d}。" if times else ""
        # 12-11：逐单列出来（slip 第几页、Order ID、买家、slip 上的下单时间），点开这一条就能看到是哪些单对不上
        miss = pd.DataFrame([{"slip页码": "、".join(str(p + 1) for p in so.pages), "Order ID": oid, "买家 Handle": so.buyer,
                              "slip 上的下单时间": f"{so.created:%Y-%m-%d %H:%M}" if so.created else "（slip 上没印）"}
                             for oid, so in slip.items()])
        nvr.check(f"满额赠品：订单表里一单都对不上这批 slip（{len(slip)} 单）→ 这次没贴笔的标签",
                  span + "多半是旧的订单表（比如之前给「链接排序」传的那份），或者不是同一家店的。"
                  "点开看是哪几单；拿其中一个 Order ID 去订单表里搜一下就能确认。", level="bad", detail=miss,
                  fix="活动期内：从 TikTok 后台重新导出盖住这批 slip 下单日期的订单表，在上面「TikTok 订单导出表」换成新的再跑。"
                      "不在活动期：不用管。")
        return None

    dec = G.decide(slip, orders, camp)
    res = G.result_rows(slip, orders, dec)
    show = ["slip页码", "买家 Handle", "Order ID", "下单时间（洛杉矶）", "实付（含税不含运费）", "原因", "同包裹的其它订单"]
    chk = res[res["结论"] == G.CHECK]
    if len(chk):
        nvr.check(f"满额赠品：{len(chk)} 单程序没法定送不送笔，slip 赠品块里贴了橙色「请核对」",
                  "订单表里找不到、同一单几行写得不一样，或者读不到下单时间。",
                  detail=chk[show].reset_index(drop=True),
                  fix="订单表没盖住就重新导出更长的时间段再跑；其它的去 TikTok 后台看这一单，要送就在 slip 上手写。")
    canc = res[res["订单状态"].str.lower().str.contains("cancel")]
    if len(canc):
        nvr.check("slip 里有已取消的订单", "取消的单不送笔，也不该发货。", detail=canc[show].reset_index(drop=True),
                  fix="确认这几单是不是真的不用发。", level="idle")
    n_pens = sum(1 for d in dec.values() if d.verdict == G.SEND and d.label)
    nvr.done(f"满额送{camp.gift}", f"{n_pens} 支（slip 赠品块里蓝色「满额赠：{camp.gift}」；合包的一个包裹送 1 支）")
    others = G.outside_slip(orders, slip, camp)
    if others:
        nvr.info(f"订单表里够送笔、但这批 slip 没有的：{len(others)} 单", "多半是别的批次。最后一批打完对一下，别漏。",
                 detail=pd.DataFrame([{"Order ID": o.oid, "买家 Handle": o.buyer,
                                       "下单时间（洛杉矶）": f"{o.created:%Y-%m-%d %H:%M}",
                                       "实付（含税不含运费）": float(o.paid), "订单状态": o.status} for o in others]))
    return {"dec": dec, "res": res, "slip": slip}


def run(pdf_bytes, files, camp, nvr):
    """旧接口：判定 + 把笔的标签贴在右上角。返回 (新的 pdf bytes, 结果表 或 None)。"""
    p = plan(pdf_bytes, files, camp, nvr)
    if p is None:
        return pdf_bytes, None
    return G.annotate(pdf_bytes, p["slip"], p["dec"], FONT), p["res"]
