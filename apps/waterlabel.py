"""
NailVesta 发货系统（两阶段工作流）
========================================================
阶段 1（生成水单）:
    Lark CSV → 选日期 → 生成水单 → 发给打 Label 的人
    分 3 类输出:
      - 深度达人水单 (NailVesta 发出, 寄给达人)
      - 客户水单     (NailVesta 发出, 寄给客户)
      - Return Label 包裹 (顾客寄回, 顾客=发件人, NailVesta=收件人)

    重要逻辑：
      如果 Return Label 包裹列打勾，这一行仍然需要生成一张「正常发货水单」；
      同时额外生成一张「Return Label 水单」。也就是同一行会产出 2 张 label 需求。

阶段 2（拣货单 & 发货单生成器，原独立程序全功能移植）:
    上传 客人水单 CSV / 深度达人单 CSV（可只传其一）
    → 拣货单 CSV（库位 × 款式 × S/M/L 汇总）
    → 发货单 PDF（按 Tracking No. 一单一页：黄底单号 / 粉底收件人 /
      地址 / 款式库位尺码数量表格 / 红字备注；同上/空白自动继承上一行）

========================================================
【12-02 中台统一优化】
    · 两步各加「大汇报栏」：需要人工核对的逐条列出 + 下载核对清单
    · 第一步：当天缺 Order ID / Shipping Info / 地址 而没进水单的记录，以前直接被排除、不出 label 也不提示 → 列为核对项
    · 第二步：没有尺码的配件（Storage Box / Organizer Binder / Toolkits 等）以前会印在发货单上（尺码显示 nan），
      但拣货单里漏掉 → 拣货单加「无尺码」列，发货单尺码留空
    · 第二步：上传的 CSV 跨了好几天 / 传错框（读出 0 件）/ 没有 Tracking 的包裹 / 库位写法认不出 → 核对项
========================================================
【12-04】水单导出
    · 寄件人换成新地址：下单渠道 / 寄件人地址1 / 寄件人邮编 三格固定（见 FIXED_SENDER_FIELDS），地址2 留空
    · 深达水单不再出 USPS 官网格式，统一用 BeeShip「[订单]-导入模板」（和客人水单同一个模板）
    · 深达单的「客户单号*」由程序生成（规则见 kol_numbers.py）：18 位、6 开头、同一天同一段前缀、尾号 01 起、从大到小排
    · 导出前自检：把生成好的文件重新读一遍再查，查不过的文件不给下载
    · 第二步：没有库位的商品里，认得出是 B 链配件的（精华笔、小米胶、工具包…）单独标成「B 链配件·无库位」
========================================================
【2026-06 修复】Order ID 乱码问题
    根因：pd.read_csv 默认把 18 位 Order ID 推断为 float64，
          超过浮点 ~15-16 位有效精度，末几位被截断，
          导致同一订单在不同表里 Order ID 不一致。
    修复：load_lark_data 中强制 Order ID / 电话 / Tracking 列为 str，
          并统一清洗空值与 Handle 尾随空格。
"""
import workflow as W
import operations as O


