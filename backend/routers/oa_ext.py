"""OA 招聘岗位扩展路由：为岗位增加「所属部门」字段。

routers/oa 与 models/oa 以 pyc 形式运行（ORM 映射字段固定），
本模块通过原生 SQL 读写 oa_recruit_positions.department 列，
并包装序列化函数使岗位列表/详情返回 department。
"""
from datetime import datetime, timedelta

import gzip
import json
import re
import uuid
import urllib.request
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel as _BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session, object_session

from database.database import get_db, engine
from dependencies import get_current_user
from models.oa import OaRecruitCandidate, OaRecruitPosition
from routers import oa as _oa
from services.oa_audit import log_oa_action
from services.approval_service import create_instance, review_via_approval, notify_instance_approvers, cancel_open_instance

router = APIRouter(prefix="/oa", tags=["oa-ext"])

def _admin_like(user) -> bool:
    """管理员级角色：admin/administrator/hr 同权（HR 与管理员一致）"""
    return (getattr(user, "role", None) or "").lower() in ("admin", "administrator", "hr")

_off_engine = engine

# ==================== 离职通知 ====================

_OFFBOARD_DDL = """
CREATE TABLE IF NOT EXISTS oa_offboard_notices (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  kind VARCHAR(20) NOT NULL COMMENT 'apply=准备离职 departed=已离职',
  username VARCHAR(100) NULL,
  name VARCHAR(100) NULL,
  level VARCHAR(20) NULL COMMENT '申请人层级：主管层/基层',
  message VARCHAR(500) NOT NULL,
  target_role VARCHAR(50) NULL COMMENT '通知角色：admin/supervisor',
  target_dept VARCHAR(50) NULL COMMENT '通知部门：财务部/人事部',
  retained_by VARCHAR(100) NULL COMMENT '挽留人',
  is_read TINYINT DEFAULT 0,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_off_tenant (tenant_id, is_read)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='离职通知'
"""

try:
    with _off_engine.connect() as _conn:
        _conn.execute(text(_OFFBOARD_DDL))
        _conn.execute(text("ALTER TABLE oa_offboard_notices ADD COLUMN attachment_url VARCHAR(500) NULL COMMENT '离职申请附件URL'"))
        _conn.execute(text("ALTER TABLE oa_offboard_notices ADD COLUMN attachment_name VARCHAR(200) NULL COMMENT '离职申请附件名'"))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建 oa_offboard_notices 表失败: ", _e)


def _role_name(db: Session, user) -> str:
    rid = getattr(user, "role_id", None)
    if not rid:
        return ""
    row = db.execute(text("SELECT name FROM roles WHERE id = :rid AND deleted_at IS NULL"),
                     {"rid": rid}).fetchone()
    return row[0] if row else ""


def _is_supervisor(user, role_name: str = "") -> bool:
    role = (getattr(user, "role", None) or "") or (role_name or "")
    return "supervisor" in str(role).lower() or "主管" in str(role) or "主管" in (getattr(user, "nickname", "") or "")


class _OffboardApply(_BaseModel):
    reason: str = ""
    assignee: str = ""
    note: str = ""
    attachment_url: str = ""
    attachment_name: str = ""


