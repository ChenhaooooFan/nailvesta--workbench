# 水单的计算部分（12-07 从 apps/waterlabel.py 原样搬出来，一行没改）：
# 地址解析、按日期筛订单、合并同一收件人、生成水单 / Return Label / 拣货单 / 发货单 PDF。
# 页面在 apps/waterlabel.py，只管显示和按钮。改这里的规则前先跑 tests/regression.py。
import io
import os
import re
from collections import OrderedDict
from datetime import datetime
from typing import Optional

import pandas as pd
import streamlit as st
import workflow as W

import bchain_catalog as BC
import kol_numbers as KN
import nv_core as C
import nv_lark
import waterlabel_type as WT

from nv_report import Report

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import inch
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)
    from reportlab.lib.styles import ParagraphStyle
    REPORTLAB_OK = True
except ImportError:
    REPORTLAB_OK = False

# ============================================================
# 常量
# ============================================================
SENDER_INFO = {
    "name": "NailVesta", "company": None, "phone": "5105089943",
    "country": "US", "state": "CA", "city": "Los Angeles",
    "zip": "90007",
    # 12-04 换新地址：整段写在「地址1」，「地址2」留空（旧地址 515 S Flower St / Floor 18 & 19, STE 1901 / 90071 停用）
    "address1": "1933 S. Broadway, Suite 1160", "address2": None,
}
PACKAGE_DEFAULTS = {
    "channel": "o-USPS-GA-305596-Color",   # B 下单渠道，固定常量（12-04 起）
    "unit": "kg / cm",                  # V 计量单位
    "pieces": 1,                        # W 件数
    "length": 20, "width": 15, "height": 2, "weight": 0.11,
    "cn_name": "穿戴甲", "en_name": "Press On Nails", "qty": 1,
}

# —— 水单 Excel 模板（对齐物流商新版「[订单]-导入模板」，36 列 A–AJ，单行表头，列名不可改）——
# 表头必须原样（含 * 号），物流商按列名解析；旧 26 列「客人水单」已弃用
SHUIDAN_HEADERS = [
    "客户单号*", "下单渠道", "面单备注",
    "寄件人名称*", "寄件人公司", "寄件人国家*", "寄件人城市*", "寄件人省/州*",
    "寄件人邮编*", "寄件人电话*", "寄件人地址1*", "寄件人地址2",
    "收件人名称*", "收件人公司", "收件人国家*", "收件人城市*", "收件人省/州*",
    "收件人邮编*", "收件人电话*", "收件人地址1*", "收件人地址2",
    "计量单位*", "件数*", "长*", "宽*", "高*", "重量*",
    "中文品名*", "英文品名*", "数量*",
    "单件重量", "申报单价", "sku", "海关编码", "原产地", "用途",
]
SIZE_COL = "Size'"
RETURN_LABEL_COL = "Return Label 包裹"

# 正常发货的水单（客人 / 深达）里，这三格不管原始表里写了什么，导出时一律是下面的固定值。
# 写文件前会再统一盖一遍，导出前自检也按这个查。以后换渠道 / 换地址只改上面的 SENDER_INFO / PACKAGE_DEFAULTS。
FIXED_SENDER_FIELDS = {
    "下单渠道": PACKAGE_DEFAULTS["channel"],
    "寄件人地址1*": SENDER_INFO["address1"],
    "寄件人邮编*": SENDER_INFO["zip"],
}
# Return Label 是顾客寄回给我们：寄件人是顾客，我们的地址在「收件人」这边
FIXED_RETURN_FIELDS = {
    "下单渠道": PACKAGE_DEFAULTS["channel"],
    "收件人地址1*": SENDER_INFO["address1"],
    "收件人邮编*": SENDER_INFO["zip"],
}
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# 深达客户单号「谁用了哪个尾号」的记录（规则见 kol_numbers.py）
# 12-17：本机这份重新部署后会清空，所以每次给了新号也在 Lark 数据存档（设置表）另存一份当天的记录，
#        本机没有时从 Lark 读回来。号码怎么排的规则没改。
KOL_LEDGER = os.path.join(nv_lark.DATA_DIR, "kol_numbers.json")
_KOL_RESTORED = {"done": False}

# 需要强制按文本读取的列（防止长数字被读成 float 丢精度）
TEXT_COLUMNS = [
    "Order ID", "Phone", "手机号", "手机号 (1)",
    "查物流 Tracking No.", "打包 Tracking No.",
]

# ============================================================
# 地址解析
# ============================================================
_US_STATES_FULL = {
    "ALABAMA","ALASKA","ARIZONA","ARKANSAS","CALIFORNIA","COLORADO","CONNECTICUT",
    "DELAWARE","FLORIDA","GEORGIA","HAWAII","IDAHO","ILLINOIS","INDIANA","IOWA",
    "KANSAS","KENTUCKY","LOUISIANA","MAINE","MARYLAND","MASSACHUSETTS","MICHIGAN",
    "MINNESOTA","MISSISSIPPI","MISSOURI","MONTANA","NEBRASKA","NEVADA",
    "NEW HAMPSHIRE","NEW JERSEY","NEW MEXICO","NEW YORK","NORTH CAROLINA",
    "NORTH DAKOTA","OHIO","OKLAHOMA","OREGON","PENNSYLVANIA","RHODE ISLAND",
    "SOUTH CAROLINA","SOUTH DAKOTA","TENNESSEE","TEXAS","UTAH","VERMONT",
    "VIRGINIA","WASHINGTON","WEST VIRGINIA","WISCONSIN","WYOMING",
    "DISTRICT OF COLUMBIA","PUERTO RICO",
}
_STATE_ABBR = {"AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA","HI","ID","IL",
"IN","IA","KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH",
"NJ","NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT",
"VA","WA","WV","WI","WY","DC","PR"}
_STATE_FULL_TO_ABBR = {
    "ALABAMA":"AL","ALASKA":"AK","ARIZONA":"AZ","ARKANSAS":"AR","CALIFORNIA":"CA",
    "COLORADO":"CO","CONNECTICUT":"CT","DELAWARE":"DE","FLORIDA":"FL","GEORGIA":"GA",
    "HAWAII":"HI","IDAHO":"ID","ILLINOIS":"IL","INDIANA":"IN","IOWA":"IA","KANSAS":"KS",
    "KENTUCKY":"KY","LOUISIANA":"LA","MAINE":"ME","MARYLAND":"MD","MASSACHUSETTS":"MA",
    "MICHIGAN":"MI","MINNESOTA":"MN","MISSISSIPPI":"MS","MISSOURI":"MO","MONTANA":"MT",
    "NEBRASKA":"NE","NEVADA":"NV","NEW HAMPSHIRE":"NH","NEW JERSEY":"NJ","NEW MEXICO":"NM",
    "NEW YORK":"NY","NORTH CAROLINA":"NC","NORTH DAKOTA":"ND","OHIO":"OH","OKLAHOMA":"OK",
    "OREGON":"OR","PENNSYLVANIA":"PA","RHODE ISLAND":"RI","SOUTH CAROLINA":"SC",
    "SOUTH DAKOTA":"SD","TENNESSEE":"TN","TEXAS":"TX","UTAH":"UT","VERMONT":"VT",
    "VIRGINIA":"VA","WASHINGTON":"WA","WEST VIRGINIA":"WV","WISCONSIN":"WI","WYOMING":"WY",
    "DISTRICT OF COLUMBIA":"DC","PUERTO RICO":"PR",
}


def state_to_abbr(state: str) -> str:
    if not state: return ""
    s = state.strip().upper()
    if s in _STATE_FULL_TO_ABBR: return _STATE_FULL_TO_ABBR[s]
    if s in _STATE_ABBR: return s
    return state if len(state) == 2 else state


def _is_zip(s): return bool(re.fullmatch(r"\d{5}(-\d{4})?", s.strip()))


def _is_phone_line(s):
    if re.match(r"^[\sa]*\(?\+?1?\)?[\s\-\.]?\(?\d{3}\)?[\s\-\.]?\d{3}[\s\-\.]?\d{4}", s.strip()):
        return True
    return bool(re.match(r"^(Tel|Phone|WhatsApp)\s*[:：]", s.strip(), re.I))


def _normalize_state(tok):
    t = tok.strip().upper()
    if t in _US_STATES_FULL: return t
    if t in _STATE_ABBR: return t
    return None


def _clean_phone(s):
    digits = re.sub(r"\D", "", s)
    if digits.startswith("1") and len(digits) == 11: digits = digits[1:]
    return digits


