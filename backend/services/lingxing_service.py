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
from sqlalchemy import bindparam, text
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


# --------------------------------------------------------------------------- #
# 平台信息同步：库存「产品库未收录」SKU → 按品名匹配产品 → 领星刊登信息补全/创建
#
# 场景：库存机器人筛选出的未收录 SKU（如 EU-G-545），品名在产品库唯一命中一个产品，
# 但产品缺少该 SKU 的亚马逊平台信息。同步逻辑：
#   1. 复用 product_lib_coverage_service 的“未收录”口径（含销量过滤、品名分类）
#   2. 品名唯一命中 → 归属该产品；品名搜不到 → 自动建产品（品名即唯一识别）；歧义 → 跳过
#   3. 店铺名 → stores.id → 领星 sid，按店铺批量查询刊登接口，取标题/价格/币种/状态/图片等
#   4. 已有 Amazon 平台行只补空字段不覆盖；没有则新增（store_id 聚合为数组）
# --------------------------------------------------------------------------- #

_SYNC_SPLIT_RE = re.compile(r"[、,;，；/|]+")
SYNC_ROW_KEY_SEP = "\x1f"   # 预览行唯一键分隔符：品名 + SKU


def _split_multi(value) -> List[str]:
    """拆分快照中的多值字段（MSKU、店铺名等），兼容 、 , ; ， ； / |"""
    if not value:
        return []
    return [p.strip() for p in _SYNC_SPLIT_RE.split(str(value)) if p.strip()]


def _first_attr_text(items) -> str:
    """取领星 attributes 数组里第一个非空 value 文本"""
    for item in items or []:
        if isinstance(item, dict):
            v = item.get("value")
            if v not in (None, ""):
                return str(v).strip()
    return ""


def parse_published_product_info(info: dict) -> dict:
    """解析 /listing/publish/openapi/amazon/product/search 返回的 info。

    返回平台商品字段：asin/title/currency/price/status/image_url/images/description/
    bullet_points/keywords。listing 状态 DISCOVERABLE 视为在售，否则停售。
    """
    info = info or {}
    summaries = info.get("summaries") or []
    first = summaries[0] if summaries else {}
    attrs = info.get("attributes") or {}

    asin = str(first.get("asin") or "").strip()
    title = str(first.get("itemName") or "").strip()
    if not title:
        title = _first_attr_text(attrs.get("item_name")) \
            or _first_attr_text(attrs.get("title_differentiation"))

    main_image = ""
    main_img = first.get("mainImage") or {}
    if isinstance(main_img, dict):
        main_image = str(main_img.get("link") or "").strip()

    status = "on_sale" if "DISCOVERABLE" in (first.get("status") or []) else "off_sale"

    # 价格：list_price 兜底，purchasable_offer 的 our_price 优先
    currency = ""
    price = None
    list_prices = attrs.get("list_price") or []
    if list_prices and isinstance(list_prices[0], dict):
        currency = str(list_prices[0].get("currency") or "").strip()
        price = list_prices[0].get("value_with_tax")
    for offer in attrs.get("purchasable_offer") or []:
        if not isinstance(offer, dict):
            continue
        if offer.get("audience") not in (None, "", "ALL"):
            continue
        currency = str(offer.get("currency") or currency).strip()
        schedules = offer.get("our_price") or []
        if schedules and isinstance(schedules[0], dict):
            sched = schedules[0].get("schedule") or []
            if sched and isinstance(sched[0], dict):
                price = sched[0].get("value_with_tax", price)
        break

    bullets = []
    for item in attrs.get("bullet_point") or []:
        v = (item or {}).get("value") if isinstance(item, dict) else None
        if v:
            bullets.append(str(v).strip())

    try:
        price_value = float(price) if price not in (None, "") else None
    except (TypeError, ValueError):
        price_value = None

    return {
        "asin": asin,
        "title": title,
        "currency": currency,
        "price": price_value,
        "status": status,
        "image_url": main_image,
        "images": extract_listing_images(info),
        "description": _first_attr_text(attrs.get("product_description")),
        "bullet_points": "\n".join(bullets),
        "keywords": _first_attr_text(attrs.get("generic_keyword")),
    }


