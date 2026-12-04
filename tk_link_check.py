"""
NailVesta · TikTok 后台链接核对
==============================
拿 Lark 库存表（款名 + SKU）去对 TikTok 批量编辑模板里的每一个链接、每一个 SKU，找出后台上链接时写错的地方。
只读、只报告，不改任何库存数字。

查这几件事：
  1. 单链标题：一个链接里只有一款时，标题里的款名要和库存表一样。
     例：NOF072 在库存表叫 Peach Fizz，后台标题写成 PEACH FIZZ SUNKISSED SAFARI → 报出来。
  2. 链接里每个 SKU 的款名（Variation Option 里逗号前那一段）要和库存表里这个 SKU 的款名一样。
     名字是库存表里「另一款」的 → 多半是 SKU 填错了，单独列在最前面。
  3. 尺码：Variation 写的 S / M / L 要和 Seller SKU 的尾巴一样。
  4. 同一个链接里：Seller SKU 不能重复；一款要 S / M / L 三个码都在。
  5. 库存表里没有的款：没法和库存表比，就看它在不同链接里名字是不是一样。
  6. Seller SKU 里有看不见的字符（零宽空格等）。
  7. 库存表里有库存、但后台任何链接里都没有的 SKU。

名字怎么算「一样」：不分大小写，不看空格、标点、重音符号（Rosé = Rose，Angel's = Angels）。
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from collections import Counter, OrderedDict, defaultdict
from typing import Dict, List, Optional

NAIL_RE = re.compile(r"^([A-Z]{3}\d{3})-([SML])$")
BUNDLE_RE = re.compile(r"^((?:[A-Z]{3}\d{3}){2,4})-([SML])$")
_HIDDEN = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00a0]")
# Variation Option 里不是款名的那些段：尺码、重量、颜色占位
_NOT_NAME = re.compile(r"^(s|m|l|multicolor|default|\d+(\.\d+)?\s*(g|kg|ml|oz|pcs?))$", re.I)

# 已经确认过「就是这样、不用再报」的：(Product ID, 款号)。例：某个盲盒链接故意用某一款的 SKU 扣库存。
KNOWN_OK = set()
# 只免「单链标题」这一项的：(Product ID, 款号)。系列链接里暂时只剩一款，标题是系列名，没问题。
# 这个链接里每个 SKU 的款名、尺码照常核对。
TITLE_OK = {
    ("1732422646422606253", "NPX023"),   # THE ROMANTIC EDIT 里只有 Blooming Kiss（12-04 确认没问题）
}

COLS = ["问题", "链接", "款 / SKU", "后台写的", "库存表里是", "说明", "Excel 行", "Product ID"]


def nk(s) -> str:
    """比名字用：去重音、去标点、小写、空格并成一个。"""
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace("’", "").replace("'", "")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def clean_sku(s) -> str:
    return re.sub(r"\s+", "", _HIDDEN.sub("", str(s or ""))).upper()


def has_hidden(s) -> bool:
    s = str(s or "")
    return bool(_HIDDEN.search(s)) or s != s.strip() or bool(re.search(r"\s", s.strip()))


def variation_name(variation) -> str:
    """'Peach Fizz, 50 g, S' → 'Peach Fizz'；'Aloha Bloom, S, 50 g' → 'Aloha Bloom'。"""
    parts = [p.strip() for p in str(variation or "").split(",") if p.strip()]
    names = [p for p in parts if not _NOT_NAME.match(p)]
    return names[0] if names else ""


def variation_size(variation) -> str:
    for p in str(variation or "").split(","):
        if p.strip().upper() in ("S", "M", "L"):
            return p.strip().upper()
    return ""


def title_head(title) -> str:
    """标题里「款名 / 系列名」那一段：
    'NailVesta PEACH FIZZ SUNKISSED SAFARI – 100% Handcrafted…' → 'PEACH FIZZ SUNKISSED SAFARI'
    'NailVesta  –OCEAN YUZU 100% Handcrafted…'（横线打错位置）→ 'OCEAN YUZU'"""
    t = re.sub(r"^\s*NailVesta\b", "", str(title or ""), flags=re.I)
    m = re.search(r"100\s*%|\|", t)
    head = t[:m.start()] if m else re.split(r"\s[–—-]\s", t)[0]
    return re.sub(r"\s+", " ", head.strip(" \t–—-:·|")).strip()


def short_title(title, n=46) -> str:
    h = title_head(title) or str(title or "")
    return h if len(h) <= n else h[:n] + "…"


def _contains(hay: str, needle: str) -> bool:
    return bool(needle) and bool(re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", hay))


def _close(a: str, b: str) -> bool:
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def _rows_txt(rows: List[int]) -> str:
    rows = sorted(set(rows))
    if not rows:
        return ""
    return str(rows[0]) if len(rows) == 1 else (f"{rows[0]}–{rows[-1]}" if rows[-1] - rows[0] == len(rows) - 1
                                                else "、".join(map(str, rows[:6])) + ("…" if len(rows) > 6 else ""))


def check_links(tk_rows: List[dict], inv_names: Dict[str, str], inv_stock: Optional[Dict[str, float]] = None,
                skip_bases=()) -> dict:
    """
    tk_rows     模板里每一行：{"row": Excel 行号, "pid": Product ID, "title": 链接标题, "variation": Variation Option, "sku": Seller SKU 原文}
    inv_names   库存表 {款号（不带尺码，如 NOF072）: 款名}
    inv_stock   库存表 {SKU（带尺码）: 当前库存}，用来查「有库存、后台没有」；不查就传 None
    skip_bases  不核对名字的款号（配件 / 盲盒 / 赠品 / 拍卖，本来就不在美甲库存表里）
    返回 {"findings": [dict, …]（列见 COLS）, "stats": {...}, "not_on_tiktok": [dict, …]}
    """
    skip = {str(b).upper() for b in skip_bases}
    inv_key = {b: nk(n) for b, n in inv_names.items() if nk(n)}
    name_to_bases = defaultdict(set)
    for b, k in inv_key.items():
        name_to_bases[k].add(b)

    links: "OrderedDict[str, list]" = OrderedDict()
    for r in tk_rows:
        links.setdefault(str(r.get("pid") or "").strip() or f"行{r.get('row')}", []).append(r)

    F: List[dict] = []
    tk_skus = set()
    n_single = n_multi = n_single_checked = n_style_checked = 0
    cross = defaultdict(lambda: defaultdict(list))        # 库存表里没有的款：base → 名字 → [链接]

    def add(problem, link, what, tk_text, inv_text, note, rows, pid):
        F.append({"问题": problem, "链接": short_title(link), "款 / SKU": what, "后台写的": tk_text,
                  "库存表里是": inv_text, "说明": note, "Excel 行": _rows_txt(rows), "Product ID": pid})

    for pid, rows in links.items():
        title = rows[0].get("title", "")
        name_bad = set()                                      # 这个链接里，选项名字已经报过对不上的款
        styles: "OrderedDict[str, list]" = OrderedDict()      # base → rows
        sku_count = Counter()
        for r in rows:
            sku = clean_sku(r.get("sku"))
            if not sku:
                continue
            sku_count[sku] += 1
            m = NAIL_RE.match(sku)
            if m:
                tk_skus.add(sku)
                if m.group(1) not in skip:
                    styles.setdefault(m.group(1), []).append(r)
            else:
                mb = BUNDLE_RE.match(sku)
                if mb:
                    code, size = mb.groups()
                    tk_skus.update(f"{code[i:i + 6]}-{size}" for i in range(0, len(code), 6))
                else:
                    tk_skus.add(sku)
            if has_hidden(r.get("sku")):
                add("Seller SKU 里有看不见的字符或空格", title, sku,
                    re.sub(r"\s", "␣", _HIDDEN.sub("【隐形字符】", str(r.get("sku")))), sku,
                    "程序会自动忽略它，但别的系统可能认不出这个 SKU", [r["row"]], pid)

        for sku, n in sku_count.items():
            if n > 1:
                add("同一个链接里 Seller SKU 重复", title, sku, f"出现 {n} 次", "",
                    "同一个链接里两个选项用了同一个 SKU，其中一个多半填错了",
                    [r["row"] for r in rows if clean_sku(r.get("sku")) == sku], pid)

        if not styles:
            continue
        if len(styles) == 1:
            n_single += 1
        else:
            n_multi += 1

        for base, srows in styles.items():
            xl = [r["row"] for r in srows]
            sizes = [NAIL_RE.match(clean_sku(r["sku"])).group(2) for r in srows]
            # 尺码和 SKU 尾巴
            for r, sz in zip(srows, sizes):
                vs = variation_size(r.get("variation"))
                if vs and vs != sz:
                    add("尺码和 SKU 对不上", title, clean_sku(r["sku"]), f"选项写的是 {vs} 码", f"SKU 是 {sz} 码",
                        "顾客选的码和实际扣的库存不是同一个码", [r["row"]], pid)
            lost = [s for s in "SML" if s not in sizes]
            if lost:
                add("一款里缺尺码", title, base, "只有 " + " / ".join(s for s in "SML" if s in sizes), "S / M / L",
                    f"这个链接里 {base} 没有 {' / '.join(lost)} 码；如果是故意下掉的，不用管", xl, pid)

            # 这款在后台写的名字（一款几个码名字不一样时，都列出来）
            vnames = OrderedDict()
            for r in srows:
                vn = variation_name(r.get("variation"))
                if vn:
                    vnames.setdefault(nk(vn), (vn, []))[1].append(r["row"])
            want = inv_names.get(base)
            if want is None:
                for k, (vn, _) in vnames.items():
                    cross[base][k].append((vn, title))
                continue
            n_style_checked += 1
            wk = inv_key.get(base, "")
            for k, (vn, vrows) in vnames.items():
                if k == wk or (pid, base) in KNOWN_OK:
                    continue
                name_bad.add(base)
                other = sorted(name_to_bases.get(k, set()) - {base})
                if other:
                    add("SKU 可能填错了（名字是库存表里另一款）", title, base, vn, want,
                        f"后台这一项叫「{vn}」，库存表里「{vn}」的 SKU 是 {' / '.join(other)}，不是 {base}", vrows, pid)
                elif _close(k, wk):
                    add("款名拼写和库存表不一样", title, base, vn, want, "只差几个字母，确认哪边拼错了", vrows, pid)
                else:
                    add("款名和库存表对不上", title, base, vn, want,
                        f"{base} 在库存表里叫「{want}」，后台这一项叫「{vn}」", vrows, pid)

        # 单链标题
        if len(styles) == 1:
            base, srows = next(iter(styles.items()))
            want = inv_names.get(base)
            src = "库存表"
            if want is None:          # 库存表里没有这款：退一步，看标题和它自己选项里的名字是不是一样
                want = variation_name(srows[0].get("variation"))
                src = "选项里的名字"
            head = title_head(title)
            hk, wk = nk(head), nk(want)
            if want:
                n_single_checked += 1
            # 选项名字已经报过的（整条链接卖的就不是库存表里这款的名字），标题不再重复报一遍
            if want and hk != wk and base not in name_bad and (pid, base) not in KNOWN_OK \
                    and (pid, base) not in TITLE_OK:
                others = [n for b, n in inv_names.items() if b != base and inv_key.get(b) != wk
                          and _contains(hk, inv_key.get(b, ""))]
                others = list(dict.fromkeys(others))
                if _contains(hk, wk) and others:
                    note = f"标题里多写了另一款的名字：{'、'.join(others)}"
                elif _contains(hk, wk):
                    extra = re.sub(r"(?<![a-z0-9])" + re.escape(wk) + r"(?![a-z0-9])", " ", hk).strip()
                    note = f"标题里除了款名还多了：{extra}"
                elif others:
                    note = f"标题写的是另一款：{'、'.join(others)}"
                elif _close(hk, wk):
                    note = "标题里的款名拼写不一样"
                else:
                    note = "标题里没有这款的名字（如果这是系列链接，只是里面暂时只剩一款，不用管）"
                add("单链标题和款名对不上", title, base, head or "（标题里找不到款名）",
                    want + ("" if src == "库存表" else "（库存表里没有这款，按选项里的名字比的）"), note,
                    [r["row"] for r in srows], pid)

    # 库存表里没有的款：同一个 SKU 在不同链接里名字不一样
    for base, by_name in cross.items():
        if len(by_name) > 1:
            parts = [f"「{v[0][0]}」{len(v)} 个链接" for v in by_name.values()]
            add("同一个 SKU 在不同链接里名字不一样", by_name[next(iter(by_name))][0][1], base, " / ".join(parts),
                "（库存表里没有这款）", "库存表里没有这款，没法判断哪个对；请人工看一下", [], "")

    not_on = []
    if inv_stock is not None:
        for sku, q in inv_stock.items():
            s = clean_sku(sku)
            if s and s not in tk_skus and s.split("-")[0] not in skip:
                not_on.append({"SKU": s, "款名": inv_names.get(s.split("-")[0], ""), "库存表当前库存": q})

    order = {p: i for i, p in enumerate([
        "SKU 可能填错了（名字是库存表里另一款）", "尺码和 SKU 对不上", "单链标题和款名对不上", "款名和库存表对不上",
        "同一个链接里 Seller SKU 重复", "款名拼写和库存表不一样", "同一个 SKU 在不同链接里名字不一样",
        "一款里缺尺码", "Seller SKU 里有看不见的字符或空格"])}
    # 同一类里，说不准的（可能是只剩一款的系列链接）排在后面
    F.sort(key=lambda d: (order.get(d["问题"], 99), d["说明"].startswith("标题里没有这款的名字")))
    return {"findings": F, "not_on_tiktok": not_on,
            "stats": {"links": len(links), "single": n_single, "multi": n_multi, "single_checked": n_single_checked,
                      "styles_checked": n_style_checked, "sku_rows": len(tk_rows),
                      "bases_not_in_inv": len(cross)}}
