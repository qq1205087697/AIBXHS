# -*- coding: utf-8 -*-
"""迁移：开发机器人 ad_product_info 增加领星 Listing 导入来源列（幂等 DDL）

新增列：
  source              数据来源 legacy / lingxing
  lingxing_name_key   领星导入中文名归一化键（租户内同名幂等）
  lingxing_data       同中文名聚合 offers 快照 JSON（LONGTEXT）
新增索引：
  uk_adp_tenant_lx_name (tenant_id, lingxing_name_key) 唯一
  （InnoDB 唯一索引允许多个 NULL，历史行 lingxing_name_key 为 NULL 不受影响）

执行：
    python backend/migrations/add_lingxing_dev_import.py
"""
import os
import sys

from sqlalchemy import text

# 引导 backend/ 到 sys.path（本文件位于 backend/migrations/ 下）
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from database.database import engine  # noqa: E402

_COLUMNS = {
    "source": (
        "ALTER TABLE ad_product_info "
        "ADD COLUMN source VARCHAR(32) NOT NULL DEFAULT 'legacy' "
        "COMMENT '数据来源：legacy(历史/飞书/手工) / lingxing(领星Listing导入)'"
    ),
    "lingxing_name_key": (
        "ALTER TABLE ad_product_info "
        "ADD COLUMN lingxing_name_key VARCHAR(191) NULL "
        "COMMENT '领星导入中文名归一化键（租户内幂等去重，同名只生成一条）'"
    ),
    "lingxing_data": (
        "ALTER TABLE ad_product_info "
        "ADD COLUMN lingxing_data LONGTEXT NULL "
        "COMMENT '领星同中文名聚合 offers 快照 JSON（sid/MSKU/ASIN/价格/销量/库存等）'"
    ),
}

_UNIQUE_INDEX = "uk_adp_tenant_lx_name"


def _existing_columns(conn) -> set:
    rows = conn.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = 'ad_product_info'"
    )).fetchall()
    return {r[0] for r in rows}


def _existing_indexes(conn) -> set:
    rows = conn.execute(text(
        "SELECT DISTINCT index_name FROM information_schema.statistics "
        "WHERE table_schema = DATABASE() AND table_name = 'ad_product_info'"
    )).fetchall()
    return {r[0] for r in rows}


def migrate():
    with engine.begin() as conn:
        cols = _existing_columns(conn)
        for name, ddl in _COLUMNS.items():
            if name in cols:
                print(f"[SKIP] 列 ad_product_info.{name} 已存在")
            else:
                conn.execute(text(ddl))
                print(f"[OK] 新增列 ad_product_info.{name}")

        indexes = _existing_indexes(conn)
        if _UNIQUE_INDEX in indexes:
            print(f"[SKIP] 索引 {_UNIQUE_INDEX} 已存在")
        else:
            conn.execute(text(
                f"ALTER TABLE ad_product_info "
                f"ADD UNIQUE INDEX {_UNIQUE_INDEX} (tenant_id, lingxing_name_key)"
            ))
            print(f"[OK] 新增唯一索引 {_UNIQUE_INDEX}")


if __name__ == "__main__":
    migrate()
    print("迁移完成。")
