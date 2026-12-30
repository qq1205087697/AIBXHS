# -*- coding: utf-8 -*-
"""清理 platform_products 重复行（按领星唯一口径：店铺 + SKU 唯一）

领星 Listing 唯一键为店铺 sid + seller_sku，本地平台商品应与之对应：
- 同一租户 + 同一平台 + 未删除 + 单店铺行 + SKU 非空 的行，按 (store_id, sku) 分组
- 同一组命中多行即重复：保留字段完整度最高的一行（并列取创建时间最早、id 最小）
- 其他重复行中非空的字段/值合并补到保留行的空字段上，避免清理丢数据
- 其余行软删除（deleted_at = NOW()），清理前把受影响行完整备份到 JSON 文件
- 多店铺数组合并行、SKU 为空的行不参与清理
"""
import json
from datetime import datetime
from typing import Dict, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

TARGET_FIELDS = (
    "title", "description", "bullet_points", "keywords",
    "currency", "price", "cost_price", "status",
)
NUMERIC_FIELDS = {"price", "cost_price"}
# 保留行完整度评估与合并的字段范围
MERGE_FIELDS = TARGET_FIELDS + ("asin", "title_en", "platform_product_id", "spu", "image_url", "images")
COMPLETENESS_FIELDS = TARGET_FIELDS + ("asin", "title_en", "image_url")


def parse_store_ids(raw) -> List[int]:
    """解析 store_id（兼容 JSON 数组、单数字、字符串）"""
    if raw is None:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        try:
            return [int(raw)]
        except Exception:
            return []
    if isinstance(parsed, (int, float)):
        return [int(parsed)]
    if isinstance(parsed, (list, tuple)):
        out = []
        for x in parsed:
            try:
                out.append(int(x))
            except (TypeError, ValueError):
                continue
        return out
    try:
        return [int(parsed)]
    except Exception:
        return []


def _has_value(field: str, value) -> bool:
    if field in NUMERIC_FIELDS:
        return value is not None
    if value is None:
        return False
    return str(value).strip() != ""


def _row_score(row: dict) -> int:
    return sum(1 for f in COMPLETENESS_FIELDS if _has_value(f, row.get(f)))


def plan_cleanup(rows: List[dict]) -> dict:
    """根据行列表生成清理计划（纯函数，便于单测）。

    rows: [{id, product_id, store_ids: [int], sku, created_at, ...字段}]
    返回 {groups: [...], multi_store_skipped, empty_sku_skipped}
    每个 group: {store_id, sku, keeper_id, keeper_product_id, delete_ids,
                 merged: {field: value}, cross_product}
    """
    groups: Dict[tuple, List[dict]] = {}
    skipped_multi = 0
    skipped_empty_sku = 0
    for row in rows:
        store_ids = row.get("store_ids") or []
        sku = str(row.get("sku") or "").strip()
        if len(store_ids) != 1:
            skipped_multi += 1
            continue
        if not sku:
            skipped_empty_sku += 1
            continue
        groups.setdefault((int(store_ids[0]), sku), []).append(row)

    result_groups = []
    for (store_id, sku), items in groups.items():
        if len(items) < 2:
            continue
        ordered = sorted(
            items,
            key=lambda r: (
                -_row_score(r),
                r.get("created_at") or datetime.max,
                int(r.get("id") or 0),
            ),
        )
        keeper = ordered[0]
        others = sorted(ordered[1:], key=lambda r: int(r.get("id") or 0))

        merged: Dict[str, object] = {}
        for field in MERGE_FIELDS:
            if _has_value(field, keeper.get(field)):
                continue
            for other in others:
                if _has_value(field, other.get(field)):
                    merged[field] = other.get(field)
                    break

        result_groups.append({
            "store_id": store_id,
            "sku": sku,
            "keeper_id": int(keeper.get("id")),
            "keeper_product_id": int(keeper.get("product_id") or 0),
            "delete_ids": [int(r.get("id")) for r in others],
            "merged": merged,
            "cross_product": len({int(r.get("product_id") or 0) for r in items}) > 1,
        })

    return {
        "groups": result_groups,
        "multi_store_skipped": skipped_multi,
        "empty_sku_skipped": skipped_empty_sku,
    }


