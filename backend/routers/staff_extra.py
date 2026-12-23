"""OA 员工档案：员工信息表导入 / 查询（人事管理模块 + 个人中心）"""
import io
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user, get_current_admin_user
from models.oa import OaEmployeeProfile, OaRecruitCandidate
from models.user import User

router = APIRouter(prefix="/oa-extra/staff", tags=["oa-extra-staff"])

_STR_COLS = ("title", "phone", "id_number", "birthday", "id_address", "living_address",
             "bank_card", "bank_name", "bank_branch", "hire_date", "fund", "ethnicity",
             "annual_note", "emergency_contact", "ziniao_terminal_code", "ziniao_accounts",
             "feishu_open_id")


def _clean(v) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    # Excel 日期对象 → 简洁文本
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    return s


@router.post("/import")
async def import_profiles(file: UploadFile = File(...), db: Session = Depends(get_db),
                          _: User = Depends(get_current_admin_user)):
    """管理员导入员工信息表（列头：职务|姓名|电话|身份号|生日|身份证地址|居住地址|银行卡号|银行名称|开户行名称|入职时间|公积金|民族|年假|紧急联系人）"""
    try:
        import openpyxl
    except ImportError:
        raise HTTPException(500, "后端缺少 openpyxl 依赖")
    content = await file.read()
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise HTTPException(400, "无法解析 Excel 文件，请上传 .xlsx 员工信息表")
    ws = wb.active

    # 表头定位（前两行内找「姓名」），其余列按表头名映射（允许存在空表头列）
    header_row = None
    header_map: dict = {}
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    _HEAD = {"职务": "title", "电话": "phone", "身份号": "id_number", "身份证号": "id_number",
             "生日": "birthday", "身份证地址": "id_address", "居住地址": "living_address",
             "银行卡号": "bank_card", "银行名称": "bank_name", "开户行名称": "bank_branch",
             "入职时间": "hire_date", "公积金": "fund", "民族": "ethnicity",
             "年假": "annual_note", "紧急联系人": "emergency_contact",
             "紫鸟终端码": "ziniao_terminal_code", "终端码": "ziniao_terminal_code",
             "经常登录的紫鸟账号": "ziniao_accounts", "紫鸟账号": "ziniao_accounts",
             "飞书ID": "feishu_open_id", "飞书 Open ID": "feishu_open_id",
             "飞书OpenID": "feishu_open_id", "飞书 OpenID": "feishu_open_id"}
    for i, row in enumerate(rows[:5]):
        cells = [_clean(c) for c in row or []]
        if "姓名" in cells:
            header_row = i
            for j, c in enumerate(cells):
                key = _HEAD.get(c)
                if key and j not in header_map:
                    header_map[j] = key
            break
    if header_row is None:
        raise HTTPException(400, "未找到「姓名」表头，请确认使用员工信息表模板")
    name_col = [_clean(c) for c in rows[header_row] or []].index("姓名")

    # 系统用户昵称 → username 映射
    nick_map = {}
    for u in db.query(User).filter(User.deleted_at.is_(None)).all():
        if u.nickname:
            nick_map[u.nickname.strip()] = u.username

    imported, unmatched = 0, []
    for row in rows[header_row + 1:]:
        if not row or name_col >= len(row):
            continue
        name = _clean(row[name_col])
        if not name or name == "姓名":
            continue
        data = {"nickname": name}
        # 按表头名映射取值（兼容空表头/列序变化）
        for j, key in header_map.items():
            data[key] = _clean(row[j]) if j < len(row) else ""
        data["username"] = nick_map.get(name, "")
        if not data["username"]:
            unmatched.append(name)
        rec = db.query(OaEmployeeProfile).filter(
            OaEmployeeProfile.nickname == name, OaEmployeeProfile.deleted_at.is_(None)).first()
        if rec:
            for k, v in data.items():
                setattr(rec, k, v)
        else:
            db.add(OaEmployeeProfile(**data))
        imported += 1
    db.commit()
    return {"success": True, "data": {"imported": imported, "unmatched": unmatched}}