# 计算部分在 waterlabel_rules.py（12-07 拆分，内容原样搬过去）。这里只放页面。
import waterlabel_type as WT
from waterlabel_rules import (  # noqa: F401
    BC,
    BCHAIN_LOCATION_LABEL,
    C,
    CJK,
    FIXED_RETURN_FIELDS,
    FIXED_SENDER_FIELDS,
    HL_FILL_RGB,
    KN,
    KOL_LEDGER,
    NO_LOCATION_LABEL,
    NO_LOC_LABELS,
    Optional,
    OrderedDict,
    PACKAGE_DEFAULTS,
    PageBreak,
    Paragraph,
    ParagraphStyle,
    REPORTLAB_OK,
    RETURN_LABEL_COL,
    Report,
    SENDER_INFO,
    SHUIDAN_HEADERS,
    SHUIDAN_HL_COLS,
    SIZE_COL,
    SimpleDocTemplate,
    Spacer,
    TEXT_COLUMNS,
    TTFont,
    Table,
    TableStyle,
    UnicodeCIDFont,
    XLSX_MIME,
    _ADDR_SHOW_COLS,
    _ID_LIKE_COLS,
    _STATE_ABBR,
    _STATE_FULL_TO_ABBR,
    _US_STATES_FULL,
    _clean_phone,
    _clean_str,
    _clean_street,
    _combine_address,
    _default_days,
    _dup_row_label,
    _format_original_address,
    _get_kol_name,
    _is_blank_value,
    _is_phone_line,
    _is_zip,
    _normalize_state,
    _order_no,
    _recipient_key,
    _recipient_merge_key,
    _register_cjk_font,
    _split_address_components,
    _state_from_segment,
    _strip_leading_name,
    _valid_us_state,
    _valid_us_zip,
    _warn_no_tracking,
    _write_shuidan_workbook,
    address_issues_to_report,
    address_report_csv,
    build_address_issue_report,
    build_return_label_xlsx,
    build_shuidan_xlsx,
    check_shuidan_file,
    colors,
    count_corrupted_order_ids,
    datetime,
    dedup_rows_for_report,
    distinct_recipients,
    drop_duplicate_export_rows,
    excluded_rows_report,
    export_selfcheck,
    extract_date_prefix,
    extract_location,
    filter_orders_for_date,
    get_recipient_info,
    group_rows_by_package,
    inch,
    io,
    is_blank,
    is_kol_order,
    is_return_label,
    kol_customer_numbers,
    kol_mapping_df,
    kol_numbers_to_report,
    letter,
    load_lark_data,
    check_type_field,
    make_pick_list,
    make_shipping_pdf,
    merge_notice_to_report,
    merge_orders_by_recipient,
    missing_styles,
    no_location_label,
    nv_lark,
    os,
    package_findings,
    parse_customer_rows,
    parse_free_address,
    parse_influencer_rows,
    parse_shipping_info,
    pd,
    pdfmetrics,
    re,
    read_file,
    show_merge_notice,
    show_section,
    shuidan_download,
    split_orders_by_type,
    split_shipping_info,
    st,
    state_to_abbr,
    to_csv_bytes,
    validate_address_info,
    warn_if_corrupted_order_ids,
    warn_if_corrupted_tracking,
)




tab1, tab2 = st.tabs([
    "第一步：生成水单（发给打 Label 的人）",
    "第二步：生成拣货单 CSV + 发货单 PDF",
])

