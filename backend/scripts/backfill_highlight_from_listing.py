# -*- coding: utf-8 -*-
"""从 ERP Listing（/erp/sc/data/mws/listing）回填本地空亮点（highlight）

背景：部分站点/商品 product/search 的 attributes 不返回 title_differentiation，
但 ERP Listing 记录有 title_differentiation（亮点）；已删除 Listing 的行也不走搜索。
之前同步只用 product/search 的亮点，导致这些行 highlight 为空。
本脚本只用 Listing 接口按店铺整店分页（或小店铺按 SKU 批量）取 title_differentiation，
仅补全本地 highlight 为空的行（已有关联记录优先取未删除记录），并写同步日志可按批次撤回。

用法（在 backend 目录执行）：
    python scripts/backfill_highlight_from_listing.py            # 预览统计（不写库）
    python scripts/backfill_highlight_from_listing.py --execute  # 写入并留档
    python scripts/backfill_highlight_from_listing.py --execute --only-store 17
"""
import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from sqlalchemy import bindparam, text  # noqa: E402

from database.database import SessionLocal  # noqa: E402
from services.lingxing_service import (  # noqa: E402
    _listing_int,
    _log_sync_ops_bulk,
    _parse_store_ids,
    build_sid_store_map,
    call_api,
)

LOG_DIR = os.path.join(BACKEND_DIR, "logs")
WRITE_BATCH = 100
LISTING_PAGE = 1000
LISTING_BATCH = 10

_log_file = None


def log(msg: str) -> None:
    global _log_file
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    if _log_file is None:
        os.makedirs(LOG_DIR, exist_ok=True)
        _log_file = open(
            os.path.join(LOG_DIR, f"highlight_backfill_{datetime.now():%Y%m%d}.log"),
            "a", encoding="utf-8",
        )
    try:
        _log_file.write(line + "\n")
        _log_file.flush()
    except Exception:
        pass


def merge_record(rec_map: dict, sku: str, td: str, is_delete: int) -> None:
    old = rec_map.get(sku)
    if old is None or (old[1] == 1 and is_delete != 1):
        rec_map[sku] = (td, is_delete)


