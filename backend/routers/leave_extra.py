"""OA请假扩展路由：事假附件、主管代请、调休日期、考勤导入（oa.py/oa_ext.py 为 pyc 不可改，扩展功能挂这里）"""
import calendar
import io
import json
import logging
import re
from decimal import Decimal
from urllib.parse import quote
from datetime import datetime, date as date_cls, time as time_cls, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from database.database import get_db, engine
from dependencies import get_current_user, get_current_admin_user
from models.oa import (
    OaLeaveRequest, OaCompDay,
    OaAttendanceSetting, OaRoleOvertimeRule,
)
from models.notify_bot import NotifyNode
from models.permission import Role
from models.performance import PerfAttendance
from models.user import User
from services.oa_audit import log_oa_action

router = APIRouter(prefix="/oa-extra/leave", tags=["oa-extra-leave"])
logger = logging.getLogger(__name__)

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


# ==================== 打卡时段解析 & 加班分钟计算（纯函数，可单测） ====================

_HM_RE = re.compile(r"^\s*(\d{1,2})[:.](\d{2})(?:[:.]\d{1,2})?\s*$")
_RULE_TEXT_RE = re.compile(
    r"\d{1,2}[.:]\d{2}(?:[.:]\d{2})?\s*[-~～至]\s*\d{1,2}[.:]\d{2}(?:[.:]\d{2})?"
)
_MISSING_KEYS = ("漏卡", "缺卡", "未打卡", "缺签", "未签退", "未签到")


def _norm_hm(v) -> Optional[str]:
    """Excel 时间/字符串 → HH:MM；无法识别返回 None"""
    if v is None:
        return None
    if isinstance(v, time_cls):
        return v.strftime("%H:%M")
    if isinstance(v, datetime):
        return v.strftime("%H:%M")
    s = str(v).strip()
    if not s:
        return None
    m = _HM_RE.match(s)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"
    m = re.search(r"(\d{1,2}):(\d{2})", s)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"
    return None


def _hm_to_minutes(v) -> Optional[int]:
    hm = _norm_hm(v)
    if not hm:
        return None
    h, mi = hm.split(":")
    return int(h) * 60 + int(mi)


