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
    assert len(BR.SELLER) == 45                               # 33 个 bundle + 12 个 CHRISTMAS GIFT BOX
    for info in BR.SELLER.values():
        if info["link"] == BR.GIFTBOX_LINK:
            continue                                          # 另见 test_giftbox_mapping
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


def _row(sku, qty, oids, page=1):
    return {"页码": page, "商品": "x", "款式(SKU列)": "", "Seller SKU": sku, "数量": qty, "订单号": oids}


def test_xmas_box_orders():
    """整单只买 Christmas bundle 才算：任意 Xmas 款 / 尺码 / 件数组合；混了别的商品（普通款、Cute、配件）不算。"""
    rows = [_row("Xmas A-S", 1, ["1", "2"]),            # 订单 1、2 各买 Xmas A-S
            _row("Xmas D-L", 2, ["1", "3"]),            # 订单 1 还买了 D-L；订单 3 买 2 件 D-L
            _row("NOF067-S", 1, ["2"]),                 # 订单 2 混了普通款 → 不算
            _row("Cute A-M", 1, ["4"]),                 # 只买 Cute：不是圣诞
            _row("Xmas B-M", 1, ["5"]), _row("NRP001", 1, ["5"]),   # 订单 5 混了配件 → 不算
            _row("Xmas B-M", 1, ["6"]), _row("Classic A-S", 1, ["6"]),   # 订单 6 混了别的 bundle → 不算
            _row("Xmas C-S", 1, [])]                    # 读不到订单号
    ok, mixed, no_oid = BR.xmas_box_orders(rows)
    assert sorted(ok) == ["1", "3"], ok
    assert ok["1"] == ["Xmas A-S", "Xmas D-L"]
    assert sorted(mixed) == ["2", "5", "6"] and "4" not in ok and "4" not in mixed
    assert len(no_oid) == 1
    # 同一订单分在两份 List（CBT / USPS）里，合起来才看得全
    ok, mixed, _ = BR.xmas_box_orders([_row("Xmas A-S", 1, ["7"], 1), _row("NOF019-M", 1, ["7"], 2)])
    assert not ok and "7" in mixed


def test_rule_xmas_box():
    """B 链库存页：符合的订单每单扣 1 个圣诞礼盒 + 1 支美甲精华笔（件数多也只扣 1 套）。"""
    import bchain_rules as B
    fake = {b"a": {"rows": [_row("Xmas A-S", 3, ["1", "2"]), _row("NOF067-S", 1, ["2"]), _row("Xmas B-L", 1, ["3"])]}}
    res = B.rule_xmas_box([("a.pdf", b"a")], parse_tk=lambda raw: fake[raw])
    got = sorted((m["订单/记录"], m["key"], m["数量"]) for m in res.moves)
    assert got == [("1", "oil_pen", -1), ("1", "xmas_box", -1), ("3", "oil_pen", -1), ("3", "xmas_box", -1)], got
    assert res.picked_rows == 2 and len(res.infos) == 1 and res.infos[0]["订单/记录"] == "2"
    # NF001 自动赠品不算混买
    fake[b"n"] = {"rows": [_row("Xmas C-M", 1, ["7"]), _row("NF001", 1, ["7"]), _row("NF001", 1, ["8"])]}
    res = B.rule_xmas_box([("n.pdf", b"n")], parse_tk=lambda raw: fake[raw])
    assert res.picked_rows == 1 and {m["订单/记录"] for m in res.moves} == {"7"} and not res.infos
    # 同一份 List 传两遍（或两份里有同一单）：订单号去重，不会多扣
    res = B.rule_xmas_box([("a.pdf", b"a"), ("b.pdf", b"a")], parse_tk=lambda raw: fake[raw])
    assert len(res.moves) == 4


