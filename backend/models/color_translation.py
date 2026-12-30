"""新品颜色多语言对照表

前端「添加新品」颜色选项统一使用英文标准色名（与 COLOR_OPTIONS 一致）；
本表保存每个英文色名在各站点语言（SITE_LANGUAGE_MAP）下的翻译结果，
供后续 Listing 翻译/平台商品回传按站点取用。
"""
from sqlalchemy import Column, Integer, String, UniqueConstraint

from models.base import BaseModel


class ColorTranslation(BaseModel):
    """颜色 × 站点语言 翻译对照"""

    __tablename__ = "color_translations"
    __table_args__ = (
        UniqueConstraint("color", "lang_code", name="uk_color_translation_color_lang"),
        {"mysql_engine": "InnoDB", "comment": "新品颜色多语言对照"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True, comment="ID")
    color = Column(String(50), nullable=False, index=True, comment="英文标准色名，如 Black")
    lang_code = Column(String(20), nullable=False, index=True, comment="站点语言码，如 de-DE")
    site = Column(String(50), nullable=True, comment="站点中文名，如 德国")
    lang_label = Column(String(50), nullable=True, comment="语言名称，如 德语（德国）")
    translated_name = Column(String(100), nullable=False, comment="该语言下的颜色名称，如 Schwarz")
