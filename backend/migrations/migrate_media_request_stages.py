"""媒体任务中心流程升级迁移：取消「待审核」「待绑定」阶段（2026-12）。

新流程：提报提交后直接进入「待生成」（拆单移到提交时执行）；
高清完成 / 图片二次审核通过 / 已有素材提报时自动把成片写入产品并进入「待上传」，
不再有人工提交绑定申请 + 绑定审核环节。

存量数据处理：
1. stage='待审核'：视为主管审核已通过——单需求类型直接补齐需求类型/生成参数进入「待生成」；
   多需求类型按类型拆成子单（与原审核拆单逻辑一致），原单软删。
2. stage='待绑定'：自动把成片写入产品（视频写 products.videos，图片写 products.images，
   复用 video_bindings._do_bind_media 的 TOS 改名/上限/去重逻辑），进入「待上传」并标记
   bind_status='已通过'。若存在待审的绑定申请（bind_status='审核中'），一并置为 approved。
   绑定失败（如产品媒体数量达上限）时仍进入「待上传」并标记 bind_status='绑定失败'，
   由上传接口的补绑定逻辑自愈。

在 backend 目录执行：python migrations/migrate_media_request_stages.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.database import SessionLocal  # noqa: E402
from routers.video_bindings import _do_bind_media  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

IMAGE_TYPES = ["白底图", "场景图（不带人物）", "场景图（带人物）", "特写图", "特写白底图", "卖点图",
               "高级A+图", "普通A+图", "手机A+图"]
VIDEO_TYPE_MAP = {"口播带货视频": "口播带货", "产品展示视频": "产品展示"}


def _json(raw, default):
    if raw is None or raw == "":
        return default
    try:
        if isinstance(raw, (list, dict)):
            return raw
        return json.loads(raw)
    except Exception:
        return default


def _defaults_for(demand_type: str) -> dict:
    return {
        "ratio": "9:16",
        "resolution": "0.3",
        "duration": 15,
        "video_type": VIDEO_TYPE_MAP.get(demand_type, "" if demand_type in IMAGE_TYPES else "口播带货"),
    }


def _add_log(db, tenant_id, request_id, action, note=""):
    db.execute(text("""
        INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
        VALUES (:tid, :rid, NULL, '系统迁移', :action, :note)
    """), {"tid": tenant_id, "rid": request_id, "action": action, "note": (note or "")[:1000]})


def _migrate_pending_review(db, row):
    """待审核 → 待生成：单类型直接流转，多类型拆子单后软删原单。"""
    rid, tid, no = row[0], row[1], row[2]
    types = [t for t in (_json(row[3], []) or []) if t]
    if len(types) > 1:
        for idx, demand_type in enumerate(types):
            d = _defaults_for(demand_type)
            child = db.execute(text("""
                INSERT INTO media_requests
                    (tenant_id, no, seq, parent_id, product_id, product_code, product_name, product_image,
                     platform, platform_items, demand_types, demand_type, description, prompt, ref_images,
                     ratio, resolution, duration, video_type, stage,
                     submitter_id, submitter_name, submit_time, created_at, updated_at)
                SELECT tenant_id, no, :seq, :parent_id, product_id, product_code, product_name, product_image,
                       platform, platform_items, demand_types, :demand_type, description, prompt, ref_images,
                       :ratio, :resolution, :duration, :video_type, '待生成',
                       submitter_id, submitter_name, submit_time, NOW(), NOW()
                FROM media_requests WHERE id = :src AND tenant_id = :tid
            """), {
                "seq": f"{no}-{idx + 1}", "parent_id": row[4] or rid, "demand_type": demand_type,
                **d, "src": rid, "tid": tid,
            })
            _add_log(db, tid, child.lastrowid, "流程升级迁移",
                     f"原「待审核」单据自动通过，按需求类型拆分为子单 {no}-{idx + 1}（{demand_type}）")
        db.execute(text("""
            UPDATE media_requests SET deleted_at = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid
        """), {"id": rid, "tid": tid})
    else:
        demand_type = types[0] if types else ""
        d = _defaults_for(demand_type) if demand_type else {
            "ratio": "9:16", "resolution": "0.3", "duration": 15, "video_type": "口播带货"}
        db.execute(text("""
            UPDATE media_requests
            SET stage = '待生成', demand_type = :demand_type,
                demand_types = :types, ratio = :ratio, resolution = :resolution,
                duration = :duration, video_type = :video_type, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid
        """), {"demand_type": demand_type, "types": json.dumps([demand_type], ensure_ascii=False),
               **d, "id": rid, "tid": tid})
        _add_log(db, tid, rid, "流程升级迁移",
                 f"原「待审核」单据自动通过，进入「待生成」（需求类型：{demand_type or '未设置'}）")


def _bind_urls_of(row, binding_req):
    """确定待绑定单据的成片地址：优先用绑定申请里的地址，否则用单据自身地址。

    row 列序：id(0) tenant_id(1) no(2) demand_type(3) media_type(4) media_url(5)
              media_urls(6) hd_url(7) binding_request_id(8) product_id(9)
    """
    is_image = (row[4] == "image") or ((row[3] or "") in IMAGE_TYPES)
    if is_image:
        urls = [u for u in (_json(row[6], []) or []) if u]
        if not urls and (row[5] or "").strip():
            urls = [row[5].strip()]
        if binding_req:
            req_urls = [u for u in (_json(binding_req[2], []) or []) if u]
            main = (binding_req[1] or "").strip()
            if main and main not in urls:
                urls = [main] + urls
        return is_image, urls
    url = ((binding_req[1] if binding_req else "") or row[7] or row[5] or "").strip()
    return is_image, [url] if url else []


def _migrate_pending_bind(db, row):
    """待绑定 → 自动写入产品 → 待上传（bind_status='已通过'）。"""
    rid, tid = row[0], row[1]
    binding_req = None
    if row[8]:
        binding_req = db.execute(text("""
            SELECT id, video_url, media_urls, status FROM video_binding_requests
            WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
        """), {"id": row[8], "tid": tid}).fetchone()

    is_image, urls = _bind_urls_of(row, binding_req)
    kind_label = "图片" if is_image else "视频"

    # 待审的绑定申请一并置为 approved，避免残留在绑定审核列表
    if binding_req and binding_req[3] == "pending":
        db.execute(text("""
            UPDATE video_binding_requests
            SET status = 'approved', reviewer_name = '系统迁移', reviewed_at = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid
        """), {"id": binding_req[0], "tid": tid})

    ok = False
    err = ""
    if urls:
        try:
            _do_bind_media(db, tid, int(row[9]), urls[0], "image" if is_image else "video",
                           extra_urls=urls[1:] if is_image else None)
            ok = True
        except HTTPException as e:
            err = str(e.detail)
        except Exception as e:  # TOS 等基础设施异常也不阻断迁移
            err = str(e)[:500]

    db.execute(text("""
        UPDATE media_requests
        SET stage = '待上传', bind_status = :bs, binding_request_id = :bid, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {"bs": "已通过" if ok else "绑定失败",
           "bid": row[8] if (binding_req and binding_req[3] == "pending") else None,
           "id": rid, "tid": tid})
    if ok:
        _add_log(db, tid, rid, "流程升级迁移",
                 f"原「待绑定」单据自动绑定：{kind_label}已写入产品，进入「待上传」")
    else:
        _add_log(db, tid, rid, "流程升级迁移",
                 f"原「待绑定」单据自动绑定失败（{err or '缺少成片地址'}），已进入「待上传」，上传时将重试绑定")


