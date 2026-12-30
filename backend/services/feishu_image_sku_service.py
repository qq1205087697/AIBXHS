"""飞书多维表 - Amazon 图片上传服务

媒体任务中心的图片素材（主图/附图/A+）按紫鸟账号写入图片上传多维表（外部 RPA 消费）：
字段 ASIN / 紫鸟账号 / 店铺 / 站点（多选，同一账号多站点合并为一条记录）/ 图片（附件）/ 类型。

app_token / table_id 从 .env 读取（FEISHU_IMAGE_BASE_TOKEN / FEISHU_IMAGE_TABLE_ID），
未配置时调用侧提示去 .env 填写。附件上传复用视频表服务的飞书工具函数。
"""

from datetime import datetime
from typing import Dict, List, Optional

import httpx

from config import get_settings
from services.feishu_video_sku_service import FEISHU_API_BASE, _upload_bitable_attachment, get_access_token


def feishu_image_configured() -> bool:
    """图片上传表是否已在 .env 配置（BASE_TOKEN + TABLE_ID）。"""
    s = get_settings()
    return bool(s.FEISHU_IMAGE_BASE_TOKEN and s.FEISHU_IMAGE_TABLE_ID)


def feishu_aplus_image_configured() -> bool:
    """普通 A+ 图片上传表是否已配置（与 Listing 图片表共用 BASE_TOKEN，独立 TABLE_ID）。"""
    s = get_settings()
    return bool(s.FEISHU_IMAGE_BASE_TOKEN and s.FEISHU_APLUS_IMAGE_TABLE_ID)


def _guess_image_name(url: str, product_code: str) -> str:
    stem = (product_code or "image").strip() or "image"
    path = url.split("?")[0]
    ext = "jpg"
    last = path.rsplit("/", 1)[-1]
    if "." in last:
        ext = last.rsplit(".", 1)[-1].lower()[:5] or "jpg"
    return f"{stem}_{int(datetime.now().timestamp())}.{ext}"


def _group_entries_by_account(entries: List[Dict]) -> List[Dict]:
    """按紫鸟账号合并条目：同一紫鸟账号多个站点合并为一条记录，「站点」多选字段存全部站点。

    ASIN / 店铺取该账号下第一条非空值；站点去重保序。
    """
    grouped: Dict[str, Dict] = {}
    order: List[str] = []
    for e in entries:
        account = (e.get("ziniao_account") or "").strip()
        if not account:
            # 无紫鸟账号的条目无法归组，单独成条（保持原行为）
            key = f"__no_account__{len(order)}"
            grouped[key] = {
                "asin": e.get("asin") or "",
                "ziniao_account": "",
                "store_name": e.get("store_name") or "",
                "sites": [e.get("site") or ""] if e.get("site") else [],
                "sku": e.get("sku") or "",
            }
            order.append(key)
            continue
        if account not in grouped:
            grouped[account] = {
                "asin": e.get("asin") or "",
                "ziniao_account": account,
                "store_name": e.get("store_name") or "",
                "sites": [],
                "sku": e.get("sku") or "",
            }
            order.append(account)
        g = grouped[account]
        if not g["asin"] and e.get("asin"):
            g["asin"] = e.get("asin")
        if not g["store_name"] and e.get("store_name"):
            g["store_name"] = e.get("store_name")
        site = (e.get("site") or "").strip()
        if site and site not in g["sites"]:
            g["sites"].append(site)
    return [grouped[k] for k in order]


