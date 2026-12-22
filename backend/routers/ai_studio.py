"""图片工作台（AI Studio）REST 接口。

替代前端原本直连 IndexedDB 的数据层，提供：
- 图片资产：上传（转存 TOS）/ 批量取元数据 / 删除
- 任务：批量 upsert / 分页读 / 删除
- 策划会话：批量 upsert / 分页读 / 删除
- 同源取图：给 canvas 用的字节流（跨域图会污染 canvas，导致 toDataURL 抛异常）

鉴权：全部依赖 ERP 的 JWT（前端在 iframe 里通过 postMessage 从父页面拿到 token）。
"""
import json
import logging
import re

from jose import jwt
from typing import List, Optional

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from starlette.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from config import get_settings
from database.database import get_db
from dependencies import PermissionChecker, get_current_user
from models.user import User
from services import ai_studio_service as S

logger = logging.getLogger(__name__)

# 业务接口统一要求 image_workbench:use（2026-12-09 从 AI生图 拆出的独立权限码）。
# 代理端点不能挂这个依赖：它的 Authorization 已被上游占位 Key 占用，
# 身份走 X-ERP-Token，因此单独用 proxy_router 挂载并在函数内手动校验。
USE_PERM = PermissionChecker("image_workbench:use")
router = APIRouter(
    prefix="/api/ai-studio",
    tags=["图片工作台"],
    dependencies=[Depends(USE_PERM)],
)
proxy_router = APIRouter(prefix="/api/ai-studio", tags=["图片工作台"])

MEDIA_MAX_BYTES = 30 * 1024 * 1024
# 代理请求体上限（参考图 base64 可能较大，但 25MB 足够一次生成请求）
PROXY_MAX_BYTES = 25 * 1024 * 1024
# 代理读超时：出图经常要 1~3 分钟，短了会误判失败
PROXY_READ_TIMEOUT = 300


class ItemsBody(BaseModel):
    """批量写入体（前端 putTask / 导入共用）"""
    items: List[dict] = Field(default_factory=list)


class ImportBody(BaseModel):
    """从产品库导入参考图：一批图片地址"""
    urls: List[str] = Field(default_factory=list)


def _err(e: S.AIStudioError) -> HTTPException:
    return HTTPException(status_code=getattr(e, "status_code", 400) or 400, detail=str(e))


# ============ 配置 ============

