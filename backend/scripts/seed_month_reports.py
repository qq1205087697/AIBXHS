# -*- coding: utf-8 -*-
"""为正式库中所有在职用户播种本月「工作月报」汇报数据。

用途：让汇报板块（飞书风格）有正式示例数据，管理员可在汇总看中看到所有人的汇报。
幂等：按 user_id + month + rtype='月报' 去重，已有本月月报的用户自动跳过（可重复执行）。
只 INSERT，不改不删任何现有行。

用法：
    python scripts/seed_month_reports.py            # 预览将要写入的数据
    python scripts/seed_month_reports.py --apply    # 实际写库
"""
import argparse
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine, text
from config import get_settings

NOW = datetime.now()
MONTH = NOW.strftime("%Y-%m")
TITLE = "宝鑫华盛科技有限公司工作月报"

# 三套月报内容按用户顺序轮换（业绩情况 / 工作大纲 / 遇到的问题）
CONTENT_POOL = [
    (
        "完成月度销售目标 96%，重点客户复购率提升明显。",
        "月初制定月度计划并拆解到周；中旬集中执行与数据复盘；月末完成交付并输出月报。",
        "跨部门协作响应偏慢，已建议建立固定沟通机制。",
    ),
    (
        "完成月度目标 92%，新增客户 3 家，老客户维护正常推进。",
        "本月重点跟进店铺日常运营与大促准备，同步完成数据整理与周报输出。",
        "部分需求变更较多，已在周会中同步优先级并调整排期。",
    ),
    (
        "完成月度目标 88%，流程优化建议被采纳 2 条。",
        "按周推进既定任务，配合完成系统上线与验收，整理操作手册归档。",
        "跨端适配出现样式不一致问题，统一组件规范后解决。",
    ),
]


def seed(apply: bool):
    engine = create_engine(get_settings().DATABASE_URL)
    conn = engine.connect()
    rows_to_add = []
    skipped = 0

    # 月报章节模板（perf_report_types 中 name=月报；无则用默认三章节）
    tpl = conn.execute(text(
        "SELECT sections FROM perf_report_types WHERE name='月报' AND deleted_at IS NULL ORDER BY sort LIMIT 1"
    )).scalar()
    if tpl:
        try:
            section_names = [s.get("name") for s in json.loads(tpl) if s.get("name")]
        except Exception:
            section_names = []
    if not tpl or not section_names:
        section_names = ["本月业绩情况", "本月工作大纲", "本月遇到的问题"]

    users = conn.execute(text(
        "SELECT id, tenant_id, username, nickname FROM users "
        "WHERE deleted_at IS NULL AND status='active' ORDER BY tenant_id, id"
    )).mappings().all()

    for i, u in enumerate(users):
        exists = conn.execute(text(
            "SELECT id FROM perf_month_reports "
            "WHERE user_id=:uid AND month=:m AND rtype='月报' AND deleted_at IS NULL LIMIT 1"
        ), {"uid": u["id"], "m": MONTH}).scalar()
        if exists:
            skipped += 1
            continue
        perf, outline, problem = CONTENT_POOL[i % len(CONTENT_POOL)]
        texts = {"本月业绩情况": perf, "本月工作大纲": outline, "本月遇到的问题": problem}
        # 模板章节可能多于 3 个，多余章节给通用文案
        sections = [
            {"name": n, "text": texts.get(n, "按计划推进，无异常。")}
            for n in section_names
        ]
        content = "\n".join(f"【{s['name']}】{s['text']}" for s in sections)
        rows_to_add.append({
            "t": u["tenant_id"], "uid": u["id"], "un": u["username"], "m": MONTH,
            "title": TITLE, "content": content, "sections": json.dumps(sections, ensure_ascii=False),
            "now": NOW,
        })

    print(f"本月（{MONTH}）待写入月报 {len(rows_to_add)} 条，已有跳过 {skipped} 人")
    if not apply:
        for r in rows_to_add[:5]:
            print(f"  预览: user_id={r['uid']} {r['un']} -> {r['title']}")
        print("预览模式，未写库。加 --apply 实际写入。")
        return

    try:
        for r in rows_to_add:
            conn.execute(text("""
                INSERT INTO perf_month_reports
                    (tenant_id, user_id, username, month, rtype, title, content, sections, status, attachments, comments, created_at, updated_at)
                VALUES
                    (:t, :uid, :un, :m, '月报', :title, :content, :sections, '已提交', '[]', '[]', :now, :now)
            """), r)
        conn.commit()
        print(f"已写入 {len(rows_to_add)} 条月报。")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="实际写库（默认仅预览）")
    args = parser.parse_args()
    seed(args.apply)
