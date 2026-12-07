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
    level: str = "warn"          # 清单里的气泡：bad 一定要改 / warn 先确认 / idle 不急（只影响显示和排序）


@dataclass
class Report:
    tool_name: str
    checks: List[_Item] = field(default_factory=list)
    dones: List[_Item] = field(default_factory=list)
    infos: List[_Item] = field(default_factory=list)
    blocked: List[_Item] = field(default_factory=list)
    verdict: str = ""            # 结果卡上的那句结论；不写就用「算好了…」
    _head_done: bool = False
    _hooked: bool = False

    # ── 记录 ──────────────────────────────────────────────
    def check(self, title: str, message: str = "", detail: Optional[pd.DataFrame] = None,
              fix: str = "", count: Optional[int] = None, level: str = "warn"):
        """需要人工核对：程序没把握 / 没处理 / 结果可能有误的地方。
        level 只管清单里显示成哪种气泡：bad 一定要改 / warn 先确认（默认）/ idle 不急。"""
        if count is None and detail is not None:
            count = len(detail)
        self.checks.append(_Item(title, message, count, detail, fix, level))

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
    # 12-06 新外观：一张结果卡（结论）+ 一张清单（每行：气泡 + 标题 + 数量）。
    # 点清单里一行，右边出现「怎么处理」栏（问题 / 怎么处理 / 明细）。开合是纯 CSS，不会让页面重跑。
    def _verdict(self):
        if self.blocked:
            return "bad", "priority_high", "结果不能直接用", f"先处理下面标着「一定要改」的 {len(self.blocked)} 个问题"
        if self.verdict:
            return "ok", "check", self.verdict, ""
        if self.checks:
            return "ok", "check", "算好了", f"还有 {len(self.checks)} 件事要处理，见下面清单"
        return "ok", "check", "算好了，可以直接用", "这次没有需要处理的事"

    def _head_html(self):
        tone, icon, title, sub = self._verdict()
        now = datetime.now(_LA).strftime("%H:%M")
        used = st.session_state.get("_nv_used") or []
        files = (f" · 用了 {len(used)} 份文件<label class='nv-tl' for='nvp-f'>查看 / 更换</label>" if used else "")
        lines = [f"{html.escape(self.tool_name)} · {now} 算的{files}"]
        if sub:
            lines.insert(0, html.escape(sub))
        lines += [_md(f"{d.title} {d.message}".strip()) for d in self.dones]
        return (f"<div class='nv-res'><div class='nv-ri {tone}'><span class='nv-mi'>{icon}</span></div><div class='nv-rt'>"
                f"<b>{html.escape(title)}</b>" + "".join(f"<span class='nv-s'>{x}</span>" for x in lines) + "</div></div>")

    def _fire_hooks(self):
        if self._hooked:
            return
        self._hooked = True
        for _hook in RUN_HOOKS:          # 工作台用：记录谁、几点、跑了哪个程序、几项要核对
            try:
                _hook(self)
            except Exception:  # noqa: BLE001
                pass

    def card(self):
        """结果卡。页面把自己的下载 / 复制按钮放在 with rep.card(): 里面，就会和结论在同一张卡上。"""
        self._fire_hooks()
        n = st.session_state.get("_nvr_n", 0) + 1
        st.session_state["_nvr_n"] = n
        box = st.container(key=f"nvres_{n}")
        box.markdown(self._head_html(), unsafe_allow_html=True)
        self._head_done = True
        return box

    def render(self):
        self._fire_hooks()
        if not self._head_done:
            self.card()
        n = st.session_state.get("_nvr_n", 0)
        rows = ([("bad", "一定要改", it) for it in self.blocked]
                + [(_LEVELS.get(it.level, "warn"), _LEVEL_NAME[_LEVELS.get(it.level, "warn")], it) for it in self.checks]
                + [("idle", "不用管", it) for it in self.infos])
        rows.sort(key=lambda r: ("bad", "warn", "idle").index(r[0]))
        if not rows:
            return
        n_todo = len(self.blocked) + len(self.checks)
        out = [f"<div class='nv-h2'>要处理的事<span class='nv-s'>"
               + (f"{n_todo} 类" if n_todo else "没有要处理的")
               + (f"，另有 {len(self.infos)} 类不用管" if self.infos else "") + " · 点一行看怎么处理</span></div><div class='nv-lst'>"]
        for i, (lv, name, it) in enumerate(rows):
            rid = f"nvp-i{n}-{i}"
            cnt = f"{it.count} 条" if it.count else ""
            out.append(
                f"<input class='nv-r' type='radio' name='nvp' id='{rid}'>"
                f"<div class='nv-lr'><label class='nv-lh' for='{rid}'><span class='nv-bdg {lv}'>{name}</span>"
                f"<span class='t'>{_md(it.title)}</span><span class='nv-s'>{cnt}</span>"
                f"<span class='nv-mi go'>chevron_right</span></label><label class='x' for='nvp-0' title='收起'></label></div>"
                f"<div class='nv-pn'><div class='nv-ph'>{'怎么处理' if lv != 'idle' else '仅供参考'}<span class='sp'></span>"
                f"<label class='nv-x' for='nvp-0' title='收起'><span class='nv-mi'>close</span></label></div>"
                f"<div class='nv-dt'><span class='nv-bdg {lv}'>{name}</span><div class='h3'>{_md(it.title)}</div>"
                + (f"<span class='k'>问题{(' · ' + cnt) if cnt else ''}</span><div class='p'>{_md(it.message)}</div>" if it.message else "")
                + (f"<span class='k'>怎么处理</span><div class='p'>{_md(it.fix)}</div>" if it.fix else "")
                + _table_html(it.detail) + "</div></div>")
        out.append("</div>")
        st.markdown("".join(out), unsafe_allow_html=True)
        if self.n_check:
            ck = self.checklist_df()
            st.download_button("下载这份清单（发给负责人 / 存档）", ck.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"{self.tool_name}_核对清单_{datetime.now(_LA):%m%d_%H%M}.csv",
                               mime="text/csv", key=f"nvr_dl_{self.tool_name}_{n}", type="tertiary", on_click="ignore")


_LEVELS = {"bad": "bad", "warn": "warn", "idle": "idle"}
_LEVEL_NAME = {"bad": "一定要改", "warn": "先确认", "idle": "不急"}
_PANEL_ROWS = 200   # 右边栏里一张明细表最多显示这么多行，全部的在「下载这份清单」里


def _table_html(df) -> str:
    if df is None or not len(df):
        return ""
    more = f"（只显示前 {_PANEL_ROWS} 条，全部在下面「下载这份清单」里）" if len(df) > _PANEL_ROWS else ""
    t = df.head(_PANEL_ROWS).astype(str).to_html(index=False, border=0, escape=True, na_rep="")
    t = re.sub(r"\s*\n\s*", " ", t).replace("$", "&#36;")
    return f"<span class='k'>明细 · {len(df)} 条{more}</span><div class='nv-tbw'>{t}</div>"


def _md(text: str) -> str:
    """转义 HTML，并把 **粗体** 变成 <b>；自带颜色的卡片里用，深色/浅色模式都看得清。"""
    t = re.sub(r"\s*\n\s*", " ", html.escape(str(text))).replace("$", "&#36;")
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)


_CSS = ""   # 样式都在 nv_core.CSS 里（12-06 起）
