"""每日扣减来源明细（deduct_detail.py）的测试：分列对不对、加回不记、顺序跟库存表、自检能抓到对不上。
用法：python tests/test_deduct_detail.py（在工作台文件夹里跑），最后打印「全部通过」。"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

import bchain_rules as B
import deduct_detail as D
import inv_rules as R

T = date(2026, 12, 14)


def _inv():
    return pd.DataFrame({"SKU编码": ["NOF001-S", "NOF001-M", "NOF001-L", "NOF002-S", "NOF002-M", "NOF002-L", "NOF009-M"],
                         "__name": ["Rose", "Rose", "Rose", "Snow", "Snow", "Snow", "New"]})


def mv(src, sku, q, where=""):
    return {"来源": src, "SKU": sku, "数量": q, "表第几行": where}


def test_a_chain():
    moves = [
        mv("后台订单（TK List + 独立站 Slip）", "NOF002-M", -3, "12-14 TK list.pdf 第1页"),
        mv("后台订单（TK List + 独立站 Slip）", "NOF002-M", -2, "12-14 达人 List.pdf 第2页"),
        mv("后台订单（TK List + 独立站 Slip）", "NOF002-M", -1, "重新发货 slip 1214.pdf 第1页"),
        mv("B4G1（当天履约）", "NOF002-M", -1, "第5行"),
        mv("普通水单（当天）", "NOF001-S", -1, "第3行"),
        mv("深达水单（前一天）", "NOF001-S", -2, "第4行"),
        mv("达人换货（前一天）", "NOF001-S", 1, "第6行"),         # 原款加回：不记
        mv("达人换货（前一天）", "NOF009-M", -1, "第6行"),
        mv("其它出库（当天·未扣减）", "NOF009-M", -4, "第7行"),
        mv("未发出包裹（已发货·待减库存）", "NOF009-M", -1, "第8行"),
        mv("未发出包裹（已发货·待减库存）", "NOF002-S", 1, "第8行"),  # 加回：不记
        mv("退货入库（当天·未加库存）", "NOF001-L", 2, "第9行"),      # 退货：不记
    ]
    bundle = [{"库存SKU": "NOF001-M", "数量": 2, "类型": "款式", "来源": "12-14 TK list.pdf 第3页"},
              {"库存SKU": "NOF001-M", "数量": 1, "类型": "固定赠品", "来源": "12-14 TK list.pdf 第3页"}]
    exp = {"NOF001-S": 3, "NOF001-M": 3, "NOF002-M": 7, "NOF009-M": 6}
    rows, prob = D.a_chain_rows(T, _inv(), moves, exp, bundle)
    assert prob == [], prob
    assert [r["SKU编码"] for r in rows] == ["NOF001-S", "NOF001-M", "NOF002-M", "NOF009-M"]   # 库存表顺序、只出有扣减的
    r = {x["SKU编码"]: x for x in rows}
    assert (r["NOF002-M"]["出单"], r["NOF002-M"]["达人寄样"], r["NOF002-M"]["重新发货"], r["NOF002-M"]["赠品"]) == (3, 2, 1, 1)
    assert (r["NOF001-S"]["客人水单"], r["NOF001-S"]["深达水单"], r["NOF001-S"]["合计减少"]) == (1, 2, 3)
    assert (r["NOF001-M"]["出单"], r["NOF001-M"]["赠品"]) == (2, 1)
    assert (r["NOF009-M"]["达人换货发出"], r["NOF009-M"]["其它出库"], r["NOF009-M"]["未发出改发"]) == (1, 4, 1)
    assert r["NOF002-M"]["款号"] == "NOF002" and r["NOF002-M"]["尺码"] == "M" and r["NOF002-M"]["序号"] == 5
    assert r["NOF002-M"]["记录"] == "2026-12-14·NOF002-M" and r["NOF002-M"]["日期"] == "2026/12/14"
    tsv = D.to_tsv(rows).split("\n")
    assert len(tsv) == 4 and all(len(l.split("\t")) == len(D.FIELDS) for l in tsv)


def test_self_check():
    moves = [mv("后台订单（TK List + 独立站 Slip）", "NOF001-S", -3, "a.pdf 第1页"),
             mv("某个新来源", "NOF001-M", -2, "")]
    rows, prob = D.a_chain_rows(T, _inv(), moves, {"NOF001-S": 4, "NOF001-M": 2})
    assert any(p.get("SKU") == "NOF001-S" and p.get("原页面扣减") == 4 for p in prob)     # 数对不上
    assert any("程序不认识" in p.get("问题", "") for p in prob)                           # 新来源不会悄悄漏


def test_b_chain():
    inv_df = pd.DataFrame({"产品名称": ["工具包", "卸甲笔", "美甲精华笔", "圣诞礼盒"],
                           "产品英文名": ["Toolkits", "Remover Pen", "Cuticle Oil Pusher Pen", "Christmas Gift Box"],
                           "SKU 编码": ["NVT001/NVT002", "NRP001", "", "NGB001"], "当前库存": ["100", "50", "30", "20"]})
    inv = B.BChainInventory(inv_df, "当前库存")
    moves = [
        {"来源": "后台订单（TK List + 独立站 Slip）", "key": "toolkit", "数量": -20, "表第几行": "TK list.pdf 第1页"},
        {"来源": "后台订单（TK List + 独立站 Slip）", "key": "toolkit", "数量": -10, "表第几行": "达人list.pdf 第1页"},
        {"来源": "满额送笔（B4 页判定）", "key": "remover_pen", "数量": -1, "表第几行": "B4 页"},
        {"来源": "CHRISTMAS GIFT BOX 链接（卸甲笔 + 圣诞礼盒）", "key": "remover_pen", "数量": -2, "表第几行": "TK list.pdf 第2页"},
        {"来源": "圣诞礼盒订单（买了 Christmas bundle）", "key": "xmas_box", "数量": -1, "表第几行": "TK list.pdf 第3页"},
        {"来源": "退货入库（当天·未加库存）", "key": "remover_pen", "数量": 1, "表第几行": "第2行"},
    ]
    out = B.settle(inv, pd.DataFrame(moves))
    import bchain_catalog as BC
    rows, prob = D.b_chain_rows(T, out, inv.sku_col, inv.name_col, moves, BC.BY_KEY)
    assert prob == [], prob
    r = {x["款名"]: x for x in rows}
    assert list(r) == ["工具包", "卸甲笔", "圣诞礼盒"]
    assert (r["工具包"]["出单"], r["工具包"]["达人寄样"], r["工具包"]["单位"]) == (20, 10, "个")
    assert (r["卸甲笔"]["出单"], r["卸甲笔"]["赠品"], r["卸甲笔"]["合计减少"]) == (2, 1, 3)
    assert r["圣诞礼盒"]["出单"] == 1 and r["工具包"]["链"] == "B" and r["工具包"]["SKU编码"] == "NVT001/NVT002"


def test_by_file():
    assert D.by_file("12-14 达人 List.pdf") == "达人寄样"
    assert D.by_file("达人list_1214.pdf") == "达人寄样"
    assert D.by_file("重新发货 list.pdf") == "重新发货"
    assert D.by_file("1214 USPS.pdf") == "出单"
    assert D.file_of("a b.pdf 第12页") == "a b.pdf"


def test_source_names_still_match():
    """计算文件里的来源名改了的话，这里会提醒同步 SOURCE_MAP。"""
    import re
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    names = set()
    for f in ("inv_rules.py", "bchain_rules.py", os.path.join("apps", "bchain_stock.py")):
        names |= set(re.findall(r'SourceResult\("([^"]+)"\)', open(os.path.join(here, f), encoding="utf-8").read()))
    names |= {B.BACKEND_NAME, B.XMAS_BOX_NAME, B.GIFTBOX_NAME}
    missing = names - set(D.SOURCE_MAP) - {"退货入库（当天·未加库存）"}
    assert not missing, missing


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("✓", k)
    print("全部通过")
