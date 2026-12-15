# -*- coding: utf-8 -*-
"""inventory_snapshots 新增 Listing 时间字段（幂等 DDL）

字段（2026-12-07 用户需求）：
  listing_created_at      DATETIME  Listing创建时间（站点本地时间，去时区后缀）
  listing_first_order_at  DATE      Listing首单时间（用于锚定上架时间）
  listing_created_raw     TEXT      创建时间原始串（辅助：父行多值顿号串，前端下拉展开）
  listing_first_raw       TEXT      首单时间原始串（辅助）

口径：
  - 子行 = 该行自身的值；父汇总行 = 多值中的最早值（原始多值存 *_raw）
  - 导入时由 FIELD_MAPPING（"Listing创建时间"/"首单时间"）+ parse_listing_* 归一化

用法：python scripts/migrate_listing_time_fields.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from database.database import engine  # noqa: E402

COLUMNS = {
    "listing_created_at": "DATETIME NULL COMMENT 'Listing创建时间（站点本地时间）'",
    "listing_first_order_at": "DATE NULL COMMENT 'Listing首单时间（用于锚定上架时间）'",
    "listing_created_raw": "TEXT NULL COMMENT 'Listing创建时间原始串（辅助：父行多值顿号串）'",
    "listing_first_raw": "TEXT NULL COMMENT 'Listing首单时间原始串（辅助：父行多值顿号串）'",
}


def main():
    with engine.begin() as conn:
        existing = {r[0] for r in conn.execute(text(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'inventory_snapshots'"
        ))}
        added = []
        for name, ddl in COLUMNS.items():
            if name in existing:
                continue
            conn.execute(text(f"ALTER TABLE inventory_snapshots ADD COLUMN {name} {ddl}"))
            added.append(name)
        print(f"inventory_snapshots 新增列: {added or '无（已是目标结构）'}")


if __name__ == "__main__":
    main()
