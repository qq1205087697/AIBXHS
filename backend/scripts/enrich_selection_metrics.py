"""
脚本：给「选品机器人」已有记录补齐 佣金/尾程/重量/关键词/流量趋势/月销量/头程/最高进货价。

数据来源：
- 佣金、尾程、重量：卖家精灵 FBA 利润接口 das-server.tool4seller.cn/ap/fba/calculate
- 关键词：欧鹭 /gw/search/api/asin/keywords/list
- 流量趋势、月销量：欧鹭 /gw/search/api/products/dataTrends?type=SALES_VOLUME
- 汇率：Frankfurter（与后端 _get_cny_rates 同源，1 外币兑人民币）
- 头程 = round(重量(kg) × 货代费(美国30/其他25) / 汇率, 3)
- 最高进货价(毛利15%) = round((售价 - 头程 - 尾程 - 佣金 - 售价×0.15×2 - 售价×0.02 - 售价×0.06) × 汇率, 2)
  德国/英国再减税费（站点税率，默认 20%）；计算结果 < 0 的不写入

欧鹭会话：从环境变量 OALUR_SESSION 读取（脚本内不保存、不打印完整值）。
    先登录 vip.oalur.com（登录含滑块验证），浏览器 DevTools 里复制 Cookie 中 OALUR_SESSION 的值，
    然后设置环境变量再运行：
        PowerShell:  $env:OALUR_SESSION="粘贴值"
        cmd:         set OALUR_SESSION=粘贴值

用法：
    cd backend
    python scripts/enrich_selection_metrics.py --ids 7781-7820 --dry-run --dump
    python scripts/enrich_selection_metrics.py --ids 7781-7820

--dump 会把每个 ASIN 的接口原始返回存到 %TEMP%\\selection_enrich_dump\\ 便于校准字段解析。
接口返回拿不到值的字段保持原值不动，不写入猜测数据。
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
from sqlalchemy import text

from database.database import engine

OALUR = "https://vip.oalur.com"
KEYWORDS_API = OALUR + "/gw/search/api/asin/keywords/list"
TRENDS_API = OALUR + "/gw/search/api/products/dataTrends"
FBA_URL = "https://das-server.tool4seller.cn/ap/fba/calculate"
RATE_API = "https://api.frankfurter.dev/v2/rates?base=CNY"

MARKETPLACE_ID = {"us": "ATVPDKIKX0DER", "de": "A1PA6795UKMFR9", "uk": "A1F83G8C2ARO7P"}
OALUR_SITE = {"us": "US", "de": "DE", "uk": "UK"}
SITE_CURRENCY = {"us": "USD", "de": "EUR", "uk": "GBP"}
TAX_RATE = {"us": 0.0, "de": 0.20, "uk": 0.20}
FREIGHT_PER_KG = {"us": 30.0, "de": 25.0, "uk": 25.0}
WEIGHT_UNIT_TO_KG = {"pounds": 0.45359237, "lb": 0.45359237, "lbs": 0.45359237,
                     "kilograms": 1.0, "kg": 1.0, "grams": 0.001, "g": 0.001,
                     "ounces": 0.0283495, "oz": 0.0283495}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36")


def site_key(site):
    s = (site or "").lower()
    if "德" in s or "de" in s:
        return "de"
    if "英" in s or "uk" in s or "gb" in s:
        return "uk"
    return "us"


def get_rates():
    """1 外币兑人民币，返回 {USD: 7.1, EUR: 8.2, GBP: 9.4}"""
    try:
        data = httpx.get(RATE_API, timeout=15).json()
        out = {}
        for item in data if isinstance(data, list) else []:
            q, r = item.get("quote"), item.get("rate")
            if q in ("USD", "EUR", "GBP") and r:
                out[q] = round(1.0 / float(r), 6)
        return out
    except Exception as e:
        print(f"[warn] 获取汇率失败: {e}")
        return {}


def oalur_headers():
    """会话来源：环境变量 OALUR_SESSION 优先，其次 %TEMP%\\oalur_session.txt（由登录脚本写入）"""
    session = os.environ.get("OALUR_SESSION", "").strip()
    source = "环境变量"
    if not session:
        cookie_file = os.environ.get("OALUR_SESSION_FILE") or os.path.join(
            tempfile.gettempdir(), "oalur_session.txt")
        if os.path.exists(cookie_file):
            with open(cookie_file, encoding="utf-8") as f:
                session = f.read().strip()
            source = cookie_file
    if not session:
        return None
    print(f"[info] 已读取欧鹭会话（来源: {source}，长度 {len(session)}）")
    return {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": OALUR,
        "Referer": OALUR + "/home?site=US",
        "Cookie": f"OALUR_SESSION={session}",
    }


def _save_dump(dump_dir, asin, name, payload):
    if not dump_dir:
        return
    os.makedirs(dump_dir, exist_ok=True)
    with open(os.path.join(dump_dir, f"{asin}_{name}.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)


def fetch_keywords(asin, site, headers, dump_dir=None):
    """返回关键词列表（最多5个），失败返回 None"""
    body = {"date": "", "asins": [asin], "flowType": "", "flowTypeList": [],
            "orderBy": "DESC", "orderField": "transSales", "keyword": "", "exclude": "",
            "pageNo": 1, "pageSize": 5, "recentMonth": True, "needPasin": False}
    payload = None
    for attempt in range(3):
        try:
            r = httpx.post(KEYWORDS_API, params={"site": OALUR_SITE[site], "platform": "AMAZON"},
                           headers=headers, json=body, timeout=25)
            payload = r.json()
            break
        except Exception as e:
            if attempt == 2:
                print(f"  [keywords] {asin} 请求失败: {type(e).__name__} {e}")
                return None
            time.sleep(1.5)
    _save_dump(dump_dir, asin, "keywords", payload)
    if payload.get("code") not in (0, 200, "0", "200"):
        print(f"  [keywords] {asin} 返回异常: {str(payload)[:120]}")
        return None
    data = payload.get("data")
    rows = []
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        for key in ("list", "records", "rows", "items", "data"):
            if isinstance(data.get(key), list):
                rows = data[key]
                break
    kws = []
    for row in rows:
        if isinstance(row, dict):
            kw = row.get("keyword") or row.get("kw") or row.get("word") or row.get("searchTerm")
            if kw:
                kws.append(str(kw).strip())
    return kws[:5] if kws else None


def fetch_trend(asin, site, headers, dump_dir=None):
    """返回 ({月份: 销量}, 最新月销量)，解析不出返回 (None, None)"""
    payload = None
    for attempt in range(3):
        try:
            r = httpx.get(TRENDS_API, params={"site": OALUR_SITE[site], "lang": "en", "asin": asin,
                                             "type": "SALES_VOLUME", "platform": "AMAZON"},
                          headers=headers, timeout=25)
            payload = r.json()
            break
        except Exception as e:
            if attempt == 2:
                print(f"  [trend] {asin} 请求失败: {type(e).__name__} {e}")
                return None, None
            time.sleep(1.5)
    _save_dump(dump_dir, asin, "trend", payload)
    if payload.get("code") not in (0, 200, "0", "200"):
        print(f"  [trend] {asin} 返回异常: {str(payload)[:120]}")
        return None, None

    data = payload.get("data")
    # 实际返回形态：data.dates 与 data.salesNumber 为等长平行数组
    if isinstance(data, dict) and isinstance(data.get("dates"), list):
        series = {}
        for month, value in zip(data["dates"], data.get("salesNumber") or []):
            if not month or value is None:
                continue
            try:
                series[str(month)[:7]] = int(float(value))
            except (TypeError, ValueError):
                continue
        if series:
            return series, series[max(series)]
    rows = None
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        for key in ("list", "data", "trends", "items", "rows", "records", "salesVolume"):
            if isinstance(data.get(key), list):
                rows = data[key]
                break
    if not rows:
        return None, None

    series = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        month = next((row[k] for k in ("month", "date", "time", "ym", "monthStr") if row.get(k)), None)
        value = next((row[k] for k in ("num", "value", "sales", "salesVolume", "count", "volume")
                      if row.get(k) is not None), None)
        if month and value is not None:
            try:
                series[str(month)[:7]] = int(float(value))
            except (TypeError, ValueError):
                continue
    if not series:
        return None, None
    latest = series[sorted(series)[-1]]
    return series, latest


def fetch_fba(asin, site):
    """返回 {commission, last_mile, weight_kg, amount, currency}；接口返回与站点币种不符时视为无效"""
    best = {"commission": 0.0, "last_mile": 0.0, "weight_kg": 0.0,
            "amount": 0.0, "currency": None}
    for _ in range(3):
        try:
            r = httpx.get(FBA_URL, params={"marketplaceId": MARKETPLACE_ID[site], "asin": asin,
                                           "amount": "0.00"},
                          headers={"User-Agent": UA, "Accept": "application/json"}, timeout=25)
            payload = r.json() or {}
            if not isinstance(payload, dict) or payload.get("status") != 1:
                raise ValueError(str(payload)[:120])
            c = payload.get("content")
            if not isinstance(c, dict):
                raise ValueError(f"content 非对象: {str(c)[:120]}")
        except Exception as e:
            print(f"  [fba] {asin} 第{_ + 1}次失败: {e}")
            time.sleep(1)
            continue
        best["currency"] = c.get("currencyCode")
        best["commission"] = max(best["commission"], float(c.get("referralFee") or 0))
        best["last_mile"] = max(best["last_mile"], float(c.get("fbaFee") or 0))
        unit = (c.get("weightUnits") or "").lower()
        best["weight_kg"] = max(best["weight_kg"], round(
            float(c.get("weight") or 0) * WEIGHT_UNIT_TO_KG.get(unit, 1.0), 3))
        best["amount"] = max(best["amount"], float(c.get("amount") or 0))
        break
    return best


def calc_first_leg(weight_kg, site, rate):
    if not weight_kg or not rate or rate <= 1:
        return None
    return round(weight_kg * FREIGHT_PER_KG[site] / rate, 3)


def calc_cost(price, first_leg, last_mile, commission, site, rate):
    """最高进货价（毛利15%）；<0 返回 None（不写入）"""
    if not price or not rate or rate <= 1:
        return None
    price = float(price)
    ded = price * 0.15 * 2 + price * 0.02 + price * 0.06
    if site in ("de", "uk"):
        ded += price * TAX_RATE[site]
    value = round((price - (first_leg or 0) - (last_mile or 0) - (commission or 0) - ded) * rate, 2)
    return value if value > 0 else None


def parse_ids(spec):
    if not spec:
        return None
    ids = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            ids.extend(range(int(a), int(b) + 1))
        elif part:
            ids.append(int(part))
    return ids


def main():
    parser = argparse.ArgumentParser(description="补齐选品记录的利润/关键词/流量字段")
    parser.add_argument("--ids", help="记录 ID，支持区间与逗号，如 7781-7820")
    parser.add_argument("--asins", help="逗号分隔的 ASIN")
    parser.add_argument("--tenant-id", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库")
    parser.add_argument("--dump", action="store_true", help="保存接口原始返回，便于校准解析")
    args = parser.parse_args()

    headers = oalur_headers()
    if not headers:
        print("[warn] 未设置环境变量 OALUR_SESSION，本次跳过 关键词/流量趋势/月销量，"
              "只补 佣金/尾程/重量/头程/最高进货价。")
        print("       需要补这三个字段时：登录 vip.oalur.com，从浏览器 Cookie 复制 OALUR_SESSION，再")
        print('       PowerShell: $env:OALUR_SESSION="粘贴值"')

    dump_dir = os.path.join(tempfile.gettempdir(), "selection_enrich_dump") if args.dump else None
    rates = get_rates()
    print(f"[info] 汇率: {rates or '未取到'}")

    where, params = ["tenant_id = :tid", "deleted_at IS NULL"], {"tid": args.tenant_id}
    ids = parse_ids(args.ids)
    if ids:
        where.append(f"id IN ({','.join(str(i) for i in ids)})")
    if args.asins:
        asins = [a.strip().upper() for a in args.asins.split(",") if a.strip()]
        where.append("asin IN (%s)" % ",".join(":a%d" % i for i in range(len(asins))))
        params.update({f"a{i}": a for i, a in enumerate(asins)})

    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, asin, site, price, commission, first_leg_cost, last_mile_cost, "
            "weight_kg, keywords, traffic_trend, monthly_sales, cost_at_15_profit "
            f"FROM product_selections WHERE {' AND '.join(where)} ORDER BY id"
        ), params).fetchall()

    print(f"[info] 待补记录 {len(rows)} 条")
    stats = {"total": len(rows), "commission": 0, "last_mile": 0, "weight": 0,
             "keywords": 0, "trend": 0, "sales": 0, "first_leg": 0, "cost": 0, "excluded_cost": 0}
    updates = []

    for rid, asin, site, price, *_ in rows:
        key = site_key(site)
        currency = SITE_CURRENCY[key]
        rate = rates.get(currency)
        print(f"- {rid} {asin} site={site} price={price}")

        fba = fetch_fba(asin, key)
        # 只保留币种校验：接口币种必须与站点一致，避免别站数据混入
        valid_fba = fba["currency"] == currency
        if not fba["currency"]:
            print("  [fba] 未取到返回，佣金/尾程/重量不写入")
        elif not valid_fba:
            print(f"  [fba] 币种不符（接口 {fba['currency']} / 站点 {currency}），佣金/尾程/重量不写入")
        commission = fba["commission"] if valid_fba else None
        last_mile = fba["last_mile"] if valid_fba else None
        weight = fba["weight_kg"] if valid_fba and fba["weight_kg"] > 0 else None

        kws = fetch_keywords(asin, key, headers, dump_dir) if headers else None
        series, latest_sales = (fetch_trend(asin, key, headers, dump_dir)
                                if headers else (None, None))

        first_leg = calc_first_leg(weight, key, rate)
        # 佣金/尾程/头程缺任意一项时不算最高进货价，避免写入偏高的错误成本
        cost = (calc_cost(price, first_leg, last_mile, commission, key, rate)
                if (commission is not None and last_mile is not None and first_leg is not None)
                else None)

        record = {
            "id": rid,
            "commission": commission,
            "last_mile_cost": last_mile,
            "weight_kg": weight,
            "keywords": ", ".join(kws) if kws else None,
            "traffic_trend": str(series) if series else None,
            "monthly_sales": latest_sales,
            "first_leg_cost": first_leg,
            "cost_at_15_profit": cost,
        }
        updates.append(record)
        filled = [k for k in ("commission", "last_mile_cost", "weight_kg", "keywords",
                              "traffic_trend", "monthly_sales", "first_leg_cost",
                              "cost_at_15_profit") if record[k] is not None]
        print("  补上: " + (", ".join(filled) if filled else "无")
              + ("" if cost is not None else " | 最高进货价为空或<=0，不写入"))
        for f in filled:
            if f in ("keywords", "traffic_trend"):
                continue
            stats[{"commission": "commission", "last_mile_cost": "last_mile",
                   "weight_kg": "weight", "monthly_sales": "sales",
                   "first_leg_cost": "first_leg", "cost_at_15_profit": "cost"}[f]] += 1
        if kws:
            stats["keywords"] += 1
        if series:
            stats["trend"] += 1
        if cost is None:
            stats["excluded_cost"] += 1

    if args.dry_run:
        print("[dry-run] 未写库")
    else:
        with engine.begin() as conn:
            for r in updates:
                conn.execute(text("""
                    UPDATE product_selections SET
                        commission = COALESCE(:commission, commission),
                        last_mile_cost = COALESCE(:last_mile_cost, last_mile_cost),
                        weight_kg = COALESCE(:weight_kg, weight_kg),
                        keywords = COALESCE(:keywords, keywords),
                        traffic_trend = COALESCE(:traffic_trend, traffic_trend),
                        monthly_sales = COALESCE(:monthly_sales, monthly_sales),
                        first_leg_cost = COALESCE(:first_leg_cost, first_leg_cost),
                        cost_at_15_profit = COALESCE(:cost_at_15_profit, cost_at_15_profit),
                        updated_at = NOW()
                    WHERE id = :id
                """), r)
        print(f"[ok] 已更新 {len(updates)} 条（拿不到值的字段保持原值）")

    print("[summary] " + json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
