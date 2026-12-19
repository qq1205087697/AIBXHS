"""OA 工作台模块可见性配置：管理员按「角色」设置各角色可查看的模块（不再区分部门）"""
import json
from typing import List

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user, get_current_admin_user
from models.oa import OaModulePerm
from models.user import User

router = APIRouter(prefix="/oa-extra/module-perms", tags=["oa-extra-module-perms"])


class PermItemIn(BaseModel):
    department_id: int = 0  # 兼容旧入参，统一按 0 存储（不再区分部门）
    role_id: int = 0        # 0 = 全部角色（全局兜底）
    modules: List[str] = []


class PermSaveIn(BaseModel):
    items: List[PermItemIn] = []


def _serialize(p: OaModulePerm) -> dict:
    try:
        mods = json.loads(p.modules or "[]")
    except Exception:
        mods = []
    return {
        "id": p.id,
        "department_id": 0,
        "role_id": p.role_id or 0,
        "modules": mods,
        "updated_by": p.updated_by,
    }


def _is_admin_like(user: User) -> bool:
    return (getattr(user, "role", "") or "").lower() in ("admin", "administrator", "hr")


@router.get("")
def list_perms(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """管理员返回全部角色配置；普通用户返回按角色命中的配置合并结果（并集）。
    命中规则：配置行角色 = 0（全部角色）或用户角色 → 取并集；没有任何命中配置则为空（OA 不可见）"""
    rows = db.query(OaModulePerm).filter(
        OaModulePerm.deleted_at.is_(None),
        OaModulePerm.tenant_id == (user.tenant_id or 0)).all()
    if _is_admin_like(user):
        return {"success": True, "data": {"all": [_serialize(p) for p in rows], "mine": None}}
    my_role_id = user.role_id or 0
    mine: set = set()
    for p in rows:
        if (p.role_id or 0) == 0 or p.role_id == my_role_id:
            try:
                mine.update(json.loads(p.modules or "[]"))
            except Exception:
                pass
    return {"success": True, "data": {"all": None, "mine": sorted(mine)}}


@router.post("")
def save_perms(data: PermSaveIn, db: Session = Depends(get_db),
               user: User = Depends(get_current_admin_user)):
    """管理员按角色保存（role_id 唯一；department_id 固定写 0）。
    空 modules 也会保存为空配置（该角色 OA 不可见任何内容），不再删除行。"""
    changed = 0
    my_tenant = getattr(user, "tenant_id", 0) or 0
    for item in data.items:
        rows = db.query(OaModulePerm).filter(
            OaModulePerm.department_id == 0,
            OaModulePerm.role_id == item.role_id,
            OaModulePerm.tenant_id == my_tenant,
            OaModulePerm.deleted_at.is_(None)).order_by(OaModulePerm.id.asc()).all()
        mods_json = json.dumps(list(dict.fromkeys(item.modules or [])), ensure_ascii=False)
        if rows:
            row = rows[0]
            row.modules = mods_json
            row.updated_by = user.username
            for extra in rows[1:]:
                extra.deleted_at = __import__("datetime").datetime.now()
        else:
            db.add(OaModulePerm(
                tenant_id=my_tenant,
                department_id=0,
                role_id=item.role_id,
                modules=mods_json,
                updated_by=user.username,
            ))
        changed += 1
    db.commit()
    return {"success": True, "data": {"changed": changed}}
