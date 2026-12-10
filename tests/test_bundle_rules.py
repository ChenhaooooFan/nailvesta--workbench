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
    hits = [{"info": BR.lookup("Cute A-M"), "qty": 1, "how": "版面"}, {"info": BR.lookup("Classic D-L"), "qty": 2, "how": "版面"}]
    assert BR.gift_lines(hits) == ["固定赠品：Praline Tigress  M", "随机赠送一款", "固定赠品：Snow Pixie  L ×2", "随机赠送一款 ×2"]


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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("✓", name)
    print("全部通过")
