"""回归测试：只改外观的时候，保证计算结果一个字都没变。

做法：同一批真实文件，分别喂给「改之前的版本」（基准）和「现在的版本」，把每个程序算出来的东西逐项比较。
不比较页面长什么样，只比较算出来的数：拣货件数、扣库存、水单内容、CSV / Excel 里的每个格子……

用法（在工作台文件夹里跑）：
    python tests/regression.py --baseline <上一版文件夹> --samples <样本文件夹>
样本文件夹里的文件名要和下面 SAMPLES 一样；缺了的那项会跳过，不算失败。
样本含订单信息，不放进 GitHub 仓库：存在 Sisley 电脑「下载 › NailVesta_回归测试样本」。
全部一致：最后一行打印「全部一致」，退出码 0；有不一样：列出是哪一项，退出码 1。
"""
import argparse
import ast
import dataclasses
import hashlib
import io
import json
import os
import re
import sys
import types
import warnings
from datetime import date, timedelta

warnings.filterwarnings("ignore")

SAMPLES = {
    "tk_picking": "tk_picking.pdf", "tk_slip": "tk_slip.pdf", "shop_slip": "shop_slip.pdf",
    "库存表": "库存表.csv", "产品图册": "产品图册.csv", "B链库存表": "B链库存表.csv",
    "B4表": "B4表.csv", "普通水单": "普通水单.csv", "深度达人单": "深度达人单.csv",
    "其它出库扣减": "其它出库扣减.csv", "退货入库明细": "退货入库明细.csv", "tk_template": "tk_template.xlsx",
}
LOGIC_MODULES = ("nv_core", "nv_lark", "nv_report", "nv_store", "bchain_catalog", "kol_numbers", "sku_data",
                 "nv_parsers", "inv_rules", "bchain_rules", "tk_link_check", "waterlabel_rules")


# ───────────────────────── 把结果变成能比较的文字 ─────────────────────────
def fp(x, depth=0):
    import pandas as pd
    if depth > 8:
        return "…"
    if isinstance(x, pd.DataFrame):
        return x.to_csv(index=True)
    if isinstance(x, pd.Series):
        return x.to_csv()
    if isinstance(x, (bytes, bytearray)):
        b = bytes(x)
        if b[:2] == b"PK":                         # Excel：比每个格子的值（文件里的生成时间不算）
            try:
                from openpyxl import load_workbook
                wb = load_workbook(io.BytesIO(b), data_only=False)
                return json.dumps({ws.title: [[str(c) for c in row] for row in ws.iter_rows(values_only=True)]
                                   for ws in wb.worksheets}, ensure_ascii=False)
            except Exception:  # noqa: BLE001
                pass
        if b[:4] == b"%PDF":                       # PDF：比每页的文字
            try:
                import fitz
                return "\n---\n".join(p.get_text() for p in fitz.open(stream=b, filetype="pdf"))
            except Exception:  # noqa: BLE001
                pass
        try:
            return b.decode("utf-8-sig")          # CSV 之类的文字：直接比内容
        except UnicodeDecodeError:
            return "bytes:" + hashlib.md5(b).hexdigest()
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return fp({f.name: getattr(x, f.name) for f in dataclasses.fields(x)}, depth + 1)
    if isinstance(x, dict):
        return "{" + ", ".join(f"{fp(k, depth + 1)}: {fp(v, depth + 1)}" for k, v in
                               sorted(x.items(), key=lambda kv: str(kv[0]))) + "}"
    if isinstance(x, (list, tuple)):
        return "[" + ", ".join(fp(v, depth + 1) for v in x) + "]"
    if isinstance(x, (set, frozenset)):
        return "{" + ", ".join(sorted(fp(v, depth + 1) for v in x)) + "}"
    if hasattr(x, "__dict__") and not isinstance(x, type) and not callable(x):
        return type(x).__name__ + fp({k: v for k, v in vars(x).items() if not k.startswith("_")}, depth + 1)
    return repr(x)


# ───────────────────────── 载入某个版本 ─────────────────────────
def load_page(root, rel, modname):
    """只拿页面脚本里的 import / 函数 / 类 / 常量，不跑页面（页面部分要 Streamlit 环境）。"""
    src = open(os.path.join(root, rel), encoding="utf-8").read()
    tree = ast.parse(src)
    mod = types.ModuleType(modname)
    mod.__file__ = os.path.join(root, rel)
    sys.modules[modname] = mod
    for n in tree.body:
        seg = ast.get_source_segment(src, n) or ""
        keep = isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef, ast.Try)) or (
            isinstance(n, (ast.Assign, ast.AnnAssign)) and not re.search(r"\b(st|C)\.", seg))
        if not keep:
            continue
        try:
            exec(compile(ast.Module(body=[n], type_ignores=[]), mod.__file__, "exec"), mod.__dict__)
        except Exception:  # noqa: BLE001  依赖上传文件的赋值语句跳过
            if not isinstance(n, (ast.Assign, ast.AnnAssign, ast.Try)):
                raise
    return mod


