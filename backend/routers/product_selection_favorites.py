"""选品收藏夹路由：加入/取消收藏、收藏列表、定时提醒设置"""
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user
from models.user import User
from models.product_selection_favorite import ProductSelectionFavorite
from services.selection_favorite_service import (
    VALID_FREQUENCIES,
    compute_next_notify_at,
    parse_hhmm,
)

router = APIRouter(prefix="/api/product-selection/favorites", tags=["product-selection-favorites"])


class FavoriteCreate(BaseModel):
    selection_ids: List[int] = []


class FavoriteSettings(BaseModel):
    note: Optional[str] = None
    notify_enabled: Optional[bool] = None
    notify_frequency: Optional[str] = None  # daily / weekly / once
    notify_time: Optional[str] = None       # HH:MM
    notify_weekday: Optional[int] = None    # 1-7（周一=1）
    notify_once_at: Optional[str] = None    # YYYY-MM-DD HH:MM(:SS)


class FavoriteBatchSettings(FavoriteSettings):
    selection_ids: List[int] = []


def _fmt_dt(value) -> Optional[str]:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else None


def _parse_datetime(value: str) -> Optional[datetime]:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(value, fmt)
        except (TypeError, ValueError):
            continue
    return None


def _apply_settings(fav: ProductSelectionFavorite, payload: FavoriteSettings, now: datetime) -> None:
    """把请求里的提醒配置写入收藏记录，并重算下次提醒时间"""
    if payload.note is not None:
        fav.note = (payload.note or "")[:500]

    if payload.notify_frequency is not None:
        frequency = (payload.notify_frequency or "").strip()
        if frequency not in VALID_FREQUENCIES:
            raise HTTPException(status_code=400, detail="提醒频率仅支持 daily/weekly/once")
        fav.notify_frequency = frequency

    if payload.notify_time is not None:
        hm = parse_hhmm(payload.notify_time)
        if not hm:
            raise HTTPException(status_code=400, detail="提醒时间格式应为 HH:MM")
        fav.notify_time = f"{hm[0]:02d}:{hm[1]:02d}"

    if payload.notify_weekday is not None:
        if not 1 <= int(payload.notify_weekday) <= 7:
            raise HTTPException(status_code=400, detail="每周提醒日需在 1-7 之间")
        fav.notify_weekday = int(payload.notify_weekday)

    if payload.notify_once_at is not None:
        once_at = _parse_datetime(payload.notify_once_at)
        if not once_at:
            raise HTTPException(status_code=400, detail="仅一次提醒时间格式不正确")
        fav.notify_once_at = once_at

    if payload.notify_enabled is not None:
        fav.notify_enabled = 1 if payload.notify_enabled else 0

    if fav.notify_enabled:
        nxt = compute_next_notify_at(
            fav.notify_frequency or "daily",
            fav.notify_time or "09:00",
            fav.notify_weekday,
            fav.notify_once_at,
            now,
        )
        if nxt is None:
            if (fav.notify_frequency or "daily") == "once":
                raise HTTPException(status_code=400, detail="仅一次提醒时间必须晚于当前时间")
            raise HTTPException(status_code=400, detail="提醒时间配置不正确")
        fav.next_notify_at = nxt
    else:
        fav.next_notify_at = None


_FAV_SELECT = """
    SELECT f.id AS favorite_id, f.selection_id, f.note, f.notify_enabled,
           f.notify_frequency, f.notify_time, f.notify_weekday,
           f.next_notify_at, f.last_notified_at, f.created_at,
           ps.product_title, ps.asin, ps.site, ps.image_url, ps.price, ps.rating,
           ps.monthly_sales, ps.composite_score, ps.status, ps.url,
           ps.created_at AS selection_created_at
    FROM product_selection_favorites f
    INNER JOIN product_selections ps
        ON ps.id = f.selection_id AND ps.deleted_at IS NULL
    WHERE f.user_id = :uid AND f.tenant_id = :tid AND f.deleted_at IS NULL
"""


def _row_to_favorite(row) -> dict:
    return {
        "id": row[1],
        "favorite_id": row[0],
        "favorite_note": row[2] or "",
        "notify_enabled": bool(row[3]),
        "notify_frequency": row[4] or "daily",
        "notify_time": row[5] or "09:00",
        "notify_weekday": row[6],
        "next_notify_at": _fmt_dt(row[7]),
        "last_notified_at": _fmt_dt(row[8]),
        "favorited_at": _fmt_dt(row[9]),
        "product_title": row[10] or "",
        "asin": row[11] or "",
        "site": row[12] or "",
        "image_url": row[13] or "",
        "price": float(row[14]) if row[14] is not None else None,
        "rating": float(row[15]) if row[15] is not None else None,
        "monthly_sales": row[16],
        "composite_score": float(row[17]) if row[17] is not None else None,
        "status": row[18] or "",
        "url": row[19] or "",
        "created_at": _fmt_dt(row[20]),
    }


