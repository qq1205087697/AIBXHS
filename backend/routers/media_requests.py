"""媒体创作中心 · 视频需求流转

运营提报 →（提交时按需求类型自动拆单）→ 美工生成 → 待确认一次审核
→ 自动绑定产品（高清环节已取消）→ 待上传
→ Amazon / Ozon 真实上传 → 已上传

数据落库到 media_requests / media_request_logs；生成复用 AI 视频（MiniMax H3），
成片在高清完成 / 图片确认通过 / 已有素材提报时自动写入产品（不再单独审核绑定），
上传复用 video_bindings 的统一上传通道（Amazon 写飞书 RPA / Ozon Seller API）。
"""

from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks, UploadFile, File, Form
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from datetime import datetime
import asyncio
import hashlib
import json
import logging

from sqlalchemy.orm import Session
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from database.database import get_db, SessionLocal
from dependencies import PermissionChecker, get_current_user
from models.ai_studio import AIStudioAsset, AIStudioTask
from models.user import User
from services import ai_studio_service
from routers.products import _parse_json_images
from routers.video_bindings import (
    _load_platform_sku_entries,
    SkuVideoUploadBody,
    SkuVideoUploadItem,
    _execute_sku_video_upload,
    precheck_sku_video_upload,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/media-requests", tags=["media_requests"])

STAGES = ["待提交", "待生成", "待确认", "待上传", "已上传"]
# 图片类需求类型：与 AI 生图模块（ai_image_service.GEN_TYPES / APLUS_SPECS）对齐
IMAGE_TYPES = ["白底图", "场景图（不带人物）", "场景图（带人物）", "特写图", "特写白底图", "卖点图", "高级A+图", "普通A+图", "手机A+图"]
# 新版图片业务线对应的需求类型选项（待提交行内下拉选择，提交拆单时映射到 image_business_type）
IMAGE_BIZ_DEMANDS = ["Listing 图片", "普通 A+ 图片"]
DEMAND_TO_IBT = {"Listing 图片": "listing", "普通 A+ 图片": "aplus_standard"}
IBT_TO_DEMAND = {v: k for k, v in DEMAND_TO_IBT.items()}
DEMAND_TYPES = ["口播带货视频", "产品展示视频"] + IMAGE_BIZ_DEMANDS
# 已有素材图片提报的用途类型（写图片上传多维表「类型」字段）
IMAGE_STYLES = ["主图", "附图", "A+"]
# 新版图片业务线（V1.1 P1）：走 Image Studio 新链路的整条业务线，与 demand_type（单张图需求类型）不同义。
# image_business_type 非空的单据：不写视频参数、不走需求类型拆单，提交时直接进入「待生成」由工作台生产。
IMAGE_BUSINESS_TYPES = ["listing", "aplus_standard"]
IMAGE_BUSINESS_LABEL = {"listing": "Listing 图片", "aplus_standard": "普通A+图片"}
VIDEO_TYPES = ["口播带货视频", "产品展示视频"]
VIDEO_TYPE_MAP = {"口播带货视频": "口播带货", "产品展示视频": "产品展示"}
RATIOS = ["9:16", "16:9", "1:1", "3:4"]
RESOLUTIONS = ["0.3", "0.5", "0.9"]
DURATIONS = [5, 10, 15]
SITE_MARKET = {"英国UK": "UK", "德国DE": "DE", "俄罗斯RU": "RU"}

# 任务中心细分权限：页面查看 / 提报 / 生成 / 审批（成片审核+确认+绑定审核）/ 上传 / 删除
READ_PERM = PermissionChecker("media_task:center", "media_task:report", "media_task:generate",
                              "media_task:approve", "media_task:upload", "media_task:delete",
                              "ai_video:use", "product:edit")
REPORT_PERM = PermissionChecker("media_task:report", "product:edit")
GEN_PERM = PermissionChecker("media_task:generate", "product:edit")
APPROVE_PERM = PermissionChecker("media_task:approve", "product:edit")
UPLOAD_PERM = PermissionChecker("media_task:upload", "product:edit")
DELETE_PERM = PermissionChecker("media_task:delete", "product:edit")


# ==================== 工具 ====================

def _json(raw, default):
    if raw is None or raw == "":
        return default
    try:
        if isinstance(raw, (list, dict)):
            return raw
        return json.loads(raw)
    except Exception:
        return default


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _fmt(value) -> Optional[str]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def _add_log(db: Session, tenant_id: int, request_id: int, user: Optional[User],
             action: str, note: str = "") -> None:
    db.execute(text("""
        INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
        VALUES (:tid, :rid, :uid, :uname, :action, :note)
    """), {
        "tid": tenant_id,
        "rid": request_id,
        "uid": user.id if user else None,
        "uname": (user.nickname or user.username) if user else "系统",
        "action": action,
        "note": (note or "")[:1000],
    })


def _load_row(db: Session, tenant_id: int, request_id: int):
    row = db.execute(text("""
        SELECT * FROM media_requests
        WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
    """), {"id": request_id, "tid": tenant_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="单据不存在")
    return row


def _claim_or_conflict(db: Session, sql: str, params: Dict[str, Any], detail: str) -> None:
    """原子状态占用：条件 UPDATE 命中 1 行才继续，否则回滚并返回 409。

    用于生成/上传/审核等按钮的并发保护，避免「先查后改」竞态导致重复生成或重复上传。
    """
    res = db.execute(text(sql), params)
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail=detail)


def _serialize(row) -> Dict[str, Any]:
    d = dict(row._mapping)
    # 未绑定产品的任务：产品编码/品名置空（兼容历史 NULL）
    d["product_code"] = d.get("product_code") or ""
    d["product_name"] = d.get("product_name") or ""
    d["demand_types"] = _json(d.get("demand_types"), [])
    d["ref_images"] = _json(d.get("ref_images"), [])
    d["platform_items"] = _json(d.get("platform_items"), [])
    d["plan"] = _json(d.get("plan"), None)
    d["gen_options"] = _json(d.get("gen_options"), {})
    d["upload_result"] = _json(d.get("upload_result"), None)
    media_urls = [u for u in (_json(d.get("media_urls"), []) or []) if u]
    if not media_urls and d.get("media_url"):
        media_urls = [d["media_url"]]
    d["media_urls"] = media_urls
    for key in ("gen_time", "hd_time", "upload_time", "submit_time", "reviewer_at", "created_at", "updated_at"):
        d[key] = _fmt(d.get(key))
    return d


def _defaults_for(demand_type: str) -> Dict[str, Any]:
    # 新版图片业务线（Listing/普通A+）与旧图片类需求不走视频生成管线，video_type 留空；
    # 图片业务线连视频参数一起留空（生成配置由 Image Studio 工作台决定）
    if demand_type in IMAGE_BIZ_DEMANDS:
        return {"ratio": None, "resolution": None, "duration": None, "video_type": ""}
    # 旧图片类需求（存量兼容）：美工在待生成页直接上传成片
    return {
        "ratio": "9:16",
        "resolution": "0.5",
        "duration": 15,
        "video_type": VIDEO_TYPE_MAP.get(demand_type, "" if demand_type in IMAGE_TYPES else "口播带货"),
    }


SITE_MARKET_LABEL = {"英国UK": "英国", "德国DE": "德国", "俄罗斯RU": "俄罗斯"}
SITE_LANGUAGE = {"英国UK": "英语", "德国DE": "德语", "俄罗斯RU": "俄语"}
CN_NUMBERS = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二"]


def _format_plan_prompt(plan: Dict[str, Any], video_type: str) -> str:
    """把单套方案转成 AI 视频生成提示词（与 AI 视频页选方案后的格式一致）。"""
    lines: List[str] = []
    if video_type != "产品展示":
        lines.append(f"[目标语言]：{plan.get('language') or '英语'}口播")
    for label, key in (("情节", "story"), ("模特", "character"), ("环境", "environment"), ("音乐", "music")):
        value = (plan.get(key) or "").strip()
        if value:
            lines.append(f"[{label}]：{value}")
    lines.append("[分镜]：")
    for idx, shot in enumerate(plan.get("storyboard") or []):
        num = CN_NUMBERS[idx] if idx < len(CN_NUMBERS) else str(idx + 1)
        head = f"[镜头{num}]：{shot.get('timestamp') or ''}".rstrip()
        if shot.get("shot_purpose"):
            head += f" | {shot['shot_purpose']}"
        content = f"[内容]：{(shot.get('description') or '').strip()}"
        if video_type != "产品展示" and (shot.get("voiceover") or "").strip():
            content += f"；口播：{shot['voiceover'].strip()}"
        lines.extend([head, content])
    return "\n".join(lines)


def _download_ref_images(urls: List[str], limit: int = 9, timeout: int = 60) -> List[tuple]:
    """服务端下载参考图字节（TOS 同区域直连），任一张失败即报错。"""
    import requests

    out = []
    for idx, url in enumerate(urls[:limit]):
        try:
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
        except Exception as e:
            raise ValueError(f"参考图 {idx + 1} 下载失败：{str(e)[:120]}")
        ctype = (resp.headers.get("content-type") or "").split(";")[0].strip()
        if not ctype.startswith("image/"):
            raise ValueError(f"参考图 {idx + 1} 地址不是图片")
        out.append((f"ref-{idx + 1}.jpg", resp.content))
    return out


def _promote_queued_image_rows(db: Session, tenant_id: int) -> None:
    """排队中的生图单自动流转：同一美工前一张生图完成后，自动提交下一张。

    按单据顺序逐张补位（一次轮询每用户最多提交 1 张），避免并发冲突；
    参考图下载/提交失败时标记「失败」，可人工重新生成。
    """
    from services.ai_image_service import submit_image_task, AIImageError, AIImageBusyError

    queued = db.execute(text("""
        SELECT id, gen_user_id, demand_type, description, prompt, ref_images, product_code, product_name, gen_options
        FROM media_requests
        WHERE tenant_id = :tid AND stage = '待生成' AND gen_status = '排队中'
          AND gen_kind = 'image' AND gen_task_id IS NULL AND deleted_at IS NULL
        ORDER BY gen_user_id, id
    """), {"tid": tenant_id}).fetchall()
    if not queued:
        return

    from models.ai_image_task import AIImageTask

    # 每个用户只保留最早的一条排队单尝试补位
    first_by_user: Dict[int, Any] = {}
    for r in queued:
        first_by_user.setdefault(r[1], r)

    for uid, r in first_by_user.items():
        active = db.query(AIImageTask.id).filter(
            AIImageTask.user_id == uid,
            AIImageTask.status.in_(["排队中", "生成中"]),
            AIImageTask.deleted_at.is_(None),
        ).first()
        if active:
            continue  # 该用户仍有生图任务在跑，继续排队

        demand_type = (r[2] or "").strip()
        gen_params = IMAGE_GEN_PARAMS.get(demand_type)
        if not gen_params:
            db.execute(text("""
                UPDATE media_requests SET gen_status = '失败', gen_time = NOW(), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid
            """), {"id": r[0], "tid": tenant_id})
            _add_log(db, tenant_id, r[0], None, "生成失败", f"需求类型 {demand_type} 不支持自动生图，请人工处理")
            continue

        uname = db.execute(text("SELECT COALESCE(NULLIF(nickname, ''), username) FROM users WHERE id = :uid"), {"uid": uid}).scalar() or ""
        try:
            images = _download_ref_images([u for u in _json(r[5], []) if u], 8, 30)
        except ValueError as e:
            db.execute(text("""
                UPDATE media_requests SET gen_status = '失败', gen_time = NOW(), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid
            """), {"id": r[0], "tid": tenant_id})
            _add_log(db, tenant_id, r[0], None, "生成失败", f"排队自动提交失败：{str(e)[:200]}")
            continue

        # 原子占用排队单：多个列表刷新并发补位时只有一个请求能提交生图任务
        claimed = db.execute(text("""
            UPDATE media_requests
            SET gen_status = '生成中', gen_time = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待生成'
              AND gen_status = '排队中' AND gen_task_id IS NULL
        """), {"id": r[0], "tid": tenant_id})
        if claimed.rowcount != 1:
            continue
        db.commit()

        try:
            task = submit_image_task(
                tenant_id=tenant_id, user_id=uid, creator_name=uname,
                title=f"{r[6] or ''} {demand_type}".strip()[:200] or "商品套图",
                product_info=(r[3] or "").strip()[:5000],
                prompt=(r[4] or "").strip()[:2000],
                images=images,
                product_code=r[6] or "", product_name=r[7] or "",
                provider="local", **gen_params,
                **_image_generate_options(demand_type, _json(r[8], {})),
            )
        except AIImageBusyError:
            db.execute(text("""
                UPDATE media_requests SET gen_status = '排队中', gen_time = NOW(), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid AND gen_status = '生成中' AND gen_task_id IS NULL
            """), {"id": r[0], "tid": tenant_id})
            db.commit()
            continue  # 极端并发下被抢，下轮再试
        except AIImageError as e:
            db.execute(text("""
                UPDATE media_requests SET gen_status = '失败', gen_time = NOW(), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid AND gen_status = '生成中' AND gen_task_id IS NULL
            """), {"id": r[0], "tid": tenant_id})
            _add_log(db, tenant_id, r[0], None, "生成失败", f"排队自动提交失败：{str(e)[:200]}")
            db.commit()
            continue

        res = db.execute(text("""
            UPDATE media_requests
            SET gen_task_id = :task_id, gen_time = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND gen_status = '生成中' AND gen_task_id IS NULL
        """), {"task_id": task.get("id"), "id": r[0], "tid": tenant_id})
        if res.rowcount == 1:
            _add_log(db, tenant_id, r[0], None, "自动提交生图",
                     f"排队流转：{demand_type}（AI生图任务 #{task.get('id')}）")
        db.commit()
    db.commit()


def _sync_generation(db: Session, tenant_id: int) -> None:
    """把「生成中 / 排队中」单据与生成任务状态对齐；完成后直接流入「待确认」（一次审批）。

    gen_kind='video' 对齐 AI 视频任务（AIVideoTask），
    gen_kind='image' 对齐 AI 生图任务（AIImageTask）；
    排队中的生图单在前一张完成后自动逐张提交（_promote_queued_image_rows）。
    """
    _promote_queued_image_rows(db, tenant_id)

    # 同时回看「失败」单据：AI生图页重试/任务恢复后同一 task 可能已完成，
    # 若只盯「生成中」，媒体单据会一直停在失败状态。
    rows = db.execute(text("""
        SELECT id, gen_task_id, gen_kind, gen_status FROM media_requests
        WHERE tenant_id = :tid AND gen_status IN ('生成中', '失败')
          AND gen_task_id IS NOT NULL AND deleted_at IS NULL
    """), {"tid": tenant_id}).fetchall()
    if not rows:
        return

    from models.ai_video_task import AIVideoTask
    from models.ai_image_task import AIImageTask

    video_ids = [r[1] for r in rows if (r[2] or "video") == "video"]
    image_ids = [r[1] for r in rows if r[2] == "image"]
    video_tasks = {
        t.id: t for t in db.query(AIVideoTask).filter(AIVideoTask.id.in_(video_ids)).all()
    } if video_ids else {}
    image_tasks = {
        t.id: t for t in db.query(AIImageTask).filter(AIImageTask.id.in_(image_ids)).all()
    } if image_ids else {}

    def _completed_image_urls(task) -> List[str]:
        """从生图任务 result_images（[{type,url,status}]）取全部已完成的图（多版式会返回多张）。"""
        urls: List[str] = []
        for item in (_json(task.result_images, []) or []):
            if isinstance(item, dict) and item.get("status") == "已完成" and item.get("url"):
                if item["url"] not in urls:
                    urls.append(item["url"])
        return urls

    changed = False
    for r in rows:
        kind = r[2] or "video"
        if kind == "image":
            task = image_tasks.get(r[1])
            if not task:
                continue
            urls = _completed_image_urls(task)
            if task.status in ("已完成", "部分完成") and urls:
                db.execute(text("""
                    UPDATE media_requests
                    SET stage = '待确认', gen_status = NULL, media_url = :url,
                        media_urls = :urls, gen_time = COALESCE(:t, NOW()), updated_at = NOW()
                    WHERE id = :id AND tenant_id = :tid
                """), {"url": urls[0], "urls": _dumps(urls),
                       "t": task.finished_at, "id": r[0], "tid": tenant_id})
                note = (f"AI 生图完成（{len(urls)} 张），自动流转「待确认」"
                        if len(urls) > 1 else "AI 生图完成，自动流转「待确认」")
                _add_log(db, tenant_id, r[0], None, "生成成功", note)
                changed = True
            elif task.status in ("失败", "已取消"):
                # 已经是失败状态的不重复写日志，避免每次列表刷新都刷一条失败记录
                if (r[3] or "") != "失败":
                    db.execute(text("""
                        UPDATE media_requests
                        SET gen_status = '失败', gen_time = NOW(), updated_at = NOW()
                        WHERE id = :id AND tenant_id = :tid
                    """), {"id": r[0], "tid": tenant_id})
                    _add_log(db, tenant_id, r[0], None, "生成失败",
                             (task.error_message or "AI 生图失败，可修改提示词后重新生图")[:1000])
                    changed = True
            continue

        task = video_tasks.get(r[1])
        if not task:
            continue
        if task.status == "已完成" and task.video_url:
            db.execute(text("""
                UPDATE media_requests
                SET stage = '待确认', gen_status = NULL, media_url = :url,
                    gen_time = COALESCE(:t, NOW()), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid
            """), {"url": task.video_url, "t": task.finished_at, "id": r[0], "tid": tenant_id})
            _add_log(db, tenant_id, r[0], None, "生成成功", "AI 视频生成完成，自动流转「待确认」")
            changed = True
        elif task.status == "失败":
            if (r[3] or "") != "失败":
                db.execute(text("""
                    UPDATE media_requests
                    SET gen_status = '失败', gen_time = NOW(), updated_at = NOW()
                    WHERE id = :id AND tenant_id = :tid
                """), {"id": r[0], "tid": tenant_id})
                _add_log(db, tenant_id, r[0], None, "生成失败",
                         (task.error_message or "AI 视频生成失败，可修改提示词后重新生成")[:1000])
                changed = True
    if changed:
        db.commit()


def _sync_upscale(db: Session, tenant_id: int) -> None:
    """把「高清中」单据与超分任务状态对齐；完成后自动绑定产品并流入「待上传」。

    高清是绑定前的强制门禁：成片必须先完成高清（或明确失败可重试），
    才允许进入绑定环节。
    """
    # 待高清环节已取消：历史遗留的「待高清」单据（无进行中的高清任务）直接绑定产品并进入「待上传」
    legacy = db.execute(text("""
        SELECT id FROM media_requests
        WHERE tenant_id = :tid AND stage = '待高清'
          AND (hd_status IS NULL OR hd_status != '高清中') AND deleted_at IS NULL
    """), {"tid": tenant_id}).fetchall()
    for r in legacy:
        _auto_bind_and_advance(db, tenant_id, r[0], is_image=False,
                               note="待高清环节已取消，成片自动写入产品并进入「待上传」")
    if legacy:
        db.commit()

    rows = db.execute(text("""
        SELECT id, hd_task_id FROM media_requests
        WHERE tenant_id = :tid AND hd_status = '高清中'
          AND hd_task_id IS NOT NULL AND deleted_at IS NULL
    """), {"tid": tenant_id}).fetchall()
    if not rows:
        return

    from models.video_upscale_task import VideoUpscaleTask
    task_ids = [r[1] for r in rows]
    tasks = {
        t.id: t for t in db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id.in_(task_ids)).all()
    }
    changed = False
    for r in rows:
        task = tasks.get(r[1])
        if not task:
            continue
        if task.status == "已完成" and task.video_url:
            db.execute(text("""
                UPDATE media_requests
                SET hd_status = NULL, hd_url = :url,
                    hd_time = COALESCE(:t, NOW()), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid
            """), {"url": task.video_url, "t": task.finished_at, "id": r[0], "tid": tenant_id})
            _add_log(db, tenant_id, r[0], None, "高清完成", "超分处理完成")
            _auto_bind_and_advance(db, tenant_id, r[0], is_image=False,
                                   note="高清完成，高清成片自动写入产品并进入「待上传」")
            changed = True
        elif task.status == "失败":
            db.execute(text("""
                UPDATE media_requests
                SET hd_status = '失败', hd_time = NOW(), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid
            """), {"id": r[0], "tid": tenant_id})
            _add_log(db, tenant_id, r[0], None, "高清失败",
                     (task.error_message or "超分处理失败，可重新提交高清")[:1000])
            changed = True
    if changed:
        db.commit()


