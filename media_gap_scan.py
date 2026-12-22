# -*- coding: utf-8 -*-
"""媒体缺失检测扫描脚本（产品管理 → Amazon Listing 图片/视频/A+ 检测）。

用法：
  python media_gap_scan.py run --tenant 1 --run-id 12 [--targets targets.json] [--limit 50] [--workers 6]

- 不传 --targets：从数据库取目标（在售产品 + Amazon 在售已绑 ASIN）
- 传 --targets：JSON 数组 [{"asin": "...", "site": "英国"}]（手动勾选/单条/Excel 上传场景）
- 结果分批写入 media_check_results，并实时更新 media_check_runs.scanned

依赖：playwright（headless chromium）。云端部署需先执行
  pip install playwright && playwright install chromium
"""
import argparse
import glob
import json
import os
import random
import re
import sys
import tempfile
import time
from datetime import datetime

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
# 浏览器配置/断点缓存放系统临时目录，避免污染仓库
CACHE_DIR = os.path.join(tempfile.gettempdir(), "bxhs_media_gap")
# 若项目目录下放置了 .ms-playwright（避免后端进程非 root 无权限访问 /root/.cache），
# 优先从项目内读取浏览器内核
_LOCAL_BROWSERS = os.path.join(OUT_DIR, ".ms-playwright")
if os.path.isdir(_LOCAL_BROWSERS):
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", _LOCAL_BROWSERS)

# 检测站点 → Amazon 域名
CHECK_DOMAIN = {
    "美国": "amazon.com", "英国": "amazon.co.uk", "德国": "amazon.de",
    "加拿大": "amazon.ca", "墨西哥": "amazon.com.mx", "巴西": "amazon.com.br",
    "澳大利亚": "amazon.com.au", "日本": "amazon.co.jp", "阿联酋": "amazon.ae",
    "新加坡": "amazon.sg",
}
# 欧洲小站共享详情页，统一按德国站检测
EU_SITES = {"法国", "意大利", "西班牙", "荷兰", "比利时", "瑞典", "波兰", "土耳其", "爱尔兰"}
SITE_ALIASES = {
    "us": "美国", "usa": "美国", "uk": "英国", "gb": "英国", "de": "德国",
    "fr": "法国", "it": "意大利", "es": "西班牙", "nl": "荷兰", "be": "比利时",
    "se": "瑞典", "pl": "波兰", "tr": "土耳其", "ie": "爱尔兰", "ca": "加拿大",
    "mx": "墨西哥", "br": "巴西", "au": "澳大利亚", "jp": "日本", "ae": "阿联酋",
    "sg": "新加坡",
}

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")


def normalize_site(raw) -> str:
    """站点归一：支持中文名 / 英文代码 / "英国UK" 这类混写。"""
    s = (raw or "").strip()
    if not s:
        return "美国"
    for name in list(CHECK_DOMAIN.keys()) + list(EU_SITES):
        if name in s:
            return name
    low = s.lower()
    if low in SITE_ALIASES:
        return SITE_ALIASES[low]
    return s


def check_site_of(site: str) -> str:
    site = normalize_site(site)
    return "德国" if site in EU_SITES else site


# ==================== 页面探测 JS ====================