def use_version(root):
    for k in [m for m in list(sys.modules) if m in LOGIC_MODULES or m.startswith("page_")]:
        del sys.modules[k]
    sys.path[:] = [p for p in sys.path if p not in _ROOTS]
    sys.path.insert(0, root)
    _ROOTS.add(root)


_ROOTS = set()


# ───────────────────────── 每个程序的检查项 ─────────────────────────
class Up:
    """假装是 Streamlit 上传的文件。"""
    def __init__(self, name, raw):
        self.name, self._raw = name, raw

    def getvalue(self):
        return self._raw

    def read(self):
        return self._raw


def cases(root, S):
    """返回 {检查项名: 结果文字}。某项缺样本 → 不出现；出错 → 结果是错误信息（两个版本错得一样也算一致）。"""
    use_version(root)
    import pandas as pd
    import nv_lark
    out = {}

    def run(name, fn):
        try:
            out[name] = fp(fn())
        except Exception as e:  # noqa: BLE001
            out[name] = f"出错：{type(e).__name__}: {e}"

    def has(*keys):
        return all(k in S for k in keys)

    # TK 拣货单
    if has("tk_picking"):
        tk = load_page(root, "apps/tk_picking.py", "page_tk")
        r = tk.parse_pdf(S["tk_picking"])
        run("TK拣货单 · 读 PDF", lambda: r)
        s = tk.build_summary(r.sku_counts, {})
        run("TK拣货单 · 汇总", lambda: s)
        run("TK拣货单 · CSV 按库位", lambda: tk.build_csv(tk.sort_summary(s, True)[["库位", "Product Name", "S", "M", "L", "Total"]], r.b_chain_agg))
        run("TK拣货单 · CSV 按字母", lambda: tk.build_csv(tk.sort_summary(s, False)[["库位", "Product Name", "S", "M", "L", "Total"]], r.b_chain_agg))

    # 通用解析
    import nv_parsers as P
    if has("tk_picking"):
        run("解析 · TikTok List", lambda: P.parse_tiktok_picking(S["tk_picking"]))
    if has("shop_slip"):
        run("解析 · 独立站 Slip", lambda: P.parse_shopify_slip(S["shop_slip"]))

    # 独立站拣货单
    if has("shop_slip", "产品图册"):
        sp = load_page(root, "apps/shop_picking.py", "page_shop")
        def shop():
            sku_map, name_map, dups = sp.build_catalog(sp.read_table(Up("产品图册.csv", S["产品图册"])))
            details, pages = sp.parse_slip(S["shop_slip"])
            enriched = sp.enrich(details, sku_map, name_map)
            return [dups, details, pages, enriched, sp.summarize(enriched)]
        run("独立站拣货单 · 全流程", shop)

    # 库存扣减（① 和 B 链）
    if has("库存表"):
        import inv_rules as R
        inv_df = nv_lark.csv_to_df(S["库存表"])
        num_cols = [c for c in inv_df.columns if c == "当前库存" or re.match(r"^\s*\d{1,2}/\d{1,2}\s*$", c)]
        inv = R.Inventory(inv_df, num_cols[-1])
        tables = {}
        for k in ("B4表", "普通水单", "深度达人单", "其它出库扣减", "退货入库明细"):
            if k in S:
                df = nv_lark.csv_to_df(S[k])
                tables[R.identify_table(df) or k] = (f"{k}.csv", df)   # 老导出少一列认不出时按文件名
        run("库存扣减 · 认表", lambda: sorted(tables))
        # 每张表里真有数据的日期都测（日期列里出现最多的两天，和它们的后一天：有的表按「前一天」算）
        from collections import Counter
        days = set()
        for _, df in tables.values():
            cnt = Counter()
            for c in df.columns:
                if any(w in str(c) for w in ("日期", "时间", "Date")):
                    cnt.update(d for d in (R.parse_day(v) for v in df[c]) if d)
            for d, _n in cnt.most_common(2):
                days |= {d, d + timedelta(days=1)}
        for T in sorted(days):
            run(f"库存扣减 · 特殊订单 {T}", lambda T=T: R.run_special(tables, T, T - timedelta(days=1), inv))
        if has("tk_picking", "shop_slip"):
            run("库存扣减 · 后台订单", lambda: R.rule_backend([("tk.pdf", S["tk_picking"])], [("slip.pdf", S["shop_slip"])], inv))
        if has("B链库存表"):
            import bchain_rules as B
            bdf = nv_lark.csv_to_df(S["B链库存表"])
            bcols = B.stock_columns(bdf)
            if bcols:
                binv = B.BChainInventory(bdf, bcols[-1], inv.nail_keys)
                run("B链扣减 · 特殊订单", lambda: B.run(tables, date(2026, 10, 12), date(2026, 10, 11), binv))

    # 水单
    for k in ("普通水单", "深度达人单"):
        if not has(k):
            continue
        wl = load_page(root, "apps/waterlabel.py", f"page_wl_{len(out)}")
        from datetime import datetime as _dt
        df = wl.load_lark_data(S[k])
        dates = sorted([d for d in df["日期"].dropna().unique() if re.match(r"^\d{4}/\d{1,2}/\d{1,2}$", str(d))],
                       key=lambda x: _dt.strptime(x, "%Y/%m/%d"), reverse=True)[:3]
        for d in dates:
            def water(d=d):
                orders = wl.filter_orders_for_date(df, d)
                res = [orders, wl.split_orders_by_type(orders)]
                merged, notes = wl.merge_orders_by_recipient(orders)
                res += [merged, notes, wl.build_address_issue_report(merged, label_kind="正常发货"),
                        wl.build_shuidan_xlsx(merged)]
                try:
                    info = wl.kol_customer_numbers(merged, d, dates)
                    res += [info, wl.build_shuidan_xlsx(merged, order_nos=info["numbers"])]
                except Exception as e:  # noqa: BLE001
                    res.append(f"kol:{type(e).__name__}")
                return res
            run(f"水单 · {k} {d}", water)

    # TK 后台库存上传 / 链接核对
    if has("tk_template", "库存表"):
        ts = load_page(root, "apps/tk_stock.py", "page_tks")
        def tkstock():
            import tempfile
            from xlsx2csv import Xlsx2csv
            with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
                tmp.write(S["tk_template"])
            csv_path = tmp.name + ".csv"
            Xlsx2csv(tmp.name, outputencoding="utf-8", skip_hidden_rows=False).convert(csv_path)   # 和页面读法一样
            df = pd.read_csv(csv_path, header=None, dtype=str, keep_default_na=False, low_memory=False)
            col = row0 = None
            for i in range(min(10, len(df))):
                hit = [j for j, v in df.iloc[i].items() if ts.norm_header(v) == ts.norm_header(ts.SKU_HEADER)]
                if hit:
                    col, row0 = hit[0], i
                    break
            inv = ts.read_inventory(Up("库存表.csv", S["库存表"]))
            stock = {str(a).strip().upper(): b for a, b in zip(inv.get("SKU编码", []), inv[inv.columns[-1]])}
            skus = [ts.clean_sku(v) for v in df.iloc[row0 + 1:, col].tolist()] if col is not None else []
            return [ts.compute_stock_result(s, stock) for s in skus if s]
        run("TK后台库存 · 每个 SKU 的库存", tkstock)

    # 新款更新器：读 sku_data.py → 重新生成，内容要一样
    nk = load_page(root, "apps/new_sku.py", "page_new")
    src = open(os.path.join(root, "sku_data.py"), encoding="utf-8").read()
    run("新款更新器 · 读 sku_data", lambda: nk.parse_sku_data(src))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--samples", required=True)
    ap.add_argument("--current", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    a = ap.parse_args()
    S = {k: open(os.path.join(a.samples, f), "rb").read() for k, f in SAMPLES.items()
         if os.path.exists(os.path.join(a.samples, f))}
    print(f"样本 {len(S)} / {len(SAMPLES)} 份：缺 {', '.join(k for k in SAMPLES if k not in S) or '无'}")
    old = cases(os.path.abspath(a.baseline), S)
    new = cases(os.path.abspath(a.current), S)
    bad = []
    for k in sorted(set(old) | set(new)):
        same = old.get(k) == new.get(k)
        err = (new.get(k) or "").startswith("出错")
        print(f"  {'一致' if same else '不一致'}{'（两版都出错）' if same and err else ''}  {k}")
        if not same:
            bad.append(k)
    if bad:
        print(f"\n有 {len(bad)} 项不一致：{'、'.join(bad)}")
        sys.exit(1)
    print(f"\n全部一致（{len(new)} 项）")


if __name__ == "__main__":
    main()
