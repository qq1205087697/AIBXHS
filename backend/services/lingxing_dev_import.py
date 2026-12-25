# -*- coding: utf-8 -*-
"""领星在售 Listing -> 开发机器人（ad_product_info）导入服务

业务规则（2026-12-21 确认）：
1. 只处理 lingxing_listing_snapshots 中 status=1、未软删、local_name 非空的在售行；
2. 按「归一化中文品名」折叠：同一个中文名在多个店铺/站点/MSKU/ASIN 下的多个 offer
   只生成一条开发机器人记录，全部 offer 聚合写入 lingxing_data；
3. 开发机器人中**任意来源**已存在相同中文名（TRIM + 空白归一）的，一律跳过、不新建；
4. 产品管理 products 的编码匹配复用
   product_development._match_or_create_product_code：
   精确同名 -> LIKE 包含 -> 都没有才新建 finished 成品，保证不产生同名产品；
5. 批量导入绕过 HTTP 新建链路的补货单/站内通知/选品审批/店铺绑定等副作用。

幂等：
- 应用层先加载租户全部已有中文名做跳过集合；
- 数据库唯一索引 uk_adp_tenant_lx_name(tenant_id, lingxing_name_key) 兜底；
- 重复执行不会产生重复开发机器人记录（已存在的名字全部 skip）。
"""
from __future__ import annotations

import json
import logging
import random
import re
import string
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from models.ad_product_info import AdProductInfo

logger = logging.getLogger(__name__)

# 中文名归一化键最大长度（与 lingxing_name_key VARCHAR(191) 对齐）
NAME_KEY_MAX = 191
# 竞品 ASIN / 关联店铺写入主字段的最大数量（全量在 lingxing_data JSON 中保留）
MAX_COMPETITOR_ASINS = 50
MAX_RELATED_STORES = 30
# 分块提交大小
DEFAULT_CHUNK = 50

# 从快照表读取的 offer 字段（显式列，避免 ORM 全列加载）
_OFFER_COLUMNS = """
    sid, store_name, marketplace, seller_sku, asin, parent_asin,
    local_name, item_name, small_image_url, currency_code, price,
    last_star, review_num, quantity, afn_fulfillable_quantity,
    thirty_volume, thirty_amount, open_date, open_date_display
"""


# ----------------------------------------------------------------------------- #
# 名称归一化与 record_id
# ----------------------------------------------------------------------------- #
def normalize_name(value: Any) -> str:
    """中文名归一化：全角空格转普通空格、合并连续空白、去首尾空白、截断到索引长度。

    不做大小写/中英文别名/括号后缀折叠，避免把不同产品错误合并
    （例如「奶瓶粉红熊蛋糕装饰 (1)」可能是领星侧独立配对的不同商品）。
    """
    if value is None:
        return ""
    s = str(value).replace("　", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:NAME_KEY_MAX]


def _generate_record_id(db: Session, tenant_id: int) -> str:
    """生成与飞书风格一致的 rec+8 位随机副键，确保租户内不冲突。"""
    while True:
        rid = "rec" + "".join(random.choices(string.ascii_letters + string.digits, k=8))
        exists = db.query(AdProductInfo.id).filter(
            AdProductInfo.tenant_id == tenant_id,
            AdProductInfo.record_id == rid,
        ).first()
        if not exists:
            return rid


# ----------------------------------------------------------------------------- #
# 数据加载与折叠
# ----------------------------------------------------------------------------- #
def _existing_name_keys(db: Session, tenant_id: int) -> Set[str]:
    rows = db.execute(text("""
        SELECT product_name_zh FROM ad_product_info
        WHERE tenant_id = :t AND deleted_at IS NULL
          AND product_name_zh IS NOT NULL AND TRIM(product_name_zh) <> ''
    """), {"t": tenant_id}).fetchall()
    return {normalize_name(r[0]) for r in rows if normalize_name(r[0])}


def _load_on_sale_offers(db: Session, tenant_id: int) -> List[Dict[str, Any]]:
    rows = db.execute(text(f"""
        SELECT {_OFFER_COLUMNS}
        FROM lingxing_listing_snapshots
        WHERE tenant_id = :t
          AND status = 1
          AND deleted_at IS NULL
          AND local_name IS NOT NULL
          AND TRIM(local_name) <> ''
        ORDER BY sid, seller_sku
    """), {"t": tenant_id}).mappings().all()
    return [dict(r) for r in rows]


