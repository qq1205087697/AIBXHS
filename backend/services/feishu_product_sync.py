"""开发机器人 × 飞书多维表双向同步服务。

设计要点：
1. 显式字段映射（本地列 <-> 飞书字段名/类型/方向/转换器），不再依赖列注释猜字段；
2. 用飞书真实 record_id 作为关联键，本地新增 feishu_record_id 列保存映射，不改业务 record_id；
3. 拉取：飞书非空字段覆盖本地（公式字段只读）；匹配不到的新建本地记录；
   同时逐条计算差异，把“飞书为空 / 飞书少于本地”的记录加入待回传列表；
4. 回传：已有 feishu_record_id 走更新（批量 batch_update，失败降级逐条 PATCH），
   没有映射的新建飞书记录并回写 feishu_record_id；
5. 附件字段（六面图/尺寸图/美工图/平铺图）：
   - 拉取时按需下载并转存 TOS（HEIC 自动转 JPEG、去重 ASCII 文件名）；
   - 回传时按张数差异上传本地图片到飞书附件字段，避免每次全量重传。
"""
import asyncio
import json
import logging
import os
import re
from datetime import datetime
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

import httpx
from sqlalchemy import text
from sqlalchemy.orm.attributes import set_committed_value

from config import get_settings
from models.ad_product_info import AdProductInfo
from services import image_utils
from services.product_code_sync import ProductCodeIndex

logger = logging.getLogger(__name__)

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"

# 显式字段映射：
#   local     本地列名
#   field     飞书字段名（实际字段名，匹配时会忽略空格与尾部括号说明）
#   kind      text/select/multi/number/date/hyperlink/attachment
#   direction pull / push / both
#   create_if_missing  飞书表缺少该字段时自动创建附件字段
FEISHU_SYNC_MAPPINGS: List[dict] = [
    {"local": "title_en", "field": "标题（只填英文）", "kind": "text", "direction": "both"},
    {"local": "keywords_en", "field": "关键词（只填英文）", "kind": "text", "direction": "both"},
    {"local": "product_name_zh", "field": "产品名提取", "kind": "text", "direction": "pull"},
    {"local": "category", "field": "商品类目", "kind": "select", "direction": "both"},
    {"local": "urgency", "field": "产品紧急程度", "kind": "select", "direction": "both"},
    {"local": "seasonality", "field": "产品季节性", "kind": "multi", "direction": "both"},
    {"local": "competitors", "field": "竞品ASIN", "kind": "text", "direction": "both"},
    {"local": "purchase_cost", "field": "进货成本价格（采购填）", "kind": "number", "direction": "both"},
    {"local": "purchase_note", "field": "采购备注", "kind": "text", "direction": "both"},
    {"local": "de_title", "field": "德语标题", "kind": "text", "direction": "both"},
    {"local": "de_keywords", "field": "德语关键词", "kind": "text", "direction": "both"},
    {"local": "purchase_date", "field": "采购日期", "kind": "date", "direction": "both"},
    {"local": "doc_link", "field": "产品开发文档", "kind": "hyperlink", "direction": "both"},
    {"local": "six_face_image", "field": "欧洲六面图", "kind": "attachment", "direction": "both"},
    # 尺寸图/平铺图为仓库上传新增字段：飞书表没有时自动创建附件字段，不复用历史「实物图」避免首轮同步上万张附件
    {"local": "size_image", "field": "尺寸图", "kind": "attachment", "direction": "both", "create_if_missing": True},
    {"local": "flat_image", "field": "平铺图", "kind": "attachment", "direction": "both", "create_if_missing": True},
    {
        "local": "designer_image",
        "field": "图片（美工填上传文件名请按照数字来区分顺序）",
        "kind": "attachment",
        "direction": "both",
    },
]

_UNSUPPORTED_NOTES = [
    "采购图片/参考图/人员/公式类（记录ID、总数量等）字段未纳入同步，避免覆盖飞书只读字段",
]


def _norm_field_name(name: str) -> str:
    """字段名归一化：去掉尾部（...）/(...) 补充说明"""
    return re.sub(r"[（(].*?[）)]\s*$", "", (name or "").strip()).strip()


def _field_key(name: str) -> str:
    return re.sub(r"\s+", "", _norm_field_name(name or "")).lower()


