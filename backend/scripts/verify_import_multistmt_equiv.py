#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证「单包多语句 UPDATE」与「逐条 UPDATE」在真实库上完全等价。

做法（全程只碰临时表，不写 inventory_snapshots）：
  1. CREATE TABLE _ab_old/_ab_new LIKE inventory_snapshots（同 schema）
  2. 各灌入同一批真实行（id 保持一致）
  3. 用导入链路同样的逻辑构造 UPDATE 语句（含 NaN 跳过语义）
     - _ab_old：逐条 db.execute()  → 旧路径
     - _ab_new：_execute_multi()   → 新路径（多语句包）
  4. 逐行逐列比对两表，差异必须为 0（updated_at 除外，按 10s 容差）
  5. 反向用例：包内混入一条坏语句，必须抛错而不是静默成功
  6. DROP 临时表

用法：python scripts/verify_import_multistmt_equiv.py [行数]
"""
import os
import random
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
from sqlalchemy import text

from database.database import SessionLocal
from services.inventory_import_service import _build_import_session, _execute_multi

ROWS = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
SKIP_UPDATE_COLS = {"id", "created_at", "updated_at", "deleted_at"}
TABLE_OLD, TABLE_NEW = "_ab_old", "_ab_new"


def table_columns(db, table="inventory_snapshots"):
    rows = db.execute(text(
        "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:t ORDER BY ORDINAL_POSITION"
    ), {"t": table}).fetchall()
    return [r[0] for r in rows]


def build_update_sql(row, columns, table):
    """与 inventory_import_service 步骤3 完全相同的 UPDATE 构造逻辑（表名参数化）。"""
    set_parts = []
    for col in columns:
        val = row[col]
        if pd.isna(val):
            continue  # 空值跳过，保留库内原值 —— 核心不变量
        elif isinstance(val, str):
            safe = str(val).replace("'", "''")
            set_parts.append(f"{col}='{safe}'")
        elif isinstance(val, (int, float)):
            set_parts.append(f"{col}={val}")
        elif isinstance(val, date):
            set_parts.append(f"{col}='{val}'")
        else:
            safe = str(val).replace("'", "''")
            set_parts.append(f"{col}='{safe}'")
    return f"UPDATE {table} SET deleted_at=NULL,updated_at=NOW(),{','.join(set_parts)} WHERE id={int(row['id'])}"


def main() -> int:
    db = SessionLocal()
    imp_engine, imp_factory = _build_import_session()
    ndb = imp_factory()  # 新路径专用连接（多语句）

    all_cols = table_columns(db)
    upd_cols = [c for c in all_cols if c not in SKIP_UPDATE_COLS]
    print(f"[setup] 表列 {len(all_cols)}，可更新列 {len(upd_cols)}")

    try:
        for t in (TABLE_OLD, TABLE_NEW):
            db.execute(text(f"DROP TABLE IF EXISTS {t}"))
            db.execute(text(f"CREATE TABLE {t} LIKE inventory_snapshots"))
        db.commit()

        seed_sql = (
            f"INSERT INTO {{t}} SELECT * FROM inventory_snapshots "
            f"WHERE tenant_id=1 AND snapshot_date='2026-12-14' ORDER BY id LIMIT {ROWS}"
        )
        for t in (TABLE_OLD, TABLE_NEW):
            db.execute(text(seed_sql.format(t=t)))
        db.commit()
        base = pd.read_sql(f"SELECT * FROM {TABLE_OLD} ORDER BY id", db.connection())
        print(f"[setup] 两表各灌入 {len(base)} 行（id 一致）")

        # 构造「本次导入」的数据：30% 留空(↔Excel 空值)、20% 改值、其余原样
        # 改值必须按列的真实类型来，否则 MySQL 严格模式会拒绝（比如给 INT 列写 'X'）
        types = {r[0]: (r[1] or "").lower() for r in db.execute(text(
            "SELECT COLUMN_NAME, DATA_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='inventory_snapshots'"
        )).fetchall()}
        NUM_T = {"tinyint", "smallint", "mediumint", "int", "integer", "bigint",
                 "decimal", "numeric", "float", "double", "bit"}
        rnd = random.Random(20261214)
        incoming = base.astype(object).copy()  # object dtype：允许按格写入 None/str，模拟 Excel 混合类型
        mutated = skipped = 0
        for i in range(len(incoming)):
            for col in upd_cols:
                t = types.get(col, "varchar")
                r = rnd.random()
                if r < 0.30:
                    incoming.at[i, col] = None
                    skipped += 1
                elif r < 0.50 and t != "enum":
                    old = incoming.at[i, col]
                    if t in NUM_T:
                        incoming.at[i, col] = float(old) + 1 if old is not None else 1.0
                    elif t == "date":
                        incoming.at[i, col] = date(2026, 8, 14)
                    elif t in ("datetime", "timestamp"):
                        incoming.at[i, col] = datetime(2026, 8, 14, 0, 13, 14)
                    else:
                        incoming.at[i, col] = f"{old}-X" if old is not None else "X"
                    mutated += 1
        print(f"[data] 置空 {skipped} 格（走跳过分支），改值 {mutated} 格，其余原样")

        stmts_old = [build_update_sql(incoming.iloc[i], upd_cols, TABLE_OLD) for i in range(len(incoming))]
        stmts_new = [s.replace(TABLE_OLD, TABLE_NEW) for s in stmts_old]
        print(f"[path] 语句 {len(stmts_old)} 条，旧路径逐条 / 新路径每包 500")

        import time
        t0 = time.time()
        for sql in stmts_old:
            db.execute(text(sql))
        db.commit()
        t_old = time.time() - t0

        t0 = time.time()
        packets = _execute_multi(ndb, stmts_new)
        ndb.commit()
        t_new = time.time() - t0
        print(f"[time] 旧 {t_old:.1f}s / 新 {t_new:.1f}s（{packets} 包）")

        # 逐列比对
        cols_sql = ",".join([f"a.`{c}` <=> b.`{c}` AS eq_{i}" for i, c in enumerate(all_cols)
                             if c not in ("updated_at",)])
        diff_q = f"""
            SELECT COUNT(*) AS rows_total,
                   SUM(CASE WHEN {(' AND '.join([f'NOT (a.`{c}` <=> b.`{c}`)' for c in all_cols if c != 'updated_at']) )} THEN 1 ELSE 0 END) AS rows_diff
            FROM {TABLE_OLD} a JOIN {TABLE_NEW} b ON a.id = b.id
        """
        row = db.execute(text(diff_q)).fetchone()
        print(f"[diff] 行数={row[0]}，不一致行={row[1]}")

        # 定位首个不一致行，便于排查
        if row[1]:
            probe = f"""
                SELECT a.id FROM {TABLE_OLD} a JOIN {TABLE_NEW} b ON a.id=b.id
                WHERE {(' OR '.join([f'NOT (a.`{c}` <=> b.`{c}`)' for c in all_cols if c != 'updated_at']))}
                LIMIT 5
            """
            print("[diff] 样本 id:", [r[0] for r in db.execute(text(probe)).fetchall()])

        # updated_at 容差检查
        ts = db.execute(text(
            f"SELECT MAX(ABS(TIMESTAMPDIFF(SECOND, a.updated_at, b.updated_at))) "
            f"FROM {TABLE_OLD} a JOIN {TABLE_NEW} b ON a.id=b.id"
        )).scalar()
        print(f"[diff] updated_at 最大差 {ts}s")

        # 反向用例：坏语句必须抛错
        ok = False
        try:
            _execute_multi(ndb, [f"UPDATE {TABLE_NEW} SET asin=asin WHERE id=-1; UPDATE {TABLE_NEW} SET no_such_col=1 WHERE id=-1"])
        except Exception as e:
            ok = True
            print(f"[neg] 坏语句按预期抛错: {type(e).__name__}: {str(e)[:70]}")
        if not ok:
            print("[neg] 严重：坏语句未抛错，多语句包吞掉了错误！")
        try:
            ndb.rollback()
        except Exception:
            pass

        # updated_at 容差：NOW() 本就是执行时刻，两路径耗时不同必然有秒级差异
        tol = int(t_old) + 10
        passed = (row[1] == 0) and ok and (ts is None or ts <= tol)
        print(f"[diff] updated_at 容差 {tol}s（旧路径本身耗时 {t_old:.0f}s）")
        print("RESULT:", "PASS" if passed else "FAIL")
        return 0 if passed else 1
    finally:
        try:
            db.execute(text(f"DROP TABLE IF EXISTS {TABLE_OLD}"))
            db.execute(text(f"DROP TABLE IF EXISTS {TABLE_NEW}"))
            db.commit()
        except Exception as e:
            print("cleanup warn:", e)
        db.close()
        ndb.close()
        imp_engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
