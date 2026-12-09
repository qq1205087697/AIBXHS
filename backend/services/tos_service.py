"""火山引擎 TOS 对象存储服务

封装 TOS 文件上传、删除等操作。配置项见 backend/.env（TOS_ACCESS_KEY 等）。
"""
import hashlib
import logging
import os
import threading
import uuid
from collections import OrderedDict
from datetime import datetime
from typing import Optional

from config import get_settings

logger = logging.getLogger(__name__)

# 全局缓存 TOS 客户端实例（按需懒加载）
_tos_client = None
_tos_client_lock = threading.Lock()  # 懒加载可能被多个线程并发触发（上传已改为线程池执行）

# 内容寻址去重：sha256(digest) -> 公网 URL（进程内缓存，省掉重复 HEAD 探测）
_DEDUP_CACHE: "OrderedDict[str, str]" = OrderedDict()
_DEDUP_CACHE_MAX = 512
# 去重对象名的固定前缀，便于删除时识别「可能被多任务共享」的对象
DEDUP_NAME_PREFIX = "sha256-"


def _get_tos_client():
    """获取 TOS 客户端实例（懒加载，全局复用，线程安全）"""
    global _tos_client
    if _tos_client is not None:
        return _tos_client

    with _tos_client_lock:
        if _tos_client is not None:
            return _tos_client

        settings = get_settings()
        if not all([settings.TOS_ACCESS_KEY, settings.TOS_SECRET_KEY,
                    settings.TOS_ENDPOINT, settings.TOS_REGION, settings.TOS_BUCKET]):
            raise RuntimeError(
                "TOS 配置不完整，请在 backend/.env 中填写 TOS_ACCESS_KEY、TOS_SECRET_KEY、"
                "TOS_ENDPOINT、TOS_REGION、TOS_BUCKET"
            )

        try:
            import tos
        except ImportError:
            raise RuntimeError(
                "未安装 tos SDK，请运行: pip install tos==2.9.2"
            )

        client = tos.TosClientV2(
            settings.TOS_ACCESS_KEY,
            settings.TOS_SECRET_KEY,
            settings.TOS_ENDPOINT,
            settings.TOS_REGION,
            dns_cache_time=0,  # 关闭 SDK 的全局 DNS 缓存 hook：默认会替换 urllib3 的 create_connection，
                               # 导致进程内所有 requests 连接（如 H3 轮询）每 15 秒打一行 tos INFO 日志
        )
        logger.info("TOS 客户端已初始化: bucket=%s, endpoint=%s",
                    settings.TOS_BUCKET, settings.TOS_ENDPOINT)
        _tos_client = client
        return client


def _build_object_key(file_name: str, subdir: str = "", custom_name: str = "") -> str:
    """生成 TOS 中的对象 key。

    :param custom_name: 自定义文件名（不含扩展名），如产品编码。
                        若提供则使用 {custom_name}{ext}，否则使用 UUID。
    """
    settings = get_settings()
    prefix = settings.TOS_PREFIX or ""
    if prefix and not prefix.endswith("/"):
        prefix += "/"

    if subdir:
        subdir = subdir.strip("/") + "/"

    # 保留原扩展名
    _, ext = os.path.splitext(file_name)
    ext = ext.lower()
    if not ext:
        ext = ".bin"

    if custom_name:
        # 自定义名：用 custom_name 替代 UUID
        object_name = f"{custom_name}{ext}"
    else:
        object_name = f"{uuid.uuid4().hex}{ext}"
    return f"{prefix}{subdir}{object_name}"


def _build_public_url(object_key: str) -> str:
    """根据对象 key 拼接公网访问 URL"""
    settings = get_settings()
    if settings.TOS_CUSTOM_DOMAIN:
        domain = settings.TOS_CUSTOM_DOMAIN.strip("/")
        return f"https://{domain}/{object_key}"
    # 默认形式: https://{bucket}.{endpoint}/{key}
    bucket = settings.TOS_BUCKET
    endpoint = settings.TOS_ENDPOINT.strip("/")
    return f"https://{bucket}.{endpoint}/{object_key}"


