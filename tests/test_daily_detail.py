# 每日减少明细：只做汇总，不改计算。跑法：python -m pytest tests/test_daily_detail.py
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import daily_detail as DD


def test_classify_file():
    assert DD.classify_file("达人 list_1214.pdf") == DD.KOL
    assert DD.classify_file("重新发货 list.pdf") == DD.RESHIP
    assert DD.classify_file("重新发货 slip.pdf") == DD.RESHIP
    assert DD.classify_file("CBT list 1214.pdf") == DD.ORDER
    assert DD.file_of("a b.pdf 第12页") == "a b.pdf"


def _mv(src, where, sku, q, note=""):
    return {"来源": src, "表第几行": where, "SKU": sku, "数量": q, "说明": note}


def test_build_rows_and_totals():
    items = [("NOF001-S", "NOF001-S", "Candy"), ("NOF001-M", "NOF001-M", "Candy")]
    moves = [
        _mv("后台订单（TK List + 独立站 Slip）", "CBT.pdf 第1页", "NOF001-S", -2),
        _mv("后台订单（TK List + 独立站 Slip）", "达人 list.pdf 第3页", "NOF001-S", -1),
        _mv("后台订单（TK List + 独立站 Slip）", "重新发货 list.pdf 第1页", "NOF001-S", -1),
        _mv("后台订单（TK List + 独立站 Slip）", "shop.pdf 第1页", "NOF001-M", -1),
        _mv("B4G1（当天履约）", "5", "NOF001-S", -1),
        _mv("普通水单（当天）", "6", "NOF001-S", -1),
        _mv("深达水单（前一天）", "7", "NOF001-M", -2),
        _mv("达人换货（前一天）", "8", "NOF001-M", +1),          # 加回：不放
        _mv("达人换货（前一天）", "8", "NOF001-S", -1),
        _mv("其它出库（当天·未扣减）", "9", "NOF001-S", -3),
        _mv("未发出包裹（已发货·待减库存）", "10", "NOF001-M", -1),
        _mv("退货入库（当天·未加库存）", "11", "NOF001-S", +4),  # 加回：不放
        _mv("后台订单（TK List + 独立站 Slip）", "CBT.pdf 第1页", "NOT-IN-INV", -9),  # 库存表没有：不出行
    ]
    moves += DD.bundle_moves_as_detail([{"库存SKU": "nof001-m", "数量": 2, "来源": "CBT.pdf 第2页"}])
    df, unknown = DD.build(items, moves, "SKU")
    assert not unknown
    assert list(df["SKU"]) == ["NOF001-S", "NOF001-M"] and list(df.columns[2:]) == DD.ROWS
    g = df.set_index("SKU")
    assert g.at["NOF001-S", DD.ORDER] == 2 and g.at["NOF001-S", DD.KOL] == 1 and g.at["NOF001-S", DD.RESHIP] == 1
    assert g.at["NOF001-S", DD.GIFT] == 1 and g.at["NOF001-S", DD.WATER] == 1 and g.at["NOF001-S", DD.EXCHANGE] == 1
    assert g.at["NOF001-S", DD.OTHER] == 3 and g.at["NOF001-S", DD.TOTAL] == 10
    assert g.at["NOF001-M", DD.ORDER] == 3 and g.at["NOF001-M", DD.DEEP] == 2 and g.at["NOF001-M", DD.UNSHIPPED] == 1
    assert g.at["NOF001-M", DD.TOTAL] == 6
    # 手动改文件归类
    df2, _ = DD.build(items, moves, "SKU", {"CBT.pdf": DD.KOL})
    g2 = df2.set_index("SKU")
    assert g2.at["NOF001-S", DD.KOL] == 3 and g2.at["NOF001-M", DD.KOL] == 2
    # 要粘的那一块：两行表头 + 一行一个 SKU，每行 10 格，0 留空
    lines = DD.block_text(df, "12/14").split("\n")
    assert len(lines) == 2 + len(df)
    assert lines[0].split("\t") == ["12/14"] + [""] * (len(DD.ROWS) - 1)
    assert lines[1].split("\t")[0] == "出单" and lines[1].split("\t")[-1] == "合计减少"
    assert lines[2].split("\t") == ["2", "1", "1", "1", "1", "", "1", "3", "", "10"]
    assert all(len(l.split("\t")) == len(DD.ROWS) for l in lines)
    assert len(DD.block_text(df, with_header=False).split("\n")) == len(df)
    assert DD.names_text(df).split("\n")[:3] == ["SKU\t款名", "\t", "NOF001-S\tCandy"]


def test_bchain_sources():
    items = [("remover_pen", "NRP001", "卸甲笔")]
    moves = [{"来源": "满额送笔（B4 页判定）", "表第几行": "B4 页", "key": "remover_pen", "数量": -2},
             {"来源": "CHRISTMAS GIFT BOX 链接（卸甲笔 + 圣诞礼盒）", "表第几行": "达人 list.pdf 第1页", "key": "remover_pen", "数量": -1},
             {"来源": "后台订单（TK List + 独立站 Slip）", "表第几行": "x.pdf 第1页", "key": "remover_pen", "数量": -10}]
    df, unknown = DD.build(items, moves, "key")
    g = df.iloc[0]
    assert g[DD.GIFT] == 2 and g[DD.KOL] == 1 and g[DD.ORDER] == 10 and g[DD.TOTAL] == 13


def test_unknown_source_still_in_total():
    df, unknown = DD.build([("A-S", "A-S", "")], [{"来源": "新的来源", "SKU": "A-S", "数量": -1}], "SKU")
    assert len(unknown) == 1 and df.iloc[0][DD.TOTAL] == 1


def test_layout_diff():
    assert DD.layout_diff(["a", "b"], ["a", "b", "c"]) == (["c"], [], [], [])
    assert DD.layout_diff(["a", "b"], ["a", "x", "b"]) == ([], [("x", "a")], [], [])
    assert DD.layout_diff(["a", "b"], ["a"]) == ([], [], ["b"], [])
    assert DD.layout_diff(["a", "b", "c"], ["b", "a", "c"])[3] == ["b", "a"]
    assert DD.layout_diff(["a", "b", "c"], ["a", "c"])[3] == []
