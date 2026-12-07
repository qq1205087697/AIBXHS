"""OA请假扩展路由：事假附件、主管代请、调休日期（oa.py/oa_ext.py 为 pyc 不可改，扩展功能挂这里）"""
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user, get_current_admin_user
from models.oa import OaLeaveRequest, OaCompDay
from models.notify_bot import NotifyNode
from models.user import User

router = APIRouter(prefix="/oa-extra/leave", tags=["oa-extra-leave"])


class AttachmentSave(BaseModel):
    leave_id: int
    attachments: List[str] = []


class ProxyItem(BaseModel):
    username: str
    nickname: Optional[str] = None
    leave_type: Optional[str] = None  # 员工请假类型：事假/年假/病假等
    reason: Optional[str] = None
    start_at: str
    end_at: str


class ProxyCreate(BaseModel):
    items: List[ProxyItem]


def _is_admin(user: User) -> bool:
    role = (getattr(user, "role", "") or "").lower()
    return role in ("admin", "administrator")


def _is_supervisor(user: User) -> bool:
    if _is_admin(user):
        return True
    role = (getattr(user, "role", "") or "")
    nickname = (getattr(user, "nickname", "") or "")
    return "主管" in role or "主管" in nickname


# ==================== 调休日期（与年假额度对应展示） ====================

def _is_rest_day(db: Session, date_str: str) -> bool:
    """休息日判定：周六/周日，或命中放假通知节点区间"""
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return False
    if d.weekday() >= 5:
        return True
    node = db.query(NotifyNode).filter(
        NotifyNode.start_date <= date_str, NotifyNode.end_date >= date_str).first()
    return bool(node)


def sync_comp_on_attendance(db: Session, user_id: int, username: str, date_str: str, status: str):
    """考勤联动：休息日/放假节点上班（考勤记「正常」）+1 天调休；改异常/清除则撤销该日调休"""
    rec = db.query(OaCompDay).filter(
        OaCompDay.user_id == user_id, OaCompDay.date == date_str,
        OaCompDay.source == "考勤", OaCompDay.deleted_at.is_(None)).first()
    earn = status == "正常" and _is_rest_day(db, date_str)
    if earn and not rec:
        u = db.query(User).filter(User.id == user_id).first()
        db.add(OaCompDay(
            tenant_id=getattr(u, "tenant_id", 0) or 0,
            user_id=user_id,
            username=username,
            nickname=(getattr(u, "nickname", None) or username),
            date=date_str,
            days=1,
            source="考勤",
            note="休息日/放假节点上班自动累计",
        ))
    elif not earn and rec:
        db.delete(rec)


class CompAdjustIn(BaseModel):
    username: str
    date: Optional[str] = None  # YYYY-MM-DD，可选
    days: float                 # 正数增加 / 负数扣减
    note: Optional[str] = None


@router.get("/comp-days")
def comp_days(username: Optional[str] = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """调休天数汇总：默认本人，管理员/主管可传 username 查他人"""
    target = username or user.username
    if username and username != user.username and not (_is_admin(user) or _is_supervisor(user)):
        raise HTTPException(403, "无权查看他人调休")
    rows = db.query(OaCompDay).filter(
        OaCompDay.username == target, OaCompDay.deleted_at.is_(None)).order_by(OaCompDay.date).all()
    total = round(sum(r.days for r in rows), 1)
    return {"success": True, "data": {
        "days": total,
        "records": [{"date": r.date, "days": r.days, "source": r.source, "note": r.note} for r in rows],
    }}


class CompLeaveSyncIn(BaseModel):
    leave_id: int
    status: str  # 已通过/已驳回/已删除
    days: Optional[float] = None  # 扣除天数（小时按 8h=1天 由前端折算；不传按日期跨度估算）


@router.post("/comp-leave-sync")
def comp_leave_sync(data: CompLeaveSyncIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """调休请假联动：审批通过扣调休天数，驳回/删除恢复"""
    leave = db.query(OaLeaveRequest).filter(OaLeaveRequest.id == data.leave_id).first()
    if not leave or leave.leave_type != "调休":
        return {"success": True, "data": {"changed": False}}
    rec = db.query(OaCompDay).filter(
        OaCompDay.source == "请假扣除",
        OaCompDay.note == f"leave:{leave.id}",
        OaCompDay.deleted_at.is_(None)).first()
    if data.status == "已通过":
        days = abs(data.days) if data.days is not None else max(1, (leave.end_date - leave.start_date).days + 1)
        if rec:
            rec.days = -days
            rec.date = str(leave.start_date or "")
            rec.note = f"leave:{leave.id}"
        else:
            u = db.query(User).filter(User.username == leave.username, User.deleted_at.is_(None)).first()
            db.add(OaCompDay(
                tenant_id=leave.tenant_id or 0,
                user_id=(u.id if u else 0),
                username=leave.username,
                nickname=leave.nickname or leave.username,
                date=str(leave.start_date or ""),
                days=-days,
                source="请假扣除",
                note=f"leave:{leave.id}",
            ))
    else:
        # 已驳回/已删除：撤销扣除记录
        if rec:
            db.delete(rec)
    db.commit()
    return {"success": True, "data": {"changed": True}}


@router.post("/comp-days")
def comp_days_adjust(data: CompAdjustIn, db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    """管理员手动调整调休天数（增加为正、扣减为负）"""
    u = db.query(User).filter(User.username == data.username, User.deleted_at.is_(None)).first()
    db.add(OaCompDay(
        tenant_id=getattr(u, "tenant_id", 0) or 0,
        user_id=(u.id if u else 0),
        username=data.username,
        nickname=(getattr(u, "nickname", None) or data.username),
        date=data.date or "",
        days=data.days,
        source="手动调整",
        note=(data.note or f"管理员 {user.nickname or user.username} 手动调整"),
    ))
    db.commit()
    return {"success": True, "message": f"已调整 {data.username} 调休 {data.days:+g} 天"}


@router.post("/attachments")
def save_attachments(data: AttachmentSave, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(OaLeaveRequest).filter(OaLeaveRequest.id == data.leave_id).first()
    if not row:
        raise HTTPException(404, "请假单不存在")
    if row.username != user.username and not _is_admin(user):
        raise HTTPException(403, "无权修改该请假单附件")
    row.attachments = data.attachments
    db.commit()
    return {"success": True, "data": row.attachments or []}


@router.get("/attachments-map")
def attachments_map(ids: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    if not id_list:
        return {"success": True, "data": {}}
    rows = db.query(OaLeaveRequest).filter(OaLeaveRequest.id.in_(id_list)).all()
    result = {str(r.id): (r.attachments or []) for r in rows}
    return {"success": True, "data": result}


@router.post("/proxy")
def proxy_create(data: ProxyCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not _is_supervisor(user):
        raise HTTPException(403, "仅主管/管理员可代员工请假")
    if not data.items:
        raise HTTPException(400, "请至少填写一条代请记录")
    created = 0
    for item in data.items:
        row = OaLeaveRequest(
            tenant_id=getattr(user, "tenant_id", 0) or 0,
            username=item.username,
            nickname=item.nickname or item.username,
            leave_type=item.leave_type or "主管代请",
            start_date=item.start_at[:10],
            end_date=item.end_at[:10],
            reason=f"主管代请（{user.nickname or user.username}）：{item.reason or ''}".strip(),
            status="待审批",
        )
        db.add(row)
        db.flush()
        row.attachments = {"proxy_start_at": item.start_at, "proxy_end_at": item.end_at}
        created += 1
    db.commit()
    return {"success": True, "data": {"created": created}}
