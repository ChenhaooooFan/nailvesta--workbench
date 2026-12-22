"""退货入库 / 其它出库 核算规则（Sisley 12/15）：
待加库存 / 未扣减 → 算；已加库存 / 已扣减 → 跳过；空 → 要核对。按「款式 SKU + 尺码」找库存表 SKU。"""
import os
import sys
from datetime import date

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import inv_rules as R  # noqa: E402

T = date(2026, 12, 15)


def _inv():
    rows = []
    for base, nm in [("NOF041", "Safari Princess"), ("NWF010", "Blooming Malibu"), ("NOJ046", "Peppermint Bow"),
                     ("NOJ048", "Bronze Wild"), ("NPF017", "Wild Berry")]:
        for i, s in enumerate("SML"):
            rows.append({"产品名称": nm if i == 0 else "", "SKU编码": f"{base}-{s}", "当前库存": 10})
    return R.Inventory(pd.DataFrame(rows), "当前库存")


def test_returns_rules():
    df = pd.DataFrame([
        {"处理日期": "12/15/2026", "款式英文名": "", "款式 SKU": "NWF010", "S": "", "M": "1", "L": "1", "是否加库存": "待加库存"},
        {"处理日期": "2026/12/15", "款式英文名": "", "款式 SKU": "NPF017", "S": "", "M": "", "L": "2", "是否加库存": "待加库存"},
        {"处理日期": "12/15/2026", "款式英文名": "", "款式 SKU": "NOF041", "S": "1", "M": "", "L": "", "是否加库存": "已加库存"},
        {"处理日期": "12/15/2026", "款式英文名": "", "款式 SKU": "NOJ048", "S": "", "M": "1", "L": "", "是否加库存": ""},
        {"处理日期": "12/15/2026", "款式英文名": "", "款式 SKU": "NXX999", "S": "", "M": "1", "L": "", "是否加库存": "待加库存"},
        {"处理日期": "12/14/2026", "款式英文名": "", "款式 SKU": "NOF041", "S": "", "M": "3", "L": "", "是否加库存": "待加库存"},
    ])
    r = R.rule_returns(df, T, _inv())
    got = {(m["SKU"], m["数量"], m["表第几行"]) for m in r.moves}
    # 12/21 起：更早日期（第 7 行，12/14）也补算
    assert got == {("NWF010-M", 1, "2"), ("NWF010-L", 1, "2"), ("NPF017-L", 2, "3"), ("NXX999-M", 1, "6"),
                   ("NOF041-M", 3, "7")}
    assert r.picked_rows == 4
    assert [i["说明"] for i in r.infos] == ["已处理过（已加库存），跳过"]
    probs = [p["问题"] for p in r.problems]
    assert any("是否加库存是空的" in p for p in probs)
    assert not any("更早日期" in p for p in probs)
    assert {m["表第几行"] for m in r.marks} == {"2", "3", "6", "7"}
    assert all(m["要改成"] == "是否加库存 = 已加库存" for m in r.marks)


def test_other_outbound_rules():
    df = pd.DataFrame([
        {"日期": "2026/12/15", "扣减原因": "赠送款式", "出库款式": "Peppermint Bow", "尺码": "M", "出库数量": "2",
         "出库款式 SKU": "NOJ046", "扣减更新状态": "未扣减", "父记录": ""},
        {"日期": "12/15/2026", "扣减原因": "破损", "出库款式": "Bronze Wild", "尺码": "S", "出库数量": "",
         "出库款式 SKU": "NOJ048", "扣减更新状态": "未扣减", "父记录": "Peppermint Bow"},
        {"日期": "2026/12/15", "扣减原因": "赠送款式", "出库款式": "Wild Berry", "尺码": "M", "出库数量": "1",
         "出库款式 SKU": "NPF017", "扣减更新状态": "已扣减", "父记录": ""},
        {"日期": "2026/12/15", "扣减原因": "赠送款式", "出库款式": "Safari Princess", "尺码": "", "出库数量": "1",
         "出库款式 SKU": "NOF041", "扣减更新状态": "未扣减", "父记录": ""},
        {"日期": "2026/12/15", "扣减原因": "赠送款式", "出库款式": "Wild Berry", "尺码": "L", "出库数量": "1",
         "出库款式 SKU": "NPF017", "扣减更新状态": "", "父记录": ""},
    ])
    r = R.rule_other_outbound(df, T, _inv())
    got = {(m["SKU"], m["数量"], m["表第几行"]) for m in r.moves}
    assert got == {("NOJ046-M", -2, "2"), ("NOJ048-S", -1, "3")}
    assert [i["说明"] for i in r.infos] == ["已处理过（已扣减），跳过"]
    probs = [p["问题"] for p in r.problems]
    assert any("出库数量没填" in p for p in probs)
    assert any("缺少尺码" in p for p in probs)
    assert any("扣减更新状态是空的" in p for p in probs)
    assert {m["表第几行"] for m in r.marks} == {"2", "3"}
