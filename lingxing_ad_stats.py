# -*- coding: utf-8 -*-
"""
页面优化机器人 · SKU 广告数统计测试脚本（领星 spCampaigns 接口）

功能：
  1. 从 product_page_info 抽样记录（SKU + 店铺），优先取已有 has_ad 数据的记录，
     并补充部分 has_ad=0 的记录验证「无广告」是否真实无广告
  2. 调领星「查询广告活动」POST /pb/openapi/newad/spCampaigns
     （sid + offset/length 翻页，X-API-VERSION: 2），拉取店铺全部广告活动名
  3. 用前缀计数函数 count_ads_per_sku（bisect 二分）统计每个 SKU 对应广告数
     （广告名按 SKU 命名，SKU 后可带任意后缀，如 UK-F-110-圣诞）
     正式口径：仅 state=enabled（正在投放）的广告参与计数，paused/archived 不计
  4. 与 product_page_info 现有 has_ad（广告数量）对比，输出对比表 + 明细 CSV

用法：
  python lingxing_ad_stats.py [抽样条数]    # 默认 20（一半有广告数据 + 一半无广告数据）
"""

import csv
import json
import os
import re
import sys
import time
from bisect import bisect_left

import requests

from lingxing_api import BASE_URL, APP_ID, get_access_token, get_amazon_sellers, make_sign

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
TENANT_ID = int(os.getenv("AD_STATS_TENANT_ID", "1"))
# 独立运行时可用首个命令行参数控制抽样上限；被流水线等带参调用时安全回退默认值
try:
    SAMPLE_LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 20
except ValueError:
    SAMPLE_LIMIT = 20
CSV_PATH = os.path.join(OUT_DIR, "ad_stats_result.csv")

ADS_PATH = "/pb/openapi/newad/spCampaigns"
PAGE = 1000          # 单页条数
PAGE_DELAY = 0.3     # 页间隔，规避限流


def _load_all_models() -> None:
    """独立进程加载全部 ORM 模型（同 lingxing_low_star_stats.py）。"""
    import importlib
    import pkgutil

    backend_dir = os.path.join(OUT_DIR, "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    import models as models_pkg
    for info in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"models.{info.name}")


# --------------------------------------------------------------------------- #
# 广告活动接口：POST /pb/openapi/newad/spCampaigns
# 头部 X-API-VERSION: 2（offset 按分页偏移量，从 0 开始）；返回 data 数组 + total
# --------------------------------------------------------------------------- #
def query_campaigns(sid: int, state: str = None, offset: int = 0, length: int = PAGE) -> dict:
    payload = {"sid": int(sid), "offset": offset, "length": length}
    if state:
        payload["state"] = state
    token = get_access_token()
    ts = str(int(time.time()))
    sign = make_sign(payload, token)
    resp = requests.post(
        f"{BASE_URL}{ADS_PATH}",
        params={"app_key": APP_ID, "timestamp": ts, "sign": sign},
        json=payload,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "X-API-VERSION": "2"},
        timeout=60,
    ).json()
    if str(resp.get("code")) not in ("0", "200"):
        raise RuntimeError(f"{ADS_PATH} 返回异常: {json.dumps(resp, ensure_ascii=False)[:200]}")
    return resp


def pull_all_campaigns(sid: int) -> list:
    """拉取店铺全部广告活动（offset/length 翻页，直到取满 total）。"""
    rows, offset = [], 0
    while True:
        body = query_campaigns(sid, offset=offset, length=PAGE)
        data = body.get("data") or []
        rows.extend(data)
        total = int(body.get("total") or 0)
        if len(data) < PAGE or len(rows) >= total:
            break
        offset += PAGE
        time.sleep(PAGE_DELAY)
    return rows


