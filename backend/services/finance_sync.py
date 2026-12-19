"""OA 报销审批通过后，单向写入主页系统「财务机器人」流水表。

写入规则（与上一次测试写入保持一致）：
- 一级分类固定为「报销」（不存在则自动创建）
- 二级分类按报销类型映射（如 聚餐费用→聚餐费、团建费用→团建费、社保公积金→社保公积金）
- 流出类型=支出，状态=待支付，收款人=申请人，登记人=申请人（OA报销申请人）
- 摘要格式：[OA报销#单据ID] 申请人｜报销类型｜事由：报销事由，按该前缀幂等去重
- 发生日期取报销单创建日期，金额取报销单费用汇总
"""
from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

REIMBURSE_CATEGORY = "报销"

# 报销类型 → 财务机器人二级分类名称
TYPE_SUB_MAP = {
    "聚餐费用": "聚餐费",
    "聚餐报销": "聚餐费",
    "聚餐费": "聚餐费",
    "团建费用": "团建费",
    "团建报销": "团建费",
    "团建费": "团建费",
    "社保公积金": "社保公积金",
    "下午茶点单": "下午茶费",
    "下午茶": "下午茶费",
    "下午茶费": "下午茶费",
    "差旅报销": "差旅费",
    "差旅费": "差旅费",
    "办公报销": "办公费",
    "办公费": "办公费",
    "办公用品": "办公费",
}


def _ensure_l1_category(db: Session, tenant_id: int) -> int:
    row = db.execute(text(
        "SELECT id FROM finance_categories WHERE tenant_id=:t AND parent_id IS NULL "
        "AND name=:n AND deleted_at IS NULL ORDER BY id LIMIT 1"
    ), {"t": tenant_id, "n": REIMBURSE_CATEGORY}).fetchone()
    if row:
        return int(row[0])
    sort = db.execute(text(
        "SELECT COALESCE(MAX(sort), -1) + 1 FROM finance_categories "
        "WHERE tenant_id=:t AND parent_id IS NULL AND deleted_at IS NULL"
    ), {"t": tenant_id}).scalar() or 0
    db.execute(text(
        "INSERT INTO finance_categories (tenant_id, parent_id, name, sort, is_system) "
        "VALUES (:t, NULL, :n, :s, 0)"
    ), {"t": tenant_id, "n": REIMBURSE_CATEGORY, "s": int(sort)})
    return int(db.execute(text("SELECT LAST_INSERT_ID()")).scalar())


def _ensure_l2_category(db: Session, tenant_id: int, parent_id: int, name: str) -> int:
    row = db.execute(text(
        "SELECT id FROM finance_categories WHERE tenant_id=:t AND parent_id=:p "
        "AND name=:n AND deleted_at IS NULL ORDER BY id LIMIT 1"
    ), {"t": tenant_id, "p": parent_id, "n": name}).fetchone()
    if row:
        return int(row[0])
    sort = db.execute(text(
        "SELECT COALESCE(MAX(sort), -1) + 1 FROM finance_categories "
        "WHERE tenant_id=:t AND parent_id=:p AND deleted_at IS NULL"
    ), {"t": tenant_id, "p": parent_id}).scalar() or 0
    db.execute(text(
        "INSERT INTO finance_categories (tenant_id, parent_id, name, sort, is_system) "
        "VALUES (:t, :p, :n, :s, 0)"
    ), {"t": tenant_id, "p": parent_id, "n": name, "s": int(sort)})
    return int(db.execute(text("SELECT LAST_INSERT_ID()")).scalar())


def sync_reimbursement_to_finance(db: Session, tenant_id: int, rb_id: int) -> dict:
    """将指定报销单（仅已通过）同步为财务机器人流水；不 commit，由调用方统一提交。"""
    rb = db.execute(text(
        "SELECT id, tenant_id, username, nickname, type, reason, total, status, created_at "
        "FROM oa_reimbursements WHERE id=:i AND tenant_id=:t"
    ), {"i": rb_id, "t": tenant_id}).mappings().first()
    if not rb:
        return {"success": False, "reason": "not_found"}
    if (rb["status"] or "") != "已通过":
        return {"success": False, "reason": "not_approved", "status": rb["status"]}

    tag = f"[OA报销#{rb['id']}]"
    exists = db.execute(text(
        "SELECT id FROM finance_records WHERE tenant_id=:t AND description LIKE :p "
        "AND deleted_at IS NULL ORDER BY id LIMIT 1"
    ), {"t": tenant_id, "p": f"{tag}%"}).fetchone()
    if exists:
        return {"success": True, "skipped": True, "record_id": int(exists[0])}

    amount = float(rb["total"] or 0)
    if amount <= 0:
        return {"success": False, "reason": "invalid_amount"}

    l1_id = _ensure_l1_category(db, tenant_id)
    rb_type = (rb["type"] or "").strip()
    sub_name = (TYPE_SUB_MAP.get(rb_type, rb_type or "其他"))[:50]
    l2_id = _ensure_l2_category(db, tenant_id, l1_id, sub_name)

    applicant = (rb["nickname"] or rb["username"] or "未知")[:50]
    reason_txt = (rb["reason"] or "").strip()
    desc = f"{tag} {applicant}｜{rb_type or '报销'}｜事由：{reason_txt}"[:200]
    record_date = rb["created_at"].date() if rb["created_at"] else date.today()

    db.execute(text(
        "INSERT INTO finance_records "
        "(tenant_id, category, category_id, sub_category_id, flow_type, status, record_date, "
        " amount, description, payee, created_by) "
        "VALUES (:t, :cat, :cid, :sid, '支出', '待支付', :d, :a, :desc, :payee, :cb)"
    ), {"t": tenant_id, "cat": REIMBURSE_CATEGORY, "cid": l1_id, "sid": l2_id,
        "d": record_date, "a": amount, "desc": desc, "payee": applicant, "cb": applicant})
    record_id = int(db.execute(text("SELECT LAST_INSERT_ID()")).scalar())
    logger.info("OA报销 #%s 已写入财务机器人流水 #%s（%s / %s）", rb["id"], record_id, REIMBURSE_CATEGORY, sub_name)
    return {"success": True, "skipped": False, "record_id": record_id,
            "category_id": l1_id, "sub_category_id": l2_id, "sub_name": sub_name, "amount": amount}
