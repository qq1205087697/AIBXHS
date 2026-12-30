import asyncio
import json
import logging
import os
import uuid

from fastapi import APIRouter, HTTPException, Depends, Query, UploadFile, File, Form, Header, BackgroundTasks
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text
from datetime import datetime
from urllib.parse import quote

from database.database import get_db, SessionLocal
from config import get_settings
from dependencies import get_current_user, PermissionChecker
from models.user import User
from services import tos_service
from services.operation_log import log_order_create, log_order_confirm, log_order_cancel, log_order_delete, log_order_update
from services.inventory_batch import deduce_inventory_fifo, deduce_inventory_from_specific_batch, apply_deduction, rollback_deduction, recalculate_product_local_stock
from services.excel_helper import create_outbound_excel_template, parse_outbound_excel
from services.feishu_outbound_rpa_service import (
    create_outbound_rpa_records,
    feishu_outbound_rpa_configured,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/outbound-orders", tags=["outbound_orders"])


def _parse_json_list(raw) -> list:
    """JSON 数组文本列 → list（脏数据兜底返回空列表）"""
    if not raw:
        return []
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, TypeError):
        return []

# RPA 回传附件允许的扩展名与大小上限（发票/箱唛常见为 pdf/图片/表格）
RPA_ALLOWED_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
                   ".xlsx", ".xls", ".doc", ".docx", ".csv", ".zip"}
RPA_MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB

# ===== 出库附件 TOS 存储规范（2026-12-09）=====
# 发票：uploads/outbound/invoice/{出库单号}_{时间戳}{rand4}.{ext}      （覆盖式，一票一张）
# 箱唛：uploads/outbound/box_label/{出库单号}_{时间戳}{rand4}.{ext}    （追加式，可多张）
# 备货照片：uploads/outbound/goods/{出库单号}_goods_{时间戳}{rand4}.{ext}
# - 扩展名保留原始文件后缀；原始文件名统一存库（invoice_names / DB file 字段），下载展示用原名
# - rand4 = uuid4 前 4 位，防止同一秒内多次上传对象 key 撞车（RPA 批量回传箱唛场景）
# - RPA 回传与人工上传（/{id}/rpa-upload、/{id}/upload-attachment）共用同一套规则


def _build_outbound_attachment_name(order_number: str, kind: str) -> str:
    """生成出库附件自定义对象名（不含扩展名）：{出库单号}_{kind}_{时间戳}{rand4}

    kind: invoice / boxlabel / goods；扩展名由 tos_service 依据原文件名自动追加。
    """
    safe_stem = "".join(c for c in (order_number or "outbound") if c not in '\\/:*?"<>|')[:60] or "outbound"
    ts = int(datetime.now().timestamp())
    return f"{safe_stem}_{kind}_{ts}{uuid.uuid4().hex[:4]}"


class OutboundItemCreate(BaseModel):
    product_id: int
    quantity: int
    unit_price: Optional[float] = 0
    notes: Optional[str] = None
    selected_batch_id: Optional[int] = None  # 用户选择的批次
    selected_batch_number: Optional[str] = None


class OutboundOrderCreate(BaseModel):
    order_number: str
    outbound_type: str = "other"
    warehouse: Optional[str] = None
    handler: Optional[str] = None
    outbound_date: Optional[str] = None
    store_group_id: Optional[int] = None
    notes: Optional[str] = None
    # 物流/重量（审批前必填）与备货信息
    logistics_company: Optional[str] = None
    shipping_channel: Optional[str] = None
    weight_kg: Optional[float] = None
    box_count: Optional[int] = None
    goods_location: Optional[str] = None
    goods_images: Optional[List[str]] = None
    items: List[OutboundItemCreate]


class OutboundOrderUpdate(BaseModel):
    order_number: Optional[str] = None
    outbound_type: Optional[str] = None
    warehouse: Optional[str] = None
    handler: Optional[str] = None
    outbound_date: Optional[str] = None
    store_group_id: Optional[int] = None
    notes: Optional[str] = None
    # 物流/重量（审批前必填）与备货信息
    logistics_company: Optional[str] = None
    shipping_channel: Optional[str] = None
    weight_kg: Optional[float] = None
    box_count: Optional[int] = None
    goods_location: Optional[str] = None
    goods_images: Optional[List[str]] = None
    items: Optional[List[OutboundItemCreate]] = None


class GoodsInfoUpdate(BaseModel):
    """备货照片/位置补充更新（追加照片不改既有附件）"""
    goods_location: Optional[str] = None
    append_urls: Optional[List[str]] = None
    replace_urls: Optional[List[str]] = None


class AttachmentDeleteRequest(BaseModel):
    """删除发票/箱唛附件（发票无需url即清空；箱唛不传url=清空全部，传url=删指定一张）"""
    task_type: str  # invoice | box_label
    url: Optional[str] = None