def key_from_public_url(url: str) -> Optional[str]:
    """公网 URL → 对象 key（`_build_public_url` 的逆运算）。

    只认本桶的两种地址形态：
      1) 自定义域名  https://{TOS_CUSTOM_DOMAIN}/{key}
      2) 默认地址    https://{bucket}.{endpoint}/{key}
    其它域名（第三方图床、外部 CDN）一律返回 None —— 不猜、不剥离路径。

    之所以需要它：`upload_file_dedup` 只返回 URL，资产表要落 object_key
    只能反解；历史数据回填同样依赖这个函数。
    """
    if not url:
        return None
    settings = get_settings()
    raw = url.split("?", 1)[0].split("#", 1)[0].strip()
    if not raw.startswith("http"):
        return None

    candidates = []
    domain = (settings.TOS_CUSTOM_DOMAIN or "").strip().strip("/")
    if domain:
        candidates.append(f"https://{domain}/")
        candidates.append(f"http://{domain}/")
    bucket = (settings.TOS_BUCKET or "").strip()
    endpoint = (settings.TOS_ENDPOINT or "").strip().strip("/")
    if bucket and endpoint:
        candidates.append(f"https://{bucket}.{endpoint}/")
        candidates.append(f"http://{bucket}.{endpoint}/")

    for prefix in candidates:
        if raw.startswith(prefix):
            key = raw[len(prefix):].lstrip("/")
            return key or None
    return None


def build_thumbnail_url(url: str, width: int = 128) -> str:
    """为 TOS 图片 URL 追加缩略图处理参数（x-tos-process=img/resize），非本桶 URL 原样返回。

    :param url: 原图公网 URL
    :param width: 缩略图宽度（像素）
    :return: 缩略图 URL；Bucket 未开通图片处理能力时该 URL 会加载失败，调用方需回退原图
    """
    if not url or width <= 0:
        return url or ""
    settings = get_settings()
    # 桶未开通图片处理时，x-tos-process 会返回 400（实测 2026-12-08），
    # 导致所有 <img src=thumbUrl> 显示成损坏图。开关关闭时一律返回原图。
    if not getattr(settings, "TOS_IMAGE_PROCESS_ENABLED", False):
        return url
    bucket = (settings.TOS_BUCKET or "").strip().lower()
    endpoint = (settings.TOS_ENDPOINT or "").strip("/").lower()
    custom_domain = (settings.TOS_CUSTOM_DOMAIN or "").strip("/").lower()
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
    except Exception:
        return url
    tos_hosts = set()
    if bucket and endpoint:
        tos_hosts.add(f"{bucket}.{endpoint}")
    if custom_domain:
        tos_hosts.add(custom_domain)
    if not host or host not in tos_hosts:
        return url
    sep = "&" if parsed.query else "?"
    return f"{url}{sep}x-tos-process=img/resize,w_{width}"


