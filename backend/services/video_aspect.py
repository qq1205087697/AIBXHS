"""视频成片严格比例校正（居中裁剪，不缩放）

生成/超分模型输出的宽高比是近似值（如 16:9 输出 736×416、超分后 1472×832），
亚马逊等平台按精确宽高比校验会被判不合规。这里只做居中裁剪、不做缩放，
以 (rw*k, rh*k) 取尺寸（k 取偶数保证宽高均为偶数），比例精确等于目标比例。
"""
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
from typing import Dict, Optional, Tuple

from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# 视频比例 → 化简后的 (宽, 高)（21:9 = 7:3）
RATIO_FRACTIONS: Dict[str, Tuple[int, int]] = {
    "auto": (9, 16),  # 仅兼容历史任务记录（前端已移除自适应选项，ComfyUI auto 档按 9:16 生成）
    "9:16": (9, 16),
    "16:9": (16, 9),
    "1:1": (1, 1),
    "4:3": (4, 3),
    "3:4": (3, 4),
    "21:9": (7, 3),
}

_FFMPEG: Optional[str] = None
_FFMPEG_RESOLVED = False


def get_ffmpeg() -> Optional[str]:
    """定位 ffmpeg 可执行文件：配置路径 → 系统 PATH → imageio-ffmpeg 内置二进制"""
    global _FFMPEG, _FFMPEG_RESOLVED
    if _FFMPEG_RESOLVED:
        return _FFMPEG
    _FFMPEG_RESOLVED = True
    exe = (settings.FFMPEG_PATH or "").strip() or shutil.which("ffmpeg")
    if not exe:
        try:
            import imageio_ffmpeg

            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            exe = None
    _FFMPEG = exe or None
    return _FFMPEG


def probe_video_size(path: str, ffmpeg: str) -> Optional[Tuple[int, int]]:
    """用 ffmpeg -i 输出解析视频宽高（imageio-ffmpeg 不带 ffprobe）"""
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", proc.stderr or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def probe_audio_sample_rate(path: str, ffmpeg: str) -> Optional[int]:
    """用 ffmpeg -i 输出解析音频采样率；无音轨或无法解析返回 None"""
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    m = re.search(r"Audio:.*?(\d{2,6})\s+Hz", proc.stderr or "")
    if not m:
        return None
    return int(m.group(1))


# 成片音频统一目标采样率（部分播放器/平台对 32 kHz 兼容性差，44.1 kHz 为通用标准）
TARGET_AUDIO_SAMPLE_RATE = 44100


# ---------------------------------------------------------------------------
# 合成内容标记（Windows 资源管理器"详细信息→标记"栏）
# 实测结论（2026-12-07）：Windows 属性页把"标记"写入 moov/udta/Xtra 原子里
# 属性名 = "WM/Category"、类型 8（UTF-16LE 带终止符）的条目，且只认这一种写法；
# 标准 iTunes ilst（keyw/©key）、mdta Keys、以及 System.Keywords 的 GUID 属性名
# 均不会显示。格式规格与 Windows 实际写出的字节逐字节一致（ExifTool Microsoft.pm）。
# ---------------------------------------------------------------------------
SYNTHETIC_MARKER = "contains-synthetic-performer"
_KEYWORDS_PROP_KEY = b"WM/Category"


def _build_xtra_keywords_atom(marker: str) -> bytes:
    """构造包含单个"标记"属性（WM/Category）的 Xtra 原子字节"""
    val = marker.encode("utf-16-le") + b"\x00\x00"
    value_block = struct.pack(">IIH", 1, len(val) + 6, 8) + val  # count=1, 长度=数据+6, 类型8=Unicode
    entry = (
        struct.pack(">II", 8 + len(_KEYWORDS_PROP_KEY) + len(value_block), len(_KEYWORDS_PROP_KEY))
        + _KEYWORDS_PROP_KEY
        + value_block
    )
    return struct.pack(">I", 8 + len(entry)) + b"Xtra" + entry