@router.get("/")
async def get_outbound_orders(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Optional[str] = None,
    outbound_type: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    store_group_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    try:
        where_conditions = ["oo.tenant_id = :tenant_id", "oo.deleted_at IS NULL"]
        params = {"tenant_id": current_user.tenant_id}

        if status:
            where_conditions.append("oo.status = :status")
            params["status"] = status
        if outbound_type:
            where_conditions.append("oo.outbound_type = :outbound_type")
            params["outbound_type"] = outbound_type
        if search:
            where_conditions.append("(oo.order_number LIKE :search OR oo.handler LIKE :search)")
            params["search"] = f"%{search}%"
        if start_date:
            where_conditions.append("DATE(oo.created_at) >= :start_date")
            params["start_date"] = start_date
        if end_date:
            where_conditions.append("DATE(oo.created_at) <= :end_date")
            params["end_date"] = end_date
        if store_group_id:
            where_conditions.append("oo.store_group_id = :store_group_id")
            params["store_group_id"] = store_group_id

        where_clause = " AND ".join(where_conditions)

        total = db.execute(text(f"SELECT COUNT(*) FROM outbound_orders oo WHERE {where_clause}"), params).scalar() or 0

        offset = (page - 1) * page_size
        params["limit"] = page_size
        params["offset"] = offset

        rows = db.execute(text(f"""
            SELECT oo.id, oo.order_number, oo.outbound_type, oo.warehouse,
                   oo.handler, oo.outbound_date, oo.total_quantity, oo.total_amount,
                   oo.status, oo.notes, oo.created_by, oo.confirmed_at, oo.created_at,
                   oo.confirmed_by, oo.store_group_id, sg.name as store_group_name,
                   oo.logistics_company, oo.shipping_channel, oo.weight_kg,
                   oo.goods_location, oo.goods_images,
                   oo.invoice_urls, oo.invoice_names, oo.invoice_status,
                   oo.box_label_urls, oo.box_label_status, oo.box_count
            FROM outbound_orders oo
            LEFT JOIN store_groups sg ON oo.store_group_id = sg.id AND sg.deleted_at IS NULL
            WHERE {where_clause}
            ORDER BY oo.created_at DESC
            LIMIT :limit OFFSET :offset
        """), params).fetchall()
        
        # 收集所有用户ID
        user_ids = set()
        for row in rows:
            if row[10]:  # created_by
                user_ids.add(row[10])
            if row[13]:  # confirmed_by
                user_ids.add(row[13])
        
        # 批量查询用户信息
        user_map = {}
        if user_ids:
            # 构建查询参数，使用正确的格式处理IN子句
            if len(user_ids) == 1:
                # 单个用户ID
                user_id = next(iter(user_ids))
                user_rows = db.execute(text("""
                    SELECT id, nickname, username FROM users WHERE id = :id
                """), {"id": user_id}).fetchall()
            else:
                # 多个用户ID，动态构建占位符
                placeholders = ', '.join(f':id{i}' for i in range(len(user_ids)))
                user_id_list = list(user_ids)
                params = {f'id{i}': user_id_list[i] for i in range(len(user_id_list))}
                user_rows = db.execute(text(f"""
                    SELECT id, nickname, username FROM users WHERE id IN ({placeholders})
                """), params).fetchall()
            
            for ur in user_rows:
                user_map[ur[0]] = ur[1] or ur[2] or ''

        orders = []
        for row in rows:
            items = db.execute(text("""
                SELECT ooi.id, ooi.product_id, p.name as product_name, p.product_code,
                       ooi.quantity, ooi.unit_price, ooi.total_price,
                       ooi.batch_id, ooi.batch_number, ooi.batch_details, ooi.notes
                FROM outbound_order_items ooi
                LEFT JOIN products p ON p.id = ooi.product_id
                WHERE ooi.outbound_order_id = :oid AND ooi.deleted_at IS NULL
            """), {"oid": row[0]}).fetchall()

            order_items = []
            for item in items:
                batch_details = None
                if item[9]:
                    try:
                        batch_details = json.loads(item[9]) if isinstance(item[9], str) else item[9]
                    except (json.JSONDecodeError, TypeError):
                        pass

                order_items.append({
                    "id": item[0],
                    "product_id": item[1],
                    "product_name": item[2] or f"产品#{item[1]}",
                    "product_code": item[3] or "",
                    "quantity": int(item[4]),
                    "unit_price": float(item[5]) if item[5] else 0,
                    "total_price": float(item[6]) if item[6] else 0,
                    "batch_id": item[7],
                    "batch_number": item[8] or "",
                    "batch_details": batch_details,
                    "notes": item[10] or "",
                })

            orders.append({
                "id": row[0],
                "order_number": row[1],
                "outbound_type": row[2],
                "warehouse": row[3] or "",
                "handler": row[4] or "",
                "outbound_date": row[5].strftime("%Y-%m-%d %H:%M:%S") if row[5] else "",
                "total_quantity": int(row[6]),
                "total_amount": float(row[7]) if row[7] else 0,
                "status": row[8],
                "notes": row[9] or "",
                "created_by": row[10],
                "confirmed_at": row[11].strftime("%Y-%m-%d %H:%M:%S") if row[11] else "",
                "created_at": row[12].strftime("%Y-%m-%d %H:%M:%S") if row[12] else "",
                "confirmed_by": row[13],
                "store_group_id": row[14],
                "store_group_name": row[15] or "",
                "creator_name": user_map.get(row[10], ""),
                "confirmer_name": user_map.get(row[13], ""),
                # 物流/重量（审批必填）与备货信息
                "logistics_company": row[16] or "",
                "shipping_channel": row[17] or "",
                "weight_kg": float(row[18]) if row[18] is not None else None,
                "goods_location": row[19] or "",
                "goods_images": _parse_json_list(row[20]),
                # RPA 发票/箱唛附件（均可多张）
                "invoice_urls": _parse_json_list(row[21]),
                "invoice_names": _parse_json_list(row[22]),
                "invoice_status": row[23] or "",
                "box_label_urls": _parse_json_list(row[24]),
                "box_label_status": row[25] or "",
                "box_count": int(row[26]) if row[26] is not None else None,
                "items": order_items,
            })

        return {"success": True, "data": orders, "total": total, "page": page, "page_size": page_size}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取出库订单失败: {str(e)}")


@router.post("/")
async def create_outbound_order(
    data: OutboundOrderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("outbound:create"))
):
    try:
        if not data.items:
            raise HTTPException(status_code=400, detail="请至少添加一条出库明细")
        # 验证：如果是报废类型，每个商品必须选择批次
        if data.outbound_type == "scrap":
            for item in data.items:
                if not item.selected_batch_id:
                    raise HTTPException(status_code=400, detail="报废类型的出库单必须为每个商品选择指定批次")

        # 验证：如果指定了store_group_id，需要验证是否存在
        if data.store_group_id:
            group_check = db.execute(text(
                "SELECT id FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
            ), {"id": data.store_group_id, "tid": current_user.tenant_id}).fetchone()
            if not group_check:
                raise HTTPException(status_code=400, detail="指定的店铺分组不存在")

        total_qty = sum(item.quantity for item in data.items)
        total_amt = sum((item.quantity * (item.unit_price or 0)) for item in data.items)

        # 正确处理出库日期
        outbound_date_value = datetime.now()
        if data.outbound_date:
            try:
                # 如果传入的是字符串，尝试解析
                outbound_date_value = datetime.strptime(data.outbound_date, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                try:
                    outbound_date_value = datetime.strptime(data.outbound_date, "%Y-%m-%d")
                except ValueError:
                    outbound_date_value = datetime.now()

        db.execute(text("""
            INSERT INTO outbound_orders (tenant_id, order_number, outbound_type,
                warehouse, handler, outbound_date, total_quantity, total_amount, status, store_group_id, notes, created_by, created_at, updated_at,
                logistics_company, shipping_channel, weight_kg, box_count, goods_location, goods_images)
            VALUES (:tenant_id, :order_number, :outbound_type,
                :warehouse, :handler, :outbound_date, :total_quantity, :total_amount, 'draft', :store_group_id, :notes, :created_by, :created_at, :updated_at,
                :logistics_company, :shipping_channel, :weight_kg, :box_count, :goods_location, :goods_images)
        """), {
            "tenant_id": current_user.tenant_id,
            "order_number": data.order_number,
            "outbound_type": data.outbound_type,
            "warehouse": data.warehouse,
            "handler": data.handler,
            "outbound_date": outbound_date_value,
            "total_quantity": total_qty,
            "total_amount": total_amt,
            "store_group_id": data.store_group_id,
            "notes": data.notes,
            "created_by": current_user.id,
            "created_at": datetime.now(),
            "updated_at": datetime.now(),
            "logistics_company": (data.logistics_company or "").strip() or None,
            "shipping_channel": (data.shipping_channel or "").strip() or None,
            "weight_kg": data.weight_kg,
            "box_count": data.box_count,
            "goods_location": (data.goods_location or "").strip() or None,
            "goods_images": json.dumps([u for u in (data.goods_images or []) if u], ensure_ascii=False) if data.goods_images else None,
        })
        order_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()

        for item in data.items:
            total_price = item.quantity * (item.unit_price or 0)
            db.execute(text("""
                INSERT INTO outbound_order_items (outbound_order_id, product_id, quantity, unit_price, total_price, notes, batch_id, batch_number, created_at, updated_at)
                VALUES (:oid, :pid, :qty, :up, :tp, :notes, :bid, :bn, :created_at, :updated_at)
            """), {
                "oid": order_id, "pid": item.product_id, "qty": item.quantity,
                "up": item.unit_price, "tp": total_price, "notes": item.notes,
                "bid": item.selected_batch_id, "bn": item.selected_batch_number,
                "created_at": datetime.now(), "updated_at": datetime.now(),
            })

        db.commit()

        log_order_create(db, current_user.tenant_id, current_user.id, current_user.nickname or current_user.username,
                         "outbound", order_id, data.order_number,
                         {"order_number": data.order_number, "items_count": len(data.items), "total_quantity": total_qty})
        db.commit()

        return {"success": True, "message": "出库订单创建成功", "data": {"id": order_id}}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"创建出库订单失败: {str(e)}")


