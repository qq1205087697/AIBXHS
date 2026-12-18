"""OA请假扩展路由：事假附件、主管代请、调休日期、考勤导入（oa.py/oa_ext.py 为 pyc 不可改，扩展功能挂这里）"""
from datetime import datetime, date as date_cls
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from database.database import get_db, engine
from dependencies import get_current_user, get_current_admin_user
from models.oa import OaLeaveRequest, OaCompDay
from models.notify_bot import NotifyNode
from models.performance import PerfAttendance
from models.user import User
from services.oa_audit import log_oa_action

router = APIRouter(prefix="/oa-extra/leave", tags=["oa-extra-leave"])

# ==================== 工作日历覆盖（节假日/调休上班） ====================

_WORKDAY_DDL = """
CREATE TABLE IF NOT EXISTS oa_workday_overrides (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  `date` VARCHAR(10) NOT NULL COMMENT '日期 YYYY-MM-DD',
  is_workday TINYINT NOT NULL DEFAULT 0 COMMENT '1=调休上班 0=节假日放假',
  note VARCHAR(100) NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_workday (tenant_id, `date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工作日历覆盖（节假日/调休上班）'
"""

try:
    with engine.connect() as _conn:
        _conn.execute(text(_WORKDAY_DDL))
        _conn.commit()
except Exception as _e:
    print("创建工作日历覆盖表失败: ", _e)


def _workday_override(db: Session, date_str: str, tenant_id: Optional[int]):
    if tenant_id is None:
        return None
    try:
        row = db.execute(text(
            "SELECT is_workday, note FROM oa_workday_overrides WHERE tenant_id = :t AND `date` = :d"
        ), {"t": tenant_id, "d": date_str}).mappings().first()
        return dict(row) if row else None
    except Exception:
        return None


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
    return role in ("admin", "administrator", "hr")


def _is_supervisor(user: User) -> bool:
    if _is_admin(user):
        return True
    role = (getattr(user, "role", "") or "")
    nickname = (getattr(user, "nickname", "") or "")
    return "主管" in role or "主管" in nickname


# ==================== 考勤 Excel 导入（飞书考勤结果统计格式） ====================

