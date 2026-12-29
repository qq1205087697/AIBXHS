"""OA 统一审批中台服务。

提供：审批流程模板、审批实例、多级节点（会签/或签）、转交、加签、抄送、
撤回、管理员代审、审批时间线，以及 6 类业务单据的创建/状态回写 handler。

业务类型：leave(请假) / overtime(加班) / reimburse(报销) / supply(领用)
         / hiring(岗位招新) / outing(外出)
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from database.database import engine
from services.oa_audit import log_oa_action

logger = logging.getLogger(__name__)

ADMIN_ROLES = ("admin", "administrator", "hr")

BIZ_TYPES = {
    "leave": "请假申请",
    "overtime": "加班申请",
    "reimburse": "报销申请",
    "supply": "设备领用申请",
    "hiring": "岗位招新申请",
    "outing": "外出申请",
    "social_security": "社保公积金缴纳确认",
    "tea_order": "下午茶下单申请",
}

BIZ_LINKS = {
    "leave": "sub:leave",
    "overtime": "sub:overtime",
    "reimburse": "sub:reimburse",
    "supply": "cat:公司耗材申请",
    "hiring": "sub:hiring",
    "outing": "sub:ap-outing",
    "social_security": "sub:social",
    "tea_order": "cat:下午茶",
}

DEFAULT_STEPS = [{
    "name": "管理员审批",
    "mode": "or",
    "roles": list(ADMIN_ROLES),
    "users": [],
}]

# 各业务类型默认审批节点（未配置流程模板时兜底）；tea_order 默认进入财务审核节点
_DEFAULT_STEPS_BY_TYPE = {
    "tea_order": [{
        "name": "财务审核",
        "mode": "or",
        "roles": list(ADMIN_ROLES),
        "users": [],
    }],
}


def _default_steps_for(biz_type: str) -> list:
    return _DEFAULT_STEPS_BY_TYPE.get(biz_type) or DEFAULT_STEPS

# ==================== 表结构（幂等） ====================

_DDL = (
    """
    CREATE TABLE IF NOT EXISTS oa_approval_flows (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      biz_type VARCHAR(30) NOT NULL COMMENT '业务类型',
      name VARCHAR(100) NOT NULL COMMENT '流程名称',
      steps_json TEXT NOT NULL COMMENT '节点配置JSON',
      enabled TINYINT DEFAULT 1,
      updated_by VARCHAR(100) NULL,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      UNIQUE KEY uk_flow (tenant_id, biz_type)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='OA审批流程模板'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_approval_instances (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      biz_type VARCHAR(30) NOT NULL,
      biz_id INT NOT NULL,
      flow_id INT NULL,
      title VARCHAR(255) NOT NULL DEFAULT '',
      summary VARCHAR(500) NULL,
      applicant_id INT NULL,
      applicant_username VARCHAR(100) NULL,
      applicant_nickname VARCHAR(100) NULL,
      status VARCHAR(20) NOT NULL DEFAULT '审批中' COMMENT '审批中/已通过/已驳回/已撤回',
      current_step INT NOT NULL DEFAULT 0,
      total_steps INT NOT NULL DEFAULT 1,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      finished_at DATETIME NULL,
      KEY idx_ai_biz (tenant_id, biz_type, biz_id),
      KEY idx_ai_status (tenant_id, status),
      KEY idx_ai_applicant (tenant_id, applicant_username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='OA审批实例'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_approval_steps (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      instance_id INT NOT NULL,
      step_index INT NOT NULL DEFAULT 0,
      step_name VARCHAR(100) NOT NULL DEFAULT '',
      mode VARCHAR(10) NOT NULL DEFAULT 'or' COMMENT 'or=或签 and=会签',
      approvers_json TEXT NULL COMMENT '节点审批人快照JSON',
      approved_json TEXT NULL COMMENT '已审批记录JSON',
      status VARCHAR(20) NOT NULL DEFAULT '待审批' COMMENT '未开始/待审批/已通过/已驳回/已撤回',
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      finished_at DATETIME NULL,
      UNIQUE KEY uk_step (instance_id, step_index)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='OA审批节点'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_approval_events (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      instance_id INT NOT NULL,
      step_index INT NOT NULL DEFAULT 0,
      actor_id INT NULL,
      actor_username VARCHAR(100) NULL,
      actor_name VARCHAR(100) NULL,
      action VARCHAR(30) NOT NULL COMMENT '提交/通过/驳回/撤回/转交/加签/抄送/节点通过',
      comment VARCHAR(500) NULL,
      extra_json TEXT NULL,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      KEY idx_ae_inst (instance_id),
      KEY idx_ae_actor (tenant_id, actor_username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='OA审批操作事件/时间线'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_approval_cc (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      instance_id INT NOT NULL,
      username VARCHAR(100) NOT NULL,
      nickname VARCHAR(100) NULL,
      is_read TINYINT DEFAULT 0,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uk_cc (instance_id, username),
      KEY idx_cc_user (tenant_id, username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='OA审批抄送'
    """,
    """
    CREATE TABLE IF NOT EXISTS oa_outing_requests (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tenant_id INT NOT NULL,
      username VARCHAR(100) NOT NULL,
      nickname VARCHAR(100) NULL,
      outing_type VARCHAR(50) NOT NULL DEFAULT '',
      reason TEXT NULL,
      start_at VARCHAR(30) NULL,
      end_at VARCHAR(30) NULL,
      address VARCHAR(255) NULL,
      attachments_json TEXT NULL,
      status VARCHAR(20) NOT NULL DEFAULT '待审批',
      approver VARCHAR(100) NULL,
      approve_note VARCHAR(255) NULL,
      legacy_item_id INT NULL,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      KEY idx_outing_tenant (tenant_id, status),
      KEY idx_outing_user (tenant_id, username),
      UNIQUE KEY uk_outing_legacy (legacy_item_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='OA外出申请'
    """,
)

try:
    with engine.connect() as _conn:
        for _ddl in _DDL:
            _conn.execute(text(_ddl))
        _conn.commit()
except Exception as _e:  # pragma: no cover
    print("初始化审批中台表失败:", _e)


# ==================== 基础工具 ====================

def _loads(raw) -> Any:
    if not raw:
        return None
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return None


def _dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _str(v: Any) -> Optional[str]:
    return str(v) if v is not None else None


def _resolve_role_code(db: Session, user) -> str:
    role = (getattr(user, "role", None) or "").strip()
    if not role:
        rid = getattr(user, "role_id", None)
        if rid:
            try:
                role = db.execute(text(
                    "SELECT code FROM roles WHERE id = :r AND deleted_at IS NULL"
                ), {"r": rid}).scalar() or ""
            except Exception:
                role = ""
    return role.lower()


def is_admin_like(db: Session, user) -> bool:
    return _resolve_role_code(db, user) in ADMIN_ROLES


def _display_name(user) -> str:
    if isinstance(user, dict):
        return user.get("nickname") or user.get("username") or ""
    return getattr(user, "nickname", None) or getattr(user, "username", None) or ""


def _username_of(user) -> str:
    if isinstance(user, dict):
        return user.get("username") or ""
    return getattr(user, "username", None) or ""


def _notify_users(db: Session, tenant_id: int, usernames, title: str, content: str,
                  link: str = "", ntype: str = "approval") -> None:
    targets = [u for u in dict.fromkeys([x for x in (usernames or []) if x])]
    if not targets:
        return
    try:
        placeholders = ",".join(f":u{i}" for i in range(len(targets)))
        params = {"t": tenant_id}
        params.update({f"u{i}": u for i, u in enumerate(targets)})
        rows = db.execute(text(
            f"SELECT id, username FROM users WHERE tenant_id = :t AND deleted_at IS NULL "
            f"AND status = 'active' AND username IN ({placeholders})"
        ), params).fetchall()
        for uid, _uname in rows:
            try:
                nested = db.begin_nested()
                try:
                    db.execute(text(
                        "INSERT INTO notifications (tenant_id, user_id, type, title, content, link, created_at) "
                        "VALUES (:t, :uid, :ntype, :title, :content, :link, NOW())"
                    ), {"t": tenant_id, "uid": uid, "ntype": ntype, "title": title, "content": content[:500], "link": link})
                    nested.commit()
                except Exception:
                    nested.rollback()
            except Exception:
                pass
    except Exception as e:
        logger.warning("审批站内通知失败: %s", e)


def _active_users_by_names(db: Session, tenant_id: int, usernames) -> dict:
    names = [u for u in dict.fromkeys([str(x).strip() for x in (usernames or []) if str(x).strip()])]
    if not names:
        return {}
    placeholders = ",".join(f":n{i}" for i in range(len(names)))
    params = {"t": tenant_id}
    params.update({f"n{i}": n for i, n in enumerate(names)})
    rows = db.execute(text(
        f"SELECT id, username, nickname FROM users WHERE tenant_id = :t AND deleted_at IS NULL "
        f"AND status = 'active' AND username IN ({placeholders})"
    ), params).mappings().all()
    return {r["username"]: dict(r) for r in rows}


# ==================== 流程模板 ====================

def _flow_default_name(biz_type: str) -> str:
    return f"{BIZ_TYPES.get(biz_type, biz_type)}审批流程"


def ensure_default_flows(db: Session, tenant_id: int) -> list:
    rows = db.execute(text(
        "SELECT * FROM oa_approval_flows WHERE tenant_id = :t ORDER BY id"
    ), {"t": tenant_id}).mappings().all()
    existing = {r["biz_type"] for r in rows}
    created = False
    for biz_type, label in BIZ_TYPES.items():
        if biz_type in existing:
            continue
        db.execute(text(
            "INSERT IGNORE INTO oa_approval_flows (tenant_id, biz_type, name, steps_json, enabled, updated_by) "
            "VALUES (:t, :bt, :name, :steps, 1, 'system')"
        ), {"t": tenant_id, "bt": biz_type, "name": _flow_default_name(biz_type),
            "steps": _dumps(_default_steps_for(biz_type))})
        created = True
    if created:
        db.commit()
        rows = db.execute(text(
            "SELECT * FROM oa_approval_flows WHERE tenant_id = :t ORDER BY id"
        ), {"t": tenant_id}).mappings().all()
    return [dict(r) for r in rows]


def _get_flow_steps(db: Session, tenant_id: int, biz_type: str) -> tuple:
    row = db.execute(text(
        "SELECT id, name, steps_json FROM oa_approval_flows "
        "WHERE tenant_id = :t AND biz_type = :bt AND enabled = 1 ORDER BY id DESC LIMIT 1"
    ), {"t": tenant_id, "bt": biz_type}).mappings().first()
    if row:
        steps = _loads(row["steps_json"]) or _default_steps_for(biz_type)
        return row["id"], row["name"], steps
    return None, _flow_default_name(biz_type), _default_steps_for(biz_type)


def _serialize_flow(r: dict) -> dict:
    return {
        "id": r.get("id"),
        "biz_type": r.get("biz_type"),
        "name": r.get("name"),
        "steps": _loads(r.get("steps_json")) or [],
        "enabled": bool(r.get("enabled")),
        "updated_by": r.get("updated_by"),
        "updated_at": _str(r.get("updated_at")),
    }


def list_flows(db: Session, tenant_id: int) -> list:
    rows = ensure_default_flows(db, tenant_id)
    return [_serialize_flow(r) for r in rows]


def validate_flow_steps(steps) -> list:
    if not isinstance(steps, list) or not steps:
        raise HTTPException(status_code=400, detail="审批流程至少需要一个节点")
    out = []
    for i, node in enumerate(steps):
        if not isinstance(node, dict):
            raise HTTPException(status_code=400, detail=f"第 {i + 1} 个节点配置格式错误")
        mode = (node.get("mode") or "or").lower()
        if mode not in ("or", "and"):
            raise HTTPException(status_code=400, detail=f"第 {i + 1} 个节点审批方式只能是 or/and")
        roles = [str(x).strip().lower() for x in (node.get("roles") or []) if str(x).strip()]
        users = [str(x).strip() for x in (node.get("users") or []) if str(x).strip()]
        if not roles and not users:
            raise HTTPException(status_code=400, detail=f"第 {i + 1} 个节点至少配置一个审批角色或审批人")
        out.append({
            "name": (node.get("name") or f"第{i + 1}级审批").strip()[:100],
            "mode": mode,
            "roles": roles,
            "users": users,
        })
    return out


def save_flow(db: Session, tenant_id: int, biz_type: str, payload: dict, actor) -> dict:
    if biz_type not in BIZ_TYPES:
        raise HTTPException(status_code=400, detail="不支持的审批业务类型")
    steps = validate_flow_steps(payload.get("steps"))
    name = (payload.get("name") or _flow_default_name(biz_type)).strip()[:100]
    db.execute(text(
        "INSERT INTO oa_approval_flows (tenant_id, biz_type, name, steps_json, enabled, updated_by) "
        "VALUES (:t, :bt, :name, :steps, 1, :ub) "
        "ON DUPLICATE KEY UPDATE name=VALUES(name), steps_json=VALUES(steps_json), enabled=1, updated_by=VALUES(updated_by)"
    ), {"t": tenant_id, "bt": biz_type, "name": name, "steps": _dumps(steps),
        "ub": _display_name(actor)[:100]})
    log_oa_action(db, actor, "配置审批流程", target_type="approval_flow", target_name=biz_type,
                  after_data={"biz_type": biz_type, "name": name, "steps": steps},
                  summary=f"更新{BIZ_TYPES.get(biz_type, biz_type)}审批流程（{len(steps)} 个节点）")
    db.commit()
    row = db.execute(text(
        "SELECT * FROM oa_approval_flows WHERE tenant_id = :t AND biz_type = :bt"
    ), {"t": tenant_id, "bt": biz_type}).mappings().first()
    return _serialize_flow(dict(row)) if row else {"biz_type": biz_type, "name": name, "steps": steps}


# ==================== 审批人解析 ====================

def _resolve_approvers(db: Session, tenant_id: int, node: dict) -> list:
    if not isinstance(node, dict):
        node = {}
    roles = [str(x).strip().lower() for x in (node.get("roles") or []) if str(x).strip()]
    users = [str(x).strip() for x in (node.get("users") or []) if str(x).strip()]
    result: dict = {}
    if roles:
        placeholders = ",".join(f":r{i}" for i in range(len(roles)))
        params = {"t": tenant_id}
        params.update({f"r{i}": r for i, r in enumerate(roles)})
        rows = db.execute(text(
            f"SELECT DISTINCT u.username, u.nickname FROM users u "
            f"JOIN roles r ON r.id = u.role_id AND r.deleted_at IS NULL "
            f"WHERE u.tenant_id = :t AND u.deleted_at IS NULL AND u.status = 'active' "
            f"AND LOWER(r.code) IN ({placeholders})"
        ), params).mappings().all()
        for r in rows:
            result[r["username"]] = {"username": r["username"], "nickname": r["nickname"] or r["username"]}
    if users:
        resolved = _active_users_by_names(db, tenant_id, users)
        for uname in users:
            u = resolved.get(uname)
            if u:
                result[uname] = {"username": uname, "nickname": u.get("nickname") or uname}
    # 兜底：节点没有可用审批人时回退到管理员/HR
    if not result:
        rows = db.execute(text(
            "SELECT u.username, u.nickname FROM users u JOIN roles r ON r.id = u.role_id AND r.deleted_at IS NULL "
            "WHERE u.tenant_id = :t AND u.deleted_at IS NULL AND u.status = 'active' "
            "AND LOWER(r.code) IN ('admin', 'administrator', 'hr')"
        ), {"t": tenant_id}).mappings().all()
        for r in rows:
            result[r["username"]] = {"username": r["username"], "nickname": r["nickname"] or r["username"]}
    return list(result.values())


# ==================== 实例与节点 ====================

def _add_event(db: Session, tenant_id: int, instance_id: int, step_index: int,
               actor, action: str, comment: str = "", extra: Optional[dict] = None) -> None:
    db.execute(text(
        "INSERT INTO oa_approval_events (tenant_id, instance_id, step_index, actor_id, actor_username, actor_name, action, comment, extra_json) "
        "VALUES (:t, :i, :s, :aid, :au, :an, :ac, :c, :e)"
    ), {
        "t": tenant_id, "i": instance_id, "s": step_index,
        "aid": getattr(actor, "id", None) if not isinstance(actor, dict) else actor.get("id"),
        "au": _username_of(actor) or "system",
        "an": _display_name(actor) or "系统",
        "ac": action, "c": (comment or "")[:500],
        "e": _dumps(extra) if extra else None,
    })


def create_instance(db: Session, actor, biz_type: str, biz_id: int, title: str,
                    summary: str = "", applicant_username: Optional[str] = None,
                    applicant_nickname: Optional[str] = None,
                    applicant_id: Optional[int] = None,
                    commit: bool = False) -> int:
    if biz_type not in BIZ_TYPES:
        raise HTTPException(status_code=400, detail="不支持的审批业务类型")
    tenant_id = actor.tenant_id
    flow_id, flow_name, steps = _get_flow_steps(db, tenant_id, biz_type)
    steps = steps or DEFAULT_STEPS
    a_username = applicant_username or getattr(actor, "username", "") or ""
    a_nickname = applicant_nickname or getattr(actor, "nickname", None) or a_username
    a_id = applicant_id if applicant_id is not None else getattr(actor, "id", None)
    total = len(steps)
    db.execute(text(
        "INSERT INTO oa_approval_instances (tenant_id, biz_type, biz_id, flow_id, title, summary, "
        "applicant_id, applicant_username, applicant_nickname, status, current_step, total_steps) "
        "VALUES (:t, :bt, :bid, :fid, :title, :summary, :aid, :au, :an, '审批中', 0, :total)"
    ), {"t": tenant_id, "bt": biz_type, "bid": biz_id, "fid": flow_id,
        "title": (title or "")[:255], "summary": (summary or "")[:500],
        "aid": a_id, "au": a_username, "an": a_nickname, "total": total})
    inst_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
    for idx, node in enumerate(steps):
        approvers = _resolve_approvers(db, tenant_id, node)
        db.execute(text(
            "INSERT INTO oa_approval_steps (tenant_id, instance_id, step_index, step_name, mode, approvers_json, approved_json, status) "
            "VALUES (:t, :i, :idx, :name, :mode, :ap, '[]', :st)"
        ), {"t": tenant_id, "i": inst_id, "idx": idx,
            "name": (node.get("name") or f"第{idx + 1}级审批")[:100],
            "mode": (node.get("mode") or "or"),
            "ap": _dumps(approvers),
            "st": "待审批" if idx == 0 else "未开始"})
    _add_event(db, tenant_id, inst_id, 0, {"id": a_id, "username": a_username, "nickname": a_nickname},
               "提交", summary or "", {"flow": flow_name})
    if commit:
        db.commit()
    else:
        db.flush()
    return int(inst_id)


def cancel_open_instance(db: Session, tenant_id: int, biz_type: str, biz_id: int,
                         actor, comment: str = "") -> None:
    """当业务单据被删除/取消时，关闭其未完成的审批实例（不直接提交事务）"""
    inst = db.execute(text(
        "SELECT * FROM oa_approval_instances WHERE tenant_id = :t AND biz_type = :bt AND biz_id = :b "
        "ORDER BY id DESC LIMIT 1"
    ), {"t": tenant_id, "bt": biz_type, "b": biz_id}).mappings().first()
    if not inst or inst["status"] != "审批中":
        return
    db.execute(text(
        "UPDATE oa_approval_instances SET status = '已撤回', finished_at = NOW(), updated_at = NOW() WHERE id = :i"
    ), {"i": inst["id"]})
    db.execute(text(
        "UPDATE oa_approval_steps SET status = '已撤回', finished_at = NOW() "
        "WHERE instance_id = :i AND status = '待审批'"
    ), {"i": inst["id"]})
    _add_event(db, tenant_id, inst["id"], inst["current_step"], actor, "撤回", comment or "申请已取消")


def notify_instance_approvers(db: Session, instance_id: int) -> None:
    """给审批实例当前节点的审批人发送站内待办通知（不 commit，由调用方提交）"""
    inst = db.execute(text(
        "SELECT * FROM oa_approval_instances WHERE id = :i"), {"i": instance_id}).mappings().first()
    if not inst or inst["status"] != "审批中":
        return
    step = _get_step(db, instance_id, inst.get("current_step") or 0)
    if not step:
        return
    approvers = _loads(step.get("approvers_json")) or []
    usernames = [a.get("username") for a in approvers if isinstance(a, dict) and a.get("username")]
    if not usernames:
        return
    _notify_users(db, inst["tenant_id"], usernames, "新的审批待办",
                  f"「{inst['title']}」待您审批，请及时处理。",
                  link=BIZ_LINKS.get(inst["biz_type"], ""), ntype="approval")


def _load_instance_locked(db: Session, tenant_id: int, instance_id: int) -> dict:
    inst = db.execute(text(
        "SELECT * FROM oa_approval_instances WHERE id = :i AND tenant_id = :t FOR UPDATE"
    ), {"i": instance_id, "t": tenant_id}).mappings().first()
    if not inst:
        raise HTTPException(status_code=404, detail="审批实例不存在")
    return dict(inst)


def _get_step(db: Session, instance_id: int, step_index: int) -> Optional[dict]:
    row = db.execute(text(
        "SELECT * FROM oa_approval_steps WHERE instance_id = :i AND step_index = :s"
    ), {"i": instance_id, "s": step_index}).mappings().first()
    return dict(row) if row else None


def _can_act_on_step(db: Session, user, step: Optional[dict]) -> bool:
    if not step or step.get("status") != "待审批":
        return False
    if is_admin_like(db, user):
        return True
    uname = _username_of(user)
    approvers = _loads(step.get("approvers_json")) or []
    approved = _loads(step.get("approved_json")) or []
    names = {a.get("username") for a in approvers if isinstance(a, dict)}
    acted = {a.get("username") for a in approved if isinstance(a, dict)}
    return uname in names and uname not in acted


def _approve_core(db: Session, inst: dict, actor, comment: str) -> dict:
    tenant_id = inst["tenant_id"]
    step = _get_step(db, inst["id"], inst["current_step"])
    if not step:
        raise HTTPException(status_code=400, detail="当前审批节点不存在")
    if step["status"] != "待审批":
        raise HTTPException(status_code=400, detail=f"当前节点状态为「{step['status']}」，无法审批")
    approvers = _loads(step.get("approvers_json")) or []
    approved = _loads(step.get("approved_json")) or []
    actor_username = _username_of(actor)
    actor_name = _display_name(actor)
    approver_names = [a.get("username") for a in approvers if isinstance(a, dict)]
    acted_names = [a.get("username") for a in approved if isinstance(a, dict)]
    admin = is_admin_like(db, actor)
    is_approver = actor_username in approver_names
    if actor_username in acted_names:
        raise HTTPException(status_code=400, detail="您已审批过当前节点")
    if not is_approver and not admin:
        raise HTTPException(status_code=403, detail="您不是当前节点的审批人")
    via = "正常审批" if is_approver else "管理员代审"
    approved.append({
        "username": actor_username,
        "nickname": actor_name,
        "action": "通过",
        "comment": (comment or "")[:500],
        "via": via,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    step_index = inst["current_step"]
    _add_event(db, tenant_id, inst["id"], step_index, actor, "通过", comment or "", {"via": via})

    node_done = False
    if via == "管理员代审" or (step.get("mode") or "or") != "and":
        node_done = True
    else:
        remaining = [n for n in approver_names if n not in {a.get("username") for a in approved}]
        node_done = len(remaining) == 0

    if not node_done:
        db.execute(text(
            "UPDATE oa_approval_steps SET approved_json = :ap WHERE id = :sid"
        ), {"ap": _dumps(approved), "sid": step["id"]})
        db.execute(text("UPDATE oa_approval_instances SET updated_at = NOW() WHERE id = :i"), {"i": inst["id"]})
        db.commit()
        return {"instance_id": inst["id"], "status": "审批中", "step_done": False}

    # 当前节点完成
    db.execute(text(
        "UPDATE oa_approval_steps SET approved_json = :ap, status = '已通过', finished_at = NOW() WHERE id = :sid"
    ), {"ap": _dumps(approved), "sid": step["id"]})
    next_index = step_index + 1
    if next_index < inst["total_steps"]:
        next_step = _get_step(db, inst["id"], next_index)
        if next_step:
            db.execute(text(
                "UPDATE oa_approval_steps SET status = '待审批' WHERE id = :sid"
            ), {"sid": next_step["id"]})
        db.execute(text(
            "UPDATE oa_approval_instances SET current_step = :s, updated_at = NOW() WHERE id = :i"
        ), {"s": next_index, "i": inst["id"]})
        _add_event(db, tenant_id, inst["id"], next_index, actor, "节点通过", comment or "")
        next_approvers = (_loads((next_step or {}).get("approvers_json")) or [])
        _notify_users(db, tenant_id, [a.get("username") for a in next_approvers if isinstance(a, dict)],
                      "新的审批待办", f"「{inst['title']}」已进入下一审批节点，请及时处理。",
                      link=BIZ_LINKS.get(inst["biz_type"], ""), ntype="approval")
        db.commit()
        return {"instance_id": inst["id"], "status": "审批中", "step_done": True, "current_step": next_index}

    # 全部节点通过
    db.execute(text(
        "UPDATE oa_approval_instances SET status = '已通过', finished_at = NOW(), updated_at = NOW() WHERE id = :i"
    ), {"i": inst["id"]})
    _add_event(db, tenant_id, inst["id"], step_index, actor, "审批通过", comment or "")
    inst = dict(inst)
    inst["status"] = "已通过"
    _apply_business_result(db, inst, "已通过", actor, comment)
    _notify_users(db, tenant_id, [inst.get("applicant_username")], "审批结果通知",
                  f"您提交的「{inst['title']}」已通过。" + (f"审批意见：{comment}" if comment else ""),
                  link=BIZ_LINKS.get(inst["biz_type"], ""), ntype="approval")
    db.commit()
    return {"instance_id": inst["id"], "status": "已通过", "step_done": True}


def approve_instance(db: Session, instance_id: int, actor, comment: str = "") -> dict:
    inst = _load_instance_locked(db, actor.tenant_id, instance_id)
    if inst["status"] != "审批中":
        raise HTTPException(status_code=400, detail=f"该审批单已{inst['status']}，无法继续审批")
    return _approve_core(db, inst, actor, comment)


def reject_instance(db: Session, instance_id: int, actor, comment: str = "") -> dict:
    if not (comment or "").strip():
        raise HTTPException(status_code=400, detail="驳回必须填写审批意见")
    inst = _load_instance_locked(db, actor.tenant_id, instance_id)
    if inst["status"] != "审批中":
        raise HTTPException(status_code=400, detail=f"该审批单已{inst['status']}，无法驳回")
    step = _get_step(db, inst["id"], inst["current_step"])
    if not step or step["status"] != "待审批":
        raise HTTPException(status_code=400, detail="当前没有可驳回的审批节点")
    if not _can_act_on_step(db, actor, step):
        raise HTTPException(status_code=403, detail="您不是当前节点的审批人")
    approved = _loads(step.get("approved_json")) or []
    approved.append({
        "username": _username_of(actor),
        "nickname": _display_name(actor),
        "action": "驳回",
        "comment": comment.strip()[:500],
        "via": "正常审批" if not is_admin_like(db, actor) else "管理员/审批人",
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    db.execute(text(
        "UPDATE oa_approval_steps SET approved_json = :ap, status = '已驳回', finished_at = NOW() WHERE id = :sid"
    ), {"ap": _dumps(approved), "sid": step["id"]})
    db.execute(text(
        "UPDATE oa_approval_instances SET status = '已驳回', finished_at = NOW(), updated_at = NOW() WHERE id = :i"
    ), {"i": inst["id"]})
    _add_event(db, inst["tenant_id"], inst["id"], inst["current_step"], actor, "驳回", comment.strip())
    inst["status"] = "已驳回"
    _apply_business_result(db, inst, "已驳回", actor, comment.strip())
    _notify_users(db, inst["tenant_id"], [inst.get("applicant_username")], "审批结果通知",
                  f"您提交的「{inst['title']}」已被驳回。审批意见：{comment.strip()}",
                  link=BIZ_LINKS.get(inst["biz_type"], ""), ntype="approval")
    db.commit()
    return {"instance_id": inst["id"], "status": "已驳回"}


def withdraw_instance(db: Session, instance_id: int, actor, comment: str = "") -> dict:
    inst = _load_instance_locked(db, actor.tenant_id, instance_id)
    if inst["status"] != "审批中":
        raise HTTPException(status_code=400, detail=f"该审批单已{inst['status']}，无法撤回")
    if _username_of(actor) != (inst.get("applicant_username") or ""):
        raise HTTPException(status_code=403, detail="仅申请人可撤回")
    step = _get_step(db, inst["id"], inst["current_step"])
    approved = _loads((step or {}).get("approved_json")) or []
    if inst["current_step"] > 0 or len(approved) > 0:
        raise HTTPException(status_code=400, detail="已有审批记录，无法撤回")
    if step:
        db.execute(text(
            "UPDATE oa_approval_steps SET status = '已撤回', finished_at = NOW() WHERE id = :sid"
        ), {"sid": step["id"]})
    db.execute(text(
        "UPDATE oa_approval_instances SET status = '已撤回', finished_at = NOW(), updated_at = NOW() WHERE id = :i"
    ), {"i": inst["id"]})
    _add_event(db, inst["tenant_id"], inst["id"], inst["current_step"], actor, "撤回", comment or "申请人撤回")
    inst["status"] = "已撤回"
    _apply_business_result(db, inst, "已撤回", actor, comment or "申请人撤回")
    db.commit()
    return {"instance_id": inst["id"], "status": "已撤回"}


def transfer_instance(db: Session, instance_id: int, actor, to_username: str, comment: str = "") -> dict:
    inst = _load_instance_locked(db, actor.tenant_id, instance_id)
    if inst["status"] != "审批中":
        raise HTTPException(status_code=400, detail="该审批单已结束，无法转交")
    step = _get_step(db, inst["id"], inst["current_step"])
    if not step or step["status"] != "待审批":
        raise HTTPException(status_code=400, detail="当前没有可转交的审批节点")
    approvers = _loads(step.get("approvers_json")) or []
    approved = _loads(step.get("approved_json")) or []
    uname = _username_of(actor)
    names = [a.get("username") for a in approvers if isinstance(a, dict)]
    if uname not in names:
        raise HTTPException(status_code=403, detail="仅当前节点审批人可转交")
    if any(a.get("username") == uname for a in approved if isinstance(a, dict)):
        raise HTTPException(status_code=400, detail="您已审批过当前节点，无法转交")
    to_username = (to_username or "").strip()
    if not to_username or to_username == uname:
        raise HTTPException(status_code=400, detail="请选择其他审批人")
    target = _active_users_by_names(db, actor.tenant_id, [to_username]).get(to_username)
    if not target:
        raise HTTPException(status_code=404, detail="转交对象不存在或已停用")
    if to_username in names:
        raise HTTPException(status_code=400, detail="该用户已是当前节点审批人")
    new_approvers = [a for a in approvers if a.get("username") != uname]
    new_approvers.append({"username": to_username, "nickname": target.get("nickname") or to_username})
    db.execute(text(
        "UPDATE oa_approval_steps SET approvers_json = :ap WHERE id = :sid"
    ), {"ap": _dumps(new_approvers), "sid": step["id"]})
    db.execute(text("UPDATE oa_approval_instances SET updated_at = NOW() WHERE id = :i"), {"i": inst["id"]})
    _add_event(db, inst["tenant_id"], inst["id"], inst["current_step"], actor, "转交",
               comment or f"转交给 {target.get('nickname') or to_username}",
               {"from": uname, "to": to_username})
    _notify_users(db, inst["tenant_id"], [to_username], "审批转交通知",
                  f"{_display_name(actor)} 将「{inst['title']}」的审批转交给您，请及时处理。",
                  link=BIZ_LINKS.get(inst["biz_type"], ""), ntype="approval")
    db.commit()
    return {"instance_id": inst["id"], "transferred_to": to_username}


def add_sign_instance(db: Session, instance_id: int, actor, usernames, comment: str = "") -> dict:
    inst = _load_instance_locked(db, actor.tenant_id, instance_id)
    if inst["status"] != "审批中":
        raise HTTPException(status_code=400, detail="该审批单已结束，无法加签")
    step = _get_step(db, inst["id"], inst["current_step"])
    if not step or step["status"] != "待审批":
        raise HTTPException(status_code=400, detail="当前没有可加签的审批节点")
    approvers = _loads(step.get("approvers_json")) or []
    approved = _loads(step.get("approved_json")) or []
    uname = _username_of(actor)
    names = [a.get("username") for a in approvers if isinstance(a, dict)]
    if uname not in names and not is_admin_like(db, actor):
        raise HTTPException(status_code=403, detail="仅当前节点审批人或管理员可加签")
    if any(a.get("username") == uname for a in approved if isinstance(a, dict)):
        raise HTTPException(status_code=400, detail="您已审批过当前节点，无法加签")
    targets = [str(x).strip() for x in (usernames or []) if str(x).strip()]
    targets = [x for x in dict.fromkeys(targets) if x not in names]
    if not targets:
        raise HTTPException(status_code=400, detail="请选择需要加签的审批人")
    resolved = _active_users_by_names(db, actor.tenant_id, targets)
    added = []
    for n in targets:
        u = resolved.get(n)
        if u:
            approvers.append({"username": n, "nickname": u.get("nickname") or n})
            added.append(n)
    if not added:
        raise HTTPException(status_code=404, detail="加签对象不存在或已停用")
    # 加签后改为会签：原审批人与加签人均需通过
    db.execute(text(
        "UPDATE oa_approval_steps SET approvers_json = :ap, mode = 'and' WHERE id = :sid"
    ), {"ap": _dumps(approvers), "sid": step["id"]})
    _add_event(db, inst["tenant_id"], inst["id"], inst["current_step"], actor, "加签",
               comment or f"加签：{', '.join(added)}", {"added": added})
    _notify_users(db, inst["tenant_id"], added, "审批加签通知",
                  f"您被加签参与「{inst['title']}」的审批，请及时处理。",
                  link=BIZ_LINKS.get(inst["biz_type"], ""), ntype="approval")
    db.commit()
    return {"instance_id": inst["id"], "added": added}


def add_cc_instance(db: Session, instance_id: int, actor, usernames, comment: str = "") -> dict:
    inst = _load_instance_locked(db, actor.tenant_id, instance_id)
    uname = _username_of(actor)
    allowed = is_admin_like(db, actor) or uname == (inst.get("applicant_username") or "")
    if not allowed:
        step = _get_step(db, inst["id"], inst["current_step"])
        approvers = _loads((step or {}).get("approvers_json")) or []
        if uname not in [a.get("username") for a in approvers if isinstance(a, dict)]:
            raise HTTPException(status_code=403, detail="无权添加抄送人")
    targets = [str(x).strip() for x in (usernames or []) if str(x).strip()]
    targets = list(dict.fromkeys(targets))
    if not targets:
        raise HTTPException(status_code=400, detail="请选择抄送人")
    resolved = _active_users_by_names(db, actor.tenant_id, targets)
    added = []
    for n in targets:
        u = resolved.get(n)
        if not u:
            continue
        db.execute(text(
            "INSERT IGNORE INTO oa_approval_cc (tenant_id, instance_id, username, nickname) "
            "VALUES (:t, :i, :u, :n)"
        ), {"t": actor.tenant_id, "i": inst["id"], "u": n, "n": u.get("nickname") or n})
        added.append(n)
    if not added:
        raise HTTPException(status_code=404, detail="抄送对象不存在或已停用")
    _add_event(db, inst["tenant_id"], inst["id"], inst["current_step"], actor, "抄送",
               comment or f"抄送：{', '.join(added)}", {"cc": added})
    _notify_users(db, inst["tenant_id"], added, "审批抄送通知",
                  f"「{inst['title']}」已抄送给您（申请人：{inst.get('applicant_nickname') or inst.get('applicant_username')}）。",
                  link=BIZ_LINKS.get(inst["biz_type"], ""), ntype="approval")
    db.commit()
    return {"instance_id": inst["id"], "added": added}


# ==================== 业务状态回写 handlers ====================

def _business_row_info(db: Session, tenant_id: int, biz_type: str, biz_id: int) -> dict:
    """读取业务单据关键信息（用于懒创建审批实例）"""
    if biz_type == "leave":
        from models.oa import OaLeaveRequest
        row = db.query(OaLeaveRequest).filter(
            OaLeaveRequest.id == biz_id, OaLeaveRequest.tenant_id == tenant_id).first()
        if not row:
            return {}
        u = db.execute(text("SELECT id FROM users WHERE tenant_id=:t AND username=:u AND deleted_at IS NULL"),
                       {"t": tenant_id, "u": row.username}).mappings().first()
        return {"status": row.status or "待审批",
                "title": f"{row.leave_type}申请（{row.start_date}~{row.end_date}）",
                "summary": (row.reason or "")[:200], "username": row.username,
                "nickname": row.nickname, "user_id": u["id"] if u else None}
    if biz_type == "overtime":
        r = db.execute(text("SELECT id, username, nickname, start_at, end_at, reason, status FROM oa_overtimes WHERE id=:i AND tenant_id=:t"),
                       {"i": biz_id, "t": tenant_id}).mappings().first()
        if not r: return {}
        return {"status": r["status"] or "待审批",
                "title": f"加班申请（{r['start_at']}~{r['end_at']}）",
                "summary": (r["reason"] or "")[:200], "username": r["username"],
                "nickname": r["nickname"], "user_id": _uid(db, tenant_id, r["username"])}
    if biz_type == "reimburse":
        r = db.execute(text("SELECT id, username, nickname, type, reason, total, status FROM oa_reimbursements WHERE id=:i AND tenant_id=:t"),
                       {"i": biz_id, "t": tenant_id}).mappings().first()
        if not r: return {}
        return {"status": r["status"] or "待审批",
                "title": f"报销申请（{r['type'] or '费用'} {r['total']}元）",
                "summary": (r["reason"] or "")[:200], "username": r["username"],
                "nickname": r["nickname"], "user_id": _uid(db, tenant_id, r["username"])}
    if biz_type == "supply":
        r = db.execute(text(
            "SELECT id, username, nickname, item_name, quantity, note, status FROM oa_supply_records WHERE id=:i AND tenant_id=:t"),
            {"i": biz_id, "t": tenant_id}).mappings().first()
        if not r: return {}
        return {"status": r["status"] or "待审批",
                "title": f"设备领用申请（{r['item_name']} ×{r['quantity']}）",
                "summary": (r["note"] or "")[:200], "username": r["username"],
                "nickname": r["nickname"], "user_id": _uid(db, tenant_id, r["username"])}
    if biz_type == "hiring":
        r = db.execute(text(
            "SELECT id, username, nickname, department, headcount, position_name, requirement, reason, status "
            "FROM oa_hiring_requests WHERE id=:i AND tenant_id=:t"),
            {"i": biz_id, "t": tenant_id}).mappings().first()
        if not r: return {}
        return {"status": r["status"] or "待审批",
                "title": f"岗位招新申请（{r['position_name']} ×{r['headcount']}人）",
                "summary": (r["reason"] or "")[:200], "username": r["username"],
                "nickname": r["nickname"], "user_id": _uid(db, tenant_id, r["username"])}
    if biz_type == "outing":
        r = db.execute(text(
            "SELECT id, username, nickname, outing_type, reason, start_at, end_at, status "
            "FROM oa_outing_requests WHERE id=:i AND tenant_id=:t"),
            {"i": biz_id, "t": tenant_id}).mappings().first()
        if not r: return {}
        return {"status": r["status"] or "待审批",
                "title": f"外出申请（{r['outing_type'] or ''} {r['reason'] or ''}）"[:80],
                "summary": (r["reason"] or "")[:200], "username": r["username"],
                "nickname": r["nickname"], "user_id": _uid(db, tenant_id, r["username"])}
    if biz_type == "tea_order":
        r = db.execute(text(
            "SELECT id, biz_date, brand, pay_total, status, approval_status, created_by "
            "FROM oa_tea_order_batches WHERE id=:i AND tenant_id=:t"),
            {"i": biz_id, "t": tenant_id}).mappings().first()
        if not r:
            return {}
        b_status = r["approval_status"] or ""
        status = {"审批中": "待审批", "已通过": "已通过", "已驳回": "已驳回", "已撤回": "已撤回"}.get(b_status, "待审批")
        return {"status": status,
                "title": f"下午茶下单申请（{r['biz_date']} {r['brand']} 预计实付 ¥{float(r['pay_total'] or 0):.2f}）",
                "summary": f"{r['biz_date']} {r['brand']} 下午茶统一下单，预计实付 ¥{float(r['pay_total'] or 0):.2f}",
                "username": r["created_by"], "nickname": r["created_by"],
                "user_id": _uid(db, tenant_id, r["created_by"])}
    if biz_type == "social_security":
        r = db.execute(text(
            "SELECT id, `year_month`, status, total_count, ss_count, fund_count, ss_total, fund_total, "
            "total_amount, applicant_username, applicant_nickname FROM oa_social_security_confirmations "
            "WHERE id=:i AND tenant_id=:t"), {"i": biz_id, "t": tenant_id}).mappings().first()
        if not r:
            return {}
        return {"status": r["status"] or "待审批",
                "title": f"{r['year_month']} 社保公积金缴纳确认单（共 {r['total_count']} 人，合计 {float(r['total_amount'] or 0):.2f} 元）",
                "summary": f"社保 {r['ss_count']} 人 {float(r['ss_total'] or 0):.2f} 元；公积金 {r['fund_count']} 人 {float(r['fund_total'] or 0):.2f} 元",
                "username": r["applicant_username"], "nickname": r["applicant_nickname"],
                "user_id": _uid(db, tenant_id, r["applicant_username"]) if r["applicant_username"] else None}
    return {}


def _uid(db: Session, tenant_id: int, username: str) -> Optional[int]:
    if not username:
        return None
    row = db.execute(text(
        "SELECT id FROM users WHERE tenant_id=:t AND username=:u AND deleted_at IS NULL"
    ), {"t": tenant_id, "u": username}).mappings().first()
    return row["id"] if row else None


def _apply_business_result(db: Session, inst: dict, final_status: str, actor, comment: str = "") -> None:
    """审批终态回写业务单据并执行副作用（不 commit，由调用方统一提交）"""
    tenant_id = inst["tenant_id"]
    biz_type = inst["biz_type"]
    biz_id = inst["biz_id"]
    actor_name = _display_name(actor) or "系统"
    actor_obj = actor if not isinstance(actor, dict) else None
    biz_link = BIZ_LINKS.get(biz_type, "")
    note = comment or ""

    if biz_type == "leave":
        from models.oa import OaLeaveRequest
        row = db.query(OaLeaveRequest).filter(
            OaLeaveRequest.id == biz_id, OaLeaveRequest.tenant_id == tenant_id).first()
        if not row:
            return
        before = {"status": row.status, "approver": row.approver, "approve_note": row.approve_note}
        row.status = final_status
        row.approver = actor_name
        row.approve_note = note
        db.flush()
        from routers.leave_extra import apply_leave_decision_effects
        eff = final_status if final_status in ("已通过", "已驳回") else "已删除"
        try:
            apply_leave_decision_effects(db, row, eff)
        except Exception as e:
            logger.warning("请假审批联动失败: %s", e)
        if final_status != "已撤回":
            _notify_users(db, tenant_id, [row.username], "请假审批结果",
                          f"您的{row.leave_type}申请（{row.start_date}~{row.end_date}）{final_status}"
                          + (f"，审批意见：{note}" if note else ""), link="sub:leave", ntype="leave")
        log_oa_action(db, actor_obj, "审批请假", target_type="leave", target_id=row.id,
                      target_name=f"{row.nickname or row.username} {row.leave_type}",
                      before_data=before,
                      after_data={"status": row.status, "approver": row.approver, "approve_note": row.approve_note},
                      summary=f"审批 {row.nickname or row.username} 的{row.leave_type}申请（{row.start_date}~{row.end_date}）：{final_status}")
        return

    if biz_type == "overtime":
        row = db.execute(text(
            "SELECT id, username, nickname, start_at, end_at, duration, status, approver, approve_note "
            "FROM oa_overtimes WHERE id=:i AND tenant_id=:t"), {"i": biz_id, "t": tenant_id}).mappings().first()
        if not row:
            return
        before = {"status": row["status"], "approver": row["approver"], "approve_note": row["approve_note"]}
        db.execute(text(
            "UPDATE oa_overtimes SET status=:s, approver=:a, approve_note=:n WHERE id=:i AND tenant_id=:t"
        ), {"s": final_status, "a": actor_name, "n": note[:255], "i": biz_id, "t": tenant_id})
        if final_status != "已撤回":
            _notify_users(db, tenant_id, [row["username"]], "加班审批结果",
                          f"您的加班申请（{row['start_at']}~{row['end_at']}，{row['duration']}小时）{final_status}"
                          + (f"，审批意见：{note}" if note else ""), link="sub:overtime", ntype="overtime")
        log_oa_action(db, actor_obj, "审批加班", target_type="overtime", target_id=biz_id,
                      target_name=f"{row['nickname'] or row['username']} {row['start_at']}~{row['end_at']}",
                      before_data=before, after_data={"status": final_status, "approver": actor_name, "approve_note": note},
                      summary=f"审批 {row['nickname'] or row['username']} 的加班申请（{row['start_at']}~{row['end_at']}）：{final_status}")
        return

    if biz_type == "reimburse":
        row = db.execute(text(
            "SELECT id, username, nickname, type, total, status, approver, approve_note "
            "FROM oa_reimbursements WHERE id=:i AND tenant_id=:t"), {"i": biz_id, "t": tenant_id}).mappings().first()
        if not row:
            return
        before = {"status": row["status"], "approver": row["approver"], "approve_note": row["approve_note"]}
        db.execute(text(
            "UPDATE oa_reimbursements SET status=:s, approver=:a, approve_note=:n WHERE id=:i AND tenant_id=:t"
        ), {"s": final_status, "a": actor_name, "n": note[:255], "i": biz_id, "t": tenant_id})
        if final_status == "已通过":
            # 报销审批通过后自动写入主页系统财务机器人（幂等，失败不阻断审批）
            try:
                from services.finance_sync import sync_reimbursement_to_finance
                sync_res = sync_reimbursement_to_finance(db, tenant_id, biz_id)
                if not sync_res.get("success"):
                    logger.info("报销 #%s 写入财务机器人跳过：%s", biz_id, sync_res)
            except Exception as e:
                logger.warning("报销 #%s 写入财务机器人失败：%s", biz_id, e)
        if final_status != "已撤回":
            _notify_users(db, tenant_id, [row["username"]], "报销审批结果",
                          f"您的{row['type'] or '费用'}报销申请（{row['total']}元）{final_status}"
                          + (f"，审批意见：{note}" if note else ""), link="sub:reimburse", ntype="reimburse")
        log_oa_action(db, actor_obj, "审批报销", target_type="reimbursement", target_id=biz_id,
                      target_name=f"{row['nickname'] or row['username']} {row['type'] or ''} {row['total']}元",
                      before_data=before, after_data={"status": final_status, "approver": actor_name, "approve_note": note},
                      summary=f"审批 {row['nickname'] or row['username']} 的{row['type'] or '费用'}报销申请（{row['total']}元）：{final_status}")
        return

    if biz_type == "tea_order":
        row = db.execute(text(
            "SELECT id, biz_date, brand, pay_total, status, approval_status, created_by "
            "FROM oa_tea_order_batches WHERE id=:i AND tenant_id=:t"),
            {"i": biz_id, "t": tenant_id}).mappings().first()
        if not row:
            return
        if final_status == "已通过":
            new_status, new_approval = "已通过待推单", "已通过"
        elif final_status == "已驳回":
            new_status, new_approval = "已驳回", "已驳回"
        else:
            new_status, new_approval = "已报价", "已撤回"
        before = {"status": row["status"], "approval_status": row["approval_status"]}
        db.execute(text(
            "UPDATE oa_tea_order_batches SET status=:st, approval_status=:aps, approver=:a, approve_note=:n, "
            "updated_at=NOW() WHERE id=:i AND tenant_id=:t"
        ), {"st": new_status, "aps": new_approval, "a": actor_name, "n": note[:255], "i": biz_id, "t": tenant_id})
        if final_status != "已撤回" and row["created_by"]:
            tip = "，可到「下午茶 → 全部点单 → 批次下单」推送美团订单并获取支付码" if final_status == "已通过" else ""
            _notify_users(db, tenant_id, [row["created_by"]], "下午茶下单审批结果",
                          f"{row['biz_date']} {row['brand']} 下午茶下单申请（预计实付 ¥{float(row['pay_total'] or 0):.2f}）{final_status}"
                          + (f"，审批意见：{note}" if note else "") + tip,
                          link=biz_link, ntype="approval")
        log_oa_action(db, actor_obj, "审批下午茶下单申请", target_type="tea_order_batch", target_id=biz_id,
                      target_name=f"{row['biz_date']} {row['brand']} ¥{float(row['pay_total'] or 0):.2f}",
                      before_data=before,
                      after_data={"status": new_status, "approval_status": new_approval, "approver": actor_name, "approve_note": note},
                      summary=f"审批 {row['biz_date']} {row['brand']} 下午茶下单申请（预计实付 ¥{float(row['pay_total'] or 0):.2f}）：{final_status}")
        return

    if biz_type == "social_security":
        row = db.execute(text(
            "SELECT id, `year_month`, status, total_count, ss_count, fund_count, ss_total, fund_total, total_amount, "
            "applicant_username, applicant_nickname, approver, approve_note FROM oa_social_security_confirmations "
            "WHERE id=:i AND tenant_id=:t"), {"i": biz_id, "t": tenant_id}).mappings().first()
        if not row:
            return
        before = {"status": row["status"], "approver": row["approver"], "approve_note": row["approve_note"]}
        eff = final_status if final_status in ("已通过", "已驳回") else "已撤回"
        db.execute(text(
            "UPDATE oa_social_security_confirmations SET status=:s, approver=:a, approve_note=:n, updated_at=NOW() "
            "WHERE id=:i AND tenant_id=:t"
        ), {"s": eff, "a": actor_name, "n": note[:255], "i": biz_id, "t": tenant_id})
        if eff in ("已通过", "已驳回"):
            _notify_users(db, tenant_id, [row["applicant_username"]], "社保公积金缴纳确认结果",
                          f"{row['year_month']} 社保公积金缴纳确认单{eff}（共 {row['total_count']} 人，"
                          f"合计 {float(row['total_amount'] or 0):.2f} 元）"
                          + (f"，审批意见：{note}" if note else ""), link="sub:social", ntype="social_security")
        log_oa_action(db, actor_obj, "审批社保缴纳确认单", target_type="social_security_confirmation",
                      target_id=biz_id, target_name=f"{row['year_month']} 缴纳确认单",
                      before_data=before,
                      after_data={"status": eff, "approver": actor_name, "approve_note": note},
                      summary=f"审批 {row['year_month']} 社保公积金缴纳确认单（共 {row['total_count']} 人，"
                              f"合计 {float(row['total_amount'] or 0):.2f} 元）：{eff}")
        return

    if biz_type == "supply":
        row = db.execute(text(
            "SELECT id, username, nickname, item_name, quantity, status, reviewer_name, review_note "
            "FROM oa_supply_records WHERE id=:i AND tenant_id=:t"), {"i": biz_id, "t": tenant_id}).mappings().first()
        if not row:
            return
        before = {"status": row["status"] or "待审批"}
        db.execute(text(
            "UPDATE oa_supply_records SET status=:s, reviewer_name=:r, review_note=:n, reviewed_at=NOW() WHERE id=:i AND tenant_id=:t"
        ), {"s": final_status, "r": actor_name, "n": note[:255], "i": biz_id, "t": tenant_id})
        if final_status == "已通过":
            # 借用类记录：通过后进入「借出中」（仅借还登记，不做库存扣减）
            try:
                db.execute(text(
                    "UPDATE oa_supply_records SET borrow_status='借出中' "
                    "WHERE id=:i AND tenant_id=:t AND COALESCE(is_borrow, 0)=1 AND COALESCE(borrow_status, '')=''"
                ), {"i": biz_id, "t": tenant_id})
            except Exception as e:
                logger.warning("设备借用状态回写失败: %s", e)
        if final_status != "已撤回":
            _notify_users(db, tenant_id, [row["username"]], f"设备领用申请已{final_status}",
                          f"您申请的「{row['item_name']} ×{row['quantity']}」已{final_status}。"
                          + (f"审批意见：{note}" if note else ""), link="cat:公司耗材申请", ntype="supply")
        log_oa_action(db, actor_obj, "审批设备领用", target_type="supply", target_id=biz_id,
                      target_name=f"{row['nickname'] or row['username']} {row['item_name']}×{row['quantity']}",
                      before_data=before, after_data={"status": final_status, "review_note": note},
                      summary=f"审批 {row['nickname'] or row['username']} 的领用申请「{row['item_name']} ×{row['quantity']}」：{final_status}")
        return

    if biz_type == "hiring":
        row = db.execute(text(
            "SELECT id, username, nickname, department, headcount, position_name, requirement, status, position_id "
            "FROM oa_hiring_requests WHERE id=:i AND tenant_id=:t"), {"i": biz_id, "t": tenant_id}).mappings().first()
        if not row:
            return
        before = {"status": row["status"], "position_id": row["position_id"]}
        position_id = row["position_id"]
        if final_status == "已通过" and not position_id:
            db.execute(text(
                "INSERT INTO oa_recruit_positions (tenant_id, position_name, requirement, salary, candidates, "
                "resume_url, status, creator, department) VALUES (:t, :pn, :rq, '面议', '[]', '', '招聘中', :cr, :dp)"
            ), {"t": tenant_id, "pn": row["position_name"], "rq": row["requirement"] or "",
                "cr": row["nickname"] or row["username"], "dp": row["department"]})
            position_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
            try:
                nested = db.begin_nested()
                try:
                    db.execute(text(
                        "INSERT INTO oa_hiring_notices (tenant_id, req_id, username, message, target) "
                        "VALUES (:t, :i, :u, :m, 'hr')"
                    ), {"t": tenant_id, "i": biz_id, "u": _username_of(actor),
                        "m": f"「{row['nickname'] or ''} × {row['headcount']} 人」招新申请已通过，招聘任务已创建（部门：{row['department'] or '未分配'}）"[:500]})
                    nested.commit()
                except Exception:
                    nested.rollback()
            except Exception:
                pass
        db.execute(text(
            "UPDATE oa_hiring_requests SET status=:s, approver=:a, approve_note=:n, position_id=:p WHERE id=:i AND tenant_id=:t"
        ), {"s": final_status, "a": actor_name, "n": note[:255], "p": position_id, "i": biz_id, "t": tenant_id})
        if final_status != "已撤回":
            _notify_users(db, tenant_id, [row["username"]], "岗位招新审批结果",
                          f"您的岗位招新申请（{row['position_name']} × {row['headcount']}人）{final_status}"
                          + (f"，审批意见：{note}" if note else ""), link="sub:hiring", ntype="hiring")
        log_oa_action(db, actor_obj, "审批岗位招新", target_type="hiring_request", target_id=biz_id,
                      target_name=f"{row['position_name']} × {row['headcount']}人",
                      before_data=before, after_data={"status": final_status, "position_id": position_id, "approve_note": note},
                      summary=f"审批 {row['nickname'] or row['username']} 的岗位招新申请（{row['position_name']} × {row['headcount']}人）：{final_status}"
                              + (f"，生成招聘岗位 #{position_id}" if final_status == "已通过" and position_id else ""))
        return

    if biz_type == "outing":
        row = db.execute(text(
            "SELECT id, username, nickname, outing_type, reason, status FROM oa_outing_requests "
            "WHERE id=:i AND tenant_id=:t"), {"i": biz_id, "t": tenant_id}).mappings().first()
        if not row:
            return
        before = {"status": row["status"]}
        db.execute(text(
            "UPDATE oa_outing_requests SET status=:s, approver=:a, approve_note=:n, updated_at=NOW() "
            "WHERE id=:i AND tenant_id=:t"
        ), {"s": final_status, "a": actor_name, "n": note[:255], "i": biz_id, "t": tenant_id})
        if final_status != "已撤回":
            _notify_users(db, tenant_id, [row["username"]], "外出审批结果",
                          f"您的外出申请（{row['outing_type'] or ''} {row['reason'] or ''}）{final_status}"
                          + (f"，审批意见：{note}" if note else ""), link="sub:ap-outing", ntype="outing")
        log_oa_action(db, actor_obj, "审批外出申请", target_type="outing", target_id=biz_id,
                      target_name=f"{row['nickname'] or row['username']} {row['outing_type'] or ''}",
                      before_data=before, after_data={"status": final_status, "approver": actor_name, "approve_note": note},
                      summary=f"审批 {row['nickname'] or row['username']} 的外出申请（{row['outing_type'] or ''}）：{final_status}")
        return


def review_via_approval(db: Session, biz_type: str, biz_id: int, actor, target_status: str,
                        comment: str = "") -> dict:
    """旧模块审批接口统一入口：走统一审批引擎（历史遗留待审批单自动懒创建实例）"""
    if target_status not in ("已通过", "已驳回"):
        raise HTTPException(status_code=400, detail="审批状态不合法")
    tenant_id = actor.tenant_id
    inst = db.execute(text(
        "SELECT * FROM oa_approval_instances WHERE tenant_id=:t AND biz_type=:bt AND biz_id=:b "
        "ORDER BY id DESC LIMIT 1"), {"t": tenant_id, "bt": biz_type, "b": biz_id}).mappings().first()
    if inst:
        if inst["status"] != "审批中":
            raise HTTPException(status_code=400, detail=f"该申请已处理（当前状态：{inst['status']}），不能重复审批")
        inst_id = inst["id"]
    else:
        info = _business_row_info(db, tenant_id, biz_type, biz_id)
        if not info:
            raise HTTPException(status_code=404, detail="申请不存在")
        if info.get("status") != "待审批":
            raise HTTPException(status_code=400, detail=f"该申请已处理（当前状态：{info.get('status')}），不能重复审批")
        inst_id = create_instance(
            db, actor, biz_type, biz_id, title=info.get("title") or BIZ_TYPES.get(biz_type, "审批"),
            summary=info.get("summary") or "",
            applicant_username=info.get("username"), applicant_nickname=info.get("nickname"),
            applicant_id=info.get("user_id"), commit=False,
        )
    if target_status == "已通过":
        return approve_instance(db, inst_id, actor, comment or "")
    return reject_instance(db, inst_id, actor, comment or "")


# ==================== 查询与序列化 ====================

def _serialize_step(s: dict) -> dict:
    return {
        "id": s.get("id"),
        "step_index": s.get("step_index"),
        "step_name": s.get("step_name"),
        "mode": s.get("mode") or "or",
        "approvers": _loads(s.get("approvers_json")) or [],
        "approved": _loads(s.get("approved_json")) or [],
        "status": s.get("status"),
        "created_at": _str(s.get("created_at")),
        "finished_at": _str(s.get("finished_at")),
    }


def _serialize_instance(db: Session, r: dict, viewer=None) -> dict:
    step_idx = max(0, min(r.get("current_step") or 0, max(0, (r.get("total_steps") or 1) - 1)))
    step = _get_step(db, r["id"], step_idx)
    current_approvers = []
    can_act = False
    if step and r.get("status") == "审批中":
        approvers = _loads(step.get("approvers_json")) or []
        approved = _loads(step.get("approved_json")) or []
        acted = {a.get("username") for a in approved if isinstance(a, dict)}
        current_approvers = [a for a in approvers if isinstance(a, dict) and a.get("username") not in acted]
        if viewer is not None:
            can_act = _can_act_on_step(db, viewer, step)
    return {
        "id": r["id"],
        "biz_type": r["biz_type"],
        "biz_type_label": BIZ_TYPES.get(r["biz_type"], r["biz_type"]),
        "biz_id": r["biz_id"],
        "title": r.get("title") or "",
        "summary": r.get("summary") or "",
        "applicant_id": r.get("applicant_id"),
        "applicant_username": r.get("applicant_username") or "",
        "applicant_nickname": r.get("applicant_nickname") or "",
        "status": r.get("status"),
        "current_step": r.get("current_step") or 0,
        "total_steps": r.get("total_steps") or 1,
        "current_step_name": (step or {}).get("step_name") or "",
        "current_approvers": current_approvers,
        "can_act": can_act,
        "created_at": _str(r.get("created_at")),
        "updated_at": _str(r.get("updated_at")),
        "finished_at": _str(r.get("finished_at")),
    }


def get_instance_detail(db: Session, instance_id: int, viewer) -> dict:
    row = db.execute(text(
        "SELECT * FROM oa_approval_instances WHERE id=:i AND tenant_id=:t"
    ), {"i": instance_id, "t": viewer.tenant_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="审批实例不存在")
    r = dict(row)
    steps = db.execute(text(
        "SELECT * FROM oa_approval_steps WHERE instance_id=:i ORDER BY step_index"
    ), {"i": instance_id}).mappings().all()
    events = db.execute(text(
        "SELECT * FROM oa_approval_events WHERE instance_id=:i ORDER BY id"
    ), {"i": instance_id}).mappings().all()
    ccs = db.execute(text(
        "SELECT * FROM oa_approval_cc WHERE instance_id=:i ORDER BY id"
    ), {"i": instance_id}).mappings().all()
    # 查看权限：管理员 / 申请人 / 审批人 / 抄送人 / 事件参与人
    admin = is_admin_like(db, viewer)
    uname = _username_of(viewer)
    step_list = [_serialize_step(dict(s)) for s in steps]
    is_approver = any(
        uname in {a.get("username") for a in (s["approvers"] or []) if isinstance(a, dict)}
        for s in step_list
    )
    is_cc = any((c["username"] == uname) for c in ccs)
    is_actor = any((e["actor_username"] == uname) for e in events)
    if not (admin or uname == (r.get("applicant_username") or "") or is_approver or is_cc or is_actor):
        raise HTTPException(status_code=403, detail="无权查看该审批单")
    data = _serialize_instance(db, r, viewer)
    data["steps"] = step_list
    data["events"] = [{
        "id": e["id"], "step_index": e["step_index"],
        "actor_username": e["actor_username"], "actor_name": e["actor_name"],
        "action": e["action"], "comment": e["comment"] or "",
        "extra": _loads(e["extra_json"]),
        "created_at": _str(e["created_at"]),
    } for e in events]
    data["cc"] = [{
        "id": c["id"], "username": c["username"], "nickname": c["nickname"],
        "is_read": bool(c["is_read"]), "created_at": _str(c["created_at"]),
    } for c in ccs]
    data["is_applicant"] = uname == (r.get("applicant_username") or "")
    data["can_withdraw"] = bool(
        data["is_applicant"] and r.get("status") == "审批中"
        and (r.get("current_step") or 0) == 0
        and not ((_loads((steps[0].get("approved_json") if steps else None)) or []))
    )
    return data


def list_instances(db: Session, viewer, scope: str = "todo", biz_type: str = "",
                   status: str = "", keyword: str = "") -> list:
    tenant_id = viewer.tenant_id
    uname = _username_of(viewer)
    admin = is_admin_like(db, viewer)
    order = " ORDER BY id DESC LIMIT 200"
    if scope == "all":
        if not admin:
            raise HTTPException(status_code=403, detail="仅管理员可查看全部审批单")
        q = "SELECT * FROM oa_approval_instances WHERE tenant_id=:t"
        params: dict = {"t": tenant_id}
    elif scope == "mine":
        q = "SELECT * FROM oa_approval_instances WHERE tenant_id=:t AND applicant_username=:u"
        params = {"t": tenant_id, "u": uname}
    elif scope == "done":
        q = ("SELECT i.* FROM oa_approval_instances i WHERE i.tenant_id=:t AND EXISTS ("
             "SELECT 1 FROM oa_approval_events e WHERE e.instance_id=i.id AND e.tenant_id=:t "
             "AND e.actor_username=:u AND e.action IN ('通过','驳回'))")
        params = {"t": tenant_id, "u": uname}
    else:  # todo
        q = "SELECT * FROM oa_approval_instances WHERE tenant_id=:t AND status='审批中'"
        params = {"t": tenant_id}
    if biz_type:
        q += " AND biz_type=:bt"
        params["bt"] = biz_type
    if status and scope != "todo":
        q += " AND status=:st"
        params["st"] = status
    rows = db.execute(text(q + order), params).mappings().all()
    result = []
    for r in rows:
        d = _serialize_instance(db, dict(r), viewer)
        if scope == "todo" and not admin and not d["can_act"]:
            continue
        if keyword:
            kw = keyword.strip().lower()
            if kw not in (d["title"] + " " + d["applicant_nickname"] + " " + d["applicant_username"]).lower():
                continue
        result.append(d)
    return result


def list_my_cc(db: Session, viewer, only_unread: bool = False) -> list:
    q = (
        "SELECT c.id AS cc_id, c.is_read, c.created_at AS cc_created_at, i.* "
        "FROM oa_approval_cc c JOIN oa_approval_instances i ON i.id=c.instance_id AND i.tenant_id=c.tenant_id "
        "WHERE c.tenant_id=:t AND c.username=:u"
    )
    params: dict = {"t": viewer.tenant_id, "u": _username_of(viewer)}
    if only_unread:
        q += " AND c.is_read=0"
    rows = db.execute(text(q + " ORDER BY c.id DESC LIMIT 100"), params).mappings().all()
    data = []
    for r in rows:
        d = dict(r)
        inst = {k: d[k] for k in ("id", "biz_type", "biz_id", "title", "summary", "applicant_id",
                                 "applicant_username", "applicant_nickname", "status", "current_step",
                                 "total_steps", "created_at", "updated_at", "finished_at") if k in d}
        item = _serialize_instance(db, inst, viewer)
        item["cc_id"] = d["cc_id"]
        item["cc_read"] = bool(d["is_read"])
        item["cc_created_at"] = _str(d["cc_created_at"])
        data.append(item)
    return data


def mark_cc_read(db: Session, viewer, cc_id: int) -> dict:
    res = db.execute(text(
        "UPDATE oa_approval_cc SET is_read=1 WHERE id=:i AND tenant_id=:t AND username=:u"
    ), {"i": cc_id, "t": viewer.tenant_id, "u": _username_of(viewer)})
    if res.rowcount == 0:
        raise HTTPException(status_code=404, detail="抄送记录不存在")
    db.commit()
    return {"success": True}


def approval_stats(db: Session, viewer) -> dict:
    tenant_id = viewer.tenant_id
    uname = _username_of(viewer)
    todo = len(list_instances(db, viewer, "todo"))
    mine = len(list_instances(db, viewer, "mine"))
    cc = len(list_my_cc(db, viewer, only_unread=True))
    return {"todo": todo, "mine": mine, "unread_cc": cc}


def approval_dashboard(db: Session, viewer) -> dict:
    """审批看板统计（管理员）：业务类型分布、状态分布、平均耗时、通过率、部门维度和积压"""
    if not is_admin_like(db, viewer):
        raise HTTPException(status_code=403, detail="仅管理员可查看审批看板")
    tenant_id = viewer.tenant_id
    # 状态分布
    status_rows = db.execute(text(
        "SELECT COALESCE(status, '审批中') AS status, COUNT(*) AS cnt FROM oa_approval_instances "
        "WHERE tenant_id=:t GROUP BY status"
    ), {"t": tenant_id}).mappings().all()
    status_map = {r["status"]: int(r["cnt"] or 0) for r in status_rows}
    total = sum(status_map.values())
    approved = status_map.get("已通过", 0)
    rejected = status_map.get("已驳回", 0)
    decided = approved + rejected
    approval_rate = round(approved / decided * 100, 1) if decided else 0.0
    # 业务类型分布
    biz_rows = db.execute(text(
        "SELECT biz_type, COUNT(*) AS total, "
        "SUM(CASE WHEN status='审批中' THEN 1 ELSE 0 END) AS pending, "
        "SUM(CASE WHEN status='已通过' THEN 1 ELSE 0 END) AS approved, "
        "SUM(CASE WHEN status='已驳回' THEN 1 ELSE 0 END) AS rejected "
        "FROM oa_approval_instances WHERE tenant_id=:t GROUP BY biz_type"
    ), {"t": tenant_id}).mappings().all()
    by_biz = [{
        "biz_type": r["biz_type"],
        "label": BIZ_TYPES.get(r["biz_type"], r["biz_type"]),
        "total": int(r["total"] or 0),
        "pending": int(r["pending"] or 0),
        "approved": int(r["approved"] or 0),
        "rejected": int(r["rejected"] or 0),
    } for r in biz_rows]
    # 平均审批耗时（小时）
    try:
        avg_row = db.execute(text(
            "SELECT AVG(TIMESTAMPDIFF(MINUTE, created_at, finished_at)) / 60.0 "
            "FROM oa_approval_instances WHERE tenant_id=:t AND finished_at IS NOT NULL"
        ), {"t": tenant_id}).scalar()
        avg_hours = round(float(avg_row or 0), 2)
    except Exception:
        avg_hours = 0.0
    # 待办积压：审批中且创建超过 24 小时
    try:
        backlog = db.execute(text(
            "SELECT COUNT(*) FROM oa_approval_instances WHERE tenant_id=:t AND status='审批中' "
            "AND created_at < DATE_SUB(NOW(), INTERVAL 24 HOUR)"
        ), {"t": tenant_id}).scalar() or 0
    except Exception:
        backlog = 0
    # 部门维度（按申请人所在部门）
    try:
        dept_rows = db.execute(text(
            "SELECT COALESCE(d.name, '未分配部门') AS dept, COUNT(*) AS total, "
            "SUM(CASE WHEN i.status='审批中' THEN 1 ELSE 0 END) AS pending, "
            "SUM(CASE WHEN i.status='已通过' THEN 1 ELSE 0 END) AS approved, "
            "SUM(CASE WHEN i.status='已驳回' THEN 1 ELSE 0 END) AS rejected "
            "FROM oa_approval_instances i "
            "LEFT JOIN users u ON u.id = i.applicant_id AND u.tenant_id = i.tenant_id "
            "LEFT JOIN user_departments ud ON ud.user_id = u.id AND ud.tenant_id = i.tenant_id AND ud.deleted_at IS NULL "
            "LEFT JOIN departments d ON d.id = ud.department_id AND d.deleted_at IS NULL "
            "WHERE i.tenant_id=:t GROUP BY dept ORDER BY total DESC"
        ), {"t": tenant_id}).mappings().all()
        by_dept = [{
            "department": r["dept"],
            "total": int(r["total"] or 0),
            "pending": int(r["pending"] or 0),
            "approved": int(r["approved"] or 0),
            "rejected": int(r["rejected"] or 0),
        } for r in dept_rows]
    except Exception:
        by_dept = []
    return {
        "total": total,
        "pending": status_map.get("审批中", 0),
        "approved": approved,
        "rejected": rejected,
        "withdrawn": status_map.get("已撤回", 0),
        "approval_rate": approval_rate,
        "avg_duration_hours": avg_hours,
        "backlog_24h": int(backlog or 0),
        "by_status": status_map,
        "by_biz_type": by_biz,
        "by_department": by_dept,
    }


# ==================== 外出申请序列化 & 旧数据迁移 ====================

def serialize_outing(r: dict) -> dict:
    attachments = _loads(r.get("attachments_json")) or []
    note_parts = []
    if r.get("start_at") and r.get("end_at"):
        note_parts.append(f"时间：{r['start_at']} ~ {r['end_at']}")
    elif r.get("start_at"):
        note_parts.append(f"时间：{r['start_at']}")
    if r.get("address"):
        note_parts.append(f"地址：{r['address']}")
    if attachments:
        note_parts.append("附件：" + "；".join(str(x) for x in attachments))
    if r.get("approve_note"):
        note_parts.append(f"审批意见：{r['approve_note']}")
    note_parts.append(f"【状态:{r.get('status') or '待审批'}】")
    nickname = r.get("nickname") or r.get("username") or ""
    return {
        "id": r["id"],
        "username": r.get("username") or "",
        "nickname": nickname,
        "assignee": nickname,
        "group": r.get("outing_type") or "",
        "outing_type": r.get("outing_type") or "",
        "title": r.get("reason") or "",
        "reason": r.get("reason") or "",
        "start_at": r.get("start_at") or "",
        "end_at": r.get("end_at") or "",
        "address": r.get("address") or "",
        "attachments": attachments,
        "status": r.get("status") or "待审批",
        "approver": r.get("approver") or "",
        "approve_note": r.get("approve_note") or "",
        "note": "；".join(note_parts),
        "created_at": _str(r.get("created_at")),
        "updated_at": _str(r.get("updated_at")),
    }


def migrate_legacy_outings() -> int:
    """把历史存放在 admin_robot_items(category='外出') 的外出申请幂等迁移到独立表"""
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        exists = db.execute(text(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() "
            "AND table_name = 'admin_robot_items'"
        )).scalar()
        if not exists:
            return 0
        rows = db.execute(text(
            "SELECT i.id, i.tenant_id, i.item_group, i.title, i.note, i.assignee, i.created_at "
            "FROM admin_robot_items i WHERE i.category = '外出' "
            "AND NOT EXISTS (SELECT 1 FROM oa_outing_requests o WHERE o.legacy_item_id = i.id)"
        )).mappings().all()
        migrated = 0
        for r in rows:
            note = r.get("note") or ""
            m = re.search(r"【状态[：:]([^】]*)】", note)
            status = m.group(1).strip() if m and m.group(1).strip() in ("待审批", "已通过", "已驳回") else "待审批"
            tm = re.search(r"时间：([^；]+?)\s*~\s*([^；]+)", note)
            addr = re.search(r"地址：([^；]+)", note)
            att = re.search(r"附件：([^；]+)", note)
            appr = re.search(r"审批意见：([^；]+)", note)
            attachments = [x.strip() for x in att.group(1).split("；") if x.strip()] if att else []
            start_at = tm.group(1).strip() if tm else ""
            end_at = tm.group(2).strip() if tm else ""
            db.execute(text(
                "INSERT IGNORE INTO oa_outing_requests (tenant_id, username, nickname, outing_type, reason, "
                "start_at, end_at, address, attachments_json, status, approve_note, legacy_item_id, created_at) "
                "VALUES (:t, :u, :n, :ot, :rs, :sa, :ea, :ad, :att, :st, :an, :lid, :ca)"
            ), {"t": r["tenant_id"], "u": r.get("assignee") or "", "n": r.get("assignee") or "",
                "ot": r.get("item_group") or "", "rs": r.get("title") or "",
                "sa": start_at, "ea": end_at, "ad": addr.group(1).strip() if addr else "",
                "att": _dumps(attachments), "st": status,
                "an": appr.group(1).strip() if appr else "",
                "lid": r["id"], "ca": r.get("created_at")})
            migrated += 1
        if migrated:
            db.commit()
        return migrated
    except Exception as e:
        logger.warning("历史外出申请迁移跳过: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return 0
    finally:
        db.close()