@router.put("/{order_id}")
async def update_outbound_order(
    order_id: int,
    data: OutboundOrderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("outbound:edit"))
):
    try:
        row = db.execute(text(
            "SELECT id, order_number, status, outbound_type FROM outbound_orders WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
        ), {"id": order_id, "tid": current_user.tenant_id}).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="出库订单不存在")
        if row[2] != "draft":
            raise HTTPException(status_code=400, detail="只能修改草稿状态的订单")

        before_data = {"order_number": row[1], "status": row[2]}

        # 验证：如果指定了store_group_id，需要验证是否存在
        if data.store_group_id:
            group_check = db.execute(text(
                "SELECT id FROM store_groups WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
            ), {"id": data.store_group_id, "tid": current_user.tenant_id}).fetchone()
            if not group_check:
                raise HTTPException(status_code=400, detail="指定的店铺分组不存在")

        effective_type = data.outbound_type if data.outbound_type is not None else row[3]
        if data.items is not None:
            if len(data.items) == 0:
                raise HTTPException(status_code=400, detail="请至少添加一条出库明细")
            if effective_type == "scrap":
                for item in data.items:
                    if not item.selected_batch_id:
                        raise HTTPException(status_code=400, detail="报废类型的出库单必须为每个商品选择指定批次")

        updates = []
        params = {"id": order_id}
        for field in ["order_number", "outbound_type", "warehouse", "handler", "outbound_date", "store_group_id", "notes",
                      "logistics_company", "shipping_channel", "weight_kg", "box_count", "goods_location"]:
            val = getattr(data, field)
            if val is not None:
                if field in ("logistics_company", "shipping_channel", "goods_location"):
                    val = str(val).strip() or None
                updates.append(f"{field} = :{field}")
                params[field] = val
        if data.goods_images is not None:
            updates.append("goods_images = :goods_images")
            params["goods_images"] = json.dumps([u for u in data.goods_images if u], ensure_ascii=False) or None

        if updates:
            db.execute(text(f"UPDATE outbound_orders SET {', '.join(updates)}, updated_at = NOW() WHERE id = :id"), params)

        # 草稿单未扣减库存，直接替换明细并重算合计（与表头同事务提交）
        if data.items is not None:
            total_qty = sum(item.quantity for item in data.items)
            total_amt = sum((item.quantity * (item.unit_price or 0)) for item in data.items)

            db.execute(text("DELETE FROM outbound_order_items WHERE outbound_order_id = :oid"), {"oid": order_id})
            for item in data.items:
                total_price = item.quantity * (item.unit_price or 0)
                db.execute(text("""
                    INSERT INTO outbound_order_items (outbound_order_id, product_id, quantity, unit_price, total_price, notes, batch_id, batch_number, created_at, updated_at)
                    VALUES (:oid, :pid, :qty, :up, :tp, :notes, :bid, :bn, :created_at, :updated_at)
                """), {
                    "oid": order_id, "pid": item.product_id, "qty": item.quantity,
                    "up": item.unit_price, "tp": total_price, "notes": item.notes,
                    "bid": item.selected_batch_id, "bn": item.selected_batch_number,
                    "created_at": datetime.now(), "updated_at": datetime.now(),
                })
            db.execute(text(
                "UPDATE outbound_orders SET total_quantity = :tq, total_amount = :ta, updated_at = NOW() WHERE id = :id"
            ), {"tq": total_qty, "ta": total_amt, "id": order_id})

        db.commit()

        log_order_update(db, current_user.tenant_id, current_user.id, current_user.nickname or current_user.username,
                         "outbound", order_id, row[1], before_data,
                         {"order_number": row[1], "status": "draft"})
        db.commit()

        return {"success": True, "message": "出库订单更新成功"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"更新出库订单失败: {str(e)}")


