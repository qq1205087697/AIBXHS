"""等级池物化行表（派生表，可随时全量重建）

为什么需要：等级池要把德/法/意/西 共享库存行按 (asin, msku) 合并成 1 行、
等级按四国合计销量重定档。这套合并只能在 SQL 里做（远程库带宽有限，拉全量
行到 Python 要 15s+），而 UNION 聚合每次执行约 2.5s。把合并结果物化成本表后，
分页/筛选就是普通表查询（<1s）。

口径来源唯一：仍由 inventory_service.build_visible_snapshots（可见性漏斗）+
grade_service._pool_union 生成，禁止在别处另写过滤。

刷新时机：等级重算后（computed_at 变化）或快照日/期次变化时自动重建。
"""
from sqlalchemy import Column, Date, DateTime, Index, Integer, String

from models.base import BaseModel


class GradePoolRow(BaseModel):
    """等级池行（合并后；tenant + snapshot_date + period 为版本）"""

    __tablename__ = "grade_pool_rows"

    id = Column(Integer, primary_key=True, index=True, comment="主键ID")
    tenant_id = Column(Integer, default=1, index=True, comment="租户ID")
    snapshot_date = Column(Date, nullable=False, index=True, comment="快照日期（版本）")
    period = Column(String(7), nullable=False, index=True, comment="销量所属期 YYYY-MM（版本）")

    asin = Column(String(100), index=True, comment="ASIN")
    sku = Column(String(500), comment="SKU")
    msku = Column(String(500), comment="MSKU")
    product_name = Column(String(1000), comment="品名")
    # 合并行为「店A、店B、店C」顿号串；普通行为单店
    account = Column(String(1500), comment="店铺")
    # 合并行为「德国、法国、意大利、西班牙」；普通行为单国
    country = Column(String(500), comment="国家/地区")
    summary_flag = Column(String(20), comment="汇总标记")
    grade = Column(String(1), index=True, comment="等级（合并行=四国合计口径）")
    monthly_sales = Column(Integer, comment="月销量（合并行=四国合计）")
    sales_source = Column(String(30), comment="销量口径")
    prev_grade = Column(String(1), comment="上期等级（合并行为空）")
    computed_at = Column(DateTime, comment="等级计算时间")
    listing_first_order_at = Column(Date, comment="Listing首单时间（合并行=四国最早）")
    is_new = Column(Integer, default=0, comment="新品标记（上架≤3个月，强制D）1/0")
    is_group = Column(Integer, default=0, comment="是否欧洲四国合并行 1/0")
    group_n = Column(Integer, default=1, comment="合并前的行数")

    __table_args__ = (
        Index("idx_grade_pool_ver", "tenant_id", "snapshot_date", "period"),
        Index("idx_grade_pool_tenant_grade", "tenant_id", "grade"),
    )
