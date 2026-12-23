"""亚马逊商品页面抓取服务：根据 ASIN 抓取页面详情（标题/品牌/价格/五点/描述/产品参数等）

- 域名映射：US→amazon.com，UK→amazon.co.uk，EU→amazon.de（欧洲站以德国站为主站）
- 使用 httpx + lxml 解析，不依赖 bs4
- 抓取结果同时返回结构化字段和拼接好的纯文本块（供 Listing 生成提示词直接注入）
- 直接抓取可能被亚马逊风控拦截（验证码页），此时返回明确错误信息
"""
import logging
import random
import re

import httpx
from lxml import html as lxml_html

logger = logging.getLogger(__name__)

MARKETPLACE_DOMAIN_MAP = {
    "US": "www.amazon.com",
    "UK": "www.amazon.co.uk",
    "EU": "www.amazon.de",
}

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]


def _clean_text(value) -> str:
    """压缩空白字符"""
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _first_text(tree, xpath: str) -> str:
    nodes = tree.xpath(xpath)
    if not nodes:
        return ""
    node = nodes[0]
    text = node.text_content() if hasattr(node, "text_content") else str(node)
    return _clean_text(text)


def _parse_page(html_text: str, asin: str, marketplace: str) -> dict:
    """从页面HTML解析商品信息"""
    tree = lxml_html.fromstring(html_text)

    title = _first_text(tree, '//span[@id="productTitle"]/text()')
    brand = _first_text(tree, '//a[@id="bylineInfo"]//text()')
    # 去掉品牌链接常见的 "Visit the ... Store" / "Brand: ..." 包装
    brand = re.sub(r"^(Visit the |Brand: )", "", brand, flags=re.I)
    brand = re.sub(r" Store$", "", brand, flags=re.I)

    price = _first_text(tree, '(//span[contains(@class,"a-price")]//span[@class="a-offscreen"])[1]/text()')
    rating = ""
    alt = _first_text(tree, '(//span[@class="a-icon-alt"])[1]/text()')
    m = re.match(r"([\d.]+) out of 5", alt) or re.match(r"([\d.,]+) von 5", alt)
    if m:
        rating = m.group(1)
    reviews = _first_text(tree, '//span[@id="acrCustomerReviewText"]/text()')

    bullets = []
    for node in tree.xpath('//div[@id="feature-bullets"]//span[@class="a-list-item"]'):
        t = _clean_text(node.text_content())
        if t and t not in ("", "See more"):
            bullets.append(t)

    description = ""
    desc_nodes = tree.xpath('//div[@id="productDescription"]//p')
    if desc_nodes:
        parts = [_clean_text(p.text_content()) for p in desc_nodes]
        description = "\n".join([p for p in parts if p])
    if not description:
        description = _first_text(tree, '//div[@id="productDescription"]/text()')

    # 产品参数：技术参数表 + 详情要点
    detail_items = []
    table_xpaths = [
        '//table[@id="productDetails_techSpec_table"]//tr',
        '//table[@id="productDetails_detailBullets_sections1"]//tr',
    ]
    seen_keys = set()
    for xp in table_xpaths:
        for row in tree.xpath(xp):
            cells = [_clean_text(td.text_content()) for td in row.xpath("./th|./td")]
            if len(cells) >= 2 and cells[0] and cells[1]:
                key = cells[0]
                if key not in seen_keys:
                    seen_keys.add(key)
                    detail_items.append(f"{key}: {cells[1]}")
    for node in tree.xpath('//div[@id="detailBullets_feature_div"]//li'):
        t = _clean_text(node.text_content())
        if t:
            detail_items.append(t)

    # 主图：优先高清原图
    main_image = ""
    img_nodes = tree.xpath('//img[@id="landingImage"]')
    if img_nodes:
        img = img_nodes[0]
        main_image = img.get("data-old-hires") or img.get("data-large-image") or img.get("src") or ""
        if not main_image and img.get("data-a-dynamic-image"):
            try:
                import json as _json
                images = _json.loads(img.get("data-a-dynamic-image"))
                if images:
                    main_image = max(images.keys(), key=lambda k: images[k][0][0] * images[k][0][1])
            except Exception:
                pass

    availability = _first_text(tree, '//div[@id="availability"]//span/text()')

    return {
        "asin": asin,
        "marketplace": marketplace,
        "title": title,
        "brand": brand,
        "price": price,
        "rating": rating,
        "reviews": reviews,
        "bullet_points": bullets,
        "description": description,
        "detail_items": detail_items,
        "main_image": main_image,
        "availability": availability,
    }


def _build_text_block(info: dict) -> str:
    """把结构化信息拼成注入提示词的纯文本块"""
    lines = [f"ASIN: {info['asin']}"]
    if info.get("title"):
        lines.append(f"标题: {info['title']}")
    if info.get("brand"):
        lines.append(f"品牌: {info['brand']}")
    if info.get("price"):
        lines.append(f"价格: {info['price']}")
    if info.get("rating"):
        reviews = (info.get("reviews") or "").strip()
        if reviews and not reviews.startswith("("):
            reviews = f"({reviews})"
        lines.append(f"评分: {info['rating']} {reviews}".rstrip())
    if info.get("availability"):
        lines.append(f"在售状态: {info['availability']}")
    if info.get("bullet_points"):
        lines.append("五点描述:")
        for i, b in enumerate(info["bullet_points"], 1):
            lines.append(f"{i}. {b}")
    if info.get("description"):
        lines.append(f"产品描述: {info['description']}")
    if info.get("detail_items"):
        lines.append("产品详情参数:")
        for item in info["detail_items"][:30]:
            lines.append(f"- {item}")
    return "\n".join(lines)


def fetch_asin_info(asin: str, marketplace: str = "US") -> dict:
    """抓取单个 ASIN 的页面信息（同步阻塞，调用方需放入线程池执行）

    返回 {"success": bool, "info": {...}, "text": str, "message": str}
    """
    asin = (asin or "").strip().upper()
    if not re.match(r"^[A-Z0-9]{10}$", asin):
        return {"success": False, "info": None, "text": "", "message": f"ASIN格式不正确: {asin}"}
    domain = MARKETPLACE_DOMAIN_MAP.get(marketplace, "www.amazon.com")
    url = f"https://{domain}/dp/{asin}"

    last_error = ""
    for attempt in range(2):
        headers = {
            "User-Agent": random.choice(_USER_AGENTS),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            resp = httpx.get(url, headers=headers, timeout=25, follow_redirects=True)
            if resp.status_code == 404:
                return {"success": False, "info": None, "text": "", "message": f"ASIN {asin} 在该站点不存在（404）"}
            if resp.status_code == 503:
                last_error = "亚马逊风控拦截（503），请稍后重试"
                continue
            page_text = resp.text
            # 验证码/机器人校验页识别
            if "api-services-support@amazon.com" in page_text or "Enter the characters you see below" in page_text:
                last_error = "亚马逊返回验证码页，抓取被风控拦截，请稍后重试"
                continue
            info = _parse_page(page_text, asin, marketplace)
            if not info["title"]:
                last_error = "页面解析失败：未找到商品标题"
                continue
            return {"success": True, "info": info, "text": _build_text_block(info), "message": ""}
        except Exception as e:
            last_error = f"抓取失败: {type(e).__name__}: {str(e)[:150]}"
            logger.warning(f"[ASIN抓取] {asin} 第{attempt + 1}次尝试失败: {last_error}")

    return {"success": False, "info": None, "text": "", "message": last_error or "抓取失败"}
