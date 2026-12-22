# -*- coding: utf-8 -*-
"""Listing 埋词评分服务（页面优化机器人）—— 领星反查流量词适配版

由 RPA 埋词评分模块重写：原版权重公式依赖 search_volume/traffic_share/cvr（转化率），
领星反查流量词接口不返回这些参数，改用可用参数构建词权重：
    raw_w = log1p(month_searchs) × (1 + 0.2×is_traffic) × (0.85 if is_long_tail else 1.0)
对数压缩搜索量差异，避免大词完全主导；is_traffic/is_long_tail 做分层加成/折减。

评分体系（各项满分 10 分，与 product_page_info 评分字段口径一致）：
  - keywords_rating            埋词综合分 = 四维度总分/10
      四维度（0-100）：加权覆盖 40 + 位置质量 30 + 词频健康 15 + 结构完整 15
  - title_rating               标题评分 = 前40字符覆盖×0.6 + 后段×0.4（10分制）
  - description_rating         五点评分 = 五点覆盖加权分
  - product_description_rating 产品描述评分 = 描述覆盖加权分
  - ad_rating                  广告评分：≥3个=10（满分），0/1/2 个 = 0/3/6 分
  - image_rating               图片评分：≥7张=10（满分），不满=每张1分
  - aplus_rating               A+评分：高级=10，普通=5，无=0
  - video_rating               视频评分：有=10，无=0
"""
import math
import re
from typing import Dict, List, Optional

# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
MAX_COVERAGE = 40.0      # 加权覆盖维度满分（0-100 制）
MAX_POSITION = 30.0      # 位置质量维度满分
MAX_FREQUENCY = 15.0     # 词频健康维度满分
MAX_STRUCTURE = 15.0     # 结构完整维度满分

POSITION_FACTORS = {     # 位置因子（A9 权重高→低）
    "title_front_40": 1.0,
    "title_rest": 0.9,
    "bullets": 0.75,
    "description": 0.6,
    "backend_keywords": 0.4,
}

TRAFFIC_BOOST = 1.2      # is_traffic=1 加成
LONG_TAIL_FACTOR = 0.85  # is_long_tail=1 折减（精准长尾，覆盖价值略低）
CORE_MS_THRESHOLD = 20000    # 月搜索量 ≥2万 视为核心大词
MID_MS_THRESHOLD = 5000      # ≥5千 视为精准中词，否则长尾

IDEAL_MAX_OCC = 2            # 单词出现 >2 次视为堆砌
PENALTY_PER_EXTRA = 15.0     # 每多出现 1 次扣分（0-100 制）
STEM_MAX_OCC = 3             # 同词根累计 >3 次扣分
STEM_PENALTY = 20.0


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #
def _stem(word: str) -> str:
    """简易词干还原（不依赖 nltk）。"""
    w = word.lower()
    for suffix in ("ingly", "edly", "ing", "ed", "es", "s", "ly"):
        if len(w) > len(suffix) + 2 and w.endswith(suffix):
            return w[:-len(suffix)]
    return w


def _count_keyword(text: str, keyword: str) -> int:
    """全词匹配计数（边界不含字母数字）。"""
    if not keyword:
        return 0
    pattern = r"(?<![a-z0-9])" + re.escape(keyword.lower().strip()) + r"(?![a-z0-9])"
    return len(re.findall(pattern, text or ""))


def _contains_keyword(text: str, keyword: str) -> bool:
    return _count_keyword(text, keyword) > 0


def _volume_level(row: dict) -> str:
    """按月搜索量分层：core / mid / long_tail（无 ABA 排名，用月搜索量近似）。"""
    ms = float(row.get("month_searchs") or 0)
    if ms >= CORE_MS_THRESHOLD:
        return "core"
    if ms >= MID_MS_THRESHOLD:
        return "mid"
    return "long_tail"


def _raw_weight(row: dict) -> float:
    """词权重（无转化率版）：对数月搜索量 × 流量词加成 × 长尾折减。

    月搜索量缺失（=0，如仅有关键词文本无指标数据）时给等权基础值 1.0，
    保证覆盖率维度照常工作。
    """
    ms = float(row.get("month_searchs") or 0)
    w = math.log1p(ms) if ms > 0 else 1.0
    if str(row.get("is_traffic")) == "1":
        w *= TRAFFIC_BOOST
    if str(row.get("is_long_tail")) == "1":
        w *= LONG_TAIL_FACTOR
    return w


