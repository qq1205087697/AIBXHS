"""历史素材合成实验任务元数据回填：把 scene_pid 与两级提示词写入 ai_image_tasks。

背景：asset_compose 通道此前只把 scene_pid 存在 _asset_compose_output/_tasks.json，
主任务表 comfy_prompt_ids 为 NULL、result_images 无 prompt_id/提示词 → 前端详情
面板显示「#任务ID」且提示词区块为空（如任务 #135）。服务端已补齐写入逻辑，
本脚本修历史数据：

- 范围：_tasks.json 中带 db_task_id 且 scene_pid 的实验任务
- 写入：comfy_prompt_ids=[scene_pid]；已完成任务 result_images[0] 补
  prompt_id / final_prompt / enhanced_prompt
- final_prompt 优先取 JSON 里 scene_final_prompt，缺失则用服务常量重建
  （brief + 契约，工作流与 seed 固定，历史任务等价还原）
- enhanced_prompt 优先取 JSON 里 scene_enhanced_prompt，缺失则按 prompt_id
  查 ComfyUI /history 的 569 输出（history 过期则留空，前端回退逻辑一致）
- 幂等：comfy_prompt_ids 已含 pid 的任务直接跳过，重复执行安全

运行：cd backend && python scripts/backfill_asset_compose_meta.py
"""
import json
import sys

sys.path.insert(0, ".")
sys.stdout.reconfigure(encoding="utf-8")


def _fetch_enhanced(prompt_id: str) -> str:
    """按 prompt_id 查 ComfyUI /history 的 PE 输出（569），失败返回空串。"""
    try:
        from config import get_settings
        from services.ai_image_service import _api
        s = get_settings()
        if not (s.H3_BASE_URL or "").strip():
            return ""
        data = _api("GET", f"/history/{prompt_id}", timeout=15).json()
        entry = data.get(prompt_id) or {}
        texts = ((entry.get("outputs") or {}).get("569") or {}).get("text") or []
        return str(texts[0] or "").strip() if texts else ""
    except Exception:  # noqa: BLE001 — history 过期/服务不可达均视为取不到
        return ""


def main() -> None:
    import pkgutil
    import importlib

    import models as _mp  # noqa: F401
    for m in pkgutil.iter_modules(_mp.__path__):
        importlib.import_module(f"models.{m.name}")

    from database.database import SessionLocal
    from models.ai_image_task import AIImageTask
    from services import asset_compose_service as ACS

    # _tasks.json 的顶层键即 task_id（条目内不存 task_id 字段），直接读原始字典
    tasks = dict(ACS._load())
    db = SessionLocal()
    fixed = skipped = no_pid = missing = 0
    try:
        for tid, meta in tasks.items():
            db_id = meta.get("db_task_id")
            pid = str(meta.get("scene_pid") or "").strip()
            if not db_id or not pid:
                no_pid += 1
                continue
            task = db.query(AIImageTask).filter(AIImageTask.id == db_id).first()
            if not task:
                missing += 1
                continue
            existing = [p for p in json.loads(task.comfy_prompt_ids or "[]") if p]
            if pid in existing:
                skipped += 1
                continue

            final_prompt = str(meta.get("scene_final_prompt") or "").strip() or (
                ACS._SCENE_BRIEF + ("\n\n" + ACS._SCENE_CONTRACT if ACS._SCENE_CONTRACT else "")
            )
            enhanced = str(meta.get("scene_enhanced_prompt") or "").strip() or _fetch_enhanced(pid)

            task.comfy_prompt_ids = json.dumps(existing + [pid], ensure_ascii=False)
            if task.status == "已完成":
                try:
                    items = json.loads(task.result_images or "[]")
                except Exception:  # noqa: BLE001
                    items = []
                for it in items:
                    if not it.get("prompt_id"):
                        it["prompt_id"] = pid
                        if final_prompt:
                            it["final_prompt"] = final_prompt
                        if enhanced:
                            it["enhanced_prompt"] = enhanced
                task.result_images = json.dumps(items, ensure_ascii=False)
            db.commit()
            fixed += 1
            print(f"  任务 #{task.id}（{tid}）: comfy_prompt_ids ← [{pid}]"
                  f" enhanced={'有' if enhanced else '无(取不到)'}")
        print(f"完成：回填 {fixed} / 已是最新 {skipped} / 缺 pid {no_pid} / DB 无记录 {missing}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
