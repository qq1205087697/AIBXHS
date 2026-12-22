# -*- coding: utf-8 -*-
"""
领星 Listing 全量快照拉取脚本（开发机器人导入方案 · 第 1、2 步）

数据链路：
  1. 从 backend/.env 读取 LINGXING_APP_ID / LINGXING_APP_SECRET（复用 lingxing_api）
  2. POST /api/auth-server/oauth/access-token 取 access_token（lingxing_api 已封装缓存）
  3. GET  /erp/sc/data/seller/lists 取全部授权店铺 sid
  4. POST /erp/sc/data/mws/listing 分页拉取（offset/length，单页上限 1000，令牌桶容量 1）
     —— 请求固定带 is_delete=0（排除已删除），接口不支持按 status 过滤，
        因此在本地只保留 status == 1（在售）的行写入 lingxing_listing_snapshots
  5. MySQL ON DUPLICATE KEY UPDATE 按 (tenant_id, sid, seller_sku) 幂等 upsert
  6. 全量扫描完成后，本批次未出现的同范围旧行标记 status=0 并软删；重新在售会自动复活

两种用法：
  python lingxing_listing_import.py probe                 # 只读探针：总量/耗时估算/样本字段/店铺匹配
  python lingxing_listing_import.py run                   # 全量拉取全部授权店铺的在售 Listing 入库
  python lingxing_listing_import.py run --sids 101,16     # 只拉指定店铺
  python lingxing_listing_import.py run --max-pages 1     # 冒烟：只拉 1 页（不做停售对账）
  python lingxing_listing_import.py run --fresh           # 忽略断点进度，新建批次重拉
  python lingxing_listing_import.py run --no-reconcile    # 拉完但不把缺失旧行标记停售/软删

断点续传：进度（已完成 offset 集合 + 累计计数 + batch_id）按「租户+店铺范围」哈希存于
  lingxing_listing_progress_<tenant>_<hash>.json，每页提交数据库成功后才记录 offset；
  中断后重跑同名命令自动续跑同一批次，--fresh 可放弃旧进度。

注意：本脚本与 lingxing_low_star_stats.py 共用同一套已在生产每日验证的签名/重试/分页约定，
     但不复用 lingxing_api.call_api 的自动翻页（它只识别 data.list + page_offset/page_size，
     与 Listing 接口的顶层 total + data[] + offset/length 不兼容）。
"""
import argparse
import hashlib
import importlib
import json
import math
import os
import pkgutil
import sys
import tempfile
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests

