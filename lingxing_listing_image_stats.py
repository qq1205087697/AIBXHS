# -*- coding: utf-8 -*-
"""
页面优化机器人 · Listing 图片数/星级 测试统计脚本

功能：
  1. 从 product_page_info（页面优化机器人数据表）抽样记录（SKU + 店铺 + ASIN）
  2. 调领星「查询已有商品信息」POST /listing/publish/openapi/amazon/product/search
     （store_id + skus，单次最多 20 个），统计图片数 = 主图 + 附图 总数（按图片资源 ID 去重）
  3. 星级沿用差评机器人接口 POST /erp/sc/data/mws/listing 的 last_star 字段
  4. 与 product_page_info 现有 image_count / star 对比，打印对比表并输出明细 CSV

匹配链路（与产品库图片同步一致）：
  店铺名 → 领星 sid（seller/lists 名称精确匹配）
  SKU → mws/listing 中该店的 seller_sku（MSKU，产品库 local_sku 兜底）
  MSKU → product/search 查询在线商品 → attributes 主副图计数

用法：
  python lingxing_listing_image_stats.py [抽样条数]    # 默认 10
"""

import base64
import csv
import hashlib
import json
import os
import re
import sys
import time

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from lingxing_api import BASE_URL, APP_ID, get_access_token, get_amazon_sellers, make_sign

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
TENANT_ID = int(os.getenv("IMAGE_STATS_TENANT_ID", "1"))   # 默认租户 1，可用环境变量覆盖
# 独立运行时可用首个命令行参数控制抽样上限；被流水线等带参调用时安全回退默认值
try:
    SAMPLE_LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 10
except ValueError:
    SAMPLE_LIMIT = 10
CSV_PATH = os.path.join(OUT_DIR, "listing_image_stats_result.csv")

SEARCH_PATH = "/listing/publish/openapi/amazon/product/search"   # 查询已有商品信息
LISTING_PATH = "/erp/sc/data/mws/listing"                        # 差评机器人同接口（星级）
PAGE = 1000          # mws/listing 单页上限
PAGE_DELAY = 0.3     # 页间隔，规避限流


# --------------------------------------------------------------------------- #
# 签名：数组/dict 参数用紧凑 JSON 参与拼接（与 backend/services/lingxing_service.py 一致）。
# 根目录 lingxing_api.make_sign 会把数组转逗号字符串，product/search 的 skus 数组
# 用它签名会报 2001006 "api sign not correct"，故此处单独实现。
# --------------------------------------------------------------------------- #
def make_sign_json(params: dict, access_token: str, timestamp: str) -> str:
    merged = {"access_token": access_token, "app_key": APP_ID, "timestamp": timestamp}
    merged.update(params)
    parts = []
    for k in sorted(merged.keys()):
        v = merged[k]
        if v == "":
            continue  # 值为空不参与签名
        if isinstance(v, (dict, list)):
            parts.append(f"{k}={json.dumps(v, ensure_ascii=False, separators=(',', ':'), sort_keys=True)}")
        else:
            parts.append(f"{k}={v}")
    plain = hashlib.md5("&".join(parts).encode("utf-8")).hexdigest().upper()
    cipher = AES.new(APP_ID.encode(), AES.MODE_ECB)
    return base64.b64encode(cipher.encrypt(pad(plain.encode(), AES.block_size))).decode()


# --------------------------------------------------------------------------- #
# 独立进程加载全部 ORM 模型（同 lingxing_low_star_stats.py，避免 mapper 配置报错）
# --------------------------------------------------------------------------- #
def _load_all_models() -> None:
    import importlib
    import pkgutil

    backend_dir = os.path.join(OUT_DIR, "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    import models as models_pkg
    for info in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"models.{info.name}")


# --------------------------------------------------------------------------- #
# 图片计数：主图 + 附图，按图片资源 ID 去重（与产品库 extract_listing_images 逻辑一致）
# --------------------------------------------------------------------------- #
_IMAGE_LOCATOR_ORDER = (
    ["main_product_image_locator"]                                   # 主图
    + [f"other_product_image_locator_{i}" for i in range(1, 21)]     # 附图 1..20
)


