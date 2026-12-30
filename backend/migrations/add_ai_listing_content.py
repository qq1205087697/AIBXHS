# -*- coding: utf-8 -*-
"""迁移：product_page_info 表新增 ai_listing_content 字段（AI生成的Listing内容）

TEXT 列存储 JSON 字符串，结构：
  {"generated_at": "2026-12-21 17:00:00",
   "fields": {"title": {"content": "...", "score": 8, "coverage_pct": 80, "missing": []}, ...}}

写入时机：/ai-write 每次字段生成成功后合并更新该字段条目与生成时间。
读取时机：产品详情接口返回，前端点开AI建议视图时覆盖到输入框并显示生成时间。

执行：python backend/migrations/add_ai_listing_content.py
幂等：字段已存在时跳过。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from database.database import SessionLocal, engine


def main():
    db = SessionLocal()
    try:
        exists = db.execute(text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'product_page_info' "
            "AND COLUMN_NAME = 'ai_listing_content'"
        )).scalar()
        if exists:
            print("字段 ai_listing_content 已存在，跳过")
            return
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE product_page_info ADD COLUMN ai_listing_content "
                "TEXT NULL COMMENT 'AI生成的Listing内容（JSON：generated_at生成时间+fields各字段内容与得分）'"
            ))
        print("已添加 ai_listing_content 字段（TEXT NULL）")
    finally:
        db.close()


if __name__ == "__main__":
    main()
