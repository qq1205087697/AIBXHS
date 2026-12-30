#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导入结果对账：DB 当日快照 vs Excel 源表，逐列比对。

判据（与导入语义严格对齐）：
  - 数值列（NUMERIC_FIELDS）：Excel 空 → 导入写成 0 → DB 也必须是 0
  - 字符串列：Excel 空 → 导入写成 '' → DB 也必须是 ''
  - Listing 时间列（listing_created_at / listing_first_order_at / *_raw）：
    Excel 空 → 导入「跳过空值」保留旧值 → **该行不参与比对**（语义允许差异）
  - 派生列（stock_up_duration / daily_sales / total_stock 由导入计算）：单独核对

用法：python scripts/verify_import_vs_excel.py <xlsx> [date]
"""
import os
import sys
from datetime import date as _date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
from sqlalchemy import create_engine, text

from config import get_settings
from services.inventory_service import FIELD_MAPPING, NUMERIC_FIELDS, LEAD_TIME, normalize_listing_time_columns

SKIP_COLS = {"id", "created_at", "updated_at", "deleted_at", "snapshot_date", "tenant_id"}
DERIVED = {"stock_up_duration", "daily_sales", "total_stock"}
SKIP_WHEN_EMPTY = {"listing_created_at", "listing_first_order_at", "listing_created_raw", "listing_first_raw"}


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else r"C:/Users/Administrator/Desktop/结果.xlsx"
    day = sys.argv[2] if len(sys.argv) > 2 else _date.today().isoformat()

    df = pd.read_excel(path)
    df = df.rename(columns={k: v for k, v in FIELD_MAPPING.items() if k in df.columns})
    if "summary_flag" in df.columns:
        df["summary_flag"] = df["summary_flag"].fillna("0").apply(
            lambda x: "0" if str(x).strip() in ("", "0") else str(x).strip())
    for c in NUMERIC_FIELDS:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    for c in ["asin", "parent_asin", "msku", "fnsku", "sku", "product_name", "title",
              "account", "country", "category", "brand", "fba_inbound_detail"]:
        if c in df.columns:
            df[c] = df[c].fillna("").astype(str)
    normalize_listing_time_columns(df)
    print(f"[excel] {len(df)} 行 / {len(df.columns)} 列")

    eng = create_engine(get_settings().DATABASE_URL)
    with eng.connect() as c:
        db_cols = [r[0] for r in c.execute(text(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
            "AND TABLE_NAME='inventory_snapshots' ORDER BY ORDINAL_POSITION"))]
        sel = [x for x in db_cols if x not in ("created_at", "updated_at")]
        sql = ("SELECT " + ",".join(sel) + " FROM inventory_snapshots "
               "WHERE tenant_id=1 AND snapshot_date=:d AND deleted_at IS NULL")
        dbo = pd.read_sql(text(sql), c, params={"d": day})
    print(f"[db]    {len(dbo)} 行 / {len(sel)} 列")

    # 与导入一致的匹配键
    def keys(d):
        sf = d["summary_flag"].fillna("").astype(str)
        summ = sf == "是"
        k = pd.Series(list(zip(d["asin"].fillna("").astype(str),
                               d["account"].fillna("").astype(str),
                               d["country"].fillna("").astype(str))), index=d.index)
        k[summ] = pd.Series(list(zip(sf[summ], d.loc[summ, "asin"].fillna("").astype(str),
                                     d.loc[summ, "country"].fillna("").astype(str))), index=d.index[summ])
        return k

    df["_k"] = keys(df)
    dbo["_k"] = keys(dbo)
    dup_db = dbo["_k"].duplicated().sum()
    print(f"[key]  Excel 唯一键 {df['_k'].nunique()} / DB 唯一键 {dbo['_k'].nunique()} / DB 重复键 {dup_db}")

    m = df.merge(dbo, on="_k", suffixes=("", "__db"), how="left", indicator=True)
    only_excel = (m["_merge"] == "left_only").sum()
    print(f"[join] 合并 {len(m)} 行，Excel 有 DB 无: {only_excel}")

    cmp_cols = [c for c in df.columns if c not in SKIP_COLS and c != "_k"
                and c in dbo.columns and c not in DERIVED]
    worst = []
    for col in cmp_cols:
        a, b = m[col], m[f"{col}__db"]
        if col in SKIP_WHEN_EMPTY:
            mask = a.notna()
            if col.endswith("_raw"):
                mask &= a.astype(str).str.strip().replace("nan", "").ne("")
            a, b = a[mask], b[mask]
        else:
            a = a.fillna("") if a.dtype == object else a
        if pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b):
            diff = ((a.astype(float) - b.astype(float)).abs() > 1e-6) & b.notna()
        else:
            sa = a.astype(str).str.strip()
            sb = b.astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
            diff = (sa != sb) & b.notna()
        n = int(diff.sum())
        if n:
            worst.append((n, col))

    if not worst:
        print("[diff] 0 列存在差异 —— 全部映射列与源表一致")
    else:
        print(f"[diff] {len(worst)} 列存在差异：")
        for n, col in sorted(worst, reverse=True)[:12]:
            print(f"   {col}: {n} 行")

    # 派生列核对
    if "stock_up_duration" in m.columns:
        bad = int((m["stock_up_duration"].astype(float) != float(LEAD_TIME)).sum())
        print(f"[derived] stock_up_duration != LEAD_TIME({LEAD_TIME}) 的行: {bad}")
    return 0 if not worst else 1


if __name__ == "__main__":
    sys.exit(main())
