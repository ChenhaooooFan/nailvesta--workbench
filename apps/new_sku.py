"""
NailVesta 新款自动更新器（for TK_PickingList / sku_data.py）
===========================================================
上传"新款明细 CSV"→ 自动合并进当前 sku_data.py →【一键提交回 GitHub】→ 拣货程序自动重部署。
全程无需手动上传/下载任何文件。

【自动提交怎么工作】
- 直接读取 GitHub 仓库 ChenhaooooFan/TK_PickingList 的 sku_data.py（权威版本）
- 合并这批新款后，用 GitHub API 把新文件提交回 main 分支
- 拣货程序（连着同一个仓库）随即自动重新部署，新款不再显示「❓未识别」

【必须在 Streamlit 后台配置的 Secrets】（Manage app ▸ Settings ▸ Secrets）
    GITHUB_TOKEN = "github_pat_xxx"   # 只授权 TK_PickingList 仓库 Contents 读写的细粒度 Token
    APP_PASSWORD = "你自己设的访问密码"  # 防止别人拿到链接乱改仓库
未配置 GITHUB_TOKEN 时，自动提交按钮不可用，但仍可下载文件手动上传。

【输入】新款明细 CSV（含 `SKU`、`款式英文名称` 两列，即产品图册导出表）
【依赖】streamlit, pandas, requests

【12-02 中台统一优化】
- 页面加「大汇报栏」：哪些款会被加进去 / 哪些需要人工看，一目了然，可下载核对清单
- 提交前把关：SKU 格式不对（如 NOX42、"NOB001 / NOB002"）默认不加；英文名和别的 SKU 重名、
  同一个 SKU 在 CSV 里写了两个名字、疑似 B 链 → 都列成核对项
- 防误操作：传成了整本图册（大部分早就有了）时提醒——否则「替换」模式会把几百款都标成粉色新款
- 仓库里现有 sku_data.py 的可疑项（格式不对的 SKU、两个 SKU 同名）也列出来供参考
- 提交冲突（别人刚好也提交了）时给出明白的提示
"""
import base64
import json
import re

import pandas as pd
import requests
import streamlit as st
from nv_core import stop_page
import workflow as W

import nv_core as C

from nv_report import Report

# ----------------------------------------------------------------------------
# 目标仓库（拣货程序所在仓库 / 要更新的文件）
# ----------------------------------------------------------------------------
# 中台工作台版：拣货程序和 sku_data.py 都在工作台仓库里。仓库名可在 Streamlit Secrets 里用 SKU_REPO 改。
def _secret(name, default):
    try:
        return C.nv_lark._st_secrets().get(name, default)
    except Exception:  # noqa: BLE001
        return default


OWNER = _secret("SKU_OWNER", "ChenhaooooFan")
REPO = _secret("SKU_REPO", "nailvesta--workbench")
BRANCH = _secret("SKU_BRANCH", "main")
FILE_PATH = _secret("SKU_FILE_PATH", "sku_data.py")
API_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/{FILE_PATH}"

SKU_RE = re.compile(r"^[A-Z]{3}\d{3}$")
SPECIAL_SKUS = {"NM001", "NF001", "NB001", "AUCTION"}   # 历史上就有的特殊编码，不算格式错误

B_CHAIN_HINTS = ("tool", "kit", "storage", "box", "binder", "organizer",
                 "工具", "收纳", "折叠盒", "美甲册", "册")

HEADER_DOC = '''"""
NailVesta SKU 对照表（数据文件）
================================
⚠️ 有新款上架时只需要改这个文件，不用动 app.py：
- 新增甲片款式   → SKU_NAMES 加一行
- 新增近期新款   → 同时加入 NEW_SKUS（粉色标记）
- 新增无尺寸 SKU → 加入 SKU_NAMES 和 SIZELESS_SKUS
- 新增 B链产品   → B_CHAIN_SKU_MAP 加一行
改完 push 到 GitHub，否则线上仍是旧版，会出现"❓未识别"。

（本文件由「新款自动更新器」自动提交）
"""
'''


# ============================================================================
# Secrets 安全读取（未配置 secrets 文件时不报错）
# ============================================================================
def get_secret(name):
    try:
        return C.nv_lark._st_secrets().get(name)
    except Exception:  # noqa: BLE001
        return None


