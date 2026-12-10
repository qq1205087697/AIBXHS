# -*- coding: utf-8 -*-
"""第四阶段：真实商品素材 + AI 背景 + 程序合成（独立实验服务）。

完全独立于 ai_image_service 主链路：不写 ai_image_tasks，不改 workflow，
不碰主副图/Banner/Relay/商品分析。任务状态落 JSON 文件，产物落独立目录。

流程：
1. rembg 单商品抠图（用户上传的第 1 张为主商品；多商品图块由用户分别上传）
2. Qwen 生成无商品场景背景（front 插队）
3. Pillow alpha 合成 + 接触阴影 + 裁到 1464×600 + 安全区检查
"""
# ⚠️ 退役中（2026-12-09）：本服务只服务 AI生图 的 A+ 合成，无跨模块调用
# （调用方仅 routers/ai_image.py:687/697/729 与 ai_image_service 内部）。
# 页面下线后不再产生新合成任务；存量任务由 ai_image_service 的 resume 接续，故暂不删除。
# 删除前置：确认无待续任务 + 清掉 routers/ai_image.py 的 3 个调用点 + 一并删除合成产物目录。
from __future__ import annotations

import glob
import json
import os
import shutil
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from config import get_settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "_asset_compose_output")
STATUS_FILE = os.path.join(OUT_DIR, "_tasks.json")
TARGET = (1464, 600)

_lock = threading.Lock()
_scene_pids: Dict[str, float] = {}   # pid -> 提交时间，供插队找回 workflow

# 场景兜底 brief（2026-11-30 重设计）：仅当视觉模型场景设计失败时使用。
# 旧硬编码「仙园派对」brief 已推翻——它与产品无关（任务 #135/#136 柠檬纸盘
# 也配粉牡丹派对背景，被用户判为"背景与产品完全不匹配"）。
_SCENE_BRIEF = (
    "A clean professional commercial photography scene for a wide 21:9 banner, photorealistic. "
    "An uncluttered tabletop surface in the lower centre, softly blurred neutral background, "
    "gentle natural window light from one side, harmonious muted palette, subtle depth of field. "
    "STRICTLY no bags, cards, stickers, packages, boxes, products, text, letters, logos, "
    "watermarks, or rectangular display panels. This is an EMPTY scene background only."
)
_SCENE_CONTRACT = (
    "【场景输出契约】画面不得出现商品、纸袋、卡片、贴纸、礼盒、矩形装饰板；"
    "不得出现文字、字母、数字、Logo、水印；中部与下部保留干净有真实纹理的桌面区；"
    "整体配色与光感须与商品气质协调，专业商业摄影质感。"
)

# ===== 2026-11-30 融合重设计 v2 =====
# 用户判定：固定背景 brief 与产品完全不匹配 + 程序合成"贴纸感"不可行 → 重新设计：
#   1. 场景产品感知：视觉模型读商品图设计专属空场景 brief（_design_scene）；
#   2. 生成式融合：草稿合成后交给 Nano Banana 2 做编辑融合（_harmonize）——
#      商品像素钉死不变，仅修正透视落地/接触阴影/光影统一，消除"立硬币"贴纸感；
#      融合失败自动回退草稿（质量不倒退）。

_SCENE_DESIGN_INSTRUCTION = """You are a senior e-commerce photographer designing the EMPTY background scene for an Amazon A+ banner (1464x600 wide crop).

You will receive ONE reference photo of a product{name_part}. The scene will be shot WITHOUT the product: real product pixels are composited in later, then an image-edit model blends them in.

Design a photorealistic EMPTY scene tailored to THIS product:
- Match the product's usage context, style and colour family (e.g. kitchenware → kitchen counter; party goods → styled party table in the product's own palette).
- The surface where the product will stand must be a clean, textured, uncluttered region in the LOWER CENTRE of the frame.
- Props sparse, always BEHIND or BESIDE the product area, never in front of it.
- STRICTLY no products, packaging, bags, cards, stickers, boxes, display panels, text, letters, numbers, logos, watermarks.
- Soft natural light with ONE clear direction; palette harmonised with the product's colours.

Reply with a single JSON object, no markdown fence, no explanation:
{{"scene_prompt_en": "60-90 words describing the empty scene: setting, surface, props, palette, light", "scene_notes_cn": "一句中文说明该场景为何匹配该产品"}}"""

_HARMONIZE_INSTRUCTION = """EDIT this draft banner photo. The product(s) were pasted onto an AI-generated empty scene by a script and look flat — make it look like ONE real photograph.

Image 1 = the draft banner (product already placed). Image 2 = the original product photo, ONLY as reference for the product's true print and colours.

RULES (hard):
- Keep every product EXACTLY as-is: same print, same colours, same shape, same count, same orientation. Do not redesign, redraw text or patterns, add or remove pieces.
- Do NOT move products to new positions, do NOT resize them, do NOT crop or re-frame. Keep the wide banner composition (about 21:9, final 1464x600).
- Fix ONLY the integration: products must sit naturally on the surface with perspective consistent with the scene viewpoint, soft realistic contact shadows under each product, subtle edge light wrap, unified colour temperature and contrast.
- No text, letters, logos or watermarks anywhere.

Return the edited image only."""


def _load() -> Dict[str, Any]:
    if not os.path.exists(STATUS_FILE):
        return {}
    try:
        with open(STATUS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    tmp = STATUS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATUS_FILE)


def list_tasks() -> List[Dict[str, Any]]:
    with _lock:
        tasks = _load()
    return sorted(tasks.values(), key=lambda t: t.get("created_at", 0), reverse=True)


