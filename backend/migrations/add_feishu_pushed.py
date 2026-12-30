# -*- coding: utf-8 -*-
"""迁移：product_page_info 表新增 feishu_pushed 字段（飞书推送标记）

用途：全量评分流水线 notify_feishu 阶段给未填竞品价格的待评分记录推送飞书，
该标记防止每周全量重复推送。手动「提交待评分队列」按钮入队时置 0，
流水线推送成功后置 1。

执行：python backend/migrations/add_feishu_pushed.py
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
            "AND COLUMN_NAME = 'feishu_pushed'"
        )).scalar()
        if exists:
            print("字段 feishu_pushed 已存在，跳过")
            return
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE product_page_info ADD COLUMN feishu_pushed "
                "INT NOT NULL DEFAULT 0 COMMENT '飞书推送标记 0=未推送 1=已推送'"
            ))
        print("已添加 feishu_pushed 字段（INT NOT NULL DEFAULT 0）")
    finally:
        db.close()


if __name__ == "__main__":
    main()
