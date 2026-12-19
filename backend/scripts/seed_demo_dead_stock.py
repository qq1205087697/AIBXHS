# -*- coding: utf-8 -*-
"""为正式库中的演示租户（tenant_id=6，用户 demo）播种「呆滞库存」演示数据。

呆滞库存页面展示「呆滞库存待分配」列表（inventory_unallocated_items，status='pending'），
来源为盘存文件中无法匹配产品编码的行。本脚本直接播种若干条待分配记录，
产品名称与 demo 租户已有配件产品（钢化膜套装 / 手机支架硅胶垫片等）名称相似，
便于演示「分配呆滞库存」弹窗的产品搜索与分配入库流程。

安全约束：只 INSERT tenant_id=6 的数据，不改不删任何现有行；
以 notes LIKE '%演示%' 为幂等标记，已有演示记录时整体跳过（可重复执行）。

用法：
    python scripts/seed_demo_dead_stock.py            # 预览将要写入的数据
    python scripts/seed_demo_dead_stock.py --apply    # 实际写库
"""
import argparse
import os
import sys
from datetime import datetime, timedelta

import pymysql

DB_HOST = os.getenv("DB_HOST", "115.190.250.14")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "bxhs_ai_assistance")
DB_PASSWORD = os.getenv("DB_PASSWORD", "bxhsaiRoot@123")
DB_NAME = os.getenv("DB_NAME", "bxhs_ai_assistance")

TENANT_ID = 6

# (产品名称, 数量, 仓库, 备注) —— 名称与租户内配件产品相似，方便演示分配搜索
DEMO_ROWS = [
    ("钢化膜套装（散件，无编码）", 120, "深圳仓", "10月盘存多出，演示：待分配"),
    ("钢化膜套装 9H（无编码）", 45, "东莞仓", "退货拆包散件，演示：待分配"),
    ("手机支架硅胶垫片（无编码）", 300, "深圳仓", "供应商多发货，演示：待分配"),
    ("磁吸充电器底座配件（无编码）", 26, "东莞仓", "旧款清仓剩余，演示：待分配"),
    ("编织数据线（散装无编码）", 88, "深圳仓", "包装破损退回，演示：待分配"),
]


def q1(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchone()


def preview(cur):
    print(f"目标库: {DB_HOST}:{DB_PORT}/{DB_NAME}  租户: {TENANT_ID}")
    exists = q1(cur, "SELECT COUNT(*) FROM inventory_unallocated_items "
                     "WHERE tenant_id=%s AND notes LIKE '%%演示%%' AND deleted_at IS NULL",
                (TENANT_ID,))[0]
    print(f"现有演示记录行数: {exists}（>0 时跳过播种）")
    print("\n将写入呆滞库存待分配记录:")
    for name, qty, wh, notes in DEMO_ROWS:
        print(f"  {name}  数量={qty}  仓库={wh}")


def apply(conn, cur):
    exists = q1(cur, "SELECT COUNT(*) FROM inventory_unallocated_items "
                     "WHERE tenant_id=%s AND notes LIKE '%%演示%%' AND deleted_at IS NULL",
                (TENANT_ID,))[0]
    if exists:
        print(f"租户 {TENANT_ID} 已有 {exists} 条演示记录，跳过播种（幂等）")
        return

    now = datetime.now()
    base = now - timedelta(days=3)
    for i, (name, qty, wh, notes) in enumerate(DEMO_ROWS):
        created = base + timedelta(hours=i * 5)
        cur.execute(
            "INSERT INTO inventory_unallocated_items "
            "(tenant_id, product_name, quantity, warehouse, notes, status, created_at, updated_at) "
            "VALUES (%s,%s,%s,%s,%s,'pending',%s,%s)",
            (TENANT_ID, name, qty, wh, notes, created, created),
        )
        print(f"  ✓ id={cur.lastrowid} {name} 数量={qty} {wh}")

    conn.commit()
    print("✅ 呆滞库存演示数据播种完成")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际写库（默认仅预览）")
    args = ap.parse_args()

    conn = pymysql.connect(host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASSWORD,
                           database=DB_NAME, charset="utf8mb4", autocommit=False)
    cur = conn.cursor()
    try:
        if args.apply:
            apply(conn, cur)
        else:
            preview(cur)
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
