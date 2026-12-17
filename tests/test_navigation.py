import tempfile
from unittest.mock import patch
import unittest
import nv_core as C
import nv_store
import nv_lark
from streamlit.testing.v1 import AppTest

class Navigation(unittest.TestCase):
    def test_pages(self):
        with tempfile.TemporaryDirectory() as root, patch.object(nv_lark,"DATA_DIR",root),patch.object(nv_store,"enabled",return_value=False), patch.object(C,"RUNLOG_FILE",root+"/log"),patch.object(C,"METRICS_FILE",root+"/metrics"):
            C._store.clear()
            at=AppTest.from_file("app.py",default_timeout=25).run()
            self.assertFalse(at.exception)
            for title,page in at.session_state["nv_pages"].items():
                with self.subTest(page=title):
                    path=str(page._page)
                    if path.endswith("home.py"):continue
                    # AppTest.switch_page hashes file names, but these pages use custom URL slugs.
                    at._page_hash=page._script_hash
                    at.run()
                    self.assertEqual(at.session_state["nv_page_title"],title)
                    self.assertTrue(at.sidebar.get("page_link"))
                    self.assertFalse(at.exception)
            self.assertFalse(C.runlog())
            C.put_file("库存表","demo.csv","SKU编码,当前库存,产品名称\nNOJ001-S,9,Sample".encode())
            C.put_file("Shopify 库存导出","shop.csv","SKU,Location,On hand (new),Handle\nNOJ001-S,LA,5,Sample".encode())
            at._page_hash=at.session_state["nv_pages"]["③ 独立站库存上传"]._script_hash
            at.run()
            next(b for b in at.button if (b.key or "").startswith("nv_run_")).click().run()
            self.assertFalse(at.exception)
            self.assertIn("已生成",at.expander[0].label)
            at.run()
            self.assertFalse(at.exception)
            self.assertTrue(at.get("download_button"))
            self.assertEqual(len(C.runlog()),1)
            C._store.clear()
