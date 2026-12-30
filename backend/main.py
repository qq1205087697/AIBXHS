import sys
import os
import io
import time
import logging
import logging.handlers
import platform

# ========== Windows 控制台 UTF-8 编码修复 ==========
if "pytest" not in sys.modules:
    if platform.system() == 'Windows':
        os.environ.setdefault('PYTHONIOENCODING', 'utf-8')
        # 设置控制台代码页为 UTF-8
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
        # 重建 stdout/stderr 为 UTF-8
        if hasattr(sys.stdout, 'buffer'):
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        if hasattr(sys.stderr, 'buffer'):
            sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    else:
        if hasattr(sys.stdout, 'buffer'):
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
        if hasattr(sys.stderr, 'buffer'):
            sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

# 配置日志 - 使用 UTF-8 编码的文件 handler 避免控制台乱码
log_formatter = logging.Formatter(
    fmt='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

# 控制台 handler
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(log_formatter)
console_handler.setLevel(logging.INFO)

# 文件 handler（P0 §10.3 运行可追溯）：控制台管道不可达时（Hidden 窗口/沙箱 shell 启动），
# 日志仍可从 backend/logs/backend.log 追溯。5MB 轮转 × 3 份，防长期运行撑爆磁盘。
_log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
os.makedirs(_log_dir, exist_ok=True)
file_handler = logging.handlers.RotatingFileHandler(
    os.path.join(_log_dir, "backend.log"),
    maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8",
)
file_handler.setFormatter(log_formatter)
file_handler.setLevel(logging.INFO)

# 根日志配置
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
root_logger.handlers.clear()
root_logger.addHandler(console_handler)
root_logger.addHandler(file_handler)

logger = logging.getLogger(__name__)

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
import os

from routers import inventory, reviews, dashboard, chat, auth, restock, departments, notifications, stores, products, tenants, store_groups, inbound, outbound, purchase, inventory_batch, operation_logs, permissions, warehouses, stock_transfer, local_inventory, business_settings, store_mapping, emails, inventory_count, product_bindings, ads, ad_rules, ad_suggestions, ad_execution_logs, replenishment, shipments, data_warnings, product_sales, threshold_settings, product_page_info, suppliers, supplier_documents, upload, product_selection, product_selection_favorites, product_aging, product_buybox, product_shipment_notice, group_messages, group_permissions, memos, base_table, ai_creation, product_development, video_bindings, ai_image, tags, tasks, currency_rate, finance, media_requests, grade, media_check, scheduler_settings, admin_robot, oa, oa_ext, notify_bot, performance, leave_extra, staff_extra, module_perms, image_workbench, ai_studio, forbidden_words, listing_generation
from routers import ai_image_provider_config
from routers import oa_approval, oa_outing
from routers import team_building
from routers import dinner_party
from routers import ai_studio_settings
from config import get_settings

settings = get_settings()

app = FastAPI(
    title="宝鑫华盛AI助手",
    description="跨境电商AI运营平台后端API",
    version="1.0.0"
)

# 配置CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # 滑动续期：后端在 token 临近过期时通过该响应头下发新 token，
    # 跨域场景下必须显式暴露，前端 axios 才读得到
    expose_headers=["X-Renewed-Token"],
)