def _blob_to_images(blob) -> List[str]:
    if not blob:
        return []
    if isinstance(blob, bytes):
        blob = blob.decode("utf-8", errors="ignore")
    return [p.strip() for p in str(blob).split(",") if p.strip()]


def _feishu_text_value(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, list):
        parts = []
        for seg in value:
            if isinstance(seg, dict):
                parts.append(str(seg.get("text") or seg.get("name") or ""))
            else:
                parts.append(str(seg))
        s = "".join(parts).strip()
        return s or None
    if isinstance(value, dict):
        s = str(value.get("text") or value.get("link") or "").strip()
        return s or None
    s = str(value).strip()
    return s or None


def _is_empty_fs_value(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict)):
        return len(value) == 0
    return False


@lru_cache(maxsize=1)
def _settings():
    # get_settings() 每次都会重新解析 .env，单次同步迭代上千张附件时开销巨大，这里缓存
    return get_settings()


def _base_url() -> str:
    s = _settings()
    return f"{FEISHU_API_BASE}/bitable/v1/apps/{s.FEISHU_DESIGN_BASE_TOKEN}/tables/{s.FEISHU_DESIGN_TABLE_ID}"


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _type_compatible(kind: str, ftype: int) -> bool:
    if kind == "attachment":
        return ftype == 17
    if kind == "date":
        return ftype == 5
    if kind == "multi":
        return ftype in (4, 1)
    if kind == "number":
        return ftype in (2, 1)
    if kind == "select":
        return ftype in (3, 1, 4)
    if kind == "hyperlink":
        return ftype in (15, 1, 20)
    return ftype in (1, 2, 3, 4, 5, 15, 20)


async def _resolve_mappings(
    client: httpx.AsyncClient, headers: dict
) -> Tuple[List[dict], List[str]]:
    """拉取飞书字段定义，解析出实际可用的映射（必要时自动建平铺图附件字段）"""
    base = _base_url()
    fields: List[dict] = []
    page_token = None
    while True:
        params = {"page_size": 100}
        if page_token:
            params["page_token"] = page_token
        resp = await client.get(f"{base}/fields", headers=headers, params=params)
        data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"获取多维表字段失败: {data.get('msg')}")
        payload = data.get("data", {}) or {}
        fields.extend(payload.get("items") or [])
        if not payload.get("has_more"):
            break
        page_token = payload.get("page_token")

    by_key = {_field_key(f.get("field_name") or ""): f for f in fields}
    warnings: List[str] = []
    resolved: List[dict] = []

    for cfg in FEISHU_SYNC_MAPPINGS:
        key = _field_key(cfg["field"])
        actual = by_key.get(key)
        if actual is None and cfg.get("create_if_missing"):
            try:
                resp = await client.post(
                    f"{base}/fields",
                    headers=headers,
                    json={"field_name": cfg["field"], "type": 17},
                )
                cdata = resp.json()
                if cdata.get("code") == 0 and cdata.get("data", {}).get("field"):
                    actual = cdata["data"]["field"]
                    by_key[key] = actual
                    fields.append(actual)
                else:
                    warnings.append(f"飞书表缺少字段「{cfg['field']}」且自动创建失败: {cdata.get('msg')}")
                    continue
            except Exception as e:
                warnings.append(f"飞书表缺少字段「{cfg['field']}」且自动创建异常: {e}")
                continue
        if actual is None:
            warnings.append(f"飞书表缺少字段「{cfg['field']}」，已跳过该字段同步")
            continue
        ftype = int(actual.get("type") or 0)
        if not _type_compatible(cfg["kind"], ftype):
            warnings.append(
                f"字段「{actual.get('field_name')}」类型({ftype})与本地映射({cfg['kind']})不兼容，已跳过"
            )
            continue
        resolved.append({
            **cfg,
            "field_name": actual.get("field_name"),
            "field_type": ftype,
        })
    return resolved, warnings


# ==================== 值转换 ====================

def _split_multi(value) -> List[str]:
    if value is None:
        return []
    return [p.strip() for p in re.split(r"[,，、;\n]", str(value)) if p.strip()]


