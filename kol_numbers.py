"""
NailVesta 深达水单 · 客户单号生成
================================
深达单在 Lark 里没有订单号，BeeShip 的「客户单号*」又是必填，所以由程序生成。规则：

  · 一个发货日期一组：同一天的单共用同一段前缀，前缀第一位固定是 6，后面的数字看起来是随机的。
  · 每单一个连续的尾号，从 01 开始；一天超过 99 单时尾号自动变成 3 位（001、002…），以此类推。
  · 前缀位数 + 尾号位数 = 18 位，全是数字。
  · 导出时按完整单号从大到小排。

为什么「同一天永远得到同一段前缀」：
  线上服务器重新部署后存的东西会清空，所以前缀不是真的随手抽一个再存起来，而是用日期算出来的
  （日期 → 固定的一串看起来随机的数字）。这样同一天不管导出几次、服务器重启没重启，号码都不变；
  不同日期算出来的前缀不一样。前缀的最后一位固定留 0，这样一天的单从 99 涨到 100 时，
  前 99 单的号码也不会变（…0 + 01 和 … + 001 是同一个号）。

为什么还要记一份「谁用了哪个尾号」（存在 .nv_data/kol_numbers.json）：
  同一天第二次导出时，已经给过号的达人保持原来的尾号，新加的达人接着往后排。
  12-17 起每次给了新号，也会在 Lark 数据存档（设置表，键 kol_numbers:日期）另存一份，
  服务器重新部署后从那里读回来（见 waterlabel_rules._kol_ledger_restore）。
  Lark 也读不到时，才按 Lark 表里的先后顺序重新排：只要中间没有删行、没有往前面插行，排出来的结果和原来一样。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from typing import Dict, List, Optional

TOTAL_LEN = 18
FIRST_DIGIT = "6"
_SALT = "NailVesta|深达水单|客户单号|v1"
_KEEP_DAYS = 120
_lock = threading.Lock()


def norm_date(d) -> str:
    """'2026/12/2'、'2026-12-02' → '20261202'。认不出来的原样去掉符号返回。"""
    m = re.match(r"^\s*(\d{4})\D(\d{1,2})\D(\d{1,2})", str(d))
    if m:
        return f"{m.group(1)}{int(m.group(2)):02d}{int(m.group(3)):02d}"
    return re.sub(r"\D", "", str(d))


def prefix16(date, nonce: int = 0) -> str:
    """这一天的 16 位前缀：6 + 14 位由日期算出来的数字 + 0。"""
    h = int(hashlib.sha256(f"{_SALT}|{norm_date(date)}|{nonce}".encode("utf-8")).hexdigest(), 16)
    return FIRST_DIGIT + f"{h % 10 ** 14:014d}" + "0"


def tail_width(max_seq: int) -> int:
    return max(2, len(str(int(max_seq))))


def make_number(prefix: str, seq: int, width: int) -> str:
    """前缀取前 (18 − 尾号位数) 位，后面接补零的尾号。"""
    return prefix[:TOTAL_LEN - width] + f"{int(seq):0{width}d}"


def order_key(handle, name) -> str:
    """认「是不是同一单」用的：优先 Handle（地址以后改了也不变），没有 Handle 用达人名字。"""
    def n(x):
        return re.sub(r"\s+", " ", str(x or "")).strip().casefold()
    return n(handle) or n(name)


def unique_keys(keys: List[str]) -> List[str]:
    """同一天同一个 Handle 出现两次（两个包裹）时，第二个记成 xxx#2。"""
    seen: Dict[str, int] = {}
    out = []
    for k in keys:
        seen[k] = seen.get(k, 0) + 1
        out.append(k if seen[k] == 1 else f"{k}#{seen[k]}")
    return out


# ───────────────────────── 存 / 取 ─────────────────────────
def load(path: Optional[str]) -> dict:
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save(path: str, ledger: dict):
    for d in sorted(ledger)[:-_KEEP_DAYS]:
        ledger.pop(d, None)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False)
    os.replace(tmp, path)


