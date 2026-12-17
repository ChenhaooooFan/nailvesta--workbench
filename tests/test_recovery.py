import hashlib
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch
from pathlib import Path

import archive
import nv_core as C
import nv_store
import nv_lark
import workflow as W
from test_store import FakeLark


class ArchiveRecovery(unittest.TestCase):
    def setUp(self):
        tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.tmp=Path(tmp)
        self.fake=FakeLark()
        self.enterContext(patch.object(nv_store,"requests",self.fake))
        self.enterContext(patch.object(nv_store,"_tok",dict(v="",exp=0)))
        self.enterContext(patch.object(nv_lark,"_sec",lambda k,default="": {"LARK_APP_ID":"test","LARK_APP_SECRET":"test"}.get(k,default)))
        self.enterContext(patch.object(nv_lark,"DATA_DIR",str(self.tmp/"first")))
        self.enterContext(patch.object(C,"RUNLOG_FILE",str(self.tmp/"log")))
        self.enterContext(patch.object(C,"METRICS_FILE",str(self.tmp/"metrics")))
        C._store.clear()
        self.addCleanup(C._store.clear)

    def sample(self,kind="产品图册",raw=b"fake-catalog-1234",day="2026-11-15"):
        return dict(kind=kind,name="demo.csv",day=day,raw=raw,at=datetime.fromisoformat(day+"T10:31:00-08:00"),
                    source="test",who="test",md5=hashlib.md5(raw).hexdigest(),meta={})

    def test_remote_recovery(self):
        with patch.object(nv_store,"MAX_FILE",5):
            for kind in ["产品图册","新款明细"]:
                nv_store.save_file(self.sample(kind))
            nv_store.flush()
        self.assertEqual(len(self.fake.media),8)
        nv_lark.DATA_DIR=str(self.tmp/"fresh")
        self.assertEqual(archive.entries("2026-11-15"),[])
        failures=[]
        files=nv_store.load_files("2026-11-15",failures)
        self.assertFalse(failures)
        self.assertEqual(len(files),2)
        self.assertTrue(all(f["raw"]==b"fake-catalog-1234" for f in files))
        self.fake.media["f1"]=b"damaged"
        self.assertEqual(len(nv_store.load_files("2026-11-15",failures)),1)
        self.assertEqual(len(failures),1)
        self.assertEqual(len(archive.entries("2026-11-15")),2)
        self.assertFalse(C.files_today())

    def test_empty_filter_fallback(self):
        sample=self.sample()
        nv_store.save_file(sample)
        nv_store.save_file(self.sample(day="2026-11-14"))
        nv_store.flush()
        original=nv_store._list
        with patch.object(nv_store, "_list", side_effect=lambda table,day=None: [] if day else original(table)):
            files=nv_store.load_files(sample["day"], [])
        self.assertEqual(len(files),1)
        self.assertEqual(files[0]["day"],sample["day"])

    def test_restart(self):
        C.put_file("库存表","input.csv","SKU编码,当前库存\nABC001-S,12\n".encode())
        W.note("handoff",memo="test")
        nv_store.flush()
        C._store.clear()
        nv_lark.DATA_DIR=str(self.tmp/"other")
        self.assertEqual(C.latest("库存表")["name"],"input.csv")
        self.assertEqual(W.notes()[0]["data"]["memo"],"test")
        with patch.object(nv_store,"enabled",return_value=False):
            C._store.clear()
            self.assertEqual(C.latest("库存表")["name"],"input.csv")

    def test_reselect_computed_version(self):
        kind="核算后库存"
        for value in (b"first",b"second",b"first",b"first"):
            C.put_file(kind,"stock.csv",value)
        nv_store.flush()
        self.assertEqual(len(C.files_today(kind)),3)
        self.assertEqual(C.latest(kind)["raw"],b"first")
        C._store.clear()
        nv_lark.DATA_DIR=str(self.tmp/"next")
        self.assertEqual(C.latest(kind)["raw"],b"first")
        self.assertEqual(len(C.files_today(kind)),3)

    def test_state(self):
        title=C.STEP_ORDER[5]
        e=dict(id="123",status="bad",tool="库存扣减中心",ts=C.now_la().isoformat(),day=C.today(),titles=["a"],inputs=W.signature(title))
        C._store()["runlog"].append(e)
        self.assertEqual(W.state(title),"无法完成")
        e["status"]="warn"
        self.assertEqual(W.state(title),"待核对")
        W.note(W.issue_id(e,0),closed=True)
        self.assertEqual(W.state(title),"待确认")
        W.note("task:"+title,status="已完成",run=e["id"])
        self.assertEqual(W.state(title),"已完成")
        C.put_file("库存表","input.csv","SKU编码,当前库存\nABC001-S,12".encode())
        nv_store.flush()
        self.assertEqual(W.state(title),"需要重算")
