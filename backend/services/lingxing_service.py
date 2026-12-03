# -*- coding: utf-8 -*-
"""
领星开放平台服务 —— 认证 / 签名 / 店铺映射 / 在线商品图片拉取

调用链路：
  1. 从 backend/.env 读取凭证（LINGXING_APP_ID / LINGXING_APP_SECRET）
  2. 调 /api/auth-server/oauth/access-token 换取 access_token（进程内缓存，过期自动重取）
  3. 调 /erp/sc/data/seller/lists 获取授权的全部亚马逊店铺（sid ↔ 店铺名）
  4. 调 /listing/publish/openapi/amazon/product/search 按 MSKU 查询在线商品完整资料，
     提取 main_product_image_locator / other_product_image_locator_N 主副图（不含 A+ 图）

签名规则（与官方 Python SDK 一致）：
  - 业务参数 + access_token + app_key + timestamp，按参数名 ASCII 升序拼接
  - dict/list 类型的值用紧凑 JSON（有序、无空格）序列化后参与拼接
  - MD5(32位小写) 转大写后，以 appId 为密钥 AES/ECB/PKCS5Padding 加密并 base64 编码
"""
import base64
import hashlib
import concurrent.futures
import json
import re
import threading
import time
from typing import Dict, List, Optional

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from sqlalchemy import text
from sqlalchemy.orm import Session

from config import get_settings

BASE_URL = "https://openapi.lingxing.com"

# 进程内 token 缓存（多线程安全）
_token_lock = threading.Lock()
_token_cache: Dict[str, object] = {}


class LingxingError(RuntimeError):
    """领星 API 调用异常"""


def _credentials() -> Dict[str, str]:
    settings = get_settings()
    app_id = (settings.LINGXING_APP_ID or "").strip()
    app_secret = (settings.LINGXING_APP_SECRET or "").strip()
    if not app_id or not app_secret:
        raise LingxingError("未配置领星凭证，请在 .env 中设置 LINGXING_APP_ID / LINGXING_APP_SECRET")
    return {"app_id": app_id, "app_secret": app_secret}


def get_access_token(force_refresh: bool = False) -> str:
    """获取 access_token；进程内缓存，过期前 60 秒自动重取。"""
    with _token_lock:
        if not force_refresh and _token_cache.get("access_token") \
                and time.time() < float(_token_cache.get("expires_at", 0)) - 60:
            return str(_token_cache["access_token"])

        creds = _credentials()
        resp = requests.post(
            f"{BASE_URL}/api/auth-server/oauth/access-token",
            data={"appId": creds["app_id"], "appSecret": creds["app_secret"]},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=30,
        )
        resp.raise_for_status()
        body = resp.json()
        # 领星认证接口返回的 code 可能是字符串 '200'，统一按字符串比较
        if str(body.get("code")) != "200":
            raise LingxingError(f"获取领星 access_token 失败: {body}")
        data = body["data"]
        token = data["access_token"]
        _token_cache["access_token"] = token
        _token_cache["expires_at"] = time.time() + int(data.get("expires_in", 7200))
        return token


def _make_sign(params: Dict, access_token: str, timestamp: str) -> str:
    """按官方 SDK 规则生成 sign：dict/list 值用紧凑 JSON（有序）参与拼接。

    timestamp 必须与请求 query 中的时间戳一致，否则签名校验失败。
    """
    creds = _credentials()
    merged: Dict = {
        "access_token": access_token,
        "app_key": creds["app_id"],
        "timestamp": timestamp,
    }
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
    cipher = AES.new(creds["app_id"].encode(), AES.MODE_ECB)
    return base64.b64encode(cipher.encrypt(pad(plain.encode(), AES.block_size))).decode()


