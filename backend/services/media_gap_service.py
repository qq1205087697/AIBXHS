# -*- coding: utf-8 -*-
"""媒体缺失检测服务：目标构建、扫描编排、缺失判定、自动/手动建单。

建单统一落到 media_requests（stage=待提交），字段与 routers/media_requests.py
的 create_media_request 保持一致；任务中心页面直接可见。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(BACKEND_DIR)
SCAN_SCRIPT = os.path.join(REPO_ROOT, "media_gap_scan.py")
# 目标文件等运行时缓存放系统临时目录，避免污染仓库
CACHE_DIR = os.path.join(tempfile.gettempdir(), "bxhs_media_gap")
# 站点 → Amazon 域名（与 media_gap_scan.py 保持一致）
CHECK_DOMAIN = {
    "美国": "amazon.com", "英国": "amazon.co.uk", "德国": "amazon.de",
    "加拿大": "amazon.ca", "墨西哥": "amazon.com.mx", "巴西": "amazon.com.br",
    "澳大利亚": "amazon.com.au", "日本": "amazon.co.jp", "阿联酋": "amazon.ae",
    "新加坡": "amazon.sg",
}
EU_SITES = {"法国", "意大利", "西班牙", "荷兰", "比利时", "瑞典", "波兰", "土耳其", "爱尔兰"}

# 站点 → 语言（A+ 带文字按语言拆单）
SITE_LANG = {
    "美国": "英语", "英国": "英语", "加拿大": "英语", "澳大利亚": "英语",
    "新加坡": "英语", "爱尔兰": "英语", "阿联酋": "英语",
    "德国": "德语", "法国": "法语", "意大利": "意大利语", "西班牙": "西班牙语",
    "墨西哥": "西班牙语", "日本": "日语", "荷兰": "荷兰语", "瑞典": "瑞典语",
    "波兰": "波兰语", "土耳其": "土耳其语", "巴西": "葡萄牙语", "比利时": "荷兰语",
}

KIND_DEMAND = {"video": "产品展示视频", "image": "白底图", "aplus": "高级A+图"}
VIDEO_TYPE_MAP = {"口播带货视频": "口播带货", "产品展示视频": "产品展示"}
MAX_REF_IMAGES = 9


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def _json_list(raw) -> List[str]:
    if not raw:
        return []
    try:
        if isinstance(raw, str):
            v = json.loads(raw)
        else:
            v = raw
        return [str(x) for x in v if x] if isinstance(v, (list, tuple)) else []
    except Exception:
        return []


def _parse_store_ids(raw) -> List[int]:
    if not raw:
        return []
    try:
        if isinstance(raw, (int, float)):
            return [int(raw)]
        if isinstance(raw, str):
            s = raw.strip()
            if not s:
                return []
            try:
                parsed = json.loads(s)
                if isinstance(parsed, (int, float)):
                    return [int(parsed)]
                if isinstance(parsed, list):
                    return [int(x) for x in parsed if x is not None]
            except Exception:
                return [int(s)]
        if isinstance(raw, (list, tuple)):
            return [int(x) for x in raw if x is not None]
    except Exception:
        return []
    return []


def normalize_site(raw) -> str:
    s = (raw or "").strip()
    if not s:
        return "美国"
    for name in list(CHECK_DOMAIN.keys()) + list(EU_SITES):
        if name in s:
            return name
    aliases = {"us": "美国", "uk": "英国", "gb": "英国", "de": "德国", "fr": "法国",
               "it": "意大利", "es": "西班牙", "nl": "荷兰", "be": "比利时", "se": "瑞典",
               "pl": "波兰", "tr": "土耳其", "ie": "爱尔兰", "ca": "加拿大", "mx": "墨西哥",
               "br": "巴西", "au": "澳大利亚", "jp": "日本", "ae": "阿联酋", "sg": "新加坡"}
    return aliases.get(s.lower(), s)


def check_site_of(site: str) -> str:
    site = normalize_site(site)
    return "德国" if site in EU_SITES else site


def lang_of_site(site: str) -> str:
    return SITE_LANG.get(normalize_site(site), "英语")


# ==================== 配置 ====================

DEFAULT_CONFIG = {
    "enabled": True,
    "scope": "active",       # active=全部在售 / missing_only=仅缺媒体产品
    "workers": 6,
    "auto_create": True,
}


def get_config(db: Session, tenant_id: int) -> Dict[str, Any]:
    """读取媒体检测配置：统一来源于「系统设置-定时任务设置」的 media_gap_scan 作业配置。"""
    from services import scheduler_config_service as sc

    cfg = dict(DEFAULT_CONFIG)
    try:
        jc = sc.get_job_config(db, tenant_id, "media_gap_scan")
        cfg["enabled"] = bool(jc.get("enabled", True))
        cfg.update(jc.get("params") or {})
    except Exception:
        pass
    return cfg


# ==================== 批次 ====================

def create_run(db: Session, tenant_id: int, trigger_type: str,
               total_targets: int = 0) -> int:
    result = db.execute(text("""
        INSERT INTO media_check_runs (tenant_id, trigger_type, status, total_targets, started_at)
        VALUES (:tid, :tt, 'running', :n, NOW())
    """), {"tid": tenant_id, "tt": trigger_type, "n": total_targets})
    db.commit()
    return int(result.lastrowid)


def latest_run(db: Session, tenant_id: int):
    return db.execute(text("""
        SELECT id, status, total_targets, scanned, created_tasks, summary,
               trigger_type, started_at, finished_at
        FROM media_check_runs WHERE tenant_id = :tid
        ORDER BY id DESC LIMIT 1
    """), {"tid": tenant_id}).fetchone()


def _mark_failed_run(db: Session, run_id: int, error: str) -> None:
    """后端侧标记批次失败（子进程异常退出时避免永远卡在 running）。"""
    try:
        db.execute(text("""
            UPDATE media_check_runs SET status = 'failed', finished_at = NOW(),
                   summary = :s WHERE id = :rid AND status = 'running'
        """), {"s": json.dumps({"error": str(error)[:500]}, ensure_ascii=False), "rid": run_id})
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"[媒体检测] 标记批次失败出错: {e}", flush=True)


def scan_lock_key(tenant_id: int) -> str:
    """媒体检测全局互斥锁 key（同一租户同时只允许一个扫描批次，含定时/手动/补测）。"""
    return f"media_gap_scan:{tenant_id}"


def acquire_scan_lock(db: Session, tenant_id: int, timeout_minutes: int = 150) -> bool:
    """抢占检测锁；拿不到说明已有检测批次在执行。超时 150 分钟兜底进程异常退出。"""
    from services.scheduler import acquire_distributed_lock

    return acquire_distributed_lock(db, scan_lock_key(tenant_id),
                                    timeout_minutes=timeout_minutes)


def release_scan_lock(db: Session, tenant_id: int) -> None:
    try:
        from services.scheduler import release_distributed_lock

        release_distributed_lock(db, scan_lock_key(tenant_id))
    except Exception as e:
        print(f"[媒体检测] 释放检测锁失败: {e}", flush=True)


def get_or_create_patch_run(db: Session, tenant_id: int) -> int:
    """增量补测（单条/勾选行）专用批次：每租户复用同一条 run，结论完成后覆盖原数据。"""
    row = db.execute(text("""
        SELECT id FROM media_check_runs
        WHERE tenant_id = :tid AND trigger_type = 'manual_patch'
        ORDER BY id DESC LIMIT 1
    """), {"tid": tenant_id}).fetchone()
    if row:
        return int(row[0])
    return create_run(db, tenant_id, "manual_patch", 0)


def merge_patch_run(db: Session, tenant_id: int, run_id: int) -> Dict[str, Any]:
    """补测批次完成：把新结论覆盖到其他批次的原数据行上并删除补测行；
    没有旧行可覆盖的（极少）保留在补测批次里。"""
    rows = db.execute(text("""
        SELECT id, check_site, asin, status, has_video, image_count, has_aplus,
               aplus_modules, detail, checked_at
        FROM media_check_results
        WHERE run_id = :rid AND tenant_id = :tid
    """), {"rid": run_id, "tid": tenant_id}).fetchall()
    merged, kept = 0, 0
    for r in rows:
        old = db.execute(text("""
            SELECT id FROM media_check_results
            WHERE tenant_id = :tid AND check_site = :cs AND asin = :asin AND run_id <> :rid
            ORDER BY id DESC LIMIT 1
        """), {"tid": tenant_id, "cs": r.check_site, "asin": r.asin, "rid": run_id}).fetchone()
        if old:
            db.execute(text("""
                UPDATE media_check_results SET status = :st, has_video = :hv,
                       image_count = :ic, has_aplus = :ha, aplus_modules = :am,
                       detail = :dt, checked_at = :ck
                WHERE id = :oid
            """), {"st": r.status, "hv": r.has_video, "ic": r.image_count,
                   "ha": r.has_aplus, "am": r.aplus_modules, "dt": r.detail,
                   "ck": r.checked_at, "oid": old[0]})
            db.execute(text("DELETE FROM media_check_results WHERE id = :id"), {"id": r.id})
            merged += 1
        else:
            kept += 1
    # 批次计数归零（保留无法合并的行数），避免进度条残留旧数字
    db.execute(text("""
        UPDATE media_check_runs SET status = 'finished', finished_at = NOW(),
               scanned = :kept, total_targets = :kept
        WHERE id = :rid
    """), {"kept": kept, "rid": run_id})
    db.commit()
    return {"merged": merged, "kept": kept}


def get_run(db: Session, tenant_id: int, run_id: int):
    return db.execute(text("""
        SELECT id, status, total_targets, scanned, created_tasks, summary,
               trigger_type, started_at, finished_at
        FROM media_check_runs WHERE id = :rid AND tenant_id = :tid
    """), {"rid": run_id, "tid": tenant_id}).fetchone()


# ==================== 目标与条目 ====================

def build_targets(db: Session, tenant_id: int, scope: str = "active",
                  store_ids: Optional[List[int]] = None,
                  sites: Optional[List[str]] = None,
                  statuses: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """构建检测目标（asin + 站点），按 (check_site, asin) 去重。

    全量检测弹窗筛选：store_ids（店铺，空=不限）、sites（站点，空=不限，
    按实际检测站点匹配——选"德国"即含欧洲小站）、statuses（'on_sale' 在售 /
    'active' 非在售 / 'all' 不限，默认仅 on_sale）。
    """
    status_values = [s for s in (statuses or []) if s in ("on_sale", "active")]
    params: Dict[str, Any] = {"tid": tenant_id}
    where_status = ""
    if "all" not in (statuses or []):
        if not status_values:
            status_values = ["on_sale"]
        ph = ",".join(f":s{i}" for i in range(len(status_values)))
        where_status = f" AND pp.status IN ({ph})"
        params.update({f"s{i}": v for i, v in enumerate(status_values)})

    rows = db.execute(text(f"""
        SELECT pp.asin, pp.store_id, pp.product_id, p.product_code
        FROM platform_products pp
        JOIN products p ON p.id = pp.product_id AND p.deleted_at IS NULL AND p.status = 'active'
        WHERE pp.tenant_id = :tid AND pp.deleted_at IS NULL
          AND LOWER(pp.platform) = 'amazon'
          AND pp.asin IS NOT NULL AND pp.asin <> ''{where_status}
    """), params).fetchall()

    store_ids = sorted({sid for r in rows for sid in _parse_store_ids(r[1])})
    store_site: Dict[int, str] = {}
    if store_ids:
        ph = ",".join(f":s{i}" for i in range(len(store_ids)))
        srows = db.execute(text(
            f"SELECT id, site FROM stores WHERE id IN ({ph}) AND deleted_at IS NULL"
        ), {f"s{i}": v for i, v in enumerate(store_ids)}).fetchall()
        store_site = {r[0]: (r[1] or "") for r in srows}

    sel_stores: set = set()
    try:
        sel_stores = {int(s) for s in (store_ids or [])}
    except (TypeError, ValueError):
        sel_stores = set()
    sel_sites = {check_site_of(normalize_site(s)) for s in (sites or []) if s}

    seen: Dict[tuple, Dict[str, Any]] = {}
    for asin, store_id, product_id, product_code in rows:
        asin = (asin or "").strip().upper()
        if len(asin) != 10:
            continue
        sids = _parse_store_ids(store_id) or [None]
        for sid in sids:
            if sel_stores and (sid is None or sid not in sel_stores):
                continue
            site = normalize_site(store_site.get(sid, "")) if sid is not None else "美国"
            cs = check_site_of(site)
            if sel_sites and cs not in sel_sites:
                continue
            key = (cs, asin)
            if key not in seen:
                seen[key] = {"asin": asin, "site": site, "check_site": cs,
                             "product_id": product_id, "product_code": product_code}
    targets = list(seen.values())

    if scope == "missing_only":
        run = latest_run(db, tenant_id)
        if run:
            miss = db.execute(text("""
                SELECT check_site, asin FROM media_check_results
                WHERE run_id = :rid AND status = 'ok'
                  AND (has_video = 0 OR image_count = 0 OR has_aplus = 0)
            """), {"rid": run.id}).fetchall()
            keep = {(r[0], r[1]) for r in miss}
            targets = [t for t in targets if (t["check_site"], t["asin"]) in keep]
    return targets


def resolve_entries(db: Session, tenant_id: int, product_id: int,
                    asin: Optional[str] = None) -> List[Dict[str, Any]]:
    """产品在 Amazon 平台的 SKU×店铺条目（按 ASIN 可选过滤）。"""
    params: Dict[str, Any] = {"tid": tenant_id, "pid": product_id}
    asin_where = ""
    if asin:
        asin_where = " AND pp.asin = :asin"
        params["asin"] = asin
    pp_rows = db.execute(text(f"""
        SELECT id, sku, asin, store_id, platform FROM platform_products pp
        WHERE pp.tenant_id = :tid AND pp.product_id = :pid
          AND pp.deleted_at IS NULL AND LOWER(pp.platform) = 'amazon'
          AND pp.asin IS NOT NULL AND pp.asin <> ''{asin_where}
        ORDER BY pp.id
    """), params).fetchall()

    store_ids = sorted({sid for r in pp_rows for sid in _parse_store_ids(r[3])})
    store_map: Dict[int, Dict[str, Any]] = {}
    if store_ids:
        ph = ",".join(f":s{i}" for i in range(len(store_ids)))
        srows = db.execute(text(
            f"SELECT id, name, site, ziniao_account FROM stores WHERE id IN ({ph}) AND deleted_at IS NULL"
        ), {f"s{i}": v for i, v in enumerate(store_ids)}).fetchall()
        store_map = {r[0]: {"name": r[1] or "", "site": r[2] or "",
                            "ziniao": r[3] or ""} for r in srows}

    entries = []
    for pp_id, sku, asin_val, store_id, platform in pp_rows:
        for sid in (_parse_store_ids(store_id) or [None]):
            st = store_map.get(sid, {})
            entries.append({
                "pp_id": pp_id, "store_id": sid or 0, "platform": "amazon",
                "sku": sku or "", "asin": (asin_val or "").strip().upper(),
                "store_name": st.get("name", ""), "site": normalize_site(st.get("site", "")),
                "offer_id": sku or "", "has_asin": bool(asin_val),
                "has_credentials": bool(st.get("ziniao")),
            })
    return entries


def load_purchase_images(db: Session, tenant_id: int,
                         product_code: Optional[str]) -> (bool, List[str]):
    """返回 (是否新品, 采购图片列表)。新品 = ad_product_info 有该产品编码记录。"""
    if not product_code:
        return False, []
    row = db.execute(text("""
        SELECT purchase_images FROM ad_product_info
        WHERE tenant_id = :tid AND product_code = :code
        ORDER BY id DESC LIMIT 1
    """), {"tid": tenant_id, "code": product_code}).fetchone()
    if not row:
        return False, []
    imgs = [u.strip() for u in (row[0] or "").replace("\n", ",").split(",") if u.strip()]
    return True, imgs[:MAX_REF_IMAGES]


# ==================== 缺失状态 ====================

def kind_missing(result) -> Dict[str, bool]:
    ok = (result.status == "ok")
    return {
        "video": bool(ok and not result.has_video),
        "image": bool(ok and (result.image_count or 0) == 0),
        "aplus": bool(ok and not result.has_aplus),
    }


def task_exists(db: Session, tenant_id: int, product_id: Optional[int],
                demand_type: str, lang: Optional[str] = None,
                asin: Optional[str] = None, site: Optional[str] = None) -> bool:
    params: Dict[str, Any] = {"tid": tenant_id,
                              "dt": demand_type, "like": f"%{demand_type}%"}
    if product_id is None:
        # 未绑定产品的任务：按 platform_items 中的 ASIN(+站点) 判重
        asin_val = (asin or "").strip().upper()
        if not asin_val:
            return False
        pid_where = "product_id IS NULL"
        extra_where = " AND platform_items LIKE :asin_like"
        params["asin_like"] = f'%"asin": "{asin_val}"%'
        if site:
            extra_where += " AND platform_items LIKE :site_like"
            params["site_like"] = f'%"site": "{normalize_site(site)}"%'
    else:
        pid_where = "product_id = :pid"
        extra_where = ""
        params["pid"] = product_id
    lang_where = ""
    if lang:
        lang_where = " AND description LIKE :lang_like"
        params["lang_like"] = f"%目标语言：{lang}%"
    row = db.execute(text(f"""
        SELECT id FROM media_requests
        WHERE tenant_id = :tid AND {pid_where} AND deleted_at IS NULL
          AND stage <> '已上传'
          AND (demand_type = :dt OR demand_types LIKE :like)
          {extra_where}{lang_where}
        LIMIT 1
    """), params).fetchone()
    return row is not None


def apply_state(db: Session, tenant_id: int, product_id: Optional[int], kind: str,
                lang: Optional[str] = None, asin: Optional[str] = None,
                site: Optional[str] = None) -> str:
    return "申请中" if task_exists(db, tenant_id, product_id, KIND_DEMAND[kind], lang, asin, site) else "缺失"


# ==================== 建单 ====================

def _insert_pending(db: Session, tenant_id: int, product, entries: List[Dict[str, Any]],
                    demand_type: str, description: str, ref_images: List[str],
                    gen_options: Optional[Dict[str, Any]] = None) -> int:
    next_no = db.execute(text(
        "SELECT COALESCE(MAX(no), 0) + 1 FROM media_requests WHERE tenant_id = :tid"
    ), {"tid": tenant_id}).scalar() or 1
    safe_items = [{
        "pp_id": e.get("pp_id") or 0, "store_id": e.get("store_id") or 0,
        "platform": e.get("platform") or "amazon",
        "sku": e.get("sku") or "", "store_name": e.get("store_name") or "",
        "site": e.get("site") or "", "asin": e.get("asin") or "",
        "offer_id": e.get("offer_id") or e.get("sku") or "",
        "has_asin": bool(e.get("has_asin")), "has_credentials": bool(e.get("has_credentials")),
        "unbound": bool(e.get("unbound")),
    } for e in entries]
    result = db.execute(text("""
        INSERT INTO media_requests
            (tenant_id, no, seq, product_id, product_code, product_name, product_image,
             platform, platform_items, demand_types, description, prompt, ref_images,
             ratio, resolution, duration, video_type, stage, gen_options,
             submitter_id, submitter_name, created_at, updated_at)
        VALUES
            (:tid, :no, :seq, :pid, :pcode, :pname, :pimg,
             :platform, :items, :types, :desc, '', :refs,
             '9:16', '0.5', 15, :vtype, '待提交', :gen_options,
             NULL, '系统自动检测', NOW(), NOW())
    """), {
        "tid": tenant_id, "no": int(next_no), "seq": str(next_no),
        "pid": product.id if product is not None else None,
        "pcode": (product.product_code or "") if product is not None else "",
        "pname": (product.name or "") if product is not None else "",
        "pimg": product.main_image if product is not None else None,
        "platform": (safe_items[0]["platform"] or "amazon").lower(),
        "items": _dumps(safe_items), "types": _dumps([demand_type]),
        "desc": description, "refs": _dumps(ref_images[:MAX_REF_IMAGES]),
        "vtype": VIDEO_TYPE_MAP.get(demand_type, ""),
        "gen_options": _dumps(gen_options) if gen_options else None,
    })
    request_id = int(result.lastrowid)
    if product is not None:
        target_note = f"目标 SKU {len(safe_items)} 个"
    else:
        target_note = f"目标 ASIN {safe_items[0].get('asin') or '-'}（未绑定产品）"
    db.execute(text("""
        INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
        VALUES (:tid, :rid, NULL, '系统自动检测', '自动检测建单', :note)
    """), {"tid": tenant_id, "rid": request_id,
           "note": f"媒体检测自动建单：{demand_type}；{target_note}"})
    return request_id


def _product_row(db: Session, tenant_id: int, product_id: int):
    return db.execute(text("""
        SELECT id, product_code, name, main_image, images, videos
        FROM products WHERE id = :pid AND tenant_id = :tid AND deleted_at IS NULL
    """), {"pid": product_id, "tid": tenant_id}).fetchone()


def _ref_images_from_product(product, entries: List[Dict[str, Any]]) -> List[str]:
    imgs = []
    if product.main_image:
        imgs.append(product.main_image)
    imgs.extend(_json_list(product.images))
    imgs = [u for u in dict.fromkeys(imgs) if u]
    if not imgs:
        # 兜底：平台商品图
        imgs = [u for u in dict.fromkeys(
            (e.get("image_url") or "") for e in entries) if u]
    return imgs[:MAX_REF_IMAGES]


def create_task_for(db: Session, tenant_id: int, product_id: Optional[int], asin: str,
                    site: str, kind: str, dry_run: bool = False) -> Dict[str, Any]:
    """为单个 (ASIN, 站点) 创建一条指定类型的待提交任务。

    product_id 为空时表示该 ASIN 尚未在产品管理绑定：仍可建单，
    任务的产品编码/品名置空，参考图留待美工在任务中心「待生成」阶段上传。
    """
    asin = (asin or "").strip().upper()
    site_norm = normalize_site(site)
    demand_type = KIND_DEMAND[kind]
    lang = lang_of_site(site_norm) if kind == "aplus" else None

    if product_id is None:
        if not asin:
            return {"ok": False, "reason": "缺少 ASIN"}
        if task_exists(db, tenant_id, None, demand_type, lang, asin=asin, site=site_norm):
            return {"ok": False, "reason": "已存在未完成任务（申请中）", "state": "申请中"}
        product = None
        entries = [{
            "pp_id": 0, "store_id": 0, "platform": "amazon", "sku": "",
            "asin": asin, "store_name": "", "site": site_norm,
            "offer_id": "", "has_asin": True, "has_credentials": False,
            "unbound": True,
        }]
        if kind == "video":
            refs = []
            desc = "媒体检测申请补视频（未绑定产品，请上传参考图后生成）"
            gen_options = None
        elif kind == "image":
            refs = []
            desc = "媒体检测申请补主图（未绑定产品，请上传参考图后生图）"
            gen_options = None
        else:  # aplus
            refs = []
            desc = f"媒体检测申请补A+（目标语言：{lang}）（未绑定产品，请上传参考图后生图）"
            gen_options = {"aplus_text_mode": "with_text"}
        if dry_run:
            return {"ok": True, "dry_run": True, "demand_type": demand_type,
                    "description": desc, "ref_count": len(refs), "unbound": True}
        rid = _insert_pending(db, tenant_id, None, entries, demand_type, desc, refs, gen_options)
        return {"ok": True, "request_id": rid, "demand_type": demand_type, "unbound": True}

    product = _product_row(db, tenant_id, product_id)
    if not product:
        return {"ok": False, "reason": "产品不存在或已删除"}
    entries = resolve_entries(db, tenant_id, product_id, asin)
    # 优先只取该站点的条目
    site_entries = [e for e in entries if e["site"] == site_norm]
    entries = site_entries or entries
    if not entries:
        return {"ok": False, "reason": "未找到可上传的 Amazon SKU 条目"}

    if task_exists(db, tenant_id, product_id, demand_type, lang):
        return {"ok": False, "reason": "已存在未完成任务（申请中）", "state": "申请中"}

    if kind == "video":
        refs = _ref_images_from_product(product, entries)
        desc = "每周自动检测无视频"
        gen_options = None
    elif kind == "image":
        is_new, purchase_imgs = load_purchase_images(db, tenant_id, product.product_code)
        if not purchase_imgs:
            return {"ok": False, "reason": "缺参考图，需人工补充采购图片"}
        refs = purchase_imgs
        desc = "每周自动检测缺主图（参考采购图片生成）"
        gen_options = None
    else:  # aplus
        main_img = product.main_image or next(iter(_json_list(product.images)), None)
        if not main_img:
            return {"ok": False, "reason": "主图缺失，等主图补齐后下周生成"}
        refs = [main_img]
        desc = f"每周自动检测缺A+（目标语言：{lang}）"
        gen_options = {"aplus_text_mode": "with_text"}

    if dry_run:
        return {"ok": True, "dry_run": True, "demand_type": demand_type,
                "description": desc, "ref_count": len(refs)}
    rid = _insert_pending(db, tenant_id, product, entries, demand_type, desc, refs, gen_options)
    return {"ok": True, "request_id": rid, "demand_type": demand_type}


def create_tasks(db: Session, tenant_id: int, items: List[Dict[str, Any]],
                 types: List[str], dry_run: bool = False) -> Dict[str, Any]:
    """手动申请：items=[{asin, site}]；types 取 video/image/aplus。"""
    created, skipped, messages = [], [], []
    for item in items:
        asin = (item.get("asin") or "").strip().upper()
        site = normalize_site(item.get("site"))
        if not asin:
            continue
        prow = db.execute(text("""
            SELECT pp.product_id FROM platform_products pp
            WHERE pp.tenant_id = :tid AND pp.deleted_at IS NULL
              AND LOWER(pp.platform) = 'amazon' AND pp.asin = :asin
            LIMIT 1
        """), {"tid": tenant_id, "asin": asin}).fetchone()
        product_id = prow[0] if prow else None
        for kind in types:
            if kind not in KIND_DEMAND:
                continue
            r = create_task_for(db, tenant_id, product_id, asin, site, kind, dry_run=dry_run)
            if r.get("ok"):
                created.append({"asin": asin, "site": site, "kind": kind,
                                "request_id": r.get("request_id"),
                                "unbound": bool(r.get("unbound"))})
            else:
                skipped.append({"asin": asin, "site": site, "kind": kind,
                                "reason": r.get("reason")})
                messages.append(f"{asin} {KIND_DEMAND[kind]}: {r.get('reason')}")
    if not dry_run:
        db.commit()
    return {"created": created, "skipped": skipped, "messages": messages}


# ==================== 自动建单（每周） ====================

def _fill_product_ids(db: Session, tenant_id: int, run_id: int) -> None:
    """结果表 product_id 为空时按 ASIN 回填（文件导入场景）。"""
    rows = db.execute(text("""
        SELECT id, asin, site FROM media_check_results
        WHERE run_id = :rid AND tenant_id = :tid AND product_id IS NULL
    """), {"rid": run_id, "tid": tenant_id}).fetchall()
    for rid, asin, site in rows:
        prow = db.execute(text("""
            SELECT pp.product_id FROM platform_products pp
            WHERE pp.tenant_id = :tid AND pp.deleted_at IS NULL
              AND LOWER(pp.platform) = 'amazon' AND pp.asin = :asin LIMIT 1
        """), {"tid": tenant_id, "asin": asin}).fetchone()
        if prow:
            db.execute(text("""
                UPDATE media_check_results SET product_id = :pid,
                       product_code = (SELECT product_code FROM products WHERE id = :pid)
                WHERE id = :rid
            """), {"pid": prow[0], "rid": rid})
    db.commit()


def run_gap_creation(db: Session, tenant_id: int, run_id: int) -> Dict[str, Any]:
    """按 产品 + 缺失类型(+A+语言) 聚合建单，返回统计。"""
    _fill_product_ids(db, tenant_id, run_id)
    results = db.execute(text("""
        SELECT id, product_id, check_site, site, asin, status,
               has_video, image_count, has_aplus
        FROM media_check_results
        WHERE run_id = :rid AND tenant_id = :tid
    """), {"rid": run_id, "tid": tenant_id}).fetchall()

    by_product: Dict[int, List[Any]] = {}
    for r in results:
        if r.product_id:
            by_product.setdefault(r.product_id, []).append(r)

    stats = {"video_created": 0, "image_created": 0, "aplus_created": 0,
             "skipped_images": [], "skipped_aplus": [], "inconclusive": 0}
    for pid, rows in by_product.items():
        ok_rows = [r for r in rows if r.status == "ok"]
        if not ok_rows:
            stats["inconclusive"] += 1
            continue
        product = _product_row(db, tenant_id, pid)
        if not product:
            continue

        main_exists = bool(product.main_image) or bool(_json_list(product.images)) \
            or any((r.image_count or 0) > 0 for r in ok_rows)

        # 视频：所有 ok 结果均无视频
        if all(not r.has_video for r in ok_rows):
            entries = resolve_entries(db, tenant_id, pid)
            if entries and not task_exists(db, tenant_id, pid, "产品展示视频"):
                refs = _ref_images_from_product(product, entries)
                _insert_pending(db, tenant_id, product, entries, "产品展示视频",
                                "每周自动检测无视频", refs)
                stats["video_created"] += 1

        # 图片：所有 ok 结果均无主图
        if all((r.image_count or 0) == 0 for r in ok_rows):
            if task_exists(db, tenant_id, pid, "白底图"):
                pass
            else:
                is_new, purchase_imgs = load_purchase_images(db, tenant_id, product.product_code)
                if purchase_imgs:
                    entries = resolve_entries(db, tenant_id, pid)
                    if entries:
                        _insert_pending(db, tenant_id, product, entries, "白底图",
                                        "每周自动检测缺主图（参考采购图片生成）", purchase_imgs)
                        stats["image_created"] += 1
                else:
                    stats["skipped_images"].append(
                        {"product_id": pid, "product_code": product.product_code,
                         "reason": "缺参考图，需人工补充"})

        # A+：所有 ok 结果均无 A+，且主图存在
        if all(not r.has_aplus for r in ok_rows):
            if not main_exists:
                stats["skipped_aplus"].append(
                    {"product_id": pid, "product_code": product.product_code,
                     "reason": "主图缺失，等主图补齐后下周生成"})
            else:
                created_langs = set()
                for r in ok_rows:
                    site = normalize_site(r.site or "")
                    lang = lang_of_site(site)
                    if lang in created_langs:
                        continue
                    entries = [e for e in resolve_entries(db, tenant_id, pid, r.asin)
                               if e["site"] == site] or resolve_entries(db, tenant_id, pid, r.asin)
                    if not entries:
                        continue
                    if task_exists(db, tenant_id, pid, "高级A+图", lang):
                        created_langs.add(lang)
                        continue
                    main_img = product.main_image or next(iter(_json_list(product.images)), None)
                    _insert_pending(db, tenant_id, product, entries, "高级A+图",
                                    f"每周自动检测缺A+（目标语言：{lang}）",
                                    [main_img], {"aplus_text_mode": "with_text"})
                    created_langs.add(lang)
                    stats["aplus_created"] += 1
    db.commit()
    return stats


# ==================== 扫描编排 ====================

def _notify(db: Session, tenant_id: int, title: str, content: str) -> None:
    try:
        uids = db.execute(text("""
            SELECT id FROM users WHERE tenant_id = :tid AND deleted_at IS NULL
            ORDER BY id LIMIT 5
        """), {"tid": tenant_id}).fetchall()
        for (uid,) in uids:
            db.execute(text("""
                INSERT INTO notifications (tenant_id, user_id, type, title, content, link)
                VALUES (:tid, :uid, 'system', :title, :content, '/media-check')
            """), {"tid": tenant_id, "uid": uid, "title": title[:100], "content": content[:900]})
        db.commit()
    except Exception:
        db.rollback()


def _run_scan_subprocess(tenant_id: int, run_id: int, targets_path: str, workers: int) -> int:
    cmd = [sys.executable, "-u", SCAN_SCRIPT, "run",
           "--tenant", str(tenant_id), "--run-id", str(run_id), "--workers", str(workers)]
    if targets_path:
        cmd += ["--targets", targets_path]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(cmd, cwd=REPO_ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", env=env)
    # 输出放独立线程读：若在主线程 for-line 读流，子进程 hang 住时读流会永远阻塞，
    # wait(timeout) 永远轮不到（历史上批次因此卡死 28 小时、子进程成孤儿）
    def _drain():
        try:
            for line in proc.stdout or []:
                line = line.rstrip()
                if line:
                    print(f"[媒体检测] {line}", flush=True)
        except Exception:
            pass

    import threading as _threading
    t = _threading.Thread(target=_drain, daemon=True)
    t.start()
    try:
        return proc.wait(timeout=7200)
    except subprocess.TimeoutExpired:
        # 超时必须 kill 整棵进程树（worker 是孙进程），否则扫描进程变成孤儿长期占用资源
        print(f"[媒体检测] 批次 {run_id} 扫描子进程超时（2小时），终止进程树", flush=True)
        _kill_process_tree(proc.pid)
        return -9


def _kill_process_tree(pid: int) -> None:
    """Windows 下按父 PID 终止子进程，再用 taskkill /T 兜底整棵树。"""
    import subprocess as sp

    children = (
        f"Get-CimInstance Win32_Process -Filter \"ParentProcessId={pid}\" | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        sp.run(["powershell", "-NoProfile", "-Command", children], capture_output=True, timeout=60)
    except Exception:
        pass
    try:
        sp.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=60)
    except Exception:
        pass


def start_scan(tenant_id: int, run_id: int, targets: Optional[List[Dict[str, Any]]],
               workers: int = 6, auto_create: bool = True, wait: bool = False,
               patch: bool = False, lock_key: Optional[str] = None) -> Dict[str, Any]:
    """启动扫描：写目标文件 → 子进程 → 补测合并 / 可选自动建单 + 通知。"""
    os.makedirs(CACHE_DIR, exist_ok=True)
    targets_path = ""
    if targets is not None:
        targets_path = os.path.join(CACHE_DIR, f"targets_{run_id}.json")
        with open(targets_path, "w", encoding="utf-8") as f:
            json.dump(targets, f, ensure_ascii=False)

    def _job():
        from database.database import SessionLocal
        db = SessionLocal()
        try:
            code = _run_scan_subprocess(tenant_id, run_id, targets_path, workers)
            if code != 0:
                # 子进程失败必须标记，否则批次永远卡在 running
                print(f"[媒体检测] 批次 {run_id} 扫描子进程异常退出（code={code}）", flush=True)
                _mark_failed_run(db, run_id, f"扫描子进程异常退出 code={code}")
                return
            if patch:
                merge_patch_run(db, tenant_id, run_id)
            elif auto_create:
                stats = run_gap_creation(db, tenant_id, run_id)
                total = stats["video_created"] + stats["image_created"] + stats["aplus_created"]
                db.execute(text("""
                    UPDATE media_check_runs SET created_tasks = :n, summary = :s WHERE id = :rid
                """), {"n": total, "rid": run_id, "s": _dumps(stats)})
                db.commit()
                _notify(db, tenant_id, "媒体缺失检测完成",
                        f"自动建单：视频 {stats['video_created']}、图片 {stats['image_created']}、"
                        f"A+ {stats['aplus_created']}；跳过图片 {len(stats['skipped_images'])}、"
                        f"跳过A+ {len(stats['skipped_aplus'])}")
        except Exception as e:
            # 后台线程里任何异常都不能让批次静默卡在 running
            print(f"[媒体检测] 批次 {run_id} 后台任务异常: {type(e).__name__}: {e}", flush=True)
            _mark_failed_run(db, run_id, f"后台任务异常: {type(e).__name__}: {str(e)[:300]}")
        finally:
            if lock_key:
                try:
                    from services.scheduler import release_distributed_lock

                    release_distributed_lock(db, lock_key)
                except Exception as e:
                    print(f"[媒体检测] 释放检测锁失败: {e}", flush=True)
            db.close()

    if wait:
        _job()
        return {"run_id": run_id, "done": True}
    threading.Thread(target=_job, daemon=True).start()
    return {"run_id": run_id, "started": True}


def _kill_orphan_browsers(run_id: int) -> None:
    """清理该批次残留的孤儿 headless 浏览器（按临时目录 profile 命名精准匹配，不影响用户自己的浏览器）。"""
    import subprocess as sp

    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='chrome-headless-shell.exe'\" | "
        f"Where-Object {{ $_.CommandLine -like '*profile_{run_id}_' }} | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        sp.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=60)
    except Exception:
        pass


def resume_interrupted_runs(tenant_id: int) -> Dict[str, Any]:
    """后端启动时恢复被中断的检测批次（status 仍是 running 且结果 5 分钟未推进）。

    有目标文件的批次（手动检测）按原目标续跑；无目标文件的（定时全量）按数据库在售目标续跑。
    run_scan 内部会跳过该批次已检测的 (check_site, asin)，已得结论不会重测。
    """
    from database.database import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(text("""
            SELECT c.id FROM media_check_runs c
            LEFT JOIN (SELECT run_id, MAX(checked_at) last_at
                       FROM media_check_results GROUP BY run_id) s ON s.run_id = c.id
            WHERE c.tenant_id = :tid AND c.status = 'running'
              AND COALESCE(s.last_at, c.started_at) < (NOW() - INTERVAL 5 MINUTE)
        """), {"tid": tenant_id}).fetchall()
        run_ids = [int(r[0]) for r in rows]
    finally:
        db.close()

    resumed, skipped = [], []
    cfg = get_config(db, tenant_id)
    for rid in run_ids:
        # 结果仍在推进 → 原子进程还活着，跳过避免重复扫描
        try:
            db2 = SessionLocal()
            last = db2.execute(text(
                "SELECT MAX(checked_at) FROM media_check_results WHERE run_id = :rid"
            ), {"rid": rid}).scalar()
            db2.close()
        except Exception:
            last = None
        if last and last >= datetime.now() - timedelta(minutes=5):
            skipped.append(rid)
            continue
        # 批次已死：先精准清理残留的孤儿浏览器，避免与续跑进程并存
        _kill_orphan_browsers(rid)
        targets_path = os.path.join(CACHE_DIR, f"targets_{rid}.json")
        targets = None
        if os.path.exists(targets_path):
            try:
                with open(targets_path, encoding="utf-8") as f:
                    targets = json.load(f)
            except Exception:
                targets = None
        try:
            start_scan(tenant_id, rid, targets,
                       workers=int(cfg.get("workers") or 6), auto_create=False)
            resumed.append(rid)
        except Exception:
            skipped.append(rid)
    return {"resumed": resumed, "skipped_active": skipped}
