"""迁移脚本：图片工作台分页改造 P1（列 / 索引 / 摘要回填）

背景：工作台历史记录改「服务端筛选 + keyset 游标分页」。需要三样基础设施：
  1) ai_studio_tasks 补两个筛选列：is_favorite（收藏）、aspect（画幅）
     —— 二者原本只存在于 payload JSON 里，无法下推到 SQL 过滤
  2) 四个覆盖索引，支撑 (created_at,id) 游标分页 + status/workflow/product_code 过滤
  3) ai_studio_projects 补 summary_json：列表只读摘要，不再反序列化 9.5KB 完整 payload

幂等：
  - 列：information_schema.columns 判断，存在则跳过
  - 索引：information_schema.statistics 判断同名索引，存在则跳过
  - 回填：只写新增列（is_favorite / aspect / summary_json），不碰 payload 与任何业务列，
          可重复执行（结果收敛）
回滚：
  ALTER TABLE ai_studio_tasks DROP COLUMN is_favorite, DROP COLUMN aspect;
  ALTER TABLE ai_studio_projects DROP COLUMN summary_json;
  DROP INDEX idx_task_scope_created ON ai_studio_tasks; （其余三个同理）
  回滚只丢派生数据，payload 仍是唯一真源，前端行为不受影响。

用法：
    cd backend && python scripts/migrate_ai_studio_paging.py --dry-run   # 只打印将要做什么
    cd backend && python scripts/migrate_ai_studio_paging.py             # 实际执行
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import text  # noqa: E402

from database.database import engine  # noqa: E402

# 与前端 lib/taskHistory.ts 的 getTaskAspect 保持完全一致
SIZE_RE = re.compile(r"^\s*(\d+)\s*[xX×]\s*(\d+)\s*$")

TASK_COLUMNS = [
    ("is_favorite", "TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否收藏（payload.isFavorite 物化）'"),
    ("aspect", "VARCHAR(16) NULL COMMENT '画幅：square/landscape/portrait（params.size 派生）'"),
]
PROJECT_COLUMNS = [
    ("summary_json", "TEXT NULL COMMENT '列表摘要 JSON（不含 prompt/base64）'"),
]

# 索引名 -> (列定义, 用途)
TASK_INDEXES = {
    "idx_task_scope_created": ("tenant_id, user_id, created_at, id", "本人/租户范围 + 游标分页"),
    "idx_task_status_created": ("tenant_id, status, created_at, id", "状态筛选 + 游标分页"),
    "idx_task_workflow_created": ("tenant_id, workflow, created_at, id", "类型筛选 + 游标分页"),
    "idx_task_product_created": ("tenant_id, product_code, created_at, id", "商品码筛选 + 游标分页"),
}


def column_exists(conn, table: str, column: str) -> bool:
    row = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = :t AND column_name = :c"
    ), {"t": table, "c": column}).scalar()
    return bool(row)


def index_exists(conn, table: str, index: str) -> bool:
    row = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.statistics "
        "WHERE table_schema = DATABASE() AND table_name = :t AND index_name = :i"
    ), {"t": table, "i": index}).scalar()
    return bool(row)


def list_indexes(conn, table: str):
    rows = conn.execute(text(
        "SELECT index_name, GROUP_CONCAT(column_name ORDER BY seq_in_index) "
        "FROM information_schema.statistics "
        "WHERE table_schema = DATABASE() AND table_name = :t "
        "GROUP BY index_name ORDER BY index_name"
    ), {"t": table}).all()
    return [(r[0], r[1]) for r in rows]


def compute_aspect(payload: dict) -> str:
    """复刻前端 getPrimarySize + getTaskAspect：actualParamsByImage[首图] → actualParams → params。"""
    size = None
    outputs = payload.get("outputImages") or []
    first = outputs[0] if outputs else None
    by_image = payload.get("actualParamsByImage") or {}
    if first and isinstance(by_image, dict):
        size = (by_image.get(first) or {}).get("size")
    if not size:
        size = (payload.get("actualParams") or {}).get("size")
    if not size:
        size = (payload.get("params") or {}).get("size")
    m = SIZE_RE.match(str(size or ""))
    if not m:
        return "square"
    w, h = int(m.group(1)), int(m.group(2))
    if h <= 0:
        return "square"
    ratio = w / h
    if ratio > 1.18:
        return "landscape"
    if ratio < 0.85:
        return "portrait"
    return "square"


def build_summary(project_row, tasks) -> dict:
    """策划摘要：完成状态按**实际任务记录**算，不按计划卡片是否存在。"""
    try:
        data = json.loads(project_row.payload or "{}")
    except (TypeError, ValueError):
        data = {}
    plans = data.get("imagePlans") or data.get("aPlusPlans") or []
    slots = [p.get("slot") for p in plans if isinstance(p, dict) and p.get("slot")]
    slots = list(dict.fromkeys(slots))  # 去重保序

    done_slots = set()
    first_thumb = None
    for t in tasks:
        if (t.status or "") != "done":
            continue
        try:
            td = json.loads(t.payload or "{}")
        except (TypeError, ValueError):
            continue
        slot = (td.get("category") or {}).get("amazonSlot")
        if slot:
            done_slots.add(slot)
        if first_thumb is None:
            outs = td.get("outputImages") or []
            if outs and isinstance(outs[0], str):
                first_thumb = f"/api/ai-studio/media/{outs[0]}?w=320"

    return {
        "title": (project_row.title or data.get("title") or "")[:255],
        "updated_at": project_row.updated_at.isoformat() if project_row.updated_at else None,
        "marketplace": data.get("marketplaceId") or "",
        "planned_count": len(slots),
        "completed_count": len([s for s in slots if s in done_slots]),
        "slot_statuses": {s: ("done" if s in done_slots else "pending") for s in slots},
        "first_thumb_url": first_thumb,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只打印将要执行的变更，不写库")
    args = ap.parse_args()
    dry = args.dry_run

    with engine.begin() as conn:
        db = conn.execute(text("SELECT DATABASE()")).scalar()
        print(f"[环境] database = {db}  dry_run = {dry}")

        # ---------- 1. 列 ----------
        for table, cols in (("ai_studio_tasks", TASK_COLUMNS), ("ai_studio_projects", PROJECT_COLUMNS)):
            for name, ddl in cols:
                if column_exists(conn, table, name):
                    print(f"[列] {table}.{name} 已存在，跳过")
                else:
                    print(f"[列] {table}.{name} 新增 -> {ddl}")
                    if not dry:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))

        # ---------- 2. 索引 ----------
        print("\n[索引] 现有：")
        for name, cols in list_indexes(conn, "ai_studio_tasks"):
            print(f"   {name}: ({cols})")
        for name, (cols, why) in TASK_INDEXES.items():
            if index_exists(conn, "ai_studio_tasks", name):
                print(f"[索引] {name} 已存在，跳过")
                continue
            print(f"[索引] 新增 {name} ({cols}) —— {why}")
            if not dry:
                conn.execute(text(f"ALTER TABLE ai_studio_tasks ADD INDEX {name} ({cols})"))

        # 冗余提示：不自动删既有索引，交人工判断
        existing = {n: c for n, c in list_indexes(conn, "ai_studio_tasks")}
        if "idx_ai_studio_task_owner" in existing:
            print("[索引] 提示：idx_ai_studio_task_owner(tenant_id,user_id,created_at) "
                  "已被 idx_task_scope_created 覆盖，可择机 DROP（本脚本不动它）")
        for single in ("status", "workflow", "product_code"):
            if f"ix_ai_studio_tasks_{single}" in existing:
                print(f"[索引] 提示：ix_ai_studio_tasks_{single} 已被对应的复合索引覆盖，可择机 DROP")

        # ---------- 3. 回填 tasks ----------
        # 不过滤 deleted_at：软删的行也要有 aspect/favorite，将来从回收站恢复时不会缺列
        rows = conn.execute(text(
            "SELECT id, payload FROM ai_studio_tasks"
        )).all()
        print(f"\n[回填] tasks 待处理 {len(rows)} 行")
        changed = 0
        aspect_stat = {"square": 0, "landscape": 0, "portrait": 0}
        fav = 0
        for rid, payload in rows:
            try:
                data = json.loads(payload or "{}")
            except (TypeError, ValueError):
                data = {}
            is_fav = 1 if data.get("isFavorite") is True else 0
            aspect = compute_aspect(data)
            aspect_stat[aspect] += 1
            fav += is_fav
            if not dry:
                conn.execute(text(
                    "UPDATE ai_studio_tasks SET is_favorite = :f, aspect = :a WHERE id = :i"
                ), {"f": is_fav, "a": aspect, "i": rid})
            changed += 1
        print(f"[回填] tasks 完成 {changed} 行；is_favorite=1 共 {fav}；aspect 分布 {aspect_stat}")

        # ---------- 4. 回填 projects 摘要 ----------
        # 同样不过滤 deleted_at（回收站恢复后摘要仍可用）
        prows = conn.execute(text(
            "SELECT id, tenant_id, user_id, title, payload, updated_at "
            "FROM ai_studio_projects"
        )).all()
        print(f"[回填] projects 待处理 {len(prows)} 行")
        for p in prows:
            tasks = conn.execute(text(
                "SELECT status, payload FROM ai_studio_tasks "
                "WHERE project_id = :pid AND deleted_at IS NULL"
            ), {"pid": p.id}).all()
            summary = build_summary(p, tasks)
            if not dry:
                conn.execute(text(
                    "UPDATE ai_studio_projects SET summary_json = :s WHERE id = :i"
                ), {"s": json.dumps(summary, ensure_ascii=False), "i": p.id})
            print(f"   project {p.id}: {summary['planned_count']} 计划 / "
                  f"{summary['completed_count']} 完成 / {summary['marketplace'] or '-'} / "
                  f"thumb={'有' if summary['first_thumb_url'] else '无'}")

        # ---------- 5. 完整性检查 ----------
        print("\n[校验] 数据完整性：")
        if dry:
            print("   dry-run 跳过校验（未写库）")
        else:
            total = conn.execute(text("SELECT COUNT(*) FROM ai_studio_tasks")).scalar()
            null_aspect = conn.execute(text(
                "SELECT COUNT(*) FROM ai_studio_tasks WHERE aspect IS NULL"
            )).scalar()
            fav_db = conn.execute(text(
                "SELECT COUNT(*) FROM ai_studio_tasks WHERE is_favorite = 1"
            )).scalar()
            sum_null = conn.execute(text(
                "SELECT COUNT(*) FROM ai_studio_projects WHERE summary_json IS NULL"
            )).scalar()
            print(f"   任务总数 {total}，aspect 为空 {null_aspect}（应为 0），收藏 {fav_db}（回填 {fav}）")
            print(f"   策划摘要为空 {sum_null}（应为 0）")
            if null_aspect == 0 and sum_null == 0 and fav_db == fav:
                print("   ✅ 通过")
            else:
                print("   ❌ 存在不一致，请检查")


if __name__ == "__main__":
    main()
