from sqlalchemy import Column, Integer, String, Text, ForeignKey

from models.base import BaseModel


class InventoryUnallocatedItem(BaseModel):
    """仓库盘存中无法匹配产品编码的库存（呆滞库存，待运营手工分配）"""
    __tablename__ = "inventory_unallocated_items"

    id = Column(Integer, primary_key=True, index=True, comment="ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    product_name = Column(String(255), nullable=False, comment="产品名称")
    quantity = Column(Integer, nullable=False, default=0, comment="在仓数量")
    warehouse = Column(String(100), nullable=True, comment="仓库")
    notes = Column(Text, nullable=True, comment="备注")
    status = Column(String(20), nullable=False, default="pending", index=True, comment="状态：pending/allocated")
