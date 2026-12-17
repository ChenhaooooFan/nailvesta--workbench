# 设置：我是谁 · 安装检查 · Lark 表格链接 + 测试读取
import os

import streamlit as st

import inv_rules as R
import nv_core as C
import nv_lark
import nv_store

C.simple_header("设置", "其它")

# ───────────────────────── 我是谁 ─────────────────────────
C.sec("我是谁")
tok = C.lark_token()
if tok:
    st.success(f"已用 Lark 登录：**{tok['name']}**。运行记录记在你名下；读表用你自己的权限。")
elif nv_lark.configured():
    st.warning("还没登录。点左边栏的「用 Lark 登录」。")
else:
    st.info(f"Lark 登录还没配置，现在用左边栏填的名字记录：**{C.current_user() or '（没填）'}**。")

# ───────────────────────── 安装检查 ─────────────────────────
C.sec("安装检查（换电脑 / 重新部署先看这里）")


def _has(k):
    try:
        return bool(nv_lark._st_secrets().get(k))
    except Exception:  # noqa: BLE001
        return False


def _writable():
    try:
        os.makedirs(nv_lark.DATA_DIR, exist_ok=True)
        p = os.path.join(nv_lark.DATA_DIR, ".probe")
        open(p, "w").write("1")
        os.remove(p)
        return True
    except Exception:  # noqa: BLE001
        return False


checks = [
    ("Lark 应用 ID（LARK_APP_ID）", _has("LARK_APP_ID"), "Lark 登录要用"),
    ("Lark 应用密钥（LARK_APP_SECRET）", _has("LARK_APP_SECRET"), "Lark 登录要用"),
    ("登录回跳地址（LARK_REDIRECT_URI）", _has("LARK_REDIRECT_URI"), "要和 Lark 开放平台填的一字不差"),
    ("GitHub Token（GITHUB_TOKEN）", _has("GITHUB_TOKEN"), "新款更新器一键提交要用；不配只能手动上传"),
]
_st_ok, _st_msg = nv_store.check()
checks.append(("数据存档（Lark）", _st_ok, _st_msg))
checks.append(("Lark 群机器人（LARK_ALERT_WEBHOOK）", _has("LARK_ALERT_WEBHOOK"), "首页「发到 Lark 群」要用；不配就不会发"))
# 12-17：全部配好时收成一行，点开再看明细；有没配的就直接摊开
_n_ok = sum(1 for _, ok, _ in checks if ok)
_box = (st.expander(f"✓ 全部 {len(checks)} 项都已配好（点开看明细）", expanded=False) if _n_ok == len(checks)
        else st.container())
if _n_ok < len(checks):
    st.caption(f"{_n_ok} / {len(checks)} 项已配好。")
for name, ok, why in checks:
    _box.markdown(f"<div class='nv-lr'><div class='nv-lh' style='cursor:default'><span class='nv-bdg {'ok' if ok else 'idle'}'>"
                f"{'已配好' if ok else '没配'}</span><span class='t'>{C.esc(name)}<br>"
                f"<span class='nv-s' style='font-weight:400'>{C.esc(why)}</span></span></div></div>", unsafe_allow_html=True)

# ───────────────────────── 表格链接 ─────────────────────────
C.sec("Lark 表格链接")
st.caption("在 Lark 里打开这张表 → 点一下左边对应的数据表 → 复制浏览器地址栏（要带 ?table=tbl… 那段）。"
           "配好后首页能一键读取全部表，「库存核算」也不用再导出上传。")
links = nv_lark.table_links()
new = {}
for k in nv_lark.TABLE_KINDS:
    c1, c2, c3 = st.columns([1.3, 5, 1.2], vertical_alignment="bottom")
    c1.markdown(f"**{k}**")
    new[k] = c2.text_input(k, value=links.get(k, ""), key=f"lk_{k}", label_visibility="collapsed",
                           placeholder="https://xxx.larksuite.com/base/…?table=tbl…").strip()
    if new[k] and not nv_lark.parse_link(new[k]):
        c2.caption("认不出这个链接，要带 ?table=tbl…")
    if c3.button("测试读取", key=f"t_{k}", disabled=not (tok and new[k])):
        try:
            with st.spinner("读取中…"):
                df = nv_lark.csv_to_df(nv_lark.export_csv(tok, new[k]))
            kind = R.identify_table(df) if df is not None else ""
            if kind == k:
                st.success(f"{k}：读到 {len(df)} 行，列名对得上")
                C.put_table(k, df, "Lark", "Lark 实时读取")
            else:
                st.error(f"{k}：读到了，但看起来不是这张表（程序认成「{kind or '认不出'}」）。检查链接是不是点错了数据表。")
        except Exception as e:  # noqa: BLE001
            st.error(f"{k}：{e}")

if st.button("保存链接", type="primary"):
    nv_lark.save_table_links(new)
    st.success("已保存。")

with st.expander("把链接固定下来（重新部署也不丢）"):
    st.caption("上面「保存」存在服务器上，重新部署会清空。把下面这段粘贴到 Streamlit → Manage app → Settings → Secrets 末尾就永久生效。")
    st.code("[lark_tables]\n" + "\n".join(f'"{k}" = "{v}"' for k, v in new.items() if v), language="toml")

with st.expander("管理员：怎么开通 Lark 登录（只需做一次）"):
    st.markdown("""
1. 打开 Lark 开放平台 → 我们自己的企业自建应用（或新建一个，名字叫「NailVesta 中台工作台」）。
2. **安全设置 → 重定向 URL**：填工作台的网址（比如 `https://nailvesta-workbench.streamlit.app/`）。
3. **权限管理 → 用户身份权限**，开通：
   - 查看、评论和导出多维表格（多维表格只读）
   - 导出云文档
   - 查看知识库（如果表放在知识库里）
   - 获取用户基本信息
4. **版本管理与发布**：创建版本并发布，可用范围选中台的同事。
5. 在 Streamlit → Manage app → Settings → Secrets 粘贴：
```toml
LARK_APP_ID = "cli_..."
LARK_APP_SECRET = "..."
LARK_REDIRECT_URI = "https://nailvesta-workbench.streamlit.app/"
LARK_DOMAIN = "larksuite"
```
6. 回到工作台，左边栏出现「用 Lark 登录」就成功了。再到本页把每张表的链接贴上，点「测试读取」。
""")
