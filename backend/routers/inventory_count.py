from fastapi import APIRouter, HTTPException, Depends, UploadFile, File, Request, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List
from sqlalchemy.orm import Session
from sqlalchemy import text
from datetime import datetime
from urllib.parse import quote
import json
import logging

from database.database import get_db
from dependencies import get_current_user, PermissionChecker
from models.user import User
from services.excel_helper import create_inventory_count_template, parse_inventory_count_excel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/inventory-count", tags=["inventory_count"])


class AllocationEntry(BaseModel):
    product_id: int
    quantity: int


class AllocateRequest(BaseModel):
    allocations: List[AllocationEntry]


def _save_unallocated_items(db: Session, tenant_id: int, rows: List[dict]) -> None:
    """把盘存文件中无法匹配产品编码的行写入待分配呆滞库存（同名同仓库的待分配记录做覆盖更新）。"""
    if not rows:
        return

    existing = db.execute(text("""
        SELECT id, product_name, COALESCE(warehouse, '')
        FROM inventory_unallocated_items
        WHERE tenant_id = :tid AND status = 'pending' AND deleted_at IS NULL
        ORDER BY id
    """), {"tid": tenant_id}).fetchall()

    existing_map: dict = {}
    for row in existing:
        existing_map.setdefault((row[1], row[2]), []).append(row[0])

    now = datetime.now()
    for row in rows:
        key = (row["product_name"], row.get("warehouse") or "")
        matched_ids = existing_map.get(key) or []
        if matched_ids:
            db.execute(text("""
                UPDATE inventory_unallocated_items
                SET quantity = :qty, notes = :notes, updated_at = :now
                WHERE id = :id
            """), {
                "qty": row["quantity"],
                "notes": row["notes"],
                "now": now,
                "id": matched_ids.pop(0),
            })
        else:
            db.execute(text("""
                INSERT INTO inventory_unallocated_items
                (tenant_id, product_name, quantity, warehouse, notes, status, created_at, updated_at)
                VALUES (:tid, :name, :qty, :wh, :notes, 'pending', :now, :now)
            """), {
                "tid": tenant_id,
                "name": row["product_name"],
                "qty": row["quantity"],
                "wh": row.get("warehouse") or "",
                "notes": row["notes"],
                "now": now,
            })


@router.get("/template")
async def download_count_template(
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("dead_stock:count"))
):
    """下载仓库盘存模板"""
    try:
        excel_bytes = create_inventory_count_template(db, current_user.tenant_id)
        filename = f"仓库盘存模板_{datetime.now().strftime('%Y%m%d')}.xlsx"
        return StreamingResponse(
            excel_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"}
        )
    except Exception as e:
        logger.error(f"下载盘存模板失败: {e}")
        raise HTTPException(status_code=500, detail=f"下载模板失败: {str(e)}")


@router.post("/upload")
async def upload_count_file(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("dead_stock:count"))
):
    """上传盘存文件，对比差异"""
    try:
        if not file.filename or not file.filename.endswith(('.xlsx', '.xls')):
            raise HTTPException(status_code=400, detail="请上传Excel文件(.xlsx/.xls)")

        file_bytes = await file.read()
        if len(file_bytes) == 0:
            raise HTTPException(status_code=400, detail="文件为空")

        items, unallocated_rows = parse_inventory_count_excel(file_bytes, db, current_user.tenant_id)

        if not items and not unallocated_rows:
            raise HTTPException(status_code=400, detail="没有解析到有效数据")

        _save_unallocated_items(db, current_user.tenant_id, unallocated_rows)
        db.commit()

        diff_items = [item for item in items if item["has_difference"]]
        total_items = len(items)
        diff_count = len(diff_items)

        message = f"盘点完成，共 {total_items} 条记录，{diff_count} 条有差异"
        if unallocated_rows:
            message += f"，{len(unallocated_rows)} 条无法匹配产品编码已加入呆滞库存待分配"

        return {
            "success": True,
            "data": {
                "items": items,
                "total": total_items,
                "diff_count": diff_count,
                "has_diff": diff_count > 0,
                "unallocated_count": len(unallocated_rows),
            },
            "message": message
        }
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"盘存文件解析失败: {e}")
        raise HTTPException(status_code=500, detail=f"盘存文件解析失败: {str(e)}")


