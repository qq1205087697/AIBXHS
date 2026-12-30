# -*- coding: utf-8 -*-
"""媒体检测中心接口：检测结果查看、手动/文件检测、一键申请建单。"""
import io
import json
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import PermissionChecker
from models.user import User
from services import media_gap_service as gap

router = APIRouter(prefix="/api/media-check", tags=["media_check"])

PERM = PermissionChecker("media_check:center", "product:edit")
APPLY_PERM = PermissionChecker("media_check:apply", "product:edit")
ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")


class ApplyItem(BaseModel):
    asin: str
    site: str
    # 批量申请：每行各自要申请的缺失项（为空时用 body.types）
    types: List[str] = []


class ApplyBody(BaseModel):
    rows: List[ApplyItem]
    types: List[str] = ["video", "image", "aplus"]


class ScanBody(BaseModel):
    mode: str = "all"  # all / selected / single
    targets: List[ApplyItem] = []
    # 全量检测弹窗筛选：店铺ID / 站点 / 状态（on_sale=在售, active=非在售, all=不限）
    stores: List[int] = []
    sites: List[str] = []
    statuses: List[str] = []
    # 检测完成后自动按缺失项生成「待提交」任务（规则同每周定时任务）
    auto_create: bool = False


def _pending_sets(db: Session, tenant_id: int, product_ids: List[int] = None):
    """批量构建「申请中」集合：video/image 按产品，aplus 按 (产品, 语言)；
    同时按 platform_items 中的 (ASIN, 站点) 建索引，兼容未绑定产品的任务。"""
    rows = db.execute(text("""
        SELECT product_id, demand_type, demand_types, description, platform_items
        FROM media_requests
        WHERE tenant_id = :tid AND deleted_at IS NULL AND stage <> '已上传'
    """), {"tid": tenant_id}).fetchall()

    videos, images, aplus = set(), set(), set()
    u_videos, u_images, u_aplus = set(), set(), set()
    for pid, dtype, dtypes, desc, items_raw in rows:
        types = []
        if dtype:
            types.append(dtype)
        try:
            types.extend(json.loads(dtypes) if dtypes else [])
        except Exception:
            pass
        pairs = []
        try:
            items = json.loads(items_raw) if items_raw else []
        except Exception:
            items = []
        for it in items:
            if not isinstance(it, dict):
                continue
            a = (it.get("asin") or "").strip().upper()
            s = gap.normalize_site(it.get("site") or "")
            if a:
                pairs.append((a, s))
        if "产品展示视频" in types:
            if pid:
                videos.add(pid)
            for a, s in pairs:
                u_videos.add((a, s))
        if "白底图" in types:
            if pid:
                images.add(pid)
            for a, s in pairs:
                u_images.add((a, s))
        if "高级A+图" in types:
            lang = ""
            if desc and "目标语言：" in desc:
                lang = desc.split("目标语言：", 1)[1].split("）", 1)[0].strip()
            if pid:
                aplus.add((pid, lang))
            for a, s in pairs:
                u_aplus.add((a, s, lang))
    return videos, images, aplus, u_videos, u_images, u_aplus


def _state(ok: bool, missing: bool, pending: bool) -> str:
    if not ok:
        return "未检测"
    if not missing:
        return "正常"
    return "申请中" if pending else "缺失"


def _store_names(db: Session, tenant_id: int, asins: List[str]) -> Dict[str, str]:
    """按 ASIN 批量反查店铺名（多个店铺用、连接），用于结果列表展示。"""
    asins = list({a for a in asins if a})
    if not asins:
        return {}
    params: Dict[str, Any] = {"tid": tenant_id}
    ph = ",".join(f":a{i}" for i in range(len(asins)))
    params.update({f"a{i}": a for i, a in enumerate(asins)})
    pp_rows = db.execute(text(f"""
        SELECT pp.asin, pp.store_id FROM platform_products pp
        WHERE pp.tenant_id = :tid AND pp.deleted_at IS NULL
          AND LOWER(pp.platform) = 'amazon' AND pp.asin IN ({ph})
    """), params).fetchall()

    store_ids = sorted({sid for r in pp_rows for sid in gap._parse_store_ids(r[1])})
    store_map: Dict[int, str] = {}
    if store_ids:
        ph2 = ",".join(f":s{i}" for i in range(len(store_ids)))
        srows = db.execute(text(
            f"SELECT id, name FROM stores WHERE id IN ({ph2}) AND deleted_at IS NULL"
        ), {f"s{i}": v for i, v in enumerate(store_ids)}).fetchall()
        store_map = {r[0]: (r[1] or "") for r in srows}

    out: Dict[str, List[str]] = {}
    for asin, sid_json in pp_rows:
        for sid in gap._parse_store_ids(sid_json):
            name = store_map.get(sid, "")
            if name and name not in out.setdefault(asin or "", []):
                out[asin].append(name)
    return {k: "、".join(v) for k, v in out.items() if k}


