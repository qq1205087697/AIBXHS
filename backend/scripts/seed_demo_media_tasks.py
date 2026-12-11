# -*- coding: utf-8 -*-
"""为正式库中的演示租户（tenant_id=6，用户 demo）播种「媒体任务中心」演示数据。

覆盖媒体任务中心 7 个阶段中当时缺失的「待生成 / 已生成 / 待确认 / 待高清 / 待上传」，
已有阶段（待提交、已上传等旧单据）不改动。成片地址复用租户内产品已绑定的真实 TOS 视频地址，
保证列表与详情页可直接播放。

安全约束：只 INSERT tenant_id=6 的数据，不改不删任何现有行；
以 submitter_name='演示' 为幂等标记，已有演示数据时整体跳过（可重复执行）。

用法：
    python scripts/seed_demo_media_tasks.py            # 预览将要写入的数据
    python scripts/seed_demo_media_tasks.py --apply    # 实际写库
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta

import pymysql

DB_HOST = os.getenv("DB_HOST", "115.190.250.14")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "bxhs_ai_assistance")
DB_PASSWORD = os.getenv("DB_PASSWORD", "bxhsaiRoot@123")
DB_NAME = os.getenv("DB_NAME", "bxhs_ai_assistance")

TENANT_ID = 6

NOW = datetime.now()


def fake_platform_items(asin_prefix):
    """演示 SKU 条目（与媒体检测建单同一格式；仅展示用，不触发真实上传）。"""
    return [
        {"pp_id": 23450, "store_id": 136, "platform": "amazon", "sku": "D6-USA-E-001",
         "store_name": "TechGuard-US", "site": "美国", "asin": asin_prefix + "-US",
         "offer_id": "D6-USA-E-001", "has_asin": True, "has_credentials": True},
        {"pp_id": 23451, "store_id": 137, "platform": "amazon", "sku": "D6-UK-A-001",
         "store_name": "TechGuard-UK", "site": "英国", "asin": asin_prefix + "-UK",
         "offer_id": "D6-UK-A-001", "has_asin": True, "has_credentials": True},
    ]


def day(h=0, m=0):
    return (NOW - timedelta(days=1)).replace(hour=h, minute=m, second=0, microsecond=0)


# (产品编码, 需求类型, 阶段, 标题备注, 额外字段 dict)
# 阶段设计：待生成×1 / 已生成×1 / 待确认×1 / 待高清×1 / 待上传×1
DEMO_ROWS = [
    ("D6-CP-00001", "口播带货视频", "待生成", "演示：已提交待美工生成（含提示词）", {
        "ratio": "9:16", "resolution": "0.5", "duration": 15, "video_type": "口播带货",
        "prompt": "[目标语言]：英语口播\n[情节]：办公室场景中，一款磁吸手机壳被一只手拿起，"
                  "手机靠近后咔哒一声磁吸贴合，展示吸附牢固\n[模特]：年轻女性手部出镜\n"
                  "[环境]：明亮简约的办公桌面\n[音乐]：轻快科技感背景乐",
    }),
    ("D6-CP-00003", "产品展示视频", "已生成", "演示：AI 已生成成片，待美工自审", {
        "ratio": "9:16", "resolution": "0.5", "duration": 15, "video_type": "产品展示",
        "gen_time": day(10, 30),
    }),
    ("D6-CP-00004", "口播带货视频", "待确认", "演示：美工审核通过，待运营确认", {
        "ratio": "9:16", "resolution": "0.5", "duration": 15, "video_type": "口播带货",
        "gen_time": day(10, 0), "reviewer_name": "demo", "reviewer_at": day(11, 0),
    }),
    ("D6-CP-00005", "产品展示视频", "待高清", "演示：运营已确认，待提交高清处理", {
        "ratio": "9:16", "resolution": "0.5", "duration": 15, "video_type": "产品展示",
        "gen_time": day(9, 16), "reviewer_name": "demo", "reviewer_at": day(11, 30),
    }),
    ("D6-CP-00006", "口播带货视频", "待上传", "演示：高清完成并已绑定产品，可直接上传平台", {
        "ratio": "9:16", "resolution": "0.5", "duration": 15, "video_type": "口播带货",
        "gen_time": day(9, 10), "hd_time": day(12, 0),
        "reviewer_name": "demo", "reviewer_at": day(11, 45),
        "bind_status": "已通过",
    }),
]


def q1(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchone()


def pick_video_url(cur, code):
    """取该产品已绑定视频列表中的第一个真实 URL，找不到再退回租户内任一产品视频。"""
    row = q1(cur, "SELECT videos FROM products WHERE tenant_id=%s AND product_code=%s "
                  "AND deleted_at IS NULL AND videos LIKE '%%http%%'", (TENANT_ID, code))
    if row and row[0]:
        try:
            urls = json.loads(row[0])
            if urls:
                return urls[0]
        except Exception:
            pass
    row = q1(cur, "SELECT videos FROM products WHERE tenant_id=%s AND deleted_at IS NULL "
                  "AND videos LIKE '%%http%%' LIMIT 1", (TENANT_ID,))
    if row and row[0]:
        try:
            urls = json.loads(row[0])
            if urls:
                return urls[0]
        except Exception:
            pass
    return None


def preview(cur):
    print(f"目标库: {DB_HOST}:{DB_PORT}/{DB_NAME}  租户: {TENANT_ID}")
    exists = q1(cur, "SELECT COUNT(*) FROM media_requests WHERE tenant_id=%s "
                     "AND submitter_name='演示' AND deleted_at IS NULL", (TENANT_ID,))[0]
    print(f"现有演示单据行数: {exists}（>0 时跳过播种）")
    print("\n将写入媒体任务中心单据:")
    for code, dtype, stage, note, extra in DEMO_ROWS:
        print(f"  {code} {dtype} → {stage}  {note}")
    print("\n成片地址来源: 租户内产品已绑定的真实 TOS 视频 URL")


def apply(conn, cur):
    exists = q1(cur, "SELECT COUNT(*) FROM media_requests WHERE tenant_id=%s "
                     "AND submitter_name='演示' AND deleted_at IS NULL", (TENANT_ID,))[0]
    if exists:
        print(f"租户 {TENANT_ID} 已有 {exists} 条演示单据，跳过播种（幂等）")
        return

    next_no = q1(cur, "SELECT COALESCE(MAX(no),0)+1 FROM media_requests WHERE tenant_id=%s",
                 (TENANT_ID,))[0]

    for code, dtype, stage, note, extra in DEMO_ROWS:
        prow = q1(cur, "SELECT id, product_code, name, main_image FROM products "
                       "WHERE tenant_id=%s AND product_code=%s AND deleted_at IS NULL",
                  (TENANT_ID, code))
        if not prow:
            print(f"  跳过 {code}：产品不存在")
            continue
        pid, pcode, pname, pimg = prow
        url = pick_video_url(cur, code)
        media_url = url if stage in ("已生成", "待确认", "待高清", "待上传") else None
        hd_url = url if stage == "待上传" else None
        items = json.dumps(fake_platform_items(pcode), ensure_ascii=False)
        submit_time = day(8, 9)
        cur.execute(
            "INSERT INTO media_requests (tenant_id, no, seq, product_id, product_code,"
            " product_name, product_image, platform, platform_items, demand_types,"
            " demand_type, description, prompt, ref_images, ratio, resolution, duration,"
            " video_type, stage, gen_time, media_url, hd_url, hd_time, bind_status,"
            " submitter_id, submitter_name, submit_time, reviewer_name, reviewer_at,"
            " created_at, updated_at)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
            " %s,%s,%s,%s,%s,NULL,'演示',%s,%s,%s,%s,%s)",
            (TENANT_ID, next_no, str(next_no), pid, pcode, pname, pimg, "amazon", items,
             json.dumps([dtype], ensure_ascii=False), dtype, note,
             extra.get("prompt") or "",
             json.dumps([pimg] if pimg else [], ensure_ascii=False),
             extra.get("ratio"), extra.get("resolution"), extra.get("duration"),
             extra.get("video_type"), stage,
             extra.get("gen_time"), media_url, hd_url, extra.get("hd_time"),
             extra.get("bind_status"),
             submit_time, extra.get("reviewer_name"), extra.get("reviewer_at"),
             submit_time, submit_time),
        )
        rid = cur.lastrowid
        logs = [("运营提报", f"演示提报：{dtype}；目标 SKU 2 个"),
                ("提交生成", "进入待生成队列")]
        if media_url:
            logs.append(("成片上传", "AI 生成成片已上传，进入「已生成」审核"))
        if stage in ("待确认", "待高清", "待上传"):
            logs.append(("美工审核", "成片审核通过，转运营确认"))
        if stage in ("待高清", "待上传"):
            logs.append(("运营确认", "运营确认通过，进入待高清"))
        if stage == "待上传":
            logs.append(("高清完成", "高清成片已生成并绑定产品"))
        for action, notetxt in logs:
            cur.execute(
                "INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name,"
                " action, note) VALUES (%s,%s,NULL,%s,%s,%s)",
                (TENANT_ID, rid, "演示", action, notetxt[:1000]),
            )
        print(f"  ✓ no={next_no} {pcode} {dtype} → {stage} (id={rid})")
        next_no += 1

    conn.commit()
    print("✅ 媒体任务中心演示数据播种完成")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际写库（默认仅预览）")
    args = ap.parse_args()

    conn = pymysql.connect(host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASSWORD,
                           database=DB_NAME, charset="utf8mb4", autocommit=False)
    cur = conn.cursor()
    try:
        if args.apply:
            apply(conn, cur)
        else:
            preview(cur)
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
