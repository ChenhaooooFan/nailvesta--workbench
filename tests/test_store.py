# 数据存档的存取测试：用一个假的 Lark（存在内存里）跑一遍「写进去 → 程序重启 → 读回来」。
# 不连真的 Lark；真 Lark 能不能连，在「设置」页的「数据存档（Lark）」那一行看。
import io, json, os, sys, time, types
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
import nv_lark, nv_store

# 假 Lark 像真的一样严格：列类型不对、列不存在都整条拒收（12-08 线上就是这样一条都没写进去）。
# 列类型：1 文本 2 数字 5 日期（毫秒） 17 附件
MIXED = {"时间": 5, "核对项数": 2}          # 线上表可能的样子：时间是日期列、核对项数是数字列

class FakeLark:
    def __init__(s, special=None, drop=()):
        s.tables, s.media, s.n = {}, {}, 0
        s.special, s.drop = dict(special or {}), set(drop)   # drop：表里原本没有的列
        s.fields = {}
    def _sch(s, tbl):
        if tbl not in s.fields:
            names = {"tblJTZeXcQCievGr": ["时间", "日期", "谁", "程序", "结果", "核对项数", "要核对的事", "原始数据"],
                     "tblNtEQAUXD9lBZp": ["键", "日期", "程序", "文件MD5", "数据"],
                     "tblTRgH91rWhZ7S9": ["文件名", "日期", "类型", "MD5", "时间", "谁", "来源", "附加信息", "文件"],
                     "tbl6tsvVMEXbt0Zw": ["键", "值"]}[tbl]
            s.fields[tbl] = {n: (17 if n == "文件" else s.special.get(n, 1)) for n in names if n not in s.drop}
        return s.fields[tbl]
    def _r(s, j=None, content=b"", ctype="application/json"):
        return types.SimpleNamespace(json=lambda: j, status_code=200, content=content, headers={"content-type": ctype})
    def post(s, url, json=None, data=None, files=None, **k):
        if "tenant_access_token" in url: return s._r({"code": 0, "tenant_access_token": "t", "expire": 7200})
        if "upload_all" in url:
            s.n += 1; tok = f"f{s.n}"; s.media[tok] = files["file"][1]
            return s._r({"code": 0, "data": {"file_token": tok}})
        tbl = url.split("/tables/")[1].split("/")[0]
        if url.endswith("/fields"):
            s._sch(tbl)[json["field_name"]] = json["type"]; return s._r({"code": 0})
        sch = s._sch(tbl)
        for k2, v in json["fields"].items():
            t = sch.get(k2)
            if t is None: return s._r({"code": 1254045, "msg": "FieldNameNotFound"})
            if t == 1 and not isinstance(v, str): return s._r({"code": 1254060, "msg": "TextFieldConvFail"})
            if t == 2 and not isinstance(v, (int, float)): return s._r({"code": 1254061, "msg": "NumberFieldConvFail"})
            if t == 5 and not isinstance(v, int): return s._r({"code": 1254064, "msg": "DatetimeFieldConvFail"})
        f = dict(json["fields"])
        for k2, v in f.items():   # 真 Lark 读回来时，多行文本有时是片段数组
            if isinstance(v, str) and k2 in ("原始数据", "数据"): f[k2] = [{"type": "text", "text": v}]
        s.tables.setdefault(tbl, []).append({"fields": f}); return s._r({"code": 0})
    def get(s, url, params=None, **k):
        if "/medias/" in url: return s._r(content=s.media[url.split("/medias/")[1].split("/")[0]], ctype="application/pdf")
        tbl = url.split("/tables/")[1].split("/")[0]
        if url.endswith("/fields"):
            return s._r({"code": 0, "data": {"items": [{"field_name": n, "type": t} for n, t in s._sch(tbl).items()],
                                             "has_more": False}})
        items = s.tables.get(tbl, [])
        if params and "filter" in params:      # 模拟 Lark 不认过滤写法 → 程序要自己退回全读
            return s._r({"code": 1254018, "msg": "InvalidFilter"})
        return s._r({"code": 0, "data": {"items": items, "has_more": False}})

def run(fake=None):
    fake = fake or FakeLark(); nv_store.requests = fake
    nv_store._schema_cache.clear(); nv_store._probe["at"] = 0
    nv_lark._sec = lambda name, default="": {"LARK_APP_ID": "cli_x", "LARK_APP_SECRET": "s"}.get(name, default)
    import nv_core as C
    C._store.clear()
    day = C.today()
    C.put_file("TikTok List", "a.pdf", b"%PDF-1 test")
    C.put_file("库存表", "库存.csv", "SKU编码,当前库存\nNOJ001-S,3\n".encode("utf-8-sig"))
    C.put_metric("TK拣货单", "md5x", {"文件": "a.pdf", "件数": 165})
    rep = types.SimpleNamespace(blocked=[], checks=[types.SimpleNamespace(title="顾客留言")], tool_name="TK拣货单")
    C.record_run(rep)
    nv_lark.save_table_links({"库存表": "https://x.larksuite.com/base/AAA?table=tblB"})
    nv_store.flush()
    assert nv_store.status()["ok"], nv_store.status()
    # ── 模拟服务器重启：内存全清，本地文件也删 ──
    C._store.clear(); nv_lark._links_cache.clear()
    for f in (C.RUNLOG_FILE, C.METRICS_FILE, nv_lark.TABLES_FILE):
        if os.path.exists(f): os.remove(f)
    files = C.files_today()
    assert {e["name"] for e in files} == {"a.pdf", "库存.csv"}, files
    assert next(e for e in files if e["name"] == "a.pdf")["raw"] == b"%PDF-1 test"
    assert C.tables_today()["库存表"]["df"].iloc[0]["当前库存"] in (3, "3")
    assert C.runlog(day)[-1]["titles"] == ["顾客留言"]
    assert C.metrics("TK拣货单")["md5x"]["件数"] == 165
    assert nv_lark.table_links()["库存表"].endswith("tblB")
    ok, msg = nv_store.check()
    assert ok, msg
    assert "_写入测试" not in nv_store.load_settings()
    print("数据存档：写入 → 重启 → 读回，全部对上", f"（{msg}）")

if __name__ == "__main__":
    run(FakeLark())                                   # 全是文本列
    run(FakeLark(special=MIXED))                      # 时间是日期列、核对项数是数字列
    run(FakeLark(special=MIXED, drop={"来源", "附加信息"}))   # 表里少了几列 → 自动补上
