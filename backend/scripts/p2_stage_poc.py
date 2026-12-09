# -*- coding: utf-8 -*-
"""第二阶段 PoC：视觉生成与页面排版解耦对照实验（任务书 §七）。

A 组：复用 P5 的 pet-append 3 张（现有「整页生成」方案代表，含 Art Direction + 版式契约）。
B 组：解耦方案——
  ① 素材独立生成：append 工作流 + 572 仅商品硬约束（无任何版式文本），
     571 = 商品事实 + Art Direction + 素材级摄影指令（3:2 @1MP）；
  ② 程序合成器：按 zones 把素材 cover 裁剪放入图区，文案区程序绘制
     （取素材主色调浅化，与 A 组 no_text 的干净文案区同构）。

用途：架构可行性对照，非严格受控实验。生产链路零改动。
输出：docs/audits/poc_stage2/（A/B 成品、B 组素材、meta、盲评材料）
用法：python backend/scripts/p2_stage_poc.py [--seeds 1001,2002,3003]
可续跑：已落盘的 combo 自动跳过。
"""
import argparse
import io
import json
import os
import random
import shutil
import sys
import time

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

from PIL import Image  # noqa: E402

from services.ai_image_service import (  # noqa: E402
    _api,
    _build_prompt,
    _download_image,
    _extract_output_file,
    _product_hard_constraints,
    _render_art_direction,
    resolve_art_direction,
)

OUT = os.path.join(ROOT, "docs", "audits", "poc_stage2")
P5_RESULTS = os.path.join(ROOT, "docs", "audits", "ab_results")

PRODUCT = {
    "name": "冬季宠物保暖连帽斗篷",
    "info": "冬季宠物保暖连帽斗篷：浅蓝绒面，帽顶黄色小尖角，白色绒毛滚边，正面黄色五角星贴布绣",
    "img": "https://cdn.bxhsrpa.com/uploads/ai-image/sha256-03b7b54622eb0c115a1734fa6a5f8972.jpg",
}
# 与 P5 完全同构的分区（左 40% 文案区无文字 + 右 60% 商品场景区）
ZONES = [{"x": 0, "y": 0, "w": 0.4, "h": 1, "t": "txt"},
         {"x": 0.4, "y": 0, "w": 0.6, "h": 1, "t": "img"}]
CANVAS = (1568, 672)
A_COMBO_MAP = {1001: "pet-s1001-append", 2002: "pet-s2002-append", 3003: "pet-s3003-append"}

MATERIAL_SHOT = (
    "商业级商品场景摄影：画面中的唯一主角是该商品，置于与其用途匹配的真实使用场景，"
    "商品占画面 55%~75%，特写到中景距离，主体清晰锐利，浅景深背景柔和虚化，"
    "专业影棚级布光（主光+轮廓光），色彩干净高级，细节质感真实。"
    "全幅画面为一个连续场景：无文字、无分栏、无留白分区、无边框。"
)


def build_material_prompt() -> str:
    """B 组素材 571：商品事实 + Art Direction + 素材级摄影指令（无任何版式文本）。"""
    base = _build_prompt("aplus_advanced", PRODUCT["info"], "", "", no_text=True)
    art = _render_art_direction(
        resolve_art_direction(PRODUCT["name"], PRODUCT["info"], None, 0)
    )
    parts = [base]
    if art:
        parts.append(art)
    parts.append(MATERIAL_SHOT)
    return "\n\n".join(p for p in parts if p)


def build_material_workflow(prompt: str, seed: int, img_name: str) -> dict:
    """append 工作流 + 572 仅商品硬约束（事实保护与版式彻底解耦）。"""
    contract = _product_hard_constraints(PRODUCT["name"], None)
    wf_path = os.path.join(BACKEND, "workflows", "qwen_image_workflow_aplus_append.json")
    return _build_wf(prompt, seed, img_name, wf_path, contract)


