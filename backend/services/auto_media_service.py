# -*- coding: utf-8 -*-
"""开发机器人新品：阶段4 自动提报判定 + 阶段5 媒体任务自动建单/生成。

阶段4：
- 资格：仅 products.auto_media_enabled=1 的开发新品自动流程产品参与；老品/手工建档产品不参与自动提报；
- 条件：平台商品已回传 ASIN + 仓库已传图（ad_product_info 六面图/尺寸图/平铺图）+ 尚未提报；
- 跳过规则：任务中心已有同产品同类型任务、产品已有对应媒体、自动提报历史含失败记录（不自动重试）；
  Listing图 / A+图 按「产品 + 站点」判重；视频（产品展示）按产品级判重（跨站点复用，仅提报一次）；
- 幂等：auto_media_submissions 表 (tenant, product, kind, site) 唯一占位；
- 触发：ASIN 回传/仓库传图事件、定时补偿扫描（每晚 20:00-次日 08:00 每小时，默认关闭）、手动检查接口；
- 护栏：单轮扫描候选/新建/错误上限、单租户进行中自动任务上限、全局图片/视频生成并发上限。

阶段5：
- 先自动创建 Listing 图任务（Listing 图片业务线），自动生成后进入「待确认」，并预选最终角色；
- Listing 图审核通过后：回写开发机器人美工传图 + 产品管理产品图集 → 自动触发 RPA 上传，
  同时自动创建并生成 A+ 图任务（同站点）与视频任务（产品展示，产品级一次）。
"""
import base64
import hashlib
import json
import logging
import ssl
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.ssl_ import create_urllib3_context
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class _TLS12Adapter(HTTPAdapter):
    """部分反代/网关对 OpenSSL 默认 TLS 行为兼容性差（握手 EOF），固定 TLS1.2 可稳定建连。"""

    def init_poolmanager(self, *args, **kwargs):
        ctx = create_urllib3_context()
        try:
            ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        except Exception:
            pass
        try:
            ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
        except Exception:
            pass
        kwargs["ssl_context"] = ctx
        return super().init_poolmanager(*args, **kwargs)


def _http_session() -> requests.Session:
    sess = requests.Session()
    sess.mount("https://", _TLS12Adapter())
    sess.mount("http://", _TLS12Adapter())
    return sess

KIND_LISTING = "listing"
KIND_APLUS = "aplus_standard"
KIND_VIDEO = "video_showcase"

LISTING_SLOTS = ["MAIN", "PT01", "PT02", "PT03", "PT04", "PT05", "PT06"]
APLUS_SLOTS = ["BRAND_BANNER", "A+L02", "A+L03", "A+L04", "A+L05"]
LISTING_IMAGE_COUNT = 7
APLUS_IMAGE_COUNT = 5

# 安全护栏（防止历史产品被批量补建任务 / 生成任务无限制并发压垮接口与数据库）
SCAN_MAX_CANDIDATES = 20        # 单轮补偿扫描最多检查产品数
SCAN_MAX_CREATED = 5            # 单轮补偿扫描最多新建任务数
SCAN_MAX_ERRORS = 3             # 单轮扫描错误达到上限即中止本轮
TENANT_MAX_ACTIVE_TASKS = 4     # 单租户同时进行中的自动媒体任务上限（待生成/生成中）
IMAGE_MAX_CONCURRENCY = 2       # 全局自动图片生成并发任务数
VIDEO_MAX_CONCURRENCY = 1       # 全局自动视频生成并发任务数

# 全局有界线程池：所有自动生成任务共享，替代每单新开线程
_IMAGE_GEN_EXECUTOR = ThreadPoolExecutor(max_workers=IMAGE_MAX_CONCURRENCY,
                                         thread_name_prefix="auto-media-img")
_VIDEO_GEN_EXECUTOR = ThreadPoolExecutor(max_workers=VIDEO_MAX_CONCURRENCY,
                                         thread_name_prefix="auto-media-video")


# ==================== 基础工具 ====================

