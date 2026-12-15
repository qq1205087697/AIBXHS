"""视频超分（Topaz 星光 2.6）服务

与 H3 视频生成共用同一台 ComfyUI（串行排队）。流程：
下载源视频 → 上传 ComfyUI → 构建超分工作流入队 → 后台轮询 → 下载成片 → 上传 TOS。
"""
import io
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

import requests

from config import get_settings
from services.video_aspect import normalize_video_aspect, has_synthetic_marker

settings = get_settings()
logger = logging.getLogger(__name__)

# 放大倍数：按高清输出档位（输出长边 1280 / 1472 / 1920）反推得到，允许非整数倍
# （0.5 源约 ×1.33/×1.53/×2；0.3 源约 ×1.74/×2/×2.61），成片最终由 video_aspect 严格裁剪保证宽高比
ALLOWED_SCALE_RANGE = (1.0, 4.0)


class UpscaleError(Exception):
    """超分任务异常"""
    pass


_UUID_STEM_RE = re.compile(r"^[0-9a-f]{32}$", re.I)


def upscale_file_stem(task_id: int, include_id: bool = True) -> str:
    """超分结果命名主干：产品名称_视频类型_站点（与 AI 视频收片命名一致）

    优先按源视频地址反查 AI 视频任务取产品名称/视频类型/站点；非 AI 来源
    沿用源文件名（TOS key），UUID 文件名回退任务标题。调用侧再拼「_高清处理」。
    include_id=False 用于下载文件名（不带任务 ID），TOS 对象名带 ID 防覆盖。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask
    from models.ai_video_task import AIVideoTask
    from services.h3_video_service import video_file_stem

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id).first()
        if not task:
            return f"视频_{task_id}"
        source_url = (task.source_video_url or "").strip()
        title = (task.title or "").strip()
        ai = None
        if source_url:
            ai = db.query(AIVideoTask).filter(
                AIVideoTask.video_url == source_url,
                AIVideoTask.tenant_id == task.tenant_id,
            ).first()
    finally:
        db.close()

    if ai:
        stem = video_file_stem(
            ai.product_name or "", ai.title or title, ai.video_type or "", ai.market or "",
        )
        # 带 AI 任务 ID：同产品/类型/站点的多次生成互不覆盖
        return f"{stem}_{ai.id}" if include_id else stem

    # 非 AI 来源：沿用源文件名；UUID（无业务含义）则回退任务标题
    key_stem = ""
    if source_url:
        key_stem = os.path.splitext(
            unquote(urlparse(source_url).path).rsplit("/", 1)[-1]
        )[0]
    if key_stem and not _UUID_STEM_RE.match(key_stem):
        return re.sub(r"_高清处理$", "", key_stem)

    clean_title = re.sub(r"_?高清处理$", "", title)
    stem = video_file_stem('', clean_title, '', '')
    return f"{stem}_{task_id}" if include_id else stem


def _api(method: str, path: str, timeout: int = 60, **kwargs) -> requests.Response:
    """带 Basic Auth 的 ComfyUI 接口请求"""
    url = settings.H3_BASE_URL.rstrip("/") + path
    resp = requests.request(
        method,
        url,
        auth=(settings.H3_AUTH_USER, settings.H3_AUTH_PASSWORD),
        timeout=timeout,
        **kwargs,
    )
    if resp.status_code == 401:
        raise UpscaleError("H3 服务认证失败，请检查账号密码")
    resp.raise_for_status()
    return resp


def _upload_video(content: bytes) -> str:
    """源视频上传 ComfyUI input 目录，返回服务器端文件名（失败重试一次）"""
    name = f"upscale-{int(time.time() * 1000)}.mp4"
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
            body = (e.response.text or "")[:200] if e.response is not None else ""
            last_err = f"{e}; {body}"
            logger.warning(f"[超分] 源视频上传第 {attempt} 次失败: {last_err}")
            threading.Event().wait(2)
        except Exception as e:
            last_err = str(e)
            logger.warning(f"[超分] 源视频上传第 {attempt} 次异常: {e}")
            threading.Event().wait(2)
    raise UpscaleError(f"源视频上传 ComfyUI 失败（已重试）: {last_err}")


def _build_workflow(video_name: str, scale: float) -> Dict[str, Any]:
    """读取超分工作流模板并填入本次参数"""
    try:
        with open(settings.UPSCALE_WORKFLOW_PATH, encoding="utf-8") as f:
            wf = json.load(f)
    except Exception as e:
        raise UpscaleError(f"读取超分工作流模板失败: {e}")

    wf["27"]["inputs"]["video"] = video_name
    wf["24"]["inputs"]["放大倍数"] = float(scale)
    return wf


def _extract_output_file(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """从 ComfyUI 结果中取出超分成片文件信息（VHS_VideoCombine 的 gifs/videos）"""
    finfo = None
    for node_out in (item.get("outputs") or {}).values():
        for key in ("gifs", "videos", "images"):
            for f in node_out.get(key) or []:
                finfo = f
    return finfo


def _download(url: str, timeout: int = 1800) -> bytes:
    """流式下载文件到内存；网络中断（IncompleteRead 等）自动重试 3 次"""
    last_err: Exception = None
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
                logger.warning(f"[超分] 文件下载中断（第 {attempt} 次），5 秒后重试: {e}")
                threading.Event().wait(5)
    raise last_err


def _download_comfy_file(finfo: Dict[str, Any]) -> Tuple[bytes, str]:
    """按 ComfyUI 文件信息下载结果文件；网络中断自动重试 3 次"""
    last_err: Exception = None
    for attempt in range(1, 4):
        try:
            resp = _api("GET", "/view", timeout=1800, params=finfo, stream=True)
            buf = io.BytesIO()
            for chunk in resp.iter_content(1 << 20):
                buf.write(chunk)
            return buf.getvalue(), finfo.get("filename") or "upscaled.mp4"
        except Exception as e:
            last_err = e
            if attempt < 3:
                logger.warning(f"[超分] 成片下载中断（第 {attempt} 次），5 秒后重试: {e}")
                threading.Event().wait(5)
    raise last_err


def _update_task(task_id: int, only_active: bool = False, **fields) -> bool:
    """独立会话更新任务记录（后台线程中使用），返回是否真正写入

    only_active=True 时仅在任务仍处于「排队中/处理中」才写入，
    防止双后端同库场景下，本进程的迟到结果覆盖另一进程已写入的「已完成」。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        q = db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id)
        if only_active:
            q = q.filter(VideoUpscaleTask.status.in_(["排队中", "处理中"]))
        updated = q.update(fields, synchronize_session=False)
        db.commit()
        if only_active and not updated:
            logger.info(f"[超分] 任务 {task_id} 状态已被其他进程更新，跳过写入 {fields.get('status')}")
        return bool(updated)
    except Exception as e:
        logger.error(f"[超分] 更新任务 {task_id} 状态失败: {e}")
        db.rollback()
        return False
    finally:
        db.close()