def _build_outbound_snapshot(db: Session, order_id: int, row) -> dict:
    """构建出库单快照（写飞书RPA多维表用）。

    row 列序（confirm / trigger-rpa 两处 SELECT 保持一致）：
    0=id, 1=order_number, 2=status, 3=tenant_id, 4=outbound_type, 5=store_group_id,
    6=warehouse, 7=logistics_company, 8=shipping_channel, 9=weight_kg, 10=notes
    """
    sg_name = ""
    if row[5]:
        sg_row = db.execute(text(
            "SELECT name FROM store_groups WHERE id = :gid AND deleted_at IS NULL"
        ), {"gid": row[5]}).fetchone()
        sg_name = sg_row[0] if sg_row else ""
    items = db.execute(text("""
        SELECT ooi.quantity, p.name as product_name, p.product_code
        FROM outbound_order_items ooi
        LEFT JOIN products p ON p.id = ooi.product_id
        WHERE ooi.outbound_order_id = :oid AND ooi.deleted_at IS NULL
    """), {"oid": order_id}).fetchall()
    return {
        "id": int(order_id),
        "order_number": row[1] or "",
        "outbound_type": str(row[4] or ""),
        "store_group_id": row[5],
        "store_group_name": sg_name,
        "warehouse": row[6] or "",
        "logistics_company": row[7] or "",
        "shipping_channel": row[8] or "",
        "weight_kg": float(row[9]) if row[9] is not None else None,
        "notes": row[10] or "",
        "items": [
            {"quantity": int(it[0]), "product_name": it[1] or "", "product_code": it[2] or ""}
            for it in items
        ],
    }


async def _run_outbound_rpa_trigger(order_snapshot: dict):
    """后台写飞书RPA任务；全部失败时把附件状态标记为「触发失败」（用独立DB会话）"""
    order_id = order_snapshot.get("id")
    try:
        result = await create_outbound_rpa_records(order_snapshot)
        if result.get("triggered"):
            logger.info("出库单 %s RPA任务已写入飞书（成功 %s / 失败 %s）",
                        order_snapshot.get("order_number"), result.get("success"), result.get("failed"))
        else:
            raise RuntimeError(result.get("message") or "RPA任务写入失败")
    except Exception as e:  # noqa: BLE001
        logger.error("出库单 %s RPA触发失败: %s", order_snapshot.get("order_number"), e)
        try:
            with SessionLocal() as bg_db:
                bg_db.execute(text("""
                    UPDATE outbound_orders
                    SET invoice_status = '触发失败', box_label_status = '触发失败', updated_at = NOW()
                    WHERE id = :id
                """), {"id": order_id})
                bg_db.commit()
        except Exception as db_err:  # noqa: BLE001
            logger.error("RPA触发失败状态回写失败（出库单 %s）: %s", order_id, db_err)