# 注册路由
app.include_router(inventory.router, prefix="/api")
app.include_router(reviews.router, prefix="/api")
app.include_router(dashboard.router, prefix="/api")
app.include_router(restock.router, prefix="/api")
app.include_router(tags.router, prefix="/api")
app.include_router(chat.router)
app.include_router(auth.router)
app.include_router(departments.router)
app.include_router(notifications.router)
app.include_router(stores.router)
app.include_router(store_groups.router)
app.include_router(products.router)
app.include_router(tenants.router)
# 收藏夹子路由必须在选品主路由之前注册，避免 /{selection_id} 吞掉 /favorites 路径
app.include_router(product_selection_favorites.router)
app.include_router(product_selection.router)
app.include_router(emails.router, prefix="/api")
app.include_router(data_warnings.router, prefix="/api")
app.include_router(product_sales.router, prefix="/api")
app.include_router(grade.router, prefix="/api")
app.include_router(threshold_settings.router, prefix="/api")
app.include_router(currency_rate.router, prefix="/api")
app.include_router(local_inventory.router, prefix="/api")
app.include_router(business_settings.router)
app.include_router(store_mapping.router, prefix="/api")
app.include_router(inbound.router)
app.include_router(outbound.router)
app.include_router(purchase.router)
app.include_router(inventory_batch.router)
app.include_router(operation_logs.router)
app.include_router(permissions.router)
app.include_router(admin_robot.router, prefix="/api")
app.include_router(oa.router, prefix="/api")
app.include_router(oa_ext.router, prefix="/api")
app.include_router(oa_approval.router)
app.include_router(oa_outing.router)
# OA 短信转发器表结构幂等迁移（导入全部模型后再执行一次，确保建表成功）
from routers.oa import ensure_sms_schema as _ensure_sms_schema  # noqa: E402
_ensure_sms_schema()
from routers.oa import ensure_meeting_schema as _ensure_meeting_schema  # noqa: E402
_ensure_meeting_schema()
from routers.oa import ensure_guest_schema as _ensure_guest_schema  # noqa: E402
_ensure_guest_schema()
from routers.oa import ensure_supply_schema as _ensure_supply_schema  # noqa: E402
_ensure_supply_schema()
from routers.oa import ensure_admin_docs_schema as _ensure_admin_docs_schema  # noqa: E402
_ensure_admin_docs_schema()  # 幂等：oa_admin_docs + oa_admin_doc_categories
app.include_router(notify_bot.router, prefix="/api")
app.include_router(performance.router, prefix="/api")
app.include_router(leave_extra.router, prefix="/api")
app.include_router(staff_extra.router, prefix="/api")
app.include_router(module_perms.router, prefix="/api")
app.include_router(team_building.router, prefix="/api")
app.include_router(dinner_party.router, prefix="/api")
app.include_router(stock_transfer.router)
app.include_router(warehouses.router)
app.include_router(product_page_info.router)

app.include_router(inventory_count.router)

app.include_router(product_bindings.router)
app.include_router(replenishment.router)
app.include_router(shipments.router)
app.include_router(suppliers.router)
app.include_router(supplier_documents.router)
app.include_router(upload.router)
app.include_router(ai_creation.router)
app.include_router(video_bindings.router)
app.include_router(ai_image.router)
app.include_router(media_requests.router)
app.include_router(media_check.router)
app.include_router(scheduler_settings.router)
app.include_router(base_table.router)
# 图片工作台（独立子应用）的两条代理路由，路径自带前缀，不加 /api
app.include_router(image_workbench.router)
app.include_router(ai_studio.router)
# 代理端点单独挂载：Authorization 被上游占位 Key 占用，身份走 X-ERP-Token，
# 权限校验在函数内手动执行（见 routers/ai_studio.py 的 _require_workbench_permission）
app.include_router(ai_studio.proxy_router)
# 企业统一 AI 配置中心（P0）：管理员独占读写，普通用户只能读 entry/capabilities
app.include_router(ai_image_provider_config.router)
# 图片工作台「设置」服务端持久化（租户级、版本化）
app.include_router(ai_studio_settings.router)

app.include_router(ads.router, prefix="/api")
app.include_router(ad_rules.router, prefix="/api")
app.include_router(ad_suggestions.router, prefix="/api")
app.include_router(ad_execution_logs.router, prefix="/api")
app.include_router(product_aging.router, prefix="/api")
app.include_router(product_buybox.router, prefix="/api")
app.include_router(product_shipment_notice.router, prefix="/api")
app.include_router(group_messages.router, prefix="/api")
app.include_router(group_permissions.router)
app.include_router(memos.router, prefix="/api")
app.include_router(tasks.router, prefix="/api")
app.include_router(product_development.router, prefix="/api")
app.include_router(finance.router, prefix="/api")
app.include_router(forbidden_words.router, prefix="/api")
app.include_router(listing_generation.router, prefix="/api")

@app.get("/api/health")
async def health_check():
    return {
        "status": "ok",
        "message": "宝鑫华盛AI助手服务运行正常",
        "version": "1.0.0"
    }


@app.get("/api/system/frontend-version")
async def frontend_version():
    """前端版本指纹（index.html 的 mtime+size）。

    前端 VersionWatchdog 每 60s 轮询；发布新构建后指纹变化 → 页面自动刷新，
    避免长驻 SPA 一直跑旧 bundle（2026-12-07 等级列不更新的真实原因）。
    """
    idx = os.path.join(static_dir, "index.html")
    try:
        st = os.stat(idx)
        ver = f"{st.st_mtime_ns:x}-{st.st_size:x}"
    except OSError:
        ver = "0"
    return {"version": ver}

@app.get("/api/test-push-notifications")
async def test_push_notifications():
    """手动触发差评通知推送测试"""
    try:
        from services.scheduler import push_daily_review_notifications_job
        logger.info("手动触发差评通知推送测试...")
        push_daily_review_notifications_job()
        return {
            "success": True,
            "message": "测试推送已执行，请查看后端控制台日志"
        }
    except Exception as e:
        logger.error(f"测试推送失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {
            "success": False,
            "message": f"测试推送失败: {str(e)}"
        }

