# -*- coding: utf-8 -*-
"""按角色播种 OA 工作台模块可见性配置（只按角色，不再区分部门）。

规则（按角色 code）：
- 管理员(admin/administrator) / HR：后端默认拥有全部 OA 权限，不落配置行
- 采购(purchaser) / 仓库(warehouseman) / 访客(viewer)：OA 不可见任何内容，不落配置行（勾选全部为空）
- 运营(operator/yunying)：日常行政 + 绩效 + 审批 + 通知（沿用现有运营角色配置）
- 运营-主管(operator_zhuguan)：运营配置 + 会议/招聘/社保/行政资料库
- 美工(meigong) / IT(it)：基础员工权限（请假/加班/报销/汇报/考勤/个人中心/通知/制度/团建）
已有配置行的角色与已存在「全部角色(role_id=0)」兜底行的租户自动跳过，可重复执行。

用法：
    python scripts/seed_oa_role_perms.py            # 预览
    python scripts/seed_oa_role_perms.py --apply    # 实际写库
"""
import argparse
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine, text
from config import get_settings

NOW = datetime.now()

OPERATOR_MODULES = [
    "stats", "todo", "approve-leave", "approve-overtime", "approve-reimb", "approve-outing",
    "approve-supply", "price", "ss", "holiday-push", "holiday", "my-leaves", "sub:staff",
    "sub:profile", "cat:外出团建", "cat:公司聚餐", "cat:下午茶", "sub:perf-att", "sub:perf-biz",
    "sub:perf-report", "sub:ap-offboard", "sub:ap-leave", "sub:ap-overtime", "sub:ap-outing",
    "sub:ap-expense", "sub:notif-sms", "sub:notif-call", "sub:notif-holiday", "sec:企业文化建设",
]

MANAGER_MODULES = [
    "stats", "todo", "sms-verify", "approve-leave", "approve-reimb", "approve-outing",
    "approve-supply", "hiring-notice", "offboard", "holiday-push", "holiday", "my-leaves",
    "publish-task", "sub:meeting", "sub:recruit", "sub:social", "sub:profile", "cat:外出团建",
    "cat:公司聚餐", "cat:下午茶", "cat:客人接待", "cat:行政资料库", "sub:perf-att", "sub:perf-biz",
    "sub:perf-report", "sub:ap-offboard", "sub:ap-leave", "sub:ap-overtime", "sub:ap-outing",
    "sub:ap-expense", "sub:ap-hiring", "sub:notif-sms", "sub:notif-holiday", "sub:notif-custom",
    "sec:规章制度", "sec:企业文化建设",
]

STAFF_MODULES = [
    "todo", "holiday-push", "holiday", "my-leaves",
    "cat:外出团建", "cat:公司聚餐", "cat:下午茶", "sub:profile",
    "sub:perf-att", "sub:perf-report", "sub:ap-offboard", "sub:ap-leave", "sub:ap-overtime",
    "sub:ap-expense", "sub:notif-sms", "sub:notif-holiday", "sec:规章制度", "sec:企业文化建设",
]

ROLE_TEMPLATES = {
    "operator": OPERATOR_MODULES,
    "yunying": OPERATOR_MODULES,
    "operator_zhuguan": MANAGER_MODULES,
    "zhuguan": MANAGER_MODULES,
    "meigong": STAFF_MODULES,
    "it": STAFF_MODULES,
}

SKIP_CODES = {"admin", "administrator", "hr", "purchaser", "warehouseman", "warehouse", "viewer", "guest"}


def seed(apply: bool):
    engine = create_engine(get_settings().DATABASE_URL)
    conn = engine.connect()
    to_add = []
    skipped_existing = 0
    skipped_role = 0
    skip_tenants = set()

    tenants = conn.execute(text(
        "SELECT DISTINCT tenant_id FROM oa_module_perms "
        "WHERE deleted_at IS NULL AND role_id = 0"
    )).fetchall()
    for t in tenants:
        skip_tenants.add(t[0])

    roles = conn.execute(text(
        "SELECT id, tenant_id, name, code FROM roles WHERE deleted_at IS NULL ORDER BY tenant_id, id"
    )).mappings().all()

    for role in roles:
        tid = role["tenant_id"] or 0
        if tid in skip_tenants:
            continue
        code = (role["code"] or "").lower()
        if code in SKIP_CODES or code not in ROLE_TEMPLATES:
            skipped_role += 1
            continue
        exists = conn.execute(text(
            "SELECT id FROM oa_module_perms WHERE tenant_id = :t AND role_id = :r "
            "AND department_id = 0 AND deleted_at IS NULL LIMIT 1"
        ), {"t": tid, "r": role["id"]}).scalar()
        if exists:
            skipped_existing += 1
            continue
        to_add.append({
            "tenant_id": tid,
            "role_id": role["id"],
            "role_name": role["name"],
            "role_code": code,
            "modules": json.dumps(ROLE_TEMPLATES[code], ensure_ascii=False),
        })

    print(f"按角色待写入 {len(to_add)} 条，已有配置跳过 {skipped_existing} 个角色，不适用模板跳过 {skipped_role} 个角色")
    for r in to_add:
        print(f"  预览: tenant={r['tenant_id']} role={r['role_id']} {r['role_name']}({r['role_code']}) 模块数={len(json.loads(r['modules']))}")
    if not apply:
        print("预览模式，未写库。加 --apply 实际写入。")
        conn.close()
        return

    try:
        for r in to_add:
            conn.execute(text("""
                INSERT INTO oa_module_perms
                    (tenant_id, department_id, role_id, modules, updated_by, created_at, updated_at)
                VALUES
                    (:tenant_id, 0, :role_id, :modules, 'role-seed', :now, :now)
            """), {**r, "now": NOW})
        conn.commit()
        print(f"已写入 {len(to_add)} 条角色权限配置。")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="实际写库（默认仅预览）")
    args = parser.parse_args()
    seed(args.apply)