# ----------------------------------------------------------------------------- #
# 路径引导：项目根（找 lingxing_api）与 backend/（找 config/database/models）
# ----------------------------------------------------------------------------- #
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(SCRIPT_DIR, "backend")
for p in (SCRIPT_DIR, BACKEND_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

LISTING_PATH = "/erp/sc/data/mws/listing"
PAGE_SIZE = 1000          # 接口单页上限 1000
PAGE_DELAY = 0.3          # 页间隔，规避令牌桶限流（容量 1）
UPSERT_CHUNK = 100        # 每批 upsert 行数（含 raw_json，控制单条 SQL 体积）
TENANT_DEFAULT = int(os.getenv("LINGXING_TENANT_ID", "1"))

# lingxing_api 在 import 时会加载凭证；缺失时保留 --help / 错误提示可用，真正发请求再报错
try:
    from lingxing_api import (  # noqa: E402
        APP_ID, BASE_URL, get_access_token, get_amazon_sellers, make_sign,
    )
    _LX_IMPORT_ERROR: Optional[str] = None
except RuntimeError as _e:  # 凭证缺失
    APP_ID = ""
    BASE_URL = "https://openapi.lingxing.com"
    get_access_token = None  # type: ignore
    get_amazon_sellers = None  # type: ignore
    make_sign = None  # type: ignore
    _LX_IMPORT_ERROR = str(_e)


def require_lx():
    """真正调用领星前确保凭证与封装可用，否则给出可操作的错误。"""
    if _LX_IMPORT_ERROR:
        raise SystemExit(
            "领星凭证未配置，无法调用接口。请在 backend/.env 中补齐后重试：\n"
            "  LINGXING_APP_ID=你的AppID\n"
            "  LINGXING_APP_SECRET=你的AppSecret\n"
            f"原始原因：{_LX_IMPORT_ERROR}"
        )


# ----------------------------------------------------------------------------- #
# 数据/进度目录（与低分统计脚本同样的可写目录探针策略）
# ----------------------------------------------------------------------------- #
def pick_data_dir() -> str:
    candidates = [
        (os.getenv("LINGXING_LISTING_DATA_DIR") or "").strip(),
        SCRIPT_DIR,
        os.path.join(tempfile.gettempdir(), "bxhs_lingxing_listing"),
    ]
    for d in candidates:
        if not d:
            continue
        try:
            os.makedirs(d, exist_ok=True)
            probe = os.path.join(d, ".write_probe")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
            return d
        except OSError:
            continue
    return tempfile.gettempdir()


DATA_DIR = pick_data_dir()


def progress_path(tenant_id: int, scope_sids: List[int]) -> str:
    """进度文件名按 租户+店铺范围 隔离，避免不同范围的 offset 语义串用。"""
    scope_key = hashlib.sha1(",".join(str(s) for s in scope_sids).encode("utf-8")).hexdigest()[:12]
    return os.path.join(DATA_DIR, f"lingxing_listing_progress_{tenant_id}_{scope_key}.json")


# ----------------------------------------------------------------------------- #
# 独立进程 ORM 引导（同 lingxing_low_star_stats._load_all_models）
# ----------------------------------------------------------------------------- #
def load_all_models() -> None:
    import models as models_pkg
    for info in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"models.{info.name}")


# ----------------------------------------------------------------------------- #
# 领星 Listing 接口调用（复刻 lingxing_low_star_stats.call_with_retry 的生产验证路径，
# 补充 token 失效刷新与常见限流码重试）
# ----------------------------------------------------------------------------- #
def call_listing_page(payload: Dict[str, Any], tries: int = 6) -> dict:
    """调 /erp/sc/data/mws/listing 单页，返回完整响应 JSON。

    签名约定（与生产低分脚本一致）：
      - make_sign 单参数形式：payload 已合并 access_token/app_key/timestamp
      - URL query 只放 app_key/timestamp/sign；access_token 仅走 Authorization 头
      - POST 业务参数放 JSON body
    """
    require_lx()
    token = get_access_token()
    last_err: Optional[Exception] = None
    for i in range(tries):
        try:
            timestamp = str(int(time.time()))
            sign = make_sign({
                **payload,
                "access_token": token,
                "app_key": APP_ID,
                "timestamp": timestamp,
            })
            resp = requests.post(
                f"{BASE_URL}{LISTING_PATH}",
                params={"app_key": APP_ID, "timestamp": timestamp, "sign": sign},
                json=payload,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                timeout=120,
            ).json()
        except requests.RequestException as e:
            last_err = e
            if i < tries - 1:
                wait = 2 + 2 * i
                print(f"    网络异常 {type(e).__name__}，{wait}s 后重试 {i + 1}/{tries - 1}")
                time.sleep(wait)
                continue
            raise

        code = str(resp.get("code"))
        if code in ("0", "200"):
            return resp
        # token 失效：强制刷新一次后继续重试
        if code in ("10005", "2001005") and i < tries - 1:
            print("    access_token 失效，强制刷新后重试")
            token = get_access_token(force_refresh=True)
            continue
        # 限流 / 服务繁忙：指数退避
        if code in ("3001008", "20002", "101005", "103") and i < tries - 1:
            wait = 2 + 2 * i
            print(f"    接口限流/繁忙(code={code})，{wait}s 后重试 {i + 1}/{tries - 1}")
            time.sleep(wait)
            continue
        raise RuntimeError(f"调用 {LISTING_PATH} 失败: {json.dumps(resp, ensure_ascii=False)[:400]}")
    raise RuntimeError(f"调用 {LISTING_PATH} 重试次数用尽: {last_err}")


