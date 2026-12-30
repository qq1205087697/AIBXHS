"""文件上传路由（图片/视频上传到火山引擎 TOS）

性能说明（2026-12-08）：
此前视频上传是「整块读入内存 + 事件循环内同步调 TOS 单次 PUT」，存在两个问题：
1. TOS 传输期间同步阻塞 asyncio 事件循环，整个后端其他请求全部卡住；
2. 浏览器→后端→TOS 双跳串在一个 HTTP 请求里，总耗时超过前置网关
   （nginx 默认 proxy_read_timeout 60s）就会 504。
现改为：请求体流式落盘（省内存、可边传边校验大小）+ asyncio.to_thread 中
执行 TOS 分片并发上传（task_num=3，缩短第二跳耗时），事件循环不再被阻塞。
nginx 侧仍需调大 proxy_read_timeout（建议 300s），见运维配置。
"""
import asyncio
import logging
import os
import tempfile

from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Depends
from pydantic import BaseModel
from dependencies import PermissionChecker, get_current_user
from models.user import User
from services import tos_service

router = APIRouter(prefix="/api/upload", tags=["upload"])
logger = logging.getLogger(__name__)

# 允许的图片/视频扩展名
ALLOWED_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
ALLOWED_VIDEO_EXT = {".mp4", ".mov", ".avi", ".wmv", ".flv", ".mkv", ".webm"}

# 文件大小限制
MAX_IMAGE_SIZE = 10 * 1024 * 1024      # 10MB
MAX_VIDEO_SIZE = 200 * 1024 * 1024     # 200MB


def _get_ext(filename: str) -> str:
    import os
    _, ext = os.path.splitext(filename or "")
    return ext.lower()


@router.post("/image")
async def upload_image(
    file: UploadFile = File(...),
    custom_name: str = Form(""),
    subdir: str = Form("images"),
    current_user: User = Depends(get_current_user),
):
    """上传图片到 TOS，返回公网访问 URL

    :param custom_name: 自定义文件名（如产品编码），不含扩展名
    :param subdir: TOS 子目录（默认 images）
    """
    ext = _get_ext(file.filename or "")
    if ext not in ALLOWED_IMAGE_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的图片格式 {ext or '未知'}，支持: {', '.join(ALLOWED_IMAGE_EXT)}"
        )

    file_bytes = await file.read()
    if len(file_bytes) > MAX_IMAGE_SIZE:
        raise HTTPException(status_code=400, detail="图片大小不能超过 10MB")
    if not file_bytes:
        raise HTTPException(status_code=400, detail="图片内容为空")

    upload_name = file.filename or "image.jpg"
    try:
        # 兼容伪装成 .jpg 的 HEIC/HEIF（浏览器无法直接显示），统一转成 JPEG 后再上传
        from services.image_utils import is_heic, heic_to_jpeg
        if is_heic(file_bytes):
            try:
                file_bytes = await asyncio.to_thread(heic_to_jpeg, file_bytes)
                upload_name = os.path.splitext(upload_name)[0] + ".jpg"
            except Exception as conv_err:
                raise HTTPException(status_code=400, detail=f"HEIC 图片转换失败: {conv_err}")
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("图片格式检测异常（按原格式上传）: %s", e)

    try:
        # 图片体积小（≤10MB），整块传输即可；但必须放线程池，避免阻塞事件循环
        url = await asyncio.to_thread(
            tos_service.upload_image,
            file_bytes, upload_name,
            custom_name.strip() if custom_name else "",
            subdir=(subdir.strip().strip("/") or "images"),
        )
        return {
            "success": True,
            "message": "图片上传成功",
            "data": {
                "url": url,
                "filename": file.filename,
                "size": len(file_bytes),
            }
        }
    except RuntimeError as e:
        logger.error("图片上传失败: %s", e)
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error("图片上传失败: %s", e)
        raise HTTPException(status_code=500, detail=f"图片上传失败: {e}")


@router.post("/video")
async def upload_video(
    file: UploadFile = File(...),
    custom_name: str = Form(""),
    current_user: User = Depends(get_current_user),
):
    """上传视频到 TOS，返回公网访问 URL

    :param custom_name: 自定义文件名（如产品编码），不含扩展名
    """
    ext = _get_ext(file.filename or "")
    if ext not in ALLOWED_VIDEO_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的视频格式 {ext or '未知'}，支持: {', '.join(ALLOWED_VIDEO_EXT)}"
        )

    # 流式落盘：不整块占用内存，且边接收边校验大小（超限立刻断开，不让用户白等）
    tmp_fd, tmp_path = tempfile.mkstemp(prefix="upload_video_", suffix=ext or ".mp4")
    size = 0
    try:
        with os.fdopen(tmp_fd, "wb") as buf:
            while True:
                chunk = await file.read(1 << 20)  # 1MB
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_VIDEO_SIZE:
                    raise HTTPException(status_code=400, detail="视频大小不能超过 200MB")
                buf.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="视频内容为空")

        try:
            # TOS 分片并发上传放到线程池执行，事件循环不被阻塞（否则整个系统跟着卡）
            url = await asyncio.to_thread(
                tos_service.upload_video_from_path,
                tmp_path, file.filename or "video.mp4",
                custom_name.strip() if custom_name else "",
            )
            return {
                "success": True,
                "message": "视频上传成功",
                "data": {
                    "url": url,
                    "filename": file.filename,
                    "size": size,
                }
            }
        except RuntimeError as e:
            logger.error("视频上传失败: %s", e)
            raise HTTPException(status_code=500, detail=str(e))
        except Exception as e:
            logger.error("视频上传失败: %s", e)
            raise HTTPException(status_code=500, detail=f"视频上传失败: {e}")
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


class DeleteFileRequest(BaseModel):
    file_url: str


@router.post("/delete")
async def delete_upload_file(
    data: DeleteFileRequest,
    current_user: User = Depends(PermissionChecker("media:delete")),
):
    """根据 URL 删除 TOS 上的文件（仅管理员/已授予删除媒体权限的角色）"""
    if not data.file_url:
        raise HTTPException(status_code=400, detail="缺少文件 URL")
    success = tos_service.delete_file(data.file_url)
    if not success:
        raise HTTPException(status_code=500, detail="删除文件失败")
    return {"success": True, "message": "删除成功"}