# --------------------------------------------------------------------------- #
# 前缀计数：SKU 作为广告名前缀出现次数（用户提供函数，逻辑保持不变）
# --------------------------------------------------------------------------- #
def count_ads_per_sku(sku_list, ad_list):
    """
    统计每个 SKU 作为前缀，在广告名列表中出现的次数

    :param sku_list: SKU 列表，如 ['USA-E-717', 'USA-E-691']
    :param ad_list:  广告名列表，如 ['USA-E-717z', 'USA-E-717sb']
    :return: 字典，如 {'USA-E-717': 2}
    """
    # 排序广告名（时间复杂度 O(m log m)）
    sorted_ads = sorted(ad_list)
    result = {}

    for sku in sku_list:
        # 左边界：第一个 >= sku 的位置
        left = bisect_left(sorted_ads, sku)
        # 右边界：第一个 >= sku + '\uffff' 的位置（即所有以 sku 开头的字符串都小于这个值）
        right = bisect_left(sorted_ads, sku + '\uffff')

        count = right - left
        if count > 0:
            result[sku] = count

    return result


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def normalize(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def main():
    _load_all_models()
    from database.database import SessionLocal
    from sqlalchemy import text

    n_with = (SAMPLE_LIMIT + 1) // 2   # 一半抽 has_ad>0 的记录
    db = SessionLocal()
    try:
        rows_with = db.execute(text(
            "SELECT id, sku, store, has_ad FROM product_page_info "
            "WHERE deleted_at IS NULL AND tenant_id = :tid AND has_ad > 0 "
            "ORDER BY id LIMIT :lim"
        ), {"tid": TENANT_ID, "lim": n_with}).mappings().fetchall()
        rows_zero = db.execute(text(
            "SELECT id, sku, store, has_ad FROM product_page_info "
            "WHERE deleted_at IS NULL AND tenant_id = :tid AND (has_ad IS NULL OR has_ad = 0) "
            "ORDER BY id LIMIT :lim"
        ), {"tid": TENANT_ID, "lim": SAMPLE_LIMIT - len(rows_with)}).mappings().fetchall()
    finally:
        db.close()
    rows = list(rows_with) + list(rows_zero)
    print(f"抽样 product_page_info 记录 {len(rows)} 条"
          f"（有广告数据 {len(rows_with)} + 无广告数据 {len(rows_zero)}，租户 {TENANT_ID}）")
    if not rows:
        print("无数据可测，结束")
        return

    # 2. 店铺名 → 领星 sid
    sellers = get_amazon_sellers()
    name_to_sid, nname_to_sid = {}, {}
    for s in sellers:
        sid = s.get("sid")
        nm = (s.get("name") or s.get("seller_name") or "").strip()
        if nm and sid:
            name_to_sid.setdefault(nm, int(sid))
            nname_to_sid.setdefault(normalize(nm), int(sid))

    unmatched = {r["store"] for r in rows
                 if (r["store"] or "").strip() not in name_to_sid
                 and normalize(r["store"]) not in nname_to_sid}
    if unmatched:
        print(f"警告：{len(unmatched)} 个店铺未匹配到领星 sid: {sorted(unmatched)}")

    involved_sids = sorted({name_to_sid.get((r['store'] or '').strip())
                            or nname_to_sid.get(normalize(r['store']))
                            for r in rows} - {None})
    print(f"涉及领星店铺 {len(involved_sids)} 个: {involved_sids}，拉取 spCampaigns 广告活动...")

    # 3. 拉取涉及店铺的全部广告活动名
    ads_by_sid = {}
    for sid in involved_sids:
        t0 = time.time()
        data = pull_all_campaigns(sid)
        ads_by_sid[sid] = data
        states = {}
        for c in data:
            states[c.get("state") or "?"] = states.get(c.get("state") or "?", 0) + 1
        print(f"  sid={sid} 广告活动 {len(data)} 个（{time.time() - t0:.1f}s）状态分布 {states}")

    # 4. 前缀计数：按店铺分组统计（正式口径：仅 enabled 正在投放的广告参与计数）
    def count_for_store(store):
        sid = name_to_sid.get((store or "").strip()) or nname_to_sid.get(normalize(store))
        if sid is None:
            return {}, 0
        enabled_names = [c.get("name") or "" for c in ads_by_sid.get(sid) or []
                         if c.get("state") == "enabled"]
        skus = [(r["sku"] or "").strip() for r in rows
                if (r["store"] or "").strip() == (store or "").strip()
                or normalize(r["store"]) == normalize(store)]
        return count_ads_per_sku([s for s in skus if s], enabled_names), sid

    stores = []
    seen = set()
    for r in rows:
        st = (r["store"] or "").strip()
        if st and st not in seen:
            seen.add(st)
            stores.append(st)
    counts_by_store = {}
    sid_by_store = {}
    for st in stores:
        counts_by_store[st], sid_by_store[st] = count_for_store(st)

    # 5. 对比输出（同时给出状态口径拆分：全部 / 仅enabled / enabled+paused，定位旧数据口径）
    results = []
    match_cnt = 0
    compared = 0
    for r in rows:
        store = (r["store"] or "").strip()
        sku = (r["sku"] or "").strip()
        sid = sid_by_store.get(store)
        campaigns = ads_by_sid.get(sid) or [] if sid else []
        hit = [c for c in campaigns if (c.get("name") or "").startswith(sku)]
        cnt_enabled = counts_by_store.get(store, {}).get(sku, 0)   # 正式口径：仅 enabled
        cnt_all = len(hit)                                         # 参考口径：全部状态
        cnt_ep = sum(1 for c in hit if c.get("state") in ("enabled", "paused"))  # 参考
        old = int(r["has_ad"] or 0)
        rec = {
            "id": r["id"], "sku": sku, "store": store,
            "旧has_ad": old,
            "新-仅enabled": cnt_enabled, "新-全部(参考)": cnt_all, "新-enabled+paused(参考)": cnt_ep,
            "命中广告名": "", "说明": "",
        }
        if old == cnt_enabled:
            match_cnt += 1
        compared += 1
        if cnt_all:
            names = sorted(c.get("name") or "" for c in hit)
            rec["命中广告名"] = " | ".join(names[:5]) + (" ..." if len(names) > 5 else "")
        if sid is None:
            rec["说明"] = "店铺未匹配sid"
        results.append(rec)

    print("\n" + "=" * 130)
    print(f"{'ID':<5} {'SKU':<18} {'店铺':<14} {'旧':>4} {'enabled':>8} {'全部(参考)':>10} {'en+paused':>9}  命中广告名")
    print("-" * 130)
    for rec in results:
        flag = "✓" if rec["旧has_ad"] == rec["新-仅enabled"] else "✗"
        print(f"{rec['id']:<5} {rec['sku'][:18]:<18} {rec['store'][:14]:<14} "
              f"{rec['旧has_ad']:>4} {rec['新-仅enabled']:>8} {rec['新-全部(参考)']:>10} "
              f"{rec['新-enabled+paused(参考)']:>9}  {flag} {rec['命中广告名']} {rec['说明']}")
    print("-" * 130)
    print(f"可对比 {compared} 条，正式口径（仅 enabled 正在投放）一致 {match_cnt} 条，"
          f"不一致 {compared - match_cnt} 条（含快照时点差与历史未回填记录）")

    with open(CSV_PATH, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    print(f"明细已写入: {CSV_PATH}")


if __name__ == "__main__":
    main()