def _load_store_lookup(db: Session, tenant_id: int):
    """店铺名 → stores.id 映射（亚马逊店铺，名称/库存别名/简称均不区分大小写）

    同时返回 id → 展示名（inventory_name 优先），供预览列表直接展示店铺名。
    """
    rows = db.execute(text(
        "SELECT id, name, inventory_name, shop_abbr FROM stores "
        "WHERE tenant_id = :tid AND deleted_at IS NULL AND platform = 'amazon'"
    ), {"tid": tenant_id}).fetchall()
    lookup: Dict[str, int] = {}
    id_to_name: Dict[int, str] = {}
    for sid, name, inv_name, abbr in rows:
        sid = int(sid)
        id_to_name[sid] = str(inv_name or name or f"店铺ID:{sid}")
        for v in (inv_name, name, abbr):
            if v:
                key = str(v).strip().lower()
                if key:
                    lookup.setdefault(key, sid)
    return lookup, id_to_name


def _next_product_code_number(db: Session, tenant_id: int) -> int:
    """成品编码序号：BXHS-CP-00001 起，取当前最大值 +1"""
    max_no = db.execute(text(
        "SELECT MAX(CAST(SUBSTRING(product_code, 9) AS UNSIGNED)) FROM products "
        "WHERE tenant_id = :tid AND product_code LIKE 'BXHS-CP-%'"
    ), {"tid": tenant_id}).scalar()
    return int(max_no or 0) + 1


def _create_product_for_sync(db: Session, tenant_id: int, name: str, code_no: int):
    """自动创建产品（成品/启用），返回 (product_id, code_no+1)。

    唯一索引 uk_tenant_product_code 兜底并发冲突：用 SAVEPOINT 重试，不影响本批其他写入。
    """
    for _ in range(10):
        code = f"BXHS-CP-{code_no:05d}"
        try:
            with db.begin_nested():
                result = db.execute(text(
                    "INSERT INTO products (tenant_id, product_code, name, product_type, "
                    "product_attribute, status, is_robot_monitored, created_at, updated_at) "
                    "VALUES (:tid, :code, :name, 'finished', 'general', 'active', 1, NOW(), NOW())"
                ), {"tid": tenant_id, "code": code, "name": name})
            return int(result.lastrowid), code, code_no + 1
        except Exception:
            code_no += 1
    raise LingxingError(f"生成产品编码失败（品名：{name}）")


def _parse_store_ids(raw) -> List[int]:
    """解析 platform_products.store_id（兼容 JSON 数组、单数字、字符串）"""
    if raw is None:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(parsed, (int, float)):
            return [int(parsed)]
        if isinstance(parsed, (list, tuple)):
            return [int(x) for x in parsed if x is not None]
    except Exception:
        try:
            return [int(raw)]
        except Exception:
            return []
    return []


def _has_images(raw) -> bool:
    """判断 images 字段是否已有图片（兼容 JSON 字符串、空数组、None）"""
    if not raw:
        return False
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        return bool(parsed)
    except Exception:
        return bool(str(raw).strip())


def _log_sync_op(db: Session, tenant_id: int, batch_id: Optional[str],
                 operator_id: Optional[int], operator_name: Optional[str],
                 action: str, *, product_id: Optional[int] = None,
                 platform_product_id: Optional[int] = None,
                 sku: Optional[str] = None,
                 before_data: Optional[dict] = None,
                 after_data: Optional[dict] = None) -> None:
    """写一条同步操作留档；写日志失败不影响同步主流程。"""
    if not batch_id:
        return
    try:
        db.execute(text(
            "INSERT INTO platform_sync_logs (tenant_id, batch_id, operator_id, operator_name, "
            "action, product_id, platform_product_id, sku, before_data, after_data, "
            "created_at, updated_at) VALUES (:tid, :bid, :oid, :oname, :action, :pid, :ppid, "
            ":sku, :before, :after, NOW(), NOW())"
        ), {
            "tid": tenant_id,
            "bid": batch_id,
            "oid": operator_id,
            "oname": operator_name,
            "action": action,
            "pid": product_id,
            "ppid": platform_product_id,
            "sku": sku,
            "before": json.dumps(before_data, ensure_ascii=False, default=str) if before_data else None,
            "after": json.dumps(after_data, ensure_ascii=False, default=str) if after_data else None,
        })
    except Exception as e:  # noqa: BLE001
        print(f"[lingxing] 写同步日志失败（不影响同步）: {e}")


