# Lark 用户身份：登录 + 读多维表格（导出成和手动导出一模一样的 CSV）
#
# 需要在 Streamlit Secrets 里配置：
#   LARK_APP_ID = "cli_xxx"
#   LARK_APP_SECRET = "xxx"
#   LARK_REDIRECT_URI = "https://你的工作台.streamlit.app/"     # 要和 Lark 开放平台「重定向 URL」一字不差
#   LARK_DOMAIN = "larksuite"          # 国际版 Lark；如果是飞书写 "feishu"
#   LARK_SCOPES = ""                   # 一般留空=应用已开通的用户权限都要
#   [lark_tables]                      # 每张表在 Lark 里的链接（浏览器地址栏复制，带 ?table=tbl...）
#   "库存表" = "https://xxx.larksuite.com/base/XXXX?table=tblXXXX"
#
# 读表用「导出任务」接口，拿到的 CSV 和在 Lark 里点「导出 CSV」完全一样，规则代码不用改。
import json
import os
import re
import secrets as _secrets
import time
import urllib.parse
from io import BytesIO

import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, ".nv_data")
TABLES_FILE = os.path.join(DATA_DIR, "lark_tables.json")

# 工作台认识的表（名字和 inv_rules.identify_table 认出来的一致）
TABLE_KINDS = ["库存表", "B4G1", "新普通水单", "深度达人单", "达人换货统计表", "其它出库扣减",
               "未发出包裹信息记录表", "退货入库明细"]


def _st_secrets():
    if os.environ.get("NV_OFFLINE_PREVIEW")=="1":
        return {}
    try:
        import streamlit as st
        return st.secrets
    except Exception:  # noqa: BLE001
        return {}


def _sec(name, default=""):
    if os.environ.get("NV_OFFLINE_PREVIEW")=="1":
        return default
    try:
        return _st_secrets().get(name, default) or default
    except Exception:  # noqa: BLE001
        return default


def domain():
    d = str(_sec("LARK_DOMAIN", "larksuite")).lower()
    if "feishu" in d:
        return "https://open.feishu.cn", "https://accounts.feishu.cn"
    return "https://open.larksuite.com", "https://accounts.larksuite.com"


def configured() -> bool:
    return bool(_sec("LARK_APP_ID") and _sec("LARK_APP_SECRET") and _sec("LARK_REDIRECT_URI"))


# ───────────────────────── 表格链接 ─────────────────────────
def parse_link(url: str):
    """Lark 链接 → (kind, token, table_id)。kind = base / wiki。认不出返回 None。"""
    url = (url or "").strip()
    m = re.search(r"/(base|wiki)/([A-Za-z0-9]+)", url)
    t = re.search(r"[?&]table=(tbl[A-Za-z0-9]+)", url)
    if not (m and t):
        return None
    return m.group(1), m.group(2), t.group(1)


def table_links() -> dict:
    """Secrets 里的 [lark_tables] 为底，设置页保存的覆盖在上面。"""
    out = {}
    try:
        out.update({k: str(v) for k, v in dict(_st_secrets().get("lark_tables", {})).items()})
    except Exception:  # noqa: BLE001
        pass
    try:
        with open(TABLES_FILE, encoding="utf-8") as f:
            out.update(json.load(f))
    except Exception:  # noqa: BLE001
        pass
    out.update(_saved_links())          # 设置页保存过的（存在 Lark 数据存档里，重启不丢）
    return {k: v for k, v in out.items() if v}


_links_cache = {}


def _saved_links() -> dict:
    """设置页保存的表格链接：程序启动后第一次用时从 Lark 数据存档读一次。"""
    if "v" not in _links_cache:
        try:
            import nv_store
            _links_cache["v"] = dict(nv_store.load_settings().get("lark_tables") or {}) if nv_store.enabled() else {}
        except Exception:  # noqa: BLE001
            _links_cache["v"] = {}
    return _links_cache["v"]


def save_table_links(links: dict):
    links = {k: v for k, v in links.items() if v}
    _links_cache["v"] = links
    try:
        import nv_store
        nv_store.save_setting("lark_tables", links)
    except Exception:  # noqa: BLE001
        pass
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(TABLES_FILE, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in links.items() if v}, f, ensure_ascii=False, indent=1)


# ───────────────────────── 登录 ─────────────────────────
def login_url(state: str) -> str:
    _, acc = domain()
    q = {"client_id": _sec("LARK_APP_ID"), "redirect_uri": _sec("LARK_REDIRECT_URI"), "state": state,
         "response_type": "code"}
    if _sec("LARK_SCOPES"):
        q["scope"] = _sec("LARK_SCOPES")
    return f"{acc}/open-apis/authen/v1/authorize?" + urllib.parse.urlencode(q)


def new_state() -> str:
    return _secrets.token_urlsafe(16)


