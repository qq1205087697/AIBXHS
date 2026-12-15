"""历史生图任务 started_at 回填：从 ComfyUI /history 提取 execution_start。

背景：轮询的 started_at 原本只在「子项完成且聚合态=生成中」时被动写入，
单张任务从排队一次性跑完会跳过该分支 → started_at NULL → 前端耗时回退
created_at 把排队时间也算进去（任务 122：实际生成 56s 显示成 115 分 37 秒）。

轮询侧已补「子项进入 running 即写 started_at」；本脚本修历史数据：
- 范围：status=已完成/部分完成 且 started_at IS NULL 且未软删 的任务
- 取子项 prompt_id → GET /history/{pid} → status.messages 里 execution_start
  的最早时间戳 → 回填 started_at（本地时间）
- ComfyUI 重启会清空 history，回填不到的任务保持 NULL（前端回退 created_at，
  属于无法精确还原的历史口径）
- 幂等：只处理 started_at IS NULL 的行，重复执行安全

运行：cd backend && python scripts/backfill_image_started_at.py
"""
import sys
from datetime import datetime, timezone, timedelta

sys.path.insert(0, ".")
sys.stdout.reconfigure(encoding="utf-8")

CN_TZ = timezone(timedelta(hours=8))


def main() -> None:
    import pkgutil
    import importlib

    import models as _mp  # noqa: F401
    for m in pkgutil.iter_modules(_mp.__path__):
        importlib.import_module(f"models.{m.name}")

    from database.database import SessionLocal
    from models.ai_image_task import AIImageTask
    from services.ai_image_service import _api, _read_json_list

    db = SessionLocal()
    fixed = skipped = missing = 0
    try:
        rows = db.query(AIImageTask).filter(
            AIImageTask.started_at.is_(None),
            AIImageTask.deleted_at.is_(None),
            AIImageTask.status.in_(("已完成", "部分完成")),
        ).all()
        print(f"待回填任务数: {len(rows)}")
        for task in rows:
            items = _read_json_list(task.result_images)
            pids = [i.get("prompt_id") for i in items if i.get("prompt_id")]
            if not pids:
                pids = [p for p in _read_json_list(task.comfy_prompt_ids) if p]
            starts = []
            for pid in pids:
                try:
                    data = _api("GET", f"/history/{pid}", timeout=15).json()
                    entry = data.get(pid) or {}
                    for kind, payload in ((entry.get("status") or {}).get("messages") or []):
                        if kind == "execution_start":
                            starts.append(int(payload.get("timestamp") or 0))
                            break
                except Exception:
                    continue  # ComfyUI 不可达/条目已被清理：跳过该子项
            if not starts:
                missing += 1
                continue
            earliest_ms = min(s for s in starts if s > 0)
            started_at = datetime.fromtimestamp(earliest_ms / 1000, tz=CN_TZ).replace(tzinfo=None)
            task.started_at = started_at
            db.commit()
            fixed += 1
            print(f"  任务 {task.id}: started_at ← {started_at}")
        print(f"完成：回填 {fixed} / 无 history {missing} / 共 {len(rows)}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