@router.post("/offboard/apply")
def offboard_apply(body: _OffboardApply, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    name = getattr(current_user, "nickname", None) or getattr(current_user, "username", "")
    role_name = _role_name(db, current_user)
    supervisor = _is_supervisor(current_user, role_name)
    level = "主管层" if supervisor else "基层"
    target_role = "admin" if supervisor else "supervisor"
    reason = (getattr(body, "reason", "") or "").strip()
    msg = f"{name}（{level}）准备离职，原因：{reason or '未填写'}"
    attachment_name = (getattr(body, "attachment_name", "") or "").strip()
    if attachment_name:
        msg += f"（附件：{attachment_name}）"
    db.execute(text(
        "INSERT INTO oa_offboard_notices (tenant_id, kind, username, name, level, message, target_role, attachment_url, attachment_name) "
        "VALUES (:t, 'apply', :u, :n, :lv, :m, :tr, :au, :an)"
    ), {"t": current_user.tenant_id, "u": current_user.username, "n": name, "lv": level,
        "m": msg[:500], "tr": target_role,
        "au": (getattr(body, "attachment_url", "") or "")[:500], "an": attachment_name[:200]})
    db.commit()
    return {"success": True, "data": {"notified": "管理员层" if supervisor else "主管层"}}


_OFFBOARD_READS_DDL = """
CREATE TABLE IF NOT EXISTS oa_notice_reads (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  notice_id INT NOT NULL,
  user_id INT NOT NULL,
  username VARCHAR(100) NULL,
  read_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_notice_user (notice_id, user_id),
  KEY idx_nr_user (tenant_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='离职通知按用户已读记录'
"""

try:
    with _off_engine.connect() as _conn:
        _conn.execute(text(_OFFBOARD_READS_DDL))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建 oa_notice_reads 表失败: ", _e)


def _user_dept_names(db: Session, user) -> str:
    dept_rows = db.execute(text(
        "SELECT d.name FROM departments d JOIN user_departments ud ON ud.department_id = d.id AND ud.deleted_at IS NULL "
        "WHERE ud.user_id = :uid AND d.deleted_at IS NULL"
    ), {"uid": getattr(user, "id", None)}).fetchall()
    return " ".join([str(r[0] or "") for r in dept_rows])


def _can_view_offboard_notice(db: Session, user, row) -> bool:
    role_name = _role_name(db, user)
    admin = _admin_like(user)
    supervisor = _is_supervisor(user, role_name)
    if row["kind"] == "apply":
        return admin or (supervisor and row["target_role"] == "supervisor")
    if row["kind"] == "departed":
        if admin:
            return True
        dept_names = _user_dept_names(db, user)
        return ("财务" in dept_names and row["target_dept"] == "财务部") or \
               ("人事" in dept_names and row["target_dept"] == "人事部")
    return admin


def _mark_notice_read(db: Session, user, notice_id: int) -> None:
    db.execute(text(
        "INSERT IGNORE INTO oa_notice_reads (tenant_id, notice_id, user_id, username) "
        "VALUES (:t, :n, :u, :un)"
    ), {"t": user.tenant_id, "n": notice_id, "u": getattr(user, "id", None),
        "un": getattr(user, "username", None)})


@router.get("/offboard/notices")
def offboard_notices(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    role_name = _role_name(db, current_user)
    admin = _admin_like(current_user)
    supervisor = _is_supervisor(current_user, role_name)
    dept_names = _user_dept_names(db, current_user)
    is_finance = "财务" in dept_names
    is_hr = "人事" in dept_names
    rows = db.execute(text(
        "SELECT n.id, n.kind, n.username, n.name, n.level, n.message, n.target_role, n.target_dept, "
        "n.retained_by, n.is_read, n.attachment_url, n.attachment_name, n.created_at "
        "FROM oa_offboard_notices n "
        "WHERE n.tenant_id = :t AND n.is_read = 0 "
        "AND NOT EXISTS (SELECT 1 FROM oa_notice_reads nr "
        "  WHERE nr.tenant_id = :t AND nr.notice_id = n.id AND nr.user_id = :uid) "
        "ORDER BY n.id DESC LIMIT 50"
    ), {"t": current_user.tenant_id, "uid": getattr(current_user, "id", None)}).mappings().all()
    result = []
    for r in rows:
        if r["kind"] == "apply":
            if admin or (supervisor and r["target_role"] == "supervisor"):
                result.append(dict(r))
        elif r["kind"] == "departed":
            if admin or (is_finance and r["target_dept"] == "财务部") or (is_hr and r["target_dept"] == "人事部"):
                result.append(dict(r))
    return {"success": True, "data": result}


@router.post("/offboard/retain/{notice_id}")
def offboard_retain(notice_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    who = getattr(current_user, "nickname", None) or getattr(current_user, "username", "")
    row = db.execute(text(
        "SELECT id, kind, target_role, target_dept FROM oa_offboard_notices WHERE id = :i AND tenant_id = :t"
    ), {"i": notice_id, "t": current_user.tenant_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="通知不存在")
    if not _can_view_offboard_notice(db, current_user, row):
        raise HTTPException(status_code=403, detail="无权处理该离职通知")
    db.execute(text("UPDATE oa_offboard_notices SET retained_by = :w WHERE id = :i AND tenant_id = :t"),
               {"w": who, "i": notice_id, "t": current_user.tenant_id})
    _mark_notice_read(db, current_user, notice_id)
    log_oa_action(db, current_user, "挽留离职员工", target_type="offboard_notice", target_id=notice_id,
                  summary=f"标记离职通知 #{notice_id} 已挽留")
    db.commit()
    return {"success": True, "data": {"retained": True}}


@router.post("/offboard/ignore/{notice_id}")
def offboard_ignore(notice_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    row = db.execute(text(
        "SELECT id, kind, target_role, target_dept FROM oa_offboard_notices WHERE id = :i AND tenant_id = :t"
    ), {"i": notice_id, "t": current_user.tenant_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="通知不存在")
    if not _can_view_offboard_notice(db, current_user, row):
        raise HTTPException(status_code=403, detail="无权处理该离职通知")
    _mark_notice_read(db, current_user, notice_id)
    db.commit()
    return {"success": True, "data": {"ignored": True}}


class _OffboardConfirm(_BaseModel):
    username: str


@router.post("/offboard/confirm")
def offboard_confirm(body: _OffboardConfirm, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    role_name = _role_name(db, current_user)
    admin = _admin_like(current_user)
    if not admin and not _is_supervisor(current_user, role_name):
        raise HTTPException(status_code=403, detail="仅管理员或主管可执行离职确认")
    username = (body.username or "").strip()
    row = db.execute(text(
        "SELECT id, nickname, status FROM users WHERE username = :u AND tenant_id = :t AND deleted_at IS NULL"
    ), {"u": username, "t": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="员工不存在")
    if row[2] and row[2] != "active":
        raise HTTPException(status_code=400, detail="该员工已离职")
    db.execute(text("UPDATE users SET status = 'inactive' WHERE id = :i"), {"i": row[0]})
    display = row[1] or username
    # 生成默认离职交接清单（幂等，不覆盖已有进度）
    try:
        ensure_default_handover(db, current_user.tenant_id, username, display)
    except Exception:
        pass
    for dept in ("财务部", "人事部"):
        db.execute(text(
            "INSERT INTO oa_offboard_notices (tenant_id, kind, username, name, message, target_dept) "
            "VALUES (:t, 'departed', :u, :n, :m, :d)"
        ), {"t": current_user.tenant_id, "u": username, "n": display,
            "m": f"{display}（{username}）已经离职，请及时处理相关交接与结算事宜", "d": dept})
    log_oa_action(db, current_user, "确认员工离职", target_type="user", target_id=row[0],
                  target_name=f"{display}（{username}）",
                  summary=f"确认 {display}（{username}）离职，停用账号并通知财务部/人事部")
    db.commit()
    return {"success": True, "data": {"username": username, "notified": ("财务部", "人事部")}}


# ==================== 请假时长扩展 / 年假额度 ====================

_lv_engine = engine

_LV_DDL = (
    """
    CREATE TABLE IF NOT EXISTS oa_leave_ext (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      leave_id INT NOT NULL COMMENT '关联 oa_leave_requests.id',
      username VARCHAR(100) NOT NULL,
      duration DECIMAL(8,1) NOT NULL DEFAULT 0 COMMENT '时长数值',
      unit VARCHAR(10) NOT NULL DEFAULT '小时' COMMENT '小时/天',
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uk_leave_ext (leave_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='请假时长扩展'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_leave_quota (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      username VARCHAR(100) NOT NULL,
      year VARCHAR(4) NOT NULL COMMENT '年度',
      annual_days DECIMAL(6,1) NOT NULL DEFAULT 0 COMMENT '年假总额度（天）',
      updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      UNIQUE KEY uk_leave_quota (tenant_id, username, `year`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='年假额度（个人中心为准）'
    """,
)

try:
    with _lv_engine.connect() as _conn:
        for _ddl in _LV_DDL:
            _conn.execute(text(_ddl))
        _conn.execute(text("ALTER TABLE oa_leave_ext ADD COLUMN start_at VARCHAR(30) NULL COMMENT '开始时间 YYYY-MM-DD HH:mm'"))
        _conn.execute(text("ALTER TABLE oa_leave_ext ADD COLUMN end_at VARCHAR(30) NULL COMMENT '结束时间 YYYY-MM-DD HH:mm'"))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建请假扩展表失败: ", _e)


class _LeaveExtIn(_BaseModel):
    leave_id: int
    duration: float = 0
    unit: str = "小时"
    start_at: str = ""
    end_at: str = ""


@router.post("/leave-ext")
def save_leave_ext(body: _LeaveExtIn, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    duration = float(body.duration or 0)
    unit = "天" if body.unit == "天" else "小时"
    start_at = (body.start_at or "")[:30]
    end_at = (body.end_at or "")[:30]
    # 后端按工作时段计算时长（前端未传时兜底）
    if duration <= 0 and len(start_at) >= 16 and len(end_at) >= 16:
        duration = _work_hours(start_at[:16], end_at[:16])
    # 校验请假单归属与余额/冲突
    lv = db.execute(text(
        "SELECT id, username, leave_type, start_date, end_date, status FROM oa_leave_requests "
        "WHERE id = :l AND tenant_id = :t"
    ), {"l": body.leave_id, "t": current_user.tenant_id}).mappings().first()
    if not lv:
        raise HTTPException(404, "请假单不存在")
    if lv["username"] != current_user.username and not _admin_like(current_user):
        raise HTTPException(403, "无权修改该请假单时长")
    if lv["status"] in ("已驳回", "已撤回", "已销假"):
        raise HTTPException(400, "该请假单已结束，不能修改时长")
    try:
        from routers.leave_extra import validate_leave_application
        hours = duration if unit == "小时" else duration * 8.0
        validate_leave_application(db, lv["username"], lv["leave_type"],
                                   lv["start_date"], lv["end_date"], current_user.tenant_id,
                                   leave_id=body.leave_id, duration_hours=hours)
    except HTTPException:
        raise
    except Exception as _e:
        print("请假二级校验跳过:", _e)
    db.execute(text(
        "INSERT INTO oa_leave_ext (tenant_id, leave_id, username, duration, unit, start_at, end_at) "
        "VALUES (:t, :l, :u, :d, :unit, :sa, :ea) "
        "ON DUPLICATE KEY UPDATE duration = VALUES(duration), unit = VALUES(unit), "
        "start_at = VALUES(start_at), end_at = VALUES(end_at)"
    ), {"t": current_user.tenant_id, "l": body.leave_id, "u": current_user.username,
        "d": duration, "unit": unit,
        "sa": (start_at or None), "ea": (end_at or None)})
    db.commit()
    return {"success": True, "data": {"leave_id": body.leave_id, "duration": duration, "unit": unit}}


def _work_hours(ps: str, pe: str) -> float:
    """请假时长：每天只计工作时段 09:00~12:30 与 14:00~18:30 的重叠（合计 8 小时/天），跨 N 天最多 8N 小时"""
    from datetime import datetime as _dt, time as _time, timedelta as _td
    try:
        s = _dt.strptime(ps, "%Y-%m-%d %H:%M")
        e = _dt.strptime(pe, "%Y-%m-%d %H:%M")
    except ValueError:
        return 8
    if e <= s:
        return 0.5
    total = 0.0
    d = s.date()
    while d <= e.date():
        for ws_t, we_t in ((_time(9, 0), _time(12, 30)), (_time(14, 0), _time(18, 30))):
            ws, we = _dt.combine(d, ws_t), _dt.combine(d, we_t)
            ov_s, ov_e = max(s, ws), min(e, we)
            if ov_e > ov_s:
                total += (ov_e - ov_s).total_seconds() / 60
        d += _td(days=1)
    return max(0.5, round(total / 60 * 2) / 2)


@router.get("/leave-ext/list")
def list_leave_ext(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    rows = db.execute(text(
        "SELECT leave_id, username, duration, unit, start_at, end_at FROM oa_leave_ext WHERE tenant_id = :t"
    ), {"t": current_user.tenant_id}).mappings().all()
    result = [dict(r) for r in rows]
    # 兜底：没有时长扩展的请假单，从主管代请凭证（attachments.proxy_start_at/proxy_end_at）合成时段与时长
    existing = {r["leave_id"] for r in result}
    lv_rows = db.execute(text(
        "SELECT id, username, attachments FROM oa_leave_requests "
        "WHERE tenant_id = :t AND deleted_at IS NULL"), {"t": current_user.tenant_id}).mappings().all()
    import json as _json
    from datetime import datetime as _dt
    for lv in lv_rows:
        if lv["id"] in existing:
            continue
        att = lv["attachments"] or {}
        if isinstance(att, str):
            try:
                att = _json.loads(att)
            except Exception:
                att = {}
        ps, pe = att.get("proxy_start_at"), att.get("proxy_end_at")
        if not ps or not pe:
            continue
        duration = _work_hours(str(ps)[:16], str(pe)[:16])
        result.append({"leave_id": lv["id"], "username": lv["username"],
                       "duration": duration, "unit": "小时",
                       "start_at": str(ps)[:16], "end_at": str(pe)[:16]})
    return {"success": True, "data": result}


@router.get("/leave-quota")
def get_leave_quota(username: str = "", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    role_name = _role_name(db, current_user)
    admin = _admin_like(current_user)
    supervisor = "supervisor" in str(role_name or "").lower() or "主管" in str(role_name or "") \
        or str(getattr(current_user, "role", "") or "").lower() == "operator_zhuguan"
    target = (username or getattr(current_user, "username", "") or "").strip()
    if not admin and not supervisor and target != current_user.username:
        raise HTTPException(status_code=403, detail="仅可查询本人年假额度")
    year = str(datetime.now().year)
    row = db.execute(text(
        "SELECT annual_days FROM oa_leave_quota WHERE tenant_id = :t AND username = :u AND `year` = :y"
    ), {"t": current_user.tenant_id, "u": target, "y": year}).fetchone()
    if row:
        # 手动设置额度优先（个人中心/管理员设置为准）
        annual_days = float(row[0])
    else:
        # 自动计算：按花名册入职时间，入职满24个月 1 天，之后每满 12 个月 +1 天
        annual_days = 0.0
        hire = db.execute(text(
            "SELECT hire_date FROM oa_employee_profiles WHERE tenant_id = :t AND username = :u "
            "AND hire_date IS NOT NULL ORDER BY hire_date DESC LIMIT 1"
        ), {"t": current_user.tenant_id, "u": target}).fetchone()
        if hire and hire[0]:
            try:
                _s = str(hire[0]).strip().replace(".", "-").replace("/", "-")
                hd = None
                for _fmt in ("%Y-%m-%d", "%Y-%m", "%Y%m", "%Y"):
                    try:
                        hd = datetime.strptime(_s[:10] if _fmt == "%Y-%m-%d" else _s, _fmt)
                        break
                    except ValueError:
                        continue
                if hd:
                    today = datetime.now()
                    months = (today.year - hd.year) * 12 + (today.month - hd.month)
                    if today.day < hd.day:
                        months -= 1  # 未满整月不计
                    if months >= 24:
                        annual_days = float(1 + (months - 24) // 12)
            except Exception:
                annual_days = 0.0
    ext_rows = db.execute(text(
        "SELECT e.duration, e.unit FROM oa_leave_ext e JOIN oa_leave_requests r ON r.id = e.leave_id "
        "WHERE e.tenant_id = :t AND e.username = :u AND r.leave_type = '年假' "
        "AND (r.status IS NULL OR r.status != '已驳回')"
    ), {"t": current_user.tenant_id, "u": target}).fetchall()
    used_days = 0.0
    for dur, unit in ext_rows:
        dur = float(dur or 0)
        used_days += dur if unit == "天" else dur / 8.0
    used_days = round(used_days, 1)
    return {"success": True, "data": {
        "year": year, "username": target, "annual_days": annual_days,
        "used_days": used_days,
        "remaining_days": round(max(annual_days - used_days, 0.0), 1),
    }}


class _LeaveQuotaIn(_BaseModel):
    username: str
    annual_days: float


@router.post("/leave-quota")
def set_leave_quota(body: _LeaveQuotaIn, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    role_name = _role_name(db, current_user)
    admin = _admin_like(current_user)
    if not admin:
        raise HTTPException(status_code=403, detail="仅管理员可设置年假额度")
    year = str(datetime.now().year)
    db.execute(text(
        "INSERT INTO oa_leave_quota (tenant_id, username, `year`, annual_days) VALUES (:t, :u, :y, :d) "
        "ON DUPLICATE KEY UPDATE annual_days = VALUES(annual_days)"
    ), {"t": current_user.tenant_id, "u": (body.username or "").strip(),
        "y": year, "d": body.annual_days})
    db.commit()
    return {"success": True}


# ==================== 社保公积金 ====================

_ss_engine = engine

_SS_DDL = """
CREATE TABLE IF NOT EXISTS oa_social_security_records (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  `year_month` VARCHAR(7) NOT NULL COMMENT '月份 YYYY-MM',
  username VARCHAR(100) NOT NULL COMMENT '员工用户名',
  name VARCHAR(100) NULL COMMENT '姓名/昵称',
  department VARCHAR(200) NULL COMMENT '部门',
  social_tier VARCHAR(20) NULL COMMENT '社保档位：一档/二档',
  social_amount DECIMAL(10,2) DEFAULT 0 COMMENT '社保缴纳金额',
  social_status VARCHAR(20) DEFAULT '未缴纳' COMMENT '社保状态',
  fund_amount DECIMAL(10,2) DEFAULT 0 COMMENT '公积金缴纳金额',
  fund_status VARCHAR(20) DEFAULT '未缴纳' COMMENT '公积金状态',
  note VARCHAR(255) NULL,
  operator VARCHAR(100) NULL COMMENT '操作人',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_ss (tenant_id, `year_month`, username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

try:
    with _ss_engine.connect() as _conn:
        _conn.execute(text(_SS_DDL))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建 oa_social_security_records 表失败: ", _e)

_SSC_DDL = """
CREATE TABLE IF NOT EXISTS oa_social_security_confirmations (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  `year_month` VARCHAR(7) NOT NULL COMMENT '月份 YYYY-MM',
  status VARCHAR(20) NOT NULL DEFAULT '待审批' COMMENT '待审批/已通过/已驳回/已撤回',
  total_count INT NOT NULL DEFAULT 0 COMMENT '明细人数',
  ss_count INT NOT NULL DEFAULT 0 COMMENT '已缴社保险人数',
  fund_count INT NOT NULL DEFAULT 0 COMMENT '已缴公积金人数',
  ss_total DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '社保合计（单位+个人）',
  fund_total DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '公积金合计（单位+个人）',
  total_amount DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '合计金额',
  applicant_username VARCHAR(100) NULL,
  applicant_nickname VARCHAR(100) NULL,
  approver VARCHAR(100) NULL,
  approve_note VARCHAR(255) NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_ss_conf (tenant_id, `year_month`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='社保公积金月度缴纳确认单'
"""

try:
    with engine.connect() as _conn:
        _conn.execute(text(_SSC_DDL))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建 oa_social_security_confirmations 表失败: ", _e)


def _ss_month_totals(db: Session, tenant_id: int, month: str) -> dict:
    r = db.execute(text("""
        SELECT COUNT(*) AS total_count,
               COALESCE(SUM(CASE WHEN COALESCE(social_status, '未缴纳') <> '未缴纳' THEN 1 ELSE 0 END), 0) AS ss_count,
               COALESCE(SUM(CASE WHEN COALESCE(fund_status, '未缴纳') <> '未缴纳' THEN 1 ELSE 0 END), 0) AS fund_count,
               COALESCE(SUM(CASE WHEN COALESCE(social_status, '未缴纳') <> '未缴纳'
                    THEN COALESCE(social_unit_amount, 0) + COALESCE(social_person_amount, 0) ELSE 0 END), 0) AS ss_total,
               COALESCE(SUM(CASE WHEN COALESCE(fund_status, '未缴纳') <> '未缴纳'
                    THEN COALESCE(fund_unit_amount, 0) + COALESCE(fund_person_amount, 0) ELSE 0 END), 0) AS fund_total
        FROM oa_social_security_records WHERE tenant_id = :t AND `year_month` = :m
    """), {"t": tenant_id, "m": month}).mappings().first()
    ss_total = float(r["ss_total"] or 0)
    fund_total = float(r["fund_total"] or 0)
    return {
        "total_count": int(r["total_count"] or 0),
        "ss_count": int(r["ss_count"] or 0),
        "fund_count": int(r["fund_count"] or 0),
        "ss_total": round(ss_total, 2),
        "fund_total": round(fund_total, 2),
        "total_amount": round(ss_total + fund_total, 2),
    }


def _ss_build_reimburse_details(db: Session, tenant_id: int, month: str) -> list:
    """把当月社保公积金明细转换为报销费用明细 [{content,date,amount}]（每人分社保/公积金两行）"""
    day = f"{month}-10"
    rows = db.execute(text(
        "SELECT name, username, social_status, social_unit_amount, social_person_amount, "
        "fund_status, fund_unit_amount, fund_person_amount "
        "FROM oa_social_security_records WHERE tenant_id=:t AND `year_month`=:m ORDER BY id"
    ), {"t": tenant_id, "m": month}).mappings().all()
    details = []
    for r in rows:
        nm = r["name"] or r["username"] or ""
        if (r["social_status"] or "未缴纳") != "未缴纳":
            u = float(r["social_unit_amount"] or 0)
            p = float(r["social_person_amount"] or 0)
            if u + p > 0:
                details.append({
                    "content": f"社保-{nm}（单位{u:.2f}+个人{p:.2f}）"[:200],
                    "date": day,
                    "amount": round(u + p, 2),
                })
        if (r["fund_status"] or "未缴纳") != "未缴纳":
            u = float(r["fund_unit_amount"] or 0)
            p = float(r["fund_person_amount"] or 0)
            if u + p > 0:
                details.append({
                    "content": f"公积金-{nm}（单位{u:.2f}+个人{p:.2f}）"[:200],
                    "date": day,
                    "amount": round(u + p, 2),
                })
    return details


def _ss_build_detail_table(db: Session, tenant_id: int, month: str) -> dict:
    """生成社保公积金缴纳情况页面同款表格的明细快照（用于报销单明细展示）"""
    rows = db.execute(text(
        "SELECT username, name, department, company, social_tier, social_unit_amount, social_person_amount, "
        "social_amount, social_status, fund_unit_amount, fund_person_amount, fund_amount, fund_status, note "
        "FROM oa_social_security_records WHERE tenant_id=:t AND `year_month`=:m ORDER BY id"
    ), {"t": tenant_id, "m": month}).mappings().all()
    table_rows = []
    for r in rows:
        su = float(r["social_unit_amount"] or 0)
        sp = float(r["social_person_amount"] or 0)
        fu = float(r["fund_unit_amount"] or 0)
        fp = float(r["fund_person_amount"] or 0)
        table_rows.append({
            "username": r["username"],
            "name": r["name"] or r["username"] or "",
            "department": r["department"] or "",
            "company": r["company"] or "",
            "social_tier": r["social_tier"] or "",
            "social_unit_amount": round(su, 2),
            "social_person_amount": round(sp, 2),
            "social_amount": round(float(r["social_amount"] or 0) or (su + sp), 2),
            "social_status": r["social_status"] or "未缴纳",
            "fund_unit_amount": round(fu, 2),
            "fund_person_amount": round(fp, 2),
            "fund_amount": round(float(r["fund_amount"] or 0) or (fu + fp), 2),
            "fund_status": r["fund_status"] or "未缴纳",
            "note": r["note"] or "",
        })
    return {"kind": "social_security", "month": month, "rows": table_rows}


def _submit_ss_reimbursement(db: Session, user, month: str) -> dict:
    """将当月社保公积金缴纳生成为普通报销单（type=社保公积金）并走报销审批流程（reimburse）"""
    t = user.tenant_id
    totals = _ss_month_totals(db, t, month)
    if totals["total_count"] <= 0:
        raise HTTPException(status_code=400, detail="该月暂无缴纳明细，无法提交报销")
    details = _ss_build_reimburse_details(db, t, month)
    if not details:
        raise HTTPException(status_code=400, detail="该月暂无可提交报销的社保公积金缴纳金额")
    detail_table = _ss_build_detail_table(db, t, month)
    detail_table_json = json.dumps(detail_table, ensure_ascii=False)
    total = round(sum(d["amount"] for d in details), 2)
    reason = (f"{month} 社保公积金缴纳（共 {totals['total_count']} 人，社保 {totals['ss_count']} 人 "
              f"¥{totals['ss_total']:.2f}，公积金 {totals['fund_count']} 人 ¥{totals['fund_total']:.2f}，"
              f"系统到期自动生成）")[:500]
    rb_type = "社保公积金"
    applicant_username = getattr(user, "username", "")
    applicant_nickname = getattr(user, "nickname", None) or applicant_username
    existing = db.execute(text(
        "SELECT id, status FROM oa_reimbursements WHERE tenant_id=:t AND type=:ty AND reason LIKE :pat "
        "ORDER BY id DESC LIMIT 1"
    ), {"t": t, "ty": rb_type, "pat": f"{month} 社保公积金缴纳%"}).mappings().first()
    title = f"报销申请（{rb_type} {month} {total:.2f}元）"[:255]
    summary = (f"{month} 社保 {totals['ss_count']} 人 {totals['ss_total']:.2f} 元；"
               f"公积金 {totals['fund_count']} 人 {totals['fund_total']:.2f} 元")[:200]
    if existing:
        rb_id = int(existing["id"])
        was_pending = (existing["status"] or "") == "待审批"
        db.execute(text(
            "UPDATE oa_reimbursements SET username=:u, nickname=:n, type=:ty, reason=:r, details_json=:dj, "
            "detail_table_json=:dtj, total=:to, status='待审批', approver=NULL, approve_note=NULL WHERE id=:i"
        ), {"u": applicant_username, "n": applicant_nickname, "ty": rb_type, "r": reason,
            "dj": json.dumps(details, ensure_ascii=False), "dtj": detail_table_json, "to": total, "i": rb_id})
    else:
        was_pending = False
        db.execute(text(
            "INSERT INTO oa_reimbursements (tenant_id, username, nickname, type, reason, details_json, "
            "detail_table_json, total, attachment_url, attachment_name, status) "
            "VALUES (:t, :u, :n, :ty, :r, :dj, :dtj, :to, '', '', '待审批')"
        ), {"t": t, "u": applicant_username, "n": applicant_nickname, "ty": rb_type, "r": reason,
            "dj": json.dumps(details, ensure_ascii=False), "dtj": detail_table_json, "to": total})
        rb_id = int(db.execute(text("SELECT LAST_INSERT_ID()")).scalar() or 0)

    open_inst = db.execute(text(
        "SELECT id FROM oa_approval_instances WHERE tenant_id=:t AND biz_type='reimburse' "
        "AND biz_id=:b AND status='审批中' ORDER BY id DESC LIMIT 1"
    ), {"t": t, "b": rb_id}).scalar()
    if was_pending and open_inst:
        db.execute(text(
            "UPDATE oa_approval_instances SET title=:title, summary=:sm, updated_at=NOW() WHERE id=:i"
        ), {"title": title, "sm": summary, "i": open_inst})
        inst_id = int(open_inst)
        created = False
    else:
        if open_inst:
            cancel_open_instance(db, t, "reimburse", rb_id, user, "重新提交社保公积金报销")
        inst_id = create_instance(db, user, "reimburse", rb_id, title=title, summary=summary)
        notify_instance_approvers(db, inst_id)
        created = True
    log_oa_action(db, user, "提交社保公积金报销单", target_type="reimbursement", target_id=rb_id,
                  target_name=f"{month} 社保公积金",
                  summary=f"提交 {month} 社保公积金报销单（共 {totals['total_count']} 人，合计 {total:.2f} 元）")
    return {
        "reimbursement_id": rb_id, "instance_id": inst_id, "created_instance": created,
        "detail_count": len(details), "total": total, "total_amount": total,
        **{k: totals[k] for k in ("total_count", "ss_count", "fund_count", "ss_total", "fund_total")},
    }


@router.get("/social-security")
def list_social_security(month: str = "", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """社保公积金缴纳明细：管理员/HR 可查看全员，普通员工仅可查看本人记录"""
    if _admin_like(current_user):
        rows = db.execute(text(
            "SELECT * FROM oa_social_security_records WHERE tenant_id = :t AND `year_month` = :m"
        ), {"t": current_user.tenant_id, "m": month}).mappings().all()
    else:
        rows = db.execute(text(
            "SELECT * FROM oa_social_security_records WHERE tenant_id = :t AND `year_month` = :m AND username = :u"
        ), {"t": current_user.tenant_id, "m": month, "u": current_user.username}).mappings().all()
    return {"success": True, "data": [dict(r) for r in rows]}


@router.post("/social-security")
def save_social_security(payload: dict = Body(...), db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可维护社保公积金缴纳明细")
    month = (payload.get("month") or "").strip()
    items = payload.get("items") or []
    if not month:
        raise HTTPException(status_code=400, detail="缺少月份")
    old_rows = db.execute(text(
        "SELECT username, social_amount, fund_amount FROM oa_social_security_records "
        "WHERE tenant_id = :t AND `year_month` = :m"
    ), {"t": current_user.tenant_id, "m": month}).mappings().all()
    old_map = {r["username"]: r for r in old_rows}
    diff_parts = []
    saved = 0
    for it in items:
        username = (it.get("username") or "").strip()
        if not username:
            continue
        old = old_map.get(username)
        for field, label in (("social_amount", "社保"), ("fund_amount", "公积金")):
            new_v = float(it.get(field) or 0)
            old_v = float(old[field] or 0) if old else None
            if old_v is not None and old_v != new_v:
                name = it.get("name") or username
                diff_parts.append(f"{name} {label} {old_v}→{new_v}元")
        db.execute(text(
            "INSERT INTO oa_social_security_records (tenant_id, `year_month`, username, name, department, company, "
            "social_tier, social_amount, social_unit_amount, social_person_amount,  social_status, fund_amount, "
            "fund_unit_amount, fund_person_amount, fund_status, note, operator) "
            "VALUES (:t, :m, :u, :n, :d, :co, :st, :sa, :sua, :spa, :ss, :fa, :fua, :fpa, :fs, :no, :op) "
            "ON DUPLICATE KEY UPDATE name=VALUES(name), department=VALUES(department), company=VALUES(company),  "
            "social_tier=VALUES(social_tier), social_amount=VALUES(social_amount),  "
            "social_unit_amount=VALUES(social_unit_amount), social_person_amount=VALUES(social_person_amount),  "
            "social_status=VALUES(social_status), fund_amount=VALUES(fund_amount),  "
            "fund_unit_amount=VALUES(fund_unit_amount), fund_person_amount=VALUES(fund_person_amount),  "
            "fund_status=VALUES(fund_status), note=VALUES(note), operator=VALUES(operator)"
        ), {"t": current_user.tenant_id, "m": month, "u": username,
            "n": it.get("name") or username,
            "d": it.get("department"), "co": it.get("company"),
            "st": it.get("social_tier"), "sa": float(it.get("social_amount") or 0),
            "sua": float(it.get("social_unit_amount") or 0),
            "spa": float(it.get("social_person_amount") or 0),
            "ss": it.get("social_status") or "未缴纳",
            "fa": float(it.get("fund_amount") or 0),
            "fua": float(it.get("fund_unit_amount") or 0),
            "fpa": float(it.get("fund_person_amount") or 0),
            "fs": it.get("fund_status") or "未缴纳",
            "no": it.get("note"),
            "op": getattr(current_user, "nickname", None) or current_user.username})
        saved += 1
    if diff_parts:
        db.execute(text(
            "INSERT INTO oa_social_price_changes (tenant_id, item, old_amount, new_amount, detail) "
            "VALUES (:t, '当月缴纳金额变动', NULL, NULL, :d)"
        ), {"t": current_user.tenant_id, "d": "；".join(diff_parts)[:1000]})
    log_oa_action(db, current_user, "保存社保缴纳明细", target_type="social_security", target_name=month,
                  after_data={"month": month, "saved": saved, "changes": "；".join(diff_parts)[:1000]},
                  summary=f"保存 {month} 社保公积金缴纳明细 {saved} 条"
                          + (f"，金额变动：{'；'.join(diff_parts)[:200]}" if diff_parts else ""))
    reimbursement = None
    if payload.get("submit_approval"):
        totals = _ss_month_totals(db, current_user.tenant_id, month)
        if totals["total_count"] <= 0:
            raise HTTPException(status_code=400, detail="该月暂无缴纳明细，无法提交审批")
        reimbursement = _submit_ss_reimbursement(db, current_user, month)
    db.commit()
    return {"success": True, "data": {"saved": saved, "changes": "；".join(diff_parts), "reimbursement": reimbursement}}


# ==================== 社保价目 ====================

_SP_DDL = """
CREATE TABLE IF NOT EXISTS oa_social_price (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  item VARCHAR(50) NOT NULL COMMENT '社保一档/社保二档/公积金',
  amount DECIMAL(10,2) NOT NULL DEFAULT 0 COMMENT '月缴金额（单位+个人合计）',
  operator VARCHAR(100) NULL,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_sp (tenant_id, item)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_SPC_DDL = """
CREATE TABLE IF NOT EXISTS oa_social_price_changes (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  item VARCHAR(50) NOT NULL,
  old_amount DECIMAL(10,2) NULL,
  new_amount DECIMAL(10,2) NULL,
  is_read TINYINT DEFAULT 0 COMMENT '0未读 1已读',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

try:
    with engine.connect() as _conn:
        _conn.execute(text(_SP_DDL))
        _conn.execute(text(_SPC_DDL))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建 oa_social_price 表失败: ", _e)

try:
    for _item, _amt in (("社保一档", 1420), ("社保二档", 660), ("公积金", 118)):
        with engine.connect() as _conn:
            _conn.execute(text(
                "INSERT IGNORE INTO oa_social_price (tenant_id, item, amount, operator) VALUES (1, :i, :a, 'system')"
            ), {"i": _item, "a": _amt})
            _conn.commit()
except Exception as _e:
    print("初始化社保价目表失败: ", _e)

try:
    with engine.connect() as _conn:
        _conn.execute(text("ALTER TABLE oa_social_price_changes ADD COLUMN detail VARCHAR(1000) NULL COMMENT '变动明细'"))
        _conn.commit()
except Exception as _e:
    pass


@router.get("/social-price")
def get_social_price(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    prices = {}
    for r in db.execute(text("SELECT item, amount FROM oa_social_price WHERE tenant_id = :t"),
                        {"t": current_user.tenant_id}).fetchall():
        prices[r[0]] = float(r[1] or 0)
    changes = db.execute(text(
        "SELECT id, item, old_amount, new_amount, detail, created_at FROM oa_social_price_changes "
        "WHERE tenant_id = :t AND is_read = 0 ORDER BY id DESC LIMIT 20"
    ), {"t": current_user.tenant_id}).mappings().all()
    return {"success": True, "data": {"prices": prices, "unread_changes": [dict(r) for r in changes]}}


@router.post("/social-price")
def save_social_price(payload: dict = Body(...), db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """更新价目；金额发生变动时写入变动记录（用于工作台通知与补交计算）。"""
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可维护社保价目")
    items = payload.get("items") or []
    changed = []
    for it in items:
        item = (it.get("item") or "").strip()
        if not item:
            continue
        amount = float(it.get("amount") or 0)
        old = db.execute(text("SELECT amount FROM oa_social_price WHERE tenant_id = :t AND item = :i"),
                         {"t": current_user.tenant_id, "i": item}).scalar()
        db.execute(text(
            "INSERT INTO oa_social_price (tenant_id, item, amount, operator) VALUES (:t, :i, :a, :op) "
            "ON DUPLICATE KEY UPDATE amount = VALUES(amount), operator = VALUES(operator)"
        ), {"t": current_user.tenant_id, "i": item, "a": amount,
            "op": getattr(current_user, "nickname", None) or current_user.username})
        if old is not None and float(old) != amount:
            db.execute(text(
                "INSERT INTO oa_social_price_changes (tenant_id, item, old_amount, new_amount) VALUES (:t, :i, :o, :n)"
            ), {"t": current_user.tenant_id, "i": item, "o": float(old), "n": amount})
            changed.append({"item": item, "old_amount": float(old), "new_amount": amount})
    if changed:
        log_oa_action(db, current_user, "调整社保价目", target_type="social_price",
                      after_data={"changed": changed},
                      summary="调整社保价目：" + "；".join(
                          f"{c['item']} {c['old_amount']}→{c['new_amount']}元" for c in changed))
    db.commit()
    return {"success": True, "data": {"changed": changed}}


@router.post("/social-price/changes/read")
def read_price_changes(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可处理社保价目变动通知")
    db.execute(text("UPDATE oa_social_price_changes SET is_read = 1 WHERE tenant_id = :t AND is_read = 0"),
               {"t": current_user.tenant_id})
    db.commit()
    return {"success": True}


# ==================== 候选人池 / 最终结果 / 入职注册 ====================

_CR_DDL = """
CREATE TABLE IF NOT EXISTS oa_candidate_results (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  position_id INT NULL,
  candidate_id INT NOT NULL,
  final_result VARCHAR(20) DEFAULT '待定' COMMENT '最终结果：待定/淘汰/入职',
  onboarding_id INT NULL COMMENT '入职记录ID',
  operator VARCHAR(100) NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_cr (tenant_id, candidate_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

try:
    with engine.connect() as _conn:
        _conn.execute(text(_CR_DDL))
        _conn.execute(text("ALTER TABLE oa_onboardings ADD COLUMN sys_user_id INT NULL COMMENT '关联系统用户ID'"))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建 oa_candidate_results 表失败: ", _e)

# 手动填写的社保/公积金单位与个人金额列
for _col, _cmt in (
    ("social_unit_amount", "社保单位缴纳金额（手动填写）"),
    ("social_person_amount", "社保个人缴纳金额（手动填写）"),
    ("fund_unit_amount", "公积金单位缴纳金额（手动填写）"),
    ("fund_person_amount", "公积金个人缴纳金额（手动填写）"),
):
    try:
        with engine.connect() as _conn:
            _conn.execute(text(
                "ALTER TABLE oa_social_security_records ADD COLUMN "
                + _col + " DECIMAL(10,2) NULL COMMENT '" + _cmt + "'"
            ))
            _conn.commit()
    except Exception:
        pass


@router.get("/candidates/pool")
def candidate_pool(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """候选池：有面试记录或背调记录的候选人，含最终结果。"""
    rows = db.execute(text(
        """
            SELECT c.id AS candidate_id, c.name, c.position_id, p.position_name,
                   MAX(i.round) AS max_round,
                   (SELECT i2.result FROM oa_interviews i2
                     WHERE i2.tenant_id = :t AND i2.candidate_id = c.id AND i2.deleted_at IS NULL
                     ORDER BY i2.round DESC LIMIT 1) AS last_result,
                   bc.passed,
                   cr.final_result, cr.onboarding_id,
                   ob.status AS onboarding_status, ob.sys_user_id
            FROM oa_recruit_candidates c
            LEFT JOIN oa_recruit_positions p ON p.id = c.position_id
            LEFT JOIN oa_interviews i ON i.candidate_id = c.id AND i.tenant_id = :t AND i.deleted_at IS NULL
            LEFT JOIN oa_background_checks bc ON bc.candidate_id = c.id AND bc.tenant_id = :t AND bc.deleted_at IS NULL
            LEFT JOIN oa_candidate_results cr ON cr.candidate_id = c.id AND cr.tenant_id = :t
            LEFT JOIN oa_onboardings ob ON ob.candidate_id = c.id AND ob.tenant_id = :t AND ob.deleted_at IS NULL
            WHERE c.tenant_id = :t AND c.deleted_at IS NULL
              AND (i.id IS NOT NULL OR bc.id IS NOT NULL)
            GROUP BY c.id, c.name, c.position_id, p.position_name, bc.passed, cr.final_result, cr.onboarding_id, ob.status, ob.sys_user_id
            ORDER BY c.id DESC
            """
    ), {"t": current_user.tenant_id}).mappings().all()
    return {"success": True, "data": [dict(r) for r in rows]}


@router.patch("/candidates/{candidate_id}/result")
def set_candidate_result(candidate_id: int, payload: dict = Body(...), db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """设置候选人最终结果：待定/淘汰/入职。选「入职」自动生成入职板块记录。"""
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可设置候选人最终结果")
    # 兼容前端两种参数名：final_result / result（历史 bug：不一致导致 400 且弹窗无反应）
    result = ((payload.get("final_result") or payload.get("result")) or "").strip()
    if result not in ("待定", "淘汰", "入职"):
        raise HTTPException(status_code=400, detail="最终结果只能是 待定/淘汰/入职")
    cand = db.query(OaRecruitCandidate).filter(
        OaRecruitCandidate.id == candidate_id,
        OaRecruitCandidate.tenant_id == current_user.tenant_id,
        OaRecruitCandidate.deleted_at.is_(None),
    ).first()
    if not cand:
        raise HTTPException(status_code=404, detail="候选人不存在")
    from models.oa import OaOnboarding
    onboarding_id = None
    if result == "入职":
        existing_ob = db.query(OaOnboarding).filter(OaOnboarding.candidate_id == candidate_id).first()
        if not existing_ob:
            pos = db.query(OaRecruitPosition).filter(OaRecruitPosition.id == cand.position_id).first()
            ob = OaOnboarding(
                tenant_id=cand.tenant_id, position_id=cand.position_id, candidate_id=candidate_id,
                name=cand.name or "", position_name=pos.position_name if pos else "",
                salary=pos.salary if pos else "", status="待入职",
                creator=getattr(current_user, "nickname", None) or current_user.username,
            )
            db.add(ob)
            db.flush()
            onboarding_id = ob.id
        else:
            onboarding_id = existing_ob.id
    db.execute(text(
        "INSERT INTO oa_candidate_results (tenant_id, position_id, candidate_id, final_result, onboarding_id, operator) "
        "VALUES (:t, :p, :c, :r, :o, :op) "
        "ON DUPLICATE KEY UPDATE final_result=VALUES(final_result), onboarding_id=VALUES(onboarding_id), operator=VALUES(operator)"
    ), {"t": current_user.tenant_id, "p": cand.position_id, "c": candidate_id, "r": result,
        "o": onboarding_id, "op": getattr(current_user, "nickname", None) or current_user.username})
    log_oa_action(db, current_user, "设置候选人结果", target_type="candidate", target_id=candidate_id,
                  target_name=cand.name, after_data={"final_result": result, "onboarding_id": onboarding_id},
                  summary=f"设置候选人「{cand.name or candidate_id}」最终结果为：{result}")
    db.commit()
    return {"success": True, "data": {"onboarding_id": onboarding_id}}


@router.post("/background-checks/{check_id}/pass")
def pass_background_check_ext(check_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """覆盖 pyc 背调通过接口：只标记通过并进入候选池，不再自动生成入职记录。"""
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可通过背景调查")
    from models.oa import OaBackgroundCheck
    row = db.query(OaBackgroundCheck).filter(
        OaBackgroundCheck.id == check_id,
        OaBackgroundCheck.tenant_id == current_user.tenant_id,
        OaBackgroundCheck.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="背景调查记录不存在")
    row.passed = True
    db.execute(text(
        "INSERT INTO oa_candidate_results (tenant_id, position_id, candidate_id, final_result, operator) "
        "VALUES (:t, :p, :c, '待定', :op) ON DUPLICATE KEY UPDATE operator=VALUES(operator)"
    ), {"t": current_user.tenant_id, "p": row.position_id, "c": row.candidate_id,
        "op": getattr(current_user, "nickname", None) or current_user.username})
    log_oa_action(db, current_user, "通过背景调查", target_type="background_check", target_id=row.id,
                  summary=f"通过背景调查（岗位 {row.position_id} 候选人 {row.candidate_id}）")
    db.commit()
    return {"success": True, "data": {"onboarding_created": False}}


@router.post("/onboardings/{onboarding_id}/register")
def register_onboarding_user(onboarding_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """入职状态为「已入职」时，为该员工在系统注册账号（初始密码 123456）。"""
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可注册入职账号")
    from models.oa import OaOnboarding
    from models.user import User
    from routers.auth import get_password_hash
    ob = db.query(OaOnboarding).filter(
        OaOnboarding.id == onboarding_id,
        OaOnboarding.tenant_id == current_user.tenant_id,
        OaOnboarding.deleted_at.is_(None),
    ).first()
    if not ob:
        raise HTTPException(status_code=404, detail="入职记录不存在")
    sys_user_id = db.execute(text("SELECT sys_user_id FROM oa_onboardings WHERE id = :i"),
                             {"i": onboarding_id}).scalar()
    if sys_user_id:
        return {"success": True, "data": {"username": None, "initial_password": "123456", "created": False}}
    base = (ob.name or "").strip()
    username = base
    seq = 1
    while db.query(User).filter(User.username == username).first():
        username = f"{base}{seq}"
        seq += 1
    role_id = db.execute(text(
        "SELECT id FROM roles WHERE tenant_id = :t AND deleted_at IS NULL "
        "AND (code = 'operator' OR code NOT IN ('admin')) "
        "ORDER BY (code = 'operator') DESC, id ASC LIMIT 1"
    ), {"t": current_user.tenant_id}).scalar()
    user = User(tenant_id=current_user.tenant_id, username=username,
                password_hash=get_password_hash("123456"),
                nickname=ob.name, role_id=role_id, status="active")
    db.add(user)
    db.flush()
    db.execute(text("UPDATE oa_onboardings SET sys_user_id = :u WHERE id = :i"),
               {"u": user.id, "i": onboarding_id})
    # 生成当月社保缴纳记录（入职日在 15 号之后则从下月开始）
    _date = ob.hire_date
    if not _date:
        from datetime import date as _date_cls
        _date = _date_cls.today()
    _y, _m = _date.year, _date.month
    if _date.day > 15:
        _m += 1
        if _m > 12:
            _m = 1
            _y += 1
    social_month = f"{_y}-{_m:02d}"
    department = ""
    try:
        department = db.execute(text("SELECT department FROM oa_recruit_positions WHERE id = :i"),
                                {"i": ob.position_id}).scalar() or ""
    except Exception:
        department = ""
    try:
        db.execute(text(
            "INSERT IGNORE INTO oa_social_security_records (tenant_id, `year_month`, username, name, department, "
            "social_status, fund_status, operator) VALUES (:t, :m, :u, :n, :d, '未缴纳', '未缴纳', 'system')"
        ), {"t": current_user.tenant_id, "m": social_month, "u": username,
            "n": ob.name, "d": department})
    except Exception as _e:
        print("生成社保缴纳记录失败: ", _e)
    log_oa_action(db, current_user, "注册新员工账号", target_type="user", target_id=user.id,
                  target_name=f"{ob.name}（{username}）",
                  summary=f"入职登记「{ob.name}」生成系统账号 {username}")
    db.commit()
    return {"success": True, "data": {"username": username, "initial_password": "123456", "created": True}}


# ==================== 岗位「所属部门」扩展 ====================

def _get_department(db: Session, position_id: int):
    try:
        return db.execute(text("SELECT department FROM oa_recruit_positions WHERE id = :i"),
                          {"i": position_id}).scalar()
    except Exception:
        return None


def _set_department(db: Session, position_id: int, department):
    if department is None:
        return
    try:
        db.execute(text("UPDATE oa_recruit_positions SET department = :d WHERE id = :i"),
                   {"d": department, "i": position_id})
    except Exception:
        pass


_orig_serialize_position = _oa._serialize_position


def _serialize_position_with_department(*args, **kwargs):
    data = _orig_serialize_position(*args, **kwargs)
    try:
        row = args[0]
        sess = object_session(row)
        data["department"] = _get_department(sess, row.id)
    except Exception:
        pass
    return data


_oa._serialize_position = _serialize_position_with_department


@router.post("/recruit/positions")
def create_position_ext(payload: dict = Body(...), db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    name = (payload.get("position_name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="岗位名称不能为空")
    resp = _oa.create_position(_oa.PositionPayload(**payload), db, current_user)
    _set_department(db, resp["data"]["id"], payload.get("department"))
    db.commit()
    return resp


@router.patch("/recruit/{position_id}")
def update_position_ext(position_id: int, payload: dict = Body(...), db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    row = db.query(OaRecruitPosition).filter(
        OaRecruitPosition.id == position_id,
        OaRecruitPosition.tenant_id == current_user.tenant_id,
        OaRecruitPosition.deleted_at.is_(None),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="岗位不存在")
    has_department = "department" in payload
    department = payload.pop("department", None) if has_department else None
    resp = _oa.update_position(position_id, _oa.PositionUpdatePayload(**payload), db, current_user)
    if has_department:
        _set_department(db, position_id, department)
        db.commit()
    return resp


# ==================== 加班申请 ====================

class OvertimeCreate(_BaseModel):
    start_at: str
    end_at: str
    duration: float
    reason: str = ""


class OvertimeReview(_BaseModel):
    status: str
    approve_note: str = ""


_OT_DDL = """
CREATE TABLE IF NOT EXISTS oa_overtimes (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  username VARCHAR(100) NOT NULL,
  nickname VARCHAR(100) NULL,
  start_at VARCHAR(30) NOT NULL COMMENT '开始时间 YYYY-MM-DD HH:mm',
  end_at VARCHAR(30) NOT NULL COMMENT '结束时间 YYYY-MM-DD HH:mm',
  duration DECIMAL(8,1) NOT NULL DEFAULT 0 COMMENT '时长（小时）',
  reason VARCHAR(500) NULL COMMENT '加班事由',
  status VARCHAR(20) NOT NULL DEFAULT '待审批' COMMENT '待审批/已通过/已驳回',
  approver VARCHAR(100) NULL COMMENT '审批人',
  approve_note VARCHAR(255) NULL COMMENT '审批备注',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  KEY idx_ot_tenant (tenant_id),
  KEY idx_ot_user (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='加班申请'
"""

try:
    with engine.connect() as _conn:
        _conn.execute(text(_OT_DDL))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建加班表失败: ", _e)


def _ot_is_admin(current_user) -> bool:
    return _admin_like(current_user)


def _ot_serialize(r: dict) -> dict:
    return {
        "id": r["id"], "username": r["username"], "nickname": r["nickname"],
        "start_at": r["start_at"], "end_at": r["end_at"],
        "duration": float(r["duration"] or 0), "reason": r["reason"],
        "status": r["status"], "approver": r["approver"], "approve_note": r["approve_note"],
        "created_at": str(r["created_at"]) if r["created_at"] else None,
    }


_OT_COLS = "id, username, nickname, start_at, end_at, duration, reason, status, approver, approve_note, created_at"


@router.get("/overtimes")
def list_overtimes(scope: str = "mine", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    t = current_user.tenant_id
    admin = _ot_is_admin(current_user) or (getattr(current_user, "role", "") == "hr")
    base = "SELECT " + _OT_COLS + " FROM oa_overtimes WHERE tenant_id = :t"
    if scope == "all":
        if not admin:
            raise HTTPException(status_code=403, detail="仅管理员可查看全员加班记录")
        rows = db.execute(text(base + " ORDER BY id DESC LIMIT 200"), {"t": t}).mappings().all()
    elif scope == "approved":
        rows = db.execute(text(base + " AND status = '已通过' ORDER BY id DESC LIMIT 100"),
                          {"t": t}).mappings().all()
    else:
        rows = db.execute(text(base + " AND username = :u ORDER BY id DESC LIMIT 100"),
                          {"t": t, "u": current_user.username}).mappings().all()
    return {"success": True, "data": [_ot_serialize(r) for r in rows]}


@router.get("/overtimes/summary")
def overtime_summary(username: str = "", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    target = (username or "").strip() or current_user.username
    if not _ot_is_admin(current_user) and target != current_user.username:
        raise HTTPException(status_code=403, detail="仅可查看本人加班时长")
    row = db.execute(text(
        "SELECT COALESCE(SUM(duration), 0), COUNT(*) FROM oa_overtimes "
        "WHERE tenant_id = :t AND username = :u AND status = '已通过'"
    ), {"t": current_user.tenant_id, "u": target}).fetchone()
    return {"success": True, "data": {
        "username": target, "total_hours": float(row[0] or 0), "times": int(row[1] or 0),
    }}


@router.post("/overtimes")
def create_overtime(body: OvertimeCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not (body.reason or "").strip():
        raise HTTPException(status_code=400, detail="加班事由必填")
    if len(body.start_at) != 16 or len(body.end_at) != 16:
        raise HTTPException(status_code=400, detail="开始/结束时间需精确到分钟（YYYY-MM-DD HH:mm）")
    if float(body.duration) <= 0:
        raise HTTPException(status_code=400, detail="加班时长必须大于0")
    try:
        _st = datetime.strptime(body.start_at, "%Y-%m-%d %H:%M")
        _et = datetime.strptime(body.end_at, "%Y-%m-%d %H:%M")
    except ValueError:
        raise HTTPException(status_code=400, detail="开始/结束时间格式应为 YYYY-MM-DD HH:mm")
    if _et <= _st:
        raise HTTPException(status_code=400, detail="结束时间必须晚于开始时间")
    _max_hours = (_et - _st).total_seconds() / 3600.0
    if float(body.duration) > _max_hours + 0.01:
        raise HTTPException(status_code=400, detail=f"加班时长不能超过起止时间范围（最多 {_max_hours:.1f} 小时）")
    db.execute(text(
        "INSERT INTO oa_overtimes (tenant_id, username, nickname, start_at, end_at, duration, reason, status) "
        "VALUES (:t, :u, :n, :sa, :ea, :d, :r, '待审批')"
    ), {"t": current_user.tenant_id, "u": current_user.username,
        "n": getattr(current_user, "nickname", None),
        "sa": body.start_at[:30], "ea": body.end_at[:30],
        "d": round(float(body.duration), 1), "r": body.reason[:500]})
    new_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
    create_instance(db, current_user, "overtime", int(new_id),
                    title=f"加班申请（{body.start_at[:16]}~{body.end_at[:16]}）",
                    summary=(body.reason or "")[:200])
    db.commit()
    return {"success": True, "message": "加班申请已提交，等待管理层审批"}


@router.post("/overtimes/{ot_id}/review")
def review_overtime(ot_id: int, body: OvertimeReview, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if body.status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="无效的审批状态")
    row = db.execute(text(
        "SELECT id FROM oa_overtimes WHERE id = :i AND tenant_id = :t"
    ), {"i": ot_id, "t": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="加班申请不存在")
    review_via_approval(db, "overtime", ot_id, current_user, body.status, (body.approve_note or "").strip())
    return {"success": True, "message": "已" + body.status + "该加班申请"}


# ==================== 报销申请 ====================

class ReimburseCreate(_BaseModel):
    type: str = ""
    reason: str = ""
    details: list = []
    total: float = 0
    attachment_url: str = ""
    attachment_name: str = ""


_RB_DDL = """
CREATE TABLE IF NOT EXISTS oa_reimbursements (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  username VARCHAR(100) NOT NULL,
  nickname VARCHAR(100) NULL,
  type VARCHAR(50) NOT NULL COMMENT '报销类型',
  reason VARCHAR(500) NULL COMMENT '报销事由',
  details_json TEXT NULL COMMENT '费用明细JSON [{content,date,amount}]',
  detail_table_json TEXT NULL COMMENT '扩展明细表格JSON（如社保公积金缴纳明细快照）',
  total DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '费用汇总',
  attachment_url VARCHAR(500) NULL,
  attachment_name VARCHAR(255) NULL,
  status VARCHAR(20) NOT NULL DEFAULT '待审批' COMMENT '待审批/已通过/已驳回',
  approver VARCHAR(100) NULL,
  approve_note VARCHAR(255) NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  KEY idx_rb_tenant (tenant_id),
  KEY idx_rb_user (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='报销申请'
"""

try:
    with engine.connect() as _conn:
        _conn.execute(text(_RB_DDL))
        try:
            _conn.execute(text(
                "ALTER TABLE oa_reimbursements ADD COLUMN detail_table_json TEXT NULL "
                "COMMENT '扩展明细表格JSON（如社保公积金缴纳明细快照）'"
            ))
        except Exception:
            pass
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建报销表失败: ", _e)


def _rb_serialize(r: dict) -> dict:
    _json = r.get("details_json")
    details = []
    if _json:
        try:
            details = json.loads(_json)
        except Exception:
            details = []
    detail_table = None
    _tjson = r.get("detail_table_json")
    if _tjson:
        try:
            detail_table = json.loads(_tjson)
        except Exception:
            detail_table = None
    return {
        "id": r["id"], "username": r["username"], "nickname": r["nickname"],
        "type": r["type"], "reason": r["reason"], "details": details,
        "detail_table": detail_table,
        "total": float(r["total"] or 0),
        "attachment_url": r["attachment_url"], "attachment_name": r["attachment_name"],
        "status": r["status"], "approver": r["approver"], "approve_note": r["approve_note"],
        "created_at": str(r["created_at"]) if r["created_at"] else None,
    }


_RB_COLS = "id, username, nickname, type, reason, details_json, detail_table_json, total, attachment_url, attachment_name, status, approver, approve_note, created_at"


@router.get("/reimbursements")
def list_reimbursements(scope: str = "mine", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    t = current_user.tenant_id
    admin = _ot_is_admin(current_user)
    base = "SELECT " + _RB_COLS + " FROM oa_reimbursements WHERE tenant_id = :t"
    if scope == "all":
        if not admin:
            raise HTTPException(status_code=403, detail="仅管理员可查看全部报销申请")
        rows = db.execute(text(base + " ORDER BY id DESC LIMIT 200"), {"t": t}).mappings().all()
    else:
        rows = db.execute(text(base + " AND username = :u ORDER BY id DESC LIMIT 100"),
                          {"t": t, "u": current_user.username}).mappings().all()
    return {"success": True, "data": [_rb_serialize(r) for r in rows]}


def _validate_reimburse(body) -> tuple:
    _type = (body.type or "").strip()
    if not _type:
        raise HTTPException(status_code=400, detail="报销类型必填")
    reason = (body.reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="报销事由必填")
    details = []
    total = 0.0
    for d in (body.details or []):
        amount = float(d.get("amount") or 0)
        content = (d.get("content") or "").strip()[:200]
        date = (d.get("date") or "").strip()[:20]
        if not content or not date or amount is None:
            raise HTTPException(status_code=400, detail="费用明细的内容、日期、金额均为必填")
        details.append({"content": content, "date": date, "amount": amount})
        total += amount
    if not details:
        raise HTTPException(status_code=400, detail="至少填写一条费用明细")
    return _type, reason, details, round(float(total), 2)


@router.post("/reimbursements")
def create_reimbursement(body: ReimburseCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    _type, reason, details, total = _validate_reimburse(body)
    db.execute(text(
        "INSERT INTO oa_reimbursements (tenant_id, username, nickname, type, reason, details_json, total, "
        "attachment_url, attachment_name, status) VALUES (:t, :u, :n, :ty, :r, :dj, :to, :au, :an, '待审批')"
    ), {"t": current_user.tenant_id, "u": current_user.username,
        "n": getattr(current_user, "nickname", None), "ty": _type[:50], "r": reason[:500],
        "dj": json.dumps(details, ensure_ascii=False), "to": total,
        "au": (body.attachment_url or "")[:255], "an": (body.attachment_name or "")[:255]})
    new_id = int(db.execute(text("SELECT LAST_INSERT_ID()")).scalar())
    inst_id = create_instance(db, current_user, "reimburse", new_id,
                              title=f"报销申请（{_type} {total}元）", summary=reason[:200])
    notify_instance_approvers(db, inst_id)
    log_oa_action(db, current_user, "提交报销申请", target_type="reimbursement", target_id=new_id,
                  target_name=f"{_type} {total}元",
                  summary=f"提交报销申请（{_type}，合计 {total:.2f} 元）")
    db.commit()
    return {"success": True, "message": "报销申请已提交，等待财务审批"}


class ReimburseReview(_BaseModel):
    status: str
    approve_note: str = ""


@router.post("/reimbursements/{rb_id}/review")
def review_reimbursement(rb_id: int, body: ReimburseReview, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if body.status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="无效的审批状态")
    row = db.execute(text("SELECT id FROM oa_reimbursements WHERE id = :i AND tenant_id = :t"),
                     {"i": rb_id, "t": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="报销申请不存在")
    review_via_approval(db, "reimburse", rb_id, current_user, body.status, (body.approve_note or "").strip())
    return {"success": True, "message": body.status + "该报销申请"}


@router.put("/reimbursements/{rb_id}")
def update_reimbursement(rb_id: int, body: ReimburseCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """申请人修改自己的报销单（仅待审批状态可修改）"""
    row = db.execute(text(
        "SELECT id, status, username FROM oa_reimbursements WHERE id = :i AND tenant_id = :t"
    ), {"i": rb_id, "t": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="报销申请不存在")
    if row[2] != current_user.username:
        raise HTTPException(status_code=403, detail="只能修改自己的报销申请")
    if row[1] != "待审批":
        raise HTTPException(status_code=400, detail="该申请已审批，不可修改")
    _type, reason, details, total = _validate_reimburse(body)
    db.execute(text(
        "UPDATE oa_reimbursements SET type = :ty, reason = :r, details_json = :dj, total = :to, "
        "attachment_url = :au, attachment_name = :an WHERE id = :i"
    ), {"ty": _type[:50], "r": reason[:500], "dj": json.dumps(details, ensure_ascii=False),
        "to": total, "au": (body.attachment_url or "")[:255],
        "an": (body.attachment_name or "")[:255], "i": rb_id})
    db.execute(text(
        "UPDATE oa_approval_instances SET title = :title, summary = :sm "
        "WHERE tenant_id = :tid AND biz_type = 'reimburse' AND biz_id = :i AND status = '审批中'"
    ), {"title": f"报销申请（{_type} {total}元）", "sm": reason[:200],
        "tid": current_user.tenant_id, "i": rb_id})
    db.commit()
    return {"success": True, "message": "报销申请已更新"}


# ==================== 岗位招新申请 ====================

def _hr_serialize(r: dict) -> dict:
    keys = ("id", "username", "nickname", "department", "headcount", "position_name",
            "requirement", "expected_date", "reason", "status", "approver", "approve_note",
            "position_id", "created_at")
    d = {}
    for k in keys:
        v = r.get(k)
        d[k] = str(v) if k == "created_at" and v is not None else v
    return d


def _user_department(db: Session, user) -> str:
    row = db.execute(text(
        "SELECT d.name FROM departments d JOIN user_departments ud ON ud.department_id = d.id AND ud.deleted_at IS NULL "
        "WHERE ud.user_id = :uid AND d.deleted_at IS NULL LIMIT 1"
    ), {"uid": getattr(user, "id", None)}).fetchone()
    return row[0] if row else ""


def _is_hr_dept(db: Session, user) -> bool:
    return "人事" in _user_department_names(db, user)


def _user_department_names(db: Session, user) -> str:
    rows = db.execute(text(
        "SELECT d.name FROM departments d JOIN user_departments ud ON ud.department_id = d.id AND ud.deleted_at IS NULL "
        "WHERE ud.user_id = :uid AND d.deleted_at IS NULL"
    ), {"uid": getattr(user, "id", None)}).fetchall()
    return " ".join([str(r[0] or "") for r in rows])


class HiringCreate(_BaseModel):
    headcount: int
    position_name: str = ""
    requirement: str = ""
    expected_date: str = ""
    reason: str = ""
    department: str = ""


_hr_engine = engine

_HR_DDL = (
    """
    CREATE TABLE IF NOT EXISTS oa_hiring_requests (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      username VARCHAR(100) NOT NULL,
      nickname VARCHAR(100) NULL,
      department VARCHAR(100) NULL COMMENT '申请人部门（自动带入）',
      headcount INT NOT NULL DEFAULT 1 COMMENT '招聘人数',
      position_name VARCHAR(100) NOT NULL COMMENT '岗位',
      requirement TEXT NULL COMMENT '职能需求',
      expected_date VARCHAR(20) NULL COMMENT '预期到岗时间 YYYY-MM-DD',
      reason VARCHAR(500) NULL COMMENT '招聘理由',
      status VARCHAR(20) NOT NULL DEFAULT '待审批',
      approver VARCHAR(100) NULL,
      approve_note VARCHAR(255) NULL,
      position_id INT NULL COMMENT '审批通过后生成的招聘岗位ID',
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      INDEX idx_hr_tenant (tenant_id, status)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='岗位招新申请'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_hiring_notices (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      req_id INT NOT NULL COMMENT '关联 oa_hiring_requests.id',
      username VARCHAR(100) NULL,
      message VARCHAR(500) NOT NULL,
      target VARCHAR(20) NOT NULL COMMENT '通知对象：admin/hr',
      is_read TINYINT DEFAULT 0,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      INDEX idx_hn_tenant (tenant_id, target, is_read)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='岗位招新通知'
    """,
)

try:
    with _hr_engine.connect() as _conn:
        for _ddl in _HR_DDL:
            _conn.execute(text(_ddl))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建岗位招新表失败: ", _e)

_HR_COLS = "id, username, nickname, department, headcount, position_name, requirement, expected_date, reason, status, approver, approve_note, position_id, created_at"


@router.get("/hiring-requests/my-department")
def my_department(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    names = _user_department_names(db, current_user)
    return {"success": True, "data": {"department": "、".join(names.split())}}


def _validate_hiring(body) -> dict:
    pn = (body.position_name or "").strip()
    if not pn:
        raise HTTPException(status_code=400, detail="岗位为必填项")
    hc = int(body.headcount or 0)
    if hc < 1:
        raise HTTPException(status_code=400, detail="招聘人数至少为 1")
    rs = (body.reason or "").strip()
    if not rs:
        raise HTTPException(status_code=400, detail="招聘理由为必填项")
    return {"hc": hc, "pn": pn[:100], "rq": (body.requirement or "")[:2000],
            "ed": (body.expected_date or "")[:20], "rs": rs[:500]}


@router.get("/hiring-requests/notices")
def hiring_notices(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    admin = _ot_is_admin(current_user)
    is_hr = _is_hr_dept(db, current_user)
    if admin:
        rows = db.execute(text(
            "SELECT id, req_id, username, message, target, is_read, created_at FROM oa_hiring_notices "
            "WHERE tenant_id = :t AND is_read = 0 AND (target = :tg) ORDER BY id DESC LIMIT 50"
        ), {"t": current_user.tenant_id, "tg": "admin"}).mappings().all()
        result = [dict(r) for r in rows]
    elif is_hr:
        rows = db.execute(text(
            "SELECT id, req_id, username, message, target, is_read, created_at FROM oa_hiring_notices "
            "WHERE tenant_id = :t AND is_read = 0 AND (target IN (:tg, :tg2)) ORDER BY id DESC LIMIT 50"
        ), {"t": current_user.tenant_id, "tg": "hr", "tg2": "admin"}).mappings().all()
        result = [dict(r) for r in rows if r["target"] == "hr"]
    else:
        return {"success": True, "data": []}
    return {"success": True, "data": result}


@router.post("/hiring-requests/notices/{notice_id}/read")
def hiring_notice_read(notice_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    db.execute(text("UPDATE oa_hiring_notices SET is_read = 1 WHERE id = :i AND tenant_id = :t"),
               {"i": notice_id, "t": current_user.tenant_id})
    db.commit()
    return {"success": True}


@router.get("/hiring-requests")
def list_hiring_requests(scope: str = "mine", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    t = current_user.tenant_id
    base = "SELECT " + _HR_COLS + " FROM oa_hiring_requests WHERE tenant_id = :t"
    if scope == "all":
        if not _ot_is_admin(current_user):
            raise HTTPException(status_code=403, detail="仅管理员可查看全部岗位招新申请")
        rows = db.execute(text(base + " ORDER BY id DESC LIMIT 200"), {"t": t}).mappings().all()
    else:
        rows = db.execute(text(base + " AND username = :u ORDER BY id DESC LIMIT 100"),
                          {"t": t, "u": current_user.username}).mappings().all()
    return {"success": True, "data": [_hr_serialize(r) for r in rows]}


@router.post("/hiring-requests")
def create_hiring_request(body: HiringCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    v = _validate_hiring(body)
    dept = (body.department or "").strip()[:100]
    if not dept:
        names = _user_department_names(db, current_user)
        dept = "、".join(names.split())[:100]
    name = getattr(current_user, "nickname", None) or current_user.username
    db.execute(text(
        "INSERT INTO oa_hiring_requests (tenant_id, username, nickname, department, headcount, position_name, "
        "requirement, expected_date, reason, status) VALUES (:t, :u, :n, :d, :hc, :pn, :rq, :ed, :rs, '待审批')"
    ), {"t": current_user.tenant_id, "u": current_user.username, "n": name, "d": dept or None,
        "hc": v["hc"], "pn": v["pn"], "rq": v["rq"], "ed": v["ed"], "rs": v["rs"]})
    new_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
    create_instance(db, current_user, "hiring", int(new_id),
                    title=f"岗位招新：{v['pn']} × {v['hc']}人", summary=v['rs'][:200])
    msg = f"{name}（{dept or '未分配部门'}）申请岗位招新：{v['pn']} × {v['hc']} 人"
    for tg in ("admin", "hr"):
        db.execute(text(
            "INSERT INTO oa_hiring_notices (tenant_id, req_id, username, message, target) VALUES (:t, :i, :u, :m, :tg)"
        ), {"t": current_user.tenant_id, "i": new_id, "u": current_user.username,
            "m": msg[:500], "tg": tg})
    db.commit()
    return {"success": True, "message": "岗位招新申请已提交，等待管理层审批"}


@router.put("/hiring-requests/{req_id}")
def update_hiring_request(req_id: int, body: HiringCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    row = db.execute(text("SELECT id, status, username FROM oa_hiring_requests WHERE id = :i AND tenant_id = :t"),
                     {"i": req_id, "t": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="岗位招新申请不存在")
    if row[2] != current_user.username:
        raise HTTPException(status_code=403, detail="只能修改自己的申请")
    if row[1] != "待审批":
        raise HTTPException(status_code=400, detail="该申请已审批，不可修改")
    v = _validate_hiring(body)
    db.execute(text(
        "UPDATE oa_hiring_requests SET headcount = :hc, position_name = :pn, requirement = :rq, "
        "expected_date = :ed, reason = :rs WHERE id = :i"
    ), {"hc": v["hc"], "pn": v["pn"], "rq": v["rq"], "ed": v["ed"], "rs": v["rs"], "i": req_id})
    db.execute(text(
        "UPDATE oa_approval_instances SET title = :title, summary = :sm "
        "WHERE tenant_id = :tid AND biz_type = 'hiring' AND biz_id = :i AND status = '审批中'"
    ), {"title": f"岗位招新：{v['pn']} × {v['hc']}人", "sm": v["rs"][:200],
        "tid": current_user.tenant_id, "i": req_id})
    db.commit()
    return {"success": True, "message": "岗位招新申请已更新"}


@router.post("/hiring-requests/{req_id}/review")
def review_hiring_request(req_id: int, body: ReimburseReview, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if body.status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="无效的审批状态")
    row = db.execute(text(
        "SELECT id FROM oa_hiring_requests WHERE id = :i AND tenant_id = :t"
    ), {"i": req_id, "t": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="岗位招新申请不存在")
    review_via_approval(db, "hiring", req_id, current_user, body.status, (body.approve_note or "").strip())
    msg = "已" + body.status + "该岗位招新申请"
    if body.status == "已通过":
        msg += "，招聘任务已自动创建"
    return {"success": True, "message": msg}


# ==================== 下午茶点单 ====================

def _tea_serialize(r: dict) -> dict:
    keys = ("id", "order_no", "username", "nickname", "brand", "item", "spec", "qty",
            "unit_price", "total", "note", "status", "created_at")
    d = {}
    for k in keys:
        v = r.get(k)
        d[k] = str(v) if k == "created_at" and v is not None else v
    return d


class TeaOrderItem(_BaseModel):
    item: str = ""
    spec: str = ""
    qty: int = 1
    unit_price: float = 0
    sku_id: str = ""
    spu_id: str = ""
    spec_json: str = ""


class TeaOrderCreate(_BaseModel):
    brand: str = ""
    note: str = ""
    items: list[TeaOrderItem] = []


_tea_engine = engine

_TEA_DDL = """
CREATE TABLE IF NOT EXISTS oa_tea_orders (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  order_no VARCHAR(40) NOT NULL COMMENT '点单批次号',
  username VARCHAR(100) NOT NULL,
  nickname VARCHAR(100) NULL,
  brand VARCHAR(50) NOT NULL COMMENT '奶茶品牌',
  item VARCHAR(100) NOT NULL COMMENT '饮品名',
  spec VARCHAR(100) NULL COMMENT '规格（甜度/冰量）',
  qty INT NOT NULL DEFAULT 1,
  unit_price DECIMAL(10,2) NOT NULL DEFAULT 0,
  total DECIMAL(10,2) NOT NULL DEFAULT 0,
  note VARCHAR(255) NULL,
  status VARCHAR(20) NOT NULL DEFAULT '已下单',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_tea_tenant (tenant_id, order_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='下午茶点单'
"""

try:
    with _tea_engine.connect() as _conn:
        _conn.execute(text(_TEA_DDL))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建 oa_tea_orders 表失败: ", _e)

# 下午茶点单：补充美团 SKU/规格 JSON/批次/美团订单号列（历史数据为空）
_TEA_ORDER_EXTRA_COLS = (
    "ADD COLUMN sku_id VARCHAR(40) NULL COMMENT '美团SKU ID'",
    "ADD COLUMN spu_id VARCHAR(40) NULL COMMENT '美团SPU ID'",
    "ADD COLUMN spec_json TEXT NULL COMMENT '规格选择JSON'",
    "ADD COLUMN batch_id INT NULL COMMENT '下单批次ID'",
    "ADD COLUMN meituan_order_id VARCHAR(64) NULL COMMENT '美团订单号'",
)
for _col_sql in _TEA_ORDER_EXTRA_COLS:
    try:
        with _tea_engine.connect() as _conn:
            _conn.execute(text(f"ALTER TABLE oa_tea_orders {_col_sql}"))
            _conn.commit()
    except Exception as _e:
        if "1060" not in str(_e):
            print("扩展 oa_tea_orders 列失败: ", _e)

_TEA_COLS = "id, order_no, username, nickname, brand, item, spec, qty, unit_price, total, note, status, created_at"


def _tea_parse_day(date: str) -> datetime:
    day = (date or "").strip() or datetime.now().strftime("%Y-%m-%d")
    try:
        return datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")


@router.get("/tea-orders")
def list_tea_orders(scope: str = "mine", date: str = "", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    t = current_user.tenant_id
    sql = "SELECT " + _TEA_COLS + " FROM oa_tea_orders WHERE tenant_id = :t"
    params: dict = {"t": t}
    if date:
        d0 = _tea_parse_day(date)
        sql += " AND created_at >= :d0 AND created_at < :d1"
        params["d0"] = d0
        params["d1"] = d0 + timedelta(days=1)
    if scope == "all":
        if not _ot_is_admin(current_user):
            raise HTTPException(status_code=403, detail="仅管理员可查看全部点单")
        sql += " ORDER BY id DESC LIMIT 500"
    else:
        sql += " AND username = :u ORDER BY id DESC LIMIT 100"
        params["u"] = current_user.username
    rows = db.execute(text(sql), params).mappings().all()
    return {"success": True, "data": [_tea_serialize(r) for r in rows]}


# 不纳入下午茶「应点人数」统计的系统/测试账号（即使 status=active）
_TEA_SYSTEM_USERNAMES = {"k", "test"}


def _tea_name_sort_key(name: str):
    """中文姓名按拼音首字母排序的近似 key（GBK 一级常用字库按拼音排列，生僻字退回替换编码）。"""
    s = str(name or "")
    try:
        return s.encode("gbk")
    except UnicodeEncodeError:
        return s.encode("gbk", errors="replace")


def _tea_role_group(role_name: str = "", role_code: str = "") -> str:
    """下午茶粗分组：仓库（角色 code=warehouseman 或角色名含「仓库」）与办公室（其余全部，含未分配角色）。"""
    if str(role_code or "").strip().lower() == "warehouseman" or "仓库" in str(role_name or ""):
        return "warehouse"
    return "office"


@router.get("/tea-orders/overview")
def tea_orders_overview(date: str = "", include_system: int = 0,
                        db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """管理员视角的某日下午茶人员统计：已点人员聚合 + 未点名单 + 角色分组。

    口径：
    - 应点 = 本租户 deleted_at IS NULL 且 status='active' 的员工，默认排除 k/test 系统测试号；
    - 已点 = 当日存在至少一行 status<>'已取消' 订单的去重 username（一人多批次合并）；
    - 全部行均为「已取消」的人视为未点；
    - 角色以 users.role_id 关联 roles 表为准（users.role 为不可靠的历史 code 冗余字段）；
    - 每人另返回粗分组 group：warehouse=仓库角色，office=其余全部（办公室，含未分配角色）；
    - 订单 username 在 users 表缺失（离职/外部账号）时仍在已点列表展示并标记 in_directory=false；
    - 已点/未点名单均按员工姓名拼音首字母升序返回。
    """
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可查看全部点单统计")
    d0 = _tea_parse_day(date)
    day = d0.strftime("%Y-%m-%d")
    d1 = d0 + timedelta(days=1)
    t = current_user.tenant_id
    system_set: set = set() if int(include_system or 0) == 1 else set(_TEA_SYSTEM_USERNAMES)

    rows = db.execute(text(
        "SELECT " + _TEA_COLS + " FROM oa_tea_orders "
        "WHERE tenant_id = :t AND created_at >= :d0 AND created_at < :d1 ORDER BY id ASC"
    ), {"t": t, "d0": d0, "d1": d1}).mappings().all()

    # 角色以 users.role_id 关联角色表 roles（users.role 仅为历史 code 冗余，不可作为分组依据）
    users = db.execute(text("""
        SELECT u.id, u.username, u.nickname, u.role_id,
               r.name AS role_name, r.code AS role_code,
               COALESCE(r.sort_order, 0) AS role_sort
        FROM users u
        LEFT JOIN roles r
          ON r.id = u.role_id AND r.tenant_id = u.tenant_id AND r.deleted_at IS NULL
        WHERE u.tenant_id = :t AND u.deleted_at IS NULL AND u.status = 'active'
        ORDER BY u.id
    """), {"t": t}).mappings().all()
    user_by_name = {u["username"]: u for u in users}

    person_map: dict = {}

    def _get_person(uname: str) -> dict:
        p = person_map.get(uname)
        if p is None:
            u = user_by_name.get(uname)
            if u:
                role_id = u["role_id"]
                role_name = u["role_name"] or "未分配角色"
                role_code = u["role_code"] or ""
            else:
                role_id = None
                role_name = ""
                role_code = ""
            p = {
                "username": uname,
                "nickname": (u["nickname"] if u and u["nickname"] else None) or uname,
                "role_id": role_id,
                "role_name": role_name,
                "group": _tea_role_group(role_name, role_code),
                "in_directory": bool(u),
                "excluded": uname in system_set,
                "order_count": 0,
                "cup_count": 0,
                "amount": 0.0,
                "canceled_cup_count": 0,
                "canceled_amount": 0.0,
                "brands": [],
                "items": [],
                "first_at": None,
                "last_at": None,
                "has_valid": False,
            }
            person_map[uname] = p
        return p

    for r in rows:
        rs = _tea_serialize(r)
        p = _get_person(rs["username"])
        p["items"].append(rs)
        created = rs.get("created_at") or ""
        if created:
            p["first_at"] = created if not p["first_at"] or created < p["first_at"] else p["first_at"]
            p["last_at"] = created if not p["last_at"] or created > p["last_at"] else p["last_at"]
        qty = int(rs.get("qty") or 0)
        amt = round(float(rs.get("total") or 0), 2)
        if rs.get("status") != "已取消":
            p["has_valid"] = True
            p["cup_count"] += qty
            p["amount"] = round(p["amount"] + amt, 2)
            brand = rs.get("brand") or ""
            if brand and brand not in p["brands"]:
                p["brands"].append(brand)
        else:
            p["canceled_cup_count"] += qty
            p["canceled_amount"] = round(p["canceled_amount"] + amt, 2)

    # 批次数按非取消行的 distinct order_no 计（一人可提交多个批次）
    for p in person_map.values():
        p["order_count"] = len({
            it["order_no"] for it in p["items"] if it.get("status") != "已取消"
        })

    ordered: list = []
    unordered: list = []
    for u in users:
        uname = u["username"]
        is_excluded = uname in system_set
        p = person_map.get(uname)
        if p and p["has_valid"]:
            p["excluded"] = is_excluded
            ordered.append(p)
        elif not is_excluded:
            unordered.append({
                "username": uname,
                "nickname": u["nickname"] or uname,
                "role_id": u["role_id"],
                "role_name": u["role_name"] or "未分配角色",
                "group": _tea_role_group(u["role_name"] or "未分配角色", u["role_code"]),
            })

    # 订单里有、但在职 users 名单没有的账号（离职/外部），保留订单可见性
    for uname, p in person_map.items():
        if not p["in_directory"] and p["has_valid"]:
            p["excluded"] = False
            ordered.append(p)

    # 名单统一按员工姓名拼音首字母升序（同姓名以 username 兜底，保证顺序稳定）
    ordered.sort(key=lambda x: (_tea_name_sort_key(x.get("nickname")), str(x.get("username") or "")))
    unordered.sort(key=lambda x: (_tea_name_sort_key(x.get("nickname")), str(x.get("username") or "")))

    scoped_ordered = [p for p in ordered if not p["excluded"]]
    # 取消统计覆盖当日所有非排除人员（含全天订单均被取消、未进入 ordered 的人）
    scoped_persons = [p for p in person_map.values() if not p["excluded"]]
    total_people = sum(1 for u in users if u["username"] not in system_set)
    summary = {
        "total_people": total_people,
        "ordered_count": len(scoped_ordered),
        "absent_count": total_people - len(scoped_ordered),
        "order_count": sum(p["order_count"] for p in scoped_ordered),
        "cup_count": sum(p["cup_count"] for p in scoped_ordered),
        "total_amount": round(sum(p["amount"] for p in scoped_ordered), 2),
        "canceled_cup_count": sum(p["canceled_cup_count"] for p in scoped_persons),
        "canceled_amount": round(sum(p["canceled_amount"] for p in scoped_persons), 2),
    }

    excluded_ordered = [{
        "username": p["username"],
        "nickname": p["nickname"],
        "order_count": p["order_count"],
        "cup_count": p["cup_count"],
        "amount": p["amount"],
    } for p in ordered if p["excluded"]]

    # 角色聚合：每人仅归属一个主角色（users.role_id），无角色的归入「未分配角色」
    role_map: dict = {}
    for u in users:
        if u["username"] in system_set:
            continue
        rn = u["role_name"] or "未分配角色"
        p = person_map.get(u["username"])
        is_ordered = bool(p and p["has_valid"])
        sort_order = int(u["role_sort"] or 0)
        slot = role_map.setdefault(rn, {
            "name": rn,
            "total": 0,
            "ordered": 0,
            "sort_order": sort_order,
            "members": [],
        })
        slot["total"] += 1
        slot["sort_order"] = min(slot["sort_order"], sort_order)
        if is_ordered:
            slot["ordered"] += 1
        slot["members"].append({
            "username": u["username"],
            "nickname": u["nickname"] or u["username"],
            "role_name": rn,
            "ordered": is_ordered,
            "cup_count": p["cup_count"] if (p and is_ordered) else 0,
        })
    # 角色组按角色表 sort_order 升序，同值按角色名稳定排序；组内成员按姓名拼音排序
    roles = sorted(role_map.values(), key=lambda d: (d["sort_order"], _tea_name_sort_key(d["name"])))
    for rl in roles:
        rl["members"].sort(key=lambda m: (_tea_name_sort_key(m["nickname"]), m["username"]))

    return {"success": True, "data": {
        "date": day,
        "summary": summary,
        "ordered": ordered,
        "unordered": unordered,
        "roles": roles,
        "excluded_users": sorted(system_set),
        "excluded_ordered": excluded_ordered,
    }}


@router.post("/tea-orders")
def create_tea_orders(body: TeaOrderCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    brand = (body.brand or "").strip()
    if not brand:
        raise HTTPException(status_code=400, detail="请选择奶茶品牌")
    if not body.items:
        raise HTTPException(status_code=400, detail="请至少选择一杯饮品")
    _uuid = datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    order_no = _uuid
    name = getattr(current_user, "nickname", None) or current_user.username
    for it in body.items:
        item = (it.item or "").strip()[:100]
        if not item:
            raise HTTPException(status_code=400, detail="饮品名不能为空")
        spec = (it.spec or "").strip()
        qty = max(int(it.qty or 1), 1)
        price = round(float(it.unit_price or 0), 2)
        db.execute(text(
            "INSERT INTO oa_tea_orders (tenant_id, order_no, username, nickname, brand, item, spec, qty, "
            "unit_price, total, note, status, sku_id, spu_id, spec_json) "
            "VALUES (:t, :o, :u, :n, :b, :i, :s, :q, :p, :tt, :no, '已下单', :sku, :spu, :sj)"
        ), {"t": current_user.tenant_id, "o": order_no, "u": current_user.username, "n": name,
            "b": brand[:50], "i": item, "s": spec, "q": qty, "p": price,
            "tt": round(qty * price, 2), "no": (body.note or "")[:255],
            "sku": (it.sku_id or "")[:40], "spu": (it.spu_id or "")[:40], "sj": (it.spec_json or "")[:4000]})
    db.commit()
    return {"success": True, "data": {"order_no": order_no}, "message": "点单成功"}


@router.post("/tea-orders/{order_id}/cancel")
def cancel_tea_order(order_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    row = db.execute(text("SELECT id, status, username, batch_id FROM oa_tea_orders WHERE id = :i AND tenant_id = :t"),
                     {"i": order_id, "t": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="点单不存在")
    if row[2] != current_user.username and not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="只能取消自己的点单")
    if row[1] != "已下单":
        raise HTTPException(status_code=400, detail="该点单已处理，不可取消")
    if row[3]:
        raise HTTPException(status_code=400, detail="该点单已进入财务审批/美团下单批次，不可取消")
    db.execute(text("UPDATE oa_tea_orders SET status = '已取消' WHERE id = :i"), {"i": order_id})
    db.commit()
    return {"success": True, "message": "已取消该点单"}


@router.post("/tea-orders/{order_id}/finish")
def finish_tea_order(order_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可标记完成")
    db.execute(text(
        "UPDATE oa_tea_orders SET status = '已完成' WHERE id = :i AND tenant_id = :t AND status = '已下单'"
    ), {"i": order_id, "t": current_user.tenant_id})
    db.commit()
    return {"success": True, "message": "已标记完成"}


# ==================== 下午茶统一下单批次（需财务审批） ====================

_TEA_BATCH_COLS = (
    "id, tenant_id, biz_date, brand, shop_id, batch_no, status, approval_status, approval_instance_id, "
    "approver, approve_note, items_json, quote_json, oa_total, pay_total, order_id, pay_url, paid_amount, "
    "paid_at, error, created_by, created_at, updated_at"
)


def _tea_batch_serialize(r) -> dict:
    d = {k: r[k] for k in r.keys()}
    for k in ("biz_date", "paid_at", "created_at", "updated_at"):
        if d.get(k) is not None:
            d[k] = str(d[k])
    for k in ("oa_total", "pay_total", "paid_amount"):
        if d.get(k) is not None:
            d[k] = float(d[k])
    for k, nk in (("items_json", "items"), ("quote_json", "quote")):
        raw = d.pop(k, None)
        try:
            d[nk] = json.loads(raw) if raw else None
        except Exception:
            d[nk] = None
    return d


def _tea_order_spec_opts(spec_json, spec) -> list:
    """从订单规格 JSON（[{group,value}]）或规格文本（中杯·少冰·半糖）解析美团规格选项名列表。"""
    opts: list = []
    if spec_json:
        try:
            sj = json.loads(spec_json)
            if isinstance(sj, list):
                for x in sj:
                    v = (x.get("value") if isinstance(x, dict) else str(x)) or ""
                    if v and v not in opts:
                        opts.append(v)
            elif isinstance(sj, dict):
                for v in sj.values():
                    if v and str(v) not in opts:
                        opts.append(str(v))
        except Exception:
            pass
    if not opts:
        s = str(spec or "").strip()
        if s and s != "标准":
            for part in re.split(r"[·,，/、]+", s):
                p = part.strip()
                if p and p not in opts:
                    opts.append(p)
    return opts


def _tea_brand_shop_id(db: Session, brand: str) -> str:
    row = db.execute(text(
        "SELECT shop_id FROM oa_tea_brand_shops WHERE brand=:b AND is_active=1 ORDER BY id DESC LIMIT 1"
    ), {"b": brand[:50]}).fetchone()
    return str(row[0]) if row and row[0] else ""


def _tea_batch_get(db: Session, batch_id: int, tenant_id: int):
    return db.execute(text(
        "SELECT " + _TEA_BATCH_COLS + " FROM oa_tea_order_batches WHERE id=:i AND tenant_id=:t"
    ), {"i": batch_id, "t": tenant_id}).mappings().first()


class _TeaBatchReq(_BaseModel):
    date: str = ""
    brand: str = ""


class _TeaBatchAction(_BaseModel):
    status: str = ""
    note: str = ""


class _TeaBatchPaid(_BaseModel):
    paid_amount: float | None = None


@router.get("/tea-order-batches")
def list_tea_order_batches(date: str = "", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可查看下单批次")
    d0 = _tea_parse_day(date)
    d1 = d0 + timedelta(days=1)
    rows = db.execute(text(
        "SELECT " + _TEA_BATCH_COLS + " FROM oa_tea_order_batches "
        "WHERE tenant_id=:t AND biz_date >= :d0 AND biz_date < :d1 ORDER BY id DESC"
    ), {"t": current_user.tenant_id, "d0": d0.strftime("%Y-%m-%d"), "d1": d1.strftime("%Y-%m-%d")}).mappings().all()
    return {"success": True, "data": [_tea_batch_serialize(r) for r in rows]}


@router.post("/tea-order-batches/preview")
def preview_tea_order_batch(body: _TeaBatchReq, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """按日期+品牌汇总员工订单 → 调 meituan-cli quote 生成报价预览（只读，不产生美团订单）。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可生成下单预览")
    brand = (body.brand or "").strip()[:50]
    if not brand:
        raise HTTPException(status_code=400, detail="请选择品牌")
    d0 = _tea_parse_day(body.date)
    day = d0.strftime("%Y-%m-%d")
    d1 = d0 + timedelta(days=1)
    tenant = current_user.tenant_id
    shop_id = _tea_brand_shop_id(db, brand)
    if not shop_id:
        raise HTTPException(status_code=400, detail=f"品牌「{brand}」尚未绑定美团门店，请先在「导入真实菜单」绑定门店链接")

    existing = db.execute(text(
        "SELECT " + _TEA_BATCH_COLS + " FROM oa_tea_order_batches "
        "WHERE tenant_id=:t AND biz_date=:d AND brand=:b AND status <> '已取消' ORDER BY id DESC LIMIT 1"
    ), {"t": tenant, "d": day, "b": brand}).mappings().first()
    if existing and existing["status"] not in ("已报价", "已驳回"):
        return {"success": True, "data": _tea_batch_serialize(existing),
                "message": f"{brand} {day} 已有进行中批次（{existing['status']}），请先处理该批次"}

    sql = (
        "SELECT id, username, nickname, item, spec, qty, unit_price, sku_id, spu_id, spec_json "
        "FROM oa_tea_orders WHERE tenant_id=:t AND brand=:b AND status <> '已取消' "
        "AND created_at >= :d0 AND created_at < :d1 AND (batch_id IS NULL"
        + (" OR batch_id = :bid" if existing else "") + ") ORDER BY id ASC"
    )
    params = {"t": tenant, "b": brand, "d0": d0, "d1": d1}
    if existing:
        params["bid"] = existing["id"]
    rows = db.execute(text(sql), params).mappings().all()
    if not rows:
        raise HTTPException(status_code=400, detail=f"{day} {brand} 暂无可下单的有效点单")

    menu_rows = db.execute(text(
        "SELECT item, sku_id, sold_out, app_only FROM oa_tea_menus WHERE brand=:b"
    ), {"b": brand}).mappings().all()
    menu_map = {m["item"]: m for m in menu_rows}

    lines_map: dict = {}
    anomalies: list = []
    oa_total = 0.0
    included_ids: list = []
    for r in rows:
        m = menu_map.get(r["item"])
        opts = _tea_order_spec_opts(r["spec_json"], r["spec"])
        sku = (r["sku_id"] or "").strip() or ((m["sku_id"] or "") if m else "")
        qty = max(int(r["qty"] or 1), 1)
        reason = ""
        if not m:
            reason = "当前菜单无此商品（可能下架/换季）"
        elif m["sold_out"]:
            reason = "美团菜单显示已售罄"
        elif m["app_only"]:
            reason = "需美团 App 选择小料下单"
        elif not sku:
            reason = "缺少美团 SKU ID，请让员工重新点单"
        if reason:
            anomalies.append({
                "order_id": r["id"], "username": r["username"], "nickname": r["nickname"] or r["username"],
                "item": r["item"], "spec": r["spec"] or "标准", "qty": qty, "reason": reason,
            })
            continue
        opt_str = ",".join(opts)
        key = f"{sku}:{opt_str}" if opt_str else str(sku)
        sub = round(float(r["unit_price"] or 0) * qty, 2)
        oa_total = round(oa_total + sub, 2)
        included_ids.append(r["id"])
        if key in lines_map:
            it = lines_map[key]
            it["qty"] += qty
            it["oa_total"] = round(it["oa_total"] + sub, 2)
            it["line"] = f"{key}x{it['qty']}"
            it["employees"].append(r["nickname"] or r["username"])
        else:
            lines_map[key] = {
                "key": key, "sku": str(sku), "options": opts, "line": f"{key}x{qty}",
                "qty": qty, "item": r["item"], "spec": r["spec"] or "标准",
                "unit_price": float(r["unit_price"] or 0), "oa_total": sub,
                "employees": [r["nickname"] or r["username"]],
            }
    lines = list(lines_map.values())
    if not lines:
        detail = "；".join(f"{a['nickname']} {a['item']}：{a['reason']}" for a in anomalies[:5])
        raise HTTPException(status_code=400, detail=f"没有可推送到美团的商品行：{detail or '全部异常'}")

    quote_err = ""
    quote_raw_obj = None
    try:
        from services import meituan_order
        quote_raw = meituan_order.quote(shop_id, [l["line"] for l in lines])
        if isinstance(quote_raw, dict):
            ex = quote_raw.get("exact")
            q = ex.get("quote") if isinstance(ex, dict) else None
            if quote_raw.get("app"):
                quote_err = "存在美团仅支持 App 下单的商品，需人工在美团 App 处理"
            if q:
                quote_raw_obj = {
                    "shop": q.get("shop") or shop_id, "name": q.get("name") or "",
                    "deliverTo": q.get("deliverTo") or "", "eta": q.get("eta") or "",
                    "delivery": q.get("delivery"), "packaging": q.get("packaging"),
                    "discount": q.get("discount"), "total": q.get("total"),
                    "warnings": q.get("warnings") or [], "lines": q.get("lines") or [],
                }
            elif not quote_err:
                quote_err = "美团报价未返回可用结算结果"
        else:
            quote_err = "美团报价返回格式异常"
    except Exception as e:
        quote_err = str(e)

    pay_total = round(float((quote_raw_obj or {}).get("total") or 0), 2)
    quote_payload = {
        "raw": quote_raw_obj, "total": pay_total,
        "error": quote_err, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    items_payload = {
        "lines": lines, "anomalies": anomalies,
        "included_order_ids": included_ids, "order_count": len(rows),
        "shop_name": (quote_raw_obj or {}).get("name") or "",
    }
    ij = json.dumps(items_payload, ensure_ascii=False)
    qj = json.dumps(quote_payload, ensure_ascii=False)
    if existing:
        batch_id = existing["id"]
        db.execute(text(
            "UPDATE oa_tea_order_batches SET shop_id=:s, status='已报价', approval_status=NULL, "
            "approval_instance_id=NULL, approver=NULL, approve_note=NULL, items_json=:ij, quote_json=:qj, "
            "oa_total=:oa, pay_total=:pt, error=:err, updated_at=NOW() WHERE id=:i"
        ), {"s": shop_id, "ij": ij, "qj": qj, "oa": oa_total, "pt": pay_total,
            "err": quote_err[:480] if quote_err else None, "i": batch_id})
    else:
        batch_no = "TEA" + datetime.now().strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:4]
        db.execute(text(
            "INSERT INTO oa_tea_order_batches (tenant_id, biz_date, brand, shop_id, batch_no, status, "
            "items_json, quote_json, oa_total, pay_total, error, created_by) "
            "VALUES (:t, :d, :b, :s, :no, '已报价', :ij, :qj, :oa, :pt, :err, :cb)"
        ), {"t": tenant, "d": day, "b": brand, "s": shop_id, "no": batch_no, "ij": ij, "qj": qj,
            "oa": oa_total, "pt": pay_total,
            "err": quote_err[:480] if quote_err else None, "cb": current_user.username})
        batch_id = int(db.execute(text("SELECT LAST_INSERT_ID()")).scalar())
    if included_ids:
        ids_sql = ",".join(str(int(i)) for i in included_ids)
        db.execute(text(
            f"UPDATE oa_tea_orders SET batch_id=:bid WHERE tenant_id=:t AND id IN ({ids_sql})"
        ), {"bid": batch_id, "t": tenant})
    db.commit()
    row = _tea_batch_get(db, batch_id, tenant)
    msg = "已生成美团报价预览"
    if quote_err:
        msg += f"（报价异常：{quote_err}）"
    else:
        msg += f"：美团预计实付 ¥{pay_total:.2f}（OA 预估 ¥{oa_total:.2f}）"
    if anomalies:
        msg += f"；{len(anomalies)} 行异常未纳入"
    return {"success": True, "data": _tea_batch_serialize(row), "message": msg}


@router.post("/tea-order-batches/{batch_id}/submit-approval")
def submit_tea_order_batch_approval(batch_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """提交财务审批；审批通过前不允许推送美团订单。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可提交下单审批")
    tenant = current_user.tenant_id
    row = _tea_batch_get(db, batch_id, tenant)
    if not row:
        raise HTTPException(status_code=404, detail="批次不存在")
    if row["status"] != "已报价":
        raise HTTPException(status_code=400, detail=f"当前批次状态为「{row['status']}」，仅「已报价」批次可提交财务审批")
    quote = json.loads(row["quote_json"] or "{}") if row["quote_json"] else {}
    if quote.get("error"):
        raise HTTPException(status_code=400, detail=f"美团报价存在异常，无法提交：{quote.get('error')}")
    pay_total = float(row["pay_total"] or 0)
    if pay_total <= 0:
        raise HTTPException(status_code=400, detail="美团报价金额无效，请重新生成预览")
    items = json.loads(row["items_json"] or "{}") if row["items_json"] else {}
    lines = items.get("lines") or []
    cups = sum(int(l.get("qty") or 0) for l in lines)
    anomalies = items.get("anomalies") or []
    shop_name = (items.get("shop_name") or "") or ((quote.get("raw") or {}).get("name") or "") or row["shop_id"]
    title = f"下午茶下单申请（{row['biz_date']} {row['brand']} 预计实付 ¥{pay_total:.2f}）"
    summary = (
        f"{row['biz_date']} {row['brand']}｜{shop_name}｜{len(lines)} 项 / {cups} 杯｜"
        f"OA 预估 ¥{float(row['oa_total'] or 0):.2f}｜美团实付预估 ¥{pay_total:.2f}"
        + (f"｜异常 {len(anomalies)} 行未纳入" if anomalies else "")
    )
    from services.approval_service import create_instance, notify_instance_approvers
    inst_id = create_instance(db, current_user, "tea_order", batch_id, title=title[:255], summary=summary[:500])
    notify_instance_approvers(db, inst_id)
    db.execute(text(
        "UPDATE oa_tea_order_batches SET status='审批中', approval_status='审批中', approval_instance_id=:inst, "
        "approver=NULL, approve_note=NULL, error=NULL, updated_at=NOW() WHERE id=:i"
    ), {"inst": inst_id, "i": batch_id})
    log_oa_action(db, current_user, "提交下午茶下单审批", target_type="tea_order_batch", target_id=batch_id,
                  target_name=f"{row['biz_date']} {row['brand']} ¥{pay_total:.2f}",
                  summary=f"提交下午茶下单申请财务审批（{len(lines)} 项 / {cups} 杯，美团实付预估 ¥{pay_total:.2f}）")
    db.commit()
    return {"success": True, "data": _tea_batch_serialize(_tea_batch_get(db, batch_id, tenant)),
            "message": "已提交财务审批，财务审核通过后才能推送美团订单"}


@router.post("/tea-order-batches/{batch_id}/withdraw-approval")
def withdraw_tea_order_batch_approval(batch_id: int, body: _TeaBatchAction = Body(default=None),
                                      db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    tenant = current_user.tenant_id
    row = _tea_batch_get(db, batch_id, tenant)
    if not row:
        raise HTTPException(status_code=404, detail="批次不存在")
    if row["status"] != "审批中":
        raise HTTPException(status_code=400, detail=f"当前批次状态为「{row['status']}」，无法撤回审批")
    inst = db.execute(text(
        "SELECT id FROM oa_approval_instances WHERE tenant_id=:t AND biz_type='tea_order' AND biz_id=:b "
        "AND status='审批中' ORDER BY id DESC LIMIT 1"
    ), {"t": tenant, "b": batch_id}).mappings().first()
    if not inst:
        raise HTTPException(status_code=400, detail="未找到审批中的审批实例")
    from services.approval_service import withdraw_instance
    withdraw_instance(db, inst["id"], current_user, (body.note if body else "") or "管理员撤回")
    return {"success": True, "data": _tea_batch_serialize(_tea_batch_get(db, batch_id, tenant)),
            "message": "已撤回财务审批，可修改后重新提交"}


@router.post("/tea-order-batches/{batch_id}/review")
def review_tea_order_batch(batch_id: int, body: _TeaBatchAction, db: Session = Depends(get_db),
                           current_user=Depends(get_current_user)):
    """财务/管理员审核下午茶下单申请。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅审批人可审核")
    if body.status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="无效的审批状态")
    note = (body.note or "").strip()
    if body.status == "已驳回" and not note:
        raise HTTPException(status_code=400, detail="驳回必须填写审批意见")
    tenant = current_user.tenant_id
    row = _tea_batch_get(db, batch_id, tenant)
    if not row:
        raise HTTPException(status_code=404, detail="批次不存在")
    if row["status"] != "审批中":
        raise HTTPException(status_code=400, detail=f"当前批次状态为「{row['status']}」，不可审批")
    from services.approval_service import review_via_approval
    review_via_approval(db, "tea_order", batch_id, current_user, body.status, note)
    return {"success": True, "data": _tea_batch_serialize(_tea_batch_get(db, batch_id, tenant)),
            "message": f"该下午茶下单申请{body.status}"}


@router.post("/tea-order-batches/{batch_id}/push-meituan")
def push_tea_order_batch_to_meituan(batch_id: int, db: Session = Depends(get_db),
                                    current_user=Depends(get_current_user)):
    """强校验财务审批已通过后，调用 meituan-cli order 生成未支付美团订单。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可推送美团订单")
    tenant = current_user.tenant_id
    row = _tea_batch_get(db, batch_id, tenant)
    if not row:
        raise HTTPException(status_code=404, detail="批次不存在")
    if row["order_id"]:
        raise HTTPException(status_code=400, detail=f"该批次已推送美团订单（{row['order_id']}），不可重复下单")
    if row["status"] != "已通过待推单":
        raise HTTPException(status_code=400, detail=f"仅财务审批通过的批次可推送美团订单（当前状态：{row['status']}）")
    inst = db.execute(text(
        "SELECT id, status FROM oa_approval_instances WHERE tenant_id=:t AND biz_type='tea_order' AND biz_id=:b "
        "ORDER BY id DESC LIMIT 1"
    ), {"t": tenant, "b": batch_id}).mappings().first()
    if not inst or inst["status"] != "已通过":
        raise HTTPException(status_code=403, detail="财务审批尚未通过，不能推送美团订单")
    if row["approval_instance_id"] and int(inst["id"]) != int(row["approval_instance_id"]):
        raise HTTPException(status_code=403, detail="审批实例与批次不匹配，不能推送美团订单")
    items = json.loads(row["items_json"] or "{}") if row["items_json"] else {}
    lines = [l["line"] for l in (items.get("lines") or []) if l.get("line")]
    if not lines:
        raise HTTPException(status_code=400, detail="批次内无可下单商品行")
    approved_total = round(float(row["pay_total"] or 0), 2)
    try:
        from services import meituan_order
        quote_raw = meituan_order.quote(row["shop_id"], lines)
        q = None
        if isinstance(quote_raw, dict):
            ex = quote_raw.get("exact")
            q = ex.get("quote") if isinstance(ex, dict) else None
            if quote_raw.get("app"):
                raise RuntimeError("存在美团仅支持 App 下单的商品，请调整后重新生成预览并提交审批")
        if not q:
            raise RuntimeError("美团报价未返回可用结算结果")
        new_total = round(float(q.get("total") or 0), 2)
        diff = abs(new_total - approved_total)
        if diff > max(5.0, approved_total * 0.02):
            raise RuntimeError(
                f"美团实付由审批金额 ¥{approved_total:.2f} 变为 ¥{new_total:.2f}，超出允许波动，"
                "请取消当前批次后重新生成报价并重新提交财务审批"
            )
        out = meituan_order.place_order(row["shop_id"], lines, new_total, note=f"下午茶批次 {row['batch_no']}")
        order_id = str((out or {}).get("orderId") or "")
        if not order_id:
            raise RuntimeError("美团未返回订单号")
    except Exception as e:
        db.execute(text("UPDATE oa_tea_order_batches SET error=:err, updated_at=NOW() WHERE id=:i"),
                   {"err": str(e)[:480], "i": batch_id})
        db.commit()
        raise HTTPException(status_code=502, detail=str(e))
    quote_snapshot = json.loads(row["quote_json"] or "{}") if row["quote_json"] else {}
    quote_snapshot["pushed_quote"] = {
        "total": new_total, "delivery": q.get("delivery"), "packaging": q.get("packaging"),
        "discount": q.get("discount"), "eta": q.get("eta"), "warnings": q.get("warnings") or [],
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    db.execute(text(
        "UPDATE oa_tea_order_batches SET order_id=:oid, status='已下单待支付', pay_total=:pt, "
        "quote_json=:qj, error=NULL, updated_at=NOW() WHERE id=:i"
    ), {"oid": order_id, "pt": new_total, "qj": json.dumps(quote_snapshot, ensure_ascii=False), "i": batch_id})
    db.execute(text(
        "UPDATE oa_tea_orders SET meituan_order_id=:oid WHERE tenant_id=:t AND batch_id=:b"
    ), {"oid": order_id, "t": tenant, "b": batch_id})
    log_oa_action(db, current_user, "推送美团订单", target_type="tea_order_batch", target_id=batch_id,
                  target_name=f"{row['biz_date']} {row['brand']}",
                  summary=f"财务审批通过后推送美团订单 {order_id}，预计实付 ¥{new_total:.2f}")
    db.commit()
    return {"success": True, "data": _tea_batch_serialize(_tea_batch_get(db, batch_id, tenant)),
            "message": f"已生成美团订单 {order_id}（未支付），请获取支付码后由管理员在手机美团支付"}


@router.post("/tea-order-batches/{batch_id}/pay-link")
def get_tea_order_batch_pay_link(batch_id: int, db: Session = Depends(get_db),
                                 current_user=Depends(get_current_user)):
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可获取支付码")
    tenant = current_user.tenant_id
    row = _tea_batch_get(db, batch_id, tenant)
    if not row:
        raise HTTPException(status_code=404, detail="批次不存在")
    if not row["order_id"]:
        raise HTTPException(status_code=400, detail="请先推送美团订单")
    if row["status"] != "已下单待支付":
        raise HTTPException(status_code=400, detail=f"当前批次状态为「{row['status']}」，不可获取支付码")
    try:
        from services import meituan_order
        url = meituan_order.pay_link(row["order_id"])
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))
    if not url:
        raise HTTPException(status_code=502, detail="美团未返回支付链接")
    db.execute(text("UPDATE oa_tea_order_batches SET pay_url=:u, updated_at=NOW() WHERE id=:i"),
               {"u": url[:1000], "i": batch_id})
    db.commit()
    return {"success": True,
            "data": {"pay_url": url, "order_id": row["order_id"], "pay_total": float(row["pay_total"] or 0)},
            "message": "已生成美团收银台支付链接，请用手机打开或美团 App 完成支付"}


@router.post("/tea-order-batches/{batch_id}/confirm-paid")
def confirm_tea_order_batch_paid(batch_id: int, body: _TeaBatchPaid = Body(default=None),
                                 db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可确认支付")
    tenant = current_user.tenant_id
    row = _tea_batch_get(db, batch_id, tenant)
    if not row:
        raise HTTPException(status_code=404, detail="批次不存在")
    if row["status"] == "已完成":
        raise HTTPException(status_code=400, detail="该批次已完成，无需重复确认")
    if row["status"] != "已下单待支付":
        raise HTTPException(status_code=400, detail=f"当前批次状态为「{row['status']}」，不可确认支付")
    paid = None
    if body and body.paid_amount is not None:
        try:
            paid = round(float(body.paid_amount), 2)
        except (TypeError, ValueError):
            paid = None
    if not paid or paid <= 0:
        paid = round(float(row["pay_total"] or 0), 2)
    db.execute(text(
        "UPDATE oa_tea_order_batches SET status='已完成', paid_amount=:pa, paid_at=NOW(), updated_at=NOW() WHERE id=:i"
    ), {"pa": paid, "i": batch_id})
    db.execute(text(
        "UPDATE oa_tea_orders SET status='已完成' WHERE tenant_id=:t AND batch_id=:b AND status='已下单'"
    ), {"t": tenant, "b": batch_id})
    log_oa_action(db, current_user, "确认下午茶美团订单已支付", target_type="tea_order_batch", target_id=batch_id,
                  target_name=f"{row['biz_date']} {row['brand']}",
                  summary=f"确认批次 {row['batch_no']} 美团订单 {row['order_id']} 已支付，实付 ¥{paid:.2f}")
    db.commit()
    return {"success": True, "data": _tea_batch_serialize(_tea_batch_get(db, batch_id, tenant)),
            "message": f"已确认支付（实付 ¥{paid:.2f}），该批次已完成"}


@router.post("/tea-order-batches/{batch_id}/cancel")
def cancel_tea_order_batch(batch_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可取消批次")
    tenant = current_user.tenant_id
    row = _tea_batch_get(db, batch_id, tenant)
    if not row:
        raise HTTPException(status_code=404, detail="批次不存在")
    if row["status"] in ("审批中",):
        raise HTTPException(status_code=400, detail="审批中的批次请先撤回审批再取消")
    if row["status"] in ("已完成", "已取消"):
        raise HTTPException(status_code=400, detail=f"当前批次状态为「{row['status']}」，不可取消")
    if row["order_id"]:
        try:
            from services import meituan_order
            meituan_order.cancel_order(row["order_id"])
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"取消美团订单失败：{e}（若已支付请勿重复操作）")
    db.execute(text("UPDATE oa_tea_order_batches SET status='已取消', updated_at=NOW() WHERE id=:i"), {"i": batch_id})
    db.execute(text("UPDATE oa_tea_orders SET batch_id=NULL WHERE tenant_id=:t AND batch_id=:b"),
               {"t": tenant, "b": batch_id})
    log_oa_action(db, current_user, "取消下午茶下单批次", target_type="tea_order_batch", target_id=batch_id,
                  target_name=f"{row['biz_date']} {row['brand']}",
                  summary=f"取消批次 {row['batch_no']}（状态：{row['status']}）")
    db.commit()
    return {"success": True, "data": _tea_batch_serialize(_tea_batch_get(db, batch_id, tenant)),
            "message": "已取消该批次，相关订单已释放可重新汇总"}


# ==================== 奶茶菜单 ====================

_TEA_MENU_DDL = """
CREATE TABLE IF NOT EXISTS oa_tea_menus (
  id INT AUTO_INCREMENT PRIMARY KEY,
  brand VARCHAR(50) NOT NULL COMMENT '品牌',
  item VARCHAR(100) NOT NULL COMMENT '饮品名',
  price DECIMAL(10,2) NOT NULL DEFAULT 0,
  descr VARCHAR(200) NULL COMMENT '描述',
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_tea_menu (brand, item)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='奶茶菜单（AI每周更新）'
"""

try:
    with engine.connect() as _conn:
        _conn.execute(text(_TEA_MENU_DDL))
        _conn.execute(text("ALTER TABLE oa_tea_menus ADD COLUMN source VARCHAR(10) NOT NULL DEFAULT 'ai' COMMENT '来源: ai=AI参考 real=抓包校准 meituan=美团实时'"))
        _conn.commit()
except Exception as _e:
    if "1060" not in str(_e):
        print("创建 oa_tea_menus 表失败: ", _e)

# 美团实时菜单扩展列（meituan-cli 同步写入；历史 AI/抓包数据这些列为空）
_TEA_MENU_EXTRA_COLS = (
    "ADD COLUMN sku_id VARCHAR(40) NULL COMMENT '美团SKU ID'",
    "ADD COLUMN spu_id VARCHAR(40) NULL COMMENT '美团SPU ID'",
    "ADD COLUMN category VARCHAR(50) NULL COMMENT '美团菜单分类'",
    "ADD COLUMN picture VARCHAR(500) NULL COMMENT '商品图片URL'",
    "ADD COLUMN groups_json TEXT NULL COMMENT '规格组JSON（份量/温度/甜度等）'",
    "ADD COLUMN sold_out TINYINT NOT NULL DEFAULT 0 COMMENT '是否售罄'",
    "ADD COLUMN app_only TINYINT NOT NULL DEFAULT 0 COMMENT '需美团App下单'",
    "ADD COLUMN shop_id VARCHAR(64) NULL COMMENT '美团门店ID'",
)
for _col_sql in _TEA_MENU_EXTRA_COLS:
    try:
        with engine.connect() as _conn:
            _conn.execute(text(f"ALTER TABLE oa_tea_menus {_col_sql}"))
            _conn.commit()
    except Exception as _e:
        if "1060" not in str(_e):
            print("扩展 oa_tea_menus 列失败: ", _e)

# 下午茶品牌 → 美团门店绑定（每日定时同步的配置来源；成功同步后自动写入/更新）
_TEA_SHOP_DDL = """
CREATE TABLE IF NOT EXISTS oa_tea_brand_shops (
  id INT AUTO_INCREMENT PRIMARY KEY,
  brand VARCHAR(50) NOT NULL COMMENT '下午茶品牌',
  shop_id VARCHAR(64) NOT NULL COMMENT '美团门店 poi_id_str',
  shop_name VARCHAR(120) NULL COMMENT '美团门店名称',
  is_active TINYINT NOT NULL DEFAULT 1 COMMENT '是否参与每日同步',
  last_sync_status VARCHAR(20) NULL COMMENT '最近同步结果 success/failed',
  last_sync_message VARCHAR(255) NULL COMMENT '最近同步说明/错误',
  last_sync_at DATETIME NULL COMMENT '最近同步时间',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_tea_shop_brand (brand)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='下午茶品牌→美团门店绑定'
"""

try:
    with engine.begin() as _conn:
        _conn.execute(text(_TEA_SHOP_DDL))
        _conn.execute(text(
            "INSERT IGNORE INTO oa_tea_brand_shops (brand, shop_id) "
            "VALUES ('霸王茶姬', 'Ov9cVIkLSxReiMkgBgeQyQI')"
        ))
except Exception as _e:
    print("创建 oa_tea_brand_shops 表失败: ", _e)

# 下午茶统一下单批次（日期+品牌）；经财务审批通过后才可推送美团订单
_TEA_BATCH_DDL = """
CREATE TABLE IF NOT EXISTS oa_tea_order_batches (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  biz_date DATE NOT NULL COMMENT '业务日期',
  brand VARCHAR(50) NOT NULL COMMENT '品牌',
  shop_id VARCHAR(64) NOT NULL COMMENT '美团门店ID',
  batch_no VARCHAR(40) NOT NULL COMMENT '批次号',
  status VARCHAR(20) NOT NULL DEFAULT '已报价' COMMENT '已报价/审批中/已通过待推单/已驳回/已下单待支付/已完成/已取消',
  approval_status VARCHAR(20) NULL COMMENT '审批状态',
  approval_instance_id INT NULL COMMENT '审批实例ID',
  approver VARCHAR(100) NULL COMMENT '审批人',
  approve_note VARCHAR(255) NULL COMMENT '审批意见',
  items_json LONGTEXT NULL COMMENT '下单商品行与异常行',
  quote_json LONGTEXT NULL COMMENT '美团报价快照',
  oa_total DECIMAL(10,2) NOT NULL DEFAULT 0 COMMENT 'OA预估合计',
  pay_total DECIMAL(10,2) NOT NULL DEFAULT 0 COMMENT '美团实付预估',
  order_id VARCHAR(64) NULL COMMENT '美团订单号',
  pay_url VARCHAR(1000) NULL COMMENT '美团收银台支付链接',
  paid_amount DECIMAL(10,2) NULL COMMENT '确认实付金额',
  paid_at DATETIME NULL COMMENT '确认支付时间',
  error VARCHAR(500) NULL COMMENT '最近错误',
  created_by VARCHAR(100) NOT NULL COMMENT '提交管理员',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_tea_batch_no (batch_no),
  KEY idx_tea_batch_date (tenant_id, biz_date, brand)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='下午茶统一下单批次（财务审批后才可推美团）'
"""

try:
    with engine.begin() as _conn:
        _conn.execute(text(_TEA_BATCH_DDL))
except Exception as _e:
    print("创建 oa_tea_order_batches 表失败: ", _e)

# 美团账号设置（手机号 + 验证码转发器），用于自动登录 meituan-cli
_MEITUAN_ACCOUNT_DDL = """
CREATE TABLE IF NOT EXISTS oa_meituan_account (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  phone VARCHAR(50) NOT NULL DEFAULT '' COMMENT '美团登录手机号',
  forwarder_id INT NULL COMMENT '使用的验证码转发器ID',
  forwarder_name VARCHAR(100) NULL COMMENT '转发器名称冗余',
  platform_keyword VARCHAR(50) NOT NULL DEFAULT '美团' COMMENT '短信平台过滤关键词',
  last_status VARCHAR(20) NULL COMMENT '最近登录结果 success/failed',
  last_message VARCHAR(500) NULL COMMENT '最近登录说明/错误',
  last_login_at DATETIME NULL COMMENT '最近成功登录时间',
  updated_by VARCHAR(100) NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_meituan_account_tenant (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='美团账号设置（自动登录）'
"""

try:
    with engine.begin() as _conn:
        _conn.execute(text(_MEITUAN_ACCOUNT_DDL))
except Exception as _e:
    print("创建 oa_meituan_account 表失败: ", _e)

TEA_BRAND_ALL = ("霸王茶姬", "喜茶", "奈雪的茶", "古茗", "瑞幸咖啡", "茉莉奶白")

DEFAULT_TEA_MENUS = [
    {"brand": "霸王茶姬", "items": [
        {"name": "伯牙绝弦", "price": 17, "desc": "茉莉雪芽·鲜牛乳"},
        {"name": "桂馥兰香", "price": 16, "desc": "桂花乌龙·鲜牛乳"},
        {"name": "青青糯山", "price": 16, "desc": "糯米香普洱·鲜牛乳"},
        {"name": "万里木兰", "price": 17, "desc": "茉莉花茶·鲜牛乳"},
        {"name": "醒时春山", "price": 16, "desc": "茉莉绿茶·鲜牛乳"},
        {"name": "熊猫不走", "price": 18, "desc": "茉莉花茶·奶盖"},
        {"name": "花田乌龙", "price": 15, "desc": "乌龙茶·鲜牛乳"},
        {"name": "春日桃花", "price": 16, "desc": "桃花乌龙·鲜牛乳"},
    ]},
    {"brand": "喜茶", "items": [
        {"name": "多肉葡萄", "price": 29, "desc": "芝士奶盖·葡萄果肉"},
        {"name": "芝芝莓莓", "price": 27, "desc": "草莓·芝士奶盖"},
        {"name": "烤黑糖波波牛乳", "price": 19, "desc": "黑糖珍珠·鲜牛乳"},
        {"name": "多肉芒芒甘露", "price": 26, "desc": "芒果·西柚粒"},
        {"name": "轻乳茶·茉莉初雪", "price": 15, "desc": "茉莉绿茶·轻乳"},
        {"name": "满杯红柚", "price": 24, "desc": "红柚果粒·绿茶"},
        {"name": "多肉杨梅", "price": 25, "desc": "杨梅鲜果·绿茶"},
        {"name": "芝芝桃桃", "price": 27, "desc": "水蜜桃·芝士奶盖"},
    ]},
    {"brand": "奈雪的茶", "items": [
        {"name": "霸气玉油柑", "price": 25, "desc": "油柑鲜榨"},
        {"name": "霸气葡萄", "price": 25, "desc": "葡萄·茉莉初雪"},
        {"name": "茉莉初雪·轻乳茶", "price": 15, "desc": "茉莉·轻乳"},
        {"name": "霸气橙子", "price": 22, "desc": "鲜橙果茶"},
        {"name": "生椰焦糖咖啡", "price": 21, "desc": "生椰·焦糖"},
        {"name": "鸭屎香宝藏茶", "price": 22, "desc": "单丛茶·奶油顶"},
        {"name": "霸气车厘子", "price": 29, "desc": "车厘子·奶油顶"},
        {"name": "茉莉知春·轻乳茶", "price": 15, "desc": "茉莉绿茶·轻乳"},
    ]},
    {"brand": "古茗", "items": [
        {"name": "超A芝士葡萄", "price": 16, "desc": "芝士·葡萄"},
        {"name": "桂花乌龙奶茶", "price": 12, "desc": "桂花乌龙·牛乳"},
        {"name": "烤黑糖珍珠奶茶", "price": 13, "desc": "黑糖·珍珠"},
        {"name": "茉莉奶绿", "price": 11, "desc": "茉莉绿茶·奶"},
        {"name": "多肉杨梅", "price": 15, "desc": "杨梅鲜果"},
        {"name": "椰椰芒芒", "price": 15, "desc": "椰乳·芒果"},
        {"name": "轻乳茶·茉莉云雾", "price": 12, "desc": "茉莉·轻乳"},
        {"name": "板栗坚果奶茶", "price": 14, "desc": "板栗·坚果碎"},
    ]},
]


def _seed_tea_menus_if_empty():
    """菜单表为空时写入内置兜底菜单"""
    try:
        from database.database import engine as _engine
        with _engine.connect() as conn:
            cnt = conn.execute(text("SELECT COUNT(*) FROM oa_tea_menus")).scalar()
            if not cnt:
                for b in DEFAULT_TEA_MENUS:
                    for it in b["items"]:
                        conn.execute(text(
                            "INSERT IGNORE INTO oa_tea_menus (brand, item, price, descr) VALUES (:b, :i, :p, :d)"
                        ), {"b": b["brand"], "i": it["name"], "p": it["price"], "d": it["desc"]})
                conn.commit()
    except Exception as _e2:
        print("初始化奶茶菜单失败: ", _e2)


_seed_tea_menus_if_empty()


@router.get("/tea-menus")
def get_tea_menus(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    rows = db.execute(text(
        "SELECT brand, item, price, descr, source, updated_at, sku_id, spu_id, category, picture, "
        "groups_json, sold_out, app_only, shop_id FROM oa_tea_menus ORDER BY brand, id"
    )).mappings().all()
    menus, sources, latest, shops = {}, {}, {}, {}
    for r in rows:
        brand = r["brand"]
        try:
            groups = json.loads(r["groups_json"]) if r["groups_json"] else []
        except Exception:
            groups = []
        menus.setdefault(brand, []).append({
            "name": r["item"], "price": float(r["price"] or 0), "desc": r["descr"] or "",
            "sku_id": r["sku_id"] or "", "spu_id": r["spu_id"] or "",
            "category": r["category"] or "", "picture": r["picture"] or "",
            "groups": groups if isinstance(groups, list) else [],
            "sold_out": bool(r["sold_out"]), "app_only": bool(r["app_only"]),
        })
        sources[brand] = r["source"] or "ai"
        latest[brand] = str(r["updated_at"]) if r["updated_at"] else None
        if r["shop_id"]:
            shops[brand] = r["shop_id"]
    return {"success": True, "data": {
        "menus": menus, "sources": sources, "updated_at": latest, "shops": shops,
    }}


def refresh_tea_menus_ai() -> dict:
    """调用 AI 获取最新代表性菜单并整体替换（每周定时 + 管理员手动触发）

    后续如抓包拿到真实小程序菜单 JSON，可按品牌单独替换入库：
    oa_tea_menus 以 brand 为唯一键（uk_tea_menu），逐品牌覆盖即可。
    """
    from services.chat_service import client
    from config import get_settings
    settings = get_settings()
    if not client:
        return {"success": False, "message": "AI 未配置，跳过更新"}

    def _ask(batch_brands):
        prompt = (
            "请给出以下中国主流奶茶/咖啡品牌当前线下门店在售的完整代表性菜单："
            + "、".join(batch_brands)
            + "。要求：1) 每个品牌 12-15 款，覆盖全部品类（招牌奶茶、轻乳茶、果茶、咖啡、酸奶、小料特调等）；"
            "2) 价格为人民币单杯参考价（元），取中杯常规价；3) 描述一句话点出核心原料；"
            "4) 只收录确实在售的常见饮品，不要编造不存在的品类。"
            '严格输出 JSON（不要任何其他文字）：{"menus":[{"brand":"品牌名","items":[{"name":"饮品名","price":17,"desc":"茉莉雪芽·鲜牛乳"}]}]}'
        )
        resp = client.chat.completions.create(
            model=settings.OPENAI_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3, timeout=120, max_tokens=8000,
        )
        content = resp.choices[0].message.content.strip()
        if "```" in content:
            parts = content.split("```")
            content = parts[1] if len(parts) > 1 else content
            content = content.lstrip("json").strip()
        data = json.loads(content)
        return data.get("menus") or []

    try:
        from database.database import engine as _engine
        with _engine.connect() as conn:
            r = conn.execute(text("SELECT DISTINCT brand FROM oa_tea_menus WHERE source = 'real'")).fetchall()
            calibrated = {row[0] for row in r}
        brands_to_update = [b for b in TEA_BRAND_ALL if b not in calibrated]
        menus = {}
        failed_batches = 0
        batch_size = 3
        for i in range(0, len(brands_to_update), batch_size):
            batch = brands_to_update[i:i + batch_size]
            try:
                batch_menus = _ask(batch)
                for m in batch_menus:
                    brand = str(m.get("brand") or "")[:50]
                    if not brand:
                        continue
                    items = []
                    for it in (m.get("items") or []):
                        nm = str(it.get("name") or "")[:100]
                        if not nm:
                            continue
                        items.append({"name": nm, "price": round(float(it.get("price") or 0), 2),
                                      "desc": str(it.get("desc") or "")[:200]})
                    menus[brand] = items
            except Exception as e:
                print("奶茶菜单批次 ", batch, " 更新失败: ", e)
                failed_batches += 1
        if not menus:
            return {"success": False, "message": "AI 更新失败，保持现有菜单"}
        with _engine.begin() as conn:
            for brand, its in menus.items():
                conn.execute(text("DELETE FROM oa_tea_menus WHERE brand = :b"), {"b": brand})
                for it in its:
                    conn.execute(text(
                        "INSERT IGNORE INTO oa_tea_menus (brand, item, price, descr, source) VALUES (:b, :i, :p, :d, 'ai')"
                    ), {"b": brand, "i": it["name"], "p": it["price"], "d": it["desc"]})
        n_items = sum(len(v) for v in menus.values())
        msg = f"菜单已更新（{len(menus)} 个品牌 / {n_items} 款饮品）"
        if calibrated:
            msg += "，已跳过校准品牌：" + "、".join(sorted(calibrated))
        if failed_batches:
            msg += f"，{failed_batches} 个批次失败可重试"
        return {"success": True, "message": msg}
    except Exception as _e3:
        print("AI 菜单更新失败: ", _e3)
        return {"success": False, "message": "AI 更新失败，保持现有菜单"}


@router.post("/tea-menus/refresh")
def refresh_tea_menus(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可更新菜单")
    return refresh_tea_menus_ai()


# 下午茶品牌 → 默认美团门店 ID（oa_tea_brand_shops 无记录时兜底；后续扩展到更多品牌时在此追加）
_TEA_MEITUAN_DEFAULT_SHOPS = {
    "霸王茶姬": "Ov9cVIkLSxReiMkgBgeQyQI",
}


class _TeaMeituanSync(_BaseModel):
    brand: str = ""
    shop_id: str = ""


@router.post("/tea-menus/sync-meituan")
def sync_meituan_tea_menu(body: _TeaMeituanSync = Body(default=None),
                          current_user=Depends(get_current_user)):
    """管理员用 meituan-cli 同步美团真实菜单。

    - 指定 brand（可附带门店链接/ID shop_id）→ 同步该品牌并（成功后）绑定门店；
    - 不传 brand → 同步 oa_tea_brand_shops 中全部启用品牌（每日定时任务同款逻辑）。
    """
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可同步美团菜单")
    from services.meituan_menu import (
        get_brand_shop_id, resolve_shop_ref, sync_all_brand_menus, sync_brand_menu,
    )
    brand = ((body.brand if body else "") or "").strip()[:50]
    raw_shop = ((body.shop_id if body else "") or "").strip()
    if not brand:
        results = sync_all_brand_menus()
        ok = sum(1 for r in results if r.get("success"))
        if not results:
            return {"success": False, "data": {"results": []},
                    "message": "尚无已绑定的下午茶品牌门店，请先绑定门店链接/ID"}
        return {
            "success": ok > 0,
            "data": {"results": results},
            "message": f"美团菜单同步完成：成功 {ok}/{len(results)} 个品牌",
        }
    shop_id = resolve_shop_ref(raw_shop) if raw_shop else ""
    if raw_shop and not shop_id:
        raise HTTPException(status_code=400, detail="未能从门店链接/短链中解析出门店 ID，请检查链接")
    if not shop_id:
        shop_id = get_brand_shop_id(brand) or _TEA_MEITUAN_DEFAULT_SHOPS.get(brand, "")
    if not shop_id:
        raise HTTPException(status_code=400, detail=f"品牌「{brand}」尚未绑定美团门店，请粘贴门店链接或门店 ID")
    try:
        result = sync_brand_menu(brand, shop_id)
    except Exception as _e:
        raise HTTPException(status_code=502, detail=str(_e))
    return {
        "success": True,
        "data": result,
        "message": f"美团菜单已同步：{brand} · {result.get('shop_name') or shop_id}"
                   f"（{result.get('items')} 款 / {result.get('categories')} 个分类）",
    }


class _TeaShopDiscover(_BaseModel):
    brand: str = ""


@router.post("/tea-menus/shops/discover")
def discover_meituan_tea_shop(body: _TeaShopDiscover = Body(default=None),
                              current_user=Depends(get_current_user)):
    """管理员按当前配送地址搜索品牌门店（meituan-cli search），绑定并同步菜单。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    brand = ((body.brand if body else "") or "").strip()[:50]
    if not brand:
        raise HTTPException(status_code=400, detail="请先选择品牌")
    from services.meituan_menu import discover_brand_shop_by_address, sync_brand_menu
    try:
        shop = discover_brand_shop_by_address(brand)
        result = sync_brand_menu(brand, shop["shop_id"])
    except Exception as _e:
        raise HTTPException(status_code=502, detail=str(_e))
    return {
        "success": True,
        "data": {**result, "match": shop},
        "message": f"已按地址匹配门店：{shop.get('shop_name') or result.get('shop_name') or shop['shop_id']}"
                   f"（{result.get('items')} 款）",
    }


class _TeaShopLinkItem(_BaseModel):
    brand: str = ""
    link: str = ""


class _TeaShopBindBatch(_BaseModel):
    items: list[_TeaShopLinkItem] = []


@router.post("/tea-menus/shops/bind-links")
def bind_meituan_tea_shops(body: _TeaShopBindBatch = Body(default=None),
                           current_user=Depends(get_current_user)):
    """管理员批量粘贴美团分享链接（支持 dpurl.cn 短链 / 门店链接 / 纯门店 ID）绑定并同步菜单。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    from services.meituan_menu import resolve_shop_ref, sync_brand_menu
    items = (body.items if body else []) or []
    results = []
    for it in items:
        brand = (it.brand or "").strip()[:50]
        ref = (it.link or "").strip()
        if not brand or not ref:
            results.append({"brand": brand, "success": False, "error": "品牌或链接为空"})
            continue
        try:
            shop_id = resolve_shop_ref(ref)
            if not shop_id:
                raise RuntimeError("未能从链接解析出门店 ID")
            res = sync_brand_menu(brand, shop_id)
            results.append({"brand": brand, "success": True, **res})
        except Exception as _e:
            results.append({"brand": brand, "success": False, "error": str(_e)})
    ok = sum(1 for r in results if r.get("success"))
    return {
        "success": ok > 0,
        "data": {"results": results},
        "message": f"批量绑定同步完成：成功 {ok}/{len(results)} 个品牌",
    }


class _MeituanAccountReq(_BaseModel):
    phone: str = ""
    forwarder_id: int | None = None
    platform_keyword: str = "美团"


def _meituan_account_query(db: Session, tenant_id: int):
    return db.execute(text(
        "SELECT id, tenant_id, phone, forwarder_id, forwarder_name, platform_keyword, last_status, last_message, "
        "last_login_at, updated_by, updated_at FROM oa_meituan_account WHERE tenant_id=:t"
    ), {"t": tenant_id}).mappings().first()


def _meituan_account_serialize(r) -> dict | None:
    if not r:
        return None
    d = {k: r[k] for k in r.keys()}
    for k in ("last_login_at", "updated_at"):
        if d.get(k) is not None:
            d[k] = str(d[k])
    return d


@router.get("/tea-menus/meituan-account")
def get_meituan_account(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """获取美团账号设置与可选验证码转发器手机号列表。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可查看美团账号设置")
    cfg = _meituan_account_query(db, current_user.tenant_id)
    fws = db.execute(text(
        "SELECT id, name, phone, enabled, remark FROM oa_sms_forwarders "
        "WHERE tenant_id=:t AND deleted_at IS NULL ORDER BY id"
    ), {"t": current_user.tenant_id}).mappings().all()
    forwarders = [{
        "id": f["id"], "name": f["name"], "phone": f["phone"] or "",
        "enabled": bool(f["enabled"]), "remark": f["remark"] or "",
    } for f in fws]
    from services.meituan_login import session_exists
    return {"success": True, "data": {
        "config": _meituan_account_serialize(cfg),
        "forwarders": forwarders,
        "session_exists": session_exists(),
    }}


@router.put("/tea-menus/meituan-account")
def save_meituan_account(body: _MeituanAccountReq, db: Session = Depends(get_db),
                         current_user=Depends(get_current_user)):
    """保存美团账号（选择验证码转发器里的手机号或手填手机号）。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可保存美团账号设置")
    phone = (body.phone or "").strip()[:50]
    fw = None
    if body.forwarder_id:
        fw = db.execute(text(
            "SELECT id, name, phone, enabled FROM oa_sms_forwarders "
            "WHERE id=:i AND tenant_id=:t AND deleted_at IS NULL"
        ), {"i": int(body.forwarder_id), "t": current_user.tenant_id}).mappings().first()
        if not fw:
            raise HTTPException(status_code=404, detail="验证码转发器不存在")
        if not fw["enabled"]:
            raise HTTPException(status_code=400, detail="所选验证码转发器已停用")
        if not phone:
            phone = (fw["phone"] or "").strip()
    if not phone:
        raise HTTPException(status_code=400, detail="请选择验证码转发器手机号或填写美团登录手机号")
    platform = (body.platform_keyword or "美团").strip()[:50] or "美团"
    db.execute(text(
        "INSERT INTO oa_meituan_account (tenant_id, phone, forwarder_id, forwarder_name, platform_keyword, updated_by) "
        "VALUES (:t, :p, :fid, :fn, :pf, :ub) "
        "ON DUPLICATE KEY UPDATE phone=VALUES(phone), forwarder_id=VALUES(forwarder_id), "
        "forwarder_name=VALUES(forwarder_name), platform_keyword=VALUES(platform_keyword), "
        "updated_by=VALUES(updated_by), updated_at=NOW()"
    ), {"t": current_user.tenant_id, "p": phone, "fid": fw["id"] if fw else None,
        "fn": (fw["name"] if fw else "") or None, "pf": platform, "ub": current_user.username})
    db.commit()
    cfg = _meituan_account_query(db, current_user.tenant_id)
    log_oa_action(db, current_user, "保存美团账号设置", target_type="meituan_account",
                  target_name=phone, summary=f"设置美团账号手机号 {phone}，使用转发器：{(fw['name'] if fw else '未选择')}")
    db.commit()
    return {"success": True, "data": {"config": _meituan_account_serialize(cfg)}, "message": "美团账号设置已保存"}


@router.post("/tea-menus/meituan-account/login")
def login_meituan_account(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """按已配置的手机号与验证码转发器自动登录美团（写入 meituan-cli session）。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可触发美团账号登录")
    cfg = _meituan_account_query(db, current_user.tenant_id)
    if not cfg:
        raise HTTPException(status_code=400, detail="请先保存美团账号设置（选择验证码转发器手机号）")
    phone = (cfg["phone"] or "").strip()
    if not phone:
        raise HTTPException(status_code=400, detail="美团账号未配置手机号")
    fw = None
    if cfg["forwarder_id"]:
        fw = db.execute(text(
            "SELECT id, name, phone, token, enabled FROM oa_sms_forwarders "
            "WHERE id=:i AND tenant_id=:t AND deleted_at IS NULL"
        ), {"i": cfg["forwarder_id"], "t": current_user.tenant_id}).mappings().first()
        if fw and not fw["enabled"]:
            raise HTTPException(status_code=400, detail="验证码转发器已停用，无法获取验证码")
    if not fw:
        fw = db.execute(text(
            "SELECT id, name, phone, token, enabled FROM oa_sms_forwarders "
            "WHERE tenant_id=:t AND deleted_at IS NULL AND enabled=1 ORDER BY id LIMIT 1"
        ), {"t": current_user.tenant_id}).mappings().first()
        if not fw:
            raise HTTPException(status_code=400, detail="未找到启用的验证码转发器，请先在验证码中心配置转发器")
    try:
        from services.meituan_login import auto_login
        res = auto_login(phone, fw["token"], cfg["platform_keyword"] or "美团")
    except Exception as e:
        db.execute(text(
            "UPDATE oa_meituan_account SET last_status='failed', last_message=:m, updated_by=:ub WHERE tenant_id=:t"
        ), {"m": str(e)[:480], "ub": current_user.username, "t": current_user.tenant_id})
        db.commit()
        raise HTTPException(status_code=502, detail=str(e))
    db.execute(text(
        "UPDATE oa_meituan_account SET last_status='success', last_message=:m, last_login_at=NOW(), updated_by=:ub "
        "WHERE tenant_id=:t"
    ), {"m": (res.get("message") or "登录成功")[:480], "ub": current_user.username, "t": current_user.tenant_id})
    db.commit()
    log_oa_action(db, current_user, "美团账号自动登录", target_type="meituan_account",
                  target_name=phone, summary=f"美团账号 {phone} 自动登录成功（转发器：{fw['name']}）")
    db.commit()
    return {"success": True,
            "data": {"config": _meituan_account_serialize(_meituan_account_query(db, current_user.tenant_id))},
            "message": res.get("message") or "美团账号自动登录成功"}


@router.get("/tea-menus/shops")
def get_meituan_tea_shops(db: Session = Depends(get_db),
                          current_user=Depends(get_current_user)):
    """管理员查看下午茶品牌→美团门店绑定与最近同步状态。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可查看门店绑定")
    from services.meituan_menu import list_brand_shops
    return {"success": True, "data": list_brand_shops()}


class _TeaMenuImport(_BaseModel):
    brand: str = ""
    items: list = []
    url: str = ""
    raw: str = ""


def _parse_curl(raw: str):
    """解析「Copy as cURL」命令 → (method, url, headers, body)"""
    import shlex
    s = raw.strip()
    for nl in ("\\\r\n", "\\\n", "^\r\n", "^\n"):
        s = s.replace(nl, " ")
    try:
        tokens = shlex.split(s, posix=True)
    except ValueError:
        tokens = s.split()
    url, method, headers, body = "", "", {}, ""
    i, n = 1, len(tokens)
    while i < n:
        t = tokens[i]
        if t in ("-H", "--header") and i + 1 < n:
            k, _, v = tokens[i + 1].partition(":")
            k = k.strip()
            if k and k.lower() not in ("content-length", "accept-encoding", "connection"):
                headers[k] = v.strip()
            i += 2
            continue
        if t in ("-X", "--request") and i + 1 < n:
            method = tokens[i + 1].upper()
            i += 2
            continue
        if t in ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii") and i + 1 < n:
            body = tokens[i + 1]
            i += 2
            continue
        if t in ("-b", "--cookie") and i + 1 < n:
            headers["Cookie"] = tokens[i + 1]
            i += 2
            continue
        if t in ("-A", "--user-agent") and i + 1 < n:
            headers["User-Agent"] = tokens[i + 1]
            i += 2
            continue
        if t in ("--url",) and i + 1 < n:
            url = tokens[i + 1]
            i += 2
            continue
        if t.startswith("http://") or t.startswith("https://"):
            url = t
        i += 1
    if not url:
        raise ValueError("cURL 中未找到 URL")
    if not method:
        method = "POST" if body else "GET"
    return method, url, headers, body


def _parse_raw_http(raw: str):
    """解析抓包复制的完整 HTTP 报文 → (method, url, headers, body)。
    支持 Raw 报文（`POST /path HTTP/1.1` + Host 头 / `POST https://...`）及 Copy as cURL 命令。"""
    if raw.strip().lower().startswith("curl "):
        return _parse_curl(raw)
    lines = raw.strip().replace("\r\n", "\n").split("\n")
    first = lines[0].strip()
    parts = first.split()
    method = parts[0].upper() if parts and parts[0].upper() in ("GET", "POST", "PUT") else "GET"
    target = parts[1] if len(parts) > 1 else first
    headers = {}
    body_start = 1
    for i, ln in enumerate(lines[1:], start=1):
        if not ln.strip():
            body_start = i + 1
            break
        if ":" in ln:
            k, v = ln.split(":", 1)
            k = k.strip()
            if k.lower() not in ("content-length", "accept-encoding", "connection"):
                headers[k] = v.strip()
            body_start = i + 1
    body = "\n".join(lines[body_start:]).strip()
    if target.startswith("/"):
        host = headers.get("Host") or headers.get("host") or ""
        if not host:
            raise ValueError("报文缺少 Host 头，无法拼出完整 URL")
        target = f"https://{host}{target}"
    if not target.startswith("http"):
        raise ValueError("无法从报文识别请求 URL")
    return method, target, headers, body


def _extract_products(obj, out: list) -> list:
    """递归提取含 name+price 的饮品条目（兼容整包响应/分类嵌套/sku 结构）"""
    if isinstance(obj, list):
        for it in obj:
            _extract_products(it, out)
        return out
    if not isinstance(obj, dict):
        return out
    name = obj.get("name") or obj.get("productName") or obj.get("title")
    price = None
    for k in ("price", "showPriceLow", "salePrice", "sellPrice", "minPrice", "marketPrice"):
        if obj.get(k) is not None:
            try:
                price = float(obj[k])
            except (TypeError, ValueError):
                price = None
            break
    skip = bool(obj.get("type")) or obj.get("isPractice") is True or obj.get("isAttach") is True
    desc = ""
    for k in ("desc", "detail", "intro", "description"):
        if obj.get(k):
            desc = str(obj[k])[:200]
            break
    if name and price is not None and not skip:
        nm = str(name)[:100]
        if not any(o["name"] == nm for o in out):
            out.append({"name": nm, "price": round(price, 2), "desc": desc})
    for v in obj.values():
        if isinstance(v, (list, dict)):
            _extract_products(v, out)
    return out


@router.post("/tea-menus/import")
def import_tea_menu(body: _TeaMenuImport, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """导入抓包得到的真实菜单（source='real'），该品牌后续 AI 更新将跳过。
    支持三种来源：url 直接抓取 / items 手填 / raw 完整抓包报文重放（含登录态头，适用于喜茶等需鉴权的小程序接口）。"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可导入菜单")
    brand = (body.brand or "").strip()[:50]
    items = body.items
    url = (body.url or "").strip()
    raw = None
    if (body.raw or "").strip():
        # 解析完整 HTTP 抓包报文（Fiddler/Charles/微信开发者工具/Reqable 可直接复制；支持 cURL）
        try:
            method, req_url, headers, payload = _parse_raw_http(body.raw)
            req = Request(req_url, data=(payload.encode("utf-8") if payload else None), method=method)
            for k, v in headers.items():
                if k.lower() == "host":
                    continue
                req.add_header(k, v)
            with urlopen(req, timeout=20) as _resp:
                _rb = _resp.read()
                if (_resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    try:
                        _rb = gzip.decompress(_rb)
                    except Exception:
                        pass
                raw = _rb.decode("utf-8", "ignore")
        except HTTPError as e:
            try:
                _eb = e.read().decode("utf-8", "ignore")[:200]
            except Exception:
                _eb = ""
            raise HTTPException(status_code=400, detail=f"抓包报文重放失败（HTTP {e.code}）：{_eb}")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"抓包报文重放失败：{e}")
        if raw and not items and "decrypt_failed" in raw:
            raise HTTPException(
                status_code=400,
                detail="抓包报文重放被拒（decrypt_failed）：该接口请求体是加密的 secure_encrypted_c_data，密文与手机小程序会话/一次性票据绑定，服务端无法重放。"
                       "请改为在抓包工具中复制该请求的【响应体】明文 JSON，粘贴到「方式三」导入。",
            )
        if raw and not items:
            try:
                _urljson = json.loads(raw)
                items = _extract_products(_urljson, [])
            except Exception:
                items = []
    if url and not url.startswith("http"):
        raise HTTPException(status_code=400, detail="URL 需以 http(s) 开头")
    if url:
        try:
            req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            raw = urlopen(req, timeout=15).read().decode("utf-8", "ignore")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"URL 下载或解析失败：{e}")
    if raw and not items:
        try:
            _urljson = json.loads(raw)
            items = _extract_products(_urljson, [])
        except Exception:
            items = []
        if not items:
            try:
                from services.chat_service import client
                from config import get_settings
                settings = get_settings()
                blob = raw[:12000]
                _resp = client.chat.completions.create(
                    model=settings.OPENAI_MODEL,
                    messages=[
                        {"role": "system", "content": "你是菜单数据解析器。从输入 JSON 中提取所有饮品（奶茶/咖啡/果茶/轻食等含名称和价格的商品），输出纯 JSON 数组：[{\"name\":\"饮品名\",\"price\":销售价数字,\"desc\":\"简介（无则空串）\"}]。价格单位为元，取现售价；排除套餐卡券、周边商品、器具包装。只输出 JSON，不要任何解释。"},
                        {"role": "user", "content": blob},
                    ],
                )
                _txt = _resp.choices[0].message.content
                _m = re.search(r"\[.*\]", _txt, re.S)
                if _m:
                    _p = json.loads(_m.group(0))
                    items = _extract_products(_p, [])
            except Exception as _ai_err:
                print("AI 解析菜单 JSON 失败: ", _ai_err)
    if not items and raw and "secure_encrypted" in raw:
        raise HTTPException(
            status_code=400,
            detail="接口响应为加密体（secure_encrypted），无法直接解析；请在抓包工具中查看/复制解密后的响应明文 JSON 再导入。",
        )
    if not items:
        raise HTTPException(status_code=400, detail="未解析到任何饮品条目（需 name/price 字段）")
    _save_real_menu(brand, items)
    return {"success": True, "message": f"{brand} 已导入真实菜单（{len(items)} 款），该品牌 AI 更新将自动跳过"}


def _save_real_menu(brand: str, items: list):
    try:
        from database.database import engine as _engine
        with _engine.begin() as conn:
            conn.execute(text("DELETE FROM oa_tea_menus WHERE brand = :b"), {"b": brand})
            for it in items:
                conn.execute(text(
                    "INSERT IGNORE INTO oa_tea_menus (brand, item, price, descr, source) VALUES (:b, :i, :p, :d, 'real')"
                ), {"b": brand, "i": it["name"], "p": it["price"], "d": it.get("desc") or ""})
    except Exception as _e4:
        print("保存真实菜单失败: ", _e4)


_BRAND_URL_HINTS = {
    "喜茶": ("heytea",),
    "奈雪的茶": ("nayuki", "naixue"),
    "古茗": ("guming", "goodme"),
    "霸王茶姬": ("chagee", "bawang"),
    "瑞幸咖啡": ("luckin", "lkcoffee"),
    "茉莉奶白": ("moli", "jasmine"),
}

_MENU_PATH_HINTS = ("menu", "product", "goods", "category-item", "item/list", "dish")
_NOISE_HINTS = ("log", "report", "track", "monitor", "sdk", "advert", "coupon", "logger",
                "wxgateway", "mp.weixin", "jserror", "experiment")


class _TeaMenuSmart(_BaseModel):
    brand: str = ""
    url_list: list = []


@router.post("/tea-menus/import-smart")
def import_tea_menu_smart(body: _TeaMenuSmart, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """粘贴整包 URL 列表：规则预筛 + AI 自动识别菜单接口 → 逐条下载解析 → 导入"""
    if not _ot_is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可导入菜单")
    brand = (body.brand or "").strip()[:50]
    if not brand:
        raise HTTPException(status_code=400, detail="品牌不能为空")
    urls = []
    for u in body.url_list:
        for line in str(u).replace("\r", "\n").split("\n"):
            line = line.strip()
            if line.startswith("http"):
                urls.append(line)
    if not urls:
        raise HTTPException(status_code=400, detail="未从文本中提取到 http(s) URL")

    def _score(u: str) -> int:
        s = (u or "").lower()
        score = 0
        if any(h in s for h in _BRAND_URL_HINTS.get(brand, ())):
            score += 10
        if any(k in s.split("?")[0] for k in _MENU_PATH_HINTS):
            score += 3
        if any(k in s for k in _NOISE_HINTS):
            score -= 5
        return score

    cands = sorted(set(urls), key=_score, reverse=True)[:8]

    from services.chat_service import client
    from config import get_settings
    settings = get_settings()
    _ai = client
    if _ai:
        try:
            listing = "\n".join(f"{i + 1}. {u}" for i, u in enumerate(cands))
            prompt = (
                f"以下是中国奶茶品牌「{brand}」小程序抓包得到的请求 URL 列表。"
                "请选出最可能返回完整商品菜单数据（包含饮品名称和价格）的接口或文件 URL（最多 3 条，按可能性排序）。"
                '排除日志上报、广告、优惠券、监控类请求。严格输出 JSON（不要其他文字）：{"urls": ["...", "..."]}'
            )
            resp = _ai.chat.completions.create(
                model=settings.OPENAI_MODEL,
                messages=[{"role": "user", "content": listing[:8000] + "\n" + prompt}],
                temperature=0.2, timeout=60, max_tokens=800,
            )
            content = resp.choices[0].message.content.strip()
            if "```" in content:
                parts = content.split("```")
                content = parts[1] if len(parts) > 1 else content
                content = content.lstrip("json").strip()
            _sj = json.loads(content)
            picked_urls = _sj.get("urls") or []
            matched = [u for u in picked_urls if isinstance(u, str) and u in cands]
            if matched:
                for u in cands:
                    if u not in matched:
                        matched.append(u)
                cands = matched
        except Exception as _e:
            print("AI 识别菜单 URL 失败（降级为规则筛选）: ", _e)

    best_items = None
    best_url = ""
    attempts = []
    short = cands[:6]
    for u in short:
        detail = u.split("?")[0][:80]
        try:
            req = Request(u, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            raw = urlopen(req, timeout=15).read().decode("utf-8", "ignore")
        except Exception as ex:
            attempts.append(f"{u} → 访问失败：{str(ex)[:120]}")
            continue
        if raw[:300].strip().startswith("<") or "<html" in raw[:300].lower():
            attempts.append(u[:80] + " → 返回 WAF/HTML 防护页（接口有防护，无法直接访问，请改用方式三粘贴响应）")
            continue
        out = []
        try:
            _urljson = json.loads(raw)
            out = _extract_products(_urljson, [])
        except Exception:
            out = []
        if not out:
            attempts.append(u[:80] + " → 响应不是有效 JSON（可能是登录页或加密数据）")
            continue
        seen = set()
        uniq = []
        for it in out:
            nm = it["name"]
            if nm not in seen:
                seen.add(nm)
                uniq.append(it)
        if best_items is None or len(uniq) > len(best_items):
            best_items = uniq
            best_url = u
        attempts.append(f"{u[:80]} → JSON 中未找到含名称/价格的饮品条目" if not uniq else "")
    attempts = [a for a in attempts if a]
    if not best_items:
        raise HTTPException(status_code=400, detail="已尝试 " + str(len(short)) + " 条候选 URL，全部失败，明细如下：\n" + "\n".join(attempts[:6]))
    _save_real_menu(brand, best_items)
    return {"success": True, "message": f"{brand} 已导入真实菜单（{len(best_items)} 款），来源 URL：{best_url[:80]}..."}


# ==================== 人事全生命周期（试用/转正/调岗/离职记录 + 离职交接清单） ====================

_HR_DDL = (
    """
    CREATE TABLE IF NOT EXISTS oa_hr_lifecycle_records (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      username VARCHAR(100) NOT NULL,
      nickname VARCHAR(100) NULL,
      record_type VARCHAR(20) NOT NULL COMMENT '入职/转正/调岗/晋升/离职',
      effective_date VARCHAR(10) NULL,
      from_dept VARCHAR(100) NULL,
      to_dept VARCHAR(100) NULL,
      from_position VARCHAR(100) NULL,
      to_position VARCHAR(100) NULL,
      reason VARCHAR(500) NULL,
      operator VARCHAR(100) NULL,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      KEY idx_hr_life_tenant (tenant_id, username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='员工全生命周期记录'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_handover_items (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      username VARCHAR(100) NOT NULL COMMENT '离职员工账号',
      nickname VARCHAR(100) NULL,
      item_name VARCHAR(120) NOT NULL,
      category VARCHAR(50) NULL,
      owner VARCHAR(100) NULL COMMENT '交接人',
      status VARCHAR(20) NOT NULL DEFAULT '待交接' COMMENT '待交接/已交接',
      note VARCHAR(500) NULL,
      completed_by VARCHAR(100) NULL,
      completed_at DATETIME NULL,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uk_handover (tenant_id, username, item_name),
      KEY idx_handover_tenant (tenant_id, username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='离职交接清单'
    """,
)

try:
    with engine.connect() as _conn:
        for _ddl in _HR_DDL:
            _conn.execute(text(_ddl))
        _conn.commit()
except Exception as _e:
    print("创建人事生命周期/交接表失败: ", _e)

_DEFAULT_HANDOVER_ITEMS = (
    ("工作交底与在手事项", "工作", ""),
    ("客户/供应商资料", "资料", ""),
    ("办公设备与钥匙", "资产", ""),
    ("系统账号与权限", "权限", "管理员"),
    ("借支/报销与费用结清", "财务", "财务部"),
    ("工牌门禁卡", "资产", "行政"),
)


class _LifecycleIn(_BaseModel):
    username: str
    record_type: str = "转正"
    effective_date: str = ""
    from_dept: str = ""
    to_dept: str = ""
    from_position: str = ""
    to_position: str = ""
    reason: str = ""


@router.get("/hr/lifecycle")
def list_lifecycle(username: str = "", scope: str = "mine", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    admin = _admin_like(current_user)
    target = (username or current_user.username).strip()
    if not admin and target != current_user.username:
        raise HTTPException(403, "仅可查看本人人事记录")
    if scope == "all" and admin:
        rows = db.execute(text(
            "SELECT * FROM oa_hr_lifecycle_records WHERE tenant_id = :t ORDER BY id DESC LIMIT 300"
        ), {"t": current_user.tenant_id}).mappings().all()
    else:
        rows = db.execute(text(
            "SELECT * FROM oa_hr_lifecycle_records WHERE tenant_id = :t AND username = :u ORDER BY id DESC LIMIT 200"
        ), {"t": current_user.tenant_id, "u": target}).mappings().all()
    return {"success": True, "data": [{
        "id": r["id"], "username": r["username"], "nickname": r["nickname"] or "",
        "record_type": r["record_type"], "effective_date": r["effective_date"] or "",
        "from_dept": r["from_dept"] or "", "to_dept": r["to_dept"] or "",
        "from_position": r["from_position"] or "", "to_position": r["to_position"] or "",
        "reason": r["reason"] or "", "operator": r["operator"] or "",
        "created_at": str(r["created_at"])[:19] if r.get("created_at") else "",
    } for r in rows]}


@router.post("/hr/lifecycle")
def add_lifecycle(body: _LifecycleIn, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _admin_like(current_user):
        raise HTTPException(403, "仅管理员/HR 可登记人事异动")
    rtype = (body.record_type or "").strip()
    if rtype not in ("入职", "试用", "转正", "调岗", "晋升", "离职"):
        raise HTTPException(400, "记录类型不合法")
    target = db.execute(text(
        "SELECT username, nickname FROM users WHERE tenant_id = :t AND username = :u AND deleted_at IS NULL"
    ), {"t": current_user.tenant_id, "u": body.username.strip()}).mappings().first()
    if not target:
        raise HTTPException(404, "员工不存在")
    db.execute(text(
        "INSERT INTO oa_hr_lifecycle_records (tenant_id, username, nickname, record_type, effective_date, "
        "from_dept, to_dept, from_position, to_position, reason, operator) "
        "VALUES (:t, :u, :n, :rt, :ed, :fd, :td, :fp, :tp, :rs, :op)"
    ), {"t": current_user.tenant_id, "u": target["username"], "n": target["nickname"] or target["username"],
        "rt": rtype, "ed": (body.effective_date or "")[:10] or None,
        "fd": (body.from_dept or "")[:100] or None, "td": (body.to_dept or "")[:100] or None,
        "fp": (body.from_position or "")[:100] or None, "tp": (body.to_position or "")[:100] or None,
        "rs": (body.reason or "")[:500] or None,
        "op": current_user.nickname or current_user.username})
    log_oa_action(db, current_user, "登记人事异动", target_type="hr_lifecycle",
                  target_name=f"{target['nickname'] or target['username']} {rtype}",
                  after_data={"username": target["username"], "record_type": rtype,
                              "effective_date": body.effective_date, "to_dept": body.to_dept,
                              "to_position": body.to_position},
                  summary=f"登记 {target['nickname'] or target['username']} 的{rtype}记录")
    db.commit()
    return {"success": True}


class _HandoverItemIn(_BaseModel):
    item_name: str
    category: str = "工作"
    owner: str = ""
    note: str = ""


class _HandoverAddIn(_BaseModel):
    username: str
    items: list[_HandoverItemIn] = []


@router.get("/hr/handover")
def list_handover(scope: str = "mine", username: str = "", db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    admin = _admin_like(current_user)
    where = ["tenant_id = :t"]
    params = {"t": current_user.tenant_id}
    if scope == "all" and admin:
        if username:
            where.append("username = :u")
            params["u"] = username.strip()
    else:
        where.append("username = :u")
        params["u"] = (username or current_user.username).strip()
        if params["u"] != current_user.username and not admin:
            raise HTTPException(403, "仅可查看本人交接清单")
    rows = db.execute(text(
        "SELECT * FROM oa_handover_items WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT 300"
    ), params).mappings().all()
    return {"success": True, "data": [{
        "id": r["id"], "username": r["username"], "nickname": r["nickname"] or "",
        "item_name": r["item_name"], "category": r["category"] or "", "owner": r["owner"] or "",
        "status": r["status"] or "待交接", "note": r["note"] or "",
        "completed_by": r["completed_by"] or "",
        "completed_at": str(r["completed_at"])[:19] if r.get("completed_at") else "",
        "created_at": str(r["created_at"])[:19] if r.get("created_at") else "",
    } for r in rows]}


@router.post("/hr/handover/items")
def add_handover_items(body: _HandoverAddIn, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    if not _admin_like(current_user):
        raise HTTPException(403, "仅管理员/HR 可维护交接清单")
    target = db.execute(text(
        "SELECT username, nickname FROM users WHERE tenant_id = :t AND username = :u AND deleted_at IS NULL"
    ), {"t": current_user.tenant_id, "u": body.username.strip()}).mappings().first()
    if not target:
        raise HTTPException(404, "员工不存在")
    added = 0
    for it in body.items:
        name = (it.item_name or "").strip()[:120]
        if not name:
            continue
        db.execute(text(
            "INSERT INTO oa_handover_items (tenant_id, username, nickname, item_name, category, owner, note) "
            "VALUES (:t, :u, :n, :it, :cat, :ow, :nt) "
            "ON DUPLICATE KEY UPDATE category = VALUES(category), owner = VALUES(owner), note = VALUES(note)"
        ), {"t": current_user.tenant_id, "u": target["username"], "n": target["nickname"] or target["username"],
            "it": name, "cat": (it.category or "工作")[:50], "ow": (it.owner or "")[:100] or None,
            "nt": (it.note or "")[:500] or None})
        added += 1
    db.commit()
    return {"success": True, "data": {"added": added}}


class _HandoverUpdateIn(_BaseModel):
    status: str = ""
    note: str = ""


@router.patch("/hr/handover/items/{item_id}")
def update_handover_item(item_id: int, body: _HandoverUpdateIn, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    row = db.execute(text(
        "SELECT * FROM oa_handover_items WHERE id = :i AND tenant_id = :t"
    ), {"i": item_id, "t": current_user.tenant_id}).mappings().first()
    if not row:
        raise HTTPException(404, "交接项不存在")
    admin = _admin_like(current_user)
    if not admin and row["username"] != current_user.username and (row["owner"] or "") != current_user.username:
        raise HTTPException(403, "无权操作该交接项")
    status = body.status if body.status in ("待交接", "已交接") else row["status"]
    note = (body.note or "").strip()[:500] or row["note"]
    op = current_user.nickname or current_user.username
    if status == "已交接":
        db.execute(text(
            "UPDATE oa_handover_items SET status=:s, note=:n, completed_by=:op, completed_at=NOW() WHERE id=:i AND tenant_id=:t"
        ), {"s": status, "n": note, "op": op, "i": item_id, "t": current_user.tenant_id})
    else:
        db.execute(text(
            "UPDATE oa_handover_items SET status=:s, note=:n, completed_by=NULL, completed_at=NULL WHERE id=:i AND tenant_id=:t"
        ), {"s": status, "n": note, "i": item_id, "t": current_user.tenant_id})
    log_oa_action(db, current_user, "更新离职交接", target_type="handover", target_id=item_id,
                  target_name=f"{row['nickname'] or row['username']} {row['item_name']}",
                  before_data={"status": row["status"]},
                  after_data={"status": status, "note": note, "operator": op},
                  summary=f"离职交接「{row['item_name']}」更新为 {status}")
    db.commit()
    return {"success": True}


def ensure_default_handover(db: Session, tenant_id: int, username: str, nickname: str = "") -> None:
    """为离职员工生成默认交接清单（不覆盖已有项）"""
    try:
        for name, cat, owner in _DEFAULT_HANDOVER_ITEMS:
            db.execute(text(
                "INSERT IGNORE INTO oa_handover_items (tenant_id, username, nickname, item_name, category, owner) "
                "VALUES (:t, :u, :n, :it, :cat, :ow)"
            ), {"t": tenant_id, "u": username, "n": nickname or username,
                "it": name, "cat": cat, "ow": owner or None})
    except Exception as _e:
        print("生成默认交接清单失败: ", _e)