@router.post("/confirm")
async def confirm_inventory_count(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("dead_stock:count"))
):
    """确认盘存结果，更新库存并发送差异通知"""
    try:
        body = await request.body()
        data = json.loads(body)
        items = data.get("items", [])

        if not items:
            raise HTTPException(status_code=400, detail="没有需要确认的数据")

        diff_items = [item for item in items if item.get("has_difference")]

        # 关键: 更新 inventory_batches 批次表，而不只是 products.local_quantity
        # 因为产品列表和库存详情都从 inventory_batches 读取数量
        now = datetime.now()
        batch_number_prefix = f"PD{now.strftime('%Y%m%d')}"

        for item in diff_items:
            pid = item["product_id"]
            target_qty = item["count_quantity"]  # 盘点后的目标数量
            warehouse = item.get("warehouse", "") or ""

            # 查找该产品现有的批次
            batches = db.execute(text("""
                SELECT id, current_quantity, initial_quantity, batch_number, unit_price
                FROM inventory_batches
                WHERE product_id = :pid AND tenant_id = :tid AND deleted_at IS NULL
                ORDER BY created_at DESC
            """), {"pid": pid, "tid": current_user.tenant_id}).fetchall()

            if batches:
                # 有现有批次：调整最新批次的 current_quantity
                # 逻辑：先把所有批次的 current_quantity 都设为0，然后把总数量放到最新一批
                total_batch_qty = sum(b[1] for b in batches)
                diff = target_qty - total_batch_qty

                if diff != 0:
                    # 获取最新批次
                    latest_batch = batches[0]
                    new_latest_qty = max(0, latest_batch[1] + diff)

                    # 更新最新批次
                    db.execute(text("""
                        UPDATE inventory_batches
                        SET current_quantity = :cq, updated_at = :now
                        WHERE id = :bid
                    """), {
                        "cq": new_latest_qty,
                        "now": now,
                        "bid": latest_batch[0],
                    })
            else:
                # 没有现有批次：创建一个"盘存调整"批次
                if target_qty > 0:
                    # 获取产品采购价作为批次单价
                    product_info = db.execute(text("""
                        SELECT purchase_price, product_code
                        FROM products WHERE id = :pid AND tenant_id = :tid
                    """), {"pid": pid, "tid": current_user.tenant_id}).fetchone()
                    unit_price = float(product_info[0]) if product_info and product_info[0] else 0

                    # 生成唯一批次号
                    existing_count = db.execute(text("""
                        SELECT COUNT(*) FROM inventory_batches
                        WHERE tenant_id = :tid AND batch_number LIKE :prefix
                    """), {"tid": current_user.tenant_id, "prefix": f"{batch_number_prefix}%"}).scalar() or 0
                    batch_num = f"{batch_number_prefix}-{(existing_count + 1):04d}"

                    db.execute(text("""
                        INSERT INTO inventory_batches
                        (tenant_id, product_id, batch_number, initial_quantity, current_quantity,
                         locked_quantity, unit_price, warehouse, inbound_date, status, notes)
                        VALUES
                        (:tid, :pid, :bn, :iq, :cq, 0, :up, :wh, :now, 'active', :notes)
                    """), {
                        "tid": current_user.tenant_id,
                        "pid": pid,
                        "bn": batch_num,
                        "iq": target_qty,
                        "cq": target_qty,
                        "up": unit_price,
                        "wh": warehouse,
                        "now": now,
                        "notes": "盘存调整",
                    })

            # 同步更新 products.local_quantity 和 local_warehouse
            db.execute(text("""
                UPDATE products
                SET local_quantity = :qty, local_warehouse = :wh, updated_at = :now
                WHERE id = :pid AND tenant_id = :tid
            """), {
                "qty": target_qty,
                "wh": warehouse,
                "pid": pid,
                "tid": current_user.tenant_id,
                "now": now,
            })

        # 提交库存更新
        db.commit()

        # 发送差异通知（失败不影响库存更新）
        if diff_items:
            try:
                notification_users = db.execute(text("""
                    SELECT id FROM users
                    WHERE tenant_id = :tid AND deleted_at IS NULL
                """), {"tid": current_user.tenant_id}).fetchall()

                if notification_users:
                    diff_detail_lines = []
                    for item in diff_items:
                        diff_detail_lines.append(
                            f"  {item['product_code']} {item['product_name']}: "
                            f"系统库存 {item['system_quantity']} → 盘点 {item['count_quantity']} "
                            f"(差异: {'+' if item['difference'] > 0 else ''}{item['difference']})"
                        )

                    title = f"仓库盘存差异通知 - {datetime.now().strftime('%Y-%m-%d %H:%M')}"
                    content = (
                        f"【盘存差异】\n"
                        f"操作人：{current_user.username}\n\n"
                        f"以下产品库存存在差异：\n" + "\n".join(diff_detail_lines)
                    )

                    for (uid,) in notification_users:
                        exists = db.execute(text("""
                            SELECT COUNT(*) FROM notifications
                            WHERE tenant_id = :tid AND user_id = :uid AND title = :title
                              AND created_at >= DATE_SUB(NOW(), INTERVAL 5 MINUTE)
                        """), {
                            "tid": current_user.tenant_id,
                            "uid": uid,
                            "title": title,
                        }).scalar()
                        if exists > 0:
                            continue
                        db.execute(text("""
                            INSERT INTO notifications (tenant_id, user_id, type, title, content, link)
                            VALUES (:tid, :uid, 'warning', :title, :content, '/products')
                        """), {
                            "tid": current_user.tenant_id,
                            "uid": uid,
                            "title": title,
                            "content": content,
                        })

                    db.commit()
            except Exception as notify_err:
                logger.warning(f"发送盘存通知失败（不影响库存更新）: {notify_err}")
                db.rollback()

        logger.info(f"盘存确认完成，操作人: {current_user.username}, 差异项: {len(diff_items)}")

        return {
            "success": True,
            "message": f"盘存确认成功，更新了 {len(diff_items)} 个产品的库存",
            "data": {
                "updated_count": len(diff_items),
                "total_count": len(items),
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"确认盘存失败: {e}")
        raise HTTPException(status_code=500, detail=f"确认盘存失败: {str(e)}")


@router.get("/unallocated")
async def list_unallocated_items(
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("dead_stock:view"))
):
    """待分配呆滞库存列表（盘存时无法匹配产品编码的配件）"""
    try:
        rows = db.execute(text("""
            SELECT id, product_name, quantity, warehouse, notes, created_at, updated_at
            FROM inventory_unallocated_items
            WHERE tenant_id = :tid AND status = 'pending' AND deleted_at IS NULL
            ORDER BY updated_at DESC, id DESC
        """), {"tid": current_user.tenant_id}).fetchall()

        data = []
        for row in rows:
            data.append({
                "id": row[0],
                "product_name": row[1],
                "quantity": int(row[2] or 0),
                "warehouse": row[3] or "",
                "notes": row[4] or "",
                "created_at": row[5].strftime("%Y-%m-%d %H:%M:%S") if row[5] else "",
                "updated_at": row[6].strftime("%Y-%m-%d %H:%M:%S") if row[6] else "",
            })
        return {"success": True, "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取待分配呆滞库存失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取待分配呆滞库存失败: {str(e)}")