def migrate():
    db = SessionLocal()
    try:
        review_rows = db.execute(text("""
            SELECT id, tenant_id, no, demand_types, parent_id FROM media_requests
            WHERE stage = '待审核' AND deleted_at IS NULL
        """)).fetchall()
        print(f"[INFO] 待审核单据 {len(review_rows)} 条")
        for row in review_rows:
            _migrate_pending_review(db, row)
        db.commit()

        bind_rows = db.execute(text("""
            SELECT id, tenant_id, no, demand_type, media_type, media_url, media_urls,
                   hd_url, binding_request_id, product_id FROM media_requests
            WHERE stage = '待绑定' AND deleted_at IS NULL
        """)).fetchall()
        print(f"[INFO] 待绑定单据 {len(bind_rows)} 条")
        for row in bind_rows:
            _migrate_pending_bind(db, row)
        db.commit()

        left = db.execute(text("""
            SELECT stage, COUNT(*) FROM media_requests
            WHERE stage IN ('待审核', '待绑定') AND deleted_at IS NULL GROUP BY stage
        """)).fetchall()
        if left:
            print(f"[WARN] 仍残留旧阶段单据: {dict(left)}")
        else:
            print("[OK] 迁移完成：待审核→待生成、待绑定→自动绑定进待上传，无残留")
    finally:
        db.close()


if __name__ == "__main__":
    migrate()
