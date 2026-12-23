"""B4 两步流程的验收场景（12-22）。用临时画的 slip，不含真实订单。"""
import hashlib
import io
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NV_OFFLINE_PREVIEW", "1")

import fitz  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import b4_match as M  # noqa: E402
import nv_core as C  # noqa: E402
import nv_report  # noqa: E402

HEAD = "Order ID,日期,履约时间,Tracking ID (Last 4 digital),顾客Handle （customer name in tiktokshop),赠送款式 Style Names,款式 + 库位,尺码 (size),备注,状态_ (status)"
A, B, D, E = "577700000000000001", "577700000000000002", "577700000000000003", "577700000000000004"
TA, TB, TD = "9200190424040715350038", "SPXORF115402882825", "GFUS01086646430038"    # A 和 D 后四位都是 0038
SLIPS = [(A, TA, "amy.nails"), (B, TB, "bella_b"), (D, TD, "dora"), (E, TB, "bella_b")]   # B、E 合并在一个包裹里


def row(oid, trk="", handle="amy.nails", style="Rose Eden ｜ 库位：A-01-02", note="", day="2026/12/20", ful="", status="新增赠送"):
    q = lambda s: '"' + s + '"'  # noqa: E731
    return ",".join([q(oid), day, ful, q(trk), q(handle), q(style), q(style), "M", q(note), q(status)])


def table(*rows, head=HEAD):
    return M.read_table(io.BytesIO(("\ufeff" + "\n".join([head, *rows])).encode()))[0]


def slip_text(oid, trk, buyer):
    return ["Packing Slip", f"Order ID: {oid}", "Created Time: 12/21/2026 12:36:36 AM", f"Tracking number: {trk}",
            "SKU Price", f"Buyer ID: {buyer}", "Buyer Nickname: x"]


def slip_pdf(slips=SLIPS):
    doc = fitz.open()
    for s in slips:
        p = doc.new_page(width=298, height=420)
        for i, line in enumerate(slip_text(*s)):
            p.insert_text((14, 24 + i * 14), line, fontsize=8)
    return doc.tobytes()


def orders(slips=SLIPS):
    return M.read_orders(["\n".join(slip_text(*s)) for s in slips])[0]


def one(fn, *rows, slips=SLIPS, **kw):
    ms = fn(table(*rows, **kw), orders(slips), date(2026, 12, 21))
    return ms[0] if len(ms) == 1 else ms


class Step1(unittest.TestCase):
    def test_match_keeps_leading_zero(self):                                   # 场景 1、4
        m = one(M.identify, row(A, handle=" @amy.nails\n"))
        self.assertEqual((m["kind"], m["trk"], m["t4"]), (M.OK, TA, "0038"))
        self.assertEqual(m["clash"], [TD])                                     # 不同包裹尾号相同 → 提示

    def test_handle_differs(self):                                             # 场景 2
        m = one(M.identify, row(A, handle="someone"))
        self.assertEqual(m["kind"], M.BAD)
        self.assertIn("Handle 不一致", m["why"][0])
        self.assertNotIn("t4", m)

    def test_order_id_differs(self):                                           # 场景 3
        for oid in (A[:-1], A + "9", "577799999999999999", "", "5.777E+17"):
            m = one(M.identify, row(oid))
            self.assertEqual(m["kind"], M.BAD, oid)
            self.assertIn("Order ID 不一致", m["why"][0])

    def test_no_slip_and_old_rows(self):
        self.assertIn("找不到对应 Slip", one(M.identify, row("577799999999999999", handle="nobody"))["why"][0])
        for r in (row("577799999999999999", status="已打包 (Packed)"), row("577799999999999999", day="2026/05/01"),
                  row("577799999999999999", style="")):
            self.assertEqual(one(M.identify, r)["kind"], M.OLD)

    def test_merged_package(self):                                             # 场景 8
        self.assertEqual(one(M.identify, row(f"{B}\n{E}", handle="bella_b"))["trk"], TB)
        # 合并记录里有一单的 Handle 不是这个人 → 不确认
        self.assertEqual(one(M.identify, row(f"{B}\n{A}", handle="bella_b"))["kind"], M.BAD)
        # 同一个人的两单在两个包裹里 → 没法确认标哪个；填了后四位才分得清
        two = [(A, TA, "amy.nails"), (B, TB, "amy.nails")]
        self.assertIn("不同包裹", one(M.identify, row(f"{A}\n{B}"), slips=two)["why"][0])
        self.assertEqual(one(M.verify, row(f"{A}\n{B}", "2825"), slips=two)["order"]["oid"], B)

    def test_one_order_two_trackings(self):
        m = one(M.verify, row(A, TA), slips=[(A, TA, "amy.nails"), (A, TB, "amy.nails")])
        self.assertEqual(m["kind"], M.BAD)


