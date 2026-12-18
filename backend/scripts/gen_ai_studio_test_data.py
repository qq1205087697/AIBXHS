"""生成 / 清理图片工作台性能测试数据（staging 专用，禁止对生产租户执行）

用途：为分页改造验收造 100 / 500 / 2000 条任务，验证游标分页、服务端筛选、
facets、策划摘要与孤儿清理安全性。

安全阀（缺一不可）：
  1. 必须显式指定 --tenant 与 --user
  2. 目标租户名称必须包含 demo / 测试 / test / staging 之一，否则直接拒绝执行
  3. 所有 client_id / client_key 以 test_ 开头
  4. --cleanup 只删除 test_ 前缀的记录，不碰任何真实数据
  5. --dry-run 只统计不写入

用法：
    cd backend
    python scripts/gen_ai_studio_test_data.py --tenant 8 --user 67 --count 100 --dry-run
    python scripts/gen_ai_studio_test_data.py --tenant 8 --user 67 --count 100
    python scripts/gen_ai_studio_test_data.py --tenant 8 --user 67 --cleanup
"""
import argparse
import json
import os
import random
import sys
import uuid
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import bindparam, text  # noqa: E402

from database.database import engine  # noqa: E402

SAFE_TENANT_HINTS = ("demo", "测试", "test", "staging", "演示")

WORKFLOWS = ["gallery", "amazon-listing", "amazon-aplus", "seedream-edit"]
SIZES = ["1024x1024", "1920x1080", "1080x1920", "2000x2000"]
SLOTS = ["MAIN", "PT01", "PT02", "PT03", "PT04", "PT05", "PT06"]
PREFIX = "test_"


def aspect_of(size: str) -> str:
    try:
        w, h = (int(x) for x in size.lower().split("x"))
    except Exception:
        return "square"
    if h <= 0:
        return "square"
    r = w / h
    return "landscape" if r > 1.18 else "portrait" if r < 0.85 else "square"


def guard(conn, tenant_id: int, user_id: int):
    row = conn.execute(text("SELECT name FROM tenants WHERE id = :t"), {"t": tenant_id}).first()
    if not row:
        sys.exit(f"[拒绝] 租户 {tenant_id} 不存在")
    name = row[0] or ""
    if not any(h in name.lower() for h in SAFE_TENANT_HINTS):
        sys.exit(f"[拒绝] 租户 {tenant_id}「{name}」不像测试租户；"
                 f"名称需含 {SAFE_TENANT_HINTS} 之一。禁止向生产租户造数据。")
    u = conn.execute(text("SELECT username FROM users WHERE id = :u AND tenant_id = :t"),
                     {"u": user_id, "t": tenant_id}).first()
    if not u:
        sys.exit(f"[拒绝] 用户 {user_id} 不属于租户 {tenant_id}")
    print(f"[通过] 租户 {tenant_id}「{name}」/ 用户 {user_id}「{u[0]}」")


def cleanup(conn, tenant_id: int, dry: bool):
    tables = [
        ("ai_studio_tasks", "client_id"),
        ("ai_studio_projects", "client_id"),
        ("ai_studio_assets", "client_key"),
    ]
    for table, col in tables:
        n = conn.execute(text(
            f"SELECT COUNT(*) FROM {table} WHERE tenant_id = :t AND {col} LIKE '{PREFIX}%'"
        ), {"t": tenant_id}).scalar()
        print(f"[清理] {table}: {n} 行")
        if n and not dry:
            conn.execute(text(
                f"DELETE FROM {table} WHERE tenant_id = :t AND {col} LIKE '{PREFIX}%'"
            ), {"t": tenant_id})
    print("[清理] 完成" if not dry else "[清理] dry-run，未删除")