DETECT_JS = r"""
() => {
  const html = document.documentElement.outerHTML;
  const title = document.title || '';
  const low = html.toLowerCase();
  const out = {
    title: title.slice(0, 100),
    htmlLen: html.length,
    isCaptcha: title.includes('Robot Check') || low.includes('validatecaptcha'),
    captchaInput: !!document.querySelector('input[name="captchacharacters"]'),
    isNotFound: /page not found|looking for something|404 -/.test(title.toLowerCase()),
    totalVideoCount: null,
    hasVideoUrl: low.includes('videourl') || low.includes('vse-vms-transcoding-artifact'),
    hasVideoTag: document.querySelectorAll('video').length > 0,
    imgCount: 0,
    imgSample: [],
    aplusPresent: false,
    aplusInHtml: /aplus-module|cel_widget_id="?aplus|id="aplus"/.test(html),
    aplusModules: 0
  };
  const m = html.match(/"totalVideoCount"\s*:\s*(\d+)/);
  if (m) out.totalVideoCount = parseInt(m[1], 10);

  // 图片：主图 + 缩略图 + colorImages JSON，按图片ID去重
  const ids = [];
  const pushUrl = (u) => {
    if (!u) return;
    const mm = String(u).match(/\/images\/I\/([^./?]+)\./);
    if (mm && !ids.includes(mm[1])) ids.push(mm[1]);
  };
  const land = document.querySelector('#landingImage');
  if (land) {
    pushUrl(land.getAttribute('data-old-hires'));
    pushUrl(land.getAttribute('src'));
    const dyn = land.getAttribute('data-a-dynamic-image');
    if (dyn) { try { Object.keys(JSON.parse(dyn)).forEach(pushUrl); } catch (e) {} }
  }
  document.querySelectorAll('#altImages img, #imageBlock img').forEach(img => {
    pushUrl(img.getAttribute('src'));
    pushUrl(img.getAttribute('data-old-hires'));
  });
  const color = html.match(/'colorImages'[\s\S]{0,40000}?\]\]/);
  if (color) {
    (color[0].match(/https?:[^"']+?\.(?:jpg|png|jpeg)/g) || []).forEach(pushUrl);
  }
  out.imgCount = ids.length;
  out.imgSample = ids.slice(0, 6).map(id => 'https://m.media-amazon.com/images/I/' + id + '._AC_SL500_.jpg');

  const aplusEl = document.querySelector('#aplus, .aplus-v2, [cel_widget_id*="aplus"]');
  out.aplusPresent = !!aplusEl;
  out.aplusModules = document.querySelectorAll('.aplus-module').length;
  return out;
}
"""


def judge(info):
    """把页面探测结果归一为检测结果字段。"""
    if info.get("isCaptcha"):
        return {"status": "blocked", "has_video": 0, "image_count": 0, "has_aplus": 0,
                "aplus_modules": 0, "detail": "触发亚马逊验证码"}
    if info.get("isNotFound"):
        return {"status": "not_found", "has_video": 0, "image_count": 0, "has_aplus": 0,
                "aplus_modules": 0, "detail": "详情页不存在"}
    if info.get("htmlLen", 0) < 40000:
        return {"status": "error", "has_video": 0, "image_count": 0, "has_aplus": 0,
                "aplus_modules": 0, "detail": f"页面过小({info.get('htmlLen')})"}
    tvc = info.get("totalVideoCount")
    has_video = bool(tvc and tvc > 0) or bool(info.get("hasVideoUrl")) or bool(info.get("hasVideoTag"))
    has_aplus = bool(info.get("aplusPresent")) or bool(info.get("aplusInHtml")) or int(info.get("aplusModules") or 0) > 0
    return {
        "status": "ok",
        "has_video": 1 if has_video else 0,
        "image_count": int(info.get("imgCount") or 0),
        "has_aplus": 1 if has_aplus else 0,
        "aplus_modules": int(info.get("aplusModules") or 0),
        "detail": "",
    }


# ==================== 目标构建 ====================

def _parse_store_ids(raw):
    """platform_products.store_id 兼容解析：JSON 数组 / 单个数字 / 数字字符串"""
    if not raw:
        return []
    try:
        if isinstance(raw, (int, float)):
            return [int(raw)]
        if isinstance(raw, str):
            s = raw.strip()
            if not s:
                return []
            try:
                parsed = json.loads(s)
                if isinstance(parsed, (int, float)):
                    return [int(parsed)]
                if isinstance(parsed, list):
                    return [int(x) for x in parsed if x is not None]
            except Exception:
                return [int(s)]
        if isinstance(raw, (list, tuple)):
            return [int(x) for x in raw if x is not None]
    except Exception:
        return []
    return []