async def create_sku_image_records(
    image_url: str,
    product_code: str,
    entries: List[Dict],
    image_type: str = "附图",
    request_id: Optional[int] = None,
) -> Dict:
    """把一张图片按紫鸟账号写入图片上传多维表记录并上传图片附件。

    同一紫鸟账号多个站点合并为一条记录，「站点」为多选字段（站点列表）。

    request_id：媒体任务单据 ID，写入「单据ID」（文本）字段，供影刀 RPA 精确回写数据库状态。
    entries 由 _load_platform_sku_entries 提供，字段：asin / ziniao_account / store_name / site。
    返回 {"success": 成功条数, "failed": 失败条数, "errors": [明细]}。
    """
    token = await get_access_token()
    auth = {"Authorization": f"Bearer {token}"}
    s = get_settings()
    base = (
        f"{FEISHU_API_BASE}/bitable/v1/apps/{s.FEISHU_IMAGE_BASE_TOKEN}"
        f"/tables/{s.FEISHU_IMAGE_TABLE_ID}"
    )

    ok, failed, errors = 0, 0, []
    async with httpx.AsyncClient(timeout=120) as client:
        # 下载图片并上传为飞书附件（所有 SKU 记录复用同一 file_token）
        try:
            iresp = await client.get(image_url)
            iresp.raise_for_status()
            name = _guess_image_name(image_url, product_code)
            file_token = await _upload_bitable_attachment(
                client, auth, name, iresp.content, parent_node=s.FEISHU_IMAGE_BASE_TOKEN
            )
        except Exception as e:
            raise RuntimeError(f"图片下载或上传飞书附件失败：{str(e)[:160]}") from e

        for idx, g in enumerate(_group_entries_by_account(entries), 1):
            site_label = "、".join(s for s in g["sites"] if s) or "-"
            label = f"{name} → {g.get('sku') or f'第{idx}条'}（{site_label}）"
            fields = {
                # 多维表字段为「SKU」（原 ASIN 字段已改名）
                "SKU": g.get("sku") or g.get("asin") or "",
                "紫鸟账号": g.get("ziniao_account") or "",
                "店铺": g.get("store_name") or "",
                "类型": image_type or "附图",
            }
            # 「站点」为多维表多选字段：单站点存字符串，多站点存数组
            sites = [s for s in (g.get("sites") or []) if s]
            if len(sites) == 1:
                fields["站点"] = sites[0]
            elif sites:
                fields["站点"] = sites
            if request_id is not None:
                fields["单据ID"] = str(request_id)
            fields = {k: v for k, v in fields.items() if v not in ("", None)}
            try:
                cres = await client.post(
                    f"{base}/records",
                    headers={**auth, "Content-Type": "application/json"},
                    json={"fields": fields},
                )
                if cres.status_code != 200:
                    failed += 1
                    errors.append(f"{label}: 建记录 HTTP {cres.status_code}: {cres.text[:120]}")
                    continue
                cdata = cres.json()
                if cdata.get("code") != 0:
                    failed += 1
                    errors.append(f"{label}: 建记录失败 {cdata.get('msg')}")
                    continue
                record_id = (cdata.get("data") or {}).get("record", {}).get("record_id")

                # 绑定图片附件到「图片」字段
                ures = await client.put(
                    f"{base}/records/{record_id}",
                    headers={**auth, "Content-Type": "application/json"},
                    json={"fields": {"图片": [{"file_token": file_token}]}},
                )
                udata = ures.json() if ures.status_code == 200 else {"code": -1, "msg": f"HTTP {ures.status_code}"}
                if udata.get("code") != 0:
                    failed += 1
                    errors.append(f"{label}: 图片附件绑定失败 {udata.get('msg')}")
                    continue
                ok += 1
            except Exception as e:
                failed += 1
                errors.append(f"{label}: {str(e)[:160]}")

    return {"success": ok, "failed": failed, "errors": errors}


async def _prepare_image_attachments(
    client: httpx.AsyncClient, auth: dict, images: List[Dict[str, str]], parent_node: str,
) -> List[Dict[str, str]]:
    """逐张下载图片并上传为飞书附件（附件名即槽位命名），返回 [{"file_token": ...}]。"""
    attachments: List[Dict[str, str]] = []
    for img in images:
        name = img.get("name") or "image.jpg"
        url = img.get("url") or ""
        try:
            iresp = await client.get(url)
            iresp.raise_for_status()
            file_token = await _upload_bitable_attachment(
                client, auth, name, iresp.content, parent_node=parent_node
            )
            attachments.append({"file_token": file_token})
        except Exception as e:
            raise RuntimeError(f"图片 {name} 下载或上传飞书附件失败：{str(e)[:160]}") from e
    return attachments


async def create_final_images_sku_records(
    images: List[Dict[str, str]],
    entries: List[Dict],
    request_id: Optional[int] = None,
) -> Dict:
    """新版图片业务线：最终选定图片按命名（MAIN.jpg / PT01.jpg / PT02.jpg…）写入图片上传表。

    每条 SKU（店铺）记录挂全部图片附件：「图片」字段为附件数组，附件名即上传槽位命名；
    字段与表结构对齐：SKU / 紫鸟账号 / 店铺 / 站点 / 状态 / 单据ID / 图片。
    images: [{"name": "MAIN.jpg", "url": "https://..."}]，entries 来自 _load_platform_sku_entries。
    返回 {"success": 成功条数, "failed": 失败条数, "errors": [明细]}。
    """
    token = await get_access_token()
    auth = {"Authorization": f"Bearer {token}"}
    s = get_settings()
    base = (
        f"{FEISHU_API_BASE}/bitable/v1/apps/{s.FEISHU_IMAGE_BASE_TOKEN}"
        f"/tables/{s.FEISHU_IMAGE_TABLE_ID}"
    )

    ok, failed, errors = 0, 0, []
    async with httpx.AsyncClient(timeout=120) as client:
        # 「站点」字段类型以表结构为准：不同客户可能是多选或单选（泽通 Listing 表为单选），
        # 单选传数组会报 SingleSelectFieldConvFail，多选传字符串会报 MultiSelectFieldConvFail
        site_is_multi = False
        try:
            fresp = await client.get(
                f"{base}/fields", params={"page_size": 100}, headers=auth,
            )
            if fresp.status_code == 200:
                for fitem in ((fresp.json().get("data") or {}).get("items") or []):
                    if fitem.get("field_name") == "站点":
                        ui = str(fitem.get("ui_type") or "").lower()
                        site_is_multi = ("multi" in ui) or (fitem.get("type") == 4)
                        break
        except Exception:
            site_is_multi = False
        # 逐张下载并上传为飞书附件（附件名 = MAIN.jpg / PT01.jpg…，所有 SKU 记录复用同一批 file_token）
        attachments = await _prepare_image_attachments(client, auth, images, s.FEISHU_IMAGE_BASE_TOKEN)

        for idx, e in enumerate(entries, 1):
            label = f"单据 {request_id or '-'} → {e.get('asin') or e.get('sku') or f'第{idx}条'}（{e.get('site') or '-'}）"
            site = (e.get("site") or "").strip()
            fields = {
                # 「SKU」字段优先写平台 SKU；未绑定产品（无 SKU）时回退写 ASIN
                "SKU": e.get("sku") or e.get("asin") or "",
                "紫鸟账号": e.get("ziniao_account") or "",
                # 与视频上传逻辑一致：「店铺」写紫鸟启动名（公司主体名），而非平台店铺编码
                "店铺": e.get("ziniao_start_name") or e.get("store_name") or "",
                "状态": "待上传",
                "单据ID": str(request_id) if request_id is not None else "",
                "图片": attachments,
            }
            if site:
                fields["站点"] = [site] if site_is_multi else site
            fields = {k: v for k, v in fields.items() if v not in ("", None)}
            try:
                cres = await client.post(
                    f"{base}/records",
                    headers={**auth, "Content-Type": "application/json"},
                    json={"fields": fields},
                )
                if cres.status_code != 200:
                    failed += 1
                    errors.append(f"{label}: 建记录 HTTP {cres.status_code}: {cres.text[:120]}")
                    continue
                cdata = cres.json()
                if cdata.get("code") != 0:
                    failed += 1
                    errors.append(f"{label}: 建记录失败 {cdata.get('msg')}")
                    continue
                ok += 1
            except Exception as e:
                failed += 1
                errors.append(f"{label}: {str(e)[:160]}")

    return {"success": ok, "failed": failed, "errors": errors}


