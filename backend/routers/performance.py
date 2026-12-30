from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel as PyBaseModel
from sqlalchemy.orm import Session
from sqlalchemy import text

from database.database import get_db, SessionLocal, engine
from dependencies import get_current_user, get_current_admin_user
from models.performance import PerfScore, PerfMonthReport, PerfReportType, PerfAttendance
from models.notify_bot import NotifyNode
from models.user import User

router = APIRouter(prefix="/performance", tags=["performance"])

CATS = ("考勤绩效", "业绩绩效")


class ScoreIn(PyBaseModel):
    user_id: int
    month: str
    category: str
    score: Optional[float] = None
    items: Optional[list] = None
    remark: Optional[str] = None


class ReportIn(PyBaseModel):
    month: str
    rtype: str = "月报"
    title: Optional[str] = None
    content: str = ""
    sections: Optional[list] = None
    status: str = "已提交"
    user_id: Optional[int] = None
    attachments: Optional[list] = None


def _u(user: User):
    return {"id": user.id, "username": user.username or "", "nickname": user.nickname or user.username or ""}


DEFAULT_TYPE_SECTIONS = {
    "月报": ["本月业绩情况", "本月工作大纲", "本月遇到的工作问题", "下个月工作规划", "下个月的目标", "其他"],
    "年报": ["本年度业绩情况", "本年度工作总结", "本年度遇到的问题与改进", "明年工作规划", "明年的目标", "其他"],
    "自由汇报": ["汇报内容", "其他"],
}


