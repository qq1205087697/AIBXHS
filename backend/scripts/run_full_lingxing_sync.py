# -*- coding: utf-8 -*-
"""全量同步领星信息（流水线版，按主店铺分批 + 断点续跑）

用法（在 backend 目录执行）：
    python scripts/run_full_lingxing_sync.py --execute                # 正式执行（中断后重跑可续跑）
    python scripts/run_full_lingxing_sync.py                          # 预览（dry-run，走逐店同步函数）
    python scripts/run_full_lingxing_sync.py --execute --reset        # 清空进度重新开始
    python scripts/run_full_lingxing_sync.py --execute --only-store 17
    python scripts/run_full_lingxing_sync.py --execute --retry-errors # 只重跑上次有错误/失败的分组

流水线与速度要点：
- 领星令牌桶按 APP ID + 接口 URL 独立限流且容量均为 1，同一接口必须串行；
  因此把不同接口拆到独立线程并行：Listing、product/search、productList 三条链路 + 主线程写库
- Listing 线程按店铺整店分页（>=100 SKU）或按 SKU 批量拿 ERP Listing（含已删除），
  先就绪；搜索线程只对「非已删除 Listing」的 SKU 调 product/search
  （已删除 Listing 在 product/search 无数据：实测 2,473 条已删除行 0 条有标题/亮点/描述/五点/关键词变更），
  省掉约 35% 搜索调用；Listing 发现不了的 SKU 仍会搜索
- 成本线程在 Listing 就绪后立即查本地产品 cg_price，与搜索并行
- 主线程在店铺搜索完成后计算差异并批量写库（100 行一批多行 CASE UPDATE + 多值 INSERT 日志），
  与下一店铺的搜索重叠；每店铺独立 batch_id，可在同步记录按批次撤回
- 多店铺数组行（store_ids 多个，582 行）在主流水线结束后复用同步函数按候选店铺逐轮兜底
- 进度写入 backend/backups/full_lingxing_sync_state.json，日志写入 backend/logs/
"""
import argparse
import json
import os
import queue
import sys
import threading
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
    _load_store_lookup,
    _log_sync_ops_bulk,
    _parse_store_ids,
    _to_decimal_2,
    build_lingxing_incoming_fields,
    build_sid_store_map,
    call_api,
    compute_lingxing_info_changes,
    parse_published_product_info,
    search_published_products,
    sync_lingxing_platform_info,
)

STATE_PATH = os.path.join(BACKEND_DIR, "backups", "full_lingxing_sync_state.json")
LOG_DIR = os.path.join(BACKEND_DIR, "logs")

STAT_KEYS = (
    "products_total", "rows_total", "rows_changed", "rows_updated", "rows_unchanged",
    "rows_no_data", "rows_unmatched_store", "rows_deleted_listing", "skipped_no_sku",
    "fields_filled", "fields_overwritten", "lingxing_calls",
)

SEARCH_BATCH = 20
LISTING_PAGE = 1000
LISTING_BATCH = 10
COST_BATCH = 100
WRITE_BATCH = 100
LOG_THROTTLE = 30.0

_log_lock = threading.Lock()
_log_file = None
_log_file_date = None


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    line = f"[{_now()}] {msg}"
    global _log_file, _log_file_date
    today = datetime.now().strftime("%Y%m%d")
    with _log_lock:
        print(line, flush=True)
        try:
            # 进程常驻（定时任务在后端进程内执行）时按天切换日志文件，避免跨天后仍写旧文件
            if _log_file is None or _log_file_date != today:
                if _log_file is not None:
                    try:
                        _log_file.close()
                    except Exception:
                        pass
                os.makedirs(LOG_DIR, exist_ok=True)
                _log_file = open(
                    os.path.join(LOG_DIR, f"full_lingxing_sync_{today}.log"),
                    "a", encoding="utf-8",
                )
                _log_file_date = today
            _log_file.write(line + "\n")
            _log_file.flush()
        except Exception:
            pass


def load_state():
    if not os.path.exists(STATE_PATH):
        return None
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_state(state: dict) -> None:
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, STATE_PATH)


def latest_log_path() -> str:
    """最新一份全量同步日志（按文件修改时间取最新，与进度接口口径一致）。"""
    try:
        names = [n for n in os.listdir(LOG_DIR)
                 if n.startswith("full_lingxing_sync_") and n.endswith(".log")]
    except OSError:
        return ""
    cands = []
    for n in names:
        p = os.path.join(LOG_DIR, n)
        try:
            cands.append((os.path.getmtime(p), p))
        except OSError:
            pass
    if not cands:
        return ""
    cands.sort()
    return cands[-1][1]


