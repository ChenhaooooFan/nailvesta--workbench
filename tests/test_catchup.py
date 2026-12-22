"""退货入库 / 其它出库：核算日及以前、还没核算的记录都算（Sisley 12/21）+ 防重复核算。
验收用例（核算日 12/21）：12/19、12/20、12/21 未核算正常识别；12/19 已核算不重复；12/18 及更早补录的未核算正常识别；
12/22 不参与；同一文件重复处理不重复；同一批确认两次不重复。B 链页仍按当天，不动。"""
import os
import sys
from datetime import date, datetime

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import archive  # noqa: E402
import inv_ledger as L  # noqa: E402
import inv_rules as R  # noqa: E402
import nv_lark  # noqa: E402

T = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 20, 0)


def _inv():
    rows = []
    for base, nm in [("NOF041", "Safari Princess"), ("NOJ046", "Peppermint Bow"), ("NPF018", "Wild Berry")]:
        for i, s in enumerate("SML"):
            rows.append({"产品名称": nm if i == 0 else "", "SKU编码": f"{base}-{s}", "当前库存": 10})
    return R.Inventory(pd.DataFrame(rows), "当前库存")


def _ret(day, status, sku="NOF041", s="", m="1", l=""):
    return {"处理日期": f"{day} 00:00", "退货 Tracking": "", "款式英文名": "", "款式 SKU": sku, "S": s, "M": m, "L": l,
            "是否加库存": status, "父记录": ""}


def _out(day, status, sku="NOJ046", size="M", qty="1", reason="赠送款式", order=""):
    return {"日期": day, "扣减原因": reason, "Order ID": order, "出库款式": "", "尺码": size, "出库数量": qty,
            "出库款式 SKU": sku, "扣减更新状态": status, "父记录": ""}


def _ret_df():
    return pd.DataFrame([
        _ret("2026/12/19", "待加库存", sku="NOF041", m="1"),
        _ret("2026/12/20", "待加库存", sku="NOJ046", m="2"),
        _ret("2026/12/21", "待加库存", sku="NPF018", m="3"),
        _ret("2026/12/19", "已加库存", sku="NOF041", m="9"),
        _ret("2026/12/18", "待加库存", sku="NOF041", m="", l="4"),     # 补录
        _ret("2026/12/22", "待加库存", sku="NOF041", m="7"),     # 晚于核算日
    ])


def _out_df():
    return pd.DataFrame([
        _out("2026/12/19", "未扣减", sku="NOF041", qty="1"),
        _out("2026/12/20", "未扣减", sku="NOJ046", qty="2"),
        _out("2026/12/21", "未扣减", sku="NPF018", qty="3"),
        _out("2026/12/19", "已扣减", sku="NOF041", qty="9"),
        _out("2026/12/18", "未扣减", sku="NOF041", size="L", qty="4"),   # 补录
        _out("2026/12/22", "未扣减", sku="NOF041", qty="7"),             # 晚于核算日
    ])


def _got(r):
    return sorted((m["SKU"], m["数量"], m["表第几行"]) for m in r.moves)


def test_returns_catch_up_matrix():
    r = R.rule_returns(_ret_df(), T, _inv())
    assert _got(r) == [("NOF041-L", 4, "6"), ("NOF041-M", 1, "2"), ("NOJ046-M", 2, "3"), ("NPF018-M", 3, "4")]
    assert r.picked_rows == 4                       # 12/19 已加库存 和 12/22 都没算
    assert all("补算" in m["说明"] for m in r.moves if m["表第几行"] in ("2", "3", "6"))
    assert "补算" not in next(m["说明"] for m in r.moves if m["表第几行"] == "4")
    assert not r.problems


def test_outbound_catch_up_matrix():
    r = R.rule_other_outbound(_out_df(), T, _inv())
    assert _got(r) == [("NOF041-L", -4, "6"), ("NOF041-M", -1, "2"), ("NOJ046-M", -2, "3"), ("NPF018-M", -3, "4")]
    assert r.picked_rows == 4
    assert not r.problems


def test_same_data_twice_is_same_result():
    a = R.rule_returns(_ret_df(), T, _inv())
    b = R.rule_returns(_ret_df(), T, _inv())
    assert _got(a) == _got(b)
    a = R.rule_other_outbound(_out_df(), T, _inv())
    b = R.rule_other_outbound(_out_df(), T, _inv())
    assert _got(a) == _got(b)


def test_earlier_core_day_not_pulled_forward():
    # 核算 12/19：12/20、12/21、12/22 的不算
    r = R.rule_returns(_ret_df(), date(2026, 12, 19), _inv())
    assert _got(r) == [("NOF041-L", 4, "6"), ("NOF041-M", 1, "2")]