# --------------------------------------------------------------------------- #
# 埋词评分主逻辑
# --------------------------------------------------------------------------- #
def score_embedding(traffic_rows: List[dict], listing: Dict,
                    backend_keywords: str = "") -> dict:
    """埋词四维度评分（0-100 制总分 + 逐字段 0-100 覆盖分）。

    traffic_rows: 领星反查流量词行（keyword/month_searchs/is_traffic/is_long_tail）
    listing: {"title": str, "bullets": [str], "description": str}
    backend_keywords: 后台搜索词文本
    """
    title = listing.get("title") or ""
    bullets_norm = " ".join(listing.get("bullets") or []).lower()
    title_norm = title.lower()
    title_front_40 = title_norm[:40]
    title_rest = title_norm[40:]
    description_norm = (listing.get("description") or "").lower()
    backend_norm = (backend_keywords or "").lower()
    full_text = " ".join([title_norm, bullets_norm, description_norm, backend_norm])

    if not traffic_rows:
        return {"total_score": 0.0,
                "dimensions": {"coverage": 0.0, "position": 0.0,
                               "frequency": 0.0, "structure": 0.0},
                "field_coverage": {"title_front_40": 0.0, "title_rest": 0.0,
                                   "bullets": 0.0, "description": 0.0,
                                   "backend_keywords": 0.0},
                "keyword_detail": [], "top_missing": [], "structure_checks": {}}

    raw_weights = [_raw_weight(r) for r in traffic_rows]
    max_w = max(raw_weights) or 1.0
    weights = [w / max_w for w in raw_weights]
    sum_w = sum(weights)

    # ---- 逐词分析 ----
    details = []
    sum_covered_w = 0.0
    sum_pos_w = 0.0
    for row, w in zip(traffic_rows, weights):
        kw = (row.get("keyword") or "").strip()
        positions = []
        if _contains_keyword(title_front_40, kw):
            positions.append("title_front_40")
        if _contains_keyword(title_rest, kw):
            positions.append("title_rest")
        if _contains_keyword(bullets_norm, kw):
            positions.append("bullets")
        if _contains_keyword(description_norm, kw):
            positions.append("description")
        if _contains_keyword(backend_norm, kw):
            positions.append("backend_keywords")
        covered = bool(positions)
        pos_factor = max(POSITION_FACTORS[p] for p in positions) if covered else 0.0
        if covered:
            sum_covered_w += w
            sum_pos_w += w * pos_factor
        details.append({
            "keyword": kw,
            "weight": round(w, 4),
            "volume_level": _volume_level(row),
            "covered": covered,
            "positions": positions,
            "occurrences": _count_keyword(full_text, kw),
        })

    # ---- 维度1：加权覆盖（40） ----
    coverage_score = (sum_covered_w / sum_w) * MAX_COVERAGE if sum_w else 0.0

    # ---- 维度2：位置质量（30） ----
    position_score = (sum_pos_w / sum_covered_w) * MAX_POSITION if sum_covered_w else 0.0

    # ---- 维度3：词频健康（15）——堆砌惩罚 ----
    penalty = 0.0
    stem_counter: Dict[str, int] = {}
    for d in details:
        if d["occurrences"] > IDEAL_MAX_OCC:
            penalty += (d["occurrences"] - IDEAL_MAX_OCC) * PENALTY_PER_EXTRA
        for word in re.findall(r"[a-z]+", d["keyword"]):
            s = _stem(word)
            stem_counter[s] = stem_counter.get(s, 0) + d["occurrences"]
    over_stems = [c for c in stem_counter.values() if c > STEM_MAX_OCC]
    penalty += len(over_stems) * STEM_PENALTY
    frequency_score = max(0.0, 100.0 - penalty) / 100.0 * MAX_FREQUENCY

    # ---- 维度4：结构完整（15） ----
    core_kws = [d["keyword"] for d in details if d["volume_level"] == "core"]
    core_mid_kws = [d["keyword"] for d in details if d["volume_level"] in ("core", "mid")]
    long_tail_kws = [d["keyword"] for d in details if d["volume_level"] == "long_tail"]
    checks = {
        "title_front40_has_core": any(_contains_keyword(title_front_40, k) for k in core_kws),
        "title_has_2_core_mid": sum(1 for k in core_mid_kws
                                    if _contains_keyword(title_norm, k)) >= 2,
        "bullets_cover_3_words": sum(1 for d in details
                                     if "bullets" in d["positions"]) >= 3,
        "description_has_long_tail": any(_contains_keyword(description_norm, k)
                                         for k in long_tail_kws),
    }
    structure_score = sum(checks.values()) / len(checks) * MAX_STRUCTURE

    total = coverage_score + position_score + frequency_score + structure_score

    # ---- 逐字段覆盖分（0-100，加权覆盖率）----
    def field_score(text: str) -> float:
        covered_w = sum(w for row, w in zip(traffic_rows, weights)
                        if _contains_keyword(text, (row.get("keyword") or "").strip()))
        return round(covered_w / sum_w * 100, 1) if sum_w else 0.0

    field_coverage = {
        "title_front_40": field_score(title_front_40),
        "title_rest": field_score(title_rest),
        "bullets": field_score(bullets_norm),
        "description": field_score(description_norm),
        "backend_keywords": field_score(backend_norm),
    }

    return {
        "total_score": round(total, 1),
        "dimensions": {
            "coverage": round(coverage_score, 1),
            "position": round(position_score, 1),
            "frequency": round(frequency_score, 1),
            "structure": round(structure_score, 1),
        },
        "field_coverage": field_coverage,
        "keyword_detail": details,
        "top_missing": sorted([d for d in details if not d["covered"]],
                              key=lambda x: -x["weight"])[:5],
        "structure_checks": checks,
    }