class ProfileIn(BaseModel):
    username: Optional[str] = None
    nickname: Optional[str] = None
    title: Optional[str] = None
    phone: Optional[str] = None
    id_number: Optional[str] = None
    birthday: Optional[str] = None
    id_address: Optional[str] = None
    living_address: Optional[str] = None
    bank_card: Optional[str] = None
    bank_name: Optional[str] = None
    bank_branch: Optional[str] = None
    hire_date: Optional[str] = None
    fund: Optional[str] = None
    ethnicity: Optional[str] = None
    annual_note: Optional[str] = None
    emergency_contact: Optional[str] = None
    ziniao_terminal_code: Optional[str] = None
    ziniao_accounts: Optional[str] = None
    feishu_open_id: Optional[str] = None


class FeishuIdSyncIn(BaseModel):
    user_id_type: str = "open_id"   # open_id（默认，应用隔离）/ union_id（跨应用）
    dry_run: bool = False           # True=只预检不写库


def _serialize(p: OaEmployeeProfile) -> dict:
    return {c: getattr(p, c) for c in ("id", "username", "nickname") + _STR_COLS}


@router.get("/list")
def list_profiles(db: Session = Depends(get_db), _: User = Depends(get_current_admin_user)):
    """管理员：全员档案（前端按姓名/账号关联到人员列表）"""
    rows = db.query(OaEmployeeProfile).filter(OaEmployeeProfile.deleted_at.is_(None)).all()
    return {"success": True, "data": [_serialize(p) for p in rows]}


@router.post("/sync-feishu-id")
def sync_feishu_id(payload: FeishuIdSyncIn = FeishuIdSyncIn(),
                   db: Session = Depends(get_db),
                   _: User = Depends(get_current_admin_user)):
    """从 .env 配置的紫鸟「终端码/账号花名册」多维表同步「填写人」飞书 ID 回填花名册。

    - user_id_type=open_id（默认）：当前飞书应用视角的 open_id（ou_ 开头，应用隔离）
    - user_id_type=union_id：跨同一开发者下应用通用的 union_id（on_ 开头）
    - dry_run=true：只返回匹配与变更预览，不写库
    """
    from services import ziniao_roster_service as svc
    id_type = (payload.user_id_type or "open_id").strip()
    if id_type not in ("open_id", "union_id", "user_id"):
        raise HTTPException(400, "user_id_type 仅支持 open_id / union_id / user_id")
    try:
        report = svc.sync_feishu_open_ids(db, user_id_type=id_type, dry_run=payload.dry_run)
    except svc.ZiniaoRosterError as e:
        raise HTTPException(400, str(e))
    action = "预检" if payload.dry_run else "同步"
    msg = (f"{action}完成：多维表填写人 {report['total_persons']} 人，"
           f"匹配花名册 {report['matched_persons']} 人，"
           f"{'将更新' if payload.dry_run else '更新'}档案 {report['updated_rows']} 条"
           f"（已一致 {report['unchanged_rows']} 条）")
    if report["unmatched"]:
        msg += "；未匹配 " + "、".join(x["name"] for x in report["unmatched"])
    return {"success": True, "message": msg, "data": report}