# ============================================================================
# GitHub API
# ============================================================================
def gh_headers(token=None):
    h = {"Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def gh_get_file(token=None):
    """读取仓库里当前 sku_data.py，返回 (源码文本, blob sha)。公开仓库无 token 也能读。"""
    r = requests.get(API_URL, headers=gh_headers(token),
                     params={"ref": BRANCH}, timeout=20)
    r.raise_for_status()
    j = r.json()
    content = base64.b64decode(j["content"]).decode("utf-8")
    return content, j["sha"]


def gh_put_file(token, new_content, sha, message):
    """把新内容提交回 GitHub，返回 commit 的 html_url。"""
    payload = {
        "message": message,
        "content": base64.b64encode(new_content.encode("utf-8")).decode("ascii"),
        "sha": sha,
        "branch": BRANCH,
    }
    r = requests.put(API_URL, headers=gh_headers(token),
                     data=json.dumps(payload), timeout=20)
    r.raise_for_status()
    return r.json()["commit"]["html_url"]


# ============================================================================
# 解析当前 sku_data.py（纯数据文件，exec 取出四个结构）
# ============================================================================
def parse_sku_data(source_code: str):
    ns = {}
    try:
        exec(source_code, {}, ns)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"当前 sku_data.py 解析失败：{e}") from e
    for key in ("SKU_NAMES", "NEW_SKUS", "SIZELESS_SKUS", "B_CHAIN_SKU_MAP"):
        if key not in ns:
            raise ValueError(f"当前 sku_data.py 缺少 {key}")
    return (dict(ns["SKU_NAMES"]), set(ns["NEW_SKUS"]),
            set(ns["SIZELESS_SKUS"]), dict(ns["B_CHAIN_SKU_MAP"]))


# ============================================================================
# 解析新款 CSV
# ============================================================================
def _find_col(cols, *candidates):
    norm = {c.strip(): c for c in cols}
    for cand in candidates:
        if cand in norm:
            return norm[cand]
    return None


def parse_new_csv(file) -> pd.DataFrame:
    df = pd.read_csv(file, dtype=str).fillna("")
    sku_col = _find_col(df.columns, "SKU", "Seller SKU", "sku")
    en_col = _find_col(df.columns, "款式英文名称", "英文名称", "English Name", "Product Name")
    cn_col = _find_col(df.columns, "中文名称", "中文名")
    if not sku_col or not en_col:
        raise ValueError("CSV 至少要有 'SKU' 和 '款式英文名称' 两列")
    out = pd.DataFrame({
        "SKU": df[sku_col].str.strip(),
        "英文名称": df[en_col].str.strip(),
        "中文名称": (df[cn_col].str.strip() if cn_col else ""),
    })
    out["SKU"] = out["SKU"].str.upper()
    blank = out[(out["SKU"] == "") | (out["英文名称"] == "")]
    out = out[(out["SKU"] != "") & (out["英文名称"] != "")].reset_index(drop=True)
    # 同一个 SKU 在 CSV 里出现多次、名字还不一样 → 只留第一个，并记下来提醒
    multi = out.groupby("SKU")["英文名称"].nunique()
    dup_conflict = out[out["SKU"].isin(multi[multi > 1].index)].copy()
    out = out.drop_duplicates(subset="SKU", keep="first").reset_index(drop=True)
    out.attrs["blank_rows"] = len(blank)
    out.attrs["dup_conflict"] = dup_conflict
    return out


# ============================================================================
# 合并逻辑
# ============================================================================
def diff_and_merge(new_df, sku_names, overwrite_conflicts, allow_bad_format=False):
    merged = dict(sku_names)
    rows, batch_skus = [], []
    for _, r in new_df.iterrows():
        sku, en, cn = r["SKU"], r["英文名称"], r["中文名称"]
        bad_fmt = not SKU_RE.match(sku) and sku not in SPECIAL_SKUS
        if bad_fmt and not allow_bad_format and sku not in sku_names:
            rows.append({"SKU": sku, "中文名称": cn, "英文名称": en,
                         "状态": "⛔ SKU 格式不对，没加（应为 3 个字母 + 3 位数字）"})
            continue
        batch_skus.append(sku)
        if sku not in sku_names:
            status = "🆕 新增"
            merged[sku] = en
        elif sku_names[sku] == en:
            status = "✅ 已存在（同名，跳过）"
        elif overwrite_conflicts:
            status = f"♻️ 名称更新（旧：{sku_names[sku]}）"
            merged[sku] = en
        else:
            status = f"⚠️ 名称冲突（保留旧：{sku_names[sku]}）"
        low = f"{en} {cn}".lower()
        # 按整词判断（以前用包含：Cocoa Kitten / Bakery Kitty 会因为 "kit" 被误判）
        if re.search(r"\b(tools?|kits?|toolkits?|storage|box|binder|organizer)\b", low) or \
                any(h in low for h in B_CHAIN_HINTS if not h.isascii()):
            status += " · 疑似B链，请手动补 B_CHAIN_SKU_MAP"
        rows.append({"SKU": sku, "中文名称": cn, "英文名称": en, "状态": status})
    return pd.DataFrame(rows), merged, batch_skus


