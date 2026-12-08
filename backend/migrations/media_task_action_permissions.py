"""媒体中心细分动作权限迁移（幂等）：

1. 补齐 6 个新权限（模块「媒体创作中心」）：
   提报 media_task:report / 生成 media_task:generate / 审批 media_task:approve /
   上传 media_task:upload / 删除任务 media_task:delete / 检测申请 media_check:apply
2. 角色绑定迁移（保留既有能力）：
   - 有 media_task:center（媒体任务中心）的角色 → 补齐全部 5 个任务中心动作权限
   - 有 media_check:center（媒体检测中心）的角色 → 补 media_check:apply
   - 有 ai_video:use（AI视频）的角色 → 补 media_task:report + media_task:generate
     （此前 AI视频 权限即视为可提报/可生成）

在 backend 目录执行：python migrations/media_task_action_permissions.py
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text
from database.database import SessionLocal

NEW_PERMS = [
    {"name": "提报", "code": "media_task:report", "sort": 720},
    {"name": "生成", "code": "media_task:generate", "sort": 721},
    {"name": "审批", "code": "media_task:approve", "sort": 722},
    {"name": "上传", "code": "media_task:upload", "sort": 723},
    {"name": "删除任务", "code": "media_task:delete", "sort": 724},
    {"name": "检测申请", "code": "media_check:apply", "sort": 725},
]

GRANT_MAP = [
    ("media_task:center", ("media_task:report", "media_task:generate", "media_task:approve", "media_task:upload", "media_task:delete")),
    ("media_check:center", ("media_check:apply",)),
    ("ai_video:use", ("media_task:report", "media_task:generate")),
]


def find_perm(db, tenant_id, code):
    return db.execute(text("""
        SELECT id FROM permissions
        WHERE tenant_id = :tid AND code = :code AND deleted_at IS NULL
    """), {"tid": tenant_id, "code": code}).fetchone()


def copy_bindings(db, tenant_id, src_pid, dst_pid):
    return db.execute(text("""
        INSERT INTO role_permissions (tenant_id, role_id, permission_id, created_at, updated_at)
        SELECT rp.tenant_id, rp.role_id, :dst_pid, NOW(), NOW() FROM role_permissions rp
        WHERE rp.permission_id = :src_pid AND rp.deleted_at IS NULL AND rp.tenant_id = :tid
          AND NOT EXISTS (
            SELECT 1 FROM role_permissions t
            WHERE t.role_id = rp.role_id AND t.permission_id = :dst_pid AND t.deleted_at IS NULL
          )
    """), {"dst_pid": dst_pid, "src_pid": src_pid, "tid": tenant_id}).rowcount or 0


def main():
    db = SessionLocal()
    try:
        tenants = [r[0] for r in db.execute(text(
            "SELECT DISTINCT tenant_id FROM permissions"
        )).fetchall()]
        print(f"tenants: {tenants}")

        for tid in tenants:
            added, copied = 0, 0

            for perm in NEW_PERMS:
                if not find_perm(db, tid, perm["code"]):
                    db.execute(text("""
                        INSERT INTO permissions (tenant_id, name, code, type, module, sort_order, created_at, updated_at)
                        VALUES (:tid, :name, :code, 'function', '媒体创作中心', :sort, NOW(), NOW())
                    """), {"tid": tid, "name": perm["name"], "code": perm["code"], "sort": perm["sort"]})
                    added += 1

            for src_code, dst_codes in GRANT_MAP:
                src = find_perm(db, tid, src_code)
                if not src:
                    continue
                for dst_code in dst_codes:
                    dst = find_perm(db, tid, dst_code)
                    if dst:
                        copied += copy_bindings(db, tid, src[0], dst[0])

            db.commit()
            print(f"tenant {tid}: 新增权限 {added} 个, 复制角色绑定 {copied} 条")

        print("migration done")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
