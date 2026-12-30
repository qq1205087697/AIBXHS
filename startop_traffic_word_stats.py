# -*- coding: utf-8 -*-
"""
页面优化机器人 · 反查流量词回填脚本（星拓网页版网关 api-prod.startop.com，替代领星版）

功能：
  1. creds 模式：写入/更新星拓凭证到 startop_gateway_credentials 表
  2. test 模式：单 ASIN 测试——打印反查流量词全部结果（与星拓网页版「反查流量词」对照），
     并显示按规则挑选的不超过 5 组流量词
  3. run 模式：正式功能——运行待评分队列（pending_rating=1），逐条反查流量词，
     挑选不超过 5 组回填 product_page_info.traffic_keywords；只读队列状态，
     不修改 pending_rating，无数据的记录跳过不写

流量词挑选规则：优先 is_traffic=1 的词，按流量占比降序取前 5 组
（星拓字段映射：主要/精准流量词 → is_traffic=1，精准长尾词 → is_long_tail=1，
  流量占比≥5% 也视为流量词；月搜索量缺失时权重退化为等权）

匹配链路：店铺名尾段 → country（ASIN 所在站点）→ 该站点全部授权店铺
         （GET /yy-amazon-auth/amz/amazonStore/siteStore，全选站点店铺后反查，
          与网页端人工操作一致，不再依赖店铺名→店铺的精确匹配）

用法：
  python startop_traffic_word_stats.py creds <token> <user_code>   # 更新凭证
  python startop_traffic_word_stats.py test B07VG12TVQ             # 单 ASIN 测试（全店模式）
  python startop_traffic_word_stats.py test B07VG12TVQ US 35599611072204  # 指定站点与单店
  python startop_traffic_word_stats.py run                         # 运行待评分队列
"""

import json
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


def resolve_record(r, store_map=None):
    """记录 → (country, profile_id, err)；对齐网页端"按站点全选店铺"逻辑。

    只需从店铺名尾段解析站点（F-USA → US），反查时传该站点全部授权店铺，
    profile_id 恒为空（全店模式）；站点不在星拓授权列表时返回 err。
    """
    from services.startop_web_service import site_exists
    store = (r["store"] or "").strip()
    country = store_tail_country(store)
    if not country or not site_exists(country):
        return None, None, f"店铺尾段站点 {country or '空'} 不在星拓授权站点列表"
    return country, None, ""


def creds_mode(token: str, user_code: str):
    """写入/更新凭证（expires_at 自动从 JWT exp 解析）。"""
    import base64
    from datetime import datetime
    _load_backend()
    from services.startop_web_service import save_credentials

    expires_at = None
    try:
        payload = token.split(".")[1]
        payload += "=" * (4 - len(payload) % 4)
        exp = json.loads(base64.urlsafe_b64decode(payload)).get("exp")
        if exp:
            expires_at = datetime.fromtimestamp(exp).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass
    save_credentials(token, user_code, expires_at)
    print(f"凭证已入库：user_code={user_code} expires_at={expires_at or '未知'}")


def test_mode(asin: str, country_arg: str = "", profile_arg: str = ""):
    """单 ASIN 测试：打印全部反查结果与挑选的流量词，与星拓网页版对照。"""
    _load_backend()
    from services.startop_web_service import StartopWebError, query_traffic_words, pick_traffic_words

    asin = asin.strip().upper()
    country, profile_id = country_arg.strip().upper(), profile_arg.strip()

    # 未显式指定站点时，从数据库解析（店铺名尾段 → 站点），并带出记录用于评分
    record = None
    db_hint = ""
    if not country:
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
            print(f"数据库中未找到 ASIN {asin} 的记录，请显式传入国家码")
            sys.exit(1)
        country, _, err = resolve_record(record)
        db_hint = f"（记录 id={record['id']} sku={record['sku']} 店铺={record['store']}）"
        if err:
            print(f"解析失败: {err}")
            sys.exit(1)

    mode = f"单店 profile_id={profile_id}" if profile_id else "全店模式（该站点全部授权店铺）"
    print(f"ASIN={asin}  国家={country}  {mode}  {db_hint}\n")
    rows = query_traffic_words(asin, country, profile_id)
    print(f"反查返回 {len(rows)} 条关键词：")
    print(f"{'关键词':<42} {'月搜索量':>8} {'流量占比%':>9} {'流量词':>5} {'长尾':>4} {'类型':<20} {'自然页/位':>10}")
    print("-" * 110)
    for it in sorted(rows, key=lambda x: (x.get("traffic_proportion") or 0), reverse=True):
        np_ = it.get("nature_page") or "-"
        nr_ = it.get("nature_rank") or "-"
        ms = it.get("month_searchs") or 0
        prop = it.get("traffic_proportion") or 0
        print(f"{str(it.get('keyword'))[:42]:<42} {ms:>8} {prop:>9} "
              f"{it.get('is_traffic')!s:>5} {it.get('is_long_tail')!s:>4} "
              f"{str(it.get('keyword_type') or '')[:20]:<20} {str(np_) + '/' + str(nr_):>10}")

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


def run_mode():
    """正式功能：运行待评分队列，回填 traffic_keywords（≤5 组），不改 pending_rating。"""
    _load_backend()
    from database.database import SessionLocal
    from sqlalchemy import text
    from services.startop_web_service import (
        StartopWebError, pick_traffic_words, query_traffic_words)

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

    ok = empty = failed = 0
    t_start = time.time()
    updates = []   # (id, traffic_keywords, scores dict)
    for r in rows:
        country, _, err = resolve_record(r)
        label = f"id={r['id']} sku={r['sku']} asin={r['asin']} 店铺={r['store']}"
        if err:
            failed += 1
            print(f"[失败] {label}: {err}")
            continue
        try:
            raw_rows = query_traffic_words(r["asin"], country)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[失败] {label}: {type(e).__name__}: {str(e)[:90]}")
            continue
        if not raw_rows:
            empty += 1
            print(f"[无数据] {label}（{country} 全店）")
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
            print("用法: python startop_traffic_word_stats.py test <ASIN> [国家码] [profile_id]")
            sys.exit(1)
        test_mode(args[1], args[2] if len(args) > 2 else "",
                  args[3] if len(args) > 3 else "")
    elif args[0] == "creds":
        if len(args) < 3:
            print("用法: python startop_traffic_word_stats.py creds <token> <user_code>")
            sys.exit(1)
        creds_mode(args[1], args[2])
    else:
        print("用法: python startop_traffic_word_stats.py [run | creds <token> <user_code> "
              "| test <ASIN> [国家码] [profile_id]]")