def upload_file(file_bytes: bytes, file_name: str,
                content_type: Optional[str] = None,
                subdir: str = "",
                custom_name: str = "") -> str:
    """上传文件到 TOS，返回公网访问 URL。

    :param file_bytes: 文件二进制内容
    :param file_name: 原始文件名（用于推断扩展名）
    :param content_type: MIME 类型（如 image/jpeg、video/mp4）
    :param subdir: 子目录（如 images / videos）
    :param custom_name: 自定义文件名（不含扩展名），如产品编码
    :return: 公网可访问的 URL
    """
    client = _get_tos_client()
    settings = get_settings()

    object_key = _build_object_key(file_name, subdir, custom_name=custom_name)

    try:
        import tos
    except ImportError:
        raise RuntimeError("未安装 tos SDK，请运行: pip install tos==2.9.2")

    # 构建上传参数（按 TOS SDK 官方 API 签名）
    put_kwargs = {
        "bucket": settings.TOS_BUCKET,
        "key": object_key,
        "content": file_bytes,
    }

    # 设置 ACL 为公共读，使对象可通过 URL 直接访问
    try:
        put_kwargs["acl"] = tos.ACLType.ACL_Public_Read
    except AttributeError:
        # 兼容不同 SDK 版本
        put_kwargs["acl"] = "public-read"

    # 设置 Content-Type
    if content_type:
        try:
            put_kwargs["content_type"] = content_type
        except Exception:
            pass

    try:
        client.put_object(**put_kwargs)
        url = _build_public_url(object_key)
        logger.info("TOS 上传成功: %s -> %s", file_name, url)
        return url
    except Exception as e:
        logger.error("TOS 上传失败: %s, file=%s, err=%s",
                     object_key, file_name, e)
        raise RuntimeError(f"文件上传到 TOS 失败: {e}")


def sniff_image_content_type(data: bytes) -> Optional[str]:
    """按文件头魔数识别图片真实格式（CDN 对无扩展名/罕见扩展名对象会返回 octet-stream，
    Content-Type 不可信时以此兜底判断是否图片及实际类型）"""
    magic_map = [
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"GIF87a", "image/gif"),
        (b"GIF89a", "image/gif"),
        (b"BM", "image/bmp"),
    ]
    for magic, ct in magic_map:
        if data.startswith(magic):
            return ct
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


_IMAGE_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}


def image_content_type(file_name: str) -> str:
    """按扩展名推断图片 Content-Type（缺省 image/jpeg）"""
    _, ext = os.path.splitext(file_name or "")
    return _IMAGE_CONTENT_TYPES.get(ext.lower(), "image/jpeg")


def content_digest(file_bytes: bytes) -> str:
    """内容指纹（sha256 前 32 位十六进制，够防撞且文件名不过长）"""
    return hashlib.sha256(file_bytes or b"").hexdigest()[:32]


def dedup_object_name(file_bytes: bytes) -> str:
    """去重对象名（不含扩展名）：sha256-<digest>"""
    return f"{DEDUP_NAME_PREFIX}{content_digest(file_bytes)}"


def _dedup_cache_get(digest: str) -> Optional[str]:
    url = _DEDUP_CACHE.get(digest)
    if url:
        _DEDUP_CACHE.move_to_end(digest)
    return url


def _dedup_cache_set(digest: str, url: str) -> None:
    _DEDUP_CACHE[digest] = url
    _DEDUP_CACHE.move_to_end(digest)
    while len(_DEDUP_CACHE) > _DEDUP_CACHE_MAX:
        _DEDUP_CACHE.popitem(last=False)


def _object_exists(object_key: str) -> bool:
    """HEAD 探测对象是否已存在；任何异常都按「不存在」处理（继续上传，PUT 幂等）"""
    try:
        client = _get_tos_client()
        settings = get_settings()
        client.head_object(bucket=settings.TOS_BUCKET, key=object_key)
        return True
    except Exception as e:  # noqa: BLE001  TOS 对 404 抛 TosServerError，统一兜底
        err = str(e).lower()
        if "404" not in err and "not found" not in err and "nosuchkey" not in err:
            logger.debug("TOS HEAD 探测异常（按不存在处理）: %s -> %s", object_key, e)
        return False