def main():
    parser = argparse.ArgumentParser(description="从 ERP Listing 回填本地空亮点")
    parser.add_argument("--tenant-id", type=int, default=1)
    parser.add_argument("--platform", default="amazon")
    parser.add_argument("--execute", action="store_true", help="写入数据库并留档（默认仅预览）")
    parser.add_argument("--only-store", type=int, action="append", default=[])
    parser.add_argument("--operator-name", default="亮点回填")
    args = parser.parse_args()
    tenant_id = args.tenant_id

    db = SessionLocal()
    try:
        sid_map = build_sid_store_map(db)
        rows = db.execute(text(
            "SELECT id, product_id, store_id, sku, highlight FROM platform_products "
            "WHERE tenant_id = :tid AND platform = :platform AND deleted_at IS NULL "
            "AND (highlight IS NULL OR TRIM(highlight) = '')"
        ), {"tid": tenant_id, "platform": args.platform}).fetchall()
    finally:
        db.close()

    items = []
    needed_by_sid: dict = {}
    group_counts: dict = {}
    skipped_no_sku = 0
    skipped_no_sid = 0
    for r in rows:
        row_id, product_id = int(r[0]), int(r[1])
        sku = str(r[3] or "").strip()
        if not sku:
            skipped_no_sku += 1
            continue
        store_ids = _parse_store_ids(r[2])
        if args.only_store and (not store_ids or int(store_ids[0]) not in set(args.only_store)):
            continue
        cands = []
        seen = set()
        for ls in store_ids:
            sid = sid_map.get(int(ls))
            if sid and int(sid) not in seen:
                seen.add(int(sid))
                cands.append(int(sid))
        if not cands:
            skipped_no_sid += 1
            continue
        key = f"store:{int(store_ids[0])}" if store_ids else "nostore"
        items.append({"row_id": row_id, "product_id": product_id, "sku": sku,
                      "old": r[4], "cands": cands, "group": key})
        group_counts[key] = group_counts.get(key, 0) + 1
        for sid in cands:
            needed_by_sid.setdefault(sid, set()).add(sku)

    log("=" * 70)
    log(
        f"亮点回填 启动：模式={'执行' if args.execute else '预览'} 空亮点行 {len(items)} 行，"
        f"涉及 {len(needed_by_sid)} 个领星店铺，跳过空 SKU {skipped_no_sku}、无匹配店铺 {skipped_no_sid}"
    )

    # 1) 拉取各店铺 Listing 的 title_differentiation（只保留需要的 SKU）
    rec_by_sid: dict = {}
    total_calls = 0
    errors = []
    sid_list = sorted(needed_by_sid, key=lambda s: len(needed_by_sid[s]), reverse=True)
    for idx, sid in enumerate(sid_list, 1):
        needed = needed_by_sid[sid]
        rec_map: dict = {}
        calls = 0
        if len(needed) >= 100:
            offset = 0
            while True:
                try:
                    body = call_api("POST", "/erp/sc/data/mws/listing", {
                        "sid": str(sid), "offset": offset, "length": LISTING_PAGE,
                    }, return_body=True)
                    calls += 1
                except Exception as e:  # noqa: BLE001
                    errors.append(f"sid={sid} Listing 分页失败: {e}")
                    log(f"  [sid={sid}] Listing 分页失败: {e}")
                    break
                data = body.get("data") if isinstance(body, dict) else body
                data = data if isinstance(data, list) else []
                for rec in data:
                    if not isinstance(rec, dict):
                        continue
                    sku = str(rec.get("seller_sku") or "").strip()
                    if sku and sku in needed:
                        merge_record(rec_map, sku, str(rec.get("title_differentiation") or "").strip(),
                                     _listing_int(rec.get("is_delete"), 0))
                total = body.get("total") if isinstance(body, dict) else None
                if len(data) < LISTING_PAGE:
                    break
                offset += LISTING_PAGE
                if total is not None:
                    try:
                        if offset >= int(total):
                            break
                    except (TypeError, ValueError):
                        pass
                time.sleep(0.05)
        else:
            skus = sorted(needed)
            for start in range(0, len(skus), LISTING_BATCH):
                chunk = skus[start:start + LISTING_BATCH]
                try:
                    data = call_api("POST", "/erp/sc/data/mws/listing", {
                        "sid": str(sid), "search_field": "seller_sku",
                        "search_value": chunk, "exact_search": 1,
                        "offset": 0, "length": 50,
                    })
                    calls += 1
                except Exception as e:  # noqa: BLE001
                    errors.append(f"sid={sid} Listing 查询失败: {e}")
                    log(f"  [sid={sid}] Listing 查询失败: {e}")
                    data = []
                records = data if isinstance(data, list) else (
                    (data.get("data") if isinstance(data, dict) else []) or []
                )
                for rec in records:
                    if not isinstance(rec, dict):
                        continue
                    sku = str(rec.get("seller_sku") or "").strip()
                    if sku and sku in needed:
                        merge_record(rec_map, sku, str(rec.get("title_differentiation") or "").strip(),
                                     _listing_int(rec.get("is_delete"), 0))
                if start + LISTING_BATCH < len(skus):
                    time.sleep(0.05)
        rec_by_sid[sid] = rec_map
        total_calls += calls
        hit = sum(1 for v in rec_map.values() if v[0])
        log(f"[{idx}/{len(sid_list)}] sid={sid} 需查 {len(needed)} SKU，Listing 调用 {calls} 次，命中带亮点 {hit} 个")
    log(f"Listing 拉取完成：调用 {total_calls} 次，错误 {len(errors)} 条")

    # 2) 计算可回填行（按候选店铺顺序解析；只回填本地空亮点）
    updates_by_group: dict = {}
    for it in items:
        td = ""
        for sid in it["cands"]:
            rec = rec_by_sid.get(sid, {}).get(it["sku"])
            if rec is not None:
                td = rec[0]
                break
        if not td:
            continue
        updates_by_group.setdefault(it["group"], []).append({
            "row_id": it["row_id"], "product_id": it["product_id"],
            "sku": it["sku"], "old": it["old"], "new": td,
        })

    total_to_update = sum(len(v) for v in updates_by_group.values())
    log(f"可回填亮点：{total_to_update} 行，涉及 {len(updates_by_group)} 个店铺分组")
    if not args.execute:
        print(json.dumps({
            "dry_run": True, "empty_highlight_rows": len(items),
            "rows_to_update": total_to_update, "groups": len(updates_by_group),
            "lingxing_calls": total_calls, "errors": len(errors),
        }, ensure_ascii=False, indent=2), flush=True)
        return

    # 3) 批量更新 + 留档（每店铺一个 batch_id，可按批次撤回）
    updated_total = 0
    group_report = []
    for key, ups in sorted(updates_by_group.items(), key=lambda kv: len(kv[1]), reverse=True):
        batch_id = uuid.uuid4().hex[:16]
        group_updated = 0
        db = SessionLocal()
        try:
            for start in range(0, len(ups), WRITE_BATCH):
                batch = ups[start:start + WRITE_BATCH]
                params = {"tid": tenant_id}
                clauses = []
                for j, u in enumerate(batch):
                    params[f"id_{j}"] = u["row_id"]
                    params[f"v_{j}"] = u["new"]
                    clauses.append(f"WHEN :id_{j} THEN :v_{j}")
                id_list = ", ".join(f":id_{j}" for j in range(len(batch)))
                db.execute(text(
                    f"UPDATE platform_products SET highlight = CASE id {' '.join(clauses)} ELSE highlight END, "
                    f"updated_at = NOW() WHERE id IN ({id_list}) AND tenant_id = :tid "
                    "AND platform = 'amazon' AND deleted_at IS NULL "
                    "AND (highlight IS NULL OR TRIM(highlight) = '')"
                ), params)
                entries = [{
                    "product_id": u["product_id"],
                    "platform_product_id": u["row_id"],
                    "sku": u["sku"],
                    "before_data": {"highlight": u["old"]},
                    "after_data": {"highlight": u["new"]},
                } for u in batch]
                _log_sync_ops_bulk(db, tenant_id, batch_id, None, args.operator_name, entries)
                db.commit()
                group_updated += len(batch)
                updated_total += len(batch)
            log(f"  回填 {key}：{group_updated} 行 batch={batch_id}")
        except Exception as e:  # noqa: BLE001
            db.rollback()
            errors.append(f"{key} 回填失败: {type(e).__name__}: {e}")
            log(f"  回填 {key} 失败: {type(e).__name__}: {e}")
        finally:
            db.close()
        group_report.append({"key": key, "updated": group_updated, "batch_id": batch_id})

    log("-" * 70)
    log(f"亮点回填完成：共更新 {updated_total} 行，错误 {len(errors)} 条")
    print(json.dumps({
        "dry_run": False,
        "rows_to_update": total_to_update,
        "rows_updated": updated_total,
        "groups": group_report,
        "lingxing_calls": total_calls,
        "errors": errors[:20],
    }, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
