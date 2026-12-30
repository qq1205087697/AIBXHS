# -*- coding: utf-8 -*-
"""迁移：product_page_info 表新增 eliminated 字段（淘汰标记）

淘汰条件：全量评分次数（full_rating_count）>= 2 且 总分（total_score）< 80。
字段取值：0=正常 1=已淘汰（自动标记）。前端"移除已淘汰"= 标记置 0 并清零
全量评分次数（次数归零后条件自然不满足，不会被自动重新标记）。

触发重算路径：①评分状态更新/竞品价格增删 ②全量评分流水线 traffic_score/
finalize_rating 环节。

执行：python backend/migrations/add_eliminated.py
幂等：字段已存在时跳过（存量回填仅在新建字段时执行）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from database.database import SessionLocal, engine


def _backfill():
    """存量回填：满足淘汰条件的记录标记为已淘汰"""
    db = SessionLocal()
    try:
        result = db.execute(text(
            "UPDATE product_page_info SET eliminated = 1 "
            "WHERE full_rating_count >= 2 AND total_score < 80"
        ))
        db.commit()
        print(f"存量回填完成：{result.rowcount} 条标记为已淘汰")
    finally:
        db.close()


def main():
    db = SessionLocal()
    try:
        exists = db.execute(text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'product_page_info' "
            "AND COLUMN_NAME = 'eliminated'"
        )).scalar()
        if exists:
            print("字段 eliminated 已存在，跳过")
            return
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE product_page_info ADD COLUMN eliminated "
                "TINYINT NOT NULL DEFAULT 0 COMMENT '淘汰标记 0=正常 1=已淘汰（全量评分次数>=2且总分<80，移除时次数清零）'"
            ))
        print("已添加 eliminated 字段（TINYINT NOT NULL DEFAULT 0）")
        _backfill()
    finally:
        db.close()


if __name__ == "__main__":
    main()