@app.get("/api/clear-today-notifications")
async def clear_today_notifications():
    """清除今日所有差评通知（用于测试）"""
    from database.database import SessionLocal
    from sqlalchemy import text
    from datetime import date
    
    try:
        today = date.today().isoformat()
        db = SessionLocal()
        result = db.execute(text("""
            DELETE FROM notifications 
            WHERE type = 'warning' 
              AND title LIKE '%未处理差评提醒%'
              AND DATE(created_at) = :today
        """), {"today": today})
        deleted_count = result.rowcount
        db.commit()
        db.close()
        
        logger.info(f"清除了今天 {deleted_count} 条差评通知")
        return {
            "success": True,
            "message": f"已清除今天 {deleted_count} 条差评通知"
        }
    except Exception as e:
        logger.error(f"清除通知失败: {e}")
        return {
            "success": False,
            "message": f"清除通知失败: {str(e)}"
        }

@app.on_event("startup")
async def startup_event():
    """应用启动事件"""
    logger.info("宝鑫华盛AI助手后端服务启动中...")
    try:
        from config import get_settings
        if not get_settings().H3_BASE_URL:
            logger.warning(
                "H3_BASE_URL 未配置（为空），AI视频/高清处理的 ComfyUI 任务将无法执行或查询，"
                "请检查 backend/.env 的 H3_BASE_URL/H3_AUTH_USER/H3_AUTH_PASSWORD 配置"
            )
    except Exception:
        pass
    try:
        from database.database import init_db
        init_db()
        logger.info("数据库初始化完成")
    except Exception as e:
        logger.error(f"数据库初始化失败: {e}")
        logger.info("使用现有数据库表结构")
    
    try:
        from config import get_settings
        if not get_settings().ENABLE_SCHEDULER:
            logger.info("ENABLE_SCHEDULER=false，本实例跳过定时任务调度器（默认关闭，正式环境需在 .env 设 true）")
        else:
            from services.scheduler import init_scheduler
            init_scheduler()
            logger.info("定时任务调度器已启动")
    except Exception as e:
        logger.error(f"定时任务调度器启动失败: {e}")

    try:
        from services.h3_video_service import (
            resume_pending_tasks,
            start_worker_scanner as start_video_scanner,
        )
        resumed = resume_pending_tasks()
        if resumed is None:
            logger.error("H3 视频未完成任务恢复已跳过（H3_BASE_URL 未配置）")
        else:
            logger.info(f"H3 视频未完成任务已恢复监听（{resumed} 条）")
        start_video_scanner()
    except Exception as e:
        logger.error(f"H3 视频任务恢复失败: {e}")

    try:
        from services.media_gap_service import resume_interrupted_runs
        from config import get_settings as _gs
        r = resume_interrupted_runs(getattr(_gs(), "OVERSEAS_SYNC_TENANT_ID", 1) or 1)
        if r["resumed"]:
            logger.info(f"媒体检测中断批次已恢复续跑（run {r['resumed']}）")
    except Exception as e:
        logger.error(f"媒体检测批次恢复失败: {e}")

    try:
        from services.upscale_service import (
            resume_pending_tasks as resume_upscale_tasks,
            start_worker_scanner as start_upscale_scanner,
        )
        resumed_upscale = resume_upscale_tasks()
        if resumed_upscale is None:
            logger.error("超分未完成任务恢复已跳过（H3_BASE_URL 未配置）")
        else:
            logger.info(f"超分未完成任务已恢复监听（{resumed_upscale} 条）")
        start_upscale_scanner()
    except Exception as e:
        logger.error(f"超分任务恢复失败: {e}")

    # 美工图片 TOS 自动迁移任务已于 2026-10-23 移除（存量迁移已完成）
    try:
        from services.ai_image_service import resume_pending_tasks as resume_image_tasks
        resume_image_tasks()
        logger.info("AI 生图未完成任务已恢复监听")
    except Exception as e:
        logger.error(f"AI 生图任务恢复失败: {e}")

@app.on_event("shutdown")
async def shutdown_event():
    """应用关闭事件"""
    try:
        from services.scheduler import scheduler
        if scheduler.running:
            scheduler.shutdown(wait=False)
            logger.info("定时任务调度器已停止")
    except Exception as e:
        logger.warning(f"停止定时任务调度器失败: {e}")
    logger.info("服务已关闭")

static_dir = os.path.join(os.path.dirname(__file__), "static")

# SPA 不需要缓存的入口文件
_NO_CACHE_EXTS = {".html", ".htm"}

