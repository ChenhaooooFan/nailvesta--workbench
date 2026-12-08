# 数据存档：运行记录、对账数、今日文件、设置 → 存到 Lark 多维表格「NailVesta 中台工作台 · 数据存档」
#
# 为什么：Streamlit Cloud 每次重启 / 重新部署都会清空服务器上的文件，
#         以前今日文件、运行记录、表格链接一重启就没了。现在每次写入都同时存一份到 Lark，
#         程序重启后第一次打开时从 Lark 读回来。
#
# 用的是 Secrets 里的 LARK_APP_ID / LARK_APP_SECRET（应用身份，不需要谁登录）。
# 这个应用要能读写那张多维表格：表格是用应用身份建的就自动可以；
# 不是同一个应用的话，在 Lark 里把应用加为表格协作者（可编辑）。
#
# 写入在后台线程里做，Lark 慢或出错都不会卡住页面；出错时本地照常工作，「设置」页能看到状态。
# 只负责存取，不碰任何计算逻辑。
import json
import queue
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

import nv_lark

# 表格是 12-06 用应用身份建的；要换表的话在 Secrets 里填 NV_STORE_BASE = "https://…/base/xxx"
_DEFAULT_BASE = "Iw67bMcpca4pmOszd1QlgZnjgVe"
TABLES = {"runlog": "tblJTZeXcQCievGr", "metrics": "tblNtEQAUXD9lBZp",
          "files": "tblTRgH91rWhZ7S9", "settings": "tbl6tsvVMEXbt0Zw"}
MAX_FILE = 20 * 1024 * 1024          # Lark 一次上传最大 20MB，再大的只存在本地

_LA = ZoneInfo("America/Los_Angeles")
_status = {"ok": None, "err": "", "at": 0.0, "queued": 0, "written": 0, "failed": 0}
_tok = {"v": "", "exp": 0.0}
_tok_lock = threading.Lock()
_q: "queue.Queue" = queue.Queue()
_worker = None


def base_token() -> str:
    url = str(nv_lark._sec("NV_STORE_BASE", "")).strip()
    if url:
        p = nv_lark.parse_link(url + ("" if "table=" in url else "?table=tblx"))
        if p:
            return p[1]
    return _DEFAULT_BASE


def enabled() -> bool:
    return bool(nv_lark._sec("LARK_APP_ID") and nv_lark._sec("LARK_APP_SECRET"))


def status() -> dict:
    return dict(_status, queued=_q.unfinished_tasks + len(_parked))


def _mark(ok: bool, err: str = ""):
    _status.update(ok=ok, err=err, at=time.time())


# ───────────────────────── 底层请求 ─────────────────────────
def _token() -> str:
    with _tok_lock:
        if _tok["v"] and _tok["exp"] > time.time() + 120:
            return _tok["v"]
        op, _ = nv_lark.domain()
        r = requests.post(f"{op}/open-apis/auth/v3/tenant_access_token/internal", timeout=20,
                          json={"app_id": nv_lark._sec("LARK_APP_ID"), "app_secret": nv_lark._sec("LARK_APP_SECRET")})
        j = r.json()
        if j.get("code", 0) != 0:
            raise nv_lark.LarkError(f"数据存档登录 Lark 失败：{j.get('msg')}（错误码 {j.get('code')}）")
        _tok.update(v=j["tenant_access_token"], exp=time.time() + int(j.get("expire", 7200)))
        return _tok["v"]


def _h():
    return {"Authorization": f"Bearer {_token()}"}


def _url(table, suffix=""):
    op, _ = nv_lark.domain()
    return f"{op}/open-apis/bitable/v1/apps/{base_token()}/tables/{TABLES[table]}/records{suffix}"


