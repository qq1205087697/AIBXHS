"""给 ai_studio_tasks 增加 product_title 物化列（幂等，可重复执行）。

背景：商品筛选原来在前端从全量任务的 `category.productTitle` 现算。分页后前端只
持有当前页，必须下推到服务端；但标题只存在于 payload JSON 里，MySQL 5.7 无法为
TEXT 里的 JSON 建索引。因此把标题物化成独立列（与 is_favorite / aspect 同一做法）。

只新增列 + 索引 + 回填该列，不碰 payload 与任何业务列。
用法：
    python scripts/migrate_task_product_title.py --dry-run
    python scripts/migrate_task_product_title.py
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from database.database import engine  # noqa: E402

COLUMN = "product_title"
COLUMN_DDL = (
    "ALTER TABLE ai_studio_tasks ADD COLUMN product_title VARCHAR(255) NULL "
    "COMMENT '商品标题（从 category.productTitle 物化，用于服务端筛选）'"
)
INDEX = "idx_task_title_created"
INDEX_DDL = (
    "ALTER TABLE ai_studio_tasks ADD INDEX idx_task_title_created "
    "(tenant_id, product_title, created_at, id)"
)
TITLE_MAX = 255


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


def extract_title(payload_text) -> str:
    try:
        data = json.loads(payload_text or "{}")
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    cat = data.get("category")
    if not isinstance(cat, dict):
        return ""
    return str(cat.get("productTitle") or "").strip()[:TITLE_MAX]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    args = ap.parse_args()

    with engine.connect() as conn:
        print("DB:", conn.execute(text("SELECT DATABASE()")).scalar())
        has_col = column_exists(conn, "ai_studio_tasks", COLUMN)
        has_idx = index_exists(conn, "ai_studio_tasks", INDEX)
        print(f"列 {COLUMN} 存在: {has_col} | 索引 {INDEX} 存在: {has_idx}")

        rows = conn.execute(text(
            "SELECT id, payload FROM ai_studio_tasks ORDER BY id"
        )).all()
        # 含软删行：将来恢复软删记录时不能缺标题
        plan = []
        for rid, payload in rows:
            t = extract_title(payload)
            plan.append((rid, t))
        filled = sum(1 for _, t in plan if t)
        print(f"总行数: {len(plan)} | 可提取标题: {filled} | 无标题: {len(plan) - filled}")

        if args.dry_run:
            from collections import Counter
            cnt = Counter(t for _, t in plan if t)
            for k, v in cnt.most_common(10):
                print(f"   {k[:52]!r} -> {v}")
            print("dry-run：未写库")
            return 0

        if not has_col:
            with engine.begin() as w:
                w.execute(text(COLUMN_DDL))
            print(f"已新增列 {COLUMN}")
        else:
            print(f"列已存在，跳过 DDL")

        if not has_idx:
            with engine.begin() as w:
                w.execute(text(INDEX_DDL))
            print(f"已新增索引 {INDEX}")
        else:
            print(f"索引已存在，跳过")

        updated = 0
        with engine.begin() as w:
            for rid, t in plan:
                if not t:
                    continue
                w.execute(
                    text("UPDATE ai_studio_tasks SET product_title = :t WHERE id = :i"),
                    {"t": t, "i": rid},
                )
                updated += 1
        print(f"已回填 {updated} 行")

        with engine.connect() as c2:
            nulls = c2.execute(text(
                "SELECT COUNT(*) FROM ai_studio_tasks WHERE product_title IS NULL OR product_title = ''"
            )).scalar()
            total = c2.execute(text("SELECT COUNT(*) FROM ai_studio_tasks")).scalar()
            print(f"校验：有标题 {total - nulls} / {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
