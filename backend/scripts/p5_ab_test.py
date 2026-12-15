# -*- coding: utf-8 -*-
"""P5 受控 A/B：默认工作流 vs append（572 后置约束），同 571 / 同参考图 / 同 Seed。

与生产的同构性：直接复用 services.ai_image_service 的 _build_prompt /
_layout_contract / _product_hard_constraints / _build_workflow / _api /
_extract_output_file / _download_image，保证提示词与工作流注入逻辑一致。
唯一组间差异：B 组工作流 = append（21 节点，497.prompt=[573,0]）。

实验设计（§6.4）：2 类目 × 3 Seed × 2 组 = 12 张。
可续跑：每个 combo 完成后立即写 docs/audits/ab_results/ 下的图片与元数据；
重跑时已完成的 combo 自动跳过。

用法：python backend/scripts/p5_ab_test.py [--products pet,party] [--seeds 11,22,33]
输出：docs/audits/ab_results/<combo_id>.jpg + manifest.json（盲评编号映射在 blind_key.json）
"""
import argparse
import io
import json
import os
import random
import sys
import time

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

import requests  # noqa: E402

from config import get_settings  # noqa: E402
from services.ai_image_service import (  # noqa: E402
    _build_prompt,
    _build_workflow,
    _download_image,
    _extract_output_file,
    _layout_contract,
    _product_hard_constraints,
    _render_art_direction,
    resolve_art_direction,
)
from services.ai_image_service import _api  # noqa: E402  # noqa: E401 直连 ComfyUI 的认证请求函数

RESULTS = os.path.join(os.path.dirname(BACKEND), "docs", "audits", "ab_results")

PRODUCTS = {
    "pet": {
        "name": "冬季宠物保暖连帽斗篷",
        "info": "冬季宠物保暖连帽斗篷：浅蓝绒面，帽顶黄色小尖角，白色绒毛滚边，正面黄色五角星贴布绣",
        "img": "https://cdn.bxhsrpa.com/uploads/ai-image/sha256-03b7b54622eb0c115a1734fa6a5f8972.jpg",
    },
    "party": {
        "name": "G-2027金色跨年流苏横幅",
        "info": "金色跨年流苏横幅：新年派对悬挂装饰，金色亮片流苏，用于墙面/门廊布置",
        "img": "https://cdn.bxhsrpa.com/uploads/ai-image/sha256-2a725830f601742f94067c7b54a03878.jpg",
    },
}
LAYOUT_STRUCTURE = ("整幅左右无缝分成两区：左侧约 40% 是干净的文案区（自上而下为主标题位、"
                    "两行副文案位、底部一条强调短线），此区不摆放商品，背景干净低对比；"
                    "右侧约 60% 是商品场景大图，商品是画面中最实、最亮的主体。"
                    "两区之间没有边框、分栏线或色块分割，靠光影自然过渡。")
LAYOUT_ZONES = [{"x": 0, "y": 0, "w": 0.4, "h": 1, "t": "txt"},
                {"x": 0.4, "y": 0, "w": 0.6, "h": 1, "t": "img"}]


def build_prompt(product: dict) -> str:
    """与生产 _prepare_and_run 同构的 571 提示词（含 Art Direction 注入）。"""
    p = _build_prompt(
        "aplus_advanced", product["info"], "", "",
        no_text=True,
        layout_structure=LAYOUT_STRUCTURE,
        layout_with_image=False,
    )
    art = _render_art_direction(
        resolve_art_direction(product["name"], product["info"], None, 0)
    )
    if art:
        p += f"\n\n{art}"
    return p


def build_workflow(group: str, product: dict, prompt: str, seed: int, img_name: str):
    """group=default → 19 节点默认工作流；group=append → 21 节点 + 572 契约。"""
    contract = None
    wf_path = None
    if group == "append":
        lay = {"zones": LAYOUT_ZONES, "structure": LAYOUT_STRUCTURE}
        c = _layout_contract(lay, "aplus_advanced", True) or ""
        hard = _product_hard_constraints(product["name"], None)
        contract = f"{c}\n\n{hard}".strip()
        art0 = resolve_art_direction(product["name"], product["info"], None, 0)
        if art0 and art0.get("props_denylist"):
            contract += "\n画面不得出现的无关元素：" + "、".join(art0["props_denylist"])
        wf_path = os.path.join(BACKEND, "workflows", "qwen_image_workflow_aplus_append.json")
    return _build_workflow(
        prompt=prompt, aspect_ratio="21:9", seed=seed,
        image_names=[img_name], filename_prefix=f"AB-{group}",
        megapixels=1.0, workflow_path=wf_path, layout_contract=contract,
        encode_images=True,
    )


