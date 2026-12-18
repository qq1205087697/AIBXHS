from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.sql import func

from database.database import Base


class ListingGeneration(Base):
    """Listing 生成机器人记录表（amazon_listing_generation，表结构由迁移脚本预先创建）"""
    __tablename__ = "amazon_listing_generation"

    id = Column(Integer, primary_key=True, index=True, comment="记录ID")
    tenant_id = Column(Integer, nullable=False, index=True, comment="租户ID")
    product_asin = Column(String(50), nullable=False, comment="我方产品ASIN（新品模式可为空串）")
    competitor_asins = Column(String(1000), comment="竞品ASIN列表（逗号分隔）")
    marketplace = Column(String(20), comment="站点（US/UK/DE/FR等）")
    mode = Column(Integer, nullable=False, default=1, comment="模式：1参考竞品写Listing/2创建新品Listing")
    prompt = Column(Text, comment="提示词（新品模式输入内容）")
    images = Column(Text, comment="产品图片URL列表（逗号分隔，TOS存储）")
    title = Column(String(500), comment="标题（Title）")
    item_highlights = Column(String(1000), comment="商品要点摘要（Item Highlights）")
    bullet_points = Column(Text, comment="五点描述（Bullet Points）")
    product_description = Column(Text, comment="产品描述（Product Description）")
    search_terms = Column(String(500), comment="后台搜索词（Search Terms，≤250字节）")
    subject_matter = Column(String(500), comment="主题词（Subject Matter）")
    translation = Column(Text, comment="中文翻译")
    status = Column(String(20), nullable=False, default="done", comment="生成状态：generating生成中/done已生成/failed失败")
    error_message = Column(String(500), comment="失败原因")
    created_by = Column(String(100), comment="创建人")
    created_at = Column(DateTime, server_default=func.now(), comment="创建时间")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), comment="更新时间")
    is_deleted = Column(Integer, nullable=False, default=0, comment="软删除标记：0-正常 / 1-已删除")