def test_xmas_box_catalog():
    import pandas as pd
    import bchain_catalog as BC
    import bchain_rules as B
    # 圣诞礼盒只在 B 链库存表里按名字认；订单 / 水单里的名字不会被当成它
    assert BC.key_by_name("圣诞礼盒") is None and BC.key_by_name("圣诞礼盒", True) == "xmas_box"
    df = pd.DataFrame({"产品英文名": ["Toolkits", "Christmas Gift Box"], "产品名称": ["工具包", "圣诞礼盒"],
                       "SKU编码": ["NVT001", ""], "当前库存": ["100", "50"]})
    inv = B.BChainInventory(df, "当前库存")
    assert inv.row_of["xmas_box"] == 1 and not inv.unknown_rows and "xmas_box" not in inv.missing
    # 12-11：SKU 编码写 NGB001 也认（产品名称随便写）
    df2 = pd.DataFrame({"产品英文名": ["Toolkits", "Gift Box"], "产品名称": ["工具包", "礼盒"],
                        "SKU编码": ["NVT001", "NGB001"], "当前库存": ["100", "50"]})
    inv2 = B.BChainInventory(df2, "当前库存")
    assert inv2.row_of["xmas_box"] == 1 and not inv2.unknown_rows and not inv2.dup_keys
    assert "xmas_box" not in {k for k in B.tk_stock_map(df2)[0]}
    # NGB001 只在库存表里认；订单 / 水单 / 拣货单里出现不会被当成卖出的 B 链商品
    assert BC.keys_in_sku("NGB001") == [] and BC.keys_in_sku("NGB001", True) == ["xmas_box"]
    assert "NGB001" not in BC.ALL_SKUS and "NGB001" not in BC.PICKING_NAMES
    import pandas as pd
    moves = pd.DataFrame([{"key": "xmas_box", "数量": -1}, {"key": "xmas_box", "数量": -1}])
    out = B.settle(inv, moves)
    assert list(out["核算后"]) == [100, 48]
    assert "xmas_box" not in {k for k in B.tk_stock_map(df)[0]} and not any("圣诞" in d["商品"] for d in B.tk_stock_map(df)[1])


class _Page:
    """假的 pdfplumber 页：extract_words() 返回词（text / x0 / x1 / top）。表头 Seller / Qty 在 top=100，商品行从 top=113 起。"""
    height = 800

    def __init__(self, items):
        self._w = [dict(text="Seller", x0=156, x1=180, top=100), dict(text="SKU", x0=182, x1=195, top=100),
                   dict(text="Price", x0=230, x1=250, top=100), dict(text="Qty", x0=276, x1=290, top=100)]
        for i, (sku, qty) in enumerate(items):
            top = 113 + 12 * i
            if sku:
                self._w.append(dict(text=sku, x0=156, x1=200, top=top))
            self._w.append(dict(text=str(qty), x0=276, x1=282, top=top))

    def extract_words(self):
        return self._w


def test_slip_is_xmas_only():
    X = BR.slip_is_xmas_only
    assert BR.read_items(_Page([("XmasA-S", 2)])) == [{"cell": "XmasA-S", "qty": 2}]
    assert X([_Page([("XmasA-S", 1)])]) == "yes"
    assert X([_Page([("XmasA-S", 1), ("XmasD-L", 2)])]) == "yes"          # 多个 Xmas 款
    assert X([_Page([("XmasA-S", 1)]), _Page([("XmasB-M", 1)])]) == "yes"  # 订单跨页
    assert X([_Page([("XmasA-S", 1), ("NOF067-S", 1)])]) == "no"          # 混了普通款
    assert X([_Page([("XmasA-S", 1), ("CuteA-S", 1)])]) == "no"           # 混了别的 bundle
    assert X([_Page([("NOF067-S", 1)])]) == "no" and X([_Page([("CuteA-S", 1)])]) == "no"
    assert X([_Page([("XmasA-S", 1), ("", 1)])]) == "unsure"              # 有一行卖家 SKU 读不到
    # NF001（TikTok 自动弹窗加的免费赠品）不算混买；只有 NF001 没有 Xmas 的不算
    assert X([_Page([("XmasA-S", 1), ("NF001", 1)])]) == "yes" and X([_Page([("NF001", 1)])]) == "no"
    assert X([_Page([("XmasA-S", 1), ("NF001", 1), ("NOF067-S", 1)])]) == "no"
    assert BR.gift_lines([{"info": BR.lookup("Xmas A-S"), "qty": 1, "how": "版面"}])[-1] == BR.RANDOM_GIFT_TEXT   # 原有赠品标注不变
    assert BR.XMAS_BOX_LINES == ["用圣诞礼盒装", "放 1 支美甲精华笔"]
    # 一单跨页：前一页没有 Qty Total，最后一行下面紧跟页脚「Order ID: … Buyer ID: …」，不能拼进卖家 SKU
    p = _Page([("XmasA-S", 1), ("XmasB-M", 1)])
    p._w += [dict(text="Order", x0=150, x1=170, top=150), dict(text="ID:", x0=172, x1=180, top=150),
             dict(text="577726242629718637", x0=182, x1=230, top=150), dict(text="Buyer", x0=160, x1=180, top=162),
             dict(text="ID:", x0=182, x1=190, top=162)]
    assert [it["cell"] for it in BR.read_items(p)] == ["XmasA-S", "XmasB-M"]
    assert X([p, _Page([])]) == "yes"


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


