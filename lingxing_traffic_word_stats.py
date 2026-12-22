# -*- coding: utf-8 -*-
"""
页面优化机器人 · 反查流量词回填脚本（领星网页版网关 gw.lingxingerp.com）

功能：
  1. test 模式：单 ASIN 测试——打印反查流量词全部结果（与网页版「词频分析」对照），
     并显示按规则挑选的不超过 5 组流量词
  2. run 模式：正式功能——运行待评分队列（pending_rating=1），逐条反查流量词，
     挑选不超过 5 组回填 product_page_info.traffic_keywords；只读队列状态，
     不修改 pending_rating，无数据的记录跳过不写

流量词挑选规则：优先 is_traffic=1 的词，按月搜索量降序取前 5 组

匹配链路：店铺名 → 领星 sid → 广告账号 profile_id（官方 /basicOpen/baseData/account/list）
         店铺名尾段 → country（ASIN 所在站点）

用法：
  python lingxing_traffic_word_stats.py test B0CFL3KJ5S          # 单 ASIN 测试
  python lingxing_traffic_word_stats.py test B0CFL3KJ5S US 70291109322335   # 指定站点与账号
  python lingxing_traffic_word_stats.py run                      # 运行待评分队列
"""

import os
import re
import sys
import time

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
TENANT_ID = int(os.getenv("TRAFFIC_WORD_TENANT_ID", "1"))
WORD_LIMIT = 5


def _load_backend() -> None:
    backend_dir = os.path.join(OUT_DIR, "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    import importlib
    import pkgutil
    import models as models_pkg
    for info in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"models.{info.name}")