def _fs_to_db_value(cfg: dict, raw):
    """飞书值 -> 本地数据库值（无法解析/空值返回 None，不覆盖本地）"""
    if _is_empty_fs_value(raw):
        return None
    kind = cfg["kind"]
    if kind == "date":
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            try:
                return datetime.fromtimestamp(raw / 1000).strftime("%Y-%m-%d")
            except Exception:
                return None
        s = _feishu_text_value(raw)
        return s[:10] if s else None
    if kind == "multi":
        if isinstance(raw, list):
            vals = []
            for v in raw:
                if isinstance(v, dict):
                    v = v.get("name") or v.get("text") or ""
                v = str(v).strip()
                if v and v not in vals:
                    vals.append(v)
            return "，".join(vals) if vals else None
        s = _feishu_text_value(raw)
        return s
    if kind == "number":
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw)
        s = _feishu_text_value(raw)
        if not s:
            return None
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return None
    if kind == "hyperlink":
        if isinstance(raw, dict):
            s = (raw.get("link") or raw.get("text") or "").strip()
            return s or None
        return _feishu_text_value(raw)
    return _feishu_text_value(raw)


def _db_to_fs_value(cfg: dict, value):
    """本地数据库值 -> 飞书可写载荷（空值返回 None）"""
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="ignore")
    kind = cfg["kind"]
    ftype = cfg.get("field_type")
    if kind == "number":
        if isinstance(value, str) and not value.strip():
            return None
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None
        if ftype == 2:
            return num
        # 飞书字段实际是文本（进货成本价格（采购填） type=1）时按字符串写入
        return str(int(num)) if num.is_integer() else str(num)
    if kind == "date":
        s = str(value).strip()[:10]
        if not s:
            return None
        try:
            return int(datetime.strptime(s, "%Y-%m-%d").timestamp() * 1000)
        except ValueError:
            return None
    if kind == "multi":
        vals = _split_multi(value)
        return vals or None
    if kind == "hyperlink":
        s = str(value).strip()
        if not s:
            return None
        return {"link": s, "text": s}
    s = str(value).strip()
    return s or None


def _fs_values_equal(cfg: dict, local_val, raw) -> bool:
    """比较本地转换值与飞书原始值是否语义相等"""
    kind = cfg["kind"]
    if kind == "number":
        try:
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                fs = float(raw)
            else:
                fs = float(str(_feishu_text_value(raw) or "").replace(",", ""))
            return abs(float(local_val) - fs) < 1e-6
        except Exception:
            return False
    if kind == "date":
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return int(local_val) == int(raw)
        s = _feishu_text_value(raw) or ""
        return bool(s) and s[:10] == datetime.fromtimestamp(int(local_val) / 1000).strftime("%Y-%m-%d")
    if kind == "multi":
        fs_vals = []
        if isinstance(raw, list):
            for v in raw:
                if isinstance(v, dict):
                    v = v.get("name") or v.get("text") or ""
                v = str(v).strip()
                if v:
                    fs_vals.append(v)
        else:
            fs_vals = _split_multi(_feishu_text_value(raw))
        return sorted(fs_vals) == sorted(local_val or [])
    if kind == "hyperlink":
        fs = ""
        if isinstance(raw, dict):
            fs = (raw.get("link") or raw.get("text") or "").strip()
        else:
            fs = (_feishu_text_value(raw) or "").strip()
        local = (local_val or {}).get("link", "") if isinstance(local_val, dict) else str(local_val or "")
        return local.strip() == fs
    fs_text = _feishu_text_value(raw) or ""
    return str(local_val or "").strip() == fs_text.strip()


def _attachment_action(local_count: int, feishu_count: int) -> str:
    """附件双向合并策略：空的一侧由另一侧补齐；张数不等时张数多的一侧为准"""
    if local_count == 0 and feishu_count == 0:
        return "none"
    if local_count == 0:
        return "pull"
    if feishu_count == 0:
        return "push"
    if feishu_count > local_count:
        return "pull"
    if local_count > feishu_count:
        return "push"
    return "none"


