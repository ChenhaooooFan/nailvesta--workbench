from datetime import timedelta
from dataclasses import replace
import pandas as pd
import streamlit as st
import archive
import nv_core as C
import workflow as W
import link_sort_rules as L

_rank=st.components.v2.component("nv_manual_rank",html='<div id="board"></div>',css="""
#board{max-height:350px;overflow:auto;font:14px system-ui;color:#242837}
.row{display:flex;gap:16px;align-items:center;background:white;border-bottom:1px solid #eee;padding:9px;cursor:grab}
.row:hover{background:#fceef3}.row.lock{background:#f1f2f5;cursor:default}
.row span{flex:1}button{border:1px solid #dee2e9;background:white;color:#763151;padding:5px 12px;border-radius:7px}
""",js="""
export default function({parentElement,data,setStateValue}){
 const box=parentElement.querySelector('#board');
 if(box.dataset.job===data.job)return;
 box.dataset.job=data.job;
 let order=data.order.slice(),locked=new Set(data.locked),drag=null;
 function draw(){
   const y=box.scrollTop;box.replaceChildren();
   order.forEach((id,i)=>{
     const row=document.createElement('div'),title=document.createElement('span'),lock=document.createElement('button');
     row.className=locked.has(id)?'row lock':'row';row.draggable=!locked.has(id);
     title.textContent=data.labels[id];lock.textContent=locked.has(id)?'解锁':'锁定';
     lock.onclick=()=>{locked.has(id)?locked.delete(id):locked.add(id);save()};
     row.append('⠿  '+(i+1),title,lock);
     row.ondragstart=e=>{drag=id;e.dataTransfer.setData('text/plain',String(id))};
     row.ondragend=()=>drag=null;
     row.ondragover=e=>e.preventDefault();
     row.ondrop=e=>{e.preventDefault();if(drag===null||locked.has(id)||locked.has(drag))return;
       const free=order.filter(v=>!locked.has(v)),target=free.indexOf(id);
       free.splice(free.indexOf(drag),1);free.splice(target,0,drag);
       order=order.map(v=>locked.has(v)?v:free.shift());drag=null;save()};
     box.append(row)
   });box.scrollTop=y;
 }
 function save(){draw();setStateValue('arrangement',{order,locked:[...locked]})}
 draw()
}
""")

def analysis(catalog,orders,today,raw):
    end=today-timedelta(days=1)
    week=L.sales(orders,today-timedelta(days=7),end)
    prior=L.sales(orders,today-timedelta(days=14),today-timedelta(days=8))
    month=L.sales(orders,today-timedelta(days=30),end)
    inv=C.latest("核算后库存") or C.latest("库存表")
    qty={}
    if inv:
        frame=C._csv_df(inv["raw"])
        if frame is not None and {"SKU编码","当前库存"}<=set(frame):
            qty=pd.to_numeric(frame["当前库存"],errors="coerce").groupby(frame["SKU编码"].str.replace(r"-[SML]$","",regex=True)).sum(min_count=1).to_dict()
    images=dict(zip(raw["SKU"],raw["图片链接"])) if "图片链接" in raw else {}
    rows=[{"图片":images.get(s.key,""),"SKU":s.key,"款名":s.name,"近7天":week.get(s.key,0),"近30天":month.get(s.key,0),
           "周增量":week.get(s.key,0)-prior.get(s.key,0),"库存":qty.get(s.key),"上架状态":s.status} for s in catalog.styles if s.nail]
    if rows:
        st.subheader("销售趋势与库存")
        if orders.first_day>today-timedelta(days=30):
            st.caption("文件未覆盖完整 30 天，按已有订单统计。")
        frame=pd.DataFrame(rows).sort_values("近7天",ascending=False)
        frame["库存提醒"]=frame["库存"].notna() & (pd.to_numeric(frame["库存"],errors="coerce")<frame["近7天"])
        st.dataframe(frame,width="stretch",hide_index=True,column_config={"图片":st.column_config.ImageColumn("商品")})
        st.bar_chart(frame.nlargest(10,"周增量").set_index("款名")["周增量"],color="#B83765",height=215)

@st.fragment
def adjust(res,key,sheets,job):
    df=res.table.reset_index(drop=True)
    if df.empty:return
    fields=[c for c in df if c=="SKU" or "英文" in c or "款名" in c]
    labels=df[fields or list(df.columns[:2])].astype(str).agg(" · ".join,axis=1).tolist()
    prev=W.latest("rank:"+key,archive.events())
    if prev:
        past=prev["data"]["labels"]
        changes=[{"款式":v,"上次":past.index(v)+1 if v in past else None,"本次":i+1,
                  "变化":str(past.index(v)-i) if v in past else "新增"} for i,v in enumerate(labels)]
        changes.extend({"款式":v,"上次":i+1,"本次":None,"变化":"移出"} for i,v in enumerate(past) if v not in labels)
        st.dataframe(changes,hide_index=True,width="stretch")
    initial={"order":list(range(len(df))),"locked":[]}
    widget="drag_"+key+job
    data=st.session_state.get(widget,{}) or {}
    arrangement=data.get("arrangement",initial)
    result=_rank(key=widget,data=dict(labels=labels,job=job,**arrangement),on_arrangement_change=lambda:None)
    order=(result.arrangement or initial)["order"]
    if sorted(order)!=initial["order"]:return
    if st.button("确认并保存这版排名",key="save_"+key):
        output=df.iloc[order].reset_index(drop=True)
        if "排名" in output:output["排名"]=range(1,len(output)+1)
        raw=L.to_xlsx(replace(res,table=output),sheets)
        W.note("rank:"+key,labels=[labels[i] for i in order])
        W.download(st,"下载确认版",raw,file_name=key+"_确认版.xlsx",key="final_"+key,on_click="ignore")