# ============================================================================
# 生成新的 sku_data.py
# ============================================================================
def _fmt_dict(name, d, per_line=3):
    lines = [f"{name} = {{"]
    items = list(d.items())
    for i in range(0, len(items), per_line):
        chunk = items[i:i + per_line]
        lines.append("    " + " ".join(f"{k!r}: {v!r}," for k, v in chunk))
    lines.append("}")
    return "\n".join(lines)


def _fmt_set(name, s, per_line=6):
    vals = sorted(s)
    if not vals:
        return f"{name} = set()"
    lines = [f"{name} = {{"]
    for i in range(0, len(vals), per_line):
        chunk = vals[i:i + per_line]
        lines.append("    " + " ".join(f"{v!r}," for v in chunk))
    lines.append("}")
    return "\n".join(lines)


def build_sku_data_py(sku_names, new_skus, sizeless, b_chain) -> str:
    parts = [
        HEADER_DOC.strip(), "",
        "# ---- 甲片款式：SKU 前缀 → 产品名 ----",
        _fmt_dict("SKU_NAMES", sku_names), "",
        "# ---- 近期新款（明细表里标粉色） ----",
        _fmt_set("NEW_SKUS", new_skus), "",
        "# ---- 无尺寸特殊款（独立成行、灰色背景、不参与库位拣货） ----",
        _fmt_set("SIZELESS_SKUS", sizeless), "",
        "# ---- B链产品：SKU → 汇总名称 ----",
        _fmt_dict("B_CHAIN_SKU_MAP", b_chain, per_line=1), "",
    ]
    return "\n".join(parts)


# ============================================================================
# 页面
# ============================================================================

# ---- 访问密码（若在 Secrets 里设了 APP_PASSWORD 就启用） ----
_pw = get_secret("APP_PASSWORD")
if _pw:
    entered = st.text_input("访问密码", type="password")
    if entered != _pw:
        if entered:
            st.error("密码错误")
        st.info("请输入访问密码后使用。")
        stop_page()

TOKEN = get_secret("GITHUB_TOKEN")

with st.expander("怎么用 / 如何配置自动提交", expanded=not TOKEN):
    st.markdown(
        f"""
**日常使用（配置好之后）**
1. 上传**新款明细 CSV**（含 `SKU`、`款式英文名称` 两列）。
2. 点 **预览本次改动**，核对下方的改动表。
3. 点 **确认更新并提交到 GitHub** → 完成，拣货程序会在一两分钟内自动更新。

**一次性配置自动提交**（在 Streamlit：Manage app ▸ Settings ▸ Secrets 里粘贴）
```
GITHUB_TOKEN = "github_pat_你的token"
APP_PASSWORD = "你自己设的密码"
```
- Token 用 GitHub **细粒度 PAT**，仅授权仓库 `{OWNER}/{REPO}`、权限 **Contents: Read and write** 即可，别给多余权限。
- 目标：仓库 `{OWNER}/{REPO}`，文件 `{FILE_PATH}`，分支 `{BRANCH}`。
"""
    )

if TOKEN:
    st.success("已检测到 GITHUB_TOKEN，可直接提交回 GitHub。")
else:
    st.warning("未配置 GITHUB_TOKEN：自动提交不可用，只能下载文件手动上传。配置方法见上方说明。")

# ---- 上传新款 CSV ----
new_csv = C.file_input("新款明细", "新款明细 CSV（含 SKU、款式英文名称）", key="ns_csv", types=["csv"])

