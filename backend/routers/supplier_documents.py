"""供应商资料附件路由（2026-12-09）

供应商需要上传的四类资料：价格表 / 轨迹表 / 税金单 / 签收证明。
文件存 TOS（supplier-docs/ 目录），记录存 supplier_documents 表（软删除）。

供应商资料独立权限（与「供应商管理」页面权限分离）：
- 查看/下载：supplier_document:view
- 上传：supplier_document:upload
- 删除：supplier_document:delete
"""
import asyncio
import logging
import os
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Depends, Query, UploadFile, File, Form
from pydantic import BaseModel
from typing import Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

from database.database import get_db
from dependencies import PermissionChecker
from models.user import User
from services import tos_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/supplier-documents", tags=["supplier_documents"])

DOC_TYPES = {
    "price_list": "价格表",
    "tracking": "轨迹表",
    "tax": "税金单",
    "receipt": "签收证明",
}

ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
               ".pdf", ".xlsx", ".xls", ".csv", ".doc", ".docx", ".zip"}
MAX_FILE_SIZE = 20 * 1024 * 1024  # 20MB

# ===== 供应商资料 TOS 存储规范（2026-12-09）=====
# 目录：uploads/supplier-docs/
# 对象名：{供应商ID}_{类型码}_{时间戳}{rand4}.{ext}
#   类型码 = price_list(价格表) / tracking(轨迹表) / tax(税金单) / receipt(签收证明)
#   示例：12_price_list_20261209183045_a3f2.xlsx
# - 扩展名保留原始文件后缀；原始文件名存库 file_name 字段，下载展示用原名
# - rand4 = uuid4 前 4 位，避免同一供应商同秒上传多份同类型文件时对象 key 撞车


class SupplierDocumentDelete(BaseModel):
    pass


def _get_own_supplier_id(db: Session, current_user) -> Optional[int]:
    """当前登录账号绑定的供应商 ID（供应商自助账号只能看自己的数据）"""
    row = db.execute(text("""
        SELECT id FROM suppliers
        WHERE tenant_id = :tid AND user_id = :uid AND deleted_at IS NULL
        LIMIT 1
    """), {"tid": current_user.tenant_id, "uid": current_user.id}).fetchone()
    return row[0] if row else None


def _validate_doc_type(doc_type: str) -> str:
    doc_type = (doc_type or "").strip()
    if doc_type not in DOC_TYPES:
        raise HTTPException(status_code=400, detail=f"附件类型不合法，仅支持：{'、'.join(f'{k}({v})' for k, v in DOC_TYPES.items())}")
    return doc_type


@router.get("/")
async def list_supplier_documents(
    supplier_id: Optional[int] = None,
    doc_type: Optional[str] = None,
    search: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("supplier_document:view")),
):
    """附件列表（分页），支持按供应商/类型/文件名或供应商名搜索"""
    try:
        where = ["sd.tenant_id = :tid", "sd.deleted_at IS NULL", "s.deleted_at IS NULL"]
        params = {"tid": current_user.tenant_id}
        own_sid = _get_own_supplier_id(db, current_user)
        if own_sid:
            # 供应商自助账号强制只看自己绑定的供应商资料
            where.append("sd.supplier_id = :own_sid")
            params["own_sid"] = own_sid
        elif supplier_id:
            where.append("sd.supplier_id = :supplier_id")
            params["supplier_id"] = supplier_id
        if doc_type:
            where.append("sd.doc_type = :doc_type")
            params["doc_type"] = _validate_doc_type(doc_type)
        if search:
            where.append("(sd.file_name LIKE :search OR s.name LIKE :search OR sd.notes LIKE :search)")
            params["search"] = f"%{search}%"
        where_clause = " AND ".join(where)

        total = db.execute(text(
            f"SELECT COUNT(*) FROM supplier_documents sd "
            f"JOIN suppliers s ON s.id = sd.supplier_id WHERE {where_clause}"
        ), params).scalar() or 0

        rows = db.execute(text(f"""
            SELECT sd.id, sd.supplier_id, s.name AS supplier_name, sd.doc_type,
                   sd.file_url, sd.file_name, sd.notes,
                   sd.uploaded_by_name, sd.created_at
            FROM supplier_documents sd
            JOIN suppliers s ON s.id = sd.supplier_id
            WHERE {where_clause}
            ORDER BY sd.created_at DESC, sd.id DESC
            LIMIT :limit OFFSET :offset
        """), {**params, "limit": page_size, "offset": (page - 1) * page_size}).fetchall()

        data = []
        for r in rows:
            data.append({
                "id": r[0],
                "supplier_id": r[1],
                "supplier_name": r[2] or "",
                "doc_type": r[3],
                "doc_type_label": DOC_TYPES.get(r[3], r[3]),
                "file_url": r[4] or "",
                "file_name": r[5] or "",
                "notes": r[6] or "",
                "uploaded_by_name": r[7] or "",
                "created_at": r[8].strftime("%Y-%m-%d %H:%M:%S") if r[8] else "",
            })
        return {"success": True, "data": data, "total": total, "page": page, "page_size": page_size}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取供应商资料失败: {str(e)}")


