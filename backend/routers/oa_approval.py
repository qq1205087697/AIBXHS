"""OA 统一审批中台 API

- 流程模板配置（管理员）
- 待办 / 我发起的 / 我已审批 / 抄送中心
- 通过 / 驳回 / 撤回 / 转交 / 加签 / 抄送
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user
from models.user import User
from services import approval_service as svc

router = APIRouter(prefix="/api/oa/approval", tags=["OA审批中台"])


class FlowUpdateIn(BaseModel):
    name: Optional[str] = None
    steps: List[dict] = []


class ActionIn(BaseModel):
    comment: str = ""


class TransferIn(BaseModel):
    to_username: str
    comment: str = ""


class AddSignIn(BaseModel):
    usernames: List[str] = []
    comment: str = ""


class CcIn(BaseModel):
    usernames: List[str] = []
    comment: str = ""


def _require_admin(db: Session, user: User) -> None:
    if not svc.is_admin_like(db, user):
        raise HTTPException(status_code=403, detail="仅管理员可管理审批流程")


@router.get("/flows")
def list_approval_flows(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _require_admin(db, current_user)
    return {"success": True, "data": svc.list_flows(db, current_user.tenant_id)}


@router.put("/flows/{biz_type}")
def update_approval_flow(biz_type: str, payload: FlowUpdateIn, db: Session = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    _require_admin(db, current_user)
    body = payload.model_dump() if hasattr(payload, "model_dump") else payload.dict()
    data = svc.save_flow(db, current_user.tenant_id, biz_type, body, current_user)
    return {"success": True, "data": data}


@router.get("/instances")
def list_approval_instances(scope: str = "todo", biz_type: str = "", status: str = "",
                            keyword: str = "", db: Session = Depends(get_db),
                            current_user: User = Depends(get_current_user)):
    data = svc.list_instances(db, current_user, scope=scope, biz_type=biz_type,
                              status=status, keyword=keyword)
    return {"success": True, "data": data}


@router.get("/instances/{instance_id}")
def get_approval_instance(instance_id: int, db: Session = Depends(get_db),
                          current_user: User = Depends(get_current_user)):
    return {"success": True, "data": svc.get_instance_detail(db, instance_id, current_user)}


@router.post("/instances/{instance_id}/approve")
def approve_instance(instance_id: int, payload: ActionIn, db: Session = Depends(get_db),
                     current_user: User = Depends(get_current_user)):
    res = svc.approve_instance(db, instance_id, current_user, payload.comment)
    return {"success": True, "data": {**res, "detail": svc.get_instance_detail(db, instance_id, current_user)}}


@router.post("/instances/{instance_id}/reject")
def reject_instance(instance_id: int, payload: ActionIn, db: Session = Depends(get_db),
                    current_user: User = Depends(get_current_user)):
    res = svc.reject_instance(db, instance_id, current_user, payload.comment)
    return {"success": True, "data": {**res, "detail": svc.get_instance_detail(db, instance_id, current_user)}}


@router.post("/instances/{instance_id}/withdraw")
def withdraw_instance(instance_id: int, payload: Optional[ActionIn] = None, db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    res = svc.withdraw_instance(db, instance_id, current_user, (payload.comment if payload else "") or "")
    return {"success": True, "data": {**res, "detail": svc.get_instance_detail(db, instance_id, current_user)}}


@router.post("/instances/{instance_id}/transfer")
def transfer_instance(instance_id: int, payload: TransferIn, db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    res = svc.transfer_instance(db, instance_id, current_user, payload.to_username, payload.comment)
    return {"success": True, "data": {**res, "detail": svc.get_instance_detail(db, instance_id, current_user)}}


@router.post("/instances/{instance_id}/add-sign")
def add_sign_instance(instance_id: int, payload: AddSignIn, db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    res = svc.add_sign_instance(db, instance_id, current_user, payload.usernames, payload.comment)
    return {"success": True, "data": {**res, "detail": svc.get_instance_detail(db, instance_id, current_user)}}


@router.post("/instances/{instance_id}/cc")
def add_cc_instance(instance_id: int, payload: CcIn, db: Session = Depends(get_db),
                    current_user: User = Depends(get_current_user)):
    res = svc.add_cc_instance(db, instance_id, current_user, payload.usernames, payload.comment)
    return {"success": True, "data": {**res, "detail": svc.get_instance_detail(db, instance_id, current_user)}}


@router.get("/cc")
def list_my_cc(only_unread: bool = False, db: Session = Depends(get_db),
               current_user: User = Depends(get_current_user)):
    return {"success": True, "data": svc.list_my_cc(db, current_user, only_unread)}


@router.post("/cc/{cc_id}/read")
def read_cc(cc_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return svc.mark_cc_read(db, current_user, cc_id)


@router.get("/stats")
def approval_statistics(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return {"success": True, "data": svc.approval_stats(db, current_user)}


@router.get("/dashboard")
def approval_dashboard(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """审批看板（管理员）：按业务类型/部门统计、平均耗时、通过率、待办积压"""
    return {"success": True, "data": svc.approval_dashboard(db, current_user)}
