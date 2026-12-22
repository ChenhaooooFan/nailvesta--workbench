"""① 库存扣减中心页面：补算更早日期 + 「确认已核算」只在点按钮时记、确认后不再重复（不连真实 Lark / 不动真实库存）。"""
import hashlib
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import inv_ledger as L
import nv_core as C
import nv_report

ROOT = Path(__file__).resolve().parents[1]


class CatchUpPage(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(C.nv_lark, "DATA_DIR", directory))
        self.store = {"files": {}, "metrics": {}, "runlog": []}
        self.enterContext(patch.object(C, "_store", return_value=self.store))
        self.enterContext(patch.object(nv_report, "RUN_HOOKS", []))
        self.enterContext(patch.object(C, "put_metric"))
        self.enterContext(patch.object(C.nv_store, "save_file"))
        day = C.now_la().date()
        f = lambda n: (day + timedelta(days=n)).strftime("%Y/%m/%d")  # noqa: E731
        self.add("库存表", "产品名称,SKU编码,当前库存\nA,NOF041-S,9\n,NOF041-M,9\n,NOF041-L,9")
        self.add("退货入库明细", "处理日期,退货 Tracking,款式英文名,款式 SKU,S,M,L,是否加库存,父记录\n"
                 f"{f(-2)} 00:00,,,NOF041,,1,,待加库存,\n{f(-1)} 00:00,,,NOF041,,,2,待加库存,\n"
                 f"{f(0)} 00:00,,,NOF041,1,,,待加库存,\n{f(1)} 00:00,,,NOF041,,5,,待加库存,\n"
                 f"{f(-2)} 00:00,,,NOF041,,9,,已加库存,")
        self.add("其它出库扣减", "日期,扣减原因,Order ID,出库款式,尺码,出库数量,出库款式 SKU,扣减更新状态,父记录\n"
                 f"{f(-3)},赠送款式,,,M,1,NOF041,未扣减,\n{f(0)},赠送款式,,,L,2,NOF041,未扣减,\n"
                 f"{f(1)},赠送款式,,,M,4,NOF041,未扣减,\n{f(-3)},赠送款式,,,M,8,NOF041,已扣减,")

    def add(self, kind, text):
        raw = text.encode()
        self.store["files"][kind] = [dict(kind=kind, raw=raw, md5=hashlib.md5(raw).hexdigest(), name=kind + ".csv",
                                          at=C.now_la(), day=C.today(), who="test", source="test", meta={},
                                          df=C._csv_df(raw))]

    def run_page(self):
        at = AppTest.from_file(str(ROOT / "apps" / "inventory_center.py"), default_timeout=60).run()
        gate = next(m for m in at.multiselect if "无业务" in m.label)
        gate.set_value(gate.options).run()
        next(b for b in at.button if (b.key or "").startswith("nv_run_")).click().run()
        self.assertFalse(at.exception)
        return at

    def test_confirm_flow(self):
        at = self.run_page()
        overview = next(d.value for d in at.dataframe if "取到几条" in d.value.columns)
        row = lambda k: overview[overview["来源"].str.contains(k)].iloc[0].astype(str)  # noqa: E731
        self.assertEqual((row("退货入库")["取到几条"], row("退货入库")["加回"]), ("3", "4"))      # 昨天前天今天；明天和已加库存不算
        self.assertEqual((row("其它出库")["取到几条"], row("其它出库")["扣减"]), ("2", "3"))
        self.assertEqual(L.confirmed(), set())                                           # 只是看结果：什么都没记
        confirm = [b for b in at.button if (b.key or "").startswith("A_confirm")]
        self.assertEqual([b.label for b in confirm], ["确认这 5 条已核算"])
        confirm[0].click().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(L.confirmed()), 5)
        at2 = self.run_page()                                                             # 新开一次：不再重复算
        overview = next(d.value for d in at2.dataframe if "取到几条" in d.value.columns)
        self.assertEqual([str(x) for x in overview["取到几条"].iloc[[1, 6]]], ["0", "0"])
        self.assertEqual([b.label for b in at2.button if (b.key or "").startswith("A_confirm")], [])


class CatchUpBChainPage(CatchUpPage):
    """B 链库存扣减页：同样两张表，同样补算 + 确认；和美甲页互不影响。"""

    def setUp(self):
        super().setUp()
        day = C.now_la().date()
        f = lambda n: (day + timedelta(days=n)).strftime("%Y/%m/%d")  # noqa: E731
        self.add("B链库存表", "产品名称,产品英文名,SKU编码,当前库存\n收纳盒,Storage Box,NSB001,50\n卸甲笔,Nail Remover Pen,NRP001,50")
        self.add("退货入库明细", "处理日期,退货 Tracking,款式英文名,款式 SKU,S,M,L,是否加库存,父记录\n"
                 f"{f(-2)} 00:00,,Storage Box,NSB001,,1,,待加库存,\n{f(1)} 00:00,,Storage Box,NSB001,,5,,待加库存,")
        self.add("其它出库扣减", "日期,扣减原因,Order ID,出库款式,尺码,出库数量,出库款式 SKU,扣减更新状态,父记录\n"
                 f"{f(-3)},破损,,Nail Remover Pen,,2,NRP001,未扣减,\n{f(0)},破损,,Storage Box,,1,NSB001,未扣减,\n"
                 f"{f(-3)},破损,,Storage Box,,8,NSB001,已扣减,\n{f(0)},赠送款式,,,M,1,NOF041,未扣减,")

    def run_b(self):
        at = AppTest.from_file(str(ROOT / "apps" / "bchain_stock.py"), default_timeout=60).run()
        for m in [m for m in at.multiselect if "无业务" in m.label]:
            m.set_value(m.options).run()
        next(b for b in at.button if (b.key or "").startswith("nv_run_")).click().run()
        self.assertFalse(at.exception)
        return at

    def test_confirm_flow(self):
        at = self.run_b()
        confirm = [b for b in at.button if (b.key or "").startswith("B_confirm")]
        self.assertEqual([b.label for b in confirm], ["确认这 3 条已核算"])        # 退货 1 + 出库 2；美甲那条和明天的不算
        self.assertEqual(L.confirmed(), set())
        confirm[0].click().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(L.confirmed()), 3)
        at2 = self.run_b()
        self.assertEqual([b.label for b in at2.button if (b.key or "").startswith("B_confirm")], [])
        # 美甲页那一条（NOF041）不受 B 链页确认的影响
        a = AppTest.from_file(str(ROOT / "apps" / "inventory_center.py"), default_timeout=60)
        self.add("库存表", "产品名称,SKU编码,当前库存\nA,NOF041-S,9\n,NOF041-M,9\n,NOF041-L,9")
        a.run()
        for m in [m for m in a.multiselect if "无业务" in m.label]:
            m.set_value(m.options).run()
        next(b for b in a.button if (b.key or "").startswith("nv_run_")).click().run()
        self.assertEqual([b.label for b in a.button if (b.key or "").startswith("A_confirm")], ["确认这 1 条已核算"])


if __name__ == "__main__":
    unittest.main()
