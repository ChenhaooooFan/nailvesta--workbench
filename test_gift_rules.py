"""满额赠品判定的边界测试（不需要真实样本）：python tests/test_gift_rules.py"""
import os
import sys
from datetime import date, datetime
from decimal import Decimal

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import gift_rules as G  # noqa: E402

CAMP = G.Campaign(date(2026, 12, 8), date(2026, 12, 14), Decimal("54.99"), "卸甲笔")


def export(rows):
    cols = ["Order ID", "Order Status", "Seller SKU", "Shipping Fee After Discount", "Taxes", "Order Amount",
            "Created Time", "Buyer Username", "Tracking ID"]
    data = [dict(zip(cols, ["Platform unique order ID.", "", "", "", "", "", "", "", ""]))]   # TikTok 的说明行
    for oid, amt, ship, created, *rest in rows:
        status = rest[0] if rest else "To ship"
        for sku in ("A", "B"):                        # 每单两行商品，金额重复
            data.append({"Order ID": f"{oid}\t", "Order Status": status, "Seller SKU": sku,
                         "Shipping Fee After Discount": ship, "Taxes": "1.00", "Order Amount": amt,
                         "Created Time": created, "Buyer Username": "b", "Tracking ID": ""})
    return pd.DataFrame(data, columns=cols)


def slip_of(oids, tracking=None):
    return {o: G.SlipOrder(o, [i], (tracking or {}).get(o, f"T{i:06d}"), "b", None, i) for i, o in enumerate(oids)}


def run(rows, tracking=None):
    orders = G.parse_orders([export(rows)])
    slip = slip_of([r[0] for r in rows] + ["999999999999999999"], tracking)
    return G.decide(slip, orders, CAMP), orders


def test_rules():
    d, orders = run([
        ("100000000000000001", "60.00", "5.01", "12/08/2026 12:00:00 AM"),        # 54.99 正好 → 送
        ("100000000000000002", "59.99", "5.01", "12/08/2026 12:00:00 AM"),        # 54.98 → 不送
        ("100000000000000003", "99.00", "0.00", "12/07/2026 11:59:59 PM"),        # 活动前 1 秒
        ("100000000000000004", "99.00", "0.00", "12/14/2026 11:59:59 PM"),        # 最后 1 秒 → 送
        ("100000000000000005", "99.00", "0.00", "12/15/2026 12:00:00 AM"),        # 活动后
        ("100000000000000006", "$1,054.99", "1,000.00", "12/10/2026 03:00:00 PM"),  # 运费很高：实付 54.99 → 送
        ("100000000000000007", "80.00", "0.00", "12/10/2026 03:00:00 PM", "Cancelled"),
        ("100000000000000008", "54.99", "", "2026-12-09 10:00:00"),              # 没运费列值 → 按 0
    ])
    v = {k[-1]: x.verdict for k, x in d.items()}
    assert v == {"1": "送", "2": "不送", "3": "不送", "4": "送", "5": "不送", "6": "送", "7": "不送", "8": "送",
                 "9": "待核对"}, v
    assert orders["100000000000000001"].rows == 2
    assert d["100000000000000001"].label == "满额赠：卸甲笔"
    assert d["100000000000000002"].label == ""
    assert d["999999999999999999"].label.endswith("请核对")


def test_missing_order_outside_window_by_slip_time():
    """订单表里没有这单，但 slip 上的下单时间不在活动期 → 不送、不贴「请核对」；在活动期内的照旧请核对。"""
    orders = G.parse_orders([export([("300000000000000001", "60.00", "0", "12/09/2026 10:00:00 AM")])])
    slip = {"300000000000000002": G.SlipOrder("300000000000000002", [0], "T1", "b", datetime(2026, 12, 20, 9), 0),
            "300000000000000003": G.SlipOrder("300000000000000003", [1], "T2", "b", datetime(2026, 12, 10, 9), 1),
            "300000000000000004": G.SlipOrder("300000000000000004", [2], "T3", "b", None, 2)}
    d = G.decide(slip, orders, CAMP)
    assert d["300000000000000002"].verdict == "不送" and d["300000000000000002"].label == ""
    assert d["300000000000000003"].verdict == "待核对" and d["300000000000000003"].label.endswith("请核对")
    assert d["300000000000000004"].verdict == "待核对"


