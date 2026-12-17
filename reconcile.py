"""Read-only comparison against a fresh inventory export."""
from io import BytesIO
import pandas as pd
import streamlit as st
import archive

def compare(expected, actual, shop):
    keys=["SKU","Location"] if shop else ["SKU"]
    def groups(frame, col, target):
        result={}
        if not set(keys+[col]).issubset(frame):
            raise ValueError("缺少列，请核对导出格式："+"、".join(keys+[col]))
        for row in frame[keys+[col]].fillna("").astype(str).itertuples(index=False,name=None):
            k=tuple(x.strip().translate(dict.fromkeys(map(ord,"\u200b\u200c\u200d\ufeff"))) for x in row[:-1])
            v=row[-1].strip()
            if not all(k) or (target and not v):
                continue
            qty=pd.to_numeric(v,errors="coerce")
            if target and pd.isna(qty):
                raise ValueError("预期文件包含非数字库存，请核对原文件。")
            result.setdefault(k,[]).append("空白或异常" if pd.isna(qty) else str(qty))
        return result
    want=groups(expected,"On hand (new)" if shop else "Updated Quantity",True)
    got=groups(actual,"On hand (current)" if shop else "Quantity in Pick Up Warehouse",False)
    if not want or not got: raise ValueError("没有可核对的库存行。")
    issues=[]
    for k,values in want.items():
        found=got.get(k,[])
        reason=("后台缺少" if not found else "重复 SKU，需逐行复核" if max(len(values),len(found))>1
                else "数量不符" if float(values[0])!=pd.to_numeric(found[0],errors="coerce") else "")
        if reason:
            issues.append({**dict(zip(keys,k)),"预期":" / ".join(values),"后台":" / ".join(found),"原因":reason})
    return len(want),pd.DataFrame(issues)

def read_actual(raw,shop):
    if shop:
        return pd.read_csv(BytesIO(raw),dtype=str,keep_default_na=False)
    table=pd.read_excel(BytesIO(raw),header=None,dtype=str,keep_default_na=False)
    for i,row in table.head(35).iterrows():
        names=row.str.strip().tolist()
        if "Seller SKU" in names and "Quantity in Pick Up Warehouse" in names:
            data=table.iloc[i+1:].copy()
            data.columns=names
            return data.rename(columns={"Seller SKU":"SKU"})
    raise ValueError("请使用包含 Seller SKU 和 Pick Up Warehouse 数量列的 TikTok 模板。")

@st.fragment
def panel(entry,shop):
    st.markdown("**上传后核对**")
    st.caption("只比较本次目标 SKU。请在后台导入完成后重新导出库存，回查不会修改后台或交接状态。")
    fresh=st.file_uploader("Shopify All states CSV" if shop else "TikTok 批量编辑 XLSX",
                           type=["csv" if shop else "xlsx"],key="verify_"+entry["meta"]["run_id"])
    if st.button("对比后台库存",disabled=fresh is None):
        try:
            expected=pd.read_csv(BytesIO(archive.read(entry)["raw"]),dtype=str,keep_default_na=False)
            count,issues=compare(expected,read_actual(fresh.getvalue(),shop),shop)
        except Exception as exc:
            st.error("无法完成核对，请检查文件和列名。"+str(exc)[:160])
            return
        if issues.empty:
            st.success(f"{count} 组目标库存与导出值一致。")
        else:
            st.warning(f"{count} 组目标库存中有 {len(issues)} 组需检查。")
            st.dataframe(issues,hide_index=True,width="stretch")
            st.download_button("下载回查差异",issues.to_csv(index=False).encode("utf-8-sig"),
                               file_name="库存回查.csv",on_click="ignore")
