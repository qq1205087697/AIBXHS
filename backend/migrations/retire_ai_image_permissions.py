"""退役「AI生图」权限（ai_image:use / media:delete_image）。

背景（2026-12-09）：AI生图 页面（A+套图 / 主副图）已由「图片工作台」替代，前端入口与路由下线，
权限管理不再需要这两个码。能力已由工作台权限承接：

    ai_image:use        → image_workbench:use
    media:delete_image  → image_workbench:delete

本脚本做 soft delete（不物理删除），保留可回滚能力：
1. permissions：把两个码置 deleted_at
2. role_permissions：把指向它们的授权置 deleted_at

回滚：把对应行的 deleted_at 置回 NULL 即可（脚本 --rollback）。

在 backend 目录执行：
    python migrations/retire_ai_image_permissions.py [--dry-run] [--rollback]
"""
import os
import sys

import pymysql

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from config import get_settings  # noqa: E402

RETIRED_CODES = ("ai_image:use", "media:delete_image")


def migrate(dry_run: bool = False, rollback: bool = False):
    settings = get_settings()
    conn = pymysql.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database=settings.DB_NAME,
        charset="utf8mb4",
    )
    action = "恢复" if rollback else "退役"
    perms_hit = grants_hit = 0

    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT DISTINCT tenant_id FROM permissions")
            tenant_ids = [r[0] for r in cursor.fetchall()]
            print(f"[INFO] 租户: {tenant_ids}，动作：{action}")

            for tid in tenant_ids:
                for code in RETIRED_CODES:
                    cursor.execute(
                        "SELECT id, deleted_at FROM permissions WHERE tenant_id = %s AND code = %s",
                        (tid, code),
                    )
                    row = cursor.fetchone()
                    if not row:
                        print(f"[SKIP] 租户 {tid} 无权限 {code}")
                        continue
                    pid, deleted_at = row
                    need = (deleted_at is None) if not rollback else (deleted_at is not None)
                    if not need:
                        print(f"[SKIP] 租户 {tid} {code} 已是目标状态")
                        continue
                    if dry_run:
                        print(f"[DRY] 租户 {tid} 将{action}权限 {code} (id={pid})")
                    else:
                        cursor.execute(
                            "UPDATE permissions SET deleted_at = %s, updated_at = NOW() WHERE id = %s",
                            (None if rollback else "1970-01-01 00:00:01", pid),
                        )
                        perms_hit += 1
                        print(f"[OK] 租户 {tid} {action}权限 {code}")

                    # 关联授权同步
                    if dry_run:
                        cursor.execute(
                            "SELECT COUNT(*) FROM role_permissions WHERE permission_id = %s", (pid,)
                        )
                        print(f"[DRY] 租户 {tid} {code} 关联授权 {cursor.fetchone()[0]} 条将同步{action}")
                    else:
                        if rollback:
                            cursor.execute(
                                "UPDATE role_permissions SET deleted_at = NULL, updated_at = NOW() "
                                "WHERE permission_id = %s AND deleted_at IS NOT NULL",
                                (pid,),
                            )
                        else:
                            cursor.execute(
                                "UPDATE role_permissions SET deleted_at = '1970-01-01 00:00:01', updated_at = NOW() "
                                "WHERE permission_id = %s AND deleted_at IS NULL",
                                (pid,),
                            )
                        grants_hit += cursor.rowcount or 0
                        print(f"[OK] 租户 {tid} {code} 授权同步 {cursor.rowcount} 条")

        if dry_run:
            conn.rollback()
            print("[DONE] dry-run 结束，未写入")
        else:
            conn.commit()
            print(f"[DONE] {action}完成：权限 {perms_hit} 条，授权 {grants_hit} 条")
    except Exception as e:
        conn.rollback()
        print(f"[ERR] 执行出错：{e}")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    migrate(dry_run="--dry-run" in sys.argv, rollback="--rollback" in sys.argv)