@router.get("/results")
async def list_results(
    keyword: str = "",
    site: str = "",
    state: str = "",
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
    current_user: User = Depends(PERM),
):
    tenant_id = current_user.tenant_id
    run = gap.latest_run(db, tenant_id)
    if not run:
        return {"success": True, "data": {"items": [], "total": 0, "run": None}}

    # 跨批次合并：按 (check_site, asin) 取最新一条结论，
    # 单条/勾选检测只更新对应行，不会让页面只剩最新批次的数据
    sub_where = ["tenant_id = :tid"]
    params: Dict[str, Any] = {"tid": tenant_id}
    if keyword.strip():
        sub_where.append("(asin LIKE :kw OR product_code LIKE :kw)")
        params["kw"] = f"%{keyword.strip()}%"
    if site.strip():
        sub_where.append("site = :site")
        params["site"] = site.strip()
    rows = db.execute(text(f"""
        SELECT id, product_id, product_code, site, asin, status,
               has_video, image_count, has_aplus, aplus_modules, detail, checked_at
        FROM media_check_results
        WHERE id IN (
            SELECT MAX(id) FROM media_check_results
            WHERE {' AND '.join(sub_where)}
            GROUP BY check_site, asin
        )
        ORDER BY product_code IS NULL, product_code, id
    """), params).fetchall()

    pids = sorted({r.product_id for r in rows if r.product_id})
    pv, pim, pap, u_videos, u_images, u_aplus = _pending_sets(db, tenant_id, pids)

    items = []
    for r in rows:
        # 详情页不存在（下架/删品/误录 ASIN）不展示、不参与筛选
        if r.status == "not_found":
            continue
        ok = r.status == "ok"
        # 非 ok 状态 = 检测了但没拿到有效结论：按原因细分展示（blocked/error/not_found）
        fail_state = {
            "blocked": "验证码拦截",
            "not_found": "详情页不存在",
            "error": "检测异常",
        }.get(r.status or "", "未检测")
        lang = gap.lang_of_site(r.site or "")
        asin_key = (r.asin or "").strip().upper()
        site_key = gap.normalize_site(r.site or "")
        if ok:
            video_pending = bool(r.product_id and r.product_id in pv) or (asin_key, site_key) in u_videos
            image_pending = bool(r.product_id and r.product_id in pim) or (asin_key, site_key) in u_images
            aplus_pending = (
                bool(r.product_id and (r.product_id, lang) in pap)
                or (asin_key, site_key, lang) in u_aplus
            )
            video_state = _state(True, not r.has_video, video_pending)
            # image_count/has_aplus 为 NULL 表示该项未检测（如历史视频结果导入），显示未检测而非缺失
            image_state = "未检测" if r.image_count is None else _state(
                True, r.image_count == 0, image_pending)
            aplus_state = "未检测" if r.has_aplus is None else _state(
                True, not r.has_aplus, aplus_pending)
        else:
            video_state = image_state = aplus_state = fail_state
        item = {
            "id": r.id, "product_code": r.product_code or "", "asin": r.asin,
            "site": r.site or "", "status": r.status,
            "has_video": bool(r.has_video), "image_count": int(r.image_count or 0),
            "has_aplus": bool(r.has_aplus), "aplus_modules": int(r.aplus_modules or 0),
            "video_state": video_state, "image_state": image_state,
            "aplus_state": aplus_state, "detail": r.detail or "",
            "checked_at": r.checked_at.strftime("%Y-%m-%d %H:%M:%S") if r.checked_at else "",
        }
        if state.strip() and state.strip() not in (video_state, image_state, aplus_state):
            continue
        items.append(item)

    total = len(items)
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    start = (page - 1) * page_size
    page_items = items[start:start + page_size]
    # 当前页批量补店铺名（结果表未存店铺，按 ASIN 反查）
    store_map = _store_names(db, tenant_id, [it["asin"] for it in page_items])
    for it in page_items:
        it["stores"] = store_map.get(it["asin"], "")
    return {
        "success": True,
        "data": {
            "items": page_items,
            "total": total,
            "run": {"id": run.id, "status": run.status, "scanned": run.scanned,
                    "total_targets": run.total_targets, "trigger_type": run.trigger_type,
                    "finished_at": run.finished_at.strftime("%Y-%m-%d %H:%M:%S") if run.finished_at else ""},
        },
    }


