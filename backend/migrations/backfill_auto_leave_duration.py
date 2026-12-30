# -*- coding: utf-8 -*-
"""回填：考勤晚到自动生成的请假单 → oa_leave_ext 请假时长（0.5 小时单位）

背景：考勤 Excel 导入时，晚到 3 小时以内的异常会自动生成「事假」请假单，
但旧版本没有写时长扩展（oa_leave_ext），导出考勤加班表时只能按 8h/天兜底，
导致这些单日晚到请假的「请假时长(小时)」全部显示 8。

本脚本对所有 reason LIKE '考勤晚到自动生成%' 且没有 oa_leave_ext 行的请假单：
  时长 = 签到时间 − 09:00，四舍五入到最近的 0.5 小时（最小 0.5），单位「小时」，
  并写 start_at=请假日期 09:00、end_at=请假日期 签到时间。
已有 oa_leave_ext 的单据一律跳过（不覆盖人工修正过的时长）。幂等，可重复执行。

执行：
    python backend/migrations/backfill_auto_leave_duration.py
"""
import os
import re
import sys
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import text

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from database.database import engine  # noqa: E402

_CIN_RE = re.compile(r"签到\s*(\d{1,2}):(\d{2})")

_ENSURE_EXT_DDL = (
    """
    CREATE TABLE IF NOT EXISTS oa_leave_ext (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      leave_id INT NOT NULL COMMENT '关联 oa_leave_requests.id',
      username VARCHAR(100) NOT NULL,
      duration DECIMAL(8,1) NOT NULL DEFAULT 0 COMMENT '时长数值',
      unit VARCHAR(10) NOT NULL DEFAULT '小时' COMMENT '小时/天',
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uk_leave_ext (leave_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='请假时长扩展'
    """,
)


def _round_half(x: float) -> float:
    # 舍入到最近的 0.5 的倍数（quantize(0.5) 只保留 1 位小数，不能用于 0.5 倍数取整）
    v = Decimal(str(float(x or 0)))
    return float((v * 2).quantize(Decimal("1"), rounding=ROUND_HALF_UP) / 2)


def _hours_from_reason(reason: str):
    m = _CIN_RE.search(reason or "")
    if not m:
        return None, None
    hh, mm = int(m.group(1)), int(m.group(2))
    cin = f"{hh:02d}:{mm:02d}"
    minutes = hh * 60 + mm - 9 * 60
    if minutes <= 0:
        return cin, None
    return cin, max(0.5, _round_half(minutes / 60.0))


def main():
    with engine.begin() as conn:
        for ddl in _ENSURE_EXT_DDL:
            conn.execute(text(ddl))
        for col, ddl in (
            ("start_at", "ALTER TABLE oa_leave_ext ADD COLUMN start_at VARCHAR(30) NULL COMMENT '开始时间 YYYY-MM-DD HH:mm'"),
            ("end_at", "ALTER TABLE oa_leave_ext ADD COLUMN end_at VARCHAR(30) NULL COMMENT '结束时间 YYYY-MM-DD HH:mm'"),
        ):
            exists = conn.execute(text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = 'oa_leave_ext' AND column_name = :c"
            ), {"c": col}).fetchone()
            if not exists:
                conn.execute(text(ddl))
                print(f"[ok] oa_leave_ext 新增列 {col}")

        rows = conn.execute(text(
            "SELECT id, tenant_id, username, start_date, reason FROM oa_leave_requests "
            "WHERE deleted_at IS NULL AND reason LIKE '考勤晚到自动生成%' "
            "ORDER BY id"
        )).mappings().all()
        print(f"自动晚到请假单共 {len(rows)} 张，开始检查时长扩展…")

        inserted = skipped_existing = skipped_parse = 0
        for r in rows:
            lid = r["id"]
            has_ext = conn.execute(text(
                "SELECT 1 FROM oa_leave_ext WHERE leave_id = :i"), {"i": lid}).first()
            if has_ext:
                skipped_existing += 1
                continue
            cin, hours = _hours_from_reason(r["reason"] or "")
            if not cin or hours is None:
                skipped_parse += 1
                print(f"  [skip] id={lid} 无法从事由解析有效晚到时长：{r['reason']}")
                continue
            dstr = str(r["start_date"])[:10]
            conn.execute(text(
                "INSERT INTO oa_leave_ext (tenant_id, leave_id, username, duration, unit, start_at, end_at) "
                "VALUES (:t, :i, :u, :d, '小时', :sa, :ea)"
            ), {
                "t": r["tenant_id"] or 0, "i": lid, "u": r["username"] or "",
                "d": hours, "sa": f"{dstr} 09:00", "ea": f"{dstr} {cin}",
            })
            inserted += 1
            print(f"  [backfill] leave_id={lid} {r['username']} {dstr} 签到{cin} -> {hours}h")

    print(f"回填完成：新写入 {inserted} 张，已有时长跳过 {skipped_existing} 张，无法解析 {skipped_parse} 张。")


if __name__ == "__main__":
    main()