def _needs_push(item: AdProductInfo, resolved: List[dict], fv: dict) -> bool:
    """根据飞书当前字段值，判断本地记录是否仍有需要回传的差异"""
    for m in resolved:
        cfg = m["cfg"] if "cfg" in m else m
        direction = cfg["direction"]
        if direction not in ("push", "both"):
            continue
        local_attr = cfg["local"]
        fname = m["field_name"]
        raw = fv.get(fname)
        found = hasattr(item, local_attr)
        if not found:
            continue
        if cfg["kind"] == "attachment":
            local_urls = _blob_to_images(getattr(item, local_attr))
            fs_atts = raw if isinstance(raw, list) else []
            action = _attachment_action(len(local_urls), len(fs_atts))
            if action == "push":
                return True
            continue
        local_val = _db_to_fs_value(cfg, getattr(item, local_attr))
        if local_val is None or local_val == "" or local_val == []:
            continue
        if _is_empty_fs_value(raw):
            return True
        if not _fs_values_equal(cfg, local_val, raw):
            return True
    return False


# ==================== 飞书 API 交互 ====================

async def _list_all_records(
    client: httpx.AsyncClient, headers: dict, field_names: Optional[List[str]] = None
) -> List[dict]:
    base = _base_url()
    records: List[dict] = []
    page_token = None
    while True:
        params: dict = {"page_size": 500}
        if field_names:
            # 只拉取参与同步的字段，显著减小整表响应体积（全字段 500 条约 4.5MB）
            params["field_names"] = json.dumps(field_names, ensure_ascii=False)
        if page_token:
            params["page_token"] = page_token
        rdata = {}
        for attempt in range(3):
            try:
                resp = await client.get(f"{base}/records", headers=headers, params=params)
                rdata = resp.json()
            except Exception as e:
                rdata = {"code": -1, "msg": str(e)}
            if rdata.get("code") == 0:
                break
            if attempt < 2:
                logger.warning("拉取多维表记录重试(%s/3): %s", attempt + 1, rdata.get("msg"))
                await asyncio.sleep(2 * (attempt + 1))
        if rdata.get("code") != 0:
            raise RuntimeError(f"拉取多维表记录失败: {rdata.get('msg')}")
        payload = rdata.get("data", {}) or {}
        records.extend(payload.get("items") or [])
        if not payload.get("has_more"):
            break
        page_token = payload.get("page_token")
    return records


async def _batch_get_records(
    client: httpx.AsyncClient, headers: dict, record_ids: List[str]
) -> Dict[str, dict]:
    base = _base_url()
    out: Dict[str, dict] = {}
    ids = [r for r in dict.fromkeys(record_ids) if r]
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        ok = False
        try:
            resp = await client.post(
                f"{base}/records/batch_get", headers=headers, json={"record_ids": chunk}
            )
            data = resp.json()
            if data.get("code") == 0:
                for rec in data.get("data", {}).get("records", []) or []:
                    if rec.get("record_id"):
                        out[rec["record_id"]] = rec
                ok = True
        except Exception as e:
            logger.warning("批量读取飞书记录异常，降级逐条读取: %s", e)
        if not ok:
            for rid in chunk:
                try:
                    resp = await client.get(f"{base}/records/{rid}", headers=headers)
                    data = resp.json()
                    if data.get("code") == 0 and data.get("data", {}).get("record"):
                        out[rid] = data["data"]["record"]
                except Exception as e:
                    logger.warning("读取飞书记录 %s 失败: %s", rid, e)
    return out


def _feishu_attachment_proxy_url(att: dict) -> Optional[str]:
    """飞书附件 -> 系统后端代理 URL（按需流式加载，不在同步时批量下载/转存）。

    代理端点 `/api/product-development/attachment-image/{table_id}/{file_token}`
    会对 HEIC/HEIF 自动转 JPEG，因此拉取阶段只是写一条轻量 URL，不产生大流量。
    """
    token = (att or {}).get("file_token")
    if not token:
        return None
    table_id = _settings().FEISHU_DESIGN_TABLE_ID
    return f"/api/product-development/attachment-image/{table_id}/{token}"