@router.get("/")
async def list_favorites(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """当前用户的收藏列表（含提醒配置）"""
    try:
        params = {
            "uid": current_user.id,
            "tid": current_user.tenant_id,
            "limit": page_size,
            "offset": (page - 1) * page_size,
        }
        where_extra = ""
        if search:
            where_extra = (
                " AND (ps.product_title LIKE :search OR ps.asin LIKE :search "
                "      OR f.note LIKE :search)"
            )
            params["search"] = f"%{search}%"

        total = db.execute(
            text(f"SELECT COUNT(*) FROM ({_FAV_SELECT}{where_extra}) t"), params
        ).scalar() or 0

        rows = db.execute(
            text(f"{_FAV_SELECT}{where_extra} ORDER BY f.created_at DESC, f.id DESC "
                 "LIMIT :limit OFFSET :offset"),
            params,
        ).fetchall()

        return {
            "success": True,
            "data": [_row_to_favorite(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取收藏列表失败: {str(e)}")


@router.get("/ids")
async def list_favorite_ids(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """当前用户已收藏的选品ID列表（用于列表星标状态）"""
    try:
        rows = db.execute(text(
            "SELECT f.selection_id FROM product_selection_favorites f "
            "INNER JOIN product_selections ps "
            "  ON ps.id = f.selection_id AND ps.deleted_at IS NULL "
            "WHERE f.user_id = :uid AND f.tenant_id = :tid AND f.deleted_at IS NULL"
        ), {"uid": current_user.id, "tid": current_user.tenant_id}).fetchall()
        return {"success": True, "data": [r[0] for r in rows]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取收藏状态失败: {str(e)}")


@router.post("/")
async def add_favorites(
    payload: FavoriteCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """批量加入收藏夹（重复收藏自动忽略）"""
    ids = sorted({int(i) for i in (payload.selection_ids or [])})
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要收藏的选品")
    try:
        valid_rows = db.execute(text(
            "SELECT id FROM product_selections "
            f"WHERE tenant_id = :tid AND deleted_at IS NULL AND id IN ({','.join(str(i) for i in ids)})"
        ), {"tid": current_user.tenant_id}).fetchall()
        valid_ids = [r[0] for r in valid_rows]
        if not valid_ids:
            raise HTTPException(status_code=404, detail="选品记录不存在")

        result = db.execute(text(
            "INSERT IGNORE INTO product_selection_favorites "
            "(tenant_id, user_id, selection_id, notify_enabled, notify_frequency, notify_time, created_at, updated_at) "
            "VALUES (:tid, :uid, :sid, 0, 'daily', '09:00', NOW(), NOW())"
        ), [{"tid": current_user.tenant_id, "uid": current_user.id, "sid": sid} for sid in valid_ids])
        db.commit()
        return {"success": True, "added": result.rowcount or 0, "count": len(valid_ids)}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"加入收藏失败: {str(e)}")


@router.put("/{selection_id}")
async def update_favorite(
    selection_id: int,
    payload: FavoriteSettings,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """更新单个收藏的备注与定时提醒设置"""
    try:
        fav = db.query(ProductSelectionFavorite).filter(
            ProductSelectionFavorite.user_id == current_user.id,
            ProductSelectionFavorite.tenant_id == current_user.tenant_id,
            ProductSelectionFavorite.selection_id == selection_id,
            ProductSelectionFavorite.deleted_at.is_(None),
        ).first()
        if not fav:
            raise HTTPException(status_code=404, detail="收藏记录不存在")

        _apply_settings(fav, payload, datetime.now())
        db.commit()
        return {
            "success": True,
            "data": {
                "selection_id": selection_id,
                "next_notify_at": _fmt_dt(fav.next_notify_at),
                "notify_enabled": bool(fav.notify_enabled),
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"更新提醒设置失败: {str(e)}")


@router.post("/batch-settings")
async def batch_update_settings(
    payload: FavoriteBatchSettings,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """批量设置提醒（应用于选中的收藏）"""
    ids = sorted({int(i) for i in (payload.selection_ids or [])})
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要设置提醒的收藏")
    try:
        favorites = db.query(ProductSelectionFavorite).filter(
            ProductSelectionFavorite.user_id == current_user.id,
            ProductSelectionFavorite.tenant_id == current_user.tenant_id,
            ProductSelectionFavorite.selection_id.in_(ids),
            ProductSelectionFavorite.deleted_at.is_(None),
        ).all()
        if not favorites:
            raise HTTPException(status_code=404, detail="收藏记录不存在")

        now = datetime.now()
        for fav in favorites:
            _apply_settings(fav, payload, now)
        db.commit()
        return {"success": True, "updated": len(favorites)}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"批量设置提醒失败: {str(e)}")


@router.post("/batch-remove")
async def batch_remove_favorites(
    payload: FavoriteCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """批量移出收藏夹"""
    ids = sorted({int(i) for i in (payload.selection_ids or [])})
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要移出收藏夹的选品")
    try:
        deleted = db.query(ProductSelectionFavorite).filter(
            ProductSelectionFavorite.user_id == current_user.id,
            ProductSelectionFavorite.tenant_id == current_user.tenant_id,
            ProductSelectionFavorite.selection_id.in_(ids),
        ).delete(synchronize_session=False)
        db.commit()
        return {"success": True, "removed": deleted or 0}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"移出收藏夹失败: {str(e)}")


@router.delete("/{selection_id}")
async def remove_favorite(
    selection_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """取消收藏"""
    try:
        deleted = db.query(ProductSelectionFavorite).filter(
            ProductSelectionFavorite.user_id == current_user.id,
            ProductSelectionFavorite.tenant_id == current_user.tenant_id,
            ProductSelectionFavorite.selection_id == selection_id,
        ).delete(synchronize_session=False)
        db.commit()
        if not deleted:
            raise HTTPException(status_code=404, detail="收藏记录不存在")
        return {"success": True}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"取消收藏失败: {str(e)}")
