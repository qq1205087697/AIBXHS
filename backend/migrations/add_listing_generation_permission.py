"""迁移「Listing生成机器人」权限（robot:listing:view / robot:listing:generate / robot:listing:delete）
到所有已初始化权限的租户：
1. permissions 表插入三个权限（缺失时）
2. 已存在但 module/name/sort_order 与最新定义不一致的历史行按 code 修正
3. 默认不授予任何非 admin 角色（需在 权限管理-功能权限 中按角色手动勾选分配）
4. admin 角色不需要显式授权（PermissionChecker 里有 is_admin 直通）

幂等：权限已存在则复用/修正，不重复插入。

在 backend 目录执行：python migrations/add_listing_generation_permission.py [--dry-run]
"""
import os
import sys

import pymysql

# 脚本目录是 migrations，sys.path[0] 不含 backend，必须显式补上（否则 import config 失败）
_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from config import get_settings  # noqa: E402

PERMS = [
    {"name": "查看Listing生成", "code": "robot:listing:view", "type": "function",
     "module": "Listing生成机器人", "sort_order": 73},
    {"name": "AI生成Listing", "code": "robot:listing:generate", "type": "function",
     "module": "Listing生成机器人", "sort_order": 74},
    {"name": "删除生成记录", "code": "robot:listing:delete", "type": "function",
     "module": "Listing生成机器人", "sort_order": 75},
]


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

    added_perms = 0

    try:
        with conn.cursor() as cursor:
            # 1. 找出所有已初始化权限的租户
            cursor.execute("SELECT DISTINCT tenant_id FROM permissions WHERE deleted_at IS NULL")
            tenant_ids = [row[0] for row in cursor.fetchall()]
            print(f"[INFO] 已初始化权限的租户: {tenant_ids}")

            for tid in tenant_ids:
                for perm in PERMS:
                    # 2. 权限缺失时插入
                    cursor.execute(
                        "SELECT id FROM permissions WHERE tenant_id = %s AND code = %s AND deleted_at IS NULL",
                        (tid, perm["code"]),
                    )
                    row = cursor.fetchone()
                    if row:
                        perm_id = row[0]
                        # 历史行 module/name/sort_order 与最新定义不一致时修正（按 code 定位，幂等）
                        cursor.execute(
                            "SELECT module, name, sort_order FROM permissions WHERE id = %s",
                            (perm_id,),
                        )
                        cur_module, cur_name, cur_sort = cursor.fetchone()
                        if cur_module != perm["module"] or cur_name != perm["name"] or cur_sort != perm["sort_order"]:
                            if dry_run:
                                print(f"[DRY] 租户 {tid} 将修正权限 {perm['code']}: "
                                      f"{cur_module}/{cur_name}/{cur_sort} → "
                                      f"{perm['module']}/{perm['name']}/{perm['sort_order']}")
                            else:
                                cursor.execute(
                                    "UPDATE permissions SET module = %s, name = %s, sort_order = %s, updated_at = NOW() "
                                    "WHERE id = %s",
                                    (perm["module"], perm["name"], perm["sort_order"], perm_id),
                                )
                                print(f"[OK] 租户 {tid} 修正权限 {perm['code']}: "
                                      f"{cur_module}/{cur_name}/{cur_sort} → "
                                      f"{perm['module']}/{perm['name']}/{perm['sort_order']}")
                        else:
                            print(f"[SKIP] 租户 {tid} 已存在权限 {perm['code']} (id={perm_id})")
                        continue
                    if dry_run:
                        print(f"[DRY] 租户 {tid} 将新增权限 {perm['code']}")
                        continue
                    cursor.execute(
                        "INSERT INTO permissions (tenant_id, name, code, type, module, sort_order, created_at, updated_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, NOW(), NOW())",
                        (tid, perm["name"], perm["code"], perm["type"], perm["module"], perm["sort_order"]),
                    )
                    added_perms += 1
                    print(f"[OK] 租户 {tid} 新增权限 {perm['code']} (id={cursor.lastrowid})")

        if dry_run:
            conn.rollback()
            print("[DONE] dry-run 结束，未写入")
        else:
            conn.commit()
            print(f"[DONE] 迁移完成：新增权限 {added_perms} 个（admin 角色直通生效，"
                  f"其他角色请在 权限管理-功能权限 中手动分配）")
    except Exception as e:
        conn.rollback()
        print(f"[ERR] 迁移过程出错：{e}")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    migrate(dry_run="--dry-run" in sys.argv)