def calc_overtime_minutes(check_out, off_work: str = "18:30",
                          grace: int = 0, rounding: str = "minute") -> int:
    """按签退时间计算单个加班分钟：max(0, 签退 - 下班时间 - 宽限)。
    rounding=floor30 时向下取整到 30 分钟；默认精确到分钟（18:32→2）。"""
    co = _hm_to_minutes(check_out)
    off = _hm_to_minutes(off_work)
    if co is None or off is None:
        return 0
    minutes = co - off - max(0, int(grace or 0))
    if minutes <= 0:
        return 0
    if rounding == "floor30":
        minutes = (minutes // 30) * 30
    return max(0, minutes)


def _extract_punches(row: tuple):
    """解析飞书考勤详情行的三个打卡时段（列 base=4/7/10：签到/签退/结果）。
    返回 (punches, first_cin, last_cout, missing_punch)"""
    punches: list = []
    first_cin: Optional[str] = None
    last_cout: Optional[str] = None
    missing = 0
    for base in (4, 7, 10):
        cin_raw = row[base] if len(row) > base else None
        cout_raw = row[base + 1] if len(row) > base + 1 else None
        cres = str(row[base + 2]).strip() if len(row) > base + 2 and row[base + 2] else ""
        cin = _norm_hm(cin_raw)
        cout = _norm_hm(cout_raw)
        if cin and not first_cin:
            first_cin = cin
        if cout:
            last_cout = cout
        if cin or cout or cres:
            punches.append({"in": cin, "out": cout, "result": cres or None})
        if any(k in cres for k in _MISSING_KEYS):
            missing = 1
    result_txt = str(row[13]).strip() if len(row) > 13 and row[13] else ""
    if any(k in result_txt for k in ("漏卡", "缺卡", "未打卡", "缺签")):
        missing = 1
    return punches, first_cin, last_cout, missing


def _clean_rule_text(s: str) -> str:
    # 飞书规则单元格常带结尾分号，如 "09:01:00-18:30:00;"
    return s.strip().rstrip(";；").strip()[:100]


def _extract_group_rule(row: tuple):
    """识别考勤组名称与考勤规则。
    飞书「考勤详情表」固定列：C(index2)=考勤组（可能是「全员考勤模板」或部门组如「仓库」），
    D(index3)=考勤规则（如 09:01:00-18:30:00;）。优先按固定列取，列缺失时再全文本兜底。"""
    group_name: Optional[str] = None
    rule_text: Optional[str] = None
    if len(row) > 2 and isinstance(row[2], str) and row[2].strip():
        group_name = row[2].strip()[:100]
    if len(row) > 3 and isinstance(row[3], str) and row[3].strip():
        rule_text = _clean_rule_text(row[3])
    if group_name and rule_text:
        return group_name, rule_text
    # 兜底：表头位置变化时按特征文本识别
    for cv in row:
        if not isinstance(cv, str):
            continue
        s = cv.strip()
        if not s or len(s) > 100:
            continue
        if rule_text is None and _RULE_TEXT_RE.search(s):
            rule_text = _clean_rule_text(s)
        if group_name is None and ("考勤组" in s or "考勤模板" in s):
            group_name = s
    return group_name, rule_text


def _row_to_json(row: tuple) -> Optional[str]:
    def _safe(v):
        if v is None:
            return None
        if isinstance(v, (datetime, date_cls, time_cls)):
            return v.isoformat()
        return str(v)
    try:
        return json.dumps([_safe(v) for v in row], ensure_ascii=False)[:20000]
    except Exception:
        return None


@router.post("/attendance/import")
async def attendance_import(file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    """导入飞书考勤结果统计 Excel（考勤详情表）→ 考勤记录：
    - 按「该日考勤结果」写 正常/异常
    - 周末是否休息以「正常放假通知」节点（NotifyNode）/工作日历覆盖为准；
      无放假节点的周六周日（如大小周上班周六）按正常工作日处理，不再一律算放假
    - 异常但命中放假通知节点 → 不写个人考勤，日历由放假节点渲染「假·节点名」，
      同时清除旧版本误写的「正常·放假」记录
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

        # 解析全部打卡时段 / 首签 / 最后签退 / 漏卡标记 / 考勤组与规则（加班导出依据）
        punches, first_cin, last_cout, missing_punch = _extract_punches(row)
        group_name, rule_text = _extract_group_rule(row)
        raw_json = _row_to_json(row)
        day_late_count = 0

        # 迟到判定：考勤结果异常时，首个签到时间落在 09:00~09:30 → 迟到（不算异常）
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
            # 法定/公司放假节点（如「正常放假通知」的大小周时段）：不写个人考勤记录，
            # 日历直接显示节点标签「假·节点名」；顺手清除旧版本误写的「正常·放假」记录
            db.query(PerfAttendance).filter(
                PerfAttendance.user_id == u.id, PerfAttendance.date == dstr,
                PerfAttendance.deleted_at.is_(None)).delete()
            rest_fixed += 1
            continue
        elif result == "异常" and first_cin and _is_late(first_cin):
            status, remark = "正常", f"迟到·{first_cin}"
            day_late_count = 1
            late_count += 1
        elif result == "异常" and first_cin and _late_within_3h(first_cin):
            # 晚到 3 小时以内：保持异常待审批；自动生成请假申请，通过后联动改为「请假·类型」
            status, remark = "异常", None
            auto_late_cin = first_cin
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
            check_in=first_cin,
            check_out=last_cout,
            punches_json=json.dumps(punches, ensure_ascii=False) if punches else None,
            late_count=day_late_count,
            missing_punch=missing_punch,
            attendance_group=group_name,
            rule_text=rule_text,
            raw_json=raw_json,
        ))
        upserted += 1
    db.commit()

    # 晚到 3 小时以内：自动生成请假申请（事假，待审批；通过后考勤联动改为「请假·类型」）
    # 同时按「09:00~实际签到」以 0.5h 为单位计算请假时长写入 oa_leave_ext；
    # 历史已生成但缺时长扩展的单据在重新导入时自愈补算（已有人工时长不覆盖）
    created_auto = 0
    for u, dstr, cin in auto_leaves:
        exists = db.query(OaLeaveRequest).filter(
            OaLeaveRequest.username == u.username,
            OaLeaveRequest.tenant_id == user.tenant_id,
            OaLeaveRequest.start_date == dstr, OaLeaveRequest.end_date == dstr,
            OaLeaveRequest.reason.like("考勤晚到自动生成%")).first()
        if exists:
            _ensure_auto_leave_ext(db, exists)
            continue
        row = OaLeaveRequest(
            tenant_id=getattr(u, "tenant_id", 0) or 0,
            username=u.username,
            nickname=(getattr(u, "nickname", None) or u.username),
            leave_type="事假",
            start_date=dstr, end_date=dstr,
            reason=f"考勤晚到自动生成（签到 {cin}，晚到 3 小时以内）",
            status="待审批",
        )
        db.add(row)
        db.flush()
        _ensure_auto_leave_ext(db, row)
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
        + (f"，放假日跳过/清理 {rest_fixed} 条，请假标记 {leave_marked} 条" if (rest_fixed or leave_marked) else "")
        + (f"，自动生成请假申请 {created_auto} 条" if created_auto else ""),
    }}

# ==================== 调休日期（与年假额度对应展示） ====================

def _find_holiday_node(db: Session, date_str: str, tenant_id: Optional[int] = None):
    """命中该日期的放假通知节点 NotifyNode（按租户隔离，兼容 tenant_id 为空的全局节点）"""
    q = db.query(NotifyNode).filter(
        NotifyNode.start_date <= date_str, NotifyNode.end_date >= date_str)
    if tenant_id is not None:
        q = q.filter((NotifyNode.tenant_id == tenant_id) | (NotifyNode.tenant_id.is_(None)))
    return q.first()


def _is_rest_day(db: Session, date_str: str, tenant_id: Optional[int] = None) -> bool:
    """休息日判定（与考勤日历的「假·节点名」标签保持同一口径）：
    1) 工作日历覆盖优先：oa_workday_overrides 中 is_workday=1 调休上班 / 0 放假
    2) 其次命中放假通知节点 NotifyNode（如「正常放假通知」的大小周/法定假日时段）
    3) 其余日期一律为正常工作日——包括无放假节点的周六周日（大小周上班周六），
       不再按星期几默认周末休息
    """
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return False
    ov = _workday_override(db, date_str, tenant_id)
    if ov is not None:
        return not bool(ov.get("is_workday"))
    return bool(_find_holiday_node(db, date_str, tenant_id))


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


# ==================== 删除/驳回/撤回/销假后的考勤备注回退 ====================

# 这些状态意味着请假单不再是「已通过」有效单，需要回退其写入的考勤标记
_LEAVE_REVERT_STATUSES = ("已删除", "已驳回", "已撤回", "已销假")


def _is_late_checkin(cin: Optional[str]) -> bool:
    """首签 09:00~09:30（含边界）→ 迟到，口径与 attendance_import 内嵌判定一致"""
    try:
        t = datetime.strptime((cin or "")[:5], "%H:%M").time()
        return time_cls(9, 0) <= t <= time_cls(9, 30)
    except ValueError:
        return False


def _late_within_3h_checkin(cin: Optional[str]) -> bool:
    """首签 09:30~12:00（不含 09:30）→ 3 小时内晚到，口径与 attendance_import 一致"""
    try:
        t = datetime.strptime((cin or "")[:5], "%H:%M").time()
        return time_cls(9, 30) < t <= time_cls(12, 0)
    except ValueError:
        return False


def _attendance_exception_detail(row: list) -> Optional[str]:
    """复刻导入路由的异常明细拼接：时段1/2/3 签到、签退与结果（列 base=4/7/10）"""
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
    return "；".join(parts) or None


def _classify_attendance_raw(row: list):
    """按 attendance_import 同一套规则，从飞书原始 14 列数组重建当日分类。
    纯函数：不查库、不删行、不触发自动请假建单。
    返回 (status, remark, late_count)；第 14 列结果无法识别时返回 (None, None, 0)。"""
    result = str(row[13]).strip() if len(row) > 13 and row[13] else ""
    _punches, first_cin, _last_cout, _missing = _extract_punches(row)
    if result == "异常" and first_cin and _is_late_checkin(first_cin):
        return "正常", f"迟到·{first_cin}", 1
    if result == "异常" and first_cin and _late_within_3h_checkin(first_cin):
        # 与导入落库一致：保持异常并追加晚到说明（恢复路径不会自动建请假单）
        detail = _attendance_exception_detail(row) or "异常详情"
        remark = (detail + f"；晚到{first_cin}（3小时内）→ 已自动生成请假申请，待审批")[:200]
        return "异常", remark, 0
    if result == "正常":
        return "正常", None, 0
    if result == "异常":
        return "异常", _attendance_exception_detail(row), 0
    return None, None, 0


def _revert_leave_attendance(db: Session, leave,
                             date_from: Optional[str] = None,
                             date_to: Optional[str] = None) -> int:
    """请假单失效（删除/驳回/撤回/销假）后，回退由该单写入的「请假·类型」考勤标记，
    使考勤行恢复到飞书原始导入状态。不 commit，由调用方统一提交。

    精确性规则（避免误清）：
    1. 只处理本单区间（或显式给定的销假尾段）内 remark 以「请假·」开头的考勤行；
    2. 同日若存在其他有效「已通过」请假单覆盖 → 备注改挂到剩余单据，不清除；
    3. 无其他单覆盖且为联动补写的合成行（无 raw_json、无打卡时间）→ 删除该行；
    4. 其余行按 raw_json 复刻导入分类恢复 status/remark/late_count；其中休息日/放假节点
       的原始异常行按导入口径删除；raw 缺失或解析失败时保守恢复为异常并清空请假备注。
    单行异常只记日志不抛出，避免阻断删单/审批/销假主流程。
    """
    if not getattr(leave, "start_date", None) or not getattr(leave, "end_date", None):
        return 0
    d_from = date_from or str(leave.start_date)[:10]
    d_to = date_to or str(leave.end_date)[:10]
    tid = getattr(leave, "tenant_id", None)
    uname = leave.username
    try:
        other_leaves = db.query(OaLeaveRequest).filter(
            OaLeaveRequest.tenant_id == tid,
            OaLeaveRequest.username == uname,
            OaLeaveRequest.status == "已通过",
            OaLeaveRequest.id != leave.id,
            OaLeaveRequest.start_date <= d_to,
            OaLeaveRequest.end_date >= d_from,
        ).order_by(OaLeaveRequest.id.asc()).all()
        ext_map = _leave_ext_map(db, tid)
        atts = db.query(PerfAttendance).filter(
            PerfAttendance.tenant_id == tid,
            PerfAttendance.username == uname,
            PerfAttendance.date >= d_from,
            PerfAttendance.date <= d_to,
            PerfAttendance.deleted_at.is_(None),
            PerfAttendance.remark.like("请假·%"),
        ).all()
    except Exception as e:
        logger.warning("回退请假考勤：查询失败 leave=%s: %s", getattr(leave, "id", "?"), e)
        return 0

    reverted = 0
    for a in atts:
        try:
            dstr = str(a.date)[:10]
            cover = None
            for o in other_leaves:
                os_ = str(o.start_date)[:10]
                oe_ = str(o.end_date)[:10]
                if os_ <= dstr <= oe_:
                    cover = o
                    break
            if cover is not None:
                # 同日仍有其他有效请假单覆盖：备注改挂到剩余单据，保留请假语义
                a.status = "正常"
                a.remark = _leave_remark(
                    cover.leave_type, ext_map.get(cover.id, {}), dstr,
                    str(cover.start_date)[:10], str(cover.end_date)[:10])
                reverted += 1
                continue

            has_raw = bool((a.raw_json or "").strip())
            has_punch = bool((a.check_in or "").strip() or (a.check_out or "").strip())
            if not has_raw and not has_punch:
                # _apply_leave_to_attendance 无考勤行时补写的合成请假记录：直接删除
                db.delete(a)
                reverted += 1
                continue

            if has_raw:
                try:
                    raw_row = json.loads(a.raw_json)
                except (ValueError, TypeError):
                    raw_row = None
                if isinstance(raw_row, list) and len(raw_row) > 13:
                    raw_result = str(raw_row[13]).strip() if raw_row[13] else ""
                    # 休息日/放假节点的原始异常行：考勤导入本就会删除该日记录
                    if raw_result == "异常" and _is_rest_day(db, dstr, tid):
                        db.delete(a)
                        reverted += 1
                        continue
                    new_status, new_remark, new_late = _classify_attendance_raw(raw_row)
                    if new_status is not None:
                        a.status = new_status
                        a.remark = new_remark
                        a.late_count = new_late or 0
                        reverted += 1
                        continue
                # raw 结构无法识别：落入保守兜底

            # 无 raw（但保留了打卡列）或 raw 解析失败：请假联动只改过 status/remark，逆操作恢复为异常
            a.status = "异常"
            a.remark = None
            reverted += 1
        except Exception as e:
            logger.warning("回退请假考勤单行失败 leave=%s att=%s: %s",
                           getattr(leave, "id", "?"), getattr(a, "id", "?"), e)
            continue
    return reverted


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
    - 已删除/已驳回/已撤回/已销假：回退请假写入的考勤标记（同日有其他有效单则改挂），
      并撤销调休扣除记录
    """
    att_changed = 0
    if status == "已通过":
        att_changed = _apply_leave_to_attendance(db, leave)
    elif status in _LEAVE_REVERT_STATUSES:
        att_changed = _revert_leave_attendance(db, leave)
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
        # 代请时段 → 按工作时段重叠计算时长（0.5h 单位）落 oa_leave_ext，供考勤导出读取
        try:
            proxy_hours = _work_period_hours(item.start_at, item.end_at)
            db.execute(text(
                "INSERT INTO oa_leave_ext (tenant_id, leave_id, username, duration, unit, start_at, end_at) "
                "VALUES (:t, :i, :u, :d, '小时', :sa, :ea) "
                "ON DUPLICATE KEY UPDATE duration = VALUES(duration), unit = VALUES(unit), "
                "start_at = VALUES(start_at), end_at = VALUES(end_at)"
            ), {
                "t": getattr(user, "tenant_id", 0) or 0, "i": row.id,
                "u": item.username, "d": proxy_hours,
                "sa": item.start_at[:16], "ea": item.end_at[:16],
            })
        except Exception as _e:
            print("主管代请时长扩展保存跳过:", _e)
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
    ae: Optional[date_cls] = None
    old_end = row.end_date if isinstance(row.end_date, date_cls) else (
        datetime.strptime(str(row.end_date)[:10], "%Y-%m-%d").date() if row.end_date else None)
    if actual_end:
        try:
            ae = datetime.strptime(actual_end, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(400, "实际结束日期格式不正确")
        s_date = row.start_date if isinstance(row.start_date, date_cls) else datetime.strptime(str(row.start_date)[:10], "%Y-%m-%d").date()
        e_date = old_end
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
    # 考勤联动：提前返岗时只清理被截掉尾段（actual_end+1 ~ 原结束日）的请假标记；
    # 整单销假（未填实际结束日，或实际结束日等于原结束日）则回退整个请假区间
    try:
        if ae is not None and old_end is not None and ae < old_end:
            tail_from = (ae + timedelta(days=1)).strftime("%Y-%m-%d")
            _revert_leave_attendance(
                db, row, date_from=tail_from, date_to=old_end.strftime("%Y-%m-%d"))
        else:
            _revert_leave_attendance(db, row)
    except Exception as _re:
        logger.warning("销假考勤回退失败 leave=%s: %s", row.id, _re)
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


# ==================== 加班计算 & 角色加班费设置 ====================

DEFAULT_OFF_WORK = "18:30"
DEFAULT_ATTENDANCE_GROUP = "全员考勤模板"
DEFAULT_RULE_TEXT = "09:00-18:30"
# 加班抵扣请假：默认仅事假、病假参与；请假时长以小时计、最小单位 0.5 小时
DEFAULT_OFFSET_LEAVE_TYPES = ["事假", "病假"]
LEAVE_TYPE_CHOICES = ["事假", "病假", "年假", "调休", "婚假", "产假", "其他"]


class OtRoleRuleIn(BaseModel):
    role_id: int
    eligible: bool = False
    hourly_rate: Optional[float] = None


class OtSettingIn(BaseModel):
    off_work_time: str = DEFAULT_OFF_WORK
    grace_minutes: int = 0
    rounding: str = "minute"  # minute / floor30
    count_rest_day: bool = False
    ot_offset_leave: bool = False
    ot_offset_leave_types: List[str] = DEFAULT_OFFSET_LEAVE_TYPES
    rules: List[OtRoleRuleIn] = []


def _tenant_id(user: User) -> int:
    return user.tenant_id if user.tenant_id is not None else 0


def _parse_offset_types(raw: Optional[str]) -> List[str]:
    if not raw:
        return list(DEFAULT_OFFSET_LEAVE_TYPES)
    return [t.strip() for t in str(raw).split(",") if t.strip()]


def _get_ot_setting(db: Session, tenant_id: int) -> dict:
    row = db.query(OaAttendanceSetting).filter(
        OaAttendanceSetting.tenant_id == tenant_id,
        OaAttendanceSetting.deleted_at.is_(None),
    ).first()
    if row:
        return {
            "off_work_time": row.off_work_time or DEFAULT_OFF_WORK,
            "grace_minutes": int(row.grace_minutes or 0),
            "rounding": row.rounding or "minute",
            "count_rest_day": bool(row.count_rest_day),
            "ot_offset_leave": bool(getattr(row, "ot_offset_leave", 0) or 0),
            "ot_offset_leave_types": _parse_offset_types(
                getattr(row, "ot_offset_leave_types", None)),
        }
    return {"off_work_time": DEFAULT_OFF_WORK, "grace_minutes": 0,
            "rounding": "minute", "count_rest_day": False,
            "ot_offset_leave": False,
            "ot_offset_leave_types": list(DEFAULT_OFFSET_LEAVE_TYPES)}


def _user_role_rule(db: Session, user: User, tenant_id: int):
    """解析用户角色（优先 role_id 外键，兼容旧 role 字符串→Role.code）及其加班费规则"""
    role = None
    rid = getattr(user, "role_id", None)
    if rid:
        role = db.query(Role).filter(Role.id == rid, Role.deleted_at.is_(None)).first()
    if role is None:
        legacy = (getattr(user, "role", "") or "").strip()
        if legacy:
            q = db.query(Role).filter(Role.code == legacy, Role.deleted_at.is_(None))
            if tenant_id is not None:
                q = q.filter(Role.tenant_id == tenant_id)
            role = q.first()
    rule = None
    if role is not None:
        rule = db.query(OaRoleOvertimeRule).filter(
            OaRoleOvertimeRule.tenant_id == tenant_id,
            OaRoleOvertimeRule.role_id == role.id,
            OaRoleOvertimeRule.deleted_at.is_(None),
        ).first()
    return role, rule


@router.get("/overtime-settings")
def get_overtime_settings(db: Session = Depends(get_db),
                          admin: User = Depends(get_current_admin_user)):
    """加班全局设置 + 当前租户全部角色的加班费规则（未配置的角色默认不享有）"""
    tid = _tenant_id(admin)
    setting = _get_ot_setting(db, tid)
    roles = db.query(Role).filter(
        Role.tenant_id == tid, Role.deleted_at.is_(None)
    ).order_by(Role.sort_order.asc(), Role.id.asc()).all()
    rules = {r.role_id: r for r in db.query(OaRoleOvertimeRule).filter(
        OaRoleOvertimeRule.tenant_id == tid,
        OaRoleOvertimeRule.deleted_at.is_(None),
    ).all()}
    role_list = []
    for role in roles:
        rule = rules.get(role.id)
        role_list.append({
            "role_id": role.id,
            "name": role.name,
            "code": role.code,
            "is_system": bool(role.is_system),
            "eligible": bool(rule.eligible) if rule else False,
            "hourly_rate": float(rule.hourly_rate) if rule and rule.hourly_rate is not None else None,
        })
    return {"success": True, "data": {"setting": setting, "roles": role_list}}


@router.put("/overtime-settings")
def save_overtime_settings(body: OtSettingIn, db: Session = Depends(get_db),
                           admin: User = Depends(get_current_admin_user)):
    """保存加班计算口径与角色加班费规则（upsert，幂等）"""
    tid = _tenant_id(admin)
    off = (body.off_work_time or "").strip()
    if _hm_to_minutes(off) is None:
        raise HTTPException(400, "下班起算时间格式应为 HH:MM，如 18:30")
    if body.rounding not in ("minute", "floor30"):
        raise HTTPException(400, "取整方式不合法")
    if not (0 <= int(body.grace_minutes or 0) <= 120):
        raise HTTPException(400, "宽限分钟数需在 0~120 之间")

    offset_types: List[str] = []
    for t in (body.ot_offset_leave_types or []):
        t = (t or "").strip()
        if not t:
            continue
        if t not in LEAVE_TYPE_CHOICES:
            raise HTTPException(400, f"不支持的请假类型：{t}")
        if t not in offset_types:
            offset_types.append(t)
    if body.ot_offset_leave and not offset_types:
        raise HTTPException(400, "开启加班抵扣请假时，至少需要选择一种参与抵扣的请假类型")

    setting = db.query(OaAttendanceSetting).filter(
        OaAttendanceSetting.tenant_id == tid,
        OaAttendanceSetting.deleted_at.is_(None),
    ).first()
    if setting is None:
        setting = OaAttendanceSetting(tenant_id=tid)
        db.add(setting)
    setting.off_work_time = off
    setting.grace_minutes = int(body.grace_minutes or 0)
    setting.rounding = body.rounding
    setting.count_rest_day = 1 if body.count_rest_day else 0
    setting.ot_offset_leave = 1 if body.ot_offset_leave else 0
    setting.ot_offset_leave_types = ",".join(offset_types or DEFAULT_OFFSET_LEAVE_TYPES)
    setting.updated_by = admin.username

    role_ids = [r.role_id for r in body.rules]
    valid_roles = db.query(Role).filter(
        Role.tenant_id == tid, Role.id.in_(role_ids), Role.deleted_at.is_(None)
    ).all() if role_ids else []
    valid_ids = {r.id for r in valid_roles}
    for item in body.rules:
        if item.role_id not in valid_ids:
            raise HTTPException(400, f"角色不存在或不属于当前租户：id={item.role_id}")
        rate = None
        if item.eligible:
            if item.hourly_rate is None or item.hourly_rate < 0:
                raise HTTPException(400, "开启加班费的角色必须填写不小于 0 的单价（元/小时）")
            rate = Decimal(str(item.hourly_rate))
        rule = db.query(OaRoleOvertimeRule).filter(
            OaRoleOvertimeRule.tenant_id == tid,
            OaRoleOvertimeRule.role_id == item.role_id,
            OaRoleOvertimeRule.deleted_at.is_(None),
        ).first()
        if rule is None:
            rule = OaRoleOvertimeRule(tenant_id=tid, role_id=item.role_id)
            db.add(rule)
        rule.eligible = 1 if item.eligible else 0
        rule.hourly_rate = rate
        rule.updated_by = admin.username

    db.commit()
    return {"success": True, "message": "加班与加班费设置已保存"}


# ==================== 考勤加班表导出（对标飞书参考格式：明细 + 月度汇总） ====================

def _rec_late_missing(rec: Optional[PerfAttendance]):
    late = int(rec.late_count or 0) if rec else 0
    missing = int(rec.missing_punch or 0) if rec else 0
    remark = (rec.remark or "") if rec else ""
    if late == 0 and remark.startswith("迟到"):
        late = 1
    if "漏卡" in remark or "缺卡" in remark:
        missing = max(missing, 1)
    return late, missing


def _rec_check_in(rec: Optional[PerfAttendance]) -> Optional[str]:
    if rec and rec.check_in:
        return rec.check_in
    # 兼容旧导入：异常备注中含「签到HH:MM」时段文本，取第一个
    if rec and rec.remark:
        times = re.findall(r"签到\s*(\d{1,2}:\d{2})", rec.remark)
        if times:
            return times[0]
    return None


def _rec_check_out(rec: Optional[PerfAttendance]) -> Optional[str]:
    if rec and rec.check_out:
        return rec.check_out
    # 兼容旧导入：异常备注中含「签退HH:MM」时段文本，取最后一个
    if rec and rec.remark:
        times = re.findall(r"签退\s*(\d{1,2}:\d{2})", rec.remark)
        if times:
            return times[-1]
    return None


def _leave_ext_day_interval(ext: Optional[dict], ds: str):
    """解析 oa_leave_ext.start_at/end_at（'YYYY-MM-DD HH:MM' 或 'HH:MM'），
    返回请假区间在 ds(YYYY-MM-DD) 当天裁剪后的 (start_min, end_min)；无完整起止返回 None。"""
    if not ext:
        return None
    s_txt, e_txt = ext.get("start_at"), ext.get("end_at")
    if not s_txt or not e_txt:
        return None

    def _parse(v):
        v = str(v).strip()
        m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})", v)
        if m:
            return m.group(1), int(m.group(2)) * 60 + int(m.group(3))
        m = re.match(r"(\d{1,2}):(\d{2})", v)
        if m:
            return ds, int(m.group(1)) * 60 + int(m.group(2))
        return None

    s, e = _parse(s_txt), _parse(e_txt)
    if not s or not e:
        return None
    s_day, s_min = s
    e_day, e_min = e
    if e_day < ds or s_day > ds:
        return None
    start_min = 0 if s_day < ds else s_min
    end_min = 24 * 60 if e_day > ds else e_min
    if end_min < start_min:
        return None
    return start_min, end_min