async def _upload_local_images_to_feishu(
    client: httpx.AsyncClient,
    token: str,
    record_id: str,
    field_name: str,
    urls: List[str],
    name_hint: str,
) -> List[dict]:
    """把本地 TOS 图片下载后上传为飞书记录附件，返回 [{"file_token":...}]"""
    base = _base_url()
    safe = re.sub(r"[\\/:*?\"<>|\s,，;；]", "", name_hint or "")[:30] or "img"
    attachments: List[dict] = []
    for i, raw_url in enumerate(urls):
        url = (raw_url or "").strip()
        if not url:
            continue
        try:
            # 飞书附件代理 URL：直接走飞书媒体下载接口取字节
            m_proxy = re.search(r"/attachment-image/(tbl[A-Za-z0-9]+)/([A-Za-z0-9]+)", url)
            if m_proxy:
                src_table_id, file_token = m_proxy.group(1), m_proxy.group(2)
                extra = json.dumps({"bitablePerm": {"tableId": src_table_id}})
                img_resp = await client.get(
                    f"{FEISHU_API_BASE}/drive/v1/medias/{file_token}/download",
                    headers={"Authorization": f"Bearer {token}"},
                    params={"extra": extra},
                    timeout=60,
                )
                if img_resp.status_code != 200:
                    raise RuntimeError(f"HTTP {img_resp.status_code}")
            else:
                if not url.startswith("http"):
                    url = f"http://127.0.0.1:8002{url}"
                img_resp = await client.get(url, timeout=60)
                img_resp.raise_for_status()
            data, ext, ct = await asyncio.to_thread(image_utils.normalize_image_bytes, img_resp.content)
            file_name = f"{safe}_{i + 1}{ext}"
            media = await client.post(
                f"{base}/records/{record_id}/files/upload",
                headers={"Authorization": f"Bearer {token}"},
                data={"file_name": file_name, "parent_type": "bitable_image", "size": str(len(data))},
                files={"file": (file_name, data, ct)},
                timeout=120,
            )
            mdata = media.json()
            ft = (mdata.get("data", {}) or {}).get("file_token")
            if mdata.get("code") == 0 and ft:
                attachments.append({"file_token": ft})
            else:
                logger.warning("上传飞书附件失败(%s#%s): %s", name_hint, i + 1, mdata.get("msg"))
        except Exception as e:
            logger.warning("本地图片转存飞书失败(%s#%s): %s", name_hint, i + 1, e)
    return attachments


# ==================== 拉取阶段 ====================

def _set_local_value(item: AdProductInfo, attr: str, value, changes: Dict[int, Dict[str, object]]) -> None:
    """更新本地对象内存值并登记待批量写库（避免 ORM 逐行 UPDATE 远程 MySQL）。"""
    if item.id is None:
        # 本次新建对象，等 flush 批量 INSERT
        setattr(item, attr, value)
        return
    changes.setdefault(item.id, {})[attr] = value
    set_committed_value(item, attr, value)


def _bulk_apply_updates(db, changes: Dict[int, Dict[str, object]], objects: Dict[int, AdProductInfo]) -> None:
    """把变更按批合并为一条 INSERT ... ON DUPLICATE KEY UPDATE，大幅减少数据库往返。"""
    if not changes:
        return
    entries = list(changes.items())
    batch_size = 40
    for i in range(0, len(entries), batch_size):
        chunk = entries[i:i + batch_size]
        update_cols = sorted({c for _, ch in chunk for c in ch})
        if not update_cols:
            continue
        # record_id / tenant_id 为 NOT NULL 且无默认值，INSERT 语法必须带上原值；
        # 冲突时只更新 update_cols 里真正变更的列。
        insert_cols = ["id", "record_id", "tenant_id"] + [c for c in update_cols if c not in ("record_id", "tenant_id")]
        params: Dict[str, object] = {}
        value_rows: List[str] = []
        for ri, (row_id, ch) in enumerate(chunk):
            obj = objects.get(row_id)
            if obj is None:
                continue
            placeholders = [f":id{ri}"]
            params[f"id{ri}"] = row_id
            for ci, col in enumerate(insert_cols[1:], start=1):
                key = f"v{ri}_{ci}"
                params[key] = ch[col] if col in ch else getattr(obj, col, None)
                placeholders.append(f":{key}")
            value_rows.append("(" + ",".join(placeholders) + ")")
        if not value_rows:
            continue
        sql = (
            f"INSERT INTO ad_product_info ({', '.join(insert_cols)}) VALUES {', '.join(value_rows)} "
            "ON DUPLICATE KEY UPDATE " + ", ".join(f"{c}=VALUES({c})" for c in update_cols)
        )
        db.execute(text(sql), params)