# ============================================================
# Tab 1: 生成水单
# ============================================================
with tab1:
    C.hint("选日期 → 下载水单（正常发货 + 额外 Return Label）→ 发给打 Label 的同事。")
    lark_file_1 = C.file_input("新普通水单", "普通水单表（Lark 导出 CSV，不用 filter）", key="lark1", types=["csv"])

    if lark_file_1 is None:
        pass
    else:
        try:
            df1 = load_lark_data(lark_file_1.read())
        except Exception as e:  # noqa: BLE001
            st.error(f"文件读取失败：{e}。请确认上传的是 Lark 直接导出的 CSV。")
            st.stop()
        _miss_t1 = check_type_field(df1)
        if _miss_t1:
            st.error("缺少必要字段：" + _miss_t1)
            st.stop()
        if "打包 Tracking No." in df1:
            missing=df1["打包 Tracking No."].fillna("").astype(str).str.strip().eq("")
            st.caption(f"整份文件共 {len(df1)} 行，{missing.sum()} 行等待 Tracking，{(~missing).sum()} 行已有 Tracking。")
        rep1 = Report("水单")
        _cf1 = WT.conflict_rows(df1)
        if len(_cf1):
            rep1.check(f"{len(_cf1)} 行「水单类型」和旧字段「客诉类型」内容不一致（已以「水单类型」为准）",
                       "两列同时存在且都有值、但值不一样。", fix="回 Lark 确认这些行的类型是否正确。",
                       detail=_cf1[[c for c in ["日期", "Order ID", "Handle", "水单类型", "客诉类型"] if c in _cf1.columns]])
        _bad_oid = count_corrupted_order_ids(df1)
        if _bad_oid:
            rep1.stop(f"{_bad_oid} 行 Order ID 变成了科学计数法（如 5.77E+17）",
                      "这份 CSV 被 Excel 打开保存过，18 位订单号末尾已经丢了，水单会打错单号。",
                      fix="回 Lark 重新导出 CSV 直接上传，不要用 Excel 打开后另存。")
        all_dates_1 = sorted(
            [d for d in df1["日期"].dropna().unique()
             if re.match(r"^\d{4}/\d{1,2}/\d{1,2}$", str(d))],
            key=lambda x: datetime.strptime(x, "%Y/%m/%d"), reverse=True,
        )
        if not all_dates_1:
            st.error("CSV 中找不到合法日期")
        else:
            sel_date_1 = st.selectbox(
                "发货日期（洛杉矶时间，默认最晚）",
                options=all_dates_1, index=0,
                format_func=lambda x: f"{x} {'（最新）' if x == all_dates_1[0] else ''}",
                key="d1",
            )
            if C.run_button("生成普通水单", 日期=sel_date_1):
                # 先去掉 Lark 子记录导出造成的整行重复，合并提示里的记录数才和 Lark 里看到的一致
                _kept_1 = filter_orders_for_date(df1, sel_date_1)
                _excl_1 = excluded_rows_report(df1, sel_date_1, _kept_1)
                if len(_excl_1):
                    rep1.check(f"{sel_date_1} 有 {len(_excl_1)} 条记录没进水单（不会有 label）",
                               "客户单要有 Order ID 和 Shipping Info；深达单要有 地址 和 达人Name/Handle，缺了程序就跳过。",
                               detail=_excl_1,
                               fix="回 Lark 把缺的补上、重新导出再跑；如果这条本来就不发货（比如只是记录），不用管。")
                records_1, _dup_1 = drop_duplicate_export_rows(_kept_1)
                if len(_dup_1):
                    rep1.info(f"整行完全重复的 {len(_dup_1)} 条已去掉", "Lark 子记录导出时会被导两遍，属正常。")
                orders_1, merged_1 = merge_orders_by_recipient(records_1)
                merge_notice_to_report(rep1, merged_1, len(records_1), len(orders_1))
                split_1 = split_orders_by_type(orders_1)
                kol_orders = split_1["kol"]
                customer_orders = split_1["customer"]
                return_kol_orders = split_1["return_label_kol"]
                return_cust_orders = split_1["return_label_cust"]
                return_total = len(return_kol_orders) + len(return_cust_orders)

                mc1, mc2, mc3, mc4, mc5 = st.columns(5)
                mc1.metric("当日总订单", len(orders_1))
                mc2.metric("深度达人单", len(kol_orders))
                mc3.metric("客户单", len(customer_orders))
                mc4.metric("退货达人", len(return_kol_orders))
                mc5.metric("退货客户", len(return_cust_orders))

                if len(orders_1) == 0:
                    rep1.render()
                    st.warning(f"{sel_date_1} 没有可发货订单")
                else:
                    with st.expander("水单类型分布", expanded=False):
                        type_counts = orders_1["水单类型"].fillna("(空)").value_counts()
                        st.dataframe(
                            type_counts.rename_axis("水单类型").reset_index(name="单数"),
                            width="stretch", hide_index=True,
                        )

                    with st.expander("订单预览", expanded=False):
                        preview_cols = ["Order ID", "水单类型", RETURN_LABEL_COL,
                                        "Product Name", "款式",
                                        "Full SKU", SIZE_COL, "Size",
                                        "达人Name", "Handle", "地址", "Shipping Info"]
                        preview = orders_1[[c for c in preview_cols if c in orders_1.columns]]
                        st.dataframe(preview, width="stretch", height=300)

                    date_compact = sel_date_1.replace("/", "")

                    # —— 地址完整性校验 ——
                    normal_orders_for_check = pd.concat([kol_orders, customer_orders], ignore_index=False)
                    normal_address_issues = build_address_issue_report(normal_orders_for_check, label_kind="正常发货")
                    return_address_issues = pd.concat([
                        build_address_issue_report(return_kol_orders, label_kind="Return Label"),
                        build_address_issue_report(return_cust_orders, label_kind="Return Label"),
                    ], ignore_index=True)
                    address_issues_all = pd.concat(
                        [normal_address_issues, return_address_issues],
                        ignore_index=True,
                    )

                    address_issues_to_report(rep1, address_issues_all)

                    # —— 先把每份文件生成好并自检，再出汇报栏和下载按钮（自检没过的文件不提供下载）——
                    files_1 = {}
                    kol_info_1 = None
                    if len(kol_orders):
                        kol_info_1 = kol_customer_numbers(kol_orders, sel_date_1, all_dates_1)
                        kol_numbers_to_report(rep1, kol_info_1)
                        _x = build_shuidan_xlsx(kol_orders, order_nos=kol_info_1["numbers"])
                        files_1["kol"] = (_x, export_selfcheck(rep1, "深度达人水单", _x, len(kol_orders), "深达", kol_info_1))
                    if len(customer_orders):
                        _x = build_shuidan_xlsx(customer_orders)
                        files_1["cust"] = (_x, export_selfcheck(rep1, "客人水单", _x, len(customer_orders), "客人"))
                    if len(return_kol_orders):
                        _x = build_return_label_xlsx(return_kol_orders)
                        files_1["ret_kol"] = (_x, export_selfcheck(rep1, "Return Label 深度达人水单", _x, len(return_kol_orders), "退货"))
                    if len(return_cust_orders):
                        _x = build_return_label_xlsx(return_cust_orders)
                        files_1["ret_cust"] = (_x, export_selfcheck(rep1, "Return Label 客人水单", _x, len(return_cust_orders), "退货"))

                    rep1.done("水单", f"深达 {len(kol_orders)} 单 · 客户 {len(customer_orders)} 单 · Return Label {return_total} 单")
                    rep1.render()
                    approved=[(k+".xlsx",raw) for k,(raw,ok) in files_1.items() if ok]
                    if approved and not rep1.blocked:
                        O.pack(approved,"水单_"+sel_date_1.replace("/",""))
                    if len(address_issues_all) > 0:
                        W.download(st,
                            f"下载地址问题报告（{len(address_issues_all)} 条）",
                            data=address_report_csv(address_issues_all),
                            file_name=f"{date_compact}地址问题报告.csv",
                            mime="text/csv",
                            on_click="ignore", key="dl_address_issues_tab1",
                        )

                    st.divider()
                    st.markdown("### 下载水单文件（正常发货 · BeeShip 模板）")

                    col_kol, col_other = st.columns(2)

                    with col_kol:
                        st.markdown("### 深度达人水单")
                        if "kol" not in files_1:
                            st.info("今日无深度达人单")
                        else:
                            shuidan_download(*files_1["kol"], f"下载深度达人水单（{len(kol_orders)} 单）",
                                             f"{date_compact}深度达人水单.xlsx", "dl_kol")
                            with st.expander(f"客户单号对照（{len(kol_orders)} 单，程序生成）", expanded=False):
                                st.dataframe(kol_mapping_df(kol_orders, kol_info_1["numbers"]), width="stretch", hide_index=True)

                    with col_other:
                        st.markdown("### 客户水单")
                        if "cust" not in files_1:
                            st.info("今日无客户单")
                        else:
                            shuidan_download(*files_1["cust"], f"下载客户水单（{len(customer_orders)} 单）",
                                             f"{date_compact}客人水单.xlsx", "dl_other")

                    # —— Return Label 单独区域 ——
                    st.divider()
                    st.markdown("### Return Label 包裹（顾客/达人寄回）")
                    st.caption(
                        "**这些是额外生成的寄回包裹 label**：发件人 = 顾客/达人，收件人 = NailVesta。"
                        "Return Label 打勾的订单仍然已经包含在上面的正常发货水单里；这里是额外再生成一张寄回 label"
                    )

                    if return_total == 0:
                        st.info("今日无 Return Label 包裹")
                    else:
                        col_ret_kol, col_ret_cust = st.columns(2)

                        with col_ret_kol:
                            st.markdown("### 退货 · 深度达人")
                            if "ret_kol" not in files_1:
                                st.info("今日无深度达人退货")
                            else:
                                with st.expander(f"查看 {len(return_kol_orders)} 单详情", expanded=False):
                                    ret_kol_cols = ["Order ID", "水单类型", "款式", "Handle", "达人Name", "地址"]
                                    ret_kol_preview = return_kol_orders[
                                        [c for c in ret_kol_cols if c in return_kol_orders.columns]
                                    ]
                                    st.dataframe(ret_kol_preview, width="stretch", height=200)
                                shuidan_download(*files_1["ret_kol"], f"下载深度达人退货水单（{len(return_kol_orders)} 单）",
                                                 f"{date_compact}Return_Label_深度达人水单.xlsx", "dl_return_kol")

                        with col_ret_cust:
                            st.markdown("### 退货 · 客户")
                            if "ret_cust" not in files_1:
                                st.info("今日无客户退货")
                            else:
                                with st.expander(f"查看 {len(return_cust_orders)} 单详情", expanded=False):
                                    ret_cust_cols = ["Order ID", "水单类型", "Product Name", "Shipping Info"]
                                    ret_cust_preview = return_cust_orders[
                                        [c for c in ret_cust_cols if c in return_cust_orders.columns]
                                    ]
                                    st.dataframe(ret_cust_preview, width="stretch", height=200)
                                shuidan_download(*files_1["ret_cust"], f"下载客户退货水单（{len(return_cust_orders)} 单）",
                                                 f"{date_compact}Return_Label_客人水单.xlsx", "dl_return_cust")

                    st.caption(
                        "已强制邮编/电话/客户单号 为文本格式，Excel 打开不会丢失前导零或转成科学计数法。"
                        f"寄件人固定为 {SENDER_INFO['address1']}（{SENDER_INFO['zip']}），下单渠道固定为 {PACKAGE_DEFAULTS['channel']}。"
                    )

    # ============================================================
    # 深达水单（BeeShip 模板）—— 独立可选通道，不上传不报错
    # 12-04：以前这里出的是 USPS 官网批量导入格式（59 列英文表头），BeeShip 导不进去 → 改成和客人水单同一个 BeeShip 模板
    # ============================================================
    st.divider()
    st.markdown("### 深达水单（BeeShip 模板）")
    st.caption(
        "上传 Lark 深达水单 CSV → 选日期 → 下载 BeeShip「[订单]-导入模板」格式的深达水单（xlsx）。"
        "客户单号由程序自动生成（18 位、6 开头、同一天同一段前缀、尾号从 01 起，文件里从大到小排）。"
        "不上传这里不影响上面的客人水单生成。"
    )

    lark_file_kol = C.file_input("深度达人单", "深达水单表（Lark 导出 CSV）", key="lark_kol", types=["csv"], optional=True, auto=False)

    if lark_file_kol is not None:
        try:
            df_kol = load_lark_data(lark_file_kol.read())
        except Exception as e:  # noqa: BLE001
            st.error(f"文件读取失败：{e}。请确认上传的是 Lark 直接导出的 CSV。")
            st.stop()
        rep_k = Report("深达水单BeeShip")
        all_dates_kol = sorted(
            [d for d in df_kol["日期"].dropna().unique()
             if re.match(r"^\d{4}/\d{1,2}/\d{1,2}$", str(d))],
            key=lambda x: datetime.strptime(x, "%Y/%m/%d"), reverse=True,
        )
        _miss_tk = check_type_field(df_kol)
        if not _miss_tk and not ({"达人Name", "地址"} & set(df_kol.columns)):
            st.warning("文件类型可能不对：这份表没有「达人Name」「地址」列，不像深达水单表。")
        _kol_mask = df_kol["水单类型"].map(WT.is_kol_value) if "水单类型" in df_kol.columns else None
        if _miss_tk:
            st.error("缺少必要字段：" + _miss_tk)
        elif not all_dates_kol:
            st.error("深达 CSV 中找不到合法日期（日期格式应为 2026/12/20）")
        elif not _kol_mask.any():
            _types = sorted({str(x) for x in df_kol["水单类型"].dropna().unique()})[:8]
            st.error("这份表读取正常、也有「水单类型」列，但里面没有「深度达人」的记录"
                     + (f"（现有类型：{'、'.join(_types)}）" if _types else "（该列全是空的）")
                     + "。如果上传的是普通水单，请到第一步上传；否则回 Lark 检查导出的视图。")
        else:
            _cfk = WT.conflict_rows(df_kol)
            if len(_cfk):
                rep_k.check(f"{len(_cfk)} 行「水单类型」和旧字段「客诉类型」内容不一致（已以「水单类型」为准）",
                            "两列同时存在且都有值、但值不一样。", fix="回 Lark 确认这些行的类型是否正确。")
            sel_date_kol = st.selectbox(
                "深达发货日期（默认最晚）",
                options=all_dates_kol, index=0,
                format_func=lambda x: f"{x} {'（最新）' if x == all_dates_kol[0] else ''}",
                key="d_kol",
            )
            if C.run_button("生成深达水单", 日期=sel_date_kol):
                orders_kol_all = filter_orders_for_date(df_kol, sel_date_kol)
                _excl_k = excluded_rows_report(df_kol, sel_date_kol, orders_kol_all, only_kol=True)
                if len(_excl_k):
                    rep_k.check(f"{sel_date_kol} 有 {len(_excl_k)} 条深达记录没进水单（不会有 label）",
                                "深达单要有 地址 和 达人Name/Handle，缺了程序就跳过。", detail=_excl_k,
                                fix="回 Lark 把缺的补上、重新导出再跑。")
                records_kol, _ = drop_duplicate_export_rows(
                    orders_kol_all[orders_kol_all.apply(is_kol_order, axis=1)]
                )
                orders_kol, merged_kol = merge_orders_by_recipient(records_kol)
                merge_notice_to_report(rep_k, merged_kol, len(records_kol), len(orders_kol))

                st.metric("当日深达单", len(orders_kol))

                if len(orders_kol) == 0:
                    rep_k.render()
                    st.warning(f"{sel_date_kol} 没有深达订单")
                else:
                    kol_issues = build_address_issue_report(orders_kol, label_kind="深达")
                    address_issues_to_report(rep_k, kol_issues)

                    kol_info = kol_customer_numbers(orders_kol, sel_date_kol, all_dates_kol)
                    kol_numbers_to_report(rep_k, kol_info)
                    kol_xlsx = build_shuidan_xlsx(orders_kol, order_nos=kol_info["numbers"])
                    kol_ok = export_selfcheck(rep_k, "深达水单", kol_xlsx, len(orders_kol), "深达", kol_info)
                    rep_k.done("深达水单（BeeShip 模板）", f"{len(orders_kol)} 单")
                    rep_k.render()

                    date_compact_kol = sel_date_kol.replace("/", "")
                    shuidan_download(kol_xlsx, kol_ok, f"下载深达水单（{len(orders_kol)} 单，BeeShip 模板）",
                                     f"{date_compact_kol}深度达人水单.xlsx", "dl_kol_beeship")
                    st.markdown("**客户单号对照**（程序生成，和下载的文件同一个顺序）")
                    st.dataframe(kol_mapping_df(orders_kol, kol_info["numbers"]), width="stretch", hide_index=True)