class Step2(unittest.TestCase):
    def test_all_three_match(self):                                            # 场景 6
        m = one(M.verify, row(A, TA))
        self.assertEqual((m["kind"], m["order"]["oid"]), (M.OK, A))

    def test_last4_is_enough(self):                                            # 12-23：只填后四位就能标，前导零、Excel 写法都认
        for trk in ("0038", " 0038\n", "38", "38.0", "'0038", '=""0038""', TA):
            m = one(M.verify, row(A, trk))
            self.assertEqual((m["kind"], m["trk"]), (M.OK, TA), trk)
        self.assertEqual(one(M.verify, row(A, "7ify"), slips=[(A, "1LSD96I001O7IFY", "amy.nails")])["kind"], M.OK)

    def test_same_last4_told_apart(self):                                      # A 和 D 尾号都是 0038
        ms = one(M.verify, row(D, "0038", handle="dora"), row(A, "0038"))
        self.assertEqual([m["order"]["oid"] for m in ms], [D, A])
        self.assertEqual(one(M.verify, row(A, "0038", handle="dora"))["kind"], M.BAD)
        self.assertEqual(one(M.verify, row(D, "0038"))["kind"], M.BAD)
        # 一条记录写了两单、在两个包裹里、尾号又相同 → 分不出来，不标
        two = [(A, TA, "amy.nails"), (D, TD, "amy.nails")]
        m = one(M.verify, row(f"{A}\n{D}", "0038"), slips=two)
        self.assertEqual((m["kind"], m["order"]), (M.BAD, None))
        self.assertIn("没法确认", m["why"][0])

    def test_missing_or_wrong_tracking(self):                                  # 场景 7
        for trk, kind in (("", M.MISSING), ("  ", M.MISSING), ("0039", M.BAD), (TD, M.BAD), ("9.20019E+21", M.BAD),
                          ("cancel了", M.BAD)):
            m = one(M.verify, row(A, trk))
            self.assertEqual(m["kind"], kind, trk)
            self.assertIsNone(m["order"])
            self.assertTrue(m["why"][0])

    def test_identity_still_checked(self):
        self.assertEqual(one(M.verify, row(A, TA, handle="dora"))["kind"], M.BAD)
        m = one(M.verify, row(B, "0038"))
        self.assertEqual((m["kind"], m["order"]), (M.BAD, None))
        self.assertEqual(one(M.verify, row("577799999999999999", TA, status="已打包"))["kind"], M.BAD)

    def test_leading_zero_full_id(self):
        m = one(M.verify, row(A, "0012345678900038"), slips=[(A, "0012345678900038", "amy.nails")])
        self.assertEqual(m["kind"], M.OK)
        self.assertEqual(one(M.verify, row(A, "12345678900038"), slips=[(A, "0012345678900038", "amy.nails")])["kind"], M.BAD)

    def test_separate_full_column(self):
        head = HEAD + ",完整 Tracking ID"
        self.assertEqual(one(M.verify, row(A, "0038") + "," + TA, head=head)["kind"], M.OK)
        self.assertEqual(one(M.verify, row(A, TA) + ",", head=head)["kind"], M.OK)
        self.assertEqual(one(M.verify, row(A, "0038") + ",", head=head)["kind"], M.OK)
        self.assertEqual(one(M.verify, row(A, "9999") + "," + TA, head=head)["kind"], M.BAD)

    def test_duplicate_rows_collapse(self):                                    # 场景 8
        self.assertEqual(len(table(row(A, TA), row(A, TA), row(A, TA, handle="@amy.nails\n"))), 1)
        self.assertEqual(len(table(row(A, TA), row(A, TA, note="2 个都要"))), 2)     # 备注不同的照旧保留

    def test_wrapped_tracking(self):
        for tail in ("63", "FY", "7IFY"):
            t = f"Order ID: {A}\nTracking number: 1LSD96I001\n{tail}\nSKU Price\nBuyer ID: amy.nails"
            self.assertEqual(M.extract_page_meta(t)[1], "1LSD96I001" + tail)