def _auto_bind_and_advance(db: Session, tenant_id: int, request_id: int, *,
                           is_image: bool, note: str = "") -> bool:
    """成片自动写入产品（视频写 products.videos / 图片写 products.images），单据进入「待上传」。

    取消「待绑定」人工审核环节后，高清完成 / 图片审核通过 / 已有素材提报
    三个入口统一走本函数完成绑定。绑定失败（如产品媒体数量达到上限）不阻断流转：
    单据仍进入「待上传」并标记 bind_status='绑定失败'，上传接口会先自动重试绑定。
    返回是否绑定成功。
    """
    row = db.execute(text("""
        SELECT product_id, media_type, demand_type, media_url, media_urls, hd_url
        FROM media_requests
        WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
    """), {"id": request_id, "tid": tenant_id}).fetchone()
    if not row:
        return False

    if not row[0]:
        # 未绑定产品的任务（媒体检测对未入库 ASIN 建单）：不写入产品，直接进入待上传
        claimed = db.execute(text("""
            UPDATE media_requests SET stage = '待上传', bind_status = '未绑定产品', updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid
              AND (bind_status IS NULL OR bind_status NOT IN ('未绑定产品', '绑定中', '已通过'))
        """), {"id": request_id, "tid": tenant_id})
        if claimed.rowcount != 1:
            return False
        _add_log(db, tenant_id, request_id, None, "跳过自动绑定",
                 note or "单据未绑定产品（产品编码为空），不写入产品；如后续需要上传平台请先绑定产品")
        return False

    # 原子占用绑定状态：并发确认/上传重试时只有一个请求执行写入产品
    claimed = db.execute(text("""
        UPDATE media_requests SET bind_status = '绑定中', updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
          AND (bind_status IS NULL OR bind_status NOT IN ('绑定中', '已通过'))
    """), {"id": request_id, "tid": tenant_id})
    if claimed.rowcount != 1:
        return False

    if is_image:
        bind_urls = [u for u in dict.fromkeys(_json(row[4], []) or []) if u]
        if not bind_urls and (row[3] or "").strip():
            bind_urls = [row[3].strip()]
    else:
        # 视频优先绑高清成片，无高清地址时回退原成片
        bind_urls = [(row[5] or "").strip() or (row[3] or "").strip()]

    kind_label = "图片" if is_image else "视频"
    if not bind_urls:
        db.execute(text("""
            UPDATE media_requests SET stage = '待上传', bind_status = '绑定失败', updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND bind_status = '绑定中'
        """), {"id": request_id, "tid": tenant_id})
        _add_log(db, tenant_id, request_id, None, "自动绑定失败",
                 "缺少成片地址，请补充成片后在上传时重试绑定")
        return False

    from routers.video_bindings import _do_bind_media

    try:
        _do_bind_media(db, tenant_id, int(row[0]), bind_urls[0],
                       "image" if is_image else "video",
                       extra_urls=bind_urls[1:] if is_image else None)
    except HTTPException as e:
        db.execute(text("""
            UPDATE media_requests SET stage = '待上传', bind_status = '绑定失败', updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND bind_status = '绑定中'
        """), {"id": request_id, "tid": tenant_id})
        _add_log(db, tenant_id, request_id, None, "自动绑定失败",
                 f"{kind_label}写入产品失败：{str(e.detail)[:900]}")
        return False

    db.execute(text("""
        UPDATE media_requests SET stage = '待上传', bind_status = '已通过', updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND bind_status = '绑定中'
    """), {"id": request_id, "tid": tenant_id})
    _add_log(db, tenant_id, request_id, None, "自动绑定产品",
             note or f"{kind_label}已写入产品，进入「待上传」")
    return True


def _stage_counts(db: Session, tenant_id: int) -> Dict[str, int]:
    rows = db.execute(text("""
        SELECT stage, COUNT(*) FROM media_requests
        WHERE tenant_id = :tid AND deleted_at IS NULL
        GROUP BY stage
    """), {"tid": tenant_id}).fetchall()
    counts = {s: 0 for s in STAGES}
    for stage, n in rows:
        # 「已完成」是「已上传」的别名（外部 RPA 可能直接写「已完成」），统一归并到已上传页签
        if stage == "已完成":
            stage = "已上传"
        if stage in counts:
            counts[stage] += int(n)
    return counts


def _stage_pending_counts(db: Session, tenant_id: int) -> Dict[str, int]:
    """KPI 待处理数：媒体任务中心各流程的待处理单据数。

    不统计「已上传/已完成」；「待上传」中已点击上传、等待 RPA/平台执行的
    （upload_status 为上传排队中/上传中）也不计入待处理。
    """
    rows = db.execute(text("""
        SELECT stage, upload_status, COUNT(*) FROM media_requests
        WHERE tenant_id = :tid AND deleted_at IS NULL
        GROUP BY stage, upload_status
    """), {"tid": tenant_id}).fetchall()
    counts = {s: 0 for s in STAGES if s != "已上传"}
    for stage, upload_status, n in rows:
        if stage not in counts:
            continue
        if stage == "待上传" and (upload_status or "").strip() in ("上传排队中", "上传中"):
            continue
        counts[stage] += int(n)
    return counts


# ==================== 请求体 ====================

class PlatformItemIn(BaseModel):
    pp_id: int
    store_id: int


class MediaRequestCreate(BaseModel):
    product_id: int
    demand_types: List[str] = []
    description: str = ""
    prompt: str = ""
    ref_images: List[str] = []
    platform_items: List[PlatformItemIn]
    # 已有素材提报：运营直接上传成片，跳过生成/审核/高清，自动绑定产品后落在「待上传」
    media_url: Optional[str] = None
    media_kind: Optional[str] = None  # video / image
    media_style: Optional[str] = None  # 旧版图片用途：主图 / 附图 / A+（仅存量兼容；新提报图片用 image_business_type）
    # 已有素材图片（V1.1）：多选本地图片上传后的 URL 列表；配合 image_business_type=listing/aplus_standard 使用，
    # 创建后直接进入「待确认」选择最终角色与待上传图片
    media_urls: List[str] = []
    # 新版图片业务线（V1.1 P1）：listing / aplus_standard；非空走 Image Studio 新链路，
    # 创建时按站点分组拆单，demand_types 留空、不写视频参数，仅支持 Amazon 平台 SKU
    image_business_type: Optional[str] = None


class MediaRequestUpdate(BaseModel):
    description: Optional[str] = None
    demand_types: Optional[List[str]] = None
    prompt: Optional[str] = None
    ref_images: Optional[List[str]] = None
    ratio: Optional[str] = None
    resolution: Optional[str] = None
    duration: Optional[int] = None
    # 图片类需求生图参数（A+ 版式 / 张数 / 无文字模式），仅「待生成」阶段可改
    gen_options: Optional[Dict[str, Any]] = None


class ReviewBody(BaseModel):
    passed: bool
    reason: Optional[str] = None


# ==================== 提报弹窗：跨产品 SKU 列表（按产品分组，可展开） ====================

@router.get("/product-skus")
async def list_product_skus(
    keyword: str = "",
    platform: str = "",
    page: int = 1,
    page_size: int = 10,
    db: Session = Depends(get_db),
    current_user: User = Depends(READ_PERM),
):
    """提报弹窗数据源：按产品分组返回其平台 SKU×店铺条目（含可上传性标记，不回传紫鸟/凭证明文）。"""
    from routers.video_bindings import _parse_store_ids

    plat_filter = ""
    params: Dict[str, Any] = {"tid": current_user.tenant_id}
    plat = (platform or "").strip().lower()
    if plat in ("amazon", "ozon"):
        plat_filter = " AND pp.platform = :plat"
        params["plat"] = plat
    kw = (keyword or "").strip()
    kw_filter = ""
    if kw:
        kw_filter = (" AND (p.product_code LIKE :kw OR p.name LIKE :kw"
                     " OR EXISTS (SELECT 1 FROM platform_products pp2 WHERE pp2.product_id = p.id"
                     " AND pp2.deleted_at IS NULL AND pp2.sku LIKE :kw))")
        params["kw"] = f"%{kw}%"

    base_join = """
        FROM products p
        WHERE p.tenant_id = :tid AND p.deleted_at IS NULL
          AND EXISTS (
            SELECT 1 FROM platform_products pp
            WHERE pp.product_id = p.id AND pp.deleted_at IS NULL
              AND LOWER(pp.platform) IN ('amazon', 'ozon'){plat}
          ){kw}
    """
    base_join = base_join.format(plat=plat_filter, kw=kw_filter)

    page = max(1, page)
    page_size = max(1, min(page_size, 50))
    total = db.execute(text(f"SELECT COUNT(DISTINCT p.id) {base_join}"), params).scalar() or 0

    products = db.execute(text(f"""
        SELECT p.id, p.product_code, p.name, p.main_image, p.images {base_join}
        ORDER BY p.id DESC
        LIMIT :limit OFFSET :offset
    """), {**params, "limit": page_size, "offset": (page - 1) * page_size}).fetchall()
    if not products:
        return {"success": True, "data": {"items": [], "total": int(total)}}

    product_ids = [r[0] for r in products]
    ph = ",".join([f":pid{i}" for i in range(len(product_ids))])
    pparams = {f"pid{i}": pid for i, pid in enumerate(product_ids)}
    pparams["tid"] = current_user.tenant_id
    pp_rows = db.execute(text(f"""
        SELECT pp.id, pp.sku, pp.platform, pp.asin, pp.store_id, pp.product_id
        FROM platform_products pp
        WHERE pp.product_id IN ({ph}) AND pp.tenant_id = :tid AND pp.deleted_at IS NULL
          AND LOWER(pp.platform) IN ('amazon', 'ozon')
        ORDER BY pp.product_id, pp.id
    """), pparams).fetchall()

    all_store_ids = sorted({sid for r in pp_rows for sid in _parse_store_ids(r[4])})
    store_map: Dict[int, dict] = {}
    if all_store_ids:
        placeholders = ",".join([f":sid{i}" for i in range(len(all_store_ids))])
        sparams = {f"sid{i}": sid for i, sid in enumerate(all_store_ids)}
        sparams["tid"] = current_user.tenant_id
        srows = db.execute(text(f"""
            SELECT id, name, site, ziniao_account, ozon_client_id, ozon_api_key FROM stores
            WHERE id IN ({placeholders}) AND tenant_id = :tid AND deleted_at IS NULL
        """), sparams).fetchall()
        store_map = {r[0]: {"name": r[1] or "", "site": r[2] or "",
                            "ocid": r[4] or "", "okey": r[5] or ""} for r in srows}

    entries_by_product: Dict[int, List[Dict[str, Any]]] = {}
    for r in pp_rows:
        platform = (r[2] or "").lower()
        for sid in _parse_store_ids(r[4]):
            store = store_map.get(sid, {})
            if platform == "ozon":
                usable = bool(r[1]) and bool(store.get("ocid") and store.get("okey"))
                reason = None if usable else ("未填货号(offer_id)" if not r[1] else "店铺未配置 Ozon 凭证")
            else:
                usable = bool((r[3] or "").strip())
                reason = None if usable else "未绑定 ASIN"
            entries_by_product.setdefault(int(r[5]), []).append({
                "pp_id": int(r[0]),
                "store_id": int(sid),
                "product_id": int(r[5]),
                "platform": platform,
                "sku": r[1] or "",
                "asin": (r[3] or "").strip(),
                "store_name": store.get("name") or f"店铺#{sid}",
                "site": store.get("site") or "",
                "usable": usable,
                "unusable_reason": reason,
            })

    items: List[Dict[str, Any]] = []
    for r in products:
        main_image = r[3]
        if not main_image:
            imgs = _json(r[4], [])
            main_image = imgs[0] if imgs else None
        pid = int(r[0])
        items.append({
            "product_id": pid,
            "product_code": r[1] or "",
            "product_name": r[2] or "",
            "product_image": main_image,
            "entries": entries_by_product.get(pid, []),
        })
    return {"success": True, "data": {"items": items, "total": int(total)}}


@router.get("/aplus-layouts")
async def list_aplus_layouts(
    current_user: User = Depends(READ_PERM),
):
    """待生成页 A+ 参数：版式库（官方推荐 / 我的上传 / 收藏）。"""
    from services.ai_image_layout_service import LayoutError, list_layouts

    try:
        return {
            "success": True,
            "data": list_layouts(current_user.id, current_user.tenant_id or 0),
        }
    except LayoutError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.exception("读取 A+ 版式库失败")
        raise HTTPException(status_code=500, detail="读取 A+ 版式库失败")


# ==================== 列表 / 详情 ====================

@router.get("")
async def list_media_requests(
    stage: str = "待提交",
    op: str = "",
    platform: str = "",
    keyword: str = "",
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
    current_user: User = Depends(READ_PERM),
):
    """按阶段查询流转单据（生成/高清中的单据会先与后台任务对齐状态）。"""
    _sync_generation(db, current_user.tenant_id)
    _sync_upscale(db, current_user.tenant_id)

    if stage not in STAGES:
        raise HTTPException(status_code=400, detail=f"不支持的阶段: {stage}")

    where = ["tenant_id = :tid", "deleted_at IS NULL"]
    params: Dict[str, Any] = {"tid": current_user.tenant_id}
    if stage == "已上传":
        # 兼容外部 RPA 直接写 stage='已完成' 的单据，与已上传归并展示
        where.append("stage IN ('已上传', '已完成')")
        params["stage_alias"] = "已上传"
    else:
        where.append("stage = :stage")
        params["stage"] = stage
    if op.strip():
        where.append("submitter_name LIKE :op")
        params["op"] = f"%{op.strip()}%"
    if platform.strip():
        where.append("platform = :platform")
        params["platform"] = platform.strip().lower()
    if keyword.strip():
        where.append("(product_code LIKE :kw OR product_name LIKE :kw OR seq LIKE :kw OR platform_items LIKE :kw)")
        params["kw"] = f"%{keyword.strip()}%"
    where_sql = " AND ".join(where)

    total = db.execute(text(f"SELECT COUNT(*) FROM media_requests WHERE {where_sql}"), params).scalar() or 0
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    rows = db.execute(text(f"""
        SELECT * FROM media_requests WHERE {where_sql}
        ORDER BY updated_at DESC, id DESC
        LIMIT :limit OFFSET :offset
    """), {**params, "limit": page_size, "offset": (page - 1) * page_size}).fetchall()

    items = [_serialize(r) for r in rows]
    _attach_has_image_assets(db, current_user.tenant_id, items)
    return {
        "success": True,
        "data": {
            "items": items,
            "total": int(total),
            "counts": _stage_counts(db, current_user.tenant_id),
        },
    }


@router.get("/counts")
async def get_media_request_counts(
    db: Session = Depends(get_db),
    current_user: User = Depends(READ_PERM),
):
    _sync_generation(db, current_user.tenant_id)
    _sync_upscale(db, current_user.tenant_id)
    return {"success": True, "data": _stage_counts(db, current_user.tenant_id)}


@router.get("/pending-counts")
async def get_media_request_pending_counts(
    db: Session = Depends(get_db),
    current_user: User = Depends(READ_PERM),
):
    """各流程待处理数（KPI 卡片用：不含已完成/已上传、已点上传等待 RPA 执行的记录）。"""
    _sync_generation(db, current_user.tenant_id)
    _sync_upscale(db, current_user.tenant_id)
    return {"success": True, "data": _stage_pending_counts(db, current_user.tenant_id)}


@router.get("/{request_id}/upload-stores")
async def list_upload_stores(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(UPLOAD_PERM),
):
    """未绑定产品单据上传时可选店铺：按任务站点匹配 Amazon 店铺（返回紫鸟账号供确认）。"""
    from services.media_gap_service import normalize_site

    row = _load_row(db, current_user.tenant_id, request_id)
    items = _json(row.platform_items, []) or []
    first = items[0] if items else {}
    asin = (first.get("asin") or "").strip().upper()
    task_site = normalize_site(first.get("site") or "")
    rows = db.execute(text("""
        SELECT id, name, site, ziniao_account, ziniao_start_name FROM stores
        WHERE tenant_id = :tid AND deleted_at IS NULL AND LOWER(platform) = 'amazon'
        ORDER BY id
    """), {"tid": current_user.tenant_id}).fetchall()
    stores = []
    for sid, name, site, ziniao, start_name in rows:
        store_site = normalize_site(site or "") if (site or "").strip() else ""
        if task_site and store_site and store_site != task_site:
            continue
        account = (ziniao or "").strip()
        stores.append({
            "id": int(sid), "name": (name or "").strip(), "site": (site or "").strip(),
            "ziniao_account": account, "has_ziniao": bool(account),
            "ziniao_start_name": (start_name or "").strip(),
        })
    return {"success": True, "data": {"asin": asin, "site": task_site, "stores": stores}}


@router.get("/{request_id}")
async def get_media_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(READ_PERM),
):
    _sync_generation(db, current_user.tenant_id)
    _sync_upscale(db, current_user.tenant_id)
    row = _load_row(db, current_user.tenant_id, request_id)
    logs = db.execute(text("""
        SELECT id, actor_name, action, note, created_at FROM media_request_logs
        WHERE request_id = :rid AND tenant_id = :tid
        ORDER BY id ASC
    """), {"rid": request_id, "tid": current_user.tenant_id}).fetchall()
    item = _serialize(row)
    _attach_has_image_assets(db, current_user.tenant_id, [item])
    item["logs"] = [
        {"id": l[0], "actor_name": l[1], "action": l[2], "note": l[3], "created_at": _fmt(l[4])}
        for l in logs
    ]
    return {"success": True, "data": item}


# ==================== 运营提报 ====================

def _register_external_image_assets(
    db: Session, tenant_id: int, user_id: int, request_id: int, urls: List[str],
) -> int:
    """已有素材图片提报：把本地已上传到 TOS 的图片 URL 登记为该单据的本地上传资产。

    同一用户同一 URL 复用 ai_studio_assets 行（client_key=URL sha256）；
    每个创建出来的单据（含站点拆单）各挂一条 media_request_assets（source_type='uploaded'）。
    """
    ext_mime = {
        "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
        "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp",
    }
    added = 0
    for url in urls:
        client_key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        asset = db.query(AIStudioAsset).filter(
            AIStudioAsset.tenant_id == tenant_id,
            AIStudioAsset.user_id == user_id,
            AIStudioAsset.client_key == client_key,
        ).first()
        if asset is None:
            path = url.split("?")[0]
            ext = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
            asset = AIStudioAsset(
                tenant_id=tenant_id, user_id=user_id, client_key=client_key,
                url=url, source="upload", mime=ext_mime.get(ext),
            )
            db.add(asset)
            db.flush()
        elif asset.deleted_at is not None:
            asset.deleted_at = None
            asset.url = url
        db.execute(text("""
            INSERT INTO media_request_assets
                (tenant_id, request_id, asset_id, asset_client_key, source_task_id,
                 source_type, source_slot, parent_asset_id, version_no, created_by)
            VALUES (:tid, :rid, :aid, :akey, NULL, 'uploaded', NULL, NULL, 1, :uid)
        """), {
            "tid": tenant_id, "rid": request_id, "aid": asset.id,
            "akey": client_key, "uid": user_id,
        })
        added += 1
    return added


