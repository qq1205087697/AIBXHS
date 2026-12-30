from fastapi import APIRouter, HTTPException, Depends, Query
from fastapi.responses import StreamingResponse
from typing import Optional
from sqlalchemy.orm import Session
from sqlalchemy import text
from datetime import datetime
import io
import json

from database.database import get_db
from dependencies import get_current_user, PermissionChecker
from models.user import User

router = APIRouter(prefix="/api/operation-logs", tags=["operation_logs"])

MODULE_LABELS = {
    "inbound": "入库管理",
    "outbound": "出库管理",
    "purchase": "采购管理",
    "product": "产品管理",
    "stock_transfer": "挪货管理",
    "replenishment": "补货管理",
    "shipment": "发货管理",
    "system": "系统管理",
    "page_optimization": "页面优化",
    "oa": "OA系统",
}

# OA 系统已有/支持的操作类型（日志中存中文操作名，供操作类型下拉选择）
OA_ACTION_TYPES = [
    "发布公告", "修改公告", "撤回公告", "删除公告",
    "审批请假", "销假", "删除请假单", "维护工作日历", "调整调休天数",
    "审批加班", "审批报销", "审批设备领用", "审批岗位招新", "审批外出申请",
    "删除外出申请", "设备借出登记", "设备归还登记", "强制占用会议室",
    "发布招聘岗位", "删除招聘岗位", "通过背景调查", "设置候选人结果",
    "注册新员工账号", "挽留离职员工", "确认员工离职", "登记人事异动", "更新离职交接",
    "保存社保缴纳明细", "调整社保价目", "提交社保缴纳确认单", "审批社保缴纳确认单", "提交社保公积金报销单",
    "配置审批流程", "保存绩效评分规则", "处理绩效申诉", "归档绩效",
]

ACTION_LABELS = {
    "create": "创建",
    "update": "更新",
    "delete": "删除",
    "confirm": "审批",
    "cancel": "取消",
    "batch_import": "批量导入",
    "export": "导出",
    "login": "登录",
}


def _build_where_clause(
    tenant_id: int,
    module: Optional[str] = None,
    action: Optional[str] = None,
    user_id: Optional[int] = None,
    target_id: Optional[int] = None,
    target_type: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    search: Optional[str] = None,
):
    """构造操作日志查询条件（列表与导出共用）"""
    where_conditions = ["ol.tenant_id = :tenant_id"]
    params = {"tenant_id": tenant_id}

    if module:
        where_conditions.append("ol.module = :module")
        params["module"] = module
    if action:
        where_conditions.append("ol.action = :action")
        params["action"] = action
    if user_id:
        where_conditions.append("ol.user_id = :user_id")
        params["user_id"] = user_id
    if target_id:
        where_conditions.append("ol.target_id = :target_id")
        params["target_id"] = target_id
    if target_type:
        where_conditions.append("ol.target_type = :target_type")
        params["target_type"] = target_type
    if start_date:
        where_conditions.append("ol.created_at >= :start_date")
        params["start_date"] = start_date
    if end_date:
        where_conditions.append("ol.created_at <= :end_date")
        params["end_date"] = end_date + " 23:59:59"
    if search:
        where_conditions.append(
            "(ol.summary LIKE :search OR ol.username LIKE :search OR ol.target_name LIKE :search OR u.nickname LIKE :search)"
        )
        params["search"] = f"%{search}%"

    return " AND ".join(where_conditions), params