async def create_aplus_final_images_sku_records(
    images: List[Dict[str, str]],
    entries: List[Dict],
    request_id: Optional[int] = None,
) -> Dict:
    """普通 A+ 图片业务线：最终选定图片写入独立的 A+ 图片上传表。

    与 Listing 图片表同一飞书应用（FEISHU_IMAGE_BASE_TOKEN），独立数据表
    FEISHU_APLUS_IMAGE_TABLE_ID；字段对应：ASIN / 紫鸟账号 / 店铺 / 站点 / A+图片 / 状态 / 单据ID。
    - 附件字段名为「A+图片」，附件名：品牌横幅.jpg、A+L02.jpg、A+L03.jpg…
    - 「站点」在该表为单选字段，必须传字符串（不是数组）
    - 「店铺」与 Listing/视频一致写紫鸟启动名（公司主体名），未映射时回退店铺名
    images: [{"name": "品牌横幅.jpg", "url": "https://..."}]，entries 来自 _load_platform_sku_entries。
    返回 {"success": 成功条数, "failed": 失败条数, "errors": [明细]}。
    """
    token = await get_access_token()
    auth = {"Authorization": f"Bearer {token}"}
    s = get_settings()
    base = (
        f"{FEISHU_API_BASE}/bitable/v1/apps/{s.FEISHU_IMAGE_BASE_TOKEN}"
        f"/tables/{s.FEISHU_APLUS_IMAGE_TABLE_ID}"
    )

    ok, failed, errors = 0, 0, []
    async with httpx.AsyncClient(timeout=120) as client:
        attachments = await _prepare_image_attachments(client, auth, images, s.FEISHU_IMAGE_BASE_TOKEN)

        for idx, e in enumerate(entries, 1):
            label = f"单据 {request_id or '-'} → {e.get('asin') or e.get('sku') or f'第{idx}条'}（{e.get('site') or '-'}）"
            site = (e.get("site") or "").strip()
            fields = {
                "ASIN": e.get("asin") or "",
                "紫鸟账号": e.get("ziniao_account") or "",
                # 与 Listing/视频上传逻辑一致：「店铺」写紫鸟启动名（公司主体名），未映射回退店铺名
                "店铺": e.get("ziniao_start_name") or e.get("store_name") or "",
                "状态": "待上传",
                "单据ID": str(request_id) if request_id is not None else "",
                "A+图片": attachments,
            }
            # A+ 表「站点」是单选字段：传字符串（Listing 表是多选，传数组）
            if site:
                fields["站点"] = site
            fields = {k: v for k, v in fields.items() if v not in ("", None)}
            try:
                cres = await client.post(
                    f"{base}/records",
                    headers={**auth, "Content-Type": "application/json"},
                    json={"fields": fields},
                )
                if cres.status_code != 200:
                    failed += 1
                    errors.append(f"{label}: 建记录 HTTP {cres.status_code}: {cres.text[:120]}")
                    continue
                cdata = cres.json()
                if cdata.get("code") != 0:
                    failed += 1
                    errors.append(f"{label}: 建记录失败 {cdata.get('msg')}")
                    continue
                ok += 1
            except Exception as e:
                failed += 1
                errors.append(f"{label}: {str(e)[:160]}")

    return {"success": ok, "failed": failed, "errors": errors}
