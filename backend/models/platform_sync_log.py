from sqlalchemy import Column, Integer, String, DateTime, JSON, Index

from models.base import BaseModel


class PlatformSyncLog(BaseModel):
    """领星「同步产品/信息」操作留档（用于撤回）

    - action: create_product / create_platform / update_platform
    - before_data: 更新平台行前的字段旧值（仅 update_platform 有）
    - after_data: 新建/更新后的字段值
    - reverted_at: 已撤回时间，为空表示可撤回
    """

    __tablename__ = "platform_sync_logs"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    batch_id = Column(String(64), nullable=False, index=True, comment="同步批次ID")
    operator_id = Column(Integer, nullable=True, comment="操作人ID")
    operator_name = Column(String(100), nullable=True, comment="操作人")
    action = Column(String(30), nullable=False, comment="create_product/create_platform/update_platform")
    product_id = Column(Integer, nullable=True, comment="产品ID")
    platform_product_id = Column(Integer, nullable=True, comment="平台商品行ID")
    sku = Column(String(100), nullable=True, comment="平台SKU/MSKU")
    before_data = Column(JSON, nullable=True, comment="操作前字段值")
    after_data = Column(JSON, nullable=True, comment="操作后字段值")
    reverted_at = Column(DateTime, nullable=True, comment="撤回时间（空=未撤回）")

    __table_args__ = (
        Index("idx_sync_log_tenant_batch", "tenant_id", "batch_id"),
        Index("idx_sync_log_tenant_created", "tenant_id", "created_at"),
    )