def get_task(task_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        return _load().get(task_id)


def _set(task_id: str, **fields: Any) -> None:
    with _lock:
        data = _load()
        t = data.get(task_id) or {}
        t.update(fields)
        t["updated_at"] = time.time()
        data[task_id] = t
        _save(data)


def _exterior_mask(im: Image.Image, rounds: int = 15):
    """外部背景掩码（背景色自适应）：以四边中位色为背景参考，四边连通同色域泛洪。

    再渐进扩张：每轮把「与已确认背景相邻 且 颜色仍接近背景色」的像素并入，
    吸掉商品周围的同色柔光渐变晕圈（matting 残留的方块边），不会越过与
    背景色差异明显的商品边界。

    相比旧「纯白判定（min channel ≥ 246）」：奶油色/浅色规格图底也能识别
    （任务 #135 白色方块残留的直接根因——边缘色 [243,237,218] 不满足纯白，
    旧掩码未启用，matting 把底色当成前景保留）。
    runaway 保护：掩码覆盖 >92% 视为已吞没商品主体，放弃应用（保守保留原图）。
    """
    import numpy as np
    from scipy import ndimage
    rgb = np.asarray(im.convert("RGB")).astype(int)
    bands = np.concatenate([rgb[0, :, :], rgb[-1, :, :], rgb[:, 0, :], rgb[:, -1, :]])
    bg = np.median(bands, axis=0)
    near_bg = (np.abs(rgb - bg) < 28).all(axis=2)
    lab, _ = ndimage.label(near_bg)
    border = set(lab[0, :]) | set(lab[-1, :]) | set(lab[:, 0]) | set(lab[:, -1])
    border.discard(0)
    if not border:
        return None
    ext = np.isin(lab, list(border))
    for _ in range(rounds):
        new = ndimage.binary_dilation(ext, iterations=2) & near_bg & ~ext
        if not new.any():
            break
        ext |= new
    if float(ext.mean()) > 0.92:
        return None
    return ext


# alpha matting 超时（秒）：pymatting closed-form alpha 对部分图 CG 不收敛
# （Cholesky 预条件失败反复降级，单次可卡 40 分钟+，任务 #140/#141 实锤），
# 隔离子进程超时击杀后降级为无 matting 抠图。
_CUTOUT_TIMEOUT = 120


def _cutout_core(src_path: str, dst_path: str, *, alpha_matting: bool = True) -> None:
    """抠图主体：rembg u2net + 外部泛洪掩码（可在主进程或隔离子进程执行）。

    alpha_matting=False 为降级路径：纯 u2net mask（秒级），边缘稍硬但
    洞填充/白底泛洪/硬化兜底链照常工作。
    """
    from rembg import remove, new_session
    s = new_session("u2net")
    im = Image.open(src_path).convert("RGB")
    out = remove(im, session=s, alpha_matting=alpha_matting,
                 alpha_matting_foreground_threshold=240,
                 alpha_matting_background_threshold=15)
    import numpy as np
    ext = _exterior_mask(im)
    if ext is not None:
        # 哨兵值 1：标记"泛洪可达的真背景"，供拆件阶段区分
        # 背景（保持透明）与 matting 挖空的商品本体（可回填）
        a = np.asarray(out.getchannel("A")).copy()
        a[ext] = 1
        out.putalpha(Image.fromarray(a))
    out.save(dst_path)


def _matting_worker_proc(src_path: str, dst_path: str) -> None:
    """隔离子进程入口：alpha matting 抠图，成功写 .ok 哨兵（失败静默，由超时兜底）。"""
    try:
        _cutout_core(src_path, dst_path, alpha_matting=True)
        open(dst_path + ".ok", "w").close()
    except Exception:  # noqa: BLE001
        pass


def _cutout(src_path: str, dst_path: str) -> bool:
    """抠图：alpha matting 放隔离子进程 + 超时击杀，超时降级为无 matting。

    返回 True=matting 正常，False=降级（供调用方在任务报告标注）。
    """
    import subprocess
    import sys as _sys
    ok_file = dst_path + ".ok"
    if os.path.exists(ok_file):
        os.remove(ok_file)
    child_code = (
        "import sys; sys.path.insert(0, sys.argv[3]); "
        "from services.asset_compose_service import _matting_worker_proc; "
        "_matting_worker_proc(sys.argv[1], sys.argv[2])"
    )
    try:
        subprocess.run(
            [_sys.executable, "-c", child_code, src_path, dst_path, ROOT],
            timeout=_CUTOUT_TIMEOUT,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        pass  # run 内部已 kill 子进程
    if os.path.exists(ok_file):
        os.remove(ok_file)
        return True
    # 超时 / 子进程失败 → 降级：无 matting（秒级），永不卡死
    try:
        _cutout_core(src_path, dst_path, alpha_matting=False)
        return False
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"抠图失败: {str(e)[:200]}")


def _split_components(rgba: Image.Image, orig: Optional[Image.Image] = None,
                      min_ratio: float = 0.015):
    """把一张抠图按 alpha 连通域拆成多件素材。

    适用：配件规格图（小熊/木马/彩球/花朵各占一块）、多件套拼图。
    每件裁到自身 bbox；RGB 取自原图（rembg matting 会重估前景色，失真）；
    洞填充恢复被 matting 挖空的商品本体（白身白底，如白马）；
    弱 alpha（matting 光晕/半透明）按 p95 归一化提亮。
    返回按面积降序的 RGBA 图列表；单件返回原图。
    """
    import numpy as np
    from scipy import ndimage
    mask = np.array(rgba.getchannel("A")) > 32
    lab, n = ndimage.label(mask)
    total = int(mask.sum())
    if n <= 1 or total == 0:
        if orig is not None and orig.size == rgba.size:
            rgba = orig.convert("RGBA")
        return [rgba]
    blobs = []
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        cnt = int((lab[sl] == i).sum())
        if cnt < max(total * min_ratio, 4000):
            continue
        crop = rgba.crop((sl[1].start, sl[0].start, sl[1].stop, sl[0].stop))
        a_raw = np.asarray(crop.getchannel("A")).copy()  # alpha 源：rembg 处理结果
        if orig is not None and orig.size == rgba.size:
            # RGB 取原图像素（保真），alpha 仍用 rembg 处理结果
            crop = orig.crop((sl[1].start, sl[0].start, sl[1].stop, sl[0].stop)).convert("RGBA")
        # 哨兵感知的洞检测：洞 = 弱alpha 且 非哨兵(=1真背景) 且 不可达 bbox 边界
        # （白身白底商品本体被 matting 挖空，如白马；真背景是哨兵不算通路；
        #  solid 膨胀 5px 封住阴影渐变泄漏带）
        solid = a_raw > 48
        weak = (a_raw <= 48) & (a_raw != 1)
        holes = np.zeros_like(weak)
        if weak.any():
            passable = ~ndimage.binary_dilation(solid, iterations=5) & (a_raw != 1)
            lab2, _ = ndimage.label(passable)
            border = set(lab2[0, :]) | set(lab2[-1, :]) | set(lab2[:, 0]) | set(lab2[:, -1])
            border.discard(0)
            reach = np.isin(lab2, list(border)) if border else np.zeros_like(weak)
            holes = weak & ~reach
        if holes.any():
            # 逐洞判定：白身洞（浅色占比高）回填，阴影洞（深色）保持透明
            rgbm = np.asarray(crop.convert("RGB")).astype(int)
            light = rgbm.min(axis=2) > 190
            lab3, n3 = ndimage.label(holes)
            for j, sl3 in enumerate(ndimage.find_objects(lab3), start=1):
                m = lab3[sl3] == j
                if (light[sl3] & m).sum() / max(int(m.sum()), 1) > 0.5:
                    sub = a_raw[sl3]
                    sub[m] = 255
                    a_raw[sl3] = sub
        # 哨兵与弱 alpha 统一置零
        a0img = Image.fromarray(np.where(a_raw <= 48, 0, a_raw).astype("uint8"))
        crop.putalpha(a0img)
        # matting 失效检测：非零区平均 alpha 过低（主体整体半透明，如实拍小图）
        # → 二值化实心化 + 轻羽化，比半透明商品可用得多
        a_np = np.asarray(a0img)
        nz = a_np > 0
        if nz.any() and float(a_np[nz].mean()) < 200:
            hard = Image.fromarray(np.where(a_np > 60, 255, 0).astype("uint8"))
            crop.putalpha(hard.filter(ImageFilter.GaussianBlur(1.2)))
        else:
            # 弱 alpha 归一化：p95 提到 255（上限 4 倍），避免 matting 半透明件
            px = sorted(a0img.getdata())
            p95 = px[int(len(px) * 0.95)] or 1
            if p95 < 220:
                scale = min(255.0 / p95, 4.0)
                crop.putalpha(a0img.point(lambda x, s=scale: min(255, int(x * s))))
        blobs.append(crop)
    blobs.sort(key=lambda im: im.size[0] * im.size[1], reverse=True)
    return blobs or [rgba]


# 素材门禁阈值：任务 #135 的 asset2 来自 72×72 小图放大摆放（必糊），asset0/1 带白框
# 残留 —— 拆件后在排版前剔除，防止垃圾件上屏。剔除明细记入 report.rejected。
ASSET_MIN_EDGE = 120


def _gate_asset(path: str) -> Optional[Dict[str, Any]]:
    """拆件后单件门禁：返回剔除原因明细，None = 通过。

    - low_resolution：最长边 < ASSET_MIN_EDGE（放大上屏必然模糊，#135 asset2=75px）；
    - background_residual：主体内切椭圆之外的「低饱和浅色不透明」像素占比 > 4%。
      圆形/异形商品的 bbox 四角应为透明；奶油/白底 matting 残留方块恰好落在
      角部外环（#135 asset0/1）。纯色矩形浅色商品存在理论误杀——剔除明细
      会写明原因，用户可换图重试（实验通道宁缺毋滥）。
    """
    import numpy as np
    name = os.path.basename(path)
    try:
        im = Image.open(path).convert("RGBA")
    except Exception:  # noqa: BLE001
        return {"asset": name, "reason": "unreadable"}
    w, h = im.size
    if max(w, h) < ASSET_MIN_EDGE:
        return {"asset": name, "edge": max(w, h), "reason": "low_resolution"}
    try:
        a = np.asarray(im.getchannel("A"))
        rgb = np.asarray(im.convert("RGB")).astype(int)
        solid = a > 128
        if not solid.any():
            return {"asset": name, "reason": "matting_failed"}
        yy, xx = np.mgrid[0:h, 0:w]
        outside = (((yy - h / 2.0) / (h / 2.0)) ** 2
                   + ((xx - w / 2.0) / (w / 2.0)) ** 2) > 1.0
        pale = ((rgb.max(axis=2) - rgb.min(axis=2)) < 45) & (rgb.min(axis=2) > 180)
        residue = outside & solid & pale
        ratio = float(residue.sum()) / max(float(solid.sum()), 1.0)
        if ratio > 0.04:
            return {"asset": name, "reason": "background_residual",
                    "pale_outside_ratio": round(ratio, 2)}
    except Exception:  # noqa: BLE001 — 门禁异常不阻断主流程，放行该件
        return None
    return None


def _gate_assets(paths: List[str]) -> Tuple[List[str], List[Dict[str, Any]]]:
    """批量门禁：逐件 `_gate_asset`，返回 (保留路径, 剔除明细)。"""
    kept: List[str] = []
    rejected: List[Dict[str, Any]] = []
    for p in paths:
        verdict = _gate_asset(p)
        if verdict:
            rejected.append(verdict)
        else:
            kept.append(p)
    return kept, rejected


def _wait_scene(task_id: str, pid: str) -> str:
    """轮询 ComfyUI 等待场景图完成（处理插队换 pid / 任务丢失），返回本地路径。

    任务已不在 /queue 也不在 /history → 视为丢失，抛错让调用方重新提交。
    """
    import requests
    s = get_settings()
    base = s.H3_BASE_URL.rstrip("/")
    auth = (s.H3_AUTH_USER, s.H3_AUTH_PASSWORD)
    session = requests.Session()
    deadline = time.time() + 30 * 60
    lost = 0
    while time.time() < deadline:
        time.sleep(5)
        _check_cancel(task_id)
        # 若被插队更换了 pid，切到新 pid 轮询（旧 pid 已从队列删除，不会有 history）
        if task_id:
            with _lock:
                cur = ((_load().get(task_id) or {}).get("scene_pid") or pid)
            if cur != pid:
                pid = cur
                lost = 0
        try:
            q = session.get(base + "/queue", auth=auth, timeout=20).json()
            in_q = any(isinstance(e, (list, tuple)) and len(e) > 1 and e[1] == pid
                       for e in (q.get("queue_running") or []) + (q.get("queue_pending") or []))
            h = session.get(base + "/history/" + pid, auth=auth, timeout=20).json()
        except Exception:
            continue
        item = h.get(pid)
        if not item or not (item.get("status") or {}).get("completed"):
            # 既不在队列也不在 history：连续多次确认后视为任务丢失
            lost = 0 if in_q else lost + 1
            if lost >= 4:
                raise RuntimeError("场景任务已从 ComfyUI 丢失（队列与历史均无）")
            continue
        outs = item.get("outputs") or {}
        # PE 运行时输出（TE_text_display 569）：增强后提示词，落 JSON 供详情面板/DB 回填
        for nid, out in outs.items():
            texts = (out or {}).get("text") or []
            if str(nid) == "569" and texts:
                _set(task_id, scene_enhanced_prompt=str(texts[0] or "").strip())
                break
        # ComfyUI 实际执行时长（execution_start → execution_success，不含排队）
        try:
            from services.ai_image_service import _comfy_gen_seconds
            gs = _comfy_gen_seconds(item)
            if gs:
                _set(task_id, scene_gen_seconds=gs)
        except Exception:  # noqa: BLE001
            pass
        for out in outs.values():
            for f in out.get("images", []):
                r = session.get(base + "/view", auth=auth, params=f, timeout=120)
                # 每任务独立场景文件（不再共享 scene_bg.png），供进行中预览
                if task_id:
                    p = os.path.join(OUT_DIR, f"{task_id}_scene.png")
                else:
                    p = os.path.join(OUT_DIR, "scene_bg.png")
                open(p, "wb").write(r.content)
                if task_id:
                    _set(task_id, preview_image=f"/api/ai-image/asset-compose/media/{task_id}_scene.png")
                return p
        raise RuntimeError("场景生成完成但无输出图")
    raise RuntimeError("场景生成超时")


def _design_scene(product_image_path: str, product_name: str = "") -> Dict[str, Any]:
    """视觉模型读商品图 → 设计与该产品匹配的空场景 brief（产品感知）。

    返回 {"scene_prompt_en", "scene_notes_cn"}；失败抛 RuntimeError，
    由调用方回退中性 _SCENE_BRIEF（不再使用旧硬编码"仙园派对"）。
    """
    from services import relay_image_service as RIS

    with open(product_image_path, "rb") as f:
        raw = f.read()
    small = RIS._shrink_for_analysis(raw)
    ch = RIS._analyze_channel()
    instruction = _SCENE_DESIGN_INSTRUCTION.format(
        name_part=f' (product name: "{product_name}")' if (product_name or "").strip() else "",
    )
    content: List[Dict[str, Any]] = [
        {"type": "text", "text": instruction},
        {"type": "image_url", "image_url": {"url": RIS._image_data_uri(small)}},
    ]
    text = RIS._post_chat(ch["base"], ch["key"], ch["model"], content,
                          timeout=120, label="场景设计", max_tokens=800)
    # 宽松解析：取首个 { 到末个 } 的 JSON 块（防模型加前后缀）
    s_, e_ = text.find("{"), text.rfind("}")
    if s_ < 0 or e_ <= s_:
        raise RuntimeError(f"场景设计返回非 JSON：{text[:120]}")
    try:
        data = json.loads(text[s_:e_ + 1])
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"场景设计 JSON 解析失败：{e}")
    brief = str(data.get("scene_prompt_en") or "").strip()
    if len(brief) < 30:
        raise RuntimeError("场景设计结果过短")
    return {
        "scene_prompt_en": brief,
        "scene_notes_cn": str(data.get("scene_notes_cn") or "").strip(),
    }


