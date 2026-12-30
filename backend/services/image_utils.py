"""图片字节工具：识别真实图片格式，并将 HEIC/HEIF 规范化为浏览器可显示的 JPEG。

历史问题：飞书多维表里的六面图多为 iPhone 相册 HEIC 原件，
旧迁移脚本固定按 .jpg 上传到 TOS，浏览器（Chrome/Edge）无法解码 HEIC，
表现为“已上传但图片加载失败”。所有外部来源图片入库前统一走本模块。
"""
import io
import logging
import threading

logger = logging.getLogger(__name__)

_HEIC_BRANDS = {
    b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs",
    b"mif1", b"msf1",
}

_heif_registered = False
_heif_lock = threading.Lock()


def sniff_image_type(data: bytes) -> str:
    """按文件头魔数识别真实图片类型；无法识别返回空字符串。"""
    if not data:
        return ""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM":
        return "image/bmp"
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in _HEIC_BRANDS:
        return "image/heic"
    return ""


def is_heic(data: bytes) -> bool:
    return sniff_image_type(data) == "image/heic"


def _register_heif():
    global _heif_registered
    if _heif_registered:
        return
    with _heif_lock:
        if _heif_registered:
            return
        import pillow_heif
        pillow_heif.register_heif_opener()
        _heif_registered = True


def heic_to_jpeg(data: bytes, quality: int = 88) -> bytes:
    """HEIC/HEIF 字节转 JPEG 字节；未安装 pillow-heif 时抛出明确异常。"""
    try:
        _register_heif()
    except ImportError as e:
        raise RuntimeError("未安装 pillow-heif，无法转换 HEIC 图片（pip install pillow-heif）") from e
    from PIL import Image

    img = Image.open(io.BytesIO(data))
    try:
        if img.mode != "RGB":
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=quality, optimize=True)
        return out.getvalue()
    finally:
        try:
            img.close()
        except Exception:
            pass


def normalize_image_bytes(data: bytes, default_ext: str = ".jpg") -> tuple[bytes, str, str]:
    """规范化图片字节，返回 (bytes, 扩展名, content_type)。

    - HEIC/HEIF -> JPEG
    - 其他已识别格式按真实格式返回对应扩展名
    - 无法识别时原样返回（默认 .jpg）
    """
    content_type = sniff_image_type(data)
    if content_type == "image/heic":
        return heic_to_jpeg(data), ".jpg", "image/jpeg"
    ext_map = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/gif": ".gif",
        "image/webp": ".webp",
        "image/bmp": ".bmp",
    }
    if content_type in ext_map:
        return data, ext_map[content_type], content_type
    return data, default_ext or ".jpg", "image/jpeg"