@router.get("/type-options")
async def doc_type_options():
    """附件类型选项（供前端下拉）"""
    return {"success": True, "data": [{"value": k, "label": v} for k, v in DOC_TYPES.items()]}


@router.post("/")
async def upload_supplier_document(
    supplier_id: int = Form(...),
    doc_type: str = Form(...),
    notes: str = Form(""),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("supplier_document:upload")),
):
    """上传供应商资料附件（单文件；前端多选时逐个调用）"""
    _validate_doc_type(doc_type)

    sup = db.execute(text(
        "SELECT id, name FROM suppliers WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
    ), {"id": supplier_id, "tid": current_user.tenant_id}).fetchone()
    if not sup:
        raise HTTPException(status_code=404, detail="供应商不存在")

    filename = file.filename or "attachment"
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型 {ext or '未知'}，支持: {', '.join(sorted(ALLOWED_EXT))}")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="文件内容为空")
    if len(file_bytes) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="文件大小不能超过 20MB")

    try:
        custom_name = f"{supplier_id}_{doc_type}_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:4]}"
        url = await asyncio.to_thread(
            tos_service.upload_file, file_bytes, filename,
            subdir="supplier-docs", custom_name=custom_name,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文件上传存储失败: {str(e)}")

    try:
        result = db.execute(text("""
            INSERT INTO supplier_documents
                (tenant_id, supplier_id, doc_type, file_url, file_name, notes,
                 uploaded_by, uploaded_by_name, created_at, updated_at)
            VALUES (:tid, :sid, :dtype, :url, :fname, :notes, :uid, :uname, NOW(), NOW())
        """), {
            "tid": current_user.tenant_id,
            "sid": supplier_id,
            "dtype": doc_type,
            "url": url,
            "fname": filename,
            "notes": (notes or "").strip() or None,
            "uid": current_user.id,
            "uname": current_user.nickname or current_user.username or "",
        })
        db.commit()
        doc_id = result.lastrowid
        logger.info("供应商资料上传: %s(%s) %s %s", sup[1], supplier_id, DOC_TYPES[doc_type], filename)
        return {
            "success": True,
            "message": "上传成功",
            "data": {"id": doc_id, "file_url": url, "file_name": filename,
                     "doc_type": doc_type, "doc_type_label": DOC_TYPES[doc_type]},
        }
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"保存供应商资料失败: {str(e)}")


@router.delete("/{doc_id}")
async def delete_supplier_document(
    doc_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("supplier_document:delete")),
):
    """删除供应商资料（软删除；TOS 文件保留以备审计）"""
    try:
        row = db.execute(text(
            "SELECT id FROM supplier_documents WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
        ), {"id": doc_id, "tid": current_user.tenant_id}).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="附件不存在或已删除")

        db.execute(text(
            "UPDATE supplier_documents SET deleted_at = NOW(), updated_at = NOW() WHERE id = :id"
        ), {"id": doc_id})
        db.commit()
        return {"success": True, "message": "删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"删除供应商资料失败: {str(e)}")