@router.get("/runs/{run_id}")
async def get_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(PERM),
):
    row = gap.get_run(db, current_user.tenant_id, run_id)
    if not row:
        raise HTTPException(status_code=404, detail="检测批次不存在")
    return {"success": True, "data": {
        "id": row.id, "status": row.status, "scanned": row.scanned,
        "total_targets": row.total_targets, "trigger_type": row.trigger_type,
        "summary": row.summary,
        "started_at": row.started_at.strftime("%Y-%m-%d %H:%M:%S") if row.started_at else "",
        "finished_at": row.finished_at.strftime("%Y-%m-%d %H:%M:%S") if row.finished_at else "",
    }}


@router.post("/scan")
async def start_scan(
    body: ScanBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(PERM),
):
    tenant_id = current_user.tenant_id
    cfg = gap.get_config(db, tenant_id)

    if body.mode == "all":
        # 整批检测：新建批次
        targets = gap.build_targets(db, tenant_id, cfg.get("scope", "active"),
                                    store_ids=body.stores, sites=body.sites,
                                    statuses=body.statuses)
    elif body.mode == "undetected":
        # 补测未检测：取每个 (check_site, asin) 最新一条结果中图片/A+ 为 NULL（或状态未知）的行
        rows = db.execute(text("""
            SELECT r.asin, r.site, r.check_site, r.product_id, r.product_code
            FROM media_check_results r
            WHERE r.tenant_id = :tid
              AND r.id IN (
                  SELECT MAX(id) FROM media_check_results
                  WHERE tenant_id = :tid
                  GROUP BY check_site, asin
              )
              AND (
                  (r.status = 'ok' AND (r.image_count IS NULL OR r.has_aplus IS NULL))
                  OR r.status NOT IN ('ok', 'blocked', 'not_found', 'error')
              )
        """), {"tid": tenant_id}).fetchall()
        targets = []
        for asin, site, check_site, pid, pcode in rows:
            asin = (asin or "").strip().upper()
            if not ASIN_RE.match(asin):
                continue
            site_val = (site or "").strip() or (check_site or "美国")
            targets.append({"asin": asin, "site": site_val,
                            "check_site": check_site or gap.check_site_of(site_val),
                            "product_id": pid, "product_code": pcode})
    else:
        # 单条/勾选行增量补测：复用固定批次，结论完成后直接覆盖原数据行
        targets = []
        for t in body.targets:
            asin = (t.asin or "").strip().upper()
            if not ASIN_RE.match(asin):
                continue
            site = gap.normalize_site(t.site)
            targets.append({"asin": asin, "site": site, "check_site": gap.check_site_of(site)})
    if not targets:
        raise HTTPException(status_code=400, detail="没有需要补测的未检测项" if body.mode == "undetected" else "没有可检测的目标")

    # 同一租户同时只允许一个检测批次（定时/全量/文件/勾选/单条/补测共用一把锁）
    lock_key = gap.scan_lock_key(tenant_id)
    if not gap.acquire_scan_lock(db, tenant_id):
        raise HTTPException(status_code=400, detail="已有检测任务正在进行中，请稍候")

    started = False
    try:
        if body.mode == "all":
            run_id = gap.create_run(db, tenant_id, "manual_all", total_targets=len(targets))
            patch = False
        else:
            run_id = gap.get_or_create_patch_run(db, tenant_id)
            existing = db.execute(text(
                "SELECT status FROM media_check_runs WHERE id = :rid"
            ), {"rid": run_id}).fetchone()
            if existing and existing[0] == "running":
                # 判断是否僵尸批次：结果 10 分钟未推进且批次启动超过 2 分钟仍无结果 → 自动恢复
                last = db.execute(text(
                    "SELECT MAX(checked_at) FROM media_check_results WHERE run_id = :rid"
                ), {"rid": run_id}).scalar()
                started_at = db.execute(text(
                    "SELECT started_at FROM media_check_runs WHERE id = :rid"
                ), {"rid": run_id}).scalar()
                from datetime import datetime
                progressing = bool(last and (datetime.now() - last).total_seconds() < 600)
                just_started = bool(started_at and (datetime.now() - started_at).total_seconds() < 120)
                if progressing or (not last and just_started):
                    raise HTTPException(status_code=400, detail="上一次增量检测还在进行中，请稍候")
                gap._kill_orphan_browsers(run_id)
            # 清掉上次补测遗留的未合并行（本次会重新检测这些目标）
            db.execute(text("DELETE FROM media_check_results WHERE run_id = :rid"), {"rid": run_id})
            db.execute(text("""
                UPDATE media_check_runs SET status = 'running', started_at = NOW(),
                       total_targets = :n, scanned = 0, finished_at = NULL
                WHERE id = :rid
            """), {"n": len(targets), "rid": run_id})
            db.commit()
            patch = True
        gap.start_scan(tenant_id, run_id, targets, workers=int(cfg.get("workers") or 6),
                       auto_create=bool(body.auto_create), patch=patch, lock_key=lock_key)
        started = True
    finally:
        if not started:
            gap.release_scan_lock(db, tenant_id)
    return {"success": True, "data": {"run_id": run_id, "count": len(targets)}}