# ───────────────────────── 字段类型 ─────────────────────────
# 12-08：存档表的列在 Lark 里不一定都是「文本」（比如「时间」可能是日期列、「核对项数」可能是数字列）。
# 以前一律按文本 / 原样写，Lark 会拒收整条记录，而错误只记在后台，页面上看不到 → 存档其实一条都没写进去。
# 现在写之前先读一次每张表的列类型，按类型转换；缺的列自动补一个文本列。
_T_TEXT, _T_NUM, _T_DATE, _T_ATT = 1, 2, 5, 17
_schema_cache = {}


def _schema(table) -> dict:
    """{列名: 类型编号}，每张表程序启动后读一次。"""
    if table not in _schema_cache:
        op, _ = nv_lark.domain()
        out, page = {}, ""
        while True:
            params = {"page_size": 100}
            if page:
                params["page_token"] = page
            j = nv_lark._check(requests.get(
                f"{op}/open-apis/bitable/v1/apps/{base_token()}/tables/{TABLES[table]}/fields",
                headers=_h(), params=params, timeout=30), "读数据存档的列")
            d = j.get("data") or {}
            out.update({it.get("field_name"): it.get("type") for it in d.get("items") or []})
            if not d.get("has_more"):
                break
            page = d.get("page_token", "")
        _schema_cache[table] = out
    return _schema_cache[table]


def _add_field(table, name, ftype):
    op, _ = nv_lark.domain()
    nv_lark._check(requests.post(
        f"{op}/open-apis/bitable/v1/apps/{base_token()}/tables/{TABLES[table]}/fields", headers=_h(),
        json={"field_name": name, "type": ftype}, timeout=30), f"在数据存档里加列「{name}」")
    _schema_cache.setdefault(table, {})[name] = ftype


def _to_ms(v):
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip()
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_LA)
    return int(dt.timestamp() * 1000)


def _coerce(table, fields: dict) -> dict:
    sch = _schema(table)
    out = {}
    for k, v in fields.items():
        if k not in sch:
            _add_field(table, k, _T_ATT if k == "文件" else _T_TEXT)
        t = sch.get(k, _T_TEXT)
        if v is None or v == "":
            continue
        if t == _T_ATT:
            out[k] = v
        elif t == _T_NUM:
            out[k] = float(v)
        elif t == _T_DATE:
            out[k] = _to_ms(v)
        elif t == 7:            # 复选框
            out[k] = bool(v)
        else:
            out[k] = str(v)
    return out


def _norm(v):
    """读回来的值统一成字符串：日期列（毫秒数）→ 洛杉矶时间 ISO；数字 → 去掉 .0。"""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        if v > 10 ** 11:        # 毫秒时间戳
            return datetime.fromtimestamp(v / 1000, _LA).isoformat(timespec="seconds")
        return str(int(v)) if float(v).is_integer() else str(v)
    return v


def _txt(v) -> str:
    """多行文本字段：接口有时回字符串，有时回 [{text: …}] 片段。"""
    if v is None:
        return ""
    if isinstance(v, list):
        return "".join(str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in v)
    return str(v)


def _list(table, day=None):
    """读一张表的全部记录（可按「日期」过滤）。返回 fields 列表，按写入先后排。"""
    out, page = [], ""
    params = {"page_size": 500}
    if day:
        params["filter"] = f'CurrentValue.[日期]="{day}"'
    while True:
        if page:
            params["page_token"] = page
        try:
            j = nv_lark._check(requests.get(_url(table), headers=_h(), params=params, timeout=30), "读数据存档")
        except nv_lark.LarkError:
            if "filter" not in params:
                raise
            params.pop("filter")       # 万一 Lark 不认这个过滤写法，就全读回来自己筛
            out, page = [], ""
            params.pop("page_token", None)
            continue
        d = j.get("data") or {}
        out += [{k: _norm(v) for k, v in (it.get("fields") or {}).items()} for it in d.get("items") or []]
        if not d.get("has_more"):
            break
        page = d.get("page_token", "")
    if day:
        out = [f for f in out if _txt(f.get("日期"))[:10] == day]
    return out


def _create(table, fields):
    j = nv_lark._check(requests.post(_url(table), headers=_h(), json={"fields": _coerce(table, fields)}, timeout=30),
                       "写数据存档")
    _status["written"] += 1
    return ((j.get("data") or {}).get("record") or {}).get("record_id", "")