def call_api(method: str, path: str, params: Optional[Dict] = None) -> object:
    """统一请求入口：自动带签名与 Authorization 头，处理限频与 token 失效重试。

    - method: "GET" 或 "POST"；POST 时业务参数放 JSON body
    - 遇限流(3001008/103/20002)自动休眠重试；token 失效(10005/2001005)自动刷新重试
    """
    method = method.upper()
    params = params or {}
    token = get_access_token()

    def _request(cur_token: str) -> requests.Response:
        timestamp = str(int(time.time()))
        sign = _make_sign(params, cur_token, timestamp)
        headers = {"Authorization": f"Bearer {cur_token}", "Content-Type": "application/json"}
        query = {"app_key": _credentials()["app_id"], "timestamp": timestamp, "sign": sign}
        if method == "GET":
            return requests.get(f"{BASE_URL}{path}", params={**query, **params}, headers=headers, timeout=60)
        return requests.post(f"{BASE_URL}{path}", params=query, json=params, headers=headers, timeout=60)

    for attempt in range(5):
        resp = _request(token)
        resp.raise_for_status()
        body = resp.json()
        code = str(body.get("code"))
        # token 失效：强制刷新后重试
        if code in ("10005", "2001005"):
            token = get_access_token(force_refresh=True)
            continue
        # 限流/服务繁忙：休眠后重试
        if code in ("3001008", "103", "20002", "101005"):
            time.sleep(2)
            continue
        # 新接口 code=1/200，旧接口 code=0
        if code not in ("0", "1", "200"):
            raise LingxingError(f"领星接口 {path} 返回异常: {body}")
        return body.get("data")
    raise LingxingError(f"领星接口 {path} 重试次数用尽")


_SELLERS_CACHE = {"data": None, "expires_at": 0.0}
SELLERS_CACHE_TTL = 300  # 店铺列表缓存 5 分钟，避免每次同步都发起一次 API


def get_amazon_sellers(force_refresh: bool = False) -> List[dict]:
    """查询授权的全部亚马逊店铺（GET /erp/sc/data/seller/lists）。

    返回字段：sid（店铺ID）、name（店铺名）、status（1=正常）、marketplace_id 等。
    结果进程内缓存 5 分钟（店铺授权变动不频繁）。
    """
    if not force_refresh and _SELLERS_CACHE["data"] is not None \
            and time.time() < _SELLERS_CACHE["expires_at"]:
        return _SELLERS_CACHE["data"]
    data = call_api("GET", "/erp/sc/data/seller/lists", {})
    sellers = data if isinstance(data, list) else []
    _SELLERS_CACHE["data"] = sellers
    _SELLERS_CACHE["expires_at"] = time.time() + SELLERS_CACHE_TTL
    return sellers


def search_published_products(store_sid: int, skus: List[str]) -> List[dict]:
    """按店铺 + MSKU 列表查询在线商品（POST /listing/publish/openapi/amazon/product/search）。

    - store_sid: 领星店铺 sid（即接口的 store_id）
    - skus: MSKU 列表，单次最多 20 个
    返回 [{msku, info: {attributes, summaries, ...}}]
    """
    if not skus:
        return []
    data = call_api("POST", "/listing/publish/openapi/amazon/product/search",
                    {"store_id": int(store_sid), "skus": skus[:20]})
    return data if isinstance(data, list) else []


# image_locator 字段顺序：主图 → 副图 1..8（仅抓主副图，不抓 image_locator_ps* 的 A+/品牌故事图）
_IMAGE_LOCATOR_ORDER = (
    ["main_product_image_locator"]
    + [f"other_product_image_locator_{i}" for i in range(1, 21)]
)


def extract_listing_images(info: dict) -> List[str]:
    """从在线商品 info.attributes 中按顺序提取图片 URL（已按图片 ID 去重）。"""
    attrs = (info or {}).get("attributes") or {}
    urls: List[str] = []
    seen_ids = set()
    for key in _IMAGE_LOCATOR_ORDER:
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
    return urls


def amazon_image_id(url: str) -> str:
    """提取 Amazon 图片 URL 中的图片资源 ID（如 81SvgTMTI+L），用于重复识别。

    https://m.media-amazon.com/images/I/81SvgTMTI+L._SL75_.jpg -> 81SvgTMTI+L
    非 Amazon 图片 URL 返回去参后的完整 URL 作为比对键。
    """
    if not url:
        return ""
    m = re.search(r"/images/I/([^.?#/]+)", url)
    if m:
        return m.group(1)
    return url.split("?")[0]


# --------------------------------------------------------------------------- #
# 感知哈希去重：Amazon 同一张照片在不同站点上传会分配不同图片 ID，
# ID 去重无法识别；下载图片计算 dhash（64 位），汉明距离 <= 8 视为同一张图。
#
# 性能策略（不落盘，全部在内存处理）：
#   1. Amazon 图改用 160px 缩略图（dhash 只需 9x8 灰度，体积降 95%+）
#   2. 并发下载（默认 10 线程），网络 RTT 是主要耗时，并发收益最大
#   3. 进程内哈希缓存，重复同步时已有图不再重复下载
# --------------------------------------------------------------------------- #
DUPLICATE_HASH_DISTANCE = 8
HASH_FETCH_WORKERS = 20          # 单任务并发下载线程数（实测 20 最优，30 起受图床排队拖慢）
DOWNLOAD_CONCURRENCY_LIMIT = 40  # 全局并发下载上限（多产品同时同步时保护网络/内存）