def wait_done(pid: str, timeout_s: int = 7200) -> dict | None:
    """轮询 /history 直到条目出现（可能排队很久）；超时返回 None。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            hist = _api("GET", f"/history/{pid}", timeout=20).json()
        except Exception:
            hist = {}
        if pid in hist:
            return hist[pid]
        time.sleep(15)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--products", default="pet,party")
    ap.add_argument("--seeds", default="1001,2002,3003")
    args = ap.parse_args()
    prod_keys = [x.strip() for x in args.products.split(",") if x.strip()]
    seeds = [int(x) for x in args.seeds.split(",") if x.strip()]

    os.makedirs(RESULTS, exist_ok=True)
    combos = [(pk, s, g) for pk in prod_keys for s in seeds for g in ("default", "append")]
    random.shuffle(combos)  # 提交顺序随机化，降低队列状态差异带来的系统偏差

    ref_cache: dict = {}
    for pk, seed, group in combos:
        combo = f"{pk}-s{seed}-{group}"
        img_path = os.path.join(RESULTS, f"{combo}.jpg")
        meta_path = os.path.join(RESULTS, f"{combo}.json")
        if os.path.exists(meta_path) and os.path.exists(img_path):
            print(f"[skip] {combo} 已完成")
            continue
        product = PRODUCTS[pk]
        print(f"=== {combo} ===")
        try:
            if pk not in ref_cache:
                sess = requests.Session(); sess.trust_env = False
                ref_cache[pk] = sess.get(product["img"], timeout=60).content
            content = ref_cache[pk]
            from services.ai_image_service import _upload_image
            img_name = _upload_image(0, content)

            prompt = build_prompt(product)
            wf = build_workflow(group, product, prompt, seed, img_name)
            resp = _api("POST", "/prompt", json={"prompt": wf}, timeout=60)
            pid = resp.json()["prompt_id"]
            print(f"  submitted pid={pid}")

            entry = wait_done(pid)
            if not entry:
                print(f"  [TIMEOUT] 7200s 内未完成，下次续跑")
                continue
            st = (entry.get("status") or {}).get("status_str")
            finfo = _extract_output_file(entry)
            if st != "success" or not finfo:
                print(f"  [FAIL] status={st}")
                continue
            content_img, fname = _download_image(finfo)
            with open(img_path, "wb") as f:
                f.write(content_img)
            from PIL import Image
            im = Image.open(io.BytesIO(content_img))
            # PE 输出
            pe = ""
            outs = (entry.get("outputs") or {}).get("569") or {}
            texts = outs.get("text") or []
            if texts:
                pe = texts[0] or ""
            meta = {
                "combo": combo, "product": pk, "group": group, "seed": seed,
                "prompt_id": pid, "status": st,
                "gen_seconds": None, "size": list(im.size), "bytes": len(content_img),
                "prompt_571": prompt, "pe_output": pe,
                "contract": None, "nodes": len(wf),
            }
            msgs = ((entry.get("status") or {}).get("messages") or [])
            ts = {}
            for m in msgs:
                if isinstance(m, (list, tuple)) and len(m) >= 2 and isinstance(m[1], dict):
                    ts[m[0]] = m[1].get("timestamp")
            if ts.get("execution_start") and ts.get("execution_success"):
                meta["gen_seconds"] = round((ts["execution_success"] - ts["execution_start"]) / 1000.0, 2)
            if group == "append":
                meta["contract"] = ((wf.get("572") or {}).get("inputs") or {}).get("value") or ""
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            print(f"  [OK] {im.size} {len(content_img)}B gen={meta['gen_seconds']}s")
        except Exception as e:  # noqa: BLE001 单 combo 失败不阻断整轮
            print(f"  [ERROR] {type(e).__name__}: {e}")
            with open(meta_path + ".err", "w", encoding="utf-8") as f:
                f.write(f"{type(e).__name__}: {e}")
    print("全部 combo 处理完毕")
    return 0


if __name__ == "__main__":
    sys.exit(main())