def _clean_street(s):
    s = re.sub(r"\(([^)]*)\)", r" \1", s)
    s = re.sub(r"#\s+", "#", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def is_return_label(val) -> bool:
    if val is None: return False
    if isinstance(val, bool): return val
    if isinstance(val, (int, float)):
        try:
            if pd.isna(val): return False
        except Exception:
            pass
        return float(val) >= 1.0
    if pd.isna(val): return False
    s = str(val).strip().lower()
    if not s or s == "nan" or s == "none" or s == "0" or s == "0.0":
        return False
    truthy = {"true", "1", "1.0", "yes", "y", "是", "✓", "✔", "✅",
              "勾选", "checked", "x", "t", "已选"}
    return s in truthy


def parse_free_address(text: str) -> dict:
    if not isinstance(text, str): return {}
    s = text.strip().rstrip(",").strip()
    s = s.replace("，", ",").replace("　", " ")
    # 换行当逗号：分行写的地址，行与行就是街道/城市的分界（"1007 130TH ST SW\nEVERETT"）
    s = re.sub(r"\s*,?\s*\n\s*", ", ", s)
    s = re.sub(r"\s+", " ", s)

    zip_matches = list(re.finditer(r"\b(\d{5})(-\d{4})?\b", s))
    zip_code = ""
    zip_match = None
    if zip_matches:
        zip_match = zip_matches[-1]
        zip_code = zip_match.group(1)

    state = ""
    state_pos = None
    if zip_match:
        zs = zip_match.start()
        ze = zip_match.end()
        ws = max(0, zs - 30)
        we = min(len(s), ze + 10)
        window = s[ws:we]
        window_upper = window.upper()
        # 邮编前面可能不止一个"州"：街道名也会叫州名（"3554 W Ohio St Chicago, IL"），
        # 城市也会（"Indiana, PA"）。真正的州紧挨在邮编前面，所以取离邮编最近的那个
        cands = []  # (起点, 终点, 州缩写)
        for full, abbr in _STATE_FULL_TO_ABBR.items():
            for m in re.finditer(r"\b" + re.escape(full) + r"\b", window_upper):
                cands.append((ws + m.start(), ws + m.end(), abbr))
        for m in re.finditer(r"\b([A-Za-z]{2})\b", window):
            tok = m.group(1).upper()
            if tok in _STATE_ABBR:
                cands.append((ws + m.start(), ws + m.end(), tok))
        before_zip = [c for c in cands if c[1] <= zs]
        if before_zip:
            # 终点相同取更长的（West Virginia 而不是 Virginia）
            state_pos, _, state = max(before_zip, key=lambda c: (c[1], -c[0]))
        elif cands:
            state_pos, _, state = min(cands)  # 州写在邮编后面（"60624 IL"）
    if not state and not zip_match:
        # 没邮编时州在地址最后，取最靠后的州全称（"77 Texas St Dallas Texas" 认后一个）
        s_upper = s.upper()
        cands = []
        for full, abbr in _STATE_FULL_TO_ABBR.items():
            for m in re.finditer(r"\b" + re.escape(full) + r"\b", s_upper):
                cands.append((m.start(), m.end(), abbr))
        if cands:
            state_pos, _, state = max(cands, key=lambda c: (c[1], -c[0]))

    if state_pos is not None and zip_match is not None:
        cut = min(state_pos, zip_match.start())
    elif zip_match is not None:
        cut = zip_match.start()
    elif state_pos is not None:
        cut = state_pos
    else:
        cut = len(s)
    before = s[:cut].rstrip(" ,.\t\n")

    if "," in before:
        parts = [p.strip() for p in before.split(",") if p.strip()]
        if len(parts) >= 2:
            city = parts[-1]
            street = ", ".join(parts[:-1])
        else:
            street = parts[0]; city = ""
    else:
        words = before.split()
        if len(words) >= 4:
            street_kw = {"st","street","dr","drive","rd","road","ave","avenue","blvd",
                         "ln","lane","ct","court","way","cir","circle","pkwy","parkway",
                         "pl","place","hwy","highway","xing","crossing","ter","terrace",
                         "sq","square","trl","trail","plz","plaza"}
            apt_kw = {"apt","suite","ste","unit","#","no.","no"}
            last_idx = -1
            for i in range(len(words) - 1, -1, -1):
                wc = words[i].lower().rstrip(".,#").lstrip("#")
                if wc in street_kw:
                    last_idx = i; break
                if wc in apt_kw:
                    j = i + 1
                    # 单元号紧跟在 apt/unit/suite 之后，可能是数字、字母(如 "Unit C")
                    # 或两者组合(如 "12B")，不能因为它是大写字母就误判成城市名的开头
                    if j < len(words) and re.fullmatch(r"[A-Za-z0-9]{1,5}\.?#?", words[j]):
                        j += 1
                    last_idx = j - 1 if j > i + 1 else i
                    break
            # 街道关键词（Blvd/St 等）后若紧跟门牌补充（#80 / Apt 6 / Unit C / Ste 200），
            # 应并入街道，否则会被当成城市名开头（"3705 W Pico Blvd #80" 误判城市 "#80 Los Angeles"）
            while 0 <= last_idx < len(words) - 1:
                nl = words[last_idx + 1].lower().strip(".,")
                if nl.startswith("#") or re.fullmatch(r"#?\d+[a-z]?", nl):
                    last_idx += 1
                elif nl in apt_kw:
                    last_idx += 1
                    if (last_idx + 1 < len(words)
                            and re.fullmatch(r"#?[A-Za-z0-9\-]{1,6}\.?", words[last_idx + 1])):
                        last_idx += 1
                else:
                    break
            if 0 <= last_idx < len(words) - 1:
                street = " ".join(words[:last_idx + 1])
                city = " ".join(words[last_idx + 1:])
            elif len(words) >= 2:
                city = words[-1]; street = " ".join(words[:-1])
            else:
                street = before; city = ""
        else:
            street = before; city = ""

    return {
        "street": street.strip(" ,."),
        "city": city.strip(" ,.").title() if city else "",
        "state": state,
        "zip": zip_code,
    }


def _state_from_segment(seg: str):
    original = str(seg or "").strip(" ,")
    if not original:
        return None
    upper = original.upper().replace(".", "")

    if upper in _STATE_ABBR:
        return "", upper
    if upper in _STATE_FULL_TO_ABBR:
        return "", _STATE_FULL_TO_ABBR[upper]

    for full, abbr in sorted(_STATE_FULL_TO_ABBR.items(), key=lambda x: -len(x[0])):
        m = re.search(r"(?:^|\s)" + re.escape(full) + r"$", upper)
        if m:
            before = original[:m.start()].strip(" ,")
            return before, abbr

    m = re.search(r"(?:^|\s)([A-Z]{2})$", upper)
    if m and m.group(1) in _STATE_ABBR:
        before = original[:m.start()].strip(" ,")
        return before, m.group(1)

    return None


def _split_address_components(addr_lines: list, zip_code: str = "") -> dict:
    info = {
        "street": "", "street2": "", "city": "", "state": "",
        "country": "United States", "zip": zip_code or "",
    }

    cleaned = []
    for ln in addr_lines:
        if not ln:
            continue
        t = str(ln).strip()
        if re.fullmatch(r"(?i)(United States|USA|US)", t.strip(" ,")):
            continue
        if _is_zip(t):
            continue
        cleaned.append(t)

    combined = ", ".join(cleaned)
    combined = re.sub(r"\b(United States|USA|US)\b", "", combined, flags=re.I)

    zips = list(re.finditer(r"\b(\d{5})(?:-\d{4})?\b", combined))
    if zips:
        zip_match = None
        if info["zip"]:
            for z in reversed(zips):
                if z.group(1) == info["zip"]:
                    zip_match = z
                    break
        if zip_match is None and not info["zip"]:
            zip_match = zips[-1]
            info["zip"] = zip_match.group(1)
        if zip_match is not None:
            combined = (combined[:zip_match.start()] + combined[zip_match.end():]).strip(" ,")

    parts = [p.strip() for p in combined.split(",") if p.strip()]

    state_part_idx = None
    city_in_state_part = ""
    state_abbr = ""
    for idx in range(len(parts) - 1, -1, -1):
        cand = _state_from_segment(parts[idx])
        if cand:
            city_in_state_part, state_abbr = cand
            state_part_idx = idx
            break

    if state_part_idx is not None:
        info["state"] = state_abbr
        trailing_parts = parts[state_part_idx + 1:]

        if city_in_state_part:
            info["city"] = city_in_state_part
            street_parts = parts[:state_part_idx]
        else:
            if state_part_idx - 1 >= 0:
                info["city"] = parts[state_part_idx - 1]
                street_parts = parts[:state_part_idx - 1]
            else:
                street_parts = []

        if street_parts:
            info["street"] = _clean_street(", ".join(street_parts))
        if trailing_parts:
            info["street2"] = _clean_street(" ".join(trailing_parts))
        return info

    if cleaned:
        info["street"] = _clean_street(cleaned[0])
        if len(cleaned) > 1:
            info["street2"] = _clean_street(" ".join(cleaned[1:]))
    return info


def parse_shipping_info(text):
    if not isinstance(text, str):
        return {}

    text = text.replace("，", ",").replace("　", " ")

    lines = [ln.strip() for ln in text.replace("\r", "").split("\n") if ln.strip()]
    while lines and re.search(r"[一-鿿]", lines[0]) and len(lines[0]) > 15:
        lines.pop(0)
    if not lines:
        return {}

    info = {
        "name": "", "phone": "", "street": "", "street2": "",
        "city": "", "state": "", "country": "United States", "zip": "",
    }

    zip_idx = None
    for i in range(len(lines) - 1, -1, -1):
        if _is_zip(lines[i]):
            zip_idx = i
            info["zip"] = lines[i].strip()[:5]
            break
    if not info["zip"]:
        zip_matches = list(re.finditer(r"\b(\d{5})(?:-\d{4})?\b", text))
        if zip_matches:
            info["zip"] = zip_matches[-1].group(1)

    _PHONE_RE = re.compile(
        r'\(?\+?1?\)?[\s\-\.]?\(?\d{3}\)?[\s\-\.]?\d{3}[\s\-\.]?\d{4}'
    )
    phone_idx = None
    phone_suffix = ""
    for i, ln in enumerate(lines):
        if i == zip_idx:
            continue
        m = _PHONE_RE.search(ln)
        if m:
            info["phone"] = _clean_phone(m.group(0))
            phone_idx = i
            after = ln[m.end():].strip(" ,\t")
            if after:
                phone_suffix = after
            break

    if phone_idx is not None:
        m = _PHONE_RE.search(lines[phone_idx])
        before_phone = lines[phone_idx][:m.start()].strip(" ,") if m else ""
        if before_phone and not re.fullmatch(r"(?i)(United States|USA|US)", before_phone):
            info["name"] = before_phone
        else:
            for i in range(phone_idx):
                clean = re.sub(r"^Name\s*[:：]\s*", "", lines[i], flags=re.I).strip(" ,")
                if (
                    clean
                    and not _is_phone_line(clean)
                    and not _is_zip(clean)
                    and not re.fullmatch(r"(?i)(United States|USA|US)", clean)
                ):
                    info["name"] = clean
                    break

    if not info["name"]:
        for i, ln in enumerate(lines):
            clean = str(ln).strip(" ,")
            if i in ([phone_idx] if phone_idx is not None else []) or i == zip_idx:
                continue
            if (
                clean
                and not _is_phone_line(clean)
                and not _is_zip(clean)
                and not re.fullmatch(r"(?i)(United States|USA|US)", clean)
            ):
                info["name"] = clean
                break

    start = (phone_idx + 1) if phone_idx is not None else 1
    addr_lines = []
    if phone_suffix:
        addr_lines.append(phone_suffix)
    for i in range(start, len(lines)):
        if i == zip_idx:
            continue
        ln = re.sub(r"^(Address|Street|Apt|Suite)\s*[:：]\s*", "", lines[i], flags=re.I).strip()
        if ln:
            addr_lines.append(ln)

    addr = _split_address_components(addr_lines, info["zip"])
    info.update(addr)
    info["state"] = state_to_abbr(info.get("state", ""))
    info["street"] = _clean_street(info.get("street", ""))
    info["street2"] = _clean_street(info.get("street2", "")) if info.get("street2") else ""
    return info


# ============================================================
# 数据加载
# ============================================================
@st.cache_data(show_spinner=False)
def load_lark_data(file_bytes: bytes) -> pd.DataFrame:
    df = pd.read_csv(
        io.BytesIO(file_bytes),
        dtype={col: str for col in TEXT_COLUMNS},
        keep_default_na=True,
    )
    df = WT.normalize_type_column(df)   # 列名去 BOM/空格 + 统一出「水单类型」列（新字段优先，兼容旧「客诉类型」）
    if "日期" not in df.columns:
        raise ValueError("缺少必要字段「日期」")
    df["日期"] = df["日期"].astype(str).str.strip()

    for col in TEXT_COLUMNS + ["Handle"]:
        if col in df.columns:
            df[col] = (
                df[col].astype(str).str.strip()
                .replace({"nan": "", "None": "", "null": "", "NaN": ""})
            )
            df[col] = df[col].replace("", pd.NA)

    return df


def check_type_field(df: pd.DataFrame) -> str:
    """上传的表有没有「水单类型」（或旧「客诉类型」）字段。返回 '' 表示有；否则返回要显示的错误。"""
    if WT.type_field_status(df) == "missing" and WT.TYPE_COL not in df.columns:
        return ("这份表里找不到「水单类型」列（旧版叫「客诉类型」），所以没法区分深度达人和客户单。"
                "请回 Lark 导出时把「水单类型」列带上再上传。")
    return ""


def count_corrupted_order_ids(df: pd.DataFrame) -> int:
    """检测被 Excel 打开保存过的 CSV：Order ID 变成科学计数法(5.77E+17)，末位精度已永久丢失"""
    if "Order ID" not in df.columns:
        return 0
    s = df["Order ID"].dropna().astype(str)
    return int(s.str.contains(r"[eE]\+", regex=True).sum())


def warn_if_corrupted_order_ids(df: pd.DataFrame):
    bad = count_corrupted_order_ids(df)
    if bad > 0:
        st.error(
            f"🚨 检测到 {bad} 行 Order ID 是科学计数法（如 5.77E+17）——"
            "这份 CSV 曾被 Excel 打开并保存过，18 位订单号末尾已永久丢失，"
            "水单会打错单号、面单核对会全部对不上。"
            "请回 Lark 重新导出 CSV 直接上传，不要用 Excel 打开后另存。"
        )


def warn_if_corrupted_tracking(df: pd.DataFrame):
    """检测被 Excel 打开保存过的 CSV：打包 Tracking No. 变成科学计数法(9.4e+21)，精度已永久丢失"""
    if "打包 Tracking No." not in df.columns:
        return
    s = df["打包 Tracking No."].dropna().astype(str)
    bad = int(s.str.contains(r"[eE]\+", regex=True).sum())
    if bad > 0:
        st.error(
            f"🚨 检测到 {bad} 行「打包 Tracking No.」是科学计数法（如 9.40013E+21）——"
            "这份 CSV 曾被 Excel 打开并保存过，Tracking 号末尾已永久丢失，无法恢复，"
            "发货单 PDF 会显示这个坏值。"
            "请回 Lark 重新导出 CSV 直接上传，不要用 Excel 打开后另存。"
        )


def _clean_str(v) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (ValueError, TypeError):
        pass
    s = str(v).strip()
    return "" if s.lower() in {"nan", "none", "null"} else s


def filter_orders_for_date(df, target_date):
    is_date = df["日期"] == target_date
    has_order_id = df["Order ID"].notna() if "Order ID" in df.columns else pd.Series([False] * len(df), index=df.index)
    has_shipping = df["Shipping Info"].notna() if "Shipping Info" in df.columns else pd.Series([False] * len(df), index=df.index)
    type_a = is_date & has_order_id & has_shipping

    is_deep_kol = df["水单类型"].map(WT.is_kol_value) if "水单类型" in df.columns else pd.Series([False] * len(df), index=df.index)
    has_addr = df["地址"].notna() if "地址" in df.columns else pd.Series([False] * len(df), index=df.index)
    has_kol_name = (
        df["达人Name"].notna() if "达人Name" in df.columns
        else df["Handle"].notna() if "Handle" in df.columns
        else pd.Series([False] * len(df), index=df.index)
    )
    type_b = is_date & is_deep_kol & has_addr & has_kol_name

    out = df[type_a | type_b].copy()

    def make_id(r):
        oid = _clean_str(r.get("Order ID"))
        if oid:
            return oid
        handle = _clean_str(r.get("Handle"))
        name = _clean_str(r.get("达人Name"))
        if handle:
            return f"KOL-{handle}"
        if name:
            return f"KOL-{name}"
        return "KOL-未知"

    out["Order ID"] = out.apply(make_id, axis=1)
    return out


def split_orders_by_type(orders: pd.DataFrame) -> dict:
    if RETURN_LABEL_COL in orders.columns:
        is_ret = orders[RETURN_LABEL_COL].apply(is_return_label)
    else:
        is_ret = pd.Series([False] * len(orders), index=orders.index)

    is_kol = orders["水单类型"].map(WT.is_kol_value) if "水单类型" in orders.columns else pd.Series([False] * len(orders), index=orders.index)

    return {
        "kol":               orders[ is_kol].copy(),
        "customer":          orders[~is_kol].copy(),
        "return_label_kol":  orders[ is_ret &  is_kol].copy(),
        "return_label_cust": orders[ is_ret & ~is_kol].copy(),
    }


def is_kol_order(row) -> bool:
    return WT.is_kol_value(row.get("水单类型"))


def _get_kol_name(row) -> str:
    name = _clean_str(row.get("达人Name"))
    if name:
        return name
    return _clean_str(row.get("Handle"))


def _strip_leading_name(addr: str, name: str) -> str:
    """达人地址第一行常把收件人姓名又写了一遍，解析前剥离，避免姓名混进街道。
    只做严格等值匹配（忽略大小写/空白），不会误删真实街道。"""
    if not addr or not name:
        return addr

    def norm(s):
        return re.sub(r"\s+", " ", str(s)).strip().lower()

    n = norm(name)
    if not n:
        return addr

    lines = addr.split("\n")
    while lines and norm(lines[0]) == n:          # 多行：整行等于姓名
        lines.pop(0)
    addr = "\n".join(lines).strip()

    # 单行形式："Sarah Ferguson, 179 Cape Pointe Circle, ..."
    first = addr.split("\n")[0]
    m = re.match(r"\s*(.+?)\s*,", first)
    if m and norm(m.group(1)) == n:
        rest = first[first.find(",") + 1:].strip()
        tail = addr.split("\n")[1:]
        addr = "\n".join(([rest] if rest else []) + tail).strip()
    return addr


def get_recipient_info(row) -> dict:
    if is_kol_order(row):
        addr_raw = _clean_str(row.get("地址"))
        kol_name = _get_kol_name(row)
        # 先剥离地址里重复的收件人姓名，再解析
        parsed = parse_free_address(_strip_leading_name(addr_raw, kol_name))
        # 从"手机号"列读取电话，fallback 到"手机号 (1)"列
        raw_phone = _clean_str(row.get("手机号")) or _clean_str(row.get("手机号 (1)"))
        phone = _clean_phone(raw_phone) if raw_phone else ""
        return {
            "name": kol_name, "phone": phone,
            "street": parsed.get("street", ""), "street2": "",
            "city": parsed.get("city", ""), "state": parsed.get("state", ""),
            "country": "United States", "zip": parsed.get("zip", ""),
        }
    else:
        ship = parse_shipping_info(row.get("Shipping Info", ""))
        return {
            "name": ship.get("name", ""), "phone": ship.get("phone", ""),
            "street": ship.get("street", ""), "street2": ship.get("street2", ""),
            "city": ship.get("city", ""), "state": ship.get("state", ""),
            "country": ship.get("country", "United States"), "zip": ship.get("zip", ""),
        }


# ============================================================
# 同一收件人合并：人名 + 地址完全一样 = 同一个包裹 = 只打一张 label
# ============================================================
def _recipient_merge_key(row):
    """人名和地址都一样才算同一个包裹（只忽略大小写和多余空格）。
    姓名或街道解析不出来的行返回 None、不参与合并，避免几条坏地址被误并成一单。"""
    info = get_recipient_info(row)
    if not str(info["name"]).strip() or not str(info["street"]).strip():
        return None
    parts = [info["name"], info["street"], info.get("street2") or "",
             info["city"], state_to_abbr(info["state"]), info["zip"]]
    return tuple(re.sub(r"\s+", " ", str(p)).strip().casefold() for p in parts)


def merge_orders_by_recipient(orders: pd.DataFrame) -> tuple:
    """Lark 里同一个包裹常因款式/尺码不同拆成多条记录，水单里只能出一行，否则会多打 label、多付邮费。

    每个收件人保留第一条记录；被并掉的记录里只要有一条勾了 Return Label，保留行也算勾选。
    返回 (合并后的 orders, [{"name", "count", "order_ids"}])。
    """
    first_idx, groups = {}, {}
    keep = []
    for idx, r in orders.iterrows():
        key = _recipient_merge_key(r)
        if key is None or key not in first_idx:
            keep.append(idx)
            if key is not None:
                first_idx[key] = idx
                groups[key] = [idx]
        else:
            groups[key].append(idx)

    out = orders.loc[keep].copy()
    merged = []
    for key, idxs in groups.items():
        if len(idxs) == 1:
            continue
        head = idxs[0]
        if RETURN_LABEL_COL in orders.columns and not is_return_label(out.at[head, RETURN_LABEL_COL]):
            for i in idxs[1:]:
                if is_return_label(orders.at[i, RETURN_LABEL_COL]):
                    out.at[head, RETURN_LABEL_COL] = orders.at[i, RETURN_LABEL_COL]
                    break
        order_ids = list(dict.fromkeys(
            oid for oid in (_order_no(orders.loc[i]) for i in idxs) if oid
        ))
        merged.append({
            "name": get_recipient_info(orders.loc[head])["name"],
            "count": len(idxs),
            "order_ids": order_ids,
        })
    return out, merged


def show_merge_notice(merged: list, n_before: int, n_after: int):
    if not merged:
        return
    lines = []
    for m in merged:
        line = f"- {m['name']}：{m['count']} 条记录 → 1 张 label"
        if len(m["order_ids"]) > 1:
            line += f"（订单号不同：{'、'.join(m['order_ids'])}，水单里填的是第一个）"
        lines.append(line)
    st.info(
        f"人名和地址完全一样的记录已合并成一个包裹、只打一张 label（{n_before} 条记录 → {n_after} 张 label）：\n"
        + "\n".join(lines)
        + "\n\n打完 label 后，请把这个 Tracking No. 填到该收件人的每一条记录上，第二步才能把它们合成一张发货单。"
    )


# ============================================================
# 地址完整性校验
# ============================================================
def _is_blank_value(v) -> bool:
    if v is None:
        return True
    try:
        if pd.isna(v):
            return True
    except (ValueError, TypeError):
        pass
    s = str(v).strip()
    return s == "" or s.lower() in {"nan", "none", "null"}


def _valid_us_zip(v) -> bool:
    if _is_blank_value(v):
        return False
    return bool(re.fullmatch(r"\d{5}(-\d{4})?", str(v).strip()))


def _valid_us_state(v) -> bool:
    if _is_blank_value(v):
        return False
    return state_to_abbr(str(v).strip()).upper() in _STATE_ABBR


def _format_original_address(row) -> str:
    if is_kol_order(row):
        return _clean_str(row.get("地址"))
    return _clean_str(row.get("Shipping Info"))


def validate_address_info(row, label_kind: str = "正常发货") -> list:
    info = get_recipient_info(row)
    # Return Label 里 get_recipient_info 拿到的是"寄件人"（顾客/达人寄回给我们）；
    # 正常发货 / 深达 里拿到的都是"收件人"
    role = "发件人" if label_kind == "Return Label" else "收件人"
    issues = []

    def add_issue(field, message, level="严重"):
        issues.append({
            "影响Label": label_kind,
            "对象": role,
            "订单号": _clean_str(row.get("Order ID")),
            "水单类型": _clean_str(row.get("水单类型")),
            "问题等级": level,
            "问题字段": field,
            "问题说明": message,
            "解析姓名": str(info.get("name", "") or "").strip(),
            "解析电话": str(info.get("phone", "") or "").strip(),
            "解析地址一": str(info.get("street", "") or "").strip(),
            "解析地址二": str(info.get("street2", "") or "").strip(),
            "解析城市": str(info.get("city", "") or "").strip(),
            "解析州": state_to_abbr(str(info.get("state", "") or "").strip()),
            "解析邮编": str(info.get("zip", "") or "").strip(),
            "原始地址信息": _format_original_address(row),
        })

    raw_addr = _format_original_address(row)
    if _is_blank_value(raw_addr):
        add_issue("原始地址", "原始地址信息为空，无法生成可用 Label")
        return issues

    if _is_blank_value(info.get("name")):
        add_issue(f"{role}姓名", f"{role}姓名缺失或没有被程序识别出来")

    phone = str(info.get("phone", "") or "").strip()
    if _is_blank_value(phone):
        if is_kol_order(row):
            add_issue(f"{role}电话", f"{role}电话缺失；深度达人单可人工确认是否允许为空", level="提醒")
        else:
            add_issue(f"{role}电话", f"{role}电话缺失")
    elif not re.fullmatch(r"\d{10}", phone):
        add_issue(f"{role}电话", f"{role}电话格式异常：{phone}，建议为 10 位美国电话", level="提醒")

    if _is_blank_value(info.get("street")):
        add_issue(f"{role}地址一", f"{role}街道地址 Address 1 缺失")
    if _is_blank_value(info.get("city")):
        add_issue(f"{role}城市", f"{role}城市 City 缺失或没有被程序识别出来")

    state = str(info.get("state", "") or "").strip()
    if _is_blank_value(state):
        add_issue(f"{role}州", f"{role}州 State 缺失或没有被程序识别出来")
    elif not _valid_us_state(state):
        add_issue(f"{role}州", f"{role}州 State 格式异常：{state}，应为美国州缩写或州全称")

    zip_code = str(info.get("zip", "") or "").strip()
    if _is_blank_value(zip_code):
        add_issue(f"{role}邮编", f"{role}邮编 Zip Code 缺失或没有被程序识别出来")
    elif not _valid_us_zip(zip_code):
        add_issue(f"{role}邮编", f"{role}邮编 Zip Code 格式异常：{zip_code}，应为 5 位或 ZIP+4")

    if str(info.get("name", "") or "").strip().lower() in {"united states", "usa", "us"}:
        add_issue(f"{role}姓名", f"{role}姓名被误识别为国家，请检查原始 Shipping Info")

    return issues


def build_address_issue_report(orders: pd.DataFrame, label_kind: str = "正常发货") -> pd.DataFrame:
    all_issues = []
    if orders is None or len(orders) == 0:
        return pd.DataFrame(columns=[
            "影响Label", "对象", "订单号", "水单类型", "问题等级", "问题字段",
            "问题说明", "解析姓名", "解析电话", "解析地址一", "解析地址二",
            "解析城市", "解析州", "解析邮编", "原始地址信息",
        ])
    for _, row in orders.iterrows():
        all_issues.extend(validate_address_info(row, label_kind=label_kind))
    return pd.DataFrame(all_issues)


def address_report_csv(report: pd.DataFrame) -> bytes:
    return report.to_csv(index=False).encode("utf-8-sig")

# ============================================================
# 文件 3：水单 Excel（正常发货：NailVesta → 客户）
# ============================================================
def _combine_address(street: str, street2: str) -> str:
    street = (street or "").strip()
    street2 = (street2 or "").strip()
    if street and street2:
        return f"{street}, {street2}"
    return street or street2


# 灰色高亮列（1-indexed，对齐新模板样例中填灰底 C0C0C0 的列）
# = 物流商要求/固定字段块：B 下单渠道 + D–M（寄件人整段 + 收件人名称）
#   + O–T（收件人国家/城市/州/邮编/电话/地址1）+ V–AD（包裹规格 + 品名 + 数量）
# 高亮按「列位置」而非内容，正常单与退货单收/发件人互换也不变 → 两者共用同一套
SHUIDAN_HL_COLS = (
    {2}
    | set(range(4, 14))     # D–M
    | set(range(15, 21))    # O–T
    | set(range(22, 31))    # V–AD
)
HL_FILL_RGB = "C0C0C0"


def _write_shuidan_workbook(rows_data: list) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill

    hl_fill = PatternFill("solid", fgColor=HL_FILL_RGB)
    hl_font = Font(name="宋体", size=14, bold=True)
    plain_font = Font(name="Calibri", size=11)
    center = Alignment(horizontal="center", vertical="center")

    wb = Workbook()
    ws = wb.active
    ws.title = "订单"

    # 第 1 行：列头（单行表头，列名不可改；整行灰底 + 宋体14 粗体居中）
    for c, h in enumerate(SHUIDAN_HEADERS, 1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font = hl_font
        cell.alignment = center
        cell.fill = hl_fill

    # 第 2 行起：数据。高亮列灰底 + 宋体14 粗体居中，其余列 Calibri 普通
    for r_idx, row_vals in enumerate(rows_data, 2):
        for c, val in enumerate(row_vals, 1):
            cell = ws.cell(row=r_idx, column=c, value=val)
            if c in SHUIDAN_HL_COLS:
                cell.font = hl_font
                cell.fill = hl_fill
                cell.alignment = center
            else:
                cell.font = plain_font

    # 防止长订单号/电话/邮编被 Excel 转成科学计数法或丢掉前导零
    # A 客户单号 / I 寄件人邮编 / J 寄件人电话 / R 收件人邮编 / S 收件人电话
    for col_idx in (1, 9, 10, 18, 19):
        for row in ws.iter_rows(min_row=2, min_col=col_idx, max_col=col_idx):
            for cell in row:
                cell.number_format = "@"

    # 列宽对齐样例（其余列保留默认宽度）
    for col_letter, width in {"A": 20, "L": 28, "M": 20, "T": 31, "U": 20}.items():
        ws.column_dimensions[col_letter].width = width

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _order_no(r) -> str:
    """A 客户单号：真实 Order ID 才输出；深达单占位号 KOL-xxx 按用户要求留空"""
    oid = _clean_str(r.get("Order ID"))
    return "" if oid.startswith("KOL-") else oid


def build_shuidan_xlsx(orders: pd.DataFrame, order_nos: Optional[list] = None) -> bytes:
    """正常发货（BeeShip「[订单]-导入模板」）：寄件人 = NailVesta，收件人 = 客户/达人。

    order_nos 不传：客户单号用原始 Order ID（客人水单）。
    order_nos 传了（深达水单，和 orders 一行对一行）：客户单号用它，并且整张表按客户单号从大到小排。
    号码和这一单的其它格子是先拼成一整行、再整行一起排的，不会排完以后错位。
    """
    rows_data = []
    for i, (_, r) in enumerate(orders.iterrows()):
        recip = get_recipient_info(r)
        rows_data.append([
            order_nos[i] if order_nos is not None else _order_no(r), PACKAGE_DEFAULTS["channel"], None,
            SENDER_INFO["name"], None, SENDER_INFO["country"], SENDER_INFO["city"],
            SENDER_INFO["state"], SENDER_INFO["zip"], SENDER_INFO["phone"],
            SENDER_INFO["address1"], SENDER_INFO["address2"],
            recip["name"], None, "US", recip["city"],
            state_to_abbr(recip["state"]), recip["zip"], recip["phone"],
            recip["street"], recip.get("street2") or None,
            PACKAGE_DEFAULTS["unit"], PACKAGE_DEFAULTS["pieces"],
            PACKAGE_DEFAULTS["length"], PACKAGE_DEFAULTS["width"],
            PACKAGE_DEFAULTS["height"], PACKAGE_DEFAULTS["weight"],
            PACKAGE_DEFAULTS["cn_name"], PACKAGE_DEFAULTS["en_name"], PACKAGE_DEFAULTS["qty"],
            None, None, None, None, None, None,
        ])
    if order_nos is not None:
        rows_data.sort(key=lambda row: str(row[0]), reverse=True)
    # 三个固定格最后统一盖一遍：不管上面哪一步、原始表里写了什么，写进文件的都是固定值
    for row in rows_data:
        for h, v in FIXED_SENDER_FIELDS.items():
            row[SHUIDAN_HEADERS.index(h)] = v
    return _write_shuidan_workbook(rows_data)


def build_return_label_xlsx(orders: pd.DataFrame) -> bytes:
    """Return Label 寄回：寄件人 = 客户/达人，收件人 = NailVesta"""
    rows_data = []
    for _, r in orders.iterrows():
        sender = get_recipient_info(r)
        rows_data.append([
            _order_no(r), PACKAGE_DEFAULTS["channel"], None,
            sender["name"], None, "US", sender["city"],
            state_to_abbr(sender["state"]), sender["zip"], sender["phone"],
            sender["street"], sender.get("street2") or None,
            SENDER_INFO["name"], None, SENDER_INFO["country"], SENDER_INFO["city"],
            SENDER_INFO["state"], SENDER_INFO["zip"], SENDER_INFO["phone"],
            SENDER_INFO["address1"], SENDER_INFO["address2"],
            PACKAGE_DEFAULTS["unit"], PACKAGE_DEFAULTS["pieces"],
            PACKAGE_DEFAULTS["length"], PACKAGE_DEFAULTS["width"],
            PACKAGE_DEFAULTS["height"], PACKAGE_DEFAULTS["weight"],
            PACKAGE_DEFAULTS["cn_name"], PACKAGE_DEFAULTS["en_name"], PACKAGE_DEFAULTS["qty"],
            None, None, None, None, None, None,
        ])
    return _write_shuidan_workbook(rows_data)


# ============================================================
# 深达客户单号 + 导出前自检
# ============================================================
def kol_customer_numbers(orders: pd.DataFrame, date_str: str, all_dates=()) -> dict:
    """给这一天的深达单生成客户单号（规则见 kol_numbers.py）。返回的 numbers 和 orders 一行对一行。"""
    keys = KN.unique_keys([KN.order_key(_clean_str(r.get("Handle")), _get_kol_name(r))
                           for _, r in orders.iterrows()])
    _kol_ledger_restore()
    res = KN.assign_and_save(KOL_LEDGER, date_str, keys, other_dates=all_dates)
    _kol_ledger_backup(res)
    return res


def _kol_ledger_restore():
    """本机的尾号记录在服务器重启后是空的：第一次用时从 Lark 数据存档读回来（每次开机只读一次）。
    哪天的记录本机没有、或者 Lark 上那份记的单更多，就用 Lark 上的。读不到就照旧只用本机的。"""
    if _KOL_RESTORED["done"]:
        return
    _KOL_RESTORED["done"] = True
    try:
        import nv_store
        if not nv_store.enabled():
            return
        remote = {k.split(":", 1)[1]: v for k, v in nv_store.load_settings().items()
                  if k.startswith("kol_numbers:") and isinstance(v, dict)}
        if not remote:
            return
        with KN._lock:
            local = KN.load(KOL_LEDGER)
            changed = False
            for d8, e in remote.items():
                if d8 not in local or len(e.get("seq", {})) > len(local[d8].get("seq", {})):
                    local[d8] = {"nonce": int(e.get("nonce", 0)), "seq": dict(e.get("seq", {}))}
                    changed = True
            if changed:
                KN._save(KOL_LEDGER, local)
    except Exception:  # noqa: BLE001
        pass


def _kol_ledger_backup(res: dict):
    """这次给了新号（或者前缀换过），就把这一天的记录另存到 Lark。"""
    try:
        import nv_store
        if res.get("saved") and res.get("new") and nv_store.enabled():
            nv_store.save_setting("kol_numbers:" + res["date"], {"nonce": res["nonce"], "seq": res["seq"]})
    except Exception:  # noqa: BLE001
        pass


def kol_mapping_df(orders: pd.DataFrame, numbers: list) -> pd.DataFrame:
    """客户单号 ↔ 达人 对照表（和导出文件同一个顺序：从大到小）。"""
    out = []
    for no, (_, r) in zip(numbers, orders.iterrows()):
        info = get_recipient_info(r)
        out.append({"客户单号": no, "达人Name": info["name"], "Handle": _clean_str(r.get("Handle")),
                    "城市": info["city"], "州": state_to_abbr(info["state"]), "邮编": info["zip"],
                    "款式": _clean_str(r.get("款式")), "尺码": _clean_str(r.get("Size"))})
    df = pd.DataFrame(out, columns=["客户单号", "达人Name", "Handle", "城市", "州", "邮编", "款式", "尺码"])
    return df.sort_values("客户单号", ascending=False).reset_index(drop=True)


def kol_numbers_to_report(rep: Report, info: dict):
    n, w = len(info["numbers"]), info["width"]
    if not n:
        return
    lo, hi = min(info["numbers"]), max(info["numbers"])
    if info["gone"]:
        rep.check(f"深达客户单号：以前给过号的 {len(info['gone'])} 个达人现在不在表里，他们的尾号空着没再用",
                  "同一天已经给出去的尾号不会转给别人，所以尾号中间会缺几个。",
                  detail=pd.DataFrame([{"达人（Handle 或名字）": k, "原来的尾号": f"{v:0{w}d}"}
                                       for k, v in sorted(info["gone"].items(), key=lambda x: x[1])]),
                  fix="如果是在 Lark 里删了这条 / 改了日期，属正常，不用管；如果没动过，核对一下是不是导出的时候漏了。")
    if info["new"] and len(info["new"]) < n:
        rep.info(f"深达客户单号：这次新加了 {len(info['new'])} 单，接着原来的尾号往后排", "之前已经给过号的达人，号码没有变。")
    rep.done("深达客户单号", f"{n} 单 · {lo} ～ {hi}（前 {KN.TOTAL_LEN - w} 位相同，尾号 {w} 位）")


def check_shuidan_file(xlsx_bytes: bytes, n_expected: int, kind: str) -> tuple:
    """导出前自检：把刚生成好的文件重新读一遍再查（查的是文件本身，不是内存里的数）。

    kind = "客人" / "深达" / "退货"。
    返回 (errors, warns, numbers)：errors 非空 = 这份文件不能给人下载；warns = [(标题, 明细表)]，要人看一眼；
    numbers = 文件里「客户单号*」那一列（按文件顺序）。
    """
    from openpyxl import load_workbook
    errors, warns = [], []
    rows = list(load_workbook(io.BytesIO(xlsx_bytes)).active.iter_rows(values_only=True))
    header = ["" if v is None else str(v) for v in rows[0]] if rows else []
    if header != SHUIDAN_HEADERS:
        return ["表头和 BeeShip「[订单]-导入模板」不一致（列名或顺序不对）"], warns, []
    data = rows[1:]
    H = {h: i for i, h in enumerate(SHUIDAN_HEADERS)}

    def val(row, h):
        v = row[H[h]]
        return "" if v is None else str(v).strip()

    if len(data) != n_expected:
        errors.append(f"文件里有 {len(data)} 行，但这次应该是 {n_expected} 单（有订单漏了或多了）")
    for h, want in (FIXED_RETURN_FIELDS if kind == "退货" else FIXED_SENDER_FIELDS).items():
        bad = [i + 2 for i, row in enumerate(data) if val(row, h) != want]
        if bad:
            errors.append(f"「{h}」有 {len(bad)} 行不是固定值 {want}（第 {'、'.join(map(str, bad[:5]))} 行）")

    required = [h for h in SHUIDAN_HEADERS if h.endswith("*")]
    miss = []
    for i, row in enumerate(data):
        lost = [h for h in required if not val(row, h)]
        if lost:
            miss.append({"文件第几行": i + 2, "客户单号": val(row, "客户单号*"),
                         "寄件人": val(row, "寄件人名称*"), "收件人": val(row, "收件人名称*"),
                         "空着的必填项": "、".join(lost)})
    if miss:
        warns.append((f"{len(miss)} 单有必填项（带 * 的列）是空的，BeeShip 导入时这几单会失败", pd.DataFrame(miss)))

    numbers = [row[H["客户单号*"]] for row in data]
    if kind == "深达":
        errors += KN.check_numbers(numbers)
    else:
        s = [str(n).strip() for n in numbers if n not in (None, "")]
        if any(re.search(r"[eE]\+", n) for n in s):
            errors.append("客户单号里有科学计数法（如 5.77E+17），订单号已经坏了")
        dup = sorted({n for n in s if s.count(n) > 1})
        if dup:
            warns.append((f"{len(dup)} 个客户单号在文件里出现了不止一次，BeeShip 可能会拒收重复的单号",
                          pd.DataFrame([{"文件第几行": i + 2, "客户单号": val(row, "客户单号*"),
                                         "收件人": val(row, "收件人名称*"), "收件人地址": val(row, "收件人地址1*")}
                                        for i, row in enumerate(data) if val(row, "客户单号*") in dup])))
    return errors, warns, numbers


def export_selfcheck(rep: Report, label: str, xlsx_bytes: bytes, n_expected: int, kind: str,
                     kol_info: Optional[dict] = None) -> bool:
    """自检结果写进汇报栏。返回 True = 可以给人下载。"""
    errors, warns, numbers = check_shuidan_file(xlsx_bytes, n_expected, kind)
    if kind == "深达" and kol_info is not None and not errors:
        if sorted(map(str, numbers)) != sorted(kol_info["numbers"]):
            errors.append("文件里的客户单号和程序生成的不是同一批")
        unexplained = [t for t in KN.tails_missing(numbers, kol_info["width"])
                       if t not in set(kol_info["gone"].values())]
        if unexplained:
            errors.append("尾号不连续，缺 " + "、".join(f"{t:0{kol_info['width']}d}" for t in unexplained[:8]))
    for title, detail in warns:
        rep.check(f"{label}：{title}", "", detail=detail,
                  fix="回 Lark 把这几单缺的 / 重复的改好，重新导出再生成；或者下载后在 Excel 里手动补上。")
    if errors:
        rep.stop(f"{label}：导出前自检没通过，这份文件不提供下载", "；".join(errors),
                 fix="把这句话截图发给管程序的人。")
        return False
    fixed = FIXED_RETURN_FIELDS if kind == "退货" else FIXED_SENDER_FIELDS
    rep.done(f"{label} 自检通过", f"BeeShip 模板 {len(SHUIDAN_HEADERS)} 列 · {n_expected} 单 · " + " / ".join(fixed.values()))
    return True


def shuidan_download(xlsx_bytes: bytes, ok: bool, label: str, file_name: str, key: str):
    if not ok:
        st.error("这份文件导出前自检没通过，没有提供下载。原因见上面汇报栏里红色的那几条。")
        return
    # on_click="ignore"：点下载不重新跑页面（不然下面深达那个框会缩回去，结果看不到了）
    W.download(st, label, data=xlsx_bytes, file_name=file_name, mime=XLSX_MIME,
                       type="primary", width="stretch", key=key, on_click="ignore")


# ============================================================================
# 拣货单 & 发货单生成器（原程序全功能移植，逻辑一字未改）
# ============================================================================
def _register_cjk_font() -> str:
    """Try to register a TTF font that covers all CJK (incl. traditional).
    Falls back to the built-in CID font if none found."""
    _here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        # Font bundled in the repo — most reliable on Streamlit Cloud: needs no
        # apt/packages.txt, and reportlab embeds (subsets) it into the PDF so
        # labels print identically on any machine, even without CJK fonts.
        os.path.join(_here, "NotoSansSC-Regular.ttf"),
        # 12-07 拆分后本文件在根目录，字体还在 apps/ 里
        os.path.join(_here, "apps", "NotoSansSC-Regular.ttf"),
        # Linux / Streamlit Cloud (install via packages.txt: fonts-noto-cjk)
        "/usr/share/fonts/truetype/noto/NotoSansCJKsc-Regular.otf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        # macOS
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Songti.ttc",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("CJKFont", path))
                return "CJKFont"
            except Exception:
                continue
    # Built-in CID fallback (covers GB2312 simplified CJK)
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"

CJK = _register_cjk_font() if REPORTLAB_OK else None


# ── Helpers ──────────────────────────────────────────────────────────────────

def extract_location(loc_field: str) -> str:
    m = re.search(r"库位：(\S+)", str(loc_field))
    return m.group(1).strip() if m else str(loc_field).strip()


# 没有固定库位的杂项（Organizer Binder / Toolkits / Storage Box 等）在主表里
# 库位字段本来就是空的，原正则要求 \S+（至少一个非空白字符）导致整条商品被 continue 跳过、
# 完全不出现在拣货单/发货单里。用这个占位符替代"直接丢弃"。
NO_LOCATION_LABEL = "无固定库位·人工核对"
# 12-04：没有库位的商品里，认得出是 B 链配件的（清单在 bchain_catalog.py：工具包 / 折叠盒 / 美甲册 / 卸甲笔 /
# 灯胶套装 / 指甲剪 / 精华笔 / 小米胶）单独标出来；认不出的仍然是上面那个「人工核对」。
BCHAIN_LOCATION_LABEL = "B 链配件·无库位"
NO_LOC_LABELS = (NO_LOCATION_LABEL, BCHAIN_LOCATION_LABEL)


def no_location_label(product: str) -> str:
    return BCHAIN_LOCATION_LABEL if BC.identify(product) else NO_LOCATION_LABEL


def split_shipping_info(raw: str) -> tuple:
    """Return (name, address) from multi-line Shipping Info.
    Format: Name / (+1)Phone / Street / City,State,Country / Zip
    """
    lines = [l.strip() for l in str(raw).split("\n") if l.strip()]
    if not lines:
        return "", ""
    name = lines[0]
    # Drop the phone line (starts with parenthesis)
    addr_lines = [l for l in lines[1:] if not re.match(r"^\(", l)]
    return name, "\n".join(addr_lines)


def is_blank(val: str) -> bool:
    return val.strip().lower() in ("", "nan")


def missing_styles(style_cell, loc_cell) -> list:
    """「款式」里写了、但「库位」那格里没有的款式（多半是款式名拼错 / 图册里没有，库位没带出来）。"""
    want = [x.strip() for x in str(style_cell or "").split(",") if x.strip() and not is_blank(x)]
    have = {re.split(r"\s*｜", x.strip())[0].strip().casefold()
            for x in str(loc_cell or "").split(",") if x.strip() and not is_blank(x)}
    return [w for w in want if w.casefold() not in have]


# ── Parsers ──────────────────────────────────────────────────────────────────

def parse_customer_rows(df: pd.DataFrame, include_no_location: bool = True, bad: Optional[list] = None) -> tuple:
    rows = []
    skipped = []  # [(收件人, 商品名)] 无固定库位且用户选择"不添加"时，记录下来提醒人工核对
    prev_tracking = prev_name = prev_address = prev_note = ""
    order_seq = 0  # 每遇到一个新地址块（非"同上"/非空）就是新订单，避免多单因 Tracking 同为空而被误合并成一页

    for _, r in df.iterrows():
        size         = str(r.get("Size'", "")).strip()
        if is_blank(size):
            size = ""
        loc_raw      = str(r.get("库位", "")).strip()
        tracking_raw = str(r.get("打包 Tracking No.", "")).strip()
        note         = str(r.get("備註", "")).strip()
        shipping_raw = str(r.get("Shipping Info", "")).strip()

        # 同上 or blank shipping info → inherit name/address（先算这个，用来判断是否新订单）
        is_new_order = not (is_blank(shipping_raw) or shipping_raw == "同上")
        if is_new_order:
            name, address = split_shipping_info(shipping_raw)
            prev_name, prev_address = name, address
            order_seq += 1
        else:
            name, address = prev_name, prev_address

        # Tracking 只在"续行"（地址同上/留空）或明写"同上"时才沿用上一行。
        # 自带地址但 Tracking 留空的新订单保留空——发货单现在按 Tracking 合页，
        # 沿用上一单的号会把这单的货并进别人的包裹里
        if tracking_raw == "同上" or (is_blank(tracking_raw) and not is_new_order):
            tracking = prev_tracking
        elif is_blank(tracking_raw):
            tracking = prev_tracking = ""
        else:
            tracking = tracking_raw
            prev_tracking = tracking

        if is_blank(note):
            note = ""

        # Parse product name + location directly from 库位 column
        # Each entry format: "Product Name ｜ 库位：A-01-01"
        for part in loc_raw.split(","):
            part = part.strip()
            if not part:
                continue
            m = re.match(r"(.+?)\s*｜\s*库位：(\S+)", part)
            if m:
                product = m.group(1).strip()
                loc     = m.group(2).strip()
            else:
                # 商品名能解析出来，但"库位："后面是空的（无固定库位的杂项）
                m2 = re.match(r"(.+?)\s*｜\s*库位：\s*$", part)
                if not m2:
                    if is_blank(part):
                        continue
                    # 真正的格式错误：拣货单/发货单里都不会有这件，记下来提醒人工核对
                    if bad is not None:
                        bad.append({"收件人": name, "原文": part, "尺码": size})
                    continue
                product = m2.group(1).strip()
                if not include_no_location:
                    skipped.append((name, product))
                    continue
                loc = no_location_label(product)
            rows.append(dict(tracking=tracking, order_key=order_seq, name=name, address=address,
                             product=product, location=loc, size=size, note=note))
        # 12-02：Product Name 里有、库位那格没带出来的款式，以前直接漏拣；现在按「无固定库位」加进来
        for product in missing_styles(r.get("Product Name", ""), loc_raw):
            if not include_no_location:
                skipped.append((name, product))
                continue
            rows.append(dict(tracking=tracking, order_key=order_seq, name=name, address=address,
                             product=product, location=no_location_label(product), size=size, note=note))
    return rows, skipped


def parse_influencer_rows(df: pd.DataFrame, include_no_location: bool = True) -> tuple:
    rows = []
    skipped = []  # [(达人Name, 商品名)]
    for idx, (_, r) in enumerate(df.iterrows()):
        size         = str(r.get("Size", "")).strip()
        if is_blank(size):
            size = ""
        loc_raw      = str(r.get("款式 + 库位", "")).strip()
        tracking     = str(r.get("打包 Tracking No.", "")).strip()
        note         = str(r.get("備註", "")).strip()
        name         = str(r.get("达人Name", "")).strip()
        address      = str(r.get("地址", "")).strip()

        if is_blank(tracking):
            tracking = ""
        if is_blank(note):
            note = ""

        # 「款式 + 库位」整格是空的：以前会被当成一件叫 "nan" 的商品，现在跳过（汇报栏会列出这些行）
        entries = [e.strip() for e in loc_raw.split(",") if e.strip() and not is_blank(e)]
        for entry in entries:
            m = re.match(r"(.+?)\s*｜\s*库位：(\S+)", entry)
            if m:
                product, loc = m.group(1).strip(), m.group(2).strip()
            else:
                m2 = re.match(r"(.+?)\s*｜\s*库位：\s*$", entry)
                product = m2.group(1).strip() if m2 else entry
                if not include_no_location:
                    skipped.append((name, product))
                    continue
                loc = no_location_label(product)
            # 每行 iterrows 本身就是一个独立订单，用行号做 order_key，Tracking 缺失也不会互相合并
            rows.append(dict(tracking=tracking, order_key=idx, name=name, address=address,
                             product=product, location=loc, size=size, note=note))
        # 12-02：「款式」里有、「款式 + 库位」没带出来的款式，以前直接漏拣；现在按「无固定库位」加进来
        for product in missing_styles(r.get("款式", ""), loc_raw):
            if not include_no_location:
                skipped.append((name, product))
                continue
            rows.append(dict(tracking=tracking, order_key=idx, name=name, address=address,
                             product=product, location=no_location_label(product), size=size, note=note))
    return rows, skipped


# ── Pick list (CSV) ──────────────────────────────────────────────────────────

def make_pick_list(rows: list) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["库位", "款式", "S", "M", "L", "合计"])
    df = pd.DataFrame(rows)
    df["qty"] = 1
    pivot = (df.groupby(["location", "product", "size"])["qty"]
               .sum().unstack(fill_value=0).reset_index())
    pivot.columns.name = None
    for col in ["S", "M", "L"]:
        if col not in pivot.columns:
            pivot[col] = 0
    # 没有尺码（配件）或尺码写法不是 S/M/L 的，以前直接从拣货单里消失；现在汇总进「无尺码」列
    extra = [c for c in pivot.columns if c not in ("location", "product", "S", "M", "L")]
    size_cols = ["S", "M", "L"]
    if extra:
        pivot["无尺码"] = pivot[extra].sum(axis=1)
        size_cols.append("无尺码")
    pivot["合计"] = pivot[size_cols].sum(axis=1)
    pivot = pivot[["location", "product"] + size_cols + ["合计"]]
    pivot.columns = ["库位", "款式"] + size_cols + ["合计"]
    pivot["_no_loc"] = pivot["库位"].isin(NO_LOC_LABELS)
    return (pivot.sort_values(["_no_loc", "库位", "款式"])
                 .drop(columns="_no_loc").reset_index(drop=True))


# ── Shipping list (PDF) ──────────────────────────────────────────────────────

def group_rows_by_package(rows: list) -> "OrderedDict":
    """发货单分页依据：同一个 Tracking No. = 同一个包裹（一次邮费）= 一页。

    Lark 里同一个包裹常因款式/尺码不同被拆成多条记录（每条都带完整地址），
    这些记录的 Tracking 相同，必须并到同一页，否则仓库会当成几个包裹分开打。
    Tracking 为空时无法判断是否同包裹，退回按订单（order_key）分页，
    避免多个"暂无 Tracking"的不同订单被误合并。
    """
    groups = OrderedDict()
    for row in rows:
        key = ("tracking", row["tracking"]) if row["tracking"] else ("order", row["order_key"])
        groups.setdefault(key, []).append(row)
    return groups


def _recipient_key(row: dict) -> str:
    return re.sub(r"\s+", " ", f'{row["name"]} {row["address"]}').strip().casefold()


def distinct_recipients(items: list) -> list:
    """一个包裹内出现过的不同收件人 [(name, address)]，按出现顺序去重。"""
    seen = OrderedDict()
    for item in items:
        seen.setdefault(_recipient_key(item), (item["name"], item["address"]))
    return list(seen.values())


def make_shipping_pdf(rows: list) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter,
                            leftMargin=0.6*inch, rightMargin=0.6*inch,
                            topMargin=0.6*inch, bottomMargin=0.6*inch)

    YELLOW     = colors.HexColor("#FFE600")
    PINK       = colors.HexColor("#FFD6E0")
    HEADER_BG  = colors.HexColor("#4A90D9")

    tracking_style = ParagraphStyle(
        "tracking", fontName=CJK, fontSize=22, leading=28,
        spaceAfter=10, backColor=YELLOW,
        leftIndent=6, rightIndent=6,
    )
    name_style = ParagraphStyle(
        "name", fontName=CJK, fontSize=16, leading=22,
        spaceAfter=4, backColor=PINK,
        leftIndent=6, rightIndent=6,
    )
    addr_style = ParagraphStyle(
        "addr", fontName=CJK, fontSize=14, leading=20,
        spaceAfter=3, leftIndent=6,
    )
    note_style = ParagraphStyle(
        "note", fontName=CJK, fontSize=14, leading=20,
        spaceAfter=3, textColor=colors.red, leftIndent=6,
    )

    # Group rows preserving insertion order：一个 Tracking No. 一张发货单
    groups = group_rows_by_package(rows)

    # 款式太多一页写不下时，表格会自动续到下一页（仍是同一张发货单）。
    # 续页顶部补印 Tracking No. + 收件人，打印后散开也知道这页属于哪个包裹
    current = {"label": "", "page": 0}

    def _after_flowable(flowable):
        label = getattr(flowable, "_package_label", None)
        if label:
            current["label"], current["page"] = label, doc.page

    def _after_page():
        if current["label"] and current["page"] != doc.page:
            c = doc.canv
            c.saveState()
            c.setFont(CJK, 12)
            c.setFillColor(colors.red)
            c.drawString(doc.leftMargin, letter[1] - 0.45*inch, f"（续页）{current['label']}")
            c.restoreState()

    doc.afterFlowable = _after_flowable
    doc.afterPage = _after_page

    story = []
    first_page = True

    for _, items in groups.items():
        if not first_page:
            story.append(PageBreak())
        first_page = False

        tracking = items[0]["tracking"]
        # 注意：CJK 字体不一定覆盖 emoji glyph，用纯文字提示，避免 PDF 里出现乱码/空字符
        tracking_display = tracking if tracking else "暂无 Tracking No.（请先完成打包）"

        # ── Tracking number (yellow highlight) ──
        head = Paragraph(f"Tracking No.: {tracking_display}", tracking_style)
        head._package_label = f"Tracking No.: {tracking_display} ｜ {items[0]['name']}"
        story.append(head)
        story.append(Spacer(1, 0.12*inch))

        # ── Recipient name (pink highlight) + address ──
        # 正常情况一个 Tracking 只有一个收件人；若同一个号挂在了不同收件人上
        #（多半是 Lark 里 Tracking 贴错行），全部列出来并标红，不能只印第一个把另一个藏掉
        recipients = distinct_recipients(items)
        if len(recipients) > 1:
            story.append(Paragraph(
                f"注意：这个 Tracking No. 下有 {len(recipients)} 个不同的收件人/地址，请先核对再打包",
                note_style))
        for name, address in recipients:
            story.append(Paragraph(name, name_style))
            for line in address.split("\n"):
                if line.strip():
                    story.append(Paragraph(line.strip(), addr_style))
        story.append(Spacer(1, 0.2*inch))

        # ── Product table (aggregate qty) ──
        merged = {}
        for item in items:
            key = (item["product"], item["location"], item["size"])
            merged[key] = merged.get(key, 0) + 1

        table_data = [["款式", "库位", "尺码", "数量"]]
        for (product, loc, sz), qty in merged.items():
            table_data.append([product, loc, sz, str(qty)])

        usable = 7.3 * inch  # letter width minus margins
        col_widths = [usable * 0.50, usable * 0.25, usable * 0.13, usable * 0.12]
        tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("FONTNAME",       (0, 0), (-1, -1), CJK),
            ("FONTSIZE",       (0, 0), (-1,  0), 16),   # header row
            ("FONTSIZE",       (0, 1), (-1, -1), 15),   # data rows
            ("BACKGROUND",     (0, 0), (-1,  0), HEADER_BG),
            ("TEXTCOLOR",      (0, 0), (-1,  0), colors.white),
            ("ALIGN",          (0, 0), (-1, -1), "CENTER"),
            ("ALIGN",          (0, 1), (0,  -1), "LEFT"),
            ("GRID",           (0, 0), (-1, -1), 0.8, colors.HexColor("#AAAAAA")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#F0F4F8")]),
            ("TOPPADDING",     (0, 0), (-1, -1), 10),
            ("BOTTOMPADDING",  (0, 0), (-1, -1), 10),
            ("LEFTPADDING",    (0, 0), (-1, -1), 8),
            ("RIGHTPADDING",   (0, 0), (-1, -1), 8),
        ]))
        story.append(tbl)

        # ── Notes ──
        all_notes = list(dict.fromkeys(
            item["note"] for item in items if item["note"]
        ))
        if all_notes:
            story.append(Spacer(1, 0.15*inch))
            for n in all_notes:
                story.append(Paragraph(f"备注：{n}", note_style))

    doc.build(story)
    return buf.getvalue()


