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
    return role in ("admin", "administrator")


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

    # 已通过请假单（按用户名分组），用于请假日期识别
    leaves = db.query(OaLeaveRequest).filter(OaLeaveRequest.status == "已通过").all()
    leave_map: dict = {}
    for lv in leaves:
        leave_map.setdefault(lv.username, []).append((lv.leave_type, lv.start_date, lv.end_date))

    def on_leave(username: str, d: date_cls) -> Optional[str]:
        for lv_type, s, e in leave_map.get(username, []):
            try:
                sd = s if isinstance(s, date_cls) else datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
                ed = e if isinstance(e, date_cls) else datetime.strptime(str(e)[:10], "%Y-%m-%d").date()
            except ValueError:
                continue
            if sd <= d <= ed:
                return lv_type
        return None

    upserted = 0
    rest_fixed = 0
    late_count = 0
    leave_marked = 0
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

        lv_type = on_leave(u.username, d)
        if lv_type:
            # 已通过请假优先：请假时段覆盖（按日期区间）→ 记「请假·类型」
            status, remark = "正常", f"请假·{lv_type}"
            leave_marked += 1
        elif result == "异常" and _is_rest_day(db, dstr):
            status, remark = "正常", "放假"
            rest_fixed += 1
        elif result == "异常" and _first_cin() and _is_late(_first_cin()):
            status, remark = "正常", f"迟到·{_first_cin()}"
            late_count += 1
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
    wb.close()
    return {"success": True, "data": {
        "imported": upserted,
        "rest_fixed": rest_fixed,
        "late_count": late_count,
        "leave_marked": leave_marked,
        "unknown_names": skipped_unknown,
        "message": f"已导入 {upserted} 条考勤记录（迟到 {late_count} 条）" + (f"，放假校正 {rest_fixed} 条，请假标记 {leave_marked} 条" if (rest_fixed or leave_marked) else ""),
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


def sync_leave_attendance(db: Session, username: Optional[str] = None, month: Optional[str] = None) -> int:
    """自动检测：已通过请假覆盖的日期若考勤为「异常」→ 自动改为「请假·类型」。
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
        if not lv.start_date or not lv.end_date:
            continue
        s, e = str(lv.start_date), str(lv.end_date)
        if month and (e < f"{month}-01" or s > f"{month}-31"):
            continue  # 与查询月份无交集
        atts = db.query(PerfAttendance).filter(
            PerfAttendance.username == lv.username,
            PerfAttendance.date >= s, PerfAttendance.date <= e,
            PerfAttendance.status == "异常", PerfAttendance.deleted_at.is_(None)).all()
        for a in atts:
            a.status = "正常"
            a.remark = f"请假·{lv.leave_type}"
            changed += 1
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

    # 考勤联动（所有请假类型）：审批通过 → 请假区间内的异常考勤改为「请假·类型」
    att_changed = 0
    if data.status == "已通过" and leave.start_date and leave.end_date:
        atts = db.query(PerfAttendance).filter(
            PerfAttendance.username == leave.username,
            PerfAttendance.date >= str(leave.start_date), PerfAttendance.date <= str(leave.end_date),
            PerfAttendance.status == "异常", PerfAttendance.deleted_at.is_(None)).all()
        for a in atts:
            a.status = "正常"
            a.remark = f"请假·{leave.leave_type}"
            att_changed += 1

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
