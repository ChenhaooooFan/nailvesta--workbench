# 水单类型 / 客诉类型 字段兼容：新字段优先、旧字段兼容、冲突记录、「客诉类型（客诉表）」不误认。
import io
import os
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NV_OFFLINE_PREVIEW", "1")

import pandas as pd  # noqa: E402

import inv_rules as R  # noqa: E402
import nv_lark  # noqa: E402
import waterlabel_rules as W  # noqa: E402
import waterlabel_type as WT  # noqa: E402


def kol_csv(typecols, rows):
    head = "日期,Handle,达人Name,地址,Product Name,款式,Size," + typecols
    return ("\ufeff" + head + "\n" + "\n".join(rows)).encode("utf-8")


class TypeField(unittest.TestCase):
    def load(self, header, rows):
        return W.load_lark_data(kol_csv(header, rows))

    def test_new_only(self):
        df = self.load("水单类型", ["2026/12/20,h1,A,addr,X,X,M,深度达人", "2026/12/20,h2,B,addr,X,X,M,补发"])
        self.assertEqual(WT.type_field_status(df), "new")
        self.assertEqual(int(df["水单类型"].map(WT.is_kol_value).sum()), 1)

    def test_old_only(self):
        df = self.load("客诉类型", ["2026/12/20,h1,A,addr,X,X,M,深度达人"])
        self.assertEqual(WT.type_field_status(pd.DataFrame(columns=["客诉类型"])), "old")
        self.assertTrue(WT.is_kol_value(df["水单类型"].iloc[0]))
        self.assertEqual(len(W.filter_orders_for_date(df, "2026/12/20")), 1)

    def test_both_new_wins_old_fills_empty(self):
        df = self.load("水单类型,客诉类型", [
            "2026/12/20,h1,A,addr,X,X,M,深度达人,",        # 新有旧空
            "2026/12/20,h2,B,addr,X,X,M,,深度达人",        # 新空 → 用旧
            "2026/12/20,h3,C,addr,X,X,M,补发,深度达人",    # 冲突，以新为准
        ])
        self.assertEqual(df["水单类型"].map(WT.is_kol_value).tolist(), [True, True, False])
        self.assertEqual(df["_水单类型冲突"].tolist(), [False, False, True])
        self.assertEqual(len(WT.conflict_rows(df)), 1)

    def test_customer_table_column_not_mistaken(self):
        df = self.load("客诉类型（客诉表）", ["2026/12/20,h1,A,addr,X,X,M,深度达人"])
        self.assertEqual(WT.type_field_status(df), "missing")
        self.assertNotIn("水单类型", df.columns)
        self.assertTrue(W.check_type_field(df))          # 明确提示缺字段
        # 同时有新字段时，客诉表那列也不参与
        df2 = self.load("水单类型,客诉类型（客诉表）", ["2026/12/20,h1,A,addr,X,X,M,补发,深度达人"])
        self.assertFalse(WT.is_kol_value(df2["水单类型"].iloc[0]))
        self.assertEqual(W.check_type_field(df2), "")

    def test_bom_and_spaces(self):
        raw = "\ufeff日期, 水单类型 ,Handle\n2026/12/20, 深度达人 ,h\n".encode("utf-8")
        df = W.load_lark_data(raw)
        self.assertTrue(WT.is_kol_value(df["水单类型"].iloc[0]))
        df = nv_lark.csv_to_df("\ufeff日期,\u00a0水单类型\n2026/12/20,\u3000深度达人\u3000\n".encode("utf-8"))
        self.assertIn("水单类型", df.columns)
        self.assertTrue(WT.is_kol_value(df["水单类型"].iloc[0]))

    def test_inventory_identify_and_skip(self):
        for col in ("水单类型", "客诉类型"):
            df = nv_lark.csv_to_df(f"日期,Order ID,Product Name,Size',{col}\n".encode("utf-8"))
            self.assertEqual(R.identify_table(df), "新普通水单", col)
        bad = pd.DataFrame(columns=["日期", "Order ID", "Product Name", "Size'", "客诉类型（客诉表）"])
        self.assertEqual(R.identify_table(bad), "")


class RealSamples(unittest.TestCase):
    """用 Sisley 12/21 导出的两份真实表（有就测）。"""

    def test_real(self):
        d = Path("/mnt/user-data/uploads")
        for p in d.glob("*.csv") if d.exists() else []:
            df = W.load_lark_data(p.read_bytes())
            self.assertEqual(W.check_type_field(df), "")
            if "达人Name" in df.columns:
                kol = W.filter_orders_for_date(df, "2026/12/20")
                kol = kol[kol.apply(W.is_kol_order, axis=1)]
                self.assertEqual(len(kol), 2, p.name)


if __name__ == "__main__":
    unittest.main()