def resolve_sids(sids_arg: Optional[str]) -> Tuple[List[dict], List[int], Dict[int, str]]:
    """返回 (店铺原始列表, 目标sid列表, sid->店铺名)。"""
    require_lx()
    sellers = get_amazon_sellers() or []
    name_map: Dict[int, str] = {}
    for s in sellers:
        sid = s.get("sid")
        if sid is None:
            continue
        try:
            name_map[int(sid)] = str(s.get("name") or s.get("seller_name") or "")
        except (TypeError, ValueError):
            continue
    if sids_arg:
        sids = sorted({int(x.strip()) for x in sids_arg.split(",") if x.strip()})
        unknown = [s for s in sids if s not in name_map]
        if unknown:
            print(f"[警告] 以下 sid 不在授权店铺列表中，仍按传入值请求：{unknown}")
    else:
        sids = sorted(name_map)
    return sellers, sids, name_map


# ----------------------------------------------------------------------------- #
# 字段清洗与映射（99 字段 -> 快照表列；无法解析的数字置 None，不阻断整批）
# ----------------------------------------------------------------------------- #
def _s(v: Any) -> str:
    if v is None:
        return ""
    return str(v).strip()


def _clip(v: Any, n: int) -> Optional[str]:
    s = _s(v)
    if not s:
        return None
    return s[:n]


def _num(v: Any, integer: bool = False):
    if v in (None, ""):
        return None
    try:
        n = float(str(v).replace(",", "").strip())
        return int(n) if integer else n
    except (TypeError, ValueError):
        return None