@router.get("/resume")
def get_resume(candidate_id: Optional[int] = None, name: Optional[str] = None,
               db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """按候选人ID或姓名取简历附件URL（面试/背调/候选池查看简历用）"""
    p = None
    if candidate_id:
        p = db.query(OaRecruitCandidate).filter(OaRecruitCandidate.id == candidate_id).first()
    if not p and name:
        p = db.query(OaRecruitCandidate).filter(
            OaRecruitCandidate.name == name.strip()).order_by(OaRecruitCandidate.id.desc()).first()
    return {"success": True, "data": {"resume_url": (p.resume_url if p else None) or None}}


@router.get("/resume-me")
def my_resume(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """个人中心：当前用户（按姓名匹配候选人）的简历，入职后可下载查看"""
    p = None
    if user.nickname:
        p = db.query(OaRecruitCandidate).filter(
            OaRecruitCandidate.name == user.nickname.strip()).order_by(OaRecruitCandidate.id.desc()).first()
    return {"success": True, "data": {"resume_url": (p.resume_url if p else None) or None}}


@router.get("/me")
def my_profile(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """个人中心：当前用户自己的档案（先按账号、再按昵称匹配）"""
    p = db.query(OaEmployeeProfile).filter(
        OaEmployeeProfile.username == user.username, OaEmployeeProfile.deleted_at.is_(None)).first()
    if not p and user.nickname:
        p = db.query(OaEmployeeProfile).filter(
            OaEmployeeProfile.nickname == user.nickname.strip(),
            OaEmployeeProfile.deleted_at.is_(None)).first()
    return {"success": True, "data": _serialize(p) if p else None}


@router.get("/export")
def export_profiles(db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    """导出员工信息表（与导入模板同表头，可直接改后重新导入）"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from fastapi.responses import StreamingResponse
    import io as _io
    import urllib.parse as _up

    headers = ["职务", "姓名", "电话", "身份号", "生日", "身份证地址", "居住地址",
               "银行卡号", "银行名称", "开户行名称", "入职时间", "公积金", "民族", "年假", "紧急联系人",
               "紫鸟终端码", "经常登录的紫鸟账号", "飞书ID"]
    rows = db.query(OaEmployeeProfile).filter(
        OaEmployeeProfile.deleted_at.is_(None),
        OaEmployeeProfile.tenant_id == (getattr(user, "tenant_id", 0) or 0)).all()
    wb = Workbook()
    ws = wb.active
    ws.title = "员工信息表"
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = PatternFill("solid", fgColor="3370FF")
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center")
    for p in rows:
        ws.append([p.title, p.nickname, p.phone, p.id_number, p.birthday, p.id_address,
                   p.living_address, p.bank_card, p.bank_name, p.bank_branch,
                   p.hire_date, p.fund, p.ethnicity, p.annual_note, p.emergency_contact,
                   p.ziniao_terminal_code, p.ziniao_accounts, p.feishu_open_id])
    for col, w in zip("ABCDEFGHIJKLMNOPQR", [12, 10, 14, 20, 12, 30, 30, 20, 12, 18, 12, 8, 8, 8, 22, 36, 40, 34]):
        ws.column_dimensions[col].width = w

    buf = _io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = _up.quote(f"员工信息表_{datetime.now().strftime('%Y%m%d')}.xlsx")
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.post("/profile-update")
def profile_update(data: ProfileIn, db: Session = Depends(get_db), user: User = Depends(get_current_admin_user)):
    """管理员修改花名册档案（按 username 定位，找不到则按昵称新建；空字段不覆盖）"""
    uname = (data.username or "").strip()
    nickname = (data.nickname or "").strip()
    p = None
    if uname:
        p = db.query(OaEmployeeProfile).filter(
            OaEmployeeProfile.username == uname, OaEmployeeProfile.deleted_at.is_(None)).first()
    if not p and nickname:
        p = db.query(OaEmployeeProfile).filter(
            OaEmployeeProfile.nickname == nickname, OaEmployeeProfile.deleted_at.is_(None)).first()
    payload = {"nickname": nickname or None, "username": uname or None}
    for k in _STR_COLS:
        v = getattr(data, k, None)
        if v is not None:
            payload[k] = str(v).strip()
    if p:
        for k, v in payload.items():
            if v is not None:
                setattr(p, k, v)
    else:
        db.add(OaEmployeeProfile(tenant_id=getattr(user, "tenant_id", 0) or 0, **{
            k: v for k, v in payload.items() if v is not None}))
    db.commit()
    return {"success": True, "message": "档案已保存"}