@router.post("")
async def create_media_request(
    body: MediaRequestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(REPORT_PERM),
):
    """运营提报：选产品 + 目标平台 SKU；需求类型/描述可在添加后逐条填写（提交前必填）。"""
    demand_types = [t for t in dict.fromkeys(body.demand_types or []) if t in DEMAND_TYPES]

    # 新版图片业务线（V1.1 P1）：listing / aplus_standard，仅 Amazon 平台，与外部素材提报互斥
    ibt = (body.image_business_type or "").strip().lower() or None
    if ibt and ibt not in IMAGE_BUSINESS_TYPES:
        raise HTTPException(status_code=400, detail="图片业务类型只支持 listing / aplus_standard")

    ref_images = [u.strip() for u in (body.ref_images or []) if u and u.strip()]
    if len(ref_images) > 9:
        raise HTTPException(status_code=400, detail="参考图最多 9 张")

    if not body.platform_items:
        raise HTTPException(status_code=400, detail="请选择要上传的平台 SKU")

    product, entries = _load_platform_sku_entries(
        db, current_user.tenant_id, body.product_id, ["amazon", "ozon"],
        id_filter=[{"pp_id": it.pp_id, "store_id": it.store_id} for it in body.platform_items],
    )
    if not entries:
        raise HTTPException(status_code=400, detail="所选平台 SKU 不存在或已删除")
    if ibt:
        non_amazon = [e for e in entries if (e.get("platform") or "").lower() != "amazon"]
        if non_amazon:
            raise HTTPException(status_code=400, detail="Listing / 普通 A+ 图片业务仅支持 Amazon 平台 SKU")

    product_row = db.execute(text("""
        SELECT main_image, images FROM products
        WHERE id = :pid AND tenant_id = :tid AND deleted_at IS NULL
    """), {"pid": body.product_id, "tid": current_user.tenant_id}).fetchone()
    images = _parse_json_images(product_row[1] if product_row else None)
    product_image = (product_row[0] if product_row else None) or (images[0] if images else None)

    next_no = db.execute(text("""
        SELECT COALESCE(MAX(no), 0) + 1 FROM media_requests WHERE tenant_id = :tid
    """), {"tid": current_user.tenant_id}).scalar() or 1

    # 只保留上传需要的展示字段，不回传紫鸟/凭证等敏感信息
    safe_items = [{
        "pp_id": e["pp_id"], "store_id": e["store_id"], "platform": e["platform"],
        "sku": e.get("sku") or "", "store_name": e.get("store_name") or "",
        "site": e.get("site") or "", "asin": e.get("asin") or "",
        "offer_id": e.get("sku") or "", "has_asin": bool(e.get("has_asin")),
        "has_credentials": bool(e.get("has_credentials")),
    } for e in entries]

    # 已有素材提报：
    # - 视频：跳过生成/审核/高清，hd_url 置为素材地址，自动绑定产品并进入「待上传」（原行为不变）；
    # - 图片（V1.1）：只支持 Listing图片 / 普通A+（image_business_type），多选本地图片 URL 落成本地上传资产，
    #   跳过生成/审核，直接进入「待确认」选择最终角色与待上传图片，不回写产品图集。
    media_kind = (body.media_kind or "video").lower()
    external_urls: List[str] = []
    for raw in (body.media_urls or []):
        if isinstance(raw, str) and raw.strip():
            external_urls.append(raw.strip())
    single_media_url = (body.media_url or "").strip()
    if single_media_url and single_media_url not in external_urls:
        external_urls.insert(0, single_media_url)
    # 去重保序
    external_urls = list(dict.fromkeys(external_urls))
    external = bool(external_urls)
    media_url_val: Optional[str] = external_urls[0] if external else None
    media_urls_val: Optional[str] = None
    media_style_val: Optional[str] = None
    existing_image_biz = False
    if external:
        if media_kind not in ("video", "image"):
            raise HTTPException(status_code=400, detail="素材类型只支持 video / image")
        for u in external_urls:
            if not u.lower().startswith(("http://", "https://")):
                raise HTTPException(status_code=400, detail="素材地址无效")
        if media_kind == "video":
            if ibt:
                raise HTTPException(status_code=400, detail="新版图片业务线仅支持已有图片素材提报")
            if len(external_urls) > 1:
                raise HTTPException(status_code=400, detail="已有素材视频仅支持上传 1 个视频")
        else:
            # 图片已有素材只分为 Listing图片 / 普通A+；不再支持旧版主图/附图/A+ 分类
            if not ibt:
                raise HTTPException(status_code=400,
                                    detail="已有素材图片仅支持 Listing图片 / 普通A+，请选择业务类型后上传")
            existing_image_biz = True
            media_urls_val = _dumps(external_urls)

    # 站点分组拆单（V1.1 P1）：新版图片业务线按 stores.site 分组，一个站点一张单；
    # 首张 seq=no，其余 seq=no-i 并以首张为父单；旧流程（ibt 为空）保持单张单不变。
    site_groups: Dict[str, List[dict]] = {}
    if ibt:
        for it in safe_items:
            site_groups.setdefault((it.get("site") or "").strip() or "未指定站点", []).append(it)
    else:
        site_groups[""] = safe_items

    ibt_label = IMAGE_BUSINESS_LABEL.get(ibt) if ibt else None
    existing_demand = IBT_TO_DEMAND.get(ibt) if (existing_image_biz and ibt) else None
    created_ids: List[int] = []
    first_id: Optional[int] = None
    for gi, (site, group_items) in enumerate(site_groups.items()):
        result = db.execute(text("""
            INSERT INTO media_requests
                (tenant_id, no, seq, parent_id, product_id, product_code, product_name, product_image,
                 platform, platform_items, demand_types, demand_type, description, prompt, ref_images,
                 ratio, resolution, duration, video_type, stage,
                 image_business_type, image_workflow_version,
                 media_url, media_urls, media_type, media_style, hd_url,
                 submitter_id, submitter_name, created_at, updated_at)
            VALUES
                (:tid, :no, :seq, :parent_id, :pid, :pcode, :pname, :pimg,
                 :platform, :items, :types, :demand_type, :desc, :prompt, :refs,
                 :ratio, :resolution, :duration, :vtype, :stage,
                 :ibt, :wfver,
                 :media_url, :media_urls, :media_type, :media_style, :hd_url,
                 :uid, :uname, NOW(), NOW())
        """), {
            "tid": current_user.tenant_id,
            "no": int(next_no),
            "seq": str(next_no) if gi == 0 else f"{next_no}-{gi + 1}",
            "parent_id": None if gi == 0 else first_id,
            "pid": body.product_id,
            "pcode": product[1] or "",
            "pname": product[2] or "",
            "pimg": product_image,
            "platform": (group_items[0]["platform"] or "").lower(),
            "items": _dumps(group_items),
            "types": _dumps([existing_demand]) if existing_demand else _dumps(demand_types),
            "demand_type": existing_demand,
            "desc": (body.description or "").strip(),
            "prompt": (body.prompt or "").strip(),
            "refs": _dumps(ref_images),
            # 已有素材 / 新版图片业务线不写视频参数（那是 AI 视频生成链的参数）
            "ratio": None if (external or ibt) else "9:16",
            "resolution": None if (external or ibt) else "0.5",
            "duration": None if (external or ibt) else 15,
            "vtype": VIDEO_TYPE_MAP.get(demand_types[0], "") if demand_types else "",
            "stage": "待确认" if existing_image_biz else "待提交",
            "ibt": ibt,
            "wfver": "v1" if ibt else None,
            "media_url": media_url_val,
            "media_urls": media_urls_val,
            "media_type": media_kind if external else None,
            "media_style": media_style_val,
            "hd_url": media_url_val if (external and media_kind == "video") else None,
            "uid": current_user.id,
            "uname": current_user.nickname or current_user.username,
        })
        rid = result.lastrowid
        created_ids.append(rid)
        if existing_image_biz:
            # 跳过提交/生成/成片审核：补齐提交人与提交时间，并把本地图片登记为单据资产
            db.execute(text("""
                UPDATE media_requests SET submit_time = NOW()
                WHERE id = :id AND tenant_id = :tid
            """), {"id": rid, "tid": current_user.tenant_id})
            _register_external_image_assets(
                db, current_user.tenant_id, current_user.id, rid, external_urls
            )
        if gi == 0:
            first_id = rid
            if existing_image_biz:
                _add_log(db, current_user.tenant_id, rid, current_user, "创建提报（已有素材）",
                         f"运营上传已有图片（{existing_demand}，共 {len(external_urls)} 张），"
                         f"跳过生成/审核，进入「待确认」选择角色及待上传图片；目标 SKU {len(group_items)} 个")
                message = "素材提报已创建，已进入「待确认」选择最终角色与待上传图片"
            elif external:
                kind_label = "图片" if media_kind == "image" else "视频"
                style_label = f"（{media_style_val}）" if media_style_val else ""
                _add_log(db, current_user.tenant_id, rid, current_user, "创建提报（已有素材）",
                         f"运营上传已有{kind_label}{style_label}，跳过生成/审核/高清；目标 SKU {len(group_items)} 个")
                _auto_bind_and_advance(db, current_user.tenant_id, rid,
                                       is_image=(media_kind == "image"),
                                       note=f"已有素材提报，{kind_label}自动写入产品并进入「待上传」")
                message = "素材提报已创建，已自动绑定产品并进入「待上传」"
            elif ibt:
                _add_log(db, current_user.tenant_id, rid, current_user, "创建提报（图片业务线）",
                         f"业务线：{ibt_label}；目标 SKU {len(group_items)} 个")
            else:
                _add_log(db, current_user.tenant_id, rid, current_user, "创建提报",
                         f"需求类型：{'、'.join(demand_types)}；目标 SKU {len(group_items)} 个")
                message = "提报已创建"
        elif ibt:
            _add_log(db, current_user.tenant_id, rid, current_user, "站点拆单",
                     f"按站点拆为第 {gi + 1} 张单（站点：{site}）；目标 SKU {len(group_items)} 个")
    db.commit()

    if ibt and len(site_groups) > 1:
        sites_label = "、".join(site_groups.keys())
        if existing_image_biz:
            message = (f"{ibt_label}提报已按站点拆为 {len(site_groups)} 张单（{sites_label}），"
                       "已进入「待确认」选择角色与待上传图片")
        else:
            message = f"{ibt_label}提报已按站点拆为 {len(site_groups)} 张单（{sites_label}），请逐张填写需求后提交"
    elif ibt and not existing_image_biz:
        message = f"{ibt_label}提报已创建，请填写需求后提交"

    row = _load_row(db, current_user.tenant_id, created_ids[0])
    return {"success": True, "message": message, "data": _serialize(row),
            "created_ids": created_ids}


