"""为店铺分组增加动态规则列 rule_type（如 all_amazon=自动包含全部 Amazon 店铺）"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymysql
from config import get_settings


def migrate():
    settings = get_settings()
    conn = pymysql.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database=settings.DB_NAME,
    )
    try:
        with conn.cursor() as cursor:
            cursor.execute("SHOW COLUMNS FROM store_groups LIKE 'rule_type'")
            if cursor.fetchone():
                print("[OK] store_groups.rule_type 列已存在，跳过")
                return
            cursor.execute(
                "ALTER TABLE store_groups ADD COLUMN rule_type VARCHAR(32) NULL "
                "COMMENT '动态分组规则：all_amazon=自动包含全部Amazon店铺' AFTER description"
            )
            conn.commit()
            print("[OK] 已添加 store_groups.rule_type 列")
    except Exception as e:
        print(f"[ERR] 迁移失败：{e}")
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
