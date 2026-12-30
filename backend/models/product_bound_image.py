"""产品绑定的图片资产（图片工作台生成图 → 产品库产品详情「图片资产」展示）。

独立于 products.images / products.aplus_images（那两列是领星同步的产品图片，
产品详情页「产品图片 / A+ 图片」继续只读它们）。本表只存工作台里用户主动
「绑定产品」的生成图，按 image_type 区分 Listing图片 / A+图片。
"""
from sqlalchemy import Column, DateTime, Index, Integer, String
from sqlalchemy.sql import func

from models.base import BaseModel


class ProductBoundImage(BaseModel):
    """产品绑定图片（来源：图片工作台已生成图片绑定到产品）。"""

    __tablename__ = "product_bound_images"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    product_id = Column(Integer, nullable=False, index=True, comment="产品ID products.id")
    image_type = Column(String(16), nullable=False, default="listing",
                        comment="图片类型：listing=Listing图片 / aplus=A+图片")
    url = Column(String(1000), nullable=False, comment="图片公网地址")
    thumb_url = Column(String(1000), nullable=True, comment="缩略图地址")
    client_key = Column(String(64), nullable=True, comment="工作台图片资产 client_key（ai_studio_assets）")
    task_client_id = Column(String(64), nullable=True, index=True, comment="来源任务 client_id（ai_studio_tasks）")
    source_slot = Column(String(32), nullable=True, comment="任务槽位（amazonSlot，如 MAIN / PT01 / A+L02）")
    bound_by = Column(Integer, nullable=True, comment="绑定操作人用户ID")
    bound_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=True, comment="绑定时间")

    __table_args__ = (
        Index("idx_pbi_product", "tenant_id", "product_id", "image_type", "deleted_at"),
        Index("idx_pbi_task", "tenant_id", "task_client_id", "deleted_at"),
        {
            "comment": "图片工作台绑定到产品的生成图",
            # 与 ai_studio_tasks 字符集排序规则对齐，避免跨表比较报 MySQL 1267
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_general_ci",
        },
    )