def _overwrite_if_same_prompt(task_id: int, prompt_id: str, video_url: str) -> bool:
    """并发收片冲突兜底：同一 ComfyUI 任务的另一 worker 已抢先写「已完成」时，
    用本进程已完成比例/音频/标记校正的成片覆盖其旧结果；归属已变（如用户重试换了
    prompt）则不动，避免覆盖更新的结果。返回是否覆盖成功。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id).first()
        if not task:
            return False
        if task.status != "已完成" or (task.comfy_prompt_id or "") != prompt_id:
            logger.warning(
                f"[超分] 任务 {task_id} 收片冲突但归属已变（status={task.status}），"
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
            f"[超分] 任务 {task_id} 检测到并发收片，已用本进程校正后成片覆盖旧结果: {old_url} → {video_url}"
        )
        # 被替换的旧对象若无任何业务引用，顺手清理，避免 TOS 堆积
        _delete_if_unreferenced(old_url, "被覆盖的旧成片")
        return True
    except Exception as e:
        logger.error(f"[超分] 任务 {task_id} 并发收片冲突处理失败: {e}")
        db.rollback()
        return False
    finally:
        db.close()


def _get_task_video_url(task_id: int) -> str:
    """读取任务当前的成片 URL（用于判断本进程上传对象是否最终被引用）"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        row = db.query(VideoUpscaleTask.video_url).filter(VideoUpscaleTask.id == task_id).first()
        return (row[0] if row else "") or ""
    except Exception:
        return ""
    finally:
        db.close()


def _delete_if_unreferenced(url: str, reason: str) -> None:
    """删除没有任何业务表引用的 TOS 成片对象

    多机同库并发收片时，每个进程都会各自上传一份，只有最终写入 DB 的那份被引用，
    其余成为孤儿。用引用检查后删除，避免 TOS 桶里堆积重复的高清视频。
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
        logger.warning(f"[超分] 对象引用检查失败，保守保留 {url}: {e}")
        return
    finally:
        db.close()
    if hit:
        logger.info(f"[超分] 对象仍被引用，保留（{reason}）: {url}")
        return
    from services import tos_service

    if tos_service.delete_file(url):
        logger.info(f"[超分] 已删除无引用对象（{reason}）: {url}")


def _heal_completed_result(task_id: int, prompt_id: str) -> None:
    """早退自愈：任务被其他进程（可能是旧代码）抢先完成时，检查其成片是否已校正/带标记，
    若未处理则下载 → 校正 → 重新上传并覆盖，保证多机同库场景下最终成片质量一致。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id).first()
        if not task or task.status != "已完成" or not task.video_url:
            return
        if (task.comfy_prompt_id or "") != prompt_id:
            return
        url = task.video_url
    finally:
        db.close()
    try:
        logger.info(f"[超分] 任务 {task_id} 被他进程完成，检查成片是否需要补处理: {url}")
        content = _download(url)
        normalized = normalize_video_aspect(content)
        if normalized is None:
            logger.info(f"[超分] 任务 {task_id} 成片已符合要求，无需补处理")
            return
        from services import tos_service

        new_url = tos_service.upload_file(
            normalized, f"heal-{task_id}.mp4", content_type="video/mp4", subdir="upscale-video",
            custom_name=f"{upscale_file_stem(task_id)}_高清处理_heal_{int(time.time())}",
        )
        if _overwrite_if_same_prompt(task_id, prompt_id, new_url):
            logger.warning(f"[超分] 任务 {task_id} 早退自愈完成：成片已替换为校正后版本 {new_url}")
        else:
            _delete_if_unreferenced(new_url, "自愈上传未被引用")
    except Exception as e:
        logger.warning(f"[超分] 任务 {task_id} 早退自愈失败（保留现有成片）: {e}")


_lock = threading.Lock()
_running: set = set()


