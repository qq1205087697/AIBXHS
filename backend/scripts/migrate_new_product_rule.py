# -*- coding: utf-8 -*-
"""新品规则 v2 所需字段（幂等 DDL）

规则（2026-12-07 用户拍板）：
  - Listing 首单时间在 3 个自然月内 → 新品，**销量不参与评级，一律 D**
  - Listing 首单时间为空 → 无法锚定上架时间，常驻 D
  - 德/法/意/西 合并行按四国**最早**首单时间计算

新增列：
  product_sales_grades.is_new_product       TINYINT(1) NOT NULL DEFAULT 0
  grade_pool_rows.listing_first_order_at    DATE NULL
  grade_pool_rows.is_new                    TINYINT NOT NULL DEFAULT 0
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from database.database import engine  # noqa: E402

SPECS = [
    ("product_sales_grades", "is_new_product",
     "TINYINT(1) NOT NULL DEFAULT 0 COMMENT '新品（上架≤3个月，强制D）'"),
    ("grade_pool_rows", "listing_first_order_at",
     "DATE NULL COMMENT 'Listing首单时间（合并行=四国最早）'"),
    ("grade_pool_rows", "is_new",
     "TINYINT NOT NULL DEFAULT 0 COMMENT '新品标记（上架≤3个月，强制D）1/0'"),
]


def main():
    with engine.begin() as conn:
        for table, column, ddl in SPECS:
            exists = conn.execute(text(
                "SELECT COUNT(*) FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
            ), {"t": table, "c": column}).scalar()
            if exists:
                print(f"跳过 {table}.{column}（已存在）")
                continue
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            print(f"新增 {table}.{column}")


if __name__ == "__main__":
    main()
