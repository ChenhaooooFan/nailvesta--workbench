import io
import re
import zipfile
import pandas as pd
import streamlit as st
from nv_core import stop_page
import workflow as W
import nv_core as C


def batch_upload(kind):
    with st.expander("追加批次 · 支持多份 PDF"):
        more=st.file_uploader("批量添加 "+kind,type=["pdf"],accept_multiple_files=True,key="batch_"+kind)
        for f in more or []:
            if C.identify_file(f.name,f.getvalue())==kind:
                C.put_file(kind,f.name,f.getvalue())
            else:
                st.warning(f"{f.name} 未识别为 {kind}，已排除。")


def batches(kind,primary):
    if not primary:return []
    others=[f for f in C.files_today(kind) if f["md5"]!=primary.file_id]
    if not others:return [primary]
    picked=st.multiselect("合并其他批次",range(len(others)),format_func=lambda i:C.describe(others[i]))
    return [primary]+[C.HubFile(others[i]) for i in picked]


def pack(files,label):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
        for i,(filename,raw) in enumerate(files):
            z.writestr(f"{i+1:02d}_"+filename.replace("/","_").replace(chr(92),"_"),raw)
    W.download(st,"打包下载全部批次",buf.getvalue(),file_name=label+".zip",on_click="ignore")


@st.fragment
def picking(df,job):
    st.subheader("仓库拣货")
    q=st.text_input("筛选库位、款名或商品类型",key="pick_q_"+job)
    frame=df.copy().reset_index(drop=True)
    frame.insert(0,"已拣",False)
    data=st.data_editor(frame,key="pick_"+job,hide_index=True,width="stretch",disabled=list(df.columns))
    st.progress(int(data["已拣"].sum())/max(len(data),1),text=f"已拣 {int(data['已拣'].sum())} / {len(data)} 行")
    if q:
        st.dataframe(data[data.astype(str).apply(lambda s:s.str.contains(q,case=False,regex=False)).any(axis=1)],hide_index=True,width="stretch")
    st.download_button("导出勾选进度",data.to_csv(index=False).encode("utf-8-sig"),file_name="拣货进度.csv",on_click="ignore")
    html='<meta charset="utf-8"><style>body{font:15px sans-serif}table{border-collapse:collapse;width:100%}td,th{padding:6px;border:1px solid #777}tr{break-inside:avoid}</style>'
    st.download_button("下载打印版",html+data.replace({True:"☑",False:"☐"}).to_html(index=False,escape=True),file_name="拣货打印.html",mime="text/html",on_click="ignore")


@st.fragment
def compare_slips(df,original,marked,prefix):
    if df.empty:return
    st.subheader("订单核对与前后对照")
    q=st.text_input("查找订单、达人、Tracking 或商品",key=prefix+"_q")
    rows=df[df.astype(str).apply(lambda s:s.str.contains(q,case=False,regex=False)).any(axis=1)] if q else df
    if st.checkbox("只看待核对",key=prefix+"_warn"):
        rows=rows[rows["状态"].str.startswith("⚠")]
    rows=rows.reset_index(drop=True)
    event=st.dataframe(rows,width="stretch",hide_index=True,key=prefix+"_grid",selection_mode="single-row",on_select="rerun")
    if event.selection.rows:
        row=rows.iloc[event.selection.rows[0]]
        pages=[int(n) for n in re.findall(r"\d+",str(row.get("slip页码",""))) if int(n)>0]
        if not pages:
            st.info("没有匹配到对应页。")
            return
        page=st.selectbox("查看页码",pages,key=prefix+"_page")
        for box,title,raw in zip(st.columns(2),["原单","标注后"],[original,marked]):
            box.caption(title)
            box.image(C.pdf_page_png(raw,page-1),width="stretch")
    if len(rows):
        st.download_button("导出当前筛选清单",rows.to_csv(index=False).encode("utf-8-sig"),file_name=prefix+"_核对.csv",on_click="ignore")


@st.fragment
def changes(frame):
    import bundle_rules as BR
    import bchain_catalog as BC
    kind=st.radio("查看变化",["全部","增加","减少","将售罄","大幅下降","Bundle","B 链"],horizontal=True)
    n=st.number_input("下降件数阈值",1,100000,20)
    diff=frame["变化"]
    sku=frame["Seller SKU"].astype(str)
    mask={"全部":diff.notna(),"增加":diff>0,"减少":diff<0,"大幅下降":diff<=-n,
          "将售罄":(diff<0)&(pd.to_numeric(frame["改成"],errors="coerce")==0),
          "Bundle":sku.map(lambda v:BR.lookup(v) is not None),"B 链":sku.isin(BC.ALL_SKUS)}[kind]
    st.dataframe(frame[mask],hide_index=True,width="stretch")


