"""店铺分组多对多改造：
1. store_group_stores：店铺可在多个分组（stores.group_id 仍为原主分组，附加分组放这里）
2. store_group_users：分组独立人员名单（与 user_stores 店铺权限解耦，分配人员不再覆盖店铺权限）

同时把现有分组由 user_stores 派生的人员回填到 store_group_users。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymysql
from config import get_settings


DDL_STORES = """
CREATE TABLE IF NOT EXISTS `store_group_stores` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `tenant_id` int(11) NOT NULL DEFAULT 1,
  `group_id` int(11) NOT NULL,
  `store_id` int(11) NOT NULL,
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_group_store` (`group_id`,`store_id`),
  KEY `idx_sgs_tenant` (`tenant_id`),
  KEY `idx_sgs_store` (`store_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='店铺分组附加成员（多分组）'
"""

DDL_USERS = """
CREATE TABLE IF NOT EXISTS `store_group_users` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `tenant_id` int(11) NOT NULL DEFAULT 1,
  `group_id` int(11) NOT NULL,
  `user_id` int(11) NOT NULL,
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_group_user` (`group_id`,`user_id`),
  KEY `idx_sgu_tenant` (`tenant_id`),
  KEY `idx_sgu_user` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='店铺分组人员名单'
"""


def migrate():
    settings = get_settings()
    conn = pymysql.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database=settings.DB_NAME,
        charset="utf8mb4",
    )
    try:
        with conn.cursor() as cursor:
            cursor.execute(DDL_STORES)
            cursor.execute(DDL_USERS)
            conn.commit()
            print("[OK] store_group_stores / store_group_users 表已就绪")

            cursor.execute("SELECT COUNT(*) FROM store_group_users")
            existing = cursor.fetchone()[0]
            if existing > 0:
                print(f"[OK] store_group_users 已有 {existing} 条，跳过回填")
                return

            cursor.execute("""
                INSERT IGNORE INTO store_group_users (tenant_id, group_id, user_id)
                SELECT DISTINCT sg.tenant_id, sg.id, us.user_id
                FROM store_groups sg
                INNER JOIN stores s ON s.group_id = sg.id AND s.deleted_at IS NULL
                INNER JOIN user_stores us ON us.store_id = s.id AND us.tenant_id = sg.tenant_id
                INNER JOIN users u ON u.id = us.user_id AND u.deleted_at IS NULL
                WHERE sg.tenant_id = 1 AND sg.deleted_at IS NULL
            """)
            n = cursor.rowcount
            conn.commit()
            print(f"[OK] 已从 user_stores 回填分组人员 {n} 条")
    except Exception as e:
        print(f"[ERR] 迁移失败：{e}")
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
