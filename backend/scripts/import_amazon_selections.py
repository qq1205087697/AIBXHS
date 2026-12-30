"""
脚本：把亚马逊选品抓取数据写入「选品机器人」表 product_selections，
写入时跳过数据库里已存在的 ASIN（同租户、未软删除，忽略大小写）。

背景：
- 选品机器人前端页面（/product-selection）对应 product_selections 表；
- 抓取侧是 SQL 直写数据库（见 services/scheduler.py 中「抓取是SQL直写数据库」），
  而该表上的 ASIN 只有普通索引 ix_product_selections_asin，没有唯一约束，
  因此重复抓取会写入重复 ASIN；
- 本脚本在写入前统一做 ASIN 去重（库内已存在 + 本批次内重复），只插入新数据。

用法：
    cd backend
    python scripts/import_amazon_selections.py -f scraped.json --tenant-id 1
    python scripts/import_amazon_selections.py -f scraped.json --dry-run

输入文件：JSON，可以是数组，也可以是 {"items": [...]}；每条记录字段可用下列任意别名：
    asin            必填，ASIN
    product_title   必填，别名 title / product_name
    url             别名 link / product_url
    image_url       别名 main_image / image / img
    rating          别名 stars / star
    review_count    别名 reviews / review_num
    keywords        别名 keyword
    price / commission / first_leg_cost / last_mile_cost / weight_kg
    cost_at_15_profit / product_type(type) / site(marketplace)
    monthly_sales(sales) / traffic_trend / scrape_rate
    category_path    类目完整路径列表（别名 category / categories），
                     如 ["Home & Kitchen","Party Supplies","Decorations","Banners"]

入库字段归属：
    category     写类目完整路径的 JSON 数组（与库内历史记录格式一致）
    product_type 写类目叶子名（路径第 4 项，不足 4 项取最后一项）
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text

from database.database import engine

# 抓取数据字段别名 -> product_selections 列名
FIELD_ALIASES = {
    "asin": ("asin",),
    "product_title": ("product_title", "title", "product_name"),
    "url": ("url", "link", "product_url"),
    "image_url": ("image_url", "main_image", "image", "img"),
    "rating": ("rating", "stars", "star"),
    "review_count": ("review_count", "reviews", "review_num"),
    "keywords": ("keywords", "keyword"),
    "price": ("price",),
    "commission": ("commission", "referral_fee"),
    "first_leg_cost": ("first_leg_cost", "first_leg"),
    "last_mile_cost": ("last_mile_cost", "last_mile", "fba_fee"),
    "weight_kg": ("weight_kg", "weight"),
    "cost_at_15_profit": ("cost_at_15_profit",),
    "product_type": ("product_type", "type"),
    "site": ("site", "marketplace"),
    "monthly_sales": ("monthly_sales", "sales"),
    "traffic_trend": ("traffic_trend",),
    "scrape_rate": ("scrape_rate",),
}

INT_FIELDS = {"review_count", "monthly_sales"}
FLOAT_FIELDS = {"rating", "price", "commission", "first_leg_cost", "last_mile_cost",
                "weight_kg", "cost_at_15_profit", "scrape_rate"}
JSON_FIELDS = {"traffic_trend"}

# 类目路径来源字段（完整路径，用于写 category）与其叶子名规则：
# 取路径第 4 项，不足 4 项取最后一项，写入 product_type
CATEGORY_PATH_KEYS = ("category_path", "category", "categories")

INSERT_SQL = text("""
    INSERT INTO product_selections (
        tenant_id, product_title, url, asin, image_url, rating, review_count,
        keywords, price, commission, first_leg_cost, last_mile_cost, weight_kg,
        cost_at_15_profit, product_type, site, monthly_sales, traffic_trend, category, scrape_rate
    ) VALUES (
        :tenant_id, :product_title, :url, :asin, :image_url, :rating, :review_count,
        :keywords, :price, :commission, :first_leg_cost, :last_mile_cost, :weight_kg,
        :cost_at_15_profit, :product_type, :site, :monthly_sales, :traffic_trend, :category, :scrape_rate
    )