def _run_task(task_id: int) -> None:
    """后台线程：下载源视频 → 上传入队 → 轮询 → 成片上传 TOS

    说明：源视频下载/上传在拿到 ComfyUI 队列位后才开始（线程内串行），
    期间任务状态保持「排队中」，入队成功后改「处理中」。
    """
    from services import tos_service

    interval = max(5, int(settings.H3_POLL_INTERVAL))
    max_polls = max(1, int(settings.H3_MAX_WAIT_MINUTES * 60 / interval))
    last_status = ""
    started_written = False

    def set_status(status: str) -> None:
        nonlocal last_status, started_written
        if status != last_status:
            if status == "处理中" and not started_written:
                _update_task(task_id, status=status, started_at=datetime.now())
                started_written = True
            else:
                _update_task(task_id, status=status)
            last_status = status

    try:
        # 1. 取任务信息并下载源视频
        from database.database import SessionLocal
        from models.video_upscale_task import VideoUpscaleTask

        db = SessionLocal()
        try:
            task = db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id).first()
            source_url = task.source_video_url if task else None
            existing_prompt_id = task.comfy_prompt_id if task else None
        finally:
            db.close()
        if not source_url:
            raise UpscaleError("找不到源视频地址")

        if existing_prompt_id:
            # 服务重启恢复：工作流已提交 ComfyUI，直接接续轮询，不重复上传/入队（与 H3 恢复逻辑一致）
            prompt_id = existing_prompt_id
            logger.info(f"[超分] 任务 {task_id} 接续轮询 ComfyUI {prompt_id}")
        else:
            logger.info(f"[超分] 任务 {task_id} 开始下载源视频: {source_url}")
            content = _download(source_url)
            logger.info(f"[超分] 任务 {task_id} 源视频已下载，{len(content) // 1024}KB")

            # 2. 上传 ComfyUI 并提交工作流
            video_name = _upload_video(content)
            workflow = _build_workflow(video_name, _get_scale(task_id))
            # 生图优先：有生图任务在等 ComfyUI 时先让路（上限 COMFY_IMAGE_PRIORITY_WAIT_SECONDS）
            from services import comfy_priority

            comfy_priority.wait_before_enqueue("超分", task_id)
            resp = _api("POST", "/prompt", json={"prompt": workflow})
            prompt_id = resp.json()["prompt_id"]
            _update_task(task_id, comfy_prompt_id=prompt_id)
            logger.info(f"[超分] 任务 {task_id} 已提交，ComfyUI ID={prompt_id}")

        # 3. 轮询直到完成
        consecutive_failures = 0  # 连续查询失败：配置缺失/服务不可达等确定性错误，快速失败
        timeout_failures = 0      # 连续查询超时：ComfyUI 串行执行重任务时响应慢属正常现象，容忍更久
        last_query_error = ""     # 最近一次查询异常（写入失败原因，便于直接定位配置/网络问题）
        for _ in range(max_polls):
            threading.Event().wait(interval)
            # 取消/状态变更检查：任务已不在进行中（如被用户取消）时退出轮询
            status_now, latest_prompt_id = _get_upscale_task_state(task_id)
            if status_now not in ("排队中", "处理中"):
                # 他进程（可能跑旧代码）抢先完成时，检查其成片是否未经校正/无标记，若是则补处理并覆盖
                if status_now == "已完成" and latest_prompt_id == prompt_id:
                    _heal_completed_result(task_id, prompt_id)
                logger.info(f"[超分] 任务 {task_id} 状态已变更，轮询退出")
                return
            # 插队会删除旧队列条目并以新 ID 重新提交：每轮跟随 DB 中最新的 ComfyUI 任务 ID
            if latest_prompt_id and latest_prompt_id != prompt_id:
                logger.info(
                    f"[超分] 任务 {task_id} ComfyUI ID 变更: {prompt_id} → {latest_prompt_id}（插队重排）"
                )
                prompt_id = latest_prompt_id
            try:
                history = _api("GET", f"/history/{prompt_id}").json()
            except requests.exceptions.Timeout as e:
                # 超时不算服务故障：ComfyUI 忙时 HTTP 响应可能超过请求超时，任务本身仍在正常运行
                timeout_failures += 1
                if timeout_failures % 40 == 1:
                    logger.warning(
                        f"[超分] 任务 {task_id} 查询超时（连续 {timeout_failures} 次，ComfyUI 可能正忙）: {e}"
                    )
                if timeout_failures >= 240:
                    _update_task(task_id, only_active=True, status="失败",
                                 error_message="ComfyUI 长时间无响应（连续 1 小时查询超时），请检查 ComfyUI 服务后重新提交",
                                 finished_at=datetime.now())
                    logger.error(f"[超分] 任务 {task_id} 连续查询超时，终止轮询")
                    return
                continue
            except Exception as e:
                consecutive_failures += 1
                last_query_error = str(e)
                logger.warning(
                    f"[超分] 任务 {task_id} 查询失败（连续 {consecutive_failures} 次）: {e}"
                )
                if consecutive_failures >= 20:
                    _update_task(task_id, only_active=True, status="失败",
                                 error_message=f"ComfyUI 服务连接失败（连续 {consecutive_failures} 次查询异常，轮询间隔 {interval} 秒）：{last_query_error[:200]}；请检查服务器 H3_BASE_URL 等配置与网络后重试",
                                 finished_at=datetime.now())
                    logger.error(f"[超分] 任务 {task_id} 连续查询失败，终止轮询")
                    return
                continue
            consecutive_failures = 0
            timeout_failures = 0

            item = history.get(prompt_id)
            if item is None:
                try:
                    queue = _api("GET", "/queue").json()
                except Exception as e:
                    logger.warning(f"[超分] 任务 {task_id} 查询队列失败: {e}")
                    continue
                running_ids = {e[1] for e in (queue.get("queue_running") or []) if len(e) > 1}
                pending_ids = {e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1}
                if prompt_id in running_ids:
                    set_status("处理中")
                elif prompt_id in pending_ids:
                    set_status("排队中")
                continue

            status_str = (item.get("status") or {}).get("status_str")
            if status_str == "success":
                finfo = _extract_output_file(item)
                if not finfo:
                    _update_task(task_id, only_active=True, status="失败", error_message="处理完成但未找到输出文件",
                                 finished_at=datetime.now())
                    logger.error(f"[超分] 任务 {task_id} 找不到输出文件: {item.get('outputs')}")
                    return

                # 防重复收片：双进程同库场景下其他进程可能已完成本任务（下载+上传耗时长，竞态窗口大）
                if _get_upscale_task_status(task_id) == "已完成":
                    logger.info(f"[超分] 任务 {task_id} 已被其他进程完成，跳过重复收片")
                    return

                result, filename = _download_comfy_file(finfo)
                logger.info(f"[超分] 任务 {task_id} 成片已下载，{len(result) // 1024}KB")
                # 超分输出会受 Topaz 内部对齐影响（如 736×414 ×2 → 1472×832），
                # 上传前按自身比例就近归一到严格标准比例
                normalized = normalize_video_aspect(result)
                if normalized is not None:
                    result = normalized
                    filename = os.path.splitext(filename)[0] + ".mp4"
                logger.info(
                    f"[超分] 任务 {task_id} 待上传成片: {len(result) // 1024}KB，"
                    f"合成内容标记: {'已写入' if has_synthetic_marker(result) else '缺失'}"
                )
                video_url = tos_service.upload_file(
                    result, filename, content_type="video/mp4", subdir="upscale-video",
                    custom_name=f"{upscale_file_stem(task_id)}_高清处理",
                )
                written = _update_task(task_id, only_active=True, status="已完成", video_url=video_url,
                                       finished_at=datetime.now(), error_message=None)
                if written:
                    logger.info(f"[超分] 任务 {task_id} 完成: {video_url}")
                elif normalized is not None and _overwrite_if_same_prompt(task_id, prompt_id, video_url):
                    logger.warning(
                        f"[超分] 任务 {task_id} 并发收片冲突：他进程先写入了原始成片，"
                        f"已用本进程校正后成片覆盖: {video_url}"
                    )
                else:
                    logger.warning(
                        f"[超分] 任务 {task_id} 完成写入被跳过（他进程已完成），本进程成片未入库: {video_url}"
                    )
                # 本进程上传的对象若最终未被任务引用（他进程结果胜出），删除避免 TOS 堆积
                if _get_task_video_url(task_id) != video_url:
                    _delete_if_unreferenced(video_url, "本次上传未被任务引用")
                return

            if status_str in ("error", "failed"):
                msgs = json.dumps((item.get("status") or {}).get("messages", []),
                                  ensure_ascii=False)[:800]
                _update_task(task_id, only_active=True, status="失败", error_message=msgs or "处理失败",
                             finished_at=datetime.now())
                logger.error(f"[超分] 任务 {task_id} 处理失败: {msgs}")
                return

            set_status("处理中")

        _update_task(task_id, only_active=True, status="失败",
                     error_message=f"处理超时（超过 {settings.H3_MAX_WAIT_MINUTES} 分钟）",
                     finished_at=datetime.now())
        logger.error(f"[超分] 任务 {task_id} 等待超时")
    except Exception as e:
        # only_active：本异常多发生在收片阶段（下载/上传），此时其他进程可能已把任务置为已完成，不得覆盖
        logger.error(f"[超分] 任务 {task_id} 处理异常: {e}")
        _update_task(task_id, only_active=True, status="失败",
                     error_message=f"收片阶段异常（ComfyUI 生成结果不受影响，可点重试收片）：{str(e)[:600]}",
                     finished_at=datetime.now())


