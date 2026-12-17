"""Verify that opening pages with shared inputs never executes a job."""
import hashlib
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
import nv_core as C
import nv_report

ROOT = Path(__file__).resolve().parents[1]


class ManualRun(unittest.TestCase):
    def setUp(self):
        import tempfile
        directory=self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(C.nv_lark,"DATA_DIR",directory))
        self.store = {"files": {}, "metrics": {}, "runlog": []}
        self.logs = []
        self.enterContext(patch.object(C, "_store", return_value=self.store))
        self.enterContext(patch.object(nv_report, "RUN_HOOKS", [self.logs.append]))
        self.save = self.enterContext(patch.object(C, "put_file", wraps=C.put_file))
        self.metric = self.enterContext(patch.object(C, "put_metric"))
        self.enterContext(patch.object(C.nv_store, "save_file"))
        self.add("库存表", "SKU编码,当前库存,产品名称\nNOJ001-S,9,Sample")
        self.add("产品图册", "SKU,款式英文名称,库位,上架状态,【新】加入 Secret Collection 时间\nNOJ001,Sample,A-01,在售中,")
        self.add("Shopify 库存导出", "SKU,Location,On hand (new),Handle\nNOJ001-S,LA,5,Sample")
        self.add("新普通水单", "日期,Order ID,客诉类型\n2026/12/15,123,补发")

    def add(self, kind, text):
        raw = text.encode()
        self.store["files"][kind] = [dict(kind=kind, raw=raw, md5=hashlib.md5(raw).hexdigest(),
            name=kind+".csv", at=C.now_la(), day=C.today(), who="test", source="test", meta={},
            df=C._csv_df(raw) if kind in C.LARK_TABLE_KINDS else None)]

    def page(self, name):
        return AppTest.from_file(str(ROOT / "apps" / (name + ".py")), default_timeout=20).run()

    def confirm_empty(self,at):
        gate=next(b for b in at.multiselect if "无业务" in b.label)
        self.assertFalse(any((b.key or "").startswith("nv_run_") for b in at.button))
        gate.set_value(gate.options).run()
        for b in at.checkbox:
            if "已核实 B4" in b.label:b.check().run()

    def test_browsing(self):
        for kind in ["TikTok List", "TikTok Slip", "TikTok 库存模板", "达人换货统计表",
                     "达人单 Slip", "独立站 Slip", "B4G1", "B链库存表", "TikTok 订单表", "新款明细"]:
            self.add(kind, f"SKU,款式英文名称\nNOJ001,{kind}")
        for file in sorted((ROOT / "apps").glob("*.py")):
            with self.subTest(page=file.stem):
                at = self.page(file.stem)
                self.assertFalse(at.exception)
                if file.stem in ("inventory_center","bchain_stock"):self.confirm_empty(at)
                self.assertTrue(any((b.key or "").startswith("nv_run_") for b in at.button))
                at.run()
                self.assertFalse(at.exception)
                self.assertFalse(self.logs)
                self.save.assert_not_called()
                self.metric.assert_not_called()

    def test_run_once(self):
        for page in ["inventory_center", "promo_check", "shop_stock"]:
            with self.subTest(page=page):
                self.logs.clear()
                at = self.page(page)
                if page=="inventory_center":self.confirm_empty(at)
                self.assertFalse(self.logs)
                next(b for b in at.button if (b.key or "").startswith("nv_run_")).click().run()
                self.assertFalse(at.exception)
                self.assertEqual(len(self.logs), 1)
                self.assertFalse(self.logs[0].blocked)
                writes = self.save.call_count
                if page == "inventory_center":
                    self.assertTrue(C.latest("核算后库存"))
                at.run()
                self.assertFalse(at.exception)
                self.assertEqual(len(self.logs), 1)
                self.assertEqual(self.save.call_count, writes)