def upload_file_dedup(file_bytes: bytes, file_name: str,
                      content_type: Optional[str] = None,
                      subdir: str = "") -> str:
    """按内容寻址上传：同一份字节只会在 TOS 存在一个对象。

    - 对象 key = {prefix}/{subdir}/sha256-<digest><ext>，同内容必然同 key
    - 先查进程内缓存（同一次运行内重复上传零请求），再 HEAD 探测，最后才 PUT
    - 命中已有对象时直接返回公网 URL，不重复占用存储、不重复传输

    注意：这些对象可能被多个任务共享，删除时必须先确认没有其他任务引用
    （见 `is_dedup_url` + 调用方的引用检查）。
    """
    digest = content_digest(file_bytes)
    cached = _dedup_cache_get(digest)
    if cached:
        return cached

    _, ext = os.path.splitext(file_name or "")
    ext = ext.lower() or ".bin"
    settings = get_settings()
    prefix = settings.TOS_PREFIX or ""
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    sub = (subdir.strip("/") + "/") if subdir else ""
    object_key = f"{prefix}{sub}{DEDUP_NAME_PREFIX}{digest}{ext}"
    url = _build_public_url(object_key)

    if _object_exists(object_key):
        logger.info("TOS 去重命中，跳过上传: %s", object_key)
        _dedup_cache_set(digest, url)
        return url

    final_url = upload_file(
        file_bytes, file_name, content_type=content_type, subdir=subdir,
        custom_name=f"{DEDUP_NAME_PREFIX}{digest}",
    )
    _dedup_cache_set(digest, final_url)
    return final_url


def is_dedup_url(url: str) -> bool:
    """URL 是否指向内容寻址（可能被多任务共享）的对象"""
    return bool(url) and DEDUP_NAME_PREFIX in url.rsplit("/", 1)[-1]


def upload_image(file_bytes: bytes, file_name: str, custom_name: str = "", subdir: str = "images") -> str:
    """上传图片到 TOS（默认 images 子目录，可指定）"""
    # 根据扩展名推断 content_type
    _, ext = os.path.splitext(file_name)
    ext = ext.lower()
    ct_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }
    content_type = ct_map.get(ext, "image/jpeg")
    return upload_file(file_bytes, file_name, content_type=content_type, subdir=subdir, custom_name=custom_name)


def upload_video(file_bytes: bytes, file_name: str, custom_name: str = "") -> str:
    """上传视频到 TOS（videos 子目录）"""
    _, ext = os.path.splitext(file_name)
    ext = ext.lower()
    ct_map = {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".avi": "video/x-msvideo",
        ".wmv": "video/x-ms-wmv",
        ".flv": "video/x-flv",
        ".mkv": "video/x-matroska",
        ".webm": "video/webm",
    }
    content_type = ct_map.get(ext, "video/mp4")
    return upload_file(file_bytes, file_name, content_type=content_type, subdir="videos", custom_name=custom_name)


_VIDEO_CONTENT_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".wmv": "video/x-ms-wmv",
    ".flv": "video/x-flv",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
}


def upload_video_from_path(file_path: str, file_name: str, custom_name: str = "") -> str:
    """从本地文件路径上传视频到 TOS（videos 子目录，分片并发上传）。

    与 upload_video（整块读入内存 + 单次 PUT）相比：
    - 不需要先把整个文件读进内存，直接按 10MB 分片流式读取
    - task_num=3 并发传分片，明显缩短后端→TOS 的传输耗时
    （单请求总耗时受前置网关读超时约束，见 upload.py 的说明）

    本函数为同步阻塞实现，调用方必须放到线程池（asyncio.to_thread）中执行。
    """
    _, ext = os.path.splitext(file_name)
    ext = ext.lower()
    content_type = _VIDEO_CONTENT_TYPES.get(ext, "video/mp4")

    client = _get_tos_client()
    settings = get_settings()
    object_key = _build_object_key(file_name, "videos", custom_name=custom_name)

    try:
        import tos
    except ImportError:
        raise RuntimeError("未安装 tos SDK，请运行: pip install tos==2.9.2")

    try:
        client.upload_file(
            bucket=settings.TOS_BUCKET,
            key=object_key,
            file_path=file_path,
            content_type=content_type,
            acl=tos.ACLType.ACL_Public_Read,
            part_size=10 * 1024 * 1024,
            task_num=3,
            enable_checkpoint=False,  # 单请求内上传，不落断点文件
        )
        url = _build_public_url(object_key)
        logger.info("TOS 视频上传成功(分片): %s -> %s", file_name, url)
        return url
    except Exception as e:
        logger.error("TOS 视频上传失败(分片): %s, file=%s, err=%s",
                     object_key, file_name, e)
        raise RuntimeError(f"视频上传到 TOS 失败: {e}")