@router.get("/accessories")
@router.get("/related-products")
async def list_related_products(
    name: str = Query(..., min_length=1, description="产品名称关键词"),
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("dead_stock:allocate"))
):
    """查询与产品名称相同/相似的所有成品和配件产品（分配弹窗候选），含绑定关系"""
    try:
        keyword = name.strip()
        if not keyword:
            raise HTTPException(status_code=400, detail="产品名称不能为空")

        rows = db.execute(text("""
            SELECT id, product_code, name, local_quantity, local_warehouse, product_type
            FROM products
            WHERE tenant_id = :tid AND deleted_at IS NULL
              AND (name LIKE :kw OR :exact LIKE CONCAT('%', name, '%'))
            ORDER BY CASE WHEN name = :exact THEN 0 ELSE 1 END,
                     CASE WHEN product_type LIKE '%accessory%' THEN 0 ELSE 1 END,
                     product_code ASC
            LIMIT 100
        """), {
            "tid": current_user.tenant_id,
            "kw": f"%{keyword}%",
            "exact": keyword,
        }).fetchall()

        product_ids = [row[0] for row in rows]
        type_of = lambda t: "accessory" if "accessory" in (t or "") else "finished"
        product_type_map: dict = {}
        bindings_map: dict = {}
        if product_ids:
            type_rows = db.execute(text("""
                SELECT id, product_type FROM products
                WHERE tenant_id = :tid AND deleted_at IS NULL
            """), {"tid": current_user.tenant_id}).fetchall()
            product_type_map = {r[0]: type_of(r[1]) for r in type_rows}

            id_params = {f"pid{i}": pid for i, pid in enumerate(product_ids)}
            placeholders = ", ".join(f":{k}" for k in id_params)
            binding_rows = db.execute(text(f"""
                SELECT pb.finished_product_id, pb.accessory_product_id,
                       fp.id AS finished_id, fp.name AS finished_name, fp.product_code AS finished_code,
                       fp.local_quantity AS finished_qty,
                       ap.id AS accessory_id, ap.name AS accessory_name, ap.product_code AS accessory_code,
                       ap.local_quantity AS accessory_qty
                FROM product_bindings pb
                LEFT JOIN products fp ON fp.id = pb.finished_product_id AND fp.deleted_at IS NULL
                LEFT JOIN products ap ON ap.id = pb.accessory_product_id AND ap.deleted_at IS NULL
                WHERE pb.deleted_at IS NULL
                  AND (pb.finished_product_id IN ({placeholders}) OR pb.accessory_product_id IN ({placeholders}))
            """), {**id_params, **{f"a{k}": v for k, v in id_params.items()}}).fetchall()
            id_set = set(product_ids)
            for br in binding_rows:
                finished_id, accessory_id = br[0], br[1]
                if finished_id in id_set and br[6] is not None:
                    bindings_map.setdefault(finished_id, []).append({
                        "id": br[6],
                        "product_code": br[8] or "",
                        "name": br[7] or "",
                        "product_type": "accessory",
                        "local_quantity": int(br[9] or 0),
                    })
                if accessory_id in id_set and br[2] is not None:
                    bindings_map.setdefault(accessory_id, []).append({
                        "id": br[2],
                        "product_code": br[4] or "",
                        "name": br[3] or "",
                        "product_type": "finished",
                        "local_quantity": int(br[5] or 0),
                    })

        data = [{
            "id": row[0],
            "product_code": row[1] or "",
            "name": row[2] or "",
            "local_quantity": int(row[3] or 0),
            "local_warehouse": row[4] or "",
            "product_type": type_of(row[5]),
            "bound_products": bindings_map.get(row[0], []),
        } for row in rows]
        return {"success": True, "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"查询可分配产品失败: {e}")
        raise HTTPException(status_code=500, detail=f"查询可分配产品失败: {str(e)}")


@router.post("/unallocated/{item_id}/allocate")
async def allocate_unallocated_item(
    item_id: int,
    data: AllocateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("dead_stock:allocate"))
):
    """把待分配呆滞库存按数量分配给指定的配件产品（同步增加在仓库存）"""
    try:
        item = db.execute(text("""
            SELECT id, product_name, quantity, warehouse
            FROM inventory_unallocated_items
            WHERE id = :id AND tenant_id = :tid AND status = 'pending' AND deleted_at IS NULL
            FOR UPDATE
        """), {"id": item_id, "tid": current_user.tenant_id}).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="待分配记录不存在或已完成分配")

        merged: dict = {}
        for entry in data.allocations:
            if entry.quantity <= 0:
                continue
            merged[entry.product_id] = merged.get(entry.product_id, 0) + entry.quantity
        if not merged:
            raise HTTPException(status_code=400, detail="请选择配件并填写大于 0 的分配数量")

        total_qty = sum(merged.values())
        available_qty = int(item[2] or 0)
        if total_qty > available_qty:
            raise HTTPException(status_code=400, detail=f"分配数量 {total_qty} 超过可分配数量 {available_qty}")

        now = datetime.now()
        batch_prefix = f"FP{now.strftime('%Y%m%d')}"
        existing_count = db.execute(text("""
            SELECT COUNT(*) FROM inventory_batches
            WHERE tenant_id = :tid AND batch_number LIKE :prefix
        """), {"tid": current_user.tenant_id, "prefix": f"{batch_prefix}%"}).scalar() or 0

        allocated = []
        for seq, (product_id, qty) in enumerate(merged.items(), start=1):
            product = db.execute(text("""
                SELECT product_code, product_type, purchase_price, local_warehouse
                FROM products
                WHERE id = :pid AND tenant_id = :tid AND deleted_at IS NULL
            """), {"pid": product_id, "tid": current_user.tenant_id}).fetchone()
            if not product:
                raise HTTPException(status_code=400, detail=f"产品 #{product_id} 不存在")

            warehouse = item[3] or product[3] or ""
            batch_number = f"{batch_prefix}-{(existing_count + seq):04d}"

            db.execute(text("""
                INSERT INTO inventory_batches
                (tenant_id, product_id, batch_number, initial_quantity, current_quantity,
                 locked_quantity, unit_price, warehouse, inbound_date, status, notes)
                VALUES
                (:tid, :pid, :bn, :qty, :qty, 0, :up, :wh, :now, 'active', :notes)
            """), {
                "tid": current_user.tenant_id,
                "pid": product_id,
                "bn": batch_number,
                "qty": qty,
                "up": product[2] or 0,
                "wh": warehouse,
                "now": now,
                "notes": "呆滞库存分配（盘存待分配）",
            })

            db.execute(text("""
                UPDATE products
                SET local_quantity = COALESCE(local_quantity, 0) + :qty,
                    local_warehouse = CASE WHEN :wh <> '' THEN :wh ELSE local_warehouse END,
                    updated_at = :now
                WHERE id = :pid AND tenant_id = :tid
            """), {
                "qty": qty,
                "wh": warehouse,
                "now": now,
                "pid": product_id,
                "tid": current_user.tenant_id,
            })

            allocated.append({
                "product_id": product_id,
                "product_code": product[0],
                "quantity": qty,
            })

        remaining = available_qty - total_qty
        db.execute(text("""
            UPDATE inventory_unallocated_items
            SET quantity = :qty, status = :status, updated_at = :now
            WHERE id = :id
        """), {
            "qty": remaining,
            "status": "allocated" if remaining == 0 else "pending",
            "now": now,
            "id": item_id,
        })
        db.commit()

        logger.info(
            f"呆滞库存分配完成，操作人: {current_user.username}, 记录: {item_id}, "
            f"产品: {item[1]}, 数量: {total_qty}"
        )

        return {
            "success": True,
            "message": f"分配成功，共分配 {total_qty} 件",
            "data": {
                "item_id": item_id,
                "allocated": allocated,
                "remaining": remaining,
            }
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"分配呆滞库存失败: {e}")
        raise HTTPException(status_code=500, detail=f"分配呆滞库存失败: {str(e)}")


@router.delete("/unallocated/{item_id}")
async def delete_unallocated_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(PermissionChecker("dead_stock:delete"))
):
    """删除待分配呆滞库存记录（软删除，不影响任何产品库存）"""
    try:
        item = db.execute(text("""
            SELECT id, product_name FROM inventory_unallocated_items
            WHERE id = :id AND tenant_id = :tid AND status = 'pending' AND deleted_at IS NULL
        """), {"id": item_id, "tid": current_user.tenant_id}).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="待分配记录不存在或已处理")

        db.execute(text("""
            UPDATE inventory_unallocated_items
            SET deleted_at = :now, updated_at = :now
            WHERE id = :id
        """), {"now": datetime.now(), "id": item_id})
        db.commit()

        logger.info(f"删除呆滞库存待分配记录 {item_id}（{item[1]}），操作人: {current_user.username}")
        return {"success": True, "message": "删除成功"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"删除呆滞库存记录失败: {e}")
        raise HTTPException(status_code=500, detail=f"删除失败: {str(e)}")