def sync_uncovered_platform_info(db: Session, tenant_id: int,
                                 progress: Optional[callable] = None,
                                 create_products: bool = True,
                                 sync_platform: bool = True,
                                 dry_run: bool = False,
                                 limit: Optional[int] = None,
                                 selected_keys: Optional[List[str]] = None,
                                 batch_id: Optional[str] = None,
                                 operator_id: Optional[int] = None,
                                 operator_name: Optional[str] = None) -> dict:
    """把库存「产品库未收录」SKU 同步为产品平台信息。

    - create_products=False：品名搜不到的行跳过，不为它们建产品
    - sync_platform=False：只按品名新建产品，不查询领星、不写平台信息
    - dry_run=True：只统计并返回样例，不写库、不调领星
    progress: 可选回调，用于后台任务上报阶段进度。
    """
    from services.product_lib_coverage_service import (
        find_uncovered_snapshots, invalidate_product_lib_cache, ISSUE_NAME_AMBIGUOUS,
    )

    def _report(stage: str):
        if progress:
            try:
                progress(stage)
            except Exception:
                pass

    _report("读取最新库存快照")
    latest = db.execute(text(
        "SELECT MAX(snapshot_date) FROM inventory_snapshots "
        "WHERE tenant_id = :tid AND deleted_at IS NULL"
    ), {"tid": tenant_id}).scalar()
    if not latest:
        raise LingxingError("没有可用的库存快照，无法同步平台信息")

    _report("筛选产品库未收录 SKU")
    coverage = find_uncovered_snapshots(db, tenant_id, latest, sales_window=30, min_sales=0)
    missing_ids = list(coverage.get("missing_ids") or [])
    classify = coverage.get("classify") or {}

    # 品名歧义（同品名多个产品）无法安全归属，跳过并计入结果
    candidate_ids = [
        rid for rid in missing_ids
        if (classify.get(rid) or {}).get("issue") != ISSUE_NAME_AMBIGUOUS
    ]
    skipped_ambiguous = len(missing_ids) - len(candidate_ids)
    if limit:
        candidate_ids = candidate_ids[:max(0, int(limit))]

    base_result = {
        "snapshot_date": str(latest),
        "uncovered_total": len(missing_ids),
        "candidate_rows": len(candidate_ids),
        "skipped_ambiguous": skipped_ambiguous,
        "products_created": 0,
        "platform_created": 0,
        "platform_updated": 0,
        "dry_run": bool(dry_run),
    }
    if not candidate_ids:
        return {**base_result, "samples": [], "errors": []}

    _report(f"读取未收录明细（{len(candidate_ids)} 行）")
    rows = []
    for i in range(0, len(candidate_ids), 500):
        chunk = candidate_ids[i:i + 500]
        rows.extend(db.execute(
            text(
                "SELECT id, asin, msku, sku, product_name, title, account "
                "FROM inventory_snapshots WHERE id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": chunk},
        ).fetchall())

    _report("按品名匹配产品库")
    names = sorted({(r[4] or "").strip() for r in rows if (r[4] or "").strip()})
    name_to_pids: Dict[str, List[int]] = {}
    for i in range(0, len(names), 500):
        chunk = names[i:i + 500]
        for pid, nm in db.execute(
            text(
                "SELECT id, TRIM(name) FROM products "
                "WHERE tenant_id = :tid AND deleted_at IS NULL AND TRIM(name) IN :names"
            ).bindparams(bindparam("names", expanding=True)),
            {"tid": tenant_id, "names": chunk},
        ).fetchall():
            name_to_pids.setdefault(str(nm).strip(), []).append(int(pid))

    store_lookup, store_names_by_id = _load_store_lookup(db, tenant_id)
    sid_map = build_sid_store_map(db)          # 本系统店铺 id → 领星 sid
    next_code_no = _next_product_code_number(db, tenant_id)
    selected_set = set(selected_keys) if selected_keys is not None else None

    agg: Dict[tuple, dict] = {}
    new_name_placeholders: Dict[str, int] = {}
    skipped_no_name = 0
    skipped_multi_name = 0
    skipped_no_sku = 0
    skipped_no_store = 0
    skipped_unselected = 0
    products_created = 0
    created_product_ids: set = set()   # 本批新建产品，用于回填领星图片
    errors: List[str] = []

    for row in rows:
        name = (row[4] or "").strip()
        if not name:
            skipped_no_name += 1
            continue

        # 先按勾选行过滤，再决定是否创建产品，避免未勾选行误建产品
        skus = _split_multi(row[2]) or _split_multi(row[3])   # MSKU 优先，SKU 兜底
        if not skus:
            skipped_no_sku += 1
            continue
        if selected_set is not None:
            skus = [s for s in skus if f"{name}{SYNC_ROW_KEY_SEP}{s}" in selected_set]
            if not skus:
                skipped_unselected += 1
                continue

        pids = name_to_pids.get(name, [])
        if len(pids) > 1:
            skipped_multi_name += 1
            continue

        if len(pids) == 1:
            product_id = pids[0]
        else:
            if not create_products:
                skipped_no_name += 1
                continue
            if dry_run:
                if name not in new_name_placeholders:
                    new_name_placeholders[name] = -(len(new_name_placeholders) + 1)
                    products_created += 1   # dry-run 下表示“将新建”
                product_id = new_name_placeholders[name]
            else:
                try:
                    product_id, product_code, next_code_no = _create_product_for_sync(
                        db, tenant_id, name, next_code_no
                    )
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{name}: 创建产品失败 {e}")
                    continue
                name_to_pids.setdefault(name, []).append(product_id)
                products_created += 1
                created_product_ids.add(product_id)
                _log_sync_op(
                    db, tenant_id, batch_id, operator_id, operator_name,
                    "create_product", product_id=product_id,
                    after_data={"name": name, "product_code": product_code},
                )

        store_ids = set()
        for account in _split_multi(row[6]):
            local_sid = store_lookup.get(account.lower())
            if local_sid:
                store_ids.add(local_sid)
        if not store_ids:
            skipped_no_store += 1
            continue

        asin = str(row[1] or "").strip()
        title = str(row[5] or "").strip()
        for sku in skus:
            key = (product_id, sku)
            item = agg.get(key)
            if item is None:
                item = {
                    "product_id": product_id,
                    "product_name": name,
                    "sku": sku,
                    "asin": "",
                    "title": "",
                    "store_ids": set(),
                }
                agg[key] = item
            if asin and not item["asin"]:
                item["asin"] = asin
            if title and not item["title"]:
                item["title"] = title
            item["store_ids"].update(store_ids)

    # 只新增产品、不同步平台信息：产品在上面已按品名创建，直接提交返回
    if not sync_platform:
        if not dry_run:
            db.commit()
            invalidate_product_lib_cache(tenant_id)
        return {
            **base_result,
            "products_created": products_created,
            "platform_created": 0,
            "platform_updated": 0,
            "skipped_no_name": skipped_no_name,
            "skipped_multi_name": skipped_multi_name,
            "skipped_no_sku": skipped_no_sku,
            "skipped_no_store": skipped_no_store,
            "skipped_unselected": skipped_unselected,
            "lingxing_calls": 0,
            "lingxing_hits": 0,
            "rows": [],
            "samples": [],
            "errors": errors[:50],
        }

    if not agg:
        if not dry_run:
            db.commit()
        return {
            **base_result,
            "products_created": products_created,
            "skipped_no_name": skipped_no_name,
            "skipped_multi_name": skipped_multi_name,
            "skipped_no_sku": skipped_no_sku,
            "skipped_no_store": skipped_no_store,
            "skipped_unselected": skipped_unselected,
            "lingxing_calls": 0,
            "lingxing_hits": 0,
            "rows": [],
            "samples": [],
            "errors": errors[:50],
        }

    # 领星刊登信息：仅正式同步时调用（预览保持秒级返回，不消耗领星接口）
    sku_by_sid: Dict[int, set] = {}
    for item in agg.values():
        for local_sid in item["store_ids"]:
            lx_sid = sid_map.get(local_sid)
            if lx_sid:
                sku_by_sid.setdefault(int(lx_sid), set()).add(item["sku"])

    enriched: Dict[tuple, dict] = {}
    lingxing_calls = 0
    lingxing_hits = 0
    if dry_run:
        _report("预览模式：跳过领星接口")
    else:
        # 关键：领星逐店查询可能持续数分钟，必须先结束当前事务释放 MySQL 连接，
        # 否则连接空闲超过 wait_timeout 会被服务端断开，后续查询报 2013 Lost connection。
        db.commit()
        _report("查询领星在线商品信息")
        sid_list = sorted(sku_by_sid)
        for sid_index, lx_sid in enumerate(sid_list):
            skus = sorted(sku_by_sid[lx_sid])
            for start in range(0, len(skus), 20):
                chunk = skus[start:start + 20]
                _report(f"查询领星在线商品（店铺 {lx_sid}，{start + 1}-{start + len(chunk)}/{len(skus)}）")
                try:
                    listings = search_published_products(lx_sid, chunk)
                    lingxing_calls += 1
                except Exception as e:  # noqa: BLE001
                    errors.append(f"领星店铺 {lx_sid} 查询失败: {e}")
                    listings = []
                for data in listings or []:
                    msku = str((data or {}).get("msku") or "").strip()
                    if not msku:
                        continue
                    enriched[(int(lx_sid), msku)] = parse_published_product_info(
                        (data or {}).get("info") or {}
                    )
                    lingxing_hits += 1
                if start + 20 < len(skus):
                    time.sleep(0.2)
            if sid_index + 1 < len(sid_list):
                time.sleep(0.1)

    # 预取已有 Amazon 平台行，按 (product_id, sku) 去重
    _report("统计平台信息" if dry_run else "写入平台信息")
    product_ids = sorted({int(it["product_id"]) for it in agg.values() if it["product_id"] > 0})
    existing_map: Dict[tuple, tuple] = {}
    for i in range(0, len(product_ids), 500):
        chunk = product_ids[i:i + 500]
        for row in db.execute(
            text(
                "SELECT id, product_id, sku, store_id, asin, title, title_en, image_url, "
                "images, description, bullet_points, keywords, currency, price, status "
                "FROM platform_products WHERE tenant_id = :tid AND platform = 'amazon' "
                "AND deleted_at IS NULL AND product_id IN :pids"
            ).bindparams(bindparam("pids", expanding=True)),
            {"tid": tenant_id, "pids": chunk},
        ).fetchall():
            existing_map.setdefault((int(row[1]), str(row[2] or "").strip()), row)

    platform_created = 0
    platform_updated = 0
    samples: List[dict] = []
    preview_rows: List[dict] = []
    written = 0
    product_image_synced: set = set()   # 已回填图片的新建产品
    product_images_synced = 0

    for (product_id, sku), item in agg.items():
        enrich = {}
        for local_sid in sorted(item["store_ids"]):
            lx_sid = sid_map.get(local_sid)
            if lx_sid and (int(lx_sid), sku) in enriched:
                enrich = enriched[(int(lx_sid), sku)]
                break

        asin = enrich.get("asin") or item["asin"]
        title = enrich.get("title") or item["title"]
        currency = enrich.get("currency") or ""
        price = enrich.get("price")
        status = enrich.get("status") or "on_sale"
        image_url = enrich.get("image_url") or ""
        images = enrich.get("images") or []
        description = enrich.get("description") or ""
        bullet_points = enrich.get("bullet_points") or ""
        keywords = enrich.get("keywords") or ""
        store_ids = sorted(int(s) for s in item["store_ids"])

        # 本批新建的产品：把领星图片回填到产品主图/图集（每产品只回填一次）
        if (not dry_run and product_id in created_product_ids
                and product_id not in product_image_synced
                and (image_url or images)):
            main_img = image_url or (images[0] if images else "")
            db.execute(text(
                "UPDATE products SET main_image = :mi, images = :imgs, updated_at = NOW() "
                "WHERE id = :pid AND (main_image IS NULL OR main_image = '')"
            ), {
                "mi": main_img or None,
                "imgs": json.dumps(images) if images else None,
                "pid": product_id,
            })
            product_image_synced.add(product_id)
            product_images_synced += 1

        # action 仅用于预览展示：create（新增平台行）/ update（补全已有行）/
        # unchanged（已完整）/ create_product（品名搜不到，将新建产品）
        action = "create"
        if product_id <= 0:
            platform_created += 1
            action = "create_product"
        else:
            existing = existing_map.get((product_id, sku))
            if existing:
                old_store_ids = _parse_store_ids(existing[3])
                merged_store_ids = sorted(set(old_store_ids) | set(store_ids)) if store_ids else old_store_ids
                updates: Dict[str, object] = {}
                if merged_store_ids != old_store_ids:
                    updates["store_id"] = json.dumps(merged_store_ids)

                fill_fields = {
                    "asin": (existing[4], asin),
                    "title": (existing[5], title),
                    "image_url": (existing[7], image_url),
                    "description": (existing[9], description),
                    "bullet_points": (existing[10], bullet_points),
                    "keywords": (existing[11], keywords),
                    "currency": (existing[12], currency),
                    "status": (existing[14], status),
                }
                for field, (old, new) in fill_fields.items():
                    if (old is None or str(old).strip() == "") and new:
                        updates[field] = new
                if (existing[13] is None) and price is not None:
                    updates["price"] = price
                if not _has_images(existing[8]) and images:
                    updates["images"] = json.dumps(images)

                if updates:
                    platform_updated += 1
                    action = "update"
                    if not dry_run:
                        field_index = {
                            "store_id": 3, "asin": 4, "title": 5, "title_en": 6,
                            "image_url": 7, "images": 8, "description": 9,
                            "bullet_points": 10, "keywords": 11, "currency": 12,
                            "price": 13, "status": 14,
                        }
                        before_data = {
                            k: existing[field_index[k]] for k in updates if k in field_index
                        }
                        after_data = dict(updates)
                        updates["id"] = existing[0]
                        set_clause = ", ".join(f"{k} = :{k}" for k in updates if k != "id")
                        db.execute(
                            text(f"UPDATE platform_products SET {set_clause}, updated_at = NOW() WHERE id = :id"),
                            updates,
                        )
                        _log_sync_op(
                            db, tenant_id, batch_id, operator_id, operator_name,
                            "update_platform", product_id=product_id,
                            platform_product_id=existing[0], sku=sku,
                            before_data=before_data, after_data=after_data,
                        )
                else:
                    action = "unchanged"
            else:
                platform_created += 1
                action = "create"
                if not dry_run:
                    result = db.execute(text(
                        "INSERT INTO platform_products (tenant_id, product_id, platform, store_id, "
                        "asin, sku, title, title_en, image_url, images, description, bullet_points, "
                        "keywords, currency, price, status, sync_status, created_at, updated_at) "
                        "VALUES (:tid, :pid, 'amazon', :store_id, :asin, :sku, :title, NULL, :image_url, "
                        ":images, :description, :bullet_points, :keywords, :currency, :price, :status, "
                        "'success', NOW(), NOW())"
                    ), {
                        "tid": tenant_id,
                        "pid": product_id,
                        "store_id": json.dumps(store_ids),
                        "asin": asin or None,
                        "sku": sku,
                        "title": title or None,
                        "image_url": image_url or None,
                        "images": json.dumps(images) if images else None,
                        "description": description or None,
                        "bullet_points": bullet_points or None,
                        "keywords": keywords or None,
                        "currency": currency or None,
                        "price": price,
                        "status": status,
                    })
                    if result.lastrowid:
                        new_pp_id = int(result.lastrowid)
                        existing_map[(product_id, sku)] = (
                            new_pp_id, product_id, sku, json.dumps(store_ids), asin, title,
                            None, image_url, json.dumps(images) if images else None, description,
                            bullet_points, keywords, currency, price, status,
                        )
                        _log_sync_op(
                            db, tenant_id, batch_id, operator_id, operator_name,
                            "create_platform", product_id=product_id,
                            platform_product_id=new_pp_id, sku=sku,
                            after_data={
                                "store_id": store_ids,
                                "asin": asin,
                                "title": title,
                                "currency": currency,
                                "price": price,
                                "status": status,
                            },
                        )

        row_key = f"{item['product_name']}{SYNC_ROW_KEY_SEP}{sku}"
        preview_row = {
            "row_key": row_key,
            "product_id": product_id if product_id > 0 else None,
            "product_name": item["product_name"],
            "sku": sku,
            "asin": asin,
            "store_ids": store_ids,
            "store_names": [store_names_by_id.get(s, f"店铺ID:{s}") for s in store_ids],
            "title": title[:120],
            "currency": currency,
            "price": price,
            "status": status,
            "has_lingxing_info": bool(enrich),
            "action": action,
        }
        if dry_run:
            preview_rows.append(preview_row)
        elif len(samples) < 20:
            samples.append(preview_row)

        written += 1
        if not dry_run and written % 100 == 0:
            db.commit()

    if not dry_run:
        db.commit()
        invalidate_product_lib_cache(tenant_id)
    else:
        _report("预览完成（未写库）")

    return {
        **base_result,
        "batch_id": batch_id,
        "products_created": products_created,
        "product_images_synced": product_images_synced,
        "platform_created": platform_created,
        "platform_updated": platform_updated,
        "skipped_no_name": skipped_no_name,
        "skipped_multi_name": skipped_multi_name,
        "skipped_no_sku": skipped_no_sku,
        "skipped_no_store": skipped_no_store,
        "skipped_unselected": skipped_unselected,
        "lingxing_calls": lingxing_calls,
        "lingxing_hits": lingxing_hits,
        "rows": preview_rows,
        "samples": samples,
        "errors": errors[:50],
    }