# ───────────────────────── 12-11：CHRISTMAS GIFT BOX 链接 ─────────────────────────
def test_giftbox_mapping():
    """Ava 的对照表：12 个卖家 SKU，每个 = 4 副同尺码指甲 + 卸甲笔 NRP001 + 圣诞礼盒 NGB001；没有随机赠品。"""
    gb = [i for i in BR.SELLER.values() if i["link"] == BR.GIFTBOX_LINK]
    assert len(gb) == 12
    for info in gb:
        sz = BR.size_of(info)
        nails = [c for c in info["components"] if c["type"] == "款式"]
        assert len(nails) == 4 and all(c["sku"].endswith("-" + sz) for c in nails), info["seller_sku"]
        assert [c["sku"] for c in info["components"] if c["type"] == "固定赠品"] == ["NRP001"]
        assert [c["sku"] for c in info["components"] if c["type"] == "包装"] == ["NGB001"]
        assert BR.giftbox_bchain_items(info) == [("remover_pen", 1), ("xmas_box", 1)]
        assert not BR.has_random_gift(info)
    # 重音 / 空白 / 大小写 / 折行
    assert BR.lookup("Ruby Snow-S") is BR.lookup("RUBY SNOW-S") is BR.lookup("Ruby\nSnow-S") is BR.lookup("RubySnow-s")
    assert BR.lookup("Velvet Noël-S") is None                 # 旧对照表的名字，已改成 Ruby Snow
    assert BR.lookup("Classic Red-M")["link"] == BR.GIFTBOX_LINK and BR.lookup("Classic A-M")["link"] != BR.GIFTBOX_LINK
    assert BR.looks_like_bundle("Winter Frost-XL") and BR.looks_like_bundle("Cozy Christmas")
    assert not BR.looks_like_bundle("Classic Red-S")          # 认得出的不算「像」
    assert BR.has_random_gift(BR.lookup("Xmas A-S"))


def test_giftbox_expand():
    """4 副指甲各扣 1 × 件数；卸甲笔、圣诞礼盒不进美甲库存（B 链页扣）；不计随机赠品。"""
    rows = [_row("Classic Red-S", 2, ["1"]), _row("Ruby Snow-L", 1, ["2"]), _row("Xmas A-S", 1, ["3"]),
            {**_row("Winter Frost-XL", 1, ["4"]), "商品": "CHRISTMAS GIFT BOX"},
            {**_row("SKU-9", 1, ["5"]), "商品": "NailVesta Christmas Gift Box"}]
    moves, orders, unknown = BR.expand_list_rows(rows, "a.pdf")
    gb = [m for m in moves if m["链接"] == BR.GIFTBOX_LINK]
    assert sorted((m["库存SKU"], m["数量"]) for m in gb if m["卖家SKU"] == "Classic Red-S") == \
        [("NIF002-S", 2), ("NOJ046-S", 2), ("NPF021-S", 2), ("NPX022-S", 2)]
    assert sorted(m["库存SKU"] for m in gb if m["卖家SKU"] == "Ruby Snow-L") == ["NOF020-L", "NOJ008-L", "NOJ010-L", "NPJ018-L"]
    assert not any(m["库存SKU"] in ("NRP001", "NGB001") for m in moves)
    assert len(gb) == 8                                       # 2 行 × 4 副指甲
    o = {x["卖家SKU"]: x for x in orders}
    assert o["Classic Red-S"]["随机赠品"] == 0 and o["Ruby Snow-L"]["随机赠品"] == 0 and o["Xmas A-S"]["随机赠品"] == 1
    assert o["Classic Red-S"]["固定赠品"].startswith("Remover Pen")
    assert sorted(u["Seller SKU"] for u in unknown) == ["SKU-9", "Winter Frost-XL"]
    out = {r["库存SKU编码"]: r for r in BR.settle({"NOJ046-S": 54.0}, gb)}
    assert out["NOJ046-S"]["减扣后库存"] == 52


