# -*- coding: utf-8 -*-
"""迁移：考勤加班计算与角色加班费配置（幂等 DDL，仅加列/建表，不改历史数据）

perf_attendance 新增列（飞书考勤详情导入增强）：
  check_in          首次签到 HH:MM
  check_out         最后签退 HH:MM（加班计算依据）
  punches_json      全部打卡时段 JSON
  late_count        当天迟到次数
  missing_punch     是否漏卡/缺卡
  attendance_group  考勤组名称
  rule_text         考勤规则原文
  raw_json          飞书原始行 JSON 留痕

新表：
  oa_attendance_settings   考勤加班全局设置（每租户一行：下班起算时间/宽限/取整/休息日开关）
  oa_overtime_role_rules   角色加班费规则（每租户每角色：是否享有 + 元/小时单价）

执行：
    python backend/migrations/add_attendance_overtime.py
"""
import os
import sys

from sqlalchemy import text

# 引导 backend/ 到 sys.path（本文件位于 backend/migrations/ 下）
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from database.database import engine  # noqa: E402

_TABLE = "perf_attendance"

_COLUMNS = {
    "check_in": (
        "ALTER TABLE perf_attendance ADD COLUMN check_in VARCHAR(8) NULL "
        "COMMENT '首次签到 HH:MM'"
    ),
    "check_out": (
        "ALTER TABLE perf_attendance ADD COLUMN check_out VARCHAR(8) NULL "
        "COMMENT '最后签退 HH:MM（加班计算依据）'"
    ),
    "punches_json": (
        "ALTER TABLE perf_attendance ADD COLUMN punches_json TEXT NULL "
        "COMMENT '全部打卡时段 [{in,out,result}] JSON'"
    ),
    "late_count": (
        "ALTER TABLE perf_attendance ADD COLUMN late_count INT NOT NULL DEFAULT 0 "
        "COMMENT '迟到次数（当天）'"
    ),
    "missing_punch": (
        "ALTER TABLE perf_attendance ADD COLUMN missing_punch TINYINT NOT NULL DEFAULT 0 "
        "COMMENT '是否漏卡/缺卡 1是 0否'"
    ),
    "attendance_group": (
        "ALTER TABLE perf_attendance ADD COLUMN attendance_group VARCHAR(100) NULL "
        "COMMENT '考勤组名称'"
    ),
    "rule_text": (
        "ALTER TABLE perf_attendance ADD COLUMN rule_text VARCHAR(100) NULL "
        "COMMENT '考勤规则原文，如 09:00-18:30'"
    ),
    "raw_json": (
        "ALTER TABLE perf_attendance ADD COLUMN raw_json TEXT NULL "
        "COMMENT '飞书原始行 JSON（兜底留痕）'"
    ),
}

_CREATE_SETTINGS = """
CREATE TABLE IF NOT EXISTS oa_attendance_settings (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  off_work_time VARCHAR(8) NOT NULL DEFAULT '18:30' COMMENT '下班起算时间 HH:MM',
  grace_minutes INT NOT NULL DEFAULT 0 COMMENT '签退宽限分钟数',
  rounding VARCHAR(16) NOT NULL DEFAULT 'minute' COMMENT '取整方式 minute/floor30',
  count_rest_day TINYINT NOT NULL DEFAULT 0 COMMENT '是否计算休息日/节假日加班',
  updated_by VARCHAR(64) NULL COMMENT '最后修改人',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  UNIQUE KEY uk_ot_setting_tenant (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='考勤加班计算全局设置'
"""

_CREATE_ROLE_RULES = """
CREATE TABLE IF NOT EXISTS oa_overtime_role_rules (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  role_id INT NOT NULL COMMENT '角色ID（roles.id）',
  eligible TINYINT NOT NULL DEFAULT 0 COMMENT '是否享有加班费 1是 0否',
  hourly_rate DECIMAL(10,2) NULL COMMENT '加班费单价 元/小时',
  updated_by VARCHAR(64) NULL COMMENT '最后修改人',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  UNIQUE KEY uk_ot_role (tenant_id, role_id),
  KEY idx_ot_role_role (role_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色加班费规则'
"""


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

        conn.execute(text(_CREATE_SETTINGS))
        print("[ok] 表 oa_attendance_settings 就绪")
        conn.execute(text(_CREATE_ROLE_RULES))
        print("[ok] 表 oa_overtime_role_rules 就绪")

    print("迁移完成。")


if __name__ == "__main__":
    main()