def _leave_covers_early_checkout(day_leaves: list, ext_map: dict, ds: str,
                                  cout_min: int, off_min: int) -> bool:
    """早签退形成的未在岗窗口 [cout_min, off_min] 是否被当天已通过请假覆盖。

    有精确 ext 时段的按区间相交判断（如上午晚到自动假 09:00-09:43 不覆盖下午 15:30 早走）；
    无 ext 或 ext 无完整起止时间的请假按整日覆盖。
    """
    for lv in day_leaves or []:
        ext = (ext_map or {}).get(getattr(lv, "id", None))
        if not ext or not ext.get("start_at") or not ext.get("end_at"):
            return True  # 无精确时段 → 整日请假覆盖
        interval = _leave_ext_day_interval(ext, ds)
        if interval is None:
            continue
        s_min, e_min = interval
        if s_min <= off_min and e_min >= cout_min:
            return True
    return False


def _early_checkout_missing(rec: Optional[PerfAttendance], day_leaves: list,
                            ext_map: dict, ds: str, is_rest: bool,
                            off_work: str = DEFAULT_OFF_WORK) -> int:
    """签退早于下班时间且无对应时段请假 → 导出态记 1 次漏卡（只读计算，不回写数据库）。

    休息日不判；无签退时间（含全天无打卡的「/」异常行）不在本规则范围。
    """
    if is_rest:
        return 0
    cout = _hm_to_minutes(_rec_check_out(rec))
    off = _hm_to_minutes(off_work)
    if cout is None or off is None or cout >= off:
        return 0
    if _leave_covers_early_checkout(day_leaves, ext_map, ds, cout, off):
        return 0
    return 1


