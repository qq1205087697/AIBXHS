"""回填 ai_studio_projects.summary_json（幂等，可重复执行）。

背景：列表接口只读 summary_json，不反序列化完整 payload。但 upsert 曾经漏写这一列，
导致新保存的策划摘要是 NULL。本脚本按当前 `_build_project_summary` 的字段口径
重算全部未删除策划的摘要。

只写 summary_json 一列，不碰 payload / title / 任何业务列。
用法：
    python scripts/backfill_project_summary.py --dry-run   # 只统计
    python scripts/backfill_project_summary.py             # 执行
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from database.database import engine  # noqa: E402
from services.ai_studio_service import _build_project_summary  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    args = ap.parse_args()

    with engine.connect() as conn:
        print("DB:", conn.execute(text("SELECT DATABASE()")).scalar())
        rows = conn.execute(text(
            "SELECT id, client_id, summary_json, payload FROM ai_studio_projects "
            "WHERE deleted_at IS NULL ORDER BY id"
        )).all()
        print(f"待处理策划: {len(rows)} 条")

        updates = []
        for rid, cid, old_summary, payload in rows:
            try:
                data = json.loads(payload or "{}")
            except (TypeError, ValueError):
                print(f"  跳过 id={rid}（payload 非法 JSON）")
                continue
            if not isinstance(data, dict):
                continue
            new_summary = json.dumps(_build_project_summary(data), ensure_ascii=False)
            changed = (old_summary or "") != new_summary
            updates.append((rid, new_summary, changed))
            if args.dry_run:
                print(f"  id={rid} {cid[:14]:<14} {'需更新' if changed else '已最新'}"
                      f" | {new_summary[:110]}")

        need = sum(1 for _, _, c in updates if c)
        print(f"需要更新: {need} 条")
        if args.dry_run:
            print("dry-run：未写库")
            return 0

        if need:
            with engine.begin() as w:
                for rid, s, changed in updates:
                    if changed:
                        w.execute(
                            text("UPDATE ai_studio_projects SET summary_json = :s WHERE id = :i"),
                            {"s": s, "i": rid},
                        )
            print(f"已更新 {need} 条")

        with engine.connect() as c2:
            nulls = c2.execute(text(
                "SELECT COUNT(*) FROM ai_studio_projects WHERE deleted_at IS NULL AND summary_json IS NULL"
            )).scalar()
            print(f"校验：摘要仍为 NULL 的策划 = {nulls}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
