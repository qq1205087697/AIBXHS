"""存量回填：object_key + 任务-图片关联（幂等，可重复执行）

对应决策五「批准历史数据回填」。三件事：

1. `ai_studio_assets.object_key`：从可信 URL 反解（只认本桶域名），
   且**必须确认 TOS 对象真实存在**才写 —— 反解失败或对象缺失一律跳过并计入报告，
   不猜、不强行补。
2. `ai_studio_task_assets` 关联：从任务 payload（TaskRecord 原文）反推，
   回退到 input_ids / output_ids 两列。只有当 client_key 能在资产表里
   唯一确认（同租户 + 属于该任务所有者）时才建立关联。
3. 不删除任何 TOS 文件，不修改 url / user_id / client_key / output_ids。

输出三类统计：成功 / 跳过（附原因） / 异常。

用法：
    cd backend && python scripts/backfill_ai_studio_task_assets.py            # 预演
    cd backend && python scripts/backfill_ai_studio_task_assets.py --apply    # 落库
"""
import argparse
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

import pkgutil
import importlib

import models as _models_pkg
for _m in pkgutil.iter_modules(_models_pkg.__path__):
    importlib.import_module("models." + _m.name)  # 保证 mapper 全量注册

from sqlalchemy import text  # noqa: E402
from database.database import SessionLocal  # noqa: E402
from models.ai_studio import AIStudioAsset, AIStudioTask, AIStudioTaskAsset  # noqa: E402
from services import tos_service  # noqa: E402
from config import get_settings  # noqa: E402
from services.ai_studio_service import (  # noqa: E402
    _collect_task_asset_refs,
    _sync_task_assets,
)


# ---------- 1. object_key 回填 ----------

def backfill_object_keys(db, apply: bool) -> dict:
    stats = Counter()
    rows = db.query(AIStudioAsset).filter(
        (AIStudioAsset.object_key.is_(None)) | (AIStudioAsset.object_key == "")
    ).all()
    print(f"[object_key] 待处理 {len(rows)} 行")

    for row in rows:
        key = tos_service.key_from_public_url(row.url)
        if not key:
            stats["skip_not_our_domain"] += 1
            continue
        try:
            exists = tos_service._object_exists(key)  # noqa: SLF001 同一模块内部函数
        except Exception as e:  # noqa: BLE001
            stats["error_head_failed"] += 1
            print(f"  [异常] id={row.id} key={key}: {e}")
            continue
        if not exists:
            stats["skip_object_missing"] += 1
            print(f"  [跳过] id={row.id} 对象不存在: {key}")
            continue
        if apply:
            row.object_key = key
        stats["filled"] += 1

    if apply and stats["filled"]:
        db.commit()
    return dict(stats)


# ---------- 2. 任务-资产关联回填 ----------

def _task_refs_from_payload(task: AIStudioTask):
    """优先用 payload（含 reference/mask 全 role），回退到 *_ids 两列。"""
    payload = None
    if task.payload:
        try:
            payload = json.loads(task.payload)
        except Exception:  # noqa: BLE001
            payload = None
    if isinstance(payload, dict) and (payload.get("outputImages") or payload.get("inputImageIds")):
        refs = _collect_task_asset_refs(payload)
        if refs:
            return refs, "payload"

    # 回退：只有 input/output 两类，role 信息不足但关联仍然有价值
    def _load(s):
        if not s:
            return []
        try:
            v = json.loads(s)
            return v if isinstance(v, list) else []
        except Exception:  # noqa: BLE001
            return []

    refs = []
    for i, k in enumerate(_load(task.output_ids)):
        if k:
            refs.append((str(k), "output", i))
    for i, k in enumerate(_load(task.input_ids)):
        if k:
            refs.append((str(k), "input", i))
    return refs, "ids_columns"


