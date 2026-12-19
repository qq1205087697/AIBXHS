"""MiniMax H3 视频生成服务（对接本地部署的 ComfyUI API）

流程：上传参考图 → 提交工作流 → 每 15 秒轮询进度 → 生成完自动下载 → 上传 TOS → 回写任务状态。

接口（均需 Basic Auth）：
    POST /upload/image      上传参考图
    POST /prompt            提交任务（JSON 里是工作流）
    GET  /history/{任务ID}   查状态（完成后 GET /view 下载成片）
"""
import io
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests

from config import get_settings
from services.h3_prompt_optimizer import optimize_h3_prompt
from services.video_aspect import normalize_video_aspect, has_synthetic_marker

logger = logging.getLogger(__name__)
settings = get_settings()

# 分辨率档位 → megapixels（0.4 草稿 ~ 0.98 满画幅）
RESOLUTION_MP: Dict[str, float] = {
    "0.3": 0.3,
    "0.5": 0.5,
    "768P": 0.98,   # 0.98 即官方 768p（1344x768）
}

# 视频比例 → ComfyUI ResolutionSelector 的选项字符串
ASPECT_RATIO_MAP: Dict[str, str] = {
    "auto": "9:16 (Portrait Widescreen)",  # 仅兼容历史任务记录（前端已移除自适应选项）
    "9:16": "9:16 (Portrait Widescreen)",
    "16:9": "16:9 (Widescreen)",
    "1:1": "1:1 (Square)",
    "4:3": "4:3 (Standard)",
    "3:4": "3:4 (Portrait Standard)",
    "21:9": "21:9 (Ultrawide)",
}

# 工作流中的固定节点编号（与 workflows/h3_workflow_template.json 对应，2026-09-27 三重加速版：
# UNET 26 → SAGE Attention 27 → Turbo LoRA 29 → TE-Speed 45 → BasicGuider 31）
NODE_DURATION = "48"          # PrimitiveFloat，时长（秒），输入 value
NODE_RESOLUTION = "46"        # ResolutionSelector，输入 aspect_ratio / megapixels
NODE_REF_IMAGE = "42"         # 首张参考图 LoadImage
NODE_H3_CONDITIONING = "43"   # MiniMaxH3ReferenceToVideo：prompt 直接写在 inputs.prompt，ref_images.ref_image_i 也挂在这里
NEW_IMAGE_NODE_BASE = 200     # 追加参考图时新增 LoadImage 节点的起始编号（模板最大节点号 51，不会冲突）

_running: set = set()
_lock = threading.Lock()

# 参考图上传 TOS 的扩展名/Content-Type 映射（无扩展名时按魔数补全，
# 否则 TOS 兜底存 .bin、CDN 返回 octet-stream，历史编辑回填走 proxy-image 会被校验拒绝）
_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
_CT_MAP = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
           ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp"}


def _worker_enabled() -> bool:
    """本进程是否启用 AI 视频后台 worker（准备/轮询 ComfyUI / 下载成片 / 上传 TOS）

    未启用的进程只提供 API；任务由启用 worker 的实例通过扫描器接管。
    """
    return bool(getattr(settings, "ENABLE_VIDEO_WORKER", False))


def _store_reference_images(task_id: Optional[int], images: List[Tuple[str, bytes]]) -> List[str]:
    """参考图并行上传 TOS，返回成功地址列表；task_id 提供时回写任务 images 字段。

    参考图地址供前端「参考图片」展示，也供未启用 worker 的进程提交后由 worker 扫描接管时下载。
    """
    from services import tos_service

    def _to_tos(item: Tuple[str, bytes]) -> Optional[str]:
        name, content = item
        try:
            if os.path.splitext(name)[1].lower() not in _IMG_EXTS:
                ct = tos_service.sniff_image_content_type(content[:16])
                if ct:
                    ext = ct.split("/")[-1]
                    ext = "jpg" if ext == "jpeg" else ext
                    name = (name or "image") + "." + ext
            ct2 = _CT_MAP.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
            return tos_service.upload_file(content, name, subdir="ai-video", content_type=ct2)
        except Exception as e:
            logger.warning(f"[H3视频] 参考图上传 TOS 失败: {e}")
            return None

    with ThreadPoolExecutor(max_workers=5) as ex:
        urls = [u for u in ex.map(_to_tos, images) if u]
    if urls and task_id:
        _update_task(task_id, images=json.dumps(urls, ensure_ascii=False))
    return urls

# 中文数字 → 序号（参考图最多 9 张）
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _detect_person_picture(prompt: str, image_count: int) -> int:
    """从方案文本提取人物参考图序号（1-based，0 表示无）。

    方案生成时若参考图含人物，模特字段会带“（人物参考图：第 N 张）”标注。
    """
    m = re.search(r"人物参考图\s*[：:]\s*第\s*([0-9一二三四五六七八九]+)\s*张", prompt or "")
    if not m:
        return 0
    token = m.group(1)
    n = _CN_NUM.get(token) or (int(token) if token.isdigit() else 0)
    return n if 1 <= n <= image_count else 0


class H3VideoError(Exception):
    """H3 视频生成异常"""
    pass


def _api(method: str, path: str, timeout: int = 60, **kwargs) -> requests.Response:
    """带 Basic Auth 的接口请求"""
    url = settings.H3_BASE_URL.rstrip("/") + path
    resp = requests.request(
        method,
        url,
        auth=(settings.H3_AUTH_USER, settings.H3_AUTH_PASSWORD),
        timeout=timeout,
        **kwargs,
    )
    if resp.status_code == 401:
        raise H3VideoError("H3 服务认证失败，请检查账号密码")
    resp.raise_for_status()
    return resp


def _normalize_for_comfy(content: bytes) -> bytes:
    """上传前统一压成 JPEG（长边 ≤2048、透明底合成白底）。

    超大原图或特殊格式会导致上传/解析偶发失败，且 H3 参考图管线本身就会缩到 2048。
    压缩失败时回退原始字节。
    """
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(content))
        img.load()
        if img.mode in ("RGBA", "P", "LA"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        w, h = img.size
        if max(w, h) > 2048:
            scale = 2048 / float(max(w, h))
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90, optimize=True)
        return buf.getvalue()
    except Exception:
        return content


def _upload_image(idx: int, content: bytes) -> str:
    """上传参考图到 ComfyUI，返回服务器端文件名。

    文件名统一为纯 ASCII，避免特殊字符问题；失败自动重试一次。
    """
    name = f"aivideo-{int(time.time() * 1000)}-{idx}.jpg"
    content = _normalize_for_comfy(content)

    last_err: Optional[str] = None
    for attempt in (1, 2):
        try:
            resp = _api(
                "POST",
                "/upload/image",
                files={"image": (name, content)},
                data={"overwrite": "true"},
            )
            return resp.json()["name"]
        except requests.HTTPError as e:
            body = ""
            if e.response is not None:
                body = (e.response.text or "")[:200]
            last_err = f"{e}; {body}"
            logger.warning(f"[H3视频] 参考图上传第 {attempt} 次失败: {last_err}")
            threading.Event().wait(2)
        except Exception as e:
            last_err = str(e)
            logger.warning(f"[H3视频] 参考图上传第 {attempt} 次异常: {e}")
            threading.Event().wait(2)

    raise H3VideoError(f"H3 参考图上传失败（已重试）: {last_err}")


def _build_workflow(
    *,
    prompt: str,
    duration: int,
    resolution: str,
    ratio: str,
    image_names: List[str],
    with_ref_note: bool = True,
    person_picture: int = 0,
) -> Dict[str, Any]:
    """读取工作流模板并填入本次生成参数

    :param with_ref_note: 是否附加中文参考图说明。二次优化后的提示词已按官方格式
        定义 <Picture N>，不再需要该说明（混入中文会破坏结构化格式）。
    :param person_picture: 人物参考图序号（1-based，0 表示无），用于回退说明文案。
    """
    try:
        with open(settings.H3_WORKFLOW_PATH, encoding="utf-8") as f:
            wf = json.load(f)
    except Exception as e:
        raise H3VideoError(f"读取 H3 工作流模板失败: {e}")

    # 提示词中通过 <Picture i> 引用参考图（i 从 1 开始）
    if with_ref_note and image_names:
        if 1 <= person_picture <= len(image_names):
            ref_note = (
                f"参考图说明：<Picture {person_picture}> 为人物参考图，模特形象以其为准；"
                f"其余 <Picture> 为同一产品的多角度参考图，"
                "请严格保持人物形象与商品外观、颜色、材质、图案、包装的一致性。\n\n"
            )
        else:
            ref_note = (
                f"参考图说明：<Picture 1> 至 <Picture {len(image_names)}> 为同一产品的多角度参考图，"
                "请严格保持商品的外观、颜色、材质、图案与包装一致性。\n\n"
            )
    else:
        ref_note = ""

    # 提示词直接写在 H3 节点的 prompt 输入上（三重加速版模板没有独立的提示词节点）
    wf[NODE_H3_CONDITIONING]["inputs"]["prompt"] = ref_note + prompt
    wf[NODE_DURATION]["inputs"]["value"] = float(duration)
    wf[NODE_RESOLUTION]["inputs"]["megapixels"] = RESOLUTION_MP.get(resolution, 0.5)
    wf[NODE_RESOLUTION]["inputs"]["aspect_ratio"] = ASPECT_RATIO_MAP.get(
        ratio, ASPECT_RATIO_MAP["9:16"]
    )
    wf[NODE_REF_IMAGE]["inputs"]["image"] = image_names[0]

    # 追加参考图：新增 LoadImage 节点，挂到 ref_images.ref_image_1 ... 上
    for idx, name in enumerate(image_names[1:], start=1):
        node_id = str(NEW_IMAGE_NODE_BASE + idx)
        wf[node_id] = {
            "inputs": {"image": name},
            "class_type": "LoadImage",
            "_meta": {"title": "加载图像"},
        }
        wf[NODE_H3_CONDITIONING]["inputs"][f"ref_images.ref_image_{idx}"] = [node_id, 0]

    # 步数/LoRA/TE-Speed 参数均以模板为准（BasicScheduler 39 已写死 15 步），代码不再覆盖
    # 随机种子：模板用 rgthree Seed 节点且值为 -1，服务端执行时会自动生成随机种子

    return wf