# 静态资源扩展名：未命中时返回 404，不回退 index.html（见下方 SPA fallback 注释）
_STATIC_EXTS = {
    ".js", ".mjs", ".cjs", ".css", ".map",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".bmp",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp4", ".webm", ".mp3", ".wav",
    ".json", ".txt", ".xml", ".pdf",
}

@app.middleware("http")
async def serve_static_middleware(request: Request, call_next):
    path = request.url.path

    # 图片工作台已并入 ERP 前端（原生页面，路由 /image-workbench 由 ERP 的 SPA 渲染），
    # 这里**不能**再返回任何子应用入口，否则会劫持 ERP 路由、把整页顶掉。
    # 旧子应用产物 backend/static/image-workbench/ 已随本次改动删除。
    # 注意：nginx 侧也不能再有 location ^~ /image-workbench/ 的反代，否则同样会绕过 SPA。

    # /openapi.json 必须放行：它是 Swagger/ReDoc 的数据源。若交给下方静态
    # 处理逻辑，文件不存在会命中 SPA fallback 返回 index.html（HTML），
    # Swagger UI 解析失败并报 “does not specify a valid version field”。
    if path.startswith(("/api/", "/image-proxy/", "/api-proxy/", "/docs", "/redoc", "/openapi.json")):
        return await call_next(request)
    
    file_path = os.path.join(static_dir, path.lstrip("/"))
    
    if os.path.isfile(file_path):
        # 判断是否带 hash（Vite 输出文件名都带 hash，如 index-abc123.js）
        is_hashed = "-" in os.path.basename(path) and os.path.splitext(path)[1] in (".js", ".css", ".png", ".jpg", ".svg", ".woff2", ".woff", ".ttf")
        ext = os.path.splitext(path)[1].lower()

        if ext in _NO_CACHE_EXTS:
            # index.html / SPA 入口：每次都拉最新
            response = FileResponse(file_path)
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
            return response
        elif is_hashed:
            # 带 hash 的产物：内容不变 URL 不变，缓存 1 年
            response = FileResponse(file_path)
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return response
        else:
            return FileResponse(file_path)
    
    index_path = os.path.join(static_dir, "index.html")

    # 静态资源未命中必须返回 404，绝不能回退 index.html：
    # 浏览器对 <script type="module"> 强制校验 MIME，拿到 HTML 会报
    # "Failed to load module script ... MIME type of text/html" 并整页白屏
    # （典型场景：浏览器缓存了旧 index.html，引用了已删除的旧 hash 产物）。
    ext = os.path.splitext(path)[1].lower()
    if path.startswith("/assets/") or ext in _STATIC_EXTS:
        return JSONResponse(
            {"detail": "Not Found", "path": path},
            status_code=404,
            headers={"Cache-Control": "no-store"},
        )

    if os.path.isfile(index_path):
        # SPA fallback 也强制 no-cache
        response = FileResponse(index_path)
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response
    
    return await call_next(request)

# 请求日志中间件：为每个 API 请求记录发起用户（从 JWT 解码，不查数据库）
@app.middleware("http")
async def access_log_middleware(request: Request, call_next):
    path = request.url.path
    # 健康检查、前端版本轮询、铃铛未读数轮询与同步任务进度轮询不记录，避免日志刷屏
    if path in ("/api/health", "/api/system/frontend-version", "/api/notifications/unread-count") or path.endswith("/status") and (
        path.startswith("/api/products/sync-platform-info/")
        or path.startswith("/api/products/sync-product-images")
    ):
        return await call_next(request)

    user_desc = "匿名"
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        try:
            from jose import jwt
            payload = jwt.decode(auth[7:].strip(), settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
            user_desc = f"用户 {payload.get('sub') or payload.get('uid')}(ID:{payload.get('uid')})"
        except Exception:
            user_desc = "无效token"

    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        elapsed = (time.perf_counter() - start) * 1000
        logger.error(f"{user_desc} {request.method} {path} 500 - {elapsed:.0f}ms")
        raise
    elapsed = (time.perf_counter() - start) * 1000
    logger.info(f"{user_desc} {request.method} {path} {response.status_code} - {elapsed:.0f}ms")
    return response

if __name__ == "__main__":
    import uvicorn
    from config import get_settings
    settings = get_settings()
    
    # 强制单进程模式（项目约定）：多 worker 会并发执行建表/列补丁、定时任务×N 重复运行、
    # 视频任务 resume 竞态（同一成片被多进程重复上传 TOS）、日志成对出现等问题
    workers = 1
    
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=settings.PORT,
        reload=False,
        log_level="info",
        access_log=False,
        workers=workers,
        limit_concurrency=1000,
        timeout_keep_alive=5
    )