# ── Utilities ────────────────────────────────────────────────────────────────

def to_csv_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.to_csv(buf, index=False, encoding="utf-8-sig")
    return buf.getvalue()


def extract_date_prefix(df: pd.DataFrame) -> str:
    """Return MMDD string from the first non-empty 日期 value in the dataframe."""
    try:
        raw = df["日期"].dropna().iloc[0]
        dt = pd.to_datetime(raw)
        return dt.strftime("%m%d")
    except Exception:
        return ""


def package_findings(rows: list) -> tuple:
    """发货单分页检查：(多条记录合成一页的, 同一 Tracking 挂了不同收件人的, 没有 Tracking 的)"""
    merged, conflict, no_trk = [], [], []
    for (kind, key), items in group_rows_by_package(rows).items():
        if kind != "tracking":
            no_trk.append({"收件人": items[0]["name"], "件数": len(items),
                           "款式": "、".join(dict.fromkeys(i["product"] for i in items))})
            continue
        n_records = len({i["order_key"] for i in items})
        if n_records > 1:
            merged.append({"Tracking No.": key, "收件人": items[0]["name"], "记录数": n_records, "件数": len(items)})
        recipients = distinct_recipients(items)
        if len(recipients) > 1:
            conflict.append({"Tracking No.": key, "收件人们": " / ".join(n for n, _ in recipients)})
    return merged, conflict, no_trk