def normalize(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def store_tail_country(store: str) -> str:
    """店铺名尾段 → 国家码：F-USA → US、LaVenty-EU-UK → UK、D-EU-DE → DE。"""
    name = str(store or "").strip()
    tail = name.rsplit("-", 1)[-1] if "-" in name else name[-2:]
    tail = tail.upper()
    return {"USA": "US"}.get(tail, tail)


def build_store_sid_map():
    from lingxing_api import get_amazon_sellers
    sellers = get_amazon_sellers()
    name_to_sid, nname_to_sid = {}, {}
    for s in sellers:
        sid = s.get("sid")
        nm = (s.get("name") or s.get("seller_name") or "").strip()
        if nm and sid:
            name_to_sid.setdefault(nm, str(sid))
            nname_to_sid.setdefault(normalize(nm), str(sid))
    return name_to_sid, nname_to_sid


def resolve_record(r, name_to_sid, nname_to_sid, profile_map):
    """记录 → (country, profile_id)；无法解析返回 (None, None, 原因)。"""
    from services.lingxing_web_service import LingxingWebError  # noqa: F401
    store = (r["store"] or "").strip()
    sid = name_to_sid.get(store) or nname_to_sid.get(normalize(store))
    if sid is None:
        return None, None, "店铺未匹配领星sid"
    profile_id = profile_map.get(sid)
    if profile_id is None:
        return None, None, f"sid={sid} 无广告账号profile_id"
    return store_tail_country(store), profile_id, ""


def test_mode(asin: str, country_arg: str = "", profile_arg: str = ""):
    """单 ASIN 测试：打印全部反查结果与挑选的流量词，与网页版对照。"""
    _load_backend()
    from services.lingxing_web_service import LingxingWebError, query_traffic_words, pick_traffic_words

    asin = asin.strip().upper()
    country, profile_id = country_arg.strip().upper(), profile_arg.strip()

    # 未显式指定时，从数据库解析（店铺→sid→profile_id），并带出记录用于评分
    record = None
    db_hint = ""
    if not country or not profile_id:
        from database.database import SessionLocal
        from sqlalchemy import text
        db = SessionLocal()
        try:
            record = db.execute(text(
                "SELECT id, sku, asin, store, title, bullet_points, product_description, "
                "keywords, image_count, has_ad, has_aplus, has_video FROM product_page_info "
                "WHERE deleted_at IS NULL AND tenant_id = :tid AND asin = :asin LIMIT 1"
            ), {"tid": TENANT_ID, "asin": asin}).mappings().first()
        finally:
            db.close()
        if record is None:
            print(f"数据库中未找到 ASIN {asin} 的记录，请显式传入国家与profile_id")
            sys.exit(1)
        name_to_sid, nname_to_sid = build_store_sid_map()
        profile_map = _profile_map()
        country, profile_id, err = resolve_record(record, name_to_sid, nname_to_sid, profile_map)
        db_hint = f"（记录 id={record['id']} sku={record['sku']} 店铺={record['store']}）"
        if err:
            print(f"解析失败: {err}")
            sys.exit(1)

    print(f"ASIN={asin}  国家={country}  profile_id={profile_id}  {db_hint}\n")
    rows = query_traffic_words(asin, country, profile_id)
    print(f"反查返回 {len(rows)} 条关键词：")
    print(f"{'关键词':<40} {'月搜索量':>8} {'流量词':>5} {'长尾':>4} {'自然页/位':>10}")
    print("-" * 80)
    for it in sorted(rows, key=lambda x: int(x.get("month_searchs") or 0), reverse=True):
        np_ = it.get("nature_page") or "-"
        nr_ = it.get("nature_rank") or "-"
        print(f"{str(it.get('keyword'))[:40]:<40} {it.get('month_searchs') or 0:>8} "
              f"{it.get('is_traffic')!s:>5} {it.get('is_long_tail')!s:>4} {np_ + '/' + nr_:>10}")

    picked = pick_traffic_words(rows, limit=WORD_LIMIT)
    print(f"\n挑选的流量词（≤{WORD_LIMIT} 组）: {'、'.join(picked) if picked else '（无）'}")

    # 评分明细（需要库中有该记录且有流量词）
    if record is not None and rows:
        from services.listing_scoring_service import score_record
        scores = score_record(rows, dict(record))
        emb = scores["_embedding_detail"]
        print(f"\n===== 评分结果 =====")
        print(f"埋词四维度（0-100）: 覆盖 {emb['dimensions']['coverage']} + 位置 {emb['dimensions']['position']}"
              f" + 词频健康 {emb['dimensions']['frequency']} + 结构 {emb['dimensions']['structure']}"
              f" = {emb['total_score']}")
        print(f"字段覆盖（0-100）: {emb['field_coverage']}")
        if emb.get("top_missing"):
            print(f"未覆盖词: {', '.join(d['keyword'] for d in emb['top_missing'])}")
        print(f"\n各评分字段（10分制）:")
        print(f"  埋词综合 {scores['keywords_rating']} | 标题 {scores['title_rating']} | "
              f"五点 {scores['description_rating']} | 产品描述 {scores['product_description_rating']}")
        print(f"  广告 {scores['ad_rating']} | 图片 {scores['image_rating']} | "
              f"A+ {scores['aplus_rating']} | 视频 {scores['video_rating']}")


def _profile_map():
    from services.lingxing_web_service import get_account_profile_map
    return get_account_profile_map()


def run_mode():
    """正式功能：运行待评分队列，回填 traffic_keywords（≤5 组），不改 pending_rating。"""
    _load_backend()
    from database.database import SessionLocal
    from sqlalchemy import text
    from services.lingxing_web_service import LingxingWebError, fetch_traffic_keywords

    db = SessionLocal()
    try:
        rows = db.execute(text(
            "SELECT id, sku, asin, store, traffic_keywords, title, bullet_points, "
            "product_description, keywords, image_count, has_ad, has_aplus, has_video "
            "FROM product_page_info "
            "WHERE deleted_at IS NULL AND tenant_id = :tid AND pending_rating = 1 "
            "AND asin IS NOT NULL AND asin != ''"
        ), {"tid": TENANT_ID}).mappings().fetchall()
    finally:
        db.close()

    print(f"待评分队列共 {len(rows)} 条，开始反查流量词并评分...\n")
    if not rows:
        return

    from services.listing_scoring_service import score_record
    from services.lingxing_web_service import pick_traffic_words, query_traffic_words

    name_to_sid, nname_to_sid = build_store_sid_map()
    profile_map = _profile_map()
    ok = empty = failed = 0
    t_start = time.time()
    updates = []   # (id, traffic_keywords, scores dict)
    for r in rows:
        country, profile_id, err = resolve_record(r, name_to_sid, nname_to_sid, profile_map)
        label = f"id={r['id']} sku={r['sku']} asin={r['asin']} 店铺={r['store']}"
        if err:
            failed += 1
            print(f"[失败] {label}: {err}")
            continue
        try:
            raw_rows = query_traffic_words(r["asin"], country, profile_id)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[失败] {label}: {type(e).__name__}: {str(e)[:90]}")
            continue
        if not raw_rows:
            empty += 1
            print(f"[无数据] {label}（{country}/{profile_id}）")
            continue
        words = pick_traffic_words(raw_rows, limit=WORD_LIMIT)
        scores = score_record(raw_rows, dict(r))
        ok += 1
        updates.append((r["id"], "、".join(words), scores))
        print(f"[成功] {label}: 流量词 {'、'.join(words)}")
        print(f"       评分: 埋词综合 {scores['keywords_rating']} | 标题 {scores['title_rating']} | "
              f"五点 {scores['description_rating']} | 描述 {scores['product_description_rating']} | "
              f"广告 {scores['ad_rating']} | 图片 {scores['image_rating']} | "
              f"A+ {scores['aplus_rating']} | 视频 {scores['video_rating']}")

    # 批量回填：流量词 + 各评分字段（不修改 pending_rating / rating_status）
    db = SessionLocal()
    try:
        for rid, kw, s in updates:
            db.execute(text(
                "UPDATE product_page_info SET traffic_keywords = :kw, "
                "keywords_rating = :kr, title_rating = :tr, description_rating = :dr, "
                "product_description_rating = :pdr, ad_rating = :ar, image_rating = :ir, "
                "aplus_rating = :apr, video_rating = :vr WHERE id = :rid"
            ), {"kw": kw, "kr": s["keywords_rating"], "tr": s["title_rating"],
                "dr": s["description_rating"], "pdr": s["product_description_rating"],
                "ar": s["ad_rating"], "ir": s["image_rating"],
                "apr": s["aplus_rating"], "vr": s["video_rating"], "rid": rid})
        db.commit()
    finally:
        db.close()

    total = time.time() - t_start
    print("\n" + "=" * 60)
    print(f"待评分 {len(rows)} 条：回填 {ok}，无数据 {empty}，失败 {failed}")
    print(f"总耗时 {total:.1f}s，平均 {total / max(len(rows), 1):.1f}s/条")
    print(f"已更新 {len(updates)} 条记录的流量词与评分字段（pending_rating 状态未改动）")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] == "run":
        run_mode()
    elif args[0] == "test":
        if len(args) < 2:
            print("用法: python lingxing_traffic_word_stats.py test <ASIN> [国家码] [profile_id]")
            sys.exit(1)
        test_mode(args[1], args[2] if len(args) > 2 else "", args[3] if len(args) > 3 else "")
    else:
        print("用法: python lingxing_traffic_word_stats.py [run | test <ASIN> [国家码] [profile_id]]")
