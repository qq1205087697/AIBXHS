"""OA 团建活动报名：HR/管理员发起活动，员工报名/取消，结束后可登记照片与实际费用"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel
from sqlalchemy import text

from database.database import get_db, engine
from dependencies import get_current_user
from models.user import User

router = APIRouter(prefix="/oa/team-building", tags=["oa-team-building"])

_DDL = (
    """
    CREATE TABLE IF NOT EXISTS oa_team_activities (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      title VARCHAR(100) NOT NULL COMMENT '活动主题',
      description TEXT COMMENT '活动说明',
      start_at VARCHAR(30) NULL COMMENT '开始时间',
      end_at VARCHAR(30) NULL COMMENT '结束时间',
      location VARCHAR(200) NULL COMMENT '地点',
      budget DECIMAL(10,2) NULL DEFAULT 0 COMMENT '预算（元/人）',
      actual_cost DECIMAL(10,2) NULL COMMENT '实际费用',
      photo_url TEXT NULL COMMENT '活动照片链接',
      max_people INT NULL DEFAULT 0 COMMENT '人数上限，0=不限',
      deadline VARCHAR(30) NULL COMMENT '报名截止时间',
      status VARCHAR(20) NOT NULL DEFAULT '报名中' COMMENT '报名中/进行中/已结束/已取消',
      creator VARCHAR(100) NULL,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      INDEX idx_tb_tenant (tenant_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='团建活动'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_team_signups (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      activity_id INT NOT NULL,
      username VARCHAR(100) NOT NULL,
      name VARCHAR(100) NULL,
      signed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uk_ts (activity_id, username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='团建报名'
    """,
)
try:
    with engine.connect() as _conn:
        for _ddl in _DDL:
            _conn.execute(text(_ddl))
        # 消费明细 / 附件（JSON 文本）
        for _col in (
            "ALTER TABLE oa_team_activities ADD COLUMN cost_detail TEXT NULL COMMENT '消费明细JSON [{name,amount}]'",
            "ALTER TABLE oa_team_activities ADD COLUMN attachments TEXT NULL COMMENT '附件JSON [{name,url}]'",
            "ALTER TABLE oa_team_activities ADD COLUMN approve_note VARCHAR(255) NULL COMMENT '审批备注/驳回原因'",
        ):
            try:
                _conn.execute(text(_col))
            except Exception as _e2:
                if "1060" not in str(_e2):
                    raise
        _conn.commit()
except Exception as _e:
    print("团建表创建失败:", _e)


class ActivityIn(BaseModel):
    title: str
    description: Optional[str] = None
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    location: Optional[str] = None
    budget: Optional[float] = None
    max_people: Optional[int] = None
    deadline: Optional[str] = None


class ExpenseIn(BaseModel):
    items: list = []       # [{name, amount}]
    attachments: list = [] # [{name, url}]


@router.put("/{aid}")
def update_activity(aid: int, body: ActivityIn, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    """编辑已发布的团建活动（管理员/HR）"""
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可编辑团建活动")
    a = db.execute(text(
        "SELECT id FROM oa_team_activities WHERE id = :i AND tenant_id = :t"
    ), {"i": aid, "t": current_user.tenant_id}).first()
    if not a:
        raise HTTPException(status_code=404, detail="活动不存在")
    if not (body.title or "").strip():
        raise HTTPException(status_code=400, detail="活动主题必填")
    db.execute(text(
        "UPDATE oa_team_activities SET title = :ti, description = :d, start_at = :s, end_at = :e, "
        "location = :l, budget = :b, max_people = :m, deadline = :dl WHERE id = :i"
    ), {"ti": body.title.strip(), "d": body.description, "s": body.start_at, "e": body.end_at,
        "l": body.location, "b": body.budget or 0, "m": body.max_people or 0,
        "dl": body.deadline, "i": aid})
    db.commit()
    return {"success": True}


@router.post("/{aid}/expense")
def save_expense(aid: int, body: ExpenseIn, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    """保存团建消费明细与附件（管理员/HR）"""
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可编辑消费明细")
    a = db.execute(text(
        "SELECT id FROM oa_team_activities WHERE id = :i AND tenant_id = :t"
    ), {"i": aid, "t": current_user.tenant_id}).first()
    if not a:
        raise HTTPException(status_code=404, detail="活动不存在")
    import json as _json
    items = [{"name": (x.get("name") or "").strip()[:100], "amount": round(float(x.get("amount") or 0), 2)}
             for x in (body.items or []) if (x.get("name") or "").strip()]
    atts = [{"name": (x.get("name") or "").strip()[:200], "url": (x.get("url") or "").strip()[:500]}
            for x in (body.attachments or []) if (x.get("url") or "").strip()]
    db.execute(text(
        "UPDATE oa_team_activities SET cost_detail = :c, attachments = :a WHERE id = :i"
    ), {"c": _json.dumps(items, ensure_ascii=False), "a": _json.dumps(atts, ensure_ascii=False), "i": aid})
    db.commit()
    return {"success": True, "data": {"items": len(items), "attachments": len(atts)}}


@router.post("/{aid}/bill")
def create_bill(aid: int, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    """消费明细生成报销单，进入报销审批流程（管理员/HR）"""
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可生成账单")
    a = db.execute(text(
        "SELECT * FROM oa_team_activities WHERE id = :i AND tenant_id = :t"
    ), {"i": aid, "t": current_user.tenant_id}).mappings().first()
    if not a:
        raise HTTPException(status_code=404, detail="活动不存在")
    import json as _json
    try:
        items = _json.loads(a["cost_detail"] or "[]")
    except Exception:
        items = []
    if not items:
        raise HTTPException(status_code=400, detail="请先编辑消费明细")
    total = round(sum(float(x.get("amount") or 0) for x in items), 2)
    details = [{"content": f"团建·{a['title']}·{x.get('name')}", "date": str(a["start_at"] or "")[:10] or "", "amount": float(x.get("amount") or 0)} for x in items]
    try:
        atts = _json.loads(a["attachments"] or "[]")
    except Exception:
        atts = []
    att_url = "；".join([x.get("url", "") for x in atts])[:500] or None
    att_name = "；".join([x.get("name", "") for x in atts])[:255] or None
    res = db.execute(text(
        "INSERT INTO oa_reimbursements (tenant_id, username, nickname, type, reason, details_json, total, "
        "attachment_url, attachment_name, status) VALUES (:t, :u, :n, '团建费用', :r, :dj, :to, :au, :an, '待审批')"
    ), {"t": current_user.tenant_id, "u": current_user.username,
        "n": current_user.nickname or current_user.username,
        "r": f"团建活动「{a['title']}」费用报销（明细 {len(items)} 项）"[:500],
        "dj": _json.dumps(details, ensure_ascii=False), "to": total,
        "au": att_url, "an": att_name})
    db.commit()
    return {"success": True, "data": {"reimbursement_id": res.lastrowid, "total": total}}


def _admin_like(u: User) -> bool:
    return str(u.role or "").lower() in ("admin", "administrator", "hr")


@router.get("")
def list_activities(db=Depends(get_db), current_user: User = Depends(get_current_user)):
    acts = db.execute(text(
        "SELECT * FROM oa_team_activities WHERE tenant_id = :t ORDER BY id DESC"
    ), {"t": current_user.tenant_id}).mappings().all()
    out = []
    for a in acts:
        a = dict(a)
        signs = db.execute(text(
            "SELECT username, name, signed_at FROM oa_team_signups WHERE activity_id = :i ORDER BY id"
        ), {"i": a["id"]}).mappings().all()
        a["signups"] = [dict(s) for s in signs]
        a["signup_count"] = len(a["signups"])
        a["my_signed"] = any(s["username"] == current_user.username for s in a["signups"])
        for _k in ("cost_detail", "attachments"):
            try:
                import json as _json
                a[_k] = _json.loads(a.get(_k) or "[]")
            except Exception:
                a[_k] = []
        a["cost_total"] = round(sum(float(c.get("amount") or 0) for c in a["cost_detail"]), 2)
        out.append(a)
    return {"success": True, "data": out}


@router.post("")
def create_activity(body: ActivityIn, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可发起团建活动")
    if not (body.title or "").strip():
        raise HTTPException(status_code=400, detail="活动主题必填")
    res = db.execute(text(
        "INSERT INTO oa_team_activities (tenant_id, title, description, start_at, end_at, location, "
        "budget, max_people, deadline, status, creator) "
        "VALUES (:t, :ti, :d, :s, :e, :l, :b, :m, :dl, '待审批', :c)"
    ), {"t": current_user.tenant_id, "ti": body.title.strip(), "d": body.description,
        "s": body.start_at, "e": body.end_at, "l": body.location,
        "b": body.budget or 0, "m": body.max_people or 0, "dl": body.deadline,
        "c": current_user.nickname or current_user.username})
    db.commit()
    return {"success": True, "data": {"id": res.lastrowid}}


class ReviewIn(BaseModel):
    status: str  # 已通过 / 已驳回
    note: Optional[str] = None


@router.post("/{aid}/review")
def review_activity(aid: int, body: ReviewIn, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    """团建活动初步审批：通过→进入报名中，驳回→已驳回（管理员/HR）"""
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可审批团建申请")
    if body.status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="非法状态")
    a = db.execute(text(
        "SELECT id, status FROM oa_team_activities WHERE id = :i AND tenant_id = :t"
    ), {"i": aid, "t": current_user.tenant_id}).first()
    if not a:
        raise HTTPException(status_code=404, detail="活动不存在")
    if a[1] != "待审批":
        raise HTTPException(status_code=400, detail="该申请已处理")
    new_status = "报名中" if body.status == "已通过" else "已驳回"
    db.execute(text(
        "UPDATE oa_team_activities SET status = :s, approve_note = :n WHERE id = :i"
    ), {"s": new_status, "n": (body.note or "")[:255], "i": aid})
    db.commit()
    return {"success": True, "data": {"status": new_status}}


@router.post("/{aid}/signup")
def signup(aid: int, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    a = db.execute(text(
        "SELECT * FROM oa_team_activities WHERE id = :i AND tenant_id = :t"
    ), {"i": aid, "t": current_user.tenant_id}).mappings().first()
    if not a:
        raise HTTPException(status_code=404, detail="活动不存在")
    if a["status"] not in ("报名中",):
        raise HTTPException(status_code=400, detail=f"活动当前为「{a['status']}」，不能报名")
    if a["deadline"]:
        try:
            from datetime import datetime
            if datetime.now() > datetime.strptime(str(a["deadline"])[:19], "%Y-%m-%d %H:%M:%S"):
                raise HTTPException(status_code=400, detail="已过报名截止时间")
        except ValueError:
            pass
    existing = db.execute(text(
        "SELECT id FROM oa_team_signups WHERE activity_id = :i AND username = :u"
    ), {"i": aid, "u": current_user.username}).scalar()
    if existing:
        db.execute(text("DELETE FROM oa_team_signups WHERE id = :i"), {"i": existing})
        db.commit()
        return {"success": True, "data": {"signed": False, "message": "已取消报名"}}
    if (a["max_people"] or 0) > 0:
        cnt = db.execute(text(
            "SELECT COUNT(*) FROM oa_team_signups WHERE activity_id = :i"), {"i": aid}).scalar()
        if cnt >= a["max_people"]:
            raise HTTPException(status_code=400, detail="报名人数已满")
    db.execute(text(
        "INSERT INTO oa_team_signups (tenant_id, activity_id, username, name) VALUES (:t, :i, :u, :n)"
    ), {"t": current_user.tenant_id, "i": aid, "u": current_user.username,
        "n": current_user.nickname or current_user.username})
    db.commit()
    return {"success": True, "data": {"signed": True, "message": "报名成功"}}


class FinishIn(BaseModel):
    status: str  # 已结束 / 已取消 / 进行中 / 报名中
    actual_cost: Optional[float] = None
    photo_url: Optional[str] = None


@router.post("/{aid}/status")
def set_status(aid: int, body: FinishIn, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可变更活动状态")
    if body.status not in ("报名中", "进行中", "已结束", "已取消"):
        raise HTTPException(status_code=400, detail="非法状态")
    a = db.execute(text(
        "SELECT id FROM oa_team_activities WHERE id = :i AND tenant_id = :t"
    ), {"i": aid, "t": current_user.tenant_id}).first()
    if not a:
        raise HTTPException(status_code=404, detail="活动不存在")
    db.execute(text(
        "UPDATE oa_team_activities SET status = :s, "
        "actual_cost = COALESCE(:ac, actual_cost), photo_url = COALESCE(:p, photo_url) WHERE id = :i"
    ), {"s": body.status, "ac": body.actual_cost, "p": body.photo_url, "i": aid})
    db.commit()
    return {"success": True}


@router.delete("/{aid}")
def delete_activity(aid: int, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    if not _admin_like(current_user):
        raise HTTPException(status_code=403, detail="仅管理员/HR 可删除活动")
    db.execute(text("DELETE FROM oa_team_signups WHERE activity_id = :i"), {"i": aid})
    db.execute(text("DELETE FROM oa_team_activities WHERE id = :i AND tenant_id = :t"),
               {"i": aid, "t": current_user.tenant_id})
    db.commit()
    return {"success": True}