def show_section(label: str, rows: list, key_prefix: str, date_prefix: str):
    pick = make_pick_list(rows)
    pick_name = f"{date_prefix}{label}水单拣货单.csv"
    ship_name = f"{date_prefix}{label}水单发货单.pdf"

    st.subheader(f"{label} — 拣货单")
    st.dataframe(pick, width="stretch", hide_index=True)
    W.download(st,
        f"下载{label}拣货单 CSV",
        to_csv_bytes(pick),
        pick_name,
        "text/csv",
        on_click="ignore", key=f"{key_prefix}_pick",
    )

    st.divider()
    st.subheader(f"{label} — 发货单")
    packages = group_rows_by_package(rows)
    st.caption(f"共 {len(packages)} 页 —— 同一个 Tracking No. 的所有款式合在同一页。")
    pdf_bytes = make_shipping_pdf(rows)
    W.download(st,
        f"下载{label}发货单 PDF",
        pdf_bytes,
        ship_name,
        "application/pdf",
        on_click="ignore", key=f"{key_prefix}_ship",
    )


def drop_duplicate_export_rows(df: pd.DataFrame) -> tuple:
    """去掉与前面某行"整行每一列都相同"的记录，返回 (去重后的 df, 被去掉的行)。

    Lark 的子记录导出 CSV 时会被导两遍（一遍跟在父记录下面，一遍在它自己的排序位置），
    CSV 行数会比视图里的记录数多。不去掉的话拣货单会多拣一份、发货单会多出一页一模一样的。
    """
    dup = df.duplicated(keep="first")
    return df[~dup].copy(), df[dup].copy()