def _get_scale(task_id: int) -> float:
    """读取任务的放大倍数"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id).first()
        return float(task.scale) if task and task.scale else 2.0
    finally:
        db.close()


def _worker_enabled() -> bool:
    """本进程是否启用超分后台 worker（轮询 ComfyUI / 下载成片 / 上传 TOS）

    未启用的进程只提供 API；任务由启用 worker 的实例（云服务器）通过扫描器接管。
    """
    return bool(getattr(settings, "ENABLE_UPSCALE_WORKER", False))


def _ensure_worker(task_id: int) -> None:
    """确保某任务有后台线程在跑（避免重复启动）

    登记与启动在同一把锁内完成，避免两次并发调用同时通过检查、启动两个 worker。
    未启用 worker 的进程直接忽略，等启用 worker 的实例扫描接管。
    """
    if not _worker_enabled():
        return
    with _lock:
        if task_id in _running:
            return
        _running.add(task_id)

    def _runner() -> None:
        try:
            _run_task(task_id)
        finally:
            with _lock:
                _running.discard(task_id)

    threading.Thread(
        target=_runner, daemon=True,
        name=f"upscale-task-{task_id}",
    ).start()


_SCAN_INTERVAL = 10  # 扫描数据库进行中任务的间隔（秒）
_scanner_started = False
_scanner_lock = threading.Lock()


def start_worker_scanner() -> None:
    """启动超分任务扫描器（仅启用 worker 的进程）

    多进程共库场景下，未启用 worker 的实例（开发机）只负责创建任务，
    启用 worker 的实例（云服务器）周期性扫描「排队中/处理中」任务并接管处理。
    """
    global _scanner_started
    if not _worker_enabled():
        logger.info(
            "[超分] 本进程未启用超分 worker（ENABLE_UPSCALE_WORKER=false），"
            "不轮询/不下载/不收片，仅提供 API"
        )
        return
    with _scanner_lock:
        if _scanner_started:
            return
        _scanner_started = True
    if not settings.H3_BASE_URL:
        logger.error("[超分] H3_BASE_URL 未配置，超分 worker 扫描器不启动")
        return
    threading.Thread(target=_scan_loop, daemon=True, name="upscale-worker-scanner").start()
    logger.info(f"[超分] 超分 worker 扫描器已启动（每 {_SCAN_INTERVAL} 秒接管排队中/处理中任务）")


def _scan_loop() -> None:
    while True:
        try:
            _adopt_active_tasks()
        except Exception as e:
            logger.warning(f"[超分] worker 扫描异常: {e}")
        threading.Event().wait(_SCAN_INTERVAL)


def _adopt_active_tasks() -> None:
    """扫描库中排队中/处理中的超分任务，补充本进程尚未接管的 worker"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        rows = (
            db.query(VideoUpscaleTask.id)
            .filter(
                VideoUpscaleTask.status.in_(["排队中", "处理中"]),
                VideoUpscaleTask.deleted_at.is_(None),
            )
            .limit(50)
            .all()
        )
    finally:
        db.close()
    for (task_id,) in rows:
        with _lock:
            if task_id in _running:
                continue
        _ensure_worker(task_id)