@router.put("/{order_id}/confirm")
async def confirm_outbound_order(
    order_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("outbound:confirm"))
):
    try:
        order = db.execute(text(
            "SELECT id, order_number, status, tenant_id, outbound_type, store_group_id, warehouse, "
            "logistics_company, shipping_channel, weight_kg, notes FROM outbound_orders WHERE id = :id AND deleted_at IS NULL"
        ), {"id": order_id}).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="出库订单不存在")
        if order[2] != "draft":
            raise HTTPException(status_code=400, detail=f"当前状态'{order[2]}'不允许确认")

        outbound_type = order[4]
        store_group_id = order[5]  # 获取店铺分组ID

        # ===== 出库前必填校验：物流公司 / 发货渠道 / 重量公斤数 =====
        missing = []
        if not (order[7] or "").strip():
            missing.append("物流公司")
        if not (order[8] or "").strip():
            missing.append("发货渠道")
        if order[9] is None or float(order[9]) <= 0:
            missing.append("重量（公斤）")
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"出库前必须填写：{'、'.join(missing)}。请先编辑该出库单补充完整，再点出库"
            )

        # 查询店铺分组名称
        store_group_name = None
        if store_group_id:
            sg_row = db.execute(text(
                "SELECT name FROM store_groups WHERE id = :gid AND deleted_at IS NULL"
            ), {"gid": store_group_id}).fetchone()
            if sg_row:
                store_group_name = sg_row[0]

        items = db.execute(text(
            "SELECT ooi.id, ooi.product_id, ooi.quantity, p.name as product_name, p.product_code, ooi.batch_id "
            "FROM outbound_order_items ooi "
            "LEFT JOIN products p ON p.id = ooi.product_id "
            "WHERE ooi.outbound_order_id = :oid AND ooi.deleted_at IS NULL"
        ), {"oid": order_id}).fetchall()
        # 验证：如果是报废类型，每个商品必须选择批次
        if outbound_type == "scrap":
            for item in items:
                if not item[5]:  # item[5] is batch_id
                    raise HTTPException(status_code=400, detail="报废类型的出库单必须为每个商品选择指定批次")

        # 合并同产品的数量，避免重复扣减库存
        product_quantity_map = {}
        product_items_map = {}  # 记录每个产品对应的行项目
        for item in items:
            item_id, product_id, quantity, product_name, product_code, selected_batch_id = item
            if product_id not in product_quantity_map:
                product_quantity_map[product_id] = 0
                product_items_map[product_id] = []
            product_quantity_map[product_id] += int(quantity)
            product_items_map[product_id].append(item)

        deduction_results = []
        deduction_details_all = []

        # 按产品合并扣减库存
        for product_id, total_quantity in product_quantity_map.items():
            # 检查该产品是否有指定批次（如果有多个行，只要有指定批次就按指定批次处理）
            selected_batch_ids = [item[5] for item in product_items_map[product_id] if item[5]]

            if selected_batch_ids:
                # 有指定批次，从指定批次扣减（取第一个指定批次）
                details, actual_qty, fulfilled = deduce_inventory_from_specific_batch(
                    db, current_user.tenant_id, product_id, total_quantity, selected_batch_ids[0], store_group_id
                )
                if not fulfilled:
                    product_name = product_items_map[product_id][0][3] or f"产品#{product_id}"
                    product_code = product_items_map[product_id][0][4] or ""
                    group_msg = f"（店铺分组: {store_group_name}）" if store_group_name else ""
                    raise HTTPException(
                        status_code=400,
                        detail=f"产品「{product_name}」（{product_code}）选择的批次库存不足{group_msg}: 需要{total_quantity}件，当前可用{actual_qty}件"
                    )
            else:
                # 未选择批次，按 FIFO 自动分配
                details, actual_qty, fulfilled = deduce_inventory_fifo(
                    db, current_user.tenant_id, product_id, total_quantity, store_group_id
                )
                if not fulfilled:
                    product_name = product_items_map[product_id][0][3] or f"产品#{product_id}"
                    product_code = product_items_map[product_id][0][4] or ""
                    group_msg = f"（店铺分组: {store_group_name}）" if store_group_name else ""
                    raise HTTPException(
                        status_code=400,
                        detail=f"产品「{product_name}」（{product_code}）库存不足{group_msg}: 需要{total_quantity}件，当前可用{actual_qty}件"
                    )
            deduction_details_all.extend(details)

            batch_info = []
            for d in details:
                batch_info.append(f"批次{d['batch_number']}扣减{d['quantity']}件")

            # 保存所有批次明细为 JSON 字符串
            batch_details_json = json.dumps(details, ensure_ascii=False)
            # 取第一个批次作为主批次
            first_batch_id = details[0]["batch_id"] if len(details) > 0 else None
            first_batch_number = details[0]["batch_number"] if len(details) > 0 else None
            
            # 更新该产品的所有行项目
            for item in product_items_map[product_id]:
                db.execute(text("""
                    UPDATE outbound_order_items SET
                        batch_id = :bid, batch_number = :bn, batch_details = :bd, updated_at = :now
                    WHERE id = :iid
                """), {
                    "bid": first_batch_id, "bn": first_batch_number,
                    "bd": batch_details_json, "now": datetime.now(), "iid": item[0]
                })

            deduction_results.append({
                "product_id": product_id,
                "product_name": product_items_map[product_id][0][3] or f"产品#{product_id}",
                "product_code": product_items_map[product_id][0][4] or "",
                "details": details,
                "batch_info": batch_info,
            })

        apply_deduction(db, deduction_details_all)
        for item in items:
            recalculate_product_local_stock(db, current_user.tenant_id, item[1])

        before_status = order[2]
        rpa_ready = feishu_outbound_rpa_configured()
        db.execute(text("""
            UPDATE outbound_orders SET status = 'confirmed', confirmed_by = :uid, confirmed_at = :now, updated_at = :now,
                invoice_status = :inv_status, box_label_status = :box_status, rpa_triggered_at = :rpa_time,
                invoice_urls = NULL, invoice_names = NULL, invoice_uploaded_at = NULL, box_label_urls = NULL
            WHERE id = :id
        """), {
            "uid": current_user.id, "now": datetime.now(), "id": order_id,
            "inv_status": "待RPA" if rpa_ready else None,
            "box_status": "待RPA" if rpa_ready else None,
            "rpa_time": datetime.now() if rpa_ready else None,
        })
        db.commit()

        # 点出库成功后触发RPA（后台写飞书多维表：发票 + 箱唛两条任务）
        if rpa_ready:
            snapshot = _build_outbound_snapshot(db, order_id, order)
            background_tasks.add_task(_run_outbound_rpa_trigger, snapshot)

        # 构建日志消息
        deduction_msg = "FIFO逻辑: 优先出库最早批次"
        if store_group_id:
            deduction_msg += f"，限定在店铺分组#{store_group_id}范围内"

        log_order_confirm(db, current_user.tenant_id, current_user.id, current_user.nickname or current_user.username,
                          "outbound", order_id, order[1],
                          {"status": before_status, "store_group_id": store_group_id},
                          {"status": "confirmed", "deduction_by_batch": deduction_msg})
        db.commit()

        success_msg = "出库订单已确认，按FIFO规则自动扣减库存"
        if store_group_id:
            success_msg += f"（店铺分组#{store_group_id}）"
        if rpa_ready:
            success_msg += "；发票/箱唛RPA任务已写入飞书"
        else:
            success_msg += "；RPA未触发（请在 backend/.env 配置 FEISHU_OUTBOUND_RPA_BASE_TOKEN/TABLE_ID 后用「触发RPA」重试）"

        return {"success": True, "message": success_msg, "data": {"deduction_results": deduction_results}}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"确认出库订单失败: {str(e)}")