def build_db_targets(tenant_id: int):
    """从数据库构建目标：在售产品 + Amazon 在售已绑 ASIN，按 (check_site, asin) 去重。"""
    from sqlalchemy import text
    from database.database import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(text("""
            SELECT pp.asin, pp.store_id, pp.product_id, p.product_code
            FROM platform_products pp
            JOIN products p ON p.id = pp.product_id AND p.deleted_at IS NULL AND p.status = 'active'
            WHERE pp.tenant_id = :tid AND pp.deleted_at IS NULL
              AND LOWER(pp.platform) = 'amazon' AND pp.status = 'on_sale'
              AND pp.asin IS NOT NULL AND pp.asin <> ''
        """), {"tid": tenant_id}).fetchall()
        store_ids = sorted({sid for r in rows for sid in _parse_store_ids(r[1])})
        store_site = {}
        if store_ids:
            ph = ",".join(f":s{i}" for i in range(len(store_ids)))
            srows = db.execute(text(
                f"SELECT id, site FROM stores WHERE id IN ({ph}) AND deleted_at IS NULL"
            ), {f"s{i}": v for i, v in enumerate(store_ids)}).fetchall()
            store_site = {r[0]: (r[1] or "") for r in srows}
    finally:
        db.close()

    seen = {}
    for asin, store_id, product_id, product_code in rows:
        asin = (asin or "").strip().upper()
        if not ASIN_RE.match(asin):
            continue
        for sid in (_parse_store_ids(store_id) or [None]):
            site = normalize_site(store_site.get(sid, "")) if sid is not None else "美国"
            cs = check_site_of(site)
            key = (cs, asin)
            if key not in seen:
                seen[key] = {"asin": asin, "site": site, "check_site": cs,
                             "product_id": product_id, "product_code": product_code}
    return list(seen.values())


def build_file_targets(path: str):
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    out = {}
    for item in raw or []:
        asin = str(item.get("asin") or "").strip().upper()
        if not ASIN_RE.match(asin):
            continue
        site = normalize_site(item.get("site"))
        cs = check_site_of(site)
        out[(cs, asin)] = {"asin": asin, "site": site, "check_site": cs,
                           "product_id": item.get("product_id")}
    return list(out.values())


# ==================== 抓取（worker 进程） ====================

def scan_one(page, target, check_domain):
    """抓取单个 ASIN 页面并返回判定结果。"""
    url = f"https://www.{check_domain}/dp/{target['asin']}"
    page.goto(url, timeout=25000, wait_until="domcontentloaded")
    page.wait_for_timeout(1200)
    info = page.evaluate(DETECT_JS)

    # 点击型验证墙：自动点 Continue shopping 后回到商品页
    wall = 0
    while info.get("isCaptcha") and not info.get("captchaInput") and wall < 2:
        try:
            page.click('button[alt="Continue shopping"]', timeout=5000)
            page.wait_for_load_state("domcontentloaded", timeout=20000)
            page.wait_for_timeout(1200)
            page.goto(url, timeout=25000, wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            info = page.evaluate(DETECT_JS)
        except Exception:
            break
        wall += 1
    return judge(info)


def _insert_results(rows):
    """批量写入检测结果并刷新批次进度（按 product_id 补齐产品编码）。"""
    if not rows:
        return
    from sqlalchemy import text
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        # 回填 product_code：worker 目标可能缺编码（手动勾选/Excel 场景）
        pids = sorted({r["product_id"] for r in rows if r.get("product_id")})
        if pids:
            ph = ",".join(f":p{i}" for i in range(len(pids)))
            srows = db.execute(text(
                f"SELECT id, product_code FROM products WHERE id IN ({ph})"
            ), {f"p{i}": v for i, v in enumerate(pids)}).fetchall()
            cmap = {r[0]: r[1] for r in srows}
            for r in rows:
                if not r.get("product_code"):
                    r["product_code"] = cmap.get(r.get("product_id"))
        db.execute(text("""
            INSERT INTO media_check_results
                (run_id, tenant_id, product_id, product_code, check_site, site, asin,
                 status, has_video, image_count, has_aplus, aplus_modules, detail, checked_at)
            VALUES
                (:run_id, :tenant_id, :product_id, :product_code, :check_site, :site, :asin,
                 :status, :has_video, :image_count, :has_aplus, :aplus_modules, :detail, :checked_at)
        """), rows)
        run_id = rows[0]["run_id"]
        db.execute(text("""
            UPDATE media_check_runs
            SET scanned = (SELECT COUNT(*) FROM media_check_results WHERE run_id = :rid)
            WHERE id = :rid
        """), {"rid": run_id})
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"[写入失败] {type(e).__name__}: {e}", flush=True)
    finally:
        db.close()


def _chromium_executable():
    """返回可用的 Chromium 可执行文件路径。

    优先使用环境变量指定；否则自动探测 Playwright 缓存目录：
    优先完整版 chromium（新版 Playwright headless=True 默认找 headless shell，
    若只装了完整 chromium 也能通过 executable_path 正常跑无头模式），
    再回退 chromium_headless_shell。
    """
    env_exe = (os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or "").strip()
    if env_exe and os.path.exists(env_exe):
        return env_exe
    roots = [
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or "",
        _LOCAL_BROWSERS,
        os.path.expanduser("~/.cache/ms-playwright"),
    ]
    patterns = [
        "chromium-*/chrome-linux*/chrome",
        "chromium-*/chrome-linux/chrome",
        "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
    ]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for pat in patterns:
            hits = sorted(glob.glob(os.path.join(root, pat)), reverse=True)
            if hits:
                return hits[0]
    return None


