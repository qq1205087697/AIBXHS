from sqlalchemy import Column, Integer, String, Text

from models.base import BaseModel


class SupplierDocument(BaseModel):
    """供应商资料附件（2026-12-09）

    供应商需要上传的四类资料：价格表 / 轨迹表 / 税金单 / 签收证明。
    文件实体存 TOS，本表只记录 URL 与元信息；软删除（deleted_at）。
    """
    __tablename__ = "supplier_documents"

    id = Column(Integer, primary_key=True, index=True, comment="附件ID")
    # 注意：suppliers 表无 SQLAlchemy 模型（历史建表），此处不建外键约束，仅逻辑关联
    tenant_id = Column(Integer, nullable=False, index=True, comment="租户ID")
    supplier_id = Column(Integer, nullable=False, index=True, comment="供应商ID（suppliers.id）")
    # price_list=价格表 tracking=轨迹表 tax=税金单 receipt=签收证明
    doc_type = Column(String(20), nullable=False, comment="附件类型：price_list/tracking/tax/receipt")
    file_url = Column(String(1000), nullable=False, comment="文件URL（TOS）")
    file_name = Column(String(300), nullable=True, comment="原始文件名")
    notes = Column(Text, nullable=True, comment="备注")
    uploaded_by = Column(Integer, nullable=True, comment="上传人ID（users.id）")
    uploaded_by_name = Column(String(100), nullable=True, comment="上传人姓名")