@router.patch("/{request_id}")
async def update_media_request(
    request_id: int,
    body: MediaRequestUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(REPORT_PERM),
):
    """待提交页可改需求描述/类型；待生成页可改提示词/参考图/视频参数。"""
    row = _load_row(db, current_user.tenant_id, request_id)
    stage = row.stage
    fields: Dict[str, Any] = {}

    if stage == "待提交":
        if body.description is not None:
            fields["description"] = body.description.strip()
        if body.demand_types is not None:
            # 行内多选允许先清空再勾选；提交时才校验至少 1 个
            types = [t for t in dict.fromkeys(body.demand_types)
                     if t in DEMAND_TYPES or t in IMAGE_TYPES]
            fields["demand_types"] = _dumps(types)
            fields["video_type"] = VIDEO_TYPE_MAP.get(types[0], "") if types else ""
    elif stage == "待生成":
        if body.prompt is not None:
            fields["prompt"] = body.prompt.strip()
        if body.ref_images is not None:
            refs = [u.strip() for u in body.ref_images if u and u.strip()]
            if len(refs) > 9:
                raise HTTPException(status_code=400, detail="参考图最多 9 张")
            fields["ref_images"] = _dumps(refs)
        if body.ratio is not None:
            if body.ratio not in RATIOS:
                raise HTTPException(status_code=400, detail="不支持的比例")
            fields["ratio"] = body.ratio
        if body.resolution is not None:
            if body.resolution not in RESOLUTIONS:
                raise HTTPException(status_code=400, detail="不支持的分辨率档位")
            fields["resolution"] = body.resolution
        if body.duration is not None:
            if body.duration not in DURATIONS:
                raise HTTPException(status_code=400, detail="视频时长仅支持 5 / 10 / 15 秒")
            fields["duration"] = body.duration
        if body.gen_options is not None:
            current = _json(row.gen_options, {})
            incoming = body.gen_options
            row_ibt = (row.image_business_type or "").strip().lower()
            if (row.demand_type or "") in IMAGE_BIZ_DEMANDS or row_ibt:
                # 新版图片业务线（V1.1）：与图片工作台同步的策划输入与生成参数。
                # title_bullets/brand_note 是智能策划输入文案；brand_name 仅 A+ 必填（生成时校验）；
                # resolution/style/image_count 与工作台生图参数一致
                if "title_bullets" in incoming:
                    current["title_bullets"] = str(incoming.get("title_bullets") or "").strip()[:8000]
                if "brand_note" in incoming:
                    current["brand_note"] = str(incoming.get("brand_note") or "").strip()[:2000]
                if "brand_name" in incoming:
                    current["brand_name"] = str(incoming.get("brand_name") or "").strip()[:200]
                if "resolution" in incoming:
                    res = str(incoming.get("resolution") or "").strip().upper()
                    if res and res not in ("2K", "4K"):
                        raise HTTPException(status_code=400, detail="图片分辨率仅支持 2K / 4K")
                    current["resolution"] = res or None
                if "style" in incoming:
                    current["style"] = str(incoming.get("style") or "").strip()[:64] or None
                if "image_count" in incoming:
                    try:
                        count = int(incoming.get("image_count") or 0)
                    except (TypeError, ValueError):
                        raise HTTPException(status_code=400, detail="图片张数格式不正确")
                    if count and not (1 <= count <= 10):
                        raise HTTPException(status_code=400, detail="图片张数仅支持 1-10")
                    current["image_count"] = count or None
            elif (row.demand_type or "") in IMAGE_TYPES:
                if "aplus_layout_ids" in incoming:
                    raw_ids = incoming.get("aplus_layout_ids") or []
                    if not isinstance(raw_ids, list):
                        raise HTTPException(status_code=400, detail="A+ 版式参数格式不正确")
                    current["aplus_layout_ids"] = [
                        str(x).strip() for x in raw_ids if str(x).strip()
                    ][:8]
                if "aplus_image_count" in incoming:
                    try:
                        count = int(incoming.get("aplus_image_count") or 1)
                    except (TypeError, ValueError):
                        raise HTTPException(status_code=400, detail="A+ 生成张数格式不正确")
                    current["aplus_image_count"] = max(1, min(4, count))
                if "aplus_text_mode" in incoming:
                    mode = str(incoming.get("aplus_text_mode") or "").strip()
                    if mode not in ("no_text", "with_text"):
                        raise HTTPException(status_code=400, detail="A+ 文字模式仅支持 no_text / with_text")
                    current["aplus_text_mode"] = mode
            else:
                raise HTTPException(status_code=400, detail="只有图片类需求可以设置生图参数")
            fields["gen_options"] = _dumps(current)
    else:
        raise HTTPException(status_code=400, detail="当前阶段不可编辑")

    if not fields:
        return {"success": True, "data": _serialize(row)}

    sets = ", ".join(f"{k} = :{k}" for k in fields)
    db.execute(text(f"""
        UPDATE media_requests SET {sets}, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {**fields, "id": request_id, "tid": current_user.tenant_id})
    db.commit()
    return {"success": True, "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}


@router.post("/{request_id}/submit")
async def submit_media_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(REPORT_PERM),
):
    row = _load_row(db, current_user.tenant_id, request_id)
    if row.stage != "待提交":
        raise HTTPException(status_code=400, detail="只有「待提交」的单据可以提交生成")
    types = [t for t in (_json(row.demand_types, []) or [])
             if t in DEMAND_TYPES or t in IMAGE_TYPES]
    if not (row.description or "").strip():
        raise HTTPException(status_code=400, detail="请先填写需求描述")

    # 新版图片业务线（V1.1 P1）：业务类型即拆单维度（创建时已按站点拆分），
    # 无需求类型、不拆单，直接进入「待生成」由 Image Studio 生产
    ibt = (row.image_business_type or "").strip().lower()
    if ibt:
        db.execute(text("""
            UPDATE media_requests
            SET stage = '待生成', submit_time = NOW(), submitter_id = :uid,
                submitter_name = :uname, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid
        """), {"uid": current_user.id, "uname": current_user.nickname or current_user.username,
               "id": request_id, "tid": current_user.tenant_id})
        _add_log(db, current_user.tenant_id, request_id, current_user, "提交需求",
                 f"图片业务线（{IMAGE_BUSINESS_LABEL.get(ibt, ibt)}）进入图片生产")
        db.commit()
        return {"success": True, "message": "已提交至「待生成」",
                "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}

    if not types:
        raise HTTPException(status_code=400, detail="请先选择需求类型")

    # 先落提交人信息（拆单子单继承）
    db.execute(text("""
        UPDATE media_requests
        SET submit_time = NOW(), submitter_id = :uid,
            submitter_name = :uname, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {"uid": current_user.id, "uname": current_user.nickname or current_user.username,
           "id": request_id, "tid": current_user.tenant_id})

    if len(types) > 1:
        # 按需求类型拆成 N 条子单：父子同 no，子单 seq = 主单号-序号（原主管审核的拆单逻辑，
        # 主管审核取消后移到提交时执行）。图片业务线子单（Listing/普通A+）同步写入 image_business_type
        created = 0
        for idx, demand_type in enumerate(types):
            defaults = _defaults_for(demand_type)
            child_ibt = DEMAND_TO_IBT.get(demand_type)
            child = db.execute(text("""
                INSERT INTO media_requests
                    (tenant_id, no, seq, parent_id, product_id, product_code, product_name, product_image,
                     platform, platform_items, demand_types, demand_type, description, prompt, ref_images,
                     ratio, resolution, duration, video_type, stage,
                     image_business_type, image_workflow_version,
                     submitter_id, submitter_name, submit_time)
                SELECT tenant_id, no, :seq, :parent_id, product_id, product_code, product_name, product_image,
                       platform, platform_items, demand_types, :demand_type, description, prompt, ref_images,
                       :ratio, :resolution, :duration, :video_type, '待生成',
                       :ibt, :wfver,
                       submitter_id, submitter_name, submit_time
                FROM media_requests WHERE id = :src AND tenant_id = :tid
            """), {
                "seq": f"{row.no}-{idx + 1}", "parent_id": row.parent_id or row.id,
                "demand_type": demand_type, **defaults,
                "ibt": child_ibt, "wfver": "v1" if child_ibt else None,
                "src": request_id, "tid": current_user.tenant_id,
            })
            _add_log(db, current_user.tenant_id, child.lastrowid, current_user, "提交拆单",
                     f"按需求类型拆分为子单 {row.no}-{idx + 1}（{demand_type}）")
            created += 1
        db.execute(text("""
            UPDATE media_requests SET deleted_at = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid
        """), {"id": request_id, "tid": current_user.tenant_id})
        db.commit()
        return {"success": True,
                "message": f"已提交，按需求类型拆成 {created} 条待生成子单（单据关联号 {row.no}-1 …）"}

    demand_type = types[0]
    defaults = _defaults_for(demand_type)
    single_ibt = DEMAND_TO_IBT.get(demand_type)

    # 图片业务线跨站点拆单（V1.1 文档 §2.2）：单据目标条目跨多个 stores.site 时，
    # 提交时按站点拆成多张子单，站点之间不混单；单站点维持原单直接进入「待生成」
    if single_ibt:
        items = _json(row.platform_items, []) or []
        site_groups: Dict[str, List[dict]] = {}
        for it in items:
            site_groups.setdefault((it.get("site") or "").strip() or "未指定站点", []).append(it)
        if len(site_groups) > 1:
            created = 0
            for idx, (site, group_items) in enumerate(site_groups.items()):
                child = db.execute(text("""
                    INSERT INTO media_requests
                        (tenant_id, no, seq, parent_id, product_id, product_code, product_name, product_image,
                         platform, platform_items, demand_types, demand_type, description, prompt, ref_images,
                         ratio, resolution, duration, video_type, stage,
                         image_business_type, image_workflow_version,
                         submitter_id, submitter_name, submit_time, created_at, updated_at)
                    VALUES (:tid, :no, :seq, :parent_id, :pid, :pcode, :pname, :pimg,
                            :platform, :items, :types, :demand_type, :desc, :prompt, :refs,
                            :ratio, :resolution, :duration, :vtype, '待生成',
                            :ibt, 'v1',
                            :uid, :uname, NOW(), NOW(), NOW())
                """), {
                    "tid": current_user.tenant_id,
                    "no": row.no,
                    "seq": f"{row.no}-{idx + 1}",
                    "parent_id": row.parent_id or row.id,
                    "pid": row.product_id,
                    "pcode": row.product_code,
                    "pname": row.product_name,
                    "pimg": row.product_image,
                    "platform": (group_items[0].get("platform") or "").lower(),
                    "items": _dumps(group_items),
                    "types": _dumps([demand_type]),
                    "demand_type": demand_type,
                    "desc": row.description,
                    "prompt": row.prompt,
                    "refs": row.ref_images,
                    "ratio": defaults["ratio"], "resolution": defaults["resolution"],
                    "duration": defaults["duration"], "vtype": defaults["video_type"],
                    "ibt": single_ibt,
                    "uid": current_user.id, "uname": current_user.nickname or current_user.username,
                })
                _add_log(db, current_user.tenant_id, child.lastrowid, current_user, "站点拆单",
                         f"按站点拆为子单 {row.no}-{idx + 1}（站点：{site}）；需求类型：{demand_type}")
                created += 1
            db.execute(text("""
                UPDATE media_requests SET deleted_at = NOW(), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid
            """), {"id": request_id, "tid": current_user.tenant_id})
            db.commit()
            sites_label = "、".join(site_groups.keys())
            return {"success": True,
                    "message": f"已提交，按站点拆成 {created} 张图片单（{sites_label}），每张单据独立执行生成与审核"}

    db.execute(text("""
        UPDATE media_requests
        SET stage = '待生成', demand_type = :demand_type, demand_types = :types,
            ratio = :ratio, resolution = :resolution, duration = :duration,
            video_type = :video_type, gen_status = NULL, gen_task_id = NULL,
            media_url = NULL, media_urls = NULL, gen_time = NULL,
            image_business_type = :ibt, image_workflow_version = :wfver, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {"demand_type": demand_type, "types": _dumps([demand_type]), **defaults,
           "ibt": single_ibt, "wfver": "v1" if single_ibt else None,
           "id": request_id, "tid": current_user.tenant_id})
    _add_log(db, current_user.tenant_id, request_id, current_user, "提交需求",
             f"需求明确，进入美工生成（需求类型：{demand_type}）")
    db.commit()
    return {"success": True, "message": "已提交至「待生成」",
            "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}


@router.delete("/{request_id}")
async def delete_media_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(DELETE_PERM),
):
    """删除单据（软删，不可恢复）。任何阶段均可删除，拆单子单亦可。"""
    row = _load_row(db, current_user.tenant_id, request_id)

    db.execute(text("""
        UPDATE media_requests SET deleted_at = NOW(), updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {"id": request_id, "tid": current_user.tenant_id})
    _add_log(db, current_user.tenant_id, request_id, current_user, "删除单据",
             f"{current_user.nickname or current_user.username} 删除了「{row.stage}」阶段的单据")
    db.commit()
    return {"success": True, "message": "已删除"}


# ==================== 美工生成 ====================

@router.post("/{request_id}/generate")
async def generate_media_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(GEN_PERM),
):
    row = _load_row(db, current_user.tenant_id, request_id)
    if row.stage != "待生成":
        raise HTTPException(status_code=400, detail="只有「待生成」的单据可以触发生成")
    if (row.demand_type or "") in IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="图片类需求不走 AI 视频，请在 AI生图 完成后于本页直接上传成片")
    if row.gen_status == "生成中":
        raise HTTPException(status_code=400, detail="该单据正在生成中，请等待完成")

    prompt = (row.prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="请先填写/微调视频提示词")
    refs = [u for u in _json(row.ref_images, []) if u]
    if not refs:
        raise HTTPException(status_code=400, detail="请先上传参考图（1~9 张）")
    if len(refs) > 9:
        raise HTTPException(status_code=400, detail="参考图最多 9 张")

    duration = int(row.duration or 15)
    if duration not in DURATIONS:
        raise HTTPException(status_code=400, detail="视频时长仅支持 5 / 10 / 15 秒")
    ratio = row.ratio if row.ratio in RATIOS else "9:16"
    resolution = row.resolution if row.resolution in RESOLUTIONS else "0.5"

    items = _json(row.platform_items, [])
    market = SITE_MARKET.get((items[0].get("site") if items else "") or "", "US")

    try:
        images = await run_in_threadpool(_download_ref_images, refs)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # 原子占用生成状态：并发点击「生成」只有一个请求能拿到（其余返回 409），
    # 避免同一单据重复提交两次 AI 视频任务
    _claim_or_conflict(
        db,
        """
        UPDATE media_requests
        SET gen_status = '生成中', gen_kind = 'video', gen_task_id = NULL, gen_time = NOW(),
            media_url = NULL, media_urls = NULL, upload_status = NULL, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND stage = '待生成'
          AND (gen_status IS NULL OR gen_status NOT IN ('生成中', '排队中'))
        """,
        {"id": request_id, "tid": current_user.tenant_id},
        "该单据正在生成中或状态已变化，请刷新后重试",
    )
    db.commit()

    def _release_video_claim():
        try:
            db.execute(text("""
                UPDATE media_requests
                SET gen_status = NULL, gen_time = NULL, updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid
                  AND gen_status = '生成中' AND gen_kind = 'video' AND gen_task_id IS NULL
            """), {"id": request_id, "tid": current_user.tenant_id})
            db.commit()
        except Exception:
            db.rollback()

    from services.h3_video_service import submit_video_task, H3VideoError

    try:
        task = await run_in_threadpool(
            submit_video_task,
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            creator_name=current_user.nickname or current_user.username,
            title=f"{row.product_code or ''} {row.demand_type or ''}".strip()[:200] or "视频生成任务",
            prompt=prompt,
            images=images,
            duration=duration,
            resolution=resolution,
            ratio=ratio,
            model="minimax-h3",
            market=market,
            voiceover_language="自动",
            video_type=row.video_type or "口播带货",
            product_code=row.product_code or "",
            product_name=row.product_name or "",
        )
    except H3VideoError as e:
        _release_video_claim()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        _release_video_claim()
        logger.exception("媒体单据 %s 提交 AI 视频生成失败", request_id)
        raise HTTPException(status_code=500, detail=f"提交生成失败：{str(e)[:200]}")

    res = db.execute(text("""
        UPDATE media_requests
        SET gen_task_id = :task_id, gen_time = NOW(), updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
          AND gen_status = '生成中' AND gen_kind = 'video' AND gen_task_id IS NULL
    """), {"task_id": task.get("id"), "id": request_id, "tid": current_user.tenant_id})
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="生成状态已变化，请刷新后重试")
    _add_log(db, current_user.tenant_id, request_id, current_user, "提交生成",
             f"视频 · {duration}s · {ratio} · 分辨率档 {resolution}（AI 任务 #{task.get('id')}）")
    db.commit()
    return {"success": True, "message": "已提交 AI 生成，完成后自动进入「待确认」",
            "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}


# 图片需求类型 → AI 生图参数（main_types=主副图类型 / aplus_type=A+ 类型）
IMAGE_GEN_PARAMS: Dict[str, Dict[str, Any]] = {
    "白底图": {"main_types": ["white_background"]},
    "场景图（不带人物）": {"main_types": ["scene"]},
    "场景图（带人物）": {"main_types": ["scene_person"]},
    "特写图": {"main_types": ["closeup"]},
    "特写白底图": {"main_types": ["closeup_white"]},
    "卖点图": {"main_types": ["selling_point"]},
    "高级A+图": {"aplus_type": "aplus_advanced"},
    "普通A+图": {"aplus_type": "aplus_normal"},
    "手机A+图": {"aplus_type": "aplus_mobile"},
}


def _image_generate_options(demand_type: str, gen_options: Dict[str, Any]) -> Dict[str, Any]:
    """解析图片生图参数：A+ 版式 / 张数 / 无文字模式；非 A+ 保持默认 1 张。"""
    if not (IMAGE_GEN_PARAMS.get(demand_type) or {}).get("aplus_type"):
        return {"image_count": 1, "layout_keys": [], "brand_settings": None}
    layout_keys = [
        str(x).strip() for x in (gen_options.get("aplus_layout_ids") or []) if str(x).strip()
    ][:8]
    try:
        count = int(gen_options.get("aplus_image_count") or 1)
    except (TypeError, ValueError):
        count = 1
    # 选了版式时张数由版式数量决定（与 AI生图页一致）
    image_count = len(layout_keys) or max(1, min(4, count))
    text_mode = str(gen_options.get("aplus_text_mode") or "no_text").strip()
    brand_settings = {"text_mode": text_mode if text_mode in ("no_text", "with_text") else "no_text"}
    return {"image_count": image_count, "layout_keys": layout_keys, "brand_settings": brand_settings}


def _image_upload_style(row) -> str:
    """图片写入飞书图片表的「类型」：已有素材用 media_style，AI 生成按需求类型推导。"""
    style = (row.media_style or "").strip()
    if style in IMAGE_STYLES:
        return style
    demand_type = (row.demand_type or "").strip()
    if demand_type in ("高级A+图", "普通A+图", "手机A+图"):
        return "A+"
    if demand_type in ("白底图", "特写白底图"):
        return "主图"
    return "附图"


@router.post("/{request_id}/generate-image")
async def generate_media_image(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(GEN_PERM),
):
    """图片类需求：待生成页直接调用 AI 生图（复用 AI生图 服务，Qwen Image 2.1）。

    参考图 + 需求描述（作商品信息）+ 行内提示词（作附加提示词），
    按需求类型映射生图类型，1:1 比例生成 1 张；
    提交后单据进入「生成中」，完成后由 _sync_generation 自动流转「待确认」。
    """
    row = _load_row(db, current_user.tenant_id, request_id)
    demand_type = (row.demand_type or "").strip()
    if row.stage != "待生成":
        raise HTTPException(status_code=400, detail="只有「待生成」的单据可以生图")
    if demand_type not in IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="仅图片类需求支持在任务中心直接生图")
    if (row.gen_status or "") in ("生成中", "排队中"):
        raise HTTPException(status_code=400, detail="该单据正在生图/排队中，请等待完成")
    gen_params = IMAGE_GEN_PARAMS.get(demand_type)
    if not gen_params:
        raise HTTPException(status_code=400, detail=f"需求类型 {demand_type} 暂不支持生图")

    # A+ 生图参数：版式（每种版式一张）、张数、无文字模式；主副图沿用默认 1 张
    gen_options = _json(row.gen_options, {})
    is_aplus = bool(gen_params.get("aplus_type"))
    gen_kwargs = _image_generate_options(demand_type, gen_options)
    image_count = int(gen_kwargs["image_count"])
    layout_keys = gen_kwargs["layout_keys"]
    brand_settings = gen_kwargs["brand_settings"]

    refs = [u for u in _json(row.ref_images, []) if u]
    if not refs:
        raise HTTPException(status_code=400, detail="请先上传/选择参考图（1~8 张），再提交生图")

    try:
        images = await run_in_threadpool(_download_ref_images, refs, 8, 30)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # 原子占用生成状态：并发点击「生成」只有一个请求能提交 AI 生图任务
    _claim_or_conflict(
        db,
        """
        UPDATE media_requests
        SET gen_status = '生成中', gen_task_id = NULL, gen_kind = 'image', gen_user_id = :uid,
            gen_time = NOW(), media_url = NULL, media_urls = NULL, upload_status = NULL, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND stage = '待生成'
          AND (gen_status IS NULL OR gen_status NOT IN ('生成中', '排队中'))
        """,
        {"uid": current_user.id, "id": request_id, "tid": current_user.tenant_id},
        "该单据正在生图或排队中，请勿重复提交",
    )
    db.commit()

    def _release_image_claim():
        try:
            db.execute(text("""
                UPDATE media_requests
                SET gen_status = NULL, gen_time = NULL, updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid
                  AND gen_status = '生成中' AND gen_kind = 'image' AND gen_task_id IS NULL
            """), {"id": request_id, "tid": current_user.tenant_id})
            db.commit()
        except Exception:
            db.rollback()

    from services.ai_image_service import submit_image_task, AIImageError, AIImageBusyError

    def _queue_row():
        """并发冲突（同一美工已有生图任务在跑）：转入排队，前面完成由 _sync_generation 自动提交。"""
        db.execute(text("""
            UPDATE media_requests
            SET gen_status = '排队中', gen_task_id = NULL, gen_kind = 'image', gen_user_id = :uid,
                gen_time = NOW(), media_url = NULL, media_urls = NULL, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid
        """), {"uid": current_user.id, "id": request_id, "tid": current_user.tenant_id})
        _add_log(db, current_user.tenant_id, request_id, current_user, "排队等待",
                 f"{demand_type} 已加入生图队列，前面的生图完成后自动提交")

    try:
        try:
            task = await run_in_threadpool(
                submit_image_task,
                tenant_id=current_user.tenant_id,
                user_id=current_user.id,
                creator_name=(current_user.nickname or current_user.username) or "",
                title=f"{row.product_code or ''} {demand_type}".strip()[:200] or "商品套图",
                product_info=(row.description or "").strip()[:5000],
                prompt=(row.prompt or "").strip()[:2000],
                images=images,
                product_code=row.product_code or "",
                product_name=row.product_name or "",
                provider="local",
                **gen_params,
                **gen_kwargs,
            )
        except AIImageBusyError:
            _queue_row()
            db.commit()
            return {"success": True, "message": "已有生图任务在进行，本单已加入排队，完成后自动提交",
                    "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}
    except AIImageError as e:
        _release_image_claim()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        _release_image_claim()
        logger.exception("媒体单据 %s 提交 AI 生图失败", request_id)
        raise HTTPException(status_code=500, detail=f"提交生图失败：{str(e)[:200]}")

    res = db.execute(text("""
        UPDATE media_requests
        SET gen_task_id = :task_id, gen_time = NOW(), updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
          AND gen_status = '生成中' AND gen_kind = 'image' AND gen_task_id IS NULL
    """), {"task_id": task.get("id"), "id": request_id, "tid": current_user.tenant_id})
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="生图状态已变化，请刷新后重试")
    log_note = f"{demand_type} · 1:1 · {image_count} 张"
    if is_aplus:
        log_note += f" · 版式 {len(layout_keys)} 个" if layout_keys else " · 随机版式"
        log_note += " · 无文字" if (brand_settings or {}).get("text_mode") != "with_text" else " · 含文字"
    _add_log(db, current_user.tenant_id, request_id, current_user, "提交生图",
             f"{log_note}（AI生图任务 #{task.get('id')}）")
    db.commit()
    return {"success": True, "message": "已提交 AI 生图，完成后自动进入「待确认」",
            "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}


@router.post("/{request_id}/generate-plan")
async def generate_media_plan(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(GEN_PERM),
):
    """待生成页「AI 生成方案」：按参考图 + 需求描述只生成 1 套方案，并回填提示词。"""
    row = _load_row(db, current_user.tenant_id, request_id)
    if row.stage != "待生成":
        raise HTTPException(status_code=400, detail="只有「待生成」的单据可以生成方案")
    if (row.demand_type or "") in IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="图片类需求不需要视频方案，请上传成片")

    refs = [u for u in _json(row.ref_images, []) if u]
    if not refs:
        raise HTTPException(status_code=400, detail="请先选择/上传参考图（1~9 张）")
    if len(refs) > 9:
        raise HTTPException(status_code=400, detail="参考图最多 9 张")

    duration = int(row.duration or 15)
    if duration not in DURATIONS:
        raise HTTPException(status_code=400, detail="视频时长仅支持 5 / 10 / 15 秒")
    ratio = row.ratio if row.ratio in RATIOS else "9:16"

    items = _json(row.platform_items, [])
    site = (items[0].get("site") if items else "") or ""
    market_label = SITE_MARKET_LABEL.get(site, "美国")
    language = SITE_LANGUAGE.get(site, "英语")
    video_type = row.video_type or "口播带货"

    try:
        images = await run_in_threadpool(_download_ref_images, refs)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    from services.ai_creation_service import (
        generate_single_video_plan_from_bytes,
        AIAnalysisError,
    )

    try:
        result = await generate_single_video_plan_from_bytes(
            images,
            duration=duration,
            target_market=market_label,
            voiceover_language="自动",
            aspect_ratio=ratio,
            product_name=row.product_name or "",
            demand_description=(row.description or "").strip(),
            video_type=video_type,
        )
    except AIAnalysisError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("媒体单据 %s 生成方案失败", request_id)
        raise HTTPException(status_code=500, detail=f"生成方案失败：{str(e)[:200]}")

    concept = result.get("concept") or {}
    plan = {
        "concept_title": concept.get("concept_title") or "视频方案",
        "marketing_goal": concept.get("marketing_goal") or "",
        "story": concept.get("story") or "",
        "character": concept.get("character") or "",
        "environment": concept.get("environment") or "",
        "music": concept.get("music") or "",
        "storyboard": concept.get("storyboard") or [],
        "video_type": video_type,
        "duration": duration,
        "ratio": ratio,
        "language": language,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "product": result.get("product") or {},
    }
    prompt = _format_plan_prompt(plan, video_type)
    if not prompt.strip():
        raise HTTPException(status_code=400, detail="AI 未返回有效分镜，请调整参考图后重试")

    db.execute(text("""
        UPDATE media_requests
        SET prompt = :prompt, plan = :plan, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {"prompt": prompt, "plan": _dumps(plan), "id": request_id, "tid": current_user.tenant_id})
    _add_log(db, current_user.tenant_id, request_id, current_user, "生成方案",
             f"{plan['concept_title']} · {duration}s · {ratio}")
    db.commit()

    return {
        "success": True,
        "message": "已生成 1 套视频方案，并回填提示词",
        "data": {"prompt": prompt, "plan": plan},
    }


# ==================== 图片类需求：待生成页直接上传成片 ====================

class UploadMediaBody(BaseModel):
    media_url: str


class WorkbenchAssetItem(BaseModel):
    """工作台回调携带的产出资产（V1.1 §6.6 归集）"""
    task_client_id: str  # 来源 ai_studio_tasks.client_id
    asset_client_key: str  # 图片资产 ai_studio_assets.client_key
    source_type: str = "generated"  # generated/edited/uploaded


class WorkbenchCallbackBody(BaseModel):
    """图片工作台自动编排回写参数（V1.1 P2/P3）"""
    event: str  # start=开始生成 / complete=全部完成 / fail=失败
    media_urls: Optional[List[str]] = None
    assets: Optional[List[WorkbenchAssetItem]] = None


# 资产来源白名单（media_request_assets.source_type）
ASSET_SOURCE_TYPES = {"generated", "edited", "uploaded"}


def _collect_workbench_assets(db: Session, tenant_id: int, request_id: int,
                              items: Optional[List[WorkbenchAssetItem]], user_id: int) -> int:
    """把工作台产出的图片资产归集到提报单（V1.1 §6.6 / P3）。

    - 来源任务必须已关联当前单据（ai_studio_tasks.media_request_id = request_id），
      否则跳过——防止把其他单据/独立使用工作台产出的图串进来。
    - 槽位从任务 payload.category.amazonSlot 解析（编排提交生图时已随任务落库）。
    - 幂等：唯一键 (tenant, request, asset, source_type) 命中即跳过，
      重复回调/前端刷新不会重复登记。
    - 初次归集 version_no=1；编辑/替换版本由编辑与上传链路递增。
    """
    if not items:
        return 0
    added = 0
    for item in items:
        task_client_id = (item.task_client_id or "").strip()
        asset_client_key = (item.asset_client_key or "").strip()
        source_type = (item.source_type or "generated").strip().lower()
        if not task_client_id or not asset_client_key or source_type not in ASSET_SOURCE_TYPES:
            continue
        task = db.query(AIStudioTask).filter(
            AIStudioTask.tenant_id == tenant_id,
            AIStudioTask.client_id == task_client_id,
            AIStudioTask.media_request_id == request_id,
        ).first()
        if task is None:
            continue
        asset = db.query(AIStudioAsset).filter(
            AIStudioAsset.tenant_id == tenant_id,
            AIStudioAsset.client_key == asset_client_key,
            AIStudioAsset.deleted_at.is_(None),
        ).first()
        if asset is None:
            continue
        dup = db.execute(text("""
            SELECT id FROM media_request_assets
            WHERE tenant_id = :tid AND request_id = :rid AND asset_id = :aid AND source_type = :stype
        """), {"tid": tenant_id, "rid": request_id, "aid": asset.id, "stype": source_type}).first()
        if dup:
            continue
        slot: Optional[str] = None
        try:
            payload = json.loads(task.payload or "{}")
            slot = ((payload.get("category") or {}).get("amazonSlot") or "").strip() or None
        except Exception:
            slot = None
        db.execute(text("""
            INSERT INTO media_request_assets
                (tenant_id, request_id, asset_id, asset_client_key, source_task_id,
                 source_type, source_slot, parent_asset_id, version_no, created_by)
            VALUES (:tid, :rid, :aid, :akey, :stid, :stype, :slot, NULL, 1, :uid)
        """), {
            "tid": tenant_id, "rid": request_id, "aid": asset.id, "akey": asset_client_key,
            "stid": task.id, "stype": source_type, "slot": slot, "uid": user_id,
        })
        added += 1
    return added


@router.post("/{request_id}/workbench-callback")
async def workbench_callback(
    request_id: int,
    body: WorkbenchCallbackBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """图片工作台自动编排的状态回写（新版图片业务线专用）。

    start：工作台载入单据上下文开始自动策划/生图 → gen_status=生成中
           （登记 gen_user_id，防止他人重复发起）；
    complete：全部生图完成，成片地址写入 media_urls 并直接流转「待确认」，
           由运营在「待确认」一次审批；绝不写 products 图集；
    fail：策划或生成失败 → gen_status=失败，单据留在「待生成」可重新点生成。

    仅 image_business_type 非空且 stage=待生成 的单据可回调；
    旧 AI 生图链路（ai_image_tasks / generate-image）不受影响。
    """
    row = _load_row(db, current_user.tenant_id, request_id)
    if not (row.image_business_type or "").strip():
        raise HTTPException(status_code=400, detail="仅新版图片业务线（Listing/普通A+）单据支持工作台回调")
    if row.stage != "待生成":
        raise HTTPException(status_code=400, detail=f"单据当前状态为「{row.stage}」，仅「待生成」可回调")

    event = (body.event or "").strip().lower()
    if event == "start":
        if row.gen_status == "生成中" and (row.gen_user_id or 0) not in (0, current_user.id):
            raise HTTPException(status_code=409, detail="该单据正在由其他用户生成，请勿重复发起")
        # 同一用户重复 start 幂等：已是生成中则直接返回，不重置 gen_time/media_urls、不重复记日志
        if row.gen_status == "生成中" and (row.gen_user_id or 0) == current_user.id:
            return {"success": True, "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}
        claimed = db.execute(text("""
            UPDATE media_requests
            SET gen_status = '生成中', gen_kind = 'image', gen_user_id = :uid,
                gen_time = NOW(), media_url = NULL, media_urls = NULL, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待生成'
              AND (gen_status IS NULL OR gen_status <> '生成中' OR COALESCE(gen_user_id, 0) = 0)
        """), {"uid": current_user.id, "id": request_id, "tid": current_user.tenant_id})
        if claimed.rowcount != 1:
            db.rollback()
            fresh = _load_row(db, current_user.tenant_id, request_id)
            if fresh.stage != "待生成":
                raise HTTPException(status_code=409, detail=f"单据当前状态为「{fresh.stage}」，仅「待生成」可回调")
            if fresh.gen_status == "生成中" and (fresh.gen_user_id or 0) == current_user.id:
                return {"success": True, "data": _serialize(fresh)}
            raise HTTPException(status_code=409, detail="该单据正在由其他用户生成，请勿重复发起")
        _add_log(db, current_user.tenant_id, request_id, current_user, "工作台开始生成",
                 "图片工作台已载入单据上下文，开始自动策划与生图")
    elif event == "complete":
        if row.gen_status == "生成中" and (row.gen_user_id or 0) not in (0, current_user.id):
            raise HTTPException(status_code=409, detail="该单据正在由其他用户生成，无权回写成片")
        urls = [u.strip() for u in (body.media_urls or []) if u and u.strip()]
        if not urls:
            raise HTTPException(status_code=400, detail="成片地址不能为空")
        claimed = db.execute(text("""
            UPDATE media_requests
            SET stage = '待确认', media_url = :url, media_urls = :urls,
                gen_status = NULL, gen_time = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待生成'
              AND (gen_status IS NULL OR gen_status <> '生成中'
                   OR COALESCE(gen_user_id, 0) IN (0, :uid))
        """), {"url": urls[0], "urls": _dumps(urls), "uid": current_user.id,
               "id": request_id, "tid": current_user.tenant_id})
        if claimed.rowcount != 1:
            db.rollback()
            fresh = _load_row(db, current_user.tenant_id, request_id)
            if fresh.stage == "待确认":
                return {"success": True, "data": _serialize(fresh)}
            raise HTTPException(status_code=409, detail="单据状态已变化，请刷新后重试")
        _collect_workbench_assets(db, current_user.tenant_id, request_id, body.assets, current_user.id)
        _add_log(db, current_user.tenant_id, request_id, current_user, "工作台生成完成",
                 f"工作台自动生成 {len(urls)} 张成片，进入「待确认」审核")
    elif event == "fail":
        if row.gen_status == "生成中" and (row.gen_user_id or 0) not in (0, current_user.id):
            raise HTTPException(status_code=409, detail="该单据正在由其他用户生成，无权标记失败")
        claimed = db.execute(text("""
            UPDATE media_requests
            SET gen_status = '失败', gen_time = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待生成'
              AND (gen_status IS NULL OR gen_status <> '生成中'
                   OR COALESCE(gen_user_id, 0) IN (0, :uid))
              AND (gen_status IS NULL OR gen_status <> '失败')
        """), {"uid": current_user.id, "id": request_id, "tid": current_user.tenant_id})
        if claimed.rowcount != 1:
            db.rollback()
            fresh = _load_row(db, current_user.tenant_id, request_id)
            if fresh.gen_status == "失败":
                return {"success": True, "data": _serialize(fresh)}
            raise HTTPException(status_code=409, detail="单据状态已变化，请刷新后重试")
        _add_log(db, current_user.tenant_id, request_id, current_user, "工作台生成失败",
                 "工作台自动策划/生成失败，单据留在「待生成」，可重新点生成")
    else:
        raise HTTPException(status_code=400, detail="event 只支持 start / complete / fail")

    db.commit()
    return {"success": True, "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}


# ==================== 提报单图片资产（V1.1 P3：归集列表 / 本地上传） ====================

def _require_image_business_row(db: Session, tenant_id: int, request_id: int):
    """资产接口共用的单据校验：存在 + 同租户 + 新版图片业务线。"""
    row = _load_row(db, tenant_id, request_id)
    if not (row.image_business_type or "").strip():
        raise HTTPException(status_code=400, detail="仅新版图片业务线（Listing/普通A+）单据支持图片资产管理")
    return row


def _serialize_request_asset(r) -> Dict[str, Any]:
    return {
        "id": r["id"],  # media_request_assets.id（父子版本关系引用它）
        "asset_id": r["asset_id"],
        "client_key": r["asset_client_key"],
        "source_task_id": r["source_task_id"],
        "task_client_id": r["task_client_id"],
        "task_status": r["task_status"],
        "source_type": r["source_type"],
        "source_slot": r["source_slot"],
        "parent_asset_id": r["parent_asset_id"],
        "version_no": r["version_no"],
        "created_by": r["created_by"],
        "created_at": _fmt(r["created_at"]),
        "url": r["url"],
        "thumb_url": r["thumb_url"],
        "width": r["width"],
        "height": r["height"],
        "mime": r["mime"],
        # 当前被选中的最终角色（如 MAIN/SIZE/BRAND_BANNER；同一资产不会承担多个最终角色）
        "final_roles": [s for s in (r["final_roles"] or "").split(",") if s],
        # 资产本体被软删（孤儿清理）时保留归集行但标记不可用，前端显示占位
        "available": bool(r["url"]) and r["asset_deleted"] is None,
    }


_ASSET_SELECT = """
    SELECT mra.id, mra.asset_id, mra.asset_client_key, mra.source_task_id, mra.source_type,
           mra.source_slot, mra.parent_asset_id, mra.version_no, mra.created_by, mra.created_at,
           a.url, a.thumb_url, a.width, a.height, a.mime,
           a.deleted_at AS asset_deleted,
           t.client_id AS task_client_id, t.status AS task_status,
           (SELECT GROUP_CONCAT(x.role_code) FROM media_request_final_images x
             WHERE x.tenant_id = mra.tenant_id AND x.request_id = mra.request_id
               AND x.asset_id = mra.asset_id AND x.is_current = 1) AS final_roles
    FROM media_request_assets mra
    LEFT JOIN ai_studio_assets a ON a.id = mra.asset_id
    LEFT JOIN ai_studio_tasks t ON t.id = mra.source_task_id
"""


@router.get("/{request_id}/assets")
def list_media_request_assets(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(READ_PERM),
):
    """提报单图片资产列表（生成/编辑/上传全部历史，含版本与父子关系）。

    被拒绝、被替换的图片不删除；资产本体被孤儿清理软删时保留行并标记 available=false。
    """
    _require_image_business_row(db, current_user.tenant_id, request_id)
    rows = db.execute(text(_ASSET_SELECT + """
        WHERE mra.tenant_id = :tid AND mra.request_id = :rid
        ORDER BY mra.source_slot, mra.version_no, mra.id
    """), {"tid": current_user.tenant_id, "rid": request_id}).mappings().fetchall()
    items = [_serialize_request_asset(r) for r in rows]
    return {"items": items, "count": len(items)}


UPLOAD_IMAGE_MIMES = {"image/png", "image/jpeg", "image/jpg", "image/webp"}


@router.post("/{request_id}/assets/upload")
async def upload_media_request_asset(
    request_id: int,
    file: UploadFile = File(...),
    source_slot: Optional[str] = Form(None),
    parent_asset_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(REPORT_PERM),
):
    """本地上传图片进入提报单资产（V1.1 §7.3）。

    - 转 TOS 存储、登记 ai_studio_assets（内容哈希幂等，同一张图重复上传复用资产）；
    - source_type=uploaded；可选 parent_asset_id 指定替换来源（新版本，旧记录保留）；
    - source_slot 可指定槽位（替换时不传则继承父资产槽位）。
    """
    row = _require_image_business_row(db, current_user.tenant_id, request_id)
    if row.stage not in ("待生成", "待确认"):
        raise HTTPException(status_code=400,
                            detail=f"单据当前状态为「{row.stage}」，仅「待生成/待确认」可上传图片")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="图片内容为空")
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="单张图片不能超过 20MB")
    mime = (file.content_type or "").lower().split(";")[0]
    if mime not in UPLOAD_IMAGE_MIMES:
        raise HTTPException(status_code=400, detail="仅支持 PNG / JPEG / WebP 图片")

    client_key = hashlib.sha256(data).hexdigest()
    try:
        asset = ai_studio_service.upsert_asset(
            db, current_user, client_key=client_key, data=data,
            filename=file.filename or "image.png", source="upload", mime=mime,
        )
    except ai_studio_service.AIStudioError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001 TOS 故障单独提示
        logger.error("[媒体任务中心] 本地图片转存失败: %s", e)
        raise HTTPException(status_code=502, detail=f"图片转存失败：{e}")

    asset_row = db.query(AIStudioAsset).filter(
        AIStudioAsset.tenant_id == current_user.tenant_id,
        AIStudioAsset.user_id == current_user.id,
        AIStudioAsset.client_key == client_key,
    ).first()

    # 幂等：同一张图重复上传到同一单据，直接返回既有归集行
    dup = db.execute(text("""
        SELECT id FROM media_request_assets
        WHERE tenant_id = :tid AND request_id = :rid AND asset_id = :aid AND source_type = 'uploaded'
    """), {"tid": current_user.tenant_id, "rid": request_id, "aid": asset_row.id}).first()

    parent = None
    if parent_asset_id:
        parent = db.execute(text("""
            SELECT id, source_slot, version_no FROM media_request_assets
            WHERE tenant_id = :tid AND request_id = :rid AND id = :pid
        """), {"tid": current_user.tenant_id, "rid": request_id, "pid": parent_asset_id}).mappings().first()
        if parent is None:
            raise HTTPException(status_code=400, detail="替换来源资产不属于当前提报单")

    if dup is None:
        slot = ((source_slot or "").strip() or (parent["source_slot"] if parent else None)) or None
        version_no = (parent["version_no"] + 1) if parent else 1
        db.execute(text("""
            INSERT INTO media_request_assets
                (tenant_id, request_id, asset_id, asset_client_key, source_task_id,
                 source_type, source_slot, parent_asset_id, version_no, created_by)
            VALUES (:tid, :rid, :aid, :akey, NULL, 'uploaded', :slot, :parent, :vno, :uid)
        """), {
            "tid": current_user.tenant_id, "rid": request_id, "aid": asset_row.id,
            "akey": client_key, "slot": slot, "parent": parent["id"] if parent else None,
            "vno": version_no, "uid": current_user.id,
        })
        _add_log(db, current_user.tenant_id, request_id, current_user, "上传本地图",
                 f"本地上传图片进入资产列表（槽位 {slot or '未指定'}，版本 v{version_no}）")
        db.commit()
    else:
        db.rollback()  # upsert_asset 内部已 commit；无新增时回滚本事务残余

    fresh = db.execute(text(_ASSET_SELECT + """
        WHERE mra.tenant_id = :tid AND mra.request_id = :rid AND mra.asset_id = :aid AND mra.source_type = 'uploaded'
        ORDER BY mra.id DESC LIMIT 1
    """), {"tid": current_user.tenant_id, "rid": request_id, "aid": asset_row.id}).mappings().first()
    return {"success": True, "data": _serialize_request_asset(fresh)}


@router.delete("/{request_id}/assets/{asset_row_id}")
async def remove_uploaded_request_asset(
    request_id: int,
    asset_row_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(REPORT_PERM),
):
    """从单据资产中移除本地上传的图片（V1.1 补充）。

    - 仅 source_type=uploaded 可移除（生成/编辑归集资产不可删）；
    - 仅「待生成/待确认」阶段可移除（与上传阶段限制一致）；
    - 删除归集行，同时取消该资产在当前单据的最终角色/待上传池当前选择；
    - 不删除工作台资产本体（ai_studio_assets）——可能被其他任务引用。
    """
    row = _require_image_business_row(db, current_user.tenant_id, request_id)
    if row.stage not in ("待生成", "待确认"):
        raise HTTPException(status_code=400,
                            detail=f"单据当前状态为「{row.stage}」，仅「待生成/待确认」可移除资产")
    hit = db.execute(text("""
        SELECT id, asset_id, source_type, source_slot FROM media_request_assets
        WHERE tenant_id = :tid AND request_id = :rid AND id = :aid
    """), {"tid": current_user.tenant_id, "rid": request_id, "aid": asset_row_id}).mappings().first()
    if hit is None:
        raise HTTPException(status_code=404, detail="资产记录不存在或不属于当前提报单")
    if hit["source_type"] != "uploaded":
        raise HTTPException(status_code=400, detail="仅本地上传的图片支持从资产中移除")
    db.execute(text("DELETE FROM media_request_assets WHERE id = :id"), {"id": hit["id"]})
    db.execute(text("""
        UPDATE media_request_final_images SET is_current = 0
        WHERE tenant_id = :tid AND request_id = :rid AND asset_id = :aid AND is_current = 1
    """), {"tid": current_user.tenant_id, "rid": request_id, "aid": hit["asset_id"]})
    _add_log(db, current_user.tenant_id, request_id, current_user, "移除资产",
             f"移除本地上传图片（槽位 {hit['source_slot'] or '未指定'}）")
    db.commit()
    return {"success": True, "message": "已移除该上传图片"}


# ==================== 最终图片角色确认（V1.1 P4：§8.3 / 8.4 / 8.5 / 8.6） ====================

# 图片业务线允许的最终角色（按 image_business_type 白名单）
# UPLOAD=待上传池（多选 toggle）：Listing 主图+尺寸图+待上传 ≥7 张（池≥5）；
# 普通 A+ 品牌横幅+待上传 A+ 图 ≥5 张（池≥4）才允许 confirm 通过
FINAL_ROLE_BY_IBT = {
    "listing": {"MAIN", "SIZE", "UPLOAD"},
    "aplus_standard": {"BRAND_BANNER", "UPLOAD"},
}


class FinalImageBody(BaseModel):
    """保存最终图片角色选择参数"""
    role_code: str  # MAIN / SIZE / BRAND_BANNER
    asset_id: int  # 被选中的资产 ai_studio_assets.id


def _current_final_roles(db: Session, tenant_id: int, request_id: int) -> Dict[str, Dict[str, Any]]:
    """当前有效（is_current=1）的最终角色 → {role: 行}"""
    rows = db.execute(text("""
        SELECT id, role_code, asset_id, source_slot, selected_at
        FROM media_request_final_images
        WHERE tenant_id = :tid AND request_id = :rid AND is_current = 1
    """), {"tid": tenant_id, "rid": request_id}).mappings().fetchall()
    return {r["role_code"]: dict(r) for r in rows}


def _validate_final_roles_for_confirm(db: Session, tenant_id: int, request_id: int, row_ibt: str) -> None:
    """confirm 通过前的最终角色校验（§8.5）：缺角色 / MAIN=SIZE / 资产不属于本单一律 400。

    Listing 追加（V1.1 补充）：待上传池（UPLOAD）至少 5 张——主图 + 尺寸图 + 待上传合计至少 7 张。
    """
    current = _current_final_roles(db, tenant_id, request_id)
    if row_ibt == "listing":
        if "MAIN" not in current:
            raise HTTPException(status_code=400, detail="Listing 最终确认前必须先选择 MAIN 主图")
        if "SIZE" not in current:
            raise HTTPException(status_code=400, detail="Listing 最终确认前必须先选择 SIZE 尺寸图")
        if current["MAIN"]["asset_id"] == current["SIZE"]["asset_id"]:
            raise HTTPException(status_code=400, detail="MAIN 与 SIZE 不能是同一张图片，请重新选择")
        # 待上传池：至少 5 张（不含已承担 MAIN/SIZE 的资产）
        upload_rows = db.execute(text("""
            SELECT asset_id FROM media_request_final_images
            WHERE tenant_id = :tid AND request_id = :rid AND role_code = 'UPLOAD' AND is_current = 1
        """), {"tid": tenant_id, "rid": request_id}).fetchall()
        upload_ids = [r.asset_id for r in upload_rows]
        if len(upload_ids) < 5:
            raise HTTPException(status_code=400, detail=(
                f"待上传图片还需从资产中选定 {5 - len(upload_ids)} 张："
                "主图 + 尺寸图 + 待上传合计至少 7 张才允许通过"))
        if set(upload_ids) & {current["MAIN"]["asset_id"], current["SIZE"]["asset_id"]}:
            raise HTTPException(status_code=400,
                                detail="待上传图片不能与主图/尺寸图重复，请重新选择")
    elif row_ibt == "aplus_standard":
        if "BRAND_BANNER" not in current:
            raise HTTPException(status_code=400, detail="普通 A+ 最终确认前必须先选择 BRAND_BANNER 横幅图")
        # A+ 待上传池：至少 4 张 A+ 图（品牌横幅 + 待上传合计 ≥5 张）
        upload_rows = db.execute(text("""
            SELECT asset_id FROM media_request_final_images
            WHERE tenant_id = :tid AND request_id = :rid AND role_code = 'UPLOAD' AND is_current = 1
        """), {"tid": tenant_id, "rid": request_id}).fetchall()
        upload_ids = [r.asset_id for r in upload_rows]
        if len(upload_ids) < 4:
            raise HTTPException(status_code=400, detail=(
                f"待上传 A+ 图片还需从资产中选定 {4 - len(upload_ids)} 张："
                "品牌横幅 + 待上传 A+ 图合计至少 5 张才允许通过"))
        if set(upload_ids) & {current["BRAND_BANNER"]["asset_id"]}:
            raise HTTPException(status_code=400,
                                detail="待上传图片不能与品牌横幅重复，请重新选择")
    # 所选资产必须仍属于当前提报单（防止单据被退回重建资产后残留失效选择；含待上传池全部行）
    all_current = db.execute(text("""
        SELECT role_code, asset_id FROM media_request_final_images
        WHERE tenant_id = :tid AND request_id = :rid AND is_current = 1
    """), {"tid": tenant_id, "rid": request_id}).fetchall()
    for r in all_current:
        hit = db.execute(text("""
            SELECT id FROM media_request_assets
            WHERE tenant_id = :tid AND request_id = :rid AND asset_id = :aid
        """), {"tid": tenant_id, "rid": request_id, "aid": r.asset_id}).first()
        if hit is None:
            raise HTTPException(status_code=400,
                                detail=f"角色 {r.role_code} 选中的图片不属于当前提报单，请重新选择")


@router.post("/{request_id}/final-images")
def save_final_image(
    request_id: int,
    body: FinalImageBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(APPROVE_PERM),
):
    """保存最终图片角色选择（§8.3 / 8.4 / 8.6）。

    - 角色白名单按业务类型：Listing 仅 MAIN/SIZE，普通 A+ 仅 BRAND_BANNER；
    - 可选图片来自当前单据资产列表（生成/编辑/上传均可）；
    - Listing 的 MAIN 与 SIZE 不能是同一资产（保存时即校验，含既有当前选择）；
    - 同角色旧当前记录置 is_current=0 保留历史，事务内完成，不覆盖历史选择。
    阶段限制：待确认（运营最终确认前选择与更换）。
    """
    row = _require_image_business_row(db, current_user.tenant_id, request_id)
    if row.stage not in ("待确认",):
        raise HTTPException(status_code=400,
                            detail=f"单据当前状态为「{row.stage}」，仅「待确认」可设置最终图片")
    row_ibt = (row.image_business_type or "").strip().lower()
    role = (body.role_code or "").strip().upper()
    if role not in FINAL_ROLE_BY_IBT.get(row_ibt, set()):
        allowed = "、".join(sorted(FINAL_ROLE_BY_IBT.get(row_ibt, set())))
        raise HTTPException(status_code=400, detail=f"该业务类型最终角色仅支持：{allowed}")

    hit = db.execute(text("""
        SELECT id, source_slot FROM media_request_assets
        WHERE tenant_id = :tid AND request_id = :rid AND asset_id = :aid
        ORDER BY id DESC LIMIT 1
    """), {"tid": current_user.tenant_id, "rid": request_id, "aid": body.asset_id}).mappings().first()
    if hit is None:
        raise HTTPException(status_code=400, detail="所选图片不属于当前提报单的资产列表")

    # MAIN / SIZE / BRAND_BANNER / UPLOAD 多向互斥：同一资产不能同时承担多个角色（§8.3/8.5）
    if role in ("MAIN", "SIZE", "BRAND_BANNER", "UPLOAD"):
        for other in ("MAIN", "SIZE", "BRAND_BANNER", "UPLOAD"):
            if other == role:
                continue
            dup = db.execute(text("""
                SELECT id FROM media_request_final_images
                WHERE tenant_id = :tid AND request_id = :rid
                  AND role_code = :other AND asset_id = :aid AND is_current = 1
            """), {"tid": current_user.tenant_id, "rid": request_id,
                   "other": other, "aid": body.asset_id}).first()
            if dup:
                raise HTTPException(status_code=400,
                                    detail=f"该图片已被选为 {other}，同一张图片不能承担多个角色")

    # UPLOAD（待上传池）为多选 toggle：已选则取消（is_current=0），未选则追加一行；
    # 不重置同角色其他选择——与 MAIN/SIZE 的「同角色替换」语义不同
    if role == "UPLOAD":
        existing = db.execute(text("""
            SELECT id FROM media_request_final_images
            WHERE tenant_id = :tid AND request_id = :rid
              AND role_code = 'UPLOAD' AND asset_id = :aid AND is_current = 1
        """), {"tid": current_user.tenant_id, "rid": request_id, "aid": body.asset_id}).mappings().first()
        if existing:
            db.execute(text("UPDATE media_request_final_images SET is_current = 0 WHERE id = :id"),
                       {"id": existing["id"]})
            _add_log(db, current_user.tenant_id, request_id, current_user, "待上传池更新",
                     f"将图片（槽位 {hit['source_slot'] or '未指定'}）移出待上传池")
            db.commit()
            return {"success": True, "data": {"action": "removed", "role_code": "UPLOAD",
                                              "asset_id": body.asset_id}}
        db.execute(text("""
            INSERT INTO media_request_final_images
                (tenant_id, request_id, role_code, asset_id, source_slot, is_current, selected_by, selected_at)
            VALUES (:tid, :rid, 'UPLOAD', :aid, :slot, 1, :uid, NOW())
        """), {"tid": current_user.tenant_id, "rid": request_id,
               "aid": body.asset_id, "slot": hit["source_slot"], "uid": current_user.id})
        _add_log(db, current_user.tenant_id, request_id, current_user, "待上传池更新",
                 f"将图片（槽位 {hit['source_slot'] or '未指定'}）加入待上传池")
        db.commit()
        return {"success": True, "data": {"action": "added", "role_code": "UPLOAD",
                                          "asset_id": body.asset_id}}

    # 事务：同角色旧当前记录置 0（保留历史）→ 插入新当前记录
    db.execute(text("""
        UPDATE media_request_final_images
        SET is_current = 0
        WHERE tenant_id = :tid AND request_id = :rid AND role_code = :role AND is_current = 1
    """), {"tid": current_user.tenant_id, "rid": request_id, "role": role})
    db.execute(text("""
        INSERT INTO media_request_final_images
            (tenant_id, request_id, role_code, asset_id, source_slot, is_current, selected_by, selected_at)
        VALUES (:tid, :rid, :role, :aid, :slot, 1, :uid, NOW())
    """), {"tid": current_user.tenant_id, "rid": request_id, "role": role,
           "aid": body.asset_id, "slot": hit["source_slot"], "uid": current_user.id})
    _add_log(db, current_user.tenant_id, request_id, current_user, "最终图片选择",
             f"将图片（槽位 {hit['source_slot'] or '未指定'}）选为最终角色 {role}")
    db.commit()
    cur = db.execute(text("""
        SELECT id, role_code, asset_id, source_slot, is_current, selected_at
        FROM media_request_final_images
        WHERE tenant_id = :tid AND request_id = :rid AND role_code = :role AND is_current = 1
        ORDER BY id DESC LIMIT 1
    """), {"tid": current_user.tenant_id, "rid": request_id, "role": role}).mappings().first()
    return {"success": True, "data": {
        "id": cur["id"], "role_code": cur["role_code"], "asset_id": cur["asset_id"],
        "source_slot": cur["source_slot"], "is_current": bool(cur["is_current"]),
        "selected_at": _fmt(cur["selected_at"]),
    }}


@router.get("/{request_id}/final-images")
def list_final_images(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(READ_PERM),
):
    """最终图片角色选择历史：当前有效（is_current=1）在前，替换历史保留可追溯。"""
    _require_image_business_row(db, current_user.tenant_id, request_id)
    rows = db.execute(text("""
        SELECT fi.id, fi.role_code, fi.asset_id, fi.source_slot, fi.is_current,
               fi.selected_by, fi.selected_at,
               a.url, a.thumb_url
        FROM media_request_final_images fi
        LEFT JOIN ai_studio_assets a ON a.id = fi.asset_id
        WHERE fi.tenant_id = :tid AND fi.request_id = :rid
        ORDER BY fi.is_current DESC, fi.role_code, fi.selected_at DESC, fi.id DESC
    """), {"tid": current_user.tenant_id, "rid": request_id}).mappings().fetchall()
    items = [{
        "id": r["id"], "role_code": r["role_code"], "asset_id": r["asset_id"],
        "source_slot": r["source_slot"], "is_current": bool(r["is_current"]),
        "selected_by": r["selected_by"], "selected_at": _fmt(r["selected_at"]),
        "url": r["url"], "thumb_url": r["thumb_url"],
    } for r in rows]
    return {"items": items, "count": len(items)}


@router.post("/{request_id}/upload-media")
async def upload_media_for_request(
    request_id: int,
    body: UploadMediaBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(REPORT_PERM),
):
    """图片类需求：美工在 AI生图 完成后，把成片地址上传到单据，直接进入「待确认」审核。"""
    row = _load_row(db, current_user.tenant_id, request_id)
    if row.stage != "待生成":
        raise HTTPException(status_code=400, detail="只有「待生成」的单据可以上传成片")
    if (row.demand_type or "") not in IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="仅图片类需求支持直接上传成片")
    media_url = (body.media_url or "").strip()
    if not media_url:
        raise HTTPException(status_code=400, detail="成片地址不能为空")

    db.execute(text("""
        UPDATE media_requests
        SET stage = '待确认', media_url = :url, media_urls = :urls, gen_status = NULL,
            gen_time = NOW(), updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {"url": media_url, "urls": _dumps([media_url]),
           "id": request_id, "tid": current_user.tenant_id})
    _add_log(db, current_user.tenant_id, request_id, current_user, "上传成片",
             "图片需求成片已上传，进入「待确认」审核")
    db.commit()
    return {"success": True, "message": "成片已上传，进入「待确认」审核",
            "data": _serialize(_load_row(db, current_user.tenant_id, request_id))}


# ==================== 待确认一次审核 ====================

def _collect_skip_asset_urls(db: Session, tenant_id: int, request_id: int, row_ibt: str) -> List[str]:
    """待生成「跳过生成」可用的图片资产 URL 列表（按业务类型过滤，仅可用资产）。

    - 可用：归集行存在 + 资产本体未软删 + 有 url；
    - Listing：源槽位不是 A+ 模块槽位（MAIN/PTxx，或空槽位的本地上传资产）；
    - 普通 A+：源槽位是 A+ 模块槽位（`A+` 前缀）或空槽位的本地上传资产。
    URL 去重保序，跳过生成后写入 media_url/media_urls 供列表成片预览。
    """
    rows = db.execute(text("""
        SELECT a.source_slot, ai.url, ai.deleted_at
        FROM media_request_assets a
        LEFT JOIN ai_studio_assets ai ON ai.id = a.asset_id
        WHERE a.tenant_id = :tid AND a.request_id = :rid
        ORDER BY a.id
    """), {"tid": tenant_id, "rid": request_id}).fetchall()
    urls: List[str] = []
    seen: set = set()
    for r in rows:
        if not r[1] or r[2] is not None:
            continue
        slot = (r[0] or "").strip().upper()
        is_aplus_slot = slot.startswith("A+")
        matched = (
            (row_ibt == "listing" and not is_aplus_slot)
            or (row_ibt == "aplus_standard" and (is_aplus_slot or not slot))
        )
        if matched and r[1] not in seen:
            seen.add(r[1])
            urls.append(r[1])
    return urls


def _has_image_assets_for_skip(db: Session, tenant_id: int, request_id: int, row_ibt: str) -> bool:
    """待生成「跳过生成」前的资产判断：是否存在对应业务的可用图片资产。"""
    return bool(_collect_skip_asset_urls(db, tenant_id, request_id, row_ibt))


def _attach_has_image_assets(db: Session, tenant_id: int, items: List[Dict[str, Any]]) -> None:
    """给待生成的新版图片业务线单据补 has_image_assets（「跳过生成」按钮显隐依据）。"""
    for it in items:
        ibt = (it.get("image_business_type") or "").strip().lower()
        if it.get("stage") == "待生成" and ibt:
            it["has_image_assets"] = _has_image_assets_for_skip(db, tenant_id, int(it["id"]), ibt)


@router.post("/{request_id}/skip-generate")
async def skip_generate_media_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(GEN_PERM),
):
    """待生成已有图片资产时跳过生成，直接进入「待确认」审批。

    仅新版图片业务线（Listing/普通A+）；旧流程单据不支持。
    """
    row = _load_row(db, current_user.tenant_id, request_id)
    row_ibt = (row.image_business_type or "").strip().lower()
    if not row_ibt:
        raise HTTPException(status_code=400, detail="仅新版图片业务线（Listing/普通A+）单据支持跳过生成")
    if row.stage != "待生成":
        raise HTTPException(status_code=400, detail=f"单据当前状态为「{row.stage}」，仅「待生成」可跳过生成")
    if (row.gen_status or "") in ("生成中", "排队中"):
        raise HTTPException(status_code=400, detail="单据正在生成/排队中，请等待生成完成后再审核")
    asset_label = "Listing 图资产" if row_ibt == "listing" else "A+ 图片资产"
    asset_urls = _collect_skip_asset_urls(db, current_user.tenant_id, request_id, row_ibt)
    if not asset_urls:
        raise HTTPException(status_code=400,
                            detail=f"当前单据没有可用的{asset_label}，无法跳过生成，请先生成或上传图片")
    # 跳过生成同样补齐生成时间与成片地址（取本业务可用图片资产 URL），
    # 「待确认」阶段的生成时间列与成片预览不受跳过影响
    _claim_or_conflict(
        db,
        """
        UPDATE media_requests
        SET stage = '待确认', gen_status = NULL, gen_task_id = NULL,
            gen_time = NOW(), media_url = :url, media_urls = :urls, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND stage = '待生成'
          AND (gen_status IS NULL OR gen_status NOT IN ('生成中', '排队中'))
        """,
        {"url": asset_urls[0], "urls": _dumps(asset_urls),
         "id": request_id, "tid": current_user.tenant_id},
        "单据正在生成/排队中或状态已变化，请刷新后重试",
    )
    _add_log(db, current_user.tenant_id, request_id, current_user, "跳过生成",
             f"单据已有可用{asset_label}，不生成直接进入待确认审核")
    db.commit()
    return {"success": True, "message": "已跳过生成，进入「待确认」等待审核"}


