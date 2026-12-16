"""买 4 副且有圣诞款 →「必须送一款圣诞款」的规则测试：python tests/test_xmas_gift_rules.py（不需要真实订单）"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import xmas_gift_rules as XG  # noqa: E402


class _Page:
    """假的 pdfplumber 页：表头 Seller SKU / Price / Qty，商品行 [(卖家SKU, 件数)]。header=False → 版面读不了。"""
    height = 800

    def __init__(self, items, header=True, text=""):
        self._text = text
        self._w = [dict(text="Seller", x0=156, x1=180, top=100), dict(text="SKU", x0=182, x1=195, top=100),
                   dict(text="Price", x0=230, x1=250, top=100), dict(text="Qty", x0=276, x1=290, top=100)] if header else []
        for i, (sku, qty) in enumerate(items):
            top = 113 + 12 * i
            if sku:
                self._w.append(dict(text=sku, x0=156, x1=200, top=top))
            self._w.append(dict(text=str(qty), x0=276, x1=282, top=top))

    def extract_words(self):
        return self._w

    def extract_text(self):
        return self._text


def v(*pages):
    return XG.check_order(list(pages))["verdict"]


def test_xmas_list():
    assert len(XG.XMAS_BASES) == 21 and "NPX022" in XG.XMAS_BASES and "NOF075" not in XG.XMAS_BASES


def test_nail_bases():
    assert XG.nail_bases("NPX022-S") == ["NPX022"]
    assert XG.nail_bases("npx022 - m".replace(" ", "")) == ["NPX022"]
    assert XG.nail_bases("NPF014NPJ016-M") == ["NPF014", "NPJ016"]
    assert XG.nail_bases("NPF027NRP001-M") == ["NPF027"]          # 组合里的卸甲笔不算
    assert XG.nail_bases("NPX022NVP001-M") == ["NPX022"] and XG.nail_bases("NPX022NAG001-S") == ["NPX022"]   # 精华笔 / 小米胶（只在 B 链目录里）也不算
    assert XG.nail_bases("NRP001") == [] and XG.nail_bases("NF001-S") == [] and XG.nail_bases("NF001") == []
    assert XG.nail_bases("") is None


def test_rule():
    assert v(_Page([("NPX022-S", 1), ("NOF001-M", 1), ("NOF002-M", 1), ("NOF003-M", 1)])) == "yes"
    assert v(_Page([("NPX022-S", 4)])) == "yes"                              # Qty 4 = 4 副
    assert v(_Page([("NPX022-S", 2), ("NOF001-M", 3)])) == "yes"             # 5 副也算（≥4）
    assert v(_Page([("NPX022-S", 1), ("NOF001-M", 2)])) == "no"              # 只有 3 副
    assert v(_Page([("NOF001-M", 4)])) == "no"                               # 没有圣诞款
    assert v(_Page([("NPX022-S", 3), ("NRP001", 1), ("NF001", 1)])) == "no"  # 配件 / NF001 不算副数
    # 跨页订单：两页加起来
    assert v(_Page([("NPX022-S", 2)]), _Page([("NOF001-M", 2)])) == "yes"


def test_bundle_not_counted():
    # 只买 Christmas bundle：已经有固定赠品 + 随机赠品 + 礼盒装，不再标
    assert v(_Page([("Xmas A-S", 1)])) == "no"
    assert v(_Page([("Xmas A-S", 1), ("NPX022-S", 1)])) == "no"
    # bundle 以外另外买了 4 副、有圣诞款 → 这 4 副照常算
    assert v(_Page([("Cute A-S", 1), ("NPX022-S", 1), ("NOF001-M", 3)])) == "yes"


def test_unsure():
    # 版面读不了：页面上看得到圣诞款 → 要人工数；看不到 → 不吵
    assert v(_Page([], header=False, text="NPX022-S x4")) == "unsure"
    assert v(_Page([], header=False, text="NOF001-M")) == "no"
    # 有一行卖家 SKU 读不到
    assert v(_Page([("NPX022-S", 1), ("", 1), ("NOF001-M", 1)])) == "unsure"
    assert v(_Page([("NOF001-M", 1), ("", 1)])) == "no"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("✓", name)
    print("全部通过")
