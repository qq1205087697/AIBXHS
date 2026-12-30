import json
from datetime import datetime
from decimal import Decimal
from sqlalchemy.orm import Session
from sqlalchemy import text


def convert_for_json(obj):
    """递归转换对象为可JSON序列化的类型"""
    if isinstance(obj, dict):
        return {k: convert_for_json(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [convert_for_json(item) for item in obj]
    elif isinstance(obj, Decimal):
        return float(obj)
    elif isinstance(obj, datetime):
        return obj.isoformat()
    else:
        return obj


MODULE_LABELS = {
    "inbound": "入库",
    "outbound": "出库",
    "purchase": "采购",
    "stock_transfer": "挪货",
    "product": "产品",
    "replenishment": "补货",
    "shipment": "发货",
    "page_optimization": "页面优化",
}

ACTION_LABELS = {
    "create": "创建了",
    "update": "更新了",
    "delete": "删除了",
    "confirm": "审批了",
    "cancel": "取消了",
}


PRODUCT_FIELD_LABELS = {
    "product_code": "产品编码",
    "name": "产品名称",
    "name_en": "英文名称",
    "product_type": "产品类型",
    "product_attribute": "产品属性",
    "category": "分类",
    "product_category": "类目",
    "parent_code": "父体编码",
    "parent_title": "父标题",
    "color": "颜色",
    "brand": "品牌",
    "supplier": "供应商",
    "purchase_price": "采购价",
    "sale_price": "建议售价",
    "main_image": "主图",
    "images": "产品图片",
    "video_url": "产品视频",
    "videos": "产品视频列表",
    "aplus_images": "A+图片",
    "weight": "重量",
    "length": "长",
    "width": "宽",
    "height": "高",
    "status": "状态",
    "is_robot_monitored": "差评监控",
    "no_accessory": "是否无配件",
    "local_quantity": "本地库存",
    "local_warehouse": "本地仓库",
    "local_inbound_date": "本地入库日期",
    "local_stock_age": "本地库龄",
    # 平台商品字段（与产品日志共用标签，便于统一展示）
    "platform": "平台",
    "platform_product_id": "平台商品ID",
    "sku": "SKU",
    "asin": "ASIN",
    "spu": "SPU",
    "title": "标题",
    "title_en": "英文标题",
    "highlight": "亮点",
    "image_url": "图片地址",
    "description": "产品描述",
    "bullet_points": "五点描述",
    "keywords": "关键词",
    "store_id": "店铺",
    "store_ids": "店铺",
    "currency": "货币",
    "price": "售价",
    "cost_price": "成本价",
    "is_uploaded_to_platform": "是否已上传平台",
    "is_merged_variant": "是否已合并变体",
}


def _same_log_value(old_val, new_val) -> bool:
    """比较字段值（None 与空串视为相同；列表/字典按内容比较）"""
    if old_val is None or old_val == "":
        old_val = ""
    if new_val is None or new_val == "":
        new_val = ""
    if isinstance(old_val, (list, tuple, dict)) or isinstance(new_val, (list, tuple, dict)):
        try:
            return json.dumps(convert_for_json(old_val), ensure_ascii=False, sort_keys=True) == \
                json.dumps(convert_for_json(new_val), ensure_ascii=False, sort_keys=True)
        except Exception:
            return old_val == new_val
    return old_val == new_val


def format_field_change(field: str, old_val, new_val, kind: str = "product") -> str:
    """格式化单个字段变更为中文摘要"""
    label = PRODUCT_FIELD_LABELS.get(field, field)

    def fmt(val):
        if val is None or val == "" or val == []:
            return "空"
        if field in ("images", "aplus_images"):
            if isinstance(val, (list, tuple)):
                return f"{len(val)}张"
            return str(val)
        if field == "videos":
            if isinstance(val, (list, tuple)):
                return f"{len(val)}个"
            return str(val)
        if field in ("main_image", "video_url"):
            if isinstance(val, str) and val.strip():
                return "有"
            return str(val)
        if field == "extra_data":
            return "有" if val not in (None, "", {}, []) else "空"
        if field in ("is_robot_monitored", "no_accessory", "is_uploaded_to_platform", "is_merged_variant"):
            if val in (0, 1, True, False, "0", "1", "是", "否"):
                if isinstance(val, str):
                    return "是" if val in ("1", "是") else "否"
                return "是" if val else "否"
        if isinstance(val, bool):
            return "是" if val else "否"
        if field == "product_type":
            mapping = {"finished": "成品", "accessory": "配件", "consumable": "耗材"}
            parts = [mapping.get(p.strip(), p.strip()) for p in str(val).split(",") if p.strip()]
            return "、".join(parts) or str(val)
        if field == "product_attribute":
            return {"general": "通货", "custom": "定制品"}.get(str(val), str(val))
        if field == "status":
            if kind == "platform_product":
                return {"on_sale": "在售", "off_sale": "停售", "deleted": "已删除",
                        "active": "在售", "inactive": "停售", "archived": "停售"}.get(str(val), str(val))
            return {"active": "启用", "inactive": "停用", "archived": "归档"}.get(str(val), str(val))
        if isinstance(val, float):
            return f"{val:.2f}"
        if isinstance(val, (list, tuple)):
            return "、".join(str(x) for x in val) if val else "空"
        if isinstance(val, dict):
            s = json.dumps(val, ensure_ascii=False)
            return s if len(s) <= 80 else s[:80] + "…"
        s = str(val)
        return s if len(s) <= 80 else s[:80] + "…"

    old_str = fmt(old_val)
    new_str = fmt(new_val)
    return f"{label}：{old_str} -> {new_str}"


def build_field_changes(before_data: dict, after_data: dict, kind: str = "product") -> list:
    """返回按字段顺序排列的变更说明列表"""
    before_data = before_data or {}
    after_data = after_data or {}
    all_keys = set(before_data.keys()) | set(after_data.keys())
    ordered_keys = [k for k in PRODUCT_FIELD_LABELS.keys() if k in all_keys]
    ordered_keys += sorted(k for k in all_keys if k not in PRODUCT_FIELD_LABELS)
    changed = []
    for key in ordered_keys:
        old_val = before_data.get(key)
        new_val = after_data.get(key)
        if not _same_log_value(old_val, new_val):
            changed.append(format_field_change(key, old_val, new_val, kind))
    return changed


def build_update_summary(username: str, product_code: str, product_name: str,
                         before_data: dict, after_data: dict) -> str:
    """根据 before/after 数据生成包含字段级变更的摘要"""
    changed = build_field_changes(before_data, after_data, "product")
    base = f"{username}更新了产品，编码：{product_code}，名称：{product_name}"
    if changed:
        return base + "，变更字段：" + "；".join(changed)
    return base


def write_log(
    db: Session,
    tenant_id: int,
    user_id: int | None,
    username: str | None,
    module: str,
    action: str,
    target_type: str | None = None,
    target_id: int | None = None,
    target_name: str | None = None,
    before_data: dict | None = None,
    after_data: dict | None = None,
    summary: str | None = None,
    ip_address: str | None = None,
    commit: bool = False,
):
    # 转换数据为可JSON序列化的类型
    converted_before = convert_for_json(before_data) if before_data else None
    converted_after = convert_for_json(after_data) if after_data else None
    
    db.execute(text("""
        INSERT INTO operation_logs (tenant_id, user_id, username, module, action, target_type, target_id, target_name, before_data, after_data, summary, ip_address, created_at)
        VALUES (:tenant_id, :user_id, :username, :module, :action, :target_type, :target_id, :target_name, :before_data, :after_data, :summary, :ip_address, :created_at)
    """), {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "username": username,
        "module": module,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "target_name": target_name,
        "before_data": json.dumps(converted_before, ensure_ascii=False) if converted_before else None,
        "after_data": json.dumps(converted_after, ensure_ascii=False) if converted_after else None,
        "summary": summary,
        "ip_address": ip_address,
        "created_at": datetime.now(),
    })
    if commit:
        db.commit()


def log_order_create(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                      module: str, order_id: int, order_number: str, after_data: dict):
    module_label = MODULE_LABELS.get(module, module)
    action_label = ACTION_LABELS.get("create", "创建了")
    write_log(db, tenant_id, user_id, username, module, "create", "order", order_id,
              order_number, after_data=after_data,
              summary=f"{username}{action_label}{module_label}单，单号：{order_number}")


def log_order_update(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                      module: str, order_id: int, order_number: str, before_data: dict, after_data: dict):
    module_label = MODULE_LABELS.get(module, module)
    action_label = ACTION_LABELS.get("update", "更新了")
    write_log(db, tenant_id, user_id, username, module, "update", "order", order_id,
              order_number, before_data=before_data, after_data=after_data,
              summary=f"{username}{action_label}{module_label}单，单号：{order_number}")


def log_order_confirm(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                     module: str, order_id: int, order_number: str, before_data: dict, after_data: dict):
    module_label = MODULE_LABELS.get(module, module)
    action_label = ACTION_LABELS.get("confirm", "审批了")
    write_log(db, tenant_id, user_id, username, module, "confirm", "order", order_id,
              order_number, before_data=before_data, after_data=after_data,
              summary=f"{username}{action_label}{module_label}单，单号：{order_number}")


def log_order_delete(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                      module: str, order_id: int, order_number: str, before_data: dict):
    module_label = MODULE_LABELS.get(module, module)
    action_label = ACTION_LABELS.get("delete", "删除了")
    write_log(db, tenant_id, user_id, username, module, "delete", "order", order_id,
              order_number, before_data=before_data,
              summary=f"{username}{action_label}{module_label}单，单号：{order_number}")


def log_order_cancel(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                     module: str, order_id: int, order_number: str, before_data: dict):
    module_label = MODULE_LABELS.get(module, module)
    action_label = ACTION_LABELS.get("cancel", "取消了")
    write_log(db, tenant_id, user_id, username, module, "cancel", "order", order_id,
              order_number, before_data=before_data,
              summary=f"{username}{action_label}{module_label}单，单号：{order_number}")


def log_product_create(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                      product_id: int, product_code: str, product_name: str, after_data: dict):
    action_label = ACTION_LABELS.get("create", "创建了")
    write_log(db, tenant_id, user_id, username, "product", "create", "product", product_id,
              product_name, after_data=after_data,
              summary=f"{username}{action_label}产品，编码：{product_code}，名称：{product_name}")


def log_product_update(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                      product_id: int, product_code: str, product_name: str,
                      before_data: dict, after_data: dict):
    summary = build_update_summary(username or "", product_code, product_name, before_data, after_data)
    write_log(db, tenant_id, user_id, username, "product", "update", "product", product_id,
              product_name, before_data=before_data, after_data=after_data,
              summary=summary)


def log_product_delete(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                      product_id: int, product_code: str, product_name: str, before_data: dict):
    action_label = ACTION_LABELS.get("delete", "删除了")
    write_log(db, tenant_id, user_id, username, "product", "delete", "product", product_id,
              product_name, before_data=before_data,
              summary=f"{username}{action_label}产品，编码：{product_code}，名称：{product_name}")


def log_platform_product_create(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                                product_id: int, product_name: str, platform: str, sku: str, after_data: dict,
                                product_code: str = ""):
    action_label = ACTION_LABELS.get("create", "创建了")
    code_part = f"（{product_code}）" if product_code else ""
    write_log(db, tenant_id, user_id, username, "product", "create", "platform_product", product_id,
              f"{product_name} - {platform}", after_data=after_data,
              summary=f"{username}{action_label}{platform}平台商品，产品：{product_name}{code_part}，SKU：{sku or '-'}")


def log_platform_product_update(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                                product_id: int, product_name: str, platform: str, sku: str,
                                before_data: dict, after_data: dict, product_code: str = ""):
    action_label = ACTION_LABELS.get("update", "更新了")
    changes = build_field_changes(before_data, after_data, "platform_product")
    code_part = f"（{product_code}）" if product_code else ""
    base = f"{username}{action_label}{platform}平台商品，产品：{product_name}{code_part}，SKU：{sku or '-'}"
    summary = base + ("，变更字段：" + "；".join(changes) if changes else "")
    write_log(db, tenant_id, user_id, username, "product", "update", "platform_product", product_id,
              f"{product_name} - {platform}", before_data=before_data, after_data=after_data,
              summary=summary)


def log_platform_product_delete(db: Session, tenant_id: int, user_id: int | None, username: str | None,
                                product_id: int, product_name: str, platform: str, sku: str, before_data: dict,
                                product_code: str = ""):
    action_label = ACTION_LABELS.get("delete", "删除了")
    code_part = f"（{product_code}）" if product_code else ""
    write_log(db, tenant_id, user_id, username, "product", "delete", "platform_product", product_id,
              f"{product_name} - {platform}", before_data=before_data,
              summary=f"{username}{action_label}{platform}平台商品，产品：{product_name}{code_part}，SKU：{sku or '-'}")
