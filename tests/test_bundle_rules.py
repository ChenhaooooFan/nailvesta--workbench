"""Bundle 链接（Xmas / Cute / Classic）规则的测试：python tests/test_bundle_rules.py
不需要真实订单：slip 用样本里的一页改出来（有样本才跑那部分）。"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import bundle_rules as BR  # noqa: E402

SAMPLES = os.environ.get("NV_SAMPLES", os.path.expanduser("~/Downloads/NailVesta_回归测试样本"))


def test_mapping():
    assert len(BR.SELLER) == 33
    for info in BR.SELLER.values():
        assert len(info["components"]) == 5, info["seller_sku"]
        assert [c["type"] for c in info["components"]] == ["款式"] * 4 + ["固定赠品"]
        sz = BR.size_of(info)
        assert all(c["sku"].endswith("-" + sz) for c in info["components"])
    # 空白 / 大小写 / 折行拼回来 都认
    assert BR.lookup("Xmas A-S") and BR.lookup("XmasA-S") and BR.lookup("xmas  a-s") and BR.lookup("Xmas\nA-S")
    assert BR.lookup("NOF067-S") is None and BR.lookup("") is None
    assert BR.looks_like_bundle("Xmas E-S") and BR.looks_like_bundle("Cute A-XL") and not BR.looks_like_bundle("NOF067-S")


def test_expand_and_settle():
    rows = [{"页码": 1, "Seller SKU": "XmasA-S", "数量": 2, "订单号": ["111"]},
            {"页码": 1, "Seller SKU": "NOF067-S", "数量": 1, "订单号": ["112"]},        # 普通款：不归这里
            {"页码": 2, "Seller SKU": "Xmas B-M", "数量": 1, "订单号": ["113"]},
            {"页码": 2, "Seller SKU": "XmasZ-S", "数量": 1, "订单号": ["114"]}]          # 不认识的 bundle
    moves, orders, unknown = BR.expand_list_rows(rows, "a.pdf")
    assert len(moves) == 10 and len(orders) == 2 and len(unknown) == 1
    gift = [m for m in moves if m["类型"] == "固定赠品" and m["卖家SKU"] == "Xmas A-S"][0]
    assert gift["库存SKU"] == "NPF021-S" and gift["数量"] == 2          # 件数 × 1
    assert sum(o["随机赠品"] for o in orders) == 3
    stock = {"NIF002-S": 30.0, "NPF021-S": 1.0, "NOX044-M": None}
    out = {r["库存SKU编码"]: r for r in BR.settle(stock, moves)}
    assert out["NIF002-S"]["减扣后库存"] == 28
    assert out["NPF021-S"]["减扣后库存"] == -1 and out["NPF021-S"]["备注"].startswith("⚠")
    assert out["NOX044-M"]["减扣后库存"] is None and "不是数字" in out["NOX044-M"]["备注"]
    assert "没有这个 SKU" in out["NPX022-M"]["备注"]


def test_gift_lines():
    import pandas as pd
    hits = [{"info": BR.lookup("Cute A-M"), "qty": 1, "how": "版面"}, {"info": BR.lookup("Classic D-L"), "qty": 2, "how": "版面"}]
    locs = BR.load_locations(pd.DataFrame({"SKU": ["NWF012", "NPJ014-S"], "库位": ["A-02-06", ""]}))
    assert BR.gift_lines(hits, locs) == ["固定赠品：Praline Tigress  M", "库位：A-02-06",
                                         "固定赠品：Snow Pixie  L ×2", "库位：（图册没写库位）", "随机赠送一款 ×3"]
    assert BR.gift_lines(hits[:1], {})[1] == "库位：（图册里没有这款）"
    assert BR.gift_lines(hits[:1])[1] == "库位：（没传图册，库位未知）"


def _slip_with(seller_lines, qty):
    import fitz
    doc = fitz.open(os.path.join(SAMPLES, "tk_slip.pdf"))
    page = doc[0]
    for r in page.search_for("NOF067-S"):
        page.add_redact_annot(r)
    for r in page.search_for("$39.99"):
        pass
    page.apply_redactions()
    y = 98
    for ln in seller_lines:                      # 卖家 SKU 在窄栏里折行
        page.insert_text((156, y), ln, fontsize=6)
        y += 7
    if qty != 1:
        for r in page.search_for("1"):
            if abs(r.x0 - 276) < 3 and abs(r.y0 - 85) < 8:
                page.add_redact_annot(r)
        page.apply_redactions()
        page.insert_text((276, 98), str(qty), fontsize=6)
    return doc.tobytes()


def test_slip_scan():
    if not os.path.exists(os.path.join(SAMPLES, "tk_slip.pdf")):
        print("（没有样本，跳过 slip 部分）")
        return
    import pdfplumber
    pdf = _slip_with(["Xmas", "A-S"], 1)
    with pdfplumber.open(io.BytesIO(pdf)) as p:
        hits = BR.scan_page(p.pages[0])
    assert len(hits) == 1 and hits[0]["info"]["seller_sku"] == "Xmas A-S" and hits[0]["qty"] == 1 and hits[0]["how"] == "版面", hits
    pdf = _slip_with(["Cute B-L"], 3)
    with pdfplumber.open(io.BytesIO(pdf)) as p:
        hits = BR.scan_page(p.pages[0])
    assert len(hits) == 1 and hits[0]["info"]["seller_sku"] == "Cute B-L" and hits[0]["qty"] == 3, hits
    # 真实样本里没有 bundle：一页都不该误报
    with pdfplumber.open(os.path.join(SAMPLES, "tk_slip.pdf")) as p:
        bad = [i + 1 for i, pg in enumerate(p.pages) if BR.scan_page(pg)]
    assert not bad, bad


def _plumb(pdf, i=0):
    import pdfplumber
    with pdfplumber.open(io.BytesIO(pdf)) as p:
        return p.pages[i]


def _edit(fn):
    import fitz
    doc = fitz.open(os.path.join(SAMPLES, "tk_slip.pdf"))
    page = doc[0]
    fn(page)
    return doc.tobytes()


def test_slip_edge_cases():
    if not os.path.exists(os.path.join(SAMPLES, "tk_slip.pdf")):
        return

    def mixed(page):                    # 第 1 行普通款 NOF067-S，再加两行 bundle（一行 qty 2、一行 qty 1，大小写 / 空格不同）
        page.insert_text((156, 113), "cute c-m", fontsize=6)
        page.insert_text((276, 113), "2", fontsize=6)
        page.insert_text((156, 125), "Classic", fontsize=6)
        page.insert_text((156, 132), "D-L", fontsize=6)
        page.insert_text((276, 125), "1", fontsize=6)
    hits = BR.scan_page(_plumb(_edit(mixed)))
    got = sorted((h["info"]["seller_sku"], h["qty"]) for h in hits)
    assert got == [("Classic D-L", 1), ("Cute C-M", 2)], got          # 普通款不误标

    # 同一个 bundle 在两行（不同订单合并成一行时 TikTok 会写在一行；这里是分两行）→ 两条都要有
    def twice(page):
        page.insert_text((156, 113), "Xmas A-S", fontsize=6)
        page.insert_text((276, 113), "1", fontsize=6)
        page.insert_text((156, 125), "Xmas A-S", fontsize=6)
        page.insert_text((276, 125), "1", fontsize=6)
    assert len(BR.scan_page(_plumb(_edit(twice)))) == 2

    # 表头不见了（版面不一样）：退回整页文字，数量按 1，并标记 how != 版面
    def no_header(page):
        for w in ("Seller", "Qty"):
            for r in page.search_for(w):
                page.add_redact_annot(r)
        page.apply_redactions()
        page.insert_text((156, 113), "Xmas", fontsize=6)
        page.insert_text((156, 120), "B-M", fontsize=6)
    hits = BR.scan_page(_plumb(_edit(no_header)))
    assert len(hits) == 1 and hits[0]["info"]["seller_sku"] == "Xmas B-M" and hits[0]["how"] != "版面", hits

    # 商品名写着 BUNDLE 但卖家 SKU 对照表里没有 → scan 读不到，mentions_bundle 要报
    def unknown(page):
        page.insert_text((11, 160), "NailVesta CUTE BUNDLE COLLECTION", fontsize=6)
        page.insert_text((156, 113), "Cute Z-S", fontsize=6)
        page.insert_text((276, 113), "1", fontsize=6)
    pg = _plumb(_edit(unknown))
    assert BR.scan_page(pg) == [] and BR.mentions_bundle(pg)
    assert not BR.mentions_bundle(_plumb(_edit(lambda p: None)))


def test_list_unknown_by_name():
    rows = [{"页码": 1, "商品": "NailVesta CUTE BUNDLE COLLECTION – 100%", "款式(SKU列)": "", "Seller SKU": "SKU-123", "数量": 1, "订单号": ["1"]},
            {"页码": 1, "商品": "NailVesta ACAI BLOOM", "款式(SKU列)": "", "Seller SKU": "NOF027-M", "数量": 1, "订单号": ["2"]}]
    moves, orders, unknown = BR.expand_list_rows(rows)
    assert not moves and len(unknown) == 1 and unknown[0]["Seller SKU"] == "SKU-123"


def test_auto_sync_any_order():
    """① 的库存和 TikTok List 谁先存都行；永远从 ① 原始结果算，不叠加；同样输入只存一次。需要 streamlit。"""
    import pandas as pd
    import nv_core as C
    inv = pd.DataFrame([{"产品名称": "t", "SKU编码": s, "当前库存": "20"} for s in
                        ("NIF002-S", "NOF066-S", "NOJ050-S", "NOF019-S", "NPF021-S")])

    def f1(x):
        d = inv.copy()
        d.loc[d["SKU编码"] == "NIF002-S", "当前库存"] = str(x)
        return d.to_csv(index=False).encode("utf-8-sig")
    fake = {}
    BR.parse_list = lambda raw: fake[raw]

    def L(tag, sku, qty, oid):
        raw = tag.encode()
        fake[raw] = {"expected_total": qty, "rows": [{"页码": 1, "商品": "x", "款式(SKU列)": "", "Seller SKU": sku, "数量": qty, "订单号": [oid]}]}
        return raw

    def st():
        fs = C.files_today("核算后库存")
        d = pd.read_csv(io.BytesIO(fs[0]["raw"]), dtype=str)
        return len(fs), bool(fs[0]["meta"].get("bundle")), d.set_index("SKU编码")["当前库存"].to_dict()
    reset = C._store()["files"].clear
    reset(); C.put_file("TikTok List", "a", L("a", "XmasA-S", 2, "1")); C.put_file("核算后库存", "x", f1(30))      # List 先
    n, b, d = st(); assert b and d["NIF002-S"] == "28" and d["NPF021-S"] == "18", d
    reset(); C.put_file("核算后库存", "x", f1(30)); assert st()[:2] == (1, False)                                  # ① 先，还没 List
    C.put_file("TikTok List", "a", L("a", "XmasA-S", 2, "1")); assert st()[2]["NIF002-S"] == "28"
    C.put_file("核算后库存", "x2", f1(25)); assert st()[2]["NIF002-S"] == "23"                                      # ① 重跑：不叠加
    C.put_file("TikTok List", "b", L("b", "XmasA-S", 1, "2")); assert st()[2]["NIF002-S"] == "22"                  # 又来一批
    n0 = st()[0]; C.put_file("TikTok List", "b", L("b", "XmasA-S", 1, "2")); assert st()[0] == n0                   # 同样的不重复生成
    reset(); C.put_file("TikTok List", "n", L("n", "NOF067-S", 1, "9")); C.put_file("核算后库存", "x", f1(30))    # 没 bundle：什么都不做
    assert st()[:2] == (1, False)
    reset(); C.put_file("TikTok List", "a", L("a", "XmasA-S", 2, "1")); C.put_file("TikTok List", "a2", L("a2", "XmasA-S", 2, "1"))
    C.put_file("核算后库存", "x", f1(30)); assert st()[2]["NIF002-S"] == "28"                                       # 同一单出现在两份 List：只扣一次


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("✓", name)
    print("全部通过")