def submit_upscale_task(
    *,
    tenant_id: int,
    user_id: int,
    creator_name: str = "",
    title: str,
    source_video_url: str,
    source_width: int = 0,
    source_height: int = 0,
    scale: float = 2.0,
    require_approval: bool = True,
    remark: str = "",
) -> Dict[str, Any]:
    """提交超分任务：落库 +（审批通过后）启动后台线程（下载/上传/入队/轮询）

    require_approval=True（AI 视频页「变高清」）：只生成「待审批」申请，不入队；
    审批通过（approve_upscale_task）后才变「排队中」并启动 worker。
    require_approval=False（媒体任务中心内部流转，已有自身审批门禁）：直接入队。
    remark：申请备注（申请人填写的满足月销量门槛的 SKU 等），随申请一起展示给审批人。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    if not source_video_url:
        raise UpscaleError("缺少源视频地址")
    scale = float(scale)
    if not (ALLOWED_SCALE_RANGE[0] <= scale <= ALLOWED_SCALE_RANGE[1]):
        raise UpscaleError("放大倍数需在 ×1.0 ~ ×4.0 之间")

    db = SessionLocal()
    try:
        # 同一源视频已有待审批申请时不允许重复提交，避免审批页出现重复单据
        if require_approval:
            dup = (
                db.query(VideoUpscaleTask.id)
                .filter(
                    VideoUpscaleTask.tenant_id == tenant_id,
                    VideoUpscaleTask.source_video_url == source_video_url,
                    VideoUpscaleTask.approval_status == "pending",
                    VideoUpscaleTask.deleted_at.is_(None),
                )
                .first()
            )
            if dup:
                raise UpscaleError("该视频已提交高清申请，请等待审批")

        task = VideoUpscaleTask(
            tenant_id=tenant_id, user_id=user_id, creator_name=creator_name,
            title=title, remark=(remark or "").strip()[:500] or None,
            status="待审批" if require_approval else "排队中",
            approval_status="pending" if require_approval else "approved",
            source_video_url=source_video_url,
            source_width=source_width or None, source_height=source_height or None,
            scale=float(scale),
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        task_id = task.id
    finally:
        db.close()

    logger.info(
        f"[超分] 用户 {user_id} 提交任务 {task_id}: 倍数={scale}, "
        f"源={source_width}x{source_height}, {source_video_url}, "
        f"{'待审批' if require_approval else '直接入队'}"
    )
    # 待审批任务不入队，等审批通过后再启动 worker
    if not require_approval:
        _ensure_worker(task_id)

    db = SessionLocal()
    try:
        return _serialize(db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id).first())
    finally:
        db.close()


def _serialize(task) -> Dict[str, Any]:
    """任务记录 → 前端结构"""
    if not task:
        return {}
    cost_seconds = None
    if task.started_at and task.finished_at:
        cost_seconds = int((task.finished_at - task.started_at).total_seconds())
    # 审批功能上线前的历史记录 approval_status 为空，一律按「已通过」展示（那时提交即执行）
    approval_status = getattr(task, "approval_status", None) or "approved"
    return {
        "id": task.id,
        "user_id": task.user_id,
        "title": task.title or "",
        "remark": getattr(task, "remark", None) or "",
        "creator_name": task.creator_name or "",
        "source_video_url": task.source_video_url or "",
        "source_width": task.source_width,
        "source_height": task.source_height,
        "scale": task.scale,
        "status": task.status,
        "error_message": task.error_message or "",
        "video_url": task.video_url or "",
        "approval_status": approval_status,
        "approval_status_label": {
            "pending": "待审批", "approved": "已通过", "rejected": "已驳回",
        }.get(approval_status, approval_status),
        "reject_reason": getattr(task, "reject_reason", None) or "",
        "reviewer_name": getattr(task, "reviewer_name", None) or "",
        "reviewed_at": task.reviewed_at.strftime("%Y-%m-%d %H:%M") if getattr(task, "reviewed_at", None) else "",
        "created_at": task.created_at.strftime("%Y-%m-%d %H:%M") if task.created_at else "",
        "cost_seconds": cost_seconds,
    }


def list_upscale_tasks(
    tenant_id: int, page: int = 1, page_size: int = 20, keyword: str = "", bind_status: str = "all",
    approval_status: str = "all",
) -> Dict[str, Any]:
    """租户的超分任务列表（按时间倒序），keyword 模糊匹配任务标题。

    bind_status: all=全部 / bound=已绑定 / unbound=未绑定（按审核通过的绑定申请判定，成片或源视频地址一致均可）。
    approval_status: all=全部 / pending=待审批 / approved=已通过 / rejected=已驳回
    （历史记录为空按 approved 处理）。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask
    from models.video_binding_request import VideoBindingRequest
    from sqlalchemy import or_, text, bindparam, func

    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    db = SessionLocal()
    try:
        # 审批状态归一：空值（升级前历史数据）视为已通过
        approval_expr = func.coalesce(VideoUpscaleTask.approval_status, "approved")
        query = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.deleted_at.is_(None),
        )
        keyword = (keyword or "").strip()
        if keyword:
            like = f"%{keyword}%"
            query = query.filter(or_(
                VideoUpscaleTask.title.ilike(like),
                VideoUpscaleTask.remark.ilike(like),  # 备注里常写 SKU，支持按 SKU 搜
            ))
        if approval_status in ("pending", "approved", "rejected"):
            query = query.filter(approval_expr == approval_status)
        # 绑定状态筛选：审核通过的绑定申请命中，或产品视频列表已包含成片/源视频地址（旧直绑数据无申请记录）
        # products 表无 ORM 模型映射，产品包含判定用 text SQL 相关子查询
        bind_exists = or_(
            db.query(VideoBindingRequest.id)
            .filter(
                VideoBindingRequest.tenant_id == tenant_id,
                VideoBindingRequest.status == "approved",
                VideoBindingRequest.deleted_at.is_(None),
                or_(
                    VideoBindingRequest.video_url == VideoUpscaleTask.video_url,
                    VideoBindingRequest.video_url == VideoUpscaleTask.source_video_url,
                ),
            )
            .exists(),
            text(
                "EXISTS (SELECT 1 FROM products p "
                "WHERE p.tenant_id = :bs_tid AND p.deleted_at IS NULL "
                "AND (p.video_url = video_upscale_tasks.video_url "
                "OR p.videos LIKE CONCAT('%', video_upscale_tasks.video_url, '%') "
                "OR p.video_url = video_upscale_tasks.source_video_url "
                "OR p.videos LIKE CONCAT('%', video_upscale_tasks.source_video_url, '%')))"
            ).bindparams(bs_tid=tenant_id),
        )
        if bind_status == "bound":
            query = query.filter(bind_exists)
        elif bind_status == "unbound":
            query = query.filter(~bind_exists)
        total = query.count()
        rows = (
            query.order_by(VideoUpscaleTask.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        items = [_serialize(r) for r in rows]
        # 附加绑定状态：approved 申请命中，或产品视频列表已包含成片/源视频地址（旧直绑数据）
        try:
            check_urls = []
            for r in rows:
                if r.video_url:
                    check_urls.append(r.video_url)
                if r.source_video_url:
                    check_urls.append(r.source_video_url)
            bound_urls = set()
            if check_urls:
                bound_urls = {
                    u
                    for (u,) in db.query(VideoBindingRequest.video_url)
                    .filter(
                        VideoBindingRequest.tenant_id == tenant_id,
                        VideoBindingRequest.status == "approved",
                        VideoBindingRequest.deleted_at.is_(None),
                        VideoBindingRequest.video_url.in_(check_urls),
                    )
                    .all()
                }
                remaining = [u for u in check_urls if u not in bound_urls]
                if remaining:
                    like_parts = " OR ".join(
                        [f"videos LIKE CONCAT('%', :u{i}, '%')" for i in range(len(remaining))]
                    )
                    prods = db.execute(
                        text(
                            "SELECT video_url, videos FROM products "
                            "WHERE tenant_id = :tid AND deleted_at IS NULL AND "
                            "(video_url IN :urls OR " + like_parts + ")"
                        ).bindparams(bindparam("urls", expanding=True)),
                        {
                            "tid": tenant_id,
                            "urls": remaining,
                            **{f"u{i}": u for i, u in enumerate(remaining)},
                        },
                    ).fetchall()
                    for pv, pv_ids in prods:
                        blob = (pv or "") + (pv_ids or "")
                        for u in remaining:
                            if u in blob:
                                bound_urls.add(u)
            for r, item in zip(rows, items):
                item["bound"] = (
                    bool(r.video_url) and r.video_url in bound_urls
                ) or (
                    bool(r.source_video_url) and r.source_video_url in bound_urls
                )
        except Exception as e:
            logger.warning(f"超分列表附加绑定状态失败: {e}")
        # 附加排队位置（仅排队中任务）：前端显示「前方x条任务」
        if any(r.status == "排队中" for r in rows):
            try:
                ahead_map = _compute_upscale_queue_ahead(db)
                for r, item in zip(rows, items):
                    if r.status == "排队中":
                        item["queue_ahead"] = ahead_map.get(r.id)
            except Exception as e:
                logger.warning(f"超分列表附加排队位置失败: {e}")
        # 审批状态计数（页面页签括号展示，不受搜索/筛选影响）
        status_counts = {"pending": 0, "approved": 0, "rejected": 0, "all": 0}
        try:
            count_rows = (
                db.query(approval_expr, func.count(VideoUpscaleTask.id))
                .filter(
                    VideoUpscaleTask.tenant_id == tenant_id,
                    VideoUpscaleTask.deleted_at.is_(None),
                )
                .group_by(approval_expr)
                .all()
            )
            for status_key, cnt in count_rows:
                if status_key in status_counts:
                    status_counts[status_key] = int(cnt)
                status_counts["all"] += int(cnt)
        except Exception as e:
            logger.warning(f"超分列表附加审批计数失败: {e}")
        return {"items": items, "total": total, "approval_counts": status_counts}
    finally:
        db.close()


def _get_upscale_task_status(task_id: int):
    """读取任务当前状态（轮询循环内用于感知取消等状态变更）"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        r = db.query(VideoUpscaleTask.status).filter(VideoUpscaleTask.id == task_id).first()
        return r[0] if r else None
    finally:
        db.close()


def _get_upscale_task_state(task_id: int) -> Tuple[Optional[str], Optional[str]]:
    """读取任务当前状态与 ComfyUI 任务 ID（轮询循环内感知取消与插队重排）"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        r = (
            db.query(VideoUpscaleTask.status, VideoUpscaleTask.comfy_prompt_id)
            .filter(VideoUpscaleTask.id == task_id)
            .first()
        )
        return (r[0], r[1]) if r else (None, None)
    finally:
        db.close()


def _compute_upscale_queue_ahead(db) -> Dict[int, int]:
    """计算进行中超分任务各自「前方的任务数」（全租户口径，与 ComfyUI 实际执行顺序一致）

    超分与 H3 视频生成共用同一台 ComfyUI 串行队列，前方条数天然包含彼此的任务
    （按 ComfyUI pending 实际顺序 + 执行中数量）。尚未提交（仍在下载/上传源视频）
    的任务排在当前队列末尾之后，按提交顺序递增；ComfyUI 不可达时按任务 ID 顺序估算。
    """
    from models.video_upscale_task import VideoUpscaleTask

    rows = (
        db.query(VideoUpscaleTask.id, VideoUpscaleTask.status, VideoUpscaleTask.comfy_prompt_id)
        .filter(VideoUpscaleTask.status.in_(["排队中", "处理中"]), VideoUpscaleTask.deleted_at.is_(None))
        .all()
    )
    if not rows:
        return {}
    try:
        queue = _api("GET", "/queue", timeout=15).json()
        running_ids = [e[1] for e in (queue.get("queue_running") or []) if len(e) > 1]
        pending_ids = [e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1]
    except Exception as e:
        logger.warning(f"[超分] 查询 ComfyUI 队列失败，排队位置按提交顺序估算: {e}")
        return {
            r.id: (0 if r.status == "处理中" else i)
            for i, r in enumerate(sorted(rows, key=lambda x: x.id))
        }

    running_count = len(running_ids)
    preparing = sorted((r for r in rows if not r.comfy_prompt_id), key=lambda x: x.id)
    base = running_count + len(pending_ids)
    ahead: Dict[int, int] = {}
    for r in rows:
        pid = r.comfy_prompt_id
        if r.status == "处理中" or (pid and pid in running_ids):
            ahead[r.id] = 0
        elif pid and pid in pending_ids:
            ahead[r.id] = pending_ids.index(pid) + running_count
        elif not pid:
            ahead[r.id] = base + sum(1 for p in preparing if p.id < r.id)
        else:
            ahead[r.id] = base  # 瞬态：不在队列中（待入队/刚结束待写 history），按队尾估算
    return ahead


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
        logger.warning(f"[超分] 查询 ComfyUI 队列失败（{e}），保守双发取消指令")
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
            logger.warning(f"[超分] 移出 ComfyUI 队列失败: {e}")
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


def cancel_upscale_task(tenant_id: int, task_id: int) -> None:
    """取消排队中/处理中的超分任务：移出 ComfyUI 队列或中断执行，并标记为失败"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise UpscaleError("任务不存在或已删除")
        if task.status not in ("排队中", "处理中"):
            raise UpscaleError("任务已结束，无需取消")
        prompt_id = task.comfy_prompt_id
    finally:
        db.close()

    # 同步 ComfyUI：精确判定 + 瞬态兜底（见 _cancel_comfyui_prompt）
    cancelled_via = "任务无 ComfyUI 记录（直接标记取消）"
    if prompt_id:
        try:
            cancelled_via = _cancel_comfyui_prompt(prompt_id)
        except Exception as e:
            logger.warning(f"[超分] 取消任务 {task_id} 时操作 ComfyUI 失败: {e}")
            cancelled_via = "ComfyUI 操作失败（任务仍将标记为取消）"

    db = SessionLocal()
    try:
        db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.status.in_(["排队中", "处理中"]),
        ).update({
            "status": "失败", "error_message": "任务已手动取消",
            "finished_at": datetime.now(),
        }, synchronize_session=False)
        db.commit()
    finally:
        db.close()
    logger.info(f"[超分] 任务 {task_id} 已取消: {cancelled_via}")


def count_pending_approvals(tenant_id: int) -> int:
    """待审批的高清处理申请数量（菜单/页面角标用）"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        return int(
            db.query(VideoUpscaleTask.id)
            .filter(
                VideoUpscaleTask.tenant_id == tenant_id,
                VideoUpscaleTask.approval_status == "pending",
                VideoUpscaleTask.deleted_at.is_(None),
            )
            .count()
        )
    finally:
        db.close()


