"""OA 工作台模块可见性配置：管理员按「部门 × 角色」设置各角色可查看的模块"""
import json
from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user, get_current_admin_user
from models.department import UserDepartment
from models.oa import OaModulePerm
from models.user import User

router = APIRouter(prefix="/oa-extra/module-perms", tags=["oa-extra-module-perms"])


class PermItemIn(BaseModel):
    department_id: int = 0  # 0 = 全部部门
    role_id: int = 0        # 0 = 全部角色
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
        "department_id": p.department_id or 0,
        "role_id": p.role_id or 0,
        "modules": mods,
        "updated_by": p.updated_by,
    }


@router.get("")
def list_perms(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """管理员返回全部配置；普通用户返回自己命中的配置合并结果（并集）"""
    rows = db.query(OaModulePerm).filter(OaModulePerm.deleted_at.is_(None)).all()
    is_admin = (user.role or "").lower() in ("admin", "administrator")
    if is_admin:
        return {"success": True, "data": {"all": [_serialize(p) for p in rows], "mine": None}}
    # 用户命中组合：全部角色 + 自己的每个 (部门, 角色)
    combos = {(0, 0)}
    uds = db.query(UserDepartment).filter(
        UserDepartment.user_id == user.id, UserDepartment.deleted_at.is_(None)).all()
    for ud in uds:
        combos.add((ud.department_id, user.role_id or 0))
    mine: set = set()
    for p in rows:
        key = (p.department_id or 0, p.role_id or 0)
        if key in combos:
            try:
                mine.update(json.loads(p.modules or "[]"))
            except Exception:
                pass
    return {"success": True, "data": {"all": None, "mine": sorted(mine)}}


@router.post("")
def save_perms(data: PermSaveIn, db: Session = Depends(get_db),
               user: User = Depends(get_current_admin_user)):
    """管理员批量保存（按 部门+角色 upsert；传空 modules 表示恢复默认全部可见→删除该行）"""
    changed = 0
    for item in data.items:
        row = db.query(OaModulePerm).filter(
            OaModulePerm.department_id == item.department_id,
            OaModulePerm.role_id == item.role_id,
            OaModulePerm.deleted_at.is_(None)).first()
        if not item.modules:
            if row:
                row.deleted_at = __import__("datetime").datetime.now()
                changed += 1
            continue
        if row:
            row.modules = json.dumps(item.modules, ensure_ascii=False)
            row.updated_by = user.username
        else:
            db.add(OaModulePerm(
                tenant_id=user.tenant_id if hasattr(user, "tenant_id") else 0,
                department_id=item.department_id,
                role_id=item.role_id,
                modules=json.dumps(item.modules, ensure_ascii=False),
                updated_by=user.username,
            ))
        changed += 1
    db.commit()
    return {"success": True, "data": {"changed": changed}}