st.subheader("选项")
new_mode = st.radio(
    "NEW_SKUS（粉色新款）处理方式",
    ["替换：只把这批当作粉色新款（推荐）", "累加：保留旧的 NEW_SKUS 再加这批"],
)
overwrite = st.checkbox("同 SKU 但英文名不同时，用 CSV 里的新名覆盖旧名", value=False)
allow_bad = st.checkbox("格式不标准的 SKU（如 NOX42）也照样加进去", value=False,
                        help="默认不加：少一位数字的 SKU 多半是录错了，加进去会让拣货单把它当成另一款。")

st.divider()

if not new_csv:
    stop_page()

if not C.run_button("预览本次改动", 模式=new_mode,覆盖=overwrite):
    stop_page()

# ---- 读取仓库当前文件 + 解析 + 合并 ----
try:
    current_code, current_sha = gh_get_file(TOKEN)
except Exception as e:  # noqa: BLE001
    st.error(f"读取 GitHub 上的 sku_data.py 失败：{e}")
    stop_page()

try:
    new_df = parse_new_csv(new_csv)
    sku_names, old_new_skus, sizeless, b_chain = parse_sku_data(current_code)
except Exception as e:  # noqa: BLE001
    st.error(f"{e}")
    stop_page()

if new_df.empty:
    st.warning("CSV 里没有有效的 SKU 行（SKU 和款式英文名称都要有值）")
    stop_page()

change_df, merged_names, batch_skus = diff_and_merge(new_df, sku_names, overwrite, allow_bad)
final_new_skus = set(batch_skus) if new_mode.startswith("替换") else (set(old_new_skus) | set(batch_skus))
new_code = build_sku_data_py(merged_names, final_new_skus, sizeless, b_chain)

# ---- 汇总 + 汇报栏 ----
n_add = int(change_df["状态"].str.startswith("🆕").sum())
n_exist = int(change_df["状态"].str.startswith("✅").sum())
n_conflict = int(change_df["状态"].str.contains("冲突|更新").sum())
no_change = (new_code == current_code)

rep = Report("新款更新器")
_bad = change_df[change_df["状态"].str.startswith("⛔")]
if len(_bad):
    rep.check("SKU 格式不对，没加进去", "SKU 应该是 3 个字母 + 3 位数字（如 NOX042）。少一位、多个 SKU 挤在一格（NOB001 / NOB002）的都没加。",
              detail=_bad[["SKU", "中文名称", "英文名称"]],
              fix="去产品图册把 SKU 改对再导出；确实就是这个编码的话，勾选上面的「格式不标准的 SKU 也照样加进去」。")
if allow_bad:
    _forced = change_df[change_df["SKU"].map(lambda x: not SKU_RE.match(x) and x not in SPECIAL_SKUS)
                        & change_df["状态"].str.startswith("🆕")]
    if len(_forced):
        rep.check("格式不标准的 SKU 按你的选择加进去了", "", detail=_forced[["SKU", "英文名称"]],
                  fix="确认拣货 PDF 上的 Seller SKU 真的就是这个写法。")
_conf = change_df[change_df["状态"].str.contains("冲突")]
if len(_conf):
    rep.check("同一个 SKU，CSV 里的英文名和拣货程序里现有的不一样（保留了旧名）", "",
              detail=_conf[["SKU", "英文名称", "状态"]],
              fix="以产品图册为准：图册是对的 → 勾选「用 CSV 里的新名覆盖旧名」；图册写错了 → 去改图册。")
# 英文名和「别的 SKU」重名
_name_owner = {}
for k, v in sku_names.items():
    _name_owner.setdefault(v.strip().casefold(), []).append(k)
_same_name = []
for _, r in change_df[change_df["状态"].str.startswith("🆕")].iterrows():
    others = [k for k in _name_owner.get(r["英文名称"].strip().casefold(), []) if k != r["SKU"]]
    if others:
        _same_name.append({"新 SKU": r["SKU"], "英文名称": r["英文名称"], "已经用这个名字的 SKU": "、".join(others)})
if _same_name:
    rep.check("新款的英文名和已有的款重名", "两个 SKU 叫同一个名字，拣货单上分不清是哪一款（可能是同款换甲型，也可能是 SKU 录错了）。",
              detail=pd.DataFrame(_same_name),
              fix="同款不同甲型 → 不用管；SKU 录错了 → 去图册改对再传。")
