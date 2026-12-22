"""OA 关键写操作审计日志辅助。

写入 operation_logs 表（module="oa"）。使用 SAVEPOINT 包裹，
审计写入失败不会影响业务主流程或回滚业务数据。
"""
from typing import Any, Optional

from sqlalchemy.orm import Session

from services.operation_log import write_log


def log_oa_action(
    db: Session,
    user: Any,
    action: str,
    target_type: Optional[str] = None,
    target_id: Optional[int] = None,
    target_name: Optional[str] = None,
    before_data: Optional[dict] = None,
    after_data: Optional[dict] = None,
    summary: Optional[str] = None,
) -> None:
    if user is None:
        return
    try:
        display = getattr(user, "nickname", None) or getattr(user, "username", None) or ""
        nested = db.begin_nested()
        try:
            write_log(
                db,
                tenant_id=getattr(user, "tenant_id", None) or 0,
                user_id=getattr(user, "id", None),
                username=display,
                module="oa",
                action=action,
                target_type=target_type,
                target_id=target_id,
                target_name=target_name,
                before_data=before_data,
                after_data=after_data,
                summary=summary or f"{display}{action} {target_type or ''} {target_name or target_id or ''}".strip(),
                commit=False,
            )
            nested.commit()
        except Exception:
            nested.rollback()
    except Exception:
        pass