def test_merged_package():
    tr = {"200000000000000001": "SAME1", "200000000000000002": "SAME1"}
    a, b = "200000000000000001", "200000000000000002"
    # 单笔都不够、合计够 → 整个包裹送 1 支，只贴第一单
    d, _ = run([(a, "30.00", "0", "12/09/2026 10:00:00 AM"), (b, "30.00", "0", "12/09/2026 10:00:00 AM")], tr)
    assert d[a].verdict == d[b].verdict == "送" and d[a].label == "满额赠：卸甲笔" and d[b].label == ""
    # 两单都够 → 还是 1 支
    d, _ = run([(a, "60.00", "0", "12/09/2026 10:00:00 AM"), (b, "60.00", "0", "12/09/2026 10:00:00 AM")], tr)
    assert [x.label for x in (d[a], d[b])].count("满额赠：卸甲笔") == 1
    # 合计不够 → 不送
    d, _ = run([(a, "20.00", "0", "12/09/2026 10:00:00 AM"), (b, "30.00", "0", "12/09/2026 10:00:00 AM")], tr)
    assert d[a].verdict == d[b].verdict == "不送"
    # 活动期外 / 取消的单不算进合计
    d, _ = run([(a, "30.00", "0", "12/07/2026 10:00:00 AM"), (b, "30.00", "0", "12/09/2026 10:00:00 AM")], tr)
    assert d[b].verdict == "不送"
    d, _ = run([(a, "30.00", "0", "12/09/2026 10:00:00 AM", "Cancelled"),
                (b, "30.00", "0", "12/09/2026 10:00:00 AM")], tr)
    assert d[b].verdict == "不送"


def test_inconsistent_amount():
    df = export([("300000000000000001", "60.00", "0", "12/09/2026 10:00:00 AM")])
    df.loc[2, "Order Amount"] = "61.00"
    orders = G.parse_orders([df])
    d = G.decide(slip_of(["300000000000000001"]), orders, CAMP)
    assert d["300000000000000001"].verdict == "待核对"
    for col, val in (("Created Time", "12/15/2026 10:00:00 AM"), ("Order Status", "Cancelled")):
        df = export([("300000000000000001", "60.00", "0", "12/09/2026 10:00:00 AM")])
        df.loc[2, col] = val
        d = G.decide(slip_of(["300000000000000001"]), G.parse_orders([df]), CAMP)
        assert d["300000000000000001"].verdict == "待核对", col


def test_annotate_pdf():
    import fitz
    doc = fitz.open()
    for oid in ("400000000000000001", "400000000000000002"):
        p = doc.new_page(width=298, height=420)
        p.insert_text((12, 20), "Packing Slip", fontsize=14)
        p.insert_text((12, 40), f"Order ID: {oid}", fontsize=7)
        p.insert_text((12, 58), "Tracking number: 1Z16GF570305835663", fontsize=7)
        p.insert_text((12, 120), f"Order ID: {oid}", fontsize=7)
        p.insert_text((12, 130), "Buyer ID: someone", fontsize=7)
    raw = doc.tobytes()
    slip, no_oid, n = G.parse_slip(raw)
    assert list(slip) == ["400000000000000001", "400000000000000002"] and not no_oid and n == 2
    assert slip["400000000000000001"].tracking == "1Z16GF570305835663"
    orders = G.parse_orders([export([("400000000000000001", "70.00", "5.00", "12/09/2026 10:00:00 AM"),
                                     ("400000000000000002", "40.00", "5.00", "12/09/2026 10:00:00 AM")])])
    d = G.decide(slip, orders, CAMP)
    font = os.path.join(os.path.dirname(HERE), "apps", "NotoSansSC-Regular.ttf")
    out = fitz.open(stream=G.annotate(raw, slip, d, font), filetype="pdf")
    assert "满额赠：卸甲笔" in out[0].get_text()
    assert "满额赠" not in out[1].get_text()
    xl = G.to_excel(G.result_rows(slip, orders, d), CAMP)
    assert xl[:2] == b"PK"


def test_pen_records_dedupe():
    """送笔记录：同一单重跑 / 多份记录只算一次；只有 SEND 且有标签的才记（合包的一个包裹只 1 支）。"""
    slip = slip_of(["111", "222", "333"])
    dec = {"111": G.Decision("111", G.SEND, "", "满额赠：卸甲笔"), "222": G.Decision("222", G.SEND, "", ""),
           "333": G.Decision("333", G.NO, "", "")}
    raw = G.pen_record(slip, dec)
    assert list(G.pens_from_records([raw, raw])) == ["111"]
    assert G.pens_from_records([G.pen_record(slip, {})]) == {}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("全部通过")


def test_plan_no_match_lists_orders():
    """订单表一单都对不上这批 slip：不贴笔，汇报栏那一条要逐单列出 slip 第几页和 Order ID。"""
    import io as _io
    import fitz
    import gift_ui
    from nv_report import Report
    doc = fitz.open()
    oids = ["400000000000000001", "400000000000000002", "400000000000000003"]
    for i, o in enumerate(oids):
        p = doc.new_page(width=288, height=432)
        p.insert_text((10, 30), f"Order ID: {o}", fontsize=7)
        p.insert_text((10, 40), f"Tracking number: T{i:06d}", fontsize=7)
        p.insert_text((10, 50), f"Buyer ID: buyer{i}", fontsize=7)
    pdf = doc.tobytes()
    raw = export([("100000000000000009", "60.00", "0", "12/09/2026 10:00:00 AM")]).to_csv(index=False).encode()
    f = _io.BytesIO(raw); f.name = "orders.csv"
    nvr = Report("test")
    assert gift_ui.plan(pdf, [f], CAMP, nvr) is None
    item = [c for c in nvr.checks if "一单都对不上" in c.title][0]
    det = item.detail
    assert list(det["Order ID"]) == oids and list(det["slip页码"]) == ["1", "2", "3"], det