def _json_text(v: Any) -> Optional[str]:
    if v in (None, "", [], {}):
        return None
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except (TypeError, ValueError):
            return v[:60000] or None
    try:
        return json.dumps(v, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None


def normalize_row(item: dict, tenant_id: int, batch_id: str,
                  store_name: str, fetched_at: datetime) -> Optional[dict]:
    """接口一行 -> 快照表字典；缺 sid/seller_sku 等必填键时返回 None。"""
    sid = _num(item.get("sid"), integer=True)
    seller_sku = _clip(item.get("seller_sku"), 200)
    if sid is None or not seller_sku:
        return None

    return {
        "tenant_id": tenant_id,
        "batch_id": batch_id,
        "listing_id": _clip(item.get("listing_id"), 64),
        "sid": sid,
        "store_name": _clip(store_name or item.get("seller_name"), 200),
        "marketplace": _clip(item.get("marketplace"), 50),
        "seller_sku": seller_sku,
        "fnsku": _clip(item.get("fnsku"), 100),
        "asin": _clip(item.get("asin"), 50),
        "parent_asin": _clip(item.get("parent_asin"), 50),
        "local_sku": _clip(item.get("local_sku"), 200),
        "local_name": _clip(item.get("local_name"), 500),
        "item_name": _clip(item.get("item_name"), 1000),
        "small_image_url": _clip(item.get("small_image_url"), 1000),
        "remark": _clip(item.get("remark"), 1000),

        "status": _num(item.get("status"), integer=True),
        "is_delete": _num(item.get("is_delete"), integer=True),
        "store_type": _num(item.get("store_type"), integer=True),
        "fulfillment_channel_type": _clip(item.get("fulfillment_channel_type"), 20),

        "currency_code": _clip(item.get("currency_code"), 10),
        "price": _num(item.get("price")),
        "list_price": _num(item.get("list_price")),
        "landed_price": _num(item.get("landed_price")),
        "listing_price": _num(item.get("listing_price")),
        "shipping": _num(item.get("shipping")),
        "points": _clip(item.get("points"), 32),
        "fba_fee": _num(item.get("fba_fee")),
        "report_fba_fee": _num(item.get("report_fba_fee")),
        "estimated_referral_fee": _num(item.get("estimated_referral_fee")),
        "estimated_referral_fee_rate": _clip(item.get("estimated_referral_fee_rate"), 32),

        "quantity": _num(item.get("quantity"), integer=True),
        "afn_fulfillable_quantity": _num(item.get("afn_fulfillable_quantity"), integer=True),
        "afn_unsellable_quantity": _num(item.get("afn_unsellable_quantity"), integer=True),
        "reserved_fc_transfers": _num(item.get("reserved_fc_transfers"), integer=True),
        "reserved_fc_processing": _num(item.get("reserved_fc_processing"), integer=True),
        "reserved_customerorders": _num(item.get("reserved_customerorders"), integer=True),
        "afn_inbound_shipped_quantity": _num(item.get("afn_inbound_shipped_quantity"), integer=True),
        "afn_inbound_working_quantity": _num(item.get("afn_inbound_working_quantity"), integer=True),
        "afn_inbound_receiving_quantity": _num(item.get("afn_inbound_receiving_quantity"), integer=True),

        "open_date": _clip(item.get("open_date"), 64),
        "open_date_display": _clip(item.get("open_date_display"), 64),
        "listing_update_date": _clip(item.get("listing_update_date"), 64),
        "pair_update_time": _clip(item.get("pair_update_time"), 64),
        "first_order_time": _clip(item.get("first_order_time"), 32),
        "on_sale_time": _clip(item.get("on_sale_time"), 32),

        "seller_rank": _num(item.get("seller_rank"), integer=True),
        "seller_brand": _clip(item.get("seller_brand"), 255),
        "seller_category": _clip(item.get("seller_category"), 500),
        "seller_category_new_json": _json_text(item.get("seller_category_new")),
        "review_num": _num(item.get("review_num"), integer=True),
        "last_star": _num(item.get("last_star")),

        "total_volume": _num(item.get("total_volume"), integer=True),
        "yesterday_volume": _num(item.get("yesterday_volume"), integer=True),
        "fourteen_volume": _num(item.get("fourteen_volume"), integer=True),
        "thirty_volume": _num(item.get("thirty_volume"), integer=True),
        "average_seven_volume": _num(item.get("average_seven_volume")),
        "average_fourteen_volume": _num(item.get("average_fourteen_volume")),
        "average_thirty_volume": _num(item.get("average_thirty_volume")),
        "yesterday_amount": _num(item.get("yesterday_amount")),
        "seven_amount": _num(item.get("seven_amount")),
        "fourteen_amount": _num(item.get("fourteen_amount")),
        "thirty_amount": _num(item.get("thirty_amount")),

        "principal_json": _json_text(item.get("principal_info")),
        "dimension_json": _json_text(item.get("dimension_info")),
        "small_rank_json": _json_text(item.get("small_rank")),
        "variant_json": _json_text(item.get("variant")),
        "global_tags_json": _json_text(item.get("global_tags")),

        "raw_json": json.dumps(item, ensure_ascii=False, default=str),
        "fetched_at": fetched_at,
    }


# ----------------------------------------------------------------------------- #
# 探针：只读，不写业务表
# ----------------------------------------------------------------------------- #
def cmd_probe(args) -> None:
    require_lx()
    sellers, sids, name_map = resolve_sids(args.sids)
    print("=" * 72)
    print("领星 Listing 拉取探针（只读，不写库）")
    print("=" * 72)
    ok_sellers = [s for s in sellers if str(s.get("status")) == "1"]
    print(f"授权店铺总数: {len(sellers)}（status=1 正常 {len(ok_sellers)}）；本次范围 sid {len(sids)} 个")
    for sid in sids[:20]:
        print(f"  - sid={sid:<8} {name_map.get(sid, '')}")
    if len(sids) > 20:
        print(f"  ... 其余 {len(sids) - 20} 个略")

    sid_param = ",".join(str(s) for s in sids)
    base_payload = {"sid": sid_param, "is_delete": 0}

    t0 = time.time()
    first = call_listing_page({**base_payload, "offset": 0, "length": 1})
    total = int(first.get("total") or 0)
    print(f"\n[1] 接口总量（is_delete=0，含停售）: {total} 条；探针请求 {time.time() - t0:.1f}s")

    t0 = time.time()
    page = call_listing_page({**base_payload, "offset": 0, "length": PAGE_SIZE})
    sample = page.get("data") or []
    page_dt = time.time() - t0
    print(f"[2] 实测单页 {len(sample)} 条耗时 {page_dt:.2f}s（length={PAGE_SIZE}）")

    pages = math.ceil(total / PAGE_SIZE) if total else 0
    est = pages * (page_dt + PAGE_DELAY)
    print(f"[3] 预计页数 {pages}；全量纯请求约 {pages * page_dt / 60:.1f} 分钟，"
          f"加页间隔/重试余量约 {est / 60:.1f} 分钟（限流串行，不可并发）")

    if not sample:
        print("[4] 第一页无数据，停止样本分析。")
        return

    # 样本状态分布（仅第一页，不能代表全量比例，明确标注）
    status_dist: Dict[str, int] = {}
    delete_dist: Dict[str, int] = {}
    local_name_filled = 0
    principal_filled = 0
    all_keys = set()
    for it in sample:
        status_dist[str(it.get("status"))] = status_dist.get(str(it.get("status")), 0) + 1
        delete_dist[str(it.get("is_delete"))] = delete_dist.get(str(it.get("is_delete")), 0) + 1
        if _s(it.get("local_name")):
            local_name_filled += 1
        if it.get("principal_info"):
            principal_filled += 1
        all_keys.update(it.keys())
    on_sale_sample = sum(1 for it in sample if str(it.get("status")) == "1")

    print(f"[4] 第一页样本（{len(sample)} 条，非全量口径）：status 分布 {status_dist}；"
          f"is_delete 分布 {delete_dist}")
    print(f"    样本在售(status=1) {on_sale_sample} 条，占样本 {on_sale_sample / len(sample) * 100:.1f}%"
          f"（全量在售数需 run 扫描后才知道，不能用样本比例外推为结论）")
    print(f"    local_name 非空 {local_name_filled}/{len(sample)}；"
          f"principal_info 非空 {principal_filled}/{len(sample)}；本页字段数 {len(all_keys)}")

    print("[5] 样本前 5 条关键字段：")
    for it in sample[:5]:
        print(f"  sid={it.get('sid')} MSKU={_s(it.get('seller_sku'))[:28]} "
              f"ASIN={_s(it.get('asin'))} status={it.get('status')} "
              f"price={it.get('price')}{_s(it.get('currency_code'))} star={it.get('last_star')}")
        print(f"      item_name={_s(it.get('item_name'))[:90]}")
        print(f"      local_name={_s(it.get('local_name'))[:60]}")

    local_names = [_s(it.get("local_name")) for it in sample if _s(it.get("local_name"))][:8]
    print(f"[6] local_name 样本（确认是否中文，决定能否映射开发机器人「产品中文名称」）：{local_names}")

    # 本地 DB：快照表现状 + 店铺名映射匹配率（失败不影响探针主结论）
    print("[7] 本地数据库检查：")
    try:
        load_all_models()
        from sqlalchemy import text as _text
        from database.database import SessionLocal
        from services.lingxing_service import build_sid_store_map

        db = SessionLocal()
        try:
            cnt = db.execute(_text(
                "SELECT COUNT(*) FROM lingxing_listing_snapshots WHERE tenant_id=:t"
            ), {"t": args.tenant_id}).scalar()
            print(f"    lingxing_listing_snapshots 租户 {args.tenant_id} 现有 {cnt} 行")
            try:
                sid_map = build_sid_store_map(db)  # 本地 store_id -> 领星 sid
                matched_sids = set(sid_map.values())
                in_scope = [s for s in sids if s in matched_sids]
                print(f"    本地 stores 名称匹配到领星 sid：{len(matched_sids)} 个；"
                      f"本次范围中可匹配 {len(in_scope)}/{len(sids)} 个"
                      f"（未匹配店铺的 Listing 仍会入库，仅后续导入开发机器人时关联店铺名缺失）")
            except Exception as me:  # noqa: BLE001
                print(f"    店铺映射检查跳过：{type(me).__name__}: {str(me)[:160]}")
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        print(f"    数据库检查跳过：{type(e).__name__}: {str(e)[:200]}")

    print("=" * 72)
    print("探针完成。确认无误后执行：python lingxing_listing_import.py run")
    print("=" * 72)


# ----------------------------------------------------------------------------- #
# 进度文件
# ----------------------------------------------------------------------------- #
def load_progress(path: str) -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                p = json.load(f)
            if isinstance(p, dict) and isinstance(p.get("done_offsets"), list):
                return p
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_progress(path: str, progress: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False)
    os.replace(tmp, path)


def remove_progress(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


# ----------------------------------------------------------------------------- #
# run：全量拉取 + 幂等入库 + 停售对账
# ----------------------------------------------------------------------------- #
def cmd_run(args) -> Dict[str, Any]:
    require_lx()
    load_all_models()

    from sqlalchemy import bindparam, text as sql_text
    from sqlalchemy.dialects.mysql import insert as mysql_insert
    from database.database import SessionLocal
    from models.lingxing_listing_snapshot import (
        LingxingListingSnapshot as Snapshot,
        LingxingListingImportBatch as Batch,
    )

    sellers, sids, name_map = resolve_sids(args.sids)
    sid_param = ",".join(str(s) for s in sids)
    ppath = progress_path(args.tenant_id, sids)

    # --fresh：放弃旧进度与旧批次关联（旧批次保留在表中作为历史）
    if args.fresh and os.path.exists(ppath):
        remove_progress(ppath)
        print("[fresh] 已清除旧断点进度，创建新批次")

    progress = load_progress(ppath)
    resume = bool(progress.get("batch_id"))
    batch_id = str(progress.get("batch_id") or uuid.uuid4().hex)

    db = SessionLocal()
    started_at = datetime.now()
    try:
        if resume:
            batch = db.query(Batch).filter(Batch.batch_id == batch_id).first()
            if batch is None:
                # 进度文件在但批次行丢失（如被清理）：退化为新批次
                resume = False
                batch_id = uuid.uuid4().hex
                progress = {}
        if not resume:
            batch = Batch(
                tenant_id=args.tenant_id,
                batch_id=batch_id,
                trigger_type="manual",
                status="running",
                scope_sids=sid_param,
                only_on_sale=1,
                is_delete_filter=0,
                started_at=started_at,
            )
            db.add(batch)
            db.commit()
        else:
            batch.status = "running"
            batch.error_message = None
            batch.finished_at = None
            db.commit()

        done_offsets = set(int(x) for x in progress.get("done_offsets", []))
        counters = {
            "page_count": int(progress.get("page_count", 0)),
            "fetched_rows": int(progress.get("fetched_rows", 0)),
            "on_sale_rows": int(progress.get("on_sale_rows", 0)),
            "created_count": int(progress.get("created_count", 0)),
            "updated_count": int(progress.get("updated_count", 0)),
        }

        print("=" * 72)
        print(f"领星 Listing 全量在售快照入库  租户={args.tenant_id} 批次={batch_id}")
        print(f"范围: {'全部授权店铺' if not args.sids else '指定店铺'} {len(sids)} 个；"
              f"断点续传: {'是，已完成页 offset=' + str(sorted(done_offsets)) if done_offsets else '否'}")
        print("=" * 72)

        # 1. 总量探针
        first = call_listing_page({"sid": sid_param, "is_delete": 0, "offset": 0, "length": 1})
        total = int(first.get("total") or 0)
        batch.api_total = total
        db.commit()
        pages = math.ceil(total / PAGE_SIZE) if total else 0
        print(f"接口总量(is_delete=0，含停售): {total}，约 {pages} 页")

        truncated = False
        t_start = time.time()
        offset = 0
        page_index = 0
        while offset < total:
            if args.max_pages is not None and page_index >= args.max_pages:
                truncated = True
                print(f"[smoke] 达到 --max-pages={args.max_pages}，停止翻页（不执行停售对账）")
                break

            # 断点：该页此前已成功提交，直接跳过（计数从进度恢复）
            if offset in done_offsets:
                offset += PAGE_SIZE
                page_index += 1
                continue

            resp = call_listing_page({
                "sid": sid_param, "is_delete": 0, "offset": offset, "length": PAGE_SIZE,
            })
            page_rows = resp.get("data") or []
            if not page_rows and offset < total:
                # 偶发空页但 total 未到：重试一次，仍空则认为领星分页边界结束
                time.sleep(1.0)
                resp = call_listing_page({
                    "sid": sid_param, "is_delete": 0, "offset": offset, "length": PAGE_SIZE,
                })
                page_rows = resp.get("data") or []

            fetched_at = datetime.now()

            # 2. 仅保留在售（status=1），并按 (sid, seller_sku) 页内去重（保留最后一条）
            kept_map: Dict[Tuple[int, str], dict] = {}
            page_on_sale = 0
            for item in page_rows:
                if str(item.get("status")) != "1":
                    continue
                if str(item.get("is_delete")) == "1":
                    continue
                sid_val = _num(item.get("sid"), integer=True)
                row = normalize_row(
                    item, args.tenant_id, batch_id,
                    name_map.get(sid_val, "") if sid_val is not None else "",
                    fetched_at,
                )
                if row is None:
                    continue
                page_on_sale += 1
                kept_map[(row["sid"], row["seller_sku"])] = row
            kept_rows = list(kept_map.values())

            # 3. 查已存在键，区分新增/更新计数
            created_n = updated_n = 0
            if kept_rows:
                skus = sorted({r["seller_sku"] for r in kept_rows})
                existing_rows = db.execute(
                    sql_text(
                        "SELECT sid, seller_sku FROM lingxing_listing_snapshots "
                        "WHERE tenant_id=:t AND seller_sku IN :skus"
                    ).bindparams(bindparam("skus", expanding=True)),
                    {"t": args.tenant_id, "skus": skus},
                ).fetchall()
                existing_keys = {(int(r[0]), str(r[1])) for r in existing_rows}
                for r in kept_rows:
                    if (r["sid"], r["seller_sku"]) in existing_keys:
                        updated_n += 1
                    else:
                        created_n += 1

                # 4. 分块 upsert（唯一键冲突 -> 全字段更新）
                #    显式复活历史对账软删的行：deleted_at 必须置空（normalize_row
                #    不产出该列），并刷新 updated_at，否则复活行仍是软删僵尸数据。
                update_cols = [
                    c for c in kept_rows[0].keys()
                    if c not in ("id", "tenant_id", "sid", "seller_sku",
                                 "created_at", "deleted_at", "updated_at")
                ]
                for i in range(0, len(kept_rows), UPSERT_CHUNK):
                    chunk = kept_rows[i:i + UPSERT_CHUNK]
                    stmt = mysql_insert(Snapshot).values(chunk)
                    update_map = {col: stmt.inserted[col] for col in update_cols}
                    update_map["deleted_at"] = None
                    update_map["updated_at"] = datetime.now()
                    stmt = stmt.on_duplicate_key_update(update_map)
                    db.execute(stmt)

            # 5. 本页提交成功后再记断点与批次进度
            counters["page_count"] += 1
            counters["fetched_rows"] += len(page_rows)
            counters["on_sale_rows"] += page_on_sale
            counters["created_count"] += created_n
            counters["updated_count"] += updated_n
            done_offsets.add(offset)

            batch.page_count = counters["page_count"]
            batch.fetched_rows = counters["fetched_rows"]
            batch.on_sale_rows = counters["on_sale_rows"]
            batch.created_count = counters["created_count"]
            batch.updated_count = counters["updated_count"]
            db.commit()

            save_progress(ppath, {
                "batch_id": batch_id,
                "done_offsets": sorted(done_offsets),
                **counters,
            })

            done = min(offset + PAGE_SIZE, total)
            pct = done / total * 100 if total else 100
            print(f"  页 {page_index + 1:<4} offset={offset:<7} 进度 {done}/{total} ({pct:5.1f}%) "
                  f"本页原始 {len(page_rows)} / 在售 {page_on_sale} "
                  f"新增 {created_n} / 更新 {updated_n} 累计 {time.time() - t_start:.0f}s")

            offset += PAGE_SIZE
            page_index += 1
            if offset < total:
                time.sleep(PAGE_DELAY)

        # 6. 全量正常跑完 -> 停售/删除对账（限量冒烟与 --no-reconcile 不做）
        deactivated = 0
        completed_full = (not truncated) and offset >= total
        if completed_full and not args.no_reconcile:
            print("执行停售对账：本批次未出现的同范围旧在售行 -> status=0 + 软删 ...")
            recon = db.execute(
                sql_text(
                    "UPDATE lingxing_listing_snapshots "
                    "SET status=0, deleted_at=NOW(), updated_at=NOW() "
                    "WHERE tenant_id=:t AND deleted_at IS NULL "
                    "AND batch_id <> :bid AND sid IN :sids"
                ).bindparams(bindparam("sids", expanding=True)),
                {"t": args.tenant_id, "bid": batch_id, "sids": sids},
            )
            deactivated = int(recon.rowcount or 0)
            db.commit()
            batch.deactivated_count = deactivated

        batch.status = "success" if completed_full else "partial"
        batch.finished_at = datetime.now()
        db.commit()

        # 全量成功才清理断点；partial（冒烟）保留也无害，--fresh 可清
        if completed_full:
            remove_progress(ppath)

        elapsed = time.time() - t_start
        result = {
            "batch_id": batch_id,
            "status": batch.status,
            "total": total,
            "pages": counters["page_count"],
            "fetched_rows": counters["fetched_rows"],
            "on_sale_rows": counters["on_sale_rows"],
            "created": counters["created_count"],
            "updated": counters["updated_count"],
            "deactivated": deactivated,
            "elapsed_sec": round(elapsed, 1),
        }
        print("=" * 72)
        print(f"完成（{batch.status}）：接口总量 {total}，拉取原始 {counters['fetched_rows']}，"
              f"在售入库 {counters['on_sale_rows']}")
        print(f"  新增 {counters['created_count']}，更新 {counters['updated_count']}，"
              f"停售软删 {deactivated}，耗时 {elapsed / 60:.1f} 分钟")
        print(f"  批次 {batch_id}（表 lingxing_listing_import_batches）")
        print("=" * 72)
        return result

    except Exception as e:
        db.rollback()
        try:
            batch.status = "failed"
            batch.error_message = str(e)[:2000]
            batch.finished_at = datetime.now()
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        # 断点进度保留：问题排除后重跑同一命令即可续跑同一批次
        print(f"[失败] {type(e).__name__}: {e}")
        print(f"断点进度已保留：{ppath}；修复后重跑 run 续传，或加 --fresh 重新开始")
        raise
    finally:
        db.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="领星 Listing 全量在售快照拉取（probe 探针 / run 入库）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    p_probe = sub.add_parser("probe", help="只读探针：总量/耗时/样本字段/店铺匹配")
    p_probe.add_argument("--sids", default=None, help="逗号分隔 sid；默认全部授权店铺")
    p_probe.add_argument("--tenant-id", type=int, default=TENANT_DEFAULT, help=f"租户ID（默认 {TENANT_DEFAULT}）")
    p_probe.set_defaults(func=cmd_probe)

    p_run = sub.add_parser("run", help="分页拉取在售 Listing 并幂等写入快照表")
    p_run.add_argument("--sids", default=None, help="逗号分隔 sid；默认全部授权店铺")
    p_run.add_argument("--tenant-id", type=int, default=TENANT_DEFAULT, help=f"租户ID（默认 {TENANT_DEFAULT}）")
    p_run.add_argument("--max-pages", type=int, default=None, help="限制拉取页数（冒烟用，不做停售对账）")
    p_run.add_argument("--fresh", action="store_true", help="忽略断点进度，新建批次重新拉取")
    p_run.add_argument("--no-reconcile", action="store_true", help="拉完后不把缺失旧行标记停售/软删")
    p_run.set_defaults(func=cmd_run)
    return parser


def main(argv: Optional[List[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        # 无参数默认跑只读探针（安全）
        args = parser.parse_args(["probe"])
    args.func(args)


if __name__ == "__main__":
    main()
