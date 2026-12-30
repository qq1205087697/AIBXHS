# -*- coding: utf-8 -*-
"""
页面优化机器人 · 待评分队列全量处理编排器

整合四个环节为一个可扩展的流水线（阶段注册表 + DAG 依赖调度）：
  1. front_check    前台检查（视频/A+）—— 亚马逊前台链路，独立并行
  2. listing_data   星级 + 图片数 —— 领星 mws/listing（按店每日缓存）+ product/search（20 SKU/批）
  3. ad_count       广告数 —— 领星 spCampaigns（令牌桶容量10 → 10线程并发按店拉取）
  4. traffic_score  反查流量词 + 埋词评分/规则评分 —— gw 网关 4 线程并发

执行模型：amazon 组与 lingxing 组并行流水线；traffic_score 依赖前三个阶段完成后执行
（规则评分需要最新的 has_video/has_aplus/image_count/has_ad）。

扩展方式：新环节只需写一个阶段函数并用 register_stage 注册（声明所属组与依赖），
不改既有阶段；可用 --stages 选择性运行。

用法：
  python pending_queue_pipeline.py                     # 全部阶段
  python pending_queue_pipeline.py --stages traffic_score,ad_count
  python pending_queue_pipeline.py --tenant 1 --limit 50
"""

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(OUT_DIR, "backend")
CACHE_DIR = os.path.join(OUT_DIR, "_pipeline_cache")

# --------------------------------------------------------------------------- #
# 阶段注册表
# --------------------------------------------------------------------------- #
STAGES = []          # [{"name", "group", "depends", "func"}]
STAGE_INDEX = {}


def register_stage(name: str, group: str, depends: list):
    def deco(func):
        STAGES.append({"name": name, "group": group, "depends": depends, "func": func})
        STAGE_INDEX[name] = STAGES[-1]
        return func
    return deco


def _load_backend() -> None:
    if BACKEND_DIR not in sys.path:
        sys.path.insert(0, BACKEND_DIR)
    import importlib
    import pkgutil
    import models as models_pkg
    for info in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"models.{info.name}")


def normalize(s: str) -> str:
    import re
    return re.sub(r"\s+", "", str(s or "")).lower()


def store_tail_country(store: str) -> str:
    name = str(store or "").strip()
    tail = name.rsplit("-", 1)[-1] if "-" in name else name[-2:]
    tail = tail.upper()
    return {"USA": "US"}.get(tail, tail)


def _cache_path(name: str) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    return os.path.join(CACHE_DIR, name)


def _load_json_cache(name: str):
    p = _cache_path(name)
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return None
    return None