def _harmonize(draft_path: str, product_ref_path: Optional[str] = None) -> bytes:
    """Nano Banana 2 编辑融合：草稿 +（可选）商品原图 → 融合后图片字节。

    商品像素钉死不变，仅修正透视落地/接触阴影/光影统一，消除"立硬币"贴纸感。
    失败抛 RelayError/RuntimeError，由调用方回退草稿（质量不倒退）。
    """
    import io as _io
    from services import relay_image_service as RIS

    with open(draft_path, "rb") as f:
        draft = f.read()
    content: List[Dict[str, Any]] = [
        {"type": "text", "text": _HARMONIZE_INSTRUCTION},
        {"type": "image_url", "image_url": {"url": RIS._image_data_uri(draft)}},
    ]
    if product_ref_path and os.path.exists(product_ref_path):
        with open(product_ref_path, "rb") as f:
            ref = RIS._shrink_for_analysis(f.read())
        content.append({"type": "image_url", "image_url": {"url": RIS._image_data_uri(ref)}})
    text = RIS._call(content)
    return RIS.extract_image_bytes(text)


def _gen_background(task_id: str = "", scene_brief: str = "") -> str:
    """Qwen 生成无商品场景背景（front 插队），返回本地路径。

    scene_brief：产品感知场景设计文本（_design_scene 产出）；空则回退中性 brief。
    """
    import requests
    from services.ai_image_service import _build_workflow, _api

    s = get_settings()
    base = s.H3_BASE_URL.rstrip("/")
    auth = (s.H3_AUTH_USER, s.H3_AUTH_PASSWORD)
    session = requests.Session()
    from services.ai_image_service import _resolve_aplus_workflow
    wf_path = _resolve_aplus_workflow()
    if not wf_path:
        raise RuntimeError("A+ 工作流未就绪")
    # 生成场景不需要参考图图像条件：用一张纯色小图占位（工作流必需节点），
    # 且 encode_images=False 保证 497 不接商品图
    placeholder = Image.new("RGB", (512, 512), (245, 240, 235))
    buf = __import__("io").BytesIO()
    placeholder.save(buf, format="PNG")
    up = session.post(base + "/upload/image", auth=auth,
                      files={"image": ("scene_placeholder.png", buf.getvalue())},
                      data={"type": "input"}, timeout=60)
    up.raise_for_status()
    name = up.json()["name"]
    brief = (scene_brief or "").strip() or _SCENE_BRIEF
    wf = _build_workflow(
        prompt=brief, aspect_ratio="21:9", seed=424242,
        image_names=[name], filename_prefix="ASSETCOMP-bg",
        megapixels=1.0, workflow_path=wf_path,
        layout_contract=_SCENE_CONTRACT, encode_images=False,
    )
    resp = session.post(base + "/prompt", auth=auth,
                        json={"prompt": wf, "front": True}, timeout=30).json()
    pid = resp["prompt_id"]
    # 存到全局 + 本任务 meta：供插队端点按 task_id/pid 找回 workflow；
    # scene_final_prompt = 实际提交的产品感知 brief + 572 契约（静态部分），PE 运行时输出
    # 由 _wait_scene 捕获（569）后补 scene_enhanced_prompt —— 两级提示词与主链路口径一致
    scene_final = brief + ("\n\n" + _SCENE_CONTRACT if _SCENE_CONTRACT else "")
    with _lock:
        _scene_pids[pid] = time.time()
        if task_id:
            data = _load()
            t = data.get(task_id) or {}
            t["scene_pid"] = pid
            t["scene_brief"] = brief
            t["scene_final_prompt"] = scene_final
            data[task_id] = t
            _save(data)
    if task_id:
        # 状态机切换点：场景已提交 ComfyUI 队列 → 生成中（插队从此刻起有意义）
        _set(task_id, status="生成中", step="场景生成", progress=45)
        _db_update(task_id, status="生成中")
    return _wait_scene(task_id, pid)