@router.delete("/{order_id}")
async def delete_outbound_order(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("outbound:delete"))
):
    try:
        row = db.execute(text(
            "SELECT id, order_number, status, tenant_id FROM outbound_orders WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
        ), {"id": order_id, "tid": current_user.tenant_id}).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="出库订单不存在")
        
        order_status = row[2]
        
        # 如果是已确认的订单，需要先回滚库存
        if order_status == "confirmed":
            # 获取该订单的出库明细
            items = db.execute(text("""
                SELECT id, product_id, quantity, batch_id, batch_details
                FROM outbound_order_items
                WHERE outbound_order_id = :oid AND deleted_at IS NULL
            """), {"oid": order_id}).fetchall()
            
            # 对于每个出库项，找到对应的库存批次并回滚
            product_ids = set()
            for item in items:
                item_id = item[0]
                product_id = item[1]
                quantity = int(item[2])
                batch_id = item[3]
                batch_details_json = item[4]
                
                product_ids.add(product_id)
                
                if batch_details_json:
                    # 使用 batch_details 中的完整扣减明细来回滚
                    try:
                        if isinstance(batch_details_json, str):
                            batch_details = json.loads(batch_details_json)
                        else:
                            batch_details = batch_details_json
                        
                        if batch_details and len(batch_details) > 0:
                            rollback_deduction(db, batch_details)
                            continue
                    except (json.JSONDecodeError, TypeError):
                        pass
                # 回退方案：如果没有 batch_details，使用原来的单个批次
                if batch_id:
                    # 回滚库存
                    db.execute(text("""
                        UPDATE inventory_batches
                        SET current_quantity = current_quantity + :qty,
                            status = CASE WHEN current_quantity + :qty > 0 THEN 'active' ELSE status END,
                            updated_at = NOW()
                        WHERE id = :batch_id
                    """), {"qty": quantity, "batch_id": batch_id})
            
            # 重新计算产品库存
            for product_id in product_ids:
                recalculate_product_local_stock(db, current_user.tenant_id, product_id)
        
        # 清除关联发货单的出库单ID
        db.execute(text("""
            UPDATE shipment_orders
            SET outbound_order_id = NULL, updated_at = NOW()
            WHERE outbound_order_id = :oid AND tenant_id = :tid
        """), {"oid": order_id, "tid": current_user.tenant_id})

        before_data = {"order_number": row[1], "status": order_status}
        db.execute(text("UPDATE outbound_orders SET deleted_at = NOW() WHERE id = :id"), {"id": order_id})
        db.execute(text("UPDATE outbound_order_items SET deleted_at = NOW() WHERE outbound_order_id = :oid"), {"oid": order_id})
        db.commit()

        log_order_delete(db, current_user.tenant_id, current_user.id, current_user.nickname or current_user.username,
                        "outbound", order_id, row[1], before_data)
        db.commit()

        return {"success": True, "message": "出库订单已删除"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"删除出库订单失败: {str(e)}")


@router.get("/template/download")
async def download_outbound_template(
    current_user: User = Depends(get_current_user)
):
    """下载出库单Excel模板"""
    try:
        file_stream = create_outbound_excel_template()
        filename = f"出库单模板_{datetime.now().strftime('%Y%m%d')}.xlsx"
        encoded_filename = quote(filename)
        return StreamingResponse(
            file_stream,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename={encoded_filename}"}
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"下载模板失败: {str(e)}")


@router.post("/upload/preview")
async def upload_outbound_preview(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """上传出库单Excel预览"""
    try:
        if not file.filename.endswith(('.xlsx', '.xls')):
            raise HTTPException(status_code=400, detail="请上传Excel文件 (.xlsx/.xls)")
        
        file_bytes = await file.read()
        parsed = parse_outbound_excel(file_bytes, db, current_user.tenant_id)
        if isinstance(parsed, dict):
            items = parsed.get("items", []) or []
            order_info = parsed.get("order_info", {}) or {}
        else:
            items = parsed or []
            order_info = {}
        
        # 补充产品信息
        product_ids = [item["product_id"] for item in items]
        product_map = {}
        if product_ids:
            products = db.execute(text("""
                SELECT id, product_code, name 
                FROM products 
                WHERE id IN :ids AND deleted_at IS NULL
            """), {"ids": tuple(product_ids)}).fetchall()
            product_map = {p[0]: (p[1], p[2]) for p in products}
        
        for item in items:
            code, name = product_map.get(item["product_id"], ("", ""))
            item["product_code"] = code
            item["product_name"] = name
            if "notes" not in item:
                item["notes"] = ""
        
        return {"success": True, "data": items, "order_info": order_info}
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"{str(e)}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"解析Excel失败: {str(e)}")


@router.put("/{order_id}/goods")
async def update_outbound_goods(
    order_id: int,
    data: GoodsInfoUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("outbound:edit"))
):
    """更新备货信息：货已备好照片（追加/替换）+ 仓库位置说明。

    前端上传图片走 /api/upload/image 拿 URL 后调本接口；草稿单走主更新接口整体替换。
    """
    try:
        row = db.execute(text(
            "SELECT id, status, goods_images, goods_location FROM outbound_orders "
            "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
        ), {"id": order_id, "tid": current_user.tenant_id}).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="出库订单不存在")
        if row[1] == "cancelled":
            raise HTTPException(status_code=400, detail="已取消的订单不允许更新备货信息")

        existing = _parse_json_list(row[2])
        final_urls = existing
        if data.replace_urls is not None:
            final_urls = [u for u in data.replace_urls if u]
        if data.append_urls:
            for u in data.append_urls:
                if u and u not in final_urls:
                    final_urls.append(u)

        params = {"id": order_id}
        sets = ["updated_at = NOW()"]
        if data.replace_urls is not None or data.append_urls:
            sets.append("goods_images = :goods_images")
            params["goods_images"] = json.dumps(final_urls, ensure_ascii=False) or None
        if data.goods_location is not None:
            sets.append("goods_location = :loc")
            params["loc"] = data.goods_location.strip() or None

        db.execute(text(f"UPDATE outbound_orders SET {', '.join(sets)} WHERE id = :id"), params)
        db.commit()
        return {"success": True, "message": "备货信息已更新", "data": {"goods_images": final_urls}}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"更新备货信息失败: {str(e)}")