def test_unconfirmable_history_listed_not_counted():
    df = pd.DataFrame([
        _ret("2026/08/07", "", sku="NOF041", m="1"),        # 历史记录，状态空：不知道加没加过
        _ret("", "待加库存", sku="NOF041", m="1"),           # 待加库存但日期没填
        _ret("", "", sku="NVJ014", m=""),                    # 空白行：不吵
    ])
    r = R.rule_returns(df, T, _inv())
    assert r.moves == []
    qs = sorted(p["问题"] for p in r.problems)
    assert len(qs) == 2 and any("是否加库存是空的" in q for q in qs) and any("处理日期没填" in q for q in qs)
    df = pd.DataFrame([_out("2026/08/07", "", qty="1"), _out("", "未扣减"), _out("", "", sku="NVJ014", qty="")])
    r = R.rule_other_outbound(df, T, _inv())
    assert r.moves == []
    assert len(r.problems) == 2


def test_old_done_rows_not_flooding_infos():
    df = pd.DataFrame([_ret("2026/12/01", "已加库存"), _ret("2026/12/21", "已加库存")])
    r = R.rule_returns(df, T, _inv())
    assert [i["说明"] for i in r.infos] == ["已处理过（已加库存），跳过"]      # 只列当天那条


def test_ledger_blocks_double_count_until_lark_marked(tmp_path, monkeypatch):
    monkeypatch.setattr(nv_lark, "DATA_DIR", str(tmp_path))
    assert L.confirmed() == set()
    inv = _inv()
    for rule, df in ((R.rule_returns, _ret_df()), (R.rule_other_outbound, _out_df())):
        r = rule(df, T, inv)
        fps = [m["_fp"] for m in r.marks]
        assert len(fps) == 4 and len(set(fps)) == 4
        # 试算 / 预览：没点确认，结果不变，也没记任何东西
        assert _got(rule(df, T, inv, done=L.confirmed())) == _got(r)
        assert L.confirmed() == set()
        # 正式确认
        batch, ok, err = L.confirm(fps, T, NOW, "tester")
        assert ok is False and "没连上" in err            # 测试环境没有 Lark，本机照样记
        assert L.confirmed() >= set(fps)
        r2 = rule(df, T, inv, done=L.confirmed())
        assert r2.moves == [] and r2.picked_rows == 0
        assert sum("已确认核算过" in i["说明"] for i in r2.infos) == 4
        assert all("只差标记" in m["要改成"] for m in r2.marks) and len(r2.marks) == 4
        # 同一批再确认一次：不多算（集合）
        L.confirm(fps, T, NOW, "tester")
        assert rule(df, T, inv, done=L.confirmed()).moves == []
        # 撤销
        for b in L.batches():
            L.undo(b["batch"], NOW, "tester")
        assert L.confirmed() == set()
        assert _got(rule(df, T, inv, done=L.confirmed())) == _got(r)


def test_ledger_does_not_swallow_new_identical_row(tmp_path, monkeypatch):
    monkeypatch.setattr(nv_lark, "DATA_DIR", str(tmp_path))
    inv = _inv()
    df = pd.DataFrame([_ret("2026/12/20", "待加库存")])
    r = R.rule_returns(df, T, inv)
    L.confirm([m["_fp"] for m in r.marks], T, NOW)
    # 后来又录了一条内容完全一样的新记录：算新的那条，不吞掉
    df2 = pd.DataFrame([_ret("2026/12/20", "待加库存"), _ret("2026/12/20", "待加库存")])
    r2 = R.rule_returns(df2, T, inv, done=L.confirmed())
    assert _got(r2) == [("NOF041-M", 1, "3")]


def test_fingerprint_ignores_status_and_row_position():
    a = R.row_fingerprints(pd.DataFrame([_ret("2026/12/20", "待加库存")]), "ret", R.RET_FP_COLS)
    b = R.row_fingerprints(pd.DataFrame([_ret("2026/12/19", "已加库存", sku="NPF018"),
                                         _ret("12/20/2026", "已加库存")]), "ret", R.RET_FP_COLS)
    assert a[0] == b[1]


def test_bchain_mode_still_today_only():
    class Stub:
        is_bchain = True
        nail_keys = set()
        def add_move(self, res, row_no, order, style, size, qty, sku_hint="", note=""):
            res.moves.append({"表第几行": row_no, "数量": qty, "SKU": sku_hint, "说明": note})
    df = pd.DataFrame([_out("2026/12/20", "未扣减", sku="NSB001", size="", reason="x"),
                       _out("2026/12/21", "未扣减", sku="NSB001", size="", reason="x")])
    r = R.rule_other_outbound(df, T, Stub())
    assert [m["表第几行"] for m in r.moves] == ["3"]
    assert any("更早日期" in p["问题"] for p in r.problems)
    assert not any("_fp" in m for m in r.marks)