def approve_upscale_task(
    tenant_id: int, task_id: int, reviewer_id: int, reviewer_name: str = "",
) -> Tuple[Dict[str, Any], str]:
    """审批通过变高清申请：状态置「排队中」并启动 worker 真正入队处理"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise UpscaleError("申请不存在或已删除")
        if (task.approval_status or "approved") != "pending":
            raise UpscaleError("该申请已处理，请刷新列表")

        task.approval_status = "approved"
        task.status = "排队中"
        task.reject_reason = None
        task.reviewer_id = reviewer_id
        task.reviewer_name = reviewer_name
        task.reviewed_at = datetime.now()
        task.error_message = None
        task.started_at = None
        task.finished_at = None
        db.commit()
        db.refresh(task)
        data = _serialize(task)
    finally:
        db.close()

    logger.info(f"[超分] 申请 {task_id} 审批通过（{reviewer_name}），开始排队处理")
    _ensure_worker(task_id)
    return data, "已通过，任务开始排队处理"


def reject_upscale_task(
    tenant_id: int, task_id: int, reviewer_id: int, reviewer_name: str = "", reason: str = "",
) -> Dict[str, Any]:
    """驳回变高清申请：状态置「已驳回」，不占用 ComfyUI 队列"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise UpscaleError("申请不存在或已删除")
        if (task.approval_status or "approved") != "pending":
            raise UpscaleError("该申请已处理，请刷新列表")

        task.approval_status = "rejected"
        task.status = "已驳回"
        task.reject_reason = (reason or "").strip()[:500] or None
        task.reviewer_id = reviewer_id
        task.reviewer_name = reviewer_name
        task.reviewed_at = datetime.now()
        task.finished_at = task.reviewed_at
        db.commit()
        db.refresh(task)
        data = _serialize(task)
    finally:
        db.close()

    logger.info(f"[超分] 申请 {task_id} 被驳回（{reviewer_name}）：{reason}")
    return data


def withdraw_upscale_task(tenant_id: int, task_id: int, user_id: int, *, is_admin: bool = False) -> None:
    """申请人撤销待审批的高清申请（仅本人；同租户管理员可代撤，由路由层判定）"""
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise UpscaleError("申请不存在或已删除")
        if (task.approval_status or "approved") != "pending":
            raise UpscaleError("该申请已处理，无法撤销")
        if not is_admin and task.user_id != user_id:
            raise UpscaleError("只能撤销自己提交的申请")
        task.approval_status = "rejected"
        task.status = "已驳回"
        task.reject_reason = "申请人主动撤销"
        task.reviewed_at = datetime.now()
        task.finished_at = task.reviewed_at
        db.commit()
    finally:
        db.close()
    logger.info(f"[超分] 用户 {user_id} 撤销了申请 {task_id}")


