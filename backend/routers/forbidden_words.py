from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user, PermissionChecker
from models.forbidden_word import ForbiddenWord
from models.user import User

router = APIRouter(prefix="/forbidden-words", tags=["forbidden-words"])

ALLOWED_STATUS = ("draft", "active", "disabled")


def _is_admin(db: Session, user: User) -> bool:
    """判断当前用户是否为 admin 角色（只通过 role_id 检查，与 PermissionChecker 口径一致）"""
    if not user.role_id:
        return False
    role = db.execute(text("""
        SELECT code FROM roles WHERE id = :role_id AND deleted_at IS NULL
    """), {"role_id": user.role_id}).fetchone()
    return bool(role and role[0] == "admin")


def _can_touch(db: Session, user: User, row: ForbiddenWord) -> bool:
    """可操作范围：管理员可操作全部词条，其他用户只能操作自己创建的词条"""
    return _is_admin(db, user) or (row.created_by or "") == (user.username or "")


def _parse_dt(value: Optional[str]):
    """把前端传来的时间字符串解析为 datetime，解析失败返回 None"""
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _serialize(r: ForbiddenWord) -> dict:
    """序列化一行；站点/位置存库为逗号分隔字符串，返回时拆成数组"""
    return {
        "id": r.id,
        "main_word": r.main_word or "",
        "applicable_sites": [s for s in (r.applicable_sites or "").split(",") if s],
        "applicable_positions": [p for p in (r.applicable_positions or "").split(",") if p],
        "recommended_action": r.recommended_action or "",
        "replacement_suggestion": r.replacement_suggestion or "",
        "status": r.status or "draft",
        "effective_time": r.effective_time.strftime("%Y-%m-%d %H:%M") if r.effective_time else "",
        "expiration_time": r.expiration_time.strftime("%Y-%m-%d %H:%M") if r.expiration_time else "",
        "created_by": r.created_by or "",
        "updated_by": r.updated_by or r.created_by or "",
        "updated_at": r.updated_at.strftime("%Y-%m-%d %H:%M") if r.updated_at else "",
    }


class ForbiddenWordPayload(BaseModel):
    main_word: str
    applicable_sites: List[str] = []
    applicable_positions: List[str] = []
    recommended_action: str = ""
    replacement_suggestion: Optional[str] = ""
    status: str = "draft"
    effective_time: Optional[str] = ""
    expiration_time: Optional[str] = ""


@router.get("")
async def list_forbidden_words(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """违禁词条列表（租户隔离+软删除过滤，按更新时间倒序）

    可见范围：仅本租户词条；管理员可见租户内所有创建人的词条，其他用户仅可见自己创建的词条。
    """
    query = db.query(ForbiddenWord).filter(
        ForbiddenWord.tenant_id == current_user.tenant_id,
        ForbiddenWord.is_deleted == 0,
    )
    if not _is_admin(db, current_user):
        query = query.filter(ForbiddenWord.created_by == current_user.username)
    rows = query.order_by(ForbiddenWord.updated_at.desc(), ForbiddenWord.id.desc()).all()
    return {"success": True, "data": [_serialize(r) for r in rows]}


@router.post("", dependencies=[Depends(PermissionChecker("forbidden_word:create"))])
async def create_forbidden_word(
    payload: ForbiddenWordPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """新建词条（保存草稿 status=draft，直接提交 status=active）"""
    word = (payload.main_word or "").strip()
    if not word:
        return {"success": False, "message": "主词不能为空"}
    row = ForbiddenWord(
        tenant_id=current_user.tenant_id,
        main_word=word[:255],
        applicable_sites=",".join(payload.applicable_sites)[:200],
        applicable_positions=",".join(payload.applicable_positions)[:200],
        recommended_action=(payload.recommended_action or "")[:50],
        replacement_suggestion=(payload.replacement_suggestion or "").strip() or None,
        status=payload.status if payload.status in ALLOWED_STATUS else "draft",
        effective_time=_parse_dt(payload.effective_time),
        expiration_time=_parse_dt(payload.expiration_time),
        created_by=current_user.username,
        updated_by=current_user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "data": _serialize(row)}


@router.put("/{word_id}")
async def update_forbidden_word(
    word_id: int,
    payload: ForbiddenWordPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """编辑词条（全量更新可编辑字段）"""
    row = (
        db.query(ForbiddenWord)
        .filter(
            ForbiddenWord.id == word_id,
            ForbiddenWord.tenant_id == current_user.tenant_id,
            ForbiddenWord.is_deleted == 0,
        )
        .first()
    )
    if not row:
        return {"success": False, "message": "词条不存在"}
    if not _can_touch(db, current_user, row):
        return {"success": False, "message": "仅管理员可操作他人创建的词条"}

    word = (payload.main_word or "").strip()
    if not word:
        return {"success": False, "message": "主词不能为空"}

    row.main_word = word[:255]
    row.applicable_sites = ",".join(payload.applicable_sites)[:200]
    row.applicable_positions = ",".join(payload.applicable_positions)[:200]
    row.recommended_action = (payload.recommended_action or "")[:50]
    row.replacement_suggestion = (payload.replacement_suggestion or "").strip() or None
    if payload.status in ALLOWED_STATUS:
        row.status = payload.status
    row.effective_time = _parse_dt(payload.effective_time)
    row.expiration_time = _parse_dt(payload.expiration_time)
    row.updated_by = current_user.username
    db.commit()
    db.refresh(row)
    return {"success": True, "data": _serialize(row)}


@router.put("/{word_id}/status")
async def update_forbidden_word_status(
    word_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """切换启用/停用状态"""
    status = (payload or {}).get("status")
    if status not in ALLOWED_STATUS:
        return {"success": False, "message": "状态不合法"}
    row = (
        db.query(ForbiddenWord)
        .filter(
            ForbiddenWord.id == word_id,
            ForbiddenWord.tenant_id == current_user.tenant_id,
            ForbiddenWord.is_deleted == 0,
        )
        .first()
    )
    if not row:
        return {"success": False, "message": "词条不存在"}
    if not _can_touch(db, current_user, row):
        return {"success": False, "message": "仅管理员可操作他人创建的词条"}
    row.status = status
    row.updated_by = current_user.username
    db.commit()
    db.refresh(row)
    return {"success": True, "data": _serialize(row)}


@router.delete("/{word_id}")
async def delete_forbidden_word(
    word_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """软删除词条"""
    row = (
        db.query(ForbiddenWord)
        .filter(
            ForbiddenWord.id == word_id,
            ForbiddenWord.tenant_id == current_user.tenant_id,
            ForbiddenWord.is_deleted == 0,
        )
        .first()
    )
    if not row:
        return {"success": False, "message": "词条不存在"}
    if not _can_touch(db, current_user, row):
        return {"success": False, "message": "仅管理员可操作他人创建的词条"}
    row.is_deleted = 1
    row.updated_by = current_user.username
    db.commit()
    return {"success": True}