def _build_wf(prompt, seed, img_name, wf_path, contract):
    from services.ai_image_service import _build_workflow
    return _build_workflow(
        prompt=prompt, aspect_ratio="3:2", seed=seed,
        image_names=[img_name], filename_prefix="POC2-B",
        megapixels=1.0, workflow_path=wf_path, layout_contract=contract,
        encode_images=True,
    )


# ---------- 程序合成器（模式 B 核心：zones → 像素） ----------

def _dominant_color(img: Image.Image) -> tuple:
    """素材缩略采样平均色（用于文案区背景，保证与商品画面协调）。"""
    small = img.convert("RGB").resize((24, 24))
    px = list(small.getdata())
    n = len(px)
    r = sum(p[0] for p in px) // n
    g = sum(p[1] for p in px) // n
    b = sum(p[2] for p in px) // n
    return (r, g, b)


def _cover_crop(img: Image.Image, w: int, h: int) -> Image.Image:
    """按目标宽高比居中裁剪 + 缩放（cover 语义）。"""
    src_ratio = img.width / img.height
    dst_ratio = w / h
    if src_ratio > dst_ratio:  # 源更宽 → 裁宽
        cw = int(img.height * dst_ratio)
        x0 = (img.width - cw) // 2
        box = (x0, 0, x0 + cw, img.height)
    else:  # 源更高 → 裁高
        ch = int(img.width / dst_ratio)
        y0 = (img.height - ch) // 2
        box = (0, y0, img.width, y0 + ch)
    return img.crop(box).resize((w, h), Image.LANCZOS)


def compose(material_bytes: bytes, zones: list, canvas: tuple) -> Image.Image:
    """按 zones 程序合成：txt 区程序绘制背景，img 区素材 cover 填充。

    像素级保证：分区位置/比例/留白完全由 zones 决定，与模型无关。
    """
    W, H = canvas
    out = Image.new("RGB", canvas)
    mat = Image.open(io.BytesIO(material_bytes)).convert("RGB")
    base = _dominant_color(mat)
    for z in zones:
        x0, y0 = int(z["x"] * W), int(z["y"] * H)
        w, h = int(z["w"] * W), int(z["h"] * H)
        if z.get("t") == "img":
            out.paste(_cover_crop(mat, w, h), (x0, y0))
        else:
            # 文案区：主色调 mix 白 78% 的浅色底 + 向图区方向 10% 明度渐变（与素材协调，
            # 与 A 组 no_text 的干净文案区同构——A 组左区同样是模型画的浅色无字区）
            light = tuple(int(c + (255 - c) * 0.78) for c in base)
            # 横向条带近似渐变（每 4px 一条，肉眼平滑）
            for col in range(0, w, 4):
                t = col / max(1, w - 1)
                shade = tuple(max(0, int(c * (1 - 0.10 * t))) for c in light)
                band = Image.new("RGB", (min(4, w - col), h), shade)
                out.paste(band, (x0 + col, y0))
    return out


# ---------- 主流程 ----------

def wait_done(pid: str, timeout_s: int = 3600) -> dict | None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            hist = _api("GET", f"/history/{pid}", timeout=20).json()
        except Exception:
            hist = {}
        if pid in hist:
            return hist[pid]
        time.sleep(10)
    return None