@router.post("/{request_id}/gen-review")
async def review_generated_media(
    request_id: int,
    body: ReviewBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(APPROVE_PERM),
):
    """已取消「已生成」页签/成片审核环节：生成完成后直接进入「待确认」一次审批。"""
    _load_row(db, current_user.tenant_id, request_id)
    raise HTTPException(
        status_code=400,
        detail="成片审核环节已取消：生成完成后直接进入「待确认」，请在「待确认」页签完成一次审批",
    )


async def _auto_after_confirm_hook(db: Session, background_tasks: BackgroundTasks,
                                   current_user: User, request_id: int) -> None:
    """自动提报单据审核通过后的联动（回写/自动上传/建 A+ 与视频任务），异常不阻断审核。"""
    try:
        from services.auto_media_service import handle_auto_task_approved
        await handle_auto_task_approved(db, background_tasks, current_user, request_id)
    except Exception:
        db.rollback()
        logger.exception("自动提报单据审核后联动失败 request=%s", request_id)


@router.post("/{request_id}/confirm")
async def confirm_media_request(
    request_id: int,
    body: ReviewBody,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(APPROVE_PERM),
):
    row = _load_row(db, current_user.tenant_id, request_id)
    if row.stage != "待确认":
        raise HTTPException(status_code=400, detail="只有「待确认」的单据可以审核")

    if body.passed:
        row_ibt = (row.image_business_type or "").strip().lower()
        if row_ibt:
            # V1.1 §8.5：最终确认前必须完成角色选择（Listing MAIN+SIZE 且不同资产；A+ BRAND_BANNER）
            _validate_final_roles_for_confirm(db, current_user.tenant_id, request_id, row_ibt)
            # 新版图片业务线（V1.1 文档 §5.6）：确认通过只做状态流转与最终确认留痕，
            # 绝不调用自动绑定（不写 products.images/aplus_images），也不进「待高清」
            _claim_or_conflict(
                db,
                """
                UPDATE media_requests
                SET stage = '待上传', reviewer_id = :uid, reviewer_name = :uname,
                    reviewer_at = NOW(),
                    image_final_confirmed_at = NOW(), image_final_confirmed_by = :uid,
                    updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid AND stage = '待确认'
                """,
                {"uid": current_user.id, "uname": current_user.nickname or current_user.username,
                 "id": request_id, "tid": current_user.tenant_id},
                "该单据已被处理，请刷新后重试",
            )
            _add_log(db, current_user.tenant_id, request_id, current_user, "运营确认通过",
                     f"图片业务线（{IMAGE_BUSINESS_LABEL.get(row_ibt, row_ibt)}）最终确认通过，"
                     "进入「待上传」；不自动写入产品图集")
            db.commit()
            await _auto_after_confirm_hook(db, background_tasks, current_user, request_id)
            return {"success": True, "message": "审核通过，已进入「待上传」（图片业务线不自动绑定产品）"}
        if (row.demand_type or "") in IMAGE_TYPES:
            # 图片类需求免高清（Topaz 超分仅针对视频）：确认通过后自动绑定产品并进入「待上传」
            _claim_or_conflict(
                db,
                """
                UPDATE media_requests
                SET stage = '待上传', reviewer_id = :uid, reviewer_name = :uname,
                    reviewer_at = NOW(), updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid AND stage = '待确认'
                """,
                {"uid": current_user.id, "uname": current_user.nickname or current_user.username,
                 "id": request_id, "tid": current_user.tenant_id},
                "该单据已被处理，请刷新后重试",
            )
            _add_log(db, current_user.tenant_id, request_id, current_user, "运营确认通过",
                     "审核通过；图片需求免高清")
            _auto_bind_and_advance(db, current_user.tenant_id, request_id, is_image=True,
                                   note="图片需求免高清，自动写入产品图集并进入「待上传」")
            db.commit()
            await _auto_after_confirm_hook(db, background_tasks, current_user, request_id)
            if not row.product_id:
                return {"success": True, "message": "审核通过；未绑定产品，已跳过自动绑定并进入「待上传」"}
            return {"success": True, "message": "审核通过；图片已自动绑定产品，进入「待上传」"}
        # 待高清环节已取消：审核通过后视频直接自动绑定产品并进入「待上传」
        _claim_or_conflict(
            db,
            """
            UPDATE media_requests
            SET stage = '待上传', reviewer_id = :uid, reviewer_name = :uname,
                reviewer_at = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待确认'
            """,
            {"uid": current_user.id, "uname": current_user.nickname or current_user.username,
             "id": request_id, "tid": current_user.tenant_id},
            "该单据已被处理，请刷新后重试",
        )
        _add_log(db, current_user.tenant_id, request_id, current_user, "运营确认通过",
                 "审核通过；已取消待高清环节，直接绑定产品")
        _auto_bind_and_advance(db, current_user.tenant_id, request_id, is_image=False,
                               note="审核通过，成片自动写入产品并进入「待上传」")
        db.commit()
        await _auto_after_confirm_hook(db, background_tasks, current_user, request_id)
        if not row.product_id:
            return {"success": True, "message": "审核通过；未绑定产品，已跳过自动绑定并进入「待上传」"}
        return {"success": True, "message": "审核通过；视频已自动绑定产品，进入「待上传」"}

    row_ibt = (row.image_business_type or "").strip().lower()
    if row_ibt:
        # 已取消「已生成」页签：待确认驳回统一退回「待生成」重新生成/重新选图
        _claim_or_conflict(
            db,
            """
            UPDATE media_requests
            SET stage = '待生成', gen_status = NULL, gen_task_id = NULL,
                reviewer_id = :uid, reviewer_name = :uname, reviewer_at = NOW(), updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待确认'
            """,
            {"uid": current_user.id, "uname": current_user.nickname or current_user.username,
             "id": request_id, "tid": current_user.tenant_id},
            "该单据已被处理，请刷新后重试",
        )
        _add_log(db, current_user.tenant_id, request_id, current_user, "运营驳回",
                 (body.reason or "审核未通过，退回待生成重新生成")[:1000])
        db.commit()
        return {"success": True, "message": "已驳回，退回「待生成」重新生成"}

    _claim_or_conflict(
        db,
        """
        UPDATE media_requests
        SET stage = '待生成', media_url = NULL, media_urls = NULL,
            gen_status = NULL, gen_task_id = NULL,
            gen_time = NULL, upload_status = NULL, upload_result = NULL,
            reviewer_id = :uid, reviewer_name = :uname, reviewer_at = NOW(), updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND stage = '待确认'
        """,
        {"uid": current_user.id, "uname": current_user.nickname or current_user.username,
         "id": request_id, "tid": current_user.tenant_id},
        "该单据已被处理，请刷新后重试",
    )
    _add_log(db, current_user.tenant_id, request_id, current_user, "运营驳回",
             (body.reason or "审核未通过，退回重新生成")[:1000])
    db.commit()
    return {"success": True, "message": "已驳回，退回「待生成」重新生成"}