async def feishu_pull(db, tenant_id: int, token: str) -> dict:
    """飞书 -> 本地拉取，并返回仍需回传的本地记录清单。不 commit，由调用方提交。"""
    headers = _headers(token)
    warnings: List[str] = list(_UNSUPPORTED_NOTES)
    changes: Dict[int, Dict[str, object]] = {}
    async with httpx.AsyncClient(timeout=60) as client:
        resolved, map_warnings = await _resolve_mappings(client, headers)
        warnings.extend(map_warnings)
        records = await _list_all_records(
            client, headers, [m["field_name"] for m in resolved] or None
        )
        feishu_rids = {r.get("record_id") for r in records if r.get("record_id")}

        local_items = (
            db.query(AdProductInfo)
            .filter(AdProductInfo.tenant_id == tenant_id)
            .all()
        )
        local_by_feishu = {
            it.feishu_record_id: it for it in local_items if it.feishu_record_id
        }
        local_by_rid = {it.record_id: it for it in local_items if it.record_id}

        objects_by_id = {it.id: it for it in local_items if it.id is not None}

        # 存量本地记录：record_id 与飞书 record_id 一致的，补齐映射列（不再改业务 record_id）
        for it in local_items:
            if not it.feishu_record_id and it.record_id in feishu_rids:
                _set_local_value(it, "feishu_record_id", it.record_id, changes)
                local_by_feishu[it.record_id] = it

        created, matched = 0, 0
        pending_ids: List[str] = []
        pending_seen: set = set()
        att_cache: Dict[str, str] = {}
        # 产品编号索引：同步新增/历史缺编号的新品按中文名精确匹配产品编码，匹配不到自动建产品
        code_index = ProductCodeIndex(db, tenant_id)
        codes_assigned = 0
        codes_created_products = 0
        code_ambiguous: Dict[str, List[str]] = {}

        for rec in records:
            rid = rec.get("record_id")
            if not rid:
                continue
            fv = rec.get("fields") or {}
            target = local_by_feishu.get(rid) or local_by_rid.get(rid)
            if target is None:
                target = AdProductInfo(
                    record_id=rid,
                    tenant_id=tenant_id,
                    feishu_record_id=rid,
                    purchased="未采购",
                )
                db.add(target)
                local_by_feishu[rid] = target
                local_by_rid[rid] = target
                created += 1
            else:
                matched += 1
                if not target.feishu_record_id:
                    _set_local_value(target, "feishu_record_id", rid, changes)
                    local_by_feishu[rid] = target

            for m in resolved:
                cfg = m
                local_attr = cfg["local"]
                direction = cfg["direction"]
                if not hasattr(target, local_attr):
                    continue
                fname = m["field_name"]
                raw = fv.get(fname)
                if cfg["kind"] == "attachment":
                    if direction not in ("pull", "both"):
                        continue
                    feishu_atts = raw if isinstance(raw, list) else []
                    local_urls = _blob_to_images(getattr(target, local_attr))
                    if _attachment_action(len(local_urls), len(feishu_atts)) != "pull":
                        continue
                    urls: List[str] = []
                    for att in feishu_atts:
                        u = _feishu_attachment_proxy_url(att)
                        if u:
                            urls.append(u)
                    if urls and set(urls) != set(local_urls):
                        _set_local_value(target, local_attr, ",".join(urls), changes)
                    continue
                if direction not in ("pull", "both"):
                    continue
                val = _fs_to_db_value(cfg, raw)
                if val is None or val == "":
                    continue
                if getattr(target, local_attr) != val:
                    _set_local_value(target, local_attr, val, changes)

            # 产品编号自动补全：仅当本地 product_code 为空时按中文名匹配/创建
            if not (getattr(target, "product_code", None) or "").strip():
                zh_name = (getattr(target, "product_name_zh", None) or "").strip()
                if zh_name:
                    code, code_status, conflicts = code_index.ensure(
                        zh_name,
                        getattr(target, "title_en", None),
                        getattr(target, "category", None),
                        getattr(target, "purchase_cost", None),
                    )
                    if code:
                        if target.id is None:
                            target.product_code = code
                        else:
                            _set_local_value(target, "product_code", code, changes)
                        codes_assigned += 1
                        if code_status == "created":
                            codes_created_products += 1
                    elif code_status == "ambiguous":
                        code_ambiguous[zh_name] = conflicts

            if _needs_push(target, resolved, fv) and target.record_id not in pending_seen:
                pending_ids.append(target.record_id)
                pending_seen.add(target.record_id)

        # 本地独有记录（无飞书映射 / 映射已失效）→ 回传新建
        for it in local_items:
            if it.feishu_record_id and it.feishu_record_id in feishu_rids:
                continue
            if it.record_id not in pending_seen:
                pending_ids.append(it.record_id)
                pending_seen.add(it.record_id)

        # 先落库本次从飞书新建/补齐的记录，再把存量记录的字段变更合批写入
        db.flush()
        _bulk_apply_updates(db, changes, objects_by_id)

        pending = []
        for rid in pending_ids:
            it = local_by_rid.get(rid)
            if it is None:
                continue
            pending.append({
                "record_id": it.record_id,
                "name": it.product_name_zh or it.title_en or it.record_id,
            })

        if code_ambiguous:
            names_preview = "、".join(list(code_ambiguous.keys())[:10])
            extra = f" 等 {len(code_ambiguous)} 个" if len(code_ambiguous) > 10 else ""
            warnings.append(
                f"以下新品中文名在产品管理存在多个同名成品，未自动匹配产品编号：{names_preview}{extra}"
            )
        if codes_created_products:
            logger.info(f"飞书同步自动新建产品档案 {codes_created_products} 个，回填产品编号 {codes_assigned} 条")

    return {
        "feishu_total": len(feishu_rids),
        "local_total": len(local_items),
        "feishu_updated": matched,
        "feishu_created": created,
        "pending": pending,
        "warnings": warnings,
        "codes_assigned": codes_assigned,
        "codes_created_products": codes_created_products,
        "code_ambiguous": list(code_ambiguous.keys()),
        "resolved": resolved,
    }