class LarkError(Exception):
    pass


def _check(r: requests.Response, what: str) -> dict:
    try:
        j = r.json()
    except Exception:  # noqa: BLE001
        raise LarkError(f"{what}：Lark 返回的不是 JSON（HTTP {r.status_code}）")
    if j.get("code", 0) != 0:
        msg = j.get("msg") or j.get("error_description") or j.get("error") or ""
        raise LarkError(f"{what}：{msg}（错误码 {j.get('code')}）")
    return j


def exchange_code(code: str) -> dict:
    """授权码 → token。返回 {access_token, refresh_token, expires_at, name, open_id, avatar}。"""
    op, _ = domain()
    j = _check(requests.post(f"{op}/open-apis/authen/v2/oauth/token", timeout=20, json={
        "grant_type": "authorization_code", "client_id": _sec("LARK_APP_ID"),
        "client_secret": _sec("LARK_APP_SECRET"), "code": code, "redirect_uri": _sec("LARK_REDIRECT_URI")}),
        "登录")
    tok = {"access_token": j["access_token"], "refresh_token": j.get("refresh_token", ""),
           "expires_at": time.time() + int(j.get("expires_in", 7000)) - 120}
    tok.update(user_info(tok["access_token"]))
    return tok


def refresh(tok: dict) -> dict:
    if time.time() < tok.get("expires_at", 0) or not tok.get("refresh_token"):
        return tok
    op, _ = domain()
    j = _check(requests.post(f"{op}/open-apis/authen/v2/oauth/token", timeout=20, json={
        "grant_type": "refresh_token", "client_id": _sec("LARK_APP_ID"),
        "client_secret": _sec("LARK_APP_SECRET"), "refresh_token": tok["refresh_token"]}), "续登录")
    tok = dict(tok, access_token=j["access_token"], refresh_token=j.get("refresh_token", tok["refresh_token"]),
               expires_at=time.time() + int(j.get("expires_in", 7000)) - 120)
    return tok


def _get(tok, path, what, **params):
    op, _ = domain()
    return _check(requests.get(op + path, params=params, timeout=30,
                               headers={"Authorization": f"Bearer {tok['access_token']}"}), what)


def user_info(access_token: str) -> dict:
    d = _get({"access_token": access_token}, "/open-apis/authen/v1/user_info", "读取你是谁")["data"]
    return {"name": d.get("name") or d.get("en_name") or "", "open_id": d.get("open_id", ""),
            "avatar": d.get("avatar_thumb") or d.get("avatar_url") or ""}


# ───────────────────────── 读表 ─────────────────────────
def _base_token(tok, kind, token):
    if kind == "base":
        return token
    node = _get(tok, "/open-apis/wiki/v2/spaces/get_node", "打开知识库里的表", token=token)["data"]["node"]
    if node.get("obj_type") != "bitable":
        raise LarkError("这个知识库链接不是多维表格")
    return node["obj_token"]


def export_csv(tok: dict, url: str, timeout_s: int = 90) -> bytes:
    """和在 Lark 里点「导出 CSV」一样的文件。"""
    p = parse_link(url)
    if not p:
        raise LarkError("链接认不出来，要带 ?table=tbl… 的那种（在表格里点一下这张表，再复制浏览器地址栏）")
    app_token = _base_token(tok, p[0], p[1])
    op, _ = domain()
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    j = _check(requests.post(f"{op}/open-apis/drive/v1/export_tasks", headers=h, timeout=30, json={
        "file_extension": "csv", "token": app_token, "type": "bitable", "sub_id": p[2]}), "发起导出")
    ticket = j["data"]["ticket"]
    t0 = time.time()
    while True:
        r = _get(tok, f"/open-apis/drive/v1/export_tasks/{ticket}", "等待导出", token=app_token)["data"]["result"]
        st_ = r.get("job_status")
        if st_ == 0 and r.get("file_token"):
            break
        if st_ not in (1, 2, None):
            raise LarkError(f"导出失败：{r.get('job_error_msg') or st_}")
        if time.time() - t0 > timeout_s:
            raise LarkError("导出超时，表太大或 Lark 太忙，稍后再试")
        time.sleep(1.2)
    d = requests.get(f"{op}/open-apis/drive/v1/export_tasks/file/{r['file_token']}/download", headers=h, timeout=60)
    if d.status_code != 200:
        raise LarkError(f"下载导出文件失败（HTTP {d.status_code}）")
    return d.content


def csv_to_df(raw: bytes):
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            d = pd.read_csv(BytesIO(raw), dtype=str, keep_default_na=False, encoding=enc)
            d.columns = [str(c).strip() for c in d.columns]
            import waterlabel_type as WT
            return WT.normalize_type_column(d)   # 水单类型/客诉类型 统一成「水单类型」
        except Exception:  # noqa: BLE001
            continue
    return None