def is_running_recently(window_seconds: float = 300.0) -> bool:
    """判断当前是否有正在运行的全量同步（手动脚本或定时任务）。

    口径与 /products/sync-lingxing-info/full-progress 一致：状态文件存在进行中的分组
    （current_key 或 running / pending_fallback），且状态/日志文件 5 分钟内有写入。
    """
    state = load_state()
    if not isinstance(state, dict):
        return False
    active = bool(state.get("current_key"))
    if not active:
        for gs in (state.get("groups") or {}).values():
            if str((gs or {}).get("status") or "") in ("running", "pending_fallback"):
                active = True
                break
    if not active:
        return False
    top = 0.0
    for p in (STATE_PATH, latest_log_path()):
        if p and os.path.exists(p):
            try:
                top = max(top, os.path.getmtime(p))
            except OSError:
                pass
    return bool(top) and (time.time() - top) <= window_seconds


def merge_listing_record(rec_map: dict, rec: dict, needed_skus: set) -> None:
    seller_sku = str((rec or {}).get("seller_sku") or "").strip()
    if not seller_sku or seller_sku not in needed_skus:
        return
    old = rec_map.get(seller_sku)
    # 同一 (店, SKU) 若同时返回已删除与正常记录，优先保留未删除记录
    if old is None or (_listing_int(old.get("is_delete"), 0) == 1
                       and _listing_int(rec.get("is_delete"), 0) != 1):
        rec_map[seller_sku] = rec


def build_plan(db, tenant_id: int, platform: str = "amazon") -> dict:
    rows = db.execute(text(
        "SELECT id, product_id, store_id, sku FROM platform_products "
        "WHERE tenant_id = :tid AND platform = :platform AND deleted_at IS NULL"
    ), {"tid": tenant_id, "platform": platform}).fetchall()
    sid_map = build_sid_store_map(db)
    _, store_names = _load_store_lookup(db, tenant_id)

    groups = {}
    total_rows = 0
    skipped_no_sku = 0
    for r in rows:
        total_rows += 1
        row_id, product_id = int(r[0]), int(r[1])
        sku = str(r[3] or "").strip()
        if not sku:
            skipped_no_sku += 1
            continue
        store_ids = _parse_store_ids(r[2])
        if store_ids:
            store_id = int(store_ids[0])
            key = f"store:{store_id}"
        else:
            store_id = None
            key = "nostore"
        g = groups.get(key)
        if g is None:
            g = groups[key] = {"key": key, "store_id": store_id, "single": [], "multi": []}
        cands = []
        seen = set()
        for ls in store_ids:
            lx_sid = sid_map.get(int(ls))
            if lx_sid and int(lx_sid) not in seen:
                seen.add(int(lx_sid))
                cands.append((int(ls), int(lx_sid)))
        item = {
            "row_id": row_id, "product_id": product_id, "sku": sku,
            "store_ids": store_ids, "cands": cands,
        }
        if len(store_ids) > 1:
            g["multi"].append(item)
        else:
            g["single"].append(item)

    pids = sorted({row["product_id"] for g in groups.values()
                   for row in g["single"] + g["multi"]})
    product_info = {}
    for i in range(0, len(pids), 500):
        chunk = pids[i:i + 500]
        for pr in db.execute(text(
            "SELECT id, product_code, name FROM products "
            "WHERE tenant_id = :tid AND deleted_at IS NULL AND id IN :pids"
        ).bindparams(bindparam("pids", expanding=True)), {"tid": tenant_id, "pids": chunk}).fetchall():
            product_info[int(pr[0])] = {"product_code": pr[1] or "", "product_name": pr[2] or ""}

    group_list = sorted(
        groups.values(),
        key=lambda g: len(g["single"]) + len(g["multi"]),
        reverse=True,
    )
    return {
        "groups": group_list,
        "total_rows": total_rows,
        "skipped_no_sku": skipped_no_sku,
        "sid_map": sid_map,
        "store_names": store_names,
        "product_info": product_info,
    }


