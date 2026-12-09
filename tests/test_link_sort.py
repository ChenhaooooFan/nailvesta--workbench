"""链接排序的规则测试（不需要真实样本，用 SOP 里的验收例子）：python tests/test_link_sort.py"""
import os
import sys
from datetime import date

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import link_sort_rules as L  # noqa: E402

RUN = date(2026, 12, 11)      # 周五


def catalog(rows):
    """rows: (SKU, 名字, 甲型, 上架状态, 上架时间, 【新】secret 日期)"""
    df = pd.DataFrame([dict(zip(["SKU", "款式英文名称", "甲型", "上架状态", "上架时间", "【新】加入 secret collection 日期"], r))
                       for r in rows])
    df["库位"] = ""
    return L.load_catalog(df)


def orders(cat, lines):
    """lines: (订单号, Seller SKU, 件数, 订单金额, 行金额, 下单日 m/d/Y, 状态)"""
    df = pd.DataFrame([{"Order ID": f"{o}\t", "Order Status": st, "Order Substatus": "", "Seller SKU": sku,
                        "SKU ID": f"{sku}{i}", "Quantity": str(q), "Order Amount": str(amt),
                        "SKU Subtotal After Discount": str(sub), "Created Time": f"{d} 10:00:00 AM\t", "Variation": ""}
                       for i, (o, sku, q, amt, sub, d, st) in enumerate(lines)])
    return L.load_orders([("o.csv", df)], cat)


def test_valid_units():
    cat = catalog([("NAA001", "Alpha", "长方/Square", "主推中", "2026/01/01", "")])
    o = orders(cat, [(1, "NAA001-S", 3, 50, 40, "12/05/2026", "Shipped"),
                     (2, "NAA001-M", 2, 50, 40, "12/05/2026", "Shipped"),
                     (3, "NAA001-L", 1, 50, 0, "12/05/2026", "Shipped"),      # 0 元赠品行
                     (4, "NAA001-L", 1, 0, 0, "12/05/2026", "Shipped"),       # 达人样品单
                     (5, "NAA001-S", 2, 50, 40, "12/05/2026", "Canceled")])
    assert L.sales(o, date(2026, 12, 1), date(2026, 12, 10)) == {"NAA001": 5}


def test_month_window():
    assert L.minus_month(date(2026, 3, 31)) == date(2026, 2, 28)
    assert L.minus_month(date(2026, 1, 15)) == date(2025, 12, 15)


def test_live_batches():
    assert L.latest_batch_date(RUN) == date(2026, 12, 3)
    cat = catalog([("NAA001", "A", "长方/Square", "待下架", "2026/01/01", "2026/12/03"),
                   ("NAA002", "B", "长方/Square", "待下架", "2026/01/01", "2026/11/26"),
                   ("NAA003", "C", "长方/Square", "待下架", "2026/01/01", "2026/12/09"),
                   ("NAA004", "D", "长方/Square", "待下架", "2026/01/01", "2026/12/11"),
                   ("NAA005", "E", "长方/Square", "主推中", "2026/01/01", "2026/11/20"),
                   ("NAA006", "F", "长方/Square", "已下架", "2026/01/01", "2026/11/20")])
    o = orders(cat, [(1, "NAA002-S", 5, 50, 40, "12/08/2026", "Shipped"),
                     (2, "NAA001-S", 1, 50, 40, "12/08/2026", "Shipped")])
    r = L.live_popup(cat, o, RUN)
    assert list(r.table["英文款式名称"]) == ["B", "A", "C", "E"], list(r.table["英文款式名称"])
    assert list(r.table["批次"]) == ["历史款", "最新一期", "其他符合日期款式", "历史款"]
    assert set(r.extra["跳过的款式"]["款式"]) == {"D", "F"}


def test_new_drop_skips_non_nail_and_fills():
    rows = [(f"NAA{i:03d}", f"New{i:02d}", "杏仁/Almond", "主推中", "2026/12/01", "") for i in range(1, 13)]
    rows += [("NPK001", "Kit", "美甲配件", "主推中", "2026/12/01", ""),
             ("NBB001", "Old1", "长尖/Stiletto", "主推中", "2026/01/01", ""),
             ("NBB002", "Old2", "长尖/Stiletto", "主推中", "2026/01/01", ""),
             ("NBB003", "Old3", "长尖/Stiletto", "主推中", "2026/01/01", ""),
             ("NBB004", "Old4", "长尖/Stiletto", "待上架", "2026/01/01", "")]
    cat = catalog(rows)
    lines = [(100 + i, f"NAA{i:03d}-M", 1, 50, 10 * i, "12/08/2026", "Shipped") for i in range(1, 13)]
    lines += [(200, "NPK001", 1, 99, 999, "12/08/2026", "Shipped"), (201, "NBB001-S", 1, 50, 30, "12/08/2026", "Shipped"),
              (202, "NBB002-S", 1, 50, 80, "12/08/2026", "Shipped"), (203, "NBB004-S", 1, 50, 900, "12/08/2026", "Shipped")]
    r = L.new_drop(cat, orders(cat, lines), RUN)
    names = list(r.table["英文款式名称"])
    assert len(names) == 15 and "Kit" not in names and "Old4" not in names
    assert names[0] == "New12" and names[12:] == ["Old2", "Old1", "Old3"], names


def test_best_seller_annual_overlap():
    rows = [(f"NAA{i:03d}", f"S{i:02d}", "长方/Square", "主推中", "2026/01/01", "") for i in range(1, 31)]
    cat = catalog(rows)
    lines = [(i, f"NAA{i:03d}-M", 100 - i, 50, 40, "06/01/2026", "Shipped") for i in range(1, 31)]
    lines += [(1000 + i, f"NAA{i:03d}-M", 50 + i, 50, 40, "12/08/2026", "Shipped") for i in range(1, 11)]
    o = orders(cat, lines)
    r, arc = L.best_seller(cat, o, RUN, monthly=True)
    assert len(r.table) == 25 and r.table["英文款式名称"].is_unique
    assert list(r.table["英文款式名称"][10:]) == [f"S{i:02d}" for i in range(11, 26)]
    # 每周：基础名单里一款变待下架 → 候补顶上
    cat.by_key["NAA011"].status = "待下架"
    r2, _ = L.best_seller(cat, o, RUN, archive=L.read_archive(L.archive_to_xlsx(arc)))
    assert "S11" not in list(r2.table["英文款式名称"]) and list(r2.table["英文款式名称"])[-1] == "S26"


def test_dreamwear_dedupe_and_authorization():
    rows = [(f"NAA{i:03d}", f"S{i:03d}", "杏仁/Almond", "主推中", "2026/01/01", "") for i in range(1, 121)]
    cat = catalog(rows)
    o = orders(cat, [(i, f"NAA{i:03d}-M", 200 - i, 50, 40, "12/05/2026", "Shipped") for i in range(1, 121)])
    r = L.dreamwear(cat, o, RUN)
    assert len(r.table) == 50 and r.status == "待补足授权"
    r = L.dreamwear(cat, o, RUN, authorized=True, approver="X")
    assert len(r.table) == 100 and (r.table["入选状态"] == "待人工核对").sum() == 50
    assert r.table.iloc[50]["原销量名次"] == 51


def test_duplicate_catalog_row_used_once():
    cat = catalog([("NAA001", "A", "长方/Square", "主推中", "2026/01/01", ""),
                   ("NAA001", "A again", "长方/Square", "主推中", "2026/01/01", "")])
    assert [s.name for s in cat.styles] == ["A"] and len(cat.issues) == 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("全部通过")
