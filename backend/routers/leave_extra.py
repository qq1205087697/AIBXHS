"""OA请假扩展路由：事假附件、主管代请、调休日期、考勤导入（oa.py/oa_ext.py 为 pyc 不可改，扩展功能挂这里）"""
from datetime import datetime, date as date_cls
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user, get_current_admin_user
from models.oa import OaLeaveRequest, OaCompDay
from models.notify_bot import NotifyNode
from models.performance import PerfAttendance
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
    users = db.query(User).filter(User.deleted_at.is_(None)).all()
    user_map = {}
    for u in users:
        if u.nickname:
            user_map[str(u.nickname).strip()] = u
        user_map.setdefault(str(u.username).strip(), u)

    # 已通过请假单（按用户名分组），用于请假日期识别（带 leave_id 以查时段扩展）
    leaves = db.query(OaLeaveRequest).filter(OaLeaveRequest.status == "已通过").all()
    ext_map = _leave_ext_map(db)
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
        elif result == "异常" and _is_rest_day(db, dstr):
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


def _leave_ext_map(db: Session) -> dict:
    """请假时长扩展表：leave_id → {duration, unit, start_at, end_at}（oa_leave_ext 由 oa_ext.py 管理）"""
    from sqlalchemy import text
    try:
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
    ext = _leave_ext_map(db).get(lv.id, {})
    changed = 0
    # 1) 异常 → 请假
    atts = db.query(PerfAttendance).filter(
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
            PerfAttendance.username == lv.username, PerfAttendance.date == dstr,
            PerfAttendance.deleted_at.is_(None)).first()
        if not exists and _covers_full_day(ext, dstr, s, e):
            u = db.query(User).filter(User.username == lv.username, User.deleted_at.is_(None)).first()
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


def sync_leave_attendance(db: Session, username: Optional[str] = None, month: Optional[str] = None) -> int:
    """自动检测：已通过请假覆盖的日期若考勤为「异常」→ 自动改为「请假·类型（时段）」；
    区间内无考勤数据且请假覆盖完整时段 → 补写请假考勤记录。
    每次查看考勤/审批请假时调用，保证请假后考勤及时修正。"""
    q = db.query(OaLeaveRequest).filter(OaLeaveRequest.status == "已通过")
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
    """请假审批联动：通过时把请假区间内的异常考勤改为「请假·类型」；调休类型另扣调休天数，驳回/删除恢复"""
    leave = db.query(OaLeaveRequest).filter(OaLeaveRequest.id == data.leave_id).first()
    if not leave:
        return {"success": True, "data": {"changed": False}}
    u = db.query(User).filter(User.username == leave.username, User.deleted_at.is_(None)).first()

    # 考勤联动（所有请假类型）：审批通过 → 异常考勤改「请假·类型（时段）」+ 无考勤且覆盖完整时段则补写
    att_changed = 0
    if data.status == "已通过":
        att_changed = _apply_leave_to_attendance(db, leave)

    # 调休类型：扣/还调休天数
    if leave.leave_type == "调休":
        rec = db.query(OaCompDay).filter(
            OaCompDay.source == "请假扣除",
            OaCompDay.note == f"leave:{leave.id}",
            OaCompDay.deleted_at.is_(None)).first()
        if data.status == "已通过":
            days = abs(data.days) if data.days is not None else max(1, (leave.end_date - leave.start_date).days + 1)
            if rec:
                rec.days = -days
                rec.date = str(leave.start_date or "")
            else:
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
        elif rec:
            # 已驳回/已删除：撤销扣除记录
            db.delete(rec)
    db.commit()
    return {"success": True, "data": {"changed": True, "attendance_updated": att_changed}}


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
