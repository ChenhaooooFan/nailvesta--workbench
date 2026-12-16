"""② TK 后台库存上传：Bundle 按最少组件写入 + ① 独立站 slip 非标准 SKU 要核对。python tests/test_bundle_tk_stock.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import bundle_rules as BR  # noqa: E402


def _stock(extra=None):
    st = {}
    for info in BR.SELLER.values():
        for c in info["components"]:
            st[c["sku"].upper()] = 50
    st.update(extra or {})
    return st


def test_min_component():
    info = BR.lookup("Xmas A-S")
    st = _stock({"NOF066-S": 7})
    q, per, miss = BR.sellable_from_stock(info, st)
    assert q == 7 and not miss and len(per) == 5
    # 固定赠品卖完 → Bundle 也卖完（赠品和 4 款同一次扣）
    q, _, _ = BR.sellable_from_stock(info, _stock({"NPF021-S": 0}))
    assert q == 0
    # 负数当 0
    q, _, _ = BR.sellable_from_stock(info, _stock({"NIF002-S": -3}))
    assert q == 0


def test_missing_component_not_guessed():
    info = BR.lookup("Cute A-M")
    st = _stock()
    del st["NOJ045-M"]
    q, _, miss = BR.sellable_from_stock(info, st)
    assert q is None and len(miss) == 1 and "NOJ045-M" in miss[0]


def test_all_45_seller_skus_computable():
    st = _stock()
    for k, info in BR.SELLER.items():
        q, per, miss = BR.sellable_from_stock(info, st)
        assert q == 50 and not miss, (info["seller_sku"], miss)


def test_slip_nonstandard_sku():
    import pandas as pd
    import inv_rules as R
    import nv_parsers
    inv = R.Inventory(pd.DataFrame({"产品名称": ["Berry Merry"], "SKU编码": ["NOX044-M"], "当前库存": ["5"]}), "当前库存")
    fake = {"rows": [
        {"页码": 1, "订单号": "#1", "款名": "Berry Merry", "SKU": "NOX044-M", "尺码": "M", "数量": 1, "客人买了": 1},
        {"页码": 1, "订单号": "#2", "款名": "Berry Merry", "SKU": "NOX44-M", "尺码": "M", "数量": 2, "客人买了": 2},
        {"页码": 1, "订单号": "#3", "款名": "Nail Glue Remover Pen", "SKU": "NRP001", "尺码": "", "数量": 1, "客人买了": 1},
    ], "pages": [{"页码": 1, "订单号": "#1", "slip上件数": 4, "程序识别件数": 4, "没读懂的文字": "", "跨页": False}]}
    orig = nv_parsers.parse_shopify_slip
    R.parse_shopify_slip = lambda raw: fake
    try:
        res, _, fatal = R.rule_backend([], [("s.pdf", b"x")], inv)
    finally:
        R.parse_shopify_slip = orig
    assert not fatal
    assert sum(m["数量"] for m in res.moves) == -1                      # 标准的照扣，其它行不动
    bad = [p for p in res.problems if "不是标准写法" in p["问题"]]
    assert len(bad) == 1 and bad[0]["SKU"] == "NOX44-M" and bad[0]["数量"] == 2
    assert not any(p.get("SKU") == "NRP001" for p in res.problems)      # B 链配件仍是「不用管」


if __name__ == "__main__":
    n = 0
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v()
            n += 1
            print("ok", k)
    print(f"{n} passed")
