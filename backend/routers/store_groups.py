from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text
from database.database import get_db
from dependencies import get_current_user, get_current_admin_user
from models.user import User

router = APIRouter(prefix="/api/store-groups", tags=["store-groups"])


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
        query = text("""
            SELECT sg.id, sg.name, sg.description, sg.created_at,
                   COUNT(DISTINCT s.id) as store_count,
                   GROUP_CONCAT(DISTINCT CONCAT(u.id, ':', COALESCE(NULLIF(u.nickname, ''), u.username)) SEPARATOR '|') as member_pairs
            FROM store_groups sg
            LEFT JOIN stores s ON s.group_id = sg.id AND s.deleted_at IS NULL
            LEFT JOIN user_stores us ON us.store_id = s.id AND us.tenant_id = sg.tenant_id
            LEFT JOIN users u ON u.id = us.user_id AND u.deleted_at IS NULL
            WHERE sg.tenant_id = :tenant_id AND sg.deleted_at IS NULL
            GROUP BY sg.id, sg.name, sg.description, sg.created_at
            ORDER BY sg.created_at DESC
        """)
        rows = db.execute(query, {"tenant_id": current_user.tenant_id}).fetchall()
        groups = []
        for row in rows:
            # 解析 "用户ID:姓名" 对 → 人员列表（分组下所有店铺的人员去重）
            members = []
            if row[5]:
                seen_ids = set()
                for pair in str(row[5]).split("|"):
                    if ":" in pair:
                        uid_str, name = pair.split(":", 1)
                        try:
                            uid = int(uid_str)
                        except ValueError:
                            continue
                        if uid not in seen_ids:
                            seen_ids.add(uid)
                            members.append({"id": uid, "name": name})
            groups.append({
                "id": row[0],
                "name": row[1],
                "description": row[2],
                "created_at": row[3].strftime("%Y-%m-%d %H:%M:%S") if row[3] else "",
                "store_count": int(row[4] or 0),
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
            SELECT sg.id, sg.name, s.id, s.name, s.site
            FROM store_groups sg
            LEFT JOIN stores s ON s.group_id = sg.id AND s.deleted_at IS NULL
            WHERE sg.tenant_id = :tenant_id AND sg.deleted_at IS NULL
            ORDER BY sg.created_at DESC, s.name ASC, s.site ASC
        """), {"tenant_id": current_user.tenant_id}).fetchall()

        groups: dict = {}
        for gid, gname, sid, sname, site in g_rows:
            entry = groups.setdefault(gid, {"id": gid, "name": gname, "stores": []})
            if sid:
                entry["stores"].append({"id": sid, "name": sname, "site": site})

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
                    {"id": g["id"], "name": g["name"], "stores": g["stores"]}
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
                INNER JOIN stores s ON s.group_id = sg.id
                    AND s.deleted_at IS NULL AND s.status = 'active'
                    AND s.platform IS NOT NULL AND s.platform != ''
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
                INNER JOIN stores s ON s.group_id = sg.id
                    AND s.deleted_at IS NULL AND s.status = 'active'
                    AND s.platform IS NOT NULL AND s.platform != ''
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
            text("SELECT id FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id},
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")

        query = text("""
            SELECT s.id, s.name, s.ziniao_account, s.inventory_name, s.platform, s.site, s.status, s.ziniao_start_name
            FROM stores s
            WHERE s.group_id = :group_id AND s.tenant_id = :tenant_id AND s.deleted_at IS NULL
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
            text("SELECT id FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id},
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")

        if not data.store_ids:
            raise HTTPException(status_code=400, detail="请选择要添加的店铺")

        placeholders = ",".join([f":id_{i}" for i in range(len(data.store_ids))])
        params: dict = {f"id_{i}": sid for i, sid in enumerate(data.store_ids)}
        params["tenant_id"] = current_user.tenant_id
        params["group_id"] = group_id

        db.execute(
            text(f"""
                UPDATE stores SET group_id = :group_id, updated_at = NOW()
                WHERE id IN ({placeholders}) AND tenant_id = :tenant_id
            """),
            params,
        )
        db.commit()
        return {"success": True, "message": f"成功添加 {len(data.store_ids)} 个店铺到分组"}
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
    """获取店铺分组关联的人员列表（合并分组下所有店铺的人员）"""
    try:
        # 验证分组存在且属于当前租户
        check = db.execute(
            text("SELECT id FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id}
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")

        # 获取分组下所有店铺的人员（去重）
        query = text("""
            SELECT DISTINCT u.id, u.username, u.nickname, u.email
            FROM users u
            INNER JOIN user_stores us ON u.id = us.user_id
            INNER JOIN stores s ON us.store_id = s.id
            WHERE s.group_id = :group_id AND us.tenant_id = :tid AND u.deleted_at IS NULL
            ORDER BY u.nickname ASC
        """)
        rows = db.execute(query, {"group_id": group_id, "tid": current_user.tenant_id}).fetchall()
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
    """批量为店铺分组下所有店铺设置人员"""
    try:
        # 验证分组存在且属于当前租户
        check = db.execute(
            text("SELECT id FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"),
            {"id": group_id, "tid": current_user.tenant_id}
        ).fetchone()
        if not check:
            raise HTTPException(status_code=404, detail="分组不存在")

        # 获取分组下所有店铺
        stores = db.execute(
            text("SELECT id FROM stores WHERE group_id = :gid AND tenant_id = :tid AND deleted_at IS NULL"),
            {"gid": group_id, "tid": current_user.tenant_id}
        ).fetchall()
        store_ids = [s[0] for s in stores]

        if not store_ids:
            return {"success": True, "message": "分组下没有店铺"}

        # 清空分组下所有店铺的现有人员
        placeholders = ",".join([f":sid_{i}" for i in range(len(store_ids))])
        params = {f"sid_{i}": sid for i, sid in enumerate(store_ids)}
        params["tid"] = current_user.tenant_id
        db.execute(
            text(f"DELETE FROM user_stores WHERE store_id IN ({placeholders}) AND tenant_id = :tid"),
            params
        )

        # 为每个店铺添加人员
        added_count = 0
        for store_id in store_ids:
            for user_id in request.user_ids:
                # 验证用户存在且属于当前租户
                user_check = db.execute(
                    text("SELECT id FROM users WHERE id = :uid AND tenant_id = :tid AND deleted_at IS NULL"),
                    {"uid": user_id, "tid": current_user.tenant_id}
                ).fetchone()
                if not user_check:
                    continue
                db.execute(
                    text("INSERT INTO user_stores (tenant_id, user_id, store_id) VALUES (:tid, :uid, :sid)"),
                    {"tid": current_user.tenant_id, "uid": user_id, "sid": store_id}
                )
                added_count += 1

        db.commit()
        return {"success": True, "message": f"成功为 {len(store_ids)} 个店铺分配 {len(request.user_ids)} 个人员"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"设置人员失败: {str(e)}")