@router.post("/{order_id}/rpa-upload")
async def rpa_upload_outbound_attachment(
    order_id: int,
    task_type: str = Form(...),  # invoice=发票 box_label=箱唛
    file: UploadFile = File(...),
    x_callback_token: Optional[str] = Header(default="", alias="X-Callback-Token"),
    db: Session = Depends(get_db),
):
    """RPA 回调接口：发票/箱唛处理完成后上传附件（免登录，X-Callback-Token 鉴权）。

    - task_type=invoice：覆盖发票附件（一票一张发票）
    - task_type=box_label：追加箱唛附件（可多张，分次调用）
    文件存 TOS outbound/ 目录；令牌在 backend/.env 的 RPA_UPLOAD_CALLBACK_TOKEN。
    """
    settings_token = (get_settings().RPA_UPLOAD_CALLBACK_TOKEN or "").strip()
    if not settings_token:
        raise HTTPException(status_code=503, detail="RPA_UPLOAD_CALLBACK_TOKEN 未配置，回传通道已关闭")
    if not x_callback_token or x_callback_token != settings_token:
        raise HTTPException(status_code=401, detail="回传令牌校验失败（X-Callback-Token）")

    if task_type not in ("invoice", "box_label"):
        raise HTTPException(status_code=400, detail="task_type 仅支持 invoice（发票）/ box_label（箱唛）")

    filename = file.filename or "attachment"
    ext = os.path.splitext(filename)[1].lower()
    if ext and ext not in RPA_ALLOWED_EXT:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型 {ext}，允许: {', '.join(sorted(RPA_ALLOWED_EXT))}")

    row = db.execute(text(
        "SELECT id, order_number, invoice_status, box_label_status FROM outbound_orders "
        "WHERE id = :id AND deleted_at IS NULL"
    ), {"id": order_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="出库订单不存在")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="文件内容为空")
    if len(file_bytes) > RPA_MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="文件大小不能超过 50MB")

    try:
        subdir = "outbound/invoice" if task_type == "invoice" else "outbound/box_label"
        kind = "invoice" if task_type == "invoice" else "boxlabel"
        url = await asyncio.to_thread(
            tos_service.upload_file, file_bytes, filename,
            subdir=subdir, custom_name=_build_outbound_attachment_name(row[1], kind),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文件上传存储失败: {str(e)}")

    try:
        _write_outbound_attachment(db, order_id, task_type, url, filename)
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"附件记录写入失败: {str(e)}")

    logger.info("RPA回传附件成功: 出库单 %s(%s) %s -> %s", row[1], order_id, task_type, url)
    return {"success": True, "message": "附件已上传", "data": {"url": url, "task_type": task_type}}


@router.post("/{order_id}/trigger-rpa")
async def trigger_outbound_rpa(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("outbound:confirm"))
):
    """手动（重）触发该出库单的发票/箱唛RPA任务：写飞书多维表记录。

    用于：出库RPA表配置晚了、上次写入失败、RPA丢失任务需要重跑等场景。
    """
    if not feishu_outbound_rpa_configured():
        raise HTTPException(status_code=400, detail="未配置出库RPA多维表，请在 backend/.env 填写 "
                                                    "FEISHU_OUTBOUND_RPA_BASE_TOKEN / FEISHU_OUTBOUND_RPA_TABLE_ID")

    row = db.execute(text(
        "SELECT id, order_number, status, tenant_id, outbound_type, store_group_id, warehouse, "
        "logistics_company, shipping_channel, weight_kg, notes FROM outbound_orders "
        "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
    ), {"id": order_id, "tid": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="出库订单不存在")
    if row[2] == "cancelled":
        raise HTTPException(status_code=400, detail="已取消的订单不需要触发RPA")

    snapshot = _build_outbound_snapshot(db, order_id, row)
    result = await create_outbound_rpa_records(snapshot)

    try:
        if result.get("triggered"):
            db.execute(text("""
                UPDATE outbound_orders
                SET invoice_status = CASE WHEN invoice_urls IS NULL OR invoice_urls = '' OR invoice_urls = '[]' THEN '待RPA' ELSE invoice_status END,
                    box_label_status = CASE WHEN box_label_urls IS NULL OR box_label_urls = '' OR box_label_urls = '[]' THEN '待RPA' ELSE box_label_status END,
                    rpa_triggered_at = NOW(), updated_at = NOW()
                WHERE id = :id
            """), {"id": order_id})
            db.commit()
    except Exception:
        db.rollback()

    if result.get("triggered"):
        msg = f"RPA任务已写入飞书（成功 {result['success']} 条"
        if result.get("failed"):
            msg += f"，失败 {result['failed']} 条：{'；'.join(result.get('errors') or [])[:200]}"
        msg += "）"
        return {"success": True, "message": msg, "data": result}
    raise HTTPException(status_code=500, detail=f"RPA任务写入失败：{'；'.join(result.get('errors') or [])[:300] or result.get('message')}")


def _write_outbound_attachment(db: Session, order_id: int, task_type: str, url: str, filename: str) -> list:
    """发票/箱唛附件落库：均为追加（两类都支持多张）。返回最终附件 URL 列表。"""
    if task_type == "invoice":
        row = db.execute(text(
            "SELECT invoice_urls, invoice_names FROM outbound_orders WHERE id = :id"
        ), {"id": order_id}).fetchone()
        urls = _parse_json_list(row[0])
        names = _parse_json_list(row[1])
        if url not in urls:
            urls.append(url)
            names.append(filename)
        db.execute(text("""
            UPDATE outbound_orders
            SET invoice_urls = :urls, invoice_names = :names, invoice_status = '已完成',
                invoice_uploaded_at = NOW(), updated_at = NOW()
            WHERE id = :id
        """), {"urls": json.dumps(urls, ensure_ascii=False),
               "names": json.dumps(names, ensure_ascii=False), "id": order_id})
        return urls
    existing = db.execute(text(
        "SELECT box_label_urls FROM outbound_orders WHERE id = :id"
    ), {"id": order_id}).scalar()
    urls = _parse_json_list(existing)
    if url not in urls:
        urls.append(url)
    db.execute(text("""
        UPDATE outbound_orders
        SET box_label_urls = :urls, box_label_status = '已完成', updated_at = NOW()
        WHERE id = :id
    """), {"urls": json.dumps(urls, ensure_ascii=False), "id": order_id})
    return urls


@router.post("/{order_id}/upload-attachment")
async def upload_outbound_attachment(
    order_id: int,
    task_type: str = Form(...),  # invoice=发票 box_label=箱唛
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("outbound:edit")),
):
    """人工上传发票/箱唛附件（详情弹窗上传按钮；发票覆盖、箱唛追加，与 RPA 回传共用存储规则）。"""
    if task_type not in ("invoice", "box_label"):
        raise HTTPException(status_code=400, detail="task_type 仅支持 invoice（发票）/ box_label（箱唛）")

    filename = file.filename or "attachment"
    ext = os.path.splitext(filename)[1].lower()
    if ext and ext not in RPA_ALLOWED_EXT:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型 {ext}，允许: {', '.join(sorted(RPA_ALLOWED_EXT))}")

    row = db.execute(text(
        "SELECT id, order_number, status FROM outbound_orders "
        "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
    ), {"id": order_id, "tid": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="出库订单不存在")
    if row[2] == "cancelled":
        raise HTTPException(status_code=400, detail="已取消的订单不允许上传附件")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="文件内容为空")
    if len(file_bytes) > RPA_MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="文件大小不能超过 50MB")

    try:
        subdir = "outbound/invoice" if task_type == "invoice" else "outbound/box_label"
        kind = "invoice" if task_type == "invoice" else "boxlabel"
        url = await asyncio.to_thread(
            tos_service.upload_file, file_bytes, filename,
            subdir=subdir, custom_name=_build_outbound_attachment_name(row[1], kind),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文件上传存储失败: {str(e)}")

    try:
        urls = _write_outbound_attachment(db, order_id, task_type, url, filename)
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"附件记录写入失败: {str(e)}")

    logger.info("人工上传附件: 出库单 %s(%s) %s -> %s（操作人 %s）",
                row[1], order_id, task_type, url, current_user.nickname or current_user.username)
    return {"success": True, "message": "附件已上传", "data": {"url": url, "urls": urls, "task_type": task_type}}