def _dup_row_label(r) -> str:
    who = _clean_str(r.get("达人Name")) or split_shipping_info(_clean_str(r.get("Shipping Info")))[0]
    what = _clean_str(r.get("Product Name")) or _clean_str(r.get("款式 + 库位")) or _clean_str(r.get("库位"))
    size = _clean_str(r.get("Size'")) or _clean_str(r.get("Size"))
    trk = _clean_str(r.get("打包 Tracking No."))
    return "｜".join(x for x in [who, what, size, f"Tracking {trk}" if trk else ""] if x)


def dedup_rows_for_report(df: pd.DataFrame, enabled: bool) -> tuple:
    """返回 (要用的 df, 重复行明细 DataFrame)。重复行写进汇报栏，不再只是一条黄色提示。"""
    kept, dropped = drop_duplicate_export_rows(df)
    detail = pd.DataFrame({"重复的行": [_dup_row_label(r) for _, r in dropped.iterrows()]})
    return (kept if enabled else df), detail


# 长数字列必须按文本读取，否则 pandas 会推断成 float64，
# 18-22 位的 Tracking No. / Order ID 超出浮点精度会变成科学计数法（如 9.4e+21）
_ID_LIKE_COLS = ["打包 Tracking No.", "查物流 Tracking No.", "Order ID",
                 "Phone", "手机号", "手机号 (1)"]


