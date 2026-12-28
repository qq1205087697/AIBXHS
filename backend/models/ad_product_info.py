"""广告产品信息表模型（ad_product_info）

2026-10-14 已完成表结构标准化：英文列名（COMMENT 保留原中文名）、
自增 id 主键 + record_id 业务唯一副键 + tenant_id + 通用时间戳字段。
开发机器人（ProductDevelopmentBot）以该表为数据源做增删改查。
"""
from sqlalchemy import Column, String, Text, LargeBinary, Float, Integer, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGTEXT

from models.base import BaseModel


class AdProductInfo(BaseModel):
    __tablename__ = "ad_product_info"
    __table_args__ = (
        UniqueConstraint("tenant_id", "record_id", name="uk_adp_tenant_record"),
        # 领星 Listing 导入按归一化中文名幂等（MySQL 唯一索引允许多个 NULL，历史行不受影响）
        UniqueConstraint("tenant_id", "lingxing_name_key", name="uk_adp_tenant_lx_name"),
        {"comment": "广告产品信息表（原飞书多维表产品库同步）"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=1, comment="租户ID")
    record_id = Column(String(255), nullable=False, comment="记录ID（业务副键）")
    feishu_record_id = Column(String(255), comment="飞书多维表记录ID（双向同步关联键）")
    product_code = Column(String(50), comment="产品编码")
    title_en = Column(Text, comment="英文标题")
    keywords_en = Column(Text, comment="英文标题关键词+关键词")
    en_keywords = Column(Text, comment="英语关键词")
    au_keywords = Column(Text, comment="澳洲关键词")
    product_name_zh = Column(Text, comment="产品中文名称")
    purchase_images = Column(Text, comment="采购图片（逗号分隔的URL/文件名）")
    category = Column(String(255), comment="商品类目")
    developer = Column(Text, comment="开发人员")
    related_store = Column(Text, comment="关联店铺（多选，顿号分隔）")
    purchase_links = Column(Text, comment="采购链接（多行，一行一个URL）")
    purchase_info = Column(Text, comment="采购信息")
    purchase_items_json = Column(Text, comment="采购链接/图片/信息分组对应（JSON数组）")
    store_quantity_json = Column(Text, comment="关联店铺采购数量对应（JSON数组[{store,quantity}]）")
    urgency = Column(String(255), comment="产品紧急程度")
    color = Column(String(100), nullable=True,
                   comment="颜色（变体颜色；同卡重复颜色自动加序号，如 红色/红色1/红色2）")
    has_variant = Column(String(20), nullable=True, default="无变体", server_default="无变体",
                         comment="是否有变体：有变体/无变体")
    seasonality = Column(Text, comment="产品季节性")
    competitors = Column(Text, comment="竞品ASIN")
    purchase_cost = Column(Float, comment="进货成本价格（采购填）")
    selling_price = Column(String(50), comment="售价（含价格符号，如 $14.99）")
    purchased = Column(String(20), default="未采购", comment="是否采购：未采购/已采购")
    purchase_note = Column(Text, comment="采购备注（采购填）")
    warehouse_note = Column(String(500), comment="仓库备注（仓库填）")
    site_owners = Column(Text, comment="相关站点负责人员（数据可见性）")
    six_face_image = Column(Text, comment="欧洲六面图（仓库上传，URL文本，必传6张）")
    size_image = Column(Text, comment="尺寸图（仓库上传，URL文本）")
    flat_image = Column(Text, comment="平铺图（仓库上传，URL文本）")
    designer_image = Column(Text, comment="产品图片（美工上传，URL文本）")
    designer_assignee = Column(Text, comment="美工分配人员")
    designer_complete_date = Column(String(255), comment="美工完成图片日期（自动生成）")
    image_review = Column(String(255), comment="图片审核结果（管理层）：已通过/不通过请看评论")
    de_title = Column(Text, comment="德语标题")
    de_keywords = Column(Text, comment="德语关键词")
    purchase_date = Column(String(255), comment="记录日期（YYYY-MM-DD）")
    doc_name = Column(Text, comment="产品开发文档标题")
    doc_link = Column(Text, comment="飞书文档链接")

    # ===== 领星 Listing 导入来源（2026-12 新增）=====
    source = Column(String(32), nullable=False, default="legacy", server_default="legacy",
                    comment="数据来源：legacy(历史/飞书/手工) / lingxing(领星Listing导入)")
    lingxing_name_key = Column(String(191), nullable=True,
                               comment="领星导入中文名归一化键（租户内幂等去重，同名只生成一条）")
    lingxing_data = Column(LONGTEXT, nullable=True,
                           comment="领星同中文名聚合 offers 快照 JSON（sid/MSKU/ASIN/价格/销量/库存等）")

    # ===== 新品 Listing 创作内容（添加新品时自动生成、可编辑、刷新重生成）=====
    listing_title = Column(Text, comment="Listing 标题")
    listing_highlights = Column(Text, comment="Listing 产品亮点")
    listing_bullets = Column(Text, comment="Listing 五点描述（换行分隔）")
    listing_description = Column(Text, comment="Listing 产品描述")
    listing_search_terms = Column(Text, comment="Listing 后台搜索词")
    listing_updated_at = Column(String(30), comment="Listing 内容更新时间")
