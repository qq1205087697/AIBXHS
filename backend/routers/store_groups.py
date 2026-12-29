from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text
from database.database import get_db
from dependencies import get_current_user, get_current_admin_user
from models.user import User

router = APIRouter(prefix="/api/store-groups", tags=["store-groups"])

# 动态分组规则：all_amazon = 自动包含租户下全部 Amazon 店铺（只读成员/店铺，不占用 stores.group_id）
RULE_ALL_AMAZON = "all_amazon"
_AMAZON_STORE_MATCH = "LOWER(TRIM(s.platform)) IN ('amazon', '亚马逊')"


def _get_group_rule(db: Session, tenant_id: int, group_id: int) -> str:
    row = db.execute(
        text("SELECT rule_type FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
        {"id": group_id, "tid": tenant_id},
    ).fetchone()
    return (str(row[0]).strip() if row and row[0] else "")


def _amazon_store_count(db: Session, tenant_id: int) -> int:
    return int(db.execute(text(
        f"SELECT COUNT(*) FROM stores s WHERE s.tenant_id = :tid AND s.deleted_at IS NULL "
        f"AND {_AMAZON_STORE_MATCH}"
    ), {"tid": tenant_id}).scalar() or 0)


def _amazon_members(db: Session, tenant_id: int):
    rows = db.execute(text(f"""
        SELECT DISTINCT u.id, COALESCE(NULLIF(u.nickname, ''), u.username) AS name
        FROM stores s
        INNER JOIN user_stores us ON us.store_id = s.id AND us.tenant_id = :tid
        INNER JOIN users u ON u.id = us.user_id AND u.deleted_at IS NULL
        WHERE s.tenant_id = :tid AND s.deleted_at IS NULL AND {_AMAZON_STORE_MATCH}
        ORDER BY name ASC
    """), {"tid": tenant_id}).fetchall()
    return [{"id": int(r[0]), "name": r[1]} for r in rows]


class StoreGroupCreate(BaseModel):
    name: str
    description: Optional[str] = None


class StoreGroupUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class BatchAddStoresRequest(BaseModel):
    store_ids: List[int]


@router.get("/")
async def get_store_groups(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        g_rows = db.execute(text("""
            SELECT id, name, description, created_at, rule_type
            FROM store_groups
            WHERE tenant_id = :tenant_id AND deleted_at IS NULL
            ORDER BY created_at DESC
        """), {"tenant_id": current_user.tenant_id}).fetchall()

        count_map = {
            int(r[0]): int(r[1] or 0)
            for r in db.execute(text("""
                SELECT gid, COUNT(DISTINCT sid) FROM (
                    SELECT group_id AS gid, id AS sid FROM stores
                    WHERE tenant_id = :tenant_id AND deleted_at IS NULL AND group_id IS NOT NULL
                    UNION
                    SELECT sgs.group_id AS gid, sgs.store_id AS sid
                    FROM store_group_stores sgs
                    INNER JOIN stores s ON s.id = sgs.store_id AND s.deleted_at IS NULL
                    WHERE sgs.tenant_id = :tenant_id
                ) t GROUP BY gid
            """), {"tenant_id": current_user.tenant_id}).fetchall()
        }
        members_map: dict = {}
        for gid, uid, name in db.execute(text("""
            SELECT sgu.group_id, u.id, COALESCE(NULLIF(u.nickname, ''), u.username)
            FROM store_group_users sgu
            INNER JOIN users u ON u.id = sgu.user_id AND u.deleted_at IS NULL
            WHERE sgu.tenant_id = :tenant_id
            GROUP BY sgu.group_id, u.id, COALESCE(NULLIF(u.nickname, ''), u.username)
            ORDER BY COALESCE(NULLIF(u.nickname, ''), u.username) ASC
        """), {"tenant_id": current_user.tenant_id}).fetchall():
            members_map.setdefault(int(gid), []).append({"id": int(uid), "name": name})

        groups = []
        for gid, name, description, created_at, rule_type in g_rows:
            rule = str(rule_type or "").strip()
            if rule == RULE_ALL_AMAZON:
                store_count = _amazon_store_count(db, current_user.tenant_id)
                members = _amazon_members(db, current_user.tenant_id)
            else:
                store_count = count_map.get(int(gid), 0)
                members = members_map.get(int(gid), [])
            groups.append({
                "id": gid,
                "name": name,
                "description": description,
                "created_at": (
                    created_at.strftime("%Y-%m-%d %H:%M:%S") if hasattr(created_at, "strftime")
                    else (str(created_at) if created_at else "")
                ),
                "rule_type": rule or None,
                "store_count": store_count,
                "member_count": len(members),
                "members": members,
            })
        return {"success": True, "data": groups}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取分组列表失败: {str(e)}")


@router.get("/tree")
async def get_store_group_tree(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """一次性返回：分组→店铺树（含站点）+ 站点负责人→站点映射（用于店铺选项按负责人筛选）"""
    try:
        g_rows = db.execute(text("""
            SELECT sg.id, sg.name, s.id, s.name, s.site, sg.rule_type
            FROM store_groups sg
            LEFT JOIN stores s ON s.deleted_at IS NULL AND (
                s.group_id = sg.id
                OR EXISTS (
                    SELECT 1 FROM store_group_stores sgs
                    WHERE sgs.group_id = sg.id AND sgs.store_id = s.id
                )
            )
            WHERE sg.tenant_id = :tenant_id AND sg.deleted_at IS NULL
            ORDER BY sg.created_at DESC, s.name ASC, s.site ASC
        """), {"tenant_id": current_user.tenant_id}).fetchall()

        groups: dict = {}
        for gid, gname, sid, sname, site, rule_type in g_rows:
            entry = groups.setdefault(
                gid, {"id": gid, "name": gname, "rule_type": (str(rule_type).strip() if rule_type else None), "stores": []}
            )
            if sid and not any(x["id"] == sid for x in entry["stores"]):
                entry["stores"].append({"id": sid, "name": sname, "site": site})

        # 动态分组：自动包含全部 Amazon 店铺
        virtual_ids = [g["id"] for g in groups.values() if g.get("rule_type") == RULE_ALL_AMAZON]
        if virtual_ids:
            amazon_stores = db.execute(text(f"""
                SELECT s.id, s.name, s.site FROM stores s
                WHERE s.tenant_id = :tid AND s.deleted_at IS NULL AND {_AMAZON_STORE_MATCH}
                ORDER BY s.name ASC, s.site ASC
            """), {"tid": current_user.tenant_id}).fetchall()
            amazon_list = [{"id": r[0], "name": r[1], "site": r[2]} for r in amazon_stores]
            for gid in virtual_ids:
                existing_ids = {s["id"] for s in groups[gid]["stores"]}
                groups[gid]["stores"].extend(s for s in amazon_list if s["id"] not in existing_ids)

        # 站点负责人映射：用户 → 其名下店铺的站点集合（user_stores -> stores）
        owner_rows = db.execute(text("""
            SELECT DISTINCT COALESCE(NULLIF(u.nickname, ''), u.username) AS uname, s.site
            FROM users u
            INNER JOIN user_stores us ON us.user_id = u.id AND us.tenant_id = :tenant_id
            INNER JOIN stores s ON s.id = us.store_id AND s.deleted_at IS NULL
            WHERE u.tenant_id = :tenant_id AND u.deleted_at IS NULL
        """), {"tenant_id": current_user.tenant_id}).fetchall()
        owner_sites: dict = {}
        for uname, site in owner_rows:
            if not uname or not site:
                continue
            owner_sites.setdefault(uname, set()).add(site)

        return {
            "success": True,
            "data": {
                "groups": [
                    {"id": g["id"], "name": g["name"], "rule_type": g.get("rule_type"), "stores": g["stores"]}
                    for g in groups.values()
                ],
                "owner_sites": {k: sorted(v) for k, v in owner_sites.items()},
            },
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取店铺分组树失败: {str(e)}")


@router.get("/platform-owners")
async def get_platform_owners(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """返回平台列表及各平台店铺负责人映射（负责人=通过 user_stores 关联到该平台店铺的用户）"""
    try:
        p_rows = db.execute(text("""
            SELECT DISTINCT s.platform
            FROM stores s
            WHERE s.tenant_id = :tenant_id AND s.deleted_at IS NULL
              AND s.status = 'active' AND s.platform IS NOT NULL AND s.platform != ''
            ORDER BY s.platform ASC
        """), {"tenant_id": current_user.tenant_id}).fetchall()
        platforms = [row[0] for row in p_rows]

        o_rows = db.execute(text("""
            SELECT DISTINCT s.platform, u.id AS uid,
                   COALESCE(NULLIF(u.nickname, ''), u.username) AS uname
            FROM user_stores us
            INNER JOIN users u ON u.id = us.user_id
                AND u.tenant_id = :tenant_id AND u.deleted_at IS NULL
            INNER JOIN stores s ON s.id = us.store_id
                AND s.deleted_at IS NULL AND s.status = 'active'
            WHERE us.tenant_id = :tenant_id
              AND s.platform IS NOT NULL AND s.platform != ''
        """), {"tenant_id": current_user.tenant_id}).fetchall()

        # 负责人可能管理多个平台的店铺（一对多），按 (platform, user_id) 去重
        seen: set = set()
        platform_owners: dict = {}
        assigned_ids: set = set()
        for platform, uid, uname in o_rows:
            assigned_ids.add(uid)
            if not uname or (platform, uid) in seen:
                continue
            seen.add((platform, uid))
            owners = platform_owners.setdefault(platform, [])
            owners.append({"id": uid, "name": uname})

        # 未分配店铺的用户（不在 user_stores 中）：无平台归属，前端单独分组展示
        ua_rows = db.execute(text("""
            SELECT u.id,
                   COALESCE(NULLIF(u.nickname, ''), u.username) AS uname
            FROM users u
            WHERE u.tenant_id = :tenant_id AND u.status = 'active'
              AND u.deleted_at IS NULL
              AND NOT EXISTS (SELECT 1 FROM user_stores us WHERE us.user_id = u.id)
            ORDER BY u.id ASC
        """), {"tenant_id": current_user.tenant_id}).fetchall()
        unassigned_owners = [
            {"id": uid, "name": uname}
            for uid, uname in ua_rows
            if uname and uid not in assigned_ids
        ]

        return {
            "success": True,
            "data": {
                "platforms": platforms,
                "platform_owners": {k: v for k, v in platform_owners.items()},
                "unassigned_owners": unassigned_owners,
            },
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取平台负责人失败: {str(e)}")


@router.get("/dashboard-options")
async def get_dashboard_filter_options(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """数据驾驶舱筛选选项：平台列表 + 分组列表（分组名即驾驶舱店铺名，按平台聚合）
    权限：admin 可见全部分组；非 admin 仅可见自己有权限店铺（user_stores）所在的分组
    """
    try:
        # admin 判定（与 /stores/my-stores 一致）
        is_admin = False
        if current_user.role_id:
            role_row = db.execute(
                text("SELECT code FROM roles WHERE id = :role_id AND deleted_at IS NULL"),
                {"role_id": current_user.role_id},
            ).fetchone()
            if role_row and role_row[0] == "admin":
                is_admin = True
        if not is_admin and current_user.username == "admin":
            is_admin = True

        # 平台列表：active 店铺的 distinct platform（admin 全量；非 admin 限定其可访问店铺）
        if is_admin:
            p_rows = db.execute(text("""
                SELECT DISTINCT s.platform
                FROM stores s
                WHERE s.tenant_id = :tenant_id AND s.deleted_at IS NULL
                  AND s.status = 'active' AND s.platform IS NOT NULL AND s.platform != ''
                ORDER BY s.platform ASC
            """), {"tenant_id": current_user.tenant_id}).fetchall()
            # 分组列表：分组名聚合（同名分组合并，分组名为数据表 store 字段的值）
            g_rows = db.execute(text("""
                SELECT sg.name,
                       GROUP_CONCAT(DISTINCT s.platform) AS platforms,
                       COUNT(DISTINCT s.id) AS store_count
                FROM store_groups sg
                INNER JOIN stores s ON s.deleted_at IS NULL AND s.status = 'active'
                    AND s.platform IS NOT NULL AND s.platform != ''
                    AND (
                        s.group_id = sg.id
                        OR EXISTS (SELECT 1 FROM store_group_stores sgs WHERE sgs.group_id = sg.id AND sgs.store_id = s.id)
                    )
                WHERE sg.tenant_id = :tenant_id AND sg.deleted_at IS NULL
                GROUP BY sg.name
                ORDER BY sg.name ASC
            """), {"tenant_id": current_user.tenant_id}).fetchall()
        else:
            p_rows = db.execute(text("""
                SELECT DISTINCT s.platform
                FROM stores s
                INNER JOIN user_stores us ON us.store_id = s.id
                    AND us.user_id = :uid AND us.tenant_id = :tenant_id
                WHERE s.tenant_id = :tenant_id AND s.deleted_at IS NULL
                  AND s.status = 'active' AND s.platform IS NOT NULL AND s.platform != ''
                ORDER BY s.platform ASC
            """), {"uid": current_user.id, "tenant_id": current_user.tenant_id}).fetchall()
            g_rows = db.execute(text("""
                SELECT sg.name,
                       GROUP_CONCAT(DISTINCT s.platform) AS platforms,
                       COUNT(DISTINCT s.id) AS store_count
                FROM store_groups sg
                INNER JOIN stores s ON s.deleted_at IS NULL AND s.status = 'active'
                    AND s.platform IS NOT NULL AND s.platform != ''
                    AND (
                        s.group_id = sg.id
                        OR EXISTS (SELECT 1 FROM store_group_stores sgs WHERE sgs.group_id = sg.id AND sgs.store_id = s.id)
                    )
                INNER JOIN user_stores us ON us.store_id = s.id
                    AND us.user_id = :uid AND us.tenant_id = :tenant_id
                WHERE sg.tenant_id = :tenant_id AND sg.deleted_at IS NULL
                GROUP BY sg.name
                ORDER BY sg.name ASC
            """), {"uid": current_user.id, "tenant_id": current_user.tenant_id}).fetchall()

        platforms = [row[0] for row in p_rows]
        groups = [
            {
                "name": row[0],
                "platforms": str(row[1] or ""),
                "store_count": int(row[2] or 0),
            }
            for row in g_rows
        ]

        # 动态分组（全部 Amazon 店铺）：按当前用户可见范围补充
        v_rows = db.execute(text(
            "SELECT id, name FROM store_groups WHERE tenant_id = :tid AND deleted_at IS NULL "
            "AND rule_type = :rule"
        ), {"tid": current_user.tenant_id, "rule": RULE_ALL_AMAZON}).fetchall()
        for _vid, vname in v_rows:
            if any(str(g.get("name") or "").strip() == str(vname).strip() for g in groups):
                continue
            if is_admin:
                cnt = db.execute(text(f"""
                    SELECT COUNT(DISTINCT s.id) FROM stores s
                    WHERE s.tenant_id = :tid AND s.deleted_at IS NULL AND s.status = 'active'
                      AND {_AMAZON_STORE_MATCH}
                """), {"tid": current_user.tenant_id}).scalar() or 0
            else:
                cnt = db.execute(text(f"""
                    SELECT COUNT(DISTINCT s.id) FROM stores s
                    INNER JOIN user_stores us ON us.store_id = s.id
                        AND us.user_id = :uid AND us.tenant_id = :tid
                    WHERE s.tenant_id = :tid AND s.deleted_at IS NULL AND s.status = 'active'
                      AND {_AMAZON_STORE_MATCH}
                """), {"uid": current_user.id, "tid": current_user.tenant_id}).scalar() or 0
            if int(cnt) > 0:
                groups.append({"name": vname, "platforms": "amazon", "store_count": int(cnt)})

        # 店铺列表：非 Amazon 平台的 active 店铺（Amazon 平台店铺筛选读分组，其他平台读店铺）
        if is_admin:
            s_rows = db.execute(text("""
                SELECT s.id, s.shop_abbr, s.name, s.platform
                FROM stores s
                WHERE s.tenant_id = :tenant_id AND s.deleted_at IS NULL
                  AND s.status = 'active'
                  AND s.platform IS NOT NULL AND s.platform != ''
                  AND LOWER(s.platform) != 'amazon'
                ORDER BY s.shop_abbr ASC
            """), {"tenant_id": current_user.tenant_id}).fetchall()
        else:
            s_rows = db.execute(text("""
                SELECT s.id, s.shop_abbr, s.name, s.platform
                FROM stores s
                INNER JOIN user_stores us ON us.store_id = s.id
                    AND us.user_id = :uid AND us.tenant_id = :tenant_id
                WHERE s.tenant_id = :tenant_id AND s.deleted_at IS NULL
                  AND s.status = 'active'
                  AND s.platform IS NOT NULL AND s.platform != ''
                  AND LOWER(s.platform) != 'amazon'
                ORDER BY s.shop_abbr ASC
            """), {"uid": current_user.id, "tenant_id": current_user.tenant_id}).fetchall()
        stores = [
            {
                "id": int(row[0]),
                "shop_abbr": row[1],
                "name": row[2],
                "platform": row[3],
            }
            for row in s_rows
        ]

        # 平台开放白名单：目前仅 Amazon 有数据，其余平台先隐藏，后续数据补充后放开
        ENABLED_PLATFORMS = {"amazon"}
        platforms = [p for p in platforms if p in ENABLED_PLATFORMS]
        groups = [
            g for g in groups
            if any(p.strip() in ENABLED_PLATFORMS for p in g["platforms"].split(","))
        ]
        stores = [s for s in stores if s["platform"].lower() in ENABLED_PLATFORMS]

        return {"success": True, "data": {"platforms": platforms, "groups": groups, "stores": stores}}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取驾驶舱筛选选项失败: {str(e)}")


@router.get("/my-group")
async def get_my_store_group(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取当前用户所属的店铺分组（通过 user_stores -> stores -> store_groups 关联）"""
    try:
        query = text("""
            SELECT DISTINCT sg.id, sg.name
            FROM store_groups sg
            INNER JOIN stores s ON s.group_id = sg.id
            INNER JOIN user_stores us ON us.store_id = s.id
            WHERE us.user_id = :user_id AND sg.tenant_id = :tenant_id
              AND sg.deleted_at IS NULL AND s.deleted_at IS NULL
            LIMIT 1
        """)
        row = db.execute(query, {
            "user_id": current_user.id,
            "tenant_id": current_user.tenant_id
        }).fetchone()

        if row:
            return {"success": True, "data": {"id": row[0], "name": row[1]}}
        else:
            return {"success": True, "data": None}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取用户店铺分组失败: {str(e)}")


@router.get("/{group_id}/stores")
async def get_group_stores(
    group_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        check = db.execute(
            text("SELECT id, rule_type FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id},
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")

        if str(check[1] or "").strip() == RULE_ALL_AMAZON:
            query = text(f"""
                SELECT s.id, s.name, s.ziniao_account, s.inventory_name, s.platform, s.site, s.status, s.ziniao_start_name
                FROM stores s
                WHERE s.tenant_id = :tenant_id AND s.deleted_at IS NULL AND {_AMAZON_STORE_MATCH}
                ORDER BY s.name ASC, s.site ASC
            """)
        else:
            query = text("""
                SELECT s.id, s.name, s.ziniao_account, s.inventory_name, s.platform, s.site, s.status, s.ziniao_start_name
                FROM stores s
                WHERE s.tenant_id = :tenant_id AND s.deleted_at IS NULL
                  AND (
                      s.group_id = :group_id
                      OR EXISTS (
                          SELECT 1 FROM store_group_stores sgs
                          WHERE sgs.group_id = :group_id AND sgs.store_id = s.id
                      )
                  )
                ORDER BY s.name ASC, s.site ASC
            """)
        rows = db.execute(query, {"group_id": group_id, "tenant_id": current_user.tenant_id}).fetchall()
        stores = [{"id": r[0], "name": r[1], "ziniao_account": r[2], "inventory_name": r[3], "platform": r[4], "site": r[5], "status": r[6], "ziniao_start_name": r[7] or ""} for r in rows]
        return {"success": True, "data": stores}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取分组店铺失败: {str(e)}")


@router.post("/")
async def create_store_group(
    data: StoreGroupCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    try:
        # 分组名不可重复（同一租户内，未删除的分组）
        dup = db.execute(
            text("SELECT id FROM store_groups WHERE tenant_id = :tid AND name = :name AND deleted_at IS NULL"),
            {"tid": current_user.tenant_id, "name": data.name},
        ).fetchone()
        if dup:
            raise HTTPException(status_code=400, detail="分组名称已存在，请更换名称")

        result = db.execute(
            text("""
                INSERT INTO store_groups (tenant_id, name, description)
                VALUES (:tenant_id, :name, :description)
            """),
            {"tenant_id": current_user.tenant_id, "name": data.name, "description": data.description},
        )
        db.commit()
        return {"success": True, "message": "分组创建成功", "data": {"id": result.lastrowid}}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"创建分组失败: {str(e)}")


@router.put("/{group_id}")
async def update_store_group(
    group_id: int,
    data: StoreGroupUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    try:
        check = db.execute(
            text("SELECT id FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id},
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")

        updates = []
        params: dict = {"id": group_id}
        if data.name is not None:
            # 分组名不可重复（排除自身）
            dup = db.execute(
                text("SELECT id FROM store_groups WHERE tenant_id = :tid AND name = :name AND id != :gid AND deleted_at IS NULL"),
                {"tid": current_user.tenant_id, "name": data.name, "gid": group_id},
            ).fetchone()
            if dup:
                raise HTTPException(status_code=400, detail="分组名称已存在，请更换名称")
            updates.append("name = :name")
            params["name"] = data.name
        if data.description is not None:
            updates.append("description = :description")
            params["description"] = data.description

        if updates:
            db.execute(
                text(f"UPDATE store_groups SET {', '.join(updates)}, updated_at = NOW() WHERE id = :id"),
                params,
            )
            db.commit()
        return {"success": True, "message": "分组更新成功"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"更新分组失败: {str(e)}")


@router.delete("/{group_id}")
async def delete_store_group(
    group_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    try:
        check = db.execute(
            text("SELECT id FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id},
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")

        # 删除分组：仅清理本分组自身关系；附加成员(other groups)只删关联行，不影响其主分组
        db.execute(
            text("DELETE FROM store_group_stores WHERE group_id = :gid AND tenant_id = :tid"),
            {"gid": group_id, "tid": current_user.tenant_id},
        )
        db.execute(
            text("DELETE FROM store_group_users WHERE group_id = :gid AND tenant_id = :tid"),
            {"gid": group_id, "tid": current_user.tenant_id},
        )
        db.execute(
            text("UPDATE stores SET group_id = NULL, updated_at = NOW() WHERE group_id = :gid AND tenant_id = :tid"),
            {"gid": group_id, "tid": current_user.tenant_id},
        )
        db.execute(
            text("UPDATE store_groups SET deleted_at = NOW() WHERE id = :id"),
            {"id": group_id},
        )
        db.commit()
        return {"success": True, "message": "分组删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"删除分组失败: {str(e)}")


@router.post("/{group_id}/stores")
async def batch_add_stores_to_group(
    group_id: int,
    data: BatchAddStoresRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    try:
        check = db.execute(
            text("SELECT id, rule_type FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id},
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")
        if str(check[1] or "").strip() == RULE_ALL_AMAZON:
            raise HTTPException(
                status_code=400,
                detail="「全 Amazon 店铺」为动态分组，自动包含全部 Amazon 店铺，无需手动添加/移动",
            )

        if not data.store_ids:
            raise HTTPException(status_code=400, detail="请选择要添加的店铺")

        placeholders = ",".join([f":id_{i}" for i in range(len(data.store_ids))])
        params: dict = {f"id_{i}": sid for i, sid in enumerate(data.store_ids)}
        params["tenant_id"] = current_user.tenant_id
        params["group_id"] = group_id

        # 多分组：未分组店铺直接归入本分组；已属于其他分组的店铺写入附加关系，
        # 不修改其 stores.group_id（原分组和人员都不受影响）
        existing_rows = db.execute(
            text(f"""
                SELECT id, group_id FROM stores
                WHERE id IN ({placeholders}) AND tenant_id = :tenant_id AND deleted_at IS NULL
            """),
            params,
        ).fetchall()
        added = 0
        for r in existing_rows:
            sid = int(r[0])
            cur_gid = int(r[1]) if r[1] is not None else None
            if cur_gid == int(group_id):
                continue
            if cur_gid is None:
                db.execute(text("""
                    UPDATE stores SET group_id = :group_id, updated_at = NOW()
                    WHERE id = :sid AND tenant_id = :tid
                """), {"group_id": group_id, "sid": sid, "tid": current_user.tenant_id})
                db.execute(text("""
                    DELETE FROM store_group_stores
                    WHERE tenant_id = :tid AND group_id = :group_id AND store_id = :sid
                """), {"tid": current_user.tenant_id, "group_id": group_id, "sid": sid})
            else:
                has = db.execute(text("""
                    SELECT 1 FROM store_group_stores
                    WHERE tenant_id = :tid AND group_id = :group_id AND store_id = :sid
                """), {"tid": current_user.tenant_id, "group_id": group_id, "sid": sid}).fetchone()
                if not has:
                    db.execute(text("""
                        INSERT INTO store_group_stores (tenant_id, group_id, store_id)
                        VALUES (:tid, :group_id, :sid)
                    """), {"tid": current_user.tenant_id, "group_id": group_id, "sid": sid})
            added += 1

        db.commit()
        return {
            "success": True,
            "message": f"成功为分组添加 {added} 个店铺（已在其他分组的店铺以多分组方式加入，不影响原分组）",
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"添加店铺到分组失败: {str(e)}")


@router.delete("/{group_id}/stores/{store_id}")
async def remove_store_from_group(
    group_id: int,
    store_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    try:
        rule = _get_group_rule(db, current_user.tenant_id, group_id)
        if rule == RULE_ALL_AMAZON:
            raise HTTPException(
                status_code=400,
                detail="「全 Amazon 店铺」为动态分组，自动包含全部 Amazon 店铺，不能移除店铺",
            )
        db.execute(
            text("""
                DELETE FROM store_group_stores
                WHERE group_id = :group_id AND store_id = :store_id AND tenant_id = :tenant_id
            """),
            {"store_id": store_id, "group_id": group_id, "tenant_id": current_user.tenant_id},
        )
        db.execute(
            text("""
                UPDATE stores SET group_id = NULL, updated_at = NOW()
                WHERE id = :store_id AND group_id = :group_id AND tenant_id = :tenant_id
            """),
            {"store_id": store_id, "group_id": group_id, "tenant_id": current_user.tenant_id},
        )
        db.commit()
        return {"success": True, "message": "已从分组移除"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"移除失败: {str(e)}")


# ==================== 店铺分组人员管理 ====================

class GroupMemberRequest(BaseModel):
    user_ids: List[int]


@router.get("/{group_id}/members")
async def get_group_members(
    group_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user)
):
    """获取店铺分组人员列表（分组独立人员名单 store_group_users，与店铺权限解耦）"""
    try:
        # 验证分组存在且属于当前租户
        check = db.execute(
            text("SELECT id, rule_type FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id}
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")

        if str(check[1] or "").strip() == RULE_ALL_AMAZON:
            members = _amazon_members(db, current_user.tenant_id)
            return {"success": True, "data": [
                {"id": m["id"], "username": "", "name": m["name"], "email": None} for m in members
            ]}

        rows = db.execute(text("""
            SELECT u.id, u.username, u.nickname, u.email
            FROM store_group_users sgu
            INNER JOIN users u ON u.id = sgu.user_id AND u.deleted_at IS NULL
            WHERE sgu.group_id = :group_id AND sgu.tenant_id = :tid
            ORDER BY COALESCE(NULLIF(u.nickname, ''), u.username) ASC
        """), {"group_id": group_id, "tid": current_user.tenant_id}).fetchall()
        members = [{"id": r[0], "username": r[1], "name": r[2] or r[1], "email": r[3]} for r in rows]
        return {"success": True, "data": members}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取人员列表失败: {str(e)}")


@router.put("/{group_id}/members")
async def set_group_members(
    group_id: int,
    request: GroupMemberRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user)
):
    """设置店铺分组自身人员名单（只写 store_group_users，不改 user_stores，也不影响其他分组）"""
    try:
        # 验证分组存在且属于当前租户
        check = db.execute(
            text("SELECT id, rule_type FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id}
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")
        if str(check[1] or "").strip() == RULE_ALL_AMAZON:
            raise HTTPException(
                status_code=400,
                detail="「全 Amazon 店铺」为动态分组，人员由各店铺原分组维护，不能批量覆盖",
            )

        valid_user_ids = []
        seen = set()
        for user_id in request.user_ids:
            uid = int(user_id)
            if uid in seen:
                continue
            user_check = db.execute(
                text("SELECT id FROM users WHERE id = :uid AND tenant_id = :tid AND deleted_at IS NULL"),
                {"uid": uid, "tid": current_user.tenant_id}
            ).fetchone()
            if user_check:
                seen.add(uid)
                valid_user_ids.append(uid)

        # 只更新本分组的人员名单；绝不删除/修改 user_stores 或其他分组的人员
        db.execute(
            text("DELETE FROM store_group_users WHERE group_id = :gid AND tenant_id = :tid"),
            {"gid": group_id, "tid": current_user.tenant_id},
        )
        for uid in valid_user_ids:
            db.execute(
                text("INSERT INTO store_group_users (tenant_id, group_id, user_id) VALUES (:tid, :gid, :uid)"),
                {"tid": current_user.tenant_id, "gid": group_id, "uid": uid},
            )

        db.commit()
        return {"success": True, "message": f"成功为分组分配 {len(valid_user_ids)} 个人员（不影响其他分组及店铺人员）"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"设置人员失败: {str(e)}")
