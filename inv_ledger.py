"""退货入库 / 其它出库 的「已核算」记录（只给这两张表用，别的来源一概不碰）。

为什么要有：这两张表现在会补算「更早日期、还没标已处理」的记录（见 inv_rules.rule_returns / rule_other_outbound）。
Lark 状态栏（已加库存 / 已扣减）是主要的防重复手段，但它靠人工去标；标晚了或忘了，第二天同一条又会被算一遍。
所以人在页面上点「确认已核算」之后，把这些记录的指纹记下来，以后不再算，直到 Lark 状态栏也标好。

怎么记：和「满额送笔活动 / Bundle 配置」一样，写成一条「工作流事件」，同时存本机和 Lark 数据存档。
  · 只有点了「确认」才记；上传、预览、重新试算、算出「不能直接用」都不记。
  · 点错了可以撤销（同一批整批撤销）。
  · 写 Lark 存档在这里是同步写，成败直接告诉人；失败也不丢本机这条，但重启后会丢，页面会明说。
记不上也不会多算：最坏情况就退回到只看 Lark 状态栏。
"""
import json
import uuid
from datetime import datetime
from typing import Iterable, List, Set, Tuple

import archive
import nv_store

EV_CONFIRM = "invledger:confirm"
EV_UNDO = "invledger:undo"
CHUNK = 200          # 一条事件最多放这么多指纹，免得单元格太大


def confirmed(events=None) -> Set[str]:
    """现在有效的「已核算」指纹（撤销过的不算）。"""
    events = archive.events() if events is None else events
    batches = {}
    for e in sorted(events, key=lambda x: x.get("ts", "")):
        k = e.get("event", "")
        d = e.get("data") or {}
        if k == EV_CONFIRM:
            batches.setdefault(d.get("batch"), set()).update(d.get("fps") or [])
        elif k == EV_UNDO:
            batches.pop(d.get("batch"), None)
    return set().union(*batches.values()) if batches else set()


def batches(events=None, scope=None) -> List[dict]:
    """还有效的批次：[{batch, ts, who, T, n, scope}]，新的在前。给页面「撤销」用。
    scope：A = ① 库存核算（美甲），B = B 链库存扣减；None = 全部。"""
    events = archive.events() if events is None else events
    out = {}
    for e in sorted(events, key=lambda x: x.get("ts", "")):
        k = e.get("event", "")
        d = e.get("data") or {}
        if k == EV_CONFIRM:
            b = out.setdefault(d.get("batch"), {"batch": d.get("batch"), "ts": e["ts"], "who": e.get("who", ""),
                                                "T": d.get("T", ""), "n": 0, "scope": d.get("scope", "A")})
            b["n"] += len(d.get("fps") or [])
        elif k == EV_UNDO:
            out.pop(d.get("batch"), None)
    return sorted((b for b in out.values() if scope is None or b["scope"] == scope),
                  key=lambda b: b["ts"], reverse=True)


def _write(kind: str, data: dict, now: datetime, who: str) -> Tuple[bool, str]:
    e = dict(id=uuid.uuid4().hex, day=now.strftime("%Y-%m-%d"), ts=now.isoformat(), who=who or "未署名",
             tool="工作流", status="ok", event=kind, data=data, titles=[], n_check=0)
    archive.event(e)                                # 本机
    if not nv_store.enabled():
        return False, "没连上 Lark 数据存档（Secrets 里没有 LARK_APP_ID / LARK_APP_SECRET）"
    try:                                            # Lark 数据存档：同步写，成败当场知道
        nv_store._create("runlog", {
            "时间": e["ts"], "日期": e["day"], "谁": e["who"], "程序": e["tool"], "结果": e["status"],
            "核对项数": 0, "要核对的事": "", "原始数据": json.dumps(e, ensure_ascii=False)})
    except Exception as ex:  # noqa: BLE001
        return False, str(ex)[:200]
    return True, ""


def confirm(fps: Iterable[str], T, now: datetime, who: str = "", scope: str = "A") -> Tuple[str, bool, str]:
    """把这批记录记成「已核算」。返回 (批次号, 有没有存进 Lark 存档, 失败原因)。
    ① 库存核算页和 B 链库存扣减页读同样两张表，但各自只算自己那一类商品的行；每一页只会确认自己算过的行，
    所以两页共用这份记录不会互相漏算（一行只属于其中一页）。"""
    fps = sorted(set(fps))
    batch = uuid.uuid4().hex[:12]
    ok, err = True, ""
    for i in range(0, len(fps), CHUNK):
        o, er = _write(EV_CONFIRM, {"batch": batch, "T": str(T), "scope": scope, "fps": fps[i:i + CHUNK]}, now, who)
        if not o:
            ok, err = False, er
    return batch, ok, err


def undo(batch: str, now: datetime, who: str = "") -> Tuple[bool, str]:
    return _write(EV_UNDO, {"batch": batch}, now, who)