def fetch_existing_rows(db, tenant_id: int, row_ids: list) -> dict:
    out = {}
    for i in range(0, len(row_ids), 500):
        chunk = row_ids[i:i + 500]
        rows = db.execute(text(
            "SELECT id, title, asin, highlight, description, bullet_points, "
            "keywords, currency, price, cost_price, status FROM platform_products "
            "WHERE tenant_id = :tid AND platform = 'amazon' AND deleted_at IS NULL "
            "AND id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)), {"tid": tenant_id, "ids": chunk}).fetchall()
        for r in rows:
            out[int(r[0])] = {
                "title": r[1], "asin": r[2], "highlight": r[3], "description": r[4],
                "bullet_points": r[5], "keywords": r[6], "currency": r[7],
                "price": r[8], "cost_price": r[9], "status": r[10],
            }
    return out


def run_full_sync(
    tenant_id: int = 1,
    platform: str = "amazon",
    execute: bool = True,
    reset: bool = False,
    only_store=None,
    retry_errors: bool = False,
    operator_id=None,
    operator_name: str = "全量同步",
    emit_result: bool = True,
) -> dict:
    """执行全量同步（CLI 与定时任务共用入口），返回汇总 dict。

    reset=True 时清空断点做完整全量（定时任务每次执行都走该模式）；
    reset=False 时按状态文件断点续跑（跳过已完成分组）。
    """
    dry_run = not execute
    tenant_id = int(tenant_id)
    only_store_ids = [int(x) for x in (only_store or [])]

    db = SessionLocal()
    try:
        plan = build_plan(db, tenant_id, platform)
    finally:
        db.close()

    state = None if reset else load_state()
    if state and (state.get("tenant_id") != tenant_id or state.get("dry_run") != dry_run):
        log("已有断点进度与本次参数（租户/模式）不一致，重新开始")
        state = None
    if state is None:
        state = {
            "tenant_id": tenant_id, "platform": platform, "dry_run": dry_run,
            "started_at": _now(), "groups": {},
        }
    state["groups"] = state.get("groups") or {}
    state["last_run_at"] = _now()

    order_map = {g["key"]: i + 1 for i, g in enumerate(plan["groups"])}
    total_groups = len(plan["groups"])

    if only_store_ids:
        allowed = set(only_store_ids)
        groups = [g for g in plan["groups"] if g["store_id"] in allowed]
    else:
        groups = list(plan["groups"])

    def gstate(key: str) -> dict:
        return state["groups"].setdefault(key, {"status": "pending", "batch_ids": [], "attempts": 0})

    if retry_errors:
        groups = [g for g in groups
                  if gstate(g["key"]).get("status") in ("done_with_errors", "failed")]
    pending_groups = [g for g in groups if gstate(g["key"]).get("status") != "done"]
    total_target_rows = sum(len(g["single"]) + len(g["multi"]) for g in pending_groups)

    if dry_run:
        # 预览保持逐店调用原同步函数（不写库），全量预览较慢，仅作差异排查用
        summary = {k: 0 for k in STAT_KEYS}
        for idx, g in enumerate(pending_groups, 1):
            pids = sorted({r["product_id"] for r in g["single"] + g["multi"]})
            db = SessionLocal()
            try:
                kwargs = {"product_ids": pids, "dry_run": True}
                if g["store_id"] is not None:
                    kwargs["store_id_filter"] = [g["store_id"]]
                res = sync_lingxing_platform_info(db, tenant_id, **kwargs)
                for k in STAT_KEYS:
                    summary[k] += int(res.get(k) or 0)
                log(f"[{idx}/{len(pending_groups)}] 预览 {g['key']}（{len(g['single']) + len(g['multi'])} 行）："
                    f"将更新 {res.get('rows_changed', 0)} 行")
            finally:
                db.close()
        result = {"dry_run": True, "summary": summary}
        if emit_result:
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        return result

    log("=" * 70)
    log(
        f"全量同步领星信息 启动：租户={tenant_id} 平台={platform} 模式=正式执行 "
        f"断点={'续跑' if state.get('groups') else '新建'}"
    )
    log(
        f"未删除行 {plan['total_rows']} 行 -> {total_groups} 个主店铺分组，跳过空 SKU {plan['skipped_no_sku']} 行；"
        f"本次候选分组 {len(groups)} 个，待执行 {len(pending_groups)} 个（{total_target_rows} 行）"
    )
    state["current_key"] = None
    state["current_stage"] = None
    save_state(state)

    product_info = plan["product_info"]

    # 运行时上下文
    ctxs = []
    for g in pending_groups:
        store_id = g["store_id"]
        sid = plan["sid_map"].get(store_id) if store_id is not None else None
        single = g["single"]
        skus = sorted({r["sku"] for r in single})
        ctx = {
            "key": g["key"], "store_id": store_id, "sid": sid,
            "order": order_map.get(g["key"], 0),
            "single": single, "multi": g["multi"],
            "rows_total": len(single) + len(g["multi"]),
            "needed_skus": skus,
            "listing_map": {}, "info_map": {},
            "listing_errors": [], "search_errors": [], "cost_errors": [],
            "calls_listing": 0, "calls_search": 0, "calls_cost": 0,
            "listing_done": sid is None or not single,
            "search_done": sid is None or not single,
            "cost_done": sid is None or not single,
            "started": False, "started_ts": None, "started_at": None,
            "batch_id": None, "stats": None, "applied": False,
            "apply_elapsed": 0.0, "fallback_elapsed": 0.0,
        }
        ctxs.append(ctx)
    ctx_map = {c["key"]: c for c in ctxs}

    listing_q: "queue.Queue" = queue.Queue()
    search_q: "queue.Queue" = queue.Queue()
    cost_q: "queue.Queue" = queue.Queue()
    cost_lock = threading.Lock()
    cost_map = {}
    cost_tried = set()
    current_key = {"key": None}

    def listing_worker():
        while True:
            ctx = listing_q.get()
            if ctx is None:
                listing_q.task_done()
                break
            try:
                sid = ctx["sid"]
                skus = ctx["needed_skus"]
                needed = set(skus)
                rec_map = {}
                errors = []
                if len(skus) >= 100:
                    offset = 0
                    while True:
                        try:
                            body = call_api("POST", "/erp/sc/data/mws/listing", {
                                "sid": str(sid), "offset": offset, "length": LISTING_PAGE,
                            }, return_body=True)
                            ctx["calls_listing"] += 1
                        except Exception as e:  # noqa: BLE001
                            errors.append(f"领星店铺 sid={sid} Listing 分页查询失败: {e}")
                            break
                        records = body.get("data") if isinstance(body, dict) else body
                        records = records if isinstance(records, list) else []
                        for rec in records:
                            if isinstance(rec, dict):
                                merge_listing_record(rec_map, rec, needed)
                        total = body.get("total") if isinstance(body, dict) else None
                        if len(records) < LISTING_PAGE:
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
                    for start in range(0, len(skus), LISTING_BATCH):
                        chunk = skus[start:start + LISTING_BATCH]
                        try:
                            data = call_api("POST", "/erp/sc/data/mws/listing", {
                                "sid": str(sid), "search_field": "seller_sku",
                                "search_value": chunk, "exact_search": 1,
                                "offset": 0, "length": 50,
                            })
                            ctx["calls_listing"] += 1
                        except Exception as e:  # noqa: BLE001
                            errors.append(f"领星店铺 sid={sid} Listing 查询失败: {e}")
                            data = []
                        records = data if isinstance(data, list) else (
                            (data.get("data") if isinstance(data, dict) else []) or []
                        )
                        for rec in records:
                            if isinstance(rec, dict):
                                merge_listing_record(rec_map, rec, needed)
                        if start + LISTING_BATCH < len(skus):
                            time.sleep(0.05)
                ctx["listing_map"] = rec_map
                # 已删除 Listing 在 product/search 无数据：跳过这些 SKU 的在线商品查询
                ctx["search_skus"] = sorted(
                    s for s in skus
                    if not (rec_map.get(s) and _listing_int(rec_map[s].get("is_delete"), 0) == 1)
                )
                ctx["listing_errors"] = errors
                ctx["listing_done"] = True
            except Exception as e:  # noqa: BLE001
                ctx["listing_errors"] = ctx.get("listing_errors", []) + [f"Listing 线程异常: {e}"]
                ctx["search_skus"] = []
                ctx["listing_done"] = True
            finally:
                search_q.put(ctx)
                cost_q.put(ctx)
                listing_q.task_done()

    def search_worker():
        while True:
            ctx = search_q.get()
            if ctx is None:
                search_q.task_done()
                break
            key = ctx["key"]
            sid = ctx["sid"]
            skus = ctx.get("search_skus") or []
            current_key["key"] = key
            info_map = ctx.get("info_map") or {}
            errors = list(ctx.get("search_errors") or [])
            n = len(skus)
            last_log = 0.0
            try:
                for start in range(0, n, SEARCH_BATCH):
                    chunk = skus[start:start + SEARCH_BATCH]
                    now = time.time()
                    if start == 0 or now - last_log >= LOG_THROTTLE:
                        last_log = now
                        log(f"  [{key}] 查询领星在线商品（店铺 sid={sid}，{start + 1}-{start + len(chunk)}/{n}）")
                    try:
                        data = search_published_products(sid, chunk)
                        ctx["calls_search"] += 1
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"领星店铺 sid={sid} 在线商品查询失败: {e}")
                        data = []
                    for item in data or []:
                        msku = str((item or {}).get("msku") or "").strip()
                        if msku:
                            info_map[msku] = (item or {}).get("info") or {}
                    if start + SEARCH_BATCH < n:
                        time.sleep(0.05)
            except Exception as e:  # noqa: BLE001
                errors.append(f"在线商品查询线程异常: {e}")
            finally:
                ctx["info_map"] = info_map
                ctx["search_errors"] = errors
                ctx["search_done"] = True
                current_key["key"] = None
                search_q.task_done()

    def cost_worker():
        while True:
            ctx = cost_q.get()
            if ctx is None:
                cost_q.task_done()
                break
            try:
                rec_map = ctx.get("listing_map") or {}
                keys = set()
                for row in ctx["single"]:
                    sku = row["sku"]
                    rec = rec_map.get(sku)
                    local_sku = str((rec or {}).get("local_sku") or "").strip()
                    keys.add(local_sku or sku)
                with cost_lock:
                    missing = sorted(k for k in keys if k not in cost_tried)
                errors = []
                for start in range(0, len(missing), COST_BATCH):
                    chunk = missing[start:start + COST_BATCH]
                    try:
                        data = call_api("POST", "/erp/sc/routing/data/local_inventory/productList", {
                            "sku_list": chunk, "offset": 0, "length": len(chunk),
                        })
                        ctx["calls_cost"] += 1
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"领星本地产品采购成本查询失败: {e}")
                        data = []
                    records = data if isinstance(data, list) else (
                        (data.get("data") if isinstance(data, dict) else []) or []
                    )
                    with cost_lock:
                        for item in records:
                            if not isinstance(item, dict):
                                continue
                            sku = str(item.get("sku") or "").strip()
                            cg_price = _to_decimal_2(item.get("cg_price"))
                            if sku and cg_price is not None:
                                cost_map[sku] = cg_price
                        cost_tried.update(chunk)
                    if start + COST_BATCH < len(missing):
                        time.sleep(0.05)
                ctx["cost_errors"] = errors
                ctx["cost_done"] = True
            except Exception as e:  # noqa: BLE001
                ctx["cost_errors"] = ctx.get("cost_errors", []) + [f"成本线程异常: {e}"]
                ctx["cost_done"] = True
            finally:
                cost_q.task_done()

    db_holder = {"db": SessionLocal()}

    def main_db():
        return db_holder["db"]

    def reset_db():
        try:
            db_holder["db"].rollback()
        except Exception:
            pass
        try:
            db_holder["db"].close()
        except Exception:
            pass
        db_holder["db"] = SessionLocal()

    def reset_group_stats(gs: dict):
        for k in STAT_KEYS:
            gs[k] = 0
        gs["changed_fields"] = {}
        gs["errors"] = []

    def ensure_started(ctx):
        if ctx["started"]:
            return
        ctx["started"] = True
        ctx["started_ts"] = time.time()
        ctx["started_at"] = _now()
        gs = gstate(ctx["key"])
        prev_status = gs.get("status")
        prev_batches = list(gs.get("batch_ids") or [])
        reset_group_stats(gs)
        gs["status"] = "running"
        gs["attempts"] = int(gs.get("attempts") or 0) + 1
        gs["last_started_at"] = ctx["started_at"]
        # 上次运行被中断（running / pending_fallback）且已有批次号时沿用该批次，保证同店铺可整批撤回
        if prev_status in ("running", "pending_fallback") and prev_batches:
            batch_id = prev_batches[-1]
        else:
            batch_id = uuid.uuid4().hex[:16]
            gs.setdefault("batch_ids", []).append(batch_id)
        ctx["batch_id"] = batch_id
        gs["batch_id_current"] = batch_id
        state["current_key"] = ctx["key"]
        state["current_stage"] = None
        save_state(state)
        log(
            f"[{ctx['order']}/{total_groups}] 开始 {ctx['key']}（{ctx['rows_total']} 行 / "
            f"{len({r['product_id'] for r in ctx['single'] + ctx['multi']})} 个产品） batch={batch_id}"
        )

    def flush_writes(batch: list, ctx: dict, stats: dict):
        if not batch:
            return
        db = main_db()
        batch_id = ctx["batch_id"]
        write_params = {"tid": tenant_id}
        for j, (_row, _changes) in enumerate(batch):
            write_params[f"id_{j}"] = _row["row_id"]
        set_parts = []
        fields = sorted({f for _row, changes in batch for f in changes})
        for field in fields:
            clauses = []
            for j, (_row, changes) in enumerate(batch):
                if field in changes:
                    pname = f"v_{field}_{j}"
                    write_params[pname] = changes[field]["new"]
                    clauses.append(f"WHEN :id_{j} THEN :{pname}")
            if clauses:
                set_parts.append(f"{field} = CASE id {' '.join(clauses)} ELSE {field} END")
        id_list = ", ".join(f":id_{j}" for j in range(len(batch)))
        db.execute(text(
            f"UPDATE platform_products SET {', '.join(set_parts)}, updated_at = NOW() "
            f"WHERE id IN ({id_list}) AND tenant_id = :tid AND platform = 'amazon' AND deleted_at IS NULL"
        ), write_params)
        entries = [{
            "product_id": row["product_id"],
            "platform_product_id": row["row_id"],
            "sku": row["sku"],
            "before_data": {f: c["old"] for f, c in changes.items()},
            "after_data": {f: c["new"] for f, c in changes.items()},
        } for row, changes in batch]
        _log_sync_ops_bulk(db, tenant_id, batch_id, operator_id, operator_name, entries)
        db.commit()
        stats["rows_updated"] += len(batch)

    def apply_single(ctx):
        ensure_started(ctx)
        stats = {
            "products_total": len({r["product_id"] for r in ctx["single"] + ctx["multi"]}),
            "rows_total": ctx["rows_total"],
            "rows_changed": 0, "rows_updated": 0, "rows_unchanged": 0,
            "rows_no_data": 0, "rows_unmatched_store": 0, "rows_deleted_listing": 0,
            "skipped_no_sku": 0,
            "fields_filled": 0, "fields_overwritten": 0,
            "lingxing_calls": 0, "changed_fields": {},
            "errors": list(ctx.get("listing_errors") or []) + list(ctx.get("search_errors") or [])
                      + list(ctx.get("cost_errors") or []),
        }
        ctx["stats"] = stats
        try:
            if ctx["sid"] is None:
                stats["rows_unmatched_store"] += len(ctx["single"])
            else:
                unresolved_store = [r for r in ctx["single"] if not r["cands"]]
                stats["rows_unmatched_store"] += len(unresolved_store)
                usable = [r for r in ctx["single"] if r["cands"]]
                existing_map = fetch_existing_rows(main_db(), tenant_id, [r["row_id"] for r in usable])
                rec_map = ctx.get("listing_map") or {}
                info_map = ctx.get("info_map") or {}
                writes = []
                for row in usable:
                    sku = row["sku"]
                    rec = rec_map.get(sku)
                    info = info_map.get(sku)
                    if rec is None and info is None:
                        stats["rows_no_data"] += 1
                        continue
                    parsed = parse_published_product_info(info) if info else {}
                    incoming = build_lingxing_incoming_fields(parsed, rec)
                    local_sku = str((rec or {}).get("local_sku") or "").strip()
                    lookup_sku = local_sku or sku
                    with cost_lock:
                        cost_val = cost_map.get(lookup_sku)
                    incoming["cost_price"] = cost_val
                    if rec is not None and _listing_int(rec.get("is_delete"), 0) == 1:
                        stats["rows_deleted_listing"] += 1
                    existing = existing_map.get(row["row_id"])
                    if existing is None:
                        continue
                    changes = compute_lingxing_info_changes(existing, incoming)
                    if not changes:
                        stats["rows_unchanged"] += 1
                        continue
                    stats["rows_changed"] += 1
                    for c in changes.values():
                        if c["action"] == "fill":
                            stats["fields_filled"] += 1
                        else:
                            stats["fields_overwritten"] += 1
                    for f in changes:
                        stats["changed_fields"][f] = stats["changed_fields"].get(f, 0) + 1
                    writes.append((row, changes))
                    if len(writes) >= WRITE_BATCH:
                        flush_writes(writes, ctx, stats)
                        writes = []
                if writes:
                    flush_writes(writes, ctx, stats)
        except Exception as e:  # noqa: BLE001
            reset_db()
            stats["errors"].append(f"{ctx['key']} 写入失败: {type(e).__name__}: {e}")
            log(f"  [{ctx['key']}] 写入异常: {type(e).__name__}: {e}")
        stats["lingxing_calls"] = ctx["calls_listing"] + ctx["calls_search"] + ctx["calls_cost"]
        ctx["apply_elapsed"] = time.time() - (ctx["started_ts"] or time.time())

    def finalize_group(ctx):
        gs = gstate(ctx["key"])
        stats = ctx["stats"] or {}
        stats["errors"] = list(dict.fromkeys(stats.get("errors") or []))
        for k in STAT_KEYS:
            gs[k] = int(stats.get(k) or 0)
        gs["rows_total"] = int(ctx["rows_total"])
        gs["changed_fields"] = stats.get("changed_fields") or {}
        gs["errors"] = list(stats.get("errors") or [])
        gs["status"] = "done_with_errors" if gs["errors"] else "done"
        elapsed = float(ctx.get("apply_elapsed") or 0.0) + float(ctx.get("fallback_elapsed") or 0.0)
        gs["elapsed_seconds"] = round(elapsed, 1)
        gs["finished_at"] = _now()
        gs.pop("batch_id_current", None)
        save_state(state)
        log(
            f"完成 {ctx['key']} [{gs['status']}]: 更新 {gs.get('rows_updated', 0)}/{gs.get('rows_total', 0)} 行，"
            f"补全 {gs.get('fields_filled', 0)}、覆盖 {gs.get('fields_overwritten', 0)}，"
            f"无数据 {gs.get('rows_no_data', 0)}、未匹配店铺 {gs.get('rows_unmatched_store', 0)}、"
            f"已删除Listing {gs.get('rows_deleted_listing', 0)}，接口调用 {gs.get('lingxing_calls', 0)}，"
            f"错误 {len(gs.get('errors') or [])}，用时 {elapsed:.0f}s"
        )
        if gs.get("errors"):
            for err in gs["errors"][:5]:
                log(f"  [{ctx['key']}] ERROR: {err}")

    workers = [
        threading.Thread(target=listing_worker, daemon=True),
        threading.Thread(target=search_worker, daemon=True),
        threading.Thread(target=cost_worker, daemon=True),
    ]
    for t in workers:
        t.start()
    for ctx in ctxs:
        if ctx["sid"] is not None and ctx["single"]:
            listing_q.put(ctx)

    unapplied = list(ctxs)
    finalize_pending = []
    run_started = time.time()
    last_cur_key = {"v": None}
    started_rows_done = 0

    def poll_once():
        nonlocal unapplied
        cur = current_key.get("key")
        if cur and cur != last_cur_key["v"]:
            c = ctx_map.get(cur)
            if c is not None and not c["started"]:
                ensure_started(c)
        last_cur_key["v"] = cur
        if cur:
            c = ctx_map.get(cur)
            if c is not None and state.get("current_key") != cur:
                state["current_key"] = cur
                state["current_stage"] = None
                save_state(state)
        for ctx in list(unapplied):
            if ctx["listing_done"] and ctx["search_done"] and ctx["cost_done"]:
                apply_single(ctx)
                ctx["applied"] = True
                unapplied.remove(ctx)
                if ctx["multi"]:
                    gs = gstate(ctx["key"])
                    gs["status"] = "pending_fallback"
                    gs["rows_total"] = ctx["rows_total"]
                    # 先把单店铺行统计写入 state，便于进度展示
                    for k in ("rows_updated", "fields_filled", "fields_overwritten"):
                        gs[k] = int(ctx["stats"].get(k) or 0)
                    gs["elapsed_seconds"] = round(float(ctx.get("apply_elapsed") or 0.0), 1)
                    save_state(state)
                    finalize_pending.append(ctx)
                else:
                    finalize_group(ctx)

    try:
        while unapplied:
            poll_once()
            time.sleep(0.1)
        # 等待搜索线程清空队列（所有 unapplied 都为 0 说明搜索已完成）
        time.sleep(0.2)
    finally:
        for q in (listing_q, search_q, cost_q):
            q.put(None)
        for t in workers:
            t.join(timeout=10)

    # 多店铺数组行：复用逐店同步函数按候选店铺顺序兜底（数据量小）
    for ctx in finalize_pending:
        state["current_key"] = ctx["key"]
        state["current_stage"] = "多店铺数组行回退处理"
        save_state(state)
        log(f"  [{ctx['key']}] 多店铺数组行回退处理（{len(ctx['multi'])} 行）")
        t0 = time.time()
        db = SessionLocal()
        try:
            pids = sorted({r["product_id"] for r in ctx["multi"]})
            res = sync_lingxing_platform_info(
                db, tenant_id,
                product_ids=pids,
                selected_row_ids=[r["row_id"] for r in ctx["multi"]],
                dry_run=False,
                batch_id=ctx["batch_id"],
                operator_id=operator_id,
                operator_name=operator_name,
            )
            stats = ctx["stats"]
            for k in ("rows_changed", "rows_updated", "rows_unchanged", "rows_no_data",
                      "rows_unmatched_store", "rows_deleted_listing",
                      "fields_filled", "fields_overwritten", "lingxing_calls"):
                stats[k] = int(stats.get(k) or 0) + int(res.get(k) or 0)
            for f, n in (res.get("changed_fields") or {}).items():
                stats["changed_fields"][f] = stats["changed_fields"].get(f, 0) + int(n)
            stats["errors"] = list(stats.get("errors") or []) + list(res.get("errors") or [])
        except Exception as e:  # noqa: BLE001
            try:
                db.rollback()
            except Exception:
                pass
            ctx["stats"]["errors"] = list(ctx["stats"].get("errors") or []) + [
                f"多店铺数组行回退失败: {type(e).__name__}: {e}"
            ]
        finally:
            db.close()
        ctx["fallback_elapsed"] = time.time() - t0
        finalize_group(ctx)

    state["current_key"] = None
    state["current_stage"] = None
    save_state(state)

    summary = {k: 0 for k in STAT_KEYS}
    status_counts = {}
    error_groups = []
    for g in plan["groups"]:
        gs = state["groups"].get(g["key"]) or {}
        st = gs.get("status") or "pending"
        status_counts[st] = status_counts.get(st, 0) + 1
        for k in STAT_KEYS:
            summary[k] += int(gs.get(k) or 0)
        if st in ("failed", "done_with_errors"):
            error_groups.append({"key": g["key"], "status": st, "errors": (gs.get("errors") or [])[:3]})

    log("-" * 70)
    log(
        f"汇总：分组状态 {status_counts}；累计更新 {summary['rows_updated']} 行，"
        f"补全 {summary['fields_filled']}、覆盖 {summary['fields_overwritten']}，"
        f"无数据 {summary['rows_no_data']}，未匹配店铺 {summary['rows_unmatched_store']}，"
        f"接口调用 {summary['lingxing_calls']}，错误分组 {len(error_groups)}"
    )
    if error_groups:
        for eg in error_groups[:20]:
            log(f"  异常分组 {eg['key']} [{eg['status']}]: {eg['errors'][:1]}")
        log("可执行 --retry-errors 重跑异常分组")
    result = {
        "status_counts": status_counts,
        "summary": summary,
        "error_groups": [eg["key"] for eg in error_groups],
        "state_path": STATE_PATH,
        "interrupted": False,
    }
    if emit_result:
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description="全量同步领星信息（全部 Amazon 平台商品行）")
    parser.add_argument("--tenant-id", type=int, default=1)
    parser.add_argument("--platform", default="amazon")
    parser.add_argument("--execute", action="store_true", help="正式执行（默认 dry-run 预览）")
    parser.add_argument("--reset", action="store_true", help="清空断点进度重新开始")
    parser.add_argument("--only-store", type=int, action="append", default=[],
                        help="只处理指定本地店铺 id（可多次传）")
    parser.add_argument("--retry-errors", action="store_true",
                        help="只重跑状态为 done_with_errors / failed 的分组")
    parser.add_argument("--operator-id", type=int, default=None)
    parser.add_argument("--operator-name", default="全量同步")
    args = parser.parse_args()
    run_full_sync(
        tenant_id=args.tenant_id,
        platform=args.platform,
        execute=args.execute,
        reset=args.reset,
        only_store=args.only_store,
        retry_errors=args.retry_errors,
        operator_id=args.operator_id,
        operator_name=args.operator_name,
    )


if __name__ == "__main__":
    main()
