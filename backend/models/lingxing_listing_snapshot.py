# -*- coding: utf-8 -*-
"""领星 Amazon Listing 全量快照模型

数据来源：领星开放平台 POST /erp/sc/data/mws/listing（领星后台「销售 › Listing」页面同源接口）。

设计要点：
1. 仅保存在售商品（接口 status=1）。领星 Listing 接口不支持按状态过滤，
   拉取时请求 is_delete=0，再在本地按 status == 1 过滤。
2. 唯一键 (tenant_id, sid, seller_sku)：同一 MSKU 在不同店铺(sid)是不同行；
   重复拉取走 ON DUPLICATE KEY UPDATE，不产生重复数据。
3. 领星时间字段混用 PST / 零时区 / 北京时间，统一按原始字符串落库，不做时区转换；
   接口完整原始行存入 raw_json（LONGTEXT），领星新增字段或解析争议时可回溯重放。
4. 全量扫描结束后，本批次未出现的同范围旧行视为已停售/删除：status 置 0 并软删
   （deleted_at）；若该 MSKU 重新在售，下次 upsert 会自动复活（deleted_at 置空）。
"""
from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Text, Index, UniqueConstraint,
)
from sqlalchemy.dialects.mysql import LONGTEXT

from models.base import BaseModel


class LingxingListingSnapshot(BaseModel):
    """领星 Amazon Listing 快照（仅在售 status=1）"""

    __tablename__ = "lingxing_listing_snapshots"
    __table_args__ = (
        UniqueConstraint("tenant_id", "sid", "seller_sku", name="uk_lls_tenant_sid_msku"),
        Index("idx_lls_tenant_batch", "tenant_id", "batch_id"),
        Index("idx_lls_tenant_asin", "tenant_id", "asin"),
        Index("idx_lls_tenant_status", "tenant_id", "status"),
        Index("idx_lls_tenant_local_sku", "tenant_id", "local_sku"),
        {"comment": "领星亚马逊Listing快照（仅在售，来源 /erp/sc/data/mws/listing）",
         "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=1, comment="租户ID")
    batch_id = Column(String(36), nullable=False, comment="最近一次写入批次ID（lingxing_listing_import_batches.batch_id）")

    # ---- 标识与基础信息（接口 7.8-7.20）----
    listing_id = Column(String(64), nullable=True, comment="亚马逊Listing ID（可能为空）")
    sid = Column(Integer, nullable=False, comment="领星店铺ID")
    store_name = Column(String(200), nullable=True, comment="店铺名（拉取时由 seller/lists 回填）")
    marketplace = Column(String(50), nullable=True, comment="国家/站点，如 美国/UK")
    seller_sku = Column(String(200), nullable=False, comment="MSKU")
    fnsku = Column(String(100), nullable=True, comment="FNSKU")
    asin = Column(String(50), nullable=True, comment="ASIN")
    parent_asin = Column(String(50), nullable=True, comment="父ASIN")
    local_sku = Column(String(200), nullable=True, comment="领星本地产品SKU")
    local_name = Column(String(500), nullable=True, comment="领星本地品名")
    item_name = Column(String(1000), nullable=True, comment="Amazon Listing 标题")
    small_image_url = Column(String(1000), nullable=True, comment="商品缩略图地址")
    remark = Column(String(1000), nullable=True, comment="Listing 备注")

    # ---- 状态（7.16-7.17、7.46、7.52）----
    status = Column(Integer, nullable=True, comment="状态：0 停售，1 在售（本表仅写入1）")
    is_delete = Column(Integer, nullable=True, comment="是否删除：0 否，1 是")
    store_type = Column(Integer, nullable=True, comment="商品类型：1 非低价商店，2 低价商店商品")
    fulfillment_channel_type = Column(String(20), nullable=True, comment="配送方式：FBA/FBM")

    # ---- 价格与费用（7.21-7.28、7.1-7.7）----
    currency_code = Column(String(10), nullable=True, comment="币种，如 USD/EUR")
    price = Column(Float, nullable=True, comment="价格（不含促销、运费、积分）")
    list_price = Column(Float, nullable=True, comment="List Price（划线价）")
    landed_price = Column(Float, nullable=True, comment="总价（含促销、运费、积分）")
    listing_price = Column(Float, nullable=True, comment="优惠价")
    shipping = Column(Float, nullable=True, comment="运费")
    points = Column(String(32), nullable=True, comment="积分（日本站才有，原样保留）")
    fba_fee = Column(Float, nullable=True, comment="预估FBA费-API口径")
    report_fba_fee = Column(Float, nullable=True, comment="预估FBA费-报表口径")
    estimated_referral_fee = Column(Float, nullable=True, comment="平台佣金（报表口径）")
    estimated_referral_fee_rate = Column(String(32), nullable=True, comment="平台费率，如 15.0%（无法计算为空）")

    # ---- FBA/FBM 库存（7.29-7.37）----
    quantity = Column(Integer, nullable=True, comment="FBM 库存")
    afn_fulfillable_quantity = Column(Integer, nullable=True, comment="FBA 可售")
    afn_unsellable_quantity = Column(Integer, nullable=True, comment="FBA 不可售")
    reserved_fc_transfers = Column(Integer, nullable=True, comment="待调仓")
    reserved_fc_processing = Column(Integer, nullable=True, comment="调仓中")
    reserved_customerorders = Column(Integer, nullable=True, comment="待发货")
    afn_inbound_shipped_quantity = Column(Integer, nullable=True, comment="在途")
    afn_inbound_working_quantity = Column(Integer, nullable=True, comment="计划入库")
    afn_inbound_receiving_quantity = Column(Integer, nullable=True, comment="入库中")

    # ---- 时间（7.38-7.40、7.49-7.51，原样字符串，不做时区转换）----
    open_date = Column(String(64), nullable=True, comment="商品创建时间（PST 原文）")
    open_date_display = Column(String(64), nullable=True, comment="商品创建时间（带时区偏移原文）")
    listing_update_date = Column(String(64), nullable=True, comment="All Listing 报表更新时间（零时区原文）")
    pair_update_time = Column(String(64), nullable=True, comment="配对更新时间（北京时间原文）")
    first_order_time = Column(String(32), nullable=True, comment="首单时间 Y-m-d")
    on_sale_time = Column(String(32), nullable=True, comment="开售时间 Y-m-d")

    # ---- 评价 / 排名 / 品牌 / 类目（7.41-7.45、7.48）----
    seller_rank = Column(Integer, nullable=True, comment="大类排名")
    seller_brand = Column(String(255), nullable=True, comment="亚马逊品牌")
    seller_category = Column(String(500), nullable=True, comment="排名所属类目（旧字段，官方不再维护）")
    seller_category_new_json = Column(Text, nullable=True, comment="排名所属类目数组 JSON（新字段）")
    review_num = Column(Integer, nullable=True, comment="评论条数")
    last_star = Column(Float, nullable=True, comment="星级评分")

    # ---- 销量 / 销售额（7.53-7.63）----
    total_volume = Column(Integer, nullable=True, comment="销量-7天")
    yesterday_volume = Column(Integer, nullable=True, comment="销量-昨天")
    fourteen_volume = Column(Integer, nullable=True, comment="销量-14天")
    thirty_volume = Column(Integer, nullable=True, comment="销量-30天")
    average_seven_volume = Column(Float, nullable=True, comment="日均销量-7日")
    average_fourteen_volume = Column(Float, nullable=True, comment="日均销量-14日")
    average_thirty_volume = Column(Float, nullable=True, comment="日均销量-30日")
    yesterday_amount = Column(Float, nullable=True, comment="销售额-昨天")
    seven_amount = Column(Float, nullable=True, comment="销售额-7天")
    fourteen_amount = Column(Float, nullable=True, comment="销售额-14天")
    thirty_amount = Column(Float, nullable=True, comment="销售额-30天")

    # ---- 复杂嵌套结构（7.47、7.64-7.67，统一 JSON 文本）----
    principal_json = Column(Text, nullable=True, comment="负责人信息数组 JSON：principal_uid/principal_name")
    dimension_json = Column(Text, nullable=True, comment="尺寸信息数组 JSON：商品/包装长宽高重量及单位")
    small_rank_json = Column(Text, nullable=True, comment="小类排名信息数组 JSON：category/rank")
    variant_json = Column(Text, nullable=True, comment="变体属性数组 JSON：attr_name/attr_value")
    global_tags_json = Column(Text, nullable=True, comment="全局标签数组 JSON：globalTagId/tagName/color")

    raw_json = Column(LONGTEXT, nullable=True, comment="领星接口原始行完整 JSON（99 字段，回溯/重放用）")
    fetched_at = Column(DateTime, nullable=True, comment="本次拉取时间")


class LingxingListingImportBatch(BaseModel):
    """领星 Listing 全量拉取批次（探针/手动/定时共用，便于进度追踪与问题排查）"""

    __tablename__ = "lingxing_listing_import_batches"
    __table_args__ = (
        UniqueConstraint("batch_id", name="uk_llib_batch_id"),
        Index("idx_llib_tenant_status", "tenant_id", "status"),
        {"comment": "领星Listing全量拉取批次表",
         "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=1, comment="租户ID")
    batch_id = Column(String(36), nullable=False, comment="批次UUID")
    trigger_type = Column(String(20), nullable=False, default="manual", comment="触发方式：manual/scheduled")
    status = Column(String(20), nullable=False, default="running",
                    comment="状态：running/success(全量完成)/partial(限量试跑)/failed")

    scope_sids = Column(Text, nullable=True, comment="拉取范围 sid 逗号分隔；空表示全部授权店铺")
    only_on_sale = Column(Integer, nullable=False, default=1, comment="是否仅保存在售：1 是")
    is_delete_filter = Column(Integer, nullable=False, default=0, comment="请求侧 is_delete 参数（0 未删除）")

    # 进度与计数（运行中逐页更新，前端/排查可轮询）
    api_total = Column(Integer, nullable=True, comment="接口返回总量（is_delete=0 口径，含停售）")
    page_count = Column(Integer, nullable=False, default=0, comment="已完成页数")
    fetched_rows = Column(Integer, nullable=False, default=0, comment="已拉取原始行数（含停售）")
    on_sale_rows = Column(Integer, nullable=False, default=0, comment="其中 status=1 在售行数")
    created_count = Column(Integer, nullable=False, default=0, comment="本批新增快照行数")
    updated_count = Column(Integer, nullable=False, default=0, comment="本批更新快照行数")
    deactivated_count = Column(Integer, nullable=False, default=0, comment="全量扫描后标记停售/软删的旧行数")

    error_message = Column(Text, nullable=True, comment="失败原因（截断存储）")
    started_at = Column(DateTime, nullable=True, comment="批次开始时间")
    finished_at = Column(DateTime, nullable=True, comment="批次结束时间")