def generate(conn, tenant_id: int, user_id: int, count: int, projects: int, dry: bool):
    run_id = uuid.uuid4().hex[:8]
    now = datetime.now()
    # 每条任务间隔 10 分钟向前推，模拟真实历史分布（便于验证游标顺序）
    step = timedelta(minutes=10)

    task_rows, asset_rows, project_rows = [], [], []

    # ---- 策划会话 ----
    for p in range(projects):
        cid = f"{PREFIX}planner_{run_id}_{p:03d}"
        plans = [{"slot": s, "label": s, "prompt": f"test plan {s}"} for s in SLOTS]
        payload = {
            "id": cid,
            "title": f"TEST 策划 {p + 1}",
            "marketplaceId": random.choice(["us", "de", "fr", "it", "es"]),
            "mode": "listing",
            "imagePlans": plans,
            "listingText": "test listing text",
            "createdAt": int((now - step * (p + 1)).timestamp() * 1000),
            "updatedAt": int((now - step * (p + 1)).timestamp() * 1000),
        }
        project_rows.append({
            "tenant_id": tenant_id, "user_id": user_id, "client_id": cid,
            "title": payload["title"], "product_code": f"TEST-SKU-{p:03d}",
            "payload": json.dumps(payload, ensure_ascii=False),
            "created_at": now - step * (p + 1), "updated_at": now - step * (p + 1),
        })

    # ---- 任务 ----
    for i in range(count):
        cid = f"{PREFIX}task_{run_id}_{i:05d}"
        wf = WORKFLOWS[i % len(WORKFLOWS)]
        size = SIZES[i % len(SIZES)]
        slot = SLOTS[i % len(SLOTS)]
        # 90% 完成 / 5% 进行中 / 5% 失败
        status = "done" if i % 20 not in (7, 13) else ("running" if i % 20 == 7 else "error")
        out_key = f"{PREFIX}asset_{run_id}_{i:05d}_o"
        in_key = f"{PREFIX}asset_{run_id}_{i:05d}_i"
        created = now - step * i
        payload = {
            "id": cid,
            "prompt": f"test prompt #{i} for {wf}",
            "status": status,
            "params": {"size": size},
            "actualParams": {"size": size},
            "outputImages": [out_key] if status == "done" else [],
            "inputImageIds": [in_key],
            "isFavorite": (i % 7 == 0),
            "category": {"workflow": wf, "amazonSlot": slot if wf.startswith("amazon") else ""},
            "createdAt": int(created.timestamp() * 1000),
        }
        task_rows.append({
            "tenant_id": tenant_id, "user_id": user_id,
            "project_id": None,  # 稍后按比例回填，验证策划完成度
            "client_id": cid, "workflow": wf, "status": status,
            "prompt": payload["prompt"], "product_code": f"TEST-SKU-{i % 20:03d}",
            "input_ids": json.dumps([in_key]), "output_ids": json.dumps([out_key] if status == "done" else []),
            "payload": json.dumps(payload, ensure_ascii=False),
            "is_favorite": 1 if payload["isFavorite"] else 0,
            "aspect": aspect_of(size),
            "created_at": created, "updated_at": created,
            "finished_at": created if status == "done" else None,
        })
        asset_rows.append({
            "tenant_id": tenant_id, "user_id": user_id, "client_key": in_key,
            "url": f"https://example.invalid/{in_key}.jpg", "source": "upload",
            "width": 1024, "height": 1024, "bytes": 1024, "mime": "image/jpeg",
            "created_at": created, "updated_at": created,
        })
        if status == "done":
            w, h = (int(x) for x in size.lower().split("x"))
            asset_rows.append({
                "tenant_id": tenant_id, "user_id": user_id, "client_key": out_key,
                "url": f"https://example.invalid/{out_key}.jpg", "source": "generated",
                "width": w, "height": h, "bytes": 2048, "mime": "image/jpeg",
                "created_at": created, "updated_at": created,
            })

    print(f"[生成] tasks={len(task_rows)} assets={len(asset_rows)} projects={len(project_rows)}")
    if dry:
        print("[生成] dry-run，未写入")
        return

    # ---- 批量写入 ----
    conn.execute(text("""
        INSERT INTO ai_studio_projects
          (tenant_id, user_id, client_id, title, product_code, payload, created_at, updated_at)
        VALUES (:tenant_id, :user_id, :client_id, :title, :product_code, :payload, :created_at, :updated_at)
    """), project_rows)
    conn.execute(text("""
        INSERT INTO ai_studio_assets
          (tenant_id, user_id, client_key, url, source, width, height, bytes, mime, created_at, updated_at)
        VALUES (:tenant_id, :user_id, :client_key, :url, :source, :width, :height, :bytes, :mime, :created_at, :updated_at)
    """), asset_rows)
    conn.execute(text("""
        INSERT INTO ai_studio_tasks
          (tenant_id, user_id, project_id, client_id, workflow, status, prompt, product_code,
           input_ids, output_ids, payload, is_favorite, aspect, created_at, updated_at, finished_at)
        VALUES (:tenant_id, :user_id, :project_id, :client_id, :workflow, :status, :prompt, :product_code,
                :input_ids, :output_ids, :payload, :is_favorite, :aspect, :created_at, :updated_at, :finished_at)
    """), task_rows)

    # 把前 projects*7 条任务挂到策划上，让摘要的 completed_count 可验证
    if projects:
        pids = conn.execute(text(
            "SELECT id FROM ai_studio_projects WHERE tenant_id = :t AND client_id LIKE 'test_planner_%' ORDER BY id"
        ), {"t": tenant_id}).all()
        per = max(1, len(task_rows) // max(1, len(pids)))
        for idx, (pid,) in enumerate(pids):
            ids = [r["client_id"] for r in task_rows[idx * per:(idx + 1) * per]]
            if ids:
                conn.execute(text(
                    "UPDATE ai_studio_tasks SET project_id = :pid "
                    "WHERE tenant_id = :t AND client_id IN :ids"
                ).bindparams(bindparam("ids", expanding=True)),
                    {"pid": pid, "t": tenant_id, "ids": ids})
    print("[生成] 写入完成")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tenant", type=int, required=True)
    ap.add_argument("--user", type=int, required=True)
    ap.add_argument("--count", type=int, default=100, help="任务条数")
    ap.add_argument("--projects", type=int, default=10, help="策划会话条数")
    ap.add_argument("--cleanup", action="store_true", help="删除 test_ 前缀的测试数据")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    with engine.begin() as conn:
        print(f"[环境] database = {conn.execute(text('SELECT DATABASE()')).scalar()}")
        guard(conn, args.tenant, args.user)
        if args.cleanup:
            cleanup(conn, args.tenant, args.dry_run)
            return
        generate(conn, args.tenant, args.user, args.count, args.projects, args.dry_run)
        if not args.dry_run:
            n = conn.execute(text(
                "SELECT COUNT(*) FROM ai_studio_tasks WHERE tenant_id = :t AND client_id LIKE 'test_%'"
            ), {"t": args.tenant}).scalar()
            print(f"[校验] 该租户 test_ 任务共 {n} 条")


if __name__ == "__main__":
    main()