def _fit_bg(bg: Image.Image, target=TARGET):
    bw, bh = bg.size
    tw, th = target
    scale = max(tw / bw, th / bh)
    nw, nh = int(bw * scale), int(bh * scale)
    r = bg.resize((nw, nh), Image.LANCZOS)
    left, top = (nw - tw) // 2, (nh - th) // 2
    return r.crop((left, top, left + tw, top + th)), {"orig": [bw, bh], "crop": [left, top]}


def _shadow(rgba: Image.Image, blur=16, offset=(2, 18), opacity=110):
    alpha = rgba.getchannel("A")
    sh = Image.new("RGBA", rgba.size, (60, 40, 30, 0))
    sh.putalpha(alpha.filter(ImageFilter.GaussianBlur(blur)).point(lambda x: int(x * opacity / 255)))
    can = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    can.alpha_composite(sh, offset)
    can.alpha_composite(rgba)
    return can


def _compose(assets: List[str], bg_path: str, out_path: str) -> Dict[str, Any]:
    bg = Image.open(bg_path).convert("RGBA")
    canvas, crop = _fit_bg(bg)
    # 逐件裁掉低 alpha 噪点边距（matting 光晕会骗过 getbbox）
    ims = []
    for p in assets:
        im = Image.open(p).convert("RGBA")
        m = im.getchannel("A").point(lambda x: 255 if x > 32 else 0)
        abox = m.getbbox()
        ims.append(im.crop(abox) if abox else im)
    n = len(ims)
    areas = sorted((im.size[0] * im.size[1] for im in ims), reverse=True)
    placed = []
    xs, ys = [], []

    def _put(im, cx, by, height, note=""):
        w0, h0 = im.size
        sc = height / h0
        im = im.resize((max(1, int(w0 * sc)), height), Image.LANCZOS)
        im = _shadow(im)
        w, h = im.size
        x = int(TARGET[0] * cx) - w // 2
        y = int(TARGET[1] * by) - h
        canvas.alpha_composite(im, (x, y))
        placed.append({"asset": note, "pos": [x, y], "size": [w, h]})
        xs.extend([x, x + w]); ys.extend([y, y + h])

    # 判定布局：最大件面积远超次大件（>3x）→ 主商品+配件两翼；否则均等商品横排
    main_acc = n >= 2 and areas[0] > areas[1] * 3
    if n == 1:
        _put(ims[0], 0.5, 0.90, 430, os.path.basename(assets[0]))
    elif main_acc:
        order = sorted(range(n), key=lambda i: ims[i].size[0] * ims[i].size[1], reverse=True)
        main_i = order[0]
        _put(ims[main_i], 0.5, 0.90, 430, os.path.basename(assets[main_i]))
        acc = [i for i in order[1:]]
        acc_h = 170
        left = acc[: (len(acc) + 1) // 2]
        right = acc[(len(acc) + 1) // 2 :]
        for group, lo, hi in ((left, 0.09, 0.35), (right, 0.65, 0.91)):
            for j, i in enumerate(group):
                cx = lo + (hi - lo) * (j / max(len(group) - 1, 1)) if len(group) > 1 else (lo + hi) / 2
                _put(ims[i], cx, 0.92, acc_h, os.path.basename(assets[i]))
    else:
        h = int(430 / max(n - 1, 1))
        for i, im in enumerate(ims):
            _put(im, (i + 1) / (n + 1), 0.90, h, os.path.basename(assets[i]))
    rgb = ImageEnhance.Color(canvas.convert("RGB")).enhance(1.03)
    rgb.save(out_path)
    bbox = [min(xs), min(ys), max(xs), max(ys)] if xs else None
    safe = {"left": 0.08 * TARGET[0], "right": 0.92 * TARGET[0],
            "top": 0.10 * TARGET[1], "bottom": 0.93 * TARGET[1]}
    return {
        "crop": crop, "placed": placed, "output_size": list(rgb.size),
        "subject_bbox": bbox, "layout": "main+accessories" if main_acc else ("single" if n == 1 else "equal-row"),
        "within_safe_zone": bool(bbox and bbox[0] >= safe["left"] and bbox[2] <= safe["right"]
                                 and bbox[1] >= safe["top"] and bbox[3] <= safe["bottom"]),
    }


def _db_update(task_id: str, *, status: Optional[str] = None,
               result_image: Optional[str] = None, error: Optional[str] = None) -> None:
    """把实验任务状态同步到 ai_image_tasks，使其混入右侧主任务列表。

    失败不影响主流程（实验任务状态仍以 JSON 文件为准）。
    """
    try:
        import pkgutil
        import importlib
        import models as _m
        for _mod in pkgutil.iter_modules(_m.__path__):
            importlib.import_module(f"models.{_mod.name}")
        from database.database import SessionLocal
        from models.ai_image_task import AIImageTask
        from datetime import datetime, timezone
        with _lock:
            meta = (_load().get(task_id) or {})
        db_id = meta.get("db_task_id")
        if not db_id:
            return
        db = SessionLocal()
        try:
            t = db.query(AIImageTask).filter(AIImageTask.id == db_id).first()
            if not t:
                return
            if status:
                t.status = status
            if status == "生成中" and not t.started_at:
                t.started_at = datetime.now(timezone.utc)
            if status == "已完成":
                t.finished_at = datetime.now(timezone.utc)
            # 可观测性：场景 ComfyUI 任务ID + 两级提示词落库（前端详情面板直接命中；
            # 失败任务也写 comfy_prompt_ids，便于按 pid 到 ComfyUI 排查）
            pid = str(meta.get("scene_pid") or "").strip()
            if pid:
                t.comfy_prompt_ids = json.dumps([pid], ensure_ascii=False)
            if result_image:
                item = {
                    "type": "aplus_advanced", "label": "真实素材合成", "seq": 0,
                    "status": "已完成", "url": result_image, "no_text": True,
                }
                if pid:
                    item["prompt_id"] = pid
                fp = str(meta.get("scene_final_prompt") or "").strip()
                ep = str(meta.get("scene_enhanced_prompt") or "").strip()
                if fp:
                    item["final_prompt"] = fp
                if ep:
                    item["enhanced_prompt"] = ep
                gs = meta.get("gen_seconds")
                if isinstance(gs, (int, float)) and float(gs) > 0:
                    item["gen_seconds"] = float(gs)
                t.result_images = json.dumps([item], ensure_ascii=False)
            if error:
                t.error_message = error[:900]
            db.commit()
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning(f"[资产合成] 同步主任务表失败: {str(e)[:200]}")


def _db_create(tenant_id: int, user_id: int, creator: str,
               title: str, product_name: str, images: List[str],
               asset_task_id: str = "") -> Optional[int]:
    """在 ai_image_tasks 建一条可出现在右侧列表的记录（provider=asset_compose 标识实验）。"""
    try:
        import pkgutil
        import importlib
        import models as _m
        for _mod in pkgutil.iter_modules(_m.__path__):
            importlib.import_module(f"models.{_mod.name}")
        from database.database import SessionLocal
        from models.ai_image_task import AIImageTask
        db = SessionLocal()
        try:
            t = AIImageTask(
                tenant_id=tenant_id, user_id=user_id, creator_name=creator,
                title=title, product_name=product_name, product_code=asset_task_id,
                status="排队中", provider="asset_compose",
                generation_types=json.dumps(["aplus_advanced"]),
                aspect_ratio="21:9", image_count=1,
                aplus_type="aplus_advanced", main_types=None,
                product_info="真实素材合成（实验）：商品像素来自原图",
                prompt="", images=json.dumps(images, ensure_ascii=False),
                result_images="[]",
            )
            db.add(t)
            db.commit()
            db.refresh(t)
            return int(t.id)
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning(f"[资产合成] 创建主任务记录失败: {str(e)[:200]}")
        return None


class TaskCancelled(RuntimeError):
    """用户取消任务（内部控制流：落到"已取消"终态，不作为失败展示）"""


def _check_cancel(task_id: str) -> None:
    """取消检查点：在耗时步骤之间调用，命中则中断线程落到已取消终态。"""
    with _lock:
        t = (_load().get(task_id) or {})
    if t.get("cancel_requested"):
        raise TaskCancelled("用户取消")


def cancel(task_id: str) -> Dict[str, Any]:
    """用户取消：置标志 + 立即落终态；场景已提交且仍在 ComfyUI 排队则一并移除。

    运行线程在下一个检查点感知标志后自然退出（不复活状态）。
    """
    with _lock:
        t = (_load().get(task_id) or {})
    if t.get("status") in ("已完成", "失败", "已取消"):
        raise RuntimeError("任务已结束，无法取消")
    with _lock:
        data = _load()
        tt = data.get(task_id) or {}
        tt["cancel_requested"] = True
        tt["status"] = "已取消"
        tt["step"] = "已取消"
        tt["preview_image"] = ""
        data[task_id] = tt
        _save(data)
    # 场景已提交 ComfyUI 且大概率还在排队 → 从队列移除（失败不影响终态）
    pid = str(t.get("scene_pid") or "").strip()
    if pid:
        try:
            import requests
            s = get_settings()
            base = s.H3_BASE_URL.rstrip("/")
            requests.post(base + "/queue",
                          auth=(s.H3_AUTH_USER, s.H3_AUTH_PASSWORD),
                          json={"delete": [pid]}, timeout=15)
        except Exception:  # noqa: BLE001
            pass
    _db_update(task_id, status="已取消", error="用户取消")
    return {"task_id": task_id, "action": "已取消"}


def _run(task_id: str, uploads: List[str], product_name: str) -> None:
    try:
        # 状态机：处理中（抠图/场景设计，未提交 ComfyUI，插队无意义）
        # → 生成中（scene_pid 已提交 ComfyUI，_gen_background 内切换）
        _db_update(task_id, status="处理中")
        _set(task_id, status="处理中", step="抠图", progress=20)
        os.makedirs(OUT_DIR, exist_ok=True)
        assets = []
        idx = 0
        for u in uploads:
            _check_cancel(task_id)
            dst = os.path.join(OUT_DIR, f"{task_id}_asset{idx}.png")
            _cutout(u, dst)
            rgba = Image.open(dst).convert("RGBA")
            blobs = _split_components(rgba, orig=Image.open(u).convert("RGB"))
            if len(blobs) == 1:
                assets.append(dst)
                idx += 1
            else:
                os.remove(dst)  # 一张抠出多件 → 拆成多个素材文件
                for b in blobs:
                    p = os.path.join(OUT_DIR, f"{task_id}_asset{idx}.png")
                    b.save(p)
                    assets.append(p)
                    idx += 1
        # 素材门禁：低清件/抠图残留件剔除并记录；全部剔除则任务失败（不硬排垃圾件）
        assets, rejected = _gate_assets(assets)
        if rejected:
            _set(task_id, rejected=rejected)
        if not assets:
            raise RuntimeError(
                f"素材质量不达标，已剔除全部拆件（{rejected[:3]}）；"
                f"请上传单件 ≥{ASSET_MIN_EDGE}px 的清晰商品图后重试"
            )
        # 产品感知场景设计（失败回退中性 brief，不阻断）
        _check_cancel(task_id)
        scene_brief = ""
        _set(task_id, step="场景设计", progress=40)
        try:
            designed = _design_scene(uploads[0], product_name)
            scene_brief = designed.get("scene_prompt_en") or ""
            _set(task_id, scene_design=designed)
        except Exception as e:  # noqa: BLE001
            _set(task_id, scene_design={"error": str(e)[:200]})
        _check_cancel(task_id)
        _set(task_id, step="场景生成", progress=45)
        bg = _gen_background(task_id, scene_brief)
        _finalize(task_id, assets, bg, product_ref=uploads[0])
    except TaskCancelled:
        _set(task_id, status="已取消", step="已取消", preview_image="")
        _db_update(task_id, status="已取消", error="用户取消")
    except Exception as e:  # noqa: BLE001
        _set(task_id, status="失败", error=str(e)[:400], step="失败")
        _db_update(task_id, status="失败", error=str(e)[:400])


def _finalize(task_id: str, assets: List[str], bg_path: str,
              product_ref: Optional[str] = None) -> None:
    """草稿合成 + 生成式融合 + 落库 + 拷静态：_run / recover / resume 共用。

    融合（Nano Banana 2 编辑：商品像素钉死，仅修透视落地/接触阴影/光影统一）
    失败或关闭时回退程序合成草稿——质量永不倒退。草稿另存 {task_id}_draft.png。
    """
    _set(task_id, step="合成排版", progress=80)
    _check_cancel(task_id)
    out = os.path.join(OUT_DIR, f"{task_id}_result.png")
    report = _compose(assets, bg_path, out)
    # 草稿留存：融合失败可回看，也便于人工对比融合前后
    draft_path = os.path.join(OUT_DIR, f"{task_id}_draft.png")
    with open(out, "rb") as src, open(draft_path, "wb") as dst:
        dst.write(src.read())
    draft_url = f"/api/ai-image/asset-compose/media/{task_id}_draft.png"
    report["draft_url"] = draft_url
    # 草稿即预览：融合进行中详情/卡片可见中间产物
    _set(task_id, preview_image=draft_url)
    # 生成式融合：消除"贴纸感/立硬币"，融合失败自动回退草稿
    harmonized = False
    harm_seconds = 0.0
    _check_cancel(task_id)
    if getattr(get_settings(), "IMAGE_ASSET_HARMONIZE", True):
        try:
            _set(task_id, step="生成式融合", progress=90)
            t0 = time.perf_counter()
            data = _harmonize(out, product_ref)
            harm_seconds = round(time.perf_counter() - t0, 2)
            im = Image.open(__import__("io").BytesIO(data)).convert("RGB")
            im.save(out)
            harmonized = True
        except TaskCancelled:
            raise
        except Exception as e:  # noqa: BLE001
            report["harmonize_error"] = str(e)[:200]
    report["harmonized"] = harmonized
    # 耗时口径（对齐主链路 gen_seconds：ComfyUI 实际执行 + 融合调用，不含排队/抠图/设计）
    with _lock:
        meta = (_load().get(task_id) or {})
    scene_seconds = float(meta.get("scene_gen_seconds") or 0)
    gen_seconds = round(scene_seconds + harm_seconds, 2) if (scene_seconds or harm_seconds) else None
    if gen_seconds:
        report["gen_seconds"] = gen_seconds
    static_dir = os.path.join(ROOT, "static", "asset-compose")
    os.makedirs(static_dir, exist_ok=True)
    with open(out, "rb") as src, open(os.path.join(static_dir, f"{task_id}.png"), "wb") as dst:
        dst.write(src.read())
    with open(draft_path, "rb") as src, open(os.path.join(static_dir, f"{task_id}_draft.png"), "wb") as dst:
        dst.write(src.read())
    result_url = f"/api/ai-image/asset-compose/media/{task_id}.png"
    pn = meta.get("product_name") or ""
    rejected = meta.get("rejected") or []
    if rejected:
        report["rejected"] = rejected
    note = (
        "场景按商品定制（视觉模型设计）+ 程序草稿 + Nano Banana 2 编辑融合；商品像素来自原图。"
        if harmonized else
        "融合失败，显示程序合成草稿（商品像素来自原图，场景按商品定制）。"
    )
    _set(task_id, status="已完成", progress=100, step="完成",
         result_image=result_url, report=report, product_name=pn, note=note,
         preview_image="", gen_seconds=gen_seconds)
    _db_update(task_id, status="已完成", result_image=result_url)


def _fetch_done_scene(session, base, auth) -> Optional[str]:
    """从 ComfyUI /history 找一张已生成但未取回的 ASSETCOMP 场景图，存本地返回路径。"""
    h = session.get(base + "/history", auth=auth, timeout=60).json()
    for pid, entry in h.items():
        for nid, out in (entry.get("outputs") or {}).items():
            for im in out.get("images", []):
                fn = im.get("filename", "")
                if "ASSETCOMP" in fn.upper():
                    r = session.get(base + "/view", auth=auth, params=im, timeout=120)
                    p = os.path.join(OUT_DIR, "scene_recovered.png")
                    open(p, "wb").write(r.content)
                    return p
    return None


def _collect_assets(task_id: str) -> List[str]:
    assets = []
    i = 0
    while True:
        p = os.path.join(OUT_DIR, f"{task_id}_asset{i}.png")
        if not os.path.exists(p):
            break
        assets.append(p)
        i += 1
    return assets


def _resume_run(task_id: str, assets: List[str], uploads: List[str]) -> None:
    """重启后接续线程：缺素材则重抠，场景 pid 存活则续轮询，丢失则重新提交。"""
    try:
        if not assets:
            idx = 0
            for u in uploads:
                dst = os.path.join(OUT_DIR, f"{task_id}_asset{idx}.png")
                _cutout(u, dst)
                blobs = _split_components(Image.open(dst).convert("RGBA"),
                                          orig=Image.open(u).convert("RGB"))
                os.remove(dst)
                for b in blobs:
                    p = os.path.join(OUT_DIR, f"{task_id}_asset{idx}.png")
                    b.save(p)
                    assets.append(p)
                    idx += 1
        assets, rejected = _gate_assets(assets)
        if rejected:
            _set(task_id, rejected=rejected)
        if not assets:
            raise RuntimeError(
                f"素材质量不达标，已剔除全部拆件（{rejected[:3]}）；"
                f"请上传单件 ≥{ASSET_MIN_EDGE}px 的清晰商品图后重试"
            )
        _db_update(task_id, status="生成中")
        _set(task_id, status="生成中", step="场景生成", progress=45, error="")
        with _lock:
            pid = ((_load().get(task_id) or {}).get("scene_pid") or "")
        bg = None
        if pid:
            try:
                bg = _wait_scene(task_id, pid)
            except TaskCancelled:
                raise
            except Exception:
                bg = None  # pid 已丢失/完成但无输出 → 重新提交场景生成
        if not bg:
            bg = _gen_background(task_id)
        _finalize(task_id, assets, bg, product_ref=uploads[0] if uploads else None)
    except TaskCancelled:
        _set(task_id, status="已取消", step="已取消", preview_image="")
        _db_update(task_id, status="已取消", error="用户取消")
    except Exception as e:  # noqa: BLE001
        _set(task_id, status="失败", error=str(e)[:400], step="失败")
        _db_update(task_id, status="失败", error=str(e)[:400])


def resume(task_id: str) -> Optional[Dict[str, Any]]:
    """后端重启后自动接续非终态任务：不判失败，ComfyUI 场景仍活着就继续等。"""
    with _lock:
        t = dict(_load().get(task_id) or {})
    if not t or t.get("status") in ("已完成", "失败", "已取消"):
        return None
    assets = _collect_assets(task_id)
    uploads = sorted(glob.glob(os.path.join(OUT_DIR, f"{task_id}_upload*.png")))
    if not assets and not uploads:
        return None
    th = threading.Thread(target=_resume_run, args=(task_id, assets, uploads), daemon=True)
    th.start()
    return {"task_id": task_id, "action": "resumed"}


def resume_by_db_id(db_id: int) -> Optional[Dict[str, Any]]:
    with _lock:
        data = _load()
    for tid, t in data.items():
        if t.get("db_task_id") == db_id:
            return resume(tid)
    return None


def mark_legacy_failed(db_id: int) -> Optional[Dict[str, Any]]:
    """链路退役：遗留非终态实验任务不再接续，标记失败并提示使用新入口。"""
    with _lock:
        data = _load()
    for tid, t in data.items():
        if t.get("db_task_id") != db_id:
            continue
        if t.get("status") in ("已完成", "失败", "已取消"):
            return None
        msg = ("素材合成链路已升级为 AI 分析生图（结构化板块提示词 + ComfyUI），"
               "此任务不再执行，请使用新入口重新提交")
        _set(tid, status="失败", step="链路已升级", error=msg, preview_image="")
        _db_update(tid, status="失败", error=msg)
        return {"task_id": tid, "action": "标记链路升级"}
    return None


def get_stage_by_db_id(db_id: int) -> Optional[Dict[str, Any]]:
    """主列表序列化用：按 db_task_id 取实验任务的进行中元信息。

    返回 {stage, progress, preview_image, status}；无对应实验任务返回 None。
    """
    with _lock:
        data = _load()
    for t in data.values():
        if t.get("db_task_id") == db_id:
            return {
                "stage": str(t.get("step") or ""),
                "progress": t.get("progress"),
                "preview_image": str(t.get("preview_image") or ""),
                "status": str(t.get("status") or ""),
            }
    return None


def recover(task_id: str) -> Dict[str, Any]:
    """找回中断的任务：取回 ComfyUI 已生成的场景图（或复用现成的），重新合成。

    适用于"后端线程被重启中断，但 ComfyUI 场景图已生成"的任务。
    """
    with _lock:
        t = (_load().get(task_id) or {})
    if t.get("status") == "已完成":
        raise RuntimeError("任务已完成，无需找回")
    # 收集该任务已有的抠图素材
    assets = _collect_assets(task_id)
    if not assets:
        raise RuntimeError("该任务没有已抠好的商品素材，无法找回，请重新提交")
    assets, rejected = _gate_assets(assets)
    if rejected:
        _set(task_id, rejected=rejected)
    if not assets:
        raise RuntimeError("已有素材全部未通过质量门禁（低清/背景残留），请重新提交清晰商品图")

    s = get_settings()
    base = s.H3_BASE_URL.rstrip("/")
    auth = (s.H3_AUTH_USER, s.H3_AUTH_PASSWORD)
    import requests as _rq
    session = _rq.Session()
    bg = None
    # 优先取该任务自己 scene_pid 的 history
    pid = t.get("scene_pid") or ""
    if pid:
        try:
            h = session.get(base + "/history/" + pid, auth=auth, timeout=30).json()
            for nid, out in (h.get(pid, {}).get("outputs") or {}).items():
                for im in out.get("images", []):
                    r = session.get(base + "/view", auth=auth, params=im, timeout=120)
                    bg = os.path.join(OUT_DIR, f"{task_id}_scene.png")
                    open(bg, "wb").write(r.content)
                    break
                if bg:
                    break
        except Exception:
            pass
    # 回退：扫描 ComfyUI 全局 history 里任何一张已完成的 ASSETCOMP 场景图
    if not bg:
        bg = _fetch_done_scene(session, base, auth)
    if not bg:
        raise RuntimeError("ComfyUI 中没有已生成的场景图，请重新提交（场景仍在排队）")

    _set(task_id, status="生成中", step="找回场景并合成", progress=85)
    _db_update(task_id, status="生成中")
    uploads = sorted(glob.glob(os.path.join(OUT_DIR, f"{task_id}_upload*.png")))
    _finalize(task_id, assets, bg, product_ref=uploads[0] if uploads else None)
    return {"task_id": task_id, "action": "recovered", "scene_source": os.path.basename(bg)}


def prioritize(task_id: str) -> Dict[str, Any]:
    """把实验任务的场景生成子项插队到 ComfyUI 队首。

    复用主链路插队的核心方法：从 /queue 的 pending 条目取回完整 workflow
    （排队中的子项不在 /history），delete 旧条目后 front:true 重提交，再更新 scene_pid。
    """
    with _lock:
        t = (_load().get(task_id) or {})
    pid = t.get("scene_pid")
    if not pid:
        raise RuntimeError("该任务尚未提交场景生成，或已重启丢失任务上下文")
    if t.get("status") in ("已完成", "失败"):
        raise RuntimeError("任务已结束，无需插队")

    import requests
    s = get_settings()
    base = s.H3_BASE_URL.rstrip("/")
    auth = (s.H3_AUTH_USER, s.H3_AUTH_PASSWORD)
    session = requests.Session()
    try:
        q = session.get(base + "/queue", auth=auth, timeout=20).json()
    except Exception as e:
        raise RuntimeError(f"查询 ComfyUI 队列失败: {str(e)[:150]}")

    workflow = None
    in_queue = False
    for entry in (q.get("queue_pending") or []):
        if (isinstance(entry, (list, tuple)) and len(entry) > 2
                and entry[1] == pid and isinstance(entry[2], dict) and entry[2]):
            workflow = entry[2]
            in_queue = True
            break
    if not workflow:
        # 已执行过的回退 history
        try:
            h = session.get(base + "/history/" + pid, auth=auth, timeout=20).json()
            pf = (h.get(pid) or {}).get("prompt") or []
            if len(pf) > 2 and isinstance(pf[2], dict):
                workflow = pf[2]
        except Exception:
            pass
    if not workflow:
        # 最后兜底：用当前工作流模板重建（seed/brief 固定，等价原任务）
        from services.ai_image_service import _build_workflow, _resolve_aplus_workflow
        placeholder = __import__("io").BytesIO()
        Image.new("RGB", (512, 512), (245, 240, 235)).save(placeholder, "PNG")
        up = session.post(base + "/upload/image", auth=auth,
                          files={"image": ("ph.png", placeholder.getvalue())},
                          data={"type": "input"}, timeout=60)
        up.raise_for_status()
        workflow = _build_workflow(
            prompt=(t.get("scene_brief") or _SCENE_BRIEF), aspect_ratio="21:9", seed=424242,
            image_names=[up.json()["name"]], filename_prefix="ASSETCOMP-bg",
            megapixels=1.0, workflow_path=_resolve_aplus_workflow(),
            layout_contract=_SCENE_CONTRACT, encode_images=False,
        )
    if in_queue:
        try:
            session.post(base + "/queue", auth=auth, json={"delete": [pid]}, timeout=20)
        except Exception:
            pass
    resp = session.post(base + "/prompt", auth=auth,
                        json={"prompt": workflow, "front": True}, timeout=30).json()
    new_pid = resp["prompt_id"]
    with _lock:
        data = _load()
        tt = data.get(task_id) or {}
        tt["scene_pid"] = new_pid
        data[task_id] = tt
        _save(data)
    _scene_pids[new_pid] = time.time()
    return {"task_id": task_id, "old_pid": pid, "new_pid": new_pid, "action": "插队到队首"}


def submit(uploads: List[tuple], product_name: str = "", *,
           tenant_id: int = 1, user_id: int = 0, creator: str = "") -> Dict[str, Any]:
    """uploads: [(filename, bytes), ...]"""
    task_id = uuid.uuid4().hex[:12]
    os.makedirs(OUT_DIR, exist_ok=True)
    paths = []
    ref_urls = []
    static_dir = os.path.join(ROOT, "static", "asset-compose")
    for i, (name, data) in enumerate(uploads):
        p = os.path.join(OUT_DIR, f"{task_id}_upload{i}.png")
        Image.open(__import__("io").BytesIO(data)).convert("RGB").save(p)
        paths.append(p)
        # 参考图拷到静态目录并落库，右侧任务卡才能显示「参考图缩略」
        try:
            os.makedirs(static_dir, exist_ok=True)
            shutil.copyfile(p, os.path.join(static_dir, f"{task_id}_ref{i}.png"))
            ref_urls.append(f"/api/ai-image/asset-compose/media/{task_id}_ref{i}.png")
        except Exception:
            ref_urls.append("")
    # 建主任务表记录，使实验任务出现在右侧 A+ 列表
    db_id = _db_create(tenant_id, user_id, creator,
                       title=f"【素材合成】{product_name or '真实素材合成'}",
                       product_name=product_name, images=ref_urls, asset_task_id=task_id)
    _set(task_id, status="排队中", progress=0, step="排队",
         product_name=product_name, created_at=time.time(), uploads=len(paths),
         db_task_id=db_id)
    th = threading.Thread(target=_run, args=(task_id, paths, product_name), daemon=True)
    th.start()
    return {"task_id": task_id, "status": "排队中", "db_task_id": db_id}
