"""开发机器人路由 - ad_product_info 表增删改查

字段映射（前端 payload -> 数据库列）：
- title            -> 标题（只填英文）
- product_title + keywords（合并） -> 关键词（只填英文）
- product_name_zh  -> 产品名提取
- reference_images -> 采购图片（逗号分隔存储于 mediumblob）
- category         -> 商品类目
- developer        -> 开发人员
- urgency          -> 产品紧急程度
- seasonality      -> 产品季节性
- competitors      -> 竞品ASIN
- purchase_price   -> 进货成本价格（采购填）
- de_title         -> 德语标题
- de_keywords      -> 德语关键词
- development_date -> 采购日期
"""
import asyncio
import hashlib
import json
import logging
import random
import re
import string
import time
import uuid
from datetime import date, datetime
from typing import List, Optional, Tuple, Union

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import and_, bindparam, or_, text
from sqlalchemy.orm import Session

from database.database import SessionLocal, get_db
from dependencies import get_current_user, get_current_admin_user
from models.ad_product_info import AdProductInfo
from models.user import User
from services.operation_log import log_order_create, log_product_create
from services.site_language_service import resolve_named_stores
from services.translate_service import translate_listing_fields
from utils.order_number import generate_replenishment_order_number

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/product-development", tags=["product-development"])

# 职能部门：可见全部数据；其余（站点组=运营部门）按 相关站点负责人员/开发人员 过滤
FUNCTIONAL_DEPARTMENTS = {"TSA部门", "管理层", "采购部", "仓库部", "美工部"}


# 新品 Listing 内容列（幂等补列）
for _dev_listing_ddl in (
    "ADD COLUMN listing_title TEXT NULL COMMENT 'Listing 标题'",
    "ADD COLUMN listing_highlights TEXT NULL COMMENT 'Listing 产品亮点'",
    "ADD COLUMN listing_bullets TEXT NULL COMMENT 'Listing 五点描述（换行分隔）'",
    "ADD COLUMN listing_description TEXT NULL COMMENT 'Listing 产品描述'",
    "ADD COLUMN listing_search_terms TEXT NULL COMMENT 'Listing 后台搜索词'",
    "ADD COLUMN listing_updated_at VARCHAR(30) NULL COMMENT 'Listing 内容更新时间'",
):
    try:
        from database.database import engine as _dev_engine
        with _dev_engine.connect() as _dev_conn:
            _dev_conn.execute(text(f"ALTER TABLE ad_product_info {_dev_listing_ddl}"))
            _dev_conn.commit()
    except Exception as _dev_e:
        if "1060" not in str(_dev_e):
            pass


class ProductDevelopmentPayload(BaseModel):
    title: Optional[str] = None
    product_title: Optional[str] = None
    keywords: Optional[str] = None
    product_name_zh: Optional[str] = None
    category: Optional[str] = None
    developer: Optional[str] = None
    urgency: Optional[str] = None
    # 颜色（变体颜色；前端对同卡重复颜色自动追加序号：红色/红色1/红色2）
    color: Optional[str] = None
    has_variant: Optional[str] = None
    seasonality: Optional[str] = None
    competitors: Optional[str] = None
    purchase_price: Optional[float] = None
    # 售价（选品机器人价格回传/添加新品页售价，含价格符号如 $14.99）
    selling_price: Optional[Union[float, str]] = None
    de_keywords: Optional[str] = None
    en_keywords: Optional[str] = None
    au_keywords: Optional[str] = None
    development_date: Optional[str] = None
    reference_images: Optional[List[str]] = None
    warehouse_note: Optional[str] = None
    site_owners: Optional[str] = None
    related_store: Optional[str] = None
    purchase_links: Optional[List[str]] = None
    purchase_info: Optional[str] = None
    # 采购分组对应：[{link, images[], info}]
    purchase_items: Optional[List[dict]] = None
    # 关联店铺采购数量对应：[{store, quantity, sku?}]
    store_quantities: Optional[List[dict]] = None
    # 来自选品审批：保存新品后自动创建产品与补货单，并将选品标记为已审批
    selection_id: Optional[int] = None
    # 新品卡级父标题（同一张卡的所有变体共享）；父体编码由后端按 parent_group_key 统一分配
    parent_title: Optional[str] = None
    parent_code: Optional[str] = None
    # 前端同一张新品卡（含其全部变体）共享的临时分组键，用于批量提交时分配同一父体编码
    parent_group_key: Optional[str] = None
    # 新品 Listing 创作内容（添加新品时 AI 自动生成、可编辑后随新品一起保存）
    listing_title: Optional[str] = None
    listing_highlights: Optional[str] = None
    listing_bullets: Optional[str] = None
    listing_description: Optional[str] = None
    listing_search_terms: Optional[str] = None
    listing_updated_at: Optional[str] = None


class BatchPayload(BaseModel):
    projects: List[ProductDevelopmentPayload]


def _merge_keywords(payload: ProductDevelopmentPayload) -> Optional[str]:
    """英文标题关键词 + 关键词 合并写入 关键词（只填英文）列"""
    parts = [payload.product_title, payload.keywords]
    merged = "，".join([p.strip() for p in parts if p and p.strip()])
    return merged or None


def _images_to_blob(images: Optional[List[str]]) -> Optional[str]:
    """图片 URL 列表 -> 逗号分隔字符串（列已改为 TEXT 存储）"""
    if not images:
        return None
    joined = ",".join([i.strip() for i in images if i and i.strip()])
    return joined or None


def _blob_to_images(blob) -> List[str]:
    """兼容 TEXT(str) 与历史 mediumblob(bytes) 两种存储"""
    if not blob:
        return []
    if isinstance(blob, bytes):
        blob = blob.decode("utf-8", errors="ignore")
    return [p.strip() for p in str(blob).split(",") if p.strip()]


def _normalize_purchase_items(items: Optional[List[dict]]) -> Optional[List[dict]]:
    """清洗采购分组数据：[{link, images[], info}]，去掉全空组"""
    if items is None:
        return None
    result = []
    for it in items:
        if not isinstance(it, dict):
            continue
        link = str(it.get("link") or "").strip()
        images = [str(i).strip() for i in (it.get("images") or []) if str(i).strip()]
        info = str(it.get("info") or "").strip()
        if link or images or info:
            result.append({"link": link or None, "images": images, "info": info or None})
    return result or None


