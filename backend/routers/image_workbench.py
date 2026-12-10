"""图片工作台（amazon-image-studio 子应用）的后端支撑路由。

子应用是独立的纯前端 SPA，构建产物托管在 backend/static/image-workbench/，
与本项目 AI 生图模块没有任何代码或数据耦合。本模块只复刻它原部署（nginx）里
具备的两条**同源转发**能力，缺了它们部分出图通道会在浏览器侧失效：

1. GET /image-proxy/  —— 图片下载代理
   阿里云百炼 Qwen-Image / 火山等返回的结果图托管在 OSS 上且不带 CORS 响应头，
   浏览器 fetch 转 base64 会被拦截。子应用把图片地址放在请求头 X-Image-Url，
   请求同源 /image-proxy/，由服务端代取后原样回传。

2. POST /api-proxy/{path} —— API 请求代理（可选，默认关闭）
   子应用设置里的「API 代理」开关打开后，不直连上游 API，而是 POST 同源
   /api-proxy/...，由服务端转发。只有 .env 配了 IMAGE_WORKBENCH_API_PROXY_URL
   才启用；只放行 4 条 OpenAI 兼容路径，避免变成通用代理。
"""
import logging
import re
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from config import get_settings

logger = logging.getLogger(__name__)

router = APIRouter(tags=["图片工作台"])

# 图片代理默认白名单（后缀匹配）：火山引擎 / 阿里云百炼结果图域名。
# 可在 .env 的 IMAGE_WORKBENCH_IMAGE_PROXY_HOSTS 追加（逗号分隔）。
DEFAULT_IMAGE_PROXY_HOSTS = (
    "volces.com",
    "volcengine.com",
    "aliyuncs.com",
    "aliyun.com",
)

IMAGE_PROXY_MAX_BYTES = 30 * 1024 * 1024

# API 代理放行路径，与原 nginx 配置一致：可带 v1/ 前缀，只允许 POST
_API_PROXY_PATH_RE = re.compile(
    r"^(v1/)?(images/generations|images/edits|responses|chat/completions)$"
)

# 透传给上游的请求头（其余一律丢弃，避免把浏览器指纹/站点 cookie 带给上游）
_API_PROXY_PASS_HEADERS = {
    "authorization",
    "content-type",
    "accept",
    "openai-beta",
    "openai-organization",
    "openai-project",
    "x-api-key",
}


def _allowed_image_hosts() -> set:
    settings = get_settings()
    raw = (settings.IMAGE_WORKBENCH_IMAGE_PROXY_HOSTS or "").strip()
    hosts = set(DEFAULT_IMAGE_PROXY_HOSTS)
    if raw:
        hosts.update(p.strip().lower().lstrip(".") for p in raw.split(",") if p.strip())
    return hosts


def _host_allowed(host: str) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in _allowed_image_hosts())


@router.get("/image-proxy/")
async def image_proxy(request: Request):
    """代取图片字节（仅 GET）。地址由请求头 X-Image-Url 指定，域名白名单校验。"""
    raw_url = (request.headers.get("x-image-url") or "").strip()
    if not raw_url:
        raise HTTPException(status_code=400, detail="缺少 X-Image-Url 请求头")

    parsed = urlparse(raw_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise HTTPException(status_code=400, detail="仅支持 https 图片地址")
    if not _host_allowed(parsed.hostname):
        raise HTTPException(
            status_code=403,
            detail=f"该图片域名不在白名单内（{parsed.hostname}）",
        )

    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            resp = await client.get(raw_url)
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "").split(";")[0].strip()
            data = resp.content
    except httpx.HTTPError as e:
        logger.warning(f"[图片工作台] 代理取图失败: {parsed.hostname} err={e}")
        raise HTTPException(status_code=502, detail="图片下载失败，请重试")

    if len(data) > IMAGE_PROXY_MAX_BYTES:
        raise HTTPException(status_code=413, detail="图片过大")
    if not content_type.startswith("image/"):
        content_type = "application/octet-stream"

    return Response(
        content=data,
        media_type=content_type,
        headers={"X-Image-Proxy": "1", "Cache-Control": "no-store"},
    )


@router.post("/api-proxy/{path:path}")
async def api_proxy(path: str, request: Request):
    """API 请求代理（仅 POST）。上游由 IMAGE_WORKBENCH_API_PROXY_URL 配置，未配置即关闭。"""
    path = (path or "").lstrip("/")
    if not _API_PROXY_PATH_RE.match(path):
        raise HTTPException(status_code=403, detail="该路径不允许经代理访问")

    upstream = (get_settings().IMAGE_WORKBENCH_API_PROXY_URL or "").strip().rstrip("/")
    if not upstream:
        raise HTTPException(
            status_code=503,
            detail="API 代理未启用（后端未配置 IMAGE_WORKBENCH_API_PROXY_URL）",
        )

    # 同源校验：浏览器跨站发起时 Origin 与本站不同，直接拒绝（降低被外部页面滥用的风险）
    origin = request.headers.get("origin")
    if origin:
        origin_host = urlparse(origin).hostname
        if origin_host and origin_host != request.url.hostname:
            raise HTTPException(status_code=403, detail="不允许跨站调用 API 代理")

    body = await request.body()
    headers = {
        k: v for k, v in request.headers.items()
        if k.lower() in _API_PROXY_PASS_HEADERS
    }
    target = f"{upstream}/{path}"

    client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=30, read=900, write=900, pool=30),
        follow_redirects=False,
    )
    try:
        upstream_req = client.build_request("POST", target, headers=headers, content=body)
        resp = await client.send(upstream_req, stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        logger.warning(f"[图片工作台] API 代理请求失败: {path} err={e}")
        raise HTTPException(status_code=502, detail="上游接口请求失败")

    async def _stream():
        try:
            async for chunk in resp.aiter_raw():
                yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    resp_headers = {}
    for k in ("content-type", "x-request-id", "openai-processing-ms"):
        v = resp.headers.get(k)
        if v:
            resp_headers[k] = v
    resp_headers["Cache-Control"] = "no-store"

    return StreamingResponse(
        _stream(),
        status_code=resp.status_code,
        headers=resp_headers,
    )
