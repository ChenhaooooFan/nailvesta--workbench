"""
NailVesta 中台 · 通用「大汇报栏」
==================================
所有中台程序跑完后，都用这一个模块在页面最上方画汇报栏，格式统一：

    ⚠️ 需要人工核对 N 项   ← 每项写清：哪里不对 / 影响什么 / 怎么处理 + 明细表
    ✅ 程序已处理           ← 程序自动完成的部分（数字一目了然）
    ℹ️ 不用管（折叠）        ← 属正常情况、仅供有疑问时查看

用法：
    from nv_report import Report
    rep = Report("独立站拣货单")
    rep.check("slip 上没写 SKU", "按款式名匹配了 2 件，请对一下款式和尺码",
              detail=df, fix="去 Shopify 给这个款补上 SKU")
    rep.done("识别商品", "21 件 / 14 单")
    rep.info("partial 单", "……", detail=df2)
    rep.render()          # 画在当前位置（一般放在结果区最上面）

这个文件在每个程序的仓库里都放同一份；以后合并成「中台工作台」时直接共用。
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

import pandas as pd
import streamlit as st


from zoneinfo import ZoneInfo

RUN_HOOKS = []   # 工作台注册的回调：render 时调用 hook(report)
_LA = ZoneInfo("America/Los_Angeles")
_INLINE_ROWS = 5  # 核对明细不超过这么多行就直接显示，多了折叠


@dataclass
class _Item:
    title: str
    message: str = ""
    count: Optional[int] = None
    detail: Optional[pd.DataFrame] = None
    fix: str = ""


@dataclass
class Report:
    tool_name: str
    checks: List[_Item] = field(default_factory=list)
    dones: List[_Item] = field(default_factory=list)
    infos: List[_Item] = field(default_factory=list)
    blocked: List[_Item] = field(default_factory=list)

    # ── 记录 ──────────────────────────────────────────────
    def check(self, title: str, message: str = "", detail: Optional[pd.DataFrame] = None,
              fix: str = "", count: Optional[int] = None):
        """需要人工核对：程序没把握 / 没处理 / 结果可能有误的地方。"""
        if count is None and detail is not None:
            count = len(detail)
        self.checks.append(_Item(title, message, count, detail, fix))

    def stop(self, title: str, message: str = "", fix: str = "", detail: Optional[pd.DataFrame] = None):
        """致命问题：结果不能用（例如对账不平、文件不对）。显示成红色，排在最前。"""
        self.blocked.append(_Item(title, message, None if detail is None else len(detail), detail, fix))

    def done(self, title: str, message: str = "", detail: Optional[pd.DataFrame] = None):
        """程序已自动处理好的部分。"""
        self.dones.append(_Item(title, message, None if detail is None else len(detail), detail))

    def info(self, title: str, message: str = "", detail: Optional[pd.DataFrame] = None):
        """正常情况、仅供参考，默认折叠。"""
        self.infos.append(_Item(title, message, None if detail is None else len(detail), detail))

    @property
    def n_check(self) -> int:
        return len(self.checks) + len(self.blocked)

    # ── 导出：所有需要核对的明细合成一张表 ─────────────────────
    def checklist_df(self) -> pd.DataFrame:
        rows = []
        for level, items in (("🔴 结果不能直接用", self.blocked), ("⚠️ 需要人工核对", self.checks)):
            for it in items:
                if it.detail is not None and len(it.detail):
                    for _, r in it.detail.iterrows():
                        rows.append({"级别": level, "问题": it.title, "怎么处理": it.fix,
                                     "明细": "；".join(f"{k}={v}" for k, v in r.items()
                                                      if pd.notna(v) and str(v) != "")})
                else:
                    rows.append({"级别": level, "问题": it.title, "怎么处理": it.fix, "明细": it.message})
        return pd.DataFrame(rows, columns=["级别", "问题", "怎么处理", "明细"])

    # ── 画 ────────────────────────────────────────────────
    def render(self):
        for _hook in RUN_HOOKS:          # 工作台用：记录谁、几点、跑了哪个程序、几项要核对
            try:
                _hook(self)
            except Exception:  # noqa: BLE001
                pass
        st.markdown(_CSS, unsafe_allow_html=True)
        # 服务器是 UTC，统一显示洛杉矶时间（和页头、运行记录一致）
        now = datetime.now(_LA).strftime("%m-%d %H:%M")

        if self.blocked:
            head_cls, head = "nvr-red", f"🔴 结果不能直接用 · 先处理下面 {len(self.blocked)} 个问题"
        elif self.checks:
            head_cls, head = "nvr-orange", f"⚠️ 需要人工核对：{len(self.checks)} 项"
        else:
            head_cls, head = "nvr-green", "✅ 本次没有需要人工核对的，可以直接用"
        done_html = "".join(f'<div class="nvr-done">✅ {_md(f"{d.title} {d.message}".strip())}</div>'
                            for d in self.dones)
        st.markdown(
            f'<div class="nvr-banner {head_cls}"><div class="nvr-h">{html.escape(head)}</div>'
            f'<div class="nvr-sub">{html.escape(self.tool_name)} · 运行于 {now}（洛杉矶）</div>'
            + done_html + "</div>",
            unsafe_allow_html=True)

        for i, it in enumerate(self.blocked + self.checks, 1):
            red = it in self.blocked
            cnt = f"（{it.count} 条）" if it.count else ""
            body = f'<div class="nvr-it">{"🔴" if red else "⚠️"} {i}. {_md(it.title)}{cnt}</div>'
            if it.message:
                body += f'<div class="nvr-msg">{_md(it.message)}</div>'
            if it.fix:
                body += f'<div class="nvr-fix">👉 <b>怎么处理：</b>{_md(it.fix)}</div>'
            st.markdown(f'<div class="nvr-item {"nvr-red" if red else "nvr-orange"}">{body}</div>',
                        unsafe_allow_html=True)
            if it.detail is not None and len(it.detail):
                # 明细多的折叠起来，免得一张表把后面的问题挤到很下面
                if len(it.detail) <= _INLINE_ROWS:
                    st.dataframe(it.detail, hide_index=True, width="stretch")
                else:
                    with st.expander(f"查看全部 {len(it.detail)} 条明细"):
                        st.dataframe(it.detail, hide_index=True, width="stretch")

        if self.n_check:
            ck = self.checklist_df()
            st.download_button("⬇️ 下载核对清单（发给负责人/存档）",
                               ck.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"{self.tool_name}_核对清单_{datetime.now():%m%d_%H%M}.csv",
                               mime="text/csv", key=f"nvr_dl_{self.tool_name}")

        if self.infos:
            with st.expander(f"ℹ️ 不用管 / 仅供参考（{len(self.infos)} 项）"):
                for it in self.infos:
                    st.markdown(f'<div class="nvr-item nvr-grey"><b>{_md(it.title)}</b>　{_md(it.message)}</div>',
                                unsafe_allow_html=True)
                    if it.detail is not None and len(it.detail):
                        st.dataframe(it.detail, hide_index=True, width="stretch")
        st.divider()


def _md(text: str) -> str:
    """转义 HTML，并把 **粗体** 变成 <b>；自带颜色的卡片里用，深色/浅色模式都看得清。"""
    t = html.escape(str(text))
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)


_CSS = """
<style>
.nvr-banner{border-radius:8px;padding:14px 18px;margin:4px 0 12px 0;border:1px solid;border-left-width:5px;background:#fff}
.nvr-h{font-size:1.15rem;font-weight:700;line-height:1.35}
.nvr-sub{font-size:.8rem;color:#6B7280;margin-top:2px}
.nvr-done{font-size:.88rem;color:#1B2230;margin-top:6px;line-height:1.5}
.nvr-green{border-color:#BFE6D3;border-left-color:#12B76A;color:#0E5E3F;background:#F6FCF9}
.nvr-orange{border-color:#F5C98B;border-left-color:#F79009;color:#7A4500;background:#FFFBF4}
.nvr-red{border-color:#F3B2AC;border-left-color:#F04438;color:#8A1C14;background:#FFF7F6}
.nvr-grey{border-color:#E1E4EA;border-left-color:#98A2B3;color:#33333d;background:#fff}
.nvr-item{border-radius:6px;padding:10px 14px;margin:10px 0 6px 0;border:1px solid;line-height:1.55;background:#fff !important}
.nvr-it{font-weight:650;font-size:.93rem}
.nvr-msg{margin-top:3px;font-size:.86rem;color:#4B5262}
.nvr-fix{margin-top:3px;font-size:.86rem}
</style>
"""