def _parse_purchase_items(raw) -> List[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _currency_symbol_for_site(site: Optional[str]) -> str:
    """按选品站点返回货币符号：德/欧→€，英/UK→£，其余默认 $"""
    s = (site or "").strip().lower()
    if "德" in s or "de" in s or "欧" in s:
        return "€"
    if "英" in s or "uk" in s or "gb" in s:
        return "£"
    return "$"


def _format_selling_price(value, site: Optional[str] = None) -> Optional[str]:
    """售价格式化为含货币符号的字符串，如 $14.99 / €19.99 / ¥88.00；已带符号原样保留。"""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if any(sym in text for sym in ("$", "€", "£", "¥", "￥")):
            return text[:50]
        try:
            num = float(text.replace(",", ""))
        except ValueError:
            return text[:50]
    else:
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None
    symbol = _currency_symbol_for_site(site)
    return f"{symbol}{num:.2f}"[:50]


def _parse_price_number(value) -> Optional[float]:
    """从含/不含货币符号的售价中提取数值（用于 products.sale_price / platform_products.price）。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"-?\d+(?:\.\d+)?", str(value).replace(",", ""))
    return float(m.group(0)) if m else None


# 站点（中文名）/语言码 -> 平台商品币种（platform_products.currency）
_SITE_CURRENCY_MAP = {
    "美国": "USD", "加拿大": "CAD", "澳大利亚": "AUD", "新西兰": "NZD",
    "英国": "GBP",
    "德国": "EUR", "法国": "EUR", "意大利": "EUR", "西班牙": "EUR", "荷兰": "EUR",
    "比利时": "EUR", "爱尔兰": "EUR", "奥地利": "EUR", "葡萄牙": "EUR", "芬兰": "EUR",
    "波兰": "PLN", "瑞典": "SEK",
    "日本": "JPY", "新加坡": "SGD", "阿联酋": "AED", "土耳其": "TRY",
    "墨西哥": "MXN", "巴西": "BRL", "印度": "INR", "沙特": "SAR",
}
_LANG_CURRENCY_MAP = {
    "en-US": "USD", "en-CA": "CAD", "en-AU": "AUD", "en-GB": "GBP", "en-IE": "EUR", "en-SG": "SGD",
    "de-DE": "EUR", "de-AT": "EUR", "fr-FR": "EUR", "fr-BE": "EUR", "it-IT": "EUR",
    "es-ES": "EUR", "nl-NL": "EUR", "es-MX": "MXN", "pt-BR": "BRL",
    "pl-PL": "PLN", "sv-SE": "SEK", "ja-JP": "JPY", "ar-AE": "AED", "tr-TR": "TRY",
}


def _currency_for_site(site: Optional[str], lang_code: Optional[str] = None) -> str:
    """按站点名称优先、语言码兜底返回币种代码（默认 USD）。"""
    s = (site or "").strip()
    if s in _SITE_CURRENCY_MAP:
        return _SITE_CURRENCY_MAP[s]
    lc = (lang_code or "").strip()
    if lc in _LANG_CURRENCY_MAP:
        return _LANG_CURRENCY_MAP[lc]
    low = f"{s} {lc}".lower()
    if "英" in low or "uk" in low or "gb" in low:
        return "GBP"
    if "德" in low or "欧" in low or "de" in low:
        return "EUR"
    return "USD"


def _normalize_store_quantities(items: Optional[List[dict]]) -> Optional[List[dict]]:
    """清洗店铺采购数量数据：[{store, quantity, sku?}]，去掉店铺名为空的项；sku 为可选自动编码"""
    if items is None:
        return None
    result = []
    for it in items:
        if not isinstance(it, dict):
            continue
        store = str(it.get("store") or "").strip()
        if not store:
            continue
        try:
            qty = int(it.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0
        entry = {"store": store, "quantity": max(qty, 0)}
        sku = str(it.get("sku") or "").strip()
        if sku:
            entry["sku"] = sku[:100]
        result.append(entry)
    return result or None


# 与前端 StoreGroupPicker.skuPrefixFromGroupName 保持一致：分组字母 + 国家中文 -> SKU 前缀
# 北美洲（美/加）与大洋洲（澳）统一使用 USA 开头，其余仍为 UK / EU
_SKU_GROUP_COUNTRY = {"美": "USA", "英": "UK", "欧": "EU", "加": "USA", "澳": "USA"}
_SKU_START_SEQ = 2000


def _sku_prefix_from_group_name(name: Optional[str]) -> str:
    g = (name or "").strip()
    m = re.match(r"^([A-Z])\s*([美英欧加澳])$", g)
    if m:
        return f"{_SKU_GROUP_COUNTRY[m.group(2)]}-{m.group(1)}"
    # 沃尔玛分组（如 沃尔玛G）：北美美国站点，统一 USA 开头
    wm = re.match(r"^沃尔玛\s*([A-Z])$", g)
    if wm:
        return f"USA-{wm.group(1)}"
    return ""


def _fallback_group_platform_lang(name: Optional[str]) -> Optional[dict]:
    """店铺分组/名称在 stores 表中解析不到具体店铺时的平台与语言兜底。

    - 沃尔玛X：walmart + 美国站（美式英语）
    - 标准分组 字母+美/英/欧/加/澳：amazon + 对应国家站点语言
      （北美/大洋洲统一 USA 前缀，但翻译语言仍按站点：美 en-US、加 en-CA、澳 en-AU、英 en-GB、欧 de-DE）
    """
    g = (name or "").strip()
    if re.match(r"^沃尔玛\s*[A-Z]$", g):
        return {"platform": "walmart", "site": "美国", "lang_code": "en-US", "lang_label": "美式英语", "english": True}
    m = re.match(r"^([A-Z])\s*([美英欧加澳])$", g)
    if not m:
        return None
    suffix = m.group(2)
    mapping = {
        "美": ("美国", "en-US", "美式英语", True),
        "加": ("加拿大", "en-CA", "英语（加拿大）", True),
        "澳": ("澳大利亚", "en-AU", "英语（澳大利亚）", True),
        "英": ("英国", "en-GB", "英式英语", True),
        "欧": ("德国", "de-DE", "德语（德国）", False),
    }
    site, code, label, english = mapping[suffix]
    return {"platform": "amazon", "site": site, "lang_code": code, "lang_label": label, "english": english}


def _fill_auto_skus(rows: Optional[List[dict]]) -> Optional[List[dict]]:
    """按「国家缩写-分组字母-序号(2000起)」为未填写 SKU 的店铺行自动补全 SKU。

    与添加新品页前端 StoreSkuCell 规则一致；沃尔玛/TSA/海外仓等非标准分组不自动编号。
    已有 sku 的行保持不变（允许手动修改）。
    """
    if not rows:
        return rows
    counters: dict = {}
    for r in rows:
        if not isinstance(r, dict) or r.get("sku"):
            continue
        prefix = _sku_prefix_from_group_name(r.get("store"))
        if not prefix:
            continue
        seq = counters.get(prefix, _SKU_START_SEQ)
        r["sku"] = f"{prefix}-{seq}"
        counters[prefix] = seq + 1
    return rows


def _merge_store_id_json(raw, extra_ids) -> list:
    """合并 platform_products.store_id（JSON 数字数组）与新增店铺ID，去重保序"""
    merged: list = []
    try:
        cur = json.loads(raw) if isinstance(raw, str) else (raw or [])
        if isinstance(cur, (list, tuple)):
            merged = [int(x) for x in cur]
        elif cur is not None:
            merged = [int(cur)]
    except Exception:
        merged = []
    merged.extend(int(x) for x in (extra_ids or []))
    return list(dict.fromkeys(merged))


def _ensure_parent_codes(
    db: Session,
    tenant_id: int,
    payloads: List["ProductDevelopmentPayload"],
    allow_title_only: bool = True,
) -> None:
    """按新品卡分配/透传父体编码（与产品管理「填入最新」同一 BXHS-FT-000xx 编码体系）。

    - 用户在标题旁父体编码下拉中显式选择/输入的编码（含历史非标准码如 bxhs-ft-01）原样沿用，
      同一张卡（同一 parent_group_key）的所有变体共享该编码，从而在产品管理中合并到同一父体；
    - 未显式填写但携带 parent_group_key 的卡片（添加新品页仅「含变体」的卡才带分组键），
      按卡顺序分配下一个最新序号，同卡多条变体共享；
    - allow_title_only=True 时，无 parent_group_key 但有 parent_title 的旧调用（如选品联动、
      PUT 编辑）保持旧行为：分配新码；批量新品提交传 False，确保无变体卡不会被自动分配；
    - 父体/标题/分组键均无的调用方不分配，避免污染其他入口创建的产品。
    直接就地改写 payload。"""
    prefix = "BXHS-FT-"
    row = db.execute(text("""
        SELECT parent_code FROM products
        WHERE tenant_id = :tid AND BINARY parent_code REGEXP '^BXHS-FT-[0-9]{5}$'
        ORDER BY CAST(SUBSTRING(parent_code, :pl) AS UNSIGNED) DESC
        LIMIT 1
    """), {"tid": tenant_id, "pl": len(prefix) + 1}).fetchone()
    next_num = 1
    if row and row[0]:
        digits = "".join(ch for ch in str(row[0])[len(prefix):] if ch.isdigit())
        if digits:
            next_num = int(digits) + 1

    # 先规范化标题/编码，并收集每个分组内用户显式指定的编码
    group_explicit: dict = {}
    for p in payloads:
        p.parent_title = (getattr(p, "parent_title", None) or "").strip()[:500] or None
        pc = (getattr(p, "parent_code", None) or "").strip()[:100]
        p.parent_code = pc or None
        gk = (getattr(p, "parent_group_key", None) or "").strip()
        if gk:
            if gk not in group_explicit:
                group_explicit[gk] = None
            if p.parent_code and not group_explicit[gk]:
                group_explicit[gk] = p.parent_code

    group_assigned: dict = {}

    def _alloc() -> str:
        nonlocal next_num
        code = f"{prefix}{next_num:05d}"
        next_num += 1
        return code

    for p in payloads:
        if p.parent_code:
            continue
        gk = (getattr(p, "parent_group_key", None) or "").strip()
        if gk:
            explicit = group_explicit.get(gk)
            if explicit:
                # 同卡其他变体已带显式编码（正常前端会给每条都传，这里兜底）
                p.parent_code = explicit
            else:
                if gk not in group_assigned:
                    group_assigned[gk] = _alloc()
                p.parent_code = group_assigned[gk]
        elif allow_title_only and p.parent_title:
            # 兼容旧入口：无分组键但有父标题的单条提交（批量新品页已关闭此兜底，
            # 无变体卡即使填了父标题也不自动生成父体编码）
            p.parent_code = _alloc()


def _sync_product_parent(
    db: Session,
    tenant_id: int,
    product_code: Optional[str],
    parent_title: Optional[str],
    parent_code: Optional[str],
    color: Optional[str] = None,
) -> None:
    """把新品卡的父标题/父体编码/颜色同步到产品管理 products，使同卡变体在产品管理中归属同一父体。
    显式指定已有父体编码但未填父标题时，回填该父体已有的父标题（合并做变体口径一致）。
    不阻塞主流程：任何异常仅记录日志。"""
    if not product_code:
        return
    title = (parent_title or "").strip()[:500]
    code = (parent_code or "").strip()[:100]
    clr = (color or "").strip()[:100]
    if not title and not code and not clr:
        return
    try:
        prow = db.execute(text(
            "SELECT id FROM products WHERE product_code = :code AND tenant_id = :tid AND deleted_at IS NULL LIMIT 1"
        ), {"code": product_code, "tid": tenant_id}).fetchone()
        if not prow:
            return
        # 合并到已有父体：未显式给父标题时沿用该父体编码下已有的父标题
        if code and not title:
            trow = db.execute(text("""
                SELECT parent_title FROM products
                WHERE tenant_id = :tid AND parent_code = :pc AND deleted_at IS NULL
                  AND parent_title IS NOT NULL AND TRIM(parent_title) <> ''
                ORDER BY updated_at DESC LIMIT 1
            """), {"tid": tenant_id, "pc": code}).fetchone()
            if trow and trow[0]:
                title = str(trow[0]).strip()[:500]
        sets, params = [], {"pid": prow[0]}
        if title:
            sets.append("parent_title = :pt")
            params["pt"] = title
        if code:
            sets.append("parent_code = :pc")
            params["pc"] = code
        if clr:
            sets.append("color = :color")
            params["color"] = clr
        if sets:
            db.execute(text(f"UPDATE products SET {', '.join(sets)} WHERE id = :pid"), params)
        logger.info(f"产品 {product_code} 已同步父标题/父体编码/颜色: {code or '(无编码)'} / {clr or '(无颜色)'}")
    except Exception as e:
        logger.warning(f"同步父标题/父体编码/颜色失败（不阻塞新品创建）: {e}")


def _normalize_has_variant(value: Optional[str]) -> str:
    """是否有变体：仅允许「有变体」，其余（含空值/历史数据）统一为「无变体」"""
    return "有变体" if str(value or "").strip() == "有变体" else "无变体"


def _generate_record_id(db: Session) -> str:
    """生成 Feishu 风格的记录 ID（rec + 8 位随机码），确保不与现有副键冲突"""
    while True:
        rid = "rec" + "".join(random.choices(string.ascii_letters + string.digits, k=8))
        if not _get_by_record_id(db, rid):
            return rid


def _get_by_record_id(db: Session, record_id: str, tenant_id: Optional[int] = None) -> Optional[AdProductInfo]:
    """按业务副键 record_id 查询单条记录（表主键已改为自增 id）；传入 tenant_id 时做租户隔离"""
    q = db.query(AdProductInfo).filter(AdProductInfo.record_id == record_id)
    if tenant_id:
        q = q.filter(AdProductInfo.tenant_id == tenant_id)
    return q.first()


# ==================== 部门 / 权限 / 通知辅助 ====================

def _is_admin_user(db: Session, user: User) -> bool:
    if not user.role_id:
        return False
    row = db.execute(text("SELECT code FROM roles WHERE id = :rid AND deleted_at IS NULL"), {"rid": user.role_id}).fetchone()
    return bool(row and row[0] == "admin")


def get_user_department_names(db: Session, user: User) -> List[str]:
    rows = db.execute(text("""
        SELECT d.name FROM user_departments ud
        JOIN departments d ON d.id = ud.department_id AND d.deleted_at IS NULL
        WHERE ud.user_id = :uid AND ud.deleted_at IS NULL
    """), {"uid": user.id}).fetchall()
    return [r[0] for r in rows]


def _can_view_all(db: Session, user: User) -> bool:
    """TSA/管理层/采购/仓库/美工 及 admin 可见全部；运营（站点组）按人员过滤"""
    if _is_admin_user(db, user):
        return True
    depts = set(get_user_department_names(db, user))
    return bool(depts & FUNCTIONAL_DEPARTMENTS)


def _apply_visibility_filter(query, db: Session, user: User):
    """租户主副隔离：开发新品数据按 tenant_id 隔离，各账号只能看到本租户数据；
    运营部门再做数据拆分（相关站点负责人员 / 开发人员 包含本人昵称或用户名才可见）"""
    tid = getattr(user, "tenant_id", None)
    if tid:
        query = query.filter(AdProductInfo.tenant_id == tid)
    if _can_view_all(db, user):
        return query
    names = [n for n in {user.nickname or "", user.username or ""} if n]
    if not names:
        return query
    conds = []
    for n in names:
        conds.extend([
            AdProductInfo.site_owners.like(f"%{n}%"),
            AdProductInfo.developer.like(f"%{n}%"),
        ])
    return query.filter(or_(*conds))


def _next_product_code(db: Session, tenant_id: int) -> str:
    """生成下一个成品产品编码 BXHS-CP-#####"""
    prefix = "BXHS-CP-"
    # 不过滤 deleted_at：products.product_code 唯一键包含历史已删除行，否则会生成重复编码
    row = db.execute(text("""
        SELECT product_code FROM products
        WHERE tenant_id = :tid AND product_code LIKE :pat
        ORDER BY CAST(SUBSTRING(product_code, :pl) AS UNSIGNED) DESC
        LIMIT 1
    """), {"tid": tenant_id, "pat": f"{prefix}%", "pl": len(prefix) + 1}).fetchone()
    next_num = 1
    if row and row[0]:
        digits = "".join(ch for ch in str(row[0])[len(prefix):] if ch.isdigit())
        if digits:
            next_num = int(digits) + 1
    return f"{prefix}{next_num:05d}"


def _match_or_create_product_code(db: Session, tenant_id: int, item: AdProductInfo) -> Optional[str]:
    """根据中文产品名称与产品库（products.name）匹配产品编码；
    未匹配到时自动在产品管理新增一个成品商品（类型=finished，产品名称=产品中文名）"""
    name = (item.product_name_zh or "").strip()
    if name:
        row = db.execute(text(
            "SELECT product_code FROM products WHERE tenant_id = :tid AND name = :name AND deleted_at IS NULL ORDER BY id LIMIT 1"
        ), {"tid": tenant_id, "name": name}).fetchone()
        if row and row[0]:
            return row[0]
        row = db.execute(text(
            "SELECT product_code FROM products WHERE tenant_id = :tid AND name LIKE :kw AND deleted_at IS NULL ORDER BY id LIMIT 1"
        ), {"tid": tenant_id, "kw": f"%{name}%"}).fetchone()
        if row and row[0]:
            return row[0]
        # 未匹配到：自动创建成品商品（产品图片待美工图片审核通过后回传）
        try:
            code = _next_product_code(db, tenant_id)
            db.execute(text("""
                INSERT INTO products (tenant_id, product_code, name, name_en, product_type, product_attribute,
                                      category, purchase_price, status, is_robot_monitored, no_accessory, local_quantity,
                                      auto_media_enabled)
                VALUES (:tid, :code, :name, :name_en, 'finished', 'general',
                        :category, :price, 'active', 1, 0, 0, 1)
            """), {
                "tid": tenant_id, "code": code, "name": name,
                "name_en": (item.title_en or "").strip()[:255] or None,
                "category": (item.category or "").strip()[:100] or None,
                "price": item.purchase_cost,
            })
            logger.info(f"新品「{name}」未匹配到产品库，已自动创建成品商品 {code}")
            return code
        except Exception as e:
            logger.warning(f"自动创建成品商品失败（不阻塞新品创建）: {e}")
            return None
    return None


def _sync_product_stores(db: Session, tenant_id: int, product_code: Optional[str], item: AdProductInfo) -> None:
    """新品创建/编辑后，将填写的店铺分组解析为具体店铺，自动建立产品-店铺绑定（写入 platform_products）。

    分组口径与 _plan_listing_translations 保持一致：按 (平台, SKU, 站点语言) 拆行，同一语言的多个店铺
    合并到一行（store_id 为 JSON 数字数组）；站点为空或未配置语言映射的店铺退回旧的 (平台, SKU)
    无语言合并行。同时收敛本次保存范围内的旧版「跨语言集合行」：已被语言行承载的店铺从旧行移除，
    旧行店铺被清空且不含任何文案/扩展数据时软删除，避免产品管理里集合行与语言拆分行并存。
    不阻塞主流程：任何异常仅记录日志。"""
    if not product_code:
        return
    try:
        # 1) 解析店铺行：(店铺/分组名, sku)；related_store 中的名称没有 SKU，走无 SKU 维度
        sku_entries: list = []
        plain_names: set = set()
        if item.store_quantity_json:
            try:
                for sq in json.loads(item.store_quantity_json):
                    sq = sq or {}
                    name = str(sq.get("store") or "").strip()
                    if not name:
                        continue
                    sku = str(sq.get("sku") or "").strip()
                    if sku:
                        sku_entries.append((name, sku[:100]))
                    else:
                        plain_names.add(name)
            except Exception:
                pass
        sku_names = {n for n, _ in sku_entries}
        for part in re.split(r"[,，、]", item.related_store or ""):
            name = part.strip()
            # 已按 SKU 维度绑定的店铺/分组不再重复建无 SKU 绑定行
            if name and name not in sku_names:
                plain_names.add(name)

        # 统一成 (名称, sku|None) 目标列表
        targets: List[tuple] = [(n, sku) for n, sku in sku_entries]
        for n in plain_names:
            targets.append((n, None))
        if not targets:
            return

        # 2) 定位产品
        prow = db.execute(text(
            "SELECT id FROM products WHERE product_code = :code AND tenant_id = :tid AND deleted_at IS NULL LIMIT 1"
        ), {"code": product_code, "tid": tenant_id}).fetchone()
        if not prow:
            return
        product_id = prow[0]

        # 3) 名称 -> 具体店铺（含站点语言），按 (平台, SKU, 语言) 分组；
        #    无语言映射的店铺进 plain_groups，沿用旧的跨站点合并逻辑
        all_names = sorted({n for n, _ in targets})
        resolved = resolve_named_stores(db, tenant_id, all_names)
        # 开发机器人售价回传平台商品行：数值写 price，币种按站点/语言推导
        selling_price_num = _parse_price_number(getattr(item, "selling_price", None))
        lang_groups: dict = {}
        plain_groups: dict = {}
        covered_by_lang: dict = {}
        for name, sku in targets:
            sku_key = sku or ""
            matched_store = False
            for st in resolved.get(name, []):
                platform = (st.get("platform") or "").strip()
                if not platform:
                    continue
                matched_store = True
                sid = int(st["id"])
                lang_code = (st.get("lang_code") or "").strip()
                if lang_code:
                    g = lang_groups.setdefault((platform, sku_key, lang_code), {
                        "sids": set(),
                        "site": st.get("site") or "",
                        "lang_label": st.get("lang_label") or lang_code,
                        "currency": _currency_for_site(st.get("site"), lang_code),
                    })
                    g["sids"].add(sid)
                    covered_by_lang.setdefault((platform, sku_key), set()).add(sid)
                else:
                    plain_groups.setdefault((platform, sku_key), {"sids": set()})["sids"].add(sid)
            if not matched_store:
                # 分组下暂无具体店铺（旧标准分组/分组调整后）：按分组规则兜底建平台语言行，保证 SKU 与 Listing 可回传
                fb = _fallback_group_platform_lang(name)
                if fb:
                    g = lang_groups.setdefault((fb["platform"], sku_key, fb["lang_code"]), {
                        "sids": set(),
                        "site": fb["site"],
                        "lang_label": fb["lang_label"],
                        "currency": _currency_for_site(fb["site"], fb["lang_code"]),
                    })

        def _scope_rows(platform: str, sku_key: str):
            """同 (产品, 平台, SKU) 维度的全部未删行（含语言行与旧合并行），语言区分在 Python 侧做。"""
            cols = ("id, store_id, extra_data, title, title_en, highlight, "
                    "bullet_points, description, keywords")
            if sku_key:
                return db.execute(text(f"""
                    SELECT {cols} FROM platform_products
                    WHERE product_id = :pid AND platform = :pf AND sku = :sku
                      AND tenant_id = :tid AND deleted_at IS NULL
                    ORDER BY id
                """), {"pid": product_id, "pf": platform, "sku": sku_key, "tid": tenant_id}).fetchall()
            return db.execute(text(f"""
                SELECT {cols} FROM platform_products
                WHERE product_id = :pid AND platform = :pf AND tenant_id = :tid
                  AND deleted_at IS NULL AND (sku IS NULL OR sku = '')
                ORDER BY id
            """), {"pid": product_id, "pf": platform, "tid": tenant_id}).fetchall()

        def _parse_extra(raw) -> dict:
            try:
                data = json.loads(raw) if isinstance(raw, str) else (raw or {})
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

        def _parse_sids(raw) -> list:
            try:
                data = json.loads(raw) if isinstance(raw, str) else (raw or [])
                return [int(x) for x in data] if isinstance(data, (list, tuple)) else []
            except Exception:
                return []

        # 4) 语言维度行 upsert：与 _plan_listing_translations 共享 extra_data.lang 身份；
        #    已存在（含翻译规划器/历史同步创建）则只合并店铺并补齐语言元数据，保留译文/锁定状态
        for (platform, sku_key, lang_code), g in lang_groups.items():
            sids = sorted(g["sids"])
            existed = None
            for row in _scope_rows(platform, sku_key):
                if _parse_extra(row[2]).get("lang") == lang_code:
                    existed = row
                    break
            if existed:
                pp_id, store_raw, extra_raw = existed[0], existed[1], existed[2]
                extra = _parse_extra(extra_raw)
                merged_sids = _merge_store_id_json(store_raw, sids)
                extra.update({
                    "lang": lang_code,
                    "lang_label": g["lang_label"],
                    "site": g["site"],
                })
                set_clauses = ["store_id = :sids", "extra_data = :extra", "updated_at = NOW()"]
                params = {
                    "sids": json.dumps(merged_sids),
                    "extra": json.dumps(extra, ensure_ascii=False),
                    "id": pp_id, "tid": tenant_id,
                }
                # 人工锁定行保留人工改过的币种/售价；其余行按开发机器人售价同步
                if selling_price_num is not None and not extra.get("manual_locked"):
                    set_clauses.insert(1, "currency = :currency")
                    set_clauses.insert(2, "price = :price")
                    params["currency"] = g.get("currency") or _currency_for_site(g.get("site"), lang_code)
                    params["price"] = selling_price_num
                db.execute(text(f"""
                    UPDATE platform_products
                    SET {', '.join(set_clauses)}
                    WHERE id = :id AND tenant_id = :tid
                """), params)
            else:
                extra = {
                    "lang": lang_code,
                    "lang_label": g["lang_label"],
                    "site": g["site"],
                    "manual_locked": False,
                    "created_from": "store_sync",
                }
                db.execute(text("""
                    INSERT INTO platform_products
                        (tenant_id, product_id, platform, sku, store_id, currency, price, status, sync_status,
                         extra_data, created_at, updated_at)
                    VALUES
                        (:tid, :pid, :pf, :sku, :sids, :currency, :price, 'active', 'idle', :extra, NOW(), NOW())
                """), {
                    "tid": tenant_id, "pid": product_id, "pf": platform,
                    "sku": sku_key or None, "sids": json.dumps(sids),
                    "currency": g.get("currency") or _currency_for_site(g.get("site"), lang_code),
                    "price": selling_price_num,
                    "extra": json.dumps(extra, ensure_ascii=False),
                })

        # 5) 无语言映射的店铺：保持旧的 (平台, SKU) 合并行（显式跳过带 lang 的语言行）
        for (platform, sku_key), g in plain_groups.items():
            sids = sorted(g["sids"])
            target = None
            for row in _scope_rows(platform, sku_key):
                if not _parse_extra(row[2]).get("lang"):
                    target = row
                    break
            if target:
                merged_sids = _merge_store_id_json(target[1], sids)
                db.execute(text("""
                    UPDATE platform_products SET store_id = :sids, updated_at = NOW()
                    WHERE id = :id AND tenant_id = :tid
                """), {"sids": json.dumps(merged_sids), "id": target[0], "tid": tenant_id})
            else:
                db.execute(text("""
                    INSERT INTO platform_products (tenant_id, product_id, platform, sku, store_id, status, created_at, updated_at)
                    VALUES (:tid, :pid, :pf, :sku, :sids, 'active', NOW(), NOW())
                """), {
                    "tid": tenant_id, "pid": product_id, "pf": platform,
                    "sku": sku_key or None, "sids": json.dumps(sids),
                })

        # 6) 收敛旧版跨语言集合行：本次进入语言组的店铺若仍挂在无语言旧行上，则从旧行移除；
        #    旧行店铺全部迁出后，无任何文案/扩展数据的纯绑定行软删除，有内容的保留并记日志待人工确认
        for (platform, sku_key), covered in covered_by_lang.items():
            for row in _scope_rows(platform, sku_key):
                pp_id, store_raw, extra_raw = row[0], row[1], row[2]
                extra = _parse_extra(extra_raw)
                if extra.get("lang"):
                    continue
                old_sids = _parse_sids(store_raw)
                remain = [sid for sid in old_sids if sid not in covered]
                if len(remain) == len(old_sids):
                    continue
                if remain:
                    db.execute(text("""
                        UPDATE platform_products SET store_id = :sids, updated_at = NOW()
                        WHERE id = :id AND tenant_id = :tid
                    """), {"sids": json.dumps(remain), "id": pp_id, "tid": tenant_id})
                    continue
                has_content = any(v not in (None, "") for v in row[3:9])
                if has_content or extra:
                    logger.info(
                        f"[店铺同步] 旧集合行 id={pp_id} 的店铺已全部改由语言行承载，但行内含文案/扩展数据，保留待人工确认"
                    )
                    continue
                db.execute(text("""
                    UPDATE platform_products
                    SET deleted_at = NOW(), updated_at = NOW()
                    WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
                """), {"id": pp_id, "tid": tenant_id})
                logger.info(f"[店铺同步] 旧跨语言集合行 id={pp_id} 已被语言拆分行完全覆盖，软删除")

        logger.info(f"新品「{item.product_name_zh}」已同步店铺/SKU绑定到产品管理: {product_code}")
    except Exception as e:
        logger.warning(f"同步新品店铺绑定失败（不阻塞新品创建）: {e}")


# ==================== 保存新品后按店铺站点翻译 Listing 并回传平台信息 ====================

async def _auto_generate_listing_for_item(
    item: AdProductInfo, tenant_id: int, keywords_text: Optional[str] = None
) -> bool:
    """选品联动创建新品后，由开发机器人自动调用 Listing 生成服务补齐 listing_* 内容。

    选品机器人不填写 Listing 内容；此处复用 /listing-generation/generate-from-info 同一套生成逻辑
    （含违禁词库），失败时仅记录警告、不阻塞新品保存（后续仍可人工刷新生成）。
    """
    title = (item.title_en or "").strip()
    keywords = (keywords_text or item.keywords_en or title or "").strip()
    category = (item.category or "").strip()
    seasonality = (item.seasonality or "").strip() or "日常"
    if not title or not keywords or not category:
        logger.warning(
            f"新品「{item.product_name_zh or title or item.record_id}」缺少英文标题/关键词/类目，跳过自动生成 Listing"
        )
        return False
    try:
        from types import SimpleNamespace
        from routers import listing_generation as listing_gen

        payload = listing_gen.ProductInfoPayload(
            title=title,
            keywords=keywords,
            category=category,
            seasonality=seasonality,
            competitors=(item.competitors or "").strip(),
            site="US",
        )
        fake_user = SimpleNamespace(tenant_id=tenant_id, id=0, role_id=None)
        res = await listing_gen.generate_from_info(payload, current_user=fake_user)
        if not res or not res.get("success"):
            logger.warning(
                f"新品「{item.product_name_zh or title}」自动生成 Listing 失败: {(res or {}).get('message')}"
            )
            return False
        data = res.get("data") or {}
        raw_bullets = data.get("bullet_points") or []
        if isinstance(raw_bullets, str):
            raw_bullets = [raw_bullets]
        bullets = "\n".join(str(b).strip() for b in raw_bullets if str(b).strip())
        description = str(data.get("product_description") or "").strip()
        if not bullets or not description:
            logger.warning(
                f"新品「{item.product_name_zh or title}」自动生成 Listing 内容不完整，跳过回填"
            )
            return False
        item.listing_title = title
        item.listing_highlights = str(data.get("item_highlights") or "").strip() or None
        item.listing_bullets = bullets
        item.listing_description = description
        item.listing_search_terms = str(data.get("search_terms") or "").strip() or keywords
        item.listing_updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        hits = data.get("forbidden_hits") or []
        if hits:
            logger.warning(
                f"新品「{item.product_name_zh or title}」自动 Listing 命中违禁词: {', '.join(map(str, hits[:10]))}"
            )
        logger.info(f"新品「{item.product_name_zh or title}」已由开发机器人自动生成 Listing 内容")
        return True
    except Exception as e:
        logger.warning(
            f"新品「{item.product_name_zh or title}」自动生成 Listing 异常（不阻塞新品创建）: {e}"
        )
        return False


def _listing_source_from_item(item: AdProductInfo) -> dict:
    """从新品记录取出英文 Listing 五段作为翻译源（与添加页 ListingPanel 字段一致）。"""
    return {
        "title": (getattr(item, "listing_title", None) or "").strip(),
        "highlights": (getattr(item, "listing_highlights", None) or "").strip(),
        "bullets": (getattr(item, "listing_bullets", None) or "").strip(),
        "description": (getattr(item, "listing_description", None) or "").strip(),
        "search_terms": (getattr(item, "listing_search_terms", None) or "").strip(),
    }


def _listing_source_hash(src: dict) -> str:
    raw = json.dumps(src, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _plan_listing_translations(db: Session, tenant_id: int, product_code: Optional[str], item: AdProductInfo) -> List[int]:
    """按本次选择的店铺/站点规划语言维度的 platform_products 翻译行（同事务写入 pending 占位行）。

    - 店铺行来自 store_quantity_json（[{store,quantity,sku?}]）与 related_store（无 SKU 旧口径）；
    - 店铺分组展开为具体店铺，按 (平台, SKU, 语言) 分组，同语言店铺合并到一行 store_id；
    - 已存在的语言行：人工锁定(manual_locked)跳过；源 hash 未变且已成功的跳过 AI；否则置 pending 重新翻译；
    - 返回需要后台翻译的 platform_products.id 列表。任何异常不阻塞新品保存。
    """
    pp_ids: List[int] = []
    if not product_code:
        return pp_ids
    src = _listing_source_from_item(item)
    if not any(src.values()):
        return pp_ids

    # 1) 收集 (店铺/分组名, sku) 目标
    targets: List[tuple] = []
    seen_targets = set()

    def _add_target(name: str, sku: Optional[str]):
        name = (name or "").strip()
        if not name:
            return
        sku = (sku or "").strip() or None
        key = (name, sku or "")
        if key not in seen_targets:
            seen_targets.add(key)
            targets.append((name, sku))

    sq_names = set()
    for sq in _parse_purchase_items(getattr(item, "store_quantity_json", None)):
        if isinstance(sq, dict):
            nm = str(sq.get("store") or "").strip()
            if nm:
                sq_names.add(nm)
            _add_target(nm, str(sq.get("sku") or ""))
    for part in re.split(r"[,，、]", item.related_store or ""):
        part = part.strip()
        # 已在 store_quantity 中（带 SKU）的店铺/分组不重复按无 SKU 规划，避免多建无 SKU 语言行
        if part and part not in sq_names:
            _add_target(part, None)
    if not targets:
        return pp_ids

    # 2) 定位产品
    prow = db.execute(text(
        "SELECT id FROM products WHERE product_code = :code AND tenant_id = :tid AND deleted_at IS NULL LIMIT 1"
    ), {"code": product_code, "tid": tenant_id}).fetchone()
    if not prow:
        return pp_ids
    product_id = prow[0]

    # 3) 名称 -> 具体店铺（含站点语言），按 (平台, SKU, 语言) 分组
    resolved = resolve_named_stores(db, tenant_id, [n for n, _ in targets])
    groups: dict = {}
    for name, sku in targets:
        matched_any = False
        for st in resolved.get(name, []):
            platform = st.get("platform") or ""
            lang_code = st.get("lang_code") or ""
            if not platform or not lang_code:
                if platform and not st.get("supported"):
                    logger.info(f"[Listing翻译] 店铺「{st.get('name')}」站点「{st.get('site')}」暂无语言映射，跳过")
                continue
            matched_any = True
            key = (platform, sku or "", lang_code)
            g = groups.setdefault(key, {
                "sids": set(), "site": st.get("site") or "",
                "lang_label": st.get("lang_label") or lang_code,
                "english": bool(st.get("english")),
                "currency": _currency_for_site(st.get("site"), lang_code),
            })
            g["sids"].add(st["id"])
        if not matched_any:
            # 旧标准分组暂无具体店铺：按分组规则兜底生成平台/语言行，保证翻译规划不落空
            fb = _fallback_group_platform_lang(name)
            if fb:
                key = (fb["platform"], sku or "", fb["lang_code"])
                groups.setdefault(key, {
                    "sids": set(), "site": fb["site"],
                    "lang_label": fb["lang_label"],
                    "english": bool(fb["english"]),
                    "currency": _currency_for_site(fb["site"], fb["lang_code"]),
                })

    if not groups:
        return pp_ids

    source_hash = _listing_source_hash(src)
    # 开发机器人售价回传平台商品行（price 数值 + 站点币种）
    selling_price_num = _parse_price_number(getattr(item, "selling_price", None))

    # 4) 逐组 upsert 语言行
    for (platform, sku_key, lang_code), g in groups.items():
        sids = sorted(g["sids"])
        sku_val = sku_key or None
        try:
            if sku_val:
                candidates = db.execute(text("""
                    SELECT id, store_id, extra_data FROM platform_products
                    WHERE product_id = :pid AND platform = :pf AND sku = :sku
                      AND tenant_id = :tid AND deleted_at IS NULL
                """), {"pid": product_id, "pf": platform, "sku": sku_val, "tid": tenant_id}).fetchall()
            else:
                candidates = db.execute(text("""
                    SELECT id, store_id, extra_data FROM platform_products
                    WHERE product_id = :pid AND platform = :pf AND tenant_id = :tid AND deleted_at IS NULL
                      AND (sku IS NULL OR sku = '')
                """), {"pid": product_id, "pf": platform, "tid": tenant_id}).fetchall()

            existed = None
            for cid, store_raw, extra_raw in candidates:
                try:
                    extra = json.loads(extra_raw) if isinstance(extra_raw, str) else (extra_raw or {})
                except Exception:
                    extra = {}
                if isinstance(extra, dict) and extra.get("lang") == lang_code:
                    existed = (cid, store_raw, extra)
                    break

            if existed:
                pp_id, store_raw, extra = existed
                try:
                    old_sids = json.loads(store_raw) if isinstance(store_raw, str) else (store_raw or [])
                    if not isinstance(old_sids, list):
                        old_sids = []
                except Exception:
                    old_sids = []
                merged_sids = list(dict.fromkeys([int(x) for x in old_sids if x is not None] + sids))

                if isinstance(extra, dict) and extra.get("manual_locked"):
                    # 人工锁定行：仅补店铺绑定，不改动译文/状态
                    db.execute(text(
                        "UPDATE platform_products SET store_id = :sids, updated_at = NOW() WHERE id = :id"
                    ), {"sids": json.dumps(merged_sids), "id": pp_id})
                    continue

                same_source = isinstance(extra, dict) and extra.get("source_hash") == source_hash
                already_success = isinstance(extra, dict) and extra.get("translate_status") == "success"
                extra = extra if isinstance(extra, dict) else {}
                extra.update({
                    "lang": lang_code,
                    "lang_label": g["lang_label"],
                    "site": g["site"],
                    "source_hash": source_hash,
                    "source": src,
                    "translate_status": "success" if (same_source and already_success) else "pending",
                })
                set_clauses = ["store_id = :sids", "extra_data = :extra", "updated_at = NOW()"]
                update_params = {
                    "sids": json.dumps(merged_sids),
                    "extra": json.dumps(extra, ensure_ascii=False),
                    "id": pp_id,
                }
                if selling_price_num is not None:
                    set_clauses.insert(1, "currency = :currency")
                    set_clauses.insert(2, "price = :price")
                    update_params["currency"] = g.get("currency") or _currency_for_site(g.get("site"), lang_code)
                    update_params["price"] = selling_price_num
                db.execute(text(f"""
                    UPDATE platform_products
                    SET {', '.join(set_clauses)}
                    WHERE id = :id
                """), update_params)
                if not (same_source and already_success):
                    if g.get("english"):
                        # 英语站点直接回填英文源文案，无需等待后台任务
                        extra.update({
                            "translate_status": "success",
                            "translated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "error": None,
                        })
                        db.execute(text("""
                            UPDATE platform_products SET
                                title = :title, title_en = :title_en, highlight = :highlight,
                                bullet_points = :bullets, description = :description, keywords = :keywords,
                                extra_data = :extra, updated_at = NOW()
                            WHERE id = :id
                        """), {
                            "title": (src.get("title") or "")[:500] or None,
                            "title_en": (src.get("title") or "")[:500] or None,
                            "highlight": src.get("highlights") or None,
                            "bullets": src.get("bullets") or None,
                            "description": src.get("description") or None,
                            "keywords": (src.get("search_terms") or "")[:1000] or None,
                            "extra": json.dumps(extra, ensure_ascii=False),
                            "id": pp_id,
                        })
                    else:
                        pp_ids.append(pp_id)
            else:
                extra = {
                    "lang": lang_code,
                    "lang_label": g["lang_label"],
                    "site": g["site"],
                    "source_hash": source_hash,
                    "source": src,
                    "translate_status": "pending",
                    "manual_locked": False,
                    "created_from": "development_save",
                }
                cur = db.execute(text("""
                    INSERT INTO platform_products
                        (tenant_id, product_id, platform, sku, store_id, currency, price, status, sync_status,
                         extra_data, created_at, updated_at)
                    VALUES
                        (:tid, :pid, :pf, :sku, :sids, :currency, :price, 'active', 'idle', :extra, NOW(), NOW())
                """), {
                    "tid": tenant_id, "pid": product_id, "pf": platform, "sku": sku_val,
                    "sids": json.dumps(sids),
                    "currency": g.get("currency") or _currency_for_site(g.get("site"), lang_code),
                    "price": selling_price_num,
                    "extra": json.dumps(extra, ensure_ascii=False),
                })
                new_pp_id = int(cur.lastrowid)
                if g.get("english"):
                    extra.update({
                        "translate_status": "success",
                        "translated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "error": None,
                    })
                    db.execute(text("""
                        UPDATE platform_products SET
                            title = :title, title_en = :title_en, highlight = :highlight,
                            bullet_points = :bullets, description = :description, keywords = :keywords,
                            extra_data = :extra, updated_at = NOW()
                        WHERE id = :id
                    """), {
                        "title": (src.get("title") or "")[:500] or None,
                        "title_en": (src.get("title") or "")[:500] or None,
                        "highlight": src.get("highlights") or None,
                        "bullets": src.get("bullets") or None,
                        "description": src.get("description") or None,
                        "keywords": (src.get("search_terms") or "")[:1000] or None,
                        "extra": json.dumps(extra, ensure_ascii=False),
                        "id": new_pp_id,
                    })
                else:
                    pp_ids.append(new_pp_id)
        except Exception as ge:
            logger.warning(f"[Listing翻译] 规划语言行失败 product={product_code} lang={lang_code}: {ge}")
    return pp_ids


def _run_listing_translation_job(tenant_id: int, pp_ids: List[int]) -> None:
    """后台任务：独立 DB 会话逐行翻译并回写；单行失败只标记该行 failed，不影响其他行。"""
    if not pp_ids:
        return
    db = SessionLocal()
    try:
        for pp_id in pp_ids:
            row = db.execute(text("""
                SELECT id, extra_data FROM platform_products
                WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
            """), {"id": pp_id, "tid": tenant_id}).fetchone()
            if not row:
                continue
            try:
                extra = json.loads(row[1]) if isinstance(row[1], str) else (row[1] or {})
            except Exception:
                extra = {}
            if not isinstance(extra, dict):
                extra = {}
            lang = (extra.get("lang") or "").strip()
            label = (extra.get("lang_label") or lang).strip()
            src = extra.get("source") if isinstance(extra.get("source"), dict) else None
            if not lang or not src or not any(str(v or "").strip() for v in src.values()):
                continue
            try:
                if lang.lower().startswith("en-"):
                    # 英语站点直接复用英文源，不消耗 AI 调用
                    translated = {
                        "title": str(src.get("title") or "").strip(),
                        "highlights": str(src.get("highlights") or "").strip(),
                        "bullets": str(src.get("bullets") or "").strip(),
                        "description": str(src.get("description") or "").strip(),
                        "search_terms": str(src.get("search_terms") or "").strip(),
                    }
                else:
                    translated = translate_listing_fields(src, lang, label)
                if not translated or not any(translated.values()):
                    raise RuntimeError("翻译服务返回为空")

                extra.update({
                    "translate_status": "success",
                    "translated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "error": None,
                })
                db.execute(text("""
                    UPDATE platform_products SET
                        title = :title,
                        title_en = :title_en,
                        highlight = :highlight,
                        bullet_points = :bullets,
                        description = :description,
                        keywords = :keywords,
                        extra_data = :extra,
                        updated_at = NOW()
                    WHERE id = :id
                """), {
                    "title": (translated.get("title") or "")[:500] or None,
                    "title_en": (str(src.get("title") or "").strip())[:500] or None,
                    "highlight": translated.get("highlights") or None,
                    "bullets": translated.get("bullets") or None,
                    "description": translated.get("description") or None,
                    "keywords": (translated.get("search_terms") or "")[:1000] or None,
                    "extra": json.dumps(extra, ensure_ascii=False),
                    "id": pp_id,
                })
                db.commit()
            except Exception as e:
                db.rollback()
                logger.warning(f"[Listing翻译] 平台信息行 {pp_id} 翻译失败: {e}")
                try:
                    extra["translate_status"] = "failed"
                    extra["error"] = str(e)[:500]
                    extra["failed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    db.execute(text(
                        "UPDATE platform_products SET extra_data = :extra, updated_at = NOW() WHERE id = :id"
                    ), {"extra": json.dumps(extra, ensure_ascii=False), "id": pp_id})
                    db.commit()
                except Exception:
                    db.rollback()
    finally:
        db.close()


def _sync_designer_images_to_product(db: Session, item: AdProductInfo) -> None:
    """美工图片审核通过后，将产品图片同步到产品管理对应商品的产品图片"""
    import json as _json
    name = (item.product_name_zh or "").strip()
    if not name:
        return
    row = db.execute(text(
        "SELECT id, images, main_image FROM products WHERE tenant_id = :tid AND name = :name AND deleted_at IS NULL ORDER BY id LIMIT 1"
    ), {"tid": item.tenant_id, "name": name}).fetchone()
    if not row:
        row = db.execute(text(
            "SELECT id, images, main_image FROM products WHERE tenant_id = :tid AND name LIKE :kw AND deleted_at IS NULL ORDER BY id LIMIT 1"
        ), {"tid": item.tenant_id, "kw": f"%{name}%"}).fetchone()
    if not row:
        return
    product_id, existing_raw, main_image = row[0], row[1], row[2]
    try:
        existing = _json.loads(existing_raw) if isinstance(existing_raw, str) and existing_raw else []
    except Exception:
        existing = []
    if not isinstance(existing, list):
        existing = []
    designer_images = _blob_to_images(item.designer_image)
    merged = list(existing)
    for img in designer_images:
        if img and img not in merged:
            merged.append(img)
    if not merged:
        return
    db.execute(text("UPDATE products SET images = :imgs, main_image = COALESCE(main_image, :main) WHERE id = :pid"),
               {"imgs": _json.dumps(merged), "main": (merged[0] if not main_image else None), "pid": product_id})


def _notify_department_users(db: Session, tenant_id: int, dept_name: str, title: str, content: str, link: str, ntype: str = "development"):
    """给某部门全部在职成员发送站内通知（KPI 消息提醒）"""
    try:
        rows = db.execute(text("""
            SELECT ud.user_id FROM user_departments ud
            JOIN departments d ON d.id = ud.department_id AND d.deleted_at IS NULL
            JOIN users u ON u.id = ud.user_id AND u.deleted_at IS NULL AND u.status = 'active'
            WHERE d.tenant_id = :tid AND d.name = :dept AND ud.deleted_at IS NULL
        """), {"tid": tenant_id, "dept": dept_name}).fetchall()
        for (uid,) in rows:
            db.execute(text("""
                INSERT INTO notifications (tenant_id, user_id, type, title, content, link, created_at, updated_at)
                VALUES (:tid, :uid, :ntype, :title, :content, :link, NOW(), NOW())
            """), {"tid": tenant_id, "uid": uid, "ntype": ntype, "title": title, "content": content, "link": link})
    except Exception as e:
        logger.warning(f"发送部门通知失败（不阻塞主流程）: {e}")


def _notify_new_product(db: Session, tenant_id: int, item: AdProductInfo):
    """新品创建后按部门推送 KPI 消息：采购填单价 / 仓库传六面图+备注 / 美工传产品图"""
    name = item.product_name_zh or item.title_en or item.record_id
    link = f"/development?record={item.record_id}"
    _notify_department_users(
        db, tenant_id, "采购部",
        "新品采购单价填写提醒",
        f"新品「{name}」已创建，请填写采购单价并确认是否采购。",
        f"{link}&tab=purchase",
    )
    _notify_department_users(
        db, tenant_id, "仓库部",
        "新品六面图上传提醒",
        f"新品「{name}」已创建，请在添加新品页上传六面图并填写仓库备注。",
        f"/development/new?record={item.record_id}&tab=warehouse",
    )
    _notify_department_users(
        db, tenant_id, "美工部",
        "新品产品图片上传提醒",
        f"新品「{name}」已创建，请上传产品图片。",
        f"{link}&tab=designer",
    )


def _product_sku_asin_map(db: Session, tenant_id: int, items: List[AdProductInfo]) -> dict:
    """批量查询产品库平台商品：按产品编码优先、中文名兜底，
    返回 {产品编码或中文名: [{store, sku, asin}, ...]}（含店铺对应）"""
    codes = {i.product_code for i in items if i.product_code}
    names = {i.product_name_zh for i in items if i.product_name_zh}
    mapping: dict = {}
    if not codes and not names:
        return mapping
    rows = db.execute(text(
        "SELECT p.product_code AS pcode, p.name AS pname, s.name AS store_name, pp.sku, pp.asin "
        "FROM products p "
        "JOIN platform_products pp ON pp.product_id = p.id AND pp.deleted_at IS NULL AND pp.tenant_id = p.tenant_id "
        "LEFT JOIN stores s ON JSON_CONTAINS(pp.store_id, CAST(s.id AS CHAR)) AND s.deleted_at IS NULL "
        "WHERE p.tenant_id = :tid AND p.deleted_at IS NULL "
        "AND ((p.product_code != '' AND p.product_code IN :codes) OR (p.name != '' AND p.name IN :names)) "
        "ORDER BY p.id, pp.id"
    ).bindparams(tid=tenant_id)
     .bindparams(bindparam("codes", expanding=True, value=list(codes) or ["__none__"]))
     .bindparams(bindparam("names", expanding=True, value=list(names) or ["__none__"])),
     {"codes": list(codes) or ["__none__"], "names": list(names) or ["__none__"]}).fetchall()
    for pcode, pname, store_name, sku, asin in rows:
        entry = {"store": store_name, "sku": sku, "asin": asin}
        for key in (pcode, pname):
            if not key:
                continue
            lst = mapping.setdefault(key, [])
            if entry not in lst:
                lst.append(entry)
    return mapping


def _serialize(item: AdProductInfo, platform_items: Optional[List[dict]] = None) -> dict:
    return {
        "record_id": item.record_id,
        "title": item.title_en,
        "keywords": item.keywords_en,
        "product_name_zh": item.product_name_zh,
        "purchase_images": _blob_to_images(item.purchase_images),
        "category": item.category,
        "developer": item.developer,
        "urgency": item.urgency,
        "color": item.color,
        "has_variant": _normalize_has_variant(item.has_variant),
        "seasonality": item.seasonality,
        "competitors": item.competitors,
        "purchase_price": item.purchase_cost,
        "selling_price": item.selling_price,
        "purchased": item.purchased or "未采购",
        "purchase_note": item.purchase_note,
        "product_code": item.product_code,
        "platform_items": platform_items or [],
        "site_owners": item.site_owners,
        "related_store": item.related_store,
        "purchase_links": [l for l in str(item.purchase_links or "").split("\n") if l.strip()] or None,
        "purchase_info": item.purchase_info,
        "purchase_items": _parse_purchase_items(item.purchase_items_json),
        "store_quantities": _parse_purchase_items(item.store_quantity_json),
        "warehouse_note": item.warehouse_note,
        "feishu_record_id": item.feishu_record_id,
        "six_face_images": _blob_to_images(item.six_face_image),
        "size_images": _blob_to_images(item.size_image),
        "flat_images": _blob_to_images(item.flat_image),
        "designer_images": _blob_to_images(item.designer_image),
        "designer_complete_date": item.designer_complete_date,
        "image_review": item.image_review,
        "de_keywords": item.de_keywords,
        "en_keywords": item.en_keywords,
        "au_keywords": item.au_keywords,
        "development_date": item.purchase_date,
        "doc_name": item.doc_name,
        "doc_link": item.doc_link,
        # 新品 Listing 创作内容
        "listing_title": item.listing_title,
        "listing_highlights": item.listing_highlights,
        "listing_bullets": item.listing_bullets,
        "listing_description": item.listing_description,
        "listing_search_terms": item.listing_search_terms,
        "listing_updated_at": item.listing_updated_at,
    }


@router.get("/projects")
async def list_projects(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(12, ge=1, le=100, description="每页数量"),
    search: Optional[str] = Query(None, description="搜索英文标题/关键词/中文名称/类目"),
    category: Optional[str] = Query(None, description="类目筛选"),
    urgency: Optional[str] = Query(None, description="紧急程度筛选"),
    seasonality: Optional[str] = Query(None, description="季节性筛选"),
    developer: Optional[str] = Query(None, description="开发人员筛选"),
    date: Optional[str] = Query(None, description="日期筛选（YYYY-MM-DD）"),
    date_start: Optional[str] = Query(None, description="日期范围开始（YYYY-MM-DD）"),
    date_end: Optional[str] = Query(None, description="日期范围结束（YYYY-MM-DD）"),
    status: Optional[str] = Query(None, description="状态筛选: purchase/six_face/designer/review/review_rejected/reviewed/not_ordered/purchased"),
    missing: Optional[str] = Query(None, description="信息缺失筛选：字段 key，筛选出该字段为空的记录"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """分页查询开发新品记录（按部门做数据可见性拆分）"""
    try:
        query = db.query(AdProductInfo)
        if search and search.strip():
            # 搜索范围：产品中文名 + 平台商品的 ASIN/SKU（ad_product_info.product_code → products → platform_products）
            kw = f"%{search.strip()}%"
            sub = text(
                "SELECT p.product_code FROM products p "
                "JOIN platform_products pp ON pp.product_id = p.id AND pp.deleted_at IS NULL AND pp.tenant_id = p.tenant_id "
                "WHERE p.deleted_at IS NULL AND (pp.asin LIKE :kw OR pp.sku LIKE :kw) AND p.product_code != ''"
            )
            query = query.filter(
                or_(
                    AdProductInfo.product_name_zh.like(kw),
                    AdProductInfo.product_code.in_(sub),
                )
            )
            query = query.params(kw=kw)
        if category:
            query = query.filter(AdProductInfo.category == category)
        if urgency:
            query = query.filter(AdProductInfo.urgency == urgency)
        if seasonality:
            # 季节性字段是逗号分隔多值，包含该选项即命中
            query = query.filter(AdProductInfo.seasonality.contains(seasonality, autoescape=True))
        if developer:
            query = query.filter(AdProductInfo.developer == developer)
        if date:
            # 日期范围筛选：支持 date=YYYY-MM-DD 或 date_start/date_end
            if date_start or date_end:
                if date_start:
                    query = query.filter(AdProductInfo.purchase_date >= date_start)
                if date_end:
                    query = query.filter(AdProductInfo.purchase_date <= date_end)
            else:
                query = query.filter(AdProductInfo.purchase_date == date)
        # 状态筛选：支持逗号分隔多选，多选之间取并集（OR）
        def _status_cond(s: str):
            if s == "purchase":
                return AdProductInfo.purchase_cost.is_(None)
            if s == "six_face":
                return AdProductInfo.six_face_image.is_(None)
            if s == "six_face_uploaded":
                # 已上传六面图：六面图字段非空
                return and_(AdProductInfo.six_face_image.isnot(None), AdProductInfo.six_face_image != "")
            if s == "designer":
                return AdProductInfo.designer_image.is_(None)
            if s == "review":
                return and_(
                    AdProductInfo.designer_image.isnot(None),
                    or_(AdProductInfo.image_review.is_(None), AdProductInfo.image_review == ""),
                )
            if s == "review_rejected":
                # 美工未通过：已上传产品图片但审核结果包含「不通过」
                return and_(
                    AdProductInfo.designer_image.isnot(None),
                    AdProductInfo.image_review.like("%不通过%"),
                )
            if s == "not_ordered":
                # 待生成采购单：尚未生成采购单（也未被采购流程标记为已采购）
                return or_(AdProductInfo.purchased.is_(None), AdProductInfo.purchased == "", AdProductInfo.purchased == "未采购")
            if s == "reviewed":
                # 图片已审核：已上传产品图且审核通过（含「通过」且不含「不通过」）
                return and_(
                    AdProductInfo.designer_image.isnot(None),
                    AdProductInfo.image_review.like("%通过%"),
                    AdProductInfo.image_review.notlike("%不通过%"),
                )
            if s == "purchased":
                # 产品已采购：采购流程已标记为已采购
                return AdProductInfo.purchased == "已采购"
            return None

        if status:
            conds = [c for c in (_status_cond(s.strip()) for s in status.split(",")) if c is not None]
            if conds:
                query = query.filter(or_(*conds))
        # 信息缺失筛选：指定字段为空的记录（支持逗号分隔多选，任一字段缺失即命中）
        _MISSING_FIELD_FILTERS = {
            "title": AdProductInfo.title_en,
            "product_name_zh": AdProductInfo.product_name_zh,
            "category": AdProductInfo.category,
            "keywords": AdProductInfo.keywords_en,
            "purchase_price": AdProductInfo.purchase_cost,
            "related_store": AdProductInfo.related_store,
            "purchase_links": AdProductInfo.purchase_links,
            "purchase_items": AdProductInfo.purchase_items_json,
            "warehouse_note": AdProductInfo.warehouse_note,
            "site_owners": AdProductInfo.site_owners,
            "competitors": AdProductInfo.competitors,
            "de_keywords": AdProductInfo.de_keywords,
            "en_keywords": AdProductInfo.en_keywords,
            "au_keywords": AdProductInfo.au_keywords,
        }
        if missing:
            m_conds = []
            for m in (x.strip() for x in missing.split(",")):
                col = _MISSING_FIELD_FILTERS.get(m)
                if col is not None:
                    m_conds.append(or_(col.is_(None), col == ""))
            if m_conds:
                query = query.filter(or_(*m_conds))
        query = _apply_visibility_filter(query, db, current_user)
        total = query.count()
        items = (
            query.order_by(AdProductInfo.purchase_date.desc(), AdProductInfo.record_id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        # 批量匹配产品库平台商品（店铺 + SKU/ASIN，编码优先，中文名兜底）
        tenant_id = getattr(current_user, "tenant_id", 1) or 1
        sku_asin_map = _product_sku_asin_map(db, tenant_id, items)

        def _ser(i: AdProductInfo) -> dict:
            return _serialize(i, sku_asin_map.get(i.product_code or i.product_name_zh or "", []))

        return {
            "success": True,
            "data": {
                "items": [_ser(i) for i in items],
                "total": total,
                "page": page,
                "page_size": page_size,
            },
        }
    except Exception as e:
        logger.error(f"查询开发新品列表失败: {e}")
        raise HTTPException(status_code=500, detail=f"查询开发新品列表失败: {str(e)}")


def _create_one(db: Session, tenant_id: int, payload: ProductDevelopmentPayload) -> AdProductInfo:
    items = _normalize_purchase_items(payload.purchase_items)
    item = AdProductInfo(
        record_id=_generate_record_id(db),
        title_en=payload.title,
        keywords_en=_merge_keywords(payload),
        en_keywords=payload.en_keywords,
        au_keywords=payload.au_keywords,
        product_name_zh=payload.product_name_zh,
        purchase_images=_images_to_blob(payload.reference_images),
        category=payload.category,
        developer=payload.developer,
        urgency=payload.urgency,
        color=(payload.color or "").strip()[:100] or None,
        has_variant=_normalize_has_variant(payload.has_variant),
        seasonality=payload.seasonality,
        competitors=payload.competitors,
        purchase_cost=payload.purchase_price,
        selling_price=_format_selling_price(payload.selling_price) if payload.selling_price is not None else None,
        purchased="已采购" if payload.purchase_price else "未采购",
        product_code=None,
        site_owners=payload.site_owners,
        related_store=payload.related_store,
        purchase_links="\n".join([l.strip() for l in (payload.purchase_links or []) if l and l.strip()]) or None,
        purchase_info=(payload.purchase_info or "").strip() or None,
        purchase_items_json=json.dumps(items, ensure_ascii=False) if items else None,
        store_quantity_json=json.dumps(sqs, ensure_ascii=False)
        if (sqs := _fill_auto_skus(_normalize_store_quantities(payload.store_quantities))) else None,
        warehouse_note=payload.warehouse_note,
        de_keywords=payload.de_keywords,
        purchase_date=payload.development_date,
        listing_title=payload.listing_title,
        listing_highlights=payload.listing_highlights,
        listing_bullets=payload.listing_bullets,
        listing_description=payload.listing_description,
        listing_search_terms=payload.listing_search_terms,
        listing_updated_at=payload.listing_updated_at,
    )
    db.add(item)
    db.flush()
    # 生成/手填 Listing 内容时走完整产品管理建档链路；选品审批联动入口（selection_id）
    # 即使 Listing 尚未生成也需创建/匹配产品并同步店铺/SKU，否则审批联动会再建重复产品且新品无编码。
    has_listing = bool(
        (payload.listing_title or "").strip()
        or (payload.listing_highlights or "").strip()
        or (payload.listing_bullets or "").strip()
        or (payload.listing_description or "").strip()
        or (payload.listing_search_terms or "").strip()
    )
    allow_product_create = has_listing or bool(getattr(payload, "selection_id", None))
    item._translation_pp_ids = []
    if allow_product_create:
        # 根据中文产品名称与现有商品匹配产品编码，未匹配到则生成新编码
        item.product_code = _match_or_create_product_code(db, tenant_id, item)
        # 同步卡级父标题/共享父体编码到产品管理（同卡变体在产品管理中归属同一父体）
        _sync_product_parent(db, tenant_id, item.product_code, payload.parent_title, payload.parent_code, payload.color)
        # 将填写的店铺/分组解析为具体店铺，同步建立产品-店铺/SKU 绑定（不阻塞创建）
        _sync_product_stores(db, tenant_id, item.product_code, item)
        # 按店铺站点规划 Listing 译文平台信息行（同事务写 pending），端点提交后由后台任务翻译
        if has_listing:
            try:
                item._translation_pp_ids = _plan_listing_translations(db, tenant_id, item.product_code, item)
            except Exception as _te:
                logger.warning(f"规划 Listing 翻译行失败（不阻塞新品创建）: {_te}")
                item._translation_pp_ids = []
        else:
            logger.info(
                f"新品「{(payload.product_name_zh or '').strip()}」无 Listing 内容，跳过 Listing 翻译规划"
            )
    else:
        item.product_code = None
        logger.info(
            f"新品「{(payload.product_name_zh or '').strip()}」未生成 Listing，跳过产品管理成品商品创建"
        )
    return item


@router.get("/projects/filters")
async def get_filter_options(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取筛选栏各下拉项的可选值（取自数据库去重）"""
    try:
        def distinct(col):
            vals = [r[0] for r in db.query(col).distinct().all() if r[0] and str(r[0]).strip()]
            return sorted(set(vals))

        def distinct_split(col):
            """字段值按逗号拆分后去重（用于季节性等逗号分隔多值字段）"""
            parts = set()
            for (v,) in db.query(col).distinct().all():
                if not v:
                    continue
                for p in re.split(r"[,，、]", str(v)):
                    p = p.strip()
                    if p:
                        parts.add(p)
            return sorted(parts)

        return {
            "success": True,
            "data": {
                "categories": distinct(AdProductInfo.category),
                "urgencies": distinct(AdProductInfo.urgency),
                "seasonalities": distinct_split(AdProductInfo.seasonality),
                "developers": distinct(AdProductInfo.developer),
            },
        }
    except Exception as e:
        logger.error(f"获取筛选选项失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取筛选选项失败: {str(e)}")


# ==================== 自定义类目管理 ====================

class CategoryCreate(BaseModel):
    name: str


@router.get("/categories")
async def get_categories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取自定义类目列表（与内置类目合并展示由前端处理）"""
    rows = db.execute(text(
        "SELECT name FROM ad_product_categories WHERE tenant_id = :tid ORDER BY id"
    ), {"tid": current_user.tenant_id}).fetchall()
    return {"success": True, "data": [r[0] for r in rows]}


@router.post("/categories")
async def add_category(
    payload: CategoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    """新增自定义类目（仅管理人员）"""
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="类目名称不能为空")
    if len(name) > 100:
        raise HTTPException(status_code=400, detail="类目名称过长")
    exists = db.execute(text(
        "SELECT id FROM ad_product_categories WHERE tenant_id = :tid AND name = :name"
    ), {"tid": current_user.tenant_id, "name": name}).fetchone()
    if exists:
        return {"success": True, "data": {"name": name}, "message": "类目已存在"}
    db.execute(text(
        "INSERT INTO ad_product_categories (tenant_id, name) VALUES (:tid, :name)"
    ), {"tid": current_user.tenant_id, "name": name})
    db.commit()
    return {"success": True, "data": {"name": name}, "message": "类目已添加"}


# ==================== 新品模板导入/导出 ====================

# 与前端 CATEGORY_OPTIONS 保持一致的内置类目
BUILTIN_CATEGORIES = [
    "BALLOON", "CAKE TOPPER", "PARTY SUPPLIES", "PARTY FAVOR", "DISHWARE PLATE",
    "ADULT COSTUME", "BANNER", "BACKDROP", "GIFT WRAP", "DISPOSABLE NAPKIN",
    "HANDBAG", "FIGURINE", "COSTUME HEADWEAR", "PET SUPPLIES", "ART CRAFT KIT",
    "CARRIER BAG CASE", "COSTUME OUTFIT",
]
BUILTIN_SEASONALITIES = ["日常", "夏季", "圣诞节", "万圣节", "狂欢节", "跨年", "冬季", "感恩节", "复活节", "5月毕业季", "斋月", "四叶草", "独立日"]
BUILTIN_URGENCIES = ["一般", "十分紧急"]

IMPORT_COLUMNS = [
    "英文标题", "英文标题关键词", "产品中文名称", "类目", "产品季节性", "产品紧急度", "日期",
    "进货价", "竞品ASIN", "德语关键词", "英语关键词", "澳洲关键词", "关联店铺", "相关站点负责人员",
    "仓库备注", "采购链接", "采购信息",
]


@router.get("/import-template")
async def download_import_template(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """下载新品导入模板（xlsx，类目/季节性/紧急度/关联店铺列带下拉选项）"""
    import io
    from openpyxl import Workbook
    from openpyxl.worksheet.datavalidation import DataValidation
    from fastapi.responses import StreamingResponse

    # 汇总选项
    custom = [r[0] for r in db.execute(text(
        "SELECT name FROM ad_product_categories WHERE tenant_id = :tid ORDER BY id"
    ), {"tid": current_user.tenant_id}).fetchall()]
    categories = BUILTIN_CATEGORIES + [c for c in custom if c not in BUILTIN_CATEGORIES]
    stores = [r[0] for r in db.execute(text(
        "SELECT name FROM store_groups WHERE tenant_id = :tid AND name IS NOT NULL AND name != '' ORDER BY name"
    ), {"tid": current_user.tenant_id}).fetchall()] if _has_table(db, "store_groups") else []

    wb = Workbook()
    ws = wb.active
    ws.title = "新品导入"
    for col_idx, name in enumerate(IMPORT_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=name)
        cell.font = cell.font.copy(bold=True)
        cell.fill = cell.fill.copy(start_color="E0E7FF", end_color="E0E7FF", fill_type="solid")
    ws.cell(row=2, column=1, value="Silver Balloon Party Set")
    ws.cell(row=2, column=2, value="balloon, party, silver")
    ws.cell(row=2, column=3, value="银色气球派对套装")
    ws.cell(row=2, column=4, value="BALLOON")
    ws.cell(row=2, column=5, value="日常")
    ws.cell(row=2, column=6, value="一般")
    ws.cell(row=2, column=7, value="2026-10-14")
    ws.cell(row=2, column=8, value=9.9)
    ws.cell(row=2, column=9, value="B0XXXXXXXX")
    ws.cell(row=2, column=10, value="luftballons, silber")
    ws.cell(row=2, column=11, value="balloon, party")
    ws.cell(row=2, column=12, value="balloon, party")
    ws.cell(row=2, column=13, value="美东×100、美西×50")
    ws.cell(row=2, column=16, value="https://detail.1688.com/example1.html\nhttps://detail.1688.com/example2.html")
    ws.cell(row=2, column=17, value="供应商A/交期7天\n供应商B/交期15天")
    ws.freeze_panes = "A2"

    # 选项 sheet + 数据验证下拉
    opt = wb.create_sheet("选项")
    option_groups = [("类目", categories), ("季节性", BUILTIN_SEASONALITIES), ("紧急度", BUILTIN_URGENCIES), ("店铺", stores)]
    for gi, (title, values) in enumerate(option_groups, start=1):
        opt.cell(row=1, column=gi, value=title).font = opt.cell(row=1, column=gi).font.copy(bold=True)
        for ri, v in enumerate(values, start=2):
            opt.cell(row=ri, column=gi, value=v)
        col_letter = opt.cell(row=1, column=gi).column_letter
        if values:
            dv = DataValidation(type="list", formula1=f"='选项'!${col_letter}$2:${col_letter}${len(values) + 1}", allow_blank=True, showErrorMessage=False)
            ws.add_data_validation(dv)
            header = IMPORT_COLUMNS[3] if title == "类目" else None
            target_cols = {"类目": "类目", "季节性": "产品季节性", "紧急度": "产品紧急度", "店铺": "关联店铺"}[title]
            col_idx = IMPORT_COLUMNS.index(target_cols) + 1
            letter = ws.cell(row=1, column=col_idx).column_letter
            dv.add(f"{letter}2:{letter}1000")

    # 填写说明 sheet
    guide = wb.create_sheet("填写说明")
    guide.column_dimensions["A"].width = 16
    guide.column_dimensions["B"].width = 100
    guide_rows = [
        ("列名", "填写说明"),
        ("英文标题", "必填；最长 75 个字符，超长会被校验拦截"),
        ("英文标题关键词", "选填；英文搜索关键词，多个用英文逗号分隔"),
        ("产品中文名称", "必填；用于匹配产品库产品编码，未匹配时保存后会自动在产品库新增成品商品"),
        ("类目", "必填；从下拉选项中选择（下拉含全部可用类目）"),
        ("产品季节性", "选填；从下拉选项中选择，默认「日常」"),
        ("产品紧急度", "选填；下拉选择「一般」或「十分紧急」，默认「一般」"),
        ("日期", "选填；开发日期，格式 YYYY-MM-DD（如 2026-10-14）"),
        ("进货价", "选填；数字，不能为负数"),
        ("竞品ASIN", "选填；多个用逗号分隔"),
        ("德语关键词", "选填；德语搜索关键词，多个用英文逗号分隔"),
        ("英语关键词", "选填；英语搜索关键词，多个用英文逗号分隔"),
        ("澳洲关键词", "选填；澳洲站搜索关键词，多个用英文逗号分隔"),
        ("关联店铺", "选填；只需填到店铺分组一级。支持多组，用顿号/逗号分隔；每组可带数量：分组名×数量（如 美东×100、美西×50），不带数量则默认 0。可从下拉选择分组名后再补 ×数量"),
        ("相关站点负责人员", "选填；多个用逗号分隔"),
        ("仓库备注", "选填；给仓库的备注说明"),
        ("采购链接", "选填；可填多行（单元格内 Alt+Enter 换行），每行一个采购链接；也可用分号分隔"),
        ("采购信息", "选填；可填多行（单元格内 Alt+Enter 换行），与「采购链接」按行一一对应成组：第 1 行信息对应第 1 行链接，依此类推"),
        ("采购图片", "无法随 Excel 导入；保存发布后在开发机器人卡片/采购填写弹窗中补充上传（支持拖拽与粘贴）"),
        ("整体规则", "一行一条新品；导入解析后数据填入「添加新品」表单作为草稿，检查编辑后点保存才正式入库并推送部门提醒，导入本身不会直接发布"),
    ]
    for ri, (k, v) in enumerate(guide_rows, start=1):
        a = guide.cell(row=ri, column=1, value=k)
        b = guide.cell(row=ri, column=2, value=v)
        a.alignment = a.alignment.copy(vertical="top", wrap_text=True)
        b.alignment = b.alignment.copy(vertical="top", wrap_text=True)
        if ri == 1:
            a.font = a.font.copy(bold=True)
            b.font = b.font.copy(bold=True)
            a.fill = a.fill.copy(start_color="E0E7FF", end_color="E0E7FF", fill_type="solid")
            b.fill = b.fill.copy(start_color="E0E7FF", end_color="E0E7FF", fill_type="solid")

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=ad_product_import_template.xlsx"},
    )


def _has_table(db: Session, table: str) -> bool:
    try:
        row = db.execute(text("SHOW TABLES LIKE :t"), {"t": table}).fetchone()
        return bool(row)
    except Exception:
        return False


@router.post("/import-projects")
async def import_projects(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """上传新品导入模板（xlsx），按行批量创建新品并推送部门通知"""
    import io
    from openpyxl import load_workbook

    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 格式的模板文件")
    content = await file.read()
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="无法解析文件，请使用下载的导入模板填写")
    ws = wb.active

    # 表头 → 列号
    header_map: dict = {}
    for cell in next(ws.iter_rows(min_row=1, max_row=1)):
        if cell.value:
            header_map[str(cell.value).strip()] = cell.column

    def cell_val(row: int, header: str):
        col = header_map.get(header)
        if not col:
            return None
        v = ws.cell(row=row, column=col).value
        if v is None:
            return None
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v

    # 可选值集合（用于字段异常检测）
    valid_categories = set(BUILTIN_CATEGORIES) | {
        r[0] for r in db.execute(text(
            "SELECT name FROM ad_product_categories WHERE tenant_id = :tid"
        ), {"tid": current_user.tenant_id}).fetchall()
    }
    valid_urgencies = set(BUILTIN_URGENCIES)

    created, errors = 0, []
    notify_items = []
    for row_idx in range(2, ws.max_row + 1):
        title = cell_val(row_idx, "英文标题")
        name_zh = cell_val(row_idx, "产品中文名称")
        if not title and not name_zh:
            continue  # 空行

        # ===== 导入数据检测（必填/长度/格式/选项）=====
        row_errors: List[str] = []
        title_str = str(title or "").strip()
        name_str = str(name_zh or "").strip()
        if not title_str:
            row_errors.append("英文标题未填写")
        elif len(title_str) > 75:
            row_errors.append(f"英文标题超过75个字符（当前{len(title_str)}个）")
        if not name_str:
            row_errors.append("产品中文名称未填写")

        category_val = cell_val(row_idx, "类目")
        category_str = str(category_val or "").strip()
        if not category_str:
            row_errors.append("类目未填写")
        elif category_str not in valid_categories:
            row_errors.append(f"类目「{category_str}」不在可选类目中")

        urgency_val = cell_val(row_idx, "产品紧急度")
        urgency_str = str(urgency_val or "").strip() or "一般"
        if urgency_str not in valid_urgencies:
            row_errors.append(f"产品紧急度「{urgency_str}」不是有效选项（一般/十分紧急）")

        price_val = cell_val(row_idx, "进货价")
        price = None
        if price_val not in (None, ""):
            try:
                price = float(price_val)
                if price < 0:
                    row_errors.append(f"进货价不能为负数（{price_val}）")
            except (TypeError, ValueError):
                row_errors.append(f"进货价不是有效数字：{price_val}")

        date_val = cell_val(row_idx, "日期")
        date_str = ""
        if date_val:
            if hasattr(date_val, "strftime"):
                date_str = date_val.strftime("%Y-%m-%d")
            else:
                date_str = str(date_val)[:10]
                try:
                    datetime.strptime(date_str, "%Y-%m-%d")
                except ValueError:
                    row_errors.append(f"日期格式异常：{date_val}（应为 YYYY-MM-DD）")

        if row_errors:
            errors.append({"row": row_idx, "msg": "；".join(row_errors)})
            continue

        try:
            links_raw = cell_val(row_idx, "采购链接") or ""
            links = [p.strip() for p in re.split(r"[\n;；]", str(links_raw)) if p.strip()]
            payload = ProductDevelopmentPayload(
                title=title_str,
                product_title=str(cell_val(row_idx, "英文标题关键词") or ""),
                product_name_zh=name_str,
                category=category_str,
                developer=current_user.nickname or current_user.username,
                urgency=urgency_str,
                seasonality=str(cell_val(row_idx, "产品季节性") or "") or None,
                competitors=str(cell_val(row_idx, "竞品ASIN") or "") or None,
                purchase_price=price,
                de_keywords=str(cell_val(row_idx, "德语关键词") or "") or None,
                en_keywords=str(cell_val(row_idx, "英语关键词") or "") or None,
                au_keywords=str(cell_val(row_idx, "澳洲关键词") or "") or None,
                development_date=date_str or None,
                related_store=str(cell_val(row_idx, "关联店铺") or "") or None,
                site_owners=str(cell_val(row_idx, "相关站点负责人员") or "") or None,
                warehouse_note=str(cell_val(row_idx, "仓库备注") or "") or None,
                purchase_links=links or None,
                purchase_info=str(cell_val(row_idx, "采购信息") or "") or None,
                reference_images=[],
            )
            item = _create_one(db, current_user.tenant_id, payload)
            db.flush()
            notify_items.append(item)
            created += 1
        except Exception as ex:
            errors.append({"row": row_idx, "msg": str(ex)[:120]})
    db.commit()
    for it in notify_items:
        _notify_new_product(db, current_user.tenant_id, it)
    db.commit()
    return {"success": True, "data": {"created": created, "failed": len(errors), "errors": errors}}


@router.post("/import-projects/parse")
async def import_projects_parse(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """解析导入模板并校验，返回草稿行（不入库、不推送通知）。
    前端将草稿行填入「添加新品」页面，用户编辑确认后再保存发布。"""
    import io
    from openpyxl import load_workbook

    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 格式的模板文件")
    content = await file.read()
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="无法解析文件，请使用下载的导入模板填写")
    ws = wb.active

    header_map: dict = {}
    for cell in next(ws.iter_rows(min_row=1, max_row=1)):
        if cell.value:
            header_map[str(cell.value).strip()] = cell.column

    def cell_val(row: int, header: str):
        col = header_map.get(header)
        if not col:
            return None
        v = ws.cell(row=row, column=col).value
        if v is None:
            return None
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v

    valid_categories = set(BUILTIN_CATEGORIES) | {
        r[0] for r in db.execute(text(
            "SELECT name FROM ad_product_categories WHERE tenant_id = :tid"
        ), {"tid": current_user.tenant_id}).fetchall()
    }
    valid_urgencies = set(BUILTIN_URGENCIES)

    def parse_store_quantities(raw: str) -> List[dict]:
        """关联店铺支持多组：「分组×数量」「分组:数量」「分组」，顿号/逗号/换行分隔"""
        out = []
        for part in re.split(r"[、，,;；\n]+", str(raw or "")):
            part = part.strip()
            if not part:
                continue
            m = re.match(r"^(.+?)[×xX*:：](\d+(?:\.\d+)?)$", part)
            if m:
                out.append({"store": m.group(1).strip(), "quantity": int(float(m.group(2)))})
            else:
                out.append({"store": part, "quantity": 0})
        return out

    def parse_purchase_items(links_raw, info_raw) -> List[dict]:
        """采购链接与采购信息按行一一对应成组（图片无法随 Excel 导入，留空）"""
        links = [p.strip() for p in re.split(r"[\n;；]+", str(links_raw or "")) if p.strip()]
        infos = [p.strip() for p in re.split(r"\n+", str(info_raw or "")) if p.strip()]
        n = max(len(links), len(infos))
        return [{"link": links[i] if i < len(links) else "",
                 "info": infos[i] if i < len(infos) else ""} for i in range(n)]

    rows: List[dict] = []
    errors: List[dict] = []
    for row_idx in range(2, ws.max_row + 1):
        title = cell_val(row_idx, "英文标题")
        name_zh = cell_val(row_idx, "产品中文名称")
        if not title and not name_zh:
            continue

        row_errors: List[str] = []
        title_str = str(title or "").strip()
        name_str = str(name_zh or "").strip()
        if not title_str:
            row_errors.append("英文标题未填写")
        elif len(title_str) > 75:
            row_errors.append(f"英文标题超过75个字符（当前{len(title_str)}个）")
        if not name_str:
            row_errors.append("产品中文名称未填写")

        category_str = str(cell_val(row_idx, "类目") or "").strip()
        if not category_str:
            row_errors.append("类目未填写")
        elif category_str not in valid_categories:
            row_errors.append(f"类目「{category_str}」不在可选类目中")

        urgency_str = str(cell_val(row_idx, "产品紧急度") or "").strip() or "一般"
        if urgency_str not in valid_urgencies:
            row_errors.append(f"产品紧急度「{urgency_str}」不是有效选项（一般/十分紧急）")

        price = None
        price_val = cell_val(row_idx, "进货价")
        if price_val not in (None, ""):
            try:
                price = float(price_val)
                if price < 0:
                    row_errors.append(f"进货价不能为负数（{price_val}）")
            except (TypeError, ValueError):
                row_errors.append(f"进货价不是有效数字：{price_val}")

        date_val = cell_val(row_idx, "日期")
        date_str = ""
        if date_val:
            if hasattr(date_val, "strftime"):
                date_str = date_val.strftime("%Y-%m-%d")
            else:
                date_str = str(date_val)[:10]
                try:
                    datetime.strptime(date_str, "%Y-%m-%d")
                except ValueError:
                    row_errors.append(f"日期格式异常：{date_val}（应为 YYYY-MM-DD）")

        if row_errors:
            errors.append({"row": row_idx, "msg": "；".join(row_errors)})
            continue

        rows.append({
            "title": title_str,
            "product_title": str(cell_val(row_idx, "英文标题关键词") or ""),
            "product_name_zh": name_str,
            "category": category_str,
            "seasonality": str(cell_val(row_idx, "产品季节性") or "") or "日常",
            "urgency": urgency_str,
            "development_date": date_str,
            "purchase_price": price,
            "competitors": str(cell_val(row_idx, "竞品ASIN") or ""),
            "de_keywords": str(cell_val(row_idx, "德语关键词") or ""),
            "en_keywords": str(cell_val(row_idx, "英语关键词") or ""),
            "au_keywords": str(cell_val(row_idx, "澳洲关键词") or ""),
            "store_quantities": parse_store_quantities(cell_val(row_idx, "关联店铺") or ""),
            "site_owners": str(cell_val(row_idx, "相关站点负责人员") or ""),
            "warehouse_note": str(cell_val(row_idx, "仓库备注") or ""),
            "purchase_items": parse_purchase_items(cell_val(row_idx, "采购链接"), cell_val(row_idx, "采购信息")),
        })
    return {"success": True, "data": {"rows": rows, "failed": len(errors), "errors": errors}}


def _approve_selection_from_development(db: Session, tenant_id: int, operator: User,
                                        selection_id: int, product_name: str,
                                        purchase_price, main_image,
                                        existing_product_code: Optional[str] = None,
                                        selling_price=None) -> Tuple[bool, Optional[str], Optional[str]]:
    """开发机器人保存新品后联动选品审批：
    复用新品已匹配/创建的产品（无则创建成品 BXHS-CP-#####）+ 按拼团成员分组汇总数量生成补货单，
    并将选品标记为已审批。整体在同一事务中，失败随新品一起回滚。
    返回 (是否执行了联动审批, 关联的产品编码, 含货币符号的售价字符串)：选品已审批/不存在时跳过。"""
    from routers.product_selection import _resolve_group_quantities

    row = db.execute(text(
        "SELECT status, product_title, image_url, asin, purchase_price, purchase_quantity, applicant_id, "
        "store_group_id, store_group_ids, group_members, store_group_quantities, site, price FROM product_selections "
        "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
    ), {"id": selection_id, "tid": tenant_id}).fetchone()
    if not row:
        logger.warning(f"选品审批联动：选品 {selection_id} 不存在，跳过联动")
        return False, existing_product_code, None
    status = row[0] or ""
    if status not in ("pending", "grouping"):
        logger.warning(f"选品审批联动：选品 {selection_id} 状态为 {status}（已审批过），跳过联动防止重复创建")
        return False, existing_product_code, None

    _, product_title, sel_image, asin, sel_price, purchase_quantity, applicant_id, \
        store_group_id, sg_ids_raw, members_raw, sg_qty_raw, sel_site, sel_selling_price = row

    name = (product_name or "").strip() or (product_title or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写产品中文名称（联动审批时用于创建成品）")

    # 售价回传（含货币符号，如 $14.99 / €19.99 / £14.99）；优先使用弹窗中修改后的售价
    selling_raw = selling_price if selling_price is not None else sel_selling_price
    formatted_selling_price = _format_selling_price(selling_raw, sel_site) if selling_raw is not None else None
    sale_price_num = _parse_price_number(selling_raw)

    now = datetime.now()
    product_id = None
    product_code = None

    # 优先复用新品创建时已匹配/自动创建的产品，避免重复创建同名产品档案
    existing_code = (existing_product_code or "").strip()
    if existing_code:
        prow = db.execute(text(
            "SELECT id, product_code FROM products WHERE tenant_id = :tid AND product_code = :code "
            "AND deleted_at IS NULL ORDER BY id LIMIT 1"
        ), {"tid": tenant_id, "code": existing_code}).fetchone()
        if prow:
            product_id, product_code = prow[0], prow[1]
            corp_price = purchase_price if purchase_price is not None else sel_price
            db.execute(text("""
                UPDATE products
                SET main_image = COALESCE(main_image, :main_image),
                    asin = COALESCE(asin, :asin),
                    purchase_price = COALESCE(purchase_price, :price),
                    sale_price = COALESCE(sale_price, :sale_price),
                    updated_at = NOW()
                WHERE id = :pid
            """), {
                "main_image": main_image or sel_image,
                "asin": asin,
                "price": corp_price,
                "sale_price": sale_price_num,
                "pid": product_id,
            })

    if not product_id:
        prefix = "BXHS-CP-"
        code_row = db.execute(text("""
            SELECT product_code FROM products
            WHERE tenant_id = :tid AND product_code LIKE :pat
            ORDER BY CAST(SUBSTRING(product_code, :pl) AS UNSIGNED) DESC
            LIMIT 1
        """), {"tid": tenant_id, "pat": f"{prefix}%", "pl": len(prefix) + 1}).fetchone()
        next_num = 1
        if code_row and code_row[0]:
            digits = "".join(ch for ch in str(code_row[0])[len(prefix):] if ch.isdigit())
            if digits:
                next_num = int(digits) + 1
        product_code = f"{prefix}{next_num:05d}"

        result = db.execute(text("""
            INSERT INTO products (tenant_id, product_code, name, product_type, product_attribute,
                purchase_price, sale_price, main_image, asin, status, is_robot_monitored, no_accessory, local_quantity,
                auto_media_enabled, created_at, updated_at)
            VALUES (:tenant_id, :product_code, :name, 'finished', 'general',
                :purchase_price, :sale_price, :main_image, :asin, 'active', 1, 0, 0,
                1, :created_at, :updated_at)
        """), {
            "tenant_id": tenant_id,
            "product_code": product_code,
            "name": name,
            "purchase_price": purchase_price if purchase_price is not None else sel_price,
            "sale_price": sale_price_num,
            "main_image": main_image or sel_image,
            "asin": asin,
            "created_at": now,
            "updated_at": now,
        })
        product_id = result.lastrowid
        log_product_create(
            db, tenant_id, operator.id, operator.nickname or operator.username,
            product_id, product_code, name,
            {"product_code": product_code, "name": name, "product_type": "finished",
             "purchase_price": float(purchase_price) if purchase_price is not None else None,
             "来源": "开发机器人选品审批"}
        )

    group_qty_list = _resolve_group_quantities(members_raw, sg_ids_raw, purchase_quantity, sg_qty_raw)
    for gid, qty, creator_id in group_qty_list:
        if not gid:
            logger.warning(f"选品 {selection_id} 存在无分组归属的拼团数量 {qty}，未生成补货单")
            continue
        sg = db.execute(text(
            "SELECT name FROM store_groups WHERE id = :gid AND tenant_id = :tid AND deleted_at IS NULL"
        ), {"gid": gid, "tid": tenant_id}).fetchone()
        if not sg:
            logger.warning(f"选品 {selection_id} 补货分组 {gid} 不存在，跳过")
            continue
        order_number = generate_replenishment_order_number()
        db.execute(text("""
            INSERT INTO replenishment_orders (tenant_id, order_number, store_group_id, status, notes,
                created_by, created_at, updated_at)
            VALUES (:tenant_id, :order_number, :store_group_id, 'pending', :notes,
                :created_by, :created_at, :updated_at)
        """), {
            "tenant_id": tenant_id,
            "order_number": order_number,
            "store_group_id": gid,
            "notes": f"由选品审批生成（{name}）",
            "created_by": creator_id or applicant_id or operator.id,
            "created_at": now,
            "updated_at": now,
        })
        order_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        db.execute(text("""
            INSERT INTO replenishment_items (tenant_id, replenishment_order_id, product_id, quantity, notes,
                created_at, updated_at)
            VALUES (:tenant_id, :replenishment_order_id, :product_id, :quantity, :notes,
                :created_at, :updated_at)
        """), {
            "tenant_id": tenant_id,
            "replenishment_order_id": order_id,
            "product_id": product_id,
            "quantity": qty,
            "notes": f"来源选品：{product_title or ''}",
            "created_at": now,
            "updated_at": now,
        })
        log_order_create(
            db, tenant_id, operator.id, operator.nickname or operator.username,
            "replenishment", order_id, order_number,
            {"单号": order_number, "店铺分组": sg[0], "数量": qty,
             "来源": "开发机器人选品审批"}
        )

    db.execute(text(
        "UPDATE product_selections SET status = 'approved', updated_at = NOW() WHERE id = :id"
    ), {"id": selection_id})
    return True, product_code, formatted_selling_price


@router.post("/projects")
async def create_project(
    payload: ProductDevelopmentPayload,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """新增一条开发新品记录"""
    try:
        logger.info(f"[选品联动] 创建新品：selection_id={payload.selection_id}，品名={payload.product_name_zh}")
        # 新品创建入口与批量口径一致：仅显式父码或变体卡分组键才分配，不做仅父标题兜底
        # （选品联动调用方不传 parent_* 字段，不受影响）
        _ensure_parent_codes(db, current_user.tenant_id, [payload], allow_title_only=False)
        item = _create_one(db, current_user.tenant_id, payload)
        db.flush()
        selection_approved = False
        auto_replenishment_orders: List[dict] = []
        if payload.selection_id:
            # 选品机器人不填 Listing：由开发机器人联动保存后自动调用 Listing 生成服务
            listing_generated = await _auto_generate_listing_for_item(
                item, current_user.tenant_id, payload.product_title or payload.keywords
            )
            if listing_generated:
                db.flush()
            # 选品审批联动：保存新品后自动创建产品与补货单，选品置为已审批
            # 选品已审批过时跳过联动（防止重复建品），新品本身正常保存
            selection_approved, linked_code, linked_selling_price = _approve_selection_from_development(
                db, current_user.tenant_id, current_user, payload.selection_id,
                payload.product_name_zh or "", payload.purchase_price,
                (payload.reference_images or [None])[0] if payload.reference_images else None,
                existing_product_code=item.product_code,
                selling_price=payload.selling_price,
            )
            if linked_selling_price:
                item.selling_price = linked_selling_price
            if linked_code and (item.product_code or "") != linked_code:
                # 联动审批兜底创建了产品（_create_one 未建品时）：回写新品产品编码并补同步店铺/SKU 绑定
                item.product_code = linked_code
                db.flush()
                _sync_product_stores(db, current_user.tenant_id, linked_code, item)
            # 自动生成的 Listing 内容规划店铺站点翻译行，提交后由后台任务翻译
            if item.product_code:
                try:
                    item._translation_pp_ids = _plan_listing_translations(
                        db, current_user.tenant_id, item.product_code, item
                    )
                except Exception as _te:
                    logger.warning(f"选品联动规划 Listing 翻译行失败（不阻塞新品创建）: {_te}")
                    item._translation_pp_ids = []
            logger.info(
                f"[选品联动] 联动结果 selection_approved={selection_approved}, product_code={item.product_code}, "
                f"translation_rows={len(getattr(item, '_translation_pp_ids', []) or [])}"
            )
        else:
            # 手动添加新品：按新品的店铺采购数量自动生成待审批补货单
            auto_replenishment_orders = _auto_create_replenishment_for_item(
                db, current_user.tenant_id, current_user, item,
            )
        db.commit()
        db.refresh(item)
        _notify_new_product(db, current_user.tenant_id, item)
        db.commit()
        # 事务提交后再执行 AI 翻译后台任务（独立会话读取 pending 语言行）
        _pp_ids = list(getattr(item, "_translation_pp_ids", []) or [])
        if _pp_ids:
            background_tasks.add_task(_run_listing_translation_job, current_user.tenant_id, _pp_ids)
        data = _serialize(item)
        data["selection_approved"] = selection_approved
        data["auto_replenishment_orders"] = auto_replenishment_orders
        return {"success": True, "data": data}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"新增开发新品失败: {e}")
        raise HTTPException(status_code=500, detail=f"新增开发新品失败: {str(e)}")


@router.post("/projects/batch")
async def create_projects_batch(
    payload: BatchPayload,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """批量新增开发新品记录"""
    try:
        # 同一张新品卡展开的多条变体共享同一父体编码（按 parent_group_key 归组）；
        # 仅前端标记了分组键的「含变体卡」会自动分配，无变体卡不自动生成父码
        _ensure_parent_codes(db, current_user.tenant_id, payload.projects, allow_title_only=False)
        items = [_create_one(db, current_user.tenant_id, p) for p in payload.projects]
        db.flush()
        auto_orders_map: dict = {}
        selection_approved = False
        for p, item in zip(payload.projects, items):
            if p.selection_id:
                # 选品机器人不填 Listing：批量联动同样由开发机器人自动生成 Listing
                listing_generated = await _auto_generate_listing_for_item(
                    item, current_user.tenant_id, p.product_title or p.keywords
                )
                if listing_generated:
                    db.flush()
                # 选品审批联动（批量时只挂在第一条）：复用已创建产品并生成补货单
                approved, linked_code, linked_selling_price = _approve_selection_from_development(
                    db, current_user.tenant_id, current_user, p.selection_id,
                    p.product_name_zh or "", p.purchase_price,
                    (p.reference_images or [None])[0] if p.reference_images else None,
                    existing_product_code=item.product_code,
                    selling_price=p.selling_price,
                )
                selection_approved = selection_approved or approved
                if linked_selling_price:
                    item.selling_price = linked_selling_price
                if linked_code and (item.product_code or "") != linked_code:
                    item.product_code = linked_code
                    db.flush()
                    _sync_product_stores(db, current_user.tenant_id, linked_code, item)
                if item.product_code:
                    try:
                        item._translation_pp_ids = _plan_listing_translations(
                            db, current_user.tenant_id, item.product_code, item
                        )
                    except Exception as _te:
                        logger.warning(f"选品联动规划 Listing 翻译行失败（不阻塞新品创建）: {_te}")
                        item._translation_pp_ids = []
            else:
                auto_orders_map[item.record_id] = _auto_create_replenishment_for_item(
                    db, current_user.tenant_id, current_user, item,
                )
        db.commit()
        for i in items:
            _notify_new_product(db, current_user.tenant_id, i)
        db.commit()
        # 汇总各新品卡的语言翻译行，提交后统一由后台任务翻译
        _all_pp_ids: List[int] = []
        for i in items:
            _all_pp_ids.extend(getattr(i, "_translation_pp_ids", []) or [])
        if _all_pp_ids:
            background_tasks.add_task(_run_listing_translation_job, current_user.tenant_id, _all_pp_ids)
        result = []
        for p, i in zip(payload.projects, items):
            data = _serialize(i)
            data["auto_replenishment_orders"] = auto_orders_map.get(i.record_id, [])
            if p.selection_id:
                data["selection_approved"] = selection_approved
            result.append(data)
        return {"success": True, "data": result}
    except Exception as e:
        db.rollback()
        logger.error(f"批量新增开发新品失败: {e}")
        raise HTTPException(status_code=500, detail=f"批量新增开发新品失败: {str(e)}")


@router.put("/projects/{record_id}")
async def update_project(
    record_id: str,
    payload: ProductDevelopmentPayload,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """更新开发新品记录（仅更新传入的字段）"""
    translation_pp_ids: List[int] = []
    try:
        item = _get_by_record_id(db, record_id, current_user.tenant_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")

        if payload.title is not None:
            item.title_en = payload.title
        if payload.product_title is not None or payload.keywords is not None:
            pt = payload.product_title or ""
            kw = payload.keywords or ""
            merged = "，".join([p.strip() for p in [pt, kw] if p and p.strip()])
            item.keywords_en = merged or None
        if payload.product_name_zh is not None:
            item.product_name_zh = payload.product_name_zh
        if payload.reference_images is not None:
            item.purchase_images = _images_to_blob(payload.reference_images)
        if payload.category is not None:
            item.category = payload.category
        if payload.developer is not None:
            item.developer = payload.developer
        if payload.urgency is not None:
            item.urgency = payload.urgency
        if payload.color is not None:
            item.color = payload.color.strip()[:100] or None
        if payload.has_variant is not None:
            item.has_variant = _normalize_has_variant(payload.has_variant)
        if payload.seasonality is not None:
            item.seasonality = payload.seasonality
        if payload.competitors is not None:
            item.competitors = payload.competitors
        if payload.listing_title is not None:
            item.listing_title = payload.listing_title
        if payload.listing_highlights is not None:
            item.listing_highlights = payload.listing_highlights
        if payload.listing_bullets is not None:
            item.listing_bullets = payload.listing_bullets
        if payload.listing_description is not None:
            item.listing_description = payload.listing_description
        if payload.listing_search_terms is not None:
            item.listing_search_terms = payload.listing_search_terms
        if payload.listing_updated_at is not None:
            item.listing_updated_at = payload.listing_updated_at
        if payload.purchase_price is not None:
            item.purchase_cost = payload.purchase_price
        if payload.selling_price is not None:
            item.selling_price = _format_selling_price(payload.selling_price)
            # 售价同步到产品管理「建议售价」
            if item.product_code:
                sale_price_num = _parse_price_number(item.selling_price)
                if sale_price_num is not None:
                    db.execute(text("""
                        UPDATE products SET sale_price = :sp, updated_at = NOW()
                        WHERE product_code = :code AND tenant_id = :tid AND deleted_at IS NULL
                    """), {"sp": sale_price_num, "code": item.product_code, "tid": current_user.tenant_id})
        if payload.de_keywords is not None:
            item.de_keywords = payload.de_keywords
        if payload.en_keywords is not None:
            item.en_keywords = payload.en_keywords
        if payload.au_keywords is not None:
            item.au_keywords = payload.au_keywords
        if payload.development_date is not None:
            item.purchase_date = payload.development_date
        if payload.warehouse_note is not None:
            item.warehouse_note = payload.warehouse_note
        if payload.site_owners is not None:
            item.site_owners = payload.site_owners
        if payload.related_store is not None:
            item.related_store = payload.related_store
        if payload.purchase_links is not None:
            item.purchase_links = "\n".join([l.strip() for l in payload.purchase_links if l and l.strip()]) or None
        if payload.purchase_info is not None:
            item.purchase_info = (payload.purchase_info or "").strip() or None
        if payload.purchase_items is not None:
            items = _normalize_purchase_items(payload.purchase_items)
            item.purchase_items_json = json.dumps(items, ensure_ascii=False) if items else None
        if payload.parent_title is not None or payload.parent_code is not None or payload.color is not None:
            # 编辑页与新增页同口径：不做「仅父标题」自动分配，父码留空即清空/保持，自动分配只发生在含变体卡新建
            if (payload.parent_title or "").strip() and not (payload.parent_code or "").strip():
                _ensure_parent_codes(db, current_user.tenant_id, [payload], allow_title_only=False)
            _sync_product_parent(
                db, current_user.tenant_id, item.product_code,
                payload.parent_title, payload.parent_code, payload.color,
            )
        if payload.store_quantities is not None:
            sqs = _normalize_store_quantities(payload.store_quantities)
            item.store_quantity_json = json.dumps(sqs, ensure_ascii=False) if sqs else None
            # 编辑保存后同样把店铺/SKU 绑定增量同步到产品管理（仅合并不删除）
            _sync_product_stores(db, current_user.tenant_id, item.product_code, item)
            # 与新建同口径：按店铺站点规划/刷新 Listing 译文行，提交后后台翻译（人工锁定行自动跳过）
            if item.product_code:
                try:
                    translation_pp_ids = _plan_listing_translations(
                        db, current_user.tenant_id, item.product_code, item
                    )
                except Exception as _te:
                    logger.warning(f"编辑保存规划 Listing 翻译行失败（不阻塞保存）: {_te}")
                    translation_pp_ids = []

        db.commit()
        if translation_pp_ids:
            background_tasks.add_task(_run_listing_translation_job, current_user.tenant_id, translation_pp_ids)
        return {"success": True, "data": _serialize(item)}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"更新开发新品失败: {e}")
        raise HTTPException(status_code=500, detail=f"更新开发新品失败: {str(e)}")


@router.delete("/projects/{record_id}")
async def delete_project(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    """删除开发新品记录（物理删除，仅管理员）"""
    try:
        item = _get_by_record_id(db, record_id, current_user.tenant_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        db.delete(item)
        db.commit()
        return {"success": True, "data": {"record_id": record_id}}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"删除开发新品失败: {e}")
        raise HTTPException(status_code=500, detail=f"删除开发新品失败: {str(e)}")


# ==================== 角色 / KPI 统计 / 部门协作端点 ====================

@router.get("/my-roles")
async def get_my_roles(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """返回当前用户部门与开发机器人可执行的操作（用于前端按角色显示按钮）"""
    departments = get_user_department_names(db, current_user)
    is_admin = _is_admin_user(db, current_user)
    view_all = _can_view_all(db, current_user)
    return {
        "success": True,
        "data": {
            "departments": departments,
            "is_admin": is_admin,
            "can_view_all": view_all,
            "can_purchase": is_admin or view_all or "采购部" in departments,
            "can_warehouse": is_admin or view_all or "仓库部" in departments,
            "can_design": is_admin or view_all or "美工部" in departments,
            "can_review": is_admin or "管理层" in departments or "TSA部门" in departments,
            "can_replenish": is_admin or view_all,
            "can_sync": is_admin or "管理层" in departments or "TSA部门" in departments,
        },
    }


@router.get("/pending-counts")
async def get_pending_counts(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """KPI 卡片统计：待填采购单价/待传六面图/待传产品图/待审核（按当前用户可见范围）"""
    try:
        base = _apply_visibility_filter(db.query(AdProductInfo), db, current_user)
        review_pending = base.filter(
            AdProductInfo.designer_image.isnot(None),
            or_(AdProductInfo.image_review.is_(None), AdProductInfo.image_review == ""),
        )
        return {
            "success": True,
            "data": {
                "purchase": base.filter(AdProductInfo.purchase_cost.is_(None)).count(),
                "six_face": base.filter(AdProductInfo.six_face_image.is_(None)).count(),
                "designer": base.filter(AdProductInfo.designer_image.is_(None)).count(),
                "review": review_pending.count(),
            },
        }
    except Exception as e:
        logger.error(f"获取新品待办统计失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取新品待办统计失败: {str(e)}")


@router.get("/projects/{record_id}")
async def get_project_detail(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """查询单条开发新品记录（用于添加新品页仓库回填模式）"""
    query = _apply_visibility_filter(db.query(AdProductInfo), db, current_user)
    item = query.filter(AdProductInfo.record_id == record_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="记录不存在或无权查看")
    data = _serialize(item)
    # 父标题/父体编码归属于 products 表（保存时由 _sync_product_parent 同步），编辑页回填需要
    if item.product_code:
        prow = db.execute(text("""
            SELECT parent_code, parent_title FROM products
            WHERE product_code = :code AND tenant_id = :tid AND deleted_at IS NULL LIMIT 1
        """), {"code": item.product_code, "tid": current_user.tenant_id}).fetchone()
        if prow:
            data["parent_code"] = prow[0] or ""
            data["parent_title"] = prow[1] or ""
    return {"success": True, "data": data}


class PurchasePayload(BaseModel):
    purchase_price: float
    purchased: Optional[str] = None  # 未采购/已采购
    purchase_note: Optional[str] = None  # 采购备注


@router.put("/projects/{record_id}/purchase")
async def update_purchase(
    record_id: str,
    payload: PurchasePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """采购部门填写采购单价、是否采购与采购备注"""
    item = _get_by_record_id(db, record_id, current_user.tenant_id)
    if not item:
        raise HTTPException(status_code=404, detail="记录不存在")
    item.purchase_cost = payload.purchase_price
    item.purchased = payload.purchased or "已采购"
    item.purchase_note = (payload.purchase_note or "").strip() or None
    db.commit()
    return {"success": True, "data": _serialize(item)}


class WarehousePayload(BaseModel):
    six_face_images: Optional[List[str]] = None
    size_images: Optional[List[str]] = None
    flat_images: Optional[List[str]] = None
    warehouse_note: Optional[str] = None


@router.put("/projects/{record_id}/warehouse")
async def update_warehouse(
    record_id: str,
    payload: WarehousePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """仓库部门上传六面图（必传6张）、尺寸图、平铺图并填写仓库备注"""
    item = _get_by_record_id(db, record_id, current_user.tenant_id)
    if not item:
        raise HTTPException(status_code=404, detail="记录不存在")

    six_face = (payload.six_face_images if payload.six_face_images is not None
                else _blob_to_images(item.six_face_image))
    size = (payload.size_images if payload.size_images is not None
            else _blob_to_images(item.size_image))
    flat = (payload.flat_images if payload.flat_images is not None
            else _blob_to_images(item.flat_image))
    six_face = [i.strip() for i in six_face if i and i.strip()]
    size = [i.strip() for i in size if i and i.strip()]
    flat = [i.strip() for i in flat if i and i.strip()]

    if len(six_face) > 6:
        raise HTTPException(status_code=400, detail="六面图最多上传6张，请重新上传")
    missing = []
    if len(six_face) < 6:
        missing.append(f"六面图上传（需6张，当前{len(six_face)}张）")
    if not size:
        missing.append("尺寸图上传")
    if not flat:
        missing.append("平铺图上传")
    if missing:
        raise HTTPException(
            status_code=400,
            detail="缺少" + "、".join(missing) + "，请重新上传",
        )

    item.six_face_image = _images_to_blob(six_face)
    item.size_image = _images_to_blob(size)
    item.flat_image = _images_to_blob(flat)
    if payload.warehouse_note is not None:
        item.warehouse_note = payload.warehouse_note
    db.commit()
    # 仓库传图事件：若对应产品平台行已有 ASIN，自动执行阶段4统一检查（阶段5自动提报）
    try:
        pc = (item.product_code or "").strip()
        nm = (item.product_name_zh or "").strip()
        if pc or nm:
            prow = db.execute(text("""
                SELECT id FROM products
                WHERE tenant_id = :tid AND deleted_at IS NULL
                  AND ((:pc <> '' AND product_code = :pc) OR (:nm <> '' AND name = :nm))
                ORDER BY id LIMIT 1
            """), {"tid": current_user.tenant_id, "pc": pc, "nm": nm}).first()
            if prow:
                from services.auto_media_service import trigger_auto_media_check
                trigger_auto_media_check(current_user.tenant_id, int(prow[0]), getattr(current_user, "id", None))
    except Exception as e:
        logger.warning("仓库传图后触发自动媒体检查失败（不阻断上传）: %s", e)
    return {"success": True, "data": _serialize(item)}


class DesignerImagePayload(BaseModel):
    images: List[str]


@router.put("/projects/{record_id}/designer-image")
async def upload_designer_image(
    record_id: str,
    payload: DesignerImagePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """美工上传产品图片：自动生成完成图片日期，并推送管理层审核"""
    item = _get_by_record_id(db, record_id, current_user.tenant_id)
    if not item:
        raise HTTPException(status_code=404, detail="记录不存在")
    item.designer_image = _images_to_blob(payload.images)
    item.designer_complete_date = date.today().strftime("%Y-%m-%d")
    if not item.designer_assignee:
        item.designer_assignee = current_user.nickname or current_user.username
    db.commit()
    name = item.product_name_zh or item.title_en or record_id
    _notify_department_users(
        db, current_user.tenant_id, "管理层",
        "新品图片审核提醒",
        f"美工已上传新品「{name}」的产品图片，请前往开发机器人审核。",
        f"/development?record={record_id}&tab=review",
        ntype="development_review",
    )
    db.commit()
    return {"success": True, "data": _serialize(item)}


class ReviewPayload(BaseModel):
    approved: bool


@router.put("/projects/{record_id}/review")
async def review_designer_image(
    record_id: str,
    payload: ReviewPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """管理层审核产品图片，通过后开发机器人首页展示产品图片"""
    item = _get_by_record_id(db, record_id, current_user.tenant_id)
    if not item:
        raise HTTPException(status_code=404, detail="记录不存在")
    item.image_review = "已通过" if payload.approved else "不通过请看评论"
    if payload.approved:
        # 审核通过：将美工产品图片同步到产品管理对应商品的产品图片
        try:
            _sync_designer_images_to_product(db, item)
        except Exception as e:
            logger.warning(f"同步产品图片到产品管理失败（不阻塞审核）: {e}")
    db.commit()
    return {"success": True, "data": _serialize(item)}


# ==================== 勾选生成补货单（进销存-补货管理） ====================

class DevReplenishmentItemPayload(BaseModel):
    record_id: str
    quantity: int = 100
    notes: Optional[str] = None


class DevReplenishmentPayload(BaseModel):
    store_group_id: Optional[int] = None
    notes: Optional[str] = None
    items: List[DevReplenishmentItemPayload]


def _resolve_product_id(db: Session, tenant_id: int, item: AdProductInfo) -> int:
    """按产品编码找 products 记录；没有则自动建一条基础商品档案。

    若原产品编码对应的产品已在产品管理被删除（软删），重新按名称匹配或生成新编码，
    避免与已删除行的唯一键 uk_product_code 冲突。
    """
    if item.product_code:
        row = db.execute(text(
            "SELECT id FROM products WHERE tenant_id = :tid AND product_code = :code AND deleted_at IS NULL ORDER BY id LIMIT 1"
        ), {"tid": tenant_id, "code": item.product_code}).fetchone()
        if row:
            return row[0]
        deleted = db.execute(text(
            "SELECT id FROM products WHERE tenant_id = :tid AND product_code = :code AND deleted_at IS NOT NULL LIMIT 1"
        ), {"tid": tenant_id, "code": item.product_code}).fetchone()
        if deleted:
            new_code = _match_or_create_product_code(db, tenant_id, item)
            if new_code and new_code != item.product_code:
                item.product_code = new_code
                db.flush()
                row = db.execute(text(
                    "SELECT id FROM products WHERE tenant_id = :tid AND product_code = :code AND deleted_at IS NULL ORDER BY id LIMIT 1"
                ), {"tid": tenant_id, "code": new_code}).fetchone()
                if row:
                    return row[0]
            raise HTTPException(
                status_code=400,
                detail=f"新品「{item.product_name_zh or item.title_en or item.record_id}」对应的产品在产品管理中已删除，"
                       f"且无法自动重新匹配产品（编码 {item.product_code}），请先在商品管理恢复或重新维护产品",
            )
    else:
        item.product_code = _match_or_create_product_code(db, tenant_id, item) or _next_product_code(db, tenant_id)
        db.flush()
        row = db.execute(text(
            "SELECT id FROM products WHERE tenant_id = :tid AND product_code = :code AND deleted_at IS NULL ORDER BY id LIMIT 1"
        ), {"tid": tenant_id, "code": item.product_code}).fetchone()
        if row:
            return row[0]
    db.execute(text("""
        INSERT INTO products (tenant_id, product_code, name, name_en, category, purchase_price, status,
            is_robot_monitored, no_accessory, product_attribute, created_at, updated_at)
        VALUES (:tid, :code, :name, :name_en, :category, :price, 'active', 1, 0, 'general', NOW(), NOW())
    """), {
        "tid": tenant_id,
        "code": item.product_code,
        "name": item.product_name_zh or item.title_en or item.product_code,
        "name_en": item.title_en,
        "category": item.category,
        "price": item.purchase_cost,
    })
    return db.execute(text("SELECT LAST_INSERT_ID()")).scalar()


def _resolve_store_group_id_by_name(db: Session, tenant_id: int, store_name: str) -> Optional[int]:
    """把新品店铺采购数量里的店铺分组名解析为 store_groups.id；找不到时尝试按具体店铺名反查分组"""
    name = (store_name or "").strip()
    if not name:
        return None
    row = db.execute(text(
        "SELECT id FROM store_groups WHERE tenant_id = :tid AND name = :name AND deleted_at IS NULL ORDER BY id LIMIT 1"
    ), {"tid": tenant_id, "name": name}).fetchone()
    if row:
        return row[0]
    row = db.execute(text("""
        SELECT sg.id FROM stores s
        JOIN store_groups sg ON sg.id = s.group_id AND sg.tenant_id = s.tenant_id
        WHERE s.tenant_id = :tid AND s.name = :name AND s.deleted_at IS NULL AND sg.deleted_at IS NULL
        ORDER BY sg.id LIMIT 1
    """), {"tid": tenant_id, "name": name}).fetchone()
    return row[0] if row else None


def _auto_create_replenishment_for_item(
    db: Session, tenant_id: int, operator: User, item: AdProductInfo,
    source: str = "开发机器人新品自动生成",
) -> List[dict]:
    """新品保存后按其「店铺采购数量」自动生成补货单（best-effort，不阻塞新品保存）。

    每个店铺分组生成一张 pending 补货单，明细为对应产品 + 该店铺采购数量。
    未填写店铺采购数量则不生成；店铺分组不存在时记录告警并跳过。
    """
    created_orders: List[dict] = []
    if not item.store_quantity_json:
        return created_orders
    entries = []
    for q in _parse_purchase_items(item.store_quantity_json):
        if not isinstance(q, dict):
            continue
        store = str(q.get("store") or "").strip()
        try:
            qty = int(q.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0
        if store and qty > 0:
            entries.append((store, qty))
    if not entries:
        return created_orders

    display_name = item.product_name_zh or item.title_en or item.record_id
    try:
        product_id = _resolve_product_id(db, tenant_id, item)
    except Exception as e:
        logger.warning(f"新品「{display_name}」自动生成补货单失败（产品解析）: {e}")
        return created_orders

    grouped: dict = {}
    for store, qty in entries:
        gid = _resolve_store_group_id_by_name(db, tenant_id, store)
        if not gid:
            logger.warning(f"新品「{display_name}」店铺分组「{store}」不存在，跳过生成补货单")
            continue
        bucket = grouped.setdefault(gid, {"name": store, "qty": 0})
        bucket["qty"] += qty

    for gid, group in grouped.items():
        try:
            order_number = generate_replenishment_order_number()
            db.execute(text("""
                INSERT INTO replenishment_orders (tenant_id, order_number, store_group_id, status, notes,
                    created_by, created_at, updated_at)
                VALUES (:tid, :num, :gid, 'pending', :notes, :uid, NOW(), NOW())
            """), {
                "tid": tenant_id, "num": order_number, "gid": gid,
                "notes": f"{source}（{display_name}）", "uid": operator.id,
            })
            order_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
            db.execute(text("""
                INSERT INTO replenishment_items (tenant_id, replenishment_order_id, product_id, quantity,
                    notes, created_at, updated_at)
                VALUES (:tid, :oid, :pid, :qty, :notes, NOW(), NOW())
            """), {
                "tid": tenant_id, "oid": order_id, "pid": product_id,
                "qty": group["qty"], "notes": f"来源新品：{display_name}",
            })
            log_order_create(
                db, tenant_id, operator.id, operator.nickname or operator.username,
                "replenishment", order_id, order_number,
                {"操作": "新品创建自动生成", "店铺分组": group["name"], "产品": display_name,
                 "数量": group["qty"]},
            )
            created_orders.append({
                "id": order_id,
                "order_number": order_number,
                "store_group_id": gid,
                "store_group_name": group["name"],
                "product_id": product_id,
                "quantity": group["qty"],
            })
        except Exception as e:
            logger.warning(f"新品「{display_name}」店铺分组 {group['name']} 自动生成补货单失败: {e}")
    return created_orders


@router.post("/projects/replenishment")
async def create_replenishment_from_dev(
    payload: DevReplenishmentPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """开发机器人勾选商品，按新品的「店铺采购数量」生成进销存补货单（状态 pending，等待审批）。

    规则：每个店铺分组生成一张补货单（order.store_group_id = 该店铺分组），
    明细为对应产品 + 该店铺的采购数量（如 A美 × 70 → 补货单店铺=A美，明细产品×70）。
    """
    if not payload.items:
        raise HTTPException(status_code=400, detail="请至少勾选一条新品")
    try:
        # 按店铺分组聚合：{store_group_id: {"name": str, "items": {product_id: {"qty": int, "name": str}}}}
        grouped: dict = {}
        missing_quantity: List[str] = []
        missing_stores: List[str] = []
        found_any = False

        for it in payload.items:
            product = _get_by_record_id(db, it.record_id, current_user.tenant_id)
            if not product:
                continue
            found_any = True
            display_name = product.product_name_zh or product.title_en or product.record_id
            quantities = _parse_purchase_items(product.store_quantity_json)
            valid_entries = []
            for q in quantities:
                if not isinstance(q, dict):
                    continue
                store = str(q.get("store") or "").strip()
                try:
                    qty = int(q.get("quantity") or 0)
                except (TypeError, ValueError):
                    qty = 0
                if store and qty > 0:
                    valid_entries.append((store, qty))
            if not valid_entries:
                missing_quantity.append(display_name)
                continue

            product_id = _resolve_product_id(db, current_user.tenant_id, product)
            for store, qty in valid_entries:
                gid = _resolve_store_group_id_by_name(db, current_user.tenant_id, store)
                if not gid:
                    if store not in missing_stores:
                        missing_stores.append(store)
                    continue
                if gid not in grouped:
                    grouped[gid] = {"name": store, "items": {}}
                bucket = grouped[gid]["items"]
                if product_id in bucket:
                    bucket[product_id]["qty"] += qty
                else:
                    bucket[product_id] = {"qty": qty, "name": display_name}

        if not found_any:
            db.rollback()
            raise HTTPException(status_code=400, detail="勾选的新品记录均不存在")
        errors = []
        if missing_quantity:
            errors.append("以下新品未填写店铺采购数量（店铺分组 / 数量）：" + "、".join(missing_quantity))
        if missing_stores:
            errors.append("以下店铺分组不存在：" + "、".join(missing_stores))
        if errors:
            db.rollback()
            raise HTTPException(status_code=400, detail="；".join(errors))
        if not grouped:
            db.rollback()
            raise HTTPException(status_code=400, detail="所选新品没有有效的店铺采购数量，无法生成补货单")

        created_orders = []
        total_items = 0
        for gid, group in grouped.items():
            order_number = generate_replenishment_order_number()
            db.execute(text("""
                INSERT INTO replenishment_orders (tenant_id, order_number, store_group_id, status, notes,
                    created_by, created_at, updated_at)
                VALUES (:tid, :num, :gid, 'pending', :notes, :uid, NOW(), NOW())
            """), {"tid": current_user.tenant_id, "num": order_number, "gid": gid,
                   "notes": payload.notes, "uid": current_user.id})
            order_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()

            item_count = 0
            for product_id, info in group["items"].items():
                db.execute(text("""
                    INSERT INTO replenishment_items (tenant_id, replenishment_order_id, product_id, quantity,
                        notes, created_at, updated_at)
                    VALUES (:tid, :oid, :pid, :qty, :notes, NOW(), NOW())
                """), {"tid": current_user.tenant_id, "oid": order_id, "pid": product_id,
                       "qty": info["qty"], "notes": None})
                item_count += 1
                total_items += 1
            log_order_create(
                db, current_user.tenant_id, current_user.id, current_user.nickname or current_user.username,
                "replenishment", order_id, order_number,
                {"操作": "开发机器人生成", "店铺分组": group["name"], "明细数量": item_count},
            )
            created_orders.append({
                "id": order_id,
                "order_number": order_number,
                "store_group_id": gid,
                "store_group_name": group["name"],
                "item_count": item_count,
            })

        db.commit()
        return {
            "success": True,
            "data": {
                "orders": created_orders,
                "order_count": len(created_orders),
                "item_count": total_items,
                # 兼容原单张补货单返回字段
                "id": created_orders[0]["id"] if len(created_orders) == 1 else None,
                "order_number": created_orders[0]["order_number"] if len(created_orders) == 1 else None,
                "store_group_name": created_orders[0]["store_group_name"] if len(created_orders) == 1 else "",
            },
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"开发机器人生成补货单失败: {e}")
        raise HTTPException(status_code=500, detail=f"生成补货单失败: {str(e)}")


@router.post("/projects/{record_id}/purchase-order")
async def create_purchase_order_from_dev(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """点击「采购」按钮：按店铺分组采购数量在进销存采购管理创建采购单（状态 draft）。
    明细：店铺分组 = 添加新品选择的分组，数量 = 采购数量，备注 = 采购备注（仓库备注）"""
    item = _get_by_record_id(db, record_id, current_user.tenant_id)
    if not item:
        raise HTTPException(status_code=404, detail="记录不存在")
    if (item.purchased or "") == "已生成采购单":
        raise HTTPException(status_code=400, detail="该新品已生成采购单，请勿重复操作")
    try:
        product_id = _resolve_product_id(db, current_user.tenant_id, item)
        quantities = _parse_purchase_items(item.store_quantity_json)
        notes = (item.warehouse_note or "").strip() or None
        order_number = f"PO{datetime.now().strftime('%Y%m%d%H%M%S')}{random.randint(100, 999)}"
        unit_price = float(item.purchase_cost or 0)
        db.execute(text("""
            INSERT INTO purchase_orders (tenant_id, order_number, total_amount, status, notes, created_by, created_at, updated_at)
            VALUES (:tid, :num, 0, 'draft', :notes, :uid, NOW(), NOW())
        """), {"tid": current_user.tenant_id, "num": order_number, "notes": notes, "uid": current_user.id})
        order_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()

        count = 0
        for q in quantities:
            store = str(q.get("store") or "").strip()
            try:
                qty = int(q.get("quantity") or 0)
            except (TypeError, ValueError):
                qty = 0
            if qty <= 0:
                continue
            gid_row = db.execute(text(
                "SELECT id FROM store_groups WHERE tenant_id = :tid AND name = :name AND deleted_at IS NULL ORDER BY id LIMIT 1"
            ), {"tid": current_user.tenant_id, "name": store}).fetchone()
            db.execute(text("""
                INSERT INTO purchase_order_items (purchase_order_id, product_id, quantity, unit_price, total_price,
                    notes, store_group_id, created_at, updated_at)
                VALUES (:oid, :pid, :qty, :price, :total, :notes, :gid, NOW(), NOW())
            """), {"oid": order_id, "pid": product_id, "qty": qty, "price": unit_price,
                   "total": qty * unit_price, "notes": notes, "gid": gid_row[0] if gid_row else None})
            count += 1
        if count == 0:
            db.rollback()
            raise HTTPException(status_code=400, detail="该新品未填写店铺分组与采购数量，无法生成采购单")

        item.purchased = "已生成采购单"
        db.commit()
        return {"success": True, "data": {"order_id": order_id, "order_number": order_number, "item_count": count}}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"开发机器人生成采购单失败: {e}")
        raise HTTPException(status_code=500, detail=f"生成采购单失败: {str(e)}")


# ==================== 飞书文档预览 ====================

import re
from urllib.parse import unquote

import httpx

from services.feishu_service import get_dev_access_token

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"


def _parse_feishu_url(url: str) -> tuple[str, str]:
    """从飞书链接中提取 (类型, token)。支持 wiki / docx / docs 链接"""
    url = url.strip()
    m = re.search(r"/wiki/([A-Za-z0-9]+)", url)
    if m:
        return "wiki", m.group(1)
    m = re.search(r"/docx/([A-Za-z0-9]+)", url)
    if m:
        return "docx", m.group(1)
    m = re.search(r"/docs/([A-Za-z0-9]+)", url)
    if m:
        return "docs", m.group(1)
    return "", ""


# 明显采购链接域名：文档预览中仅采购部（及管理员）可见，其他部门屏蔽
_PURCHASE_DOMAINS = (
    "1688.com", "taobao.com", "tmall.com", "alibaba.com", "aliexpress.com",
    "dhgate.com", "made-in-china.com", "globalsources.com", "pinduoduo.com",
    "yangkeduo.com",
)

# 匹配文本中的 URL（http/www 开头）或不带协议的采购域名链接
# 排除字符集含全角括号（）、书名号等中文标点，避免 URL 尾部粘连中文说明
_PURCHASE_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s，。、；！？,;；\"'）)】\]（《〉]+"
    r"|(?:[A-Za-z0-9-]+\.)*(?:1688|taobao|tmall|alibaba|aliexpress|dhgate|made-in-china|globalsources|pinduoduo|yangkeduo)\.com(?:/[^\s，。、；！？,;；\"'）)】\]（《〉]*)?",
    re.IGNORECASE,
)

_PURCHASE_LINK_MASK = "【采购链接，仅采购部可见】"


def _mask_purchase_links(content: str) -> tuple[str, int]:
    """屏蔽文本中的采购链接，返回 (屏蔽后文本, 屏蔽数量)"""
    count = 0

    def _repl(m: "re.Match") -> str:
        nonlocal count
        seg = m.group(0)
        if any(d in seg.lower() for d in _PURCHASE_DOMAINS):
            count += 1
            return _PURCHASE_LINK_MASK
        return seg

    return _PURCHASE_URL_RE.sub(_repl, content), count


# docx 块类型 -> 该块存放文本 elements 的字段名
_DOC_TEXT_FIELDS = {2: "text", 12: "bullet", 13: "ordered", 14: "code", 15: "quote", 17: "todo"}


async def _fetch_doc_elements(client: "httpx.AsyncClient", headers: dict, doc_token: str) -> List[dict]:
    """拉取文档块结构（分页遍历全部块），按顺序输出 [{type:'text',content}| {type:'image',file_token}]"""
    items: List[dict] = []
    page_token = ""
    while True:
        params: dict = {"page_size": 500}
        if page_token:
            params["page_token"] = page_token
        resp = await client.get(
            f"{FEISHU_API_BASE}/docx/v1/documents/{doc_token}/blocks",
            params=params,
            headers=headers,
        )
        data = resp.json()
        if data.get("code") != 0:
            raise HTTPException(status_code=502, detail=f"读取飞书文档结构失败: {data.get('msg')}")
        payload = data.get("data", {})
        items.extend(payload.get("items") or [])
        page_token = payload.get("page_token") or ""
        if not payload.get("has_more"):
            break
    block_map = {b.get("block_id"): b for b in items}

    elements: List[dict] = []

    def walk(block_id: str, depth: int):
        block = block_map.get(block_id)
        if not block or depth > 8:  # 表格/分组嵌套较深，放宽深度限制
            return
        bt = block.get("block_type")
        if bt == 27:  # 图片块
            image_token = (block.get("image") or {}).get("token")
            if image_token:
                elements.append({"type": "image", "file_token": image_token})
        elif bt in _DOC_TEXT_FIELDS:
            text = ""
            for el in (block.get(_DOC_TEXT_FIELDS[bt]) or {}).get("elements", []) or []:
                run = el.get("text_run") or {}
                run_text = run.get("content", "") or ""
                # 超链接样式的文本块：把真实链接 URL 附加到文本（采购部可见链接目标）
                link_url = ((run.get("text_element_style") or {}).get("link") or {}).get("url") or ""
                if link_url:
                    link_url = unquote(link_url)
                    if link_url not in run_text:
                        run_text = f"{run_text}（{link_url}）" if run_text.strip() else link_url
                text += run_text
            if text.strip():
                elements.append({"type": "text", "content": text.strip()})
        for child in block.get("children") or []:
            walk(child, depth + 1)

    # 根块 block_id 与 document_id 相同；找不到时退化为顶层块（parent 为文档 ID）
    if doc_token in block_map:
        walk(doc_token, 0)
    else:
        for b in items:
            if b.get("parent_id") == doc_token:
                walk(b.get("block_id"), 1)
    return elements


@router.get("/projects/{record_id}/doc")
async def get_project_doc(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """读取记录对应飞书文档的内容（文本+图片按文档顺序，用于卡片悬停预览）"""
    try:
        item = _get_by_record_id(db, record_id, current_user.tenant_id)
        if not item:
            raise HTTPException(status_code=404, detail="记录不存在")
        if not item.doc_link:
            return {"success": True, "data": {"doc_name": item.doc_name, "doc_link": None, "elements": [], "content": "", "message": "该记录没有文档链接"}}

        doc_type, token = _parse_feishu_url(item.doc_link)
        if not token:
            return {"success": True, "data": {"doc_name": item.doc_name, "doc_link": item.doc_link, "elements": [], "content": "", "message": "无法识别的文档链接格式"}}

        headers = {"Authorization": f"Bearer {await get_dev_access_token()}"}
        async with httpx.AsyncClient(timeout=20) as client:
            # wiki 链接需要先解析为真实文档 token
            if doc_type == "wiki":
                resp = await client.get(
                    f"{FEISHU_API_BASE}/wiki/v2/spaces/get_node",
                    params={"token": token},
                    headers=headers,
                )
                data = resp.json()
                if data.get("code") != 0:
                    raise HTTPException(status_code=502, detail=f"解析飞书文档节点失败: {data.get('msg')}")
                node = data.get("data", {}).get("node", {})
                obj_type = node.get("obj_type", "")
                obj_token = node.get("obj_token", "")
                if obj_type != "docx":
                    return {"success": True, "data": {"doc_name": item.doc_name, "doc_link": item.doc_link, "elements": [], "content": "", "message": f"暂不支持预览 {obj_type or '未知'} 类型文档，请点击打开"}}
                token = obj_token

            elements = await _fetch_doc_elements(client, headers, token)

        # 采购链接权限：1688 等明显采购链接仅采购部（及管理员）可见，其他部门屏蔽
        can_view_purchase_links = _is_admin_user(db, current_user) or "采购部" in get_user_department_names(db, current_user)
        links_hidden = 0
        if not can_view_purchase_links:
            for el in elements:
                if el["type"] == "text":
                    el["content"], n = _mask_purchase_links(el["content"])
                    links_hidden += n

        content = "\n".join([e["content"] for e in elements if e["type"] == "text"])
        return {
            "success": True,
            "data": {
                "doc_name": item.doc_name,
                "doc_link": item.doc_link,
                "elements": elements,
                "content": content,
                "links_hidden": links_hidden,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"读取飞书文档失败: {e}")
        raise HTTPException(status_code=500, detail=f"读取飞书文档失败: {str(e)}")


@router.get("/doc-image/{file_token}")
async def get_doc_image(file_token: str):
    """飞书文档图片代理：后端持 token 下载图片并转发（file_token 不可枚举，故不做用户鉴权，供 <img> 标签直接引用）"""
    try:
        headers = {"Authorization": f"Bearer {await get_dev_access_token()}"}
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{FEISHU_API_BASE}/drive/v1/medias/{file_token}/download",
                headers=headers,
            )
        if resp.status_code != 200:
            try:
                detail = resp.json().get("msg") or f"HTTP {resp.status_code}"
            except Exception:
                detail = f"HTTP {resp.status_code}"
            raise HTTPException(status_code=502, detail=f"下载文档图片失败: {detail}")
        media_type = (resp.headers.get("content-type") or "image/jpeg").split(";")[0]
        if not media_type.startswith("image/"):
            media_type = "image/jpeg"
        return Response(content=resp.content, media_type=media_type)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"下载文档图片失败: {e}")
        raise HTTPException(status_code=500, detail=f"下载文档图片失败: {str(e)}")


# 飞书附件代理的 HEIC→JPEG 转换结果小缓存（避免同一张图每次翻页重复转码）
_FEISHU_IMG_CONVERT_CACHE: dict = {}
_FEISHU_IMG_CACHE_MAX = 16


@router.get("/attachment-image/{table_id}/{file_token}")
async def get_attachment_image(table_id: str, file_token: str):
    """飞书多维表附件图片代理：附件下载需带 extra(bitablePerm) 参数，后端持 token 下载转发
    （file_token 不可枚举，与 doc-image 同安全级别，供 <img> 标签直接引用）。
    HEIC/HEIF 原件会自动转成 JPEG 返回，解决浏览器无法解码的问题。"""
    import json as _json
    from services.image_utils import is_heic, heic_to_jpeg
    if not re.match(r"^tbl[a-zA-Z0-9]+$", table_id) or not re.match(r"^[a-zA-Z0-9]+$", file_token):
        raise HTTPException(status_code=400, detail="参数格式非法")
    cache_key = f"{table_id}:{file_token}"
    try:
        cached = _FEISHU_IMG_CONVERT_CACHE.get(cache_key)
        if cached is not None:
            return Response(
                content=cached,
                media_type="image/jpeg",
                headers={"Cache-Control": "public, max-age=86400"},
            )
        headers = {"Authorization": f"Bearer {await get_dev_access_token()}"}
        extra = _json.dumps({"bitablePerm": {"tableId": table_id}})
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.get(
                f"{FEISHU_API_BASE}/drive/v1/medias/{file_token}/download",
                headers=headers,
                params={"extra": extra},
            )
        if resp.status_code != 200:
            try:
                detail = resp.json().get("msg") or f"HTTP {resp.status_code}"
            except Exception:
                detail = f"HTTP {resp.status_code}"
            raise HTTPException(status_code=502, detail=f"下载附件图片失败: {detail}")
        content = resp.content
        media_type = (resp.headers.get("content-type") or "image/jpeg").split(";")[0]
        if is_heic(content):
            try:
                content = await asyncio.to_thread(heic_to_jpeg, content)
                media_type = "image/jpeg"
                if len(_FEISHU_IMG_CONVERT_CACHE) >= _FEISHU_IMG_CACHE_MAX:
                    _FEISHU_IMG_CONVERT_CACHE.pop(next(iter(_FEISHU_IMG_CONVERT_CACHE)))
                _FEISHU_IMG_CONVERT_CACHE[cache_key] = content
            except Exception as conv_err:
                logger.error(f"飞书附件 HEIC 转换失败({file_token}): {conv_err}")
                raise HTTPException(status_code=502, detail=f"附件为 HEIC 格式且转换失败: {conv_err}")
        if not media_type.startswith("image/"):
            media_type = "image/jpeg"
        return Response(
            content=content,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=86400"},
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"下载附件图片失败: {e}")
        raise HTTPException(status_code=500, detail=f"下载附件图片失败: {str(e)}")


# ==================== 飞书多维表回传 / 双向同步 ====================

from services import feishu_product_sync as _fs_sync


def _can_sync_feishu(db: Session, user: User) -> bool:
    """整表同步权限：管理员 / 管理层 / TSA 部门"""
    if _is_admin_user(db, user):
        return True
    depts = set(get_user_department_names(db, user))
    return bool(depts & {"管理层", "TSA部门"})


def _require_sync_permission(db: Session, user: User) -> None:
    if not _can_sync_feishu(db, user):
        raise HTTPException(status_code=403, detail="仅管理员、管理层或 TSA 部门可执行飞书同步")


async def _sync_access_token() -> str:
    try:
        return await get_dev_access_token()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"获取飞书凭证失败: {e}")


# 飞书整表拉取耗时较长（飞书分页响应约 3MB/页 × 11 页），改为后台任务 + 轮询，
# 避免被 nginx 默认 60s proxy_read_timeout 截断成 504。
_PULL_JOBS: dict = {}
_PULL_TASKS: dict = {}  # 持有后台任务强引用，避免事件循环提前回收 task


def _pull_job_worker(job_id: str, tenant_id: int, token: str) -> None:
    """在独立线程里执行整个拉取任务。

    原因：拉取末段有批量写库/提交（首次同步会补齐 4000+ 条 feishu_record_id 并新建 900+ 条），
    同步 SQLAlchemy 调用如果在主事件循环里执行会阻塞轮询接口 60s+，前端 30s 轮询超时误报“同步失败”。
    放到工作线程后，主事件循环可持续响应 GET /pull/jobs/{id} 状态查询。
    """
    import asyncio as _aio
    from database.database import SessionLocal

    db = SessionLocal()
    try:
        result = _aio.run(_fs_sync.feishu_pull(db, tenant_id, token))
        _PULL_JOBS[job_id] = {"status": "running", "stage": "writing", "created_at": _PULL_JOBS.get(job_id, {}).get("created_at", time.time())}
        db.commit()
        result.pop("resolved", None)
        _PULL_JOBS[job_id] = {"status": "done", "result": result, "finished_at": time.time()}
    except Exception as e:
        db.rollback()
        logger.error(f"飞书后台拉取任务失败({job_id}): {e}")
        _PULL_JOBS[job_id] = {"status": "error", "error": str(e), "finished_at": time.time()}
    finally:
        db.close()


async def _run_pull_job(job_id: str, tenant_id: int, token: str) -> None:
    await asyncio.to_thread(_pull_job_worker, job_id, tenant_id, token)


@router.post("/projects/feishu-sync/pull/async")
async def feishu_sync_pull_start(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """启动飞书 -> 本地后台拉取任务，返回 job_id 供轮询。"""
    _require_sync_permission(db, current_user)
    token = await _sync_access_token()
    # 清理 30 分钟前的任务记录
    now = time.time()
    for jid in [k for k, v in list(_PULL_JOBS.items()) if now - (v.get("finished_at") or now) > 1800]:
        _PULL_JOBS.pop(jid, None)
        _PULL_TASKS.pop(jid, None)
    job_id = uuid.uuid4().hex
    _PULL_JOBS[job_id] = {"status": "running", "created_at": now}
    _PULL_TASKS[job_id] = asyncio.create_task(_run_pull_job(job_id, current_user.tenant_id, token))
    return {"success": True, "data": {"job_id": job_id}}


@router.get("/projects/feishu-sync/pull/jobs/{job_id}")
async def feishu_sync_pull_status(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_sync_permission(db, current_user)
    job = _PULL_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="同步任务不存在或已过期，请重新点击同步飞书")
    return {"success": True, "data": job}


# ==================== 领星在售 Listing -> 开发机器人导入 ====================

from services.lingxing_dev_import import build_preview, run_import


class LingxingImportRunRequest(BaseModel):
    create_products: bool = True


_LX_IMPORT_JOBS: dict = {}
_LX_IMPORT_TASKS: dict = {}


def _lx_import_job_worker(job_id: str, tenant_id: int, create_products: bool) -> None:
    """在线程中执行批量导入，避免长事务/产品匹配阻塞 FastAPI 事件循环。"""
    from database.database import SessionLocal

    db = SessionLocal()
    try:
        def on_progress(p: dict) -> None:
            job = _LX_IMPORT_JOBS.get(job_id)
            if job is None:
                return
            job.update(p)
            job["status"] = "running"
            job["tenant_id"] = tenant_id
            job["updated_at"] = time.time()

        result = run_import(
            db,
            tenant_id,
            create_products=create_products,
            progress=None,
            on_progress=on_progress,
        )
        _LX_IMPORT_JOBS[job_id] = {
            "status": "done",
            "tenant_id": tenant_id,
            "progress": {
                "stage": "done",
                "processed": result.get("candidate_new_names", result.get("inserted", 0)),
                "total": result.get("candidate_new_names", 0),
                "inserted": result.get("inserted", 0),
                "product_linked": result.get("product_linked", 0),
                "product_created": result.get("product_created", 0),
                "failed": result.get("failed", 0),
            },
            "result": result,
            "finished_at": time.time(),
        }
    except Exception as e:
        db.rollback()
        logger.error(f"领星导入开发机器人后台任务失败({job_id}): {e}", exc_info=True)
        _LX_IMPORT_JOBS[job_id] = {
            "status": "error",
            "tenant_id": tenant_id,
            "error": str(e),
            "finished_at": time.time(),
        }
    finally:
        db.close()


async def _run_lx_import_job(job_id: str, tenant_id: int, create_products: bool) -> None:
    await asyncio.to_thread(_lx_import_job_worker, job_id, tenant_id, create_products)


@router.get("/projects/lingxing-import/preview")
def lingxing_import_preview(
    count_like_fallback: bool = Query(True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """预览领星在售 Listing 按中文名折叠后，将新增/跳过/新建产品的数量。"""
    _require_sync_permission(db, current_user)
    data = build_preview(db, current_user.tenant_id, count_like_fallback=count_like_fallback)
    return {"success": True, "data": data}


@router.post("/projects/lingxing-import/run/async")
async def lingxing_import_run_start(
    payload: LingxingImportRunRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """启动领星 -> 开发机器人导入后台任务，返回 job_id 供轮询。"""
    _require_sync_permission(db, current_user)

    now = time.time()
    for jid in [k for k, v in list(_LX_IMPORT_JOBS.items()) if now - (v.get("finished_at") or now) > 1800]:
        _LX_IMPORT_JOBS.pop(jid, None)
        _LX_IMPORT_TASKS.pop(jid, None)

    if any(
        j.get("status") == "running" and j.get("tenant_id") == current_user.tenant_id
        for j in _LX_IMPORT_JOBS.values()
    ):
        raise HTTPException(status_code=409, detail="当前租户已有领星导入任务正在执行，请等待完成")

    job_id = uuid.uuid4().hex
    _LX_IMPORT_JOBS[job_id] = {
        "status": "running",
        "stage": "starting",
        "processed": 0,
        "total": 0,
        "inserted": 0,
        "product_linked": 0,
        "product_created": 0,
        "failed": 0,
        "tenant_id": current_user.tenant_id,
        "created_at": now,
    }
    _LX_IMPORT_TASKS[job_id] = asyncio.create_task(
        _run_lx_import_job(job_id, current_user.tenant_id, payload.create_products)
    )
    return {"success": True, "data": {"job_id": job_id}}


@router.get("/projects/lingxing-import/jobs/{job_id}")
async def lingxing_import_run_status(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_sync_permission(db, current_user)
    job = _LX_IMPORT_JOBS.get(job_id)
    if not job or job.get("tenant_id") != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="导入任务不存在或已过期，请重新打开领星导入")
    return {"success": True, "data": job}


@router.post("/projects/{record_id}/push-to-feishu")
async def push_project_to_feishu(
    record_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """单条回传飞书：已有飞书记录则更新，没有则新建并记录 feishu_record_id。"""
    item = _get_by_record_id(db, record_id, current_user.tenant_id)
    if not item:
        raise HTTPException(status_code=404, detail="记录不存在")
    token = await _sync_access_token()
    try:
        stats = await _fs_sync.feishu_push(db, current_user.tenant_id, token, [item.record_id])
        db.commit()
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"回传飞书失败: {e}")
        raise HTTPException(status_code=502, detail=f"回传飞书失败: {e}")
    res = stats.get("results", {}).get(item.record_id)
    if not res:
        reason = (stats.get("failed") or ["未知原因"])[0]
        raise HTTPException(status_code=502, detail=f"回传飞书失败: {reason}")
    return {
        "success": True,
        "data": {
            "mode": res.get("mode"),
            "record_id": res.get("feishu_record_id") or item.feishu_record_id or item.record_id,
            "fields_filled": res.get("fields", 0),
            "images_attached": res.get("attachments", 0),
            "warnings": stats.get("warnings", []),
        },
    }


@router.post("/projects/feishu-sync/pull")
async def feishu_sync_pull(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """飞书 -> 机器人拉取（双向同步第一步）：更新本地并返回待回传清单。"""
    _require_sync_permission(db, current_user)
    token = await _sync_access_token()
    try:
        result = await _fs_sync.feishu_pull(db, current_user.tenant_id, token)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"飞书同步拉取失败: {e}")
        raise HTTPException(status_code=502, detail=f"飞书同步拉取失败: {e}")
    result.pop("resolved", None)
    return {"success": True, "data": result}


class FeishuSyncPushBody(BaseModel):
    record_ids: List[str]


@router.post("/projects/feishu-sync/push")
async def feishu_sync_push(
    body: FeishuSyncPushBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """机器人 -> 飞书回传（双向同步第二步）：分批推送指定记录。"""
    _require_sync_permission(db, current_user)
    if not body.record_ids:
        return {"success": True, "data": {"pushed": 0, "created": 0, "updated": 0, "failed": [], "warnings": []}}
    token = await _sync_access_token()
    try:
        stats = await _fs_sync.feishu_push(db, current_user.tenant_id, token, body.record_ids)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"飞书同步回传失败: {e}")
        raise HTTPException(status_code=502, detail=f"飞书同步回传失败: {e}")
    return {
        "success": True,
        "data": {
            "pushed": stats.get("pushed", 0),
            "created": stats.get("created", 0),
            "updated": stats.get("updated", 0),
            "failed": stats.get("failed", []),
            "warnings": stats.get("warnings", []),
        },
    }


@router.post("/projects/feishu-sync")
async def sync_feishu_bidirectional(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """飞书多维表双向同步（一键版）：先拉取合并，再把待回传记录推送/更新到飞书。"""
    _require_sync_permission(db, current_user)
    token = await _sync_access_token()
    try:
        pull = await _fs_sync.feishu_pull(db, current_user.tenant_id, token)
        pending_ids = [p["record_id"] for p in pull.get("pending", [])]
        if pending_ids:
            stats = await _fs_sync.feishu_push(
                db,
                current_user.tenant_id,
                token,
                pending_ids,
                resolved=pull.get("resolved"),
                warnings=pull.get("warnings", []),
            )
        else:
            stats = {
                "pushed": 0, "created": 0, "updated": 0, "failed": [],
                "attachments_uploaded": 0, "warnings": pull.get("warnings", []),
            }
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"飞书双向同步失败: {e}")
        raise HTTPException(status_code=502, detail=f"飞书双向同步失败: {e}")

    return {
        "success": True,
        "data": {
            "feishu_total": pull.get("feishu_total", 0),
            "local_total": pull.get("local_total", 0),
            "feishu_updated": pull.get("feishu_updated", 0),
            "feishu_created": pull.get("feishu_created", 0),
            "pushed": stats.get("pushed", 0),
            "created": stats.get("created", 0),
            "updated": stats.get("updated", 0),
            "push_failed": stats.get("failed", [])[:10],
            "warnings": stats.get("warnings", []),
        },
    }