@router.get("/report-types")
def list_report_types(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    types = db.query(PerfReportType).filter(PerfReportType.deleted_at.is_(None)).order_by(PerfReportType.sort, PerfReportType.id).all()
    if not types:
        defaults = [("月报", 0), ("年报", 1), ("自由汇报", 2)]
        for name, i in defaults:
            db.add(PerfReportType(name=name, sort=i, enabled=1,
                                  sections=[{"name": n} for n in DEFAULT_TYPE_SECTIONS[name]],
                                  allow_attachment=1))
        db.commit()
        types = db.query(PerfReportType).filter(PerfReportType.deleted_at.is_(None)).order_by(PerfReportType.sort, PerfReportType.id).all()
    data = []
    for t in types:
        sections = t.sections or [{"name": n} for n in DEFAULT_TYPE_SECTIONS.get(t.name, ["汇报内容", "其他"])]
        data.append({"id": t.id, "name": t.name, "sort": t.sort, "enabled": t.enabled,
                     "sections": sections, "allow_attachment": bool(t.allow_attachment),
                     "rich_text": bool(getattr(t, "rich_text", 0)),
                     "due_day": t.due_day})
    return {"success": True, "data": data}


class ReportTypeIn(PyBaseModel):
    name: str
    sort: int = 0
    sections: Optional[list] = None
    allow_attachment: bool = True
    rich_text: bool = False
    due_day: Optional[int] = None


@router.post("/report-types")
def add_report_type(payload: ReportTypeIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    exists = db.query(PerfReportType).filter(PerfReportType.name == payload.name, PerfReportType.deleted_at.is_(None)).first()
    if exists:
        raise HTTPException(400, "该汇报种类已存在")
    rec = PerfReportType(name=payload.name.strip(), sort=payload.sort, enabled=1,
                         sections=payload.sections or [{"name": n} for n in ["汇报内容", "其他"]],
                         allow_attachment=1 if payload.allow_attachment else 0,
                         rich_text=1 if payload.rich_text else 0,
                         due_day=payload.due_day)
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {"success": True, "data": {"id": rec.id, "name": rec.name}}


class ReportTypeUpdateIn(PyBaseModel):
    name: Optional[str] = None
    sections: Optional[list] = None
    allow_attachment: Optional[bool] = None
    rich_text: Optional[bool] = None
    due_day: Optional[int] = None


@router.put("/report-types/{tid}")
def update_report_type(tid: int, payload: ReportTypeUpdateIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    rec = db.query(PerfReportType).filter(
        PerfReportType.id == tid,
        PerfReportType.tenant_id == current_user.tenant_id,
        PerfReportType.deleted_at.is_(None),
    ).first()
    if not rec:
        raise HTTPException(404, "种类不存在")
    if payload.name and payload.name.strip():
        rec.name = payload.name.strip()
    if payload.sections is not None:
        rec.sections = [{"name": s.get("name", "").strip()} for s in payload.sections if s.get("name", "").strip()]
    if payload.allow_attachment is not None:
        rec.allow_attachment = 1 if payload.allow_attachment else 0
    if payload.rich_text is not None:
        rec.rich_text = 1 if payload.rich_text else 0
    if payload.due_day is not None:
        rec.due_day = max(1, min(31, int(payload.due_day)))
    db.commit()
    return {"success": True}


@router.delete("/report-types/{tid}")
def delete_report_type(tid: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    rec = db.query(PerfReportType).filter(
        PerfReportType.id == tid,
        PerfReportType.tenant_id == current_user.tenant_id,
        PerfReportType.deleted_at.is_(None),
    ).first()
    if not rec:
        raise HTTPException(404, "种类不存在")
    rec.deleted_at = __import__("datetime").datetime.now()
    db.commit()
    return {"success": True}


@router.get("/members")
def list_members(db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    users = db.query(User).filter(User.deleted_at.is_(None), User.status == "active",
                                  User.tenant_id == current_user.tenant_id).all()
    return {"success": True, "data": [_u(x) for x in users]}


@router.get("/export")
def export_performance(month: str, category: str = "考勤绩效", db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    """导出当月某类绩效明细为 Excel（考勤绩效附带考勤日历记录表）"""
    import io
    import urllib.parse
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from fastapi.responses import StreamingResponse

    if category not in CATS:
        raise HTTPException(400, "分类必须是 考勤绩效/业绩绩效")
    scores = db.query(PerfScore).filter(
        PerfScore.month == month, PerfScore.category == category, PerfScore.deleted_at.is_(None),
        PerfScore.tenant_id == current_user.tenant_id).all()
    users = {u.id: u for u in db.query(User).filter(
        User.deleted_at.is_(None), User.tenant_id == current_user.tenant_id).all()}
    dept_map = {}
    try:
        for r in db.execute(text(
            "SELECT ud.user_id, GROUP_CONCAT(d.name SEPARATOR ', ') FROM user_departments ud "
            "LEFT JOIN departments d ON ud.department_id = d.id AND d.deleted_at IS NULL "
            "WHERE ud.tenant_id = :t AND ud.deleted_at IS NULL GROUP BY ud.user_id"
        ), {"t": current_user.tenant_id}).all():
            dept_map[r[0]] = r[1] or ""
    except Exception:
        pass

    wb = Workbook()
    ws = wb.active
    ws.title = f"{category}明细"
    header_fill = PatternFill("solid", fgColor="3370FF")
    header_font = Font(bold=True, color="FFFFFF")
    headers = ["姓名", "部门", "总分", "评分细项", "备注"]
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")
    for x in sorted(scores, key=lambda s: s.user_id):
        u = users.get(x.user_id)
        name = (u.nickname if u and u.nickname else x.username) or ""
        dept = dept_map.get(x.user_id, "")
        ws.append([name, dept, x.score, "；".join(f"{i.name}:{i.value}" for i in (x.items or [])), x.remark or ""])
    for col, w in zip("ABCDE", [14, 18, 10, 46, 30]):
        ws.column_dimensions[col].width = w

    if category == "考勤绩效":
        atts = db.query(PerfAttendance).filter(
            PerfAttendance.date.like(f"{month}-%"), PerfAttendance.deleted_at.is_(None),
            PerfAttendance.tenant_id == current_user.tenant_id).order_by(PerfAttendance.date).all()
        ws2 = wb.create_sheet("考勤记录")
        h2 = ["日期", "星期", "姓名", "部门", "状态", "备注"]
        ws2.append(h2)
        for c in range(1, len(h2) + 1):
            cell = ws2.cell(row=1, column=c)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")
        _week = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        for a in atts:
            u = users.get(a.user_id)
            name = (u.nickname if u and u.nickname else a.username) or ""
            try:
                import datetime as _dt
                wk = _week[_dt.date.fromisoformat(a.date).weekday()]
            except Exception:
                wk = ""
            ws2.append([a.date, wk, name, dept_map.get(a.user_id, ""), a.status, a.remark or ""])
        for col, w in zip("ABCDEF", [14, 8, 14, 18, 10, 30]):
            ws2.column_dimensions[col].width = w

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = urllib.parse.quote(f"{month}_{category}_明细.xlsx")
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


@router.get("/my")
def my_performance(month: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    scores = db.query(PerfScore).filter(
        PerfScore.user_id == current_user.id, PerfScore.month == month,
        PerfScore.deleted_at.is_(None)).order_by(PerfScore.category, PerfScore.id).all()
    report = db.query(PerfMonthReport).filter(
        PerfMonthReport.user_id == current_user.id, PerfMonthReport.month == month,
        PerfMonthReport.deleted_at.is_(None)).order_by(PerfMonthReport.id.desc()).all()
    return {"success": True, "data": {
        "考勤绩效": [_s(x) for x in scores if x.category == "考勤绩效"],
        "业绩绩效": [_s(x) for x in scores if x.category == "业绩绩效"],
        "reports": [_r(x) for x in report],
    }}


def _s(x: PerfScore):
    return {"id": x.id, "user_id": x.user_id, "username": x.username, "month": x.month,
            "category": x.category, "score": x.score, "items": x.items or [], "remark": x.remark}


class AttendanceIn(PyBaseModel):
    user_id: int
    date: str            # YYYY-MM-DD
    status: str = "正常"  # 正常/异常；传"清除"则删除记录
    remark: Optional[str] = None


@router.get("/attendance")
def get_attendance(month: str, user_id: Optional[int] = None, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """考勤记录 + 当月命中的放假日期节点（日历展示用）；查看前自动检测请假覆盖修正异常考勤"""
    from routers.leave_extra import sync_leave_attendance
    admin = _is_admin(db, current_user)
    target_username = None
    if user_id:
        u = db.query(User).filter(
            User.id == user_id,
            User.tenant_id == current_user.tenant_id,
        ).first()
        if not u:
            raise HTTPException(404, "用户不存在")
        if not admin and user_id != current_user.id:
            raise HTTPException(403, "仅可查看本人考勤记录")
        target_username = u.username
    else:
        if not admin:
            user_id = current_user.id
    try:
        sync_leave_attendance(db, username=target_username, month=month, tenant_id=current_user.tenant_id)
    except Exception:
        pass  # 自检失败不阻塞考勤查询
    q = db.query(PerfAttendance).filter(
        PerfAttendance.date.like(f"{month}-%"), PerfAttendance.deleted_at.is_(None),
        PerfAttendance.tenant_id == current_user.tenant_id)
    if user_id:
        q = q.filter(PerfAttendance.user_id == user_id)
    recs = q.all()
    month_start, month_end = f"{month}-01", f"{month}-31"
    nodes = db.query(NotifyNode).filter(
        NotifyNode.tenant_id == current_user.tenant_id,
        NotifyNode.start_date <= month_end, NotifyNode.end_date >= month_start).all()
    holidays = [{"name": n.name, "start_date": n.start_date, "end_date": n.end_date} for n in nodes]
    return {"success": True, "data": {
        "records": [{
            "date": r.date,
            "user_id": r.user_id,
            "status": r.status,
            "remark": r.remark,
            "check_in": getattr(r, "check_in", None),
            "check_out": getattr(r, "check_out", None),
            "late_count": getattr(r, "late_count", 0) or 0,
            "missing_punch": getattr(r, "missing_punch", 0) or 0,
        } for r in recs],
        "holidays": holidays,
    }}


@router.post("/attendance")
def save_attendance(payload: AttendanceIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    from routers.leave_extra import sync_comp_on_attendance

    u = db.query(User).filter(User.id == payload.user_id,
                              User.tenant_id == current_user.tenant_id).first()
    username = u.username if u else ""
    if payload.status == "清除":
        db.query(PerfAttendance).filter(
            PerfAttendance.user_id == payload.user_id, PerfAttendance.date == payload.date,
            PerfAttendance.tenant_id == current_user.tenant_id,
            PerfAttendance.deleted_at.is_(None)).delete()
        # 清除考勤同时撤销该日调休
        sync_comp_on_attendance(db, payload.user_id, username, payload.date, "清除")
        db.commit()
        return {"success": True, "message": "已清除该日考勤记录"}
    if payload.status not in ("正常", "异常"):
        raise HTTPException(400, "状态必须是 正常/异常/清除")
    rec = db.query(PerfAttendance).filter(
        PerfAttendance.user_id == payload.user_id, PerfAttendance.date == payload.date,
        PerfAttendance.tenant_id == current_user.tenant_id,
        PerfAttendance.deleted_at.is_(None)).first()
    if rec:
        rec.status = payload.status
        rec.remark = payload.remark
    else:
        rec = PerfAttendance(user_id=payload.user_id, date=payload.date, status=payload.status,
                             remark=payload.remark, username=username,
                             tenant_id=current_user.tenant_id)
        db.add(rec)
    db.commit()
    # 调休联动：休息日/放假节点上班（正常）+1 天调休，否则撤销该日考勤产生的调休
    sync_comp_on_attendance(db, payload.user_id, username, payload.date, payload.status)
    db.commit()
    return {"success": True, "message": f"已记录 {payload.date} 考勤：{payload.status}"}


@router.get("/all")
def all_performance(month: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    scores = db.query(PerfScore).filter(PerfScore.month == month, PerfScore.deleted_at.is_(None),
                                        PerfScore.tenant_id == current_user.tenant_id).all()
    reports = db.query(PerfMonthReport).filter(PerfMonthReport.month == month, PerfMonthReport.deleted_at.is_(None),
                                               PerfMonthReport.tenant_id == current_user.tenant_id).all()
    users = db.query(User).filter(User.deleted_at.is_(None), User.status == "active",
                                  User.tenant_id == current_user.tenant_id).all()
    # 部门名映射（按部门分组展示用）
    dept_map = {}
    try:
        for r in db.execute(text(
            "SELECT ud.user_id, GROUP_CONCAT(d.name SEPARATOR ', ') FROM user_departments ud "
            "LEFT JOIN departments d ON ud.department_id = d.id AND d.deleted_at IS NULL "
            "WHERE ud.tenant_id = :t AND ud.deleted_at IS NULL GROUP BY ud.user_id"
        ), {"t": current_user.tenant_id}).all():
            dept_map[r[0]] = r[1] or ""
    except Exception:
        pass
    grouped = {}
    for u in users:
        grouped[u.id] = {"user_id": u.id, "username": u.username or "",
                         "nickname": u.nickname or u.username or "",
                         "department": dept_map.get(u.id, ""),
                         "考勤绩效": [], "业绩绩效": [], "reports": []}
    for x in scores:
        g = grouped.setdefault(x.user_id, {"user_id": x.user_id, "username": x.username,
                                           "nickname": x.username, "department": dept_map.get(x.user_id, ""),
                                           "考勤绩效": [], "业绩绩效": [], "reports": []})
        g.setdefault(x.category, []).append(_s(x))
    for r in reports:
        g = grouped.setdefault(r.user_id, {"user_id": r.user_id, "username": r.username,
                                           "nickname": r.username, "department": dept_map.get(r.user_id, ""),
                                           "考勤绩效": [], "业绩绩效": [], "reports": []})
        g["reports"].append(_r(r))
    return {"success": True, "data": list(grouped.values())}


@router.post("/score")
def upsert_score(payload: ScoreIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    if payload.category not in CATS:
        raise HTTPException(400, "分类必须是 考勤绩效/业绩绩效")
    user = db.query(User).filter(User.id == payload.user_id,
                                 User.tenant_id == current_user.tenant_id).first()
    if not user:
        raise HTTPException(404, "用户不存在")
    rec = PerfScore(tenant_id=current_user.tenant_id, user_id=payload.user_id,
                    username=user.username or "", month=payload.month,
                    category=payload.category, score=payload.score, items=payload.items or [],
                    remark=payload.remark)
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {"success": True, "data": _s(rec)}


@router.delete("/score/{sid}")
def delete_score(sid: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    rec = db.query(PerfScore).filter(PerfScore.id == sid, PerfScore.deleted_at.is_(None),
                                     PerfScore.tenant_id == current_user.tenant_id).first()
    if not rec:
        raise HTTPException(404, "记录不存在")
    rec.deleted_at = __import__("datetime").datetime.now()
    db.commit()
    return {"success": True}


@router.post("/report")
def upsert_report(payload: ReportIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    uid = payload.user_id or current_user.id
    if uid != current_user.id and not _is_admin(db, current_user):
        raise HTTPException(403, "仅可提交本人月报")
    user = db.query(User).filter(
        User.id == uid,
        User.tenant_id == current_user.tenant_id,
    ).first()
    if not user:
        raise HTTPException(404, "用户不存在")
    rec = db.query(PerfMonthReport).filter(
        PerfMonthReport.user_id == uid, PerfMonthReport.month == payload.month,
        PerfMonthReport.rtype == payload.rtype, PerfMonthReport.status == "已提交",
        PerfMonthReport.deleted_at.is_(None)).first()
    if rec and payload.status == "已提交":
        rec.content = payload.content
        rec.title = payload.title or rec.title
        rec.sections = payload.sections or rec.sections
        rec.attachments = payload.attachments if payload.attachments is not None else rec.attachments
    else:
        rec = PerfMonthReport(tenant_id=current_user.tenant_id, user_id=uid,
                              username=(user.username if user else current_user.username) or "",
                              month=payload.month, rtype=payload.rtype, title=payload.title,
                              content=payload.content, sections=payload.sections or [], status=payload.status,
                              attachments=payload.attachments or [])
        db.add(rec)
    db.commit()
    return {"success": True}


@router.delete("/report/{rid}")
def delete_report(rid: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rec = db.query(PerfMonthReport).filter(
        PerfMonthReport.id == rid,
        PerfMonthReport.tenant_id == current_user.tenant_id,
        PerfMonthReport.deleted_at.is_(None),
    ).first()
    if not rec:
        raise HTTPException(404, "汇报不存在")
    if rec.user_id != current_user.id and not _is_admin(db, current_user):
        raise HTTPException(403, "仅可删除本人汇报")
    rec.deleted_at = __import__("datetime").datetime.now()
    db.commit()
    return {"success": True}


def _is_admin(db: Session, user: User) -> bool:
    if (getattr(user, "role", None) or "").lower() in ("admin", "administrator", "hr"):
        return True
    if not user.role_id:
        return False
    from sqlalchemy import text
    role = db.execute(text("SELECT code FROM roles WHERE id = :rid AND deleted_at IS NULL"),
                      {"rid": user.role_id}).fetchone()
    return bool(role and role[0] in ("admin", "administrator", "hr"))


@router.get("/reports")
def list_reports(month: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if _is_admin(db, current_user):
        recs = db.query(PerfMonthReport).filter(PerfMonthReport.month == month, PerfMonthReport.deleted_at.is_(None),
                                                PerfMonthReport.tenant_id == current_user.tenant_id).all()
    else:
        recs = db.query(PerfMonthReport).filter(PerfMonthReport.user_id == current_user.id,
                                                PerfMonthReport.tenant_id == current_user.tenant_id,
                                                PerfMonthReport.month == month, PerfMonthReport.deleted_at.is_(None)).all()
    return {"success": True, "data": [_r(x) for x in recs]}


def _r(x: PerfMonthReport):
    return {"id": x.id, "user_id": x.user_id, "username": x.username, "month": x.month,
            "rtype": x.rtype or "月报", "title": x.title, "content": x.content,
            "sections": x.sections or [], "status": x.status or "已提交",
            "attachments": x.attachments or [],
            "comments": x.comments or [],
            "created_at": x.created_at.strftime("%Y-%m-%d %H:%M") if x.created_at else ""}


class CommentIn(PyBaseModel):
    text: str


@router.post("/report/{rid}/comment")
def add_report_comment(rid: int, payload: CommentIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    """管理员对汇报发表评论"""
    rec = db.query(PerfMonthReport).filter(
        PerfMonthReport.id == rid,
        PerfMonthReport.tenant_id == current_user.tenant_id,
        PerfMonthReport.deleted_at.is_(None),
    ).first()
    if not rec:
        raise HTTPException(404, "汇报不存在")
    if not payload.text.strip():
        raise HTTPException(400, "评论内容不能为空")
    import datetime as _dt
    comments = list(rec.comments or [])
    comments.append({
        "username": current_user.username or "",
        "nickname": current_user.nickname or current_user.username or "",
        "text": payload.text.strip(),
        "created_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    rec.comments = comments
    db.commit()
    return {"success": True, "data": comments}


# ==================== 绩效增强：评分规则 / 申诉 / 归档 / 部门报表 ====================

_PERF_DDL = (
    """
    CREATE TABLE IF NOT EXISTS oa_perf_score_rules (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      category VARCHAR(30) NOT NULL DEFAULT '考勤绩效',
      name VARCHAR(100) NOT NULL,
      weight DECIMAL(8,2) NOT NULL DEFAULT 1 COMMENT '权重',
      max_score DECIMAL(8,2) NOT NULL DEFAULT 100 COMMENT '单项满分',
      enabled TINYINT DEFAULT 1,
      updated_by VARCHAR(100) NULL,
      updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      UNIQUE KEY uk_perf_rule (tenant_id, category, name)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='绩效评分规则'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_perf_appeals (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      month VARCHAR(7) NOT NULL,
      user_id INT NOT NULL,
      username VARCHAR(100) NULL,
      nickname VARCHAR(100) NULL,
      category VARCHAR(30) NULL,
      score_id INT NULL,
      reason VARCHAR(1000) NOT NULL,
      status VARCHAR(20) NOT NULL DEFAULT '待处理' COMMENT '待处理/已受理/已驳回',
      reply VARCHAR(1000) NULL,
      handled_by VARCHAR(100) NULL,
      handled_at DATETIME NULL,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      KEY idx_appeal_user (tenant_id, user_id),
      KEY idx_appeal_month (tenant_id, month)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='绩效申诉记录'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_perf_archives (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      month VARCHAR(7) NOT NULL,
      category VARCHAR(30) NOT NULL,
      snapshot_json MEDIUMTEXT NULL COMMENT '归档快照',
      total_count INT DEFAULT 0,
      avg_score DECIMAL(8,2) DEFAULT 0,
      archived_by VARCHAR(100) NULL,
      archived_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uk_perf_archive (tenant_id, month, category)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='绩效月度归档'
    """,
)

try:
    with engine.connect() as _conn:
        for _ddl in _PERF_DDL:
            _conn.execute(text(_ddl))
        _conn.commit()
except Exception as _e:
    print("初始化绩效增强表失败: ", _e)


class ScoreRuleIn(PyBaseModel):
    category: str = "考勤绩效"
    name: str
    weight: float = 1
    max_score: float = 100
    enabled: bool = True


@router.get("/score-rules")
def list_score_rules(category: str = "", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    q = "SELECT * FROM oa_perf_score_rules WHERE tenant_id=:t"
    params = {"t": current_user.tenant_id}
    if category:
        q += " AND category=:c"
        params["c"] = category
    rows = db.execute(text(q + " ORDER BY category, id"), params).mappings().all()
    return {"success": True, "data": [{
        "id": r["id"], "category": r["category"], "name": r["name"],
        "weight": float(r["weight"] or 0), "max_score": float(r["max_score"] or 0),
        "enabled": bool(r["enabled"]), "updated_by": r["updated_by"] or "",
        "updated_at": str(r["updated_at"])[:19] if r.get("updated_at") else "",
    } for r in rows]}


@router.put("/score-rules")
def save_score_rules(payload: list[ScoreRuleIn], db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    """整体保存某类（可多类）评分规则（覆盖式 upsert，未出现的规则停用）"""
    from services.oa_audit import log_oa_action
    cats = set()
    saved = 0
    for item in payload:
        cat = (item.category or "考勤绩效").strip()
        name = (item.name or "").strip()
        if not name:
            continue
        cats.add(cat)
        db.execute(text(
            "INSERT INTO oa_perf_score_rules (tenant_id, category, name, weight, max_score, enabled, updated_by) "
            "VALUES (:t, :c, :n, :w, :m, :e, :op) "
            "ON DUPLICATE KEY UPDATE weight=VALUES(weight), max_score=VALUES(max_score), "
            "enabled=VALUES(enabled), updated_by=VALUES(updated_by)"
        ), {"t": current_user.tenant_id, "c": cat[:30], "n": name[:100],
            "w": float(item.weight or 0), "m": float(item.max_score or 0),
            "e": 1 if item.enabled else 0,
            "op": current_user.nickname or current_user.username})
        saved += 1
    # 本次未提交的同类规则置为停用
    for cat in cats:
        names = [(i.name or "").strip()[:100] for i in payload if (i.category or "考勤绩效").strip() == cat and (i.name or "").strip()]
        if names:
            placeholders = ",".join(f":n{k}" for k in range(len(names)))
            params = {"t": current_user.tenant_id, "c": cat}
            params.update({f"n{k}": nm for k, nm in enumerate(names)})
            db.execute(text(
                f"UPDATE oa_perf_score_rules SET enabled=0 WHERE tenant_id=:t AND category=:c AND name NOT IN ({placeholders})"
            ), params)
    log_oa_action(db, current_user, "保存绩效评分规则", target_type="perf_rule",
                  summary=f"保存绩效评分规则 {saved} 条")
    db.commit()
    return {"success": True, "data": {"saved": saved}}


class AppealCreate(PyBaseModel):
    month: str
    reason: str
    category: Optional[str] = None
    score_id: Optional[int] = None


class AppealHandle(PyBaseModel):
    status: str  # 已受理/已驳回
    reply: str = ""


@router.post("/appeals")
def create_appeal(payload: AppealCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not (payload.month or "").strip() or len((payload.month or "").strip()) < 7:
        raise HTTPException(400, "请选择申诉月份")
    if len((payload.reason or "").strip()) < 5:
        raise HTTPException(400, "申诉理由不少于 5 个字")
    if payload.score_id:
        sc = db.query(PerfScore).filter(
            PerfScore.id == payload.score_id,
            PerfScore.tenant_id == current_user.tenant_id,
        ).first()
        if not sc or sc.user_id != current_user.id:
            raise HTTPException(404, "绩效记录不存在")
    dup = db.execute(text(
        "SELECT id FROM oa_perf_appeals WHERE tenant_id=:t AND user_id=:u AND month=:m AND status='待处理'"
    ), {"t": current_user.tenant_id, "u": current_user.id, "m": payload.month.strip()[:7]}).first()
    if dup:
        raise HTTPException(400, "该月份已有待处理的申诉")
    db.execute(text(
        "INSERT INTO oa_perf_appeals (tenant_id, month, user_id, username, nickname, category, score_id, reason) "
        "VALUES (:t, :m, :u, :un, :nn, :c, :sid, :r)"
    ), {"t": current_user.tenant_id, "m": payload.month.strip()[:7], "u": current_user.id,
        "un": current_user.username, "nn": current_user.nickname or current_user.username,
        "c": (payload.category or "")[:30] or None, "sid": payload.score_id,
        "r": payload.reason.strip()[:1000]})
    db.commit()
    return {"success": True}


@router.get("/appeals")
def list_appeals(scope: str = "mine", month: str = "", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    admin = _is_admin(db, current_user)
    q = "SELECT * FROM oa_perf_appeals WHERE tenant_id=:t"
    params = {"t": current_user.tenant_id}
    if scope == "all" and admin:
        if month:
            q += " AND month=:m"
            params["m"] = month
    else:
        q += " AND user_id=:u"
        params["u"] = current_user.id
    rows = db.execute(text(q + " ORDER BY id DESC LIMIT 200"), params).mappings().all()
    return {"success": True, "data": [{
        "id": r["id"], "month": r["month"], "user_id": r["user_id"],
        "username": r["username"] or "", "nickname": r["nickname"] or "",
        "category": r["category"] or "", "score_id": r["score_id"],
        "reason": r["reason"] or "", "status": r["status"] or "待处理",
        "reply": r["reply"] or "", "handled_by": r["handled_by"] or "",
        "handled_at": str(r["handled_at"])[:19] if r.get("handled_at") else "",
        "created_at": str(r["created_at"])[:19] if r.get("created_at") else "",
    } for r in rows]}


@router.post("/appeals/{appeal_id}/handle")
def handle_appeal(appeal_id: int, payload: AppealHandle, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    from services.oa_audit import log_oa_action
    if payload.status not in ("已受理", "已驳回"):
        raise HTTPException(400, "处理状态不合法")
    row = db.execute(text(
        "SELECT * FROM oa_perf_appeals WHERE id=:i AND tenant_id=:t"
    ), {"i": appeal_id, "t": current_user.tenant_id}).mappings().first()
    if not row:
        raise HTTPException(404, "申诉不存在")
    if row["status"] != "待处理":
        raise HTTPException(400, "该申诉已处理")
    op = current_user.nickname or current_user.username
    db.execute(text(
        "UPDATE oa_perf_appeals SET status=:s, reply=:rp, handled_by=:op, handled_at=NOW() WHERE id=:i AND tenant_id=:t"
    ), {"s": payload.status, "rp": (payload.reply or "").strip()[:1000] or None, "op": op,
        "i": appeal_id, "t": current_user.tenant_id})
    log_oa_action(db, current_user, "处理绩效申诉", target_type="perf_appeal", target_id=appeal_id,
                  target_name=f"{row['nickname'] or row['username']} {row['month']}",
                  before_data={"status": row["status"]},
                  after_data={"status": payload.status, "reply": payload.reply},
                  summary=f"处理 {row['nickname'] or row['username']} 的 {row['month']} 绩效申诉：{payload.status}")
    db.commit()
    return {"success": True}


class ArchiveIn(PyBaseModel):
    month: str
    category: str = "考勤绩效"


@router.post("/archives")
def create_archive(payload: ArchiveIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    """月度绩效归档：固化当月评分快照，便于追溯"""
    import json as _json
    from services.oa_audit import log_oa_action
    month = payload.month.strip()[:7]
    category = payload.category.strip()
    if category not in CATS:
        raise HTTPException(400, "分类必须是 考勤绩效/业绩绩效")
    scores = db.query(PerfScore).filter(
        PerfScore.month == month, PerfScore.category == category,
        PerfScore.deleted_at.is_(None), PerfScore.tenant_id == current_user.tenant_id).all()
    users = {u.id: u for u in db.query(User).filter(
        User.deleted_at.is_(None), User.tenant_id == current_user.tenant_id).all()}
    snapshot = []
    total = 0.0
    for s in scores:
        u = users.get(s.user_id)
        snapshot.append({
            "user_id": s.user_id,
            "username": s.username,
            "nickname": (u.nickname if u and u.nickname else s.username) or "",
            "score": float(s.score) if s.score is not None else None,
            "items": s.items or [],
            "remark": s.remark or "",
        })
        if s.score is not None:
            total += float(s.score)
    avg = round(total / len(snapshot), 2) if snapshot else 0
    db.execute(text(
        "INSERT INTO oa_perf_archives (tenant_id, month, category, snapshot_json, total_count, avg_score, archived_by) "
        "VALUES (:t, :m, :c, :sj, :tc, :avg, :op) "
        "ON DUPLICATE KEY UPDATE snapshot_json=VALUES(snapshot_json), total_count=VALUES(total_count), "
        "avg_score=VALUES(avg_score), archived_by=VALUES(archived_by), archived_at=NOW()"
    ), {"t": current_user.tenant_id, "m": month, "c": category,
        "sj": _json.dumps(snapshot, ensure_ascii=False, default=str),
        "tc": len(snapshot), "avg": avg, "op": current_user.nickname or current_user.username})
    log_oa_action(db, current_user, "归档绩效", target_type="perf_archive",
                  target_name=f"{month} {category}",
                  summary=f"归档 {month} {category} 绩效（{len(snapshot)} 人，均分 {avg}）")
    db.commit()
    return {"success": True, "data": {"month": month, "category": category, "total_count": len(snapshot), "avg_score": avg}}


@router.get("/archives")
def list_archives(month: str = "", db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    q = "SELECT id, month, category, total_count, avg_score, archived_by, archived_at FROM oa_perf_archives WHERE tenant_id=:t"
    params = {"t": current_user.tenant_id}
    if month:
        q += " AND month=:m"
        params["m"] = month
    rows = db.execute(text(q + " ORDER BY month DESC, category"), params).mappings().all()
    return {"success": True, "data": [{
        "id": r["id"], "month": r["month"], "category": r["category"],
        "total_count": r["total_count"] or 0, "avg_score": float(r["avg_score"] or 0),
        "archived_by": r["archived_by"] or "",
        "archived_at": str(r["archived_at"])[:19] if r.get("archived_at") else "",
    } for r in rows]}


@router.get("/archives/{archive_id}")
def get_archive(archive_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    import json as _json
    r = db.execute(text(
        "SELECT * FROM oa_perf_archives WHERE id=:i AND tenant_id=:t"
    ), {"i": archive_id, "t": current_user.tenant_id}).mappings().first()
    if not r:
        raise HTTPException(404, "归档不存在")
    try:
        snapshot = _json.loads(r["snapshot_json"] or "[]")
    except Exception:
        snapshot = []
    return {"success": True, "data": {
        "id": r["id"], "month": r["month"], "category": r["category"],
        "total_count": r["total_count"] or 0, "avg_score": float(r["avg_score"] or 0),
        "archived_by": r["archived_by"] or "",
        "archived_at": str(r["archived_at"])[:19] if r.get("archived_at") else "",
        "snapshot": snapshot,
    }}


@router.get("/department-report")
def department_report(month: str = "", db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    """绩效部门报表：按部门统计人数、均分、分类明细"""
    sql = (
        "SELECT COALESCE(d.name, '未分配部门') AS dept, s.category, COUNT(*) AS cnt, AVG(s.score) AS avg_score "
        "FROM perf_scores s "
        "LEFT JOIN user_departments ud ON ud.user_id = s.user_id AND ud.tenant_id = s.tenant_id AND ud.deleted_at IS NULL "
        "LEFT JOIN departments d ON d.id = ud.department_id AND d.deleted_at IS NULL "
        "WHERE s.tenant_id = :t AND s.deleted_at IS NULL"
    )
    params = {"t": current_user.tenant_id}
    if month:
        sql += " AND s.month = :m"
        params["m"] = month
    sql += " GROUP BY dept, s.category ORDER BY dept, s.category"
    try:
        rows = db.execute(text(sql), params).mappings().all()
    except Exception as e:
        raise HTTPException(500, f"部门报表查询失败：{e}")
    dept_map: dict = {}
    for r in rows:
        dept = r["dept"] or "未分配部门"
        item = dept_map.setdefault(dept, {"department": dept, "categories": {}, "total": 0, "avg_score": 0.0})
        cnt = int(r["cnt"] or 0)
        avg = round(float(r["avg_score"] or 0), 2)
        item["categories"][r["category"]] = {"count": cnt, "avg_score": avg}
        item["total"] += cnt
        item["avg_score"] = round((item["avg_score"] * (item["total"] - cnt) + avg * cnt) / max(item["total"], 1), 2)
    return {"success": True, "data": list(dept_map.values())}
