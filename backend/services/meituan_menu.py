"""美团外卖菜单同步：调用 meituan-cli 读取门店菜单并写入 oa_tea_menus。

依赖 Node 22+ 与 Chromium 浏览器；首次需管理员人工执行 `meituan-cli login`
（会话保存在 MEITUAN_CLI_HOME/session.json，敏感文件，不入库）。
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from sqlalchemy import text

from config import get_settings


def _cli_command():
    """返回 ([node, cli.js] 或 [可执行文件], 子进程环境变量)。"""
    settings = get_settings()
    env = os.environ.copy()
    home = (settings.MEITUAN_CLI_HOME or "").strip() or str(
        Path(__file__).resolve().parents[1] / "data" / "meituan-cli"
    )
    env["MEITUAN_CLI_HOME"] = home
    browser = (settings.MEITUAN_CLI_BROWSER or "").strip()
    if browser:
        env["MEITUAN_CLI_BROWSER"] = browser
    node = shutil.which("node") or "node"
    js = (settings.MEITUAN_CLI_JS or "").strip()
    if not js:
        cand = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "meituan-cli" / "dist" / "cli.js"
        if cand.exists():
            js = str(cand)
    if js:
        if not os.path.exists(js):
            raise RuntimeError(f"MEITUAN_CLI_JS 不存在：{js}")
        return [node, js], env
    exe = shutil.which("meituan-cli")
    if not exe:
        raise RuntimeError(
            "未找到 meituan-cli，请先 npm install -g meituan-cli 并配置 MEITUAN_CLI_JS / MEITUAN_CLI_BROWSER"
        )
    return [exe], env


def fetch_shop_menu(shop_id: str, timeout: int = 120) -> dict:
    """只读调用 `meituan-cli menu <shop_id> --json`，返回门店菜单 JSON。"""
    base, env = _cli_command()
    try:
        proc = subprocess.run(
            base + ["menu", shop_id, "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"meituan-cli menu 超时（{timeout}s）")
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out:
        lines = [ln.strip() for ln in (proc.stderr or out or "").splitlines() if ln.strip()]
        msg = lines[0] if lines else f"exit={proc.returncode}"
        raise RuntimeError(f"meituan-cli menu 失败：{msg[:300]}")
    try:
        return json.loads(out)
    except Exception as e:
        raise RuntimeError(f"解析 meituan-cli 菜单 JSON 失败：{e}")


def _clean_desc(desc: str) -> str:
    s = re.sub(r"\s+", " ", str(desc or "")).strip()
    return s[:200]


def _parse_groups(item: dict) -> list:
    groups = []
    for g in item.get("groups") or []:
        name = str(g.get("name") or "").strip()[:30]
        if not name:
            continue
        values = []
        for v in g.get("values") or []:
            vn = str(v.get("name") or "").strip()
            if not vn:
                continue
            values.append({
                "id": v.get("id"),
                "name": vn[:50],
                "short": str(v.get("short") or vn)[:50],
            })
        if values:
            groups.append({"name": name, "bySku": bool(g.get("bySku")), "values": values})
    return groups


def extract_shop_id(ref: str) -> str:
    """从美团门店链接或纯门店 ID 中提取 poi_id_str。

    支持：`https://www.meituan.com/chaoshi/shop/<id>`、带 `poi_id_str=<id>` 或
    `restaurant_id=<id>` 的链接，以及直接粘贴的门店 ID。
    """
    s = str(ref or "").strip()
    if not s:
        return ""
    for pat in (r"poi_id_str=([A-Za-z0-9_-]+)", r"/shop/([A-Za-z0-9_-]+)", r"restaurant_id=([A-Za-z0-9_-]+)"):
        m = re.search(pat, s)
        if m:
            return m.group(1)[:64]
    if re.fullmatch(r"[A-Za-z0-9_-]{6,64}", s):
        return s
    return ""


def _redirect_location(url: str, timeout: int = 15) -> str:
    """请求 URL 并读取 302 跳转的 Location（不自动跟随，用于解析 dpurl.cn 等分享短链）。"""
    import urllib.error
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(
        url, method="GET",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
    )
    try:
        resp = opener.open(req, timeout=timeout)
        loc = resp.headers.get("Location") or ""
        return loc
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            return e.headers.get("Location") or ""
        return ""
    except Exception:
        return ""


def resolve_shop_ref(ref: str, max_hops: int = 4, timeout: int = 15) -> str:
    """把美团门店链接/分享短链/纯门店 ID 统一解析为 poi_id_str。

    支持直接粘贴美团 App 里「分享→复制链接」的短链（如 http://dpurl.cn/xxxx），
    会逐跳读取 302 Location 并从目标 URL 的参数（poi_id_str / restaurant_id / /shop/）提取门店 ID。
    """
    s = str(ref or "").strip()
    if not s:
        return ""
    sid = extract_shop_id(s)
    if sid:
        return sid
    if not s.lower().startswith(("http://", "https://")):
        return ""
    url = s
    for _ in range(max_hops):
        loc = _redirect_location(url, timeout=timeout)
        if not loc:
            break
        if loc.startswith("/"):
            m = re.match(r"https?://[^/]+", url)
            loc = (m.group(0) if m else "") + loc
        url = loc
        sid = extract_shop_id(url)
        if sid:
            return sid
    return ""


def _record_shop_sync(brand: str, shop_id: str, status: str, message: str, shop_name: str = ""):
    """记录品牌门店绑定与最近同步结果（仅在成功后写入/更新绑定，失败不污染已有绑定）。"""
    from database.database import engine as _engine

    try:
        with _engine.begin() as conn:
            if status == "success":
                conn.execute(text(
                    "INSERT INTO oa_tea_brand_shops (brand, shop_id, shop_name, is_active, "
                    "last_sync_status, last_sync_message, last_sync_at) "
                    "VALUES (:b, :sid, :sn, 1, 'success', :msg, NOW()) "
                    "ON DUPLICATE KEY UPDATE shop_id=VALUES(shop_id), is_active=1, "
                    "shop_name=COALESCE(NULLIF(VALUES(shop_name), ''), shop_name), "
                    "last_sync_status='success', last_sync_message=VALUES(last_sync_message), last_sync_at=NOW()"
                ), {"b": brand, "sid": shop_id[:64], "sn": (shop_name or "")[:120], "msg": (message or "")[:255]})
            else:
                conn.execute(text(
                    "UPDATE oa_tea_brand_shops SET last_sync_status='failed', last_sync_message=:msg, "
                    "last_sync_at=NOW() WHERE brand=:b AND shop_id=:sid"
                ), {"b": brand, "sid": shop_id[:64], "msg": (message or "")[:255]})
    except Exception:
        pass


def get_brand_shop_id(brand: str) -> str:
    from database.database import engine as _engine

    with _engine.connect() as conn:
        row = conn.execute(text(
            "SELECT shop_id FROM oa_tea_brand_shops WHERE brand=:b AND is_active=1"
        ), {"b": (brand or "").strip()[:50]}).fetchone()
        return str(row[0]) if row and row[0] else ""


def list_brand_shops() -> list:
    from database.database import engine as _engine

    with _engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT brand, shop_id, shop_name, is_active, last_sync_status, last_sync_message, last_sync_at "
            "FROM oa_tea_brand_shops ORDER BY id"
        )).mappings().all()
    return [{
        "brand": r["brand"],
        "shop_id": r["shop_id"],
        "shop_name": r["shop_name"] or "",
        "is_active": bool(r["is_active"]),
        "last_sync_status": r["last_sync_status"] or "",
        "last_sync_message": r["last_sync_message"] or "",
        "last_sync_at": str(r["last_sync_at"]) if r["last_sync_at"] else None,
    } for r in rows]


def discover_brand_shop_by_address(brand: str, timeout: int = 120) -> dict:
    """按 meituan-cli 已保存的配送地址调用 `search <brand> --restaurants --json`，取首个营业门店。

    注意：美团搜索接口（openh5/search/globalpage）风控极严，当前账号可能返回 403 冷却，
    此时会抛出带美团提示的错误，调用方应引导管理员改用门店链接/ID 手工绑定。
    """
    brand = (brand or "").strip()
    if not brand:
        raise RuntimeError("品牌名不能为空")
    base, env = _cli_command()
    try:
        proc = subprocess.run(
            base + ["search", brand, "--restaurants", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"meituan-cli search 超时（{timeout}s）")
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out:
        lines = [ln.strip() for ln in (proc.stderr or out or "").splitlines() if ln.strip()]
        msg = lines[0] if lines else f"exit={proc.returncode}"
        raise RuntimeError(f"meituan-cli search 失败：{msg[:300]}")
    try:
        data = json.loads(out)
    except Exception as e:
        raise RuntimeError(f"解析美团搜索 JSON 失败：{e}")
    hits = data.get("hits") or []
    if not hits:
        raise RuntimeError("当前配送地址附近未搜到该品牌门店")
    hit = next((h for h in hits if h.get("open")), hits[0])
    shop_id = str(hit.get("shop") or "")
    if not shop_id:
        raise RuntimeError("搜索结果中未识别到门店 ID")
    return {
        "shop_id": shop_id,
        "shop_name": str(hit.get("name") or ""),
        "score": hit.get("score"),
        "eta": hit.get("eta"),
        "distance": hit.get("distance"),
    }


def sync_brand_menu(brand: str, shop_id: str) -> dict:
    """拉取美团门店菜单并整体替换该品牌菜单（source='meituan'）。

    先成功拿到菜单再写库：拉取/解析失败时不动现有菜单，避免把已有数据清空。
    """
    brand = (brand or "").strip()[:50]
    shop_id = (shop_id or "").strip()
    if not brand:
        raise RuntimeError("品牌名不能为空")
    if not shop_id:
        raise RuntimeError("门店 ID 不能为空")

    try:
        menu = fetch_shop_menu(shop_id)
    except Exception as e:
        _record_shop_sync(brand, shop_id, "failed", str(e))
        raise

    rows = []
    seen = set()
    for cat in menu.get("categories") or []:
        cat_name = str(cat.get("name") or "").strip()[:50]
        for it in cat.get("items") or []:
            nm = str(it.get("name") or "").strip()[:100]
            if not nm or nm in seen:
                continue
            seen.add(nm)
            skus = it.get("skus") or []
            first_sku = skus[0] if skus else {}
            price = it.get("price")
            if price is None:
                price = first_sku.get("price")
            rows.append({
                "item": nm,
                "price": round(float(price or 0), 2),
                "descr": _clean_desc(it.get("desc")),
                "sku_id": str(first_sku.get("id") or "")[:40],
                "spu_id": str(it.get("spu") or "")[:40],
                "category": cat_name,
                "picture": str(it.get("pic") or "")[:500],
                "groups_json": json.dumps(_parse_groups(it), ensure_ascii=False),
                "sold_out": 1 if it.get("soldOut") else 0,
                "app_only": 1 if it.get("appOnly") else 0,
                "shop_id": shop_id[:64],
            })
    if not rows:
        _record_shop_sync(brand, shop_id, "failed", "美团菜单为空，保持现有菜单不变")
        raise RuntimeError("美团菜单为空，保持现有菜单不变")

    from database.database import engine as _engine

    with _engine.begin() as conn:
        conn.execute(text("DELETE FROM oa_tea_menus WHERE brand = :b"), {"b": brand})
        conn.execute(
            text(
                "INSERT INTO oa_tea_menus (brand, item, price, descr, source, sku_id, spu_id, category, "
                "picture, groups_json, sold_out, app_only, shop_id) VALUES (:brand, :item, :price, :descr, "
                "'meituan', :sku_id, :spu_id, :category, :picture, :groups_json, :sold_out, :app_only, :shop_id)"
            ),
            [dict(r, brand=brand) for r in rows],
        )
    shop_name = menu.get("name") or ""
    _record_shop_sync(brand, shop_id, "success", f"{len(rows)} 款 / {len(menu.get('categories') or [])} 个分类", shop_name)
    return {
        "brand": brand,
        "shop_id": shop_id,
        "shop_name": shop_name,
        "categories": len(menu.get("categories") or []),
        "items": len(rows),
    }


def sync_all_brand_menus() -> list:
    """同步 oa_tea_brand_shops 中全部启用的品牌门店（每日定时任务 / 管理员批量同步）。"""
    results = []
    for shop in list_brand_shops():
        if not shop.get("is_active"):
            continue
        brand, shop_id = shop["brand"], shop["shop_id"]
        try:
            res = sync_brand_menu(brand, shop_id)
            results.append({"brand": brand, "success": True, **res})
        except Exception as e:
            results.append({"brand": brand, "success": False, "shop_id": shop_id, "error": str(e)})
    return results