def read_file(f) -> pd.DataFrame:
    name = f.name.lower()
    if name.endswith(".xlsx") or name.endswith(".xls"):
        df = pd.read_excel(f, dtype={c: str for c in _ID_LIKE_COLS})
    else:
        df = pd.read_csv(f, dtype={c: str for c in _ID_LIKE_COLS})
    df = WT.normalize_type_column(df)
    for c in _ID_LIKE_COLS:
        if c in df.columns:
            df[c] = df[c].astype(str).str.strip().str.replace(
                r"\.0$", "", regex=True
            ).replace({"nan": "", "None": ""})
    return df

# ============================================================
# 汇报栏用的小工具
# ============================================================
def excluded_rows_report(df: pd.DataFrame, target_date: str, kept: pd.DataFrame, only_kol: bool = False) -> pd.DataFrame:
    """当天有记录、但因为缺 Order ID / Shipping Info / 地址 / 达人名 没进水单的行（以前直接被排除、没有任何提示）"""
    day = df[df["日期"] == target_date]
    if only_kol and "水单类型" in day.columns:
        day = day[day["水单类型"].map(WT.is_kol_value)]
    out = day.loc[~day.index.isin(kept.index)]
    rows = []
    for _, r in out.iterrows():
        kol = WT.is_kol_value(r.get("水单类型"))
        miss = []
        if kol:
            if not _clean_str(r.get("地址")):
                miss.append("地址")
            if not (_clean_str(r.get("达人Name")) or _clean_str(r.get("Handle"))):
                miss.append("达人Name/Handle")
        else:
            if not _clean_str(r.get("Order ID")):
                miss.append("Order ID")
            if not _clean_str(r.get("Shipping Info")):
                miss.append("Shipping Info")
        if not miss:
            continue
        rows.append({
            "水单类型": _clean_str(r.get("水单类型")),
            "Order ID / Handle": _clean_str(r.get("Order ID")) or _clean_str(r.get("Handle")) or _clean_str(r.get("达人Name")),
            "款式": _clean_str(r.get("Product Name")) or _clean_str(r.get("款式")),
            "缺了什么": "、".join(miss),
        })
    return pd.DataFrame(rows, columns=["水单类型", "Order ID / Handle", "款式", "缺了什么"])


