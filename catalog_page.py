from datetime import date
import io
import re
import pandas as pd
import streamlit as st
import archive
import bundle_rules as BR
import nv_core as C
import workflow as W
import sku_data
import bchain_catalog as BC

C.simple_header("商品资料库","商品与营销","管理图册版本、配件、组合与活动规则")
products,parts,bundles,campaigns=st.tabs(["款式与库位","B 链商品","组合商品","满额活动"])
with products:
    file=C.file_input("产品图册","今日产品图册","master_catalog",types=["csv","xlsx","xls"])
    if file:
        raw=file.getvalue()
        df=pd.read_excel(io.BytesIO(raw),dtype=str) if file.name.lower().endswith("xls") or raw[:2]==b"PK" else C._csv_df(raw)
    else:
        df=pd.DataFrame([{"SKU":k,"款式英文名称":v,"库位":"","新款":k in sku_data.NEW_SKUS} for k,v in sku_data.SKU_NAMES.items()])
        st.info("显示内置款名。上传完整图册后可以维护今日版本。")
    if df is not None and "SKU" in df:
        for col in ["图片链接","上架状态","上架时间","Collection","参与促销","尺码","库位","款式英文名称"]:
            if col not in df:df[col]=""
        q=st.text_input("搜索 SKU、款名或系列")
        visible=df[df.astype(str).apply(lambda x:x.str.contains(q,case=False,regex=False)).any(axis=1)]
        st.dataframe(visible,hide_index=True,column_config={"图片链接":st.column_config.ImageColumn("商品图")},width="stretch")
        if file:
            with st.expander("维护图册"):
                st.caption("保存为今日新版本，保留原件。已打开任务需重新选择版本。")
                revised=st.data_editor(df,num_rows="dynamic",width="stretch",key=file.file_id+"_edit")
                if st.button("保存新版图册",disabled=revised.equals(df)):
                    if revised[["SKU","款式英文名称"]].fillna("").apply(lambda s:s.astype(str).str.strip().eq("")).any().any():
                        st.error("请补齐 SKU 和款名。")
                    else:
                        C.put_file("产品图册","图册_"+C.now_la().strftime("%H%M%S")+".csv",revised.to_csv(index=False).encode("utf-8-sig"),source="商品资料库")
                        st.rerun()
with parts:
    st.dataframe([{"名称":v["name"],"英文":v["en"],"SKU":"、".join(v["skus"]),"件数":v["per_order"]} for v in BC.CATALOG],hide_index=True,width="stretch")
    st.page_link(st.session_state.nv_pages["库存概览"],label="查看耗材库存与可售天数")
with bundles:
    configs=BR.configured()
    active=st.selectbox("选择组合",["新增"]+[v["seller_sku"] for v in configs.values()])
    base=configs.get(BR._norm(active),{})
    if base.get("link")==BR.GIFTBOX_LINK:
        st.info("礼盒含专用耗材，按礼盒对照表处理。")
        st.dataframe(base["components"],hide_index=True)
    else:
        with st.form("bundle_"+active):
            seller=st.text_input("Seller SKU（含尺码）",base.get("seller_sku",""),disabled=bool(base)).strip()
            link=st.text_input("链接名称",base.get("link","")).strip()
            random=st.text_input("随机赠品（没有填无）",base.get("random_gift","无"))
            enabled=st.checkbox("启用",not base.get("disabled"))
            rows=base.get("components",[dict(sku="",name="",qty=1,type="款式" if n<4 else "固定赠品") for n in range(5)])
            data=st.data_editor(pd.DataFrame(rows),disabled=["type","qty"],hide_index=True,width="stretch")
            if st.form_submit_button("保存组合配置"):
                values=data.fillna("").to_dict("records")
                gift=[v for v in values if v["type"]=="固定赠品"]
                if not link or link==BR.GIFTBOX_LINK or not re.search(r"-[SML]$",seller) or (not base and BR._norm(seller) in configs):
                    st.error("检查链接名称、尺码或重复 SKU。")
                elif len(gift)!=1 or len({v["sku"] for v in values})!=5 or any(not v["name"] or not re.fullmatch("[A-Z]{3}[0-9]{3}-"+seller[-1],v["sku"]) for v in values):
                    st.error("请填写四款指甲和一款固定赠品，每一行均需名称及同尺码的不同 SKU。")
                else:
                    W.note("bundle:"+BR._norm(seller),seller_sku=seller,link=link,components=values,random_gift=random,fixed_gift=gift[0]["name"],disabled=not enabled)
                    st.rerun()
with campaigns:
    rule=W.latest("campaign",archive.events())
    config=rule["data"] if rule else {}
    with st.form("camp"):
        start=st.date_input("开始日期",date.fromisoformat(config.get("start",C.today())))
        end=st.date_input("结束日期",date.fromisoformat(config.get("end",C.today())))
        amount=st.number_input("实付门槛（含税，不含运费）",min_value=0.01,value=float(config.get("amount",54.99)))
        st.caption("满额送 1 支卸甲笔。B4 指定赠品与圣诞规则继续独立核对。")
        if config and date.fromisoformat(config["end"]) < C.now_la().date():
            st.caption(f":orange[上一次活动 {config['start']} ～ {config['end']} 已经结束。下次活动改好日期再保存。]")
        if st.form_submit_button("保存 B4 默认活动"):
            if start>end:st.error("结束日期不能早于开始日期。")
            else:
                W.note("campaign",start=start.isoformat(),end=end.isoformat(),amount=amount)
                st.success("下次打开 B4 时使用新活动。")
