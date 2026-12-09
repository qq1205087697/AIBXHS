"""第四阶段 PoC：真实商品素材抠图（不依赖 rembg 模型下载）。

策略：在人工标注的 bbox 内，从四边 flood-fill 近白/近金背景；
纸袋内部的浅色区域被花卉边框包围，不与边界连通，因此被保留 ——
解决"白色阈值误删浅粉翅膀/浅色花卉"的问题。

输出：每个纸袋的透明 PNG + 边缘检查图 + manifest 回填。
"""
import json
import os
import sys
from collections import deque

import numpy as np
from PIL import Image, ImageFilter

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

OUT = os.path.join(ROOT, "_poc4_output")
MANIFEST = os.path.join(OUT, "商品资产清单.json")
REF = os.path.join(ROOT, "_task129_ref.jpg")

# 背景判定：近白 或 极浅的金/粉亮片底（高亮度 + 低饱和）
# 注意：浅粉翅膀饱和度中等，不会被判为背景（除非与边界连通且极浅）
def _is_bg(rgb):
    r, g, b = [int(x) for x in rgb]
    mx, mn = max(r, g, b), min(r, g, b)
    if mx > 248 and (mx - mn) < 18:      # 近白
        return True
    if mx > 240 and (mx - mn) < 32 and b > 225:  # 极浅粉/金亮片底
        return True
    return False


def flood_cut(img, bbox, margin=2):
    """在 bbox 内从边界 flood-fill 背景，返回 RGBA（背景透明）。"""
    x1, y1, x2, y2 = bbox
    crop = img.crop((x1, y1, x2, y2)).convert("RGB")
    a = np.asarray(crop).astype(np.uint8)
    h, w = a.shape[:2]
    bg = np.zeros((h, w), dtype=bool)
    # 计算背景候选
    flat = a.reshape(-1, 3)
    cand = np.array([_is_bg(p) for p in flat], dtype=bool).reshape(h, w)
    # 从四边 BFS，只标记与边界连通的背景
    q = deque()
    for x in range(w):
        for y in (0, h - 1):
            if cand[y, x]:
                q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if cand[y, x]:
                q.append((y, x))
    while q:
        y, x = q.popleft()
        if bg[y, x]:
            continue
        bg[y, x] = True
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and cand[ny, nx] and not bg[ny, nx]:
                q.append((ny, nx))
    # 生成 alpha：背景 0，边缘羽化
    alpha = np.where(bg, 0, 255).astype(np.uint8)
    alpha_img = Image.fromarray(alpha, "L").filter(ImageFilter.GaussianBlur(0.8))
    rgba = Image.merge("RGBA", (*crop.split(), alpha_img))
    return rgba, int(bg.mean() * 100)


def main():
    man = json.load(open(MANIFEST, encoding="utf-8"))
    img = Image.open(REF)
    products = [a for a in man["assets"] if a["asset_type"] == "product_body"]
    for a in products:
        rgba, bg_pct = flood_cut(img, a["bbox"])
        name = a["asset_id"]
        p = os.path.join(OUT, f"{name}_alpha.png")
        rgba.save(p)
        a["alpha_asset"] = os.path.basename(p)
        a["verification_status"] = "cutout_done_pending_review"
        print(f"{name}: removed_bg={bg_pct}% -> {p}", flush=True)
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=2)
    print("manifest updated", flush=True)


if __name__ == "__main__":
    main()