_ADDR_SHOW_COLS = ["影响Label", "订单号", "水单类型", "问题字段", "问题说明",
                   "解析姓名", "解析电话", "解析地址一", "解析城市", "解析州", "解析邮编", "原始地址信息"]


def address_issues_to_report(rep: Report, issues: pd.DataFrame):
    if issues is None or len(issues) == 0:
        rep.done("地址检查", "姓名 / 电话 / 地址 / 城市 / 州 / 邮编都齐")
        return
    cols = [c for c in _ADDR_SHOW_COLS if c in issues.columns]
    serious = issues[issues["问题等级"] == "严重"]
    remind = issues[issues["问题等级"] != "严重"]
    if len(serious):
        rep.check("地址有问题，label 可能打不出来或寄错",
                  "程序从原始地址里拆不出这些字段，或者拆出来的格式不对。",
                  detail=serious[cols].reset_index(drop=True),
                  fix="对照「原始地址信息」：Lark 里地址写错/缺了 → 改好重新导出；地址本身没问题 → 下载水单后手动把这几格补上。",
                  count=len(serious))
    if len(remind):
        rep.check("地址小问题（电话格式 / 深达没留电话）", "一般不影响打 label，确认一下即可。",
                  detail=remind[cols].reset_index(drop=True),
                  fix="电话缺了可以不管；格式不对的确认一下号码。", count=len(remind))


