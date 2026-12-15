"""OA 公司聚餐：员工发起聚餐申请 → 主管/管理员逐级审批 → 通过后凭票报销"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from database.database import get_db, engine
from dependencies import get_current_user
from models.user import User

router = APIRouter(prefix="/oa/dinner", tags=["oa-dinner"])

_DDL = """
CREATE TABLE IF NOT EXISTS oa_dinner_requests (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL,
  username VARCHAR(100) NOT NULL,
  nickname VARCHAR(100) NULL,
  type VARCHAR(30) NOT NULL DEFAULT '部门建设' COMMENT '聚餐类型',
  reason VARCHAR(500) NOT NULL COMMENT '聚餐缘由',
  start_at VARCHAR(30) NULL COMMENT '聚餐时间',
  location VARCHAR(200) NULL COMMENT '聚餐地点',
  headcount INT NOT NULL DEFAULT 0 COMMENT '预计人数',
  budget DECIMAL(10,2) NOT NULL DEFAULT 0 COMMENT '预算（元）',
  note VARCHAR(500) NULL COMMENT '备注',
  status VARCHAR(20) NOT NULL DEFAULT '待审批' COMMENT '待审批/已通过/已驳回/已报销',
  approver VARCHAR(100) NULL,
  approve_note VARCHAR(255) NULL,
  reimb_id INT NULL COMMENT '关联报销单ID',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  KEY idx_dr_tenant (tenant_id),
  KEY idx_dr_user (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='聚餐申请'
"""
try:
    with engine.connect() as _conn:
        _conn.execute(text(_DDL))
        _conn.commit()
except Exception as _e:
    if "1050" not in str(_e):
        print("聚餐申请表创建失败:", _e)


class DinnerIn(BaseModel):
    type: str = "部门建设"
    reason: str
    start_at: Optional[str] = None
    location: Optional[str] = None
    headcount: int = 0
    budget: float = 0
    note: Optional[str] = None


def _can_review(u: User) -> bool:
    role = str(u.role or "").lower()
    if role in ("admin", "administrator", "hr", "operator_zhuguan"):
        return True
    return "主管" in str(getattr(u, "role_name", "") or "")


def _serialize(r) -> dict:
    d = dict(r)
    d["budget"] = float(d.get("budget") or 0)
    return d


@router.get("")
def list_dinner(scope: str = "mine", db=Depends(get_db), current_user: User = Depends(get_current_user)):
    base = "SELECT * FROM oa_dinner_requests WHERE tenant_id = :t"
    if scope == "all":
        if not _can_review(current_user):
            raise HTTPException(status_code=403, detail="仅管理员/主管可查看全部聚餐申请")
        rows = db.execute(text(base + " ORDER BY id DESC LIMIT 200"), {"t": current_user.tenant_id}).mappings().all()
    else:
        rows = db.execute(text(base + " AND username = :u ORDER BY id DESC LIMIT 100"),
                          {"t": current_user.tenant_id, "u": current_user.username}).mappings().all()
    return {"success": True, "data": [_serialize(r) for r in rows]}


@router.post("")
def create_dinner(body: DinnerIn, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    if not (body.reason or "").strip():
        raise HTTPException(status_code=400, detail="聚餐缘由必填")
    if body.budget <= 0:
        raise HTTPException(status_code=400, detail="请填写预算金额")
    res = db.execute(text(
        "INSERT INTO oa_dinner_requests (tenant_id, username, nickname, type, reason, start_at, location, "
        "headcount, budget, note, status) VALUES (:t, :u, :n, :ty, :r, :s, :l, :h, :b, :no, '待审批')"
    ), {"t": current_user.tenant_id, "u": current_user.username,
        "n": current_user.nickname or current_user.username,
        "ty": (body.type or "部门建设")[:30], "r": body.reason.strip()[:500],
        "s": body.start_at, "l": body.location, "h": body.headcount or 0,
        "b": round(float(body.budget), 2), "no": (body.note or "")[:500]})
    db.commit()
    return {"success": True, "data": {"id": res.lastrowid}}


class ReviewIn(BaseModel):
    status: str  # 已通过 / 已驳回
    note: Optional[str] = None


@router.post("/{rid}/review")
def review_dinner(rid: int, body: ReviewIn, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _can_review(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/主管可审批聚餐申请")
    if body.status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="非法状态")
    row = db.execute(text(
        "SELECT id, status, nickname FROM oa_dinner_requests WHERE id = :i AND tenant_id = :t"
    ), {"i": rid, "t": current_user.tenant_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="申请不存在")
    if row["status"] != "待审批":
        raise HTTPException(status_code=400, detail="该申请已处理")
    db.execute(text(
        "UPDATE oa_dinner_requests SET status = :s, approver = :a, approve_note = :n WHERE id = :i"
    ), {"s": body.status, "a": current_user.nickname or current_user.username,
        "n": (body.note or "")[:255], "i": rid})
    db.commit()
    return {"success": True}


@router.post("/{rid}/withdraw")
def withdraw_dinner(rid: int, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    row = db.execute(text(
        "SELECT status FROM oa_dinner_requests WHERE id = :i AND tenant_id = :t AND username = :u"
    ), {"i": rid, "t": current_user.tenant_id, "u": current_user.username}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="申请不存在")
    if row["status"] != "待审批":
        raise HTTPException(status_code=400, detail="仅待审批申请可撤回")
    db.execute(text("DELETE FROM oa_dinner_requests WHERE id = :i"), {"i": rid})
    db.commit()
    return {"success": True}


class ReimburseIn(BaseModel):
    items: list = []        # [{name, amount}] 消费明细
    attachments: list = []  # [{name, url}] 发票/凭证附件


@router.post("/{rid}/reimburse")
def reimburse_dinner(rid: int, body: Optional[ReimburseIn] = None, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    """已通过的聚餐申请 → 填写消费明细/发票附件后生成报销单，状态标记已报销"""
    body = body or ReimburseIn()
    row = db.execute(text(
        "SELECT * FROM oa_dinner_requests WHERE id = :i AND tenant_id = :t AND username = :u"
    ), {"i": rid, "t": current_user.tenant_id, "u": current_user.username}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="申请不存在")
    if row["status"] != "已通过":
        raise HTTPException(status_code=400, detail="仅已通过的申请可报销")
    items = [x for x in (body.items or []) if (x.get("name") or "").strip()]
    if not items:
        raise HTTPException(status_code=400, detail="请填写消费明细")
    import json as _json
    date = str(row["start_at"] or "")[:10] or ""
    total = round(sum(float(x.get("amount") or 0) for x in items), 2)
    details = [{"content": f"聚餐·{row['type']}·{x.get('name')}", "date": date,
                "amount": round(float(x.get("amount") or 0), 2)} for x in items]
    atts = [x for x in (body.attachments or []) if (x.get("url") or "").strip()]
    att_url = "；".join([x.get("url", "") for x in atts])[:500] or None
    att_name = "；".join([x.get("name", "") for x in atts])[:255] or None
    res = db.execute(text(
        "INSERT INTO oa_reimbursements (tenant_id, username, nickname, type, reason, details_json, total, "
        "attachment_url, attachment_name, status) VALUES (:t, :u, :n, '聚餐费用', :r, :dj, :to, :au, :an, '待审批')"
    ), {"t": current_user.tenant_id, "u": current_user.username,
        "n": current_user.nickname or current_user.username,
        "r": f"聚餐报销（{row['type']}·{row['reason'][:60]}，明细 {len(items)} 项）"[:500],
        "dj": _json.dumps(details, ensure_ascii=False), "to": total,
        "au": att_url, "an": att_name})
    db.execute(text("UPDATE oa_dinner_requests SET status = '已报销', reimb_id = :rb WHERE id = :i"),
               {"rb": res.lastrowid, "i": rid})
    db.commit()
    return {"success": True, "data": {"reimbursement_id": res.lastrowid, "total": total}}