def check_source(files):
    for f in files:
        if not f: continue
        k=f.entry["kind"]
        title={"核算后库存":C.STEP_ORDER[5],"B链核算后库存":C.STEP_ORDER[6]}.get(k)
        if title:
            status=W.state(title)
            if status in ("需要重算","无法完成"):
                st.error(f"{W.name(title)} · {status}。请先更新核算结果。")
                stop_page()
            if status!="已完成":
                st.warning(f"{W.name(title)} 未确认完成，生成的模板请先核对。")
        else:
            st.warning(f"使用的是{f.name}，请先确认是否已包含本次加减。")


def ledger(kind,day,moves):
    if len(moves):
        W.save_result(f"出入库明细_{kind}_{day}.csv",moves.to_csv(index=False).encode("utf-8-sig"))


def _n(v):
    """还没登记的格子显示「—」，不显示英文 None。"""
    return "—" if v is None else str(v)


def activity():
    events=W.notes()
    st.subheader("活动巡检记录")
    names=["Main Flash Sale","Top Trend","POSTLIVE","50%"]
    names+=sorted({e["data"]["activity"] for e in events if e["event"].startswith("promo:")}-set(names))
    rows=[]
    for name in names:
        last=W.latest("promo:"+name,events)
        d=last["data"] if last else {}
        rows.append({"活动":name,"应查":_n(d.get("total")),"已查":_n(d.get("checked")),"异常":_n(d.get("errors")),
                     "状态":d.get("status","未开始"),"负责人":last["who"] if last else "","时间":last["ts"][11:16] if last else ""})
    st.dataframe(rows,hide_index=True,width="stretch")
    with st.form("promo_log"):
        name=st.selectbox("活动",names,accept_new_options=True)
        a,b,c=st.columns(3)
        total=a.number_input("应查",0,step=1)
        checked=b.number_input("已查",0,step=1)
        errors=c.number_input("异常",0,step=1)
        detail=st.text_area("粘贴书签复制的问题清单或复查备注")
        if st.form_submit_button("登记巡检结果"):
            if not total or checked>total or errors>checked:
                st.error("请核实应查、已查和异常行数。")
            else:
                status="未查全" if total!=checked else "待修改" if errors else "已完成"
                W.note("promo:"+name,activity=name,total=total,checked=checked,errors=errors,detail=detail,status=status)
                st.rerun()
    with st.expander("每日巡检与复查历史"):
        day=st.date_input("查看日期",C.now_la().date())
        for e in reversed(W.notes(day.isoformat())):
            if e["event"].startswith("promo:"):
                st.write(e["ts"][11:16],e["who"],e["data"]["activity"],e["data"]["status"])
                st.text(e["data"]["detail"])



def exchange_stock(table,matched,stock):
    """Only compare the matched replacement items against pre-packing stock."""
    import inv_rules as inv
    if stock is None or not {"SKU编码","当前库存"}.issubset(stock):
        raise ValueError("需要含 SKU编码 和 当前库存 的库存表")
    catalog=inv.Inventory(stock,"当前库存")
    rows=[]
    for item in table[table["row_no"].isin(matched)].to_dict("records"):
        size=inv.norm_size(item["size"])
        for style in item["ship"]:
            if inv.is_bchain_item(catalog,style):
                continue
            sku,_=catalog.resolve(style,size)
            rows.append((sku,style,size))
    if not rows:
        return pd.DataFrame()
    frame=pd.DataFrame(rows,columns=["SKU","款式","尺码"])
    frame["本批需求"]=frame.groupby("SKU")["SKU"].transform("size")
    amounts=catalog.df.drop_duplicates("SKU编码",keep=False).set_index("SKU编码")["当前库存"]
    frame["账面库存"]=pd.to_numeric(frame.SKU.map(amounts).astype(str).str.replace(",",""),errors="coerce")
    bad=frame.SKU.eq("")|frame["账面库存"].isna()|(frame["本批需求"]>frame["账面库存"])
    return frame[bad].drop_duplicates()