_DOWNLOAD_SEM = threading.Semaphore(DOWNLOAD_CONCURRENCY_LIMIT)
_HASH_CACHE: Dict[str, int] = {}
_HASH_CACHE_LOCK = threading.Lock()
_HASH_CACHE_MAX = 5000


_TOS_DOMAIN_CACHE = {"value": None}


def _tos_domain() -> str:
    """缓存 TOS 自定义域名（避免每次读配置）"""
    if _TOS_DOMAIN_CACHE["value"] is None:
        try:
            _TOS_DOMAIN_CACHE["value"] = (get_settings().TOS_CUSTOM_DOMAIN or "").strip()
        except Exception:
            _TOS_DOMAIN_CACHE["value"] = ""
    return _TOS_DOMAIN_CACHE["value"]


def _thumb_url(url: str) -> str:
    """图片改用 160px 小图（dhash 只需 9x8 灰度），大幅减少下载流量与解码耗时。

    - Amazon：追加 ._SL160_ 尺寸后缀
    - TOS（本站图床）：追加 x-tos-process=image/resize,w_160 处理参数
    - 其他图床：原样返回
    """
    if not url:
        return url
    if "m.media-amazon.com/images/I/" in url:
        return re.sub(r"\.(jpg|jpeg|png)$", r"._SL160_.\1", url, flags=re.I)
    domain = _tos_domain()
    is_tos = (domain and domain in url) or ("tos-" in url and "volces.com" in url)
    if is_tos and "x-tos-process" not in url:
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}x-tos-process=image/resize,w_160"
    return url


def _cache_get(url: str):
    with _HASH_CACHE_LOCK:
        if url in _HASH_CACHE:
            return True, _HASH_CACHE[url]
    return False, None


def _cache_put(url: str, h: int):
    with _HASH_CACHE_LOCK:
        if len(_HASH_CACHE) >= _HASH_CACHE_MAX:
            _HASH_CACHE.clear()  # 简单淘汰：整体清空，重新同步即可重建
        _HASH_CACHE[url] = h


def dhash_from_bytes(data: bytes, size: int = 8) -> Optional[int]:
    """图片字节流计算 dhash 横向梯度哈希（仅依赖 Pillow）。"""
    try:
        from PIL import Image
        from io import BytesIO
        img = Image.open(BytesIO(data))
        gray = img.convert("L").resize((size + 1, size), Image.LANCZOS)
        px = gray.load()
        value = 0
        for y in range(size):
            for x in range(size):
                value = (value << 1) | (1 if px[x, y] > px[x + 1, y] else 0)
        return value
    except Exception:
        return None


def hamming_distance(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def _download_hash(url: str, timeout: int = 15) -> Optional[int]:
    """下载（Amazon 走缩略图）并计算 dhash，不查缓存；失败返回 None。"""
    try:
        with _DOWNLOAD_SEM:
            resp = requests.get(_thumb_url(url), timeout=timeout)
            resp.raise_for_status()
            return dhash_from_bytes(resp.content)
    except Exception:
        return None


def fetch_image_hash(url: str, timeout: int = 15) -> Optional[int]:
    """单个图片的 dhash（带进程内缓存）。下载/解析失败返回 None。"""
    if not url:
        return None
    hit, cached = _cache_get(url)
    if hit:
        return cached
    h = _download_hash(url, timeout)
    if h is not None:
        _cache_put(url, h)
    return h


def fetch_hashes_batch(urls: List[str], workers: int = HASH_FETCH_WORKERS) -> Dict[str, Optional[int]]:
    """批量并发获取 dhash，返回 {url: hash|None}（缓存命中的不重复下载）。"""
    unique = list(dict.fromkeys(u for u in urls if u))
    result: Dict[str, Optional[int]] = {}
    pending: List[str] = []
    for u in unique:
        hit, cached = _cache_get(u)
        if hit:
            result[u] = cached
        else:
            pending.append(u)
    if pending:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(pending))) as ex:
            for u, h in zip(pending, ex.map(_download_hash, pending)):
                result[u] = h
                if h is not None:
                    _cache_put(u, h)
    return result


