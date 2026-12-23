"""OA 独立系统路由（行政机器人独立页面）

模块：工作台汇总 / 公告通知 / 请假申请与审批 / 耗材领用登记 / 验证码中心。
所有数据按租户隔离；公告发布、请假审批、验证码记录删除仅管理员可操作。
"""
import logging
import os
import re
import secrets
from urllib.parse import parse_qs
from sqlalchemy import text
from datetime import date, datetime
from typing import List, Optional

import httpx
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from config import get_settings
from database.database import get_db, engine
from dependencies import get_current_user, get_current_admin_user
from models.oa import (
    OaAnnouncement, OaLeaveRequest, OaSupplyRecord, OaPhoneBinding, OaSmsCode, OaSmsForwarder,
    OaMeetingRoom, OaMeetingBooking,
    OaGuestVisit, OaGuestTask, OaAdminDoc, OaAdminDocCategory,
    OaRecruitPosition, OaInterview, OaRecruitCandidate, OaBackgroundCheck, OaOnboarding,
)
from models.user import User
from models.admin_robot_item import AdminRobotItem
from services.oa_audit import log_oa_action
from services.approval_service import create_instance, review_via_approval, cancel_open_instance

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/oa", tags=["oa"])

# oa_interviews / oa_onboardings 补列迁移
try:
    from database.database import engine as _eng
    from sqlalchemy import text as _text
    with _eng.connect() as _conn:
        for _ddl in (
            "ALTER TABLE oa_interviews ADD COLUMN start_time VARCHAR(30) NULL COMMENT '面试开启时间 YYYY-MM-DD HH:MM'",
            "ALTER TABLE oa_interviews ADD COLUMN round_started_at VARCHAR(30) NULL COMMENT '开启本轮面试的批次时间（分组用）'",
            "ALTER TABLE oa_interviews ADD COLUMN interview_time VARCHAR(30) NULL COMMENT '面试时间 YYYY-MM-DD HH:MM'",
            "ALTER TABLE oa_interviews ADD COLUMN interviewer VARCHAR(64) NULL COMMENT '面试人'",
            "ALTER TABLE oa_onboardings ADD COLUMN commission VARCHAR(30) NULL COMMENT '提成'",
            "ALTER TABLE oa_onboardings ADD COLUMN id_number VARCHAR(30) NULL COMMENT '身份证号'",
            "ALTER TABLE oa_onboardings ADD COLUMN ethnicity VARCHAR(20) NULL COMMENT '民族'",
            "ALTER TABLE oa_onboardings ADD COLUMN emergency_contact VARCHAR(100) NULL COMMENT '紧急联系人'",
        ):
            try:
                _conn.execute(_text(_ddl))
            except Exception as _e2:
                if "1060" not in str(_e2):
                    raise
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("oa 补列迁移跳过:", _e)

def _is_admin_like(user) -> bool:
    """管理员级角色：admin/administrator/hr 同权（HR 与管理员一致）"""
    return (getattr(user, "role", "") or "").lower() in ("admin", "administrator", "hr")

LEAVE_TYPES = ("事假", "病假", "年假", "调休", "婚假", "产假", "其他")
INTERVIEW_ROUNDS = (1, 2, 3)


# ==================== 工作台汇总 ====================

@router.get("/summary")
def get_summary(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """工作台汇总：清单进度、我的请假、公告数、本月领用"""
    tenant_id = current_user.tenant_id
    items = db.query(AdminRobotItem).filter(AdminRobotItem.tenant_id == tenant_id).all()
    my_leaves = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.tenant_id == tenant_id,
        OaLeaveRequest.username == current_user.username,
    ).order_by(OaLeaveRequest.id.desc()).limit(5).all()
    month_start = date.today().replace(day=1)
    my_supplies = db.query(OaSupplyRecord).filter(
        OaSupplyRecord.tenant_id == tenant_id,
        OaSupplyRecord.username == current_user.username,
        OaSupplyRecord.created_at >= month_start,
    ).count()
    announcements = db.query(OaAnnouncement).filter(
        OaAnnouncement.tenant_id == tenant_id,
    ).order_by(OaAnnouncement.id.desc()).limit(5).all()
    pending_leaves = 0
    if _is_admin_like(current_user):
        pending_leaves = db.query(OaLeaveRequest).filter(
            OaLeaveRequest.tenant_id == tenant_id,
            OaLeaveRequest.status == "待审批",
        ).count()
    return {
        "success": True,
        "data": {
            "todo_total": len(items),
            "todo_done": len([i for i in items if (i.status or "") == "已完成"]),
            "todo_mine": len([i for i in items if (i.assignee or "") == (current_user.nickname or "")]),
            "pending_leaves": pending_leaves,
            "my_supplies_month": my_supplies,
            "announcements": [{
                "id": a.id, "title": a.title, "level": a.level,
                "publisher": a.publisher, "created_at": str(a.created_at) if a.created_at else None,
            } for a in announcements],
            "my_leaves": [{
                "id": l.id, "leave_type": l.leave_type,
                "start_date": str(l.start_date) if l.start_date else None,
                "end_date": str(l.end_date) if l.end_date else None,
                "status": l.status, "approve_note": l.approve_note,
            } for l in my_leaves],
        },
    }


# ==================== 公告通知 ====================

def _ensure_announcement_schema():
    """幂等升级：公告置顶/撤回/定时发布 + 阅读记录表"""
    from sqlalchemy import text as _t
    for ddl in (
        "ALTER TABLE oa_announcements ADD COLUMN pinned TINYINT DEFAULT 0 COMMENT '是否置顶'",
        "ALTER TABLE oa_announcements ADD COLUMN status VARCHAR(20) DEFAULT '已发布' COMMENT '状态：已发布/待发布/已撤回'",
        "ALTER TABLE oa_announcements ADD COLUMN publish_at DATETIME NULL COMMENT '定时发布时间'",
        "ALTER TABLE oa_announcements ADD COLUMN withdrawn_at DATETIME NULL COMMENT '撤回时间'",
        "ALTER TABLE oa_announcements ADD COLUMN updated_at DATETIME NULL COMMENT '更新时间'",
    ):
        try:
            with engine.connect() as conn:
                conn.execute(_t(ddl))
                conn.commit()
        except Exception:
            pass
    try:
        with engine.connect() as conn:
            conn.execute(_t(
                "CREATE TABLE IF NOT EXISTS oa_announcement_reads ("
                "id INT AUTO_INCREMENT PRIMARY KEY, tenant_id INT NOT NULL, announcement_id INT NOT NULL, "
                "user_id INT NOT NULL, username VARCHAR(100) NULL, read_at DATETIME DEFAULT CURRENT_TIMESTAMP, "
                "UNIQUE KEY uk_ann_read (announcement_id, user_id), KEY idx_ann_read_user (tenant_id, user_id)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='公告阅读记录'"
            ))
            conn.commit()
    except Exception as _e:
        print("创建公告阅读表失败: ", _e)


_ensure_announcement_schema()


class AnnouncementCreate(BaseModel):
    title: str
    content: str = ""
    level: str = "普通"
    pinned: bool = False
    publish_at: Optional[str] = None  # 定时发布 YYYY-MM-DD HH:mm（不传立即发布）


class AnnouncementUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    level: Optional[str] = None
    pinned: Optional[bool] = None
    publish_at: Optional[str] = None
    status: Optional[str] = None


def _ann_attr(r, key, default=None):
    try:
        if isinstance(r, dict) or hasattr(r, "get"):
            v = r.get(key, default)
            return default if v is None else v
    except Exception:
        pass
    v = getattr(r, key, default)
    return default if v is None else v


def _ann_row_dict(db: Session, r, user=None) -> dict:
    from sqlalchemy import text as _t
    rid = _ann_attr(r, "id")
    tid = _ann_attr(r, "tenant_id")
    status = _ann_attr(r, "status", "已发布") or "已发布"
    publish_at = _ann_attr(r, "publish_at")
    # 定时发布到点后自动视为已发布
    if status == "待发布" and publish_at and str(publish_at) <= str(datetime.now()):
        status = "已发布"
    read_count = 0
    is_read = False
    try:
        read_count = db.execute(_t(
            "SELECT COUNT(*) FROM oa_announcement_reads WHERE tenant_id=:t AND announcement_id=:i"
        ), {"t": tid, "i": rid}).scalar() or 0
        if user is not None:
            is_read = bool(db.execute(_t(
                "SELECT 1 FROM oa_announcement_reads WHERE tenant_id=:t AND announcement_id=:i AND user_id=:u"
            ), {"t": tid, "i": rid, "u": user.id}).first())
    except Exception:
        pass
    return {
        "id": rid, "title": _ann_attr(r, "title"), "content": _ann_attr(r, "content"),
        "level": _ann_attr(r, "level"), "publisher": _ann_attr(r, "publisher"),
        "created_at": str(_ann_attr(r, "created_at")) if _ann_attr(r, "created_at") else None,
        "pinned": bool(_ann_attr(r, "pinned", 0)),
        "status": status,
        "publish_at": str(publish_at)[:19] if publish_at else "",
        "withdrawn_at": str(_ann_attr(r, "withdrawn_at"))[:19] if _ann_attr(r, "withdrawn_at") else "",
        "read_count": read_count,
        "is_read": is_read,
    }


def _ann_visible_to_user(r) -> bool:
    """普通员工可见：已发布且到点，未撤回"""
    status = _ann_attr(r, "status", "已发布") or "已发布"
    if status == "已撤回":
        return False
    publish_at = _ann_attr(r, "publish_at")
    if status == "待发布":
        if not publish_at or str(publish_at) > str(datetime.now()):
            return False
    if publish_at and str(publish_at) > str(datetime.now()):
        return False
    return True


@router.get("/announcements")
def list_announcements(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from sqlalchemy import text as _t
    try:
        rows = db.execute(_t(
            "SELECT * FROM oa_announcements WHERE tenant_id=:t ORDER BY pinned DESC, id DESC"
        ), {"t": current_user.tenant_id}).mappings().all()
    except Exception:
        rows = [dict(
            id=r.id, tenant_id=r.tenant_id, title=r.title, content=r.content, level=r.level,
            publisher=r.publisher, created_at=r.created_at, pinned=0, status="已发布",
            publish_at=None, withdrawn_at=None,
        ) for r in db.query(OaAnnouncement).filter(
            OaAnnouncement.tenant_id == current_user.tenant_id).order_by(OaAnnouncement.id.desc()).all()]
    admin = _is_admin_like(current_user)
    visible = list(rows) if admin else [r for r in rows if _ann_visible_to_user(r)]
    visible.sort(key=lambda r: (0 if bool(_ann_attr(r, "pinned", 0)) else 1, -(_ann_attr(r, "id", 0) or 0)))
    return {"success": True, "data": [_ann_row_dict(db, r, current_user) for r in visible]}


@router.post("/announcements")
def create_announcement(payload: AnnouncementCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可发布公告")
    if not (payload.title or "").strip():
        raise HTTPException(status_code=400, detail="公告标题不能为空")
    from sqlalchemy import text as _t
    level = payload.level if payload.level in frozenset({"普通", "重要", "紧急"}) else "普通"
    publish_dt = None
    status = "已发布"
    pa = (payload.publish_at or "").strip().replace("T", " ")
    if pa:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                publish_dt = datetime.strptime(pa[:19] if "%S" in fmt else pa[:16], fmt)
                break
            except ValueError:
                continue
        if publish_dt and publish_dt > datetime.now():
            status = "待发布"
    row = OaAnnouncement(
        tenant_id=current_user.tenant_id,
        title=payload.title.strip(),
        content=payload.content,
        level=level,
        publisher=current_user.nickname or current_user.username,
    )
    db.add(row)
    db.flush()
    try:
        db.execute(_t(
            "UPDATE oa_announcements SET pinned=:p, status=:s, publish_at=:pa WHERE id=:i AND tenant_id=:t"
        ), {"p": 1 if payload.pinned else 0, "s": status, "pa": publish_dt, "i": row.id, "t": current_user.tenant_id})
    except Exception as _e:
        logger.warning("公告扩展字段写入失败: %s", _e)
    log_oa_action(db, current_user, "发布公告", target_type="announcement", target_id=row.id,
                  target_name=row.title, summary=f"发布公告《{row.title}》（{level}）")
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id, "status": status}}