def _group_offers(offers: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    groups: Dict[str, Dict[str, Any]] = {}
    for o in offers:
        key = normalize_name(o.get("local_name"))
        if not key:
            continue
        g = groups.setdefault(key, {"name": key, "offers": []})
        g["offers"].append(o)
    return groups


def _pick_representative(offers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """挑选代表性 offer 用于英文标题/主图/价格：优先 US 站点，其次英文标题字符最多。"""
    def score(o: Dict[str, Any]) -> Tuple[int, int]:
        mp = str(o.get("marketplace") or "").upper()
        store = str(o.get("store_name") or "").upper()
        us_bonus = 1 if ("US" in mp or store.endswith("-US") or store.endswith("--US")) else 0
        title = str(o.get("item_name") or "")
        ascii_letters = sum(1 for ch in title if ch.isascii() and ch.isalpha())
        return us_bonus, ascii_letters

    return max(offers, key=score)


def parse_listing_open_day(value: Any) -> Optional[date]:
    """解析领星 Listing 商品创建时间的日期部分。

    优先使用 open_date_display（形如 ``2020-09-10 01:30:40 -07:00``，前缀是
    稳定的 ISO 日期）；再兼容 open_date 中的 ``YYYY-MM-DD ...`` 与
    ``DD/MM/YYYY ...``（例如 ``25/07/2019 07:52:29 MEST``）原文。
    """
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None

    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None

    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None

    return None


def _offer_open_day(o: Dict[str, Any]) -> Optional[date]:
    return (
        parse_listing_open_day(o.get("open_date_display"))
        or parse_listing_open_day(o.get("open_date"))
    )


def _group_development_date(offers: List[Dict[str, Any]]) -> Optional[date]:
    """同名聚合记录的开发日期：取全部 offer 中最早的领星商品创建日期。"""
    days = [d for d in (_offer_open_day(o) for o in offers) if d is not None]
    return min(days) if days else None


def _offer_json(o: Dict[str, Any]) -> Dict[str, Any]:
    open_day = _offer_open_day(o)
    return {
        "sid": o.get("sid"),
        "store": o.get("store_name"),
        "marketplace": o.get("marketplace"),
        "msku": o.get("seller_sku"),
        "asin": o.get("asin"),
        "parent_asin": o.get("parent_asin"),
        "price": o.get("price"),
        "currency": o.get("currency_code"),
        "star": o.get("last_star"),
        "reviews": o.get("review_num"),
        "quantity": o.get("quantity"),
        "fba_fulfillable": o.get("afn_fulfillable_quantity"),
        "volume_30d": o.get("thirty_volume"),
        "amount_30d": o.get("thirty_amount"),
        "open_date": o.get("open_date"),
        "open_date_display": o.get("open_date_display"),
        "open_date_day": open_day.isoformat() if open_day else None,
        "image": o.get("small_image_url"),
        "item_name": o.get("item_name"),
    }


def _build_lingxing_data(
    name: str,
    offers: List[Dict[str, Any]],
    development_date: Optional[date] = None,
) -> str:
    rep = _pick_representative(offers)
    if development_date is None:
        development_date = _group_development_date(offers)
    stores: List[Dict[str, Any]] = []
    seen_stores: Set[Any] = set()
    asins: Set[str] = set()
    for o in offers:
        sid = o.get("sid")
        if sid not in seen_stores:
            seen_stores.add(sid)
            stores.append({
                "sid": sid,
                "store_name": o.get("store_name"),
                "marketplace": o.get("marketplace"),
            })
        asin = (o.get("asin") or "").strip()
        if asin:
            asins.add(asin)
    payload = {
        "source": "lingxing_listing",
        "name": name,
        "imported_at": datetime.now().isoformat(timespec="seconds"),
        "development_date": development_date.isoformat() if development_date else None,
        "date_source": "earliest_offer_open_date",
        "offer_count": len(offers),
        "store_count": len(stores),
        "asin_count": len(asins),
        "representative": {
            "sid": rep.get("sid"),
            "store": rep.get("store_name"),
            "marketplace": rep.get("marketplace"),
            "msku": rep.get("seller_sku"),
            "asin": rep.get("asin"),
            "title_en": rep.get("item_name"),
            "image": rep.get("small_image_url"),
            "price": rep.get("price"),
            "currency": rep.get("currency_code"),
        },
        "stores": stores,
        "offers": [_offer_json(o) for o in offers],
    }
    return json.dumps(payload, ensure_ascii=False)


# ----------------------------------------------------------------------------- #
# 预览（不写业务数据；LIKE 兜底计数只对精确未命中的少量名字逐个查询）
# ----------------------------------------------------------------------------- #
def build_preview(db: Session, tenant_id: int, count_like_fallback: bool = True) -> Dict[str, Any]:
    """返回导入预演数字。count_like_fallback=False 时跳过 LIKE 兜底产品计数（更快）。"""
    total_on_sale = db.execute(text("""
        SELECT COUNT(*) FROM lingxing_listing_snapshots
        WHERE tenant_id=:t AND status=1 AND deleted_at IS NULL
    """), {"t": tenant_id}).scalar() or 0
    empty_name_offers = db.execute(text("""
        SELECT COUNT(*) FROM lingxing_listing_snapshots
        WHERE tenant_id=:t AND status=1 AND deleted_at IS NULL
          AND (local_name IS NULL OR TRIM(local_name) = '')
    """), {"t": tenant_id}).scalar() or 0

    offers = _load_on_sale_offers(db, tenant_id)
    groups = _group_offers(offers)
    existing_keys = _existing_name_keys(db, tenant_id)

    new_keys = sorted(k for k in groups if k not in existing_keys)
    skip_keys = [k for k in groups if k in existing_keys]
    new_offer_count = sum(len(groups[k]["offers"]) for k in new_keys)
    skip_offer_count = sum(len(groups[k]["offers"]) for k in skip_keys)

    # 产品管理精确同名集合
    product_rows = db.execute(text("""
        SELECT DISTINCT TRIM(name) FROM products
        WHERE tenant_id=:t AND deleted_at IS NULL
          AND name IS NOT NULL AND TRIM(name) <> ''
    """), {"t": tenant_id}).fetchall()
    product_names = {normalize_name(r[0]) for r in product_rows}

    exact_match = [k for k in new_keys if k in product_names]
    no_exact = [k for k in new_keys if k not in product_names]

    like_match: List[str] = []
    would_create: List[str] = []
    if count_like_fallback:
        for key in no_exact:
            # 与 _match_or_create_product_code 相同的 LIKE 包含兜底
            row = db.execute(text("""
                SELECT 1 FROM products
                WHERE tenant_id=:t AND deleted_at IS NULL AND name LIKE :kw
                LIMIT 1
            """), {"t": tenant_id, "kw": f"%{key}%"}).first()
            (like_match if row else would_create).append(key)

    return {
        "tenant_id": tenant_id,
        "on_sale_offers": int(total_on_sale),
        "empty_name_offers": int(empty_name_offers),
        "distinct_names": len(groups),
        "skipped_existing_names": len(skip_keys),
        "skipped_existing_offers": skip_offer_count,
        "new_names": len(new_keys),
        "new_offers": new_offer_count,
        "product_exact_match": len(exact_match),
        "product_like_fallback_match": len(like_match),
        "product_would_create": len(would_create),
        "would_create_names_sample": would_create[:30],
        "new_names_sample": new_keys[:30],
    }


# ----------------------------------------------------------------------------- #
# 执行导入
# ----------------------------------------------------------------------------- #
def _match_product_code(
    db: Session,
    tenant_id: int,
    item: AdProductInfo,
    create_products: bool,
) -> Optional[str]:
    if create_products:
        # 复用既有统一入口：精确同名 -> LIKE -> 自动建成品，保证同名产品不重复生成
        from routers.product_development import _match_or_create_product_code
        return _match_or_create_product_code(db, tenant_id, item)

    # 保守模式：只关联精确同名产品，未命中不新建（product_code 留空）
    row = db.execute(text("""
        SELECT product_code FROM products
        WHERE tenant_id=:t AND name=:n AND deleted_at IS NULL
        ORDER BY id LIMIT 1
    """), {"t": tenant_id, "n": item.product_name_zh}).fetchone()
    return row[0] if row and row[0] else None


def run_import(
    db: Session,
    tenant_id: int,
    create_products: bool = True,
    chunk_size: int = DEFAULT_CHUNK,
    progress: Optional[Callable[[str], None]] = print,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """执行导入。返回计数结果；可重复调用（已存在中文名全部跳过）。"""
    def log(msg: str) -> None:
        logger.info(msg)
        if progress:
            progress(msg)

    offers = _load_on_sale_offers(db, tenant_id)
    groups = _group_offers(offers)
    existing_keys = _existing_name_keys(db, tenant_id)
    new_keys = sorted(k for k in groups if k not in existing_keys)

    result = {
        "tenant_id": tenant_id,
        "distinct_names": len(groups),
        "skipped_existing_names": len(groups) - len(new_keys),
        "candidate_new_names": len(new_keys),
        "inserted": 0,
        "product_linked": 0,
        "product_created": 0,
        "date_missing": 0,
        "failed": 0,
        "failed_names": [],
    }
    if not new_keys:
        log("没有需要新增的中文名（全部已存在于开发机器人）。")
        return result

    # 产品新建数按自增 id 水位在结束时统一统计，避免每条额外两次 COUNT 往返
    start_max_product_id = db.execute(text(
        "SELECT COALESCE(MAX(id), 0) FROM products WHERE tenant_id=:t"
    ), {"t": tenant_id}).scalar() or 0

    today = datetime.now().strftime("%Y-%m-%d")
    chunk: List[AdProductInfo] = []

    def flush_chunk(items: List[AdProductInfo]) -> None:
        if not items:
            return
        try:
            db.add_all(items)
            db.commit()
            result["inserted"] += len(items)
        except Exception as batch_err:
            # 分块失败（可能唯一键竞争/单条脏数据）：回滚后逐条重试，隔离坏行
            db.rollback()
            logger.warning("批量提交失败，降级逐条: %s", batch_err)
            for it in items:
                try:
                    db.add(it)
                    db.commit()
                    result["inserted"] += 1
                except Exception as row_err:
                    db.rollback()
                    result["failed"] += 1
                    result["failed_names"].append(it.product_name_zh[:120])
                    logger.warning("导入单条失败 name=%s: %s", it.product_name_zh, row_err)

    total = len(new_keys)

    def emit_progress(stage: str, processed: int) -> None:
        if not on_progress:
            return
        on_progress({
            "stage": stage,
            "processed": processed,
            "total": total,
            "inserted": result["inserted"],
            "product_linked": result["product_linked"],
            "product_created": result["product_created"],
            "failed": result["failed"],
        })

    for idx, key in enumerate(new_keys, 1):
        group_offers = groups[key]["offers"]
        rep = _pick_representative(group_offers)
        development_day = _group_development_date(group_offers)
        if development_day is None:
            result["date_missing"] += 1
        development_date_text = development_day.isoformat() if development_day else today

        asins: List[str] = []
        stores: List[str] = []
        seen_asins: Set[str] = set()
        seen_stores: Set[str] = set()
        for o in group_offers:
            asin = (o.get("asin") or "").strip()
            if asin and asin not in seen_asins:
                seen_asins.add(asin)
                asins.append(asin)
            store = (o.get("store_name") or "").strip()
            if store and store not in seen_stores:
                seen_stores.add(store)
                stores.append(store)

        item = AdProductInfo(
            tenant_id=tenant_id,
            record_id=_generate_record_id(db, tenant_id),
            feishu_record_id=None,
            product_name_zh=key,
            title_en=(str(rep.get("item_name") or "").strip() or None),
            competitors=", ".join(asins[:MAX_COMPETITOR_ASINS]) or None,
            related_store="、".join(stores[:MAX_RELATED_STORES]) or None,
            purchase_date=development_date_text,
            source="lingxing",
            lingxing_name_key=key,
            lingxing_data=_build_lingxing_data(key, group_offers, development_day),
        )

        item.product_code = _match_product_code(db, tenant_id, item, create_products)
        if item.product_code:
            result["product_linked"] += 1

        chunk.append(item)
        if len(chunk) >= chunk_size:
            flush_chunk(chunk)
            chunk = []
            if idx % (chunk_size * 4) == 0 or idx == total:
                log(f"  进度 {idx}/{total}，已新增 {result['inserted']}，"
                    f"关联产品 {result['product_linked']}，新建产品 {result['product_created']}，"
                    f"失败 {result['failed']}")
            emit_progress("running", idx)

    flush_chunk(chunk)
    result["product_created"] = db.execute(text(
        "SELECT COUNT(*) FROM products WHERE tenant_id=:t AND id > :mid"
    ), {"t": tenant_id, "mid": start_max_product_id}).scalar() or 0
    emit_progress("done", total)
    log(f"导入完成：候选新名 {total}，实际新增 {result['inserted']}，"
        f"跳过已有 {result['skipped_existing_names']}，"
        f"关联产品编码 {result['product_linked']}，新建产品 {result['product_created']}，"
        f"失败 {result['failed']}")
    return result


def backfill_imported_dates(
    db: Session,
    tenant_id: int,
    dry_run: bool = True,
    chunk_size: int = 100,
    progress: Optional[Callable[[str], None]] = print,
) -> Dict[str, Any]:
    """按同名 offer 的最早领星创建时间回填已导入记录的 purchase_date。

    同时在 lingxing_data 顶层写入 development_date/date_source，保持主字段与
    聚合 JSON 的口径可追溯。dry_run=True 时只统计和返回样本，不提交事务。
    """
    def log(msg: str) -> None:
        logger.info(msg)
        if progress:
            progress(msg)

    groups = _group_offers(_load_on_sale_offers(db, tenant_id))
    rows = db.execute(text("""
        SELECT id, record_id, lingxing_name_key, product_name_zh, purchase_date
        FROM ad_product_info
        WHERE tenant_id = :t
          AND source = 'lingxing'
          AND deleted_at IS NULL
        ORDER BY id
    """), {"t": tenant_id}).mappings().all()

    result: Dict[str, Any] = {
        "tenant_id": tenant_id,
        "dry_run": dry_run,
        "total": len(rows),
        "would_change": 0,
        "updated": 0,
        "unchanged": 0,
        "missing_snapshot_group": 0,
        "missing_open_date": 0,
        "change_samples": [],
    }
    updates: List[Dict[str, Any]] = []

    for row in rows:
        key = row.get("lingxing_name_key") or normalize_name(row.get("product_name_zh"))
        group = groups.get(key)
        if not group:
            result["missing_snapshot_group"] += 1
            continue

        development_day = _group_development_date(group["offers"])
        if development_day is None:
            result["missing_open_date"] += 1
            continue

        new_date = development_day.isoformat()
        old_date = (row.get("purchase_date") or "").strip()
        if old_date == new_date:
            result["unchanged"] += 1
            continue

        result["would_change"] += 1
        if len(result["change_samples"]) < 30:
            result["change_samples"].append({
                "id": row["id"],
                "record_id": row["record_id"],
                "name": key,
                "old_date": old_date or None,
                "new_date": new_date,
            })
        updates.append({"id": row["id"], "new_date": new_date})

    if dry_run:
        log(f"[dry-run] 领星日期回填：共 {result['total']} 条，将修改 {result['would_change']} 条，"
            f"已正确 {result['unchanged']} 条，缺快照组 {result['missing_snapshot_group']}，"
            f"缺创建时间 {result['missing_open_date']}")
        return result

    for start in range(0, len(updates), chunk_size):
        batch = updates[start:start + chunk_size]
        for item in batch:
            db.execute(text("""
                UPDATE ad_product_info
                SET purchase_date = :new_date,
                    lingxing_data = JSON_SET(
                        COALESCE(lingxing_data, JSON_OBJECT()),
                        '$.development_date', :new_date,
                        '$.date_source', 'earliest_offer_open_date'
                    ),
                    updated_at = NOW()
                WHERE id = :id
                  AND tenant_id = :tenant_id
                  AND source = 'lingxing'
                  AND deleted_at IS NULL
            """), {
                "id": item["id"],
                "new_date": item["new_date"],
                "tenant_id": tenant_id,
            })
        db.commit()
        result["updated"] += len(batch)
        log(f"  日期回填进度 {result['updated']}/{len(updates)}")

    log(f"领星日期回填完成：更新 {result['updated']} 条，已正确 {result['unchanged']} 条，"
        f"缺快照组 {result['missing_snapshot_group']}，缺创建时间 {result['missing_open_date']}")
    return result