def filter_new_images(candidate_urls: List[str], existing_urls: List[str]) -> tuple:
    """候选图片过滤：感知哈希去重（与已有图库 + 本批新图比对）。

    返回 (new_urls, skipped_by_hash)。下载失败/解析失败的候选图视为新图（不阻断同步）。
    """
    candidates = list(candidate_urls or [])
    existings = list(existing_urls or [])
    hashes = fetch_hashes_batch(existings + candidates)

    existing_hashes = [hashes[u] for u in existings if hashes.get(u) is not None]

    new_urls: List[str] = []
    new_hashes: List[int] = []
    skipped_by_hash = 0
    for url in candidates:
        h = hashes.get(url)
        if h is not None:
            if any(hamming_distance(h, eh) <= DUPLICATE_HASH_DISTANCE
                   for eh in existing_hashes + new_hashes):
                skipped_by_hash += 1
                continue
            new_hashes.append(h)
        new_urls.append(url)
    return new_urls, skipped_by_hash


def normalize_name(s: str) -> str:
    """店铺名归一化：去空白/标点，转小写。"""
    if not s:
        return ""
    return re.sub(r"[\s_\-（）()【】\[\]·.。/\\]+", "", str(s)).lower()


def _name_aliases(name: str) -> List[str]:
    """生成店铺名别名：折叠连续重复的站点段（如 LaVenty-UK-UK -> LaVenty-UK）。"""
    raw = str(name or "").strip()
    if not raw:
        return []
    aliases = {normalize_name(raw)}
    segs = [s for s in re.split(r"[-_]+", raw) if s]
    collapsed = []
    for s in segs:
        if collapsed and collapsed[-1].lower() == s.lower():
            continue
        collapsed.append(s)
    if len(collapsed) != len(segs):
        aliases.add(normalize_name("-".join(collapsed)))
    return [a for a in aliases if a]


def build_sid_store_map(db: Session) -> Dict[int, int]:
    """构建 本系统店铺id -> 领星sid 映射（按名称精确匹配 + 别名折叠匹配）。

    未匹配的店铺不出现在结果中；调用方据此跳过并提示。
    """
    sellers = get_amazon_sellers()
    rows = db.execute(text(
        "SELECT id, name, shop_abbr, inventory_name, ziniao_account FROM stores "
        "WHERE deleted_at IS NULL AND platform = 'amazon'"
    )).fetchall()

    # 领星名别名 -> sid（领星保证 sid 唯一，同名取首个）
    name_to_sid: Dict[str, int] = {}
    for s in sellers:
        sid = s.get("sid")
        nm = s.get("name") or s.get("seller_name") or ""
        for a in _name_aliases(nm):
            if a and a not in name_to_sid:
                name_to_sid[a] = int(sid)

    result: Dict[int, int] = {}
    for r in rows:
        store_id = int(r[0])
        matched_sid = None
        for v in (r[1], r[2], r[3]):
            for a in _name_aliases(v):
                if a and a in name_to_sid:
                    matched_sid = name_to_sid[a]
                    break
            if matched_sid is not None:
                break
        if matched_sid is not None:
            result[store_id] = matched_sid
    return result


def sync_product_images_from_lingxing(db: Session, tenant_id: int, product_id: int,
                                      progress: Optional[callable] = None) -> dict:
    """同步产品在线商品图片（领星刊登接口）。

    流程：读取产品绑定的亚马逊 platform_products（店铺 + MSKU）→ 店铺名映射领星 sid
    → 逐店查询在线商品图片 → 双层去重（图片 ID + 感知哈希）→ 追加写入 products.images。

    progress: 可选回调，用于后台任务上报阶段进度（如 "拉取在线商品 2/5"）。
    返回 {added, skipped_existing, skipped_duplicate, fetched, unmatched_stores, store_hits}。
    """

    def _report(stage: str):
        if progress:
            try:
                progress(stage)
            except Exception:
                pass

    _report("查询产品信息")
    product = db.execute(text(
        "SELECT id, product_code, main_image, images FROM products "
        "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
    ), {"id": product_id, "tid": tenant_id}).fetchone()
    if not product:
        raise LingxingError("商品不存在")

    current_images: List[str] = []
    try:
        raw = json.loads(product[3]) if isinstance(product[3], str) else (product[3] or [])
        if isinstance(raw, list):
            current_images = [u for u in raw if u]
    except Exception:
        current_images = []

    existing_ids = {amazon_image_id(u) for u in current_images if amazon_image_id(u)}

    # 绑定的亚马逊店铺 + MSKU（store_id 为 JSON 数组字符串，如 "[62]"）
    pp_rows = db.execute(text(
        "SELECT pp.store_id, pp.sku FROM platform_products pp "
        "WHERE pp.product_id = :pid AND pp.platform = 'amazon' "
        "AND pp.deleted_at IS NULL AND pp.sku IS NOT NULL AND pp.sku != ''"
    ), {"pid": product_id}).fetchall()

    store_ids: set = set()
    mskus_by_store: Dict[int, set] = {}
    for r in pp_rows:
        raw_store = r[0]
        ids = []
        if raw_store:
            try:
                parsed = json.loads(raw_store) if isinstance(raw_store, str) else raw_store
                if isinstance(parsed, (list, tuple)):
                    ids = [int(x) for x in parsed]
                elif isinstance(parsed, (int, float)):
                    ids = [int(parsed)]
            except Exception:
                try:
                    ids = [int(raw_store)]
                except Exception:
                    ids = []
        for sid_local in ids:
            store_ids.add(sid_local)
            mskus_by_store.setdefault(sid_local, set()).add(str(r[1]).strip())

    if not store_ids or not any(mskus_by_store.values()):
        raise LingxingError("该产品未绑定亚马逊店铺 SKU，无法同步领星图片")

    _report("匹配领星店铺")
    sid_map = build_sid_store_map(db)
    unmatched = sorted(s for s in store_ids if s not in sid_map)

    # 按领星 sid 聚合 MSKU（多个系统店铺可能映射同一领星店铺）
    mskus_by_sid: Dict[int, set] = {}
    for s in store_ids:
        if s in sid_map:
            mskus_by_sid.setdefault(sid_map[s], set()).update(mskus_by_store.get(s, set()))

    # 逐领星店铺查询：单次请求本身 1.3~2.2s 已超过令牌桶恢复周期，
    # 店铺间只需 0.2s 缓冲即可（实测 1.1s→0.2s 全部成功，12 店铺 33s→21s）；
    # 不能并发（令牌桶按 appId+url 全局限流，并发会互相挤占导致重试耗尽）
    fetched_urls: List[str] = []
    store_hits: List[int] = []
    sids_to_query = sorted(mskus_by_sid)
    for idx, sid in enumerate(sids_to_query):
        mskus = mskus_by_sid[sid]
        if not mskus:
            continue
        _report(f"拉取在线商品 {idx + 1}/{len(sids_to_query)}")
        listings = search_published_products(sid, sorted(mskus))
        for d in listings:
            fetched_urls.extend(extract_listing_images(d.get("info") or {}))
        if listings:
            store_hits.append(sid)
        if idx < len(sids_to_query) - 1:
            time.sleep(0.2)

    # 去重第一层：跳过已有图片（按 Amazon 图片 ID 比对），保序
    id_new_urls: List[str] = []
    for url in fetched_urls:
        img_id = amazon_image_id(url)
        key = img_id or url
        if key in existing_ids:
            continue
        existing_ids.add(key)
        id_new_urls.append(url)

    # 去重第二层：感知哈希比对（跨站点同图不同 ID 的情况），与已有图库和本批新图逐一比对
    _report(f"下载图片查重（候选 {len(id_new_urls)} 张）")
    new_urls, skipped_by_hash = filter_new_images(id_new_urls, current_images)

    _report("保存结果")
    if new_urls:
        merged = current_images + new_urls
        updates = {"images": json.dumps(merged), "pid": product_id, "tid": tenant_id}
        # 主图为空时顺带补主图（不覆盖已有主图）
        if not product[2]:
            updates["main_image"] = new_urls[0]
            db.execute(text(
                "UPDATE products SET images = :images, main_image = :main_image, updated_at = NOW() "
                "WHERE id = :pid AND tenant_id = :tid"
            ), updates)
        else:
            db.execute(text(
                "UPDATE products SET images = :images, updated_at = NOW() "
                "WHERE id = :pid AND tenant_id = :tid"
            ), updates)
        db.commit()

    return {
        "added": len(new_urls),
        "skipped_existing": len(fetched_urls) - len(id_new_urls),
        "skipped_duplicate": skipped_by_hash,
        "fetched": len(fetched_urls),
        "unmatched_stores": unmatched,
        "store_hits": store_hits,
    }
