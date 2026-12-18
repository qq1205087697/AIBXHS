"""给 ai_studio_tasks 增加 product_name 物化列（幂等，可重复执行）。

背景：图片工作台「我的任务」筛选与同一产品归套从商品标题（productTitle）切换到
产品名称（productName）。产品名称只存在于任务 payload JSON 的
`category.productName` 里，分页后必须下推到 SQL；MySQL 5.7 无法为 TEXT 里的
JSON 建索引，因此物化成独立列（与 product_title 同一做法）。

兼容旧数据：新列优先取 payload.category.productName；旧任务没有该字段时
回退已有 product_title 列（或 payload.category.productTitle）。

只新增列 + 索引 + 回填该列，不碰 payload 与任何业务列。
用法：
    python scripts/migrate_task_product_name.py --dry-run
    python scripts/migrate_task_product_name.py
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import text  # noqa: E402

from database.database import engine  # noqa: E402

COLUMN = "product_name"
COLUMN_DDL = (
    "ALTER TABLE ai_studio_tasks ADD COLUMN product_name VARCHAR(255) NULL "
    "COMMENT '产品名称（category.productName 物化列，旧数据回退 product_title）'"
)
INDEX = "idx_task_name_created"
INDEX_DDL = (
    "ALTER TABLE ai_studio_tasks ADD INDEX idx_task_name_created "
    "(tenant_id, product_name, created_at, id)"
)
NAME_MAX = 255


def column_exists(conn, table: str, column: str) -> bool:
    n = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = :t AND column_name = :c"
    ), {"t": table, "c": column}).scalar()
    return bool(n)


def index_exists(conn, table: str, index: str) -> bool:
    n = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.statistics "
        "WHERE table_schema = DATABASE() AND table_name = :t AND index_name = :i"
    ), {"t": table, "i": index}).scalar()
    return bool(n)


def extract_name(payload_text, legacy_title=None) -> str:
    """产品名称：payload.category.productName 优先，否则回退商品标题。

    注意区分「字段存在且为空串」（新前端显式表示的未识别产品，保留空串）
    与「字段不存在」（旧任务，回退 product_title / 现有列）。
    """
    try:
        data = json.loads(payload_text or "{}")
    except (TypeError, ValueError):
        data = {}
    if isinstance(data, dict):
        cat = data.get("category")
        if isinstance(cat, dict) and "productName" in cat:
            return str(cat.get("productName") or "").strip()[:NAME_MAX]
        if isinstance(cat, dict):
            title = str(cat.get("productTitle") or "").strip()
            if title:
                return title[:NAME_MAX]
    fallback = str(legacy_title or "").strip()
    return fallback[:NAME_MAX]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    args = ap.parse_args()

    with engine.connect() as conn:
        print("DB:", conn.execute(text("SELECT DATABASE()")).scalar())
        has_col = column_exists(conn, "ai_studio_tasks", COLUMN)
        has_idx = index_exists(conn, "ai_studio_tasks", INDEX)
        has_title_col = column_exists(conn, "ai_studio_tasks", "product_title")
        print(
            f"列 {COLUMN} 存在: {has_col} | 索引 {INDEX} 存在: {has_idx} "
            f"| 旧列 product_title 存在: {has_title_col}"
        )

        title_select = "product_title" if has_title_col else "NULL AS product_title"
        rows = conn.execute(text(
            f"SELECT id, payload, {title_select} FROM ai_studio_tasks ORDER BY id"
        )).all()
        # 含软删行：将来恢复软删记录时不能缺产品名称
        plan = []
        for rid, payload, legacy_title in rows:
            name = extract_name(payload, legacy_title)
            plan.append((rid, name))
        filled = sum(1 for _, n in plan if n)
        print(f"总行数: {len(plan)} | 可提取产品名称: {filled} | 无产品名称: {len(plan) - filled}")

        if args.dry_run:
            from collections import Counter
            cnt = Counter(n for _, n in plan if n)
            for k, v in cnt.most_common(10):
                print(f"   {k[:52]!r} -> {v}")
            print("dry-run：未写库")
            return 0

    # 读连接必须先释放：conn 里 SELECT 会持有 ai_studio_tasks 的元数据锁，
    # 同一个脚本再执行 ALTER TABLE 会被自己阻塞直到 Lock wait timeout。
    if not has_col:
        with engine.begin() as w:
            w.execute(text(COLUMN_DDL))
        print(f"已新增列 {COLUMN}")
    else:
        print("列已存在，跳过 DDL")

    if not has_idx:
        with engine.begin() as w:
            w.execute(text(INDEX_DDL))
        print(f"已新增索引 {INDEX}")
    else:
        print("索引已存在，跳过")

    updated = 0
    with engine.begin() as w:
        for rid, name in plan:
            # 含空串：显式未识别产品也要覆盖旧值，保证重复执行结果收敛
            w.execute(
                text("UPDATE ai_studio_tasks SET product_name = :n WHERE id = :i"),
                {"n": name, "i": rid},
            )
            if name:
                updated += 1
    print(f"已回填 {updated} 行（另有 {len(plan) - updated} 行为未识别产品）")

    with engine.connect() as c2:
        nulls = c2.execute(text(
            "SELECT COUNT(*) FROM ai_studio_tasks WHERE product_name IS NULL OR product_name = ''"
        )).scalar()
        total = c2.execute(text("SELECT COUNT(*) FROM ai_studio_tasks")).scalar()
        print(f"校验：有产品名称 {total - nulls} / {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
