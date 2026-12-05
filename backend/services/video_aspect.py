"""视频成片严格比例校正（居中裁剪，不缩放）

生成/超分模型输出的宽高比是近似值（如 16:9 输出 736×416、超分后 1472×832），
亚马逊等平台按精确宽高比校验会被判不合规。这里只做居中裁剪、不做缩放，
以 (rw*k, rh*k) 取尺寸（k 取偶数保证宽高均为偶数），比例精确等于目标比例。
"""
import logging
import os
import re
import shutil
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
    3. 音频重编码统一采样率 44.1 kHz（裁剪路径与兜底路径均生效）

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
            logger.info(f"[视频比例] 比例校正: {w}x{h} → {tw}x{th}（{target_ratio}），音频统一 {TARGET_AUDIO_SAMPLE_RATE} Hz")
            return out

        # 兜底：无需裁剪时，仅当存在音轨且采样率不是目标值时重封装（视频流不重编码）
        sample_rate = probe_audio_sample_rate(src, ffmpeg)
        if sample_rate is None:
            return None
        if sample_rate == TARGET_AUDIO_SAMPLE_RATE:
            return None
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
        return out
    except Exception as e:
        logger.warning(f"[视频比例] 比例校正异常，使用原片上传: {e}")
        return None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