def _s(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ("" if v is None else str(v).strip())


def _json(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        if isinstance(raw, (list, dict)):
            return raw
        return json.loads(raw)
    except Exception:
        return default


def _dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)


def _norm_site(site: Any) -> str:
    raw = _s(site)
    if not raw:
        return "UNKNOWN"
    return raw.upper()


def _parse_media_list(raw: Any) -> List[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [_s(x) for x in raw if _s(x)]
    val = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else str(raw)
    val = val.strip()
    if not val:
        return []
    try:
        parsed = json.loads(val)
        if isinstance(parsed, list):
            return [_s(x) for x in parsed if _s(x)]
        if isinstance(parsed, str) and parsed.strip():
            return [parsed.strip()]
    except Exception:
        pass
    return [p.strip() for p in val.split(",") if p.strip()]


def _resolve_actor(db: Session, tenant_id: int, user: Any = None) -> SimpleNamespace:
    """取可用的操作人（未传时取租户内管理员/首个用户）。"""
    if user is not None and getattr(user, "id", None):
        return SimpleNamespace(
            id=int(getattr(user, "id")),
            username=getattr(user, "username", "") or "system",
            nickname=getattr(user, "nickname", None) or getattr(user, "username", "") or "系统",
            tenant_id=int(tenant_id),
        )
    row = db.execute(text("""
        SELECT id, username, COALESCE(NULLIF(nickname, ''), username)
        FROM users
        WHERE tenant_id = :tid AND deleted_at IS NULL
        ORDER BY CASE WHEN LOWER(COALESCE(role, '')) IN ('admin', 'administrator') THEN 0 ELSE 1 END, id
        LIMIT 1
    """), {"tid": tenant_id}).first()
    if row:
        return SimpleNamespace(id=int(row[0]), username=row[1] or "system",
                               nickname=row[2] or row[1] or "系统", tenant_id=int(tenant_id))
    return SimpleNamespace(id=0, username="system", nickname="系统", tenant_id=int(tenant_id))


def _log(db: Session, tenant_id: int, request_id: int, actor: Any, action: str, note: str = "") -> None:
    try:
        db.execute(text("""
            INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
            VALUES (:tid, :rid, :uid, :uname, :action, :note)
        """), {
            "tid": tenant_id, "rid": request_id,
            "uid": getattr(actor, "id", None),
            "uname": getattr(actor, "nickname", None) or getattr(actor, "username", None) or "系统",
            "action": action, "note": (note or "")[:1000],
        })
    except Exception:
        logger.warning("写媒体单据日志失败 request=%s action=%s", request_id, action)


def _load_product_info(db: Session, tenant_id: int, product_id: int) -> Optional[Dict[str, Any]]:
    row = db.execute(text("""
        SELECT id, product_code, name, name_en, brand, main_image, images, aplus_images, videos, video_url,
               auto_media_enabled
        FROM products
        WHERE id = :pid AND tenant_id = :tid AND deleted_at IS NULL
    """), {"pid": product_id, "tid": tenant_id}).mappings().first()
    return dict(row) if row else None


def _is_auto_media_eligible(product: Dict[str, Any]) -> bool:
    """是否具备开发新品自动媒体提报资格（仅新品自动创建时置 1，老品默认 0）。"""
    try:
        return int(product.get("auto_media_enabled") or 0) == 1
    except (TypeError, ValueError):
        return False


def _active_auto_jobs(db: Session, tenant_id: int) -> int:
    """租户内进行中的自动媒体任务数（待生成且正在排队/生成中）。"""
    return int(db.execute(text("""
        SELECT COUNT(*) FROM media_requests mr
        WHERE mr.tenant_id = :tid AND mr.deleted_at IS NULL
          AND mr.stage = '待生成' AND COALESCE(mr.gen_status, '生成中') = '生成中'
          AND EXISTS (
              SELECT 1 FROM auto_media_submissions s
              WHERE s.tenant_id = mr.tenant_id AND s.media_request_id = mr.id
          )
    """), {"tid": tenant_id}).scalar() or 0)


def _load_platform_groups(db: Session, tenant_id: int, product_id: int):
    """返回 (product_tuple, groups, all_asin_entries)。groups: {site_key: [entry, ...]}"""
    from routers.video_bindings import _load_platform_sku_entries

    product, entries = _load_platform_sku_entries(db, tenant_id, product_id, ["amazon"])
    asin_entries = [
        e for e in entries
        if (e.get("platform") or "").lower() == "amazon" and _s(e.get("asin"))
    ]
    groups: Dict[str, List[dict]] = {}
    for e in asin_entries:
        groups.setdefault(_norm_site(e.get("site")), []).append(e)
    return product, groups, asin_entries


def _safe_platform_items(entries: List[dict]) -> List[dict]:
    out = []
    for e in entries:
        out.append({
            "pp_id": int(e["pp_id"]),
            "store_id": int(e["store_id"]),
            "platform": (e.get("platform") or "amazon").lower(),
            "sku": _s(e.get("sku")),
            "store_name": _s(e.get("store_name")),
            "site": _s(e.get("site")),
            "asin": _s(e.get("asin")),
            "offer_id": _s(e.get("sku")),
            "has_asin": bool(_s(e.get("asin"))),
            "has_credentials": bool(e.get("ziniao_account")) if e.get("platform") == "amazon" else bool(e.get("has_credentials")),
        })
    return out


def get_warehouse_images(db: Session, tenant_id: int, product: Dict[str, Any]) -> List[str]:
    """开发机器人仓库传图（六面图 + 尺寸图 + 平铺图），无序去重保序。"""
    product_code = _s(product.get("product_code"))
    if not product_code:
        return []
    row = db.execute(text("""
        SELECT six_face_image, size_image, flat_image
        FROM ad_product_info
        WHERE tenant_id = :tid AND product_code = :pc AND deleted_at IS NULL
        ORDER BY id DESC LIMIT 1
    """), {"tid": tenant_id, "pc": product_code}).first()
    if not row:
        return []
    urls: List[str] = []
    for raw in row:
        for u in _parse_media_list(raw):
            if u and u not in urls:
                urls.append(u)
    return urls


def _items_have_site(raw_items: Any, site_key: str) -> bool:
    items = _json(raw_items, []) or []
    for it in items:
        if isinstance(it, dict) and _norm_site(it.get("site")) == site_key:
            return True
    return False


def _find_existing_task(db: Session, tenant_id: int, product_id: int,
                        kind: str, site_key: Optional[str] = None) -> Optional[int]:
    """任务中心是否已有该产品同类型任务（忽略阶段：已建单即视为已有任务）。"""
    rows = db.execute(text("""
        SELECT id, image_business_type, demand_type, demand_types, video_type, platform_items
        FROM media_requests
        WHERE tenant_id = :tid AND product_id = :pid AND deleted_at IS NULL
        ORDER BY id DESC
    """), {"tid": tenant_id, "pid": product_id}).fetchall()
    for r in rows:
        rid, ibt, dt, dts, vt, items = r[0], _s(r[1]).lower(), _s(r[2]), r[3], _s(r[4]), r[5]
        if kind == KIND_LISTING:
            if not (ibt == "listing" or dt == "Listing 图片"):
                continue
        elif kind == KIND_APLUS:
            if not (ibt == "aplus_standard" or dt == "普通 A+ 图片"):
                continue
        elif kind == KIND_VIDEO:
            types = _json(dts, []) or []
            if not (vt == "产品展示" or dt == "产品展示视频" or "产品展示视频" in types):
                continue
        else:
            continue
        if kind in (KIND_LISTING, KIND_APLUS) and site_key:
            if not _items_have_site(items, site_key):
                continue
        return int(rid)
    return None


def _has_existing_media(db: Session, tenant_id: int, product: Dict[str, Any], kind: str) -> bool:
    """产品是否已有对应类型媒体（老品已有媒体 → 跳过相关任务）。"""
    if kind == KIND_LISTING:
        if _parse_media_list(product.get("images")):
            return True
        bound_type = "listing"
    elif kind == KIND_APLUS:
        if _parse_media_list(product.get("aplus_images")):
            return True
        bound_type = "aplus"
    elif kind == KIND_VIDEO:
        if _parse_media_list(product.get("videos")) or _s(product.get("video_url")):
            return True
        return False
    else:
        return False
    try:
        has_table = db.execute(text("SHOW TABLES LIKE 'product_bound_images'")).first()
        if has_table:
            hit = db.execute(text("""
                SELECT id FROM product_bound_images
                WHERE tenant_id = :tid AND product_id = :pid AND image_type = :itype AND deleted_at IS NULL
                LIMIT 1
            """), {"tid": tenant_id, "pid": product["id"], "itype": bound_type}).first()
            if hit:
                return True
    except Exception:
        pass
    return False


def _get_title(db: Session, tenant_id: int, product: Dict[str, Any]) -> str:
    pc = _s(product.get("product_code"))
    if pc:
        try:
            r = db.execute(text("""
                SELECT title_en, product_name_zh FROM ad_product_info
                WHERE tenant_id = :tid AND product_code = :pc AND deleted_at IS NULL
                ORDER BY id DESC LIMIT 1
            """), {"tid": tenant_id, "pc": pc}).first()
            if r and _s(r[0]):
                return _s(r[0])[:500]
        except Exception:
            pass
    r = db.execute(text("""
        SELECT COALESCE(NULLIF(title_en, ''), NULLIF(title, ''))
        FROM platform_products
        WHERE tenant_id = :tid AND product_id = :pid AND deleted_at IS NULL
          AND (COALESCE(title_en, '') <> '' OR COALESCE(title, '') <> '')
        ORDER BY id LIMIT 1
    """), {"tid": tenant_id, "pid": product["id"]}).first()
    if r and _s(r[0]):
        return _s(r[0])[:500]
    return (_s(product.get("name_en")) or _s(product.get("name")) or _s(product.get("product_code")) or "Product")[:500]


def _get_bullets(db: Session, tenant_id: int, product: Dict[str, Any], entries: List[dict]) -> str:
    try:
        r = db.execute(text("""
            SELECT bullet_points FROM platform_products
            WHERE tenant_id = :tid AND product_id = :pid AND deleted_at IS NULL
              AND COALESCE(bullet_points, '') <> ''
            ORDER BY id LIMIT 1
        """), {"tid": tenant_id, "pid": product["id"]}).first()
        if r and _s(r[0]):
            return _s(r[0])[:4000]
    except Exception:
        pass
    asins = [_s(e.get("asin")) for e in entries if _s(e.get("asin"))]
    if asins:
        try:
            ph = ",".join(f":a{i}" for i in range(len(asins)))
            params = {f"a{i}": a for i, a in enumerate(asins)}
            params["tid"] = tenant_id
            r = db.execute(text(f"""
                SELECT bullet_points FROM product_page_info
                WHERE tenant_id = :tid AND asin IN ({ph}) AND COALESCE(bullet_points, '') <> ''
                LIMIT 1
            """), params).first()
            if r and _s(r[0]):
                return _s(r[0])[:4000]
        except Exception:
            pass
    return _get_title(db, tenant_id, product)


def _listing_reference_urls(db: Session, tenant_id: int, product: Dict[str, Any],
                            listing_request_id: Optional[int] = None,
                            site_key: Optional[str] = None) -> List[str]:
    urls: List[str] = []

    def _final_urls(rid: int) -> List[str]:
        rows = db.execute(text("""
            SELECT a.url
            FROM media_request_final_images fi
            JOIN ai_studio_assets a ON a.id = fi.asset_id
            WHERE fi.tenant_id = :tid AND fi.request_id = :rid AND fi.is_current = 1
              AND a.deleted_at IS NULL AND COALESCE(a.url, '') <> ''
            ORDER BY FIELD(fi.role_code, 'MAIN', 'SIZE', 'BRAND_BANNER', 'UPLOAD'), fi.id
        """), {"tid": tenant_id, "rid": rid}).fetchall()
        out = [r[0] for r in rows if r[0]]
        if not out:
            mr = db.execute(text("SELECT media_urls, media_url FROM media_requests WHERE id = :id AND tenant_id = :tid"),
                            {"id": rid, "tid": tenant_id}).first()
            if mr:
                out = [u for u in (_json(mr[0], []) or []) if u] or ([mr[1]] if mr[1] else [])
        return out

    if listing_request_id:
        urls = _final_urls(listing_request_id)
    if not urls:
        existing = _find_existing_task(db, tenant_id, product["id"], KIND_LISTING, site_key)
        if existing:
            urls = _final_urls(existing)
    if not urls:
        urls = _parse_media_list(product.get("images"))
    if not urls and listing_request_id:
        # 兜底：用 Listing 任务的 media_urls（未设置最终角色时）
        mr = db.execute(text("SELECT media_urls, media_url FROM media_requests WHERE id = :id AND tenant_id = :tid"),
                        {"id": listing_request_id, "tid": tenant_id}).first()
        if mr:
            urls = [u for u in (_json(mr[0], []) or []) if u] or ([mr[1]] if mr[1] else [])
    return list(dict.fromkeys([u for u in urls if u]))


# ==================== 占位表 ====================

def _claim(db: Session, tenant_id: int, product_id: int, kind: str, site_key: str) -> Tuple[bool, Optional[int]]:
    """唯一占位：已有记录（含 failed）一律不再自动重试，失败需人工处理。"""
    existing = db.execute(text("""
        SELECT id, status FROM auto_media_submissions
        WHERE tenant_id = :tid AND product_id = :pid AND media_kind = :kind AND site_key = :site
    """), {"tid": tenant_id, "pid": product_id, "kind": kind, "site": site_key}).mappings().first()
    if existing:
        return False, int(existing["id"])
    try:
        res = db.execute(text("""
            INSERT INTO auto_media_submissions
                (tenant_id, product_id, media_kind, site_key, status, created_at, updated_at)
            VALUES (:tid, :pid, :kind, :site, 'processing', NOW(), NOW())
        """), {"tid": tenant_id, "pid": product_id, "kind": kind, "site": site_key})
        db.commit()
        return True, int(res.lastrowid)
    except IntegrityError:
        db.rollback()
        return False, None


def _finish_claim(db: Session, claim_id: Optional[int], status: str,
                  request_id: Optional[int] = None, reason: Optional[str] = None) -> None:
    if not claim_id:
        return
    db.execute(text("""
        UPDATE auto_media_submissions
        SET status = :st, media_request_id = COALESCE(:rid, media_request_id),
            reason = :reason, updated_at = NOW()
        WHERE id = :id
    """), {"st": status, "rid": request_id, "reason": (reason or "")[:500] or None, "id": claim_id})
    db.commit()


# ==================== 建单 ====================

def _insert_image_business_request(
    db: Session, tenant_id: int, product: Dict[str, Any], entries: List[dict],
    ibt: str, refs: List[str], gen_options: Dict[str, Any], actor: SimpleNamespace,
) -> int:
    next_no = db.execute(text("SELECT COALESCE(MAX(no), 0) + 1 FROM media_requests WHERE tenant_id = :tid"),
                         {"tid": tenant_id}).scalar() or 1
    label = "Listing 图片" if ibt == KIND_LISTING else "普通 A+ 图片"
    safe_items = _safe_platform_items(entries)
    product_image = product.get("main_image") or (next(iter(_parse_media_list(product.get("images"))), "") or "")
    res = db.execute(text("""
        INSERT INTO media_requests
            (tenant_id, no, seq, parent_id, product_id, product_code, product_name, product_image,
             platform, platform_items, demand_types, demand_type, description, prompt, ref_images,
             ratio, resolution, duration, video_type, stage, image_business_type, image_workflow_version,
             media_url, media_urls, media_type, media_style, hd_url, gen_options,
             gen_status, gen_kind, gen_user_id, gen_time,
             submitter_id, submitter_name, submit_time, created_at, updated_at)
        VALUES
            (:tid, :no, :seq, NULL, :pid, :pcode, :pname, :pimg,
             'amazon', :items, :types, :dtype, '', '', :refs,
             NULL, NULL, NULL, '', '待生成', :ibt, 'v1',
             NULL, NULL, NULL, NULL, NULL, :gopts,
             '生成中', 'image', :uid, NOW(),
             :uid, :uname, NOW(), NOW(), NOW())
    """), {
        "tid": tenant_id, "no": int(next_no), "seq": str(int(next_no)),
        "pid": product["id"], "pcode": product.get("product_code") or "",
        "pname": product.get("name") or "", "pimg": product_image,
        "items": _dumps(safe_items), "types": _dumps([label]), "dtype": label,
        "refs": _dumps(refs), "ibt": ibt, "gopts": _dumps(gen_options),
        "uid": actor.id, "uname": actor.nickname or actor.username,
    })
    return int(res.lastrowid)


def _insert_video_request(
    db: Session, tenant_id: int, product: Dict[str, Any], all_entries: List[dict],
    refs: List[str], actor: SimpleNamespace,
) -> int:
    next_no = db.execute(text("SELECT COALESCE(MAX(no), 0) + 1 FROM media_requests WHERE tenant_id = :tid"),
                         {"tid": tenant_id}).scalar() or 1
    safe_items = _safe_platform_items(all_entries)
    product_image = product.get("main_image") or (next(iter(_parse_media_list(product.get("images"))), "") or "")
    res = db.execute(text("""
        INSERT INTO media_requests
            (tenant_id, no, seq, parent_id, product_id, product_code, product_name, product_image,
             platform, platform_items, demand_types, demand_type, description, prompt, ref_images,
             ratio, resolution, duration, video_type, stage, image_business_type, image_workflow_version,
             media_url, media_urls, media_type, media_style, hd_url, gen_options,
             gen_status, gen_kind, gen_user_id, gen_time,
             submitter_id, submitter_name, submit_time, created_at, updated_at)
        VALUES
            (:tid, :no, :seq, NULL, :pid, :pcode, :pname, :pimg,
             'amazon', :items, :types, '产品展示视频', '', '', :refs,
             '16:9', '0.5', 15, '产品展示', '待生成', NULL, NULL,
             NULL, NULL, NULL, NULL, NULL, NULL,
             '生成中', 'video', :uid, NOW(),
             :uid, :uname, NOW(), NOW(), NOW())
    """), {
        "tid": tenant_id, "no": int(next_no), "seq": str(int(next_no)),
        "pid": product["id"], "pcode": product.get("product_code") or "",
        "pname": product.get("name") or "", "pimg": product_image,
        "items": _dumps(safe_items), "types": _dumps(["产品展示视频"]),
        "refs": _dumps(refs), "uid": actor.id, "uname": actor.nickname or actor.username,
    })
    return int(res.lastrowid)


# ==================== 自动生成：图片（Listing / A+） ====================

def _get_image_profile(db: Session, tenant_id: int) -> Dict[str, Any]:
    from services.ai_studio_settings_service import resolve_proxy_target, latest_row, _json_load

    target = resolve_proxy_target(db, tenant_id, "image") or resolve_proxy_target(db, tenant_id, "generation")
    if not target:
        raise RuntimeError("未配置图片生成 API（请先在图片工作台设置中配置图片生成槽位）")
    extra: Dict[str, Any] = {}
    try:
        row = latest_row(db, tenant_id)
        settings = _json_load(row.settings_json, {}) if row else {}
        prof = next((p for p in (settings.get("profiles") or []) if _s(p.get("id")) == target.get("profile_id")), {})
        extra = {"responseFormatB64Json": bool(prof.get("responseFormatB64Json")),
                 "codexCli": bool(prof.get("codexCli")),
                 "timeout": prof.get("timeout")}
    except Exception:
        pass
    return {**target, **extra}


def _build_listing_prompts(title: str) -> List[str]:
    t = (title or "Product")[:200]
    base = "Use the provided product reference photos as the exact product appearance. No text, no watermark, no logo."
    return [
        f"Amazon product listing MAIN image for {t}. Professional studio product photography, pure white background, product centered occupying about 85% of the frame, sharp focus, high detail. {base}",
        f"Amazon product listing secondary image for {t}. Clean size / structure detail shot on a light neutral background, showing proportions and key parts clearly. {base}",
        f"Amazon product listing lifestyle image for {t}. Product in use in a bright modern home environment, natural lighting, realistic commercial photography. {base}",
        f"Amazon product listing feature highlight image for {t}. Elegant composition showing main selling features and premium materials, soft studio lighting. {base}",
        f"Amazon product listing multi-angle image for {t}. Fresh angle showing key details and build quality, clean minimal background, e-commerce photography. {base}",
        f"Amazon product listing close-up image for {t}. Macro close-up highlighting texture, craftsmanship and fine details, crisp focus, clean background. {base}",
        f"Amazon product listing scenario image for {t}. Lifestyle scene showing convenience and versatility in daily use, natural light, modern aesthetic. {base}",
    ]


def _build_aplus_prompts(product_name: str, selling_points: str) -> List[str]:
    pn = (product_name or "Product")[:150]
    sp = (selling_points or pn)[:700]
    base = f"Amazon A+ content image for {pn}. Selling points: {sp}. Use the provided listing images as exact product reference. No text, no watermark, no logo."
    return [
        base + " Wide brand banner hero composition, premium lifestyle scene, clean modern layout.",
        base + " Feature highlight module image focusing on core benefit with clean bright lighting.",
        base + " Detail close-up module image showing materials and quality with soft studio lighting.",
        base + " Lifestyle usage scenario image in a modern home setting with natural light.",
        base + " Product showcase module image with clean premium e-commerce composition.",
    ]


def _compress_ref_image(data: bytes, mime: str = "image/jpeg") -> Tuple[bytes, str]:
    """参考图先压缩为 <=1024px JPEG，避免上传大图导致写超时。"""
    try:
        import io
        from PIL import Image

        im = Image.open(io.BytesIO(data))
        im = im.convert("RGB")
        im.thumbnail((1024, 1024), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85, optimize=True)
        return buf.getvalue(), "image/jpeg"
    except Exception:
        return data, mime or "image/jpeg"


def _download_refs_for_api(urls: List[str], limit: int = 8) -> List[Tuple[str, bytes, str]]:
    out: List[Tuple[str, bytes, str]] = []
    with _http_session() as sess:
        for idx, url in enumerate([u for u in urls if u][:limit]):
            try:
                resp = sess.get(url, timeout=(30, 120))
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "image/jpeg").split(";")[0].strip()
                if not ctype.startswith("image/"):
                    ctype = "image/jpeg"
                content, ctype = _compress_ref_image(resp.content, ctype)
                out.append((f"ref-{idx + 1}.jpg", content, ctype))
            except Exception as e:
                logger.warning("[自动媒体] 参考图下载失败 %s: %s", url[:120], str(e)[:120])
    if not out:
        raise RuntimeError("参考图全部下载失败")
    return out


def _call_image_api(profile: Dict[str, Any], prompt: str, refs: List[Tuple[str, bytes, str]],
                    size: str = "2048x2048") -> Tuple[bytes, str]:
    base_url = _s(profile.get("base_url")).rstrip("/")
    api_key = _s(profile.get("api_key"))
    model = _s(profile.get("model"))
    if not base_url or not api_key or not model:
        raise RuntimeError("图片生成 API 配置不完整")
    url = base_url + "/images/edits"
    data = {
        "model": model,
        "prompt": prompt,
        "size": size,
        "output_format": "jpeg",
        "quality": "auto",
        "n": "1",
    }
    if profile.get("responseFormatB64Json"):
        data["response_format"] = "b64_json"
    files = [("image[]", (name, content, mime)) for name, content, mime in refs]
    headers = {"Authorization": f"Bearer {api_key}"}
    read_timeout = int(profile.get("timeout") or 300)
    with _http_session() as sess:
        resp = sess.post(url, headers=headers, files=files, data=data,
                         timeout=(60, read_timeout))
        if resp.status_code == 400 and size != "1024x1024":
            # 兼容部分网关不支持大尺寸：降级重试一次
            try:
                msg = resp.text or ""
            except Exception:
                msg = ""
            if "size" in msg.lower() or "2048" in msg:
                data["size"] = "1024x1024"
                files = [("image[]", (name, content, mime)) for name, content, mime in refs]
                resp = sess.post(url, headers=headers, files=files, data=data,
                                 timeout=(60, read_timeout))
        if resp.status_code != 200:
            raise RuntimeError(f"图片生成接口失败 HTTP {resp.status_code}: {resp.text[:200]}")
        payload = resp.json()
        items = payload.get("data") or []
        if not items:
            raise RuntimeError(f"图片生成接口未返回图片: {str(payload)[:200]}")
        item = items[0] or {}
        if item.get("b64_json"):
            raw = base64.b64decode(item["b64_json"])
            return raw, "image/jpeg"
        if item.get("url"):
            img = sess.get(item["url"], timeout=120)
            img.raise_for_status()
            ctype = (img.headers.get("content-type") or "image/jpeg").split(";")[0].strip()
            return img.content, ctype if ctype.startswith("image/") else "image/jpeg"
    raise RuntimeError("图片生成接口返回结构无法识别（缺少 b64_json / url）")


def _mark_task_failed(db: Session, tenant_id: int, request_id: int, error: str) -> None:
    try:
        db.rollback()
    except Exception:
        pass
    note = (error or "自动生成失败")[:900]
    db.execute(text("""
        UPDATE media_requests
        SET gen_status = '失败', gen_time = NOW(), updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {"id": request_id, "tid": tenant_id})
    _log(db, tenant_id, request_id, None, "自动生成失败", note)
    db.execute(text("""
        UPDATE auto_media_submissions
        SET status = 'failed', reason = :reason, updated_at = NOW()
        WHERE tenant_id = :tid AND media_request_id = :rid
    """), {"tid": tenant_id, "rid": request_id, "reason": note[:500]})
    db.commit()


def _auto_generate_image_task(db: Session, tenant_id: int, request_id: int, user_id: int) -> None:
    from services import ai_studio_service
    from models.ai_studio import AIStudioAsset

    row = db.execute(text("SELECT * FROM media_requests WHERE id = :id AND tenant_id = :tid"),
                     {"id": request_id, "tid": tenant_id}).mappings().first()
    if not row or row["stage"] != "待生成":
        return
    ibt = _s(row.get("image_business_type")).lower()
    is_aplus = ibt == KIND_APLUS
    slots = APLUS_SLOTS if is_aplus else LISTING_SLOTS
    gen_options = _json(row.get("gen_options"), {}) or {}
    product_code = _s(row.get("product_code"))
    product_name = _s(row.get("product_name"))
    ref_urls = [u for u in (_json(row.get("ref_images"), []) or []) if u]
    if not ref_urls:
        raise RuntimeError("单据缺少参考图，无法生成")
    refs = _download_refs_for_api(ref_urls, limit=8)
    profile = _get_image_profile(db, tenant_id)
    if is_aplus:
        prompts = _build_aplus_prompts(product_name, _s(gen_options.get("title_bullets")))
        api_size = "1536x1024"
    else:
        prompts = _build_listing_prompts(_s(gen_options.get("title_bullets")) or product_name)
        api_size = "2048x2048"
    if len(prompts) != len(slots):
        raise RuntimeError("生成槽位数量不匹配")
    logger.info("[自动媒体] 任务 %s 开始生成%s图片：%s 张，参考图 %s 张",
                request_id, "A+" if is_aplus else " Listing ", len(slots), len(refs))

    results: List[Optional[Tuple[bytes, str]]] = [None] * len(slots)

    def _run_one(idx: int):
        raw, mime = _call_image_api(profile, prompts[idx], refs, api_size)
        return idx, raw, mime

    errors: List[str] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_run_one, i) for i in range(len(slots))]
        for fut in futures:
            try:
                idx, raw, mime = fut.result()
                results[idx] = (raw, mime)
            except Exception as e:
                errors.append(str(e)[:200])
    if any(r is None for r in results):
        raise RuntimeError("部分图片生成失败：" + "；".join(errors[:2]))

    actor_obj = SimpleNamespace(id=user_id, tenant_id=tenant_id, username="auto", nickname="系统自动提报")
    assets: List[Dict[str, Any]] = []
    for slot, res in zip(slots, results):
        assert res is not None
        raw, mime = res
        digest = hashlib.sha256(raw).hexdigest()[:64]
        ai_studio_service.upsert_asset(
            db, actor_obj, client_key=digest, data=raw,
            filename=f"{product_code or 'auto'}_{slot}.jpg", source="generated", mime=mime,
        )
        arow = db.query(AIStudioAsset).filter(
            AIStudioAsset.tenant_id == tenant_id,
            AIStudioAsset.user_id == user_id,
            AIStudioAsset.client_key == digest,
        ).first()
        if not arow:
            raise RuntimeError("图片资产登记失败")
        assets.append({"asset_id": int(arow.id), "client_key": arow.client_key, "url": arow.url})

    # 归集到单据 + 自动预选最终角色（美工可在待确认页调整）
    existing = db.execute(text("""
        SELECT id FROM media_request_assets
        WHERE tenant_id = :tid AND request_id = :rid
    """), {"tid": tenant_id, "rid": request_id}).fetchall()
    if existing:
        db.execute(text("DELETE FROM media_request_assets WHERE tenant_id = :tid AND request_id = :rid"),
                   {"tid": tenant_id, "rid": request_id})
    for slot, a in zip(slots, assets):
        db.execute(text("""
            INSERT INTO media_request_assets
                (tenant_id, request_id, asset_id, asset_client_key, source_task_id,
                 source_type, source_slot, parent_asset_id, version_no, created_by, created_at)
            VALUES (:tid, :rid, :aid, :akey, NULL, 'generated', :slot, NULL, 1, :uid, NOW())
        """), {"tid": tenant_id, "rid": request_id, "aid": a["asset_id"],
               "akey": a["client_key"], "slot": slot, "uid": user_id})
    db.execute(text("""
        UPDATE media_request_final_images SET is_current = 0
        WHERE tenant_id = :tid AND request_id = :rid AND is_current = 1
    """), {"tid": tenant_id, "rid": request_id})
    if is_aplus:
        roles = [("BRAND_BANNER", assets[0])] + [("UPLOAD", a) for a in assets[1:]]
    else:
        roles = [("MAIN", assets[0]), ("SIZE", assets[1])] + [("UPLOAD", a) for a in assets[2:]]
    for role, a in roles:
        db.execute(text("""
            INSERT INTO media_request_final_images
                (tenant_id, request_id, role_code, asset_id, source_slot, is_current, selected_by, selected_at, created_at)
            VALUES (:tid, :rid, :role, :aid, NULL, 1, :uid, NOW(), NOW())
        """), {"tid": tenant_id, "rid": request_id, "role": role,
               "aid": a["asset_id"], "uid": user_id})
    urls = [a["url"] for a in assets if a["url"]]
    db.execute(text("""
        UPDATE media_requests
        SET stage = '待确认', gen_status = NULL, gen_task_id = NULL,
            media_url = :url, media_urls = :urls, gen_time = NOW(), updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND stage = '待生成'
    """), {"url": urls[0], "urls": _dumps(urls), "id": request_id, "tid": tenant_id})
    _log(db, tenant_id, request_id, None, "自动生成完成",
         f"{'A+ 图片' if is_aplus else 'Listing 图'}自动生成 {len(urls)} 张，进入「待确认」等待美工审核")
    db.commit()


def _image_generation_worker(tenant_id: int, request_id: int, user_id: int) -> None:
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        _auto_generate_image_task(db, tenant_id, request_id, user_id)
    except Exception as e:
        logger.exception("[自动媒体] 媒体任务 %s 自动生成失败", request_id)
        try:
            _mark_task_failed(db, tenant_id, request_id, str(e))
        except Exception:
            db.rollback()
    finally:
        db.close()


def _schedule_image_generation(tenant_id: int, request_id: int, user_id: int) -> None:
    # 提交到全局有界线程池：同时最多 IMAGE_MAX_CONCURRENCY 个图片生成任务
    _IMAGE_GEN_EXECUTOR.submit(_image_generation_worker, tenant_id, request_id, user_id)


# ==================== 自动生成：视频（产品展示） ====================

def _auto_generate_video_task(db: Session, tenant_id: int, request_id: int, user_id: int) -> None:
    """生成视频方案 + 提交 H3 生成，后续由 media_requests._sync_generation 回写待确认。"""
    import asyncio
    from fastapi import HTTPException
    from routers import media_requests as mr

    actor = _resolve_actor(db, tenant_id, SimpleNamespace(
        id=user_id, username="auto", nickname="系统自动提报", tenant_id=tenant_id))

    async def _run():
        await mr.generate_media_plan(request_id, db, actor)
        await mr.generate_media_request(request_id, db, actor)

    try:
        asyncio.run(_run())
    except HTTPException as e:
        raise RuntimeError(str(e.detail)[:300])
    except Exception as e:
        raise RuntimeError(str(e)[:300])


def _video_generation_worker(tenant_id: int, request_id: int, user_id: int) -> None:
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        _auto_generate_video_task(db, tenant_id, request_id, user_id)
    except Exception as e:
        logger.exception("[自动媒体] 视频任务 %s 自动生成失败", request_id)
        try:
            _mark_task_failed(db, tenant_id, request_id, str(e))
        except Exception:
            db.rollback()
    finally:
        db.close()


def _schedule_video_generation(tenant_id: int, request_id: int, user_id: int) -> None:
    # 提交到全局有界线程池：同时最多 VIDEO_MAX_CONCURRENCY 个视频生成任务
    _VIDEO_GEN_EXECUTOR.submit(_video_generation_worker, tenant_id, request_id, user_id)


# ==================== 阶段4：统一检查函数 ====================

def check_and_auto_submit(db: Session, tenant_id: int, product_id: int,
                          user: Any = None, schedule_generation: bool = True,
                          max_create: Optional[int] = None) -> Dict[str, Any]:
    """统一检查函数：可重复执行、幂等。条件满足则自动创建 Listing 图任务并触发生成。

    max_create: 本轮最多新建任务数（补偿扫描按单轮配额传入；None 表示不额外限制）。
    """
    summary: Dict[str, Any] = {"product_id": product_id, "created": [], "skipped": [], "errors": []}
    product = _load_product_info(db, tenant_id, product_id)
    if not product:
        summary["errors"].append("产品不存在或已删除")
        return summary
    if not _is_auto_media_eligible(product):
        # 老品/手工建档产品不参与开发新品自动媒体提报（业务资格与任务去重分离）
        summary["skipped"].append("非开发新品自动媒体流程产品（未开启 auto_media_enabled），跳过")
        return summary
    actor = _resolve_actor(db, tenant_id, user)
    try:
        _, groups, all_entries = _load_platform_groups(db, tenant_id, product_id)
    except Exception as e:
        summary["errors"].append(f"读取平台商品失败：{str(e)[:120]}")
        return summary
    if not groups:
        summary["skipped"].append("尚无已回传 ASIN 的 Amazon 平台商品行")
        return summary
    warehouse = get_warehouse_images(db, tenant_id, product)
    if not warehouse:
        summary["skipped"].append("仓库尚未传图")
        return summary

    for site_key, site_entries in groups.items():
        # 跳过：已有媒体 / 已有任务
        existing_task_id = _find_existing_task(db, tenant_id, product_id, KIND_LISTING, site_key)
        if existing_task_id:
            summary["skipped"].append({"kind": KIND_LISTING, "site": site_key,
                                       "reason": f"任务中心已有 Listing 图任务 #{existing_task_id}"})
            continue
        if _has_existing_media(db, tenant_id, product, KIND_LISTING):
            summary["skipped"].append({"kind": KIND_LISTING, "site": site_key,
                                       "reason": "产品已有 Listing 媒体，跳过（不再自动补建 A+/视频）"})
            continue
        if max_create is not None and len(summary["created"]) >= max_create:
            summary["skipped"].append({"kind": KIND_LISTING, "site": site_key,
                                       "reason": "本轮新建配额已用完，留待下次扫描"})
            continue
        if _active_auto_jobs(db, tenant_id) >= TENANT_MAX_ACTIVE_TASKS:
            summary["skipped"].append({"kind": KIND_LISTING, "site": site_key,
                                       "reason": f"租户进行中自动媒体任务已达上限 {TENANT_MAX_ACTIVE_TASKS}，留待下次扫描"})
            continue
        claimed, claim_id = _claim(db, tenant_id, product_id, KIND_LISTING, site_key)
        if not claimed:
            summary["skipped"].append({"kind": KIND_LISTING, "site": site_key,
                                       "reason": "已自动提报过（含失败记录，不自动重试）"})
            continue
        try:
            title = _get_title(db, tenant_id, product)
            gen_options = {
                "title_bullets": title,
                "image_count": LISTING_IMAGE_COUNT,
                "resolution": "2K",
                "auto_generated": True,
            }
            rid = _insert_image_business_request(
                db, tenant_id, product, site_entries, KIND_LISTING,
                warehouse[:9], gen_options, actor,
            )
            _finish_claim(db, claim_id, "created", request_id=rid)
            _log(db, tenant_id, rid, actor, "自动提报 · 创建 Listing 图任务",
                 f"站点 {site_key}；参考图 {min(len(warehouse), 9)} 张（仓库全部传图）；文案：标题")
            summary["created"].append({"kind": KIND_LISTING, "site": site_key, "request_id": rid})
            if schedule_generation:
                _schedule_image_generation(tenant_id, rid, actor.id)
        except Exception as e:
            db.rollback()
            _finish_claim(db, claim_id, "failed", reason=str(e)[:400])
            summary["errors"].append({"kind": KIND_LISTING, "site": site_key, "error": str(e)[:200]})
    return summary


def _ensure_followups(db: Session, tenant_id: int, product: Dict[str, Any], site_key: str,
                      site_entries: List[dict], all_entries: List[dict], actor: SimpleNamespace,
                      schedule_generation: bool, listing_request_id: Optional[int],
                      summary: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Listing 图审核通过后：补建并自动生成 A+ 图 + 产品展示视频（仅限具备资格的开发新品）。"""
    summary = summary if summary is not None else {"product_id": product["id"], "created": [], "skipped": [], "errors": []}
    if not _is_auto_media_eligible(product):
        summary["skipped"].append({"kind": "followup", "site": site_key,
                                   "reason": "非开发新品自动媒体流程产品，跳过 A+/视频自动提报"})
        return summary
    product_id = product["id"]
    warehouse = get_warehouse_images(db, tenant_id, product)
    listing_refs = _listing_reference_urls(db, tenant_id, product, listing_request_id, site_key)

    # ---- A+ 图（产品 + 站点） ----
    try:
        existing_task = _find_existing_task(db, tenant_id, product_id, KIND_APLUS, site_key)
        if existing_task:
            summary["skipped"].append({"kind": KIND_APLUS, "site": site_key,
                                       "reason": f"任务中心已有 A+ 图任务 #{existing_task}"})
        elif _has_existing_media(db, tenant_id, product, KIND_APLUS):
            summary["skipped"].append({"kind": KIND_APLUS, "site": site_key,
                                       "reason": "产品已有 A+ 媒体（老品跳过）"})
        else:
            claimed, claim_id = _claim(db, tenant_id, product_id, KIND_APLUS, site_key)
            if not claimed:
                summary["skipped"].append({"kind": KIND_APLUS, "site": site_key,
                                           "reason": "已自动提报过（含失败记录，不自动重试）"})
            else:
                try:
                    refs = (listing_refs or warehouse)[:8]
                    if not refs:
                        raise RuntimeError("缺少 Listing 图作为 A+ 参考图")
                    bullets = _get_bullets(db, tenant_id, product, site_entries)
                    gen_options = {
                        "title_bullets": bullets,
                        "brand_name": _s(product.get("brand")) or "Brand",
                        "brand_note": "",
                        "image_count": APLUS_IMAGE_COUNT,
                        "resolution": "2K",
                        "auto_generated": True,
                    }
                    rid = _insert_image_business_request(
                        db, tenant_id, product, site_entries, KIND_APLUS, refs, gen_options, actor)
                    _finish_claim(db, claim_id, "created", request_id=rid)
                    _log(db, tenant_id, rid, actor, "自动提报 · 创建 A+ 图任务",
                         f"站点 {site_key}；传入图：Listing 图 {len(refs)} 张；提示词：五点描述")
                    summary["created"].append({"kind": KIND_APLUS, "site": site_key, "request_id": rid})
                    if schedule_generation:
                        _schedule_image_generation(tenant_id, rid, actor.id)
                except Exception as e:
                    db.rollback()
                    _finish_claim(db, claim_id, "failed", reason=str(e)[:400])
                    summary["errors"].append({"kind": KIND_APLUS, "site": site_key, "error": str(e)[:200]})
    except Exception as e:
        summary["errors"].append({"kind": KIND_APLUS, "site": site_key, "error": str(e)[:200]})

    # ---- 视频 · 产品展示（产品级，仅提报一次，跨语言站点复用） ----
    try:
        existing_task = _find_existing_task(db, tenant_id, product_id, KIND_VIDEO)
        if existing_task:
            summary["skipped"].append({"kind": KIND_VIDEO, "site": "",
                                       "reason": f"任务中心已有产品展示视频任务 #{existing_task}"})
        elif _has_existing_media(db, tenant_id, product, KIND_VIDEO):
            summary["skipped"].append({"kind": KIND_VIDEO, "site": "",
                                       "reason": "产品已有视频（产品级跳过）"})
        else:
            claimed, claim_id = _claim(db, tenant_id, product_id, KIND_VIDEO, "")
            if not claimed:
                summary["skipped"].append({"kind": KIND_VIDEO, "site": "",
                                           "reason": "已自动提报过（含失败记录，不自动重试）"})
            else:
                try:
                    refs = (listing_refs or warehouse)[:9]
                    if not refs:
                        raise RuntimeError("缺少 Listing 图作为视频参考图")
                    rid = _insert_video_request(db, tenant_id, product, all_entries, refs, actor)
                    _finish_claim(db, claim_id, "created", request_id=rid)
                    _log(db, tenant_id, rid, actor, "自动提报 · 创建视频任务",
                         "产品级（跨语言站点复用）；类型：产品展示；比例 16:9；时长 15s；语言自动识别")
                    summary["created"].append({"kind": KIND_VIDEO, "site": "", "request_id": rid})
                    if schedule_generation:
                        _schedule_video_generation(tenant_id, rid, actor.id)
                except Exception as e:
                    db.rollback()
                    _finish_claim(db, claim_id, "failed", reason=str(e)[:400])
                    summary["errors"].append({"kind": KIND_VIDEO, "site": "", "error": str(e)[:200]})
    except Exception as e:
        summary["errors"].append({"kind": KIND_VIDEO, "site": "", "error": str(e)[:200]})
    return summary


# ==================== 审核通过后的联动 ====================

def _final_urls_for_request(db: Session, tenant_id: int, request_id: int,
                            fallback_row: Any) -> List[str]:
    rows = db.execute(text("""
        SELECT a.url
        FROM media_request_final_images fi
        JOIN ai_studio_assets a ON a.id = fi.asset_id
        WHERE fi.tenant_id = :tid AND fi.request_id = :rid AND fi.is_current = 1
          AND a.deleted_at IS NULL AND COALESCE(a.url, '') <> ''
        ORDER BY FIELD(fi.role_code, 'MAIN', 'SIZE', 'BRAND_BANNER', 'UPLOAD'), fi.id
    """), {"tid": tenant_id, "rid": request_id}).fetchall()
    urls = [r[0] for r in rows if r[0]]
    if not urls and fallback_row is not None:
        urls = [u for u in (_json(fallback_row.get("media_urls"), []) or []) if u]
        if not urls and fallback_row.get("media_url"):
            urls = [fallback_row["media_url"]]
    return list(dict.fromkeys(urls))


async def auto_upload_after_confirm(db: Session, background_tasks: Any, user: Any, request_id: int) -> bool:
    """自动提报单据审核通过后：自动触发 RPA 上传（失败不阻断审核，记录原因）。"""
    from fastapi import HTTPException
    from routers import media_requests as mr

    try:
        await mr.upload_media_request(
            request_id=request_id, background_tasks=background_tasks,
            body=None, db=db, current_user=user,
        )
        return True
    except HTTPException as e:
        msg = str(e.detail)[:400]
    except Exception as e:  # noqa: BLE001
        logger.exception("[自动媒体] 任务 %s 自动上传异常", request_id)
        msg = str(e)[:400]
    try:
        db.rollback()
        db.execute(text("""
            UPDATE media_requests
            SET upload_status = '自动上传失败', upload_result = :res, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid
        """), {"res": _dumps({"success": False, "message": msg}), "id": request_id,
               "tid": getattr(user, "tenant_id", 0)})
        _log(db, getattr(user, "tenant_id", 0), request_id, user, "自动上传失败", msg)
        db.commit()
    except Exception:
        db.rollback()
    return False


def _write_listing_back_to_product(db: Session, tenant_id: int, row: Any, urls: List[str]) -> None:
    """Listing 图审核通过后回写：开发机器人美工传图 + 产品管理产品图集。"""
    if not urls:
        return
    product_id = int(row["product_id"])
    product_code = _s(row.get("product_code"))
    if product_code:
        try:
            db.execute(text("""
                UPDATE ad_product_info
                SET designer_image = :imgs, updated_at = NOW()
                WHERE tenant_id = :tid AND product_code = :pc AND deleted_at IS NULL
            """), {"imgs": ",".join(urls), "tid": tenant_id, "pc": product_code})
        except Exception as e:
            logger.warning("[自动媒体] 回写开发机器人美工传图失败 product=%s: %s", product_id, str(e)[:120])
    prow = db.execute(text("SELECT images FROM products WHERE id = :pid AND tenant_id = :tid AND deleted_at IS NULL"),
                      {"pid": product_id, "tid": tenant_id}).first()
    if prow is not None:
        existing = _parse_media_list(prow[0])
        merged = list(existing)
        for u in urls:
            if u and u not in merged:
                merged.append(u)
        db.execute(text("""
            UPDATE products SET images = :imgs, updated_at = NOW()
            WHERE id = :pid AND tenant_id = :tid AND deleted_at IS NULL
        """), {"imgs": _dumps(merged), "pid": product_id, "tid": tenant_id})


async def handle_auto_task_approved(db: Session, background_tasks: Any, user: Any, request_id: int) -> None:
    """媒体单据审核通过后的自动联动入口（仅处理自动提报创建的单据）。"""
    tenant_id = int(getattr(user, "tenant_id", 0) or 0)
    sub = db.execute(text("""
        SELECT * FROM auto_media_submissions
        WHERE tenant_id = :tid AND media_request_id = :rid
        ORDER BY id DESC LIMIT 1
    """), {"tid": tenant_id, "rid": request_id}).mappings().first()
    if not sub:
        return
    row = db.execute(text("SELECT * FROM media_requests WHERE id = :id AND tenant_id = :tid"),
                     {"id": request_id, "tid": tenant_id}).mappings().first()
    if not row:
        return
    kind = _s(sub.get("media_kind"))
    site_key = _s(sub.get("site_key"))
    urls = _final_urls_for_request(db, tenant_id, request_id, row)
    if kind == KIND_LISTING:
        try:
            _write_listing_back_to_product(db, tenant_id, row, urls)
            _log(db, tenant_id, request_id, user, "回写开发机器人与产品管理",
                 f"Listing 图 {len(urls)} 张已回传开发机器人美工传图与产品图集")
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning("[自动媒体] 回写产品失败 request=%s: %s", request_id, str(e)[:120])
        await auto_upload_after_confirm(db, background_tasks, user, request_id)
        # 同时自动建单 A+ 图（同站点）+ 产品展示视频（产品级）并触发生成
        try:
            product = _load_product_info(db, tenant_id, int(row["product_id"]))
            if product:
                _, groups, all_entries = _load_platform_groups(db, tenant_id, int(row["product_id"]))
                site_entries = groups.get(site_key) or all_entries
                actor = _resolve_actor(db, tenant_id, user)
                _ensure_followups(db, tenant_id, product, site_key, site_entries, all_entries,
                                  actor, True, listing_request_id=request_id)
        except Exception:
            db.rollback()
            logger.exception("[自动媒体] 创建 A+/视频后续任务失败 request=%s", request_id)
    else:
        await auto_upload_after_confirm(db, background_tasks, user, request_id)


# ==================== 定时补偿扫描 / 事件触发 ====================

def scan_auto_media_candidates(db: Session, limit: int = SCAN_MAX_CANDIDATES) -> Dict[str, Any]:
    """扫描具备资格的开发新品（auto_media_enabled=1 + 有仓库图 + 平台行已回传 ASIN）。

    单轮限制：最多检查 limit 个候选、新建 SCAN_MAX_CREATED 个任务、错误达 SCAN_MAX_ERRORS 即中止。
    """
    rows = db.execute(text("""
        SELECT DISTINCT p.tenant_id, p.id
        FROM ad_product_info d
        JOIN products p ON p.tenant_id = d.tenant_id AND p.product_code = d.product_code AND p.deleted_at IS NULL
        WHERE d.deleted_at IS NULL AND COALESCE(d.product_code, '') <> ''
          AND p.auto_media_enabled = 1
          AND (COALESCE(d.six_face_image, '') <> '' OR COALESCE(d.size_image, '') <> '' OR COALESCE(d.flat_image, '') <> '')
          AND EXISTS (
              SELECT 1 FROM platform_products pp
              WHERE pp.tenant_id = p.tenant_id AND pp.product_id = p.id AND pp.deleted_at IS NULL
                AND COALESCE(pp.asin, '') <> ''
          )
        ORDER BY p.id
        LIMIT :limit
    """), {"limit": limit}).fetchall()
    result = {"candidates": len(rows), "created": 0, "errors": 0, "stopped": ""}
    for tid, pid in rows:
        if result["created"] >= SCAN_MAX_CREATED:
            result["stopped"] = f"达到单轮新建上限 {SCAN_MAX_CREATED}"
            break
        if result["errors"] >= SCAN_MAX_ERRORS:
            result["stopped"] = f"错误达到上限 {SCAN_MAX_ERRORS}"
            break
        try:
            summary = check_and_auto_submit(
                db, int(tid), int(pid), user=None, schedule_generation=True,
                max_create=SCAN_MAX_CREATED - result["created"],
            )
            result["created"] += len(summary.get("created") or [])
            result["errors"] += len(summary.get("errors") or [])
        except Exception as e:
            db.rollback()
            logger.warning("[自动媒体] 扫描产品 %s 失败: %s", pid, str(e)[:150])
            result["errors"] += 1
    return result


def trigger_auto_media_check(tenant_id: int, product_id: int, user_id: Optional[int] = None) -> None:
    """路由提交后的事件钩子：独立会话执行统一检查，异常只记日志不阻断主流程。"""
    from database.database import SessionLocal

    db = SessionLocal()
    try:
        user = None
        if user_id:
            u = db.execute(text("SELECT id, username, nickname, tenant_id FROM users WHERE id = :id"),
                           {"id": int(user_id)}).first()
            if u:
                user = SimpleNamespace(id=u[0], username=u[1], nickname=u[2], tenant_id=u[3])
        check_and_auto_submit(db, tenant_id, product_id, user=user, schedule_generation=True)
    except Exception:
        db.rollback()
        logger.exception("[自动媒体] 事件触发检查失败 tenant=%s product=%s", tenant_id, product_id)
    finally:
        db.close()


def auto_media_scan_job() -> None:
    from database.database import SessionLocal

    db = SessionLocal()
    try:
        res = scan_auto_media_candidates(db)
        if res.get("candidates"):
            logger.info("[自动媒体] 定时扫描完成：候选 %s，新建 %s，错误 %s%s",
                        res.get("candidates"), res.get("created"), res.get("errors"),
                        f"，中止原因：{res.get('stopped')}" if res.get("stopped") else "")
    except Exception:
        db.rollback()
        logger.exception("[自动媒体] 定时扫描异常")
    finally:
        db.close()
