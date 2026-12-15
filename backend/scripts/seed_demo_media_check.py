# -*- coding: utf-8 -*-
"""为正式库中的演示租户（tenant_id=6，用户 demo）播种「媒体检测中心」演示数据。

覆盖内容：
1. 检测批次（media_check_runs）+ 检测结果（media_check_results）：
   覆盖 正常 / 申请中 / 缺视频 / 缺图片 / 缺A+ / 全缺 / 验证码拦截 / 详情页不存在 / 检测异常。
2. 一条「申请中」演示单（media_requests，stage=待提交，系统自动检测建单），
   对应产品 D6-CP-00001 的两行结果显示「申请中」，其余缺失行保留可演示「一键申请建单」。

安全约束：只 INSERT tenant_id=6 的数据，不改不删任何现有行；
媒体检测结果表已有该租户数据时整体跳过（幂等，可重复执行）。

用法：
    python scripts/seed_demo_media_check.py            # 预览将要写入的数据
    python scripts/seed_demo_media_check.py --apply    # 实际写库
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta

import pymysql

# 连接参数：默认读 backend/.env 的正式库配置（与 config.py 默认一致），可用环境变量覆盖
DB_HOST = os.getenv("DB_HOST", "115.190.250.14")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "bxhs_ai_assistance")
DB_PASSWORD = os.getenv("DB_PASSWORD", "bxhsaiRoot@123")
DB_NAME = os.getenv("DB_NAME", "bxhs_ai_assistance")

TENANT_ID = 6

# 站点 → 实际检测站点（与 media_gap_service.check_site_of 一致，英国/澳/加独立检测）
def check_site_of(site):
    return site

# ==================== 演示数据定义 ====================
# (结果序号, 产品ID, 产品编码, ASIN, 站点, status, has_video, image_count, has_aplus, aplus_modules, 备注)
# 状态设计：
#   正常×4 / 申请中×1（视频单）/ 缺视频×2 / 缺图片×2 / 缺A+×2 / 全缺×2 / 拦截×1 / 不存在×1 / 异常×1
RESULTS = [
    # S1: 17476 iPhone壳 美国站 —— 缺视频，且有演示申请单 → 申请中
    (1, 17476, "D6-CP-00001", "D6B0FCXPJZS1", "美国", "ok", 0, 6, 1, 4, ""),
    # S2: 17476 英国站 —— 全部齐全 → 正常
    (2, 17476, "D6-CP-00001", "D6B0FCXPJZS2", "英国", "ok", 1, 7, 1, 5, ""),
    # S3: 17477 充电器 澳洲站 —— 缺A+
    (3, 17477, "D6-CP-00002", "D6B0FCXPJZS3", "澳大利亚", "ok", 1, 6, 0, 0, ""),
    # S4: 17477 加拿大站 —— 正常
    (4, 17477, "D6-CP-00002", "D6B0FCXPJZS4", "加拿大", "ok", 1, 5, 1, 3, ""),
    # S5: 17477 美国站 —— 缺视频+缺A+
    (5, 17477, "D6-CP-00002", "D6B0FCXPJZS5", "美国", "ok", 0, 6, 0, 0, ""),
    # S6: 17478 AirPods套 英国站 —— 正常
    (6, 17478, "D6-CP-00003", "D6B0FCXPJZS6", "英国", "ok", 1, 6, 1, 6, ""),
    # S7: 17478 美国站 —— 验证码拦截
    (7, 17478, "D6-CP-00003", "D6B0FCXPJZS7", "美国", "blocked", 0, 0, 0, 0, "Amazon 返回验证码，已重试 2 次仍被拦截"),
    # S8: 17479 iPad类纸膜 美国站 —— 正常
    (8, 17479, "D6-CP-00004", "D6B0FCXPJZS8", "美国", "ok", 1, 5, 1, 4, ""),
    # S9: 17479 英国站 —— 详情页不存在
    (9, 17479, "D6-CP-00004", "D6B0FCXPJZS9", "英国", "not_found", 0, 0, 0, 0, "详情页返回 404（可能已下架）"),
    # S10: 17480 扩展坞 美国站 —— 缺主图
    (10, 17480, "D6-CP-00005", "D6B0FCXPJZ10", "美国", "ok", 1, 0, 1, 3, ""),
    # S11: 17481 车载支架 英国站 —— 缺视频
    (11, 17481, "D6-CP-00006", "D6B0FCXPJZ11", "英国", "ok", 0, 7, 1, 4, ""),
    # S12: 17482 充电宝 美国站 —— 全缺
    (12, 17482, "D6-CP-00007", "D6B0FCXPJZ12", "美国", "ok", 0, 0, 0, 0, ""),
    # S13: 17483 表带 澳洲站 —— 缺A+
    (13, 17483, "D6-CP-00008", "D6B0FCXPJZ13", "澳大利亚", "ok", 1, 7, 0, 0, ""),
    # S14: 17484 钢化膜套装 美国站 —— 检测异常
    (14, 17484, "D6-AC-00001", "D6B0FCXPJZ14", "美国", "error", 0, 0, 0, 0, "页面加载超时（30s），建议重测"),
    # S15: 17485 数据线 英国站 —— 全缺
    (15, 17485, "D6-AC-00002", "D6B0FCXPJZ15", "英国", "ok", 0, 0, 0, 0, ""),
    # S16: 17486 贴膜工具包 澳洲站 —— 缺主图
    (16, 17486, "D6-AC-00003", "D6B0FCXPJZ16", "澳大利亚", "ok", 1, 0, 1, 2, ""),
]

RUN_STARTED = datetime.now() - timedelta(days=1)  # 昨天下午跑的一轮全量检测


def build_run_row():
    start = RUN_STARTED.replace(hour=14, minute=0, second=0, microsecond=0)
    finish = start + timedelta(minutes=26)
    summary = {
        "video_created": 1, "image_created": 0, "aplus_created": 0,
        "skipped_images": [], "skipped_aplus": [], "inconclusive": 0,
    }
    return {
        "tenant_id": TENANT_ID, "trigger_type": "manual_all", "status": "finished",
        "total_targets": len(RESULTS), "scanned": len(RESULTS), "created_tasks": 1,
        "summary": json.dumps(summary, ensure_ascii=False),
        "started_at": start, "finished_at": finish,
    }


def result_checked_at(seq):
    """逐行错开检测时间，模拟 6 并发跑 26 分钟。"""
    base = RUN_STARTED.replace(hour=14, minute=0, second=0, microsecond=0)
    return base + timedelta(seconds=90 * seq + 30)


def build_request_row(product):
    """演示申请单：产品 17476 的产品展示视频（stage=待提交 → 页面显示申请中）。"""
    pid, code, name, img = product
    items = [
        {"pp_id": 23439, "store_id": 136, "platform": "amazon", "sku": "D6-USA-E-001",
         "store_name": "TechGuard-US", "site": "美国", "asin": "D6B0FCXPJZS1",
         "offer_id": "D6-USA-E-001", "has_asin": True, "has_credentials": True},
        {"pp_id": 23440, "store_id": 137, "platform": "amazon", "sku": "D6-UK-A-001",
         "store_name": "TechGuard-UK", "site": "英国", "asin": "D6B0FCXPJZS2",
         "offer_id": "D6-UK-A-001", "has_asin": True, "has_credentials": True},
    ]
    created = result_checked_at(1)
    return {
        "tenant_id": TENANT_ID, "seq": "",  # 落库时取 no
        "product_id": pid, "product_code": code, "product_name": name,
        "product_image": img, "platform": "amazon",
        "platform_items": json.dumps(items, ensure_ascii=False),
        "demand_types": json.dumps(["产品展示视频"], ensure_ascii=False),
        "demand_type": "产品展示视频",
        "description": "每周自动检测无视频",
        "ref_images": json.dumps([img] if img else [], ensure_ascii=False),
        "ratio": "9:16", "resolution": "0.3", "duration": 15,
        "video_type": "产品展示", "stage": "待提交",
        "submitter_name": "系统自动检测",
        "created_at": created, "updated_at": created,
    }


def q1(sql, params=()):
    """执行并返回首行（无行返回 None）。"""
    CURSOR.execute(sql, params)
    return CURSOR.fetchone()


def preview(conn):
    print(f"目标库: {DB_HOST}:{DB_PORT}/{DB_NAME}  租户: {TENANT_ID}")
    exists = q1(
        "SELECT COUNT(*) FROM media_check_results WHERE tenant_id=%s", (TENANT_ID,)
    )[0]
    print(f"现有检测结果行数: {exists}（>0 时跳过播种）")
    print("\n将写入检测批次:")
    run = build_run_row()
    print(f"  trigger={run['trigger_type']} status={run['status']} "
          f"total={run['total_targets']} scanned={run['scanned']} "
          f"created_tasks={run['created_tasks']} started={run['started_at']}")
    print("\n将写入检测结果:")
    for r in RESULTS:
        _, pid, code, asin, site, status, hv, ic, ha, am, detail = r
        print(f"  {asin} {site:<5} {status:<9} video={hv} imgs={ic} aplus={ha}({am}) {code}")
    print("\n将写入申请单: 产品 D6-CP-00001 「产品展示视频」stage=待提交")


def apply(conn):
    exists = q1(
        "SELECT COUNT(*) FROM media_check_results WHERE tenant_id=%s", (TENANT_ID,)
    )[0]
    if exists:
        print(f"租户 {TENANT_ID} 已有 {exists} 条检测结果，跳过播种（幂等）")
        return

    run = build_run_row()
    CURSOR.execute(
        "INSERT INTO media_check_runs (tenant_id, trigger_type, status, total_targets,"
        " scanned, created_tasks, summary, started_at, finished_at, created_at)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
        (run["tenant_id"], run["trigger_type"], run["status"], run["total_targets"],
         run["scanned"], run["created_tasks"], run["summary"],
         run["started_at"], run["finished_at"]),
    )
    run_id = CURSOR.lastrowid
    print(f"检测批次 run_id={run_id}")

    for r in RESULTS:
        _, pid, code, asin, site, status, hv, ic, ha, am, detail = r
        CURSOR.execute(
            "INSERT INTO media_check_results (run_id, tenant_id, product_id, product_code,"
            " check_site, site, asin, status, has_video, image_count, has_aplus,"
            " aplus_modules, detail, checked_at, created_at)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
            (run_id, TENANT_ID, pid, code, check_site_of(site), site, asin, status,
             hv, ic, ha, am, detail, result_checked_at(r[0])),
        )
    print(f"检测结果 {len(RESULTS)} 行")

    # 演示申请单（产品展示视频，待提交）
    prow = q1(
        "SELECT id, product_code, name, main_image FROM products"
        " WHERE id=17476 AND tenant_id=%s AND deleted_at IS NULL", (TENANT_ID,)
    )
    if prow:
        req = build_request_row(prow)
        next_no = q1(
            "SELECT COALESCE(MAX(no),0)+1 FROM media_requests WHERE tenant_id=%s",
            (TENANT_ID,),
        )[0]
        CURSOR.execute(
            "INSERT INTO media_requests (tenant_id, no, seq, product_id, product_code,"
            " product_name, product_image, platform, platform_items, demand_types,"
            " demand_type, description, prompt, ref_images, ratio, resolution, duration,"
            " video_type, stage, submitter_id, submitter_name, created_at, updated_at)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'',%s,%s,%s,%s,%s,%s,"
            " NULL,%s,%s,%s)",
            (TENANT_ID, next_no, str(next_no), req["product_id"], req["product_code"],
             req["product_name"], req["product_image"], req["platform"],
             req["platform_items"], req["demand_types"], req["demand_type"],
             req["description"], req["ref_images"], req["ratio"], req["resolution"],
             req["duration"], req["video_type"], req["stage"], req["submitter_name"],
             req["created_at"], req["updated_at"]),
        )
        request_id = CURSOR.lastrowid
        CURSOR.execute(
            "INSERT INTO media_request_logs (tenant_id, request_id, actor_id, actor_name,"
            " action, note) VALUES (%s,%s,NULL,%s,%s,%s)",
            (TENANT_ID, request_id, "系统自动检测", "自动检测建单",
             "媒体检测自动建单：产品展示视频；目标 SKU 2 个"),
        )
        print(f"申请单 request_id={request_id} no={next_no}（产品展示视频 / 待提交）")

    conn.commit()
    print("✅ 演示数据播种完成")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际写库（默认仅预览）")
    args = ap.parse_args()

    global CURSOR
    conn = pymysql.connect(
        host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASSWORD,
        database=DB_NAME, charset="utf8mb4", autocommit=False,
    )
    CURSOR = conn.cursor()
    try:
        if args.apply:
            apply(conn)
        else:
            preview(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