# ───────────────────────── 生成 ─────────────────────────
def assign(date, keys: List[str], ledger: Optional[dict] = None, other_dates=()) -> dict:
    """给这一天的每个 key 一个客户单号。不写盘。

    keys         这一天的单，按 Lark 表里的先后顺序（要先过一遍 unique_keys）。
    ledger       以前记下来的 {日期: {"nonce": n, "seq": {key: 尾号}}}；没有就传 None。
    other_dates  同一份表里的其它日期，用来查前缀会不会撞。
    返回 {"date", "prefix", "width", "nonce", "seq": {key: 尾号}, "numbers": [和 keys 一一对应],
          "new": [这次新给号的 key], "gone": {以前给过号、现在表里没有的 key: 尾号}}
    """
    ledger = ledger or {}
    d8 = norm_date(date)
    entry = ledger.get(d8, {})
    seq = {k: int(v) for k, v in entry.get("seq", {}).items()}
    nxt = max(seq.values(), default=0) + 1
    new = []
    for k in keys:
        if k not in seq:
            seq[k] = nxt
            nxt += 1
            new.append(k)
    width = tail_width(max(seq.values(), default=1))

    # 前缀不能和别的日期撞（前 14 位一样就算撞：一天的单再多，尾号最多占到 4 位，前 14 位始终是前缀）
    taken = set()
    for od, e in ledger.items():
        if od != d8:
            taken.add(prefix16(od, int(e.get("nonce", 0)))[:14])
    for od in other_dates:
        o8 = norm_date(od)
        if o8 != d8 and o8 not in ledger:
            taken.add(prefix16(o8, 0)[:14])
    nonce = int(entry.get("nonce", 0))
    while prefix16(d8, nonce)[:14] in taken:
        nonce += 1
    prefix = prefix16(d8, nonce)

    present = set(keys)
    return {
        "date": d8, "prefix": prefix, "width": width, "nonce": nonce, "seq": seq,
        "numbers": [make_number(prefix, seq[k], width) for k in keys],
        "new": new,
        "gone": {k: v for k, v in seq.items() if k not in present},
    }


def assign_and_save(path: Optional[str], date, keys: List[str], other_dates=()) -> dict:
    """assign + 把尾号记下来。存不了盘（只读环境）也照样返回结果。"""
    with _lock:
        ledger = load(path)
        res = assign(date, keys, ledger, other_dates)
        if path:
            try:
                ledger[res["date"]] = {"nonce": res["nonce"], "seq": res["seq"]}
                _save(path, ledger)
                res["saved"] = True
            except Exception:  # noqa: BLE001
                res["saved"] = False
        return res


# ───────────────────────── 检查 ─────────────────────────
def check_numbers(numbers: List[str]) -> List[str]:
    """导出文件里的客户单号（按文件里的先后顺序）有没有问题。返回问题清单，空 = 没问题。
    只查「号码本身」：18 位纯数字、6 开头、不重复、从大到小。尾号连不连续由 tails_missing 查。"""
    errs = []
    bad_type = [n for n in numbers if not isinstance(n, str)]
    if bad_type:
        errs.append(f"{len(bad_type)} 个客户单号不是文本格式（Excel 会显示成科学计数法）")
    s = [str(n) for n in numbers]
    bad_len = [n for n in s if not re.fullmatch(r"\d{%d}" % TOTAL_LEN, n)]
    if bad_len:
        errs.append(f"{len(bad_len)} 个客户单号不是 {TOTAL_LEN} 位纯数字：{'、'.join(bad_len[:3])}")
    bad_first = [n for n in s if not n.startswith(FIRST_DIGIT)]
    if bad_first:
        errs.append(f"{len(bad_first)} 个客户单号不是 {FIRST_DIGIT} 开头：{'、'.join(bad_first[:3])}")
    dup = sorted({n for n in s if s.count(n) > 1})
    if dup:
        errs.append(f"客户单号重复：{'、'.join(dup[:3])}")
    if s != sorted(s, reverse=True):
        errs.append("客户单号没有按从大到小排")
    return errs


def tails_missing(numbers: List[str], width: int) -> List[int]:
    """尾号应该是 1…最大尾号 连着的；返回中间缺的尾号。"""
    tails = sorted(int(str(n)[-width:]) for n in numbers)
    if not tails:
        return []
    have = set(tails)
    return [i for i in range(1, tails[-1] + 1) if i not in have]
