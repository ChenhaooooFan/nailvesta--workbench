"""Explicit runs, immutable input snapshots and task decisions."""
import hashlib
import uuid
import json
import streamlit as st
from nv_core import stop_page
import nv_core as C
import nv_store
import archive

LABELS = {"① 库存扣减中心":"库存核算", "② TK 后台库存上传":"TikTok 库存同步",
          "③ 独立站库存上传":"Shopify 库存同步", "独立站拣货单":"Shopify 拣货",
          "TK 拣货单":"TikTok 拣货", "新款拣货程序更新":"新款管理", "今日工作台":"今日概览"}
SYNC = ["② TK 后台库存上传","③ 独立站库存上传"]
END = ("已完成","今日无需处理")
RESULT = "运行结果"

def name(t):
    return LABELS.get(t,t)

def uid():
    return uuid.uuid4().hex

def signature(title):
    kinds = {k for group in C.PAGE_META.get(title,{}).get("needs",[]) for k in group.split("|")}
    if title in ("达人换货标注","B4 赠品标注"):
        kinds.add("产品图册")
    if title=="达人换货标注":
        kinds.add("库存表")
    if title=="B 链库存扣减":
        kinds.add("满额送笔记录")
    if title=="B4 赠品标注":
        kinds.add("TikTok 订单表")
    inputs={k:[e["md5"] for e in C.files_today(k)] for k in sorted(kinds)}
    if title=="Bundle 库存扣减":
        inputs["核算后库存"]=[e["md5"] for e in C.files_today("核算后库存") if not e["meta"].get("bundle")]
    if title in C.STEP_ORDER[5:] or title in ("B4 赠品标注","Bundle 库存扣减","TK 拣货单"):
        inputs["规则"]=[e["id"] for e in archive.events() if e["event"].startswith("bundle:") or (title=="B4 赠品标注" and e["event"]=="campaign")]
    return inputs

def start(label,params):
    page=st.session_state.get("nv_page_title","")
    st.session_state["_job"] = dict(id=uid(),page=page,action=label,inputs=signature(page),
        selected=st.session_state.get("_selected",{}).copy(),params=json.loads(json.dumps(params,default=str)))
    st.session_state["_outputs"] = set()

def save_result(file_name,data):
    job=st.session_state.get("_job")
    if not job or not st.session_state.get("nv_pages"):
        return
    raw=data.getvalue() if hasattr(data,"getvalue") else data
    raw=raw.encode() if isinstance(raw,str) else bytes(raw)
    key=hashlib.md5(raw).hexdigest()
    saved=st.session_state["_outputs"]
    key=(key,str(file_name))
    if key in saved:
        return
    t=C.now_la()
    e=dict(kind=RESULT,day=C.today(),at=t,name=str(file_name),source=job["action"],who=C.current_user() or "未署名",
           meta={"run_id":job["id"],"slot":str(file_name)},md5=key[0],raw=raw)
    nv_store.save_file(e)
    saved.add(key)

def download(box,label,data,file_name=None,*args,**kw):
    if file_name:
        save_result(file_name,data)
    return box.download_button(label,data,file_name,*args,**kw)

def note(key,**data):
    t=C.now_la()
    e=dict(id=uid(),day=C.today(),ts=t.isoformat(),who=C.current_user() or "未署名",
           tool="工作流",status="ok",event=key,data=data,titles=[],n_check=0)
    archive.event(e)
    nv_store.save_run(e)

def notes(day=None):
    return archive.events(day or C.today())

def latest(key,events):
    return next((e for e in reversed(events) if e["event"]==key),None)

def remaining(run,events):
    return [(i,t) for i,t in enumerate(run["titles"])
            if not (latest(issue_id(run,i),events) or {}).get("data",{}).get("closed")]

def issue_id(run,i):
    return "issue:"+run.get("id",run["tool"]+run["ts"])+":"+str(i)

def state(title,events=None):
    events=notes() if events is None else events
    run=C.step_state(title)
    mark=latest("task:"+title,events)
    d=mark["data"] if mark else {}
    if d.get("status")=="今日无需处理" and (not run or mark["ts"]>run["ts"]) and d.get("inputs")==signature(title):
        return d["status"]
    if not run:
        return "等待文件" if any(not e for _,e,_ in C.needs_status(title)) else "已就绪"
    if run.get("inputs") is not None and run["inputs"]!=signature(title):
        return "需要重算"
    if run["status"]=="bad":
        return "无法完成"
    if run["status"]=="warn" and remaining(run,events):
        return "待核对"
    if d.get("run")==run.get("id",run["ts"]):
        if d.get("status") != "重新打开":
            return d.get("status","待确认")
    return "已生成" if title in SYNC else "待确认"

