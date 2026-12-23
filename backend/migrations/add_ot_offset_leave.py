# -*- coding: utf-8 -*-
"""迁移：考勤加班设置增加「加班抵扣请假时长」开关与参与抵扣假别（幂等 DDL，仅加列）

oa_attendance_settings 新增列：
  ot_offset_leave        是否允许用加班时长抵扣请假时长 1是 0否（默认关）
  ot_offset_leave_types  参与抵扣的请假类型，逗号分隔（默认 事假,病假）

执行：
    python backend/migrations/add_ot_offset_leave.py
"""
import os
import sys

from sqlalchemy import text

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from database.database import engine  # noqa: E402

_TABLE = "oa_attendance_settings"

_COLUMNS = {
    "ot_offset_leave": (
        "ALTER TABLE oa_attendance_settings ADD COLUMN ot_offset_leave "
        "TINYINT NOT NULL DEFAULT 0 COMMENT '是否允许加班时长抵扣请假时长 1是 0否'"
    ),
    "ot_offset_leave_types": (
        "ALTER TABLE oa_attendance_settings ADD COLUMN ot_offset_leave_types "
        "VARCHAR(100) NOT NULL DEFAULT '事假,病假' "
        "COMMENT '参与加班抵扣的请假类型，逗号分隔，如 事假,病假'"
    ),
}


def _existing_columns(conn) -> set:
    rows = conn.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = :t"
    ), {"t": _TABLE}).fetchall()
    return {r[0] for r in rows}


def main():
    with engine.begin() as conn:
        existing = _existing_columns(conn)
        for name, ddl in _COLUMNS.items():
            if name in existing:
                print(f"[skip] {_TABLE}.{name} 已存在")
                continue
            conn.execute(text(ddl))
            print(f"[ok] 新增列 {_TABLE}.{name}")
    print("迁移完成。")


if __name__ == "__main__":
    main()
