# 12-17 工作台复查后的几处修正（都不改计算）：这里逐条测。
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NV_OFFLINE_PREVIEW", "1")

import nv_store  # noqa: E402


class RunlogKeepsRules(unittest.TestCase):
    """运行记录超过 3000 条以后，早先保存的活动设置 / Bundle 配置也要读得回来。"""

    def test_old_events_survive(self):
        rows = [{"原始数据": json.dumps({"ts": "2026-10-01T09:00:00", "event": "campaign",
                                        "data": {"start": "2026-12-08", "end": "2026-12-14", "amount": 54.99}})},
                {"原始数据": json.dumps({"ts": "2026-10-01T09:01:00", "event": "bundle:XMASA-S", "data": {}})}]
        rows += [{"原始数据": json.dumps({"ts": f"2026-11-{1 + i // 200:02d}T{(i // 10) % 24:02d}:{i % 60:02d}:00",
                                         "tool": "TK拣货单", "who": "x", "day": "2026-11-01"})} for i in range(3100)]
        old = nv_store._list
        nv_store._list = lambda table, day=None: rows
        try:
            out = nv_store.load_runlog()
        finally:
            nv_store._list = old
        events = [e["event"] for e in out if e.get("event")]
        self.assertEqual(events, ["campaign", "bundle:XMASA-S"])
        self.assertEqual(sum(1 for e in out if not e.get("event")), 3000)
        self.assertEqual([e["ts"] for e in out], sorted(e["ts"] for e in out))


class KolLedgerBackup(unittest.TestCase):
    """深达尾号记录：本机清空后从 Lark 读回来，号码和重启前一样。"""

    def test_restore_after_restart(self):
        import pandas as pd
        import waterlabel_rules as WR
        saved = {}
        old = (nv_store.enabled, nv_store.load_settings, nv_store.save_setting, WR.KOL_LEDGER)
        nv_store.enabled = lambda: True
        nv_store.save_setting = lambda k, v: saved.__setitem__(k, json.loads(json.dumps(v)))
        nv_store.load_settings = lambda: dict(saved)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                WR.KOL_LEDGER = os.path.join(tmp, "kol_numbers.json")
                WR._KOL_RESTORED["done"] = False
                df = pd.DataFrame({"Handle": ["a", "b", "c"], "Name": ["A", "B", "C"]})
                first = WR.kol_customer_numbers(df, "2026-12-17")["numbers"]
                self.assertIn("kol_numbers:20261217", saved)
                # 服务器重启：本机文件没了；Lark 表里删了第一行
                os.remove(WR.KOL_LEDGER)
                WR._KOL_RESTORED["done"] = False
                again = WR.kol_customer_numbers(df.iloc[1:], "2026-12-17")["numbers"]
                self.assertEqual(again, first[1:])
        finally:
            nv_store.enabled, nv_store.load_settings, nv_store.save_setting, WR.KOL_LEDGER = old
            WR._KOL_RESTORED["done"] = False


class NoRootCopies(unittest.TestCase):
    """页面只有 apps/ 里那一份；根目录不要再出现同名旧副本。"""

    def test_no_duplicates(self):
        dup = sorted(p.name for p in (ROOT / "apps").glob("*.py") if (ROOT / p.name).exists())
        self.assertEqual(dup, [], f"根目录有页面的旧副本：{dup}（页面用的是 apps/ 里的）")
        dup = sorted(p.name for p in (ROOT / "tests").glob("test_*.py") if (ROOT / p.name).exists())
        self.assertEqual(dup, [], f"根目录有测试的旧副本：{dup}")


class StaleInventory(unittest.TestCase):
    """② ③ / Bundle 用的「核算后库存」过时了要说出来。"""

    def setUp(self):
        import workflow as W
        self.W = W
        self.old = (W.C.step_state, W.signature)

    def tearDown(self):
        self.W.C.step_state, self.W.signature = self.old

    def entry(self, hhmm):
        from datetime import datetime
        return {"kind": "核算后库存", "md5": "abcdef0123", "at": datetime.fromisoformat(f"2026-12-17T{hhmm}:00")}

    def test_reasons(self):
        W = self.W
        W.signature = lambda title: {"TikTok List": ["a", "b"]}
        run = {"ts": "2026-12-17T10:00:05", "who": "x", "status": "ok", "inputs": {"TikTok List": ["a", "b"]}}
        W.C.step_state = lambda title: run
        self.assertEqual(W.stale_reason(self.entry("10:00")), "")
        run["inputs"] = {"TikTok List": ["a"]}                      # 算完以后又加了一份 List
        self.assertIn("又有变化", W.stale_reason(self.entry("10:00")))
        run.update(inputs={"TikTok List": ["a", "b"]}, status="bad", ts="2026-12-17T11:00:00")   # 后来那次没算成
        self.assertIn("没算成", W.stale_reason(self.entry("10:00")))
        W.C.step_state = lambda title: None                          # ① 今天没跑过
        self.assertEqual(W.stale_reason(self.entry("10:00")), "")
        self.assertEqual(W.stale_reason({"kind": "库存表"}), "")      # Lark 原始库存表不管


class RememberLogin(unittest.TestCase):
    """刷新页面（新会话）凭浏览器里的编号认回登录；退出后编号作废。"""

    def test_remember(self):
        from streamlit.testing.v1 import AppTest
        script = """
import time, streamlit as st, nv_core as C
mode = st.session_state.get("mode", "login")
if mode == "login":
    st.session_state["nv_lark"] = {"name": "Ava", "access_token": "a", "refresh_token": "r", "expires_at": time.time() + 3600}
    C.remember_login(st.session_state["nv_lark"])
    st.write("sid=" + st.session_state["nv_sid"])
elif mode == "restore":
    C.restore_login()
    st.write("who=" + (st.session_state.get("nv_lark") or {}).get("name", "-"))
elif mode == "logout":
    C.forget_login()
    st.write("gone=" + str(st.session_state.get("sid_in") not in C._remembered()))
"""
        at = AppTest.from_string(script, default_timeout=30)
        at.run()
        sid = at.markdown[0].value.split("=", 1)[1]
        self.assertEqual(at.session_state["nv_cookie_out"][0], sid)
        import nv_core as C
        self.assertIn(sid, C._remembered())
        rec = C._remembered()[sid]
        # 新会话：模拟浏览器带着编号
        import streamlit as st
        old = st.context.__class__.cookies
        try:
            st.context.__class__.cookies = property(lambda self: {C.REMEMBER_COOKIE: sid})
            at2 = AppTest.from_string(script, default_timeout=30)
            at2.session_state["mode"] = "restore"
            C._remembered()[sid] = rec
            at2.run()
            self.assertEqual(at2.markdown[0].value, "who=Ava")
            at2.session_state["mode"] = "logout"
            at2.session_state["sid_in"] = sid
            at2.run()
            self.assertNotIn(sid, C._remembered())
        finally:
            st.context.__class__.cookies = old


if __name__ == "__main__":
    unittest.main()