def inventory_gate(shared,chosen,day,prefix):
    import inv_rules
    missing=[k for k in inv_rules.SPECIAL_SOURCES if k not in shared]
    missing += [k for k in ("TikTok List","独立站 Slip") if not any(f["kind"]==k for f in chosen)]
    if missing:
        st.warning("缺少 "+ "、".join(missing)+"。请补齐文件，或逐项确认当天确实没有这些业务。")
        excluded=st.multiselect("确认本次无业务的来源",missing,key=f"{prefix}_{day}_omit")
        if set(excluded)!=set(missing):
            stop_page()
    if "B4G1" in shared and not st.checkbox("已核实 B4 为打包后的版本",key=prefix+str(shared["B4G1"]["at"])):
        stop_page()
    return dict(核算日=day,无业务=missing,参与文件=[x["name"] for x in chosen])

def review(title):
    if title not in C.PAGE_META:
        return
    events=notes()
    status=state(title,events)
    run=C.step_state(title)
    with st.expander("任务交接　·　"+status,expanded=False):
        if run:
            st.caption(f"最近运行　{run['ts'][11:16]}　{run['who']}　·　{run.get('action',run['tool'])}")
            result_files(run)
            if status=="需要重算":
                st.warning("输入版本已变，历史文件仅供追溯。")
            if status in ("待核对","无法完成"):
                st.page_link(st.session_state.nv_pages["异常中心"],label="检查异常")
        options=["重新打开"]
        if status not in ("无法完成","需要重算","待核对") and run:
            if title in SYNC:
                path=["已生成","已下载","已上传后台","已完成"]
                if status in path[:-1]:
                    options.insert(0,path[path.index(status)+1])
            else:
                options.insert(0,"已完成")
        if not run or status=="今日无需处理":
            options.insert(0,"今日无需处理")
        if title in SYNC:
            st.caption("按后台实际操作手动登记，确认已在后台核对后才选已完成。")
        elif title in C.STEP_ORDER[5:7]:
            st.caption("请先核对明细并确认已回填 Lark 库存。")
        with st.form("task_"+title):
            choice=st.selectbox("登记状态",options)
            reason=st.text_input("交接备注（跳过时必填）")
            if st.form_submit_button("保存交接"):
                if choice=="今日无需处理" and not reason.strip():
                    st.error("请说明今天为什么无需处理。")
                else:
                    note("task:"+title,status=choice,reason=reason,inputs=signature(title),
                         run=run.get("id",run["ts"]) if run else "")
                    st.rerun()

def result_files(run):
    import nv_lark
    if nv_lark.configured() and not C.lark_token():
        st.caption("登录 Lark 后可下载历史结果。")
        return
    if not run.get("id"):
        return
    for f in archive.entries(run["day"]):
        if f["meta"].get("run_id")==run["id"] and f["kind"]==RESULT:
            try:
                raw=archive.read(f)["raw"]
            except ValueError:
                st.warning(f["name"]+" · 原件校验失败，请到文件中心恢复")
                continue
            st.download_button(f["name"],raw,file_name=f["name"],key="history_"+archive.identity(f),on_click="ignore")
            if f["name"]=="TikTok_预期库存.csv" or (f["name"].startswith("shopify_inventory_import_") and "On hand (new)" in run.get("params",{}).get("写入",[])):
                import reconcile
                reconcile.panel(f,f["name"].startswith("shopify"))


# 12-17：② ③ 和 Bundle 页用的是 ① / B 链页「算好的」库存。① 算完之后文件又变了、或者后来那次没算成，
# 这几页以前照样默默用旧的那份。现在先拦一下：红条说明，勾上「仍用这份」才往下走。只提醒，不改计算。
_UPSTREAM = {"核算后库存": "① 库存扣减中心", "B链核算后库存": "B 链库存扣减"}


def stale_reason(entry):
    """这份「算好的库存」是不是已经过时了：过时返回一句原因，没问题返回空字符串。"""
    title = _UPSTREAM.get((entry or {}).get("kind"))
    if not title:
        return ""
    run = C.step_state(title)
    if not run:
        return ""
    page = name(title)
    if run.get("inputs") is not None and run["inputs"] != signature(title):
        return (f"「{page}」算完之后（{run['ts'][11:16]}），今天的文件又有变化（加了、换了或删了文件），"
                f"这份 {entry['at']:%H:%M} 的结果没包含后来的变化。")
    if run["status"] == "bad" and entry["at"].isoformat(timespec="seconds") < run["ts"]:
        return (f"「{page}」最近一次（{run['ts'][11:16]} {run.get('who', '')}）没算成，"
                f"这里用的还是更早 {entry['at']:%H:%M} 的结果。")
    return ""


def stale_guard(entry, key):
    """在页面上画红条 + 确认框；没勾就停在这里（不出运行按钮）。"""
    why = stale_reason(entry)
    if not why:
        return
    title = _UPSTREAM[entry["kind"]]
    st.error(f"**这份库存可能已经过时**　{why}　建议先回「{name(title)}」重新算一遍，再回来。", icon=":material/error:")
    if title in st.session_state.get("nv_pages", {}):
        st.page_link(st.session_state.nv_pages[title], label=f"去「{name(title)}」重新算", icon=":material/arrow_forward:")
    if not st.checkbox("我确认仍用这份（比如后来换的文件不影响库存）", key=f"{key}_stale_{entry['md5'][:8]}"):
        stop_page()