def worker_main(args):
    run_id, tenant_id, chunk, shard_dir, worker_no = args

    # 后端进程常以 www 等非 root 用户运行但继承了 HOME=/root，Chromium 的
    # crashpad/配置目录无法访问 /root 会直接 SIGTRAP 退出；这里给每个 worker
    # 指定独立可写的 HOME/XDG 目录（由当前进程用户创建，避免权限问题）。
    worker_home = os.path.join(shard_dir, f"home_{run_id}_{worker_no}")
    os.makedirs(os.path.join(worker_home, ".config"), exist_ok=True)
    os.makedirs(os.path.join(worker_home, ".cache"), exist_ok=True)
    os.environ["HOME"] = worker_home
    os.environ["XDG_CONFIG_HOME"] = os.path.join(worker_home, ".config")
    os.environ["XDG_CACHE_HOME"] = os.path.join(worker_home, ".cache")

    from playwright.sync_api import sync_playwright

    profile_dir = os.path.join(shard_dir, f"profile_{run_id}_{worker_no}")
    os.makedirs(profile_dir, exist_ok=True)
    batch = []
    done = 0

    with sync_playwright() as p:
        launch_kwargs = {
            "headless": True,
            "viewport": {"width": 1366, "height": 900},
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        exe = _chromium_executable()
        if exe:
            launch_kwargs["executable_path"] = exe
        ctx = p.chromium.launch_persistent_context(profile_dir, **launch_kwargs)
        ctx.route("**/*", lambda route: route.abort()
                  if route.request.resource_type in ("image", "media", "font", "stylesheet")
                  else route.continue_())
        try:
            for t in chunk:
                domain = CHECK_DOMAIN.get(t["check_site"], "amazon.com")
                try:
                    page = ctx.new_page()
                except Exception as e:
                    # 浏览器已被外部关闭（如启动时清理孤儿进程）→ 停止本 worker，剩余由断点续跑兜底
                    print(f"[run {run_id}] worker{worker_no} 浏览器已关闭，停止本分片：{type(e).__name__}", flush=True)
                    break
                try:
                    res = scan_one(page, t, domain)
                except Exception as e:
                    res = {"status": "error", "has_video": 0, "image_count": 0, "has_aplus": 0,
                           "aplus_modules": 0, "detail": f"{type(e).__name__}: {str(e)[:150]}"}
                finally:
                    try:
                        page.close()
                    except Exception:
                        pass
                batch.append({
                    "run_id": run_id, "tenant_id": tenant_id,
                    "product_id": t.get("product_id"), "product_code": t.get("product_code"),
                    "check_site": t["check_site"], "site": t["site"], "asin": t["asin"],
                    "status": res["status"], "has_video": res["has_video"],
                    "image_count": res["image_count"], "has_aplus": res["has_aplus"],
                    "aplus_modules": res["aplus_modules"], "detail": res["detail"],
                    "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
                done += 1
                if len(batch) >= 50:
                    _insert_results(batch)
                    batch = []
                if done % 20 == 0:
                    print(f"[run {run_id}] worker{worker_no} 已检测 {done}/{len(chunk)}", flush=True)
                time.sleep(0.5 + random.random() * 0.8)
            _insert_results(batch)
        finally:
            try:
                ctx.close()
            except Exception:
                pass
    return done


def run_scan(tenant_id: int, run_id: int, targets, workers: int):
    import multiprocessing as mp

    os.makedirs(CACHE_DIR, exist_ok=True)
    # 断点续跑：跳过本批次已检测的 (check_site, asin)
    from sqlalchemy import text
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        done_rows = db.execute(text("""
            SELECT check_site, asin FROM media_check_results WHERE run_id = :rid
        """), {"rid": run_id}).fetchall()
        done_keys = {(r[0], r[1]) for r in done_rows}
        pending = [t for t in targets if (t["check_site"], t["asin"]) not in done_keys]
        db.execute(text("""
            UPDATE media_check_runs SET total_targets = :n, status = 'running',
                   started_at = COALESCE(started_at, NOW()) WHERE id = :rid
        """), {"n": len(targets), "rid": run_id})
        db.commit()
    finally:
        db.close()

    print(f"[run {run_id}] 目标 {len(targets)}，已检测 {len(targets) - len(pending)}，"
          f"本轮待检测 {len(pending)}，并发 {workers}", flush=True)
    if not pending:
        _finish_run(run_id)
        return

    workers = max(1, min(workers, len(pending)))
    chunks = [list(pending[i::workers]) for i in range(workers)]
    args_list = [(run_id, tenant_id, c, CACHE_DIR, i) for i, c in enumerate(chunks)]
    with mp.Pool(workers) as pool:
        pool.map(worker_main, args_list)
    _finish_run(run_id)


def _finish_run(run_id):
    from sqlalchemy import text
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        db.execute(text("""
            UPDATE media_check_runs
            SET status = 'finished', finished_at = NOW(),
                scanned = (SELECT COUNT(*) FROM media_check_results WHERE run_id = :rid)
            WHERE id = :rid
        """), {"rid": run_id})
        db.commit()
        print(f"[run {run_id}] 检测完成", flush=True)
        _cleanup_old_runs(db)
    finally:
        db.close()


def _cleanup_old_runs(db):
    """分级保留批次（running 状态不清理，避免影响断点续跑）：
    - 整批检测（定时/全量/文件/导入）：保留最近 5 个；
    - 增量补测（单条/勾选行）：保留最近 20 个，避免频繁单条检测把大批次挤掉。
    """
    from sqlalchemy import text
    try:
        keep_batch = ("SELECT id FROM (SELECT id FROM media_check_runs "
                      "WHERE trigger_type IN ('scheduled','manual_all','manual_file','import') "
                      "ORDER BY id DESC LIMIT 5) t")
        keep_incr = ("SELECT id FROM (SELECT id FROM media_check_runs "
                     "WHERE trigger_type IN ('manual_single','manual_selected') "
                     "ORDER BY id DESC LIMIT 20) t")
        db.execute(text(f"""
            DELETE r FROM media_check_results r
            JOIN media_check_runs c ON c.id = r.run_id
            WHERE c.status IN ('finished', 'failed')
              AND c.trigger_type <> 'manual_patch'
              AND c.id NOT IN ({keep_batch}) AND c.id NOT IN ({keep_incr})
        """))
        db.execute(text(f"""
            DELETE FROM media_check_runs
            WHERE status IN ('finished', 'failed')
              AND trigger_type <> 'manual_patch'
              AND id NOT IN ({keep_batch}) AND id NOT IN ({keep_incr})
        """))
        db.commit()
        print("[清理] 已清理旧批次（整批保留5个 / 增量保留20个，补测批次不清理）", flush=True)
    except Exception as e:
        db.rollback()
        print(f"[清理失败] {type(e).__name__}: {e}", flush=True)


def _mark_failed(run_id, error):
    from sqlalchemy import text
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        db.execute(text("""
            UPDATE media_check_runs SET status = 'failed', finished_at = NOW(),
                   summary = :summary WHERE id = :rid
        """), {"rid": run_id, "summary": json.dumps({"error": str(error)[:800]}, ensure_ascii=False)})
        db.commit()
    except Exception:
        pass
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("--tenant", type=int, default=1)
    p_run.add_argument("--run-id", type=int, required=True)
    p_run.add_argument("--targets", default="")
    p_run.add_argument("--limit", type=int, default=0)
    p_run.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    # 独立进程：加载后端环境与配置
    backend_dir = os.path.join(OUT_DIR, "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)

    try:
        import playwright  # noqa: F401
    except ImportError:
        _mark_failed(args.run_id, "未安装 playwright，请在服务器执行 pip install playwright && playwright install chromium")
        print("未安装 playwright", flush=True)
        sys.exit(2)

    targets = (build_file_targets(args.targets) if args.targets
               else build_db_targets(args.tenant))
    if args.limit:
        targets = targets[:args.limit]
    if not targets:
        _mark_failed(args.run_id, "没有可检测的目标（ASIN+站点）")
        return
    try:
        run_scan(args.tenant, args.run_id, targets, args.workers)
    except Exception as e:
        _mark_failed(args.run_id, f"{type(e).__name__}: {e}")
        raise


if __name__ == "__main__":
    main()
