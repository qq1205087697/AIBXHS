# -*- coding: utf-8 -*-
"""星拓网页版网关服务（api-prod.startop.com）—— 反查流量词

app.startop.com（星拓研究工具）前端调用 api-prod.startop.com 的内部接口，
鉴权 = Authorization Bearer JWT + yignite-sign MD5 签名（经前端 JS 逆向实测）：
    yignite-sign = MD5( JSON.stringify(请求体 key 排序后) + "&" + userCode )  hex 小写
token 约 30 天有效（JWT exp），过期需从浏览器 localStorage.loginUserInfo 重新抓取，
凭证存数据库 startop_gateway_credentials 表（最新一条），表无数据回退 .env。

反查流量词接口（抓包实测）：
  POST /yy-research-service/keywordAsin/asinSearchTermList
  传参：asins（列表）/ country（站点 US/UK...）/ profileIds + storeIds（对齐网页端
        "按站点全选店铺"逻辑：传该站点全部授权店铺，经 GET
        /yy-amazon-auth/amz/amazonStore/siteStore 获取）/ beginDate + endDate
        （近 7 天 YYYY-MM-DD）/ current / size
  返回字段：keyword、translation、monthSearchs（可能为 "-"）、searchesRank、
        trafficProportion（流量占比%）、keywordType（主要/精准/精准长尾/新晋流量词）、
        naturePage/natureRank/natureTotalRank、popularTrends[16 周趋势] 等

为兼容现有评分服务（listing_scoring_service 依赖领星字段口径），返回行做了字段映射：
    keyword / month_searchs / is_traffic / is_long_tail / nature_page / nature_rank
    另保留 searches_rank / traffic_proportion / keyword_type 供扩展。
"""
import hashlib
import json
import re
import time
from datetime import date, timedelta
from typing import Dict, List, Optional

import requests

from config import get_settings

GW_BASE = "https://api-prod.startop.com/api"
REVERSE_PATH = "/yy-research-service/keywordAsin/asinSearchTermList"
NATURAL_TOP_PATH = "/yy-research-service/keywordAsin/naturalSearchTopAsin"
SITE_STORE_PATH = "/yy-amazon-auth/amz/amazonStore/siteStore"

SITE_STORE_CACHE_TTL = 300  # 店铺列表缓存 5 分钟
CRED_CACHE_TTL = 60         # 凭证缓存 60 秒

_SITE_STORE_CACHE: dict = {"data": None, "expires_at": 0.0}
_CRED_CACHE: dict = {"data": None, "expires_at": 0.0}


class StartopWebError(RuntimeError):
    """星拓网页版网关调用失败"""


# --------------------------------------------------------------------------- #
# 凭证（数据库 startop_gateway_credentials 最新一条，回退 .env）
# --------------------------------------------------------------------------- #
def _current_tenant_id() -> int:
    """凭证归属租户（读库按此隔离，禁止跨租户取用）。"""
    return get_settings().STARTOP_TENANT_ID


def _load_credentials() -> dict:
    if _CRED_CACHE["data"] and time.time() < _CRED_CACHE["expires_at"]:
        return _CRED_CACHE["data"]
    creds = None
    try:
        from database.database import SessionLocal
        from sqlalchemy import text
        db = SessionLocal()
        try:
            row = db.execute(text(
                "SELECT auth_token, user_code FROM startop_gateway_credentials "
                "WHERE tenant_id = :tid "
                "ORDER BY updated_at DESC, id DESC LIMIT 1"
            ), {"tid": _current_tenant_id()}).fetchone()
            if row and row[0]:
                creds = {"auth_token": row[0], "user_code": row[1] or ""}
        finally:
            db.close()
    except Exception:
        creds = None  # 表不存在等场景回退 .env
    if not creds:
        s = get_settings()
        if s.STARTOP_AUTH_TOKEN:
            creds = {"auth_token": s.STARTOP_AUTH_TOKEN, "user_code": s.STARTOP_USER_CODE}
    if creds:
        _CRED_CACHE["data"] = creds
        _CRED_CACHE["expires_at"] = time.time() + CRED_CACHE_TTL
    return creds