def _round_half_hour(x: Optional[float]) -> float:
    """请假时长最小单位 0.5 小时：四舍五入到最近的 0.5 的倍数（如 0.87→1.0、0.72→0.5）"""
    from decimal import Decimal, ROUND_HALF_UP
    v = Decimal(str(float(x or 0)))
    return float((v * 2).quantize(Decimal("1"), rounding=ROUND_HALF_UP) / 2)


# 考勤晚到自动生成的请假单事由前缀与签到时间解析（如「考勤晚到自动生成（签到 09:58，晚到 3 小时以内）」）
AUTO_LATE_LEAVE_PREFIX = "考勤晚到自动生成"
_AUTO_LATE_CIN_RE = re.compile(r"签到\s*(\d{1,2}):(\d{2})")
# 标准上班时间 09:00；晚到时长 = 签到 - 09:00
_STANDARD_START_MIN = 9 * 60


def _auto_late_check_in(reason: Optional[str]) -> Optional[str]:
    """从自动生成请假单事由中提取签到时间 HH:MM；非自动请假或解析失败返回 None"""
    if not reason or AUTO_LATE_LEAVE_PREFIX not in reason:
        return None
    m = _AUTO_LATE_CIN_RE.search(reason)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return f"{hh:02d}:{mm:02d}"
    return None


