"""OA 外出申请（独立数据表 + 统一审批引擎）"""
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user
from models.user import User
from services import approval_service as svc
from services.oa_audit import log_oa_action

router = APIRouter(prefix="/api/oa/outing", tags=["OA外出申请"])


class OutingCreateIn(BaseModel):
    outing_type: str = "外出"
    reason: str = ""
    start_at: str = ""
    end_at: str = ""
    address: str = ""
    attachments: List[str] = []


class OutingReviewIn(BaseModel):
    status: str
    approve_note: str = ""


# 导入时幂等迁移历史存放在 admin_robot_items 的外出申请
try:
    svc.migrate_legacy_outings()
except Exception as _e:  # pragma: no cover
    print("迁移历史外出申请失败:", _e)


@router.get("/requests")
def list_outing_requests(scope: str = "mine", db: Session = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    admin = svc.is_admin_like(db, current_user)
    q = "SELECT * FROM oa_outing_requests WHERE tenant_id=:t"
    params = {"t": current_user.tenant_id}
    if not (admin and scope == "all"):
        q += " AND username=:u"
        params["u"] = current_user.username
    rows = db.execute(text(q + " ORDER BY id DESC LIMIT 200"), params).mappings().all()
    return {"success": True, "data": [svc.serialize_outing(dict(r)) for r in rows]}


@router.post("/requests")
def create_outing_request(payload: OutingCreateIn, db: Session = Depends(get_db),
                          current_user: User = Depends(get_current_user)):
    reason = (payload.reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="请填写外出事由")
    outing_type = (payload.outing_type or "外出").strip()[:50]
    attachments = [str(x).strip() for x in (payload.attachments or []) if str(x).strip()]
    db.execute(text(
        "INSERT INTO oa_outing_requests (tenant_id, username, nickname, outing_type, reason, "
        "start_at, end_at, address, attachments_json, status) "
        "VALUES (:t, :u, :n, :ot, :rs, :sa, :ea, :ad, :att, '待审批')"
    ), {"t": current_user.tenant_id, "u": current_user.username,
        "n": current_user.nickname or current_user.username, "ot": outing_type, "rs": reason,
        "sa": (payload.start_at or "").strip()[:30], "ea": (payload.end_at or "").strip()[:30],
        "ad": (payload.address or "").strip()[:255],
        "att": json.dumps(attachments, ensure_ascii=False)})
    new_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
    svc.create_instance(
        db, current_user, "outing", int(new_id),
        title=f"{outing_type}：{reason[:40]}", summary=reason[:200],
    )
    db.commit()
    row = db.execute(text("SELECT * FROM oa_outing_requests WHERE id=:i"), {"i": new_id}).mappings().first()
    return {"success": True, "data": svc.serialize_outing(dict(row))}


@router.patch("/requests/{request_id}/review")
def review_outing_request(request_id: int, payload: OutingReviewIn, db: Session = Depends(get_db),
                          current_user: User = Depends(get_current_user)):
    if payload.status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="审批状态不合法")
    svc.review_via_approval(db, "outing", request_id, current_user, payload.status,
                            (payload.approve_note or "").strip())
    row = db.execute(text(
        "SELECT * FROM oa_outing_requests WHERE id=:i AND tenant_id=:t"
    ), {"i": request_id, "t": current_user.tenant_id}).mappings().first()
    return {"success": True, "data": svc.serialize_outing(dict(row)) if row else None}


@router.delete("/requests/{request_id}")
def delete_outing_request(request_id: int, db: Session = Depends(get_db),
                          current_user: User = Depends(get_current_user)):
    row = db.execute(text(
        "SELECT * FROM oa_outing_requests WHERE id=:i AND tenant_id=:t"
    ), {"i": request_id, "t": current_user.tenant_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="外出申请不存在")
    admin = svc.is_admin_like(db, current_user)
    if not admin:
        if row["username"] != current_user.username:
            raise HTTPException(status_code=403, detail="只能撤回自己的外出申请")
        if (row["status"] or "待审批") != "待审批":
            raise HTTPException(status_code=400, detail="已审批的外出申请不能撤回")
    svc.cancel_open_instance(db, current_user.tenant_id, "outing", request_id, current_user, "外出申请已删除")
    log_oa_action(db, current_user, "删除外出申请", target_type="outing", target_id=request_id,
                  target_name=f"{row['nickname'] or row['username']} {row['outing_type'] or ''}",
                  summary=f"删除 {row['nickname'] or row['username']} 的外出申请（{row['outing_type'] or ''}）")
    db.execute(text("DELETE FROM oa_outing_requests WHERE id=:i AND tenant_id=:t"),
               {"i": request_id, "t": current_user.tenant_id})
    db.commit()
    return {"success": True}