@router.post("/scan-upload")
async def scan_upload(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(PERM),
):
    tenant_id = current_user.tenant_id
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 文件")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="文件为空")
    try:
        import openpyxl
        # 先读入内存再解析：UploadFile.file 是 SpooledTemporaryFile，部分 Python 版本
        # 不兼容 openpyxl/zipfile 对 seekable() 的调用，直接传文件对象会报解析失败
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Excel 解析失败: {e}")
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if not rows:
        raise HTTPException(status_code=400, detail="文件为空")

    header = [str(c or "").strip().lower() for c in rows[0]]
    def find_col(names):
        for n in names:
            if n in header:
                return header.index(n)
        return -1
    asin_col = find_col(["asin"])
    site_col = find_col(["站点", "site", "marketplace", "站点/国家"])
    if asin_col < 0 or site_col < 0:
        raise HTTPException(status_code=400, detail="Excel 首行需包含 ASIN 和 站点 两列")

    targets, invalid, seen = [], [], set()
    for i, row in enumerate(rows[1:], start=2):
        asin = str(row[asin_col] or "").strip().upper()
        site_raw = str(row[site_col] or "").strip() if site_col < len(row) else ""
        if not asin and not site_raw:
            continue
        if not ASIN_RE.match(asin):
            invalid.append({"row": i, "asin": asin, "reason": "ASIN 格式不正确"})
            continue
        site = gap.normalize_site(site_raw)
        if site not in gap.CHECK_DOMAIN and site not in gap.EU_SITES:
            invalid.append({"row": i, "asin": asin, "reason": f"未知站点: {site_raw}"})
            continue
        cs = gap.check_site_of(site)
        key = (cs, asin)
        if key in seen:
            continue
        seen.add(key)
        targets.append({"asin": asin, "site": site, "check_site": cs})

    if not targets:
        raise HTTPException(status_code=400, detail="没有有效的 ASIN+站点 行")

    cfg = gap.get_config(db, tenant_id)
    lock_key = gap.scan_lock_key(tenant_id)
    if not gap.acquire_scan_lock(db, tenant_id):
        raise HTTPException(status_code=400, detail="已有检测任务正在进行中，请稍候")
    started = False
    try:
        run_id = gap.create_run(db, tenant_id, "manual_file", total_targets=len(targets))
        gap.start_scan(tenant_id, run_id, targets, workers=int(cfg.get("workers") or 6),
                       auto_create=False, lock_key=lock_key)
        started = True
    finally:
        if not started:
            gap.release_scan_lock(db, tenant_id)
    return {"success": True, "data": {"run_id": run_id, "count": len(targets), "invalid": invalid}}


@router.post("/apply")
async def apply_tasks(
    body: ApplyBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(APPLY_PERM),
):
    if not body.rows:
        raise HTTPException(status_code=400, detail="请选择要申请的行")
    # 每行按自己的缺失项申请（批量申请），未带 types 的行用统一 types
    default_types = [t for t in dict.fromkeys(body.types or []) if t in gap.KIND_DEMAND]
    groups: Dict[tuple, List[Dict[str, str]]] = {}
    for r in body.rows:
        types = [t for t in dict.fromkeys(r.types or []) if t in gap.KIND_DEMAND] or default_types
        if not types:
            continue
        groups.setdefault(tuple(types), []).append({"asin": r.asin, "site": r.site})
    if not groups:
        raise HTTPException(status_code=400, detail="请选择要申请的缺失项")
    created, skipped, messages = [], [], []
    for types, rows in groups.items():
        result = gap.create_tasks(db, current_user.tenant_id, rows, list(types))
        created.extend(result["created"])
        skipped.extend(result["skipped"])
        messages.extend(result["messages"])
    return {"success": True, "data": {"created": created, "skipped": skipped, "messages": messages}}


@router.get("/template")
async def upload_template(
    current_user: User = Depends(PERM),
):
    """下载「上传文件检测」的 Excel 模板（ASIN + 站点）。"""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "检测目标"
    ws.append(["ASIN", "站点"])
    samples = [
        ("B0C1234567", "美国"),
        ("B0D7654321", "英国"),
        ("B0E1111111", "德国"),
        ("B0F2222222", "加拿大"),
    ]
    for row in samples:
        ws.append(list(row))
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 16

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=media_check_template.xlsx"},
    )