def save_credentials(auth_token: str, user_code: str = "", expires_at=None,
                     tenant_id: Optional[int] = None) -> None:
    """写入/更新凭证（每次插入新记录，读取端取当前租户最新一条）。"""
    from database.database import SessionLocal
    from sqlalchemy import text
    tid = tenant_id if tenant_id is not None else _current_tenant_id()
    db = SessionLocal()
    try:
        db.execute(text(
            "INSERT INTO startop_gateway_credentials (auth_token, user_code, expires_at, tenant_id) "
            "VALUES (:t, :u, :e, :tid)"
        ), {"t": auth_token.strip(), "u": (user_code or "").strip(),
            "e": expires_at, "tid": tid})
        db.commit()
    finally:
        db.close()
    _CRED_CACHE["data"] = None  # 立即失效缓存


# --------------------------------------------------------------------------- #
# 签名（对齐前端实现：key 排序 + 剔除 null + JSON.stringify + "&" + userCode）
# --------------------------------------------------------------------------- #
def _sort_normalize(value):
    """递归 key 排序并剔除 null（对齐前端 Ud 函数）。"""
    if not isinstance(value, (dict, list)):
        return value
    if isinstance(value, list):
        return [_sort_normalize(v) for v in value]
    out = {}
    for k in sorted(value.keys()):
        v = value[k]
        if v is None:
            continue
        out[k] = _sort_normalize(v)
    return out


def _sign(body: dict, user_code: str) -> str:
    text = json.dumps(_sort_normalize(body), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False) + "&" + (user_code or "")
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _web_headers(body: dict) -> dict:
    creds = _load_credentials()
    if not creds:
        raise StartopWebError(
            "星拓网关凭证未配置：请执行 python startop_traffic_word_stats.py creds <token> <user_code>"
            "（token 从 app.startop.com 登录后 F12 → localStorage.loginUserInfo 获取），"
            "或在 .env 设置 STARTOP_AUTH_TOKEN / STARTOP_USER_CODE")
    return {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + creds["auth_token"],
        "yignite-sign": _sign(body, creds["user_code"]),
    }