# ==================== 待上传 → 平台上传 ====================

def _collect_final_images_for_upload(
    db: Session, tenant_id: int, request_id: int, row_ibt: str
) -> List[Dict[str, str]]:
    """图片业务线「上传」前的最终图片收集与命名（飞书图片上传表附件名）。

    - Listing：MAIN → MAIN.jpg；SIZE → PT01.jpg；待上传池（UPLOAD）按选择顺序 PT02.jpg、PT03.jpg…
    - 普通 A+：品牌横幅（BRAND_BANNER）→ 品牌横幅.jpg；待上传池（UPLOAD）按选择顺序
      A+L02.jpg、A+L03.jpg…（与普通 A+ 模块槽位命名一致）
    只取当前有效（is_current=1）且资产可用（未软删且有 url）的选择。
    """
    rows = db.execute(text("""
        SELECT fi.role_code, ai.url
        FROM media_request_final_images fi
        JOIN ai_studio_assets ai ON ai.id = fi.asset_id
        WHERE fi.tenant_id = :tid AND fi.request_id = :rid AND fi.is_current = 1
          AND ai.deleted_at IS NULL AND ai.url IS NOT NULL AND ai.url <> ''
        ORDER BY fi.id
    """), {"tid": tenant_id, "rid": request_id}).fetchall()
    if row_ibt == "aplus_standard":
        banner = next((r for r in rows if r.role_code == "BRAND_BANNER"), None)
        if banner is None:
            return []
        images: List[Dict[str, str]] = [{"name": "品牌横幅.jpg", "url": banner.url}]
        slot_no = 2
        for r in rows:
            if r.role_code != "UPLOAD":
                continue
            images.append({"name": f"A+L{slot_no:02d}.jpg", "url": r.url})
            slot_no += 1
        return images
    images: List[Dict[str, str]] = []
    main = next((r for r in rows if r.role_code == "MAIN"), None)
    if main is None:
        return []
    images.append({"name": "MAIN.jpg", "url": main.url})
    slot_no = 1
    size = next((r for r in rows if r.role_code == "SIZE"), None)
    if size is not None:
        images.append({"name": f"PT{slot_no:02d}.jpg", "url": size.url})
        slot_no += 1
    for r in rows:
        if r.role_code != "UPLOAD":
            continue
        images.append({"name": f"PT{slot_no:02d}.jpg", "url": r.url})
        slot_no += 1
    return images


