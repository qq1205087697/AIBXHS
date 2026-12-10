# -*- coding: utf-8 -*-
"""探测 ComfyUI（H3）是否具备 Qwen-Image-Edit-2509 图像编辑能力。

背景：A+ 生成主路线切换为「图像编辑」（商品原图作编辑基底，模型保持商品重绘环境，
免抠图免合成）。中转站 Nano Banana 2 已是该范式；本地侧需要 ComfyUI 原生
TextEncodeQwenImageEditPlus 节点 + qwen_image_edit_2509 模型文件。

探测项：
1. GET /object_info/TextEncodeQwenImageEditPlus → 节点类是否存在 + 真实 input 参数
2. UNETLoader / CLIPLoader 的可选模型列表（反映服务端模型目录）
3. /models/{diffusion_models,text_encoders,vae,unet,checkpoints} 扫 qwen_image_edit 权重

结论落盘 _probe_edit_output/probe_result.json：
{verdict: "ready"|"missing", edit_plus_node, input_schema, model_hits, checked_at}

运行：cd backend && python scripts/probe_comfy_edit.py
只读探测，不提交任何生成任务，不改动服务端状态。
"""
import json
import sys
from datetime import datetime

sys.path.insert(0, ".")
sys.stdout.reconfigure(encoding="utf-8")

OUT_DIR = "_probe_edit_output"
NODE = "TextEncodeQwenImageEditPlus"
MODEL_FOLDERS = ("diffusion_models", "text_encoders", "vae", "unet", "checkpoints")


def main() -> None:
    import os

    from config import get_settings
    from services.ai_image_service import _api

    s = get_settings()
    result: dict = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "h3_base_url": s.H3_BASE_URL,
        "edit_plus_node": False,
        "input_schema": {},
        "model_hits": {},
        "model_lists": {},
        "verdict": "missing",
        "notes": [],
    }
    if not (s.H3_BASE_URL or "").strip():
        result["notes"].append("H3_BASE_URL 未配置")
        print("H3_BASE_URL 未配置，无法探测")
    else:
        # 1. 节点类
        try:
            info = _api("GET", f"/object_info/{NODE}", timeout=20).json()
            spec = info.get(NODE)
            if spec:
                result["edit_plus_node"] = True
                result["input_schema"] = spec.get("input") or {}
                print(f"[OK] 节点 {NODE} 存在")
                req = (result["input_schema"] or {}).get("required") or {}
                print("    required inputs:", list(req.keys()))
            else:
                result["notes"].append(f"节点 {NODE} 不存在（ComfyUI 版本过旧或未装）")
                print(f"[MISS] 节点 {NODE} 不存在")
        except Exception as e:  # noqa: BLE001
            result["notes"].append(f"查询节点失败: {str(e)[:150]}")
            print(f"[ERR] 查询节点失败: {str(e)[:150]}")

        # 2/3. 模型目录扫描 + 节点可选列表交叉验证
        for folder in MODEL_FOLDERS:
            try:
                data = _api("GET", f"/models/{folder}", timeout=20).json()
                names = [n for n in data if isinstance(n, str)]
            except Exception:
                names = []
            result["model_lists"][folder] = names
            hits = [n for n in names if "qwen_image_edit" in n.lower()
                    or "qwen_image_2509" in n.lower()]
            if hits:
                result["model_hits"][folder] = hits

        # UNETLoader/CLIPLoader 下拉选项（部分部署 /models 端点被关）
        for node, key in (("UNETLoader", "unet_name"), ("CLIPLoader", "clip_name")):
            try:
                info = _api("GET", f"/object_info/{node}", timeout=15).json()
                opts = (((info.get(node) or {}).get("input") or {})
                        .get("required", {}).get(key) or [None, {}])[0]
                if isinstance(opts, list):
                    result["model_lists"][f"{node}.options"] = opts
                    hits = [n for n in opts if isinstance(n, str)
                            and ("qwen_image_edit" in n.lower()
                                 or "qwen_image_2509" in n.lower())]
                    if hits:
                        result["model_hits"].setdefault(f"{node}.options", hits)
            except Exception:
                pass

        if result["model_hits"]:
            print("[OK] qwen_image_edit 相关模型文件:")
            for k, v in result["model_hits"].items():
                print(f"    {k}: {v}")
        else:
            result["notes"].append(
                "模型目录未见 qwen_image_edit 权重（需要 Qwen-Image-Edit-2509 "
                "diffusion 模型 + Qwen2.5-VL text encoder + qwen_image_vae）")
            print("[MISS] 未发现 qwen_image_edit 模型文件")

        ready = result["edit_plus_node"] and bool(result["model_hits"])
        result["verdict"] = "ready" if ready else "missing"

    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, "probe_result.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n结论: {result['verdict']} → 已写入 {out_path}")
    for n in result["notes"]:
        print("note:", n)


if __name__ == "__main__":
    main()