""")


def _pick(raw: dict, field: str):
    """按别名从抓取记录里取值，取不到返回 None"""
    for name in FIELD_ALIASES[field]:
        if name in raw and raw[name] not in (None, ""):
            return raw[name]
    return None


def _to_int(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        return int(float(str(v).replace(",", "").strip()))
    except (TypeError, ValueError):
        return None


def _to_float(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").replace("$", "").replace("€", "")
                     .replace("£", "").strip())
    except (TypeError, ValueError):
        return None


def _to_json_text(v):
    """traffic_trend：列表或字典序列化为 JSON 字符串；已是字符串则原样保留"""
    if v is None:
        return None
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _split_category(raw: dict):
    """从抓取记录取类目路径 -> (category 列值, product_type 列值)

    category 写完整路径的 JSON 数组（与库内历史格式一致，如
    ["Home & Kitchen", "Party Supplies", "Decorations", "Banners"]）；
    product_type 写叶子名：路径第 4 项，不足 4 项取最后一项。
    若只给了叶子字符串（没有路径），category 留空、product_type 写该字符串。
    """
    path = None
    for key in CATEGORY_PATH_KEYS:
        if raw.get(key):
            path = raw[key]
            break
    if isinstance(path, str):
        try:
            parsed = json.loads(path)
        except (ValueError, TypeError):
            parsed = None
        path = parsed if isinstance(parsed, list) else path

    if isinstance(path, list):
        parts = [str(p).strip() for p in path if str(p).strip()]
        if parts:
            leaf = parts[3] if len(parts) >= 4 else parts[-1]
            return json.dumps(parts, ensure_ascii=False), leaf
        return None, None
    if isinstance(path, str) and path.strip():
        return None, path.strip()
    return None, None


def normalize(raw: dict) -> dict:
    """抓取记录 -> product_selections 插入参数（字段对不上时为 None，由下方校验决定是否跳过）"""
    row = {}
    for field in FIELD_ALIASES:
        value = _pick(raw, field)
        if field == "asin":
            row[field] = str(value).strip().upper() if value else None
        elif field in INT_FIELDS:
            row[field] = _to_int(value)
        elif field in FLOAT_FIELDS:
            row[field] = _to_float(value)
        elif field in JSON_FIELDS:
            row[field] = _to_json_text(value)
        else:
            row[field] = str(value).strip() if value is not None else None

    category_json, leaf = _split_category(raw)
    row["category"] = category_json
    if not row.get("product_type"):
        row["product_type"] = leaf
    return row


def load_items(path: str) -> list:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("items") or data.get("data") or []
    if not isinstance(data, list):
        raise ValueError('输入 JSON 必须是数组，或 {"items": [...]}')
    return [item for item in data if isinstance(item, dict)]


def existing_asins(conn, tenant_id: int) -> set:
    """库里该租户已存在的 ASIN（未软删除，忽略大小写）"""
    rows = conn.execute(text(
        "SELECT UPPER(asin) FROM product_selections "
        "WHERE tenant_id = :tid AND asin IS NOT NULL AND asin <> '' AND deleted_at IS NULL"
    ), {"tid": tenant_id}).fetchall()
    return {r[0] for r in rows if r[0]}


def import_items(items: list, tenant_id: int, dry_run: bool = False) -> dict:
    """逐条写入，返回统计与明细。dry_run=True 时全部写入后回滚，不落库"""
    stats = {"total": len(items), "inserted": 0, "skipped_existing": 0,
             "skipped_batch_dup": 0, "invalid": 0, "failed": 0, "ids": []}
    skipped_asins, invalid_rows = [], []

    conn = engine.connect()
    trans = conn.begin()
    try:
        known = existing_asins(conn, tenant_id)
        batch_seen = set()
        for idx, raw in enumerate(items, start=1):
            row = normalize(raw)
            if not row["asin"] or not row["product_title"]:
                stats["invalid"] += 1
                invalid_rows.append(idx)
                continue
            if row["asin"] in known:
                stats["skipped_existing"] += 1
                skipped_asins.append(row["asin"])
                continue
            if row["asin"] in batch_seen:
                stats["skipped_batch_dup"] += 1
                continue

            row["tenant_id"] = tenant_id
            try:
                result = conn.execute(INSERT_SQL, row)
                stats["inserted"] += 1
                stats["ids"].append(result.lastrowid)
                batch_seen.add(row["asin"])
            except Exception as e:
                stats["failed"] += 1
                print(f"[fail] 第 {idx} 条 ASIN={row['asin']} 写入失败: {e}")

        if dry_run:
            trans.rollback()
        else:
            trans.commit()
    except Exception:
        trans.rollback()
        raise
    finally:
        conn.close()

    return {"stats": stats, "skipped_asins": skipped_asins,
            "invalid_rows": invalid_rows, "dry_run": dry_run}


def main():
    parser = argparse.ArgumentParser(description="亚马逊选品抓取数据入库（跳过已存在 ASIN）")
    parser.add_argument("-f", "--file", required=True, help="抓取数据 JSON 文件路径")
    parser.add_argument("--tenant-id", type=int, default=1, help="写入租户 ID，默认 1（宝鑫华盛）")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库")
    args = parser.parse_args()

    items = load_items(args.file)
    print(f"[info] 读取抓取数据 {len(items)} 条，目标租户 {args.tenant_id}")

    result = import_items(items, args.tenant_id, dry_run=args.dry_run)
    s = result["stats"]
    print(f"[done] 共 {s['total']} 条：写入 {s['inserted']}，"
          f"跳过(库中已有 ASIN) {s['skipped_existing']}，"
          f"跳过(本批次重复) {s['skipped_batch_dup']}，"
          f"字段缺失 {s['invalid']}，失败 {s['failed']}")
    if result["skipped_asins"]:
        print(f"[skip] 已存在 ASIN: {', '.join(result['skipped_asins'][:20])}"
              + (" ..." if len(result["skipped_asins"]) > 20 else ""))
    if result["invalid_rows"]:
        print(f"[warn] 缺少 asin/product_title 的记录序号: {result['invalid_rows'][:20]}")
    if s["ids"]:
        print(f"[ids]  新写入记录 ID: {s['ids']}")
    if result["dry_run"]:
        print("[dry-run] 已回滚，未写入数据库")


if __name__ == "__main__":
    main()
