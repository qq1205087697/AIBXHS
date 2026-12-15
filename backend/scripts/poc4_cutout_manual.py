"""第四阶段 PoC：人工多边形蒙版抠图（任务书允许人工修正 PoC 素材）。

flood-fill 会把白色袋身当成背景挖空；这里用人工标注的纸袋四边形轮廓做蒙版，
保留袋身（即使它是白色），只透明袋外背景。浅粉翅膀/花卉在轮廓内部，自动保留。

每个 polygon 为 bbox 内的相对坐标（0~1），按纸袋四角顺时针标注。
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

OUT = os.path.join(ROOT, "_poc4_output")
MANIFEST = os.path.join(OUT, "商品资产清单.json")
REF = os.path.join(ROOT, "_task129_ref.jpg")

# 纸袋四边形在 bbox 内的相对坐标（目测四角，顺时针）
# bag_01/02/03/04 分别对应参考图左上/右上/左下/中下
POLYGONS = {
    "bag_01": [(0.10, 0.00), (0.92, 0.00), (0.90, 0.78), (0.14, 0.80)],
    "bag_02": [(0.08, 0.00), (0.92, 0.00), (0.90, 0.82), (0.10, 0.85)],
    "bag_03": [(0.02, 0.02), (0.88, 0.00), (0.90, 0.96), (0.05, 0.98)],
    "bag_04": [(0.02, 0.00), (0.94, 0.00), (0.96, 0.97), (0.03, 0.98)],
}


def cut_with_polygon(img, bbox, rel_poly, feather=1.2):
    x1, y1, x2, y2 = bbox
    crop = img.crop((x1, y1, x2, y2)).convert("RGB")
    w, h = crop.size
    poly = [(int(px * w), int(py * h)) for px, py in rel_poly]
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.polygon(poly, fill=255)
    # 轻微羽化边缘（真实纸袋边缘本就略软）
    mask = mask.filter(ImageFilter.GaussianBlur(feather))
    rgba = Image.merge("RGBA", (*crop.split(), mask))
    return rgba


def main():
    man = json.load(open(MANIFEST, encoding="utf-8"))
    img = Image.open(REF)
    for a in man["assets"]:
        if a["asset_type"] != "product_body":
            continue
        name = a["asset_id"]
        rgba = cut_with_polygon(img, a["bbox"], POLYGONS[name])
        p = os.path.join(OUT, f"{name}_alpha.png")
        rgba.save(p)
        a["alpha_asset"] = os.path.basename(p)
        a["verification_status"] = "manual_polygon_cutout_done"
        a["cutout_method"] = "manual_polygon"
        print(f"{name} -> {p} ({rgba.size})", flush=True)
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=2)
    print("manifest updated", flush=True)


if __name__ == "__main__":
    main()