def _save_json_cache(name: str, data) -> None:
    with open(_cache_path(name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def _db_update(sql: str, params_list: list) -> None:
    from database.database import SessionLocal
    from sqlalchemy import text
    db = SessionLocal()
    try:
        for params in params_list:
            db.execute(text(sql), params)
        db.commit()
    finally:
        db.close()


def recalc_total_scores(ids: list) -> None:
    """按最新评分字段重算总分（total_score）并落库，供前端列表按总分排序"""
    if not ids:
        return
    from database.database import SessionLocal
    from sqlalchemy import bindparam, text
    from routers.product_page_info import calc_competitor_price_score, calc_total_score
    db = SessionLocal()
    try:
        stmt = text(
            "SELECT id, title_rating, description_rating, keywords_rating, image_rating, "
            "star_rating, ad_rating, aplus_rating, video_rating, product_description_rating, "
            "price, competitor_price FROM product_page_info WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        rows = db.execute(stmt, {"ids": list(set(ids))}).mappings().fetchall()
        params = []
        for r in rows:
            _, cs = calc_competitor_price_score(r["price"], r["competitor_price"])
            ts = calc_total_score(
                r["title_rating"], r["description_rating"], r["keywords_rating"], r["image_rating"],
                r["star_rating"], r["ad_rating"], r["aplus_rating"], r["video_rating"],
                r["product_description_rating"], cs,
            )
            params.append({"ts": ts, "rid": r["id"]})
        for p in params:
            db.execute(text("UPDATE product_page_info SET total_score = :ts WHERE id = :rid"), p)
        db.commit()
        print(f"  [total_score] 重算总分落库 {len(params)} 条")
    finally:
        db.close()
    reevaluate_eliminated(list(set(ids)))


def reevaluate_eliminated(ids: list) -> None:
    """重算淘汰标记：全量评分次数>=2 且 总分<80 → 已淘汰(1)，否则正常(0)"""
    if not ids:
        return
    from database.database import SessionLocal
    from sqlalchemy import bindparam, text
    db = SessionLocal()
    try:
        stmt = text(
            "SELECT id, full_rating_count, total_score, eliminated "
            "FROM product_page_info WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        rows = db.execute(stmt, {"ids": list(set(ids))}).mappings().fetchall()
        updates = []
        for r in rows:
            meets = int(r["full_rating_count"] or 0) >= 2 and int(r["total_score"] or 0) < 80
            new_val = 1 if meets else 0
            if new_val != int(r["eliminated"] or 0):
                updates.append({"e": new_val, "rid": r["id"]})
        for p in updates:
            db.execute(text("UPDATE product_page_info SET eliminated = :e WHERE id = :rid"), p)
        db.commit()
        if updates:
            print(f"  [eliminated] 重算淘汰标记 {len(updates)} 条变更")
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# 阶段 1：前台检查（视频 / A+）
# --------------------------------------------------------------------------- #
# 错峰低频站点（方案2）：主流水线默认跳过，由 --include-slow-sites 单独低频处理
SLOW_SITES = {"www.amazon.de", "www.amazon.co.uk"}


@register_stage("front_check", group="amazon", depends=[])
def stage_front_check(ctx):
    from amazon_page_check import (check_aplus, check_video_elements, fetch_page,
                                   pace_site, store_to_site)

    today = date.today().isoformat()
    cache = _load_json_cache("front_check.json") or {}
    updates, cached_hit = [], 0
    deferred = []      # 英德站记录：错峰延后处理
    # 站点断路器：连续 2 次被拦跳过该站点剩余记录
    block_streak, blocked_site = {}, set()

    for r in ctx["records"]:
        asin, store = (r["asin"] or "").strip(), (r["store"] or "").strip()
        if not asin:
            continue
        site = store_to_site(store)
        if site in SLOW_SITES and not ctx.get("include_slow_sites"):
            deferred.append((r, site))
            continue
        if site in blocked_site:
            continue
        hit = cache.get(asin) or {}
        if hit.get("date") == today and hit.get("has_video") is not None \
                and hit.get("has_aplus") is not None:
            updates.append({"has_video": int(hit["has_video"]), "has_aplus": int(hit["has_aplus"]),
                            "id": r["id"]})
            cached_hit += 1
            continue

        url = f"https://{site}/dp/{asin}"
        # 方案2 错峰限速：英德站同站点间隔 60~120s，美国站 2~5s
        pace_site(site)
        try:
            html = fetch_page(url)
            video = check_video_elements(html)
            aplus = check_aplus(html)
            has_video = video.get("has_video")
            has_aplus = aplus.get("has_aplus")
            if has_video is None or has_aplus is None:
                print(f"  [front_check] id={r['id']} {asin} 解析不完整 video={has_video} aplus={has_aplus}，跳过")
                continue
            block_streak[site] = 0
        except Exception as e:  # noqa: BLE001
            block_streak[site] = block_streak.get(site, 0) + 1
            print(f"  [front_check] id={r['id']} {asin} 失败: {type(e).__name__}: {str(e)[:60]}")
            if block_streak[site] >= 2:
                blocked_site.add(site)
                print(f"  [front_check] 站点 {site} 连续被拦，断路器跳过剩余记录")
            continue
        cache[asin] = {"date": today, "has_video": int(has_video), "has_aplus": int(has_aplus)}
        updates.append({"has_video": int(has_video), "has_aplus": int(has_aplus), "id": r["id"]})
        print(f"  [front_check] id={r['id']} {asin} 视频={int(has_video)} A+={has_aplus}")

    _save_json_cache("front_check.json", cache)
    if updates:
        _db_update("UPDATE product_page_info SET has_video = :has_video, "
                   "has_aplus = :has_aplus WHERE id = :id", updates)
    if deferred:
        sites = sorted({s for _, s in deferred})
        print(f"  [front_check] 错峰延后 {len(deferred)} 条（{sites}），"
              f"请用 --include-slow-sites 单独低频补跑")
    ctx["results"]["front_check"] = {"checked": len(updates), "cached": cached_hit,
                                     "deferred": len(deferred),
                                     "blocked_sites": sorted(blocked_site)}
    print(f"  [front_check] 完成：检查 {len(updates)} 条（缓存命中 {cached_hit}），"
          f"延后 {len(deferred)} 条，被拦站点 {sorted(blocked_site) or '无'}")


# --------------------------------------------------------------------------- #
# 阶段 2：星级 + 图片数（按店铺）
# --------------------------------------------------------------------------- #
@register_stage("listing_data", group="lingxing", depends=[])
def stage_listing_data(ctx):
    from lingxing_api import get_amazon_sellers
    from lingxing_listing_image_stats import (count_listing_images, extract_listing_fields,
                                              parse_star, pull_store_listings, search_products)

    # 店铺 → sid
    sellers = get_amazon_sellers()
    name_to_sid, nname_to_sid = {}, {}
    for s in sellers:
        sid, nm = s.get("sid"), (s.get("name") or s.get("seller_name") or "").strip()
        if nm and sid:
            name_to_sid.setdefault(nm, int(sid))
            nname_to_sid.setdefault(normalize(nm), int(sid))

    # 涉及店铺分组
    by_sid = {}
    for r in ctx["records"]:
        store = (r["store"] or "").strip()
        sid = name_to_sid.get(store) or nname_to_sid.get(normalize(store))
        if sid is not None:
            by_sid.setdefault(sid, []).append(r)

    today = date.today().isoformat()
    star_updates, img_updates, listing_updates = [], [], []
    msku_rows = []   # 供 product/search 批量查询：(sid, msku, record_id)

    for sid, recs in by_sid.items():
        # mws/listing 每店每日缓存
        cname = f"mws_listing_{sid}.json"
        cached = _load_json_cache(cname)
        if cached and cached.get("date") == today:
            rows = cached["rows"]
            print(f"  [listing_data] sid={sid} 使用当日缓存 {len(rows)} 条")
        else:
            t0 = time.time()
            raw = pull_store_listings(sid)
            rows = [{"ls": (it.get("local_sku") or "").strip(),
                     "ss": (it.get("seller_sku") or "").strip(),
                     "star": it.get("last_star")} for it in raw]
            _save_json_cache(cname, {"date": today, "rows": rows})
            print(f"  [listing_data] sid={sid} 拉取 {len(rows)} 条（{time.time() - t0:.1f}s）")

        local_idx = {}
        seller_idx = {}
        for it in rows:
            if it["ls"] and it["ls"] not in local_idx:
                local_idx[it["ls"]] = it
            if it["ss"] and it["ss"] not in seller_idx:
                seller_idx[it["ss"]] = it

        # 星级匹配 + 收集 MSKU
        for r in recs:
            sku = (r["sku"] or "").strip()
            listing = local_idx.get(sku) or seller_idx.get(sku)
            if listing is None:
                continue
            star = parse_star(listing.get("star"))
            if star is not None:
                star_updates.append({"star": str(star), "id": r["id"]})
            msku = listing["ss"]
            if msku:
                msku_rows.append((sid, msku, r["id"]))

        # product/search 按 20 MSKU/批
        sid_msks = [m for s, m, _ in msku_rows if s == sid]
        if sid_msks:
            found_map = {}
            for i in range(0, len(sid_msks), 20):
                try:
                    for it in search_products(sid, sid_msks[i:i + 20]):
                        k = (it.get("msku") or "").strip()
                        if k:
                            found_map.setdefault(k, it)
                except Exception as e:  # noqa: BLE001
                    print(f"  [listing_data] sid={sid} product/search 批次失败: {str(e)[:80]}")
            for _, msku, rid in [m for m in msku_rows if m[0] == sid]:
                it = found_map.get(msku)
                if it and it.get("info"):
                    cnt = count_listing_images(it["info"])
                    img_updates.append({"image_count": cnt["total"], "id": rid})
                    # Listing 内容回填（title/五点/描述/关键词/价格，仅填空字段）
                    fields = extract_listing_fields(it["info"])
                    if any(fields.values()):
                        listing_updates.append({
                            "title": fields["title"],
                            "bp": fields["bullet_points"],
                            "pd": fields["product_description"],
                            "kw": fields["keywords"],
                            "price": fields["price"],
                            "id": rid,
                        })

    if star_updates:
        _db_update("UPDATE product_page_info SET star = :star WHERE id = :id", star_updates)
    if img_updates:
        _db_update("UPDATE product_page_info SET image_count = :image_count WHERE id = :id", img_updates)
    if listing_updates:
        # 只补空字段（IF 判断），不覆盖人工/已有内容
        _db_update(
            "UPDATE product_page_info SET "
            "title = IF(title IS NULL OR title = '', :title, title), "
            "bullet_points = IF(bullet_points IS NULL OR bullet_points = '', :bp, bullet_points), "
            "product_description = IF(product_description IS NULL OR product_description = '', :pd, product_description), "
            "keywords = IF(keywords IS NULL OR keywords = '', :kw, keywords), "
            "price = IF(price IS NULL OR price = '', :price, price) "
            "WHERE id = :id", listing_updates)
    ctx["results"]["listing_data"] = {"star": len(star_updates), "image": len(img_updates),
                                      "listing": len(listing_updates)}
    print(f"  [listing_data] 完成：星级 {len(star_updates)} 条，图片数 {len(img_updates)} 条，"
          f"Listing 内容 {len(listing_updates)} 条")


# --------------------------------------------------------------------------- #
# 阶段 3：广告数（spCampaigns，10 线程并发按店拉取，仅 enabled）
# --------------------------------------------------------------------------- #
@register_stage("ad_count", group="lingxing", depends=["listing_data"])
def stage_ad_count(ctx):
    from lingxing_ad_stats import count_ads_per_sku, pull_all_campaigns
    from lingxing_api import get_amazon_sellers

    sellers = get_amazon_sellers()
    name_to_sid, nname_to_sid = {}, {}
    for s in sellers:
        sid, nm = s.get("sid"), (s.get("name") or s.get("seller_name") or "").strip()
        if nm and sid:
            name_to_sid.setdefault(nm, int(sid))
            nname_to_sid.setdefault(normalize(nm), int(sid))

    by_sid = {}
    for r in ctx["records"]:
        store = (r["store"] or "").strip()
        sid = name_to_sid.get(store) or nname_to_sid.get(normalize(store))
        if sid is not None:
            by_sid.setdefault(sid, []).append(r)

    def pull_enabled(sid):
        campaigns = pull_all_campaigns(sid)
        return sid, [c.get("name") or "" for c in campaigns
                     if (c.get("state") or "").lower() == "enabled"]

    updates = []
    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = {pool.submit(pull_enabled, sid): sid for sid in by_sid}
        for fut in as_completed(futures):
            sid = futures[fut]
            try:
                sid, enabled_names = fut.result()
            except Exception as e:  # noqa: BLE001
                print(f"  [ad_count] sid={sid} 拉取失败: {str(e)[:80]}")
                continue
            skus = [(r["sku"] or "").strip() for r in by_sid[sid]]
            counts = count_ads_per_sku([s for s in skus if s], enabled_names)
            for r in by_sid[sid]:
                sku = (r["sku"] or "").strip()
                if sku:
                    updates.append({"has_ad": int(counts.get(sku, 0)), "id": r["id"]})
            print(f"  [ad_count] sid={sid} 广告活动 {len(enabled_names)} 个（enabled），"
                  f"覆盖记录 {len(by_sid[sid])} 条")

    if updates:
        _db_update("UPDATE product_page_info SET has_ad = :has_ad WHERE id = :id", updates)
    ctx["results"]["ad_count"] = len(updates)
    print(f"  [ad_count] 完成：回填 {len(updates)} 条")


# --------------------------------------------------------------------------- #
# 阶段 4：反查流量词 + 评分（星拓网关，店铺名尾段解析站点，按站点全选授权店铺）
# --------------------------------------------------------------------------- #
@register_stage("traffic_score", group="lingxing", depends=["front_check", "ad_count"])
def stage_traffic_score(ctx):
    from startop_traffic_word_stats import WORD_LIMIT, resolve_record  # noqa: F401
    from services.listing_scoring_service import score_record
    from services.startop_web_service import pick_traffic_words, query_traffic_words

    # 重取最新字段（前三个阶段刚回填的 has_video/has_aplus/image_count/has_ad）
    from database.database import SessionLocal
    from sqlalchemy import bindparam, text
    db = SessionLocal()
    try:
        stmt = text(
            "SELECT id, sku, asin, store, title, bullet_points, product_description, keywords, "
            "image_count, has_ad, has_aplus, has_video FROM product_page_info "
            "WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        fresh = db.execute(stmt, {"ids": [r["id"] for r in ctx["records"]]}).mappings().fetchall()
    finally:
        db.close()
    fresh_map = {r["id"]: dict(r) for r in fresh}

    tasks = []   # (record, country)
    for r in ctx["records"]:
        country, _, err = resolve_record(r)
        if err:
            print(f"  [traffic_score] id={r['id']} {r['asin']} 店铺未匹配: {err}")
        elif r.get("asin"):
            tasks.append((r, country))

    def work(task):
        r, country = task
        rows = query_traffic_words(r["asin"], country)   # 全店模式：站点全部授权店铺
        return r, rows

    updates = []
    failed_ids = set(r["id"] for r in ctx["records"])  # 默认全部视为未评分成功，随处理逐步移出
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(work, t): t for t in tasks}
        for fut in as_completed(futures):
            r = futures[fut][0]
            try:
                r, rows = fut.result()
            except Exception as e:  # noqa: BLE001
                print(f"  [traffic_score] id={r['id']} {r['asin']} 失败: {type(e).__name__}: {str(e)[:60]}")
                continue
            if not rows:
                print(f"  [traffic_score] id={r['id']} {r['asin']} 无流量词数据")
                continue
            words = pick_traffic_words(rows, limit=WORD_LIMIT)
            scores = score_record(rows, fresh_map.get(r["id"], dict(r)))
            updates.append({
                "kw": "、".join(words),
                "kr": scores["keywords_rating"], "tr": scores["title_rating"],
                "dr": scores["description_rating"], "pdr": scores["product_description_rating"],
                "ar": scores["ad_rating"], "ir": scores["image_rating"],
                "apr": scores["aplus_rating"], "vr": scores["video_rating"],
                "id": r["id"],
            })
            failed_ids.discard(r["id"])
            print(f"  [traffic_score] id={r['id']} {r['asin']} 埋词 {scores['keywords_rating']} "
                  f"| {'、'.join(words)[:40]}")

    if updates:
        _db_update(
            "UPDATE product_page_info SET traffic_keywords = :kw, keywords_rating = :kr, "
            "title_rating = :tr, description_rating = :dr, product_description_rating = :pdr, "
            "ad_rating = :ar, image_rating = :ir, aplus_rating = :apr, video_rating = :vr "
            "WHERE id = :id", updates)
        # 评分字段已变更，重算总分落库
        recalc_total_scores([u["id"] for u in updates])
    ctx["results"]["traffic_score"] = len(updates)
    ctx["traffic_failed_ids"] = sorted(failed_ids)
    if failed_ids:
        print(f"  [traffic_score] 评分失败 {len(failed_ids)} 条（本次跳过收官，下次流水线重试）: {sorted(failed_ids)}")
    print(f"  [traffic_score] 完成：回填 {len(updates)} 条")


# --------------------------------------------------------------------------- #
# 阶段 5：竞品自动回填（星拓"自然排名前10商品"→ 标题相似度匹配 → 竞品区域）
# --------------------------------------------------------------------------- #
@register_stage("competitor_fill", group="lingxing", depends=["traffic_score"])
def stage_competitor_fill(ctx):
    """对已回填流量词的记录：按挑选的流量词查星拓"自然排名前10商品"作为竞品候选，
    自己标题与候选标题算相似度（token Jaccard ≥0.30），每词取最相似的 1 个，
    跨词去重后最多 5 个竞品，写 competitor_price（"ASIN:价格:图片URL" 行，
    人工已填的竞品保留）。回填后重算竞品价格分与总分。
    无匹配（相似度不足）的记录保留空竞品区域，由后续飞书推送人工处理；
    title 为空的记录不做竞品回填，由 finalize_rating 直接收官（次数不增）。"""
    from startop_traffic_word_stats import resolve_record
    from services.startop_web_service import query_natural_top_asins
    from services.competitor_match_service import (
        format_competitor_lines, merge_competitor_lines, pick_competitors)

    from database.database import SessionLocal
    from sqlalchemy import bindparam, text
    db = SessionLocal()
    try:
        stmt = text(
            "SELECT id, asin, store, title, competitor_price, traffic_keywords "
            "FROM product_page_info WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        rows = db.execute(stmt, {"ids": [r["id"] for r in ctx["records"]]}).mappings().fetchall()
    finally:
        db.close()

    updates = []
    for r in rows:
        words = [w.strip() for w in (r["traffic_keywords"] or "").split("、") if w.strip()]
        if not words or not r["title"]:
            continue   # 未反查到流量词或缺标题的记录跳过（竞品区域留空走人工）
        country, _, err = resolve_record(r)
        if err:
            print(f"  [competitor_fill] id={r['id']} {r['asin']} 站点解析失败: {err}")
            continue
        try:
            top_map = query_natural_top_asins(country, words)
        except Exception as e:  # noqa: BLE001
            print(f"  [competitor_fill] id={r['id']} {r['asin']} 查询TOP商品失败: "
                  f"{type(e).__name__}: {str(e)[:60]}")
            continue
        competitors = pick_competitors(r["title"], top_map)
        if not competitors:
            print(f"  [competitor_fill] id={r['id']} {r['asin']} 无相似竞品"
                  f"（{len(words)} 词 × TOP10 相似度均<0.30）")
            continue
        merged = merge_competitor_lines(r["competitor_price"],
                                        format_competitor_lines(competitors))
        top0 = competitors[0]
        updates.append({"cp": "\n".join(merged), "rid": r["id"]})
        print(f"  [competitor_fill] id={r['id']} {r['asin']} 竞品 {top0['asin']}"
              f"（相似度 {top0['similarity']:.2f}，词 {top0['keyword'][:24]}）"
              f" 共 {len(competitors)} 个")

    if updates:
        _db_update("UPDATE product_page_info SET competitor_price = :cp WHERE id = :rid", updates)
        # 竞品价格分是总分第 10 项，回填后重算总分落库
        recalc_total_scores([u["rid"] for u in updates])
    ctx["results"]["competitor_fill"] = len(updates)
    print(f"  [competitor_fill] 完成：回填 {len(updates)} 条竞品区域")


# --------------------------------------------------------------------------- #
# 阶段 6：评分收官（竞品价格已填的记录 → rating_status=1、pending_rating=0、
#          全量评分次数 +1；title 为空的记录直接收官但次数不增；
#          未填竞品价格的记录保留在待评分队列）
# --------------------------------------------------------------------------- #
@register_stage("finalize_rating", group="lingxing", depends=["competitor_fill"])
def stage_finalize_rating(ctx):
    from database.database import SessionLocal
    from sqlalchemy import bindparam, text

    db = SessionLocal()
    try:
        stmt = text(
            "SELECT id, title, competitor_price, rating_status, pending_rating, full_rating_count "
            "FROM product_page_info WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        rows = db.execute(stmt, {"ids": [r["id"] for r in ctx["records"]]}).mappings().fetchall()
    finally:
        db.close()

    updates = []
    # 保护逻辑：traffic_score 评分失败的记录本次跳过收官（避免评分字段缺失就被标记已评分），
    # 保留在待评分队列，下次流水线评分成功后再收官；
    # title 为空的记录例外——本就无法评分，无论 traffic_score 是否成功都直接收官（次数不增）
    skipped_failed = []
    failed_ids = set(ctx.get("traffic_failed_ids") or [])
    for r in rows:
        has_price = bool((r["competitor_price"] or "").strip() if isinstance(r["competitor_price"], str)
                         else r["competitor_price"])
        title_empty = not str(r["title"] or "").strip()
        old_status = int(r["rating_status"] or 0)
        pending = int(r["pending_rating"] or 0)
        if old_status == 1 or pending != 1:
            continue
        if title_empty:
            # title 为空：直接收官（rating_status=1、pending_rating=0），
            # 全量评分次数不增加，也不走飞书人工流程（收官即出队）
            updates.append({"rid": r["id"],
                            "count": int(r["full_rating_count"] or 0)})
            continue
        if r["id"] in failed_ids:
            skipped_failed.append(r["id"])
            continue
        if not has_price:
            continue
        updates.append({
            "rid": r["id"],
            "count": int(r["full_rating_count"] or 0) + (1 if old_status == 0 else 0),
        })

    if updates:
        _db_update(
            "UPDATE product_page_info SET rating_status = 1, pending_rating = 0, "
            "full_rating_count = :count WHERE id = :rid", updates)
        # 全量评分次数变化影响淘汰条件，重算标记
        reevaluate_eliminated([u["rid"] for u in updates])
    ctx["results"]["finalize_rating"] = len(updates)
    if skipped_failed:
        print(f"  [finalize_rating] 评分失败跳过收官 {len(skipped_failed)} 条: {sorted(skipped_failed)}")
    print(f"  [finalize_rating] 完成：{len(updates)} 条收官（rating_status=1、pending_rating=0；"
          f"已填竞品的全量评分次数+1，title 为空的次数不增），其余保留在待评分队列等待人工评分")


# --------------------------------------------------------------------------- #
# 阶段 6：飞书推送（收官后仍未出队的记录 = 未填竞品价格 → 自动发送飞书评分）
# --------------------------------------------------------------------------- #
@register_stage("notify_feishu", group="lingxing", depends=["finalize_rating"])
def stage_notify_feishu(ctx):
    """对 finalize_rating 后仍待评分且从未推送过飞书的记录（即未填竞品价格、
    无法自动评分的），调用「提交待评分队列」同款飞书 webhook 推送；
    推送成功置 feishu_pushed=1，失败保留 0（下次流水线自动重试）。"""
    import requests as _requests
    from config import get_settings
    from database.database import SessionLocal
    from sqlalchemy import bindparam, text

    db = SessionLocal()
    try:
        stmt = text(
            "SELECT id, sku, asin, store, title, bullet_points, keywords, image_count, "
            "product_description, price, pending_rating, feishu_pushed FROM product_page_info WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        rows = db.execute(stmt, {"ids": [r["id"] for r in ctx["records"]]}).mappings().fetchall()
    finally:
        db.close()

    targets = [r for r in rows
               if int(r["pending_rating"] or 0) == 1
               and int(r["feishu_pushed"] or 0) == 0]   # finalize 后仍在待评分队列且未推送过的

    webhook = get_settings().FEISHU_PAGE_INFO_WEBHOOK_URL
    if not webhook:
        print("  [notify_feishu] 未配置 FEISHU_PAGE_INFO_WEBHOOK_URL，跳过推送")
        ctx["results"]["notify_feishu"] = 0
        return
    if not targets:
        ctx["results"]["notify_feishu"] = 0
        print("  [notify_feishu] 无需推送（待评分记录均已推送过飞书或已自动评分收官）")
        return

    ok_ids, fail = [], 0
    for r in targets:
        payload = {
            "sku": r["sku"] or "",
            "asin": r["asin"] or "",
            "店铺": r["store"] or "",
            "标题": r["title"] or "",
            "五点描述": r["bullet_points"] or "",
            "关键词": r["keywords"] or "",
            "图片数": str(r["image_count"]) if r["image_count"] else "0",
            "产品描述": r["product_description"] or "",
            "价格": r["price"] or "",
            "数据库ID": str(r["id"]),
        }
        try:
            resp = _requests.post(webhook, json=payload,
                                  headers={"Content-Type": "application/json"}, timeout=15)
            if resp.status_code == 200:
                ok_ids.append(r["id"])
                print(f"  [notify_feishu] id={r['id']} {r['sku']} 推送成功")
            else:
                fail += 1
                print(f"  [notify_feishu] id={r['id']} 推送失败 HTTP {resp.status_code}")
        except Exception as e:  # noqa: BLE001
            fail += 1
            print(f"  [notify_feishu] id={r['id']} 推送异常: {type(e).__name__}: {str(e)[:60]}")

    if ok_ids:
        _db_update("UPDATE product_page_info SET feishu_pushed = 1 WHERE id = :rid",
                   [{"rid": i} for i in ok_ids])
    ctx["results"]["notify_feishu"] = len(ok_ids)
    print(f"  [notify_feishu] 完成：推送 {len(ok_ids)} 条，失败 {fail} 条"
          f"（失败记录保留 feishu_pushed=0，下次流水线自动重试）")


# --------------------------------------------------------------------------- #
# DAG 调度器：同组内顺序执行，组间并行，跨组依赖用 Event 等待
# --------------------------------------------------------------------------- #
def run_pipeline(selected: list, records: list, include_slow_sites: bool = False) -> None:
    events = {s["name"]: threading.Event() for s in STAGES if s["name"] in selected}
    ctx = {"records": records, "results": {}, "include_slow_sites": include_slow_sites}

    groups = {}
    for s in STAGES:
        if s["name"] in selected:
            groups.setdefault(s["group"], []).append(s)

    def group_worker(group_name, group_stages):
        for s in group_stages:
            for dep in s["depends"]:
                if dep in events:
                    events[dep].wait()
            print(f"\n===== 阶段 {s['name']}（组 {group_name}）开始 =====")
            t0 = time.time()
            try:
                s["func"](ctx)
            except Exception as e:  # noqa: BLE001
                print(f"===== 阶段 {s['name']} 异常终止: {type(e).__name__}: {str(e)[:200]} =====")
            finally:
                events[s["name"]].set()
            print(f"===== 阶段 {s['name']} 结束，耗时 {time.time() - t0:.1f}s =====")

    threads = [threading.Thread(target=group_worker, args=(g, ss), daemon=False)
               for g, ss in groups.items()]
    t0 = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print("\n" + "=" * 60)
    print(f"流水线总耗时 {time.time() - t0:.1f}s")
    print(f"各阶段结果: {json.dumps(ctx['results'], ensure_ascii=False)}")


def main():
    parser = argparse.ArgumentParser(description="待评分队列全量处理编排器")
    parser.add_argument("--stages", default="", help="逗号分隔的阶段名，默认全部")
    parser.add_argument("--tenant", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0, help="限制处理条数，0=不限")
    parser.add_argument("--include-slow-sites", action="store_true",
                        help="前台检查包含英德站（错峰限速 60~120s/条，单独低频跑）")
    args = parser.parse_args()

    _load_backend()
    from database.database import SessionLocal
    from sqlalchemy import text

    selected = ([s.strip() for s in args.stages.split(",") if s.strip()]
                if args.stages else [s["name"] for s in STAGES])
    unknown = [s for s in selected if s not in STAGE_INDEX]
    if unknown:
        print(f"未知阶段: {unknown}，可用: {[s['name'] for s in STAGES]}")
        sys.exit(1)

    db = SessionLocal()
    try:
        sql = ("SELECT id, sku, asin, store FROM product_page_info "
               "WHERE deleted_at IS NULL AND tenant_id = :tid AND pending_rating = 1 "
               "AND asin IS NOT NULL AND asin != ''")
        params = {"tid": args.tenant}
        if args.limit:
            sql += " LIMIT :lim"
            params["lim"] = args.limit
        records = [dict(r) for r in db.execute(text(sql), params).mappings().fetchall()]
    finally:
        db.close()

    print(f"待评分队列 {len(records)} 条（租户 {args.tenant}），执行阶段: {selected}")
    if not records:
        return
    run_pipeline(selected, records, include_slow_sites=args.include_slow_sites)


if __name__ == "__main__":
    main()
