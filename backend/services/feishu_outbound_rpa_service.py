# -*- coding: utf-8 -*-
"""飞书多维表 - 出库RPA调度服务（2026-12-09）

出库单审批（点出库）通过后，把「开发票」「下载箱唛」两条任务写入出库RPA多维表，
外部 RPA 监听新增记录后：
- 任务类型=发票：根据该票信息自动做发票，并回调上传到本系统；
- 任务类型=箱唛：登录亚马逊后台下载该票箱唛，并回调上传到本系统。

回调接口：POST /api/outbound-orders/{order_id}/rpa-upload（请求头 X-Callback-Token）。

多维表 app_token / table_id 从 .env 读取：
- FEISHU_OUTBOUND_RPA_BASE_TOKEN / FEISHU_OUTBOUND_RPA_TABLE_ID
- 表未创建 / 未配置时本服务自动停用（审批不受影响，仅不触发RPA）。

表字段约定（创建多维表时按此命名）：
- 任务类型：单选（发票 / 箱唛）
- 出库单号：文本
- 单据ID：文本（本系统出库单ID，RPA 回传时使用）
- 物流公司 / 发货渠道 / 重量kg / 仓库 / 店铺分组 / 商品明细 / 备注：文本
- 触发时间：文本（YYYY-MM-DD HH:MM:SS）
"""

import logging
from datetime import datetime
from typing import Dict, List, Optional

import httpx

from config import get_settings
from services.feishu_service import FEISHU_API_BASE, get_access_token

logger = logging.getLogger(__name__)


def feishu_outbound_rpa_configured() -> bool:
    """出库RPA表是否已在 .env 配置（未配置时审批不触发RPA，状态记「未触发」）"""
    s = get_settings()
    return bool(s.FEISHU_OUTBOUND_RPA_BASE_TOKEN and s.FEISHU_OUTBOUND_RPA_TABLE_ID)


def _build_item_text(items: List[Dict]) -> str:
    """商品明细 → 「SKU 品名×数量」多行文本"""
    lines = []
    for it in items or []:
        code = (it.get("product_code") or "").strip()
        name = (it.get("product_name") or "").strip()
        qty = it.get("quantity")
        prefix = f"{code} " if code else ""
        lines.append(f"{prefix}{name}×{qty}".strip())
    return "\n".join(lines)[:3000] or "-"


async def create_outbound_rpa_records(order: Dict) -> Dict:
    """按出库单写入两条RPA任务记录（发票 + 箱唛）。

    :param order: 出库单快照，字段：
        id / order_number / outbound_type / warehouse / store_group_name /
        logistics_company / shipping_channel / weight_kg / notes /
        items: [{product_code, product_name, quantity}]
    :return: {"triggered": bool, "success": n, "failed": m, "message": str, "errors": [...]}
    """
    s = get_settings()
    if not feishu_outbound_rpa_configured():
        return {"triggered": False, "success": 0, "failed": 0,
                "message": "未配置出库RPA多维表（FEISHU_OUTBOUND_RPA_BASE_TOKEN/TABLE_ID）"}

    token = await get_access_token()
    auth = {"Authorization": f"Bearer {token}"}
    base = (
        f"{FEISHU_API_BASE}/bitable/v1/apps/{s.FEISHU_OUTBOUND_RPA_BASE_TOKEN}"
        f"/tables/{s.FEISHU_OUTBOUND_RPA_TABLE_ID}"
    )

    common = {
        "出库单号": (order.get("order_number") or "").strip(),
        "单据ID": str(order.get("id") or ""),
        "物流公司": (order.get("logistics_company") or "").strip(),
        "发货渠道": (order.get("shipping_channel") or "").strip(),
        "重量kg": str(order.get("weight_kg") or "").strip(),
        "仓库": (order.get("warehouse") or "").strip(),
        "店铺分组": (order.get("store_group_name") or "").strip(),
        "商品明细": _build_item_text(order.get("items") or []),
        "备注": (order.get("notes") or "").strip(),
        "触发时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    common = {k: v for k, v in common.items() if v not in ("", None)}

    ok, failed, errors = 0, 0, []
    async with httpx.AsyncClient(timeout=30) as client:
        for task_type in ("发票", "箱唛"):
            label = f"{order.get('order_number') or order.get('id')} → {task_type}"
            try:
                cres = await client.post(
                    f"{base}/records",
                    headers={**auth, "Content-Type": "application/json"},
                    json={"fields": {**common, "任务类型": task_type}},
                )
                if cres.status_code != 200:
                    failed += 1
                    errors.append(f"{label}: HTTP {cres.status_code}: {cres.text[:150]}")
                    continue
                cdata = cres.json()
                if cdata.get("code") != 0:
                    failed += 1
                    errors.append(f"{label}: {cdata.get('msg')}")
                    continue
                ok += 1
            except Exception as e:  # noqa: BLE001
                failed += 1
                errors.append(f"{label}: {str(e)[:150]}")

    triggered = ok > 0
    if failed:
        logger.warning("出库RPA任务写入飞书：成功 %s 条，失败 %s 条：%s", ok, failed, errors)
    return {"triggered": triggered, "success": ok, "failed": failed,
            "message": "RPA任务已写入飞书" if triggered else "RPA任务写入失败",
            "errors": errors}