@router.post("/{order_id}/delete-attachment")
async def delete_outbound_attachment(
    order_id: int,
    data: AttachmentDeleteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("outbound:edit")),
):
    """删除发票/箱唛附件（TOS 对象同步清理；对象按单命名仅本单引用，删除安全）。"""
    if data.task_type not in ("invoice", "box_label"):
        raise HTTPException(status_code=400, detail="task_type 仅支持 invoice（发票）/ box_label（箱唛）")

    row = db.execute(text(
        "SELECT id, order_number, status, invoice_urls, invoice_names, box_label_urls FROM outbound_orders "
        "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
    ), {"id": order_id, "tid": current_user.tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="出库订单不存在")
    if row[2] == "cancelled":
        raise HTTPException(status_code=400, detail="已取消的订单不允许操作附件")

    deleted_urls: list = []
    try:
        if data.task_type == "invoice":
            urls = _parse_json_list(row[3])
            names = _parse_json_list(row[4])
            if not urls:
                raise HTTPException(status_code=404, detail="发票附件不存在或已删除")
            if data.url:
                if data.url not in urls:
                    raise HTTPException(status_code=404, detail="发票附件不存在或已删除")
                keep_idx = [i for i, u in enumerate(urls) if u != data.url]
            else:
                keep_idx = []
            remaining = [urls[i] for i in keep_idx]
            remaining_names = [names[i] if i < len(names) else "" for i in keep_idx]
            deleted_urls = [u for i, u in enumerate(urls) if i not in keep_idx]
            db.execute(text("""
                UPDATE outbound_orders
                SET invoice_urls = :urls, invoice_names = :names, invoice_status = :istatus,
                    invoice_uploaded_at = :iup, updated_at = NOW()
                WHERE id = :id
            """), {
                "urls": json.dumps(remaining, ensure_ascii=False) if remaining else None,
                "names": json.dumps(remaining_names, ensure_ascii=False) if remaining else None,
                "istatus": "已完成" if remaining else None,
                "iup": datetime.now() if remaining else None,
                "id": order_id,
            })
        else:
            urls = _parse_json_list(row[4])
            if not urls:
                raise HTTPException(status_code=404, detail="箱唛附件不存在或已删除")
            if data.url:
                if data.url not in urls:
                    raise HTTPException(status_code=404, detail="箱唛附件不存在或已删除")
                remaining = [u for u in urls if u != data.url]
            else:
                remaining = []
            deleted_urls = [u for u in urls if u not in remaining]
            db.execute(text("""
                UPDATE outbound_orders
                SET box_label_urls = :urls, box_label_status = :bstatus, updated_at = NOW()
                WHERE id = :id
            """), {
                "urls": json.dumps(remaining, ensure_ascii=False) if remaining else None,
                "bstatus": "已完成" if remaining else None,
                "id": order_id,
            })
        db.commit()
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"附件删除失败: {str(e)}")

    # TOS 对象删除（尽力而为，失败不影响记录删除；孤儿对象可后续清理）
    for u in deleted_urls:
        try:
            await asyncio.to_thread(tos_service.delete_file, u)
        except Exception as e:  # noqa: BLE001
            logger.warning("TOS 附件对象删除失败（已解引用）: %s, %s", u, e)

    logger.info("删除附件: 出库单 %s(%s) %s 删除 %s 个（操作人 %s）",
                row[1], order_id, data.task_type, len(deleted_urls),
                current_user.nickname or current_user.username)
    return {"success": True, "message": "附件已删除", "data": {"urls": remaining}}