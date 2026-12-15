from sqlalchemy import Column, Integer, String, DateTime, UniqueConstraint
from models.base import BaseModel


class ProductSelectionFavorite(BaseModel):
    """选品个人收藏夹：用户收藏的选品 + 定时提醒配置"""
    __tablename__ = "product_selection_favorites"

    id = Column(Integer, primary_key=True, index=True, comment="收藏ID")
    tenant_id = Column(Integer, nullable=False, index=True, comment="租户ID")
    user_id = Column(Integer, nullable=False, index=True, comment="用户ID")
    selection_id = Column(Integer, nullable=False, index=True, comment="选品ID")
    note = Column(String(500), nullable=True, comment="收藏备注")

    notify_enabled = Column(Integer, nullable=False, default=0, comment="是否开启定时提醒")
    notify_frequency = Column(String(10), nullable=False, default="daily", comment="提醒频率: daily/weekly/once")
    notify_time = Column(String(5), nullable=False, default="09:00", comment="提醒时间 HH:MM")
    notify_weekday = Column(Integer, nullable=True, comment="每周提醒日 1-7(周一=1)")
    notify_once_at = Column(DateTime, nullable=True, comment="仅一次提醒时间")
    next_notify_at = Column(DateTime, nullable=True, index=True, comment="下次提醒时间")
    last_notified_at = Column(DateTime, nullable=True, comment="上次提醒时间")

    __table_args__ = (
        UniqueConstraint("user_id", "selection_id", name="uk_psf_user_selection"),
        {"mysql_engine": "InnoDB"},
    )
