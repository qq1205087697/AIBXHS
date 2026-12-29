# -*- coding: utf-8 -*-
"""竞品自动匹配服务（页面优化机器人 · 评分详情竞品区域回填）

复刻原 RPA 逻辑：流量词反查出的"自然排名前10商品"作为竞品候选，
用自己商品的标题与每个候选商品标题算相似度，相似度高（≥阈值）的作为竞品，
拷贝其价格与主图，写入 product_page_info.competitor_price（评分详情竞品区域）。

competitor_price 行格式（与 routers.product_page_info.calc_competitor_price_score 对齐）：
    "ASIN:价格" 或 "ASIN:价格:图片URL"，一行一个竞品。
竞品价格评分：所有竞品价格 + 当前价一起排名，当前价第 1 便宜 10 分、第 2 名 8 分、
第 3 名 6 分、第 4 名 4 分、第 5 名及以后 0 分（总分第 10 项，满分 10）。

相似度算法：分词（字母数字 token）Jaccard 重叠度，0~1；阈值默认 0.30。
"""
import re
from typing import Dict, List


def _tokens(text: str) -> set:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def title_similarity(own_title: str, other_title: str) -> float:
    """标题相似度（token Jaccard，0~1）。"""
    ta, tb = _tokens(own_title), _tokens(other_title)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _to_float(value) -> float:
    try:
        return float(str(value).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def pick_competitors(own_title: str, top_asins_by_kw: Dict[str, List[dict]],
                     threshold: float = 0.30, limit: int = 5) -> List[dict]:
    """挑选竞品：每个流量词的 TOP 商品里选标题相似度最高且≥阈值的 1 个，
    跨词去重（同 ASIN 取相似度更高者），按相似度降序取前 limit 个。

    返回 [{"asin","title","price","image_url","similarity","keyword"}]
    """
    best: Dict[str, dict] = {}
    for keyword, products in (top_asins_by_kw or {}).items():
        top = None
        for p in (products or []):
            sim = title_similarity(own_title, p.get("title") or "")
            if top is None or sim > top["similarity"]:
                top = {"asin": str(p.get("asin") or "").strip(),
                       "title": p.get("title") or "",
                       "price": _to_float(p.get("price")),
                       "image_url": p.get("imageUrl") or "",
                       "similarity": round(sim, 4),
                       "keyword": keyword}
        if top and top["asin"] and top["similarity"] >= threshold and top["price"] > 0:
            prev = best.get(top["asin"])
            if prev is None or top["similarity"] > prev["similarity"]:
                best[top["asin"]] = top
    ranked = sorted(best.values(), key=lambda x: -x["similarity"])
    return ranked[:limit]


def format_competitor_lines(products: List[dict]) -> List[str]:
    """竞品 → competitor_price 行（"ASIN:价格:图片URL"）。"""
    lines = []
    for p in products or []:
        if p.get("asin") and p.get("price"):
            lines.append(f"{p['asin']}:{p['price']}:{p.get('image_url') or ''}")
    return lines


def merge_competitor_lines(existing: str, new_lines: List[str]) -> List[str]:
    """合并已有竞品行（人工添加的保留）与新行，按 ASIN 去重，新行排在后面。

    已有行格式可能为 "ASIN:价格" 或 "ASIN:价格:图片URL"。
    """
    def asin_of(line: str) -> str:
        i = min((i for i in (line.find(":"), line.find("：")) if i >= 0), default=-1)
        return line[:i].strip().upper() if i > 0 else ""

    old_lines = [ln.strip() for ln in str(existing or "").splitlines() if ln.strip()]
    seen = {asin_of(ln) for ln in old_lines}
    merged = list(old_lines)
    for ln in new_lines:
        asin = asin_of(ln)
        if asin and asin not in seen:
            seen.add(asin)
            merged.append(ln)
    return merged