def gen_ts(entry: dict) -> float | None:
    ts = {}
    for m in (entry.get("status") or {}).get("messages") or []:
        if isinstance(m, (list, tuple)) and len(m) >= 2 and isinstance(m[1], dict):
            ts[m[0]] = m[1].get("timestamp")
    if ts.get("execution_start") and ts.get("execution_success"):
        return round((ts["execution_success"] - ts["execution_start"]) / 1000.0, 2)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="1001,2002,3003")
    args = ap.parse_args()
    seeds = [int(x) for x in args.seeds.split(",") if x.strip()]

    os.makedirs(OUT, exist_ok=True)
    prompt_571 = build_material_prompt()
    print(f"B 组素材 571 长度: {len(prompt_571)} 字符（A 组整页 571 为 1288+264）")

    ref_cache = {}
    for seed in seeds:
        # ---- A 组：复用 P5 整页生成产物（零重复生成） ----
        a_combo = A_COMBO_MAP[seed]
        a_src = os.path.join(P5_RESULTS, f"{a_combo}.jpg")
        a_meta_src = os.path.join(P5_RESULTS, f"{a_combo}.json")
        a_dst = os.path.join(OUT, f"A-{seed}.jpg")
        if os.path.exists(a_src) and not os.path.exists(a_dst):
            shutil.copy2(a_src, a_dst)
            a_meta = json.load(open(a_meta_src, encoding="utf-8"))
            a_meta_out = {
                "group": "A", "seed": seed, "mode": "整页生成（P5 pet-append 复用）",
                "gen_seconds": a_meta.get("gen_seconds"), "size": a_meta.get("size"),
                "prompt_571": a_meta.get("prompt_571"), "pe_output": a_meta.get("pe_output"),
                "contract": a_meta.get("contract"), "prompt_id": a_meta.get("prompt_id"),
            }
            with open(os.path.join(OUT, f"A-{seed}.json"), "w", encoding="utf-8") as f:
                json.dump(a_meta_out, f, ensure_ascii=False, indent=2)
            print(f"[A] {seed} ← {a_combo} 复用完成")
        elif os.path.exists(a_dst):
            print(f"[A] {seed} 已存在")

        # ---- B 组：素材生成 + 程序合成 ----
        mat_path = os.path.join(OUT, f"B-material-{seed}.jpg")
        b_path = os.path.join(OUT, f"B-{seed}.jpg")
        b_meta_path = os.path.join(OUT, f"B-{seed}.json")
        if os.path.exists(b_meta_path) and os.path.exists(b_path):
            print(f"[B] {seed} 已存在，跳过")
            continue
        print(f"=== B-{seed} 素材生成 ===")
        try:
            if "ref" not in ref_cache:
                import requests
                sess = requests.Session(); sess.trust_env = False
                ref_cache["ref"] = sess.get(PRODUCT["img"], timeout=60).content
            from services.ai_image_service import _upload_image
            img_name = _upload_image(0, ref_cache["ref"])

            wf = build_material_workflow(prompt_571, seed, img_name)
            resp = _api("POST", "/prompt", json={"prompt": wf}, timeout=60)
            pid = resp.json()["prompt_id"]
            print(f"  submitted pid={pid}")
            entry = wait_done(pid)
            if not entry:
                print(f"  [TIMEOUT] 3600s 未完成，续跑重试")
                continue
            st = (entry.get("status") or {}).get("status_str")
            finfo = _extract_output_file(entry)
            if st != "success" or not finfo:
                print(f"  [FAIL] status={st}")
                continue
            content, _ = _download_image(finfo)
            with open(mat_path, "wb") as f:
                f.write(content)
            gen_s = gen_ts(entry)
            pe = ""
            texts = ((entry.get("outputs") or {}).get("569") or {}).get("text") or []
            if texts:
                pe = texts[0] or ""

            # 程序合成（像素级版式）
            composed = compose(content, ZONES, CANVAS)
            buf = io.BytesIO()
            composed.save(buf, format="JPEG", quality=95)
            with open(b_path, "wb") as f:
                f.write(buf.getvalue())

            meta = {
                "group": "B", "seed": seed, "mode": "素材生成+程序合成",
                "gen_seconds": gen_s, "material_size": list(Image.open(io.BytesIO(content)).size),
                "composed_size": list(CANVAS),
                "prompt_571": prompt_571, "pe_output": pe,
                "contract": _product_hard_constraints(PRODUCT["name"], None),
                "prompt_id": pid, "compose": "PIL zones cover + txt 区主色渐变",
            }
            with open(b_meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            print(f"  [OK] 素材 gen={gen_s}s → 合成 {CANVAS}")
        except Exception as e:  # noqa: BLE001
            print(f"  [ERROR] {type(e).__name__}: {e}")
    print("PoC 全部 combo 处理完毕")
    return 0


if __name__ == "__main__":
    sys.exit(main())
