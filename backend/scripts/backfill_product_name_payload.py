"""把「产品名称」物化列/任务映射同步回 payload（幂等，可重复执行）。

背景：图片工作台前端读取任务 payload 的 `category.productName` 与策划会话
payload 的 `draft.productName`/title。产品名称列 `ai_studio_tasks.product_name`
是给服务端筛选用的物化列；若历史数据或运维只改了列值，前端展示会不同步。

本脚本做两件事（只改 payload / 策划标题，不动业务列）：
1. 任务：用 `product_name` 列覆盖 payload.category.productName（列非 NULL 时），
   让「我的任务」卡片分组、编辑弹窗、复用配置都显示产品名称。
2. 策划会话：为旧会话补 draft.productName，并同步 title / summary_json.title：
   优先沿用已有 draft.productName；否则按 draft.productTitle / title 到任务表
   （工单 product_title → product_name）查映射；再回退 draft.productTitle/title。

用法：
    python scripts/backfill_product_name_payload.py --dry-run
    python scripts/backfill_product_name_payload.py
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import text  # noqa: E402

from database.database import engine  # noqa: E402

NAME_MAX = 255


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _clean_name(value) -> str:
    return str(value or "").strip()[:NAME_MAX]


def _title_key(value) -> str:
    """归一化商品标题：忽略大小写、空白和常见标点差异，用于匹配任务映射。"""
    s = str(value or "").lower()
    s = re.sub(r"[\s,，;；:：、\-_/|]+", " ", s).strip()
    return s


def build_title_name_map(task_rows) -> dict:
    """商品标题 → 产品名称的唯一映射；同一标题对应多个产品名称时不采用。"""
    buckets = {}
    for product_name, product_title in task_rows:
        name = _clean_name(product_name)
        title = _clean_name(product_title)
        if not name or not title:
            continue
        key = _title_key(title)
        if not key:
            continue
        buckets.setdefault(key, set()).add(name)
        # 也允许用产品名称本身匹配（历史标题未填的情况）
        name_key = _title_key(name)
        buckets.setdefault(name_key, set()).add(name)
    return {k: next(iter(v)) for k, v in buckets.items() if len(v) == 1}


def resolve_project_name(payload: dict, row_title, summary_title, title_name_map: dict) -> str:
    """项目最终展示的产品名称：显式 productName > 任务标题映射 > 商品标题回退。"""
    draft = payload.get("draft")
    if not isinstance(draft, dict):
        draft = {}
    explicit_name = _clean_name(draft.get("productName"))
    if explicit_name:
        return explicit_name

    candidates = [
        draft.get("productTitle"),
        row_title,
        summary_title,
    ]
    # Listing 文本第一行 Title: xxx（大小写不敏感）
    listing_text = str(payload.get("listingText") or "")
    first_line = listing_text.strip().splitlines()[0] if listing_text.strip() else ""
    m = re.match(r"^\s*title\s*[:：]\s*(.+)$", first_line, re.IGNORECASE)
    if m:
        candidates.append(m.group(1))

    for cand in candidates:
        key = _title_key(cand)
        if key and key in title_name_map:
            return title_name_map[key]

    for cand in candidates:
        name = _clean_name(cand)
        if name:
            return name
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    args = ap.parse_args()

    with engine.connect() as conn:
        print("DB:", conn.execute(text("SELECT DATABASE()")).scalar())

        task_rows = conn.execute(text(
            "SELECT id, payload, product_name, product_title FROM ai_studio_tasks ORDER BY id"
        )).all()
        task_updates = []
        task_skipped = 0
        for rid, payload_text, product_name, product_title in task_rows:
            if product_name is None:
                task_skipped += 1
                continue
            try:
                payload = json.loads(payload_text or "{}")
            except (TypeError, ValueError):
                task_skipped += 1
                continue
            if not isinstance(payload, dict):
                task_skipped += 1
                continue
            category = payload.get("category")
            if isinstance(category, dict):
                if category.get("productName") == product_name and "productName" in category:
                    continue
                category["productName"] = product_name
            elif category is None:
                payload["category"] = {"productName": product_name}
            else:
                task_skipped += 1
                continue
            task_updates.append((rid, _dump(payload)))

        project_rows = conn.execute(text(
            "SELECT id, client_id, title, payload, summary_json FROM ai_studio_projects ORDER BY id"
        )).all()
        title_name_map = build_title_name_map(
            [(row[2], row[3]) for row in task_rows]
        )
        project_updates = []
        for rid, cid, row_title, payload_text, summary_text in project_rows:
            try:
                payload = json.loads(payload_text or "{}")
            except (TypeError, ValueError):
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            summary = {}
            if summary_text:
                try:
                    parsed = json.loads(summary_text)
                    if isinstance(parsed, dict):
                        summary = parsed
                except (TypeError, ValueError):
                    summary = {}
            target = resolve_project_name(payload, row_title, summary.get("title"), title_name_map)
            if not target:
                continue

            changed = False
            new_title = target[:NAME_MAX]
            if (row_title or "") != new_title:
                changed = True
            draft = payload.get("draft")
            if isinstance(draft, dict):
                if draft.get("productName") != target:
                    draft["productName"] = target
                    changed = True
            elif draft is None and payload:
                payload["draft"] = {"productName": target}
                changed = True
            if summary.get("title") != target:
                summary["title"] = target
                changed = True
            if changed:
                project_updates.append((
                    rid,
                    cid,
                    new_title,
                    _dump(payload),
                    _dump(summary) if summary else None,
                ))

    print(
        f"任务总行数: {len(task_rows)} | 待同步 payload.productName: {len(task_updates)} "
        f"| 跳过(无列值/脏数据): {task_skipped}"
    )
    print(f"策划会话总行数: {len(project_rows)} | 待同步标题/draft: {len(project_updates)}")
    for rid, cid, title, _payload, _summary in project_updates[:10]:
        print(f"   project#{rid} {cid[:28]} -> {title[:60]!r}")

    if args.dry_run:
        print("dry-run：未写库")
        return 0

    if task_updates:
        with engine.begin() as w:
            for rid, payload_text in task_updates:
                w.execute(
                    text("UPDATE ai_studio_tasks SET payload = :p WHERE id = :i"),
                    {"p": payload_text, "i": rid},
                )
    if project_updates:
        with engine.begin() as w:
            for rid, cid, title, payload_text, summary_text in project_updates:
                w.execute(
                    text(
                        "UPDATE ai_studio_projects "
                        "SET title = :t, payload = :p, summary_json = :s WHERE id = :i"
                    ),
                    {
                        "t": title,
                        "p": payload_text,
                        "s": summary_text,
                        "i": rid,
                    },
                )

    print(f"已同步任务 payload: {len(task_updates)} 行；策划会话: {len(project_updates)} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