# ============================================================
# Tab 2: 拣货单 & 发货单生成器（原独立程序全功能移植）
# ============================================================
with tab2:
    st.subheader("第 2 步 · 拣货单 & 发货单生成器")
    st.caption(
        "上传当日的 客人水单 CSV / 深度达人单 CSV（可只传其一）→ "
        "下载拣货单 CSV（按库位汇总）+ 发货单 PDF（一个 Tracking No. 一页，该号下所有款式都在这一页）"
    )

    if not REPORTLAB_OK:
        st.error("缺少 reportlab 依赖：请在 requirements.txt 加入 reportlab 后重新部署")
        st.stop()

    col_c, col_i = st.columns(2)

    with col_c:
        customer_file = C.file_input("新普通水单", "客人水单（要已填 Tracking 的版本）", key="customer_upload", types=["csv"], optional=True, auto=False)
        _warn_no_tracking(customer_file)

    with col_i:
        influencer_file = C.file_input("深度达人单", "深度达人单（要已填 Tracking 的版本）", key="influencer_upload", types=["csv"], optional=True, auto=False)
        _warn_no_tracking(influencer_file)

    no_loc_choice = st.radio(
        "无固定库位商品（Organizer Binder / Toolkits / Storage Box 等杂项）如何处理？",
        ["添加 —— 正常计入拣货单/发货单，库位标注为「无固定库位·人工核对」",
         "不添加 —— 从拣货单/发货单中剔除，但会列出清单提醒人工核对"],
        index=0,
        key="no_loc_choice",
    )
    include_no_location = no_loc_choice.startswith("添加")

    dedup_rows = st.checkbox(
        "自动去掉整行完全重复的记录（Lark 子记录导出 CSV 时会被导两遍）",
        value=True,
        key="dedup_rows",
        help="只有确实要给同一个人发两份同款同码、并且在 Lark 里录成了两条一模一样的记录时，才取消勾选。",
    )

    st.divider()

    rep2 = Report("拣货单&发货单")
    sections = []   # (label, rows, key_prefix, date_prefix)

    def _tracking_corrupted(df):
        if "打包 Tracking No." not in df.columns:
            return 0
        return int(df["打包 Tracking No."].dropna().astype(str).str.contains(r"[eE]\+", regex=True).sum())

    def _select_dates(f, label, key_prefix):
        df = read_file(f)
        bad_trk = _tracking_corrupted(df)
        if bad_trk:
            rep2.stop(f"{label}：{bad_trk} 行 Tracking No. 变成了科学计数法（如 9.40013E+21）",
                      "这份 CSV 被 Excel 打开保存过，Tracking 号末尾已经丢了，发货单上会印错号。",
                      fix="回 Lark 重新导出 CSV 直接上传，不要用 Excel 打开后另存。")

        # 一份 CSV 跨了好几天：第二步不按日期筛，整份都会进拣货单
        dates = []
        if "日期" in df.columns:
            dates = sorted({str(d).strip() for d in df["日期"].dropna() if str(d).strip() not in ("", "nan")},
                           key=lambda x: pd.to_datetime(x, errors="coerce"))
        if len(dates) > 1:
            picked = st.multiselect(f"{label}：这份 CSV 有 {len(dates)} 个日期，要拣哪几天？", dates,
                                    default=dates if len(dates) <= 3 else _default_days(dates),
                                    key=f"{key_prefix}_dates")
            df = df[df["日期"].astype(str).str.strip().isin(picked)]
            _pk = sorted(picked, key=lambda x: pd.to_datetime(x, errors="coerce"))
            _pk_txt = ("（一天都没选）" if not _pk else _pk[0] if len(_pk) == 1
                       else f"{_pk[0]} ～ {_pk[-1]} 共 {len(_pk)} 天")
            rep2.check(f"{label} CSV 里有 {len(dates)} 个日期，本次拣的是：{_pk_txt}",
                       "第二步不会自动按日期筛选，CSV 里有几天就拣几天的货。",
                       fix="如果只该拣今天的，在上面的日期框里只留今天；或者回 Lark 只导出今天的视图。")

        return df

    def _prepare(df, label, key_prefix, is_customer):
        df, dup = dedup_rows_for_report(df, dedup_rows)
        if len(dup):
            if dedup_rows:
                rep2.check(f"{label}：有 {len(dup)} 行和前面某一行完全一样，已去掉、只算一次",
                           "一般是 Lark 子记录导出时被导了两遍；但如果确实要给同一个人发两份同款同码，就少拣了。",
                           detail=dup,
                           fix="确实要发两份 → 取消勾选上面的「自动去掉整行完全重复的记录」重新生成。")
            else:
                rep2.check(f"{label}：有 {len(dup)} 行和前面某一行完全一样，你取消了去重，会多拣一份",
                           "", detail=dup, fix="如果是 Lark 导出重复，勾回「自动去掉整行完全重复的记录」。")

        bad_loc = []
        if is_customer:
            rows, skipped = parse_customer_rows(df, include_no_location, bad=bad_loc)
            need_col = "库位"
        else:
            rows, skipped = parse_influencer_rows(df, include_no_location)
            need_col = "款式 + 库位"

        if not rows and len(df):
            rep2.stop(f"{label}：读到 0 件商品",
                      f"这份 CSV {len(df)} 行，但{'没有' if need_col not in df.columns else '读不出'}「{need_col}」列的内容。",
                      fix=f"多半是传错框了（客人水单和深度达人单放反了），或者导出的视图里没有「{need_col}」列。")
        if bad_loc:
            rep2.check(f"{label}：库位那一格的写法认不出，这些商品没进拣货单和发货单", "",
                       detail=pd.DataFrame(bad_loc),
                       fix="回 Lark 看这几格，应是「款式名 ｜ 库位：A-01-01」的格式，改好重新导出。")
        if skipped:
            rep2.check(f"{label}：无固定库位商品已按你的选择剔除（{len(skipped)} 件）",
                       "这些不在拣货单/发货单上，打包时别忘了。",
                       detail=pd.DataFrame(skipped, columns=["收件人", "商品"]),
                       fix="需要一起打包的话，把上面的选项改成「添加」。")

        _pcol = "Product Name" if is_customer else "款式"
        _miss_names = set()
        if _pcol in df.columns and need_col in df.columns:
            _miss = []
            for _, r in df.iterrows():
                # B 链配件本来就没有库位，不算「没带出库位」
                lost = [x for x in missing_styles(r.get(_pcol, ""), r.get(need_col, "")) if not BC.identify(x)]
                _miss_names.update(lost)
                if lost:
                    _miss.append({"日期": _clean_str(r.get("日期")),
                                  "收件人": _clean_str(r.get("达人Name")) or split_shipping_info(_clean_str(r.get("Shipping Info")))[0],
                                  "尺码": _clean_str(r.get("Size")) or _clean_str(r.get("Size'")),
                                  "没带出库位的款式": "、".join(lost)})
            if _miss:
                _how = ("已按款式名加进拣货单和发货单，库位写的是「无固定库位·人工核对」" if include_no_location
                        else "你选了「不添加」，这些没进拣货单和发货单")
                rep2.check(f"{label}：有款式在 Lark 里没带出库位（{_how}）",
                           "「款式」里写了，但「库位」那格里没有这一款——多半是款式名拼错了（如 Peral Locket），或者图册里还没有这款。以前这些会直接漏拣。",
                           detail=pd.DataFrame(_miss),
                           fix="仓库按款式名找货；顺手回 Lark 把这一款从下拉里重新选（别手打），以后库位就能带出来。")

        if need_col in df.columns:
            _who = "Shipping Info" if is_customer else "达人Name"
            _empty = df[df[need_col].fillna("").astype(str).str.strip().isin(["", "nan"])
                        & (df[_pcol].fillna("").astype(str).str.strip().isin(["", "nan"]) if _pcol in df.columns else True)]
            if _who in df.columns:
                _empty = _empty[~_empty[_who].fillna("").astype(str).str.strip().isin(["", "nan", "同上"])]
            if len(_empty):
                rep2.check(f"{label}：{len(_empty)} 条记录有收件人、但没写任何款式",
                           "这些记录不会出现在拣货单和发货单里。",
                           detail=_empty[[c for c in ["日期", _who, "Handle", "Size", "Size'", "打包 Tracking No."] if c in _empty.columns]].reset_index(drop=True),
                           fix="回 Lark 看这几条到底发什么款，补上后重新导出；不发货的记录不用管。")
        rows_named = rows
        _b = [r for r in rows if r["location"] == BCHAIN_LOCATION_LABEL]
        if _b:
            rep2.info(f"{label}：B 链配件 {len(_b)} 件（库位写的是「{BCHAIN_LOCATION_LABEL}」）",
                      "这些不在美甲库位上，去 B 链货架拿；库存在「B 链库存扣减」页扣。",
                      detail=pd.DataFrame([{"收件人": r["name"], "商品": r["product"],
                                            "认成": BC.BY_KEY[BC.identify(r["product"])]["name"],
                                            "Tracking": r["tracking"]} for r in _b]))
        _u = [r for r in rows if r["location"] == NO_LOCATION_LABEL and r["product"] not in _miss_names]
        if _u:
            rep2.check(f"{label}：{len(_u)} 件商品没有库位，也认不出是哪个 B 链配件",
                       f"拣货单 / 发货单上库位写的是「{NO_LOCATION_LABEL}」。多半是款式名拼错了，或者是还没登记的新配件。",
                       detail=pd.DataFrame([{"收件人": r["name"], "商品": r["product"], "尺码": r["size"],
                                             "Tracking": r["tracking"]} for r in _u]),
                       fix="仓库按名字找货；如果是新的 B 链配件，告诉管程序的人加进 B 链商品清单。")
        nosize = [r for r in rows_named if not r["size"]]
        nail_nosize = [r for r in nosize if r["location"] not in NO_LOC_LABELS]
        if nail_nosize:
            rep2.check(f"{label}：有库位的美甲款没写尺码", "已放进拣货单的「无尺码」列，仓库不知道拿哪个码。",
                       detail=pd.DataFrame([{"收件人": r["name"], "款式": r["product"], "库位": r["location"]} for r in nail_nosize]),
                       fix="回 Lark 补上尺码重新导出；或者直接告诉仓库拿哪个码。")
        acc_nosize = len(nosize) - len(nail_nosize)
        if acc_nosize:
            rep2.info(f"{label}：没有尺码的配件 {acc_nosize} 件", "已计入拣货单「无尺码」列（以前会从拣货单里漏掉）。")

        merged, conflict, no_trk = package_findings(rows)
        if conflict:
            rep2.check(f"{label}：同一个 Tracking No. 挂在了不同的收件人上",
                       "多半是 Lark 里 Tracking 贴错了行。发货单这一页已标红并列出全部收件人。",
                       detail=pd.DataFrame(conflict), fix="先回 Lark 核对这几个 Tracking，改对后重新生成。")
        if no_trk:
            rep2.check(f"{label}：{len(no_trk)} 个包裹还没有 Tracking No.",
                       "发货单上这几页印的是「暂无 Tracking No.」。",
                       detail=pd.DataFrame(no_trk),
                       fix="打完 label 后把 Tracking 填回 Lark 再重新生成；如果同一个人分成了好几条记录，每条都要填同一个号。")
        if merged:
            rep2.info(f"{label}：同一个 Tracking 的多条记录已合成一页", "", detail=pd.DataFrame(merged))

        rep2.done(label, f"{len(rows)} 件 / {len(group_rows_by_package(rows))} 个包裹")
        sections.append((label, rows, key_prefix, extract_date_prefix(df)))

    selected = []
    if customer_file:
        selected.append((_select_dates(customer_file, "客人", "c"), "客人", "c", True))
    if influencer_file:
        selected.append((_select_dates(influencer_file, "达人", "i"), "达人", "i", False))

    if selected and C.run_button("生成拣货单和发货单"):
        for args in selected:
            _prepare(*args)
        rep2.render()
        if not rep2.blocked:
            import waterlabel_rules as wr
            downloads=[]
            for label, rows, key_prefix, date_prefix in sections:
                if rows:
                    downloads.extend([(label+"_拣货.csv",wr.to_csv_bytes(wr.make_pick_list(rows))),
                                      (label+"_发货.pdf",wr.make_shipping_pdf(rows))])
            if downloads: O.pack(downloads,"拣货与发货")
        for label, rows, key_prefix, date_prefix in sections:
            st.markdown(f"## {'客人水单' if key_prefix == 'c' else '深度达人单'}")
            show_section(label, rows, key_prefix, date_prefix)
            st.divider()

    if not customer_file and not influencer_file:
        st.info("请上传客人水单或深度达人单 CSV 文件以生成报表。")
