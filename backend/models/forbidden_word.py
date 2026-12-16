from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.sql import func

from database.database import Base


class ForbiddenWord(Base):
    """违禁词库表（amazon_listing_forbidden_word，表结构由使用方预先创建）"""
    __tablename__ = "amazon_listing_forbidden_word"

    id = Column(Integer, primary_key=True, index=True, comment="词条ID")
    tenant_id = Column(Integer, comment="租户ID")
    main_word = Column(String(255), nullable=False, comment="主词")
    applicable_sites = Column(String(200), comment="适用站点（逗号分隔：英国/北美/欧洲）")
    applicable_positions = Column(String(200), comment="适用 Listing 位置（逗号分隔）")
    recommended_action = Column(String(50), comment="推荐处理动作")
    replacement_suggestion = Column(Text, comment="替换建议")
    status = Column(String(20), default="draft", comment="状态：draft/active/disabled")
    effective_time = Column(DateTime, comment="生效时间")
    expiration_time = Column(DateTime, comment="失效时间")
    created_by = Column(String(100), comment="创建人")
    updated_by = Column(String(100), comment="更新人")
    created_at = Column(DateTime, server_default=func.now(), comment="创建时间")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), comment="更新时间")
    is_deleted = Column(Integer, nullable=False, default=0, comment="软删除标记：0-正常 / 1-已删除")