def _upload(name, raw) -> str:
    op, _ = nv_lark.domain()
    r = requests.post(f"{op}/open-apis/drive/v1/medias/upload_all", headers=_h(), timeout=120,
                      data={"file_name": name, "parent_type": "bitable_file", "parent_node": base_token(),
                            "size": str(len(raw))},
                      files={"file": (name, raw)})
    return nv_lark._check(r, "上传文件到数据存档")["data"]["file_token"]


def _download(file_token) -> bytes:
    op, _ = nv_lark.domain()
    r = requests.get(f"{op}/open-apis/drive/v1/medias/{file_token}/download", headers=_h(), timeout=120)
    if r.status_code != 200 or r.headers.get("content-type", "").startswith("application/json"):
        raise nv_lark.LarkError(f"从数据存档下载文件失败（HTTP {r.status_code}）")
    return r.content


# ───────────────────────── 后台写入 ─────────────────────────
_parked = []          # 连试几次都写不进去的，先放一边，不挡后面的；每 5 分钟整批再试


def _run():
    # 写不进去不再三次就扔掉：同一条连试 5 次还不行就先放一边（不挡后面的写入），每 5 分钟再试一轮，
    # 程序不重启就不会丢；错误和没写进去的条数显示在「设置」页「数据存档」那一行。
    while True:
        try:
            job = _q.get(timeout=300)
        except queue.Empty:
            while _parked:
                _q.put(_parked.pop(0))
            continue
        for attempt in range(5):
            try:
                job()
                _mark(True)
                break
            except Exception as e:  # noqa: BLE001
                _mark(False, str(e)[:300])
                _status["failed"] += 1
                _schema_cache.clear()          # 万一有人改了表的列，下次重读
                time.sleep(3 * (attempt + 1))
        else:
            _parked.append(job)
        _q.task_done()


def _submit(job):
    global _worker
    if not enabled():
        return
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_run, daemon=True, name="nv_store")
        _worker.start()
    _q.put(job)


# ───────────────────────── 对外：写 ─────────────────────────
def save_run(entry: dict):
    _submit(lambda: _create("runlog", {
        "时间": entry["ts"], "日期": entry["day"], "谁": entry["who"], "程序": entry["tool"],
        "结果": entry["status"], "核对项数": entry.get("n_check", 0),
        "要核对的事": "；".join(entry.get("titles") or []),
        "原始数据": json.dumps(entry, ensure_ascii=False)}))


def save_metric(day, tool, md5, data):
    _submit(lambda: _create("metrics", {
        "键": f"{day}|{tool}|{md5}", "日期": day, "程序": tool, "文件MD5": md5,
        "数据": json.dumps(data, ensure_ascii=False, default=str)}))


def save_file(e: dict):
    """e：nv_core.put_file 里的那条（kind/name/raw/md5/at/day/who/source/meta）。"""
    def job():
        fields = {"文件名": e["name"], "日期": e["day"], "类型": e["kind"], "MD5": e["md5"],
                  "时间": e["at"].isoformat(timespec="seconds"), "谁": e["who"], "来源": e["source"],
                  "附加信息": json.dumps(e.get("meta") or {}, ensure_ascii=False, default=str)}
        if len(e["raw"]) <= MAX_FILE:
            fields["文件"] = [{"file_token": _upload(e["name"], e["raw"])}]
        _create("files", fields)
    _submit(job)


def save_setting(key, value):
    _submit(lambda: _create("settings", {"键": key, "值": json.dumps(value, ensure_ascii=False)}))


def flush(timeout=15):
    """等后台写完（测试 / 设置页用）。"""
    t = time.time()
    while _q.unfinished_tasks and time.time() - t < timeout:
        time.sleep(0.2)