def test_giftbox_bchain_pen():
    """B 链库存页：这个链接每卖 1 件扣 1 支卸甲笔 + 1 个圣诞礼盒（× 件数）；同一份 List 两遍 / 同一行两份 List 只扣一次；
    同一订单里卸甲笔自己有一行（rule_backend 已扣）→ 不重复扣；别的链接不扣。"""
    import bchain_rules as B
    fake = {b"a": {"rows": [_row("Classic Red-S", 2, ["1"]), _row("Cozy Christmas-M", 1, ["2"]), _row("Xmas A-S", 1, ["3"]),
                            _row("NOF067-S", 1, ["4"]),
                            _row("Winter Frost-L", 2, ["5"]), _row("NRP001", 1, ["5"]),      # 卸甲笔自己一行：只补扣 1
                            _row("Ruby Snow-M", 1, ["6"]), _row("NGB001", 1, ["6"])]},    # 礼盒自己一行：rule_backend 不扣，这里照扣
            b"b": {"rows": [_row("Cozy Christmas-M", 1, ["2"])]}}
    res = B.rule_giftbox_bchain([("a.pdf", b"a"), ("a2.pdf", b"a"), ("b.pdf", b"b")], parse_tk=lambda raw: fake[raw])
    got = sorted((m["订单/记录"], m["key"], m["数量"]) for m in res.moves)
    assert got == [("1", "remover_pen", -2), ("1", "xmas_box", -2), ("2", "remover_pen", -1), ("2", "xmas_box", -1),
                   ("5", "remover_pen", -1), ("5", "xmas_box", -2), ("6", "remover_pen", -1), ("6", "xmas_box", -1)], got
    assert res.picked_rows == 4 and [i["订单/记录"] for i in res.infos] == ["5"]
    # 和「后台订单」合起来：订单 5 卸甲笔一共扣 2（那一行 1 + 这里 1）
    back = B.rule_backend([("a.pdf", b"a")], [], None, parse_tk=lambda raw: fake[raw])
    pen5 = sum(m["数量"] for r in (back, res) for m in r.moves if m["订单/记录"] == "5" and m["key"] == "remover_pen")
    assert pen5 == -2
    assert not any(m["key"] == "xmas_box" for m in back.moves)


def test_giftbox_no_slip_marks():
    """slip 上不给 CHRISTMAS GIFT BOX 链接标字（Ava 12-11：礼盒和精华笔 TK 会自动弹出，不用标）；也不算「整单只买 Christmas bundle」。"""
    class P:
        def __init__(self, cells):
            self.cells = cells
    orig = BR._scan_page_all
    try:
        BR._scan_page_all = lambda pg: [{"info": BR.lookup(c), "qty": 1, "how": "版面"} for c in pg.cells]
        assert BR.scan_page(P(["Classic Red-S"])) == []
        assert [h["info"]["seller_sku"] for h in BR.scan_page(P(["Classic Red-S", "Xmas A-S"]))] == ["Xmas A-S"]
    finally:
        BR._scan_page_all = orig
    assert not BR.is_xmas("Classic Red-S")
    ok, mixed, _ = BR.xmas_box_orders([_row("Winter Frost-S", 1, ["1"])])
    assert not ok and not mixed


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("✓", name)
    print("全部通过")