def amazon_image_id(url: str) -> str:
    """提取 Amazon 图片 URL 中的资源 ID（如 81SvgTMTI+L），用于重复识别。"""
    if not url:
        return ""
    m = re.search(r"/images/I/([^.?#/]+)", url)
    return m.group(1) if m else url.split("?")[0]


def count_listing_images(info: dict) -> dict:
    """从在线商品 info.attributes 统计主图 + 附图总数（按图片 ID 去重）。

    返回 {"main": 主图数, "other": 附图数, "total": 总数, "urls": 去重后图片列表}
    """
    attrs = (info or {}).get("attributes") or {}
    urls, seen_ids = [], set()
    main_cnt = other_cnt = 0
    for idx, key in enumerate(_IMAGE_LOCATOR_ORDER):
        for item in attrs.get(key) or []:
            url = (item or {}).get("media_location") or ""
            if not url:
                continue
            img_id = amazon_image_id(url)
            if img_id and img_id in seen_ids:
                continue
            if img_id:
                seen_ids.add(img_id)
            urls.append(url)
            if idx == 0:
                main_cnt += 1
            else:
                other_cnt += 1
    return {"main": main_cnt, "other": other_cnt, "total": main_cnt + other_cnt, "urls": urls}


def extract_listing_fields(info: dict) -> dict:
    """从在线商品 info（SP-API 原始结构）提取 Listing 内容字段。

    title ← summaries[0].itemName（回退 attributes.item_name）
    五点 ← attributes.bullet_point（换行拼接）
    产品描述 ← attributes.product_description
    后台关键词 ← attributes.generic_keyword（空格拼接）
    价格 ← offers[*].price.amount（回退 attributes.list_price.value_with_tax）
    """
    attrs = (info or {}).get("attributes") or {}

    def _vals(key):
        return [str((it or {}).get("value") or "").strip()
                for it in attrs.get(key) or [] if (it or {}).get("value")]

    summaries = (info or {}).get("summaries") or []
    title = str(summaries[0].get("itemName") or "").strip() if summaries else ""
    if not title:
        title = " ".join(v for v in _vals("item_name") if v).strip()
    bullets = "\n".join(v for v in _vals("bullet_point") if v)
    description = "\n".join(v for v in _vals("product_description") if v)
    keywords = " ".join(v for v in _vals("generic_keyword") if v).strip()

    price = ""
    for o in (info or {}).get("offers") or []:
        amt = ((o or {}).get("price") or {}).get("amount")
        if amt not in (None, ""):
            price = str(amt)
            break
    if not price:
        lp = attrs.get("list_price") or []
        if lp and lp[0].get("value_with_tax") is not None:
            price = str(lp[0]["value_with_tax"])

    return {"title": title, "bullet_points": bullets, "product_description": description,
            "keywords": keywords, "price": price}


def search_products(store_sid: int, skus: list) -> list:
    """调「查询已有商品信息」接口（POST /listing/publish/openapi/amazon/product/search）。

    skus 为数组，签名必须用 make_sign_json（数组按紧凑 JSON 拼接），单次最多 20 个。
    """
    payload = {"store_id": int(store_sid), "skus": skus[:20]}
    token = get_access_token()
    for attempt in range(5):
        ts = str(int(time.time()))
        sign = make_sign_json(payload, token, ts)
        resp = requests.post(
            f"{BASE_URL}{SEARCH_PATH}",
            params={"app_key": APP_ID, "timestamp": ts, "sign": sign},
            json=payload,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=60,
        ).json()
        code = str(resp.get("code"))
        if code in ("10005", "2001005"):            # token 失效，刷新重试
            token = get_access_token(force_refresh=True)
            continue
        if code in ("3001008", "103", "20002", "101005"):  # 限流/繁忙
            time.sleep(2)
            continue
        if code not in ("0", "1", "200"):
            raise RuntimeError(f"{SEARCH_PATH} 返回异常: {json.dumps(resp, ensure_ascii=False)[:200]}")
        data = resp.get("data")
        return data if isinstance(data, list) else []
    raise RuntimeError(f"{SEARCH_PATH} 重试次数用尽")