def _late_minutes_to_hours(cin: str) -> Optional[float]:
    """签到 HH:MM 相对 09:00 的晚到小时数（0.5 小时四舍五入，最小 0.5）；准时/无法解析返回 None"""
    try:
        hh, mm = map(int, cin.split(":")[:2])
    except (ValueError, AttributeError):
        return None
    minutes = hh * 60 + mm - _STANDARD_START_MIN
    if minutes <= 0:
        return None
    return max(0.5, _round_half_hour(minutes / 60.0))


def _auto_late_leave_hours(reason: Optional[str]) -> Optional[float]:
    """自动晚到请假单 → 请假时长（小时，0.5 单位）"""
    cin = _auto_late_check_in(reason)
    return _late_minutes_to_hours(cin) if cin else None


def _ensure_auto_leave_ext(db: Session, lv) -> bool:
    """为「考勤晚到自动生成」请假单补写 oa_leave_ext 时长（09:00~签到，0.5h 取整）。

    已有 ext 行（含人工修改过的时长）一律不覆盖。返回是否新写入。
    """
    cin = _auto_late_check_in(getattr(lv, "reason", None))
    lid = getattr(lv, "id", None)
    if not cin or not lid:
        return False
    existed = db.execute(text(
        "SELECT 1 FROM oa_leave_ext WHERE leave_id = :i"), {"i": lid}).first()
    if existed:
        return False
    hours = _late_minutes_to_hours(cin)
    if hours is None:
        return False
    dstr = str(getattr(lv, "start_date", ""))[:10]
    db.execute(text(
        "INSERT INTO oa_leave_ext (tenant_id, leave_id, username, duration, unit, start_at, end_at) "
        "VALUES (:t, :i, :u, :d, '小时', :sa, :ea)"
    ), {
        "t": getattr(lv, "tenant_id", 0) or 0, "i": lid,
        "u": getattr(lv, "username", "") or "", "d": hours,
        "sa": f"{dstr} 09:00", "ea": f"{dstr} {cin}",
    })
    return True


