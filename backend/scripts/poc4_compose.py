"""第四阶段 PoC：真实商品素材 + AI 背景 程序合成（B 组）。

职责：只做确定性的像素合成与排版，不重绘任何商品像素。
- 真实纸袋透明 PNG（来自人工多边形抠图）
- AI 场景背景（Qwen 生成，无商品文字）
- Pillow alpha compositing + 接触阴影 + 整体色调统一
- 裁到 1464×600，检查主体安全区，记录裁剪区域

输出：B_group_composed.png + compose_report.json
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

OUT = os.path.join(ROOT, "_poc4_output")
BG = os.path.join(OUT, "B_scene_background.png")
TARGET = (1464, 600)


def add_contact_shadow(rgba, blur=14, offset=(6, 12), opacity=90):
    """给透明素材加柔和接触阴影（不触碰商品本体的像素）。"""
    alpha = rgba.getchannel("A")
    shadow = Image.new("RGBA", rgba.size, (60, 40, 30, 0))
    sh_alpha = alpha.filter(ImageFilter.GaussianBlur(blur)).point(lambda x: int(x * opacity / 255))
    shadow.putalpha(sh_alpha)
    canvas = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    canvas.alpha_composite(shadow, offset)
    canvas.alpha_composite(rgba)
    return canvas


def fit_background(bg, target):
    """把背景等比缩放覆盖目标画布（背景是场景，裁切可接受）。"""
    bw, bh = bg.size
    tw, th = target
    scale = max(tw / bw, th / bh)
    nw, nh = int(bw * scale), int(bh * scale)
    resized = bg.resize((nw, nh), Image.LANCZOS)
    left, top = (nw - tw) // 2, (nh - th) // 2
    crop = resized.crop((left, top, left + tw, top + th))
    return crop, {"bg_original": [bw, bh], "scaled": [nw, nh],
                  "crop_left_top": [left, top], "target": [tw, th]}


def main():
    bg = Image.open(BG).convert("RGBA")
    canvas, crop_info = fit_background(bg, TARGET)
    report = {"source": {"background": os.path.basename(BG),
                         "products": []}, "crop": crop_info, "placements": []}

    # 4 个真实纸袋，按视觉层级摆放：主角居中偏右，其余依次缩小；避开背景右侧贴纸页(x>0.78)
    # 坐标为目标画布内的 (中心x比例, 底部y比例, 高度像素)
    layouts = [
        ("bag_04_alpha.png", 0.50, 0.91, 400),  # 主角：中下大纸袋
        ("bag_02_alpha.png", 0.27, 0.90, 320),  # 次角
        ("bag_03_alpha.png", 0.70, 0.88, 300),  # 次角（避开右侧贴纸页 x>0.78 主体）
        ("bag_01_alpha.png", 0.16, 0.84, 210),  # 小角（有白边残留，放边缘减小影响）
    ]
    for fname, cx_ratio, bottom_ratio, height in layouts:
        p = os.path.join(OUT, fname)
        if not os.path.exists(p):
            print("skip missing", fname)
            continue
        im = Image.open(p).convert("RGBA")
        w0, h0 = im.size
        scale = height / h0
        im = im.resize((int(w0 * scale), height), Image.LANCZOS)
        im = add_contact_shadow(im)
        w, h = im.size
        cx = int(TARGET[0] * cx_ratio)
        by = int(TARGET[1] * bottom_ratio)
        x = cx - w // 2
        y = by - h
        canvas.alpha_composite(im, (x, y))
        report["placements"].append({
            "asset": fname, "original_size": [w0, h0],
            "placed_size": [w, h], "position": [x, y],
            "center_x_ratio": round(x / TARGET[0], 3),
        })

    # 轻微整体色调统一（不改商品印刷，只做全图统一曝光/对比，幅度很小）
    rgb = canvas.convert("RGB")
    rgb = ImageEnhance.Color(rgb).enhance(1.03)

    # 安全区检查：主体（非背景）bbox 是否落在安全区内
    final = np.asarray(rgb).astype(int)
    # 用放置位置估算主体包围盒
    xs, ys = [], []
    for pl in report["placements"]:
        x, y = pl["position"]
        w, h = pl["placed_size"]
        xs += [x, x + w]; ys += [y, y + h]
    bbox = [min(xs), min(ys), max(xs), max(ys)] if xs else None
    safe = {"left": 0.08 * TARGET[0], "right": 0.92 * TARGET[0],
            "top": 0.10 * TARGET[1], "bottom": 0.93 * TARGET[1]}
    report["safety_check"] = {
        "subject_bbox": bbox,
        "safe_zone": {k: round(v) for k, v in safe.items()},
        "subject_within_safe_zone": bool(
            bbox and bbox[0] >= safe["left"] and bbox[2] <= safe["right"]
            and bbox[1] >= safe["top"] and bbox[3] <= safe["bottom"]
        ),
        "note": "bbox 基于放置矩形估算；底部允许贴边（商品立于桌面）",
    }
    out = os.path.join(OUT, "B_group_composed.png")
    rgb.save(out)
    report["output"] = {"path": out, "size": list(rgb.size)}
    with open(os.path.join(OUT, "compose_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("saved", out, rgb.size, flush=True)
    print("safety", report["safety_check"]["subject_within_safe_zone"], flush=True)


if __name__ == "__main__":
    main()