def sync_products_images_from_lingxing(db: Session, tenant_id: int,
                                      product_ids: List[int],
                                      progress: Optional[callable] = None,
                                      overwrite: bool = False) -> dict:
    """批量用领星刊登图片回填所选产品的主图/图集。

    - 取所选产品的 Amazon 平台行 SKU + 店铺，按领星 sid 批量查询刊登信息
    - overwrite=False：只回填 main_image/images 均为空的产品；True：用领星图片覆盖
    - 返回 updated / skipped_* 统计，不写同步日志（非新增数据，撤回无意义）
    """
    def _report(stage: str):
        if progress:
            try:
                progress(stage)
            except Exception:
                pass

    ids = sorted({int(p) for p in (product_ids or []) if p})
    if not ids:
        raise LingxingError("未选择产品")

    _report("读取产品信息")
    products: Dict[int, dict] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for row in db.execute(text(
            "SELECT id, name, main_image, images FROM products "
            "WHERE tenant_id = :tid AND deleted_at IS NULL AND id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)), {"tid": tenant_id, "ids": chunk}).fetchall():
            products[int(row[0])] = {"name": row[1], "main_image": row[2], "images": row[3]}
    if not products:
        raise LingxingError("所选产品不存在或已删除")

    _report("读取平台 SKU")
    sid_map = build_sid_store_map(db)
    pids = sorted(products)
    product_enrich_keys: Dict[int, set] = {}
    for i in range(0, len(pids), 500):
        chunk = pids[i:i + 500]
        for row in db.execute(text(
            "SELECT product_id, sku, store_id FROM platform_products "
            "WHERE tenant_id = :tid AND platform = 'amazon' AND deleted_at IS NULL "
            "AND product_id IN :pids"
        ).bindparams(bindparam("pids", expanding=True)), {"tid": tenant_id, "pids": chunk}).fetchall():
            sku = str(row[1] or "").strip()
            if not sku:
                continue
            for sid in _parse_store_ids(row[2]):
                lx_sid = sid_map.get(int(sid))
                if lx_sid:
                    product_enrich_keys.setdefault(int(row[0]), set()).add((int(lx_sid), sku))

    sku_by_sid: Dict[int, set] = {}
    for keys in product_enrich_keys.values():
        for lx_sid, sku in keys:
            sku_by_sid.setdefault(lx_sid, set()).add(sku)
    if not sku_by_sid:
        return {"total": len(pids), "updated": 0, "skipped_has_image": 0,
                "skipped_no_image": 0, "skipped_no_platform": len(pids),
                "lingxing_calls": 0, "lingxing_hits": 0, "errors": []}

    # 领星逐店查询可能持续数分钟，先释放 MySQL 连接，避免 wait_timeout 断连
    db.commit()
    _report(f"查询领星在线商品（{len(sku_by_sid)} 个店铺）")
    enriched: Dict[tuple, dict] = {}
    lingxing_calls = 0
    errors: List[str] = []
    sid_list = sorted(sku_by_sid)
    for sid_index, lx_sid in enumerate(sid_list):
        skus = sorted(sku_by_sid[lx_sid])
        for start in range(0, len(skus), 20):
            chunk = skus[start:start + 20]
            _report(f"查询领星在线商品（店铺 {lx_sid}，{start + 1}-{start + len(chunk)}/{len(skus)}）")
            try:
                listings = search_published_products(lx_sid, chunk)
                lingxing_calls += 1
            except Exception as e:  # noqa: BLE001
                errors.append(f"领星店铺 {lx_sid} 查询失败: {e}")
                listings = []
            for data in listings or []:
                msku = str((data or {}).get("msku") or "").strip()
                if not msku:
                    continue
                enriched[(int(lx_sid), msku)] = parse_published_product_info(
                    (data or {}).get("info") or {}
                )
            if start + 20 < len(skus):
                time.sleep(0.2)
        if sid_index + 1 < len(sid_list):
            time.sleep(0.1)

    _report("回填产品图片")
    updated = 0
    skipped_has_image = 0
    skipped_no_image = 0
    for pid in pids:
        info = products[pid]
        has_img = bool(str(info["main_image"] or "").strip()) or _has_images(info["images"])
        if has_img and not overwrite:
            skipped_has_image += 1
            continue
        picked = {}
        for key in product_enrich_keys.get(pid, set()):
            enrich = enriched.get(key)
            if enrich and (enrich.get("image_url") or enrich.get("images")):
                picked = enrich
                break
        image_url = picked.get("image_url") or ""
        images = picked.get("images") or []
        if not image_url and not images:
            skipped_no_image += 1
            continue
        main_img = image_url or (images[0] if images else "")
        db.execute(text(
            "UPDATE products SET main_image = :mi, images = :imgs, updated_at = NOW() "
            "WHERE id = :pid AND tenant_id = :tid"
        ), {
            "mi": main_img or None,
            "imgs": json.dumps(images) if images else None,
            "pid": pid,
            "tid": tenant_id,
        })
        updated += 1

    db.commit()
    from services.product_lib_coverage_service import invalidate_product_lib_cache
    invalidate_product_lib_cache(tenant_id)

    return {
        "total": len(pids),
        "updated": updated,
        "skipped_has_image": skipped_has_image,
        "skipped_no_image": skipped_no_image,
        "skipped_no_platform": len(pids) - len(product_enrich_keys),
        "lingxing_calls": lingxing_calls,
        "lingxing_hits": len(enriched),
        "errors": errors[:50],
    }


def list_sync_batches(db: Session, tenant_id: int, limit: int = 20) -> List[dict]:
    """最近同步批次（按批次聚合操作日志，用于「同步记录/撤回」）"""
    rows = db.execute(text(
        "SELECT batch_id, MIN(created_at) AS created_at, MAX(operator_name) AS operator_name, "
        "SUM(action = 'create_product') AS products_created, "
        "SUM(action = 'create_platform') AS platforms_created, "
        "SUM(action = 'update_platform') AS platforms_updated, "
        "COUNT(*) AS total_ops, SUM(reverted_at IS NOT NULL) AS reverted_ops "
        "FROM platform_sync_logs WHERE tenant_id = :tid "
        "GROUP BY batch_id ORDER BY created_at DESC LIMIT :lim"
    ), {"tid": tenant_id, "lim": max(1, int(limit))}).fetchall()
    result = []
    for r in rows:
        total_ops = int(r[6] or 0)
        reverted_ops = int(r[7] or 0)
        result.append({
            "batch_id": r[0],
            "created_at": r[1].strftime("%Y-%m-%d %H:%M:%S") if r[1] else "",
            "operator_name": r[2] or "",
            "products_created": int(r[3] or 0),
            "platforms_created": int(r[4] or 0),
            "platforms_updated": int(r[5] or 0),
            "total_ops": total_ops,
            "reverted": total_ops > 0 and reverted_ops >= total_ops,
        })
    return result


def rollback_sync_batch(db: Session, tenant_id: int, batch_id: str) -> dict:
    """撤回指定同步批次：删除本批新增的平台行、恢复被补全字段、软删本批新增产品。

    采用软删除（deleted_at），避免不可逆数据丢失；重复撤回会自动跳过已撤回日志。
    """
    from services.product_lib_coverage_service import invalidate_product_lib_cache

    logs = db.execute(text(
        "SELECT id, action, product_id, platform_product_id, before_data, after_data "
        "FROM platform_sync_logs WHERE tenant_id = :tid AND batch_id = :bid "
        "AND reverted_at IS NULL ORDER BY id DESC"
    ), {"tid": tenant_id, "bid": batch_id}).fetchall()

    counts = {
        "products_deleted": 0,
        "platforms_deleted": 0,
        "platforms_restored": 0,
        "reverted_ops": 0,
        "already_reverted": False,
    }
    if not logs:
        counts["already_reverted"] = True
        return counts

    allowed_fields = {
        "store_id", "asin", "title", "title_en", "image_url", "images",
        "description", "bullet_points", "keywords", "currency", "price", "status",
    }

    for row in logs:
        log_id, action, product_id, pp_id, before_raw, _after_raw = row
        if action == "create_platform" and pp_id:
            res = db.execute(text(
                "UPDATE platform_products SET deleted_at = NOW(), updated_at = NOW() "
                "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
            ), {"id": pp_id, "tid": tenant_id})
            if res.rowcount:
                counts["platforms_deleted"] += 1
        elif action == "update_platform" and pp_id:
            try:
                before = json.loads(before_raw) if isinstance(before_raw, str) else (before_raw or {})
            except Exception:
                before = {}
            fields = {k: v for k, v in (before or {}).items() if k in allowed_fields}
            if fields:
                set_clause = ", ".join(f"{k} = :{k}" for k in fields)
                params = dict(fields)
                params.update({"id": pp_id, "tid": tenant_id})
                res = db.execute(text(
                    f"UPDATE platform_products SET {set_clause}, updated_at = NOW() "
                    "WHERE id = :id AND tenant_id = :tid"
                ), params)
                if res.rowcount:
                    counts["platforms_restored"] += 1
        elif action == "create_product" and product_id:
            res = db.execute(text(
                "UPDATE products SET deleted_at = NOW(), updated_at = NOW() "
                "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
            ), {"id": product_id, "tid": tenant_id})
            if res.rowcount:
                counts["products_deleted"] += 1

        db.execute(text(
            "UPDATE platform_sync_logs SET reverted_at = NOW(), updated_at = NOW() WHERE id = :id"
        ), {"id": log_id})
        counts["reverted_ops"] += 1

    db.commit()
    invalidate_product_lib_cache(tenant_id)
    return counts
