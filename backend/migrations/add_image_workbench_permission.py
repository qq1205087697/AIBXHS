"""迁移「图片工作台」权限（image_workbench:use / image_workbench:delete）。

背景（2026-12-09）：AI生图 页面（A+套图 / 主副图）已由图片工作台替代，前端入口下线。
图片工作台原先复用 ai_image:use 授权，现在拆出独立权限码：

    image_workbench:use     进入工作台 + 调业务接口       ← 从 ai_image:use 继承
    image_workbench:delete  删除记录 / 清空历史 / 清空资产 ← 从 media:delete_image 继承

做三件事（全部幂等）：
1. permissions 表插入缺失的权限码
2. 按 SOURCE_CODE 把现有授权继承给新码（存量用户不掉权限、不多给权限）
3. admin 不需要显式授权（PermissionChecker 内有 is_admin 直通）

注意：不删除 ai_image:use / media:delete_image，也不改它们的授权——媒体任务中心仍可能依赖。

在 backend 目录执行：
    python migrations/add_image_workbench_permission.py [--dry-run]
"""
import os
import sys

import pymysql

# 脚本目录是 migrations，sys.path[0] 不含 backend，必须显式补上（否则 import config 失败）
_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from config import get_settings  # noqa: E402

# (权限定义, 继承来源权限码, 默认授予的角色 code/名称关键字)
# 说明：image_workbench:delete 若不额外默认授予，实际只有 admin 能删（media:delete_image 历史上没人持有），
# 而「删除记录 / 清空历史」是美工日常操作，因此默认给美工。
TARGETS = [
    (
        {
            "name": "图片工作台",
            "code": "image_workbench:use",
            "type": "function",
            "module": "图片工作台",
            "sort_order": 1,
        },
        "ai_image:use",
        set(),
        (),
    ),
    (
        {
            "name": "删除记录/清空历史",
            "code": "image_workbench:delete",
            "type": "function",
            "module": "图片工作台",
            "sort_order": 2,
        },
        "media:delete_image",
        {"meigong"},
        ("美工",),
    ),
]


def _ensure_permission(cursor, tid: int, perm: dict, dry_run: bool):
    """返回权限 id；dry-run 且需要新建时返回 None。"""
    cursor.execute(
        "SELECT id FROM permissions WHERE tenant_id = %s AND code = %s AND deleted_at IS NULL",
        (tid, perm["code"]),
    )
    row = cursor.fetchone()
    if row:
        print(f"[SKIP] 租户 {tid} 已存在权限 {perm['code']} (id={row[0]})")
        return row[0]
    if dry_run:
        print(f"[DRY] 租户 {tid} 将新增权限 {perm['code']}")
        return None
    cursor.execute(
        "INSERT INTO permissions (tenant_id, name, code, type, module, sort_order, created_at, updated_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, NOW(), NOW())",
        (tid, perm["name"], perm["code"], perm["type"], perm["module"], perm["sort_order"]),
    )
    pid = cursor.lastrowid
    print(f"[OK] 租户 {tid} 新增权限 {perm['code']} (id={pid})")
    return pid


def _inherit(cursor, tid: int, perm_id, source_code: str, dry_run: bool,
             default_codes=None, default_kw=()):
    """把「持有 source_code 的角色」+「默认角色」全部授予 perm_id。返回 (新增, 恢复)。"""
    default_codes = default_codes or set()

    cursor.execute(
        "SELECT DISTINCT rp.role_id FROM role_permissions rp "
        "JOIN permissions p ON rp.permission_id = p.id AND p.deleted_at IS NULL "
        "WHERE rp.tenant_id = %s AND rp.deleted_at IS NULL AND p.code = %s",
        (tid, source_code),
    )
    role_ids = {r[0] for r in cursor.fetchall()}
    if not role_ids:
        print(f"[INFO] 租户 {tid} 无角色持有 {source_code}，仅按默认角色授予")

    cursor.execute(
        "SELECT id, name, code FROM roles WHERE tenant_id = %s AND deleted_at IS NULL",
        (tid,),
    )
    role_meta = {r[0]: (r[1], r[2]) for r in cursor.fetchall()}

    # 默认角色（按 code 或名称关键字匹配）
    for rid, (rname, rcode) in role_meta.items():
        if rcode in default_codes or any(kw in (rname or "") for kw in default_kw):
            role_ids.add(rid)

    if not role_ids:
        return 0, 0

    added = restored = 0
    for role_id in sorted(role_ids):
        role_name, role_code = role_meta.get(role_id, ("?", "?"))
        if role_code == "admin":
            print(f"[SKIP] 租户 {tid} 角色 {role_name}(admin) 无需显式授权")
            continue

        if perm_id is None:
            print(f"[DRY] 租户 {tid} 将给角色 {role_name}({role_code}) 授予（来源 {source_code} / 默认）")
            continue

        cursor.execute(
            "SELECT id, deleted_at FROM role_permissions "
            "WHERE tenant_id = %s AND role_id = %s AND permission_id = %s",
            (tid, role_id, perm_id),
        )
        rp = cursor.fetchone()
        if rp and rp[1] is None:
            print(f"[SKIP] 租户 {tid} 角色 {role_name}({role_code}) 已有该权限")
            continue
        if dry_run:
            print(f"[DRY] 租户 {tid} 将给角色 {role_name}({role_code}) 授予（来源 {source_code} / 默认）")
            continue
        if rp:
            cursor.execute(
                "UPDATE role_permissions SET deleted_at = NULL, updated_at = NOW() WHERE id = %s",
                (rp[0],),
            )
            restored += 1
            print(f"[OK] 租户 {tid} 角色 {role_name}({role_code}) 恢复授权")
        else:
            cursor.execute(
                "INSERT INTO role_permissions (tenant_id, role_id, permission_id, created_at, updated_at) "
                "VALUES (%s, %s, %s, NOW(), NOW())",
                (tid, role_id, perm_id),
            )
            added += 1
            print(f"[OK] 租户 {tid} 角色 {role_name}({role_code}) 新增授权")
    return added, restored


def migrate(dry_run: bool = False):
    settings = get_settings()
    conn = pymysql.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database=settings.DB_NAME,
        charset="utf8mb4",
    )

    total_added = total_restored = 0

    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT DISTINCT tenant_id FROM permissions WHERE deleted_at IS NULL")
            tenant_ids = [row[0] for row in cursor.fetchall()]
            print(f"[INFO] 已初始化权限的租户: {tenant_ids}")

            for tid in tenant_ids:
                for perm, source_code, default_codes, default_kw in TARGETS:
                    perm_id = _ensure_permission(cursor, tid, perm, dry_run)
                    added, restored = _inherit(
                        cursor, tid, perm_id, source_code, dry_run, default_codes, default_kw
                    )
                    total_added += added
                    total_restored += restored

        if dry_run:
            conn.rollback()
            print("[DONE] dry-run 结束，未写入")
        else:
            conn.commit()
            print(f"[DONE] 迁移完成：新增授权 {total_added} 条，恢复授权 {total_restored} 条")
    except Exception as e:
        conn.rollback()
        print(f"[ERR] 迁移过程出错：{e}")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    migrate(dry_run="--dry-run" in sys.argv)
