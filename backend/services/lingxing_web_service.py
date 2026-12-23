# -*- coding: utf-8 -*-
"""领星网页版内部网关服务（gw.lingxingerp.com）—— 反查流量词

与开放平台（openapi.lingxing.com，app_key/sign 鉴权）不同，此网关是领星网页版
广告模块使用的内部接口，鉴权靠登录态请求头（auth-token + x-ak-* 系列），
凭证配置在 .env（LINGXING_WEB_*），auth-token 过期需重新抓包更新。

反查流量词接口（未在开放文档中，经抓包实测）：
  POST /pb-newad-web/v2/ad_report/keyword_plan/asin_upgrade/check_st
  传参：asin / country（ASIN 所在站点）/ profile_id（广告账号，必传，否则 data 为空）/
        page / length / report_period（WEEK/MONTH...）
  返回字段：keyword、month_searchs（月搜索量）、is_traffic（是否流量词）、
        is_long_tail（是否长尾词）、nature_page/nature_rank（自然排名）、
        sb_*/sbv_*/sp_*（广告排名，无则为 null）

profile_id 来源（官方开放平台）：POST /basicOpen/baseData/account/list（type=seller）
"""
import time
from typing import Dict, List, Optional

import requests

from config import get_settings
from services.lingxing_service import LingxingError, call_api

GW_BASE = "https://gw.lingxingerp.com"
TRAFFIC_WORD_PATH = "/pb-newad-web/v2/ad_report/keyword_plan/asin_upgrade/check_st"
ACCOUNT_LIST_PATH = "/basicOpen/baseData/account/list"

_PROFILE_MAP_CACHE: Dict[str, dict] = {"data": None, "expires_at": 0.0}
PROFILE_CACHE_TTL = 300  # 广告账号列表缓存 5 分钟


class LingxingWebError(RuntimeError):
    """领星网页版网关调用失败"""


def _web_headers() -> dict:
    """构造 gw 网关登录态请求头（凭证来自 .env LINGXING_WEB_*）。"""
    s = get_settings()
    if not s.LINGXING_WEB_AUTH_TOKEN or not s.LINGXING_WEB_COMPANY_ID:
        raise LingxingWebError(
            "领星网页版网关凭证未配置：请在 .env 中设置 LINGXING_WEB_AUTH_TOKEN / "
            "LINGXING_WEB_COMPANY_ID（从领星网页版 F12 抓包获取）")
    return {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN",
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": "https://ads.lingxing.com",
        "Referer": "https://ads.lingxing.com/",
        "ak-origin": "https://erp.lingxing.com",
        "auth-token": s.LINGXING_WEB_AUTH_TOKEN,
        "x-ak-company-id": s.LINGXING_WEB_COMPANY_ID,
        "x-ak-env-key": s.LINGXING_WEB_ENV_KEY,
        "x-ak-uid": s.LINGXING_WEB_UID,
        "x-ak-version": "1.1.5.0.000",
        "x-ak-zid": s.LINGXING_WEB_ZID,
    }


def query_traffic_words(asin: str, country: str, profile_id: str,
                        report_period: str = "WEEK", length: int = 50,
                        page: int = 1) -> List[dict]:
    """反查流量词：返回关键词行列表（keyword/month_searchs/is_traffic/...）。

    - country 为 ASIN 所在站点国家码（US/UK/DE...），与 profile_id 所属国家无关
    - profile_id 必传：省略不报错但 data 为空
    """
    body = {
        "length": length,
        "asin": (asin or "").strip(),
        "country": (country or "").strip().upper(),
        "page": page,
        "profile_id": str(profile_id),
        "report_period": report_period,
    }
    resp = requests.post(f"{GW_BASE}{TRAFFIC_WORD_PATH}", json=body,
                         headers=_web_headers(), timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("success"):
        raise LingxingWebError(f"反查流量词失败: {str(data)[:200]}")
    return data.get("data") or []


def get_account_profile_map() -> Dict[str, str]:
    """领星 sid → 亚马逊广告 profile_id 映射（官方开放平台账号列表，缓存 5 分钟）。"""
    if _PROFILE_MAP_CACHE["data"] and time.time() < _PROFILE_MAP_CACHE["expires_at"]:
        return _PROFILE_MAP_CACHE["data"]
    rows = call_api("POST", ACCOUNT_LIST_PATH, {"type": "seller", "offset": 0, "length": 200})
    result = {str(r.get("sid")): str(r.get("profile_id"))
              for r in (rows or []) if r.get("sid") and r.get("profile_id")}
    _PROFILE_MAP_CACHE["data"] = result
    _PROFILE_MAP_CACHE["expires_at"] = time.time() + PROFILE_CACHE_TTL
    return result


def _to_int(value) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def pick_traffic_words(rows: List[dict], limit: int = 5) -> List[str]:
    """从反查结果中挑选最多 limit 组流量词。

    规则：优先 is_traffic=1 的词，按月搜索量降序取前 limit 组；
    无 is_traffic=1 的词时回退按月搜索量取全部结果前 limit 组。
    """
    traffic = [r for r in rows if str(r.get("is_traffic")) == "1"]
    pool = traffic if traffic else rows
    pool = sorted(pool, key=lambda r: _to_int(r.get("month_searchs")), reverse=True)
    return [(r.get("keyword") or "").strip() for r in pool[:limit] if (r.get("keyword") or "").strip()]


def fetch_traffic_keywords(asin: str, country: str, profile_id: str,
                           limit: int = 5, report_period: str = "WEEK") -> List[str]:
    """一站式：反查流量词并挑选不超过 limit 组关键词（页面优化机器人参考流量词用）。"""
    rows = query_traffic_words(asin, country, profile_id, report_period=report_period)
    return pick_traffic_words(rows, limit=limit)