# ───────────────────────── 对外：读（程序启动时） ─────────────────────────
def load_runlog(limit=3000):
    out = []
    for f in _list("runlog"):
        try:
            out.append(json.loads(_txt(f.get("原始数据"))))
        except Exception:  # noqa: BLE001
            pass
    out.sort(key=lambda e: e.get("ts", ""))
    return out[-limit:]


def load_metrics(days):
    """days：要读回的日期列表。返回 {日期: {程序: {md5: 数据}}}，后写的覆盖先写的。"""
    mets = {}
    for d in days:
        for f in _list("metrics", d):
            try:
                mets.setdefault(d, {}).setdefault(_txt(f.get("程序")), {})[_txt(f.get("文件MD5"))] = \
                    json.loads(_txt(f.get("数据")))
            except Exception:  # noqa: BLE001
                pass
    return mets


def load_files(day):
    """今天存过的文件（含文件内容）。返回 [dict(kind,name,raw,md5,at,day,who,source,meta)]，按时间先后。"""
    out, seen = [], set()
    for f in _list("files", day):
        att = f.get("文件") or []
        md5 = _txt(f.get("MD5"))
        if not att or md5 in seen:
            continue
        try:
            raw = _download(att[0]["file_token"])
            out.append({"kind": _txt(f.get("类型")), "name": _txt(f.get("文件名")), "raw": raw, "md5": md5,
                        "at": _dt(_txt(f.get("时间"))), "day": day, "who": _txt(f.get("谁")),
                        "source": _txt(f.get("来源")), "meta": json.loads(_txt(f.get("附加信息")) or "{}")})
            seen.add(md5)
        except Exception as e:  # noqa: BLE001
            _mark(False, str(e)[:300])
    out.sort(key=lambda e: e["at"])
    return out


def load_settings():
    out = {}
    for f in _list("settings"):
        try:
            k = _txt(f.get("键"))
            if not k.startswith("_"):
                out[k] = json.loads(_txt(f.get("值")))
        except Exception:  # noqa: BLE001
            pass
    return out


def _dt(s):
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=_LA)


_probe = {"at": 0.0, "ok": False, "err": ""}


def _write_probe():
    """真写一条、再读回来，确认写得进去（以前只试了读，读得到就显示「已连上」，其实写不进去）。
    每个程序进程最多 10 分钟试一次，写在 settings 表，键以 _ 开头，读设置时会跳过。"""
    if time.time() - _probe["at"] < 600:
        return _probe["ok"], _probe["err"]
    try:
        stamp = datetime.now(_LA).isoformat(timespec="seconds")
        _create("settings", {"键": "_写入测试", "值": json.dumps(stamp)})
        got = [f for f in _list("settings") if _txt(f.get("键")) == "_写入测试" and stamp in _txt(f.get("值"))]
        if not got:
            raise nv_lark.LarkError("写进去以后读不回来")
        _probe.update(at=time.time(), ok=True, err="")
    except Exception as e:  # noqa: BLE001
        _probe.update(at=time.time(), ok=False, err=str(e)[:300])
    return _probe["ok"], _probe["err"]


def check():
    """设置页用：现在能不能读写数据存档。返回 (能不能, 说明)。"""
    if not enabled():
        return False, "Secrets 里没有 LARK_APP_ID / LARK_APP_SECRET，只能存在服务器上（重启会丢）"
    try:
        _list("settings")
    except Exception as e:  # noqa: BLE001
        return False, f"连不上数据存档：{e}。如果 Secrets 里的 Lark 应用不是建表的那个，要在 Lark 里把它加为表格协作者（可编辑）。"
    ok, err = _write_probe()
    if not ok:
        return False, f"读得到但写不进数据存档：{err}"
    st_ = status()
    if st_["queued"]:
        return False, (f"有 {st_['queued']} 条还没写进 Lark，正在重试（现在重启会丢这些）。"
                       f"最近的错误：{st_['err'] or '无'}")
    return True, f"已连上 Lark「NailVesta 中台工作台 · 数据存档」，写入测试通过，本次启动后已写入 {st_['written']} 条，重启不会丢"