# ==================== 回传阶段 ====================

async def _push_items(
    client: httpx.AsyncClient,
    token: str,
    headers: dict,
    resolved: List[dict],
    items: List[AdProductInfo],
    existing: Dict[str, dict],
    warnings: List[str],
) -> dict:
    base = _base_url()
    created = updated = 0
    failed: List[str] = []
    results: Dict[str, dict] = {}
    batch_updates: List[dict] = []
    attachments_uploaded = 0

    for it in items:
        name = it.product_name_zh or it.title_en or it.record_id
        feishu_rid = it.feishu_record_id
        current = existing.get(feishu_rid) if feishu_rid else None

        payload: dict = {}
        attachment_fields: List[Tuple[str, List[str]]] = []

        for m in resolved:
            cfg = m
            direction = cfg["direction"]
            if direction not in ("push", "both"):
                continue
            local_attr = cfg["local"]
            if not hasattr(it, local_attr):
                continue
            fname = m["field_name"]
            if cfg["kind"] == "attachment":
                urls = _blob_to_images(getattr(it, local_attr))
                if not urls:
                    continue
                fs_atts = ((current or {}).get("fields") or {}).get(fname) if current else []
                fs_atts = fs_atts if isinstance(fs_atts, list) else []
                if len(urls) != len(fs_atts):
                    attachment_fields.append((fname, urls))
                continue
            val = _db_to_fs_value(cfg, getattr(it, local_attr))
            if val is None or val == "" or val == []:
                continue
            payload[fname] = val

        try:
            if current is None:
                # 新建飞书记录
                cres = await client.post(f"{base}/records", headers=headers, json={"fields": payload})
                cdata = cres.json()
                if cdata.get("code") != 0:
                    failed.append(f"{name}: {cdata.get('msg')}")
                    continue
                new_rid = ((cdata.get("data", {}) or {}).get("record", {}) or {}).get("record_id")
                if not new_rid:
                    failed.append(f"{name}: 新建成功但未返回 record_id")
                    continue
                it.feishu_record_id = new_rid
                created += 1
                att_count = 0
                att_payload: dict = {}
                for fname, urls in attachment_fields:
                    atts = await _upload_local_images_to_feishu(
                        client, token, new_rid, fname, urls, name
                    )
                    if atts:
                        att_payload[fname] = atts
                        att_count += len(atts)
                        attachments_uploaded += len(atts)
                if att_payload:
                    try:
                        await client.patch(
                            f"{base}/records/{new_rid}", headers=headers, json={"fields": att_payload}
                        )
                    except Exception as e:
                        warnings.append(f"{name} 新建后写入附件失败: {e}")
                results[it.record_id] = {
                    "mode": "created",
                    "feishu_record_id": new_rid,
                    "fields": len(payload),
                    "attachments": att_count,
                }
            else:
                # 更新已有记录：先上传附件拿到 file_token，再一起批量更新
                att_count = 0
                for fname, urls in attachment_fields:
                    atts = await _upload_local_images_to_feishu(
                        client, token, feishu_rid, fname, urls, name
                    )
                    if atts:
                        payload[fname] = atts
                        att_count += len(atts)
                        attachments_uploaded += len(atts)
                if payload:
                    batch_updates.append({
                        "record_id": feishu_rid,
                        "fields": payload,
                        "local_id": it.record_id,
                        "name": name,
                        "attachments": att_count,
                    })
                else:
                    results[it.record_id] = {
                        "mode": "unchanged",
                        "feishu_record_id": feishu_rid,
                        "fields": 0,
                        "attachments": 0,
                    }
        except Exception as e:
            failed.append(f"{name}: {e}")

    # 批量更新（每批 50 条），失败时降级逐条 PATCH
    for i in range(0, len(batch_updates), 50):
        chunk = batch_updates[i:i + 50]
        ok = False
        try:
            resp = await client.post(
                f"{base}/records/batch_update",
                headers=headers,
                json={"records": [{"record_id": x["record_id"], "fields": x["fields"]} for x in chunk]},
            )
            data = resp.json()
            if data.get("code") == 0:
                ok = True
                updated += len(chunk)
                for x in chunk:
                    results[x["local_id"]] = {
                        "mode": "updated",
                        "feishu_record_id": x["record_id"],
                        "fields": len(x["fields"]),
                        "attachments": x["attachments"],
                    }
        except Exception as e:
            logger.warning("批量更新飞书记录异常，降级逐条更新: %s", e)
        if not ok:
            for x in chunk:
                try:
                    resp = await client.patch(
                        f"{base}/records/{x['record_id']}", headers=headers, json={"fields": x["fields"]}
                    )
                    data = resp.json()
                    if data.get("code") == 0:
                        updated += 1
                        results[x["local_id"]] = {
                            "mode": "updated",
                            "feishu_record_id": x["record_id"],
                            "fields": len(x["fields"]),
                            "attachments": x["attachments"],
                        }
                    else:
                        failed.append(f"{x['name']}: {data.get('msg')}")
                except Exception as e:
                    failed.append(f"{x['name']}: {e}")

    return {
        "pushed": created + updated,
        "created": created,
        "updated": updated,
        "failed": failed,
        "attachments_uploaded": attachments_uploaded,
        "results": results,
        "warnings": warnings,
    }