def load_alive_rows(db: Session, tenant_id: int, platform: str = "amazon") -> List[dict]:
    rows = db.execute(text(
        "SELECT id, product_id, tenant_id, platform, store_id, sku, title, title_en, "
        "description, bullet_points, keywords, currency, price, cost_price, status, "
        "asin, platform_product_id, spu, image_url, images, created_at, updated_at "
        "FROM platform_products "
        "WHERE tenant_id = :tid AND platform = :platform AND deleted_at IS NULL "
        "ORDER BY id"
    ), {"tid": tenant_id, "platform": platform}).fetchall()
    out = []
    for r in rows:
        m = dict(r._mapping)
        m["store_ids"] = parse_store_ids(m.get("store_id"))
        out.append(m)
    return out


def cleanup_duplicate_platform_products(db: Session, tenant_id: int = 1,
                                       platform: str = "amazon",
                                       execute: bool = False,
                                       backup_dir: Optional[str] = None) -> dict:
    """按 (store_id, sku) 清理平台商品重复行；execute=False 只生成计划不写库。"""
    rows = load_alive_rows(db, tenant_id, platform)
    plan = plan_cleanup(rows)
    groups = plan["groups"]
    row_by_id = {int(r["id"]): r for r in rows}

    summary = {
        "tenant_id": tenant_id,
        "platform": platform,
        "alive_rows_before": len(rows),
        "duplicate_groups": len(groups),
        "rows_to_delete": sum(len(g["delete_ids"]) for g in groups),
        "keepers_to_update": sum(1 for g in groups if g["merged"]),
        "cross_product_groups": sum(1 for g in groups if g["cross_product"]),
        "multi_store_skipped": plan["multi_store_skipped"],
        "empty_sku_skipped": plan["empty_sku_skipped"],
        "executed": bool(execute),
        "backup_file": None,
        "affected_rows_after_delete": 0,
        "samples": [
            {
                "store_id": g["store_id"],
                "sku": g["sku"],
                "keeper_id": g["keeper_id"],
                "delete_ids": g["delete_ids"],
                "merged_fields": sorted(g["merged"].keys()),
                "cross_product": g["cross_product"],
            }
            for g in groups[:20]
        ],
    }
    if not execute or not groups:
        return summary

    # 1) 备份受影响行完整数据（含 JSON 字段），便于必要时恢复
    backup_records = []
    for g in groups:
        for rid in [g["keeper_id"]] + g["delete_ids"]:
            rec = dict(row_by_id.get(rid) or {})
            backup_records.append(rec)
    backup = {
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tenant_id": tenant_id,
        "platform": platform,
        "plan_groups": groups,
        "rows": backup_records,
    }
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    if backup_dir:
        import os
        os.makedirs(backup_dir, exist_ok=True)
        backup_file = os.path.join(backup_dir, f"platform_products_dup_{tenant_id}_{ts}.json")
        with open(backup_file, "w", encoding="utf-8") as f:
            json.dump(backup, f, ensure_ascii=False, default=str, indent=2)
        summary["backup_file"] = backup_file

    # 2) 合并空字段到保留行
    for g in groups:
        merged = g["merged"]
        if not merged:
            continue
        allowed = [f for f in merged.keys() if f in MERGE_FIELDS]
        if not allowed:
            continue
        params = {f: merged[f] for f in allowed}
        params.update({"id": g["keeper_id"], "tid": tenant_id, "platform": platform})
        set_clause = ", ".join(f"{f} = :{f}" for f in allowed)
        db.execute(text(
            f"UPDATE platform_products SET {set_clause}, updated_at = NOW() "
            "WHERE id = :id AND tenant_id = :tid AND platform = :platform AND deleted_at IS NULL"
        ), params)

    # 3) 软删除多余行
    all_delete_ids = [rid for g in groups for rid in g["delete_ids"]]
    for i in range(0, len(all_delete_ids), 500):
        chunk = all_delete_ids[i:i + 500]
        db.execute(text(
            "UPDATE platform_products SET deleted_at = NOW(), updated_at = NOW() "
            "WHERE tenant_id = :tid AND platform = :platform AND deleted_at IS NULL "
            "AND id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)), {
            "tid": tenant_id, "platform": platform, "ids": chunk,
        })
    db.commit()

    alive_after = db.execute(text(
        "SELECT COUNT(*) FROM platform_products "
        "WHERE tenant_id = :tid AND platform = :platform AND deleted_at IS NULL"
    ), {"tid": tenant_id, "platform": platform}).scalar()
    summary["affected_rows_after_delete"] = int(alive_after or 0)
    return summary