def merge_notice_to_report(rep: Report, merged: list, n_before: int, n_after: int):
    if not merged:
        return
    rep.info(f"人名+地址完全一样的已合并成一个包裹（{n_before} 条记录 → {n_after} 张 label）",
             "打完 label 后，请把这个 Tracking No. 填到该收件人的每一条记录上，第二步才能合成一张发货单。",
             detail=pd.DataFrame([{"收件人": m["name"], "记录数": m["count"],
                                   "订单号": "、".join(m["order_ids"]),
                                   "说明": "订单号不同，水单里填的是第一个" if len(m["order_ids"]) > 1 else ""}
                                  for m in merged]))


# ============================================================
# Streamlit UI
# ============================================================

def _default_days(dates):
    """整张总表导出（很多天）时，默认只拣今天（洛杉矶）的；今天没有就拣今天之前最近的一天。"""
    today = C.now_la().date()
    ds = [(d, pd.to_datetime(d, errors="coerce")) for d in dates]
    same = [d for d, t in ds if pd.notna(t) and t.date() == today]
    if same:
        return same
    past = [d for d, t in ds if pd.notna(t) and t.date() < today]
    return past[-1:] or dates[-1:]


def _warn_no_tracking(f):
    """第二步要用打完 label 后重新导出的表：最近一天里还有没填 Tracking 的行就提醒。"""
    if f is None:
        return
    try:
        d = pd.read_csv(io.BytesIO(f.getvalue()), dtype=str, keep_default_na=False, encoding="utf-8-sig")
        if "打包 Tracking No." not in d.columns or "日期" not in d.columns:
            return
        days = sorted({x for x in d["日期"].str.strip() if re.match(r"^\d{4}/\d{1,2}/\d{1,2}$", x)},
                      key=lambda x: datetime.strptime(x, "%Y/%m/%d"))
        if not days:
            return
        last = d[d["日期"].str.strip() == days[-1]]
        miss = int(last["打包 Tracking No."].str.strip().eq("").sum())
        if miss:
            st.warning(f"这份表里 {days[-1]} 有 {miss} 行还没有 Tracking。如果 label 已经打完，请回 Lark 重新导出再传。")
    except Exception:  # noqa: BLE001
        pass