_dupc = new_df.attrs.get("dup_conflict")
if _dupc is not None and len(_dupc):
    rep.check("同一个 SKU 在 CSV 里出现了好几次、名字还不一样（用了第一个）", "", detail=_dupc[["SKU", "英文名称"]],
              fix="去产品图册查哪个名字是对的。")
_bchain = change_df[change_df["状态"].str.contains("疑似B链")]
if len(_bchain):
    rep.check("疑似 B 链 / 工具类产品", "名字里有 tool / kit / box / 收纳 等字样，程序只加进了款式名单，没有自动放进 B 链汇总。",
              detail=_bchain[["SKU", "英文名称"]],
              fix="如果是 B 链产品，请告诉维护的同事手动补到 B_CHAIN_SKU_MAP。")
if new_mode.startswith("替换") and len(change_df) >= 30 and n_add <= len(change_df) * 0.3:
    rep.check(f"这次传了 {len(change_df)} 款，但只有 {n_add} 款是新的——像是传成了整本图册",
              "选的是「替换」模式：这批全部会被标成粉色新款，拣货单上会一片粉。",
              fix="只导出「待上架新款」那个视图再传；或者把上面的处理方式改成「累加」。")

# 仓库里现有 sku_data.py 的可疑项（仅供参考，不会自动改）
_old_bad = [k for k in sku_names if not SKU_RE.match(k) and k not in SPECIAL_SKUS]
_old_dup = {n: ks for n, ks in _name_owner.items() if len(ks) > 1}
if _old_bad or _old_dup:
    rep.info("拣货程序现有款式表里的可疑项（以前就有，本次不会改）",
             "格式不标准的：" + ("、".join(f"{k}={sku_names[k]}" for k in _old_bad) or "无") + "。",
             detail=pd.DataFrame([{"英文名称": sku_names[ks[0]], "SKU": "、".join(ks)} for ks in _old_dup.values()]))
if new_df.attrs.get("blank_rows"):
    rep.info(f"CSV 里 {new_df.attrs['blank_rows']} 行 SKU 或英文名是空的，已跳过", "")

rep.done("本批", f"{len(change_df)} 款：新增 {n_add}，已存在 {n_exist}，名称冲突/更新 {n_conflict}")
if no_change:
    rep.done("拣货程序已经是最新的", "和仓库当前版本没有差异，不用提交")
rep.render()

c1, c2, c3, c4 = st.columns(4)
c1.metric("CSV 有效款", len(change_df))
c2.metric("🆕 新增", n_add)
c3.metric("已存在", n_exist)
c4.metric("名称冲突/更新", n_conflict)

st.subheader("本次改动")
st.dataframe(change_df, width="stretch", hide_index=True)

# ---- 提交 / 下载 ----
@st.fragment
def submit_preview():
    st.subheader("更新")
    col_a, col_b = st.columns([2, 1])

    with col_a:
        disabled = (TOKEN is None) or no_change
        if st.button("确认更新并提交到 GitHub", type="primary", disabled=disabled,
                     width="stretch"):
            try:
                msg = f"自动更新 sku_data.py：新增 {n_add} 款新品（{', '.join(batch_skus)}）"
                url = gh_put_file(TOKEN, new_code, current_sha, msg)
                st.success("已提交到 GitHub！拣货程序会在一两分钟内自动重部署。")
                st.markdown(f"[查看这次提交]({url})")
                st.balloons()
            except requests.HTTPError as e:
                code = e.response.status_code if e.response is not None else ""
                if code == 409:
                    st.error("提交失败：刚好有人也改了 sku_data.py。请刷新页面重新上传一次（程序会读最新的版本再合并）。")
                elif code in (401, 403):
                    st.error("提交失败：GITHUB_TOKEN 没权限或已过期。请找管理员在 Streamlit Secrets 里换一个新的 token。")
                else:
                    st.error(f"提交失败：{e}")
            except Exception as e:  # noqa: BLE001
                st.error(f"提交失败：{e}")
        if TOKEN is None:
            st.caption("（未配置 GITHUB_TOKEN，按钮不可用——请先在 Secrets 里配置，或用右侧下载手动上传）")

    with col_b:
        W.download(st, "下载 sku_data.py（备用）", data=new_code.encode("utf-8"),
                           file_name="sku_data.py", mime="text/x-python",
                           on_click="ignore", width="stretch")

    with st.expander("预览生成的 sku_data.py"):
        st.code(new_code, language="python", height=360)

submit_preview()