def backfill_task_assets(db, apply: bool) -> dict:
    stats = Counter()
    tasks = db.query(AIStudioTask).filter(AIStudioTask.deleted_at.is_(None)).all()
    print(f"[task_assets] 待处理任务 {len(tasks)} 条")

    # 资产可确认性索引：同租户内 client_key → 拥有该资产的 user_id 集合
    known = {}
    for a in db.query(AIStudioAsset).filter(AIStudioAsset.deleted_at.is_(None)).all():
        known.setdefault(a.client_key, set()).add(a.user_id)

    for task in tasks:
        refs, origin = _task_refs_from_payload(task)
        if not refs:
            stats["skip_no_refs"] += 1
            continue

        confirmed = []
        for key, role, order in refs:
            owners = known.get(key)
            if not owners:
                stats["skip_asset_unknown"] += 1
                continue
            # 只接受"任务所有者本人的资产行"，避免把别人同内容图认成自己的
            if task.user_id not in owners:
                stats["skip_asset_not_owned"] += 1
                continue
            confirmed.append((key, role, order))

        if not confirmed:
            stats["skip_nothing_confirmed"] += 1
            continue
        if not apply:
            stats["would_create"] += len(confirmed)
            stats[f"from_{origin}"] += 1
            continue
        try:
            db.flush()
            added = _sync_task_assets(db, task, {
                "outputImages": [k for k, r, _ in confirmed if r == "output"],
                "inputImageIds": [k for k, r, _ in confirmed if r == "input"],
                "category": {"styleReferenceImageId": next(
                    (k for k, r, _ in confirmed if r == "reference"), None)},
                "maskTargetImageId": next((k for k, r, _ in confirmed if r == "edit_source"), None),
                "maskImageId": next((k for k, r, _ in confirmed if r == "mask"), None),
            })
            stats["created"] += added
            stats[f"from_{origin}"] += 1
        except Exception as e:  # noqa: BLE001
            stats["error_write"] += 1
            print(f"  [异常] task={task.client_id[:16]}: {e}")

    if apply:
        db.commit()
    return dict(stats)


# ---------- 3. thumb_url 与图片处理能力对齐 ----------

def clear_unusable_thumb_urls(db, apply: bool) -> dict:
    """桶未开通图片处理时，尽量清掉 thumb_url。

    原因：`?x-tos-process=img/resize,w_720` 在未开通图片处理的桶上返回 400，
    前端 <img> 一旦优先用 thumb_url 就会加载失败、回退到 /media 拉 base64，
    比直接用 CDN 原图更慢。开关关闭时把 thumb_url 置空，前端自然走原图。
    置空是可逆的（原图 url 仍在，重算缩略图随时可做）。
    """
    stats = Counter()
    if get_settings().TOS_IMAGE_PROCESS_ENABLED:
        print("[thumb_url] 图片处理已开通，保留现有 thumb_url")
        return dict(stats)
    rows = db.query(AIStudioAsset).filter(
        AIStudioAsset.thumb_url.isnot(None), AIStudioAsset.thumb_url != ""
    ).all()
    print(f"[thumb_url] 图片处理未开通，待清空 {len(rows)} 行")
    for row in rows:
        if apply:
            row.thumb_url = None
        stats["cleared"] += 1
    if apply and stats["cleared"]:
        db.commit()
    return dict(stats)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="真正写库（默认预演）")
    args = parser.parse_args()
    mode = "写库" if args.apply else "预演（不写库）"
    print(f"=== 回填开始 · {mode} ===")

    db = SessionLocal()
    try:
        db_name = db.execute(text("SELECT DATABASE()")).scalar()
        print(f"[库] {db_name}")

        t = clear_unusable_thumb_urls(db, args.apply)
        print(f"[thumb_url] 结果: {t}")

        k = backfill_object_keys(db, args.apply)
        print(f"[object_key] 结果: {k}")

        a = backfill_task_assets(db, args.apply)
        print(f"[task_assets] 结果: {a}")

        # 终态校验
        total_key = db.query(AIStudioAsset).filter(
            AIStudioAsset.deleted_at.is_(None)).count()
        filled = db.query(AIStudioAsset).filter(
            AIStudioAsset.deleted_at.is_(None),
            AIStudioAsset.object_key.isnot(None),
            AIStudioAsset.object_key != "").count()
        rel = db.query(AIStudioTaskAsset).filter(
            AIStudioTaskAsset.deleted_at.is_(None)).count()
        print(f"[校验] 资产 {filled}/{total_key} 有 object_key；关联表 {rel} 行")
    finally:
        db.close()
    print("=== 完成 ===")


if __name__ == "__main__":
    main()