def _parse_xlsx_date(v) -> Optional[str]:
    """Excel 日期值 → YYYY-MM-DD"""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date_cls):
        return v.strftime("%Y-%m-%d")
    s = str(v).strip().replace("年", "/").replace("月", "/").replace("日", "")
    for fmt in ("%Y/%m/%d", "%Y-%m-%d", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s.split(" ")[0].replace("/", "-") if "-" in s and ":" not in s else s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    try:
        return datetime.strptime(s.replace("/", "-").split(" ")[0], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return None


@router.post("/attendance/import")
async def attendance_import(file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    """导入飞书考勤结果统计 Excel（考勤详情表）→ 考勤记录：
    - 按「该日考勤结果」写 正常/异常
    - 异常但命中正常放假（周末/放假通知节点）→ 记「正常」
    - 命中已通过请假的日期 → 记「正常」，备注「请假·类型」（日历显示请假类型）
    """
    try:
        import openpyxl
        import io
        content = await file.read()
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        ws = wb["考勤详情表"] if "考勤详情表" in wb.sheetnames else wb[wb.sheetnames[-1]]
    except Exception as e:
        raise HTTPException(400, f"Excel 解析失败：{e}")

    # 用户映射（昵称/账号 → 用户），按当前租户
    users = db.query(User).filter(
        User.deleted_at.is_(None),
        User.tenant_id == user.tenant_id,
    ).all()
    user_map = {}
    for u in users:
        if u.nickname:
            user_map[str(u.nickname).strip()] = u
        user_map.setdefault(str(u.username).strip(), u)

    # 已通过请假单（按用户名分组），用于请假日期识别（带 leave_id 以查时段扩展）
    leaves = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.status == "已通过",
        OaLeaveRequest.tenant_id == user.tenant_id,
    ).all()
    ext_map = _leave_ext_map(db, user.tenant_id)
    leave_map: dict = {}
    for lv in leaves:
        leave_map.setdefault(lv.username, []).append((lv.leave_type, lv.start_date, lv.end_date, lv.id))

    def on_leave(username: str, d: date_cls):
        """返回 (请假类型, 开始日期, 结束日期, 请假单ID) 或 None"""
        for lv_type, s, e, lv_id in leave_map.get(username, []):
            try:
                sd = s if isinstance(s, date_cls) else datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
                ed = e if isinstance(e, date_cls) else datetime.strptime(str(e)[:10], "%Y-%m-%d").date()
            except ValueError:
                continue
            if sd <= d <= ed:
                return lv_type, str(sd), str(ed), lv_id
        return None

    upserted = 0
    rest_fixed = 0
    late_count = 0
    leave_marked = 0
    auto_leaves: list = []  # 晚到3小时内自动生成的请假申请 (user, date_str, cin)
    auto_late_count = 0
    skipped_unknown: dict = {}
    for row in ws.iter_rows(min_row=5, values_only=True):
        if not row or not row[0]:
            continue
        name = str(row[0]).strip()
        u = user_map.get(name)
        if not u:
            skipped_unknown[name] = skipped_unknown.get(name, 0) + 1
            continue
        dstr = _parse_xlsx_date(row[1] if len(row) > 1 else None)
        if not dstr:
            continue
        result = str(row[13]).strip() if len(row) > 13 and row[13] else ""
        d = datetime.strptime(dstr, "%Y-%m-%d").date()
        # 迟到判定：考勤结果异常时，首个签到时间落在 09:00~09:30 → 迟到（不算异常）
        def _first_cin() -> Optional[str]:
            for base in (4, 7, 10):
                v = str(row[base]).strip() if len(row) > base and row[base] else ""
                if v:
                    return v
            return None

        def _is_late(cin: str) -> bool:
            try:
                t = datetime.strptime(cin.split(":")[0] + ":" + cin.split(":")[1], "%H:%M").time()
                from datetime import time as time_cls
                return time_cls(9, 0) <= t <= time_cls(9, 30)
            except (ValueError, IndexError):
                return False

        def _late_within_3h(cin: str) -> bool:
            """晚到 3 小时以内：首签 09:30~12:00（30 分钟内算迟到，不算请假）"""
            try:
                t = datetime.strptime(cin.split(":")[0] + ":" + cin.split(":")[1], "%H:%M").time()
                from datetime import time as time_cls
                return time_cls(9, 30) < t <= time_cls(12, 0)
            except (ValueError, IndexError):
                return False

        lv_hit = on_leave(u.username, d)
        auto_late_cin = None
        if lv_hit:
            # 已通过请假优先：请假时段覆盖（按日期区间）→ 记「请假·类型（时段）」
            lv_type, lv_s, lv_e, lv_id = lv_hit
            status, remark = "正常", _leave_remark(lv_type, ext_map.get(lv_id, {}), dstr, lv_s, lv_e)
            leave_marked += 1
        elif result == "异常" and _is_rest_day(db, dstr, getattr(u, "tenant_id", None)):
            status, remark = "正常", "放假"
            rest_fixed += 1
        elif result == "异常" and _first_cin() and _is_late(_first_cin()):
            status, remark = "正常", f"迟到·{_first_cin()}"
            late_count += 1
        elif result == "异常" and _first_cin() and _late_within_3h(_first_cin()):
            # 晚到 3 小时以内：保持异常待审批；自动生成请假申请，通过后联动改为「请假·类型」
            status, remark = "异常", None
            auto_late_cin = _first_cin()
            auto_leaves.append((u, dstr, auto_late_cin))
        elif result == "正常":
            status, remark = "正常", None
        elif result == "异常":
            # 异常详情：各时段签到/签退时间及结果（考勤异常详情卡片展示）
            parts = []
            for si, base in ((1, 4), (2, 7), (3, 10)):
                cin = str(row[base]).strip() if len(row) > base and row[base] else ""
                cout = str(row[base + 1]).strip() if len(row) > base + 1 and row[base + 1] else ""
                cres = str(row[base + 2]).strip() if len(row) > base + 2 and row[base + 2] else ""
                if cin or cout:
                    seg = f"时段{si} 签到{cin or '无'} 签退{cout or '无'}"
                    if cres:
                        seg += f" 结果{cres}"
                    parts.append(seg)
            status, remark = "异常", ("；".join(parts) or None)
        else:
            continue  # 无结果（未到日期等）跳过
        if auto_late_cin:
            note = f"晚到{auto_late_cin}（3小时内）→ 已自动生成请假申请，待审批"
            remark = ((remark or "异常详情") + "；" + note)[:200]
            auto_late_count += 1
        if len(remark or "") > 200:
            remark = (remark or "")[:200]
        # 覆盖写该日考勤（同 save_attendance 逻辑）
        db.query(PerfAttendance).filter(
            PerfAttendance.user_id == u.id, PerfAttendance.date == dstr,
            PerfAttendance.deleted_at.is_(None)).delete()
        db.add(PerfAttendance(
            tenant_id=getattr(u, "tenant_id", 0) or 0,
            user_id=u.id, username=u.username, date=dstr,
            status=status, remark=remark,
        ))
        upserted += 1
    db.commit()

    # 晚到 3 小时以内：自动生成请假申请（事假，待审批；通过后考勤联动改为「请假·类型」）
    created_auto = 0
    for u, dstr, cin in auto_leaves:
        exists = db.query(OaLeaveRequest).filter(
            OaLeaveRequest.username == u.username,
            OaLeaveRequest.tenant_id == user.tenant_id,
            OaLeaveRequest.start_date == dstr, OaLeaveRequest.end_date == dstr,
            OaLeaveRequest.reason.like("考勤晚到自动生成%")).first()
        if exists:
            continue
        db.add(OaLeaveRequest(
            tenant_id=getattr(u, "tenant_id", 0) or 0,
            username=u.username,
            nickname=(getattr(u, "nickname", None) or u.username),
            leave_type="事假",
            start_date=dstr, end_date=dstr,
            reason=f"考勤晚到自动生成（签到 {cin}，晚到 3 小时以内）",
            status="待审批",
        ))
        created_auto += 1
    db.commit()
    wb.close()
    return {"success": True, "data": {
        "imported": upserted,
        "rest_fixed": rest_fixed,
        "late_count": late_count,
        "leave_marked": leave_marked,
        "auto_leave_count": created_auto,
        "unknown_names": skipped_unknown,
        "message": f"已导入 {upserted} 条考勤记录（迟到 {late_count} 条）"
        + (f"，放假校正 {rest_fixed} 条，请假标记 {leave_marked} 条" if (rest_fixed or leave_marked) else "")
        + (f"，自动生成请假申请 {created_auto} 条" if created_auto else ""),
    }}

# ==================== 调休日期（与年假额度对应展示） ====================

def _is_rest_day(db: Session, date_str: str, tenant_id: Optional[int] = None) -> bool:
    """休息日判定：工作日历覆盖优先 → 周六/周日 → 放假通知节点区间（按租户隔离）"""
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return False
    ov = _workday_override(db, date_str, tenant_id)
    if ov is not None:
        return not bool(ov.get("is_workday"))
    if d.weekday() >= 5:
        return True
    q = db.query(NotifyNode).filter(
        NotifyNode.start_date <= date_str, NotifyNode.end_date >= date_str)
    if tenant_id is not None:
        q = q.filter((NotifyNode.tenant_id == tenant_id) | (NotifyNode.tenant_id.is_(None)))
    node = q.first()
    return bool(node)


def sync_comp_on_attendance(db: Session, user_id: int, username: str, date_str: str, status: str, tenant_id: Optional[int] = None):
    """考勤联动：休息日/放假节点上班（考勤记「正常」）+1 天调休；改异常/清除则撤销该日调休"""
    if tenant_id is None:
        u0 = db.query(User).filter(User.id == user_id).first()
        tenant_id = getattr(u0, "tenant_id", None)
    rec = db.query(OaCompDay).filter(
        OaCompDay.user_id == user_id, OaCompDay.date == date_str,
        OaCompDay.source == "考勤", OaCompDay.deleted_at.is_(None)).first()
    earn = status == "正常" and _is_rest_day(db, date_str, tenant_id)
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


def _leave_ext_map(db: Session, tenant_id: Optional[int] = None) -> dict:
    """请假时长扩展表：leave_id → {duration, unit, start_at, end_at}（oa_leave_ext 由 oa_ext.py 管理）"""
    from sqlalchemy import text
    try:
        if tenant_id is not None:
            rows = db.execute(text(
                "SELECT leave_id, duration, unit, start_at, end_at FROM oa_leave_ext WHERE tenant_id = :t"),
                {"t": tenant_id}).mappings().all()
        else:
            rows = db.execute(text(
                "SELECT leave_id, duration, unit, start_at, end_at FROM oa_leave_ext")).mappings().all()
        return {r["leave_id"]: dict(r) for r in rows}
    except Exception:
        return {}


def _leave_remark(lv_type: str, ext: dict, dstr: str, s: str, e: str) -> str:
    """请假考勤备注：请假·类型（时段）；时段来自 oa_leave_ext 的 start_at/end_at，
    首日取实际开始时间、末日取实际结束时间，中间日按完整工作时段 09:00~18:00"""
    start_at = (ext.get("start_at") or "")[:16]
    end_at = (ext.get("end_at") or "")[:16]
    if start_at and end_at and len(start_at) >= 16 and len(end_at) >= 16:
        seg_s = start_at[11:16] if dstr == s else "09:00"
        seg_e = end_at[11:16] if dstr == e else "18:30"
        return f"请假·{lv_type}（{seg_s}~{seg_e}）"
    return f"请假·{lv_type}"


def _covers_full_day(ext: dict, dstr: str, s: str, e: str) -> bool:
    """该日是否被请假覆盖完整工作时段（09:00~18:00）：需有时段扩展；
    首日要求开始时间 ≤09:00，末日要求结束时间 ≥18:00，中间日视为全覆盖"""
    start_at = (ext.get("start_at") or "")[:16]
    end_at = (ext.get("end_at") or "")[:16]
    if len(start_at) < 16 or len(end_at) < 16:
        return False
    st, et = start_at[11:16], end_at[11:16]
    try:
        from datetime import time as time_cls
        s_ok = (st <= "09:00") if dstr == s else True
        e_ok = (et >= "18:30") if dstr == e else True
        if dstr == s and time_cls(*map(int, st.split(":"))) > time_cls(9, 0):
            s_ok = False
        if dstr == e and time_cls(*map(int, et.split(":"))) < time_cls(18, 30):
            e_ok = False
        return s_ok and e_ok
    except (ValueError, IndexError):
        return False


def _apply_leave_to_attendance(db: Session, lv, month: Optional[str] = None) -> int:
    """把单张已通过请假落到考勤：
    1) 区间内异常考勤 → 改「请假·类型（时段）」
    2) 区间内当天无考勤数据且请假覆盖完整时段 → 补写「请假·类型（时段）」记录"""
    if not lv.start_date or not lv.end_date:
        return 0
    s, e = str(lv.start_date)[:10], str(lv.end_date)[:10]
    ext = _leave_ext_map(db, getattr(lv, "tenant_id", None)).get(lv.id, {})
    changed = 0
    # 1) 异常 → 请假
    atts = db.query(PerfAttendance).filter(
        PerfAttendance.tenant_id == lv.tenant_id,
        PerfAttendance.username == lv.username,
        PerfAttendance.date >= s, PerfAttendance.date <= e,
        PerfAttendance.status == "异常", PerfAttendance.deleted_at.is_(None)).all()
    for a in atts:
        a.status = "正常"
        a.remark = _leave_remark(lv.leave_type, ext, str(a.date)[:10], s, e)
        changed += 1
    # 2) 无考勤数据 → 补写请假记录（仅在查询月份范围内，避免越界写入）
    day = datetime.strptime(s, "%Y-%m-%d").date()
    end = datetime.strptime(e, "%Y-%m-%d").date()
    while day <= end and (day - datetime.strptime(s, "%Y-%m-%d").date()).days < 90:
        dstr = day.strftime("%Y-%m-%d")
        if month and not dstr.startswith(month):
            day = date_cls.fromordinal(day.toordinal() + 1)
            continue
        exists = db.query(PerfAttendance).filter(
            PerfAttendance.tenant_id == lv.tenant_id,
            PerfAttendance.username == lv.username, PerfAttendance.date == dstr,
            PerfAttendance.deleted_at.is_(None)).first()
        if not exists and _covers_full_day(ext, dstr, s, e):
            u = db.query(User).filter(
                User.tenant_id == lv.tenant_id,
                User.username == lv.username, User.deleted_at.is_(None)).first()
            db.add(PerfAttendance(
                tenant_id=(getattr(u, "tenant_id", 0) or lv.tenant_id or 0),
                user_id=(u.id if u else 0),
                username=lv.username, date=dstr,
                status="正常",
                remark=_leave_remark(lv.leave_type, ext, dstr, s, e),
            ))
            changed += 1
        day = date_cls.fromordinal(day.toordinal() + 1)
    return changed


def sync_leave_attendance(db: Session, username: Optional[str] = None, month: Optional[str] = None, tenant_id: Optional[int] = None) -> int:
    """自动检测：已通过请假覆盖的日期若考勤为「异常」→ 自动改为「请假·类型（时段）」；
    区间内无考勤数据且请假覆盖完整时段 → 补写请假考勤记录。
    每次查看考勤/审批请假时调用，保证请假后考勤及时修正。"""
    q = db.query(OaLeaveRequest).filter(OaLeaveRequest.status == "已通过")
    if tenant_id is not None:
        q = q.filter(OaLeaveRequest.tenant_id == tenant_id)
    if username:
        q = q.filter(OaLeaveRequest.username == username)
    if month:
        # SQL 侧按月份区间过滤，避免全表扫描导致考勤页加载缓慢
        q = q.filter(OaLeaveRequest.start_date <= f"{month}-31", OaLeaveRequest.end_date >= f"{month}-01")
    leaves = q.all()
    changed = 0
    for lv in leaves:
        s, e = str(lv.start_date), str(lv.end_date)
        if month and (e < f"{month}-01" or s > f"{month}-31"):
            continue  # 与查询月份无交集
        changed += _apply_leave_to_attendance(db, lv, month=month)
    if changed:
        db.commit()
    return changed


def _comp_days_for_leave(db: Session, leave) -> float:
    """计算调休请假应扣天数：优先读取 oa_leave_ext（小时按 8h=1天折算），否则按日期跨度估算"""
    from sqlalchemy import text
    try:
        row = db.execute(text(
            "SELECT duration, unit FROM oa_leave_ext WHERE leave_id = :l AND tenant_id = :t"),
            {"l": leave.id, "t": leave.tenant_id or 0}).mappings().first()
    except Exception:
        row = None
    if row and row.get("duration"):
        duration = float(row["duration"])
        if (row.get("unit") or "小时") == "天":
            return round(duration, 2)
        return round(duration / 8.0, 2)
    try:
        return float(max(1, (leave.end_date - leave.start_date).days + 1))
    except Exception:
        return 1.0


def apply_leave_decision_effects(db: Session, leave, status: str, days: Optional[float] = None) -> int:
    """审批事务内执行请假联动（不 commit，由调用方统一提交）：
    - 已通过：考勤异常改「请假·类型」/补写考勤；调休类型扣减调休天数
    - 已驳回/已删除：撤销调休扣除记录
    """
    att_changed = 0
    if status == "已通过":
        att_changed = _apply_leave_to_attendance(db, leave)
    if leave.leave_type == "调休":
        rec = db.query(OaCompDay).filter(
            OaCompDay.tenant_id == (leave.tenant_id or 0),
            OaCompDay.source == "请假扣除",
            OaCompDay.note == f"leave:{leave.id}",
            OaCompDay.deleted_at.is_(None)).first()
        if status == "已通过":
            u = db.query(User).filter(
                User.tenant_id == (leave.tenant_id or 0),
                User.username == leave.username,
                User.deleted_at.is_(None)).first()
            d = abs(days) if days is not None else _comp_days_for_leave(db, leave)
            if rec:
                rec.days = -d
                rec.date = str(leave.start_date or "")
            else:
                db.add(OaCompDay(
                    tenant_id=leave.tenant_id or 0,
                    user_id=(u.id if u else 0),
                    username=leave.username,
                    nickname=leave.nickname or leave.username,
                    date=str(leave.start_date or ""),
                    days=-d,
                    source="请假扣除",
                    note=f"leave:{leave.id}",
                ))
        elif rec:
            db.delete(rec)
    return att_changed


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
        OaCompDay.tenant_id == user.tenant_id,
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
def comp_leave_sync(data: CompLeaveSyncIn, db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    """请假审批联动（兼容接口）：仅管理员/HR 可调用；审批接口已内置联动，此接口保留用于历史兼容"""
    leave = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.id == data.leave_id,
        OaLeaveRequest.tenant_id == user.tenant_id,
    ).first()
    if not leave:
        return {"success": True, "data": {"changed": False}}
    att_changed = apply_leave_decision_effects(db, leave, data.status, data.days)
    db.commit()
    return {"success": True, "data": {"changed": True, "attendance_updated": att_changed}}


@router.post("/comp-days")
def comp_days_adjust(data: CompAdjustIn, db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    """管理员手动调整调休天数（增加为正、扣减为负）"""
    u = db.query(User).filter(
        User.username == data.username,
        User.tenant_id == user.tenant_id,
        User.deleted_at.is_(None),
    ).first()
    if not u:
        raise HTTPException(404, "员工不存在")
    db.add(OaCompDay(
        tenant_id=u.tenant_id or 0,
        user_id=u.id,
        username=data.username,
        nickname=(getattr(u, "nickname", None) or data.username),
        date=data.date or "",
        days=data.days,
        source="手动调整",
        note=(data.note or f"管理员 {user.nickname or user.username} 手动调整"),
    ))
    log_oa_action(db, user, "调整调休天数", target_type="comp_day", target_name=data.username,
                  after_data={"username": data.username, "days": data.days, "date": data.date or "", "note": data.note},
                  summary=f"调整 {data.username} 调休 {data.days:+g} 天" + (f"（{data.note}）" if data.note else ""))
    db.commit()
    return {"success": True, "message": f"已调整 {data.username} 调休 {data.days:+g} 天"}


@router.post("/attachments")
def save_attachments(data: AttachmentSave, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.id == data.leave_id,
        OaLeaveRequest.tenant_id == user.tenant_id,
    ).first()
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
    q = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.id.in_(id_list),
        OaLeaveRequest.tenant_id == user.tenant_id,
    )
    if not _is_admin(user):
        q = q.filter(OaLeaveRequest.username == user.username)
    rows = q.all()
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
        target = db.query(User).filter(
            User.tenant_id == user.tenant_id,
            User.username == item.username,
            User.deleted_at.is_(None),
        ).first()
        if not target:
            raise HTTPException(400, f"员工账号不存在：{item.username}")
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


# ==================== 工作日历覆盖接口 ====================

class WorkdayItem(BaseModel):
    date: str
    is_workday: bool = False
    note: Optional[str] = None


class WorkdayIn(BaseModel):
    items: List[WorkdayItem] = []


@router.get("/workdays")
def list_workdays(month: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """工作日历覆盖列表（可按 YYYY-MM 过滤）"""
    q = "SELECT `date`, is_workday, note FROM oa_workday_overrides WHERE tenant_id = :t"
    params = {"t": user.tenant_id}
    if month:
        q += " AND `date` LIKE :m"
        params["m"] = f"{month}-%"
    rows = db.execute(text(q + " ORDER BY `date`"), params).mappings().all()
    return {"success": True, "data": [{
        "date": r["date"], "is_workday": bool(r["is_workday"]), "note": r["note"] or "",
    } for r in rows]}


@router.put("/workdays")
def save_workdays(body: WorkdayIn, db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    """管理员维护节假日/调休上班日历覆盖"""
    saved = 0
    for it in body.items:
        dstr = (it.date or "").strip()[:10]
        try:
            datetime.strptime(dstr, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(400, f"日期格式不正确：{it.date}")
        db.execute(text(
            "INSERT INTO oa_workday_overrides (tenant_id, `date`, is_workday, note) "
            "VALUES (:t, :d, :w, :n) ON DUPLICATE KEY UPDATE is_workday = VALUES(is_workday), note = VALUES(note)"
        ), {"t": user.tenant_id, "d": dstr, "w": 1 if it.is_workday else 0, "n": (it.note or "")[:100] or None})
        saved += 1
    if saved:
        log_oa_action(db, user, "维护工作日历", target_type="workday",
                      summary=f"更新工作日历覆盖 {saved} 天")
    db.commit()
    return {"success": True, "data": {"saved": saved}}


@router.delete("/workdays/{date_str}")
def delete_workday(date_str: str, db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    db.execute(text("DELETE FROM oa_workday_overrides WHERE tenant_id = :t AND `date` = :d"),
               {"t": user.tenant_id, "d": date_str[:10]})
    db.commit()
    return {"success": True}


# ==================== 请假校验：工作日时长 / 冲突 / 余额 ====================

def _workdays_between(db: Session, start_date, end_date, tenant_id: Optional[int]) -> float:
    """按工作日历计算请假天数（不含休息日；全为休息日时按 0.5 天计）"""
    try:
        s = start_date if isinstance(start_date, date_cls) else datetime.strptime(str(start_date)[:10], "%Y-%m-%d").date()
        e = end_date if isinstance(end_date, date_cls) else datetime.strptime(str(end_date)[:10], "%Y-%m-%d").date()
    except Exception:
        return 1.0
    if e < s:
        return 1.0
    days = 0.0
    d = s
    from datetime import timedelta
    guard = 0
    while d <= e and guard < 400:
        if not _is_rest_day(db, d.strftime("%Y-%m-%d"), tenant_id):
            days += 1.0
        d += timedelta(days=1)
        guard += 1
    if days <= 0:
        days = 0.5
    return round(days, 2)


def _annual_days_for(db: Session, tenant_id: int, username: str) -> float:
    """年假总额度：手动设置优先，否则按入职时间自动计算（满24个月 1 天，之后每满12个月 +1）"""
    year = str(datetime.now().year)
    row = db.execute(text(
        "SELECT annual_days FROM oa_leave_quota WHERE tenant_id = :t AND username = :u AND `year` = :y"
    ), {"t": tenant_id, "u": username, "y": year}).fetchone()
    if row:
        return float(row[0] or 0)
    annual = 0.0
    try:
        hire = db.execute(text(
            "SELECT hire_date FROM oa_employee_profiles WHERE tenant_id = :t AND username = :u "
            "AND hire_date IS NOT NULL ORDER BY hire_date DESC LIMIT 1"
        ), {"t": tenant_id, "u": username}).fetchone()
        if hire and hire[0]:
            s = str(hire[0]).strip().replace(".", "-").replace("/", "-")
            hd = None
            for fmt in ("%Y-%m-%d", "%Y-%m", "%Y%m", "%Y"):
                try:
                    hd = datetime.strptime(s[:10] if fmt == "%Y-%m-%d" else s, fmt)
                    break
                except ValueError:
                    continue
            if hd:
                today = datetime.now()
                months = (today.year - hd.year) * 12 + (today.month - hd.month)
                if today.day < hd.day:
                    months -= 1
                if months >= 24:
                    annual = float(1 + (months - 24) // 12)
    except Exception:
        annual = 0.0
    return annual


def _used_annual_days(db: Session, tenant_id: int, username: str, exclude_leave_id: Optional[int] = None) -> float:
    sql = ("SELECT e.leave_id, e.duration, e.unit FROM oa_leave_ext e "
           "JOIN oa_leave_requests r ON r.id = e.leave_id AND r.tenant_id = e.tenant_id "
           "WHERE e.tenant_id = :t AND e.username = :u AND r.leave_type = '年假' "
           "AND (r.status IS NULL OR r.status NOT IN ('已驳回','已撤回','已销假'))")
    params = {"t": tenant_id, "u": username}
    if exclude_leave_id:
        sql += " AND e.leave_id != :ex"
        params["ex"] = exclude_leave_id
    rows = db.execute(text(sql), params).fetchall()
    used = 0.0
    for _lid, dur, unit in rows:
        dur = float(dur or 0)
        used += dur if unit == "天" else dur / 8.0
    return round(used, 2)


def _comp_balance(db: Session, tenant_id: int, username: str) -> float:
    rows = db.query(OaCompDay).filter(
        OaCompDay.tenant_id == tenant_id,
        OaCompDay.username == username,
        OaCompDay.deleted_at.is_(None)).all()
    return round(sum((r.days or 0) for r in rows), 2)


def validate_leave_application(db: Session, username: str, leave_type: str,
                               start_date, end_date, tenant_id: int,
                               leave_id: Optional[int] = None,
                               duration_hours: Optional[float] = None) -> dict:
    """请假申请校验（重叠 / 余额），返回计算出的天数；不满足时抛 HTTPException"""
    days = _workdays_between(db, start_date, end_date, tenant_id)
    if duration_hours is not None and duration_hours > 0:
        days = round(max(0.5, duration_hours / 8.0), 2)
    # 1) 时间冲突：同一员工已存在待审批/已通过的请假单
    try:
        q = db.query(OaLeaveRequest).filter(
            OaLeaveRequest.tenant_id == tenant_id,
            OaLeaveRequest.username == username,
            OaLeaveRequest.start_date <= end_date,
            OaLeaveRequest.end_date >= start_date,
            OaLeaveRequest.status.notin_(["已驳回", "已撤回", "已销假"]),
        )
        if leave_id:
            q = q.filter(OaLeaveRequest.id != leave_id)
        conflict = q.first()
        if conflict:
            raise HTTPException(
                status_code=400,
                detail=f"请假时间与已有申请冲突（{conflict.start_date}~{conflict.end_date}，状态：{conflict.status or '待审批'}）",
            )
    except HTTPException:
        raise
    except Exception:
        pass
    # 2) 年假余额校验（额度 > 0 时校验）
    if leave_type == "年假":
        annual = _annual_days_for(db, tenant_id, username)
        if annual > 0:
            used = _used_annual_days(db, tenant_id, username, exclude_leave_id=leave_id)
            remaining = round(annual - used, 2)
            if days > remaining + 0.001:
                raise HTTPException(
                    status_code=400,
                    detail=f"年假余额不足：剩余 {remaining:g} 天，本次申请 {days:g} 天",
                )
    # 3) 调休余额校验
    if leave_type == "调休":
        bal = _comp_balance(db, tenant_id, username)
        if days > bal + 0.001:
            raise HTTPException(
                status_code=400,
                detail=f"调休余额不足：可用 {bal:g} 天，本次申请 {days:g} 天",
            )
    return {"days": days, "workdays": _workdays_between(db, start_date, end_date, tenant_id)}


# ==================== 销假（提前返岗） ====================

class LeaveCancelIn(BaseModel):
    actual_end_date: Optional[str] = None  # 实际结束日期（提前返岗）
    note: Optional[str] = None


@router.post("/{leave_id}/cancel")
def cancel_leave(leave_id: int, body: Optional[LeaveCancelIn] = None,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """销假：已通过的请假单提前返岗/结束，更新结束日期并调整调休扣减"""
    row = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.id == leave_id,
        OaLeaveRequest.tenant_id == user.tenant_id,
    ).first()
    if not row:
        raise HTTPException(404, "请假单不存在")
    if row.username != user.username and not _is_admin(user):
        raise HTTPException(403, "只能销假自己的请假单")
    if (row.status or "") != "已通过":
        raise HTTPException(400, "仅已通过的请假单可销假")
    before = {"status": row.status, "end_date": str(row.end_date)}
    note = ((body.note if body else "") or "").strip()
    actual_end = ((body.actual_end_date if body else "") or "").strip()[:10]
    if actual_end:
        try:
            ae = datetime.strptime(actual_end, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(400, "实际结束日期格式不正确")
        s_date = row.start_date if isinstance(row.start_date, date_cls) else datetime.strptime(str(row.start_date)[:10], "%Y-%m-%d").date()
        e_date = row.end_date if isinstance(row.end_date, date_cls) else datetime.strptime(str(row.end_date)[:10], "%Y-%m-%d").date()
        if ae < s_date or ae > e_date:
            raise HTTPException(400, "实际结束日期需在请假开始日期与结束日期之间")
        row.end_date = ae
    row.status = "已销假"
    stamp = f"销假（{user.nickname or user.username}）"
    if actual_end:
        stamp += f"：实际结束 {actual_end}"
    if note:
        stamp += f"：{note}"
    row.approve_note = ((row.approve_note or "") + "；" + stamp).strip("；")[:255]
    db.flush()
    # 调休类型：按实际天数重算扣减
    try:
        if row.leave_type == "调休":
            days = _workdays_between(db, row.start_date, row.end_date, user.tenant_id)
            apply_leave_decision_effects(db, row, "已通过", days=days)
    except Exception:
        pass
    log_oa_action(db, user, "销假", target_type="leave", target_id=row.id,
                  target_name=f"{row.nickname or row.username} {row.leave_type}",
                  before_data=before,
                  after_data={"status": row.status, "end_date": str(row.end_date), "note": note},
                  summary=f"销假：{row.nickname or row.username} 的{row.leave_type}申请（至 {row.end_date}）")
    db.commit()
    return {"success": True, "data": {"id": row.id, "status": row.status, "end_date": str(row.end_date)}}