async def _submit_image_business_upload(
    background_tasks: BackgroundTasks,
    db: Session, current_user: User, row, request_id: int,
) -> Dict[str, Any]:
    """新版图片业务线点击上传：最终选定图片按槽位命名写入对应飞书图片上传表。

    - Listing（listing）：图片表 FEISHU_IMAGE_TABLE_ID，命名 MAIN.jpg / PT01.jpg…
    - 普通 A+（aplus_standard）：A+ 图片表 FEISHU_APLUS_IMAGE_TABLE_ID，
      命名 品牌横幅.jpg / A+L02.jpg、A+L03.jpg…
    不回写产品图集（V1.1 原则）、不过绑定门禁；写入耗时较长放后台，接口先置「上传排队中」。
    """
    from services.feishu_image_sku_service import feishu_image_configured, feishu_aplus_image_configured

    ibt = (row.image_business_type or "").strip().lower()
    is_aplus = ibt == "aplus_standard"
    if is_aplus:
        if not feishu_aplus_image_configured():
            raise HTTPException(status_code=400,
                                detail="飞书 A+ 图片上传表未配置，请在 backend/.env 填写 FEISHU_IMAGE_BASE_TOKEN / FEISHU_APLUS_IMAGE_TABLE_ID 后重启服务")
    elif not feishu_image_configured():
        raise HTTPException(status_code=400,
                            detail="飞书图片上传表未配置，请在 backend/.env 填写 FEISHU_IMAGE_BASE_TOKEN / FEISHU_IMAGE_TABLE_ID 后重启服务")
    items = _json(row.platform_items, [])
    pairs = [{"pp_id": int(i["pp_id"]), "store_id": int(i["store_id"])} for i in items if i.get("pp_id")]
    if not pairs:
        raise HTTPException(status_code=400, detail="单据缺少目标平台 SKU")
    _product, entries = _load_platform_sku_entries(
        db, current_user.tenant_id, row.product_id, ["amazon"], id_filter=pairs
    )
    amazon_entries = [e for e in entries if (e.get("platform") or "").lower() == "amazon"]
    if not amazon_entries:
        raise HTTPException(status_code=400, detail="图片上传暂仅支持 Amazon 平台 SKU（Ozon 图片上传未接入）")
    # ASIN 门禁（与视频通道一致）：A+ 图片表按 ASIN 供 RPA 上传，未绑 ASIN 的 SKU 直接拦截
    no_asin = [e["sku"] or f"#{e['pp_id']}" for e in amazon_entries if not e.get("has_asin")]
    if no_asin:
        raise HTTPException(status_code=400,
                            detail=f"以下 Amazon SKU 未绑定 ASIN，无法上传：{'、'.join(no_asin)}")
    final_images = _collect_final_images_for_upload(db, current_user.tenant_id, request_id, ibt)
    if not final_images:
        raise HTTPException(status_code=400,
                            detail="单据没有可用的最终确认图片，请先完成最终角色与待上传图片选择后再上传")
    table_label = "Amazon A+ 图片表" if is_aplus else "Amazon 图片表"
    message = f"已提交 {len(final_images)} 张图片上传任务，正在写入 {table_label}（命名：{final_images[0]['name']} 等）"
    _claim_or_conflict(
        db,
        """
        UPDATE media_requests
        SET upload_status = '上传排队中', upload_time = NULL,
            upload_result = :result, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND stage = '待上传'
          AND (upload_status IS NULL OR upload_status NOT IN ('上传排队中', '上传中', '已有图片需人工处理'))
        """,
        {
            "result": _dumps({"success": True, "message": message,
                              "data": {"queued": len(final_images)}}),
            "id": request_id,
            "tid": current_user.tenant_id,
        },
        "该单据正在上传或已提交，请勿重复提交",
    )
    _add_log(db, current_user.tenant_id, request_id, current_user, "提交上传", message)
    db.commit()
    if is_aplus:
        background_tasks.add_task(
            _write_final_images_background,
            current_user.tenant_id, request_id,
            current_user.id, current_user.nickname or current_user.username,
            final_images, amazon_entries, True,
        )
    else:
        background_tasks.add_task(
            _write_final_images_background,
            current_user.tenant_id, request_id,
            current_user.id, current_user.nickname or current_user.username,
            final_images, amazon_entries,
        )
    return {"success": True, "message": f"{message}，已进入上传队列（上传排队中）",
            "data": {"queued": len(final_images)},
            "item": _serialize(_load_row(db, current_user.tenant_id, request_id))}


class UploadConfirmBody(BaseModel):
    # 视频语言与目标站点语言不匹配的警告已确认
    confirm_language_mismatch: bool = False
    # 视频语言无法识别的提醒已确认
    confirm_language_unknown: bool = False
    # 未绑定产品单据上传时选择的目标 Amazon 店铺ID
    store_id: Optional[int] = None


async def _write_unbound_video_background(
    tenant_id: int, request_id: int, actor_id: Optional[int], actor_name: str,
    video_url: str, product_code: str, entries: List[Dict[str, Any]],
) -> None:
    """未绑定产品视频：按所选店铺（ASIN/紫鸟账号/店铺/站点）写入 Amazon 视频上传表并回写状态。"""
    from services.feishu_video_sku_service import create_sku_video_records

    stats: Dict[str, Any] = {"success": 0, "failed": 0, "errors": []}
    try:
        part = await create_sku_video_records([video_url], product_code, entries, request_id=request_id)
        stats["success"] = int(part.get("success") or 0)
        stats["failed"] = int(part.get("failed") or 0)
        stats["errors"] = list(part.get("errors") or [])
    except Exception as e:
        logger.exception("媒体单据 %s 未绑定视频写入飞书失败", request_id)
        stats["failed"] = len(entries)
        stats["errors"] = [str(e)[:160]]

    ok = bool(stats["success"]) and stats["failed"] == 0
    message = (f"1 个视频已写入 {stats['success']} 条 Amazon 视频表记录（未绑定产品·按所选店铺直传）"
               + (f"，失败 {stats['failed']} 条：{'；'.join(stats['errors'][:3])}" if stats["failed"] else ""))
    db = SessionLocal()
    try:
        db.execute(text("""
            UPDATE media_requests
            SET upload_status = :status, upload_result = :result, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
              AND upload_status = '上传排队中'
        """), {
            "status": "上传排队中" if ok else "上传失败",
            "result": _dumps({"success": ok, "message": message, "data": stats}),
            "id": request_id, "tid": tenant_id,
        })
        db.execute(text("""
            INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
            VALUES (:tid, :rid, :uid, :uname, :action, :note)
        """), {
            "tid": tenant_id, "rid": request_id, "uid": actor_id,
            "uname": actor_name or "系统",
            "action": "写入视频上传通道" if ok else "上传失败",
            "note": message[:1000],
        })
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("媒体单据 %s 未绑定视频上传结果回写失败", request_id)
    finally:
        db.close()


def _resolve_unbound_upload_target(
    db: Session, current_user: User, row, body: Optional[UploadConfirmBody],
):
    """解析未绑定产品单据上传时的目标店铺 + 任务 ASIN/站点（共用校验）。"""
    from services.media_gap_service import normalize_site

    store_id = int(body.store_id) if (body and body.store_id) else 0
    if not store_id:
        raise HTTPException(status_code=400, detail="该单据未绑定产品，请先选择要上传的目标店铺")
    store = db.execute(text("""
        SELECT id, name, site, ziniao_account, ziniao_start_name FROM stores
        WHERE id = :sid AND tenant_id = :tid AND deleted_at IS NULL AND LOWER(platform) = 'amazon'
    """), {"sid": store_id, "tid": current_user.tenant_id}).fetchone()
    if not store:
        raise HTTPException(status_code=400, detail="所选店铺不存在或不是 Amazon 店铺")
    store_id_db, store_name, store_site, ziniao_raw, start_raw = store
    store_name = (store_name or "").strip()
    ziniao_account = (ziniao_raw or "").strip()
    if not ziniao_account:
        raise HTTPException(status_code=400, detail="所选店铺未配置紫鸟账号，请先在店铺管理填写后再上传")

    items = _json(row.platform_items, []) or []
    first = items[0] if items else {}
    asin = (first.get("asin") or "").strip().upper()
    if not asin:
        raise HTTPException(status_code=400, detail="单据缺少 ASIN，无法上传")
    task_site = normalize_site(first.get("site") or "")
    store_site_norm = normalize_site(store_site or "") if (store_site or "").strip() else ""
    if task_site and store_site_norm and task_site != store_site_norm:
        raise HTTPException(status_code=400,
                            detail=f"所选店铺站点（{store_site_norm}）与任务站点（{task_site}）不一致")
    site_label = (store_site or "").strip() or task_site
    from services.feishu_video_sku_service import resolve_start_name
    start_name = (start_raw or "").strip() or resolve_start_name(ziniao_account)
    return int(store_id_db), store_name, site_label, ziniao_account, start_name, asin


async def _submit_unbound_image_business_upload(
    background_tasks: BackgroundTasks,
    db: Session, current_user: User, row, request_id: int,
    body: Optional[UploadConfirmBody],
) -> Dict[str, Any]:
    """未绑定产品 + 新版图片业务线（Listing / 普通 A+）：按所选店铺写入对应图片上传表。

    使用「待确认」阶段选定的最终图片（MAIN/PTxx 或 品牌横幅/A+Lxx 命名），不写回产品图集。
    """
    from services.feishu_image_sku_service import feishu_image_configured, feishu_aplus_image_configured

    ibt = (row.image_business_type or "").strip().lower()
    is_aplus = ibt == "aplus_standard"
    if is_aplus:
        if not feishu_aplus_image_configured():
            raise HTTPException(status_code=400,
                                detail="飞书 A+ 图片上传表未配置，请在 backend/.env 填写 FEISHU_IMAGE_BASE_TOKEN / FEISHU_APLUS_IMAGE_TABLE_ID 后重启服务")
    elif not feishu_image_configured():
        raise HTTPException(status_code=400,
                            detail="飞书图片上传表未配置，请在 backend/.env 填写 FEISHU_IMAGE_BASE_TOKEN / FEISHU_IMAGE_TABLE_ID 后重启服务")

    store_id_db, store_name, site_label, ziniao_account, ziniao_start_name, asin = _resolve_unbound_upload_target(
        db, current_user, row, body
    )
    final_images = _collect_final_images_for_upload(db, current_user.tenant_id, request_id, ibt)
    if not final_images:
        raise HTTPException(status_code=400,
                            detail="单据没有可用的最终确认图片，请先完成最终角色与待上传图片选择后再上传")
    entry = {
        "pp_id": 0, "store_id": store_id_db, "platform": "amazon", "sku": "",
        "asin": asin, "store_name": store_name or "", "site": site_label,
        "offer_id": "", "has_asin": True, "has_credentials": True, "unbound": True,
        "ziniao_account": ziniao_account,
        "ziniao_start_name": ziniao_start_name,
    }
    table_label = "Amazon A+ 图片表" if is_aplus else "Amazon 图片表"
    message = (f"已提交 {len(final_images)} 张图片上传任务，正在写入 {table_label}"
               f"（ASIN {asin} · 店铺 {store_name or '-'} · 命名：{final_images[0]['name']} 等；未绑定产品按所选店铺直传）")
    _claim_or_conflict(
        db,
        """
        UPDATE media_requests
        SET upload_status = '上传排队中', upload_time = NULL,
            upload_result = :result, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND stage = '待上传'
          AND (upload_status IS NULL OR upload_status NOT IN ('上传排队中', '上传中', '已有图片需人工处理'))
        """,
        {
            "result": _dumps({"success": True, "message": message,
                              "data": {"queued": len(final_images)}}),
            "id": request_id,
            "tid": current_user.tenant_id,
        },
        "该单据正在上传或已提交，请勿重复提交",
    )
    _add_log(db, current_user.tenant_id, request_id, current_user, "提交上传",
             f"{message}（店铺：{store_name or '-'}）")
    db.commit()
    background_tasks.add_task(
        _write_final_images_background,
        current_user.tenant_id, request_id,
        current_user.id, current_user.nickname or current_user.username,
        final_images, [entry], is_aplus,
    )
    return {"success": True, "message": f"{message}，已进入上传队列（上传排队中）",
            "data": {"queued": len(final_images)},
            "item": _serialize(_load_row(db, current_user.tenant_id, request_id))}