def _work_period_hours(ps: str, pe: str) -> float:
    """按工作时段 09:00~12:30、14:00~18:30 计算起止时间的重叠小时（0.5 单位，单日最低 0.5）。

    与 oa_ext._work_hours / 前端 autoDuration 同口径，供主管代请等后端建单场景使用。
    """
    from datetime import datetime as _dt, time as _time, timedelta as _td
    try:
        s = _dt.strptime((ps or "")[:16], "%Y-%m-%d %H:%M")
        e = _dt.strptime((pe or "")[:16], "%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return 8.0
    if e <= s:
        return 0.5
    total = 0.0
    d = s.date()
    while d <= e.date():
        for ws_t, we_t in ((_time(9, 0), _time(12, 30)), (_time(14, 0), _time(18, 30))):
            ws, we = _dt.combine(d, ws_t), _dt.combine(d, we_t)
            ov_s, ov_e = max(s, ws), min(e, we)
            if ov_e > ov_s:
                total += (ov_e - ov_s).total_seconds() / 60.0
        d += _td(days=1)
    return max(0.5, _round_half_hour(total / 60.0))


def _leave_hours_for_user(leaves: list, ext_map: dict,
                          start_d: date_cls, end_d: date_cls,
                          offset_types: set):
    """汇总单个员工在 [start_d, end_d] 区间内已通过请假的逐日小时数。

    返回 dict：
      daily   {YYYY-MM-DD: 小时}（同一天多张假单累加，值为 0.5 的整数倍）
      total   请假总小时
      eligible 可参与加班抵扣的假别小时（offset_types 内）
      items   [(leave_type, 区间内小时, 是否可抵扣)]
    时长来源：oa_leave_ext.duration（单位 小时/天，1 天=8h）优先；
    无扩展时长时按覆盖的每个自然日 8 小时（整日请假）。
    """
    daily: dict = {}
    items: list = []
    total = 0.0
    eligible = 0.0

    def _add_day(ds: str, hours: float):
        daily[ds] = round(daily.get(ds, 0.0) + hours, 2)

    for lv in leaves:
        try:
            ls = datetime.strptime(str(lv.start_date)[:10], "%Y-%m-%d").date()
            le = datetime.strptime(str(lv.end_date)[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            continue
        if le < start_d or ls > end_d:
            continue
        s = max(ls, start_d)
        e = min(le, end_d)
        n_in = (e - s).days + 1
        if n_in <= 0:
            continue
        ext = ext_map.get(lv.id) or {}
        raw_duration = ext.get("duration")
        if raw_duration:
            dur = float(raw_duration)
            if (ext.get("unit") or "小时") == "天":
                dur *= 8.0
            total_days = max(1, (le - ls).days + 1)
            dur_in = dur * n_in / total_days  # 跨月/跨区间按覆盖天数比例切分
        else:
            # 无时长扩展：考勤晚到自动生成的单日请假按「签到−09:00」算实际晚到时长；
            # 其余老请假单按覆盖自然日 8h（整日请假）兜底
            auto_hours = _auto_late_leave_hours(getattr(lv, "reason", None))
            if auto_hours is not None and (le - ls).days == 0:
                dur_in = auto_hours
            else:
                dur_in = 8.0 * n_in
        # 逐日分配：每日先按 0.5h 取整，最后一天补残差，保证合计等于取整后的总时长
        target_total = _round_half_hour(dur_in)
        per = _round_half_hour(target_total / n_in) if n_in else target_total
        assigned = 0.0
        cur = s
        idx = 0
        while cur <= e:
            idx += 1
            if idx == n_in:
                h = _round_half_hour(target_total - assigned)
            else:
                h = per
                assigned = round(assigned + h, 2)
            if h > 0:
                _add_day(cur.strftime("%Y-%m-%d"), h)
            cur = date_cls.fromordinal(cur.toordinal() + 1)
        ltype = (lv.leave_type or "其他").strip()
        is_eligible = ltype in offset_types
        items.append((ltype, target_total, is_eligible))
        total = round(total + target_total, 2)
        if is_eligible:
            eligible = round(eligible + target_total, 2)

    return {"daily": daily, "total": total, "eligible": eligible, "items": items}


@router.get("/attendance/export-overtime")
def export_overtime_attendance(month: Optional[str] = None,
                               start_date: Optional[str] = None,
                               end_date: Optional[str] = None,
                               user_id: Optional[int] = None,
                               db: Session = Depends(get_db),
                               admin: User = Depends(get_current_admin_user)):
    """导出对标参考格式的考勤加班 Excel（一人一 sheet）：
    - 首位「月度汇总」：办公区域/上班天数/实际天数/迟到次数/漏卡次数/请假时长/加班抵扣/加班时长/单价/加班费/提成，
      姓名可点击跳转；按办公区域（办公室→仓库）排序
    - 其后每位员工一个独立 sheet（以姓名命名）：区间内每天一行的 13 列考勤加班明细，
      F 列为联动请假申请记录的当日请假时长（小时），G/H 为迟到/漏卡次数，L/M 在该员工 sheet 内纵向合并合计；
      签退早于下班时间且无对应时段请假的日期记 1 次漏卡（导出态实时判定）；
      角色未勾选「享有加班费」时该员工单个/合计加班分钟与小时全部为 0；
      开启「加班抵扣请假」时 sheet 末尾写出抵扣计算块
    - 时间范围：传 month=YYYY-MM 导整月，或传 start_date/end_date=YYYY-MM-DD 导任意区间
    """
    # ---------- 时间范围解析：start_date/end_date 优先，否则用 month ----------
    if start_date or end_date:
        if not (start_date and end_date):
            raise HTTPException(400, "自定义区间需同时提供 start_date 和 end_date（YYYY-MM-DD）")
        try:
            start_d = datetime.strptime(start_date.strip(), "%Y-%m-%d").date()
            end_d = datetime.strptime(end_date.strip(), "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(400, "日期格式应为 YYYY-MM-DD")
        if start_d > end_d:
            raise HTTPException(400, "开始日期不能晚于结束日期")
        if (end_d - start_d).days > 366:
            raise HTTPException(400, "单次导出区间不能超过 366 天")
        range_mode = "custom"
        month = f"{start_d.year:04d}-{start_d.month:02d}"
    else:
        if not re.fullmatch(r"\d{4}-\d{2}", (month or "").strip()):
            raise HTTPException(400, "请提供 month=YYYY-MM 或 start_date/end_date 日期区间")
        month = month.strip()
        year, mon = int(month[:4]), int(month[5:7])
        if not (1 <= mon <= 12):
            raise HTTPException(400, "月份不合法")
        start_d = date_cls(year, mon, 1)
        end_d = date_cls(year, mon, calendar.monthrange(year, mon)[1])
        range_mode = "month"

    tid = _tenant_id(admin)
    setting = _get_ot_setting(db, tid)
    offset_enabled = bool(setting.get("ot_offset_leave"))
    offset_types = set(setting.get("ot_offset_leave_types") or DEFAULT_OFFSET_LEAVE_TYPES)

    all_dates = []
    cur_d = start_d
    while cur_d <= end_d:
        all_dates.append(cur_d.strftime("%Y-%m-%d"))
        cur_d = date_cls.fromordinal(cur_d.toordinal() + 1)
    rest_map = {ds: _is_rest_day(db, ds, tid) for ds in all_dates}
    range_start_s = start_d.strftime("%Y-%m-%d")
    range_end_s = end_d.strftime("%Y-%m-%d")
    if range_mode == "month":
        period_label = f"{start_d.month}月"
        file_stem = month
    else:
        period_label = f"{start_d.month}/{start_d.day}-{end_d.month}/{end_d.day}"
        file_stem = f"{range_start_s}_{range_end_s}"

    # 目标员工：指定 user_id 导单人；否则导区间内有考勤记录或有已通过请假的全部员工
    user_q = db.query(User).filter(User.deleted_at.is_(None), User.tenant_id == tid)
    if user_id:
        target = user_q.filter(User.id == user_id).first()
        if not target:
            raise HTTPException(404, "员工不存在")
        users = [target]
    else:
        att_id_rows = db.query(PerfAttendance.user_id).filter(
            PerfAttendance.tenant_id == tid,
            PerfAttendance.date >= range_start_s,
            PerfAttendance.date <= range_end_s,
            PerfAttendance.deleted_at.is_(None),
        ).distinct().all()
        att_ids = {r[0] for r in att_id_rows}
        leave_name_rows = db.query(OaLeaveRequest.username).filter(
            OaLeaveRequest.tenant_id == tid,
            OaLeaveRequest.status == "已通过",
            OaLeaveRequest.deleted_at.is_(None),
            OaLeaveRequest.start_date <= end_d,
            OaLeaveRequest.end_date >= start_d,
        ).distinct().all()
        leave_names = {r[0] for r in leave_name_rows if r[0]}
        all_users = user_q.order_by(User.id.asc()).all()
        users = [u for u in all_users
                 if u.id in att_ids or (u.username and u.username in leave_names)]
        if not users:
            raise HTTPException(400, "所选时间区间暂无考勤/请假记录，请先导入飞书考勤 Excel 或调整日期范围")

    # 预取区间内全部已通过请假单 + 时长扩展，按 username 分组
    leave_rows = db.query(OaLeaveRequest).filter(
        OaLeaveRequest.tenant_id == tid,
        OaLeaveRequest.status == "已通过",
        OaLeaveRequest.deleted_at.is_(None),
        OaLeaveRequest.start_date <= end_d,
        OaLeaveRequest.end_date >= start_d,
    ).all()
    leaves_by_name: dict = {}
    for lv in leave_rows:
        leaves_by_name.setdefault(lv.username, []).append(lv)
    ext_map = _leave_ext_map(db, tid)

    # 预解析角色（办公区域 + 加班费规则），并按办公区域排序：办公室在前、仓库在后，区域内按 user_id
    user_ctx = []
    for u in users:
        role, rule = _user_role_rule(db, u, tid)
        area = "仓库" if (role is not None and (
            (role.code or "") == "warehouseman" or "仓库" in (role.name or ""))) else "办公室"
        user_ctx.append((u, role, rule, area))
    area_order = {"办公室": 0, "仓库": 1}
    user_ctx.sort(key=lambda x: (area_order.get(x[3], 9), x[0].id))

    # ---------- 样式 ----------
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    header_fill = PatternFill("solid", fgColor="C6E0B4")
    body_fill = PatternFill("solid", fgColor="F2F8EC")
    warn_fill = PatternFill("solid", fgColor="FFFF00")
    total_fill = PatternFill("solid", fgColor="E2EFDA")
    thin = Side(style="thin", color="9E9E9E")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_font = Font(bold=True, size=11)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    wb = Workbook()
    wb.remove(wb.active)  # 删除默认 sheet，统一按「汇总 + 一人一 sheet」创建

    detail_headers = ["姓名", "日期", "考勤组", "考勤规则", "备注", "请假时长(小时)",
                      "迟到（次）", "漏卡（次）", "签到时间1", "签退时间1", "单个加班分钟",
                      "合计加班分钟", "合计加班小时"]
    detail_widths = [10, 12, 14, 20, 26, 13, 9, 9, 11, 11, 12, 12, 12]
    # 汇总列随「加班抵扣请假」开关动态扩展
    summary_headers = ["姓名", "办公区域", f"{period_label}上班天数", "实际上班天数", "迟到次数",
                       "漏卡次数", "请假时长(小时)"]
    if offset_enabled:
        summary_headers += ["加班抵扣时长(小时)", "抵扣后请假时长(小时)"]
    summary_headers += ["加班时长(小时)", "加班单价(元/小时)", "加班费(元)", "提成"]
    summary_widths = [12, 10, 15, 13, 10, 10, 14]
    if offset_enabled:
        summary_widths += [16, 17]
    summary_widths += [14, 16, 13, 12]
    used_sheet_names: set = set()

    def _make_sheet_name(u: User) -> str:
        """员工姓名 → 合法且唯一的 sheet 名（Excel sheet 名 ≤31 字符且禁含 : \\ / ? * [ ]）"""
        base = re.sub(r"[:\\/?*\[\]]", "_", str(u.nickname or u.username or f"user{u.id}")).strip()
        base = (base or f"user{u.id}")[:31]
        name = base
        if name in used_sheet_names:
            tag = f"_{u.id}"
            name = base[: max(1, 31 - len(tag))] + tag
        used_sheet_names.add(name)
        return name

    def _build_detail_sheet(sheet_name: str, u: User, recs: dict, leave_info: dict,
                            ot_eligible: bool = True, user_leaves: Optional[list] = None) -> dict:
        """构建单个员工的区间明细 sheet，返回汇总指标（含请假/抵扣/漏卡）。
        ot_eligible=False（角色未勾选享有加班费）时，单个/合计加班分钟与小时全部写 0。"""
        ws = wb.create_sheet(sheet_name)
        ws.append(detail_headers)
        for col in range(1, len(detail_headers) + 1):
            c = ws.cell(row=1, column=col)
            c.fill = header_fill
            c.font = header_font
            c.alignment = center
            c.border = border

        start_row = 2
        ot_total = 0
        late_total = 0
        missing_total = 0
        actual_days = 0
        workdays = 0
        emp_name = u.nickname or u.username

        for ds in all_dates:
            d = datetime.strptime(ds, "%Y-%m-%d").date()
            rec = recs.get(ds)
            rest = rest_map[ds]
            if not rest:
                workdays += 1
            if rec and (rec.check_in or rec.check_out or rec.status in ("正常", "异常")):
                actual_days += 1

            late, missing = _rec_late_missing(rec)
            late_total += late

            if rec and rec.remark:
                remark = rec.remark
            elif rest:
                remark = "休息"
            else:
                remark = ""

            cin = _rec_check_in(rec)
            cout = _rec_check_out(rec)

            # 签退早于下班时间且无对应时段请假 → 追加 1 次漏卡（导出态实时判定，不回写库）
            day_leaves = []
            for lv in (user_leaves or []):
                try:
                    if lv.start_date <= d <= lv.end_date:
                        day_leaves.append(lv)
                except TypeError:
                    if str(lv.start_date) <= ds <= str(lv.end_date):
                        day_leaves.append(lv)
            early_missing = _early_checkout_missing(
                rec, day_leaves, ext_map, ds, rest, setting["off_work_time"])
            if early_missing:
                missing = max(missing, 1)
                if "漏卡" not in remark and "缺卡" not in remark:
                    tag = f"签退{cout}过早·漏卡" if cout else "签退过早·漏卡"
                    remark = f"{remark} {tag}".strip() if remark else tag
            missing_total += missing

            ot = calc_overtime_minutes(
                cout,
                off_work=setting["off_work_time"],
                grace=setting["grace_minutes"],
                rounding=setting["rounding"],
            )
            if rest and not setting["count_rest_day"]:
                ot = 0
            if not ot_eligible:
                # 未勾选「享有加班费」：单个加班分钟与合计加班分钟/小时一律写 0
                ot = 0
            ot_total += ot

            group = (rec.attendance_group if rec and rec.attendance_group else None) or DEFAULT_ATTENDANCE_GROUP
            rule_text = (rec.rule_text if rec and rec.rule_text else None) or DEFAULT_RULE_TEXT

            leave_hours = leave_info["daily"].get(ds)
            ws.append([
                emp_name, d, group, rule_text, remark,
                leave_hours if leave_hours else None,
                late if late else None,
                missing if missing else None,
                cin, cout, ot,
                None,  # L/M 合并后写左上角
                None,
            ])
            r = ws.max_row
            warn_row = missing > 0 or "漏卡" in remark or "缺卡" in remark
            for col in range(1, 14):
                cell = ws.cell(row=r, column=col)
                cell.border = border
                cell.alignment = left if col == 5 else center
                cell.fill = warn_fill if warn_row else body_fill
            ws.cell(row=r, column=2).number_format = "yyyy/mm/dd"
            ws.cell(row=r, column=6).number_format = "0.0"

        end_row = ws.max_row
        hours = round(ot_total / 60.0, 2)
        # L/M 在该员工自己的 sheet 内纵向合并区间合计（L=合计加班分钟，M=合计加班小时）
        ws.merge_cells(start_row=start_row, start_column=12, end_row=end_row, end_column=12)
        kc = ws.cell(row=start_row, column=12, value=ot_total)
        kc.alignment = center
        kc.font = Font(bold=True)
        kc.fill = total_fill
        ws.merge_cells(start_row=start_row, start_column=13, end_row=end_row, end_column=13)
        lc = ws.cell(row=start_row, column=13, value=hours)
        lc.alignment = center
        lc.font = Font(bold=True)
        lc.fill = total_fill
        lc.number_format = "0.00"
        for rr in range(start_row, end_row + 1):
            ws.cell(row=rr, column=12).border = border
            ws.cell(row=rr, column=13).border = border

        # ---------- 请假 / 加班抵扣计算块（写在每日明细之后） ----------
        leave_total = round(float(leave_info.get("total") or 0.0), 2)
        eligible_leave = round(float(leave_info.get("eligible") or 0.0), 2)
        if offset_enabled:
            # 1:1 实际时间抵扣：加班小时与可抵扣假别请假小时取小
            offset_hours = round(min(eligible_leave, hours), 2)
            net_leave = round(max(leave_total - offset_hours, 0.0), 2)
            block_title = f"请假与加班抵扣计算（{'、'.join(sorted(offset_types))}参与抵扣，加班 1:1 抵请假）"
            block_rows = [
                ("请假总时长(小时)", leave_total),
                ("其中可抵扣假别时长(小时)", eligible_leave),
                ("加班总时长(小时)", hours),
                ("加班抵扣时长(小时)", offset_hours),
                ("抵扣后请假时长(小时)", net_leave),
            ]
        else:
            offset_hours = 0.0
            net_leave = leave_total
            block_title = "请假时长统计（未开启加班抵扣）"
            block_rows = [
                ("请假总时长(小时)", leave_total),
                ("加班总时长(小时)", hours),
            ]

        br = end_row + 2
        ws.merge_cells(start_row=br, start_column=1, end_row=br, end_column=13)
        tc = ws.cell(row=br, column=1, value=block_title)
        tc.font = Font(bold=True, size=10)
        tc.fill = total_fill
        tc.alignment = left
        for j, (label, val) in enumerate(block_rows, start=1):
            rr = br + j
            lc2 = ws.cell(row=rr, column=5, value=label)
            vc = ws.cell(row=rr, column=6, value=val)
            lc2.font = Font(bold=True, size=10)
            lc2.alignment = left
            lc2.border = border
            vc.alignment = center
            vc.border = border
            vc.number_format = "0.00"
            lc2.fill = body_fill
            vc.fill = body_fill

        ws.auto_filter.ref = f"A1:M{end_row}"
        ws.freeze_panes = "A2"
        for i, w in enumerate(detail_widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w

        return {
            "workdays": workdays, "actual_days": actual_days,
            "late": late_total, "missing": missing_total,
            "ot_minutes": ot_total, "hours": hours,
            "leave_hours": leave_total,
            "eligible_leave_hours": eligible_leave,
            "offset_hours": offset_hours,
            "net_leave_hours": net_leave,
        }

    summary_rows = []  # (u, sheet_name, totals, rate, pay, area)
    for u, role, rule, area in user_ctx:
        recs = {r.date: r for r in db.query(PerfAttendance).filter(
            PerfAttendance.user_id == u.id,
            PerfAttendance.date >= range_start_s,
            PerfAttendance.date <= range_end_s,
            PerfAttendance.deleted_at.is_(None),
        ).all()}
        leave_info = _leave_hours_for_user(
            leaves_by_name.get(u.username, []), ext_map, start_d, end_d, offset_types)
        rate = float(rule.hourly_rate) if rule and rule.eligible and rule.hourly_rate is not None else None

        sheet_name = _make_sheet_name(u)
        ot_eligible = bool(rule is not None and rule.eligible)
        totals = _build_detail_sheet(
            sheet_name, u, recs, leave_info,
            ot_eligible=ot_eligible,
            user_leaves=leaves_by_name.get(u.username, []))
        pay = round(totals["hours"] * rate, 2) if rate is not None else None
        summary_rows.append((u, sheet_name, totals, rate, pay, area))

    # ---------- 首位：月度汇总（姓名带 sheet 跳转） ----------
    ws2 = wb.create_sheet("月度汇总", 0)
    ws2.append(summary_headers)
    for col in range(1, len(summary_headers) + 1):
        c = ws2.cell(row=1, column=col)
        c.fill = header_fill
        c.font = header_font
        c.alignment = center
        c.border = border

    link_font = Font(color="0563C1", underline="single", bold=True)
    n_summary_cols = len(summary_headers)
    for (u, sheet_name, t, rate, pay, area) in summary_rows:
        row_values = [
            u.nickname or u.username,
            area,
            t["workdays"],
            t["actual_days"],
            t["late"],
            t["missing"],
            t["leave_hours"],
        ]
        if offset_enabled:
            row_values += [t["offset_hours"], t["net_leave_hours"]]
        row_values += [
            t["hours"],
            rate,
            pay,
            None,  # 提成留空
        ]
        ws2.append(row_values)
        r = ws2.max_row
        for col in range(1, n_summary_cols + 1):
            cell = ws2.cell(row=r, column=col)
            cell.border = border
            cell.alignment = center
            cell.fill = body_fill
        # 姓名 → 跳转对应员工明细 sheet
        name_cell = ws2.cell(row=r, column=1)
        name_cell.hyperlink = f"#'{sheet_name}'!A1"
        name_cell.font = link_font
        # 按表头名称定位数值列并设置格式
        for idx, h in enumerate(summary_headers, start=1):
            if "请假时长" in h or "抵扣时长" in h or "抵扣后请假" in h:
                ws2.cell(row=r, column=idx).number_format = "0.00"
            elif h == "加班时长(小时)":
                ws2.cell(row=r, column=idx).number_format = "0.00"
            elif h in ("加班单价(元/小时)", "加班费(元)"):
                ws2.cell(row=r, column=idx).number_format = "0.00"

    ws2.freeze_panes = "A2"
    ws2.auto_filter.ref = f"A1:{get_column_letter(n_summary_cols)}{ws2.max_row}"
    for i, w in enumerate(summary_widths, start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    wb.active = 0

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"{file_stem}_考勤加班表.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )
