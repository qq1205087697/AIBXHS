# -*- coding: utf-8 -*-
"""
亚马逊前台页面检查脚本（页面优化机器人）：视频 + A+ 检测

功能：
  1. 视频检测（原 RPA 脚本逻辑）：
     - //*[@alt="Product Video"]、//*[@id="videoCount"]、//*[@data-csa-c-media-type="VIDEO"]
  2. A+ 检测（新增，按规则区分等级）：
     - 页面中 id="aplus" 的标签存在 → 抓取其内部第一张图片，
       图片尺寸为 970*300 → 高级A+（has_aplus=2），否则 → 普通A+（has_aplus=1）
     - 无 id="aplus" 标签 → 没有A+（has_aplus=0）
  3. 与页面优化机器人 product_page_info 对比：
     - --db 模式：抽样记录，按店铺名后缀映射站点拼 ASIN 前台 URL，抓取解析后
       与表中 has_video / has_aplus 字段对比
。
防风控措施（沿用 RPA 脚本）：
  1. 随机 UA + 完整浏览器请求头
  2. 支持代理池（HTTP/HTTPS/SOCKS5），每轮请求随机选取
  3. 请求间随机延时 + 失败指数退避 + 抖动
  4. 识别验证码/机器人拦截页并自动重试（换代理）
  5. 可选 playwright 无头浏览器兜底（requests 被拦截时用真实浏览器渲染）

依赖：
  pip install requests curl_cffi lxml pillow
  （可选，启用 --playwright 时）pip install playwright && playwright install chromium

用法：
  python amazon_page_check.py <商品URL或ASIN>        # 检查单个页面
  python amazon_page_check.py --db [抽样条数]        # 从页面优化机器人抽样对比（默认3条）
  python amazon_page_check.py --playwright <url>     # 无头浏览器兜底抓取
"""

import argparse
import io
import json
import os
import random
import re
import sys
import time

import requests
from lxml import etree
from PIL import Image

try:
    # curl_cffi 可模拟 Chrome 的 TLS/JA3 指纹，大幅降低被 Akamai 风控的概率
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except ImportError:
    HAS_CFFI = False

# ----------------------- 防风控配置 -----------------------

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Version/17.6 Safari/605.1.15",
]

# 代理池：在此填入你的代理，例如
#   "http://user:pass@1.2.3.4:8080"
#   "socks5://user:pass@1.2.3.4:1080"
PROXIES_POOL = [
    # "http://127.0.0.1:7890",
]

TIMEOUT = 30
# 方案1（降低请求强度）：减少重试次数 + 拉大随机延时，避免信任分被快速消耗
MIN_DELAY = 6.0    # 重试之间的最小随机延时（秒）
MAX_DELAY = 15.0   # 最大随机延时（秒）
MAX_RETRIES = 2

# 方案2（错峰低频）：同站点两次请求之间的间隔秒数区间（随机取值）。
# 英德站信任分敏感，强制 60~120s 间隔；美国站正常流速只需短间隔。
SITE_PACE_DELAY = {
    "www.amazon.de": (60, 120),
    "www.amazon.co.uk": (60, 120),
    "www.amazon.com": (2, 5),
}
_pace_last_request = {}   # site -> 上次请求完成时间戳（模块级，跨调用生效）


def pace_site(site: str) -> None:
    """同站点限速：距上次请求不足间隔时，随机延时补齐。"""
    lo, hi = SITE_PACE_DELAY.get(site, (2, 5))
    last = _pace_last_request.get(site)
    if last is not None:
        wait = random.uniform(lo, hi) - (time.time() - last)
        if wait > 0:
            print(f"  [pace] {site} 错峰等待 {wait:.0f}s ...")
            time.sleep(wait)
    _pace_last_request[site] = time.time()

PREMIUM_APLUS_SIZE = (970, 300)   # 高级A+ 首图设计尺寸

# 店铺名后缀 → 亚马逊站点域名（如 LaVenty-EU-UK → UK）
SITE_BY_COUNTRY = {
    "US": "www.amazon.com", "UK": "www.amazon.co.uk", "DE": "www.amazon.de",
    "FR": "www.amazon.fr", "IT": "www.amazon.it", "ES": "www.amazon.es",
    "CA": "www.amazon.ca", "JP": "www.amazon.co.jp", "AU": "www.amazon.com.au",
    "AE": "www.amazon.ae", "SA": "www.amazon.sa", "NL": "www.amazon.nl",
    "SE": "www.amazon.se", "PL": "www.amazon.pl", "BE": "www.amazon.be",
    "MX": "www.amazon.com.mx", "BR": "www.amazon.com.br", "IN": "www.amazon.in",
}

# 命中这些关键词说明被风控/验证码拦截
BOT_DETECT_KEYWORDS = [
    "api-services-support@amazon.com",
    "Enter the characters you see below",
    "To discuss automated access",
    "Robot Check",
    "captcha",
]


def build_headers() -> dict:
    """随机 UA + 拟真浏览器请求头。"""
    ua = random.choice(USER_AGENTS)
    return {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "Cache-Control": "no-cache",
    }


def pick_proxies() -> dict | None:
    """随机选一个代理。"""
    if not PROXIES_POOL:
        return None
    p = random.choice(PROXIES_POOL)
    return {"http": p, "https": p}


def looks_like_bot_page(text: str) -> bool:
    low = text[:20000].lower()
    return any(k.lower() in low for k in BOT_DETECT_KEYWORDS)


class BotBlockedError(RuntimeError):
    """被亚马逊风控/验证码拦截（应立即切换无头浏览器，重试无意义）。"""


def fetch_html(url: str, use_cffi: bool = True) -> str:
    """带重试/退避/随机延时地抓取页面，返回 HTML 文本。

    网络异常/非 200 走完整重试；确认是风控验证码页时最多再试 1 次即抛
    BotBlockedError（让调用方立刻切 playwright，不空转退避）。
    """
    last_err = None
    bot_detected = 0
    for attempt in range(1, MAX_RETRIES + 1):
        # 每次尝试前随机休眠，模拟人类浏览节奏
        delay = random.uniform(MIN_DELAY, MAX_DELAY)
        if attempt > 1:
            # 失败后退避：延时随尝试次数放大并加抖动
            delay = min(MAX_DELAY * (2 ** (attempt - 1)), 60) + random.uniform(0, 2)
        time.sleep(delay)

        headers = build_headers()
        proxies = pick_proxies()
        try:
            if use_cffi and HAS_CFFI:
                # impersonate="chrome" 模拟真实 Chrome TLS 指纹
                resp = cffi_requests.get(
                    url,
                    headers=headers,
                    proxies=proxies,
                    timeout=TIMEOUT,
                    impersonate="chrome",
                    allow_redirects=True,
                )
            else:
                resp = requests.get(
                    url,
                    headers=headers,
                    proxies=proxies,
                    timeout=TIMEOUT,
                    allow_redirects=True,
                )
            if resp.status_code == 200 and not looks_like_bot_page(resp.text):
                return resp.text
            if looks_like_bot_page(resp.text):
                bot_detected += 1
                if bot_detected >= 2:
                    raise BotBlockedError(f"{url} 被风控/验证码拦截（连续 {bot_detected} 次）")
            last_err = f"HTTP {resp.status_code}" + (" (疑似风控/验证码页面)" if looks_like_bot_page(resp.text) else "")
            print(f"[尝试 {attempt}/{MAX_RETRIES}] {last_err}，换头重试...")
        except BotBlockedError:
            raise
        except Exception as e:
            last_err = str(e)
            print(f"[尝试 {attempt}/{MAX_RETRIES}] 请求异常: {e}")
    raise RuntimeError(f"抓取失败（{MAX_RETRIES} 次尝试后）：{last_err}")


def fetch_html_playwright(url: str) -> str:
    """兜底方案：真实 Chrome 渲染（对 JS/风控最稳，本机优先 channel=chrome）。

    反检测措施：
      1. 优先使用本机真实 Chrome（channel="chrome"，指纹与真人一致），无 Chrome 再回退 bundled chromium
      2. init 脚本抹掉 navigator.webdriver 等自动化特征
      3. 无头模式渲染结果仍命中风控页 → 自动升级为有头模式（headless 检测最难穿透）
      4. 渲染结果统一过 looks_like_bot_page 校验，验证码页不作为检查结果返回
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("未安装 playwright：pip install playwright && playwright install chromium")

    # 反检测脚本：每个新页面加载前注入
    STEALTH_JS = """
        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
        Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
        Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
        window.chrome = window.chrome || {runtime: {}};
    """

    last_html = ""

    def _render(playwright_ctx, headed: bool) -> str:
        nonlocal last_html
        launch_errors = []
        browser = None
        # 依次尝试：本机真实 Chrome → bundled chromium
        for launch_kwargs in (
            {"channel": "chrome", "headless": not headed},
            {"headless": not headed},
        ):
            if PROXIES_POOL:
                launch_kwargs["proxy"] = {"server": random.choice(PROXIES_POOL)}
            try:
                browser = playwright_ctx.chromium.launch(**launch_kwargs)
                break
            except Exception as e:  # noqa: BLE001
                launch_errors.append(f"{launch_kwargs.get('channel', 'chromium')}: {e}")
        if browser is None:
            raise RuntimeError(f"无头浏览器启动失败: {'; '.join(launch_errors)}")

        ctx = browser.new_context(
            user_agent=random.choice(USER_AGENTS),
            locale="en-US",
            viewport={"width": 1920, "height": 1080},
        )
        ctx.add_init_script(STEALTH_JS)
        page = ctx.new_page()
        page.goto(url, timeout=60000, wait_until="domcontentloaded")
        # 模拟人类：分步滚动到底触发懒加载（A+/视频模块为 JS 滚动加载）。
        # 亚马逊可能中途跳转（验证码/登录），JS 上下文销毁属正常，按风控处理
        try:
            time_total = 0
            for _ in range(12):
                page.mouse.wheel(0, random.randint(600, 1000))
                wait_ms = random.randint(400, 900)
                page.wait_for_timeout(wait_ms)
                time_total += wait_ms
                # A+ 已渲染且滚动到底则提前结束
                at_bottom = page.evaluate(
                    "window.innerHeight + window.scrollY >= document.body.scrollHeight - 200")
                if at_bottom and time_total > 3000:
                    break
            # 等待 A+ 区块渲染（最多 8s，抓不到也不阻塞）
            try:
                page.wait_for_selector('#aplus img', timeout=8000)
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(random.randint(500, 1000))
            last_html = page.content()
        except Exception as e:  # noqa: BLE001
            # 页面导航销毁上下文等情况：尝试取当前内容，取不到按风控页处理
            print(f"    渲染中断（{type(e).__name__}），按风控页处理")
            try:
                last_html = page.content()
            except Exception:  # noqa: BLE001
                last_html = ""
        browser.close()
        return last_html

    with sync_playwright() as p:
        # 第一轮：无头模式（快，不弹窗）
        html = _render(p, headed=False)
        if not looks_like_bot_page(html):
            return html
        print("无头渲染仍被风控拦截，升级为有头浏览器重试...")
        time.sleep(random.uniform(2, 4))
        # 第二轮：有头模式（真实浏览器窗口，反检测最强）
        html = _render(p, headed=True)
        if not looks_like_bot_page(html):
            return html
        raise BotBlockedError(f"{url} 无头+有头渲染均被风控拦截（验证码页）")


def fetch_page(url: str, use_playwright: bool = False) -> str:
    """统一入口：playwright 直连或 requests 失败后兜底。"""
    if use_playwright:
        return fetch_html_playwright(url)
    try:
        return fetch_html(url, use_cffi=HAS_CFFI)
    except RuntimeError as e:
        print(f"requests 方式失败：{e}\n尝试用 playwright 无头浏览器兜底...")
        return fetch_html_playwright(url)


# --------------------------------------------------------------------------- #
# 视频检测（原 RPA 逻辑）
# --------------------------------------------------------------------------- #
def check_video_elements(html: str) -> dict:
    """用 XPath 检查视频相关元素是否存在。"""
    tree = etree.HTML(html)
    if tree is None:
        return {"error": "HTML 解析失败"}

    has_alt = bool(tree.xpath('//*[@alt="Product Video"]'))
    has_count = bool(tree.xpath('//*[@id="videoCount"]'))
    has_type = bool(tree.xpath('//*[@data-csa-c-media-type="VIDEO"]'))
    alt_value = tree.xpath('string(//*[@alt="Product Video"][1]/@alt)').strip() or None
    count_text = tree.xpath('string(//*[@id="videoCount"][1]/text())').strip() or None

    return {
        "alt_product_video": has_alt,
        "video_count": has_count,
        "type_video": has_type,
        "alt_value": alt_value if has_alt else None,
        "count_text": count_text if has_count else None,
        "has_video": has_alt or has_count or has_type,
    }


# --------------------------------------------------------------------------- #
# A+ 检测：id="aplus" 标签 → 首图尺寸 970*300 判定高级/普通
# --------------------------------------------------------------------------- #
def _extract_first_aplus_img_url(aplus_node) -> str:
    """从 aplus 节点内提取第一张真实图片的 URL（处理懒加载/多尺寸属性）。"""
    for img in aplus_node.xpath(".//img"):
        # 依次尝试 src / data-src / data-a-dynamic-image（JSON 多尺寸）
        src = (img.get("src") or "").strip()
        data_src = (img.get("data-src") or "").strip()
        dynamic = (img.get("data-a-dynamic-image") or "").strip()
        url = src or data_src
        if not url and dynamic:
            try:
                dyn = json.loads(dynamic)
                if isinstance(dyn, dict) and dyn:
                    url = next(iter(dyn.keys()))
            except (ValueError, TypeError):
                pass
        if not url:
            continue
        low = url.lower()
        # 跳过懒加载占位的透明像素图
        if any(k in low for k in ("transparent-pixel", "pixel.", "1x1", "no-img", "loading")):
            continue
        return url
    return ""


def _image_size(url: str) -> tuple | None:
    """下载图片并返回 (宽, 高)；URL 中的 ._xx_ 尺寸修饰符去掉后取原图。"""
    if not url:
        return None
    # https://m.media-amazon.com/images/I/xxx._SL970_.jpg -> 原图
    original = re.sub(r"\._[A-Za-z0-9_]+_\.", ".", url)
    target = original if original.startswith("http") else url
    headers = {"User-Agent": random.choice(USER_AGENTS), "Accept": "image/*,*/*;q=0.8"}
    for candidate in (target, url):
        try:
            resp = requests.get(candidate, headers=headers, timeout=TIMEOUT, stream=True)
            if resp.status_code != 200:
                continue
            img = Image.open(io.BytesIO(resp.content))
            return img.size
        except Exception:  # noqa: BLE001
            continue
    return None


def check_aplus(html: str) -> dict:
    """检查 A+：有 id=aplus 标签 → 首图 970*300 为高级A+，否则普通A+；无标签 → 无A+。

    返回 {"has_aplus": 0|1|2, "level": "无A+"|"普通A+"|"高级A+", "first_img": url, "img_size": (w,h)}
    """
    tree = etree.HTML(html)
    if tree is None:
        return {"has_aplus": None, "level": "HTML解析失败"}

    nodes = tree.xpath('//*[@id="aplus"]')
    if not nodes:
        return {"has_aplus": 0, "level": "无A+", "first_img": None, "img_size": None}

    img_url = _extract_first_aplus_img_url(nodes[0])
    size = _image_size(img_url) if img_url else None
    if size and size == PREMIUM_APLUS_SIZE:
        return {"has_aplus": 2, "level": "高级A+", "first_img": img_url, "img_size": size}
    return {"has_aplus": 1, "level": "普通A+", "first_img": img_url, "img_size": size}


def check_page(url: str, use_playwright: bool = False) -> dict:
    """抓取页面并检查视频 + A+。"""
    html = fetch_page(url, use_playwright=use_playwright)
    video = check_video_elements(html)
    aplus = check_aplus(html)
    return {"url": url, "video": video, "aplus": aplus}


def print_result(result: dict) -> tuple:
    """打印检查结果，返回 (has_video, has_aplus) 便于对比。"""
    video, aplus = result["video"], result["aplus"]
    print(f"\n===== 检查结果 {result['url']} =====")
    if "error" in video:
        print(f"[FAIL] {video['error']}")
        return None, None
    print(f"视频: alt=Product Video {video['alt_product_video']} | id=videoCount {video['video_count']} "
          f"| media-type=VIDEO {video['type_video']}")
    print(f"  → 是否含视频: {'是 ✔' if video['has_video'] else '否 ✘'}")
    if aplus.get("has_aplus") is None:
        print(f"A+: {aplus.get('level')}")
        return video["has_video"], None
    print(f"A+: {aplus['level']} (has_aplus={aplus['has_aplus']})")
    if aplus.get("first_img"):
        print(f"  首图: {aplus['first_img'][:120]}")
        print(f"  尺寸: {aplus['img_size']}")
    return video["has_video"], aplus["has_aplus"]


# --------------------------------------------------------------------------- #
# 与页面优化机器人数据库对比
# --------------------------------------------------------------------------- #
def store_to_site(store: str) -> str:
    """店铺名最后一段映射站点域名：F-USA → amazon.com、LaVenty-EU-UK → amazon.co.uk。

    取最后一个 - 后的段（如 USA/UK/DE），无 - 时取末 2 字母；默认美国站。
    """
    name = str(store or "").strip()
    tail = name.rsplit("-", 1)[-1] if "-" in name else name[-2:]
    return SITE_BY_COUNTRY.get(tail.upper(), "www.amazon.com")


def compare_with_db(sample_limit: int, use_playwright: bool = False) -> None:
    """从 product_page_info 抽样记录，抓前台页面与 has_video/has_aplus 对比。"""
    _load_all_models()
    from database.database import SessionLocal
    from sqlalchemy import text

    db = SessionLocal()
    try:
        rows = db.execute(text(
            "SELECT id, sku, asin, store, has_video, has_aplus FROM product_page_info "
            "WHERE deleted_at IS NULL AND tenant_id = :tid AND asin IS NOT NULL AND asin != '' "
            "AND (has_video = 1 OR has_aplus IN (1, 2)) "
            "ORDER BY id DESC LIMIT :lim"
        ), {"tid": 1, "lim": sample_limit}).mappings().fetchall()
    finally:
        db.close()
    print(f"抽样 {len(rows)} 条记录（优先取已有 has_video/has_aplus 数据的）")
    if not rows:
        print("无数据可测")
        return

    v_match = a_match = v_cmp = a_cmp = 0
    for r in rows:
        site = store_to_site(r["store"])
        url = f"https://{site}/dp/{r['asin']}"
        print(f"\n{'=' * 100}\n记录 id={r['id']} sku={r['sku']} asin={r['asin']} 店铺={r['store']}")
        print(f"  数据库值: has_video={r['has_video']} has_aplus={r['has_aplus']}")
        try:
            result = check_page(url, use_playwright=use_playwright)
        except RuntimeError as e:
            print(f"  [FAIL] 抓取失败: {e}")
            continue
        has_video, has_aplus = print_result(result)

        if has_video is not None:
            v_cmp += 1
            v_ok = int(r["has_video"] or 0) == int(has_video)
            v_match += v_ok
            print(f"  视频对比: 库 {r['has_video']} vs 页面 {int(has_video)} → {'✓ 一致' if v_ok else '✗ 不一致'}")
        if has_aplus is not None:
            a_cmp += 1
            a_ok = int(r["has_aplus"] or 0) == int(has_aplus)
            a_match += a_ok
            print(f"  A+  对比: 库 {r['has_aplus']} vs 页面 {has_aplus} → {'✓ 一致' if a_ok else '✗ 不一致'}")

    print(f"\n{'=' * 100}")
    if v_cmp:
        print(f"视频可对比 {v_cmp} 条，一致 {v_match}，不一致 {v_cmp - v_match}")
    if a_cmp:
        print(f"A+  可对比 {a_cmp} 条，一致 {a_match}，不一致 {a_cmp - a_match}")


def _load_all_models() -> None:
    """独立进程加载全部 ORM 模型（同 lingxing_low_star_stats.py）。"""
    import importlib
    import pkgutil

    backend_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    import models as models_pkg
    for info in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"models.{info.name}")


def main():
    parser = argparse.ArgumentParser(description="检查亚马逊商品页视频/A+，可与页面优化机器人数据对比")
    parser.add_argument("url", nargs="?", default="", help="商品页 URL 或 ASIN（ASIN 默认走美国站）")
    parser.add_argument("--db", nargs="?", const="3", default=None,
                        help="从页面优化机器人抽样对比，可选条数（默认3）")
    parser.add_argument("--no-cffi", action="store_true", help="禁用 curl_cffi（如未安装）")
    parser.add_argument("--playwright", action="store_true", help="直接使用无头浏览器抓取")
    parser.add_argument("--save", default="", help="将抓到的 HTML 保存到指定文件")
    args = parser.parse_args()

    if args.db is not None:
        try:
            limit = int(args.db)
        except ValueError:
            limit = 3
        compare_with_db(limit, use_playwright=args.playwright)
        return

    if not args.url:
        parser.print_help()
        sys.exit(1)

    url = args.url
    # 纯 ASIN 输入 → 拼美国站 URL
    if re.fullmatch(r"B0[A-Z0-9]{8}", url.strip(), flags=re.IGNORECASE):
        url = f"https://www.amazon.com/dp/{url.strip().upper()}"
    print(f"目标页面: {url}")
    html = fetch_page(url, use_playwright=args.playwright)
    if args.save:
        with open(args.save, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"HTML 已保存到 {args.save}")

    video = check_video_elements(html)
    aplus = check_aplus(html)
    has_video, has_aplus = print_result({"url": url, "video": video, "aplus": aplus})
    if has_video is None:
        sys.exit(2)
    sys.exit(0 if (has_video or has_aplus) else 1)


if __name__ == "__main__":
    main()