async def _submit_unbound_upload(
    background_tasks: BackgroundTasks,
    db: Session, current_user: User, row, request_id: int,
    body: Optional[UploadConfirmBody],
) -> Dict[str, Any]:
    """未绑定产品单据上传：按上传时选择的 Amazon 店铺（紫鸟账号/店铺名/站点）+ ASIN 直传。

    不依赖产品管理、不写回产品图集/视频；飞书上传表写「单据ID」，RPA 完成回写状态。
    """
    store_id_db, store_name, site_label, ziniao_account, ziniao_start_name, asin = _resolve_unbound_upload_target(
        db, current_user, row, body
    )

    entry = {
        "pp_id": 0, "store_id": int(store_id_db), "platform": "amazon", "sku": "",
        "asin": asin, "store_name": store_name or "", "site": site_label,
        "offer_id": "", "has_asin": True, "has_credentials": True, "unbound": True,
        "ziniao_account": ziniao_account,
        "ziniao_start_name": ziniao_start_name,
    }

    media_url = (row.hd_url or "").strip() or (row.media_url or "").strip()
    media_urls = [u for u in (_json(row.media_urls, []) or []) if u] or ([media_url] if media_url else [])
    if not media_urls:
        raise HTTPException(status_code=400, detail="单据缺少成片地址，无法上传")

    is_image = (row.media_type or "").strip() == "image" or ((row.demand_type or "") in IMAGE_TYPES)
    if is_image:
        from services.feishu_image_sku_service import feishu_image_configured

        if not feishu_image_configured():
            raise HTTPException(status_code=400,
                                detail="飞书图片上传表未配置，请在 backend/.env 填写 FEISHU_IMAGE_BASE_TOKEN / FEISHU_IMAGE_TABLE_ID 后重启服务")
        image_style = _image_upload_style(row)
        message = (f"已提交 {len(media_urls)} 张图片上传任务，正在写入 Amazon 图片表"
                   f"（ASIN {asin} · 店铺 {store_name or '-'} · 类型：{image_style}；未绑定产品按所选店铺直传）")
        _claim_or_conflict(
            db,
            """
            UPDATE media_requests
            SET stage = '待上传', upload_status = '上传排队中', upload_time = NULL,
                upload_result = :result, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待上传'
              AND (upload_status IS NULL OR upload_status NOT IN ('上传排队中', '上传中', '已有图片需人工处理'))
            """,
            {
                "result": _dumps({"success": True, "message": message, "data": {"queued": len(media_urls)}}),
                "id": request_id, "tid": current_user.tenant_id,
            },
            "该单据正在上传或已提交，请勿重复提交",
        )
        _add_log(db, current_user.tenant_id, request_id, current_user, "提交上传",
                 f"{message}（店铺：{store_name or '-'}）")
        db.commit()
        background_tasks.add_task(
            _write_image_records_background,
            current_user.tenant_id, request_id,
            current_user.id, current_user.nickname or current_user.username,
            media_urls, (row.product_code or asin), [entry], image_style,
        )
        return {"success": True, "message": f"{message}，已进入上传队列（上传排队中）",
                "data": {"queued": len(media_urls)},
                "item": _serialize(_load_row(db, current_user.tenant_id, request_id))}

    # 视频：沿用语言门禁（不匹配/无法识别返回 409 由前端确认后重试）
    from routers.video_bindings import SkuVideoUploadBody, _check_sku_video_language_gate
    from services.feishu_video_sku_service import is_configured as feishu_video_configured

    if not feishu_video_configured():
        raise HTTPException(status_code=400,
                            detail="飞书视频上传表未配置（FEISHU_VIDEO_BASE_TOKEN / FEISHU_VIDEO_TABLE_ID）")
    plan = _json(row.plan, {}) or {}
    gate_body = SkuVideoUploadBody(
        product_id=0,
        video_urls=[media_url],
        items=[],
        confirm_language_mismatch=bool(body and body.confirm_language_mismatch),
        confirm_language_unknown=bool(body and body.confirm_language_unknown),
        video_language=(plan.get("language") or None),
        video_type=(row.video_type or plan.get("video_type") or None),
        request_id=request_id,
    )
    _check_sku_video_language_gate(db, current_user.tenant_id, gate_body, [entry], [media_url])
    message = (f"已提交视频上传任务，正在写入 Amazon 视频表"
               f"（ASIN {asin} · 店铺 {store_name or '-'}；未绑定产品按所选店铺直传）")
    _claim_or_conflict(
        db,
        """
        UPDATE media_requests
        SET stage = '待上传', upload_status = '上传排队中', upload_time = NULL,
            upload_result = :result, updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid AND stage = '待上传'
          AND (upload_status IS NULL OR upload_status NOT IN ('上传排队中', '上传中', '已有图片需人工处理'))
        """,
        {
            "result": _dumps({"success": True, "message": message, "data": {"queued": True}}),
            "id": request_id, "tid": current_user.tenant_id,
        },
        "该单据正在上传或已提交，请勿重复提交",
    )
    _add_log(db, current_user.tenant_id, request_id, current_user, "提交上传",
             f"{message}（店铺：{store_name or '-'}）")
    db.commit()
    background_tasks.add_task(
        _write_unbound_video_background,
        current_user.tenant_id, request_id,
        current_user.id, current_user.nickname or current_user.username,
        media_url, (row.product_code or asin), [entry],
    )
    return {"success": True, "message": f"{message}，已进入上传队列（上传排队中）",
            "data": {"queued": True},
            "item": _serialize(_load_row(db, current_user.tenant_id, request_id))}


@router.post("/{request_id}/upload")
async def upload_media_request(
    request_id: int,
    background_tasks: BackgroundTasks,
    body: Optional[UploadConfirmBody] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(UPLOAD_PERM),
):
    row = _load_row(db, current_user.tenant_id, request_id)
    if row.stage != "待上传":
        raise HTTPException(status_code=400, detail="只有「待上传」的单据可以上传")
    if (row.upload_status or "").strip() in ("上传排队中", "上传中"):
        raise HTTPException(status_code=400, detail="该单据正在由 RPA 处理（排队中/上传中），请勿重复提交")
    if (row.upload_status or "").strip() == "已有图片需人工处理":
        raise HTTPException(status_code=400, detail="该单据为「已有图片需人工处理」，请人工处理后在「更多」中标记已完成")
    if not row.product_id:
        # 未绑定产品的新版图片业务线（Listing / 普通 A+）必须走图片业务线上传，
        # 不能用旧图片/视频分支（否则 demand_type='Listing 图片' 会被误判为视频写入视频表）
        if (row.image_business_type or "").strip():
            return await _submit_unbound_image_business_upload(
                background_tasks, db, current_user, row, request_id, body
            )
        return await _submit_unbound_upload(background_tasks, db, current_user, row, request_id, body)
    # 新版图片业务线（V1.1）：不回写产品图集（跳过绑定门禁与成片地址依赖），
    # 按最终确认图片命名（MAIN.jpg / PT01.jpg…）写入飞书 Amazon 图片上传表供 RPA 消费
    if (row.image_business_type or "").strip():
        return await _submit_image_business_upload(background_tasks, db, current_user, row, request_id)
    # 绑定门禁：成片必须已写入产品才允许上传。自动绑定失败的单据（bind_status='绑定失败'）
    # 在此自愈重试：成功则正常上传，仍失败则明确报错
    if row.bind_status != "已通过":
        is_image = (row.media_type or "").strip() == "image" or ((row.demand_type or "") in IMAGE_TYPES)
        _auto_bind_and_advance(db, current_user.tenant_id, request_id, is_image=is_image,
                               note="上传前补绑定")
        db.commit()
        row = _load_row(db, current_user.tenant_id, request_id)
        if row.bind_status != "已通过":
            raise HTTPException(status_code=400,
                                detail="该素材尚未绑定到产品（自动绑定失败，常见原因：产品视频/图集数量已达上限），不能上传至平台")
    # 上传优先使用高清成片；无高清地址时回退原成片（图片素材直接用 media_url）
    media_url = (row.hd_url or "").strip() or (row.media_url or "").strip()
    if not media_url:
        raise HTTPException(status_code=400, detail="单据缺少成片地址，无法上传")

    items = _json(row.platform_items, [])
    pairs = [{"pp_id": int(i["pp_id"]), "store_id": int(i["store_id"])} for i in items if i.get("pp_id")]
    if not pairs:
        raise HTTPException(status_code=400, detail="单据缺少目标平台 SKU")

    # 图片类：已有素材标记 media_type=image；AI 生成的图片需求 media_type 为空，按需求类型判定
    is_image = (row.media_type or "").strip() == "image" or ((row.demand_type or "") in IMAGE_TYPES)
    if is_image:
        # 图片：写入 Amazon 图片上传多维表（ASIN/紫鸟账号/店铺/站点/图片/类型），RPA 消费。
        # Ozon 图片上传暂未接入，只取 Amazon SKU。多版式/多张生成时逐张写入。
        # 飞书写入耗时较长（下载图片 + 分片上传附件 + 逐 SKU 建记录/绑附件），
        # 放到后台执行，接口先返回并置「上传排队中」，避免前端上传按钮长时间转圈。
        from services.feishu_image_sku_service import feishu_image_configured

        if not feishu_image_configured():
            raise HTTPException(status_code=400,
                                detail="飞书图片上传表未配置，请在 backend/.env 填写 FEISHU_IMAGE_BASE_TOKEN / FEISHU_IMAGE_TABLE_ID 后重启服务")
        product, entries = _load_platform_sku_entries(
            db, current_user.tenant_id, row.product_id, ["amazon"], id_filter=pairs
        )
        amazon_entries = [e for e in entries if (e.get("platform") or "").lower() == "amazon"]
        if not amazon_entries:
            raise HTTPException(status_code=400, detail="图片上传暂仅支持 Amazon 平台 SKU（Ozon 图片上传未接入）")
        image_style = _image_upload_style(row)
        image_urls = [u for u in (_json(row.media_urls, []) or []) if u] or [media_url]
        message = f"已提交 {len(image_urls)} 张图片上传任务，正在写入 Amazon 图片表（类型：{image_style}）"
        _claim_or_conflict(
            db,
            """
            UPDATE media_requests
            SET stage = '待上传', upload_status = '上传排队中', upload_time = NULL,
                upload_result = :result, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待上传'
              AND (upload_status IS NULL OR upload_status NOT IN ('上传排队中', '上传中', '已有图片需人工处理'))
            """,
            {
                "result": _dumps({"success": True, "message": message,
                                  "data": {"queued": len(image_urls)}}),
                "id": request_id,
                "tid": current_user.tenant_id,
            },
            "该单据正在上传或已提交，请勿重复提交",
        )
        _add_log(db, current_user.tenant_id, request_id, current_user, "提交上传", message)
        db.commit()
        background_tasks.add_task(
            _write_image_records_background,
            current_user.tenant_id, request_id,
            current_user.id, current_user.nickname or current_user.username,
            image_urls, product[1] or "", amazon_entries, image_style,
        )
        return {"success": True, "message": f"{message}，已进入上传队列（上传排队中）",
                "data": {"queued": len(image_urls)},
                "item": _serialize(_load_row(db, current_user.tenant_id, request_id))}
    else:
        # 视频：语言门禁仍同步校验（不匹配/无法识别时 409，前端确认后重试）；
        # 真正耗时的是下载视频、上传飞书附件、逐 SKU 建记录以及 Ozon 提交 + 留痕，
        # 全部放后台执行，接口先返回并置「上传排队中」，避免上传按钮长时间转圈。
        plan = _json(row.plan, {}) or {}
        sku_body = SkuVideoUploadBody(
            product_id=row.product_id,
            video_urls=[media_url],
            items=[SkuVideoUploadItem(**p) for p in pairs],
            confirm_language_mismatch=bool(body and body.confirm_language_mismatch),
            confirm_language_unknown=bool(body and body.confirm_language_unknown),
            video_language=(plan.get("language") or None),
            video_type=(row.video_type or plan.get("video_type") or None),
            request_id=request_id,
        )
        precheck_sku_video_upload(sku_body, db, current_user.tenant_id)
        message = "已提交上传任务，正在写入平台通道（Amazon 飞书视频表 / Ozon）"
        _claim_or_conflict(
            db,
            """
            UPDATE media_requests
            SET stage = '待上传', upload_status = '上传排队中', upload_time = NULL,
                upload_result = :result, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND stage = '待上传'
              AND (upload_status IS NULL OR upload_status NOT IN ('上传排队中', '上传中', '已有图片需人工处理'))
            """,
            {
                "result": _dumps({"success": True, "message": message, "data": {"queued": True}}),
                "id": request_id,
                "tid": current_user.tenant_id,
            },
            "该单据正在上传或已提交，请勿重复提交",
        )
        _add_log(db, current_user.tenant_id, request_id, current_user, "提交上传", message)
        db.commit()
        background_tasks.add_task(
            _upload_video_background,
            current_user.tenant_id, request_id,
            current_user.id, current_user.nickname or current_user.username, sku_body,
        )
        return {"success": True, "message": f"{message}，已进入上传队列（上传排队中）",
                "data": {"queued": True},
                "item": _serialize(_load_row(db, current_user.tenant_id, request_id))}


@router.post("/{request_id}/mark-completed")
async def mark_request_completed(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(UPLOAD_PERM),
):
    """人工处理完成后标记为已完成（RPA 把 upload_status 置为「已有图片需人工处理」后，人工在此确认收尾）。"""
    row = _load_row(db, current_user.tenant_id, request_id)
    if (row.upload_status or "").strip() != "已有图片需人工处理":
        raise HTTPException(status_code=400, detail="只有「已有图片需人工处理」的单据可以标记已完成")
    db.execute(text("""
        UPDATE media_requests
        SET stage = '已上传', upload_status = '人工已完成', upload_time = NOW(), updated_at = NOW()
        WHERE id = :id AND tenant_id = :tid
    """), {"id": request_id, "tid": current_user.tenant_id})
    _add_log(db, current_user.tenant_id, request_id, current_user, "标记已完成",
             "人工处理完成，单据标记为已完成")
    db.commit()
    return {"success": True, "message": "已标记为已完成",
            "item": _serialize(_load_row(db, current_user.tenant_id, request_id))}


async def _write_final_images_background(
    tenant_id: int, request_id: int, actor_id: Optional[int], actor_name: str,
    images: List[Dict[str, str]], entries: List[Dict[str, Any]],
    is_aplus: bool = False,
) -> None:
    """后台把图片业务线最终选定图片写入对应飞书表并回写单据状态。

    - Listing：MAIN.jpg / PT01.jpg… → Amazon 图片表；
    - 普通 A+：品牌横幅.jpg / A+L02.jpg… → Amazon A+ 图片表。
    """
    from services.feishu_image_sku_service import (
        create_aplus_final_images_sku_records,
        create_final_images_sku_records,
    )

    create_records = create_aplus_final_images_sku_records if is_aplus else create_final_images_sku_records
    table_label = "Amazon A+ 图片表" if is_aplus else "Amazon 图片表"
    try:
        part = await create_records(images, entries, request_id=request_id)
        stats: Dict[str, Any] = {
            "success": int(part.get("success") or 0),
            "failed": int(part.get("failed") or 0),
            "errors": list(part.get("errors") or []),
        }
    except Exception as e:
        logger.exception("媒体单据 %s 图片业务线写入飞书失败", request_id)
        stats = {"success": 0, "failed": len(entries), "errors": [str(e)[:160]]}

    ok = bool(stats["success"]) and stats["failed"] == 0
    names = "、".join(img.get("name") or "" for img in images)
    message = (f"{len(images)} 张图片（{names}）已写入 {stats['success']} 条 {table_label}记录"
               + (f"，失败 {stats['failed']} 条：{'；'.join(stats['errors'][:3])}" if stats["failed"] else ""))
    db = SessionLocal()
    try:
        db.execute(text("""
            UPDATE media_requests
            SET upload_status = :status, upload_result = :result, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
              AND upload_status = '上传排队中'
        """), {
            "status": "上传排队中" if ok else "上传失败",
            "result": _dumps({"success": ok, "message": message, "data": stats}),
            "id": request_id,
            "tid": tenant_id,
        })
        db.execute(text("""
            INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
            VALUES (:tid, :rid, :uid, :uname, :action, :note)
        """), {
            "tid": tenant_id, "rid": request_id, "uid": actor_id,
            "uname": actor_name or "系统",
            "action": "写入图片上传表" if ok else "上传失败",
            "note": message[:1000],
        })
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("媒体单据 %s 图片业务线上传结果回写失败", request_id)
    finally:
        db.close()


async def _write_image_records_background(
    tenant_id: int, request_id: int, actor_id: Optional[int], actor_name: str,
    image_urls: List[str], product_code: str,
    entries: List[Dict[str, Any]], image_style: str,
) -> None:
    """后台把图片写入飞书 Amazon 图片上传表，完成后回写单据上传状态。

    飞书接口耗时较长（下载图片 + 分片上传附件 + 逐 SKU 建记录/绑附件），
    放到后台执行让「上传」接口立即返回；失败时置「上传失败」并记录原因，便于重新上传。
    """
    from services.feishu_image_sku_service import create_sku_image_records

    stats: Dict[str, Any] = {"success": 0, "failed": 0, "errors": []}
    for idx, url in enumerate(image_urls, 1):
        try:
            part = await create_sku_image_records(
                url, product_code, entries, image_style, request_id=request_id
            )
        except Exception as e:
            logger.exception("媒体单据 %s 第 %s 张图片写入飞书失败", request_id, idx)
            stats["failed"] += len(entries)
            stats["errors"].append(f"第{idx}张：{str(e)[:160]}")
            continue
        stats["success"] += int(part.get("success") or 0)
        stats["failed"] += int(part.get("failed") or 0)
        stats["errors"].extend(f"第{idx}张：{err}" for err in (part.get("errors") or []))

    ok = bool(stats["success"]) and stats["failed"] == 0
    message = (f"{len(image_urls)} 张图片已写入 {stats['success']} 条 Amazon 图片表记录（类型：{image_style}）"
               + (f"，失败 {stats['failed']} 条：{'；'.join(stats['errors'][:3])}" if stats["failed"] else ""))
    db = SessionLocal()
    try:
        db.execute(text("""
            UPDATE media_requests
            SET upload_status = :status, upload_result = :result, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
              AND upload_status = '上传排队中'
        """), {
            "status": "上传排队中" if ok else "上传失败",
            "result": _dumps({"success": ok, "message": message, "data": stats}),
            "id": request_id,
            "tid": tenant_id,
        })
        db.execute(text("""
            INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
            VALUES (:tid, :rid, :uid, :uname, :action, :note)
        """), {
            "tid": tenant_id, "rid": request_id, "uid": actor_id,
            "uname": actor_name or "系统",
            "action": "写入图片上传表" if ok else "上传失败",
            "note": message[:1000],
        })
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("媒体单据 %s 图片上传结果回写失败", request_id)
    finally:
        db.close()


async def _upload_video_background(
    tenant_id: int, request_id: int, actor_id: Optional[int], actor_name: str,
    body: SkuVideoUploadBody,
) -> None:
    """后台执行视频统一上传（Amazon 飞书视频表 / Ozon API + 留痕），完成后回写单据状态。"""
    from types import SimpleNamespace

    db = SessionLocal()
    try:
        # 已在前台完成语言门禁，后台用轻量用户对象跳过门禁直接执行
        user = SimpleNamespace(id=actor_id, username=actor_name or "系统", tenant_id=tenant_id)
        result = await _execute_sku_video_upload(body, db, user, skip_language_gate=True)
        ok = bool(result.get("success"))
        message = result.get("message") or ("提交成功" if ok else "提交失败")
        db.execute(text("""
            UPDATE media_requests
            SET upload_status = :status, upload_result = :result, updated_at = NOW()
            WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
              AND upload_status = '上传排队中'
        """), {
            "status": "上传排队中" if ok else "上传失败",
            "result": _dumps(result),
            "id": request_id,
            "tid": tenant_id,
        })
        db.execute(text("""
            INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
            VALUES (:tid, :rid, :uid, :uname, :action, :note)
        """), {
            "tid": tenant_id, "rid": request_id, "uid": actor_id,
            "uname": actor_name or "系统",
            "action": "写入视频上传通道" if ok else "上传失败",
            "note": message[:1000],
        })
        db.commit()
    except Exception as e:
        detail = getattr(e, "detail", None) or str(e)
        logger.exception("媒体单据 %s 视频上传失败", request_id)
        db.rollback()
        try:
            db.execute(text("""
                UPDATE media_requests
                SET upload_status = '上传失败', upload_result = :result, updated_at = NOW()
                WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
                  AND upload_status = '上传排队中'
            """), {
                "result": _dumps({"success": False, "message": f"上传失败：{str(detail)[:200]}"}),
                "id": request_id,
                "tid": tenant_id,
            })
            db.execute(text("""
                INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name, action, note)
                VALUES (:tid, :rid, :uid, :uname, '上传失败', :note)
            """), {
                "tid": tenant_id, "rid": request_id, "uid": actor_id,
                "uname": actor_name or "系统",
                "note": str(detail)[:1000],
            })
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("媒体单据 %s 视频上传失败结果回写失败", request_id)
    finally:
        db.close()