@router.get("/config")
def get_config(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """前端启动时拉取：告诉它走服务端中转（Key 不下发），以及并发/模型信息。"""
    s = get_settings()
    # 设置文档当前版本：前端用它判断"别人有没有改过配置"，决定是否重新拉取
    from services import ai_studio_settings_service as _SS
    try:
        _settings_version = _SS.current_version(db, getattr(current_user, "tenant_id", 0) or 0)
    except Exception:  # 配置表还没建时不能把启动接口打挂
        _settings_version = 0
    return {
        "provider": "relay",
        "model": s.IMAGE_RELAY_MODEL,
        "label": s.IMAGE_RELAY_LABEL,
        "concurrency": s.IMAGE_RELAY_CONCURRENCY,
        "server_key": True,          # Key 只在服务端，前端不要渲染 Key 输入框
        "proxy_path": "/api/ai-studio/proxy/image/v1",
        "settings_version": _settings_version,
        "user": {
            "id": current_user.id,
            "name": getattr(current_user, "username", None) or getattr(current_user, "name", None),
            "tenant_id": current_user.tenant_id,
            "is_admin": S.is_admin(db, current_user),
            # 删除能力：决定工作台里「删除记录 / 清空历史 / 清空资产」按钮是否展示与可点。
            # 前端只做展示控制，真正的拦截在 DELETE 接口上的 image_workbench:delete 依赖。
            "can_delete": _has_permission(db, current_user, "image_workbench:delete"),
        },
    }


# ============ 图片资产 ============

@router.post("/assets")
async def upload_asset(
    file: UploadFile = File(...),
    client_key: str = Form(...),
    source: str = Form("upload"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="图片内容为空")
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="单张图片不能超过 20MB")
    try:
        row = S.upsert_asset(
            db, current_user, client_key=client_key, data=data,
            filename=file.filename or "image.png",
            source=source, mime=file.content_type,
        )
    except S.AIStudioError as e:
        raise _err(e)
    except Exception as e:  # noqa: BLE001 TOS 故障单独提示，别让前端以为是参数问题
        logger.error("[图片工作台] 资产上传失败: %s", e)
        raise HTTPException(status_code=502, detail=f"图片转存失败：{e}")
    return {"success": True, "data": row}


@router.get("/assets")
def list_assets(
    ids: Optional[str] = Query(None, description="逗号分隔的 client_key 列表"),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    keys = [k for k in (ids or "").split(",") if k.strip()] if ids else None
    rows = S.list_assets(db, current_user, keys=keys, limit=limit, offset=offset)
    return {"items": rows, "count": len(rows)}


@router.get("/assets/ids")
def list_asset_ids(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """只返回本人图片 id 列表。前端启动时用它清理孤儿图，不接受管理员越权口径。"""
    ids = S.list_asset_ids(db, current_user)
    return {"ids": ids, "count": len(ids)}


@router.get("/assets/referenced-ids")
def list_referenced_ids(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """本人全部有效任务引用到的图片 id 并集（孤儿清理的判断依据）。

    分页后前端只加载前 N 条任务，不能再拿「已加载任务」推断引用集合，
    否则未加载任务引用的图片会被误删。这里一次性给出完整集合。
    """
    ids = S.list_referenced_asset_ids(db, current_user)
    return {"ids": ids, "count": len(ids)}


@router.get("/products")
def search_products(
    keyword: str = Query("", description="产品编码或名称模糊搜索"),
    limit: int = Query(24, ge=1, le=60),
    offset: int = Query(0, ge=0),
    include_no_image: bool = Query(False, description="绑定产品场景：包含无图产品"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """产品库搜索：默认只返回带图的产品（工作台参考图来源）；绑定产品可含无图产品。"""
    return S.search_products(
        db, current_user, keyword=keyword, limit=limit, offset=offset,
        include_no_image=include_no_image,
    )


@router.get("/products/{product_code}/listings")
def product_listings(
    product_code: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """产品在各店铺的在线 Listing：标题按店铺本地化，选图后要按店铺取标题。"""
    try:
        return S.list_product_listings(db, current_user, product_code)
    except S.AIStudioError as e:
        raise _err(e)


@router.post("/assets/import")
async def import_assets(
    body: ImportBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """把产品图片转为工作台资产：自有 CDN 直接引用，外部图床由服务端转存 TOS。"""
    try:
        return S.import_assets_from_urls(db, current_user, body.urls)
    except S.AIStudioError as e:
        raise _err(e)


@router.delete("/assets", dependencies=[Depends(PermissionChecker("image_workbench:delete"))])
async def clear_assets(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"deleted": S.clear_assets(db, current_user)}


@router.delete("/assets/{client_key}", dependencies=[Depends(PermissionChecker("image_workbench:delete"))])
async def delete_asset(
    client_key: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"deleted": S.delete_asset(db, current_user, client_key)}


# ---- 缩略图：本地缩放 + 进程内缓存 ----
# 背景：TOS 图片处理未开通（TOS_IMAGE_PROCESS_ENABLED=False）时，前端请求
# `/media/<id>?w=720` 会被忽略，直接返回原图（单张数 MB）。任务卡片一屏 8 张
# 就是几十 MB，实测首屏图片 15s 才加载完。
# 这里在服务端按 w 缩放并缓存：首次仍要拉原图，之后同一张图直接命中内存。
_THUMB_CACHE: dict[str, tuple[bytes, str]] = {}
_THUMB_CACHE_MAX = 400


def _shrink_image(content: bytes, w: int) -> bytes:
    """按宽度等比缩小；已经是小图则原样返回。失败时回退原图（不阻断展示）。"""
    try:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(content))
        if img.width <= w:
            return content
        ratio = w / float(img.width)
        img = img.resize((w, max(1, int(img.height * ratio))), Image.LANCZOS)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=82, optimize=True)
        return buf.getvalue()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[图片工作台] 缩略图生成失败，回退原图: %s", exc)
        return content


@router.get("/media/{client_key}")
async def get_media(
    client_key: str,
    w: Optional[int] = Query(None, ge=32, le=2048, description="可选：按宽度取缩略图"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """同源回传图片字节。

    前端 canvas 需要「同源」图片才能 toDataURL（跨域会被标记 tainted 抛 SecurityError），
    所以凡是进 canvas 的图都走这里，展示用的 <img src> 仍直连 TOS CDN。
    """
    row = S.get_asset(db, current_user, client_key)
    if row is None:
        raise HTTPException(status_code=404, detail="图片不存在或无权访问")

    # 缩略图缓存命中：同一张图在有效期内不再回源 TOS
    cache_key = f"{client_key}:{w}" if w else ""
    if cache_key and cache_key in _THUMB_CACHE:
        cached_body, cached_type = _THUMB_CACHE[cache_key]
        return Response(
            content=cached_body, media_type=cached_type,
            headers={"Cache-Control": "private, max-age=86400", "X-AI-Studio-Media": "thumb-cache"},
        )

    candidates = []
    # 桶未开通图片处理时，x-tos-process 会返回 400；开关关闭就直接取原图，避免每次多打一次失败请求
    if w and getattr(get_settings(), "TOS_IMAGE_PROCESS_ENABLED", False):
        candidates.append(row.url + ("&" if "?" in row.url else "?") + f"x-tos-process=img/resize,w_{w}")
    candidates.append(row.url)  # 兜底：桶未开通图片处理时直取原图

    content = b""
    ctype = ""
    last_err = None
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=15, read=90, write=90, pool=15),
        follow_redirects=True, trust_env=False,
    ) as client:
        for url in candidates:
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                content = resp.content
                ctype = resp.headers.get("content-type", "").split(";")[0].strip()
                break
            except httpx.HTTPError as e:
                last_err = e
                continue
    if not content:
        logger.warning("[图片工作台] 取图失败: %s -> %s", client_key[:12], last_err)
        raise HTTPException(status_code=502, detail="图片下载失败")

    if len(content) > MEDIA_MAX_BYTES:
        raise HTTPException(status_code=413, detail="图片过大")
    if not ctype.startswith("image/"):
        ctype = row.mime or "application/octet-stream"

    # 缩略图：TOS 图片处理关闭时由服务端缩放（CPU 密集，放线程池，别阻塞事件循环）
    if w and content:
        content = await run_in_threadpool(_shrink_image, content, w)
        ctype = "image/jpeg"
        if cache_key and len(_THUMB_CACHE) < _THUMB_CACHE_MAX:
            _THUMB_CACHE[cache_key] = (content, ctype)
    return Response(
        content=content, media_type=ctype,
        headers={"Cache-Control": "private, max-age=86400", "X-AI-Studio-Media": "1"},
    )


# ============ 任务 ============

@router.get("/tasks")
def list_tasks(
    limit: int = Query(20, ge=1, le=200, description="每页条数"),
    offset: int = Query(0, ge=0, description="偏移量 = (页码-1) * limit"),
    workflow: Optional[str] = Query(None),
    project_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None, description="running/done/error"),
    product_code: Optional[str] = Query(None),
    product_name: Optional[str] = Query(None, description="产品名称（精确匹配，来自 facets.product_names，旧数据回退 product_title）"),
    product_title: Optional[str] = Query(None, description="兼容旧参数：商品标题（服务端按 product_name -> product_title 回退匹配）"),
    favorite: Optional[bool] = Query(None),
    aspect: Optional[str] = Query(None, description="square/landscape/portrait"),
    keyword: Optional[str] = Query(None, description="提示词模糊搜索"),
    created_from: Optional[str] = Query(None, description="起始日期 YYYY-MM-DD"),
    created_to: Optional[str] = Query(None, description="结束日期 YYYY-MM-DD"),
    scope: str = Query("mine", pattern="^(mine|tenant)$",
                       description="mine=只看本人（默认，管理员同样适用）；tenant=管理员看整租户"),
    bound: Optional[bool] = Query(None, description="是否已绑定产品：true=已绑定 / false=未绑定"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """任务分页列表（传统 offset 分页，稳定排序 created_at DESC, id DESC）。"""
    kw = dict(
        scope=scope, workflow=workflow, project_id=project_id, status=status,
        product_code=product_code, product_name=product_name, product_title=product_title,
        favorite=favorite, aspect=aspect,
        keyword=keyword, created_from=created_from, created_to=created_to,
        bound=bound,
    )
    items = S.list_tasks(db, current_user, limit=limit, offset=offset, **kw)
    return {
        "items": items,
        "count": len(items),
        "total": S.count_tasks(db, current_user, **kw),
        "limit": limit,
        "offset": offset,
        "scope": scope,
    }


@router.get("/tasks/facets")
def task_facets(
    scope: str = Query("mine", pattern="^(mine|tenant)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """筛选候选值：同 scope 全量统计，不随已选条件变化（不能拿当前页推导）。"""
    return S.task_facets(db, current_user, scope=scope)


@router.post("/tasks")
async def upsert_tasks(
    body: ItemsBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        saved = S.upsert_tasks(db, current_user, body.items)
    except S.AIStudioError as e:
        raise _err(e)
    return {"saved": saved, "count": len(saved)}


@router.delete("/tasks", dependencies=[Depends(PermissionChecker("image_workbench:delete"))])
async def clear_tasks(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"deleted": S.clear_tasks(db, current_user)}


@router.get("/tasks/{task_client_id}")
async def get_task(
    task_client_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """单任务详情（payload 原文 + 输入/输出资产元信息）。

    媒体任务中心「复用配置」用：拉原任务 prompt/params/参考图 URL 填入首页输入。
    权限与任务列表一致：本人或同租户管理员；跨租户 404。
    """
    try:
        return {"data": S.get_task_detail(db, current_user, task_client_id)}
    except S.AIStudioError as e:
        raise _err(e)


class BindProductBody(BaseModel):
    product_id: int
    image_type: Optional[str] = None  # 兼容旧调用保留；实际始终按任务记录自动区分 Listing/A+


class BatchBindProductBody(BaseModel):
    task_client_ids: List[str]
    product_id: int
    # 已绑定任务处理方式：skip=跳过保留原绑定（默认）/ rebind=换绑到所选产品
    bound_mode: Optional[str] = None


@router.post("/tasks/batch-bind-product")
def batch_bind_task_product(
    body: BatchBindProductBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """多选任务批量绑定同一产品：每条任务按自身记录自动区分 Listing/A+；已绑定任务按 bound_mode 处理。

    首条任务不存在/不可见返回 404；其余任务逐条返回结果（不可见任务记 failed，不泄露其绑定信息）。
    """
    try:
        data = S.bind_tasks_to_product(
            db, current_user, body.task_client_ids, body.product_id, body.bound_mode,
        )
    except S.AIStudioError as e:
        raise _err(e)
    return {"success": True, "data": data}


class BatchUnbindBody(BaseModel):
    task_client_ids: List[str]


@router.post("/tasks/batch-unbind-product")
def batch_unbind_task_product(
    body: BatchUnbindBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """多选任务批量解除产品绑定（已绑定任务选中时使用）。

    首条任务不存在/不可见返回 404；其余任务逐条返回结果（不存在任务记 failed）。
    """
    try:
        data = S.unbind_tasks_from_product(db, current_user, body.task_client_ids)
    except S.AIStudioError as e:
        raise _err(e)
    return {"success": True, "data": data}


@router.post("/tasks/{task_client_id}/bind-product")
def bind_task_product(
    task_client_id: str,
    body: BindProductBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """把已生成任务的图片绑定到指定产品（产品详情「图片资产」展示）。"""
    try:
        data = S.bind_task_to_product(
            db, current_user, task_client_id, body.product_id, body.image_type,
        )
    except S.AIStudioError as e:
        raise _err(e)
    return {"success": True, "data": data}


@router.delete("/tasks/{task_client_id}/bind-product")
def unbind_task_product(
    task_client_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """解除任务图片与产品的绑定。"""
    try:
        data = S.unbind_task_from_product(db, current_user, task_client_id)
    except S.AIStudioError as e:
        raise _err(e)
    return {"success": True, "data": data}


@router.delete("/tasks/{client_id}", dependencies=[Depends(PermissionChecker("image_workbench:delete"))])
async def delete_task(
    client_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"deleted": S.delete_task(db, current_user, client_id)}


@router.get("/tasks/{task_client_id}/assets")
async def list_task_assets(
    task_client_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """任务的图片资产（按 role 分组：output/input/reference/edit_source/mask）。

    权限与任务本身一致；跨租户或非本人非管理员一律 404。
    """
    try:
        return S.list_task_assets(db, current_user, task_client_id)
    except S.AIStudioError as e:
        raise _err(e)


@router.get("/assets/{client_key}/tasks")
async def list_asset_tasks(
    client_key: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """反查某张图被哪些（有权访问的）任务引用过。"""
    try:
        items = S.list_asset_tasks(db, current_user, client_key)
    except S.AIStudioError as e:
        raise _err(e)
    return {"items": items, "count": len(items)}


# ============ 策划会话 ============

@router.get("/projects")
def list_projects(
    limit: int = Query(10, ge=1, le=200, description="每页条数"),
    offset: int = Query(0, ge=0, description="偏移量 = (页码-1) * limit"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """策划历史（分页 + 摘要卡片）：同租户按角色自动决定范围，不需要切换。"""
    items = S.list_projects(db, current_user, limit=limit, offset=offset)
    return {
        "items": items,
        "count": len(items),
        "total": S.count_projects(db, current_user),
        "limit": limit,
        "offset": offset,
    }


@router.get("/projects/{client_id}")
def get_project(
    client_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """策划详情（完整内容）：点击卡片后才请求。同租户可读，跨租户 404。"""
    item = S.get_project(db, current_user, client_id)
    if item is None:
        raise HTTPException(status_code=404, detail="策划不存在或无权访问")
    return item


@router.post("/projects")
async def upsert_projects(
    body: ItemsBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        saved = S.upsert_projects(db, current_user, body.items)
    except S.AIStudioError as e:
        raise _err(e)
    return {"saved": saved, "count": len(saved)}


@router.delete("/projects", dependencies=[Depends(PermissionChecker("image_workbench:delete"))])
async def clear_projects(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"deleted": S.clear_projects(db, current_user)}


@router.delete("/projects/{client_id}", dependencies=[Depends(PermissionChecker("image_workbench:delete"))])
async def delete_project(
    client_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"deleted": S.delete_project(db, current_user, client_id)}


# ============ 统计 ============

@router.get("/stats")
def get_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return S.stats(db, current_user)


# ============ 服务端密钥（管理员托管）+ 出图代理 ============

class ServerConfigBody(BaseModel):
    """管理员保存托管配置。api_key 留空表示沿用原值（只改地址/模型）。

    slot 是用途（image/planner/editor）——图片生成与 AI 策划各自一套上游与 Key，
    互不覆盖。旧客户端不传 slot 时按 image 处理。
    """
    slot: Optional[str] = None
    provider: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None


@router.get("/server-config")
def get_server_config(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """所有登录用户都能读：只说明哪些提供方已托管，Key 只回显尾号。"""
    return S.list_server_config(db, current_user)


@router.put("/server-config")
async def put_server_config(
    body: ServerConfigBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not S.is_admin(db, current_user):
        raise HTTPException(status_code=403, detail="仅管理员可修改服务端密钥")
    try:
        return S.upsert_server_config(
            db, current_user,
            slot=body.slot, provider=body.provider,
            base_url=body.base_url, api_key=body.api_key, model=body.model,
        )
    except S.AIStudioError as e:
        raise _err(e)


def _join_upstream_url(base_url: str, path: str) -> str:
    """把上游 base 与转发路径拼起来，避免出现 `/v1/v1/...` 这类重复前缀。

    前端拿到的代理基址固定带 `/v1`（火山是 `/api/v3`），请求路径通常也带同一前缀
    （`v1/responses`、`v1/images/generations`）；而上游 base 往往本身就以 `/v1` 结尾。
    直接字符串相加会得到 `.../v1` + `v1/responses` = `/v1/v1/responses`（上游 404
    "Invalid URL"）。这里做一次前缀去重。
    """
    base = str(base_url or "").strip().rstrip("/")
    rel = str(path or "").lstrip("/")
    for suffix in ("api/v3", "v1"):
        if base.endswith("/" + suffix) and rel.startswith(suffix + "/"):
            rel = rel[len(suffix) + 1:]
            break
    if not base:
        return "/" + rel
    return f"{base}/{rel}" if rel else base


@proxy_router.api_route("/proxy/{provider}/{path:path}", methods=["POST"])
async def proxy_provider(
    provider: str,
    path: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """把前端的模型请求转发到上游，并在服务端注入 Authorization。

    `provider` 这个路径段既可以是**用途槽位**（image/planner/editor，新前端用），
    也可以是**提供方名**（relay/openai/…，兼容旧链接），解析顺序由
    `resolve_proxy_target` 决定：先按槽位，再按提供方兜底。

    前端拿到的配置里 Key 只是一个占位符，真实 Key 永远不下发浏览器。
    路径走白名单（PROXY_PATH_PATTERN），避免变成任意上游转发通道。

    鉴权：这里的 Authorization 已经被占位 Key 占用，所以 ERP 身份改从
    `X-ERP-Token` 头取（前端统一在 fetch 层注入）；没有它就 401。
    """
    current_user = _resolve_proxy_user(request, db)
    _require_workbench_permission(db, current_user)
    if not re.match(S.PROXY_PATH_PATTERN, path):
        raise HTTPException(status_code=404, detail=f"不支持的代理路径：{path}")

    tenant_id = getattr(current_user, "tenant_id", 0) or 0
    target = S.resolve_proxy_target(db, tenant_id, provider)
    if target is None:
        raise HTTPException(status_code=400, detail="该用途尚未配置服务端密钥，请联系管理员")

    payload = await request.body()
    if len(payload) > PROXY_MAX_BYTES:
        raise HTTPException(status_code=413, detail="请求体过大")

    # 安全修补（2026-12-04 P0）：模型只能由服务端配置决定，**强制覆盖**前端传来的 model。
    # 旧实现是"body 里没模型才补"，普通用户仍可传任意 model 改变实际调用的模型，
    # 与验收标准「不能改变实际模型」冲突。没有配置模型时直接拒绝，不做兜底。
    if payload[:1] in (b"{", b"["):
        try:
            body_json = json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            body_json = None
        if isinstance(body_json, dict):
            configured_model = str(target.get("model") or "").strip()
            if not configured_model:
                raise HTTPException(
                    status_code=400,
                    detail="该用途尚未配置模型，请联系管理员在服务端配置",
                )
            body_json["model"] = configured_model
            payload = json.dumps(body_json, ensure_ascii=False).encode("utf-8")

    url = _join_upstream_url(target["base_url"], path)
    headers = {
        "Authorization": f"Bearer {target['api_key']}",
        "Content-Type": request.headers.get("content-type", "application/json"),
        "Accept": request.headers.get("accept", "application/json"),
    }
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=15, read=PROXY_READ_TIMEOUT, write=60, pool=15),
            follow_redirects=True,
            trust_env=False,
        ) as client:
            resp = await client.request(request.method, url, content=payload, headers=headers)
    except httpx.TimeoutException:
        logger.warning("[图片工作台] 代理超时 provider=%s path=%s", provider, path)
        raise HTTPException(status_code=504, detail="上游模型响应超时")
    except httpx.HTTPError as e:
        logger.warning("[图片工作台] 代理失败 provider=%s path=%s err=%s", provider, path, e)
        raise HTTPException(status_code=502, detail="上游模型连接失败")

    media_type = resp.headers.get("content-type", "application/json").split(";")[0].strip()
    return Response(content=resp.content, status_code=resp.status_code, media_type=media_type)


def _has_permission(db: Session, user: User, code: str) -> bool:
    """RBAC 判定（admin 直通）。供非 Depends 场景复用（代理端点、/config 的能力下发）。"""
    role_id = getattr(user, "role_id", None)
    if not role_id:
        return False
    role = db.execute(text("""
        SELECT code FROM roles WHERE id = :rid AND deleted_at IS NULL
    """), {"rid": role_id}).fetchone()
    if role and role[0] == "admin":
        return True
    return db.execute(text("""
        SELECT 1
        FROM role_permissions rp
        JOIN permissions p ON rp.permission_id = p.id AND p.deleted_at IS NULL
        WHERE rp.role_id = :rid AND rp.deleted_at IS NULL AND p.code = :code
        LIMIT 1
    """), {"rid": role_id, "code": code}).fetchone() is not None


def _require_workbench_permission(db: Session, user: User) -> None:
    """代理端点的权限校验（不能复用 Depends(PermissionChecker)，原因见 router 定义）。

    规则与 PermissionChecker 保持一致：admin 角色直通，其余按 RBAC 查 image_workbench:use。
    """
    if not _has_permission(db, user, "image_workbench:use"):
        raise HTTPException(status_code=403, detail="缺少权限: image_workbench:use")


def _resolve_proxy_user(request: Request, db: Session) -> User:
    """从 X-ERP-Token（或非占位符的 Authorization）解析 ERP 用户。"""
    token = (request.headers.get("x-erp-token") or "").strip()
    if not token:
        auth = (request.headers.get("authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            candidate = auth[7:].strip()
            if candidate and "server-managed" not in candidate:
                token = candidate
    if not token:
        raise HTTPException(status_code=401, detail="缺少 ERP 登录态")

    try:
        payload = jwt.decode(token, get_settings().SECRET_KEY, algorithms=[get_settings().ALGORITHM])
    except Exception:  # noqa: BLE001 - 过期/伪造都统一 401
        raise HTTPException(status_code=401, detail="ERP 登录态无效或已过期")

    user_id = payload.get("uid")
    tenant_id = payload.get("tid")
    username = payload.get("sub")
    if user_id is None and username is None:
        raise HTTPException(status_code=401, detail="ERP 登录态缺少用户信息")

    from services.auth_service import get_user_by_identity
    user = get_user_by_identity(
        db,
        user_id=int(user_id) if user_id is not None else None,
        tenant_id=int(tenant_id) if tenant_id is not None else None,
        username=username,
    )
    if user is None:
        raise HTTPException(status_code=401, detail="登录用户不存在")
    return user
