# -*- coding: utf-8 -*-
"""飞书多维表 - 合并做变体RPA调度服务

产品管理勾选多个产品「合并做变体」后，校验父体编码一致，每个产品选择一个 Amazon 平台商品，
点击确定后写入本表记录，外部 RPA 监听新增记录后执行合并变体。

多维表 app_token / table_id 从 .env 读取：
- FEISHU_VARIANT_RPA_BASE_TOKEN / FEISHU_VARIANT_RPA_TABLE_ID
- 未配置时「合并做变体」返回未配置错误，不写入（不影响其它功能）。

表字段约定（创建多维表时按此命名）：
- 任务ID：文本（一次合并操作的唯一 ID）
- 父体编码：文本
- 父标题：文本
- 子体数量：数字
- 子体明细：文本（每行一个子体：产品编码 | 产品名称 | 店铺 | ASIN | SKU | 平台商品ID）
- 提交人：文本
- 触发时间：文本（YYYY-MM-DD HH:MM:SS）
- 状态：单选（待处理）
"""

import logging
from datetime import datetime
from typing import Dict

import httpx

from config import get_settings
from services.feishu_service import FEISHU_API_BASE, get_access_token

logger = logging.getLogger(__name__)


def feishu_variant_rpa_configured() -> bool:
    """合并变体RPA表是否已配置"""
    s = get_settings()
    return bool(s.FEISHU_VARIANT_RPA_BASE_TOKEN and s.FEISHU_VARIANT_RPA_TABLE_ID)


async def create_variant_merge_record(payload: Dict) -> Dict:
    """写入一条合并做变体 RPA 任务记录。

    :param payload: task_id / parent_code / parent_title / child_details(list[dict]) / operator_name
        其中 child_details 每项：product_code / product_name / store_names / asin / sku / platform_product_id
    :return: {"triggered": bool, "record_id": str, "message": str}
    """
    s = get_settings()
    if not feishu_variant_rpa_configured():
        return {
            "triggered": False,
            "message": "未配置合并变体RPA多维表（请在 backend/.env 配置 "
                       "FEISHU_VARIANT_RPA_BASE_TOKEN / FEISHU_VARIANT_RPA_TABLE_ID）",
        }

    children = payload.get("child_details") or []
    lines = []
    for item in children:
        stores = "、".join(item.get("store_names") or []) or "-"
        lines.append(
            " | ".join([
                (item.get("product_code") or "").strip() or "-",
                (item.get("product_name") or "").strip() or "-",
                stores,
                f"ASIN:{(item.get('asin') or '').strip() or '-'}",
                f"SKU:{(item.get('sku') or '').strip() or '-'}",
                f"平台商品ID:{(item.get('platform_product_id') or '').strip() or '-'}",
            ])
        )

    fields = {
        "任务ID": str(payload.get("task_id") or "").strip(),
        "父体编码": str(payload.get("parent_code") or "").strip(),
        "父标题": str(payload.get("parent_title") or "").strip(),
        "子体数量": len(children),
        "子体明细": "\n".join(lines)[:5000] or "-",
        "提交人": str(payload.get("operator_name") or "").strip(),
        "触发时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "状态": "待处理",
    }
    fields = {k: v for k, v in fields.items() if v not in ("", None)}

    try:
        token = await get_access_token()
        url = (
            f"{FEISHU_API_BASE}/bitable/v1/apps/{s.FEISHU_VARIANT_RPA_BASE_TOKEN}"
            f"/tables/{s.FEISHU_VARIANT_RPA_TABLE_ID}/records"
        )
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
                json={"fields": fields},
            )
        if resp.status_code != 200:
            return {"triggered": False, "message": f"写入飞书多维表失败: HTTP {resp.status_code}: {resp.text[:200]}"}
        data = resp.json()
        if data.get("code") != 0:
            return {"triggered": False, "message": f"写入飞书多维表失败: {data.get('msg') or data}"}
        record = ((data.get("data") or {}).get("record") or {})
        return {
            "triggered": True,
            "record_id": record.get("record_id") or "",
            "message": "合并变体RPA任务已写入飞书",
        }
    except Exception as e:  # noqa: BLE001
        logger.error("合并做变体RPA任务写入飞书失败: %s", e)
        return {"triggered": False, "message": f"写入飞书多维表失败: {str(e)[:200]}"}