# --------------------------------------------------------------------------- #
# 授权店铺列表（profileId/storeId 来源）
# --------------------------------------------------------------------------- #
def get_site_store_list() -> List[dict]:
    """授权店铺列表（缓存 5 分钟）：
    [{"site": "US", "siteName": "美国", "stores": [{"storeId","storeName","profileId",...}]}]"""
    if _SITE_STORE_CACHE["data"] is not None and time.time() < _SITE_STORE_CACHE["expires_at"]:
        return _SITE_STORE_CACHE["data"]
    body = {}
    resp = requests.get(f"{GW_BASE}{SITE_STORE_PATH}", headers=_web_headers(body), timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        raise StartopWebError(f"获取授权店铺失败: {str(data)[:200]}")
    result = data.get("data") or []
    _SITE_STORE_CACHE["data"] = result
    _SITE_STORE_CACHE["expires_at"] = time.time() + SITE_STORE_CACHE_TTL
    return result


def get_site_stores(country: str) -> dict:
    """站点 → 该站点全部授权店铺；站点不在授权列表抛 StartopWebError。

    对齐星拓网页端逻辑：反查流量词时按站点勾选全部店铺（全选），因此
    profileIds/storeIds 传该站点全部店铺，而非单个店铺。
    """
    country = (country or "").strip().upper()
    for site in get_site_store_list():
        if site.get("site") == country:
            return {"site": site.get("site"), "site_name": site.get("siteName"),
                    "stores": site.get("stores") or []}
    raise StartopWebError(f"站点 {country} 不在星拓授权店铺列表中")


def site_exists(country: str) -> bool:
    """站点是否在星拓授权店铺列表中。"""
    country = (country or "").strip().upper()
    return any(site.get("site") == country for site in get_site_store_list())


# --------------------------------------------------------------------------- #
# 反查流量词
# --------------------------------------------------------------------------- #
def _last7_range() -> (str, str):  # noqa: UP011
    """近 7 天日期范围（含今天），对齐前端 sre 函数默认口径。"""
    today = date.today()
    return (today - timedelta(days=6)).strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")


def _to_int(value) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def _to_row(rec: dict) -> dict:
    """星拓原始记录 → 领星字段口径行（兼容现有评分/挑选逻辑）。"""
    types = [str(t) for t in (rec.get("keywordType") or []) if t]
    ms = _to_int(rec.get("monthSearchs"))
    proportion = 0.0
    m = re.search(r"([\d.]+)", str(rec.get("trafficProportion") or ""))
    if m:
        proportion = float(m.group(1))
    return {
        "keyword": (rec.get("keyword") or "").strip(),
        "month_searchs": ms,
        # 星拓类型映射：主要/精准流量词 → is_traffic=1；精准长尾词 → is_long_tail=1
        "is_traffic": "1" if ("主要流量词" in types or "精准流量词" in types or proportion >= 5.0) else "0",
        "is_long_tail": "1" if "精准长尾词" in types else "0",
        "nature_page": rec.get("naturePage"),
        "nature_rank": rec.get("natureRank"),
        # 星拓扩展字段（供挑选与展示）
        "searches_rank": rec.get("searchesRank"),
        "traffic_proportion": proportion,
        "keyword_type": ",".join(types),
        "translation": rec.get("translation"),
    }


def query_traffic_words(asin: str, country: str, profile_id: str = "",
                        length: int = 50, page: int = 1) -> List[dict]:
    """反查流量词：返回兼容领星口径的关键词行列表。

    - country 为 ASIN 所在站点国家码（US/UK/DE...），对齐网页端"按站点全选店铺"的
      查询方式：profileIds/storeIds 传该站点全部授权店铺
    - profile_id 仅测试对照单店时传入（只查该店铺），正式流水线不传
    """
    site = get_site_stores(country)
    if profile_id:
        stores = [st for st in site["stores"] if str(st.get("profileId")) == str(profile_id)]
        if not stores:
            raise StartopWebError(f"profileId={profile_id} 不在站点 {site['site']} 授权店铺列表中")
    else:
        stores = site["stores"]
    begin_date, end_date = _last7_range()
    body = {
        "asins": [(asin or "").strip().upper()],
        "beginDate": begin_date,
        "country": site["site"],
        "current": page,
        "endDate": end_date,
        "profileIds": [str(st.get("profileId")) for st in stores if st.get("profileId")],
        "size": length,
        "storeIds": [str(st.get("storeId")) for st in stores if st.get("storeId")],
    }
    resp = requests.post(f"{GW_BASE}{REVERSE_PATH}", json=body,
                         headers=_web_headers(body), timeout=60)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        raise StartopWebError(f"反查流量词失败: {str(data.get('msg') or data)[:200]}")
    records = (data.get("data") or {}).get("records") or []
    rows = [_to_row(r) for r in records]
    return [r for r in rows if r["keyword"]]


def pick_traffic_words(rows: List[dict], limit: int = 5) -> List[str]:
    """从反查结果中挑选最多 limit 组流量词。

    规则：优先 is_traffic=1 的词，按流量占比降序（无占比数据回退月搜索量）取前 limit 组。
    """
    def sort_key(r: dict):
        prop = r.get("traffic_proportion")
        if prop is None:  # 领星口径行无占比字段 → 用月搜索量
            return (0, _to_int(r.get("month_searchs")))
        return (1, float(prop))

    traffic = [r for r in rows if str(r.get("is_traffic")) == "1"]
    pool = traffic if traffic else rows
    pool = sorted(pool, key=sort_key, reverse=True)
    return [(r.get("keyword") or "").strip() for r in pool[:limit] if (r.get("keyword") or "").strip()]


def query_natural_top_asins(country: str, keywords: List[str],
                            query_ac_product: bool = False) -> Dict[str, List[dict]]:
    """查询每个流量词"自然排名前10商品"（竞品候选：asin/title/imageUrl/price 等）。

    对齐网页端传参：{country, keywords, queryAcProduct}；返回 {keyword: [商品...]}。
    """
    keywords = [k.strip() for k in (keywords or []) if k and k.strip()]
    if not keywords:
        return {}
    site = get_site_stores(country)
    body = {
        "country": site["site"],
        "keywords": keywords,
        "queryAcProduct": query_ac_product,
    }
    resp = requests.post(f"{GW_BASE}{NATURAL_TOP_PATH}", json=body,
                         headers=_web_headers(body), timeout=60)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        raise StartopWebError(f"查询自然排名TOP商品失败: {str(data.get('msg') or data)[:200]}")
    result: Dict[str, List[dict]] = {}
    for item in (data.get("data") or []):
        kw = (item.get("keyword") or "").strip()
        if kw:
            result[kw] = item.get("naturalSearchTopTenAsin") or []
    return result


def fetch_traffic_keywords(asin: str, country: str, limit: int = 5) -> List[str]:
    """一站式：反查流量词并挑选不超过 limit 组关键词（页面优化机器人参考流量词用）。"""
    rows = query_traffic_words(asin, country)
    return pick_traffic_words(rows, limit=limit)