def _format_json_value(value) -> str:
    """导出时把 before/after 数据转成可读 JSON 字符串（Excel 单元格上限 32767 字符）"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value[:32000]
    try:
        return json.dumps(value, ensure_ascii=False)[:32000]
    except Exception:
        return str(value)[:32000]


@router.get("/")
async def get_operation_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    module: Optional[str] = None,
    action: Optional[str] = None,
    user_id: Optional[int] = None,
    target_id: Optional[int] = None,
    target_type: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    try:
        where_clause, params = _build_where_clause(
            current_user.tenant_id, module, action, user_id,
            target_id, target_type, start_date, end_date, search,
        )

        total = db.execute(text(f"""
            SELECT COUNT(*)
            FROM operation_logs ol
            LEFT JOIN users u ON u.id = ol.user_id
            WHERE {where_clause}
        """), params).scalar() or 0

        offset = (page - 1) * page_size
        params["limit"] = page_size
        params["offset"] = offset

        rows = db.execute(text(f"""
            SELECT ol.id, ol.user_id,
                   COALESCE(NULLIF(u.nickname, ''), ol.username) AS username,
                   ol.module, ol.action,
                   ol.target_type, ol.target_id, ol.target_name,
                   ol.before_data, ol.after_data, ol.summary, ol.ip_address, ol.created_at
            FROM operation_logs ol
            LEFT JOIN users u ON u.id = ol.user_id
            WHERE {where_clause}
            ORDER BY ol.created_at DESC
            LIMIT :limit OFFSET :offset
        """), params).fetchall()

        logs = []
        for row in rows:
            before_data = row[8]
            after_data = row[9]
            if isinstance(before_data, str):
                try:
                    before_data = json.loads(before_data)
                except:
                    pass
            if isinstance(after_data, str):
                try:
                    after_data = json.loads(after_data)
                except:
                    pass

            logs.append({
                "id": row[0],
                "user_id": row[1],
                "username": row[2] or "",
                "module": row[3],
                "action": row[4],
                "target_type": row[5] or "",
                "target_id": row[6],
                "target_name": row[7] or "",
                "before_data": before_data,
                "after_data": after_data,
                "summary": row[10] or "",
                "ip_address": row[11] or "",
                "created_at": row[12].strftime("%Y-%m-%d %H:%M:%S") if row[12] else "",
            })

        return {"success": True, "data": logs, "total": total, "page": page, "page_size": page_size}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取操作日志失败: {str(e)}")


@router.get("/users")
async def get_log_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """操作日志中出现的用户列表（用于用户筛选）"""
    try:
        rows = db.execute(text("""
            SELECT ol.user_id,
                   COALESCE(MAX(u.username), MAX(ol.username)) AS username,
                   MAX(u.nickname) AS nickname
            FROM operation_logs ol
            LEFT JOIN users u ON u.id = ol.user_id
            WHERE ol.tenant_id = :tenant_id AND ol.user_id IS NOT NULL
            GROUP BY ol.user_id
            ORDER BY username ASC
        """), {"tenant_id": current_user.tenant_id}).fetchall()

        return {
            "success": True,
            "data": [
                {"id": row[0], "username": row[1] or "", "nickname": row[2] or ""}
                for row in rows
            ],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取日志用户列表失败: {str(e)}")


@router.get("/export")
async def export_operation_logs(
    module: Optional[str] = None,
    action: Optional[str] = None,
    user_id: Optional[int] = None,
    target_id: Optional[int] = None,
    target_type: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("log:export")),
):
    """按当前筛选条件导出操作日志 Excel"""
    try:
        where_clause, params = _build_where_clause(
            current_user.tenant_id, module, action, user_id,
            target_id, target_type, start_date, end_date, search,
        )

        rows = db.execute(text(f"""
            SELECT ol.created_at,
                   COALESCE(NULLIF(u.nickname, ''), ol.username) AS username,
                   ol.module, ol.action,
                   ol.target_type, ol.target_name, ol.summary, ol.ip_address,
                   ol.before_data, ol.after_data
            FROM operation_logs ol
            LEFT JOIN users u ON u.id = ol.user_id
            WHERE {where_clause}
            ORDER BY ol.created_at DESC
        """), params).fetchall()

        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        ws = wb.active
        ws.title = "操作日志"
        headers = ["操作时间", "用户", "模块", "操作类型", "目标类型", "目标名称", "操作摘要", "IP地址", "变更前数据", "变更后数据"]
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)

        for row in rows:
            ws.append([
                row[0].strftime("%Y-%m-%d %H:%M:%S") if row[0] else "",
                row[1] or "",
                MODULE_LABELS.get(row[2], row[2] or ""),
                ACTION_LABELS.get(row[3], row[3] or ""),
                row[4] or "",
                row[5] or "",
                row[6] or "",
                row[7] or "",
                _format_json_value(row[8]),
                _format_json_value(row[9]),
            ])

        widths = [20, 16, 14, 12, 14, 24, 40, 16, 50, 50]
        for idx, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width
        ws.freeze_panes = "A2"

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)

        filename = f"operation_logs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"导出操作日志失败: {str(e)}")


@router.get("/modules")
async def get_log_modules():
    return {
        "success": True,
        "data": ["inbound", "outbound", "purchase", "product", "stock_transfer", "replenishment", "shipment", "system", "page_optimization", "oa"]
    }


@router.get("/actions")
async def get_log_actions(
    module: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """操作类型选项：传 module 时返回该模块对应的操作类型（OA 为中文操作名，动态合并日志中已出现的类型）"""
    if module == "oa":
        dynamic = []
        try:
            rows = db.execute(text("""
                SELECT DISTINCT action FROM operation_logs
                WHERE tenant_id = :tenant_id AND module = 'oa' AND action IS NOT NULL AND action != ''
            """), {"tenant_id": current_user.tenant_id}).fetchall()
            dynamic = [r[0] for r in rows]
        except Exception:
            dynamic = []
        merged = list(OA_ACTION_TYPES)
        for act in dynamic:
            if act not in merged:
                merged.append(act)
        return {"success": True, "data": merged}
    return {
        "success": True,
        "data": ["create", "update", "delete", "confirm", "cancel", "batch_import", "export", "login"]
    }
