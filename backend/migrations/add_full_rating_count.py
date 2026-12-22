# -*- coding: utf-8 -*-
"""迁移：product_page_info 表新增 full_rating_count 字段（全量评分次数）

全量评分次数：统计该产品经过多少次评分——评分状态（rating_status）从未评分(0)
变为已评分(1)时 +1。触发路径：①前端评分详情提交评分 ②全量评分流水线
（pending_queue_pipeline.py finalize_rating 阶段，对已填竞品价格的记录自动评分）。

执行：python backend/migrations/add_full_rating_count.py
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
            "AND COLUMN_NAME = 'full_rating_count'"
        )).scalar()
        if exists:
            print("字段 full_rating_count 已存在，跳过")
            return
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE product_page_info ADD COLUMN full_rating_count "
                "INT NOT NULL DEFAULT 0 COMMENT '全量评分次数：评分状态从未评分变为已评分的累计次数'"
            ))
        print("已添加 full_rating_count 字段（INT NOT NULL DEFAULT 0）")
    finally:
        db.close()


if __name__ == "__main__":
    main()