def bound_video_target_name(product_code: str, seq: int) -> str:
    """绑定视频的 TOS 目标名「产品编码_序号_时间戳」。

    时间戳成分保证删除视频后重新绑定时 URL 不与历史重复，
    避免 CDN/浏览器缓存按同名 URL 返回旧视频内容。
    """
    return f"{product_code}_{seq}_{int(datetime.now().timestamp())}"


def rename_file(src_url: str, new_name: str, subdir: str = "videos") -> str:
    """服务端复制对象为新名称（保留原对象），返回新公网 URL。

    用于 AI视频/高清处理/AI生图 结果绑定产品时改名为「产品编码_序号」：
    仅在桶内复制（CopyObject），不下载上传大文件，也不删除源对象
    （AI 任务历史仍引用源地址）。复制失败抛异常，由调用方决定回退。

    :param subdir: 目标目录，video 用 "videos"、image 用 "images"（与产品直传命名保持一致）
    """
    from urllib.parse import urlparse, unquote

    settings = get_settings()
    client = _get_tos_client()

    src_key = unquote(urlparse(src_url).path.lstrip("/"))
    _, ext = os.path.splitext(src_key)
    ext = ext.lower() or (".jpg" if subdir == "images" else ".mp4")

    prefix = (settings.TOS_PREFIX or "").strip("/")
    new_key = f"{prefix}/{subdir}/{new_name}{ext}" if prefix else f"{subdir}/{new_name}{ext}"

    try:
        import tos
    except ImportError:
        raise RuntimeError("未安装 tos SDK，请运行: pip install tos==2.9.2")

    copy_kwargs = {
        "bucket": settings.TOS_BUCKET,
        "key": new_key,
        "src_bucket": settings.TOS_BUCKET,
        "src_key": src_key,
    }
    try:
        # 新版 SDK 支持 copy 时携带 ACL
        copy_kwargs["acl"] = tos.ACLType.ACL_Public_Read
        client.copy_object(**copy_kwargs)
    except (AttributeError, TypeError):
        # 旧版 SDK 签名不同，先复制再补 ACL
        copy_kwargs.pop("acl", None)
        client.copy_object(**copy_kwargs)
        try:
            client.put_object_acl(
                bucket=settings.TOS_BUCKET, key=new_key, acl=tos.ACLType.ACL_Public_Read
            )
        except Exception:
            pass

    new_url = _build_public_url(new_key)
    logger.info("TOS 复制改名: %s -> %s", src_key, new_key)
    return new_url


def delete_file(file_url: str) -> bool:
    """根据公网 URL 删除 TOS 中的对象（可选清理用）"""
    try:
        client = _get_tos_client()
        settings = get_settings()

        # 从 URL 中解析出 object_key
        if settings.TOS_CUSTOM_DOMAIN:
            domain = settings.TOS_CUSTOM_DOMAIN.strip("/")
            prefix = f"https://{domain}/"
        else:
            bucket = settings.TOS_BUCKET
            endpoint = settings.TOS_ENDPOINT.strip("/")
            prefix = f"https://{bucket}.{endpoint}/"

        if not file_url.startswith(prefix):
            logger.warning("URL 不属于当前 TOS 桶，跳过删除: %s", file_url)
            return False

        object_key = file_url[len(prefix):]
        client.delete_object(bucket=settings.TOS_BUCKET, key=object_key)
        logger.info("TOS 删除成功: %s", object_key)
        return True
    except Exception as e:
        logger.error("TOS 删除失败: %s, err=%s", file_url, e)
        return False
