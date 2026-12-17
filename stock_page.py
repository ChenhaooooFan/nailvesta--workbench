import io
import streamlit as st
import pandas as pd
import archive
import nv_core as C
import workflow as W
import bchain_catalog as BC
import bchain_rules as B
import bundle_rules as BR
from collections import Counter

C.simple_header("库存概览","库存管理","按版本查看可用库存、组合商品和每笔出入库")
date=st.date_input("核算记录日期",C.now_la().date(),max_value=C.now_la().date()).isoformat()
files=sorted(archive.entries(date),key=lambda e:e["at"],reverse=True)
def select(kinds,key):
    items=[f for f in files if f["kind"] in kinds]
    if items:
        i=st.selectbox(key,range(len(items)),format_func=lambda i:f"{items[i]['at']:%H:%M:%S}　{items[i]['name']} · {items[i]['who']}")
        return items[i]
def table(f):
    return pd.read_csv(io.BytesIO(archive.read(f)["raw"]),dtype=str,keep_default_na=False)
def stock(f):
    df=table(f)
    if not {"SKU编码","当前库存"}<=set(df):
        return pd.Series(dtype=float)
    sku=df["SKU编码"].str.strip().str.upper()
    return pd.to_numeric(df["当前库存"].str.replace(",",""),errors="coerce").set_axis(sku).loc[lambda s:~s.index.duplicated(keep=False)&(s.index!="")].dropna()

a,b=st.columns(2)
with a:base=select(["库存表","核算后库存"],"美甲库存版本")
with b:accessories=select(["B链库存表","B链核算后库存"],"B 链版本")
stocks=stock(base) if base else pd.Series(dtype=float)
if not base:
    st.info("没有美甲库存。请先上传库存表，或在文件中心恢复该日期。")
if len(stocks):
    C.kpis([(len(stocks),"有效 SKU"),(int(stocks.sum()),"净库存"),(int((stocks==0).sum()),"售罄","warn"),(int((stocks<0).sum()),"负库存","bad")])
tabs=st.tabs(["库存与变化","来源追溯","B 链与耗材","组合可售量"])
with tabs[0]:
    compare=select(["库存表","核算后库存"],"对比基准")
    if compare and base:
        df=pd.concat([stock(compare).rename("基准"),stocks.rename("当前")],axis=1)
        df["变化"]=df["当前"]-df["基准"]
        q=st.text_input("搜索 SKU").upper()
        mode=st.radio("显示",["全部","低库存","负库存","大幅变化","缺失"],horizontal=True)
        threshold=st.number_input("低库存阈值",0,100000,5)
        delta=st.number_input("变化提醒件数",1,100000,20)
        df=df[df.index.str.contains(q,regex=False)]
        mask={"全部":df.index.notna(),"低库存":df["当前"]<=threshold,"负库存":df["当前"]<0,
              "大幅变化":df["变化"].abs()>=delta,"缺失":df.isna().any(axis=1)}[mode]
        st.dataframe(df[mask].sort_values("当前").rename_axis("SKU"),width="stretch")
with tabs[1]:
    ledgers=[f for f in files if f["name"].startswith("出入库明细_")]
    if ledgers:
        f=ledgers[st.selectbox("核算批次",range(len(ledgers)),format_func=lambda i:ledgers[i]["name"]+" "+str(ledgers[i]["at"].time())[:8])]
        df=table(f)
        col="SKU" if "SKU" in df else "商品"
        if col in df and len(df):
            sku=st.selectbox("款号或商品",sorted(df[col].unique()))
            rows=df[df[col]==sku].copy()
            rows["数量"]=pd.to_numeric(rows["数量"],errors="coerce")
            st.bar_chart(rows.groupby("来源")["数量"].sum(),color="#B83765")
            st.dataframe(rows,hide_index=True,width="stretch")
    else:st.info("运行库存核算后可按 SKU 查看来源。")
mapping=stocks.to_dict()
with tabs[2]:
    if accessories:
        extra,details,bad=B.tk_stock_map(table(accessories))
        mapping.update(extra)
        st.dataframe(details,width="stretch")
        if len(bad):st.warning(str(bad))
    st.dataframe([{"商品":p["name"],"别名 SKU":" / ".join(p["skus"]),"每件耗用":p["per_order"]} for p in BC.CATALOG],hide_index=True,width="stretch")
    use=[f for f in files if f["name"].startswith("出入库明细_B")]
    if use:
        moves=table(use[0])
        if "商品" in moves:
            moves["日耗用"]=(-pd.to_numeric(moves["数量"],errors="coerce")).clip(lower=0)
            usage=moves.groupby("商品")["日耗用"].sum()
            rows=[]
            for p in BC.CATALOG:
                n=usage.get(p["name"],0)
                qty=next((mapping[k] for k in p["skus"] if k in mapping),None)
                if n: rows.append({"耗材":p["name"],"当日耗用":n,"按该日估算可售天数":round(qty*p["per_order"]/n,1) if qty is not None else None})
            if rows:st.dataframe(rows,hide_index=True)
with tabs[3]:
    counts=Counter(c["sku"] for item in BR.active().values() for c in item["components"])
    rows=[]
    for item in BR.active().values():
        n,parts,missing=BR.sellable_from_stock(item,mapping)
        rows.append({"组合":item["seller_sku"],"可售套数":n,"限制组件":"、".join(p[1] for p in parts if p[-1]==n),
                     "缺少库存":"、".join(missing),"共享组件":"、".join(c["sku"] for c in item["components"] if counts[c["sku"]]>1)})
    st.caption("每款独立估算，含共享组件的可售套数不能相加。")
    st.dataframe(rows,hide_index=True,width="stretch")
    sel=st.selectbox("查看组成",[r["组合"] for r in rows])
    info=BR.lookup(sel)
    st.dataframe([{**c,"当前库存":mapping.get(c["sku"]),"共用组合":counts[c["sku"]]} for c in info["components"]],hide_index=True)