def _extract_output_file(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """从 ComfyUI 任务结果中取出成片文件信息"""
    finfo = None
    for node_out in (item.get("outputs") or {}).values():
        for key in ("gifs", "videos", "images"):
            for f in node_out.get(key) or []:
                finfo = f
    return finfo


def _download_video(finfo: Dict[str, Any]) -> Tuple[bytes, str]:
    """下载成片，返回 (字节内容, 文件名)；网络中断（IncompleteRead 等）自动重试 3 次"""
    last_err: Optional[Exception] = None
    for attempt in range(1, 4):
        try:
            resp = _api("GET", "/view", timeout=1800, params=finfo, stream=True)
            buf = io.BytesIO()
            for chunk in resp.iter_content(1 << 20):
                buf.write(chunk)
            return buf.getvalue(), finfo.get("filename") or "output.mp4"
        except Exception as e:
            last_err = e
            if attempt < 3:
                logger.warning(f"[H3视频] 成片下载中断（第 {attempt} 次），5 秒后重试: {e}")
                threading.Event().wait(5)
    raise last_err


def _get_task_ratio(task_id: int) -> str:
    """读取任务的视频比例（轮询收片阶段已无准备参数，需回库读取）"""
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        r = db.query(AIVideoTask.ratio).filter(AIVideoTask.id == task_id).first()
        return (r[0] if r else "") or ""
    finally:
        db.close()


_NAME_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def _clean_file_part(value: str, limit: int = 60) -> str:
    """清理文件名片段：非法字符与空白统一为下划线，避免 TOS key / 下载名异常"""
    s = _NAME_ILLEGAL_RE.sub("_", (value or "").strip())
    s = re.sub(r"_+", "_", re.sub(r"\s+", "_", s)).strip("._-")
    return s[:limit]


def video_file_stem(product_name: str = "", title: str = "",
                    video_type: str = "", market: str = "") -> str:
    """AI 视频业务命名主干：产品名称_视频类型_站点（空段跳过）"""
    parts = [
        _clean_file_part(product_name or title or "AI视频"),
        _clean_file_part(video_type),
        _clean_file_part(market, 20),
    ]
    return "_".join(p for p in parts if p) or "AI视频"


def _task_video_name(task_id: int) -> str:
    """收片写入 TOS 的对象名：产品名称_视频类型_站点_任务ID

    带任务 ID 保证同产品/类型/站点多次生成不互相覆盖。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        r = db.query(
            AIVideoTask.product_name, AIVideoTask.title,
            AIVideoTask.video_type, AIVideoTask.market,
        ).filter(AIVideoTask.id == task_id).first()
    finally:
        db.close()
    if not r:
        return f"AI视频_{task_id}"
    stem = video_file_stem(r[0] or "", r[1] or "", r[2] or "", r[3] or "")
    return f"{stem}_{task_id}"


def _update_task(task_id: int, only_active: bool = False, **fields) -> bool:
    """独立会话更新任务记录（后台线程中使用），返回是否真正写入

    only_active=True 时仅在任务仍处于「排队中/生成中」才写入，
    防止双后端同库场景下，本进程的迟到结果覆盖另一进程已写入的「已完成」。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        q = db.query(AIVideoTask).filter(AIVideoTask.id == task_id)
        if only_active:
            q = q.filter(AIVideoTask.status.in_(["排队中", "生成中"]))
        updated = q.update(fields, synchronize_session=False)
        db.commit()
        if only_active and not updated:
            logger.info(f"[H3视频] 任务 {task_id} 状态已被其他进程更新，跳过写入 {fields.get('status')}")
        return bool(updated)
    except Exception as e:
        logger.error(f"[H3视频] 更新任务 {task_id} 状态失败: {e}")
        db.rollback()
        return False
    finally:
        db.close()


def _download_url(url: str, timeout: int = 1800) -> bytes:
    """下载公网成片到内存（并发收片自愈用）；网络中断自动重试 3 次"""
    last_err: Optional[Exception] = None
    for attempt in range(1, 4):
        try:
            resp = requests.get(url, timeout=timeout, stream=True)
            resp.raise_for_status()
            buf = io.BytesIO()
            for chunk in resp.iter_content(1 << 20):
                buf.write(chunk)
            return buf.getvalue()
        except Exception as e:
            last_err = e
            if attempt < 3:
                logger.warning(f"[H3视频] 成片下载中断（第 {attempt} 次），5 秒后重试: {e}")
                threading.Event().wait(5)
    raise last_err


def _get_task_video_url(task_id: int) -> str:
    """读取任务当前的成片 URL（用于判断本进程上传对象是否最终被引用）"""
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        row = db.query(AIVideoTask.video_url).filter(AIVideoTask.id == task_id).first()
        return (row[0] if row else "") or ""
    except Exception:
        return ""
    finally:
        db.close()


def _overwrite_if_same_prompt(task_id: int, prompt_id: str, video_url: str) -> bool:
    """并发收片冲突兜底：同一 ComfyUI 任务的另一 worker 已抢先写「已完成」时，
    用本进程已完成比例/音频/标记校正的成片覆盖其旧结果；归属已变（如用户重试换了
    prompt）则不动，避免覆盖更新的结果。返回是否覆盖成功。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        task = db.query(AIVideoTask).filter(AIVideoTask.id == task_id).first()
        if not task:
            return False
        if task.status != "已完成" or (task.h3_prompt_id or "") != prompt_id:
            logger.warning(
                f"[H3视频] 任务 {task_id} 收片冲突但归属已变（status={task.status}），"
                f"保留现有成片: {task.video_url}"
            )
            return False
        if task.video_url == video_url:
            return False
        old_url = task.video_url
        task.video_url = video_url
        task.finished_at = datetime.now()
        task.error_message = None
        db.commit()
        logger.warning(
            f"[H3视频] 任务 {task_id} 检测到并发收片，已用本进程校正后成片覆盖旧结果: {old_url} → {video_url}"
        )
        # 被替换的旧对象若无任何业务引用，顺手清理，避免 TOS 堆积
        _delete_if_unreferenced(old_url, "被覆盖的旧成片")
        return True
    except Exception as e:
        logger.error(f"[H3视频] 任务 {task_id} 并发收片冲突处理失败: {e}")
        db.rollback()
        return False
    finally:
        db.close()


def _delete_if_unreferenced(url: str, reason: str) -> None:
    """删除没有任何业务表引用的 TOS 成片对象

    多机同库并发收片时，每个进程都会各自上传一份，只有最终写入 DB 的那份被引用，
    其余成为孤儿。用引用检查后删除，避免 TOS 桶里堆积重复的视频。
    """
    if not url or not url.startswith("http"):
        return
    from database.database import SessionLocal
    from sqlalchemy import text

    db = SessionLocal()
    try:
        hit = db.execute(text(
            "SELECT 1 FROM video_upscale_tasks WHERE video_url = :u "
            "UNION ALL SELECT 1 FROM media_requests WHERE hd_url = :u "
            "UNION ALL SELECT 1 FROM video_binding_requests WHERE video_url = :u "
            "UNION ALL SELECT 1 FROM ai_video_tasks WHERE video_url = :u "
            "UNION ALL SELECT 1 FROM products WHERE video_url = :u "
            "UNION ALL SELECT 1 FROM products WHERE videos LIKE :like "
            "LIMIT 1"
        ), {"u": url, "like": f"%{url}%"}).first()
    except Exception as e:
        logger.warning(f"[H3视频] 对象引用检查失败，保守保留 {url}: {e}")
        return
    finally:
        db.close()
    if hit:
        logger.info(f"[H3视频] 对象仍被引用，保留（{reason}）: {url}")
        return
    from services import tos_service

    if tos_service.delete_file(url):
        logger.info(f"[H3视频] 已删除无引用对象（{reason}）: {url}")


def _heal_completed_result(task_id: int, prompt_id: str) -> None:
    """早退自愈：任务被其他进程（可能是旧代码）抢先完成时，检查其成片是否已按严格比例
    裁剪、音频采样率校正并写入合成内容标记，若未处理则下载 → 校正 → 重新上传并覆盖，
    保证多机同库场景下最终成片质量一致。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        task = db.query(AIVideoTask).filter(AIVideoTask.id == task_id).first()
        if not task or task.status != "已完成" or not task.video_url:
            return
        if (task.h3_prompt_id or "") != prompt_id:
            return
        url = task.video_url
        ratio = task.ratio or ""
    finally:
        db.close()
    try:
        logger.info(f"[H3视频] 任务 {task_id} 被他进程完成，检查成片是否需要补处理: {url}")
        content = _download_url(url)
        normalized = normalize_video_aspect(content, ratio)
        if normalized is None:
            logger.info(f"[H3视频] 任务 {task_id} 成片已符合要求，无需补处理")
            return
        from services import tos_service

        new_url = tos_service.upload_file(
            normalized, f"heal-{task_id}.mp4", content_type="video/mp4", subdir="ai-video",
            custom_name=f"{_task_video_name(task_id)}_heal_{int(time.time())}",
        )
        if _overwrite_if_same_prompt(task_id, prompt_id, new_url):
            logger.warning(f"[H3视频] 任务 {task_id} 早退自愈完成：成片已替换为校正后版本 {new_url}")
        else:
            _delete_if_unreferenced(new_url, "自愈上传未被引用")
    except Exception as e:
        logger.warning(f"[H3视频] 任务 {task_id} 早退自愈失败（保留现有成片）: {e}")


def _run_task(task_id: int, h3_prompt_id: str) -> None:
    """后台线程：轮询任务状态，完成后下载并上传 TOS

    ComfyUI 串行执行：任务先在 queue_pending 排队，开始执行进入 queue_running，
    执行完移入 history。据此区分「排队中」与「生成中」。
    重复启动防护由 _ensure_worker / _prepare_and_run 负责（_running 集合）。
    """
    from services import tos_service

    logger.info(f"[H3视频] 任务 {task_id}（ComfyUI {h3_prompt_id}）开始轮询")
    interval = max(5, int(settings.H3_POLL_INTERVAL))
    max_polls = max(1, int(settings.H3_MAX_WAIT_MINUTES * 60 / interval))
    last_status = ""  # 仅状态变化时写库，避免每轮空写
    started_written = False  # 首次进入「生成中」记录开始时间，耗时不含排队

    def set_status(status: str) -> None:
        nonlocal last_status, started_written
        if status != last_status:
            if status == "生成中" and not started_written:
                _update_task(task_id, status=status, started_at=datetime.now())
                started_written = True
            else:
                _update_task(task_id, status=status)
            last_status = status

    # 配置缺失守卫：H3_BASE_URL 为空时 _api() 会拼出无 scheme 的 URL，
    # 每次查询必然失败 → 轮询线程最多空转 240 分钟刷屏。直接终止并落失败态。
    if not (settings.H3_BASE_URL or "").strip():
        _update_task(task_id, status="失败",
                     error_message="H3_BASE_URL 未配置（.env 需配置 ComfyUI 服务地址/账号密码）")
        logger.error(f"[H3视频] 任务 {task_id} 终止: H3_BASE_URL 未配置，请在 .env 配置 H3_BASE_URL / H3_AUTH_USER / H3_AUTH_PASSWORD")
        return

    try:
        consecutive_failures = 0  # 连续查询失败：配置缺失/服务不可达等确定性错误，快速失败
        timeout_failures = 0      # 连续查询超时：ComfyUI 串行执行重任务时响应慢属正常现象，容忍更久
        last_query_error = ""     # 最近一次查询异常（写入失败原因，便于直接定位配置/网络问题）
        for _ in range(max_polls):
            threading.Event().wait(interval)
            # 取消/状态变更检查：任务已不在进行中（如被用户取消）时退出轮询
            status_now, latest_prompt_id = _get_h3_task_state(task_id)
            if status_now not in ("排队中", "生成中"):
                # 他进程（可能跑旧代码）抢先完成时，检查其成片是否未经裁剪/音频/标记校正，若是则补处理并覆盖
                if status_now == "已完成" and latest_prompt_id == h3_prompt_id:
                    _heal_completed_result(task_id, h3_prompt_id)
                logger.info(f"[H3视频] 任务 {task_id} 状态已变更，轮询退出")
                return
            # 插队会删除旧队列条目并以新 ID 重新提交：每轮跟随 DB 中最新的 ComfyUI 任务 ID
            if latest_prompt_id and latest_prompt_id != h3_prompt_id:
                logger.info(
                    f"[H3视频] 任务 {task_id} ComfyUI ID 变更: {h3_prompt_id} → {latest_prompt_id}（插队重排）"
                )
                h3_prompt_id = latest_prompt_id
            try:
                history = _api("GET", f"/history/{h3_prompt_id}").json()
            except requests.exceptions.Timeout as e:
                # 超时不算服务故障：ComfyUI 忙时 HTTP 响应可能超过请求超时，任务本身仍在正常运行
                timeout_failures += 1
                if timeout_failures % 40 == 1:
                    logger.warning(
                        f"[H3视频] 任务 {task_id} 查询超时（连续 {timeout_failures} 次，ComfyUI 可能正忙）: {e}"
                    )
                if timeout_failures >= 240:
                    _update_task(
                        task_id, only_active=True, status="失败",
                        error_message="ComfyUI 长时间无响应（连续 1 小时查询超时），请检查 ComfyUI 服务后重新提交",
                        finished_at=datetime.now(),
                    )
                    logger.error(f"[H3视频] 任务 {task_id} 连续查询超时，终止轮询")
                    return
                continue
            except Exception as e:
                consecutive_failures += 1
                last_query_error = str(e)
                logger.warning(
                    f"[H3视频] 任务 {task_id} 查询失败（连续 {consecutive_failures} 次）: {e}"
                )
                if consecutive_failures >= 20:
                    _update_task(
                        task_id, only_active=True, status="失败",
                        error_message=f"ComfyUI 服务连接失败（连续 {consecutive_failures} 次查询异常，轮询间隔 {interval} 秒）：{last_query_error[:200]}；请检查服务器 H3_BASE_URL 等配置与网络后重试",
                        finished_at=datetime.now(),
                    )
                    logger.error(f"[H3视频] 任务 {task_id} 连续查询失败，终止轮询")
                    return
                continue
            consecutive_failures = 0
            timeout_failures = 0

            item = history.get(h3_prompt_id)
            if item is None:
                # 不在 history：查队列区分排队/执行中
                try:
                    queue = _api("GET", "/queue").json()
                except Exception as e:
                    logger.warning(f"[H3视频] 任务 {task_id} 查询队列失败: {e}")
                    continue
                running_ids = {e[1] for e in (queue.get("queue_running") or []) if len(e) > 1}
                pending_ids = {e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1}
                if h3_prompt_id in running_ids:
                    set_status("生成中")
                elif h3_prompt_id in pending_ids:
                    set_status("排队中")
                # 两者都不在：瞬态（刚提交待入队/刚完成待写入 history），保持现状
                continue

            status_str = (item.get("status") or {}).get("status_str")
            if status_str == "success":
                finfo = _extract_output_file(item)
                if not finfo:
                    _update_task(
                        task_id, only_active=True, status="失败", error_message="生成完成但未找到成片文件",
                        finished_at=datetime.now(),
                    )
                    logger.error(f"[H3视频] 任务 {task_id} 找不到输出文件: {item.get('outputs')}")
                    return

                # 防重复收片：双进程同库场景下其他进程可能已完成本任务（下载+上传耗时长，竞态窗口大）
                if _get_h3_task_status(task_id) == "已完成":
                    # 他进程可能跑旧代码未做裁剪/音频/标记校正，收片前补检一次
                    _heal_completed_result(task_id, h3_prompt_id)
                    logger.info(f"[H3视频] 任务 {task_id} 已被其他进程完成，跳过重复收片")
                    return

                content, filename = _download_video(finfo)
                logger.info(f"[H3视频] 任务 {task_id} 成片已下载，{len(content) // 1024}KB")
                # 上传前严格校正比例：模型输出为近似比例（如 16:9 → 736x416），
                # 亚马逊等平台按精确宽高比校验会判不合规
                cropped = normalize_video_aspect(content, _get_task_ratio(task_id))
                if cropped is not None:
                    content = cropped
                    filename = os.path.splitext(filename)[0] + ".mp4"
                logger.info(
                    f"[H3视频] 任务 {task_id} 待上传成片: {len(content) // 1024}KB，"
                    f"合成内容标记: {'已写入' if has_synthetic_marker(content) else '缺失'}"
                )
                video_url = tos_service.upload_file(
                    content, filename, content_type="video/mp4", subdir="ai-video",
                    custom_name=_task_video_name(task_id),
                )
                written = _update_task(
                    task_id, only_active=True, status="已完成", video_url=video_url,
                    finished_at=datetime.now(), error_message=None,
                )
                if written:
                    logger.info(f"[H3视频] 任务 {task_id} 完成: {video_url}")
                elif cropped is not None and _overwrite_if_same_prompt(task_id, h3_prompt_id, video_url):
                    logger.warning(
                        f"[H3视频] 任务 {task_id} 并发收片冲突：他进程先写入了原始成片，"
                        f"已用本进程校正后成片覆盖: {video_url}"
                    )
                else:
                    logger.warning(
                        f"[H3视频] 任务 {task_id} 完成写入被跳过（他进程已完成），本进程成片未入库: {video_url}"
                    )
                # 本进程上传的对象若最终未被任务引用（他进程结果胜出），删除避免 TOS 堆积
                if _get_task_video_url(task_id) != video_url:
                    _delete_if_unreferenced(video_url, "本次上传未被任务引用")
                return

            if status_str in ("error", "failed"):
                msgs = json.dumps(
                    (item.get("status") or {}).get("messages", []), ensure_ascii=False
                )[:800]
                _update_task(
                    task_id, only_active=True, status="失败", error_message=msgs or "生成失败",
                    finished_at=datetime.now(),
                )
                logger.error(f"[H3视频] 任务 {task_id} 生成失败: {msgs}")
                return

            # history 里但状态异常，兜底视为执行中
            set_status("生成中")

        _update_task(
            task_id, only_active=True, status="失败",
            error_message=f"生成超时（超过 {settings.H3_MAX_WAIT_MINUTES} 分钟）",
            finished_at=datetime.now(),
        )
        logger.error(f"[H3视频] 任务 {task_id} 等待超时")
    except Exception as e:
        # only_active：本异常多发生在收片阶段（下载/上传），此时其他进程可能已把任务置为已完成，不得覆盖
        logger.error(f"[H3视频] 任务 {task_id} 处理异常: {e}")
        _update_task(task_id, only_active=True, status="失败",
                     error_message=f"收片阶段异常（ComfyUI 生成结果不受影响，可点重试收片）：{str(e)[:600]}",
                     finished_at=datetime.now())
    finally:
        with _lock:
            _running.discard(task_id)


def _ensure_worker(task_id: int, h3_prompt_id: Optional[str] = None, *,
                   prep_kwargs: Optional[Dict[str, Any]] = None) -> None:
    """确保某任务有后台线程在跑（避免重复启动）

    - prep_kwargs 提供时：先执行准备（上传参考图/提示词优化/提交工作流）再轮询
    - 否则认为工作流已提交（服务重启恢复场景），直接轮询
    - 未启用 worker 的进程直接忽略，等启用 worker 的实例扫描接管
    """
    if not _worker_enabled():
        return
    with _lock:
        if task_id in _running:
            return
        _running.add(task_id)
    if prep_kwargs is not None:
        threading.Thread(
            target=_prepare_and_run, args=(task_id,), kwargs=prep_kwargs,
            daemon=True, name=f"h3-video-task-{task_id}",
        ).start()
    else:
        threading.Thread(
            target=_run_task, args=(task_id, h3_prompt_id), daemon=True,
            name=f"h3-video-task-{task_id}",
        ).start()


def submit_video_task(
    *,
    tenant_id: int,
    user_id: int,
    creator_name: str = "",
    title: str,
    prompt: str,
    images: List[Tuple[str, bytes]],
    duration: int,
    resolution: str,
    ratio: str,
    model: str,
    market: str,
    voiceover_language: str = "自动",
    video_type: str = "口播带货",
    product_code: str = "",
    product_name: str = "",
) -> Dict[str, Any]:
    """提交视频生成任务：落库后立即返回，准备（上传/优化/提交工作流）与轮询全部在后台线程

    :param images: [(文件名, 图片字节)]，1~9 张
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    if not images:
        raise H3VideoError("请至少上传一张参考图")
    if len(images) > 9:
        raise H3VideoError("最多上传 9 张参考图")

    # 1. 先落库，拿到任务 ID（后续进度都回写到这条记录）
    db = SessionLocal()
    try:
        task = AIVideoTask(
            tenant_id=tenant_id, user_id=user_id, creator_name=creator_name,
            title=title, status="排队中", prompt=prompt,
            product_code=product_code or None, product_name=product_name or None,
            market=market, voiceover_language=voiceover_language, video_type=video_type,
            model=model, resolution=resolution, duration=duration, ratio=ratio,
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        task_id = task.id
    finally:
        db.close()

    # 2. 未启用 worker 的进程只提供 API：参考图需同步存 TOS，供 cloud worker 扫描接管时下载
    if _worker_enabled():
        # 本进程即 worker：参考图上传/提示词优化/工作流提交全部移入后台线程，
        # 避免 9 张图时前端转圈数分钟（多张 TOS 上传 + LLM 优化 + 多张 ComfyUI 上传）
        _ensure_worker(
            task_id,
            prep_kwargs={
                "title": title,
                "prompt": prompt,
                "images": images,
                "duration": duration,
                "resolution": resolution,
                "ratio": ratio,
                "voiceover_language": voiceover_language,
                "video_type": video_type,
            },
        )
    else:
        stored_urls = _store_reference_images(task_id, images)
        if len(stored_urls) != len(images):
            # 参考图未完整保存到 TOS 时 cloud worker 无法接管，明确落失败便于用户重试
            _update_task(
                task_id, status="失败",
                error_message="参考图保存失败（TOS 未配置或上传失败），无法交由视频生成 worker 处理，请检查 TOS 配置后重试",
                finished_at=datetime.now(),
            )
            logger.error(f"[H3视频] 任务 {task_id} 参考图未能保存到 TOS，无法交由 worker 接管，已标记失败")
        else:
            logger.info(
                f"[H3视频] 任务 {task_id} 已创建（{len(stored_urls)} 张参考图），"
                "等待启用 AI 视频 worker 的实例接管"
            )

    db = SessionLocal()
    try:
        return _serialize(db.query(AIVideoTask).filter(AIVideoTask.id == task_id).first())
    finally:
        db.close()


def _prepare_and_run(
    task_id: int,
    *,
    title: str,
    prompt: str,
    images: Optional[List[Tuple[str, bytes]]] = None,
    image_urls: Optional[List[str]] = None,
    images_stored: bool = False,
    duration: int,
    resolution: str,
    ratio: str,
    voiceover_language: str,
    video_type: str = "口播带货",
) -> None:
    """后台线程：参考图传 TOS → 提示词二次优化 → 提交工作流 → 轮询直到完成

    全程在后台执行，接口层只负责落库后立即返回。
    worker 扫描接管时通过 image_urls 从 TOS 下载参考图（images_stored=True，不再重复上传）。
    """
    try:
        with _lock:
            _running.add(task_id)

        if images is None:
            if not image_urls:
                raise H3VideoError("任务缺少参考图地址，无法继续生成")
            images = _download_reference_images(image_urls)
            images_stored = True

        # 1. 参考图存 TOS（并行上传），供前端「参考图片」展示；
        #    提交/接管时已存过的不再重复上传
        if not images_stored:
            _store_reference_images(task_id, images)

        # 2. 提示词二次优化：按 H3 官方指南改写为 Ref2VA 六段式英文提示词；失败回退原始方案文本
        person_picture = _detect_person_picture(prompt, len(images))
        optimized_prompt = ""
        if settings.H3_PROMPT_OPTIMIZE:
            try:
                optimized_prompt = optimize_h3_prompt(
                    plan_prompt=prompt,
                    duration=duration,
                    ratio=ratio,
                    image_count=len(images),
                    voiceover_language=voiceover_language,
                    product_name=title,
                    person_picture=person_picture,
                    video_type=video_type,
                )
                _update_task(task_id, h3_prompt=optimized_prompt)
                logger.info(
                    f"[H3视频] 任务 {task_id} 提示词已优化，{len(optimized_prompt)} 字符"
                    + (f"，人物参考 <Picture {person_picture}>" if person_picture else "")
                )
            except Exception as e:
                logger.warning(f"[H3视频] 任务 {task_id} 提示词优化失败，回退原始提示词: {e}")

        # 3. 参考图并行上传 ComfyUI 后提交工作流
        try:
            def _to_comfy(item) -> str:
                idx, (_, content) = item
                return _upload_image(idx, content)

            with ThreadPoolExecutor(max_workers=5) as ex:
                image_names = list(ex.map(_to_comfy, enumerate(images)))

            workflow = _build_workflow(
                prompt=optimized_prompt or prompt,
                duration=duration,
                resolution=resolution,
                ratio=ratio,
                image_names=image_names,
                with_ref_note=not optimized_prompt,
                person_picture=person_picture,
            )
            # 生图优先：有生图任务在等 ComfyUI 时先让路（上限 COMFY_IMAGE_PRIORITY_WAIT_SECONDS）
            from services import comfy_priority

            comfy_priority.wait_before_enqueue("H3视频", task_id)
            resp = _api("POST", "/prompt", json={"prompt": workflow})
            h3_prompt_id = resp.json()["prompt_id"]
        except Exception as e:
            logger.error(f"[H3视频] 任务 {task_id} 提交失败: {e}")
            _update_task(task_id, status="失败", error_message=str(e)[:900],
                         finished_at=datetime.now())
            with _lock:
                _running.discard(task_id)
            return

        # 提交成功仅代表进入 ComfyUI 队列，保持「排队中」；开始执行后由轮询线程按 /queue 判定改「生成中」
        _update_task(task_id, h3_prompt_id=h3_prompt_id)
        logger.info(f"[H3视频] 任务 {task_id} 已提交，ComfyUI ID={h3_prompt_id}")

        # 4. 同线程继续轮询进度直到完成（成功后 finally 里清除 _running）
        _run_task(task_id, h3_prompt_id)
    except Exception as e:
        logger.error(f"[H3视频] 任务 {task_id} 准备阶段异常: {e}")
        _update_task(task_id, only_active=True, status="失败", error_message=str(e)[:900],
                     finished_at=datetime.now())
        with _lock:
            _running.discard(task_id)


def _serialize(task, include_h3_prompt: bool = False) -> Dict[str, Any]:
    """任务记录 → 前端结构

    h3_prompt 单条可达数 KB，列表接口不返回（20 条约 100KB，是历史加载慢的主因），
    仅在详情接口按需携带。
    """
    if not task:
        return {}
    try:
        images = json.loads(task.images) if task.images else []
    except Exception:
        images = []
    # 生成耗时（秒）：完成时间 - 开始生成时间（无开始时间回退提交时间，兼容历史数据）
    cost_seconds = None
    if task.finished_at:
        start = task.started_at or task.created_at
        if start:
            try:
                cost_seconds = int((task.finished_at - start).total_seconds())
            except Exception:
                cost_seconds = None
    item = {
        "id": task.id,
        "title": task.title or "视频生成任务",
        "status": task.status,
        "creator_name": task.creator_name or "",
        "prompt": task.prompt or "",
        "product_code": task.product_code or "",
        "product_name": task.product_name or "",
        "market": task.market,
        "voiceover_language": task.voiceover_language or "自动",
        "video_type": task.video_type or "口播带货",
        "model": task.model,
        "resolution": task.resolution,
        "duration": task.duration,
        "ratio": task.ratio,
        "images": images,
        "video_url": task.video_url,
        "h3_prompt_id": task.h3_prompt_id or "",
        "cost_seconds": cost_seconds,
        "error_message": task.error_message,
        "created_at": task.created_at.strftime("%Y-%m-%d %H:%M") if task.created_at else "",
    }
    if include_h3_prompt:
        item["h3_prompt"] = task.h3_prompt or ""
    return item


# ComfyUI /queue 响应实测 5~6 秒，列表接口同步等待会让切页/轮询明显卡顿。
# 这里改为「快照 + 后台刷新」：请求立即用现有快照计算，快照过期时异步刷新，
# 下一次轮询即可拿到最新排队位置，接口本身不再被 /queue 阻塞。
_QUEUE_SNAPSHOT_TTL = 10  # 秒：同一时刻最多每 10 秒刷新一次队列快照
_queue_snapshot: Dict[str, Any] = {
    "ts": 0.0,
    "running": [],
    "pending": [],
    "refreshing": False,
}
_queue_snapshot_lock = threading.Lock()


def _refresh_queue_snapshot() -> None:
    """后台线程刷新 ComfyUI 队列快照（失败也更新时间戳，避免每个请求都立刻重试）"""
    try:
        queue = _api("GET", "/queue", timeout=15).json()
        running = [e[1] for e in (queue.get("queue_running") or []) if len(e) > 1]
        pending = [e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1]
        with _queue_snapshot_lock:
            _queue_snapshot.update(ts=time.time(), running=running, pending=pending)
    except Exception as e:
        logger.warning(f"[H3视频] 刷新 ComfyUI 队列快照失败: {e}")
        with _queue_snapshot_lock:
            _queue_snapshot["ts"] = time.time()
    finally:
        with _queue_snapshot_lock:
            _queue_snapshot["refreshing"] = False


def _get_queue_snapshot() -> Tuple[List[Any], List[Any], bool]:
    """读取队列快照（不阻塞）。返回 (running_ids, pending_ids, 是否已有快照)"""
    with _queue_snapshot_lock:
        expired = time.time() - _queue_snapshot["ts"] > _QUEUE_SNAPSHOT_TTL
        if expired and not _queue_snapshot["refreshing"]:
            _queue_snapshot["refreshing"] = True
            threading.Thread(target=_refresh_queue_snapshot, daemon=True).start()
        return (
            list(_queue_snapshot["running"]),
            list(_queue_snapshot["pending"]),
            _queue_snapshot["ts"] > 0,
        )


def _compute_queue_ahead(db) -> Dict[int, int]:
    """计算进行中任务各自「前方的任务数」（全租户口径，与 ComfyUI 实际执行顺序一致）

    - 生成中任务：0（无任务在它前面）
    - 已提交 ComfyUI 的排队任务：pending 队列中位于其前的条目数 + 执行中任务数
    - 尚未提交（仍在上传参考图/优化提示词）的排队任务：排在当前队列末尾之后，按提交顺序递增
    - 快照尚未建立（首次请求/ComfyUI 不可达）时回退：按任务提交顺序（ID 升序）估算
    """
    from models.ai_video_task import AIVideoTask

    rows = (
        db.query(AIVideoTask.id, AIVideoTask.status, AIVideoTask.h3_prompt_id)
        .filter(AIVideoTask.status.in_(["排队中", "生成中"]), AIVideoTask.deleted_at.is_(None))
        .all()
    )
    if not rows:
        return {}
    running_ids, pending_ids, has_snapshot = _get_queue_snapshot()
    if not has_snapshot:
        return {
            r.id: (0 if r.status == "生成中" else i)
            for i, r in enumerate(sorted(rows, key=lambda x: x.id))
        }

    running_count = len(running_ids)
    preparing = sorted((r for r in rows if not r.h3_prompt_id), key=lambda x: x.id)
    base = running_count + len(pending_ids)
    ahead: Dict[int, int] = {}
    for r in rows:
        pid = r.h3_prompt_id
        if r.status == "生成中" or (pid and pid in running_ids):
            ahead[r.id] = 0
        elif pid and pid in pending_ids:
            ahead[r.id] = pending_ids.index(pid) + running_count
        elif not pid:
            ahead[r.id] = base + sum(1 for p in preparing if p.id < r.id)
        else:
            ahead[r.id] = base  # 瞬态：不在队列中（待入队/刚结束待写 history），按队尾估算
    return ahead


def list_video_tasks(
    tenant_id: int, page: int = 1, page_size: int = 10, keyword: str = "", bind_status: str = "all",
    video_type: str = "all",
) -> Dict[str, Any]:
    """租户的视频生成任务列表（按时间倒序，不做账号隔离）。含失败任务及其失败原因。

    keyword 模糊匹配产品编码 / 产品品名 / 任务标题。
    bind_status: all=全部 / bound=已绑定 / unbound=未绑定（按审核通过的绑定申请判定成片地址）。
    video_type: all=全部 / 口播带货 / 产品展示（历史 NULL 视为口播带货）。
    返回 {"items": [...], "total": 总条数}，供前端分页，items 内含 bound 绑定状态。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask
    from models.video_binding_request import VideoBindingRequest
    from sqlalchemy import or_, text

    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    db = SessionLocal()
    try:
        query = db.query(AIVideoTask).filter(
            AIVideoTask.tenant_id == tenant_id,
            AIVideoTask.deleted_at.is_(None),
        )
        keyword = (keyword or "").strip()
        if keyword:
            like = f"%{keyword}%"
            query = query.filter(
                or_(
                    AIVideoTask.product_code.ilike(like),
                    AIVideoTask.product_name.ilike(like),
                    AIVideoTask.title.ilike(like),
                )
            )
        vt = (video_type or "").strip()
        if vt and vt != "all":
            if vt == "口播带货":
                # 历史数据 video_type 为 NULL 时按口播带货展示
                query = query.filter(
                    or_(
                        AIVideoTask.video_type == "口播带货",
                        AIVideoTask.video_type.is_(None),
                        AIVideoTask.video_type == "",
                    )
                )
            else:
                query = query.filter(AIVideoTask.video_type == vt)
        # 绑定状态筛选：预计算"已绑定 URL 集合"，避免逐行相关子查询 + 全表 LIKE（切换标签慢的根因）
        # 绑定判定口径：审核通过的绑定申请，或产品视频列表已包含该地址（旧直绑数据无申请记录）。
        # products 里有视频的只有几百行，单列拉取远快于在 SQL 里对每行任务做相关子查询。
        approved_urls = {
            u
            for (u,) in db.query(VideoBindingRequest.video_url)
            .filter(
                VideoBindingRequest.tenant_id == tenant_id,
                VideoBindingRequest.status == "approved",
                VideoBindingRequest.deleted_at.is_(None),
            )
            .all()
            if u
        }
        bound_urls: set = set(approved_urls)
        prod_single = [
            u
            for (u,) in db.execute(
                text("SELECT video_url FROM products WHERE tenant_id = :tid AND deleted_at IS NULL "
                     "AND video_url IS NOT NULL AND video_url != ''"),
                {"tid": tenant_id},
            ).fetchall()
        ]
        bound_urls.update(prod_single)
        for (vids,) in db.execute(
            text("SELECT videos FROM products WHERE tenant_id = :tid AND deleted_at IS NULL "
                 "AND videos IS NOT NULL AND videos != ''"),
            {"tid": tenant_id},
        ).fetchall():
            try:
                parsed = json.loads(vids)
                if isinstance(parsed, list):
                    bound_urls.update(u for u in parsed if u)
                else:
                    bound_urls.add(parsed)
            except Exception:
                bound_urls.add(vids)
        if bind_status in ("bound", "unbound"):
            # 仅筛选时才需要「该租户全部任务的 (id, video_url)」：
            # 全部状态下只用 bound_urls 给当前页逐行判定，省掉一次全量扫描
            task_url_pairs = (
                db.query(AIVideoTask.id, AIVideoTask.video_url)
                .filter(AIVideoTask.tenant_id == tenant_id, AIVideoTask.deleted_at.is_(None))
                .all()
            )
            bound_task_ids = {task_id for task_id, u in task_url_pairs if u and u in bound_urls}
            if bind_status == "bound":
                query = query.filter(AIVideoTask.id.in_(bound_task_ids)) if bound_task_ids else query.filter(False)
            else:
                query = query.filter(~AIVideoTask.id.in_(bound_task_ids)) if bound_task_ids else query
        total = query.count()
        # h3_prompt 为长文本，列表不读取该列（连同 _serialize 不输出），避免大字段拖慢加载
        from sqlalchemy.orm import defer

        rows = (
            query.options(defer(AIVideoTask.h3_prompt))
            .order_by(AIVideoTask.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        items = [_serialize(r) for r in rows]
        # 附加绑定状态：直接用预计算的 bound_urls 集合判断，无需再查库
        for r, item in zip(rows, items):
            item["bound"] = bool(r.video_url) and r.video_url in bound_urls
        # 附加已完成的超分结果（按源视频地址匹配，取最新一条），供前端并排对比展示
        try:
            from models.video_upscale_task import VideoUpscaleTask

            video_urls = [r.video_url for r in rows if r.video_url]
            if video_urls:
                up_rows = (
                    db.query(VideoUpscaleTask)
                    .filter(
                        VideoUpscaleTask.tenant_id == tenant_id,
                        VideoUpscaleTask.status == "已完成",
                        VideoUpscaleTask.deleted_at.is_(None),
                        VideoUpscaleTask.source_video_url.in_(video_urls),
                    )
                    .order_by(VideoUpscaleTask.id.desc())
                    .all()
                )
                mapping: Dict[str, str] = {}
                for up in up_rows:
                    if up.source_video_url and up.video_url:
                        mapping.setdefault(up.source_video_url, up.video_url)
                for r, item in zip(rows, items):
                    if r.video_url and r.video_url in mapping:
                        item["upscale_video_url"] = mapping[r.video_url]
        except Exception as e:
            logger.warning(f"生成历史附加超分结果失败: {e}")
        # 附加排队位置（仅排队中任务）：前端显示「前方x条任务」
        if any(r.status == "排队中" for r in rows):
            try:
                ahead_map = _compute_queue_ahead(db)
                for r, item in zip(rows, items):
                    if r.status == "排队中":
                        item["queue_ahead"] = ahead_map.get(r.id)
            except Exception as e:
                logger.warning(f"生成历史附加排队位置失败: {e}")
        return {"items": items, "total": total}
    finally:
        db.close()


def get_video_task_detail(tenant_id: int, task_id: int) -> Dict[str, Any]:
    """单个任务详情（含 h3_prompt 长文本，供详情弹窗按需加载）"""
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        task = (
            db.query(AIVideoTask)
            .filter(
                AIVideoTask.id == task_id,
                AIVideoTask.tenant_id == tenant_id,
                AIVideoTask.deleted_at.is_(None),
            )
            .first()
        )
        return _serialize(task, include_h3_prompt=True) if task else {}
    finally:
        db.close()


def update_video_task(
    tenant_id: int,
    task_id: int,
    *,
    title: Optional[str] = None,
    product_name: Optional[str] = None,
) -> Dict[str, Any]:
    """更新生成历史的品名（任务标题），product_name 有值时同步更新，供详情弹窗改品名。

    仅更新显式传入的字段，返回序列化后的任务详情；任务不存在返回空字典。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        task = (
            db.query(AIVideoTask)
            .filter(
                AIVideoTask.id == task_id,
                AIVideoTask.tenant_id == tenant_id,
                AIVideoTask.deleted_at.is_(None),
            )
            .first()
        )
        if not task:
            return {}
        if title is not None:
            cleaned = title.strip()
            if not cleaned:
                raise ValueError("品名不能为空")
            task.title = cleaned[:200]
        if product_name is not None:
            task.product_name = product_name.strip()[:200] or None
        db.commit()
        db.refresh(task)
        return _serialize(task)
    finally:
        db.close()


def _get_h3_task_status(task_id: int) -> Optional[str]:
    """读取任务当前状态（轮询循环内用于感知取消等状态变更）"""
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        r = db.query(AIVideoTask.status).filter(AIVideoTask.id == task_id).first()
        return r[0] if r else None
    finally:
        db.close()


def _get_h3_task_state(task_id: int) -> Tuple[Optional[str], Optional[str]]:
    """读取任务当前状态与 ComfyUI 任务 ID（轮询循环内感知取消与插队重排）"""
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        r = (
            db.query(AIVideoTask.status, AIVideoTask.h3_prompt_id)
            .filter(AIVideoTask.id == task_id)
            .first()
        )
        return (r[0], r[1]) if r else (None, None)
    finally:
        db.close()


def _cancel_comfyui_prompt(prompt_id: str) -> str:
    """向 ComfyUI 发送任务取消指令，返回操作说明。

    先查队列精确判定：执行中→移出队列+中断；排队中→仅移出；都无命中→查 history
    区分已结束/瞬态，瞬态兜底双发。不盲目双发：当前执行的是其他任务时误发
    /interrupt 会中断别人的任务。
    """
    try:
        queue = _api("GET", "/queue", timeout=15).json()
        running_ids = {e[1] for e in (queue.get("queue_running") or []) if len(e) > 1}
        pending_ids = {e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1}
    except Exception as e:
        logger.warning(f"[H3视频] 查询 ComfyUI 队列失败（{e}），保守双发取消指令")
        try:
            _api("POST", "/queue", timeout=15, json={"delete": [prompt_id]})
        except Exception:
            pass
        try:
            _api("POST", "/interrupt", timeout=15)
        except Exception:
            pass
        return "ComfyUI 查询失败，已尽力发送取消指令"

    if prompt_id in running_ids:
        try:
            _api("POST", "/queue", timeout=15, json={"delete": [prompt_id]})
        except Exception:
            pass
        try:
            _api("POST", "/interrupt", timeout=15)
        except Exception:
            pass
        return "已中断 ComfyUI 执行中的任务"
    if prompt_id in pending_ids:
        try:
            _api("POST", "/queue", timeout=15, json={"delete": [prompt_id]})
        except Exception as e:
            logger.warning(f"[H3视频] 移出 ComfyUI 队列失败: {e}")
            return "移出队列失败（任务仍标记为取消）"
        return "已从 ComfyUI 队列移除"

    # 都无命中：查 history 区分「已执行结束」与「状态切换瞬态」
    try:
        h = _api("GET", f"/history/{prompt_id}", timeout=15).json()
        if h.get(prompt_id):
            return "任务已执行结束（ComfyUI 端无需取消）"
    except Exception:
        pass
    # 瞬态兜底：任务恰在状态切换瞬间，双发覆盖
    try:
        _api("POST", "/queue", timeout=15, json={"delete": [prompt_id]})
    except Exception:
        pass
    try:
        _api("POST", "/interrupt", timeout=15)
    except Exception:
        pass
    return "任务处于状态切换瞬间，已发送取消指令"


def cancel_video_task(tenant_id: int, task_id: int) -> None:
    """取消排队中/生成中的任务：移出 ComfyUI 队列或中断执行，并标记为失败"""
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        task = db.query(AIVideoTask).filter(
            AIVideoTask.id == task_id,
            AIVideoTask.tenant_id == tenant_id,
            AIVideoTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise H3VideoError("任务不存在或已删除")
        if task.status not in ("排队中", "生成中"):
            raise H3VideoError("任务已结束，无需取消")
        prompt_id = task.h3_prompt_id
    finally:
        db.close()

    # 同步 ComfyUI：精确判定 + 瞬态兜底（见 _cancel_comfyui_prompt）
    cancelled_via = "任务无 ComfyUI 记录（直接标记取消）"
    if prompt_id:
        try:
            cancelled_via = _cancel_comfyui_prompt(prompt_id)
        except Exception as e:
            logger.warning(f"[H3视频] 取消任务 {task_id} 时操作 ComfyUI 失败: {e}")
            cancelled_via = "ComfyUI 操作失败（任务仍将标记为取消）"

    db = SessionLocal()
    try:
        db.query(AIVideoTask).filter(
            AIVideoTask.id == task_id,
            AIVideoTask.status.in_(["排队中", "生成中"]),
        ).update({
            "status": "失败", "error_message": "任务已手动取消",
            "finished_at": datetime.now(),
        }, synchronize_session=False)
        db.commit()
    finally:
        db.close()
    logger.info(f"[H3视频] 任务 {task_id} 已取消: {cancelled_via}")


def _jump_video_task_to_front(
    task_id: int,
    prompt_id: str,
    *,
    prompt: str,
    h3_prompt: str,
    images_json: str,
    duration: Optional[int],
    resolution: Optional[str],
    ratio: Optional[str],
) -> str:
    """把排队任务移到 ComfyUI 待执行队列最前：删除旧条目 → front:true 重新提交 → 回写新 prompt_id。

    返回新的 ComfyUI prompt_id；失败抛 H3VideoError。
    ComfyUI 本地 API 的 POST /prompt 支持 front 参数（true 表示插到队列最前）。
    """
    try:
        urls = json.loads(images_json) if images_json else []
    except Exception:
        urls = []
    urls = [u for u in urls if u]
    if not urls:
        raise H3VideoError("任务没有参考图地址，无法插队，请稍后重试或取消后重新提交")

    # 删除旧排队条目（已不在队列时为无害空操作）
    try:
        _api("POST", "/queue", timeout=15, json={"delete": [prompt_id]})
    except Exception as e:
        logger.warning(f"[H3视频] 插队任务 {task_id} 移出旧队列条目失败: {e}")

    # 防竞态复判：删除瞬间任务可能恰好开始执行，此时放弃重排，避免同一任务重复提交
    try:
        running2 = [e[1] for e in (_api("GET", "/queue", timeout=15).json().get("queue_running") or []) if len(e) > 1]
        if prompt_id in running2:
            raise H3VideoError("任务已开始生成，无需插队")
    except H3VideoError:
        raise
    except Exception:
        pass

    # 下载历史参考图 → 上传 ComfyUI → 重建工作流 → front:true 插队提交
    images = _download_reference_images(urls)
    person_picture = _detect_person_picture(prompt, len(images))

    def _up(item: Tuple[int, bytes]) -> str:
        idx, content = item
        return _upload_image(idx, content)

    with ThreadPoolExecutor(max_workers=5) as ex:
        image_names = list(ex.map(_up, enumerate([c for _, c in images])))

    workflow = _build_workflow(
        prompt=h3_prompt or prompt,
        duration=duration or 15,
        resolution=resolution or "0.5",
        ratio=ratio or "9:16",
        image_names=image_names,
        with_ref_note=not h3_prompt,
        person_picture=person_picture,
    )
    try:
        resp = _api("POST", "/prompt", timeout=60, json={"prompt": workflow, "front": True})
        new_prompt_id = resp.json()["prompt_id"]
    except Exception as e:
        raise H3VideoError(f"插队重新提交工作流失败: {str(e)[:200]}")

    _update_task(task_id, h3_prompt_id=new_prompt_id)
    logger.info(f"[H3视频] 任务 {task_id} 已插队重排: {prompt_id} → {new_prompt_id}")
    return new_prompt_id


def prioritize_video_task(tenant_id: int, task_id: int, mode: str) -> Tuple[str, str]:
    """排队任务插队，返回 (action, message)。

    mode="interrupt"：先取消当前执行中的任务（其记录由自身轮询线程按 ComfyUI 结果标记失败），
                      本任务立即开始生成；
    mode="wait"：不打断当前任务，本任务排到队首，当前任务完成后立即执行。

    实现：删除 ComfyUI 中本任务的旧排队条目 → front:true 重新提交工作流 → 回写新 prompt_id
    （轮询线程每轮从 DB 读取最新 ID，自动跟随）。interrupt 模式下先插队再中断，
    确保中断后弹出的是本任务而非其他排队任务。
    仅已提交 ComfyUI 的「排队中」任务可插队；准备中任务稍后再试。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    if mode not in ("interrupt", "wait"):
        raise H3VideoError("无效的插队方式")

    db = SessionLocal()
    try:
        task = db.query(AIVideoTask).filter(
            AIVideoTask.id == task_id,
            AIVideoTask.tenant_id == tenant_id,
            AIVideoTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise H3VideoError("任务不存在或已删除")
        if task.status == "生成中":
            raise H3VideoError("任务已在生成中，无需插队")
        if task.status != "排队中":
            raise H3VideoError("任务已结束，无需插队")
        fields = {
            "prompt_id": task.h3_prompt_id,
            "prompt": task.prompt or "",
            "h3_prompt": task.h3_prompt or "",
            "images_json": task.images or "",
            "duration": task.duration,
            "resolution": task.resolution,
            "ratio": task.ratio,
        }
    finally:
        db.close()

    prompt_id = fields["prompt_id"]
    if not prompt_id:
        raise H3VideoError("任务仍在准备中（上传参考图/提交工作流），请稍后再试")

    try:
        queue = _api("GET", "/queue", timeout=15).json()
        running_ids = [e[1] for e in (queue.get("queue_running") or []) if len(e) > 1]
        pending_ids = [e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1]
    except Exception as e:
        raise H3VideoError(f"查询 ComfyUI 队列失败，请稍后重试: {str(e)[:200]}")

    if prompt_id in running_ids:
        # DB 状态尚未被轮询线程刷新，实际已在生成
        raise H3VideoError("任务已开始生成，无需插队")

    is_front = prompt_id in pending_ids and pending_ids.index(prompt_id) == 0

    if mode == "interrupt" and running_ids:
        # 本任务不在队首时先插队，再中断当前任务——中断后弹出的才是本任务
        if not is_front:
            _jump_video_task_to_front(task_id, prompt_id, **{k: v for k, v in fields.items() if k != "prompt_id"})
        # 中断时用的是最初捕获的执行中 ID：若其间当前任务已自然结束，该 ID 落在 history 中，
        # _cancel_comfyui_prompt 判定后不会误中断已弹出的本任务
        try:
            _cancel_comfyui_prompt(running_ids[0])
        except Exception as e:
            logger.warning(f"[H3视频] 插队任务 {task_id} 中断当前任务失败: {e}")
        logger.info(f"[H3视频] 任务 {task_id} 插队（interrupt）：已中断当前任务 {running_ids[0]}")
        return ("interrupted", "已取消当前执行中的任务，本任务开始生成")

    # wait 模式（或 interrupt 但当前恰好无执行任务）：不动当前任务，只把本任务顶到队首
    if is_front:
        if mode == "interrupt":
            return ("already_front", "当前没有执行中的任务，本任务即将开始生成")
        return ("already_front", "本任务已是队首，将紧随当前任务执行" if running_ids else "本任务已是队首，即将开始生成")
    _jump_video_task_to_front(task_id, prompt_id, **{k: v for k, v in fields.items() if k != "prompt_id"})
    if mode == "interrupt":
        return ("jumped", "本任务已排到队首，即将开始执行")
    return ("jumped", "本任务已排到队首，当前任务完成后立即执行")


def _download_reference_images(urls: List[str]) -> List[Tuple[str, bytes]]:
    """服务端并行下载历史参考图字节（同区域 TOS/CDN，不走浏览器，避开 CORS 与前端代理）。

    任一张失败即抛错：静默少图会改变生成内容，宁可明确失败。
    """
    import requests as _requests

    def _fetch(idx_url: Tuple[int, str]) -> Tuple[str, bytes]:
        idx, url = idx_url
        resp = _requests.get(url, timeout=60)
        resp.raise_for_status()
        content_type = (resp.headers.get("content-type") or "").split(";")[0].strip()
        if not content_type.startswith("image/"):
            raise H3VideoError(f"参考图 {idx + 1} 地址不是图片")
        return (f"ref-{idx + 1}.jpg", resp.content)

    with ThreadPoolExecutor(max_workers=5) as ex:
        return list(ex.map(_fetch, enumerate(urls)))


def _resubmit_failed_task(task) -> Tuple[str, str]:
    """失败任务原位重试：服务端下载历史参考图，重置原记录并后台重跑准备+轮询。

    复用原任务记录（id 不变），提示词与全部生成参数沿用原任务；
    重置后由 _prepare_and_run 重新上传参考图/优化提示词/提交工作流。
    """
    import json as _json

    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    try:
        urls = _json.loads(task.images) if task.images else []
    except Exception:
        urls = []
    urls = [u for u in urls if u]
    if not urls:
        raise H3VideoError("任务没有参考图地址，无法重试，请使用「编辑」重新上传")

    try:
        images = _download_reference_images(urls)
    except H3VideoError:
        raise
    except Exception as e:
        raise H3VideoError(f"参考图下载失败，请稍后重试: {str(e)[:200]}")

    db = SessionLocal()
    try:
        row = db.query(AIVideoTask).filter(AIVideoTask.id == task.id).first()
        if not row:
            raise H3VideoError("任务不存在或已删除")
        row.status = "排队中"
        row.error_message = None
        row.video_url = None
        row.h3_prompt_id = None
        row.started_at = None
        row.finished_at = None
        db.commit()
    finally:
        db.close()

    _ensure_worker(
        task.id,
        prep_kwargs={
            "title": task.title or "视频生成任务",
            "prompt": task.prompt or "",
            "images": images,
            "duration": task.duration,
            "resolution": task.resolution,
            "ratio": task.ratio,
            "voiceover_language": task.voiceover_language or "自动",
            "video_type": task.video_type or "口播带货",
        },
    )
    logger.info(f"[H3视频] 任务 {task.id} 原位重试：{len(images)} 张参考图已重新提交")
    return "resubmitted", "已重新提交生成，排队中"


def recover_failed_task(tenant_id: int, task_id: int) -> Tuple[Optional[str], str]:
    """智能重试失败的视频任务：先查 ComfyUI history/queue，能接续就接续原任务；
    无法接续（无提交记录/已无踪迹）时服务端直接取历史参考图原位重新提交。

    返回 (action, message)：action="resumed" 表示已接续原 ComfyUI 任务（后台轮询收片），
    action="resubmitted" 表示已复用原记录重新提交生成。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        task = db.query(AIVideoTask).filter(
            AIVideoTask.id == task_id,
            AIVideoTask.tenant_id == tenant_id,
            AIVideoTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise H3VideoError("任务不存在或已删除")
        if task.status != "失败":
            raise H3VideoError("仅失败的任务可以重试")
        prompt_id = task.h3_prompt_id
    finally:
        db.close()

    if not prompt_id:
        # 从未成功提交到 ComfyUI（上传/优化阶段失败）：服务端取历史参考图原位重试
        return _resubmit_failed_task(task)

    # 查 ComfyUI history/queue 判断原提交的执行情况
    resume = False   # 保留 prompt_id 接续（已有成片或仍在生成）
    running = False  # 原任务仍在 ComfyUI 执行中/排队
    try:
        item = _api("GET", f"/history/{prompt_id}", timeout=30).json().get(prompt_id)
        if item and (item.get("status") or {}).get("status_str") == "success" \
                and _extract_output_file(item):
            resume = True
        elif not item:
            queue = _api("GET", "/queue", timeout=30).json()
            running_ids = {e[1] for e in (queue.get("queue_running") or []) if len(e) > 1}
            pending_ids = {e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1}
            if prompt_id in running_ids or prompt_id in pending_ids:
                resume = True
                running = True
    except Exception as e:
        # 查询失败（网络抖动等）：保守接续，由后台轮询线程继续判断
        logger.warning(f"[H3视频] 重试任务 {task_id} 查询 ComfyUI 失败，保守接续轮询: {e}")
        resume = True

    if not resume:
        return _resubmit_failed_task(task)

    db = SessionLocal()
    try:
        task = db.query(AIVideoTask).filter(AIVideoTask.id == task_id).first()
        task.status = "生成中"
        task.error_message = None
        task.finished_at = None
        db.commit()
    finally:
        db.close()

    message = "检测到 ComfyUI 仍在生成中，继续等待原任务完成" if running \
        else "检测到 ComfyUI 已有成片，正在收片回填"
    logger.info(f"[H3视频] 重试任务 {task_id}：{message}（prompt_id={prompt_id}）")
    _ensure_worker(task_id, prompt_id)
    return "resumed", message


def delete_video_task(tenant_id: int, task_id: int) -> None:
    """删除任务记录（软删除，不影响已生成的成片）。

    非「已完成」任务删除时向 ComfyUI 补发取消指令：取消请求可能因竞态漏发
    （如点取消后立刻删除），避免记录删了 ComfyUI 仍在白跑占用算力。
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    need_cancel = False
    prompt_id = ""
    try:
        task = db.query(AIVideoTask).filter(
            AIVideoTask.id == task_id, AIVideoTask.tenant_id == tenant_id
        ).first()
        if task and not task.deleted_at:
            prompt_id = task.h3_prompt_id or ""
            need_cancel = bool(prompt_id) and task.status != "已完成"
            db.query(AIVideoTask).filter(
                AIVideoTask.id == task_id, AIVideoTask.tenant_id == tenant_id
            ).update({"deleted_at": datetime.now()})
            db.commit()
    finally:
        db.close()
    if need_cancel:
        try:
            via = _cancel_comfyui_prompt(prompt_id)
            logger.info(f"[H3视频] 删除任务 {task_id} 时补发 ComfyUI 取消: {via}")
        except Exception as e:
            logger.warning(f"[H3视频] 删除任务 {task_id} 补发取消失败: {e}")


_SCAN_INTERVAL = 10  # 扫描数据库进行中任务的间隔（秒）
_scanner_started = False
_scanner_lock = threading.Lock()


def start_worker_scanner() -> None:
    """启动 AI 视频任务扫描器（仅启用 worker 的进程）

    与超分 worker 同款：多进程共库场景下，未启用 worker 的实例（开发机）只负责创建任务，
    启用 worker 的实例（云服务器）周期性扫描「排队中/生成中」任务并接管处理。
    """
    global _scanner_started
    if not _worker_enabled():
        logger.info(
            "[H3视频] 本进程未启用 AI 视频 worker（ENABLE_VIDEO_WORKER=false），"
            "不准备/不轮询/不收片，仅提供 API"
        )
        return
    with _scanner_lock:
        if _scanner_started:
            return
        _scanner_started = True
    if not settings.H3_BASE_URL:
        logger.error("[H3视频] H3_BASE_URL 未配置，AI 视频 worker 扫描器不启动")
        return
    threading.Thread(target=_scan_loop, daemon=True, name="h3-video-worker-scanner").start()
    logger.info(f"[H3视频] AI 视频 worker 扫描器已启动（每 {_SCAN_INTERVAL} 秒接管排队中/生成中任务）")


def _scan_loop() -> None:
    while True:
        try:
            _adopt_active_tasks()
        except Exception as e:
            logger.warning(f"[H3视频] worker 扫描异常: {e}")
        threading.Event().wait(_SCAN_INTERVAL)


def _adopt_active_tasks() -> None:
    """扫描库中排队中/生成中的 AI 视频任务，补充本进程尚未接管的 worker

    - 已提交 ComfyUI（有 h3_prompt_id）：接续轮询收片
    - 未提交（等待准备）：从任务记录的参考图地址下载后走完整准备流程
      （提交时已同步存 TOS，未启用 worker 的实例创建的任务可在此被接管）
    """
    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask

    db = SessionLocal()
    try:
        rows = (
            db.query(AIVideoTask)
            .filter(
                AIVideoTask.status.in_(["排队中", "生成中"]),
                AIVideoTask.deleted_at.is_(None),
            )
            .limit(50)
            .all()
        )
    finally:
        db.close()
    for r in rows:
        with _lock:
            if r.id in _running:
                continue
        if r.h3_prompt_id:
            _ensure_worker(r.id, r.h3_prompt_id)
            continue
        try:
            urls = [u for u in json.loads(r.images or "[]") if u]
        except Exception:
            urls = []
        if not urls:
            # 参考图尚未保存到 TOS（提交中/提交失败），本轮跳过
            continue
        logger.info(f"[H3视频] worker 接管未提交流程的任务 {r.id}（{len(urls)} 张参考图）")
        _ensure_worker(
            r.id,
            prep_kwargs={
                "title": r.title or "视频生成任务",
                "prompt": r.prompt or "",
                "image_urls": urls,
                "images_stored": True,
                "duration": int(r.duration or 15),
                "resolution": r.resolution or "0.5",
                "ratio": r.ratio or "9:16",
                "voiceover_language": r.voiceover_language or "自动",
                "video_type": r.video_type or "口播带货",
            },
        )


def resume_pending_tasks() -> Optional[int]:
    """服务启动时恢复未完成的任务：重新挂上后台轮询线程

    返回值：恢复的任务数；未启用 worker 或 H3_BASE_URL 未配置时跳过恢复。
    配置为空的进程接手任务会因无法查询 ComfyUI 而把任务误标失败，
    因此守卫必须读取本进程启动时冻结的 settings，与轮询逻辑口径一致。
    """
    if not _worker_enabled():
        logger.info(
            "[H3视频] 本进程未启用 AI 视频 worker（ENABLE_VIDEO_WORKER=false），"
            "跳过启动恢复：进行中的任务由启用 worker 的实例接管"
        )
        return 0
    if not settings.H3_BASE_URL:
        logger.error(
            "[H3视频] H3_BASE_URL 未配置，跳过未完成任务恢复："
            "本进程无法查询 ComfyUI，接手任务会误标失败。"
            "请检查 backend/.env 的 H3_BASE_URL/H3_AUTH_USER/H3_AUTH_PASSWORD 后重启"
        )
        return None

    from database.database import SessionLocal
    from models.ai_video_task import AIVideoTask
    from sqlalchemy import or_

    db = SessionLocal()
    try:
        rows = (
            db.query(AIVideoTask)
            .filter(
                AIVideoTask.status.in_(["排队中", "生成中"]),
                AIVideoTask.h3_prompt_id.isnot(None),
                AIVideoTask.deleted_at.is_(None),
            )
            .all()
        )
        pending = [(r.id, r.h3_prompt_id) for r in rows]

        # 已同步保存参考图的任务可被 worker 扫描器接管准备流程，不能误标失败；
        # 仅无参考图且无 ComfyUI 任务 ID 的记录已无法追踪，标记失败避免一直停在“排队中”
        orphan = db.query(AIVideoTask).filter(
            AIVideoTask.status.in_(["排队中", "生成中"]),
            AIVideoTask.h3_prompt_id.is_(None),
            AIVideoTask.deleted_at.is_(None),
            or_(AIVideoTask.images.is_(None), AIVideoTask.images == ""),
        )
        orphan_count = orphan.update(
            {"status": "失败", "error_message": "服务重启导致任务中断，请重新提交",
             "finished_at": datetime.now()},
            synchronize_session=False,
        )
        db.commit()
        if orphan_count:
            logger.warning(f"[H3视频] {orphan_count} 条无参考图且未提交成功的任务已标记为失败")
    finally:
        db.close()

    for task_id, h3_prompt_id in pending:
        logger.info(f"[H3视频] 恢复未完成任务 {task_id}（ComfyUI {h3_prompt_id}）")
        _ensure_worker(task_id, h3_prompt_id)

    return len(pending)