@router.patch("/announcements/{announcement_id}")
def update_announcement(announcement_id: int, payload: AnnouncementUpdate, db: Session = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    """公告编辑 / 置顶 / 撤回 / 定时发布（管理员）"""
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可修改公告")
    from sqlalchemy import text as _t
    row = db.query(OaAnnouncement).filter(
        OaAnnouncement.id == announcement_id,
        OaAnnouncement.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="公告不存在")
    sets = []
    params = {"i": row.id, "t": current_user.tenant_id}
    if payload.title is not None and payload.title.strip():
        sets.append("title = :title"); params["title"] = payload.title.strip()
    if payload.content is not None:
        sets.append("content = :content"); params["content"] = payload.content
    if payload.level is not None and payload.level in ("普通", "重要", "紧急"):
        sets.append("level = :level"); params["level"] = payload.level
    if payload.pinned is not None:
        sets.append("pinned = :pinned"); params["pinned"] = 1 if payload.pinned else 0
    if payload.publish_at is not None:
        pa = payload.publish_at.strip().replace("T", " ")
        if pa:
            try:
                dt = datetime.strptime(pa[:16], "%Y-%m-%d %H:%M")
                sets.append("publish_at = :pa"); params["pa"] = dt
                if dt > datetime.now():
                    sets.append("status = '待发布'")
            except ValueError:
                raise HTTPException(400, "定时发布时间格式不正确")
        else:
            sets.append("publish_at = NULL")
    if payload.status is not None:
        st = payload.status.strip()
        if st not in ("已发布", "待发布", "已撤回"):
            raise HTTPException(400, "状态不合法")
        sets.append("status = :status"); params["status"] = st
        if st == "已撤回":
            sets.append("withdrawn_at = NOW()")
    if sets:
        db.execute(_t(f"UPDATE oa_announcements SET {', '.join(sets)} WHERE id=:i AND tenant_id=:t"), params)
        log_oa_action(db, current_user, "修改公告", target_type="announcement", target_id=row.id,
                      target_name=row.title, after_data=payload.model_dump() if hasattr(payload, "model_dump") else payload.dict(),
                      summary=f"修改公告《{row.title}》")
        db.commit()
    return {"success": True}


@router.post("/announcements/{announcement_id}/withdraw")
def withdraw_announcement(announcement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可撤回公告")
    from sqlalchemy import text as _t
    row = db.query(OaAnnouncement).filter(
        OaAnnouncement.id == announcement_id,
        OaAnnouncement.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="公告不存在")
    db.execute(_t("UPDATE oa_announcements SET status='已撤回', withdrawn_at=NOW() WHERE id=:i AND tenant_id=:t"),
               {"i": row.id, "t": current_user.tenant_id})
    log_oa_action(db, current_user, "撤回公告", target_type="announcement", target_id=row.id,
                  target_name=row.title, summary=f"撤回公告《{row.title}》")
    db.commit()
    return {"success": True}


@router.post("/announcements/{announcement_id}/read")
def read_announcement(announcement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """标记公告已读（按用户记录）"""
    from sqlalchemy import text as _t
    try:
        row = db.execute(_t(
            "SELECT * FROM oa_announcements WHERE id=:i AND tenant_id=:t"
        ), {"i": announcement_id, "t": current_user.tenant_id}).mappings().first()
    except Exception:
        row = None
    if not row:
        raise HTTPException(status_code=404, detail="公告不存在")
    if not _is_admin_like(current_user) and not _ann_visible_to_user(row):
        raise HTTPException(status_code=404, detail="公告不存在或已撤回")
    try:
        db.execute(_t(
            "INSERT IGNORE INTO oa_announcement_reads (tenant_id, announcement_id, user_id, username) "
            "VALUES (:t, :a, :u, :un)"
        ), {"t": current_user.tenant_id, "a": announcement_id, "u": current_user.id, "un": current_user.username})
        db.commit()
    except Exception:
        db.rollback()
    return {"success": True}


@router.get("/announcements/{announcement_id}/reads")
def announcement_read_stats(announcement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """公告阅读统计：已读人数/未读名单（管理员）"""
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可查看阅读统计")
    from sqlalchemy import text as _t
    row = db.query(OaAnnouncement).filter(
        OaAnnouncement.id == announcement_id,
        OaAnnouncement.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="公告不存在")
    users = db.execute(_t(
        "SELECT id, username, nickname FROM users WHERE tenant_id=:t AND deleted_at IS NULL AND status='active'"
    ), {"t": current_user.tenant_id}).mappings().all()
    reads = db.execute(_t(
        "SELECT user_id, username, read_at FROM oa_announcement_reads WHERE tenant_id=:t AND announcement_id=:a"
    ), {"t": current_user.tenant_id, "a": announcement_id}).mappings().all()
    read_map = {r["user_id"]: r for r in reads}
    read_list = []
    unread_list = []
    for u in users:
        rr = read_map.get(u["id"])
        if rr:
            read_list.append({"username": u["username"], "nickname": u["nickname"] or u["username"],
                              "read_at": str(rr["read_at"])[:19] if rr.get("read_at") else ""})
        else:
            unread_list.append({"username": u["username"], "nickname": u["nickname"] or u["username"]})
    return {"success": True, "data": {
        "total": len(users), "read_count": len(read_list), "unread_count": len(unread_list),
        "read_list": read_list, "unread_list": unread_list,
    }}


@router.delete("/announcements/{announcement_id}")
def delete_announcement(announcement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可删除公告")
    row = db.query(OaAnnouncement).filter(
        OaAnnouncement.id == announcement_id,
        OaAnnouncement.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="公告不存在")
    title = row.title
    log_oa_action(db, current_user, "删除公告", target_type="announcement", target_id=row.id,
                  target_name=title, before_data={"title": title, "level": row.level}, summary=f"删除公告《{title}》")
    db.delete(row)
    db.commit()
    return {"success": True}


# ==================== 请假申请与审批 ====================

class LeaveCreate(BaseModel):
    leave_type: str = "事假"
    start_date: date
    end_date: date
    reason: Optional[str] = None
    # 请假时长（前端按工作时段自动计算，0.5h 单位）与具体起止时间，随假单一起落 oa_leave_ext
    duration: Optional[float] = None
    unit: Optional[str] = None
    start_at: Optional[str] = None
    end_at: Optional[str] = None


class LeaveReview(BaseModel):
    status: str
    approve_note: Optional[str] = None


@router.get("/leaves")
def list_leaves(scope: str = "mine", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    q = db.query(OaLeaveRequest).filter(OaLeaveRequest.tenant_id == current_user.tenant_id)
    if not (scope == "all" and _is_admin_like(current_user)):
        q = q.filter(OaLeaveRequest.username == current_user.username)
    rows = q.order_by(OaLeaveRequest.id.desc()).limit(200).all()
    return {"success": True, "data": [{
        "id": r.id, "username": r.username, "nickname": r.nickname,
        "leave_type": r.leave_type,
        "start_date": str(r.start_date) if r.start_date else None,
        "end_date": str(r.end_date) if r.end_date else None,
        "reason": r.reason, "status": r.status, "approver": r.approver,
        "approve_note": r.approve_note,
        "created_at": str(r.created_at) if r.created_at else None,
    } for r in rows]}


@router.post("/leaves")
def create_leave(payload: LeaveCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    leave_type = payload.leave_type if payload.leave_type in LEAVE_TYPES else "其他"
    if payload.end_date < payload.start_date:
        raise HTTPException(status_code=400, detail="结束日期不能早于开始日期")
    if leave_type == "事假" and len((payload.reason or "").strip()) < 10:
        raise HTTPException(status_code=400, detail="事假请假事由不少于 10 个字")
    try:
        from routers.leave_extra import validate_leave_application
        validate_leave_application(db, current_user.username, leave_type,
                                   payload.start_date, payload.end_date, current_user.tenant_id)
    except HTTPException:
        raise
    except Exception as _e:
        logger.warning("请假校验跳过: %s", _e)
    row = OaLeaveRequest(
        tenant_id=current_user.tenant_id,
        username=current_user.username,
        nickname=current_user.nickname,
        leave_type=leave_type,
        start_date=payload.start_date,
        end_date=payload.end_date,
        reason=payload.reason,
    )
    db.add(row)
    db.flush()
    # 时长/时段随假单同事务落 oa_leave_ext（考勤导出的请假时长以此为准）
    if payload.duration is not None or (payload.start_at and payload.end_at):
        try:
            from sqlalchemy import text as _text
            dur = float(payload.duration or 0)
            unit = "天" if payload.unit == "天" else "小时"
            sa = (payload.start_at or "")[:16] or None
            ea = (payload.end_at or "")[:16] or None
            if dur <= 0 and sa and ea and len(sa) >= 16 and len(ea) >= 16:
                from routers.oa_ext import _work_hours
                dur = _work_hours(sa, ea)
            db.execute(_text(
                "INSERT INTO oa_leave_ext (tenant_id, leave_id, username, duration, unit, start_at, end_at) "
                "VALUES (:t, :i, :u, :d, :unit, :sa, :ea) "
                "ON DUPLICATE KEY UPDATE duration = VALUES(duration), unit = VALUES(unit), "
                "start_at = VALUES(start_at), end_at = VALUES(end_at)"
            ), {
                "t": current_user.tenant_id, "i": row.id, "u": current_user.username,
                "d": dur, "unit": unit, "sa": sa, "ea": ea,
            })
        except Exception as _e:
            logger.warning("请假时长扩展保存跳过: %s", _e)
    create_instance(db, current_user, "leave", row.id,
                    title=f"{leave_type}申请（{row.start_date}~{row.end_date}）",
                    summary=(row.reason or "")[:200])
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


@router.patch("/leaves/{leave_id}")
def review_leave(leave_id: int, payload: LeaveReview, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if payload.status not in frozenset({"已通过", "已驳回"}):
        raise HTTPException(status_code=400, detail="审批状态不合法")
    row = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.id == leave_id,
        OaLeaveRequest.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="请假单不存在")
    # 统一审批引擎：权限、状态、多级节点、会签/或签、通知、审计与审批副作用均在服务内完成
    review_via_approval(db, "leave", leave_id, current_user, payload.status, payload.approve_note or "")
    return {"success": True}


@router.delete("/leaves/{leave_id}")
def delete_leave(leave_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.id == leave_id,
        OaLeaveRequest.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="请假单不存在")
    is_admin = _is_admin_like(current_user)
    if not is_admin and row.username != current_user.username:
        raise HTTPException(status_code=403, detail="仅可撤销自己的请假单")
    if not is_admin and (row.status or "") != "待审批":
        raise HTTPException(status_code=400, detail="已审批的请假单不可撤销")
    before = {"status": row.status, "username": row.username, "leave_type": row.leave_type,
              "start_date": str(row.start_date), "end_date": str(row.end_date)}
    cancel_open_instance(db, current_user.tenant_id, "leave", leave_id, current_user, "请假单已删除")
    if (row.status or "") in ("已通过", "已销假"):
        # 已通过：回退请假考勤标记与调休扣减；已销假：销假时通常已回退，此处兜底清理残留
        from routers.leave_extra import apply_leave_decision_effects
        apply_leave_decision_effects(db, row, "已删除")
    log_oa_action(db, current_user, "删除请假单", target_type="leave", target_id=row.id,
                  target_name=f"{row.nickname or row.username} {row.leave_type}",
                  before_data=before, summary=f"删除 {row.nickname or row.username} 的请假单（{row.start_date}~{row.end_date}）")
    db.delete(row)
    db.commit()
    return {"success": True}


# ==================== 耗材领用登记 ====================

class SupplyCreate(BaseModel):
    item_name: str
    quantity: int = 1
    note: Optional[str] = None
    is_borrow: bool = False
    expected_return_date: Optional[str] = None


def _ensure_supply_schema():
    """幂等升级：oa_supply_records 增加审批字段与借还登记字段（不做库存扣减）"""
    from sqlalchemy import text
    for ddl in (
        "ALTER TABLE oa_supply_records ADD COLUMN status VARCHAR(20) NULL DEFAULT '待审批' COMMENT '状态：待审批/已通过/已驳回'",
        "ALTER TABLE oa_supply_records ADD COLUMN reviewer_name VARCHAR(64) NULL COMMENT '审批人姓名'",
        "ALTER TABLE oa_supply_records ADD COLUMN review_note VARCHAR(255) NULL COMMENT '审批意见'",
        "ALTER TABLE oa_supply_records ADD COLUMN reviewed_at DATETIME NULL COMMENT '审批时间'",
        "ALTER TABLE oa_supply_records ADD COLUMN is_borrow TINYINT DEFAULT 0 COMMENT '是否借用需归还'",
        "ALTER TABLE oa_supply_records ADD COLUMN expected_return_date VARCHAR(20) NULL COMMENT '预计归还日期'",
        "ALTER TABLE oa_supply_records ADD COLUMN borrow_status VARCHAR(20) NULL COMMENT '借还状态：借出中/已归还'",
        "ALTER TABLE oa_supply_records ADD COLUMN returned_at DATETIME NULL COMMENT '归还登记时间'",
        "ALTER TABLE oa_supply_records ADD COLUMN return_note VARCHAR(255) NULL COMMENT '归还备注'",
        "ALTER TABLE oa_supply_records ADD COLUMN return_operator VARCHAR(100) NULL COMMENT '归还登记人'",
    ):
        try:
            with engine.connect() as conn:
                conn.execute(text(ddl))
                conn.commit()
        except Exception:
            pass


_ensure_supply_schema()


def ensure_supply_schema():
    _ensure_supply_schema()


def _supply_row_dict(r) -> dict:
    def _g(key, default=None):
        try:
            if isinstance(r, dict) or hasattr(r, "get"):
                v = r.get(key, default)
            else:
                v = getattr(r, key, default)
            return default if v is None else v
        except Exception:
            return default
    is_borrow = bool(_g("is_borrow", 0))
    status = _g("status", "待审批") or "待审批"
    borrow_status = _g("borrow_status", "") or ("借出中" if (is_borrow and status == "已通过") else "")
    returned_at = _g("returned_at", None)
    reviewed_at = _g("reviewed_at", None)
    created_at = _g("created_at", None)
    return {
        "id": _g("id"), "username": _g("username", ""), "nickname": _g("nickname", ""),
        "item_name": _g("item_name", ""), "quantity": _g("quantity", 0), "note": _g("note", ""),
        "status": status,
        "reviewer_name": _g("reviewer_name", ""),
        "review_note": _g("review_note", ""),
        "reviewed_at": str(reviewed_at)[:19] if reviewed_at else "",
        "is_borrow": is_borrow,
        "expected_return_date": _g("expected_return_date", ""),
        "borrow_status": borrow_status,
        "returned_at": str(returned_at)[:19] if returned_at else "",
        "return_note": _g("return_note", ""),
        "return_operator": _g("return_operator", ""),
        "created_at": str(created_at) if created_at else None,
    }


@router.get("/supplies")
def list_supplies(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    where = ["tenant_id = :t"]
    params = {"t": current_user.tenant_id}
    if not _is_admin_like(current_user):
        where.append("username = :u")
        params["u"] = current_user.username
    rows = db.execute(text(
        "SELECT id, tenant_id, username, nickname, item_name, quantity, note, status, "
        "reviewer_name, review_note, reviewed_at, created_at, is_borrow, expected_return_date, "
        "borrow_status, returned_at, return_note, return_operator "
        "FROM oa_supply_records WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT 200"
    ), params).mappings().all()
    return {"success": True, "data": [_supply_row_dict(dict(r)) for r in rows]}


@router.get("/supplies/borrowings")
def list_supply_borrowings(scope: str = "mine", db: Session = Depends(get_db),
                           current_user: User = Depends(get_current_user)):
    """借还登记列表：管理员可查看全部，普通员工仅本人；只返回需归还的借用记录"""
    from sqlalchemy import text
    where = ["tenant_id = :t", "COALESCE(is_borrow, 0) = 1"]
    params = {"t": current_user.tenant_id}
    if not (scope == "all" and _is_admin_like(current_user)):
        where.append("username = :u")
        params["u"] = current_user.username
    rows = db.execute(text(
        "SELECT id, username, nickname, item_name, quantity, note, status, is_borrow, "
        "expected_return_date, borrow_status, returned_at, return_note, return_operator, created_at "
        "FROM oa_supply_records WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT 300"
    ), params).mappings().all()
    data = []
    for r in rows:
        d = dict(r)
        d["is_borrow"] = bool(d.get("is_borrow"))
        d["reviewed_at"] = ""
        d["reviewer_name"] = ""
        d["review_note"] = ""
        d["borrow_status"] = d.get("borrow_status") or ("借出中" if d.get("status") == "已通过" else "")
        d["returned_at"] = str(d["returned_at"])[:19] if d.get("returned_at") else ""
        d["created_at"] = str(d["created_at"]) if d.get("created_at") else None
        d["expected_return_date"] = d.get("expected_return_date") or ""
        d["return_note"] = d.get("return_note") or ""
        d["return_operator"] = d.get("return_operator") or ""
        data.append(d)
    return {"success": True, "data": data}


class SupplyBorrowCreate(BaseModel):
    """管理员手工借出登记（不扣库存）"""
    item_name: str
    quantity: int = 1
    borrower_username: str
    note: Optional[str] = None
    expected_return_date: Optional[str] = None


@router.post("/supplies/borrowings")
def create_supply_borrowing(payload: SupplyBorrowCreate, db: Session = Depends(get_db),
                            current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可登记借出")
    if not (payload.item_name or "").strip():
        raise HTTPException(status_code=400, detail="设备名称不能为空")
    target = db.query(User).filter(
        User.tenant_id == current_user.tenant_id,
        User.username == payload.borrower_username,
        User.deleted_at.is_(None),
    ).first()
    if not target:
        raise HTTPException(status_code=404, detail="借用人不存在")
    row = OaSupplyRecord(
        tenant_id=current_user.tenant_id,
        username=target.username,
        nickname=target.nickname or target.username,
        item_name=payload.item_name.strip(),
        quantity=max(1, int(payload.quantity or 1)),
        note=payload.note,
        status="已通过",
        reviewer_name=current_user.nickname or current_user.username,
        reviewed_at=datetime.now(),
    )
    db.add(row)
    db.flush()
    db.execute(text(
        "UPDATE oa_supply_records SET is_borrow=1, borrow_status='借出中', expected_return_date=:ed "
        "WHERE id=:i AND tenant_id=:t"
    ), {"ed": (payload.expected_return_date or "")[:20] or None, "i": row.id, "t": current_user.tenant_id})
    log_oa_action(db, current_user, "设备借出登记", target_type="supply", target_id=row.id,
                  target_name=f"{row.nickname} {row.item_name}×{row.quantity}",
                  after_data={"borrower": row.username, "item_name": row.item_name,
                              "quantity": row.quantity, "expected_return_date": payload.expected_return_date},
                  summary=f"登记借出「{row.item_name} ×{row.quantity}」给 {row.nickname or row.username}")
    db.commit()
    return {"success": True, "data": {"id": row.id}}


class SupplyReturnIn(BaseModel):
    return_note: Optional[str] = None


@router.post("/supplies/{record_id}/return")
def return_supply(record_id: int, payload: Optional[SupplyReturnIn] = None, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    """归还登记：管理员或借用人本人登记归还（仅状态流转，不做库存计算）"""
    from sqlalchemy import text
    row = db.query(OaSupplyRecord).filter(
        OaSupplyRecord.id == record_id,
        OaSupplyRecord.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="领用记录不存在")
    if not _is_admin_like(current_user) and row.username != current_user.username:
        raise HTTPException(status_code=403, detail="仅管理员或借用人本人可登记归还")
    cur = db.execute(text(
        "SELECT is_borrow, borrow_status, status FROM oa_supply_records WHERE id=:i AND tenant_id=:t"
    ), {"i": record_id, "t": current_user.tenant_id}).mappings().first()
    if not cur or not cur.get("is_borrow"):
        raise HTTPException(status_code=400, detail="该记录不是借用记录")
    if cur.get("status") != "已通过":
        raise HTTPException(status_code=400, detail="申请尚未通过，无法登记归还")
    if (cur.get("borrow_status") or "借出中") == "已归还":
        raise HTTPException(status_code=400, detail="该借用记录已归还")
    note = ((payload.return_note if payload else "") or "").strip()[:255]
    operator = current_user.nickname or current_user.username
    db.execute(text(
        "UPDATE oa_supply_records SET borrow_status='已归还', returned_at=NOW(), return_note=:n, return_operator=:op "
        "WHERE id=:i AND tenant_id=:t"
    ), {"n": note or None, "op": operator, "i": record_id, "t": current_user.tenant_id})
    log_oa_action(db, current_user, "设备归还登记", target_type="supply", target_id=record_id,
                  target_name=f"{row.nickname or row.username} {row.item_name}×{row.quantity}",
                  before_data={"borrow_status": cur.get("borrow_status") or "借出中"},
                  after_data={"borrow_status": "已归还", "return_note": note, "operator": operator},
                  summary=f"登记归还「{row.item_name} ×{row.quantity}」")
    try:
        from services.approval_service import _notify_users
        if row.username != current_user.username:
            _notify_users(db, current_user.tenant_id, [row.username], "设备归还已登记",
                          f"您借用的「{row.item_name} ×{row.quantity}」已登记归还。"
                          + (f"备注：{note}" if note else ""), link="cat:公司耗材申请", ntype="supply")
    except Exception:
        pass
    db.commit()
    return {"success": True, "data": {"id": record_id, "borrow_status": "已归还"}}


@router.post("/supplies")
def create_supply(payload: SupplyCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not (payload.item_name or "").strip():
        raise HTTPException(status_code=400, detail="物品名称不能为空")
    row = OaSupplyRecord(
        tenant_id=current_user.tenant_id,
        username=current_user.username,
        nickname=current_user.nickname,
        item_name=payload.item_name.strip(),
        quantity=payload.quantity,
        note=payload.note,
    )
    db.add(row)
    db.flush()
    if payload.is_borrow:
        db.execute(text(
            "UPDATE oa_supply_records SET is_borrow=1, expected_return_date=:ed WHERE id=:i AND tenant_id=:t"
        ), {"ed": (payload.expected_return_date or "")[:20] or None, "i": row.id, "t": current_user.tenant_id})
    title = (f"设备借用：{row.item_name} ×{row.quantity}" if payload.is_borrow
             else f"设备领用：{row.item_name} ×{row.quantity}")
    create_instance(db, current_user, "supply", row.id,
                    title=title,
                    summary=(row.note or "")[:200])
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


# ==================== 行政资料库（文件打印留存/合同/发票 + 打印需求） ====================

DOC_CATEGORIES = ("打印留存", "合同留存", "发票留存", "其他留存", "打印需求")


def _ensure_admin_docs_schema():
    """幂等建表：oa_admin_docs / oa_admin_doc_categories（并放宽分类字段长度）"""
    try:
        OaAdminDoc.__table__.create(engine, checkfirst=True)
    except Exception:
        pass
    try:
        OaAdminDocCategory.__table__.create(engine, checkfirst=True)
    except Exception:
        pass
    try:
        with engine.connect() as conn:
            conn.execute(text("ALTER TABLE oa_admin_docs MODIFY COLUMN category VARCHAR(50) NOT NULL"))
            conn.commit()
    except Exception:
        pass


_ensure_admin_docs_schema()


def ensure_admin_docs_schema():
    _ensure_admin_docs_schema()


def _notify_admin_staff(db: Session, tenant_id: int, title: str, content: str, link: str = ""):
    """给租户内管理/人事/行政角色用户发站内通知"""
    try:
        staff = db.query(User).filter(
            User.tenant_id == tenant_id,
            User.deleted_at.is_(None),
        ).all()
        for u in staff:
            role_name = (u.role_ref.name if u.role_ref else "") or ""
            if role_name and re.search(r"管理|人事|行政|HR|admin", role_name, re.IGNORECASE):
                _push_notification(db, u, title, content, link, ntype="admin_doc")
    except Exception as e:
        logger.warning("行政通知失败: %s", e)


@router.get("/admin/docs/categories")
def list_admin_doc_categories(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """留存分类：固定四类 + 管理员自建分类"""
    rows = db.query(OaAdminDocCategory).filter(
        OaAdminDocCategory.tenant_id == current_user.tenant_id,
        OaAdminDocCategory.deleted_at.is_(None),
    ).order_by(OaAdminDocCategory.id.asc()).all()
    return {"success": True, "data": [{"id": r.id, "name": r.name, "creator": r.creator or ""} for r in rows]}


@router.post("/admin/docs/categories")
def create_admin_doc_category(payload: dict, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    name = ((payload or {}).get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写分类名称")
    if len(name) > 20:
        raise HTTPException(status_code=400, detail="分类名称不能超过 20 个字")
    if name in DOC_CATEGORIES:
        raise HTTPException(status_code=400, detail="与内置分类重名")
    exists = db.query(OaAdminDocCategory).filter(
        OaAdminDocCategory.tenant_id == current_user.tenant_id,
        OaAdminDocCategory.name == name,
        OaAdminDocCategory.deleted_at.is_(None),
    ).first()
    if exists:
        raise HTTPException(status_code=400, detail="该分类已存在")
    row = OaAdminDocCategory(tenant_id=current_user.tenant_id, name=name, creator=current_user.nickname or current_user.username)
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


@router.delete("/admin/docs/categories/{cat_id}")
def delete_admin_doc_category(cat_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaAdminDocCategory).filter(
        OaAdminDocCategory.id == cat_id,
        OaAdminDocCategory.tenant_id == current_user.tenant_id,
        OaAdminDocCategory.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="分类不存在")
    used = db.query(OaAdminDoc).filter(
        OaAdminDoc.tenant_id == current_user.tenant_id,
        OaAdminDoc.category == row.name,
        OaAdminDoc.deleted_at.is_(None),
    ).first()
    if used:
        raise HTTPException(status_code=400, detail="该分类下已有资料，不能删除")
    row.deleted_at = datetime.now()
    db.commit()
    return {"success": True}


@router.get("/admin/docs")
def list_admin_docs(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = db.query(OaAdminDoc).filter(
        OaAdminDoc.tenant_id == current_user.tenant_id,
        OaAdminDoc.deleted_at.is_(None),
    ).order_by(OaAdminDoc.id.desc()).limit(300).all()
    return {"success": True, "data": [{
        "id": r.id,
        "category": r.category,
        "title": r.title,
        "note": r.note or "",
        "file_url": r.file_url or "",
        "file_name": r.file_name or "",
        "requester": r.requester or "",
        "requester_name": r.requester_name or "",
        "status": r.status or "已归档",
        "created_at": str(r.created_at)[:19] if r.created_at else "",
    } for r in rows]}


@router.post("/admin/docs")
async def create_admin_doc(
    file: Optional[UploadFile] = File(None),
    category: str = Form("其他留存"),
    title: str = Form(""),
    note: str = Form(""),
    source_doc_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """上传资料留存或打印需求（打印需求自动通知人事行政）"""
    if category not in DOC_CATEGORIES:
        # 允许管理员自建的留存分类
        custom = db.query(OaAdminDocCategory).filter(
            OaAdminDocCategory.tenant_id == current_user.tenant_id,
            OaAdminDocCategory.name == category,
            OaAdminDocCategory.deleted_at.is_(None),
        ).first()
        if not custom:
            raise HTTPException(status_code=400, detail="分类不合法")
    title = (title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="请填写标题")
    file_url, file_name = "", ""
    if file is not None:
        content = await file.read()
        if len(content) > 20 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="附件大小不能超过 20MB")
        from services.tos_service import upload_file
        try:
            file_url = upload_file(content, file.filename or "attachment", content_type=file.content_type or "", subdir="admin_docs")
            file_name = file.filename or ""
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"附件上传失败: {e}")
    elif source_doc_id:
        # 打印需求可从留存库选择已归档文件：直接引用其附件
        src = db.query(OaAdminDoc).filter(
            OaAdminDoc.id == source_doc_id,
            OaAdminDoc.tenant_id == current_user.tenant_id,
            OaAdminDoc.deleted_at.is_(None),
        ).first()
        if not src or not src.file_url:
            raise HTTPException(status_code=400, detail="所选留存资料不存在或无附件")
        file_url, file_name = src.file_url, src.file_name
    row = OaAdminDoc(
        tenant_id=current_user.tenant_id,
        category=category,
        title=title,
        note=(note or "").strip(),
        file_url=file_url,
        file_name=file_name,
        requester=current_user.username,
        requester_name=current_user.nickname or current_user.username,
        status="待打印" if category == "打印需求" else "已归档",
    )
    db.add(row)
    if category == "打印需求":
        _notify_admin_staff(
            db, current_user.tenant_id,
            "新打印需求",
            f"{row.requester_name} 提交了打印需求「{title}」" + (f"（备注：{row.note}）" if row.note else ""),
            link="cat:行政资料库",
        )
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


@router.patch("/admin/docs/{doc_id}/status")
def update_admin_doc_status(doc_id: int, payload: dict, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaAdminDoc).filter(
        OaAdminDoc.id == doc_id,
        OaAdminDoc.tenant_id == current_user.tenant_id,
        OaAdminDoc.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="资料不存在")
    status = (payload or {}).get("status", "")
    if status not in ("已归档", "待打印", "已打印"):
        raise HTTPException(status_code=400, detail="状态不合法")
    row.status = status
    db.commit()
    return {"success": True}


@router.delete("/admin/docs/{doc_id}")
def delete_admin_doc(doc_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = db.query(OaAdminDoc).filter(
        OaAdminDoc.id == doc_id,
        OaAdminDoc.tenant_id == current_user.tenant_id,
        OaAdminDoc.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="资料不存在")
    if not (_is_admin_like(current_user) or row.requester == current_user.username):
        raise HTTPException(status_code=403, detail="只能删除自己提交的资料")
    row.deleted_at = datetime.now()
    db.commit()
    return {"success": True}


class SupplyReviewPayload(BaseModel):
    """设备领用审批（管理员）"""
    status: str
    note: Optional[str] = None


@router.patch("/supplies/{record_id}/review")
def review_supply(record_id: int, payload: SupplyReviewPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if payload.status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="状态不合法")
    row = db.query(OaSupplyRecord).filter(
        OaSupplyRecord.id == record_id,
        OaSupplyRecord.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="领用申请不存在")
    review_via_approval(db, "supply", record_id, current_user, payload.status, (payload.note or "").strip())
    return {"success": True}


@router.delete("/supplies/{record_id}")
def delete_supply(record_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = db.query(OaSupplyRecord).filter(
        OaSupplyRecord.id == record_id,
        OaSupplyRecord.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="领用记录不存在")
    if not _is_admin_like(current_user):
        if row.username != current_user.username:
            raise HTTPException(status_code=403, detail="只能撤回自己的申请")
        if (row.status or "待审批") != "待审批":
            raise HTTPException(status_code=400, detail="已审批的申请不能撤回")
    cancel_open_instance(db, current_user.tenant_id, "supply", record_id, current_user, "领用申请已删除")
    db.delete(row)
    db.commit()
    return {"success": True}


# ==================== 验证码中心（手机号绑定 + 短信验证码） ====================

_CODE_RE = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")
_PLATFORM_RE = re.compile(r"【([^】]{1,20})】")


def _extract_platform_code(content: str):
    """从短信内容提取平台名（【签名】）与验证码（4-8位数字）"""
    platform = ""
    m = _PLATFORM_RE.search(content)
    if m:
        platform = m.group(1).strip()
    code = ""
    m = _CODE_RE.search(content)
    if m:
        code = m.group(0).strip()
    return platform, code


def _mask_phone(phone: str) -> str:
    if not phone:
        return ""
    if len(phone) > 7:
        return phone[:3] + "****" + phone[-4:]
    return "****" + phone[-4:]


def _mask_code(code: str) -> str:
    if not code:
        return ""
    if len(code) > 4:
        return code[:2] + "***" + code[-2:]
    return "***" + code[-2:]


class SmsWebhookPayload(BaseModel):
    """兼容 SmsForwarder「Webhook」转发：字段名做宽松映射"""
    model_config = {"extra": "ignore"}

    content: str = ""
    text: Optional[str] = None
    sender: Optional[str] = None
    phone: Optional[str] = None
    timestamp: Optional[int] = None


def _ensure_sms_schema():
    """幂等迁移：oa_sms_codes 增加 confirmed_by/confirmed_at 列，创建 oa_sms_forwarders 表"""
    from sqlalchemy import text
    try:
        OaSmsForwarder.__table__.create(engine, checkfirst=True)
    except Exception:
        pass
    for ddl in (
        "ALTER TABLE oa_sms_codes ADD COLUMN confirmed_by VARCHAR(64) NULL COMMENT '确认人姓名'",
        "ALTER TABLE oa_sms_codes ADD COLUMN confirmed_at DATETIME NULL COMMENT '确认时间'",
    ):
        try:
            with engine.connect() as conn:
                conn.execute(text(ddl))
                conn.commit()
        except Exception:
            pass


_ensure_sms_schema()


def ensure_sms_schema():
    """应用启动后再次执行（避免 router 导入阶段模型未加载全导致建表跳过）"""
    _ensure_sms_schema()


def _gen_forwarder_token() -> str:
    return secrets.token_hex(16)


@router.post("/sms/webhook")
@router.post("/sms/webhook/{token}")
@router.get("/sms/webhook/{token}")
async def sms_webhook(payload: Optional[SmsWebhookPayload] = None, request: Request = None,
                      token: Optional[str] = None,
                      x_oa_key: Optional[str] = Header(None, alias="X-OA-Key"),
                      db: Session = Depends(get_db)):
    """SmsForwarder 转发入口（支持多手机号多配置）

    鉴权二选一：
    1. 路径令牌 /sms/webhook/{token}（推荐，前端转发器配置生成，多手机号各自独立）
    2. 兼容旧密钥：query ?key= 或请求头 X-OA-Key（.env OA_SMS_WEBHOOK_KEY）
    短信为租户级共享，不归属个人。

    兼容 SmsForwarder 附录1 的三种提交方式：
    - webParams 以 { 开头的 JSON 报文（application/json）
    - webParams 为空时的 form 表单（application/x-www-form-urlencoded，from/content/timestamp/sign）
    - GET 方式（from/content 追加在 URL query 上）
    """
    settings = get_settings()
    forwarder = None
    if token:
        forwarder = db.query(OaSmsForwarder).filter(
            OaSmsForwarder.token == token, OaSmsForwarder.enabled == 1
        ).first()
        if not forwarder:
            raise HTTPException(status_code=404, detail="转发器配置不存在或已停用")
    else:
        key = request.query_params.get("key") or x_oa_key
        if not getattr(settings, "OA_SMS_WEBHOOK_KEY", "") or key != settings.OA_SMS_WEBHOOK_KEY:
            raise HTTPException(status_code=401, detail="webhook 密钥无效")

    # form 表单 / GET query 兜底解析（webParams 留空时 App 以表单提交 from/content/timestamp/sign）
    fields: dict = {}
    ct = (request.headers.get("content-type") or "").lower()
    try:
        if "application/x-www-form-urlencoded" in ct:
            parsed = parse_qs((await request.body()).decode("utf-8", "ignore"))
            fields = {k: v[0] for k, v in parsed.items() if v}
        elif request.method == "GET":
            fields = {k: request.query_params.get(k, "") for k in ("from", "content", "msg", "text", "phone", "sender") if request.query_params.get(k)}
    except Exception:
        fields = {}

    def pick(*names: str) -> str:
        for n in names:
            if n in fields and fields[n].strip():
                return fields[n].strip()
        return ""

    content = ((payload.content if payload else "") or (payload.text if payload else "") or "").strip() \
        or pick("content", "msg", "text")
    if not content:
        raise HTTPException(status_code=400, detail="短信内容为空")
    phone = ((payload.phone if payload else "") or (payload.sender if payload else "") or "").strip() \
        or pick("phone", "from") or pick("sender")
    phone = phone[:50]
    sender = pick("sender", "from") or None
    # 展示口径：phone 只存「对应手机号」（转发器配置里归属的手机号）；
    # 报文中的 from/sender 是短信发送方号码（如 106 平台号），只存入 sender，绝不混入 phone
    if forwarder:
        phone = (forwarder.phone or "").strip()[:50]
    platform, code = _extract_platform_code(content)
    tenant_id = forwarder.tenant_id if forwarder else 1
    row = OaSmsCode(
        tenant_id=tenant_id,
        phone=phone,
        sender=sender,
        platform=platform,
        code=code,
        content=content,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    # 飞书推送提醒（可选）：提示信息中带上对应手机号（脱敏）
    owner = forwarder.name if forwarder else "转发短信"
    owner_phone = _mask_phone(phone) if phone else "未配置"
    text = (
        f"🔐 验证码提醒（{owner}）\n对应手机号：{owner_phone}\n平台：{platform or '未知'}\n"
        f"验证码：{code or '未识别'}\n内容：{content[:120]}"
    )
    feishu_url = getattr(settings, "OA_SMS_FEISHU_WEBHOOK_URL", "")
    if feishu_url:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(feishu_url, json={"msg_type": "text", "content": {"text": text}})
        except Exception as e:
            logger.warning("验证码飞书推送失败: %s", e)
    return {"success": True, "data": {"id": row.id, "platform": platform, "code": code}}


class PhoneBindPayload(BaseModel):
    phone: str
    username: Optional[str] = None


# ==================== 会议室预约 ====================


def _ensure_meeting_schema():
    """幂等建表：oa_meeting_rooms / oa_meeting_bookings"""
    for tbl in (OaMeetingRoom.__table__, OaMeetingBooking.__table__):
        try:
            tbl.create(engine, checkfirst=True)
        except Exception:
            pass
    from sqlalchemy import text
    for ddl in (
        "ALTER TABLE oa_meeting_rooms ADD COLUMN owner VARCHAR(64) NULL DEFAULT '' COMMENT '会议室负责人账号'",
        "ALTER TABLE oa_meeting_rooms ADD COLUMN owner_name VARCHAR(64) NULL DEFAULT '' COMMENT '会议室负责人姓名'",
    ):
        try:
            with engine.connect() as conn:
                conn.execute(text(ddl))
                conn.commit()
        except Exception:
            pass


_ensure_meeting_schema()


def ensure_meeting_schema():
    _ensure_meeting_schema()


def _push_notification(db: Session, user: Optional[User], title: str, content: str, link: str = "", ntype: str = "meeting"):
    """写站内通知（notifications 表不存在/用户缺失时静默跳过）"""
    if not user:
        return
    try:
        db.execute(text(
            "INSERT INTO notifications (user_id, type, title, content, link, created_at) "
            "VALUES (:uid, :ntype, :title, :content, :link, NOW())"
        ), {"uid": user.id, "ntype": ntype, "title": title, "content": content, "link": link})
    except Exception as e:
        logger.warning("站内通知写入失败: %s", e)


def _find_user(db: Session, tenant_id: int, username: str) -> Optional[User]:
    if not username:
        return None
    return db.query(User).filter(
        User.tenant_id == tenant_id,
        User.username == username,
        User.deleted_at.is_(None),
    ).first()


# ==================== 客人接待 ====================


def _ensure_guest_schema():
    """幂等建表：oa_guest_visits / oa_guest_tasks"""
    for tbl in (OaGuestVisit.__table__, OaGuestTask.__table__):
        try:
            tbl.create(engine, checkfirst=True)
        except Exception:
            pass


_ensure_guest_schema()


def ensure_guest_schema():
    _ensure_guest_schema()


class GuestTaskItem(BaseModel):
    assignee: str = ""
    assignee_name: str = ""
    content: str


class GuestVisitPayload(BaseModel):
    """客人接待单（管理员创建/编辑）"""
    guest_name: str
    guest_company: str = ""
    arrive_time: str
    place: str = ""
    receptionist: str = ""
    receptionist_name: str = ""
    note: str = ""
    tasks: List[GuestTaskItem] = []


@router.get("/guest/visits")
def list_guest_visits(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """接待单列表：管理员看全部，普通用户看与自己相关（主接待/被分配任务）的单据"""
    is_admin = _is_admin_like(current_user)
    visits = db.query(OaGuestVisit).filter(
        OaGuestVisit.tenant_id == current_user.tenant_id,
        OaGuestVisit.deleted_at.is_(None),
    ).order_by(OaGuestVisit.arrive_time.desc()).all()
    if is_admin:
        visible = visits
    else:
        visit_ids_with_my_task = {
            t.visit_id for t in db.query(OaGuestTask).filter(
                OaGuestTask.tenant_id == current_user.tenant_id,
                OaGuestTask.deleted_at.is_(None),
                OaGuestTask.assignee == current_user.username,
            ).all()
        }
        visible = [
            v for v in visits
            if v.receptionist == current_user.username
            or v.creator == current_user.username
            or v.id in visit_ids_with_my_task
        ]
    data = []
    for v in visible:
        tasks = db.query(OaGuestTask).filter(
            OaGuestTask.visit_id == v.id,
            OaGuestTask.deleted_at.is_(None),
        ).order_by(OaGuestTask.id.asc()).all()
        data.append({
            "id": v.id,
            "guest_name": v.guest_name,
            "guest_company": v.guest_company,
            "arrive_time": str(v.arrive_time)[:19],
            "place": v.place,
            "receptionist": v.receptionist,
            "receptionist_name": v.receptionist_name,
            "note": v.note,
            "status": v.status,
            "creator": v.creator,
            "tasks": [{
                "id": t.id,
                "assignee": t.assignee,
                "assignee_name": t.assignee_name,
                "content": t.content,
                "status": t.status,
                "done_by": t.done_by,
                "done_at": str(t.done_at)[:19] if t.done_at else None,
                "can_done": bool(is_admin or t.assignee == current_user.username or not t.assignee),
            } for t in tasks],
        })
    return {"success": True, "data": data}


@router.post("/guest/visits")
def create_guest_visit(payload: GuestVisitPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    guest_name = (payload.guest_name or "").strip()
    if not guest_name:
        raise HTTPException(status_code=400, detail="请填写客户名称")
    try:
        arrive = datetime.fromisoformat(payload.arrive_time.replace("T", " "))
    except ValueError:
        raise HTTPException(status_code=400, detail="到达时间格式不正确")
    row = OaGuestVisit(
        tenant_id=current_user.tenant_id,
        guest_name=guest_name,
        guest_company=(payload.guest_company or "").strip(),
        arrive_time=arrive,
        place=(payload.place or "").strip(),
        receptionist=(payload.receptionist or "").strip(),
        receptionist_name=(payload.receptionist_name or "").strip(),
        note=(payload.note or "").strip(),
        creator=current_user.nickname or current_user.username,
    )
    db.add(row)
    db.flush()
    for t in payload.tasks or []:
        content = (t.content or "").strip()
        if not content:
            continue
        db.add(OaGuestTask(
            tenant_id=current_user.tenant_id,
            visit_id=row.id,
            assignee=(t.assignee or "").strip(),
            assignee_name=(t.assignee_name or "").strip(),
            content=content,
        ))
    db.commit()
    return {"success": True, "data": {"id": row.id}}


@router.patch("/guest/visits/{visit_id}")
def update_guest_visit(visit_id: int, payload: GuestVisitPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaGuestVisit).filter(
        OaGuestVisit.id == visit_id,
        OaGuestVisit.tenant_id == current_user.tenant_id,
        OaGuestVisit.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="接待单不存在")
    row.guest_name = (payload.guest_name or row.guest_name).strip()
    row.guest_company = (payload.guest_company or "").strip()
    try:
        row.arrive_time = datetime.fromisoformat(payload.arrive_time.replace("T", " "))
    except ValueError:
        raise HTTPException(status_code=400, detail="到达时间格式不正确")
    row.place = (payload.place or "").strip()
    row.receptionist = (payload.receptionist or "").strip()
    row.receptionist_name = (payload.receptionist_name or "").strip()
    row.note = (payload.note or "").strip()
    # 任务同步：先删后建（保留已完成任务的打勾记录）
    existing = db.query(OaGuestTask).filter(OaGuestTask.visit_id == row.id, OaGuestTask.deleted_at.is_(None)).all()
    keep_done = {(t.assignee, t.content): t for t in existing if t.status == "已完成"}
    for t in existing:
        t.deleted_at = datetime.now()
    for t in payload.tasks or []:
        content = (t.content or "").strip()
        if not content:
            continue
        prev = keep_done.get(((t.assignee or "").strip(), content))
        db.add(OaGuestTask(
            tenant_id=current_user.tenant_id,
            visit_id=row.id,
            assignee=(t.assignee or "").strip(),
            assignee_name=(t.assignee_name or "").strip(),
            content=content,
            status="已完成" if prev else "待完成",
            done_by=prev.done_by if prev else None,
            done_at=prev.done_at if prev else None,
        ))
    db.commit()
    return {"success": True}


@router.patch("/guest/visits/{visit_id}/status")
def update_guest_visit_status(visit_id: int, payload: dict, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaGuestVisit).filter(
        OaGuestVisit.id == visit_id,
        OaGuestVisit.tenant_id == current_user.tenant_id,
        OaGuestVisit.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="接待单不存在")
    status = (payload or {}).get("status", "")
    if status not in ("待准备", "接待中", "已完成", "已取消"):
        raise HTTPException(status_code=400, detail="状态不合法")
    row.status = status
    db.commit()
    return {"success": True}


@router.delete("/guest/visits/{visit_id}")
def delete_guest_visit(visit_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaGuestVisit).filter(
        OaGuestVisit.id == visit_id,
        OaGuestVisit.tenant_id == current_user.tenant_id,
        OaGuestVisit.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="接待单不存在")
    row.status = "已取消"
    row.deleted_at = datetime.now()
    db.commit()
    return {"success": True}


@router.patch("/guest/tasks/{task_id}/done")
def done_guest_task(task_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """准备工作打勾：被指派人本人或管理员可操作，留痕完成人与时间"""
    row = db.query(OaGuestTask).filter(
        OaGuestTask.id == task_id,
        OaGuestTask.tenant_id == current_user.tenant_id,
        OaGuestTask.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not (row.assignee == current_user.username or _is_admin_like(current_user)):
        raise HTTPException(status_code=403, detail="只能由被指派人本人完成")
    if row.status == "已完成":
        row.status = "待完成"
        row.done_by = None
        row.done_at = None
    else:
        row.status = "已完成"
        row.done_by = current_user.nickname or current_user.username
        row.done_at = datetime.now()
    db.commit()
    return {"success": True, "data": {"status": row.status, "done_by": row.done_by, "done_at": str(row.done_at) if row.done_at else None}}


class GuestTaskAddPayload(BaseModel):
    assignee: str = ""
    assignee_name: str = ""
    content: str


@router.post("/guest/visits/{visit_id}/tasks")
def add_guest_task(visit_id: int, payload: GuestTaskAddPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    visit = db.query(OaGuestVisit).filter(
        OaGuestVisit.id == visit_id,
        OaGuestVisit.tenant_id == current_user.tenant_id,
        OaGuestVisit.deleted_at.is_(None),
    ).first()
    if not visit:
        raise HTTPException(status_code=404, detail="接待单不存在")
    content = (payload.content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="请填写准备工作内容")
    row = OaGuestTask(
        tenant_id=current_user.tenant_id,
        visit_id=visit_id,
        assignee=(payload.assignee or "").strip(),
        assignee_name=(payload.assignee_name or "").strip(),
        content=content,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


class RoomPayload(BaseModel):
    """会议室配置（管理员维护）"""
    name: str
    capacity: int = 0
    location: str = ""
    equipment: str = ""
    owner: str = ""
    owner_name: str = ""
    remark: str = ""
    enabled: bool = True


class BookingPayload(BaseModel):
    """会议室预约（force=管理员强制占用，自动取消冲突预约并通知相关人）"""
    room_id: int
    title: str
    start_time: str
    end_time: str
    participants: Optional[str] = ""
    note: Optional[str] = ""
    force: bool = False


@router.get("/meeting/rooms")
def list_meeting_rooms(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = db.query(OaMeetingRoom).filter(
        OaMeetingRoom.tenant_id == current_user.tenant_id,
        OaMeetingRoom.deleted_at.is_(None),
    ).order_by(OaMeetingRoom.enabled.desc(), OaMeetingRoom.id.asc()).all()
    return {"success": True, "data": [{
        "id": r.id,
        "name": r.name,
        "capacity": r.capacity,
        "location": r.location,
        "equipment": r.equipment,
        "enabled": bool(r.enabled),
        "owner": r.owner or "",
        "owner_name": r.owner_name or "",
        "remark": r.remark,
        "creator": r.creator,
    } for r in rows]}


@router.post("/meeting/rooms")
def create_meeting_room(payload: RoomPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写会议室名称")
    row = OaMeetingRoom(
        tenant_id=current_user.tenant_id,
        name=name,
        capacity=payload.capacity,
        location=(payload.location or "").strip(),
        equipment=(payload.equipment or "").strip(),
        owner=(payload.owner or "").strip(),
        owner_name=(payload.owner_name or "").strip(),
        remark=(payload.remark or "").strip(),
        enabled=1 if payload.enabled else 0,
        creator=current_user.nickname or current_user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


@router.patch("/meeting/rooms/{room_id}")
def update_meeting_room(room_id: int, payload: RoomPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaMeetingRoom).filter(
        OaMeetingRoom.id == room_id,
        OaMeetingRoom.tenant_id == current_user.tenant_id,
        OaMeetingRoom.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="会议室不存在")
    row.name = (payload.name or row.name).strip()
    row.capacity = payload.capacity
    row.location = (payload.location or "").strip()
    row.equipment = (payload.equipment or "").strip()
    row.owner = (payload.owner or "").strip()
    row.owner_name = (payload.owner_name or "").strip()
    row.remark = (payload.remark or "").strip()
    row.enabled = 1 if payload.enabled else 0
    db.commit()
    return {"success": True}


@router.delete("/meeting/rooms/{room_id}")
def delete_meeting_room(room_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaMeetingRoom).filter(
        OaMeetingRoom.id == room_id,
        OaMeetingRoom.tenant_id == current_user.tenant_id,
        OaMeetingRoom.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="会议室不存在")
    db.delete(row)
    db.commit()
    return {"success": True}


@router.get("/meeting/bookings")
def list_meeting_bookings(date: str = "", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """某天的全部预约（按日期查询，前端据此渲染各会议室时段与实时状态）"""
    day = (date or datetime.now().strftime("%Y-%m-%d"))[:10]
    try:
        day_start = datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    day_end = day_start.replace(hour=23, minute=59, second=59)
    rows = db.query(OaMeetingBooking).filter(
        OaMeetingBooking.tenant_id == current_user.tenant_id,
        OaMeetingBooking.deleted_at.is_(None),
        OaMeetingBooking.status == "已预约",
        OaMeetingBooking.start_time < day_end,
        OaMeetingBooking.end_time > day_start,
    ).order_by(OaMeetingBooking.start_time.asc()).all()
    return {"success": True, "data": [{
        "id": b.id,
        "room_id": b.room_id,
        "title": b.title,
        "booker": b.booker,
        "booker_name": b.booker_name,
        "participants": b.participants,
        "start_time": str(b.start_time)[:19],
        "end_time": str(b.end_time)[:19],
        "note": b.note,
        "can_cancel": bool(b.booker == current_user.username or _is_admin_like(current_user)),
    } for b in rows]}


@router.post("/meeting/bookings")
def create_meeting_booking(payload: BookingPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    # 行锁串行化同一会议室的并发预订请求，避免并发抢订导致重复预约
    room = db.query(OaMeetingRoom).filter(
        OaMeetingRoom.id == payload.room_id,
        OaMeetingRoom.tenant_id == current_user.tenant_id,
        OaMeetingRoom.deleted_at.is_(None),
    ).with_for_update().first()
    if not room or not room.enabled:
        raise HTTPException(status_code=404, detail="会议室不存在或已停用")
    if payload.force and not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可强制占用会议室")
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="请填写会议主题")
    try:
        start = datetime.fromisoformat(payload.start_time.replace("T", " "))
        end = datetime.fromisoformat(payload.end_time.replace("T", " "))
    except ValueError:
        raise HTTPException(status_code=400, detail="时间格式不正确")
    if end <= start:
        raise HTTPException(status_code=400, detail="结束时间必须晚于开始时间")
    # 冲突检测：同会议室、未取消、时间区间重叠
    clash = db.query(OaMeetingBooking).filter(
        OaMeetingBooking.room_id == room.id,
        OaMeetingBooking.status == "已预约",
        OaMeetingBooking.deleted_at.is_(None),
        OaMeetingBooking.start_time < end,
        OaMeetingBooking.end_time > start,
    ).first()
    if clash and not payload.force:
        raise HTTPException(status_code=409, detail=f"时间冲突：{clash.start_time[:16]}~{clash.end_time[:16]} 已被 {clash.booker_name or clash.booker} 预约（{clash.title}）")
    booker_name = current_user.nickname or current_user.username
    cancelled_count = 0
    if clash and payload.force:
        # 强制占用：取消冲突预约并通知原预约人与会议室负责人
        clashes = db.query(OaMeetingBooking).filter(
            OaMeetingBooking.room_id == room.id,
            OaMeetingBooking.status == "已预约",
            OaMeetingBooking.deleted_at.is_(None),
            OaMeetingBooking.start_time < end,
            OaMeetingBooking.end_time > start,
        ).all()
        for c in clashes:
            c.status = "已取消"
            cancelled_count += 1
            c_user = _find_user(db, current_user.tenant_id, c.booker)
            if c.booker != current_user.username:
                _push_notification(
                    db, c_user,
                    "会议室预约被调整",
                    f"您预约的「{room.name}」（{c.start_time[:16]}~{c.end_time[:16]} {c.title}）已被管理员 {booker_name} 强制占用，请重新安排。",
                    link="sub:meeting", ntype="meeting",
                )
    row = OaMeetingBooking(
        tenant_id=current_user.tenant_id,
        room_id=room.id,
        title=title,
        booker=current_user.username,
        booker_name=booker_name,
        participants=(payload.participants or "").strip(),
        start_time=start,
        end_time=end,
        note=(payload.note or "").strip() + ("（管理员强制占用）" if payload.force and clash else ""),
    )
    db.add(row)
    # 通知会议室负责人（占用即通知）
    if room.owner and room.owner != current_user.username:
        _push_notification(
            db, _find_user(db, current_user.tenant_id, room.owner),
            f"会议室「{room.name}」被占用",
            f"{booker_name} 预约了您负责的会议室「{room.name}」：{start.strftime('%m-%d %H:%M')}~{end.strftime('%H:%M')}（{title}）{ '，含强制占用调整' if payload.force and clash else '' }。",
            link="sub:meeting", ntype="meeting",
        )
    if payload.force and clash:
        log_oa_action(db, current_user, "强制占用会议室", target_type="meeting_booking", target_id=row.id,
                      target_name=f"{room.name} {start:%m-%d %H:%M}",
                      summary=f"强制占用「{room.name}」{start:%Y-%m-%d %H:%M}~{end:%H:%M}（{title}），取消 {cancelled_count} 条冲突预约")
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id, "forced": bool(payload.force and clash), "cancelled": cancelled_count}}


@router.patch("/meeting/bookings/{booking_id}/cancel")
def cancel_meeting_booking(booking_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = db.query(OaMeetingBooking).filter(
        OaMeetingBooking.id == booking_id,
        OaMeetingBooking.tenant_id == current_user.tenant_id,
        OaMeetingBooking.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="预约记录不存在")
    if not (row.booker == current_user.username or _is_admin_like(current_user)):
        raise HTTPException(status_code=403, detail="只能取消自己的预约（管理员可取消任意预约）")
    row.status = "已取消"
    db.commit()
    return {"success": True}


@router.get("/sms/open/latest")
def sms_open_latest(token: str = "", platform: str = "", limit: int = 1, db: Session = Depends(get_db)):
    """开放取码接口：无需登录，凭转发器 token 鉴权（与 webhook 同一 token）

    用途：RPA / 自动化脚本直接拉取最新验证码。
    参数：
    - token: 转发器令牌（必填，转发器配置生成）
    - platform: 平台名模糊过滤（可选，如 amazon）
    - limit: 返回条数 1~20，默认 1（最新一条）
    """
    if not token.strip():
        raise HTTPException(status_code=400, detail="缺少 token 参数")
    forwarder = db.query(OaSmsForwarder).filter(
        OaSmsForwarder.token == token.strip(), OaSmsForwarder.enabled == 1
    ).first()
    if not forwarder:
        raise HTTPException(status_code=404, detail="token 无效或转发器已停用")
    q = db.query(OaSmsCode).filter(OaSmsCode.tenant_id == forwarder.tenant_id)
    pf = (platform or "").strip()
    if pf:
        q = q.filter(OaSmsCode.platform.like(f"%{pf}%"))
    rows = q.order_by(OaSmsCode.received_at.desc(), OaSmsCode.id.desc()).limit(max(1, min(limit, 20))).all()
    now = date.today()
    return {"success": True, "data": [{
        "id": r.id,
        "platform": r.platform,
        "code": r.code,
        "phone": r.phone,
        "content": r.content,
        "confirmed_by": r.confirmed_by,
        "received_at": str(r.received_at) if r.received_at else None,
        "expired": bool(r.received_at and r.received_at.date() < now),
    } for r in rows]}


class ForwarderPayload(BaseModel):
    """短信转发器配置（多手机号/多设备，URL 由 token 自定义）"""
    name: str
    phone: Optional[str] = ""
    token: Optional[str] = None
    remark: Optional[str] = ""
    enabled: bool = True


@router.get("/sms/forwarders")
def list_forwarders(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可查看短信转发器配置")
    rows = db.query(OaSmsForwarder).filter(
        OaSmsForwarder.tenant_id == current_user.tenant_id,
        OaSmsForwarder.deleted_at.is_(None),
    ).order_by(OaSmsForwarder.id.desc()).all()
    return {"success": True, "data": [{
        "id": r.id,
        "name": r.name,
        "phone": r.phone or "",
        "token": r.token,
        "enabled": bool(r.enabled),
        "remark": r.remark or "",
        "creator": r.creator,
        "created_at": str(r.created_at) if r.created_at else None,
    } for r in rows]}


@router.post("/sms/forwarders")
def create_forwarder(payload: ForwarderPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写转发器名称")
    token = (payload.token or "").strip() or _gen_forwarder_token()
    exists = db.query(OaSmsForwarder).filter(OaSmsForwarder.token == token, OaSmsForwarder.deleted_at.is_(None)).first()
    if exists:
        raise HTTPException(status_code=400, detail="URL 标识已存在，请换一个")
    row = OaSmsForwarder(
        tenant_id=current_user.tenant_id,
        name=name,
        phone=(payload.phone or "").strip(),
        token=token,
        remark=(payload.remark or "").strip(),
        enabled=1 if payload.enabled else 0,
        creator=current_user.nickname or current_user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id, "token": row.token}}


@router.patch("/sms/forwarders/{forwarder_id}")
def update_forwarder(forwarder_id: int, payload: ForwarderPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaSmsForwarder).filter(
        OaSmsForwarder.id == forwarder_id,
        OaSmsForwarder.tenant_id == current_user.tenant_id,
        OaSmsForwarder.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="转发器配置不存在")
    if (payload.name or "").strip():
        row.name = payload.name.strip()
    if payload.token is not None and payload.token.strip():
        dup = db.query(OaSmsForwarder).filter(
            OaSmsForwarder.token == payload.token.strip(),
            OaSmsForwarder.id != forwarder_id,
            OaSmsForwarder.deleted_at.is_(None),
        ).first()
        if dup:
            raise HTTPException(status_code=400, detail="URL 标识已存在，请换一个")
        row.token = payload.token.strip()
    row.phone = (payload.phone or "").strip()
    row.remark = (payload.remark or "").strip()
    row.enabled = 1 if payload.enabled else 0
    db.commit()
    return {"success": True}


@router.delete("/sms/forwarders/{forwarder_id}")
def delete_forwarder(forwarder_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    row = db.query(OaSmsForwarder).filter(
        OaSmsForwarder.id == forwarder_id,
        OaSmsForwarder.tenant_id == current_user.tenant_id,
        OaSmsForwarder.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="转发器配置不存在")
    db.delete(row)
    db.commit()
    return {"success": True}


@router.get("/sms/bindings")
def list_bindings(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    q = db.query(OaPhoneBinding).filter(OaPhoneBinding.tenant_id == current_user.tenant_id)
    if not _is_admin_like(current_user):
        q = q.filter(OaPhoneBinding.username == current_user.username)
    rows = q.order_by(OaPhoneBinding.id.desc()).all()
    return {"success": True, "data": [{
        "id": r.id, "username": r.username, "nickname": r.nickname,
        "phone": _mask_phone(r.phone or ""),
        "created_at": str(r.created_at) if r.created_at else None,
    } for r in rows]}


@router.post("/sms/bindings")
def bind_phone(payload: PhoneBindPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    phone = (payload.phone or "").strip()
    if not re.fullmatch(r"\d{5,20}", phone):
        raise HTTPException(status_code=400, detail="手机号格式不正确")
    username, nickname = current_user.username, current_user.nickname
    if _is_admin_like(current_user) and payload.username:
        target = db.query(User).filter(
            User.username == payload.username,
            User.tenant_id == current_user.tenant_id,
        ).first()
        if not target:
            raise HTTPException(status_code=404, detail="用户不存在")
        username, nickname = target.username, target.nickname or target.username
    exists = db.query(OaPhoneBinding).filter(OaPhoneBinding.phone == phone).first()
    if exists:
        raise HTTPException(status_code=400, detail="该手机号已被绑定")
    row = OaPhoneBinding(tenant_id=current_user.tenant_id, username=username, nickname=nickname, phone=phone)
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


@router.delete("/sms/bindings/{binding_id}")
def unbind_phone(binding_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = db.query(OaPhoneBinding).filter(
        OaPhoneBinding.id == binding_id,
        OaPhoneBinding.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="绑定记录不存在")
    if not _is_admin_like(current_user) and row.username != current_user.username:
        raise HTTPException(status_code=403, detail="仅可解绑自己的手机号")
    db.delete(row)
    db.commit()
    return {"success": True}


@router.get("/sms")
def list_sms(keyword: str = "", only_unread: bool = False, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """验证码列表：租户级共享，所有人可见；接口返回完整手机号与完整验证码，号码脱敏由前端展示层处理"""
    q = db.query(OaSmsCode).filter(OaSmsCode.tenant_id == current_user.tenant_id)
    if only_unread:
        q = q.filter(OaSmsCode.is_read == 0)
    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        q = q.filter(OaSmsCode.content.like(like) | OaSmsCode.platform.like(like) | OaSmsCode.sender.like(like) | OaSmsCode.phone.like(like))
    rows = q.order_by(OaSmsCode.received_at.desc(), OaSmsCode.id.desc()).limit(200).all()
    is_admin = _is_admin_like(current_user)
    # 读取兜底：phone 只允许是转发器配置的「对应手机号」，
    # 历史旧数据（后端未重启期间入库的发送方号码）不外显，避免页面出现 106****xxxx
    fwd_rows = db.query(OaSmsForwarder.phone, OaSmsForwarder.name).filter(
        OaSmsForwarder.tenant_id == current_user.tenant_id,
        OaSmsForwarder.enabled == 1,
        OaSmsForwarder.deleted_at.is_(None),
    ).all()
    phone_to_name = {(p or "").strip(): (n or "").strip() for p, n in fwd_rows if (p or "").strip()}
    valid_phones = set(phone_to_name.keys())
    now = date.today()
    data = []
    for r in rows:
        expired = bool(r.received_at and r.received_at.date() < now)
        phone_out = (r.phone or "").strip()
        if phone_out and phone_out not in valid_phones:
            phone_out = ""
        data.append({
            "id": r.id,
            "phone": phone_out,
            # 通道名称：按对应手机号反查转发器名称（如 F账号），无匹配则为空
            "channel": phone_to_name.get(phone_out, ""),
            "sender": r.sender,
            "platform": r.platform,
            "code": r.code or "",
            "content": r.content,
            "is_read": bool(r.is_read),
            "confirmed_by": r.confirmed_by,
            "confirmed_at": str(r.confirmed_at) if r.confirmed_at else None,
            "received_at": str(r.received_at) if r.received_at else None,
            "expired": expired,
            "can_view_full": is_admin,
        })
    unread = sum(1 for r in rows if r.is_read != 1)
    return {"success": True, "data": {"unread": unread, "items": data}}


@router.patch("/sms/{sms_id}/read")
def mark_sms_read(sms_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = db.query(OaSmsCode).filter(
        OaSmsCode.id == sms_id,
        OaSmsCode.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    row.is_read = 1
    db.commit()
    return {"success": True}


@router.patch("/sms/{sms_id}/confirm")
def confirm_sms(sms_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """确认验证码：记录确认人与时间（谁点击了确认）"""
    row = db.query(OaSmsCode).filter(
        OaSmsCode.id == sms_id,
        OaSmsCode.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    row.confirmed_by = current_user.nickname or current_user.username
    row.confirmed_at = datetime.now()
    row.is_read = 1
    db.commit()
    return {"success": True, "data": {"confirmed_by": row.confirmed_by, "confirmed_at": str(row.confirmed_at)}}


@router.post("/sms/read-all")
def mark_all_read(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    q = db.query(OaSmsCode).filter(OaSmsCode.tenant_id == current_user.tenant_id, OaSmsCode.is_read == 0)
    q.update({"is_read": True}, synchronize_session=False)
    db.commit()
    return {"success": True}


@router.delete("/sms/{sms_id}")
def delete_sms(sms_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可删除验证码记录")
    row = db.query(OaSmsCode).filter(
        OaSmsCode.id == sms_id,
        OaSmsCode.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    db.delete(row)
    db.commit()
    return {"success": True}


# ==================== 招聘管理（岗位 / 候选人 / 面试 / 背调 / 入职） ====================

def _serialize_position(p, interviews, candidates):
    cand_map = {c.id: (c.name or "") for c in (candidates or [])}
    # 已生成面试记录的候选人视为「已转移到面试栏」，岗位卡候选人列表不再展示
    moved_ids = {i.candidate_id for i in (interviews or []) if i.candidate_id}
    card_candidates = [c for c in (candidates or []) if c.id not in moved_ids]
    department = ""
    try:
        from sqlalchemy.orm import object_session
        sess = object_session(p)
        if sess is not None:
            val = sess.execute(text(
                "SELECT department FROM oa_recruit_positions WHERE id = :i"), {"i": p.id}).scalar()
            department = val or ""
    except Exception:
        department = ""
    return {
        "id": p.id,
        "position_name": p.position_name,
        "requirement": p.requirement,
        "salary": p.salary,
        "department": department,
        "status": p.status,
        "creator": str(p.creator or ""),
        "created_at": str(p.created_at) if p.created_at else None,
        "candidates": [{"id": c.id, "name": c.name, "resume_url": c.resume_url} for c in card_candidates],
        "interviews": [{
            "id": i.id, "round": i.round, "result": i.result, "situation": i.situation,
            "candidate_id": i.candidate_id,
            "candidate_name": cand_map.get(i.candidate_id, ""),
            "start_time": getattr(i, "start_time", None),
            "round_started_at": getattr(i, "round_started_at", None),
            "interview_time": getattr(i, "interview_time", None),
            "interviewer": getattr(i, "interviewer", None),
            "created_at": str(i.created_at)[:16] if getattr(i, "created_at", None) else None,
        } for i in sorted(interviews or [], key=lambda x: x.round or 0)],
    }


@router.get("/recruit")
def list_recruit(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """招聘岗位（含候选人 + 面试记录）列表，面试按岗位/人员分组返回"""
    positions = db.query(OaRecruitPosition).filter(
        OaRecruitPosition.tenant_id == current_user.tenant_id,
    ).order_by(OaRecruitPosition.id.desc()).all()
    ids = [p.id for p in positions]
    interviews = db.query(OaInterview).filter(
        OaInterview.tenant_id == current_user.tenant_id,
        OaInterview.position_id.in_(ids),
    ).all() if ids else []
    candidates = db.query(OaRecruitCandidate).filter(
        OaRecruitCandidate.tenant_id == current_user.tenant_id,
        OaRecruitCandidate.position_id.in_(ids),
    ).all() if ids else []
    by_pos = {}
    cand_by_pos = {}
    for i in interviews:
        by_pos.setdefault(i.position_id, []).append(i)
    for c in candidates:
        cand_by_pos.setdefault(c.position_id, []).append(c)
    return {"success": True, "data": [
        _serialize_position(p, by_pos.get(p.id, []), cand_by_pos.get(p.id, [])) for p in positions
    ]}


class CandidateItem(BaseModel):
    name: str
    resume_url: Optional[str] = None


class PositionPayload(BaseModel):
    position_name: str
    requirement: Optional[str] = None
    salary: Optional[str] = None
    department: Optional[str] = None
    candidates: list[CandidateItem] = []
    status: Optional[str] = None


def _replace_candidates(db: Session, position_id: int, tenant_id: int, items):
    """整体保存岗位下的候选人：同名候选人保留原ID（面试记录不断链），删除的候选人其面试记录解除关联"""
    existing = {}
    for c in db.query(OaRecruitCandidate).filter(OaRecruitCandidate.position_id == position_id).all():
        existing[(c.name or "")] = c
    keep_ids = set()
    for item in (items or []):
        name = (item.name or "").strip()[:100]
        match = existing.get(name)
        if match:
            match.resume_url = item.resume_url
            keep_ids.add(match.id)
        else:
            c = OaRecruitCandidate(tenant_id=tenant_id, position_id=position_id, name=name, resume_url=item.resume_url)
            db.add(c)
            db.flush()
            keep_ids.add(c.id)
    for c in existing.values():
        if c.id not in keep_ids:
            db.query(OaInterview).filter(OaInterview.candidate_id == c.id).update(
                {OaInterview.candidate_id: None}, synchronize_session=False)
            db.delete(c)


@router.post("/recruit")
def create_position(payload: PositionPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可发布或修改招聘岗位")
    if not (payload.position_name or "").strip():
        raise HTTPException(status_code=400, detail="岗位名称不能为空")
    pos_name = payload.position_name.strip()
    creator_name = current_user.nickname or current_user.username
    # 防重复提交：5 秒内同一创建人提交的同名岗位直接返回已有记录
    try:
        from datetime import timedelta
        dup = db.query(OaRecruitPosition).filter(
            OaRecruitPosition.tenant_id == current_user.tenant_id,
            OaRecruitPosition.position_name == pos_name,
            OaRecruitPosition.creator == creator_name,
            OaRecruitPosition.created_at >= datetime.now() - timedelta(seconds=5),
        ).order_by(OaRecruitPosition.id.desc()).first()
        if dup:
            if payload.candidates:
                _replace_candidates(db, dup.id, current_user.tenant_id, payload.candidates)
                db.commit()
            return {"success": True, "data": {"id": dup.id, "deduplicated": True}}
    except HTTPException:
        raise
    except Exception as _e:
        logger.warning("招聘岗位重复提交检测跳过: %s", _e)
    row = OaRecruitPosition(
        tenant_id=current_user.tenant_id,
        position_name=pos_name,
        requirement=payload.requirement,
        salary=payload.salary,
        creator=creator_name,
    )
    db.add(row)
    db.flush()
    if payload.department is not None:
        try:
            db.execute(text(
                "UPDATE oa_recruit_positions SET department = :d WHERE id = :i AND tenant_id = :t"
            ), {"d": (payload.department or "").strip() or None, "i": row.id, "t": current_user.tenant_id})
        except Exception as _e:
            logger.warning("写入岗位部门失败: %s", _e)
    if payload.status:
        try:
            db.execute(text(
                "UPDATE oa_recruit_positions SET status = :s WHERE id = :i AND tenant_id = :t"
            ), {"s": payload.status, "i": row.id, "t": current_user.tenant_id})
        except Exception:
            pass
    _replace_candidates(db, row.id, current_user.tenant_id, payload.candidates)
    log_oa_action(db, current_user, "发布招聘岗位", target_type="recruit_position", target_id=row.id,
                  target_name=row.position_name, summary=f"发布招聘岗位「{row.position_name}」")
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


class CandidatesReplacePayload(BaseModel):
    candidates: list[CandidateItem]


@router.put("/recruit/{position_id}/candidates")
def replace_candidates(position_id: int, payload: CandidatesReplacePayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可修改候选人员")
    pos = db.query(OaRecruitPosition).filter(
        OaRecruitPosition.id == position_id,
        OaRecruitPosition.tenant_id == current_user.tenant_id,
    ).first()
    if not pos:
        raise HTTPException(status_code=404, detail="岗位不存在")
    _replace_candidates(db, position_id, current_user.tenant_id, payload.candidates)
    db.commit()
    return {"success": True}


class PositionUpdatePayload(BaseModel):
    position_name: Optional[str] = None
    requirement: Optional[str] = None
    salary: Optional[str] = None
    department: Optional[str] = None
    status: Optional[str] = None


@router.patch("/recruit/{position_id}")
def update_position(position_id: int, payload: PositionUpdatePayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可修改招聘岗位")
    row = db.query(OaRecruitPosition).filter(
        OaRecruitPosition.id == position_id,
        OaRecruitPosition.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="岗位不存在")
    for field in ("position_name", "requirement", "salary", "status"):
        val = getattr(payload, field, None)
        if val is not None:
            setattr(row, field, val)
    if payload.department is not None:
        try:
            db.execute(text(
                "UPDATE oa_recruit_positions SET department = :d WHERE id = :i AND tenant_id = :t"
            ), {"d": (payload.department or "").strip() or None, "i": position_id, "t": current_user.tenant_id})
        except Exception as _e:
            logger.warning("更新岗位部门失败: %s", _e)
    db.commit()
    return {"success": True}


@router.delete("/recruit/{position_id}")
def delete_position(position_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可删除招聘岗位")
    row = db.query(OaRecruitPosition).filter(
        OaRecruitPosition.id == position_id,
        OaRecruitPosition.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="岗位不存在")
    position_name = row.position_name
    db.query(OaInterview).filter(OaInterview.position_id == position_id).delete()
    db.query(OaRecruitCandidate).filter(OaRecruitCandidate.position_id == position_id).delete()
    db.delete(row)
    log_oa_action(db, current_user, "删除招聘岗位", target_type="recruit_position", target_id=position_id,
                  target_name=position_name, before_data={"position_name": position_name}, summary=f"删除招聘岗位「{position_name}」")
    db.commit()
    return {"success": True}


class InterviewPayload(BaseModel):
    round: int
    result: str = "待面试"
    situation: Optional[str] = None


def _auto_create_background_check(db: Session, tenant_id: int, position_id: int, candidate_id, creator):
    """三轮面试通过后自动生成该候选人的背景调查（已存在则跳过）"""
    exists = db.query(OaBackgroundCheck).filter(
        OaBackgroundCheck.position_id == position_id,
        OaBackgroundCheck.candidate_id == candidate_id,
    ).first()
    if not exists:
        db.add(OaBackgroundCheck(tenant_id=tenant_id, position_id=position_id,
                                 candidate_id=candidate_id, creator=creator))


@router.post("/recruit/{position_id}/interviews")
def create_interview(position_id: int, payload: InterviewPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """新增面试记录：按岗位下每个候选人各生成一条；结果为「通过」时自动生成下一轮（最多三轮）"""
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可开启面试")
    pos = db.query(OaRecruitPosition).filter(
        OaRecruitPosition.id == position_id,
        OaRecruitPosition.tenant_id == current_user.tenant_id,
    ).first()
    if not pos:
        raise HTTPException(status_code=404, detail="岗位不存在")
    if payload.round not in INTERVIEW_ROUNDS:
        raise HTTPException(status_code=400, detail="面试轮数只能是 1/2/3")
    candidates = db.query(OaRecruitCandidate).filter(
        OaRecruitCandidate.position_id == position_id,
    ).order_by(OaRecruitCandidate.id).all()
    if not candidates:
        raise HTTPException(status_code=400, detail="该岗位暂无候选人，请先在「招聘岗位」中填写待面试人员")
    creator = current_user.nickname or current_user.username
    created = 0
    # 批次时间：本次点击「开启一轮面试」的时间；同批候选人同值，面试栏按此分组
    batch_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    for cand in candidates:
        exists = db.query(OaInterview).filter(
            OaInterview.position_id == position_id,
            OaInterview.candidate_id == cand.id,
            OaInterview.round == payload.round,
        ).first()
        if exists:
            continue
        db.add(OaInterview(tenant_id=current_user.tenant_id, position_id=position_id,
                           candidate_id=cand.id, round=payload.round, result=payload.result,
                           situation=payload.situation, creator=creator,
                           start_time=batch_time, round_started_at=batch_time))
        created += 1
        if payload.result == "通过" and payload.round < 3:
            next_exists = db.query(OaInterview).filter(
                OaInterview.position_id == position_id,
                OaInterview.candidate_id == cand.id,
                OaInterview.round == payload.round + 1,
            ).first()
            if not next_exists:
                db.add(OaInterview(tenant_id=current_user.tenant_id, position_id=position_id,
                                   candidate_id=cand.id, round=payload.round + 1, result="待面试",
                                   creator=creator, round_started_at=batch_time))
        if payload.round == 3 and payload.result == "通过":
            pos.status = "已招满"
            _auto_create_background_check(db, current_user.tenant_id, position_id, cand.id, creator)
    if not created:
        raise HTTPException(status_code=400, detail="该岗位暂无候选人，请先在「招聘岗位」中填写待面试人员")
    db.commit()
    # 开启面试后：岗位下候选人「清空转移」到面试栏
    # （候选人行保留用于姓名/简历关联，岗位卡通过「已有面试记录」过滤不再展示）
    return {"success": True, "data": {"created": created}}


class CandidateDeletePayload(BaseModel):
    ids: List[int] = []


@router.post("/recruit/candidates/delete")
def delete_candidates(payload: CandidateDeletePayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """彻底删除候选人（管理员）：级联删除该候选人的面试 / 背调 / 入职记录"""
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可删除候选记录")
    deleted = 0
    for cid in payload.ids:
        row = db.query(OaRecruitCandidate).filter(
            OaRecruitCandidate.id == cid,
            OaRecruitCandidate.tenant_id == current_user.tenant_id,
        ).first()
        if not row:
            continue
        name = row.name
        pos_id = row.position_id
        # 找到该候选人的历史面试（candidate_id 可能为空的历史数据，按姓名+岗位兜底）
        iv_rows = db.query(OaInterview).filter(
            OaInterview.position_id == pos_id,
            OaInterview.candidate_id == cid).all()
        iv_ids = [r.id for r in iv_rows]
        db.query(OaInterview).filter(OaInterview.id.in_(iv_ids)).delete(synchronize_session=False)
        db.query(OaBackgroundCheck).filter(
            OaBackgroundCheck.candidate_id == cid).delete(synchronize_session=False)
        db.query(OaOnboarding).filter(
            OaOnboarding.candidate_id == cid).delete(synchronize_session=False)
        db.delete(row)
        deleted += 1
        _ = name  # 记录名仅用于日志追踪
    db.commit()
    return {"success": True, "data": {"deleted": deleted}}


class InterviewUpdatePayload(BaseModel):
    result: Optional[str] = None
    situation: Optional[str] = None
    interview_time: Optional[str] = None
    interviewer: Optional[str] = None


@router.patch("/recruit/interviews/{interview_id}")
def update_interview(interview_id: int, payload: InterviewUpdatePayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """更新面试结果/情况；「通过」时自动生成下一轮（最多三轮）"""
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可修改面试结果")
    row = db.query(OaInterview).filter(
        OaInterview.id == interview_id,
        OaInterview.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="面试记录不存在")
    if payload.situation is not None:
        row.situation = payload.situation
    if payload.interview_time is not None:
        row.interview_time = payload.interview_time
    if payload.interviewer is not None:
        row.interviewer = payload.interviewer
    if payload.result is not None:
        row.result = payload.result
        creator = current_user.nickname or current_user.username
        if payload.result == "通过" and (row.round or 0) < 3:
            next_row = db.query(OaInterview).filter(
                OaInterview.position_id == row.position_id,
                OaInterview.candidate_id == row.candidate_id,
                OaInterview.round == (row.round or 0) + 1,
            ).first()
            if not next_row:
                db.add(OaInterview(tenant_id=current_user.tenant_id, position_id=row.position_id,
                                   candidate_id=row.candidate_id, round=(row.round or 0) + 1,
                                   result="待面试", creator=creator,
                                   round_started_at=getattr(row, "round_started_at", None) or row.start_time))
        if payload.result == "通过" and (row.round or 0) == 3:
            pos = db.query(OaRecruitPosition).filter(OaRecruitPosition.id == row.position_id).first()
            if pos:
                pos.status = "已招满"
            _auto_create_background_check(db, current_user.tenant_id, row.position_id, row.candidate_id, creator)
    db.commit()
    return {"success": True}


@router.delete("/recruit/interviews/{interview_id}")
def delete_interview(interview_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可删除面试记录")
    row = db.query(OaInterview).filter(
        OaInterview.id == interview_id,
        OaInterview.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="面试记录不存在")
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post("/recruit/resume")
async def upload_resume(file: UploadFile, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """上传简历附件到 TOS，返回访问 URL（上传放到线程池，避免阻塞事件循环）"""
    from starlette.concurrency import run_in_threadpool
    file_name = (file.filename or "简历.pdf").strip() or "简历.pdf"
    content = await file.read()
    try:
        await file.close()
    except Exception:
        pass
    if not content:
        raise HTTPException(status_code=400, detail="文件为空")
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="附件大小不能超过 20MB")
    content_type = (file.content_type or "").strip()
    if not content_type or content_type == "application/octet-stream":
        ext = os.path.splitext(file_name)[1].lower()
        content_type = {
            ".pdf": "application/pdf",
            ".doc": "application/msword",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
        }.get(ext, "application/octet-stream")
    from services.tos_service import upload_file
    try:
        url = await run_in_threadpool(
            upload_file, content, file_name, content_type=content_type, subdir="resumes"
        )
    except Exception as e:
        logger.exception("简历上传失败 user=%s file=%s", current_user.username, file_name)
        raise HTTPException(status_code=500, detail=f"简历上传失败: {e}")
    return {"success": True, "data": {"url": url, "resume_url": url}}


@router.get("/background-checks")
def list_background_checks(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可查看背景调查信息")
    rows = db.query(OaBackgroundCheck).filter(
        OaBackgroundCheck.tenant_id == current_user.tenant_id,
    ).order_by(OaBackgroundCheck.id.desc()).all()
    pos_ids = list({r.position_id for r in rows if r.position_id})
    cand_ids = list({r.candidate_id for r in rows if r.candidate_id})
    positions = {}
    if pos_ids:
        for p in db.query(OaRecruitPosition).filter(OaRecruitPosition.id.in_(pos_ids)).all():
            positions[p.id] = p.position_name
    candidates = {}
    if cand_ids:
        for c in db.query(OaRecruitCandidate).filter(OaRecruitCandidate.id.in_(cand_ids)).all():
            candidates[c.id] = c.name
    return {"success": True, "data": [{
        "id": r.id,
        "position_id": r.position_id,
        "position_name": positions.get(r.position_id, ""),
        "candidate_id": r.candidate_id,
        "candidate_name": candidates.get(r.candidate_id, ""),
        "job_performance": r.job_performance,
        "resignation_match": r.resignation_match,
        "resignation_remark": r.resignation_remark,
        "previous_salary": r.previous_salary,
        "passed": bool(r.passed),
        "creator": str(r.creator or ""),
        "created_at": str(r.created_at) if r.created_at else None,
    } for r in rows]}


class BackgroundCheckUpdatePayload(BaseModel):
    job_performance: Optional[str] = None
    resignation_match: Optional[str] = None
    resignation_remark: Optional[str] = None
    previous_salary: Optional[str] = None


@router.patch("/background-checks/{check_id}")
def update_background_check(check_id: int, payload: BackgroundCheckUpdatePayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可修改背景调查信息")
    row = db.query(OaBackgroundCheck).filter(
        OaBackgroundCheck.id == check_id,
        OaBackgroundCheck.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="背景调查记录不存在")
    for field in ("job_performance", "resignation_match", "resignation_remark", "previous_salary"):
        val = getattr(payload, field, None)
        if val is not None:
            setattr(row, field, val)
    db.commit()
    return {"success": True}


@router.post("/background-checks/{check_id}/pass")
def pass_background_check(check_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """背调通过：仅标记通过并进入候选池（final_result=待定），由 HR 在候选池中
    主动选择「入职」并确认后才生成入职记录，不再自动生成。"""
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可通过背景调查")
    row = db.query(OaBackgroundCheck).filter(
        OaBackgroundCheck.id == check_id,
        OaBackgroundCheck.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="背景调查记录不存在")
    row.passed = True
    db.execute(text(
        "INSERT INTO oa_candidate_results (tenant_id, position_id, candidate_id, final_result, operator) "
        "VALUES (:t, :p, :c, '待定', :op) ON DUPLICATE KEY UPDATE operator=VALUES(operator)"
    ), {"t": row.tenant_id, "p": row.position_id, "c": row.candidate_id,
        "op": current_user.nickname or current_user.username})
    log_oa_action(db, current_user, "通过背景调查", target_type="background_check", target_id=row.id,
                  summary=f"通过背景调查（岗位 {row.position_id} 候选人 {row.candidate_id}）")
    db.commit()
    return {"success": True, "data": {"onboarding_created": False}}


@router.delete("/background-checks/{check_id}")
def delete_background_check(check_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可删除背景调查记录")
    row = db.query(OaBackgroundCheck).filter(
        OaBackgroundCheck.id == check_id,
        OaBackgroundCheck.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="背景调查记录不存在")
    db.delete(row)
    db.commit()
    return {"success": True}


@router.get("/onboardings")
def list_onboardings(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可查看入职资料")
    rows = db.query(OaOnboarding).filter(
        OaOnboarding.tenant_id == current_user.tenant_id,
    ).order_by(OaOnboarding.id.desc()).all()
    return {"success": True, "data": [{
        "id": r.id, "position_id": r.position_id, "candidate_id": r.candidate_id,
        "name": r.name, "position_name": r.position_name, "salary": r.salary,
        "status": r.status, "note": r.note, "creator": str(r.creator or ""),
        "created_at": str(r.created_at) if r.created_at else None,
        "id_card_url": r.id_card_url, "medical_report_url": r.medical_report_url,
        "diploma_url": r.diploma_url, "resignation_cert_url": r.resignation_cert_url,
        "bank_card_no": r.bank_card_no, "bank_name": r.bank_name,
        "social_security": r.social_security, "housing_fund": r.housing_fund,
        "contract_url": r.contract_url, "contract_status": r.contract_status,
        "hire_date": str(r.hire_date) if r.hire_date else None,
        "address": r.address, "phone": r.phone,
        "commission": getattr(r, "commission", None),
        "id_number": getattr(r, "id_number", None),
        "ethnicity": getattr(r, "ethnicity", None),
        "emergency_contact": getattr(r, "emergency_contact", None),
    } for r in rows]}


class OnboardingUpdatePayload(BaseModel):
    status: Optional[str] = None
    note: Optional[str] = None
    salary: Optional[str] = None
    id_card_url: Optional[str] = None
    medical_report_url: Optional[str] = None
    diploma_url: Optional[str] = None
    resignation_cert_url: Optional[str] = None
    bank_card_no: Optional[str] = None
    bank_name: Optional[str] = None
    social_security: Optional[str] = None
    housing_fund: Optional[str] = None
    contract_url: Optional[str] = None
    contract_status: Optional[str] = None
    hire_date: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    commission: Optional[str] = None
    id_number: Optional[str] = None
    ethnicity: Optional[str] = None
    emergency_contact: Optional[str] = None


@router.patch("/onboardings/{onboarding_id}")
def update_onboarding(onboarding_id: int, payload: OnboardingUpdatePayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可修改入职资料")
    row = db.query(OaOnboarding).filter(
        OaOnboarding.id == onboarding_id,
        OaOnboarding.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="入职记录不存在")
    hire_date = getattr(payload, "hire_date", None)
    if hire_date:
        try:
            row.hire_date = datetime.strptime(str(hire_date)[:10], "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="入职时间格式应为 YYYY-MM-DD")
    for field in ("status", "note", "salary", "id_card_url", "medical_report_url", "diploma_url",
                  "resignation_cert_url", "bank_card_no", "bank_name", "social_security",
                  "housing_fund", "contract_url", "contract_status", "address", "phone",
                  "commission", "id_number", "ethnicity", "emergency_contact"):
        val = getattr(payload, field, None)
        if val is not None:
            setattr(row, field, val)
    db.commit()
    return {"success": True}


@router.delete("/onboardings/{onboarding_id}")
def delete_onboarding(onboarding_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _is_admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可删除入职记录")
    row = db.query(OaOnboarding).filter(
        OaOnboarding.id == onboarding_id,
        OaOnboarding.tenant_id == current_user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="入职记录不存在")
    db.delete(row)
    db.commit()
    return {"success": True}