# --------------------------------------------------------------------------- #
# 规则字段评分（不依赖流量词）
# --------------------------------------------------------------------------- #
def score_ad(has_ad) -> float:
    """广告评分：≥3 个=满分 10；0/1/2 个 = 0/3/6 分。"""
    n = int(has_ad or 0)
    return 10.0 if n >= 3 else float(n * 3)


def score_image(image_count) -> float:
    """图片评分：≥7 张=满分 10；不满=每张 1 分。"""
    n = int(image_count or 0)
    return 10.0 if n >= 7 else float(n)


def score_aplus(has_aplus) -> float:
    """A+ 评分：高级(2)=10，普通(1)=5，无(0)=0。"""
    n = int(has_aplus or 0)
    return {2: 10.0, 1: 5.0}.get(n, 0.0)


def score_video(has_video) -> float:
    """视频评分：有=10，无=0。"""
    return 10.0 if (has_video in (1, True, "1")) else 0.0


def score_record(traffic_rows: List[dict], record: Dict) -> dict:
    """对页面优化机器人一条记录完整评分，返回各评分字段（10 分制整数，字符串）。

    record 需含：title/bullet_points/product_description/keywords（Listing 内容）、
    image_count/has_ad/has_aplus/has_video（规则字段，可为 None——由前台检查回填）。
    """
    listing = {
        "title": record.get("title") or "",
        "bullets": [b for b in re.split(r"[\n;]|(?<=\.)\s{2,}", record.get("bullet_points") or "") if b.strip()],
        "description": record.get("product_description") or "",
    }
    emb = score_embedding(traffic_rows, listing,
                          backend_keywords=record.get("keywords") or "")

    fc = emb.get("field_coverage", {})

    def iri(x: float) -> str:
        """10 分制整数（四舍五入），避免小数评分与浮点误差。"""
        return str(int(x + 0.5))

    return {
        "keywords_rating": iri(emb["total_score"] / 10),   # 埋词综合分
        "title_rating": iri((fc.get("title_front_40", 0) * 0.6 + fc.get("title_rest", 0) * 0.4) / 10),
        "description_rating": iri(fc.get("bullets", 0) / 10),
        "product_description_rating": iri(fc.get("description", 0) / 10),
        "ad_rating": iri(score_ad(record.get("has_ad"))),
        "image_rating": iri(score_image(record.get("image_count"))),
        "aplus_rating": iri(score_aplus(record.get("has_aplus"))),
        "video_rating": iri(score_video(record.get("has_video"))),
        "_embedding_detail": emb,
    }