def batch_review_upscale_tasks(
    tenant_id: int,
    task_ids: List[int],
    reviewer_id: int,
    reviewer_name: str = "",
    *,
    action: str,
    reason: str = "",
) -> Dict[str, Any]:
    """批量审批高清申请：action=approve 通过（随即排队）/ reject 驳回（可带统一原因）

    返回 {"processed", "skipped", "message"}。skipped 为不存在/已删除/已被他人处理
    （已不是待审批）而被跳过的条数，前端提示后自动刷新列表即可。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask
    from sqlalchemy import func

    if action not in ("approve", "reject"):
        raise UpscaleError("无效的审批动作")
    ids = sorted({int(i) for i in (task_ids or []) if i})
    if not ids:
        raise UpscaleError("请先勾选要审批的申请")
    if len(ids) > 100:
        raise UpscaleError("单次最多批量处理 100 条申请")

    now = datetime.now()
    reason = (reason or "").strip()[:500]
    processed_ids: List[int] = []
    db = SessionLocal()
    try:
        tasks = (
            db.query(VideoUpscaleTask)
            .filter(
                VideoUpscaleTask.id.in_(ids),
                VideoUpscaleTask.tenant_id == tenant_id,
                VideoUpscaleTask.deleted_at.is_(None),
                func.coalesce(VideoUpscaleTask.approval_status, "approved") == "pending",
            )
            .all()
        )
        for task in tasks:
            task.approval_status = "approved" if action == "approve" else "rejected"
            task.reviewer_id = reviewer_id
            task.reviewer_name = reviewer_name
            task.reviewed_at = now
            if action == "approve":
                task.status = "排队中"
                task.reject_reason = None
                task.error_message = None
                task.started_at = None
                task.finished_at = None
            else:
                task.status = "已驳回"
                task.reject_reason = reason or None
                task.finished_at = now
            processed_ids.append(task.id)
        db.commit()
    finally:
        db.close()

    skipped = len(ids) - len(processed_ids)
    if action == "approve":
        for tid in processed_ids:
            _ensure_worker(tid)
    verb = "通过" if action == "approve" else "驳回"
    message = f"已{verb} {len(processed_ids)} 条申请"
    if skipped:
        message += f"，{skipped} 条已被处理或无权限，已跳过"
    logger.info(
        f"[超分] 批量审批（{reviewer_name}）：{verb} {processed_ids}，跳过 {skipped} 条"
    )
    return {"processed": len(processed_ids), "skipped": skipped, "message": message}


def _jump_upscale_task_to_front(task_id: int, prompt_id: str, *, source_url: str, scale: float) -> str:
    """把排队任务移到 ComfyUI 待执行队列最前：删除旧条目 → front:true 重新提交 → 回写新 prompt_id。

    返回新的 ComfyUI prompt_id；失败抛 UpscaleError。
    超分工作流可由 source_url + scale 完整重建，无需存任何额外状态。
    """
    # 删除旧排队条目（已不在队列时为无害空操作）
    try:
        _api("POST", "/queue", timeout=15, json={"delete": [prompt_id]})
    except Exception as e:
        logger.warning(f"[超分] 插队任务 {task_id} 移出旧队列条目失败: {e}")

    # 防竞态复判：删除瞬间任务可能恰好开始执行，此时放弃重排，避免同一任务重复提交
    try:
        running2 = [e[1] for e in (_api("GET", "/queue", timeout=15).json().get("queue_running") or []) if len(e) > 1]
        if prompt_id in running2:
            raise UpscaleError("任务已开始处理，无需插队")
    except UpscaleError:
        raise
    except Exception:
        pass

    # 重新下载源视频 → 上传 ComfyUI → 重建工作流 → front:true 插队提交
    content = _download(source_url)
    video_name = _upload_video(content)
    workflow = _build_workflow(video_name, scale)
    try:
        resp = _api("POST", "/prompt", timeout=60, json={"prompt": workflow, "front": True})
        new_prompt_id = resp.json()["prompt_id"]
    except Exception as e:
        raise UpscaleError(f"插队重新提交工作流失败: {str(e)[:200]}")

    _update_task(task_id, comfy_prompt_id=new_prompt_id)
    logger.info(f"[超分] 任务 {task_id} 已插队重排: {prompt_id} → {new_prompt_id}")
    return new_prompt_id


def prioritize_upscale_task(tenant_id: int, task_id: int, mode: str) -> Tuple[str, str]:
    """排队任务插队，返回 (action, message)。语义与 H3 视频插队一致。

    mode="interrupt"：先取消当前执行中的任务（其记录由自身轮询线程标记失败），本任务立即开始处理；
    mode="wait"：不打断当前任务，本任务排到队首，当前任务完成后立即执行。
    实现：删除 ComfyUI 中本任务的旧排队条目 → front:true 重新提交工作流 → 回写新 prompt_id
    （轮询线程每轮从 DB 读取最新 ID，自动跟随）。interrupt 模式下先插队再中断，
    确保中断后弹出的是本任务而非其他排队任务。仅已提交 ComfyUI 的「排队中」任务可插队。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    if mode not in ("interrupt", "wait"):
        raise UpscaleError("无效的插队方式")

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise UpscaleError("任务不存在或已删除")
        if task.status == "处理中":
            raise UpscaleError("任务已在处理中，无需插队")
        if task.status != "排队中":
            raise UpscaleError("任务已结束，无需插队")
        prompt_id = task.comfy_prompt_id
        source_url = task.source_video_url or ""
        scale = float(task.scale) if task.scale else 2.0
    finally:
        db.close()

    if not source_url:
        raise UpscaleError("找不到源视频地址，无法插队")
    if not prompt_id:
        raise UpscaleError("任务仍在准备中（下载/上传源视频），请稍后再试")

    try:
        queue = _api("GET", "/queue", timeout=15).json()
        running_ids = [e[1] for e in (queue.get("queue_running") or []) if len(e) > 1]
        pending_ids = [e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1]
    except Exception as e:
        raise UpscaleError(f"查询 ComfyUI 队列失败，请稍后重试: {str(e)[:200]}")

    if prompt_id in running_ids:
        # DB 状态尚未被轮询线程刷新，实际已在处理
        raise UpscaleError("任务已开始处理，无需插队")

    is_front = prompt_id in pending_ids and pending_ids.index(prompt_id) == 0

    if mode == "interrupt" and running_ids:
        # 本任务不在队首时先插队，再中断当前任务——中断后弹出的才是本任务
        if not is_front:
            _jump_upscale_task_to_front(task_id, prompt_id, source_url=source_url, scale=scale)
        # 中断时用的是最初捕获的执行中 ID：若其间当前任务已自然结束，该 ID 落在 history 中，
        # _cancel_comfyui_prompt 判定后不会误中断已弹出的本任务
        try:
            _cancel_comfyui_prompt(running_ids[0])
        except Exception as e:
            logger.warning(f"[超分] 插队任务 {task_id} 中断当前任务失败: {e}")
        logger.info(f"[超分] 任务 {task_id} 插队（interrupt）：已中断当前任务 {running_ids[0]}")
        return ("interrupted", "已取消当前执行中的任务，本任务开始处理")

    # wait 模式（或 interrupt 但当前恰好无执行任务）：不动当前任务，只把本任务顶到队首
    if is_front:
        if mode == "interrupt":
            return ("already_front", "当前没有执行中的任务，本任务即将开始处理")
        return ("already_front", "本任务已是队首，将紧随当前任务执行" if running_ids else "本任务已是队首，即将开始处理")
    _jump_upscale_task_to_front(task_id, prompt_id, source_url=source_url, scale=scale)
    if mode == "interrupt":
        return ("jumped", "本任务已排到队首，即将开始处理")
    return ("jumped", "本任务已排到队首，当前任务完成后立即执行")


