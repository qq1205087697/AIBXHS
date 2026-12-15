"""第四阶段 PoC：B 组 AI 场景背景生成（无商品、无字、预留商品位）。

与整页生成的关键差异：本脚本生成的背景 **不含商品本体**，
商品由后续程序用真实透明素材合成（Pillow alpha compositing）。

用法：
  py -3.13 -u backend/scripts/poc4_scene_gen.py --submit --priority
  py -3.13 -u backend/scripts/poc4_scene_gen.py --dry-run
"""
import json
import os
import sys
import time

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

import requests  # noqa: E402

from config import get_settings  # noqa: E402
from services.ai_image_service import (  # noqa: E402
    _build_workflow, _resolve_aplus_workflow, _api,
)

ROOT = os.path.dirname(BACKEND)
OUT = os.path.join(ROOT, "_poc4_output")
SEED = 424242
ASPECT = "21:9"
MP = 1.0

# B 组场景 brief：只描述环境与光，明确禁止商品/文字/矩形板
SCENE_BRIEF = (
    "A premium enchanted fairy garden party environment for a children's birthday favor table, "
    "photorealistic commercial photography. Scene: a softly styled party table covered with "
    "cream linen, layered pink peony and yellow rose arrangements, delicate eucalyptus sprigs, "
    "scattered subtle gold glitter catching the light, a few warm fairy lights softly out of focus. "
    "Background: pale blush and warm cream tones with gentle depth of field, an airy garden-party "
    "atmosphere, no people. Lighting: soft natural window light from upper left with warm fill, "
    "gentle contact shadows, professional product photography quality. "
    "Keep the central lower two-thirds of the frame as a clean uncluttered tabletop area reserved "
    "for product placement later — it must be visually calm with real linen texture and soft shadow. "
    "STRICTLY DO NOT draw any bags, cards, stickers, packages, boxes, products, or product substitutes. "
    "STRICTLY DO NOT draw any text, letters, numbers, logos, watermarks, or rectangular display panels. "
    "No collage layout, no grid, no multiple framed product images. "
    "This is an EMPTY scene background only."
)

SCENE_CONTRACT = (
    "【场景生成输出契约 —— 最高优先级】\n"
    "画面中不得出现任何商品、纸袋、卡片、贴纸、礼盒或矩形装饰板；\n"
    "不得出现任何文字、字母、数字、Logo 或水印；\n"
    "画面中部与下部保留干净、有真实纹理与光影的桌面区域用于后期商品合成；\n"
    "整体为粉色、奶油色与金色的仙女主题派对环境，暖调自然光，专业商业摄影质感。"
)


def _dry_run():
    print("=== B 组场景 brief ===")
    print(SCENE_BRIEF)
    print("\n=== B 组场景契约（572）===")
    print(SCENE_CONTRACT)
    print(f"\nseed={SEED} aspect={ASPECT} mp={MP}")
    print("[dry-run] 未提交。加 --submit 生成背景。")


def _submit(priority=False):
    s = get_settings()
    base = s.H3_BASE_URL.rstrip("/")
    auth = (s.H3_AUTH_USER, s.H3_AUTH_PASSWORD)
    wf_path = _resolve_aplus_workflow()
    if not wf_path:
        raise SystemExit("append 工作流未解析到")
    # 背景生成不需要商品参考图条件：用一张极简占位白图喂 475，满足工作流必需节点；
    # 但更干净的做法是走 direct 变体（无 PE）并只给文本 —— 这里保留 PE 以便润色环境语言。
    # 用参考图作为风格锚点（只看仙女/花卉氛围，不画商品）。
    ref = os.path.join(ROOT, "_task129_ref.jpg")
    if not os.path.exists(ref):
        raise SystemExit(f"缺少参考图：{ref}")
    session = requests.Session()
    up = session.post(base + "/upload/image", auth=auth,
                      files={"image": ("scene_ref.jpg", open(ref, "rb").read())},
                      data={"type": "input"}, timeout=60)
    up.raise_for_status()
    name = up.json()["name"]

    wf = _build_workflow(
        prompt=SCENE_BRIEF, aspect_ratio=ASPECT, seed=SEED,
        image_names=[name], filename_prefix="POC4-scene-background",
        megapixels=MP, workflow_path=wf_path,
        layout_contract=SCENE_CONTRACT, encode_images=False,  # 关键：不把参考图喂给 497，避免重绘商品
    )
    payload = {"prompt": wf}
    if priority:
        payload["front"] = True
    pid = session.post(base + "/prompt", auth=auth, json=payload, timeout=30).json()["prompt_id"]
    print(f"已提交场景生成 pid={pid}{' [front]' if priority else ''}", flush=True)

    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "scene_workflow.json"), "w", encoding="utf-8") as f:
        json.dump(wf, f, ensure_ascii=False, indent=2)
    with open(os.path.join(OUT, "scene_prompt.json"), "w", encoding="utf-8") as f:
        json.dump({"brief": SCENE_BRIEF, "contract": SCENE_CONTRACT, "seed": SEED,
                   "pid": pid, "aspect": ASPECT, "mp": MP}, f, ensure_ascii=False, indent=2)

    deadline = time.time() + 30 * 60
    while time.time() < deadline:
        time.sleep(5)
        try:
            h = session.get(base + "/history/" + pid, auth=auth, timeout=20).json()
        except Exception:
            continue
        item = h.get(pid)
        if not item:
            continue
        st = (item.get("status") or {}).get("status_str") or ""
        if st == "error":
            print("失败:", str((item.get("status") or {}).get("messages"))[:400])
            return
        if (item.get("status") or {}).get("completed"):
            for out in (item.get("outputs") or {}).values():
                for f in out.get("images", []):
                    r = session.get(base + "/view", auth=auth, params=f, timeout=120)
                    p = os.path.join(OUT, "B_scene_background.png")
                    open(p, "wb").write(r.content)
                    print("saved", p)
                    return
    print("超时")


if __name__ == "__main__":
    if "--submit" in sys.argv:
        _submit(priority="--priority" in sys.argv)
    else:
        _dry_run()
