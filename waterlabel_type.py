"""水单「类型」字段的统一识别（唯一入口）。

Lark 把水单表里的「客诉类型」改名为「水单类型」。规则：
1. 优先读「水单类型」；没有才兼容旧的「客诉类型」。
2. 两个都有：每行新字段有值就用新字段，新字段为空才用旧字段；两边都有值且不一样 → 记为冲突（以新字段为准）。
3. 「客诉类型（客诉表）」是另一张表带过来的字段，名字不完全相同，绝不当成水单类型。
4. 列名、值都先去掉 BOM / 首尾空格（含全角空格）。
5. 新旧都没有 → 调用方应提示「缺少必要字段」，不能当成「没有深度达人记录」。

下游代码统一读 TYPE_COL（「水单类型」）这一列；只有旧字段的表，这里会把它补成 TYPE_COL。
"""
from __future__ import annotations

import pandas as pd

TYPE_COL = "水单类型"          # 新字段名，下游统一读它
OLD_TYPE_COL = "客诉类型"      # 旧字段名，只在这里兼容
CONFLICT_COL = "_水单类型冲突"  # 行级标记：新旧字段都有值且不一样
KOL_VALUE = "深度达人"

_JUNK = "\ufeff\u200b\u00a0\u3000"


def norm_name(c) -> str:
    return str(c).strip(_JUNK + " \t\r\n")


def norm_val(v) -> str:
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (ValueError, TypeError):
        pass
    s = str(v).strip(_JUNK + " \t\r\n")
    return "" if s.lower() in {"nan", "none", "null"} else s


def has_type_field(columns) -> bool:
    """列名里有没有「水单类型」或旧的「客诉类型」（已标准化后精确匹配）。"""
    cols = {norm_name(c) for c in columns}
    return TYPE_COL in cols or OLD_TYPE_COL in cols


def normalize_type_column(df: pd.DataFrame) -> pd.DataFrame:
    """标准化列名，并保证有统一的 TYPE_COL 列（新字段优先，新字段为空才用旧字段）。
    新旧都没有就原样返回（不造列）。可重复调用。"""
    if df is None:
        return df
    df = df.copy()
    df.columns = [norm_name(c) for c in df.columns]
    if df.columns.duplicated().any():          # 标准化后重名：保留第一列
        df = df.loc[:, ~df.columns.duplicated()]
    has_new, has_old = TYPE_COL in df.columns, OLD_TYPE_COL in df.columns
    if not (has_new or has_old):
        return df
    new = df[TYPE_COL].map(norm_val) if has_new else pd.Series([""] * len(df), index=df.index)
    old = df[OLD_TYPE_COL].map(norm_val) if has_old else pd.Series([""] * len(df), index=df.index)
    merged = new.where(new != "", old)
    df[CONFLICT_COL] = (new != "") & (old != "") & (new != old) if (has_new and has_old) else False
    df[TYPE_COL] = merged.replace("", pd.NA)
    return df


def type_field_status(df: pd.DataFrame) -> str:
    """'new' 只有新字段 / 'old' 只有旧字段 / 'both' / 'missing'。"""
    cols = {norm_name(c) for c in df.columns}
    n, o = TYPE_COL in cols, OLD_TYPE_COL in cols
    return "both" if n and o else "new" if n else "old" if o else "missing"


def conflict_rows(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or CONFLICT_COL not in df.columns:
        return df.iloc[0:0] if df is not None else df
    return df[df[CONFLICT_COL].fillna(False).astype(bool)]


def is_kol_value(v) -> bool:
    return norm_val(v) == KOL_VALUE