async def feishu_push(
    db,
    tenant_id: int,
    token: str,
    record_ids: Optional[List[str]] = None,
    resolved: Optional[List[dict]] = None,
    warnings: Optional[List[str]] = None,
) -> dict:
    """本地 -> 飞书回传：已有映射则更新，无映射则新建并回写 feishu_record_id。不 commit。"""
    headers = _headers(token)
    async with httpx.AsyncClient(timeout=60) as client:
        if resolved is None:
            resolved, map_warnings = await _resolve_mappings(client, headers)
            warnings = list(warnings or []) + map_warnings
        warnings = list(warnings or [])
        q = db.query(AdProductInfo).filter(AdProductInfo.tenant_id == tenant_id)
        if record_ids is not None:
            if not record_ids:
                return {"pushed": 0, "created": 0, "updated": 0, "failed": [],
                        "attachments_uploaded": 0, "results": {}, "warnings": warnings}
            q = q.filter(AdProductInfo.record_id.in_(record_ids))
        items = q.all()
        if not items:
            return {"pushed": 0, "created": 0, "updated": 0, "failed": [],
                    "attachments_uploaded": 0, "results": {}, "warnings": warnings}
        existing = await _batch_get_records(
            client, headers, [it.feishu_record_id for it in items if it.feishu_record_id]
        )
        stats = await _push_items(client, token, headers, resolved, items, existing, warnings)
        db.flush()
        return stats