def _iter_mp4_children(buf: bytes, start: int, end: int):
    """迭代 [start, end) 区间内的 MP4 box，产出 (位置, 总大小, 头大小, 类型)"""
    pos = start
    while pos + 8 <= end:
        size = struct.unpack(">I", buf[pos:pos + 4])[0]
        header = 8
        if size == 1:
            if pos + 16 > end:
                return
            size = struct.unpack(">Q", buf[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            return
        yield pos, size, header, buf[pos + 4:pos + 8]
        pos += size


_CONTAINER_BOXES = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"edts"}


def _patch_chunk_offsets(buf: bytearray, start: int, end: int, delta: int) -> None:
    """递归查找 stco/co64 并把所有块偏移加上 delta（moov 在 mdat 前被插入字节时必需）"""
    for pos, size, header, typ in list(_iter_mp4_children(bytes(buf), start, end)):
        if typ in _CONTAINER_BOXES:
            _patch_chunk_offsets(buf, pos + header, pos + size, delta)
        elif typ == b"stco" and delta:
            base = pos + header
            count = struct.unpack_from(">I", buf, base + 4)[0]
            for i in range(count):
                off = base + 8 + i * 4
                struct.pack_into(">I", buf, off, struct.unpack_from(">I", buf, off)[0] + delta)
        elif typ == b"co64" and delta:
            base = pos + header
            count = struct.unpack_from(">I", buf, base + 4)[0]
            for i in range(count):
                off = base + 8 + i * 8
                struct.pack_into(">Q", buf, off, struct.unpack_from(">Q", buf, off)[0] + delta)


def _moov_udta_xtra_state(content: bytes) -> bool:
    """检查 moov/udta 下是否已存在带"标记"属性的 Xtra 原子"""
    for cpos, csize, cheader, ctyp in _iter_mp4_children(content, 0, len(content)):
        if ctyp != b"moov":
            continue
        for upos, usize, uheader, utyp in _iter_mp4_children(content, cpos + 8, cpos + csize):
            if utyp != b"udta":
                continue
            for xpos, xsize, xheader, xtyp in _iter_mp4_children(content, upos + uheader, upos + usize):
                if xtyp == b"Xtra" and _KEYWORDS_PROP_KEY in content[xpos + xheader:xpos + xsize]:
                    return True
    return False


def add_synthetic_performer_marker(content: bytes) -> bytes:
    """在 MP4 的 moov/udta 下写入 Xtra "标记"（WM/Category）合成内容标记，返回新字节

    幂等：已带标记时原样返回；结构异常时不阻塞交付，原样返回并记 warning。
    """
    try:
        if _moov_udta_xtra_state(content):
            return content
        n = len(content)
        top = list(_iter_mp4_children(content, 0, n))
        moov = next((b for b in top if b[3] == b"moov"), None)
        if not moov:
            logger.warning("[视频标记] 未找到 moov 原子，跳过合成内容标记")
            return content
        moov_start, moov_size, _, _ = moov
        moov_body_start = moov_start + 8
        body = content[moov_body_start:moov_start + moov_size]

        xtra_atom = _build_xtra_keywords_atom(SYNTHETIC_MARKER)
        udta = next((b for b in _iter_mp4_children(content, moov_body_start, moov_start + moov_size) if b[3] == b"udta"), None)
        if udta:
            upos, usize, uheader, _ = udta
            udta_body = content[upos + uheader:upos + usize]
            new_udta = struct.pack(">I", 8 + len(udta_body) + len(xtra_atom)) + b"udta" + udta_body + xtra_atom
            rel = upos - moov_body_start
            new_body = body[:rel] + new_udta + body[rel + usize:]
        else:
            new_body = body + struct.pack(">I", 8 + len(xtra_atom)) + b"udta" + xtra_atom

        delta = len(new_body) + 8 - moov_size
        new_moov = struct.pack(">I", len(new_body) + 8) + b"moov" + new_body

        if delta:
            # moov 位于 mdat 之前时，插入字节使 mdat 的块偏移整体后移，需修正 stco/co64
            mdat = next((b for b in top if b[3] == b"mdat"), None)
            if mdat and mdat[0] > moov_start:
                mutable = bytearray(new_moov)
                _patch_chunk_offsets(mutable, 8, len(mutable), delta)
                new_moov = bytes(mutable)

        return content[:moov_start] + new_moov + content[moov_start + moov_size:]
    except Exception:
        logger.warning("[视频标记] Xtra 标记写入异常，使用原片交付", exc_info=True)
        return content


def _safe_mark(content: bytes) -> bytes:
    """写入合成内容标记的兜底封装：打标失败绝不能丢弃已完成的裁剪/转码成片"""
    try:
        return add_synthetic_performer_marker(content)
    except Exception:
        logger.warning("[视频标记] 标记写入异常，交付未打标成片", exc_info=True)
        return content


def has_synthetic_marker(content: bytes) -> bool:
    """判断成片是否已带合成内容标记（供调用方上传前校验）"""
    try:
        return _moov_udta_xtra_state(content)
    except Exception:
        return False


def strict_crop_size(w: int, h: int, ratio: str) -> Optional[Tuple[int, int, int, int]]:
    """计算严格等比的居中裁剪参数，返回 (宽, 高, x, y)；无需裁剪时返回 None"""
    frac = RATIO_FRACTIONS.get(ratio)
    if not frac:
        return None
    rw, rh = frac
    k = min(w // rw, h // rh)
    k -= k % 2
    if k <= 0:
        return None
    tw, th = rw * k, rh * k
    if tw >= w and th >= h:
        return None
    x = ((w - tw) // 2) & ~1
    y = ((h - th) // 2) & ~1
    return tw, th, x, y


def nearest_standard_ratio(w: int, h: int, max_deviation: float = 0.03) -> Optional[str]:
    """按宽高比就近匹配标准比例；偏差超过 max_deviation（默认 3%）返回 None"""
    if not w or not h:
        return None
    actual = w / h
    best_key: Optional[str] = None
    best_diff = float("inf")
    for key, (rw, rh) in RATIO_FRACTIONS.items():
        if key == "auto":  # 历史别名，不作为匹配结果
            continue
        target = rw / rh
        diff = abs(actual - target) / target
        if diff < best_diff:
            best_diff = diff
            best_key = key
    if best_key is None or best_diff > max_deviation:
        return None
    return best_key


def normalize_video_aspect(content: bytes, ratio: str = "") -> Optional[bytes]:
    """把成片校正为可直接交付的状态，返回新的 mp4 字节；无需/无法处理时返回 None

    1. 比例校正：居中裁剪为严格目标比例（视频重编码）
    2. 音频兜底：无需裁剪时若音频采样率不是 44.1 kHz，仅重封装音频（视频流拷贝，秒级完成）
    3. 合成内容标记：所有路径统一写入 Xtra Keywords 标记（contains-synthetic-performer，
       Windows"详细信息→标记"可见），纯字节操作无重编码

    :param ratio: 目标比例（如 "16:9"）；为空或未识别时按成片自身比例就近匹配标准比例
    """
    ffmpeg = get_ffmpeg()
    if not ffmpeg:
        logger.warning("[视频比例] 未找到 ffmpeg，跳过比例校正（可安装 ffmpeg 或 imageio-ffmpeg）")
        return None

    tmpdir = tempfile.mkdtemp(prefix="video-aspect-")
    src = os.path.join(tmpdir, "src.mp4")
    dst = os.path.join(tmpdir, "out.mp4")
    try:
        with open(src, "wb") as f:
            f.write(content)
        size = probe_video_size(src, ffmpeg)
        if not size:
            logger.warning("[视频比例] 无法解析成片分辨率，跳过比例校正")
            return None
        w, h = size
        target_ratio = ratio if ratio in RATIO_FRACTIONS else nearest_standard_ratio(w, h)
        crop = strict_crop_size(w, h, target_ratio) if target_ratio else None
        if crop:
            tw, th, x, y = crop
            proc = subprocess.run(
                [
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                    "-vf", f"crop={tw}:{th}:{x}:{y}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", str(TARGET_AUDIO_SAMPLE_RATE),
                    "-movflags", "+faststart", dst,
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
            )
            if proc.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) == 0:
                logger.warning(f"[视频比例] 比例裁剪失败，使用原片上传: {(proc.stderr or '')[:300]}")
                return None
            with open(dst, "rb") as f:
                out = f.read()
            verified = probe_video_size(dst, ffmpeg) or (tw, th)
            logger.info(
                f"[视频比例] 比例校正: {w}x{h} → {tw}x{th}（{target_ratio}），"
                f"音频统一 {TARGET_AUDIO_SAMPLE_RATE} Hz，输出验证 {verified[0]}x{verified[1]}"
            )
            return _safe_mark(out)

        # 兜底：无需裁剪时，先看音频采样率是否需要重封装
        sample_rate = probe_audio_sample_rate(src, ffmpeg)
        need_audio_fix = sample_rate is not None and sample_rate != TARGET_AUDIO_SAMPLE_RATE
        if need_audio_fix:
            proc = subprocess.run(
                [
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                    "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-ar", str(TARGET_AUDIO_SAMPLE_RATE),
                    "-movflags", "+faststart", dst,
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
            )
            if proc.returncode != 0 or not os.path.exists(dst) or os.path.getsize(dst) == 0:
                logger.warning(f"[视频比例] 音频采样率重封装失败，使用原片上传: {(proc.stderr or '')[:300]}")
                return None
            with open(dst, "rb") as f:
                out = f.read()
            logger.info(f"[视频比例] 音频采样率校正: {sample_rate} Hz → {TARGET_AUDIO_SAMPLE_RATE} Hz（视频流原样拷贝）")
            return _safe_mark(out)

        # 音频无需处理：仅补写合成内容标记（纯字节操作，已带标记则无需任何处理）
        marked = _safe_mark(content)
        if marked is not content:
            logger.info("[视频比例] 无需裁剪/转码，直接写入合成内容标记")
            return marked
        return None
    except Exception as e:
        logger.warning(f"[视频比例] 比例校正异常，使用原片上传: {e}")
        return None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