def retry_upscale_task(tenant_id: int, task_id: int) -> Tuple[Dict[str, Any], str]:
    """重试失败的超分任务。

    先查 ComfyUI history：原提交已有完整成片时保留 comfy_prompt_id 接续收片
    （后台线程接续轮询第一轮即收片回填，ComfyUI 不重跑）；无成片才清空重置、
    重新走完整流程（下载/上传/入队/轮询）。返回 (任务序列化, 提示文案)。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise UpscaleError("任务不存在或已删除")
        if task.status != "失败":
            raise UpscaleError("仅失败的任务可以重试")
        if not task.source_video_url:
            raise UpscaleError("找不到源视频地址，无法重试")
        prompt_id = task.comfy_prompt_id
    finally:
        db.close()

    # 查 ComfyUI history/queue 判断原提交的执行情况
    resume_prompt = False   # 保留 prompt_id 接续（已有成片或仍在生成）
    resume_running = False  # 原任务仍在 ComfyUI 执行中/排队
    if prompt_id:
        try:
            item = _api("GET", f"/history/{prompt_id}", timeout=30).json().get(prompt_id)
            if item and (item.get("status") or {}).get("status_str") == "success" \
                    and _extract_output_file(item):
                resume_prompt = True
            elif not item:
                # 不在 history：查队列，仍在生成/排队则接续等待原任务完成，不重复提交
                queue = _api("GET", "/queue", timeout=30).json()
                running_ids = {e[1] for e in (queue.get("queue_running") or []) if len(e) > 1}
                pending_ids = {e[1] for e in (queue.get("queue_pending") or []) if len(e) > 1}
                if prompt_id in running_ids or prompt_id in pending_ids:
                    resume_prompt = True
                    resume_running = True
        except Exception as e:
            # 查询失败（网络抖动等）：保守保留 prompt_id 接续轮询，由后台线程继续判断
            logger.warning(f"[超分] 重试任务 {task_id} 查询 ComfyUI history 失败，保守接续轮询: {e}")
            resume_prompt = True

    db = SessionLocal()
    try:
        task = db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id).first()
        # 接续场景直接置「处理中」（不经过排队观感，ComfyUI 无需重跑，仅等待收片回填）；
        # 原任务仍在 ComfyUI 排队时置「排队中」如实反映
        if resume_prompt:
            task.status = "排队中" if resume_running else "处理中"
        else:
            task.status = "排队中"
        task.error_message = None
        task.started_at = None
        task.finished_at = None
        task.video_url = None
        if not resume_prompt:
            # 无成片且不在生成：清空原 ComfyUI 任务 ID，重新走完整流程
            task.comfy_prompt_id = None
        db.commit()
    finally:
        db.close()

    if resume_prompt:
        message = "检测到 ComfyUI 仍在生成中，继续等待原任务完成" if resume_running \
            else "检测到 ComfyUI 已有成片，正在收片回填"
    else:
        message = "已重新提交超分任务，排队中"
    logger.info(f"[超分] 重试任务 {task_id}：{message}（prompt_id={prompt_id}）")
    _ensure_worker(task_id)

    db = SessionLocal()
    try:
        return _serialize(db.query(VideoUpscaleTask).filter(VideoUpscaleTask.id == task_id).first()), message
    finally:
        db.close()


def delete_upscale_task(tenant_id: int, task_id: int) -> None:
    """软删除超分任务。

    非「已完成」任务删除时向 ComfyUI 补发取消指令：取消请求可能因竞态漏发
    （如点取消后立刻删除），避免记录删了 ComfyUI 仍在白跑占用算力。
    """
    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    need_cancel = False
    prompt_id = ""
    try:
        now = datetime.now()
        task = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.deleted_at.is_(None),
        ).first()
        if not task:
            raise UpscaleError("任务不存在或已删除")
        prompt_id = task.comfy_prompt_id or ""
        need_cancel = bool(prompt_id) and task.status != "已完成"
        db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.id == task_id,
            VideoUpscaleTask.tenant_id == tenant_id,
            VideoUpscaleTask.deleted_at.is_(None),
        ).update({"deleted_at": now}, synchronize_session=False)
        db.commit()
    finally:
        db.close()
    if need_cancel:
        try:
            via = _cancel_comfyui_prompt(prompt_id)
            logger.info(f"[超分] 删除任务 {task_id} 时补发 ComfyUI 取消: {via}")
        except Exception as e:
            logger.warning(f"[超分] 删除任务 {task_id} 补发取消失败: {e}")


def resume_pending_tasks() -> Optional[int]:
    """服务启动时恢复未完成的超分任务：已有 ComfyUI 任务 ID 的接续轮询，未提交成功的标失败（与 H3 恢复逻辑一致）

    返回值：恢复的任务数；H3_BASE_URL 未配置时返回 None（跳过恢复）。
    配置为空的进程接手任务会因无法查询 ComfyUI 而把任务误标失败。
    """
    if not _worker_enabled():
        logger.info(
            "[超分] 本进程未启用超分 worker（ENABLE_UPSCALE_WORKER=false），"
            "跳过启动恢复：进行中的任务由启用 worker 的实例接管"
        )
        return 0
    if not settings.H3_BASE_URL:
        logger.error(
            "[超分] H3_BASE_URL 未配置，跳过未完成任务恢复："
            "本进程无法查询 ComfyUI，接手任务会误标失败。"
            "请检查 backend/.env 的 H3_BASE_URL/H3_AUTH_USER/H3_AUTH_PASSWORD 后重启"
        )
        return None

    from database.database import SessionLocal
    from models.video_upscale_task import VideoUpscaleTask

    db = SessionLocal()
    try:
        rows = (
            db.query(VideoUpscaleTask)
            .filter(
                VideoUpscaleTask.status.in_(["排队中", "处理中"]),
                VideoUpscaleTask.comfy_prompt_id.isnot(None),
                VideoUpscaleTask.deleted_at.is_(None),
            )
            .all()
        )
        pending = [(r.id, r.comfy_prompt_id) for r in rows]

        # 未拿到 ComfyUI 任务 ID 的记录已无法追踪，直接标记失败，避免一直停在“排队中”
        orphan = db.query(VideoUpscaleTask).filter(
            VideoUpscaleTask.status.in_(["排队中", "处理中"]),
            VideoUpscaleTask.comfy_prompt_id.is_(None),
            VideoUpscaleTask.deleted_at.is_(None),
        )
        orphan_count = orphan.update(
            {"status": "失败", "error_message": "服务重启导致任务中断，请重新提交",
             "finished_at": datetime.now()},
            synchronize_session=False,
        )
        db.commit()
        if orphan_count:
            logger.warning(f"[超分] {orphan_count} 条未提交成功的任务已标记为失败")
    finally:
        db.close()

    for task_id, prompt_id in pending:
        logger.info(f"[超分] 恢复未完成任务 {task_id}（ComfyUI {prompt_id}）")
        _ensure_worker(task_id)

    return len(pending)