# --------------------------------------------------------------------------- #
# 星级：沿用差评机器人接口 mws/listing 的 last_star（仅拉涉及店铺，避免全量 8~10 分钟）
# --------------------------------------------------------------------------- #
def parse_star(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def pull_store_listings(sid: int) -> list:
    """拉取单个店铺全部 Listing（POST /erp/sc/data/mws/listing，offset/length 翻页）。

    差评机器人 lingxing_low_star_stats.py 同款调用方式：该接口翻页参数是
    offset/length，用 page_offset/page_size 翻页会被忽略导致超过 1000 条拉不全。
    """
    rows, offset, token = [], 0, get_access_token()
    while True:
        payload = {"sid": str(sid), "offset": offset, "length": PAGE}
        for attempt in range(5):
            try:
                ts = str(int(time.time()))
                sign = make_sign(payload, token)
                resp = requests.post(
                    f"{BASE_URL}{LISTING_PATH}",
                    params={"app_key": APP_ID, "timestamp": ts, "sign": sign},
                    json=payload,
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    timeout=120,
                ).json()
                break
            except requests.RequestException as e:
                if attempt == 4:
                    raise
                print(f"    网络异常重试 {attempt + 1}/4: {type(e).__name__}")
                time.sleep(2 + 2 * attempt)
        code = str(resp.get("code"))
        if code == "10005":
            token = get_access_token(force_refresh=True)
            continue
        if "3001008" in code:
            time.sleep(2 + 2 * attempt)
            continue
        if code != "0":
            raise RuntimeError(f"{LISTING_PATH} 返回异常: {json.dumps(resp, ensure_ascii=False)[:200]}")
        data = resp.get("data") or []
        rows.extend(data)
        if len(data) < PAGE:
            break
        offset += PAGE
        time.sleep(PAGE_DELAY)
    return rows


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def normalize(s: str) -> str:
    """店铺名归一化：去空格转小写（仅用于宽松兜底匹配）。"""
    return re.sub(r"\s+", "", str(s or "")).lower()


def main():
    _load_all_models()
    from database.database import SessionLocal
    from sqlalchemy import text

    # 1. 抽样 product_page_info 记录：优先取已有 image_count/star 的记录（便于对表），不足再补空数据记录
    db = SessionLocal()
    try:
        rows = db.execute(text(
            "SELECT id, sku, asin, store, image_count, star FROM product_page_info "
            "WHERE deleted_at IS NULL AND tenant_id = :tid "
            "ORDER BY (image_count > 0) DESC, (star IS NOT NULL AND star != '') DESC, id LIMIT :lim"
        ), {"tid": TENANT_ID, "lim": SAMPLE_LIMIT}).mappings().fetchall()
    finally:
        db.close()
    print(f"抽样 product_page_info 记录 {len(rows)} 条（租户 {TENANT_ID}，上限 {SAMPLE_LIMIT}）")
    if not rows:
        print("无数据可测，结束")
        return

    # 2. 店铺名 → 领星 sid（精确匹配优先，归一化兜底）
    sellers = get_amazon_sellers()
    name_to_sid, nname_to_sid = {}, {}
    for s in sellers:
        sid = s.get("sid")
        nm = (s.get("name") or s.get("seller_name") or "").strip()
        if nm and sid:
            name_to_sid.setdefault(nm, int(sid))
            nname_to_sid.setdefault(normalize(nm), int(sid))

    unmatched_stores = set()
    for r in rows:
        store = (r["store"] or "").strip()
        if store not in name_to_sid and normalize(store) not in nname_to_sid:
            unmatched_stores.add(store)
    if unmatched_stores:
        print(f"警告：{len(unmatched_stores)} 个店铺未匹配到领星 sid: {sorted(unmatched_stores)}")

    # 3. 拉取涉及店铺的 mws/listing，建立 SKU→MSKU 与 last_star 索引
    involved_sids = sorted({name_to_sid.get((r['store'] or '').strip())
                            or nname_to_sid.get(normalize(r['store']))
                            for r in rows} - {None})
    print(f"涉及领星店铺 {len(involved_sids)} 个: {involved_sids}，拉取 mws/listing（差评机器人同接口）...")

    listings_by_sid = {}
    for sid in involved_sids:
        t0 = time.time()
        data = pull_store_listings(sid)
        listings_by_sid[sid] = data
        print(f"  sid={sid} Listing {len(data)} 条（{time.time() - t0:.1f}s）")

    # 索引：同店铺内 local_sku / seller_sku → listing 行（同 SKU 多行时取第一条）
    def build_index(sid):
        local, seller = {}, {}
        for it in listings_by_sid.get(sid) or []:
            ls = (it.get("local_sku") or "").strip()
            ss = (it.get("seller_sku") or "").strip()
            if ls and ls not in local:
                local[ls] = it
            if ss and ss not in seller:
                seller[ss] = it
        return local, seller

    index_by_sid = {sid: build_index(sid) for sid in involved_sids}

    # 4. 逐条记录：解析 MSKU → product/search 计数图片 → 组装对比结果
    results = []
    for r in rows:
        store = (r["store"] or "").strip()
        sid = name_to_sid.get(store) or nname_to_sid.get(normalize(store))
        rec = {
            "id": r["id"], "sku": r["sku"], "asin": r["asin"], "store": store,
            "旧image_count": r["image_count"], "旧star": r["star"],
            "新图片数": None, "主图": None, "附图": None,
            "新star": None, "MSKU": "", "说明": "",
        }
        if sid is None:
            rec["说明"] = "店铺未匹配sid"
            results.append(rec)
            continue

        local_idx, seller_idx = index_by_sid[sid]
        sku = (r["sku"] or "").strip()
        listing = local_idx.get(sku) or seller_idx.get(sku)
        if listing is None:
            rec["说明"] = "mws/listing未找到SKU"
            results.append(rec)
            continue

        msku = (listing.get("seller_sku") or "").strip()
        rec["MSKU"] = msku
        rec["新star"] = parse_star(listing.get("last_star"))

        # product/search 查询在线商品（单店单 MSKU，批量场景按 20 个/次分组）
        try:
            items = search_products(sid, [msku])
            found = next((it for it in items if (it.get("msku") or "").strip() == msku), None)
            if found is None and items:
                found = items[0]
            if found and found.get("info"):
                cnt = count_listing_images(found["info"])
                rec["新图片数"], rec["主图"], rec["附图"] = cnt["total"], cnt["main"], cnt["other"]
            else:
                rec["说明"] = "product/search无返回（未刊登？）"
        except Exception as e:  # noqa: BLE001
            rec["说明"] = f"product/search异常: {str(e)[:80]}"
        results.append(rec)

    # 5. 输出对比表 + CSV
    img_match = star_match = img_compared = star_compared = 0
    print("\n" + "=" * 110)
    print(f"{'ID':<5} {'SKU':<22} {'店铺':<14} {'旧图数':>5} {'新图数':>6} {'主/附':>7} "
          f"{'旧星级':>6} {'新星级':>6}  说明")
    print("-" * 110)
    for rec in results:
        img_ok = ""
        if rec["新图片数"] is not None and rec["旧image_count"] is not None:
            img_compared += 1
            img_ok = "✓" if int(rec["旧image_count"] or 0) == rec["新图片数"] else "✗"
            img_match += img_ok == "✓"
        star_ok = ""
        if rec["新star"] is not None and rec["旧star"] not in (None, ""):
            star_compared += 1
            try:
                star_ok = "✓" if abs(float(rec["旧star"]) - rec["新star"]) < 0.01 else "✗"
                star_match += star_ok == "✓"
            except (TypeError, ValueError):
                star_ok = "?"
        star_txt = f"{rec['新star']:.1f}" if rec["新star"] is not None else "-"
        img_txt = str(rec["新图片数"]) if rec["新图片数"] is not None else "-"
        main_txt = f"{rec['主图']}/{rec['附图']}" if rec["主图"] is not None else "-"
        print(f"{rec['id']:<5} {str(rec['sku'])[:22]:<22} {rec['store'][:14]:<14} "
              f"{rec['旧image_count']!s:>5} {img_txt:>6} {main_txt:>7} "
              f"{rec['旧star']!s:>6} {star_txt:>6}  {img_ok}{star_ok} {rec['说明']}")
    print("-" * 110)
    if img_compared:
        print(f"图片数可对比 {img_compared} 条，一致 {img_match} 条，不一致 {img_compared - img_match} 条")
    if star_compared:
        print(f"星  级可对比 {star_compared} 条，一致 {star_match} 条，不一致 {star_compared - star_match} 条")

    with open(CSV_PATH, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    print(f"明细已写入: {CSV_PATH}")


if __name__ == "__main__":
    main()