class Page(unittest.TestCase):
    """整页跑：Step 1 不留任何结果；Step 2 用新表；标过的 slip 不再标。"""

    def setUp(self):
        d = self.enterContext(tempfile.TemporaryDirectory())
        self.store = {"files": {}, "metrics": {}, "runlog": []}
        self.logs = []
        self.enterContext(patch.object(C.nv_lark, "DATA_DIR", d))
        self.enterContext(patch.object(C, "_store", return_value=self.store))
        self.enterContext(patch.object(nv_report, "RUN_HOOKS", [self.logs.append]))
        self.enterContext(patch.object(C.nv_store, "save_file"))
        self.saved = {}
        import workflow
        self.enterContext(patch.object(workflow, "save_result", side_effect=lambda n, x: self.saved.__setitem__(n, x)))
        self.slip = slip_pdf()
        self.add("TikTok Slip", self.slip, "slip.pdf")

    def add(self, kind, raw, name):
        raw = raw if isinstance(raw, bytes) else ("\ufeff" + raw).encode()
        self.store["files"].setdefault(kind, []).append(dict(
            kind=kind, raw=raw, md5=hashlib.md5(raw).hexdigest(), name=name, at=C.now_la(), day=C.today(), who="t",
            source="上传", meta={}, df=C._csv_df(raw) if kind == "B4G1" else None))

    def press(self, at, key):
        next(b for b in at.button if (b.key or "").startswith(key)).click().run()
        self.assertFalse(at.exception)

    def pdf(self):
        return next(v for k, v in self.saved.items() if k.endswith(".pdf"))

    def images(self, raw):
        with fitz.open(stream=raw, filetype="pdf") as d:
            return [len(p.get_image_info()) for p in d]

    def test_flow(self):
        rows = [row(A), row(B, handle="bella_b"), row(D, handle="wrong")]
        self.add("B4G1", "\n".join([HEAD, *rows]), "old.csv")
        at = AppTest.from_file(str(ROOT / "apps/b4_annotator.py"), default_timeout=60).run()
        self.press(at, "nv_run_b4_step1")
        ms = at.session_state["b4_step1"]["ms"]
        self.assertEqual([m.get("t4") for m in ms], ["0038", "2825", None])
        self.assertTrue(any("后四位重复" in e.value and "0038" in e.value for e in at.error))
        self.assertFalse(self.logs or self.saved)                              # 没有运行记录、没有结果文件
        self.assertEqual(set(self.store["files"]), {"TikTok Slip", "B4G1"})

        # 切到 Step 2：不默认沿用 Step 1 的旧表
        step2 = at.radio(key="b4_step").options[1]
        at.radio(key="b4_step").set_value(step2).run()
        self.assertFalse(at.exception)
        self.assertEqual(at.selectbox(key="b4_csv2__pick").value, "传一份新的…")
        self.assertFalse([b for b in at.button if (b.key or "").startswith("nv_run_")])

        # 新表到了（场景 5）：默认就用新的，A 标上，B 填错不标
        self.add("B4G1", "\n".join([HEAD, row(A, "0038"), row(B, "0038", handle="bella_b"), rows[2]]), "new.csv")
        at.radio(key="b4_step").set_value(at.radio(key="b4_step").options[0]).run()
        at.radio(key="b4_step").set_value(step2).run()
        self.press(at, "nv_run_开始标注")
        first = self.pdf()
        self.assertEqual(len(self.logs), 1)
        rep = at.session_state["_job"]["selected"]
        self.assertEqual(rep["b4_csv2"][1], "new.csv")
        import csv
        got = list(csv.DictReader(io.StringIO(next(v for k, v in self.saved.items() if k.startswith("B4_核对清单")).decode("utf-8-sig"))))
        self.assertEqual([r["状态"][:2] for r in got], ["✅ ", "⚠️", "⚠️"])

        # 重复执行：同样的输入 → 每页标签数一样，不叠加
        self.press(at, "nv_run_开始标注")
        self.assertEqual(self.images(first), self.images(self.pdf()))
        self.assertEqual(self.images(first)[0], self.images(self.slip)[0] + 1)

        # 把标过的 PDF 当原始 slip 再传 → 拦下，不生成
        self.saved.clear()
        self.store["files"]["TikTok Slip"] = []
        self.add("TikTok Slip", first, "标注过.pdf")
        at.run()
        self.press(at, "nv_run_开始标注")
        self.assertTrue(any("已经标注过" in e.value for e in at.error))
        self.assertFalse(self.saved)


if __name__ == "__main__":
    unittest.main()
