#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导入前后对账快照：对 inventory_snapshots 当日数据取逐行全列 sha256。

用法：python scripts/ab_snapshot.py <label> [date]
输出：.workbuddy/ab_<label>_<date>.json（rows / sha256 / 列清单），并打印摘要。
"""
import hashlib
import json
import os
import sys
from datetime import date as _date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine, text

from config import get_settings

WORKSPACE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    label = sys.argv[1] if len(sys.argv) > 1 else "snap"
    day = sys.argv[2] if len(sys.argv) > 2 else _date.today().isoformat()

    eng = create_engine(get_settings().DATABASE_URL)
    with eng.connect() as c:
        cols = [r[0] for r in c.execute(text(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='inventory_snapshots' ORDER BY ORDINAL_POSITION"
        ))]
        sql = "SELECT " + ",".join(cols) + " FROM inventory_snapshots WHERE tenant_id=1 AND snapshot_date=%s ORDER BY id"
        rows, h = 0, hashlib.sha256()
        for r in c.exec_driver_sql(sql, (day,)):
            rows += 1
            h.update(("|".join("" if v is None else str(v) for v in r)).encode("utf-8"))
            h.update(b"\n")
        inbound = c.execute(text("SELECT COUNT(*) FROM inbound_shipment_details WHERE deleted_at IS NULL")).scalar()
        replen = c.execute(text("SELECT COUNT(*) FROM replenishment_decisions WHERE snapshot_date=:d"), {"d": day}).scalar()

    out = {"label": label, "date": day, "tenant": 1, "rows": rows, "cols": cols,
           "sha256": h.hexdigest(), "inbound_alive": inbound, "replen": replen}
    path = os.path.join(WORKSPACE, ".workbuddy", f"ab_{label}_{day}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print(f"[{label}] rows={rows} cols={len(cols)} sha256={out['sha256'][:16]} inbound={inbound} replen={replen}")
    print(f"  -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
