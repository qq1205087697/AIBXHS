# -*- coding: utf-8 -*-
"""按「补货建议-Asin」导出文件回填 Listing 时间字段（仅最新快照日）

口径（2026-12-07 用户确认）：
  - 子行 (asin, account, country) 匹配；父行 (summary_flag='是', asin, country) 匹配
  - 主字段：去时区后缀保留站点本地时间；多值取最早
  - *_raw：原始串（父行为顿号多值串，前端下拉展开）
  - 只更新最新快照日，其他列不动

用法：
  python scripts/backfill_listing_time.py --file "D:/.../xxx.xlsx" --dry-run
  python scripts/backfill_listing_time.py --file "D:/.../xxx.xlsx"
"""
import argparse
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pkgutil  # noqa: E402
import importlib  # noqa: E402
import models as _models_pkg  # noqa: E402

for _m in pkgutil.iter_modules(_models_pkg.__path__):
    importlib.import_module(f"models.{_m.name}")

import pandas as pd  # noqa: E402
from sqlalchemy import text  # noqa: E402

from database.database import SessionLocal  # noqa: E402
from services.inventory_service import parse_listing_date, parse_listing_datetime  # noqa: E402

BATCH = 500


def _clean_raw(v):
    if v is None:
        return None
    s = str(v).strip()
    return None if s.lower() in ("", "nan", "nat") else s


def _fetch_db_rows(db):
    latest = db.execute(text(
        "SELECT MAX(snapshot_date) FROM inventory_snapshots WHERE deleted_at IS NULL AND tenant_id=1"
    )).scalar()
    rows = db.execute(text(
        "SELECT id, asin, account, country, summary_flag FROM inventory_snapshots "
        "WHERE deleted_at IS NULL AND tenant_id=1 AND snapshot_date=:d"
    ), {"d": latest}).fetchall()
    return latest, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    df = pd.read_excel(args.file, usecols=[
        "欧洲/北美汇总行", "ASIN", "店铺", "国家（地区）", "首单时间", "Listing创建时间",
    ], dtype=str).fillna("")

    db = SessionLocal()
    latest, db_rows = _fetch_db_rows(db)
    print(f"最新快照日: {latest} | 库行数: {len(db_rows)} | 文件行数: {len(df)}")

    idx_child, idx_parent = {}, {}
    for rid, asin, account, country, sf in db_rows:
        if (sf or "") == "是":
            idx_parent.setdefault((asin or "", country or ""), rid)
        else:
            idx_child.setdefault((asin or "", account or "", country or ""), rid)

    updates, miss_parent = [], 0
    for _, r in df.iterrows():
        asin = str(r["ASIN"]).strip()
        account = str(r["店铺"]).strip()
        country = str(r["国家（地区）"]).strip()
        sf = str(r["欧洲/北美汇总行"]).strip()
        rid = idx_parent.get((asin, country)) if sf == "是" else idx_child.get((asin, account, country))
        if rid is None:
            if sf == "是":
                miss_parent += 1
            continue
        created_raw = _clean_raw(r["Listing创建时间"])
        first_raw = _clean_raw(r["首单时间"])
        updates.append((
            rid,
            parse_listing_datetime(created_raw),
            parse_listing_date(first_raw),
            created_raw,
            first_raw,
        ))

    print(f"可回填行: {len(updates)} | 父行未匹配: {miss_parent} | 未匹配合计: {len(df) - len(updates)}")
    print("空值情况: 创建时间为空 %d | 首单时间为空 %d" % (
        sum(1 for u in updates if u[1] is None),
        sum(1 for u in updates if u[2] is None),
    ))
    if args.dry_run:
        print("dry-run：未写入。样例：")
        for u in updates[:5]:
            print("  ", u)
        db.close()
        return

    done = 0
    for i in range(0, len(updates), BATCH):
        chunk = updates[i:i + BATCH]
        ids = [c[0] for c in chunk]
        params = {}
        c_dt, c_first, c_raw, c_fraw = [], [], [], []
        id_parts = []
        for j, (rid, dt, d, craw, fraw) in enumerate(chunk):
            p = f"id{j}"
            params[f"i{j}"] = rid
            params[f"c{j}"] = dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None
            params[f"f{j}"] = d.isoformat() if d else None
            params[f"cr{j}"] = craw
            params[f"fr{j}"] = fraw
            c_dt.append(f"WHEN :i{j} THEN :c{j}")
            c_first.append(f"WHEN :i{j} THEN :f{j}")
            c_raw.append(f"WHEN :i{j} THEN :cr{j}")
            c_fraw.append(f"WHEN :i{j} THEN :fr{j}")
            id_parts.append(f":i{j}")
        sql = (
            "UPDATE inventory_snapshots SET "
            f"listing_created_at = CASE id {' '.join(c_dt)} END, "
            f"listing_first_order_at = CASE id {' '.join(c_first)} END, "
            f"listing_created_raw = CASE id {' '.join(c_raw)} END, "
            f"listing_first_raw = CASE id {' '.join(c_fraw)} END, "
            "updated_at = NOW() "
            f"WHERE id IN ({', '.join(id_parts)})"
        )
        db.execute(text(sql), params)
        db.commit()
        done += len(chunk)
        if done % 5000 == 0 or done >= len(updates):
            print(f"  已回填 {done}/{len(updates)}")

    print("回填完成")
    db.close()


if __name__ == "__main__":
    main()
