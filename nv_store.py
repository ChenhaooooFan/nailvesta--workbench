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
import archive
import queue
import threading
import time

import requests

import nv_lark

# 表格是 12-06 用应用身份建的；要换表的话在 Secrets 里填 NV_STORE_BASE = "https://…/base/xxx"
_DEFAULT_BASE = "Iw67bMcpca4pmOszd1QlgZnjgVe"
TABLES = {"runlog": "tblJTZeXcQCievGr", "metrics": "tblNtEQAUXD9lBZp",
          "files": "tblTRgH91rWhZ7S9", "settings": "tbl6tsvVMEXbt0Zw"}
MAX_FILE = 20 * 1024 * 1024          # Lark 一次上传最大 20MB，大文件分块写入同一记录

_status = {"ok": None, "err": "", "at": 0.0, "queued": 0}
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
    return dict(_status, queued=_q.unfinished_tasks)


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
        out += [it.get("fields") or {} for it in d.get("items") or []]
        if not d.get("has_more"):
            break
        page = d.get("page_token", "")
    if day:
        out = [f for f in out if _txt(f.get("日期")) == day]
    return out


def _create(table, fields):
    nv_lark._check(requests.post(_url(table), headers=_h(), json={"fields": fields}, timeout=30), "写数据存档")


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
def _run():
    while True:
        job = _q.get()
        for attempt in range(3):
            try:
                job()
                _mark(True)
                break
            except Exception as e:  # noqa: BLE001
                _mark(False, str(e)[:300])
                time.sleep(2 * (attempt + 1))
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
    cloud = enabled()
    archive.save(e, "等待同步" if cloud else "仅本机")
    if not cloud:
        return

    def job():
        try:
            pieces = []
            for start in range(0, len(e["raw"]), MAX_FILE):
                name = e["name"] if len(e["raw"]) <= MAX_FILE else f"nv-{e['md5']}-{start // MAX_FILE:04d}.bin"
                pieces.append(_upload(name, e["raw"][start:start+MAX_FILE]))
            meta = dict(e.get("meta") or {})
            if len(pieces)>1:
                meta["_parts"]=pieces
            fields = {"文件名": e["name"], "日期": e["day"], "类型": e["kind"], "MD5": e["md5"],
                      "时间": e["at"].isoformat(), "谁": e["who"], "来源": e["source"],
                      "附加信息": json.dumps(meta, ensure_ascii=False, default=str),
                      "文件": [{"file_token": token} for token in pieces]}
            _create("files", fields)
            archive.mark(e, "已写入云端")
        except Exception:
            archive.mark(e, "同步失败")
            raise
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
    """运行记录只留最近 limit 条；工作流事件（满额送笔活动、Bundle 组合配置、排序、交接、任务状态…）全部留下。
    12-17：以前是连事件一起只留最近 3000 条，记录多了以后，早先保存的活动设置 / Bundle 配置重启后就读不回来了。"""
    out = []
    for f in _list("runlog"):
        try:
            out.append(json.loads(_txt(f.get("原始数据"))))
        except Exception:  # noqa: BLE001
            pass
    out.sort(key=lambda e: e.get("ts", ""))
    events = [e for e in out if e.get("event")]
    runs = [e for e in out if not e.get("event")]
    return sorted(events + runs[-limit:], key=lambda e: e.get("ts", ""))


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


_archive_health = {}

def load_files(day, failures=None, known=()):
    from datetime import datetime
    out, seen = [], set(known)
    records = _list("files", day)
    if not records:
        # Lark may return an empty filtered page without a filter error.
        # Only consider rows explicitly matching this LA day.
        all_rows = _list("files")
        records = [row for row in all_rows if _txt(row.get("日期")).strip() == day]
        if not records and failures is not None:
            _archive_health[day] = (len(all_rows), sum(bool(r.get("文件")) for r in all_rows))
    for f in records:
        try:
            meta = json.loads(_txt(f.get("附加信息")) or "{}")
            e = {"kind": _txt(f.get("类型")), "name": _txt(f.get("文件名")), "md5": _txt(f.get("MD5")),
                 "at": datetime.fromisoformat(_txt(f.get("时间"))), "day": day, "who": _txt(f.get("谁")),
                 "source": _txt(f.get("来源")), "meta": meta}
            key = archive.identity(e)
            if key in seen:
                continue
            att = [a["file_token"] for a in f.get("文件") or []]
            parts = meta.pop("_parts", att)
            if not parts or sorted(att)!=sorted(parts):
                raise ValueError("仅有记录或分块不全，请重新提供原文件")
            e["raw"] = b"".join(_download(token) for token in parts)
            archive.verify(e)
            archive.save(e, "已从云端校验")
            out.append(e)
            seen.add(key)
        except Exception as exc:
            msg = _txt(f.get("文件名")) + " · " + (str(exc) if isinstance(exc, ValueError) else "附件恢复失败")
            if failures is not None:
                failures.append(msg)
            _mark(False, msg[:300])
    return sorted(out, key=lambda e:e["at"])


def load_settings():
    out = {}
    for f in _list("settings"):
        try:
            out[_txt(f.get("键"))] = json.loads(_txt(f.get("值")))
        except Exception:  # noqa: BLE001
            pass
    return out


def check():
    """设置页用：现在能不能读写数据存档。返回 (能不能, 说明)。"""
    if not enabled():
        return False, "Secrets 里没有 LARK_APP_ID / LARK_APP_SECRET，仅保存在本机，更换服务器后可能丢失"
    try:
        _list("settings")
        return True, "Lark 配置可读，文件同步状态请在文件中心逐份核对"
    except Exception as e:  # noqa: BLE001
        return False, f"连不上数据存档：{e}。如果 Secrets 里的 Lark 应用不是建表的那个，要在 Lark 里把它加为表格协作者（可编辑）。"
