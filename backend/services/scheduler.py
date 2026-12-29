from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from datetime import datetime, timedelta
import logging
import threading
import time

logger = logging.getLogger(__name__)

scheduler = BackgroundScheduler()

def acquire_distributed_lock(db, lock_key: str, timeout_minutes: int = 30) -> bool:
    """获取分布式锁，防止多进程同时执行
    返回 True 表示成功获取锁，可以执行任务
    """
    from sqlalchemy import text
    
    try:
        # 先检查锁表是否存在，不存在直接返回 True（允许执行）
        check_table_sql = text("SHOW TABLES LIKE 'scheduler_locks'")
        table_exists = db.execute(check_table_sql).fetchone() is not None
        if not table_exists:
            logger.warning(f"scheduler_locks 表不存在，不使用锁: {lock_key}")
            return True
        
        # 尝试获取锁：插入记录（过期时间统一用数据库 NOW() 计算，避免应用与数据库时区不一致）
        insert_sql = text("""
            INSERT INTO scheduler_locks (lock_key, acquired_at, expires_at, is_active)
            VALUES (:key, NOW(), DATE_ADD(NOW(), INTERVAL :minutes MINUTE), TRUE)
            ON DUPLICATE KEY UPDATE
                acquired_at = IF(is_active = FALSE OR expires_at < NOW(), NOW(), acquired_at),
                expires_at = IF(is_active = FALSE OR expires_at < NOW(),
                                DATE_ADD(NOW(), INTERVAL :minutes MINUTE), expires_at),
                is_active = IF(is_active = FALSE OR expires_at < NOW(), TRUE, is_active)
        """)
        result = db.execute(insert_sql, {"key": lock_key, "minutes": timeout_minutes})
        
        # 检查是否真的获取到了锁（影响行数 > 0 说明是第一个）
        if result.rowcount > 0:
            db.commit()
            logger.info(f"✅ 成功获取分布式锁: {lock_key}")
            return True
        
        # 如果没有插入行，检查是否是锁已过期被我们自动续期了
        check_sql = text("""
            SELECT 1 FROM scheduler_locks
            WHERE lock_key = :key
              AND is_active = TRUE
              AND expires_at > NOW()
        """)
        check_result = db.execute(check_sql, {"key": lock_key}).fetchone()
        if not check_result:
            # 锁已过期，我们更新锁
            update_sql = text("""
                UPDATE scheduler_locks
                SET is_active = TRUE,
                    acquired_at = NOW(),
                    expires_at = DATE_ADD(NOW(), INTERVAL :minutes MINUTE)
                WHERE lock_key = :key
            """)
            db.execute(update_sql, {"key": lock_key, "minutes": timeout_minutes})
            db.commit()
            logger.info(f"🔄 锁已过期，重新获取: {lock_key}")
            return True
        
        db.commit()
        logger.info(f"🔒 其他进程正在执行该任务，跳过: {lock_key}")
        return False
        
    except Exception as e:
        db.rollback()
        logger.error(f"获取分布式锁失败: {e}")
        # 出错时允许执行任务（不阻塞）
        return True


def release_distributed_lock(db, lock_key: str):
    """释放分布式锁"""
    from sqlalchemy import text
    try:
        # 检查锁表是否存在
        check_table_sql = text("SHOW TABLES LIKE 'scheduler_locks'")
        table_exists = db.execute(check_table_sql).fetchone() is not None
        if not table_exists:
            return
        
        update_sql = text("""
            UPDATE scheduler_locks
            SET is_active = FALSE
            WHERE lock_key = :key
        """)
        db.execute(update_sql, {"key": lock_key})
        db.commit()
        logger.info(f"🔓 释放分布式锁: {lock_key}")
    except Exception as e:
        logger.error(f"释放分布式锁失败: {e}")


def init_scheduler():
    scheduler.add_job(
        check_inventory_job,
        trigger=IntervalTrigger(hours=1),
        id="inventory_check",
        name="库存检查任务",
        replace_existing=True
    )

    scheduler.add_job(
        check_reviews_job,
        trigger=IntervalTrigger(minutes=30),
        id="reviews_check",
        name="差评监控任务",
        replace_existing=True
    )

    # 开发机器人新品：阶段4自动提报补偿扫描（每晚 20:00 至次日 08:00 每小时整点，默认关闭，系统设置显式开启后生效）
    from apscheduler.triggers.cron import CronTrigger
    from services.auto_media_service import auto_media_scan_job
    scheduler.add_job(
        auto_media_scan_job,
        trigger=CronTrigger(hour="20-23,0-7", minute=0),
        id="auto_media_scan",
        name="开发新品自动媒体提报补偿扫描",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        send_daily_report_job,
        trigger="cron",
        hour=9,
        minute=0,
        id="daily_report",
        name="每日运营报告",
        replace_existing=True
    )

    scheduler.add_job(
        translate_untranslated_reviews_job,
        trigger="cron",
        hour=6,
        minute=30,
        id="daily_review_translation",
        name="每日翻译未翻译差评",
        replace_existing=True
    )

    scheduler.add_job(
        analyze_unanalyzed_reviews_job,
        trigger="cron",
        hour=7,
        minute=0,
        id="daily_review_analysis",
        name="每日AI分析未分析差评",
        replace_existing=True
    )

    scheduler.add_job(
        push_daily_review_notifications_job,
        trigger="cron",
        hour=8,
        minute=0,
        id="daily_review_notifications",
        name="每日推送未处理差评通知",
        replace_existing=True
    )

    # 选品评分：抓取是SQL直写数据库，后端无法被动感知，改为2小时轮询新记录（算分+高分自动AI分析）
    scheduler.add_job(
        recalc_product_selection_scores_job,
        trigger=IntervalTrigger(hours=2),
        id="product_selection_recalc_polling",
        name="选品评分轮询计算（新抓取自动算分+高分自动AI分析）",
        replace_existing=True
    )

    # 选品费用字段重抓：佣金/头程/尾程/重量为空或0的记录自动调卖家精灵接口补抓（每天 01:00 一次）
    # 原为每2小时一次，对接口过于频繁（易触发出口IP风控），且命中假数据熔断后当天仍会反复空跑
    scheduler.add_job(
        product_selection_fees_rescrape_job,
        trigger="cron",
        hour=1,
        minute=0,
        id="product_selection_fees_rescrape",
        name="选品费用字段重抓（佣金/头程/尾程/重量）",
        replace_existing=True
    )

    scheduler.add_job(
        check_overdue_purchase_orders_job,
        trigger="cron",
        hour=9,
        minute=0,
        id="overdue_purchase_check",
        name="检查超期未入库采购单",
        replace_existing=True
    )

    scheduler.add_job(
        fba_infill_notify_job,
        trigger="cron",
        hour=9,
        minute=30,
        id="fba_infill_notify",
        name="检查FBA在途信息补填",
        replace_existing=True
    )

    # 产品月销量等级池：每月 3 号 06:30 按上月销量定版（幂等重跑），
    # 当日 18:00 兜底（当期已生成则跳过）。失败走站内通知 admin。
    scheduler.add_job(
        grade_refresh_job,
        trigger="cron",
        day=3,
        hour=6,
        minute=30,
        id="grade_refresh",
        name="月销量等级池更新（每月3号）",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,        replace_existing=True
    )
    scheduler.add_job(
        grade_refresh_fallback_job,
        trigger="cron",
        day=3,
        hour=18,
        minute=0,
        id="grade_refresh_fallback",
        name="月销量等级池兜底更新（每月3号）",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
        replace_existing=True
    )

    scheduler.add_job(
        cleanup_expired_ad_data_job,
        trigger="cron",
        hour=3,
        minute=0,
        id="ad_data_cleanup",
        name="广告数据清理任务",
        replace_existing=True
    )

    # 低分产品统计：每日凌晨拉取领星全店铺 Listing（约8~10分钟），刷新差评机器人弹窗数据源
    scheduler.add_job(
        low_star_stats_job,
        trigger="cron",
        hour=3,
        minute=30,
        id="low_star_stats_daily",
        name="低分产品统计任务",
        replace_existing=True
    )

    # 星拓 MCP 每日定时独立拉取（Q-3 经中间确认：与快照导入解耦，默认凌晨 2 点可配置）
    from config import get_settings
    _pull_hour = get_settings().STARTOP_PULL_HOUR
    scheduler.add_job(
        startop_pull_job,
        trigger="cron",
        hour=_pull_hour,
        minute=0,
        id="startop_word_pull",
        name="星拓搜索词拉取与自动打标",
        replace_existing=True
    )

    # 商品销量品名回填：每天早上9:00，为 product_name 为空的行按 SKU 从产品档案补填
    scheduler.add_job(
        backfill_product_sales_name_job,
        trigger="cron",
        hour=9,
        minute=0,
        id="product_sales_name_backfill",
        name="商品销量品名回填",
        replace_existing=True
    )

    # 海外仓库存每日自动同步（默认 21:00 = 晚上 9 点，可配置）。与 FBA 同步共用同一套后台线程 + 内存状态机，
    # 因此定时触发与手动点击产生的是同一种任务，前端可实时看到同一份进度与结果。
    _overseas_hour = get_settings().OVERSEAS_SYNC_HOUR
    scheduler.add_job(
        overseas_inventory_sync_job,
        trigger="cron",
        hour=_overseas_hour,
        minute=0,
        id="overseas_inventory_sync",
        name="海外仓库存每日同步（飞书多维表）",
        replace_existing=True,
        misfire_grace_time=3600,   # 服务重启错过触发点时，1 小时内仍补跑一次
        coalesce=True              # 多次错过只补跑一次
    )

    # 海外仓快照补写：库存快照按天新建行（新行海外仓默认为 0），
    # 若当天导入发生在 21:00 同步之后，白天页面会显示全 0。
    # 每小时做一次廉价自查（快照日期未变时只有 2 条 COUNT 查询），必要时按明细表回写主行。
    scheduler.add_job(
        overseas_backfill_job,
        trigger=IntervalTrigger(minutes=60),
        id="overseas_inventory_backfill",
        name="海外仓库存快照补写（新快照自动回写主行）",
        replace_existing=True
    )

    # 拼团超期处理：每小时检查一次，grouping 超过7天期限自动转审批未通过
    scheduler.add_job(
        product_selection_group_expire_job,
        trigger="interval",
        hours=1,
        id="product_selection_group_expire",
        name="选品拼团超期处理",
        replace_existing=True
    )

    # 页面优化机器人：每月 3 号 0 点筛选当前期E等级记录，自动推送飞书待评分队列
    scheduler.add_job(
        push_e_grade_page_info_job,
        trigger="cron",
        day=3,
        hour=0,
        minute=0,
        id="e_grade_page_info_push",
        name="每月E等级推送待评分队列",
        replace_existing=True
    )
    # 页面优化机器人全量评分流水线：每周日 04:30 跑一次（非每日）。
    # 时段选择依据：3:30 低分统计结束后、6:30 评论翻译前；凌晨亚马逊前台风控宽松、
    # 领星接口空闲；周日避开每日任务高峰，也不与每月3号0点的E等级推送冲突。
    # 英德站前台检查走 --include-slow-sites 错峰限速（60~120s/条）。
    scheduler.add_job(
        pending_queue_pipeline_job,
        trigger="cron",
        day_of_week="sun",
        hour=4,
        minute=30,
        id="pending_queue_pipeline_weekly",
        name="页面优化机器人全量评分流水线（每周日4:30）",
        coalesce=True,
        misfire_grace_time=3600,
        replace_existing=True
    )
    # 选品收藏夹定时提醒：每分钟的第 0 秒检查一次到期提醒，确保按设定时间准点推送
    from apscheduler.triggers.cron import CronTrigger
    scheduler.add_job(
        product_selection_favorite_notify_job,
        trigger=CronTrigger(second=0),
        id="product_selection_favorite_notify",
        name="选品收藏夹定时提醒",
        replace_existing=True
    )

    # 通知中心：休假通知发送调度（常规周五 18:00 / 改动确认后发送日 18:00 / 每 28 天推送管理员）
    from routers.notify_bot import (
        notify_holiday_friday_send_job,
        notify_holiday_confirmed_send_job,
        notify_holiday_push_admin_job,
    )
    scheduler.add_job(
        notify_holiday_friday_send_job,
        trigger="cron",
        day_of_week="fri",
        hour=18,
        minute=0,
        id="notify_holiday_friday_send",
        name="休假通知周五常规发送",
        replace_existing=True
    )
    scheduler.add_job(
        notify_holiday_confirmed_send_job,
        trigger="cron",
        hour=18,
        minute=0,
        id="notify_holiday_confirmed_send",
        name="休假通知确认后发送日发送",
        replace_existing=True
    )
    scheduler.add_job(
        notify_holiday_push_admin_job,
        trigger="interval",
        days=28,
        id="notify_holiday_push_admin",
        name="休假通知每28天推送管理员未来四周安排",
        replace_existing=True
    )

    scheduler.start()
    logger.info("定时任务调度器已启动")

    # 应用「系统设置-定时任务设置」保存的配置（开关 / 执行时间 / 内容参数）
    try:
        apply_all_job_configs()
    except Exception as e:
        logger.warning(f"应用定时任务配置失败（沿用默认配置）: {e}")

    # 启动补跑：服务在 21:00 之后才启动（或当天重启过）时，最近一次同步若早于「最近一个 21:00」，
    # 延迟 60 秒补跑一次，避免用户上午打开页面看到的是昨天的海外仓数据。
    try:
        _schedule_overseas_catch_up()
    except Exception as e:
        logger.warning(f"海外仓启动补跑检查失败（不影响启动）: {e}")


def _schedule_overseas_catch_up():
    """启动时判断是否需要补跑当天的海外仓同步（只补一次，不影响定时任务本身）"""
    from datetime import datetime, timedelta
    from sqlalchemy import text
    from config import get_settings
    from database.database import SessionLocal

    now = datetime.now()
    boundary = now.replace(
        hour=get_settings().OVERSEAS_SYNC_HOUR, minute=0, second=0, microsecond=0
    )
    if now < boundary:
        # 今天 21:00 还没到 → 以昨天的 21:00 为基准
        boundary = boundary - timedelta(days=1)

    db = SessionLocal()
    try:
        last_synced = db.execute(
            text("SELECT MAX(updated_at) FROM overseas_inventories WHERE tenant_id = :tid"),
            {"tid": get_settings().OVERSEAS_SYNC_TENANT_ID},
        ).scalar()
    finally:
        db.close()

    if last_synced and last_synced >= boundary:
        return

    logger.info(
        f"检测到海外仓最近一次同步为 {last_synced or '从未同步'}，早于 {boundary}，60 秒后补跑一次"
    )
    scheduler.add_job(
        overseas_inventory_sync_job,
        trigger="date",
        run_date=datetime.now() + timedelta(seconds=60),
        id="overseas_inventory_sync_catchup",
        replace_existing=True,
    )


def product_selection_group_expire_job():
    """拼团超期处理：grouping 状态超过7天期限未达起订量的记录，自动转为审批未通过"""
    from database.database import SessionLocal
    from sqlalchemy import text
    db = SessionLocal()
    try:
        result = db.execute(text(
            "UPDATE product_selections SET status = 'rejected', "
            "reject_reason = '拼团超期（7天未达起订量），自动关闭', "
            "group_deadline = NULL, updated_at = NOW() "
            "WHERE status = 'grouping' AND group_deadline IS NOT NULL AND group_deadline < NOW() AND deleted_at IS NULL"
        ))
        db.commit()
        if result.rowcount > 0:
            logger.info(f"拼团超期处理：{result.rowcount} 条待拼团记录已超期自动关闭")
    except Exception as e:
        db.rollback()
        logger.error(f"拼团超期处理失败: {e}")
    finally:
        db.close()


def product_selection_favorite_notify_job():
    """选品收藏夹定时提醒：每分钟检查到期收藏，写站内通知并推送飞书"""
    try:
        from services.selection_favorite_service import run_due_favorite_notifications
        run_due_favorite_notifications()
    except Exception as e:
        logger.error(f"选品收藏提醒任务失败: {e}", exc_info=True)


def backfill_product_sales_name_job():
    """每天早上9:00：回填 product_sales 中 product_name 为空的行
    匹配链路：SKU → platform_products.product_id → products.name（品名权威来源）
    场景：新SKU先同步了销量、之后才在产品管理建档；或上游同步未带品名
    """
    from database.database import SessionLocal
    from sqlalchemy import text

    LOCK_KEY = "product_sales_name_backfill"
    db = SessionLocal()
    try:
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=30):
            db.close()
            return

        logger.info("========== 开始商品销量品名回填任务 ==========")

        cur = db.execute(text("SELECT COUNT(*) FROM product_sales WHERE product_name = ''"))
        empty_total = cur.fetchone()[0]
        if empty_total == 0:
            logger.info("没有空品名数据，跳过")
            return

        result = db.execute(text("""
            UPDATE product_sales ps
            INNER JOIN (
                SELECT pp.sku, MIN(p.name) AS pname
                FROM platform_products pp
                INNER JOIN products p ON p.id = pp.product_id AND p.deleted_at IS NULL
                WHERE pp.deleted_at IS NULL AND p.name IS NOT NULL AND p.name != ''
                GROUP BY pp.sku
            ) t ON t.sku = ps.sku
            SET ps.product_name = t.pname
            WHERE ps.product_name = ''
        """))
        db.commit()
        logger.info(f"========== 品名回填完成：空品名 {empty_total} 行，本轮补填 {result.rowcount} 行（其余为档案无匹配SKU）==========")
    except Exception as e:
        db.rollback()
        logger.error(f"品名回填任务失败: {e}", exc_info=True)
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


def startop_pull_job():
    """每日定时：星拓 MCP 拉取搜索词 → 自动打标（拉取完成后触发重算，与导入互不阻塞）"""
    from database.database import SessionLocal
    from services.startop_client import pull_words_to_db, StartopMCPError
    from services.tag_service import run_auto_tagging

    LOCK_KEY = "startop_word_pull"
    db = SessionLocal()
    try:
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=60):
            db.close()
            return
        logger.info("========== 开始星拓搜索词拉取任务 ==========")
        try:
            result = pull_words_to_db(db)
            logger.info(f"星拓拉取完成: {result}")
        except StartopMCPError as e:
            # 拉取失败：流水已记录 FAILED_FALLBACK_READY，等待兜底报告导入；不抛出阻断
            logger.error(f"星拓拉取失败（兜底通道就绪标记已写入流水）: {e}")
            db.rollback()
            return
        # 拉取完成后触发自动打标重算（US-5 §5.5.4⑤）
        try:
            tag_result = run_auto_tagging(db, tenant_id=1)
            logger.info(f"自动打标完成: {tag_result}")
        except Exception as e:
            logger.error(f"自动打标失败: {e}", exc_info=True)
    except Exception as e:
        logger.error(f"星拓拉取任务异常: {e}", exc_info=True)
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


def low_star_stats_job():
    """每日定时拉取领星全店铺 Listing，统计低分产品（差评机器人"低分产品统计"弹窗数据源）
    统计结果按租户写入数据库（low_star_listings / low_star_snapshots），
    租户由脚本环境变量 LOW_STAR_TENANT_ID 指定（默认 1）
    """
    import subprocess
    import sys
    from pathlib import Path
    from database.database import SessionLocal
    LOCK_KEY = "low_star_stats"
    db = SessionLocal()
    try:
        # 锁 TTL 需覆盖子进程最长 60 分钟 + 余量；过期会导致下一次触发静默抢锁失败
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=90):
            db.close()
            return
        db.close()
        script = Path(__file__).resolve().parents[2] / "lingxing_low_star_stats.py"
        if not script.exists():
            logger.error(f"低分产品统计脚本不存在: {script}")
            return
        logger.info("执行低分产品统计任务（进度逐页打印，60分钟上限）...")
        deadline = time.time() + 60 * 60
        try:
            # Popen + python -u 逐行读取子进程输出，实时透传进度日志；
            # stderr 合并进 stdout，避免 PIPE 缓冲死锁；脚本自带断点续传缓存
            proc = subprocess.Popen(
                [sys.executable, "-u", str(script), "run"],
                cwd=str(script.parent), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            )
            for line in proc.stdout or []:
                line = line.strip()
                if line:
                    logger.info(f"[低分统计] {line}")
                if time.time() > deadline:
                    proc.kill()
                    logger.error("低分产品统计超时（>60分钟），已终止；断点缓存已保留，下次自动续传")
                    return
            proc.wait(timeout=120)
            if proc.returncode == 0:
                logger.info("低分产品统计完成")
            else:
                logger.error(f"低分产品统计失败(退出码{proc.returncode})，详见上方 [低分统计] 日志")
        except Exception as e:
            logger.error(f"低分产品统计执行异常: {e}")
    finally:
        release_distributed_lock(db, LOCK_KEY)


def pending_queue_pipeline_job():
    """页面优化机器人全量评分流水线（每周日 04:30）

    子进程执行 pending_queue_pipeline.py：前台检查（视频/A+，英德站错峰限速）→
    星级/图片数 → 广告数 → 反查流量词+评分 → 评分收官（竞品价格已填的记录
    rating_status=1、pending_rating=0、全量评分次数+1）。
    锁 TTL 覆盖子进程最长 60 分钟 + 余量；进度逐行透传日志。
    """
    import subprocess
    import sys
    from pathlib import Path
    from database.database import SessionLocal
    LOCK_KEY = "pending_queue_pipeline"
    db = SessionLocal()
    try:
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=90):
            db.close()
            return
        db.close()
        script = Path(__file__).resolve().parents[2] / "pending_queue_pipeline.py"
        if not script.exists():
            logger.error(f"全量评分流水线脚本不存在: {script}")
            return
        logger.info("执行页面优化机器人全量评分流水线（英德站错峰限速，60分钟上限）...")
        deadline = time.time() + 60 * 60
        try:
            proc = subprocess.Popen(
                [sys.executable, "-u", str(script), "--include-slow-sites"],
                cwd=str(script.parent), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            )
            for line in proc.stdout or []:
                line = line.strip()
                if line:
                    logger.info(f"[全量评分] {line}")
                if time.time() > deadline:
                    proc.kill()
                    logger.error("全量评分流水线超时（>60分钟），已终止；缓存已保留，下次自动续传")
                    return
            proc.wait(timeout=120)
            if proc.returncode == 0:
                logger.info("全量评分流水线完成")
            else:
                logger.error(f"全量评分流水线失败(退出码{proc.returncode})，详见上方 [全量评分] 日志")
        except Exception as e:
            logger.error(f"全量评分流水线执行异常: {e}")
    finally:
        release_distributed_lock(db, LOCK_KEY)


def overseas_inventory_sync_job():
    """每日定时：飞书海外仓多维表 → overseas_inventories + 库存快照主行

    与 FBA 同步完全一致的执行模型：
      1. 起一个后台 daemon 线程跑同步（start_sync_async），不占用调度线程 IO；
      2. 进度/结果写进程内状态机（get_sync_status），前端轮询同一个接口，
         因此定时任务与手动点击在页面上表现一致（都能实时看到进度与结果）；
      3. 页面切换不影响任务 —— 任务归属服务端进程，不归属 HTTP 请求/前端页面。

    这里额外持有分布式锁并在锁内等待任务结束，避免多 worker/多进程重复跑；
    正常一次约 5 秒，全量兜底扫描约 2 分钟，最长等待 20 分钟。
    """
    from database.database import SessionLocal
    from services.overseas_inventory_service import (
        get_sync_status,
        is_configured,
        missing_config_keys,
        start_sync_async,
    )

    LOCK_KEY = "overseas_inventory_sync"
    MAX_WAIT_SECONDS = 20 * 60
    db = SessionLocal()
    acquired = False
    try:
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=30):
            logger.info("其他进程正在同步海外仓，本进程跳过")
            return
        acquired = True

        if not is_configured():
            missing = missing_config_keys()
            logger.warning(
                "海外仓定时同步跳过：缺少环境变量 %s（请在服务器 backend/.env 配置后重启后端）",
                ", ".join(missing) if missing else "(未知)",
            )
            return

        if get_sync_status().get("is_running"):
            logger.info("海外仓同步任务已在运行（手动触发中），本次定时任务跳过")
            return

        logger.info("========== 开始海外仓每日定时同步 ==========")
        from config import get_settings
        result = start_sync_async(tenant_id=get_settings().OVERSEAS_SYNC_TENANT_ID)
        if not result.get("started"):
            logger.warning(f"海外仓定时同步未启动: {result.get('message')}")
            return

        # 等待后台线程结束，保证锁在整个同步期间有效
        waited = 0
        last_step = ""
        while waited < MAX_WAIT_SECONDS:
            status = get_sync_status()
            step = status.get("step") or ""
            if step != last_step:
                logger.info(f"海外仓同步进度 {status.get('progress')}% - {step}")
                last_step = step
            if not status.get("is_running"):
                break
            time.sleep(2)
            waited += 2

        status = get_sync_status()
        if status.get("error"):
            logger.error(f"海外仓定时同步失败: {status.get('error')}")
        elif status.get("skipped"):
            logger.warning(f"海外仓定时同步被跳过: {status.get('step')}")
        elif status.get("is_running"):
            logger.warning(f"海外仓定时同步超过 {MAX_WAIT_SECONDS}s 仍未结束，停止等待（任务仍在后台运行）")
        else:
            logger.info(
                "海外仓定时同步完成: 源数据日期=%s, SKU=%s, 快照回写=%s, 快照日期=%s",
                status.get("source_date"), status.get("updated"),
                status.get("matched"), status.get("snapshot_date"),
            )
    except Exception as e:
        logger.error(f"海外仓定时同步任务异常: {e}", exc_info=True)
    finally:
        # 只有本进程真正拿到锁才释放，避免未拿到锁时误释放其他进程持有的锁
        if acquired:
            release_distributed_lock(db, LOCK_KEY)
        db.close()


def overseas_backfill_job():
    """每小时自查：新一天的库存快照导入后，把海外仓值补写到该快照的主行

    与同步任务解耦：不抓飞书、只用库内 overseas_inventories 做一次 JOIN 回写，
    因此没有新快照时成本仅为 2 条 COUNT 查询，也不会与同步任务互相干扰。
    """
    from database.database import SessionLocal
    from services.overseas_inventory_service import (
        ensure_latest_snapshot_backfilled,
        get_sync_status,
        is_configured,
    )

    if not is_configured():
        return
    if get_sync_status().get("is_running"):
        # 同步任务正在写主行，跳过本次自查，避免无意义的重复回写
        return

    from config import get_settings

    db = SessionLocal()
    try:
        matched = ensure_latest_snapshot_backfilled(db, tenant_id=get_settings().OVERSEAS_SYNC_TENANT_ID)
        if matched is not None:
            logger.info(f"检测到新库存快照，海外仓已补写主行 {matched} 行")
    except Exception as e:
        logger.warning(f"海外仓快照补写失败（不影响主流程）: {e}")
    finally:
        db.close()


def lingxing_full_sync_job():
    """定时全量同步平台商品的领星信息（流水线版，与产品管理页进度条共用状态文件）。

    仅在服务器实例（.env ENABLE_SCHEDULER=true）启用调度；本地默认关闭不会执行。
    单次全量约 40~70 分钟、约 2,600 次领星调用：
      - 分布式锁 + APScheduler max_instances=1 防止多实例/重复触发并发；
      - 每次定时执行 reset 清空断点做完整刷新；
      - 若检测到手动脚本正在运行（状态/日志心跳 5 分钟内），本次跳过。
    """
    import os
    import sys

    from config import get_settings
    from database.database import SessionLocal

    LOCK_KEY = "lingxing_full_sync"
    db = SessionLocal()
    acquired = False
    try:
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=360):
            logger.info("其他进程正在执行领星信息全量同步，本次定时任务跳过")
            return
        acquired = True

        backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if backend_dir not in sys.path:
            sys.path.insert(0, backend_dir)
        from scripts import run_full_lingxing_sync as full_sync

        if full_sync.is_running_recently():
            logger.info("检测到全量同步正在运行（手动脚本），本次定时任务跳过")
            return

        tenant_id = getattr(get_settings(), "OVERSEAS_SYNC_TENANT_ID", 1) or 1
        logger.info("========== 开始定时全量同步领星信息 ==========")
        result = full_sync.run_full_sync(
            tenant_id=tenant_id,
            execute=True,
            reset=True,
            operator_name="定时全量同步",
            emit_result=False,
        )
        logger.info(
            "领星信息定时全量同步完成: 分组状态=%s, 更新行=%s, 错误分组=%s",
            result.get("status_counts"),
            (result.get("summary") or {}).get("rows_updated"),
            result.get("error_groups"),
        )
    except Exception as e:
        logger.error(f"领星信息定时全量同步异常: {e}", exc_info=True)
    finally:
        if acquired:
            release_distributed_lock(db, LOCK_KEY)
        db.close()


def lingxing_asin_sync_job():
    """每小时：已上传平台且 ASIN 为空的 Amazon 平台行，按领星只补全 ASIN。

    参数 recent_days（定时任务设置可改，默认 30，0=不限）只处理最近 N 天创建的
    platform_products 行，避免历史无数据行每小时重复调用领星。
    """
    import uuid

    from config import get_settings
    from database.database import SessionLocal
    from services import scheduler_config_service as sc
    from services.lingxing_service import sync_lingxing_asin

    LOCK_KEY = "lingxing_asin_sync"
    tenant_id = getattr(get_settings(), "OVERSEAS_SYNC_TENANT_ID", 1) or 1
    db = SessionLocal()
    acquired = False
    try:
        cfg = sc.get_job_config(db, tenant_id, "lingxing_asin_sync")
        params = (cfg or {}).get("params") or {}
        try:
            recent_days = int(params.get("recent_days", 30))
        except (TypeError, ValueError):
            recent_days = 30

        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=30):
            logger.info("其他进程正在执行新品 ASIN 同步，本次定时任务跳过")
            return
        acquired = True

        batch_id = uuid.uuid4().hex[:16]
        result = sync_lingxing_asin(
            db, tenant_id,
            recent_days=recent_days if recent_days > 0 else None,
            batch_id=batch_id,
            operator_name="定时同步ASIN",
        )
        logger.info(
            "新品ASIN定时同步完成: 候选=%s 更新=%s 未查到=%s 未匹配店铺=%s 接口调用=%s 错误=%s batch=%s recent_days=%s",
            result.get("rows_total"), result.get("rows_updated"), result.get("rows_no_data"),
            result.get("rows_unmatched_store"), result.get("lingxing_calls"),
            len(result.get("errors") or []), batch_id, recent_days,
        )
    except Exception as e:
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.error(f"新品ASIN定时同步异常: {e}", exc_info=True)
    finally:
        if acquired:
            release_distributed_lock(db, LOCK_KEY)
        db.close()


def check_inventory_job():
    from database.database import SessionLocal
    LOCK_KEY = "inventory_check"
    db = SessionLocal()
    try:
        if not acquire_distributed_lock(db, LOCK_KEY):
            db.close()
            return
        logger.info("执行库存检查任务...")
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


def check_reviews_job():
    from database.database import SessionLocal
    LOCK_KEY = "reviews_check"
    db = SessionLocal()
    try:
        if not acquire_distributed_lock(db, LOCK_KEY):
            db.close()
            return
        logger.info("执行差评监控任务...")
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


def send_daily_report_job():
    from database.database import SessionLocal
    LOCK_KEY = "daily_report"
    db = SessionLocal()
    try:
        if not acquire_distributed_lock(db, LOCK_KEY):
            db.close()
            return
        logger.info("发送每日运营报告...")
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


def translate_untranslated_reviews_job():
    """每天早上6点30分：批量翻译所有未翻译的差评（含已有分析但无翻译的历史数据）"""
    from database.database import SessionLocal
    from sqlalchemy import text
    from services.translate_service import translate_review

    db = SessionLocal()
    try:
        db.execute(text("SET NAMES 'utf8mb4' COLLATE 'utf8mb4_unicode_ci'"))

        # 查询所有需要翻译的差评（translated_content 为空或等于原文）
        query = text("""
            SELECT id, tenant_id, title, content, translated_content
            FROM reviews
            WHERE (translated_content IS NULL OR translated_content = '') AND content IS NOT NULL
            LIMIT 200
        """)
        result = db.execute(query)
        untranslated = result.fetchall()

        if not untranslated:
            logger.info("没有需要翻译的差评")
            return

        logger.info(f"发现 {len(untranslated)} 条需要翻译的差评，开始翻译...")
        success_count = 0
        fail_count = 0

        for row in untranslated:
            review_id = row[0]
            title = row[2] or ""
            content = row[3] or ""
            try:
                translated_title, translated_content = translate_review(title, content)
                if translated_content:
                    db.execute(text("""
                        UPDATE reviews
                        SET translated_title = :tt, translated_content = :tc
                        WHERE id = :rid
                    """), {
                        "tt": translated_title,
                        "tc": translated_content,
                        "rid": review_id,
                    })
                    db.commit()
                    success_count += 1
                    logger.info(f"翻译成功 review_id={review_id}")
                else:
                    fail_count += 1
                    logger.warning(f"翻译返回空值 review_id={review_id}")
            except Exception as e:
                fail_count += 1
                db.rollback()
                logger.error(f"翻译失败 review_id={review_id}: {e}")

        logger.info(f"差评翻译任务完成：成功 {success_count} 条，失败 {fail_count} 条")
    except Exception as e:
        logger.error(f"每日差评翻译任务失败: {e}")
        db.rollback()
    finally:
        db.close()


def analyze_unanalyzed_reviews_job():
    """每天早上7点：检测未分析的差评并进行AI分析（并发处理）"""
    from database.database import SessionLocal
    from sqlalchemy import text
    import json
    from services.chat_service import DEPARTMENT_PROMPT_RULES, _normalize_departments

    LOCK_KEY = "daily_review_analysis"
    db = SessionLocal()
    try:
        if not acquire_distributed_lock(db, LOCK_KEY):
            db.close()
            return
        
        db.execute(text("SET NAMES 'utf8mb4' COLLATE 'utf8mb4_unicode_ci'"))

        # 查询所有未分析的差评（review_analyses中不存在的差评）
        query = text("""
            SELECT r.id, r.tenant_id, r.title, r.content, r.translated_content,
                   r.rating, r.asin
            FROM reviews r
            LEFT JOIN review_analyses ra ON r.id = ra.review_id
            WHERE r.rating <= 3 AND ra.id IS NULL
            LIMIT 50
        """)
        result = db.execute(query)
        unanalyzed = result.fetchall()

        if not unanalyzed:
            logger.info("没有未分析的差评")
            return

        logger.info(f"发现 {len(unanalyzed)} 条未分析的差评，开始并发AI分析...")

        from config import get_settings
        settings = get_settings()
        from openai import OpenAI

        if not settings.OPENAI_API_KEY:
            logger.warning("OpenAI API未配置，跳过AI分析")
            return

        client = OpenAI(api_key=settings.OPENAI_API_KEY, base_url=settings.OPENAI_API_BASE)

        def analyze_single_review(row):
            """分析单条差评（线程安全：每个线程使用独立db session）"""
            thread_db = SessionLocal()
            try:
                review_id = row[0]
                tenant_id = row[1]
                title = row[2] or ""
                content = row[3] or ""
                translated_content = row[4] or ""
                rating = row[5]
                asin = row[6] or ""

                if not translated_content:
                    try:
                        from services.translate_service import translate_review
                        logger.info(f"开始翻译 review_id={review_id}")
                        _, translated_content = translate_review(title, content)
                        if translated_content:
                            thread_db.execute(text("UPDATE reviews SET translated_content=:tc WHERE id=:rid"),
                                       {"tc": translated_content, "rid": review_id})
                            thread_db.commit()
                            logger.info(f"翻译成功并保存 review_id={review_id}")
                        else:
                            logger.warning(f"翻译返回空值 review_id={review_id}")
                    except Exception as te:
                        logger.error(f"翻译失败 review_id={review_id}: {te}")

                prompt = f"""分析差评并进行重要性分级：
商品: {asin}
评分: {rating}星
标题: {title or '无'}
内容: {content}
翻译: {translated_content or '无'}

重要性分级规则：
1. high（最高级）：货不对板、颜色不对、产品不是同一种、规格不符
2. medium（第二级）：质量不好、破损、少件、缺配件、损坏
3. low（第三级）：其他所有场景

""" + DEPARTMENT_PROMPT_RULES + """

输出JSON: {"sentiment":"负面","sentiment_score":3,"key_points":[],"topics":[],"suggestions":[{"department":"purchasing","text":"建议1"}],"summary":"","importance_level":"high|medium|low","departments":["operations","purchasing","warehouse","design"]}"""

                response = client.chat.completions.create(
                    model=settings.OPENAI_MODEL,
                    messages=[{"role": "system", "content": "你是专业差评分析师，只输出JSON。"}, {"role": "user", "content": prompt}],
                    temperature=0.3
                )

                rc = response.choices[0].message.content.strip()
                if rc.startswith("```"):
                    rc = rc.split("\n", 1)[-1]
                    if rc.endswith("```"):
                        rc = rc[:-3]
                    rc = rc.strip()

                try:
                    ar = json.loads(rc)
                except json.JSONDecodeError:
                    ar = {"sentiment": "negative", "sentiment_score": 3, "key_points": [], "topics": [], "suggestions": [], "summary": rc[:200]}

                # 保存AI分析结果（使用ON DUPLICATE KEY UPDATE避免并发重复插入）
                depts_str = _normalize_departments(ar.get("departments") or ar.get("department"))
                thread_db.execute(text("""
                    INSERT INTO review_analyses (tenant_id, review_id, model, sentiment, sentiment_score, key_points, topics, suggestions, summary, raw_response, department, departments)
                    VALUES (:tid, :rid, :model, :sentiment, :score, :kp, :topics, :sug, :sum, :raw, :dept, :depts)
                    ON DUPLICATE KEY UPDATE
                        sentiment = VALUES(sentiment),
                        sentiment_score = VALUES(sentiment_score),
                        key_points = VALUES(key_points),
                        topics = VALUES(topics),
                        suggestions = VALUES(suggestions),
                        summary = VALUES(summary),
                        raw_response = VALUES(raw_response),
                        department = VALUES(department),
                        departments = VALUES(departments)
                """), {
                    "tid": tenant_id, "rid": review_id, "model": settings.OPENAI_MODEL,
                    "sentiment": ar.get("sentiment", "negative"), "score": ar.get("sentiment_score", 3),
                    "kp": json.dumps(ar.get("key_points", [])), "topics": json.dumps(ar.get("topics", [])),
                    "sug": json.dumps(ar.get("suggestions", [])), "sum": ar.get("summary", ""), "raw": rc,
                    "dept": depts_str.split(",")[0] if depts_str else "", "depts": depts_str
                })
                # 更新重要性等级
                importance_level = ar.get("importance_level", "low")
                if importance_level not in ["high", "medium", "low"]:
                    importance_level = "low"

                col_check = thread_db.execute(text("SHOW COLUMNS FROM reviews LIKE 'importance_level'"))
                if col_check.fetchone():
                    thread_db.execute(text("""
                        UPDATE reviews SET importance_level = :level WHERE id = :rid
                    """), {"level": importance_level, "rid": review_id})

                thread_db.commit()
                logger.info(f"评论 {review_id} AI分析完成，重要性: {importance_level}")
                return review_id, True
            except Exception as e:
                logger.error(f"分析评论 {row[0]} 失败: {e}")
                thread_db.rollback()
                return row[0], False
            finally:
                thread_db.close()

        # 并发分析，5个线程同时处理
        from concurrent.futures import ThreadPoolExecutor, as_completed
        success_count = 0
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = {executor.submit(analyze_single_review, row): row for row in unanalyzed}
            for future in as_completed(futures):
                _, success = future.result()
                if success:
                    success_count += 1

        logger.info(f"每日AI分析完成：成功 {success_count}/{len(unanalyzed)} 条")

    except Exception as e:
        logger.error(f"每日AI分析任务失败: {e}")
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


def push_daily_review_notifications_job():
    """每天早上8点：推送未处理差评通知给对应店铺分组的所有人员"""
    from database.database import SessionLocal
    from sqlalchemy import text
    from datetime import datetime, date

    LOCK_KEY = "daily_review_notifications"
    
    db = SessionLocal()
    try:
        if not acquire_distributed_lock(db, LOCK_KEY):
            db.close()
            return
        
        logger.info("========== 开始推送每日差评通知 ==========")
        
        db.execute(text("SET NAMES 'utf8mb4' COLLATE 'utf8mb4_unicode_ci'"))
        logger.info("数据库连接成功")
        
        # 检查今天是否已经推送过通知
        today = date.today().isoformat()
        check_query = text("""
            SELECT COUNT(*) FROM notifications 
            WHERE type = 'warning' 
              AND title LIKE '%未处理差评提醒%'
              AND DATE(created_at) = :today
        """)
        result = db.execute(check_query, {"today": today}).scalar()
        if result > 0:
            logger.info(f"今天 ({today}) 已经推送过差评通知，跳过本次推送")
            logger.info("========== 推送结束 ==========")
            return
        logger.info(f"今天 ({today}) 尚未推送通知，开始处理...")

        # 检查各表是否存在
        has_group_table = False
        has_user_stores_table = False
        has_notifications_table = False
        has_importance_level = False

        try:
            check = db.execute(text("SHOW TABLES LIKE 'store_groups'"))
            has_group_table = check.fetchone() is not None
            logger.info(f"store_groups 表: {'存在' if has_group_table else '不存在'}")
        except Exception as e:
            logger.error(f"检查 store_groups 表失败: {e}")
        
        try:
            check = db.execute(text("SHOW TABLES LIKE 'user_stores'"))
            has_user_stores_table = check.fetchone() is not None
            logger.info(f"user_stores 表: {'存在' if has_user_stores_table else '不存在'}")
        except Exception as e:
            logger.error(f"检查 user_stores 表失败: {e}")
        
        try:
            check = db.execute(text("SHOW TABLES LIKE 'notifications'"))
            has_notifications_table = check.fetchone() is not None
            logger.info(f"notifications 表: {'存在' if has_notifications_table else '不存在'}")
        except Exception as e:
            logger.error(f"检查 notifications 表失败: {e}")
        
        try:
            check_col = db.execute(text("SHOW COLUMNS FROM reviews LIKE 'importance_level'"))
            has_importance_level = check_col.fetchone() is not None
            logger.info(f"importance_level 字段: {'存在' if has_importance_level else '不存在'}")
        except Exception as e:
            logger.error(f"检查 importance_level 字段失败: {e}")

        # 检查必须的表是否都存在
        if not has_group_table or not has_user_stores_table or not has_notifications_table:
            logger.warning("必要表不存在，跳过通知推送")
            logger.warning(f"需要的表: store_groups={has_group_table}, user_stores={has_user_stores_table}, notifications={has_notifications_table}")
            return

        # 查询未处理的差评（status为new, read, processing）
        # 按差评所属店铺的店铺分组归类，只对 high 和 medium 重要级别的差评发送通知
        if has_importance_level:
            logger.info("使用包含 importance_level 的查询")
            pending_query = text("""
                SELECT r.id, r.asin, r.title, r.rating, r.importance_level, r.status,
                       s.group_id, sg.name as group_name, r.tenant_id
                FROM reviews r
                LEFT JOIN stores s ON r.store_id = s.id
                LEFT JOIN store_groups sg ON s.group_id = sg.id AND sg.deleted_at IS NULL
                WHERE r.rating <= 3
                  AND r.status IN ('new', 'read', 'processing')
                  AND s.group_id IS NOT NULL
                  AND r.importance_level IN ('high', 'medium')
            """)
        else:
            logger.info("使用不包含 importance_level 的查询")
            pending_query = text("""
                SELECT r.id, r.asin, r.title, r.rating, r.status,
                       s.group_id, sg.name as group_name, r.tenant_id
                FROM reviews r
                LEFT JOIN stores s ON r.store_id = s.id
                LEFT JOIN store_groups sg ON s.group_id = sg.id AND sg.deleted_at IS NULL
                WHERE r.rating <= 3
                  AND r.status IN ('new', 'read', 'processing')
                  AND s.group_id IS NOT NULL
            """)
        
        logger.info("执行差评查询...")
        pending_reviews = db.execute(pending_query).fetchall()
        logger.info(f"查询到 {len(pending_reviews)} 条符合条件的差评")

        if not pending_reviews:
            logger.info("没有未处理的差评，跳过推送")
            logger.info("========== 推送结束 ==========")
            return

        # 输出前几条差评详情用于调试
        logger.info("差评详情:")
        for i, row in enumerate(pending_reviews[:5]):
            if has_importance_level:
                logger.info(f"  [{i+1}] ID={row[0]}, ASIN={row[1]}, 评分={row[3]}, 重要性={row[4]}, 状态={row[5]}, 分组ID={row[6]}, 分组名={row[7]}")
            else:
                logger.info(f"  [{i+1}] ID={row[0]}, ASIN={row[1]}, 评分={row[3]}, 状态={row[4]}, 分组ID={row[5]}, 分组名={row[6]}")
        if len(pending_reviews) > 5:
            logger.info(f"  ... 还有 {len(pending_reviews) - 5} 条")

        # 按店铺分组统计（租户+分组为唯一键）
        group_stats = {}
        for row in pending_reviews:
            if has_importance_level:
                group_id = row[6]
                group_name = row[7] or f"分组{group_id}"
                tenant_id = row[8]
            else:
                group_id = row[5]
                group_name = row[6] or f"分组{group_id}"
                tenant_id = row[7]

            key = (tenant_id, group_id)
            if key not in group_stats:
                group_stats[key] = {"tenant_id": tenant_id, "group_id": group_id, "name": group_name, "total": 0, "high": 0, "medium": 0, "low": 0, "review_ids": []}
            group_stats[key]["total"] += 1

            if has_importance_level:
                level = str(row[4]) if row[4] else "medium"
                if level == "high":
                    group_stats[key]["high"] += 1
                elif level == "medium":
                    group_stats[key]["medium"] += 1
                else:
                    group_stats[key]["low"] += 1
            else:
                group_stats[key]["medium"] += 1
            
            group_stats[key]["review_ids"].append(str(row[0]))

        logger.info(f"按店铺分组完成，共 {len(group_stats)} 个分组有未处理差评")
        for key, stats in group_stats.items():
            logger.info(f"  分组 {stats['name']} (ID={stats['group_id']}, 租户={stats['tenant_id']}): 总计={stats['total']}, 严重={stats['high']}, 中等={stats['medium']}, 轻微={stats['low']}")

        # 为每个店铺分组的成员推送通知
        notification_count = 0
        notification_rows = []
        for key, stats in group_stats.items():
            tenant_id = stats["tenant_id"]
            logger.info(f"处理店铺分组 {stats['name']} (ID={stats['group_id']}, 租户={tenant_id})...")
            
            # 分组成员 = 被分配了该分组下店铺的用户（user_stores -> stores）
            members = db.execute(text("""
                SELECT DISTINCT us.user_id
                FROM user_stores us
                INNER JOIN stores s ON us.store_id = s.id
                INNER JOIN users u ON u.id = us.user_id AND u.deleted_at IS NULL
                WHERE s.group_id = :gid AND us.tenant_id = :tid AND s.deleted_at IS NULL
            """), {"gid": stats["group_id"], "tid": tenant_id}).fetchall()
            logger.info(f"  找到 {len(members)} 个分组成员")

            if not members:
                logger.warning(f"  分组 {stats['name']} 没有成员，跳过")
                continue

            title = f"【{stats['name']}】未处理差评提醒"
            content = f"您所在的店铺分组「{stats['name']}」有 {stats['total']} 条未处理差评（严重: {stats['high']}，中等: {stats['medium']}，轻微: {stats['low']}），请及时处理。"
            logger.info(f"  通知标题: {title}")
            logger.info(f"  通知内容: {content}")

            for member in members:
                user_id = member[0]
                exists = db.execute(text("""
                    SELECT COUNT(*) FROM notifications
                    WHERE tenant_id = :tenant_id AND user_id = :uid AND title = :title
                      AND created_at >= DATE_SUB(NOW(), INTERVAL 5 MINUTE)
                """), {"tenant_id": stats["tenant_id"], "uid": user_id, "title": title}).scalar()
                if exists > 0:
                    logger.info(f"  用户 ID={user_id} 已在5分钟内收到相同通知，跳过")
                    continue
                logger.info(f"  准备推送给用户 ID={user_id}")
                notification_rows.append({
                    "tenant_id": stats["tenant_id"],
                    "uid": user_id,
                    "title": title,
                    "content": content
                })

        if notification_rows:
            try:
                db.execute(text("""
                    INSERT INTO notifications (tenant_id, user_id, type, title, content, link)
                    VALUES (:tenant_id, :uid, 'warning', :title, :content, '/review')
                """), notification_rows)
                notification_count = len(notification_rows)
                logger.info(f"✅ 批量写入 {notification_count} 条通知")
            except Exception as e:
                logger.error(f"批量写入通知失败: {e}")

        db.commit()
        logger.info(f"========== 推送完成！共推送 {notification_count} 条通知，覆盖 {len(group_stats)} 个店铺分组 ==========")

    except Exception as e:
        logger.error(f"每日通知推送任务失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        db.rollback()
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


# ========== 选品评分公式（模块级，供定时任务与自动AI分析共用） ==========

def _sel_r2(x):
    return round(float(x), 2)

def _sel_calc_rating(rating, review_count):
    if rating is None:
        return 20.0
    r = round(rating, 1)
    # 只按星级评分（抓取数据评论数普遍<10条，不再按评论数分档）
    if r >= 4.8: base = 18.0
    elif r >= 4.5: base = 16.0
    elif r >= 4.2: base = 13.0
    elif r >= 4.0: base = 10.0
    else: base = 5.0
    # 评论极少(≤3条)时参考价值低，打9折
    if (review_count or 0) <= 3:
        base = round(base * 0.9, 1)
    return base

def _sel_calc_sales(s):
    s = s or 0
    if s == 0: return 0.0
    if 1 <= s <= 5: return 3.0
    if 6 <= s <= 10: return 6.0
    if 11 <= s <= 15: return 9.0
    if 16 <= s <= 20: return 12.0
    if 21 <= s <= 25: return 15.0
    if 26 <= s <= 30: return 18.0
    return 20.0

def _sel_calc_penalty(rs):
    # 阈值与新星级阶梯对齐
    if rs >= 16: return 1.00
    elif rs >= 13: return 0.95
    elif rs >= 10: return 0.85
    elif rs >= 5: return 0.70
    else: return 0.50

def _sel_calc_composite(pf, ts, ss):
    return round(pf * ts * 0.6 + ss * 5 * 0.4, 2)

def _sel_calc_traffic(traffic_trend_str):
    import math
    import statistics
    import ast
    import json as _json
    if not traffic_trend_str:
        return 0.0, ""
    try:
        month_volume = ast.literal_eval(traffic_trend_str)
    except Exception:
        return 0.0, ""
    if not isinstance(month_volume, dict) or not month_volume:
        return 0.0, ""

    # 多关键词嵌套格式 {关键词: {月份: 流量}}：每个关键词单独评分，取最优分作为商品流量分
    if any(isinstance(v, dict) for v in month_volume.values()):
        best_score, best_result, best_kw = 0.0, "", ""
        for kw, sub_series in month_volume.items():
            if not isinstance(sub_series, dict) or not sub_series:
                continue
            s, sr = _sel_calc_traffic(str(sub_series))
            if s > best_score:
                best_score, best_result, best_kw = s, sr, kw
        if not best_kw:
            return 0.0, ""
        return best_score, f"最优关键词[{best_kw}] {best_result}"

    values = [v for v in month_volume.values() if isinstance(v, (int, float))]
    n = len(values)
    if n == 0:
        return 0.0, ""

    result = {
        "趋势方向强度分": 0.0,
        "趋势一致性分": 0.0,
        "相对增长倍数分": 0.0,
        "月均增长率分": 0.0,
        "趋势连续性分": 0.0,
        "波动惩罚分": 0.0,
        "趋势总分": 0.0,
        "历史最低值": _sel_r2(min(values)),
        "最新月份值": _sel_r2(values[-1]),
        "增长倍数": 0.0,
        "月均增长率": 0.0,
        "波动系数CV": 0.0,
    }

    if n >= 6:
        last_avg = sum(values[-3:]) / 3
        prev_avg = sum(values[-6:-3]) / 3
        R = last_avg / prev_avg if prev_avg > 0 else 0
        result["趋势方向强度分"] = _sel_r2(max(0, min(25, (R - 1) * 18)))

    if n >= 6:
        up = sum(1 for i in range(1, 6) if values[-6 + i] > values[-7 + i])
        result["趋势一致性分"] = _sel_r2((up / 5) * 10)

    if n >= 2 and min(values) > 0:
        G = values[-1] / min(values)
        result["增长倍数"] = _sel_r2(G)
        result["相对增长倍数分"] = _sel_r2(max(0, min(20, math.log2(G) * 6)))

    if n >= 4 and values[-4] > 0:
        M = (values[-1] / values[-4]) ** (1 / 4) - 1
        result["月均增长率"] = _sel_r2(M)
        result["月均增长率分"] = _sel_r2(max(0, min(10, M * 120)))

    if n >= 2:
        cur = max_streak = 0
        for i in range(1, n):
            if values[i] > values[i - 1]:
                cur += 1
                max_streak = max(max_streak, cur)
            else:
                cur = 0
        mapping = {2: 3, 3: 6, 4: 9, 5: 12}
        result["趋势连续性分"] = 15 if max_streak >= 6 else mapping.get(max_streak, 0)

    if n >= 6:
        last_6 = values[-6:]
        mean = statistics.mean(last_6)
        std = statistics.pstdev(last_6)
        CV = std / mean if mean > 0 else 0
        result["波动系数CV"] = _sel_r2(CV)
        if CV <= 0.25: result["波动惩罚分"] = 10
        elif CV <= 0.35: result["波动惩罚分"] = 7
        elif CV <= 0.50: result["波动惩罚分"] = 4

    total = (
        result["趋势方向强度分"]
        + result["趋势一致性分"]
        + result["相对增长倍数分"]
        + result["月均增长率分"]
        + result["趋势连续性分"]
        + result["波动惩罚分"]
    )
    raw_total = max(0, total)
    result["趋势总分"] = _sel_r2(raw_total)

    # 放大到满分100
    max_possible = 90
    final_score = round((raw_total / max_possible) * 100, 2) if max_possible > 0 else 0.0

    return final_score, _json.dumps(result, ensure_ascii=False)


def _auto_analyze_selection_task(selection_id: int, tenant_id: int):
    """自动AI分析单条选品：查数据 → AI(侵权+季节性) → 算分写库（独立短连接，线程内运行）"""
    import asyncio
    from database.database import SessionLocal
    from services.ai_analysis_service import analyze_product_selection
    from sqlalchemy import text as _text

    db = SessionLocal()
    try:
        db.execute(_text("SET NAMES 'utf8mb4' COLLATE 'utf8mb4_unicode_ci'"))
        row = db.execute(_text("""
            SELECT id, product_title, url, asin, image_url, rating, review_count, keywords,
                   price, commission, first_leg_cost, last_mile_cost, weight_kg,
                   cost_at_15_profit, product_type, monthly_sales, traffic_trend
            FROM product_selections
            WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL
        """), {"id": selection_id, "tid": tenant_id}).fetchone()
        if not row:
            return
        product_data = {
            "product_title": row[1], "url": row[2] or "", "asin": row[3] or "",
            "image_url": row[4] or "", "rating": row[5], "review_count": row[6],
            "keywords": row[7] or "", "price": float(row[8]) if row[8] is not None else None,
            "commission": float(row[9]) if row[9] is not None else None,
            "first_leg_cost": float(row[10]) if row[10] is not None else None,
            "last_mile_cost": float(row[11]) if row[11] is not None else None,
            "weight_kg": float(row[12]) if row[12] is not None else None,
            "cost_at_15_profit": float(row[13]) if row[13] is not None else None,
            "product_type": row[14] or "", "monthly_sales": row[15],
            "traffic_trend": row[16] or "",
        }
        rating, review_count, monthly_sales = row[5], row[6], row[15]
    finally:
        db.close()

    ai_result = asyncio.run(analyze_product_selection(product_data))
    if not ai_result:
        logger.warning(f"选品 {selection_id} 自动AI分析失败")
        return

    rating_score = _sel_calc_rating(rating, review_count)
    sales_score = _sel_calc_sales(monthly_sales)
    penalty_factor = _sel_calc_penalty(rating_score)
    traffic_score, traffic_score_result = _sel_calc_traffic(product_data.get("traffic_trend"))
    composite_score = _sel_calc_composite(penalty_factor, traffic_score, sales_score)

    db = SessionLocal()
    try:
        db.execute(_text("SET NAMES 'utf8mb4' COLLATE 'utf8mb4_unicode_ci'"))
        db.execute(_text("""
            UPDATE product_selections SET
                seasonality = :seasonality,
                infringement_analysis = :infringement_analysis,
                infringement_conclusion = :infringement_conclusion,
                traffic_score_result = :tsr, traffic_score = :ts,
                sales_score = :ss, rating_score = :rs,
                penalty_factor = :pf, composite_score = :cs,
                ai_raw_response = :raw, updated_at = NOW()
            WHERE id = :id
        """), {
            "id": selection_id,
            "seasonality": ai_result.get("seasonality", ""),
            "infringement_analysis": ai_result.get("infringement_analysis", ""),
            "infringement_conclusion": ai_result.get("infringement_conclusion", ""),
            "tsr": traffic_score_result, "ts": traffic_score,
            "ss": sales_score, "rs": rating_score,
            "pf": penalty_factor, "cs": composite_score,
            "raw": __import__("json").dumps(ai_result, ensure_ascii=False),
        })
        db.commit()
        logger.info(f"选品 {selection_id} 自动AI分析完成")
    except Exception as e:
        db.rollback()
        logger.error(f"选品 {selection_id} 自动AI分析写入失败: {e}")
    finally:
        db.close()


def recalc_product_selection_scores_job():
    """定时兜底：为未计算评分的选品记录补算，并对高分未分析的记录自动触发AI分析
    补算范围：
    1. traffic_score/result 为 NULL 的新记录（正常情况下新抓取入库时已实时计算）
    2. traffic_score=0 且 result 为空且 trend 已有值的记录（评分时抓取数据未落库，
       抢跑算成0分后被条件跳过、永久卡死的记录；trend 为空的重算结果不变，不重试）"""
    from database.database import SessionLocal
    from sqlalchemy import text
    import json

    LOCK_KEY = "daily_product_selection_recalc"
    db = SessionLocal()
    try:
        # AI 兜底批次可能持续较久，锁放宽到60分钟（默认30分钟不够）
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=60):
            db.close()
            return

        logger.info("========== 开始每日选品数据评分计算 ==========")

        # 查找待补算评分的记录（NULL新记录 + trend晚到导致的0分记录）
        query = text("""
            SELECT id, rating, review_count, monthly_sales, traffic_trend
            FROM product_selections
            WHERE deleted_at IS NULL
              AND (
                (traffic_score IS NULL OR traffic_score_result IS NULL)
                OR (traffic_score = 0
                    AND (traffic_score_result IS NULL OR traffic_score_result = '')
                    AND traffic_trend IS NOT NULL AND traffic_trend != '')
              )
        """)
        rows = db.execute(query).fetchall()

        if not rows:
            logger.info("没有需要计算评分的新选品数据")
        else:
            logger.info(f"发现 {len(rows)} 条待计算的选品记录")

        updated = 0
        for row in rows:
            rid = row[0]
            rating_score = _sel_calc_rating(row[1], row[2])
            sales_score = _sel_calc_sales(row[3])
            penalty_factor = _sel_calc_penalty(rating_score)
            traffic_score, traffic_result_json = _sel_calc_traffic(row[4])
            composite_score = _sel_calc_composite(penalty_factor, traffic_score, sales_score)

            db.execute(text("""
                UPDATE product_selections SET
                    traffic_score = :ts,
                    traffic_score_result = :tsr,
                    sales_score = :ss,
                    rating_score = :rs,
                    penalty_factor = :pf,
                    composite_score = :cs,
                    updated_at = NOW()
                WHERE id = :id
            """), {
                "id": rid,
                "ts": traffic_score,
                "tsr": traffic_result_json,
                "ss": sales_score,
                "rs": rating_score,
                "pf": penalty_factor,
                "cs": composite_score,
            })
            updated += 1

        db.commit()
        logger.info(f"========== 选品评分计算完成：共更新 {updated} 条记录 ==========")

        # 自动AI分析兜底：综合评分>=65 且未做过AI分析的记录（新抓取入库时已实时触发，此处处理历史/失败数据）
        pending_rows = db.execute(text("""
            SELECT id, tenant_id FROM product_selections
            WHERE deleted_at IS NULL
              AND composite_score IS NOT NULL AND composite_score >= 65
              AND (infringement_analysis IS NULL OR infringement_analysis = '')
        """)).fetchall()
        if pending_rows:
            logger.info(f"发现 {len(pending_rows)} 条高分选品待自动AI分析")
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=5) as pool:
                futures = [pool.submit(_auto_analyze_selection_task, r[0], r[1]) for r in pending_rows]
                for f in futures:
                    try:
                        f.result(timeout=900)
                    except Exception as e:
                        logger.error(f"选品自动AI分析任务异常: {e}")
            logger.info("========== 选品自动AI分析批次结束 ==========")
        else:
            logger.info("没有需要自动AI分析的高分选品记录")

    except Exception as e:
        logger.error(f"每日选品评分计算任务失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        db.rollback()
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


# ========== 选品费用字段重抓（佣金/头程/尾程/重量） ==========
# 卖家精灵利润计算接口：按站点市场ID查询ASIN的佣金(referralFee)/尾程(fbaFee)/重量
TOOL4SELLER_FBA_CALC_URL = "https://das-server.tool4seller.cn/ap/fba/calculate"
# 站点 -> (利润计算店铺marketplaceId, 币种)
SEL_FEE_MARKETPLACE_MAP = {
    "us": ("ATVPDKIKX0DER", "USD"),
    "de": ("A1PA6795UKMFR9", "EUR"),
    "uk": ("A1F83G8C2ARO7P", "GBP"),
}
# 亚马逊重量单位 -> kg 换算系数
WEIGHT_UNIT_TO_KG = {
    "kilograms": 1.0,
    "grams": 0.001,
    "pounds": 0.45359237,
    "ounces": 0.0283495231,
}
# 假数据检测阈值：接口按出口IP风控时，不同ASIN会返回同一产品的同一组费用（曾致全库被假值覆盖）
FAKE_FEE_SIG_ASIN_LIMIT = 20   # 同站点同一费用组合(佣金/尾程/重量)出现在 >=N 个不同ASIN上 → 判假
FAKE_FEE_SIG_STREAK_LIMIT = 6  # 连续N个不同ASIN返回完全相同费用组合 → 判假
# 假数据熔断后的冷却：命中假数据的当天，定时补缺不再重复触发（次日定时自动恢复；
# 手动「重新计算FBA利润」全量与勾选重算不受冷却限制，便于更换网络后立即验证）
_fba_fake_abort_day = None  # date：最近一次因假数据中止的日期


# ========== FBA利润重抓实时进度（内存态） ==========
# 定时补缺与手动全量共用同一进度；前端通过 GET /rescrape-fba-fees/progress 每2秒轮询展示。
# 仅反映本进程最近一次执行；多进程部署时进度各自维护，任务正确性由分布式锁保证。
_FBA_RESCRAPE_PROGRESS: dict = {
    "running": False, "full": False, "ids_count": 0,
    "total": 0, "done": 0, "updated": 0, "restored": 0,
    "hidden": 0, "nodata": 0, "failed": 0,
    "note": "", "started_at": None, "finished_at": None,
}
_fba_progress_lock = threading.Lock()


def reset_fba_rescrape_progress(full: bool = False, ids_count: int = 0):
    """任务启动时重置进度（running=True、计数清零），避免前端读到上一次的旧进度"""
    with _fba_progress_lock:
        _FBA_RESCRAPE_PROGRESS.update({
            "running": True, "full": full, "ids_count": ids_count,
            "total": 0, "done": 0, "updated": 0, "restored": 0,
            "hidden": 0, "nodata": 0, "failed": 0,
            "note": "", "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
        })


def _fba_rescrape_progress_set(**kw):
    with _fba_progress_lock:
        _FBA_RESCRAPE_PROGRESS.update(kw)


def _fba_rescrape_progress_add(**kw):
    """原子累加计数（done=已处理含失败，updated/hidden等为其细分）"""
    with _fba_progress_lock:
        for k, v in kw.items():
            _FBA_RESCRAPE_PROGRESS[k] = _FBA_RESCRAPE_PROGRESS.get(k, 0) + v


def get_fba_rescrape_progress() -> dict:
    """读取当前进度快照（供路由端进度接口返回）"""
    with _fba_progress_lock:
        return dict(_FBA_RESCRAPE_PROGRESS)


def _sel_site_key(site) -> str:
    """站点字符串归一化为 us/de/uk（与路由端 _normalize_site_key 一致）"""
    s = (site or "").lower()
    if "德" in (site or "") or "de" in s:
        return "de"
    if "英" in (site or "") or "uk" in s or "gb" in s:
        return "uk"
    return "us"


def _fetch_fx_to_cny_rates_safe() -> dict:
    """获取实时汇率（1外币兑人民币），失败返回空dict（复用路由端实现）"""
    try:
        from routers.product_selection import _get_cny_rates
        return _get_cny_rates() or {}
    except Exception as e:
        logger.warning(f"获取实时汇率失败，头程将跳过计算: {e}")
        return {}


def _notify_fba_fake_data_abort(tenant_ids, detail: dict, trigger_user_id: int = None):
    """FBA费用重抓检测到假数据自动中止 -> 写站内通知（小铃铛）给受影响租户管理员及触发人

    同一用户当天同名告警只发一次（定时任务每2小时触发，避免反复失败时刷屏）。
    自带 SessionLocal，异常内部消化，不影响主流程。
    """
    from database.database import SessionLocal
    from sqlalchemy import text as _text
    db = SessionLocal()
    try:
        recipients = {}
        for tid in sorted({int(t) for t in (tenant_ids or []) if t is not None}):
            admins = db.execute(_text("""
                SELECT DISTINCT u.id
                FROM users u
                LEFT JOIN roles r ON r.id = u.role_id AND r.deleted_at IS NULL
                WHERE u.tenant_id = :tid AND u.deleted_at IS NULL AND u.status = 'active'
                  AND (r.code IN ('admin', 'administrator') OR u.role IN ('admin', 'administrator'))
            """), {"tid": tid}).fetchall()
            for (uid,) in admins:
                recipients[int(uid)] = tid
        if trigger_user_id:
            row = db.execute(_text(
                "SELECT id, tenant_id FROM users "
                "WHERE id = :uid AND deleted_at IS NULL AND status = 'active'"
            ), {"uid": int(trigger_user_id)}).fetchone()
            if row:
                recipients.setdefault(int(row[0]), int(row[1]))

        title = "【告警】FBA利润重抓已自动中止：检测到接口返回假数据"
        content = (
            f"检测到卖家精灵FBA费用接口返回假数据（疑似出口IP被风控），本次重抓已自动报错中止：\n"
            f"· 异常特征：站点「{detail.get('site') or '-'}」有 {detail.get('count')} 个不同ASIN返回完全相同的费用组合"
            f"（佣金 {detail.get('commission')} / 尾程 {detail.get('last_mile_cost')} / 重量 {detail.get('weight_kg')}kg）\n"
            f"· 示例ASIN：{', '.join(detail.get('asins') or []) or '-'}\n"
            f"· 执行范围：{detail.get('scope') or '-'}，已处理 {detail.get('done')}/{detail.get('total')} 条\n"
            f"· 已回滚本次未提交的写入，选品数据未被假数据污染\n"
            f"· 触发时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"建议检查服务器出口IP是否被风控（或更换网络）后再重新触发「重新计算FBA利润」。"
        )
        today = datetime.now().strftime("%Y-%m-%d")
        rows = []
        for uid, tid in recipients.items():
            exists = db.execute(_text("""
                SELECT COUNT(*) FROM notifications
                WHERE tenant_id = :tid AND user_id = :uid AND title = :title AND DATE(created_at) = :today
            """), {"tid": tid, "uid": uid, "title": title, "today": today}).scalar()
            if exists:
                continue
            rows.append({"tid": tid, "uid": uid, "type": "warning", "title": title,
                         "content": content, "link": "/product-selection", "now": datetime.now()})
        if rows:
            db.execute(_text("""
                INSERT INTO notifications (tenant_id, user_id, type, title, content, link, created_at, updated_at)
                VALUES (:tid, :uid, :type, :title, :content, :link, :now, :now)
            """), rows)
            db.commit()
            logger.info(f"FBA假数据告警已写入小铃铛通知：{len(rows)} 人（user_ids={[r['uid'] for r in rows]}）")
        else:
            logger.info("FBA假数据告警：无新增通知对象（可能均已收到/无管理员）")
    except Exception as e:
        db.rollback()
        logger.warning(f"FBA假数据告警通知写入失败: {e}")
    finally:
        db.close()


def product_selection_fees_rescrape_job(limit: int = None, full: bool = False, ids: list = None,
                                        trigger_user_id: int = None):
    """重抓选品FBA利润字段（佣金/头程/尾程/重量）：
    - ids 指定时：仅重算指定记录（批量勾选触发，强制重算可见记录）
    - 否则：费用为空或为0的记录
    调用卖家精灵利润计算接口，接口频繁调用可能返回错误的0.0，因此任一字段为0时自动重试（最多3次，
    字段级取重试结果最大值）；重量按单位换算为kg，头程按公式自动计算
    （头程 = 重量 × 货代费用(元/kg) ÷ 汇率，汇率方向为 1外币 = X人民币）。

    显示规则（佣金/头程/尾程/重量任一为空或0则页面不显示，通过 deleted_at 实现）：
    - 补齐数据的记录：deleted_at 置空恢复显示
    - 3次重试均为0.0且记录费用不完整：写入 deleted_at 软删除隐藏，待后续重抓有数据时恢复
    - 已有完整数据的记录：只刷新，绝不清零或误删
    full=True（手动"重新计算FBA利润"按钮触发）：刷新全部记录，而不只是缺失记录

    假数据自动熔断：接口按出口IP风控时会对不同ASIN返回同一产品的相同费用，
    检测到同一费用组合出现在多个不同ASIN（或连续命中）即自动报错中止本次抓取，
    回滚未提交写入，并写站内小铃铛告警通知管理员与触发人。"""
    global _fba_fake_abort_day
    import requests
    from database.database import SessionLocal
    from sqlalchemy import text

    LOCK_KEY = "product_selection_fees_rescrape"
    # 重置实时进度（前端进度接口轮询展示；定时补缺与手动全量共用）
    reset_fba_rescrape_progress(full=full, ids_count=len(ids) if ids else 0)
    db = SessionLocal()
    locked = False
    try:
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=240):
            _fba_rescrape_progress_set(
                running=False,
                note="其他进程正在执行FBA利润重抓，本次触发已跳过",
                finished_at=datetime.now().isoformat(timespec="seconds"),
            )
            return
        locked = True

        # 假数据冷却：当天已因假数据中止过，定时补缺不再重复触发（次日定时自动恢复）。
        # 手动「重新计算FBA利润」（full）与勾选重算（ids）不受限，便于更换网络后立即验证
        if not full and not ids and _fba_fake_abort_day == datetime.now().date():
            _fba_rescrape_progress_set(
                running=False,
                note="上次因接口返回假数据已中止，今日冷却中，明日定时再重试",
                finished_at=datetime.now().isoformat(timespec="seconds"),
            )
            logger.info("选品FBA利润重抓：假数据冷却中（今日已中止过），本次定时补缺跳过")
            return

        # 目标集：ids 指定=仅重算勾选记录（强制，仅可见记录）；
        # full=全部记录刷新；常规=费用不完整记录补抓
        extra_params: dict = {}
        if ids:
            id_list = [int(i) for i in ids if i]
            if not id_list:
                logger.info("选品FBA利润重抓：未指定有效记录ID，跳过")
                return
            ph = ", ".join(f":rid{i}" for i in range(len(id_list)))
            where_sql = f"id IN ({ph}) AND deleted_at IS NULL"
            extra_params = {f"rid{i}": v for i, v in enumerate(id_list)}
        else:
            incomplete_cond = """(
                  (commission IS NULL OR commission = 0)
               OR (first_leg_cost IS NULL OR first_leg_cost = 0)
               OR (last_mile_cost IS NULL OR last_mile_cost = 0)
               OR (weight_kg IS NULL OR weight_kg = 0)
            )"""
            where_sql = f"(deleted_at IS NULL OR {incomplete_cond})" if full else incomplete_cond
        limit_sql = " LIMIT :limit" if limit else ""
        rows = db.execute(text(f"""
            SELECT id, site, asin, commission, first_leg_cost, last_mile_cost,
                   weight_kg, scrape_rate, realtime_rate, deleted_at, price, tenant_id
            FROM product_selections
            WHERE asin IS NOT NULL AND asin != '' AND {where_sql}{limit_sql}
        """), {**extra_params, **({"limit": limit} if limit else {})}).fetchall()

        if not rows:
            _fba_rescrape_progress_set(
                running=False, note="没有需要重抓的记录",
                finished_at=datetime.now().isoformat(timespec="seconds"),
            )
            logger.info("选品FBA利润重抓：没有需要处理的记录")
            return

        logger.info(f"========== 开始选品FBA利润重抓（full={full}）：共 {len(rows)} 条 ==========")
        _fba_rescrape_progress_set(total=len(rows))
        tenant_ids = sorted({int(r[11]) for r in rows if r[11] is not None})
        fresh_rates = None  # 懒加载：仅当记录缺有效汇率时才抓一次实时汇率
        updated = hidden = restored = failed = nodata = 0
        # 假数据检测状态：同一(站点,佣金,尾程,重量)组合命中的不同ASIN集合 / 连续命中序列
        fake_sig_asins = {}
        streak_sig = None
        streak_asins = set()
        aborted_fake = None  # 命中假数据时记录详情，任务中止并告警

        # 并行抓取接口数据（网络IO密集），DB写入仍在主线程串行执行（Session非线程安全）
        # 接口按公网IP风控：高并发会触发降级，对所有ASIN返回同一产品的假数据
        # （2026-12-18曾致5530条佣金/头程/尾程/重量/售价被同一组假值覆盖），必须保持低并发
        MAX_WORKERS = 2

        def _fetch_fees(marketplace_id: str, asin: str) -> tuple:
            """调用接口：任一字段为0则重试，最多3次，字段级取重试结果最大值
            返回 (佣金, 尾程, 重量kg, 售价amount, 是否有有效响应)"""
            best_referral = best_fba = best_weight_kg = best_amount = 0.0
            has_valid_response = False
            for attempt in range(3):
                try:
                    resp = requests.get(
                        TOOL4SELLER_FBA_CALC_URL,
                        params={"marketplaceId": marketplace_id, "asin": asin, "amount": "0.00"},
                        timeout=20,
                        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
                    )
                    resp.raise_for_status()
                    payload = resp.json() or {}
                    # status!=1（如限频/错误）视为请求失败，不算"无数据"，避免误隐藏
                    if payload.get("status") != 1:
                        raise ValueError(f"接口状态异常: {payload.get('msg') or payload}")
                    content = payload.get("content") or {}
                except Exception:
                    time.sleep(1)
                    continue
                has_valid_response = True
                referral = float(content.get("referralFee") or 0)  # 佣金（站点货币）
                fba = float(content.get("fbaFee") or 0)            # 尾程配送费（站点货币）
                unit = (content.get("weightUnits") or "").lower()
                w = round(float(content.get("weight") or 0)
                          * WEIGHT_UNIT_TO_KG.get(unit, 1.0), 3)
                amount = float(content.get("amount") or 0)         # 亚马逊最新售价（站点货币）
                best_referral = max(best_referral, referral)
                best_fba = max(best_fba, fba)
                best_weight_kg = max(best_weight_kg, w)
                best_amount = max(best_amount, amount)
                if best_referral > 0 and best_fba > 0 and best_weight_kg > 0 and best_amount > 0:
                    break  # 已取到完整数据
                time.sleep(1)  # 0.0可能是限频导致的错误数据，稍候重试
            return best_referral, best_fba, best_weight_kg, best_amount, has_valid_response

        from concurrent.futures import ThreadPoolExecutor, as_completed
        # 流式抓写：8线程并行调接口（网络IO密集），主线程每收到一个结果立即计算并写库
        # （Session非线程安全，DB写入只在主线程）。相比"全部抓完再写"：
        # 1) 写库连接持续活跃不会空闲断连（此前"先抓完再写"曾因~15分钟空闲导致2013 Lost connection，
        #    pool_pre_ping只在取连接时校验，救不了一直握着死连接的旧Session）
        # 2) 每200条分批提交，中途失败已提交的不丢
        write_db = SessionLocal()
        try:
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
                futures = {}
                for row in rows:
                    marketplace_id, _ = SEL_FEE_MARKETPLACE_MAP[_sel_site_key(row[1])]
                    futures[pool.submit(_fetch_fees, marketplace_id, row[2])] = row
                done = 0
                for fut in as_completed(futures):
                    row = futures[fut]
                    done += 1
                    try:
                        best_referral, best_fba, best_weight_kg, best_amount, has_valid_response = fut.result()
                    except Exception as e:
                        logger.warning(f"选品 {row[0]}（{row[2]}）抓取线程异常: {e}")
                        failed += 1
                        _fba_rescrape_progress_add(done=1, failed=1)
                        continue
                    if not has_valid_response:
                        failed += 1  # 网络异常无法确认数据，不写不改
                        _fba_rescrape_progress_add(done=1, failed=1)
                        continue

                    # 假数据检测：接口被风控时会针对不同ASIN返回同一产品的相同费用
                    # （2026-12-18曾致全库被同一组假值覆盖）。一旦命中立即中止整个任务，
                    # 不再继续抓取/写入，回滚未提交写入并发小铃铛告警（见下方 aborted_fake 处理）
                    site_k = _sel_site_key(row[1])
                    if best_referral > 0 and best_fba > 0 and best_weight_kg > 0:
                        sig = (site_k, round(best_referral, 2), round(best_fba, 2),
                               round(best_weight_kg, 3))
                        sig_asins = fake_sig_asins.setdefault(sig, set())
                        sig_asins.add(row[2])
                        if sig == streak_sig:
                            streak_asins.add(row[2])
                        else:
                            streak_sig, streak_asins = sig, {row[2]}
                        if (len(sig_asins) >= FAKE_FEE_SIG_ASIN_LIMIT
                                or len(streak_asins) >= FAKE_FEE_SIG_STREAK_LIMIT):
                            aborted_fake = {
                                "site": row[1],
                                "commission": round(best_referral, 2),
                                "last_mile_cost": round(best_fba, 2),
                                "weight_kg": round(best_weight_kg, 3),
                                "count": max(len(sig_asins), len(streak_asins)),
                                "asins": sorted(sig_asins)[:5],
                                "done": done,
                                "total": len(rows),
                                "scope": (f"勾选的 {len(ids)} 条" if ids else
                                          ("全部选品" if full else "费用缺失记录（定时补缺）")),
                            }
                            logger.error(
                                f"检测到FBA接口返回假数据，自动中止本次重抓：站点「{row[1]}」"
                                f"{aborted_fake['count']} 个不同ASIN返回同一费用组合"
                                f"（佣金{aborted_fake['commission']}/尾程{aborted_fake['last_mile_cost']}/"
                                f"重量{aborted_fake['weight_kg']}kg），已处理 {done}/{len(rows)}"
                            )
                            for f in futures:
                                f.cancel()  # 取消队列中尚未执行的请求，尽快停止抓取
                            break

                    key = _sel_site_key(row[1])
                    currency = SEL_FEE_MARKETPLACE_MAP[key][1]
                    updates = {}
                    if best_referral > 0:
                        updates["commission"] = round(best_referral, 2)
                    if best_fba > 0:
                        updates["last_mile_cost"] = round(best_fba, 2)
                    if best_weight_kg > 0:
                        updates["weight_kg"] = best_weight_kg
                    if best_amount > 0:
                        updates["price"] = round(best_amount, 2)  # 亚马逊最新售价（不参与完整性判断，缺价不隐藏）

                    # 头程自动计算：重量 × 货代费用(元/kg) ÷ 汇率；接口无重量时用库内已有重量
                    # 有效汇率：1外币兑人民币恒大于1，<=1视为无效/旧方向数据（供头程与进货价上限共用）
                    rate = next((float(c) for c in (row[8], row[7])
                                 if c is not None and float(c) > 1), None)
                    if rate is None:
                        if fresh_rates is None:
                            fresh_rates = _fetch_fx_to_cny_rates_safe()
                        rate = (fresh_rates or {}).get(currency) or None
                        if rate:
                            updates["realtime_rate"] = rate  # 记录使用的实时汇率，供后续重算
                    eff_weight = best_weight_kg if best_weight_kg > 0 else (float(row[6]) if row[6] else 0)
                    if eff_weight > 0 and rate:
                        fee_per_kg = 30.0 if key == "us" else 25.0
                        updates["first_leg_cost"] = round(eff_weight * fee_per_kg / rate, 3)

                    # "进货价（需低于）"：15%假设毛利反推上限（售价/费用变化后同步刷新）
                    try:
                        from routers.product_selection import _calc_cost_cap
                        eff_price = best_amount if best_amount > 0 else (float(row[10]) if row[10] else 0)
                        eff_comm = best_referral if best_referral > 0 else (float(row[3]) if row[3] else 0)
                        eff_last = best_fba if best_fba > 0 else (float(row[5]) if row[5] else 0)
                        eff_first = updates.get("first_leg_cost") or (float(row[4]) if row[4] else 0)
                        cap = _calc_cost_cap(eff_price, rate, eff_comm, eff_first, eff_last, key)
                        if cap:
                            updates["cost_at_15_profit"] = cap
                    except Exception as cap_err:
                        logger.warning(f"选品 {row[0]} 进货价上限计算失败: {cap_err}")

                    # 完整性判断：佣金/头程/尾程/重量四项均>0才显示，否则软删除隐藏（待有数据时恢复）
                    def _eff(col, db_val):
                        return float(updates[col]) if col in updates else (float(db_val) if db_val is not None else 0.0)
                    complete = (_eff("commission", row[3]) > 0
                                and _eff("first_leg_cost", row[4]) > 0
                                and _eff("last_mile_cost", row[5]) > 0
                                and _eff("weight_kg", row[6]) > 0)

                    set_parts = [f"{k} = :{k}" for k in updates]
                    if complete:
                        set_parts.append("deleted_at = NULL")  # 恢复显示（对未删除记录无影响）
                        if row[9] is not None:
                            restored += 1
                            _fba_rescrape_progress_add(restored=1)
                    else:
                        if best_referral <= 0 and best_fba <= 0 and best_weight_kg <= 0:
                            nodata += 1  # 3次有效响应均为0.0，确认无数据
                            _fba_rescrape_progress_add(nodata=1)
                        set_parts.append("deleted_at = NOW()")  # 软删除隐藏，后续重抓有数据会恢复
                        if row[9] is None:
                            hidden += 1
                            _fba_rescrape_progress_add(hidden=1)
                    set_parts.append("updated_at = NOW()")

                    write_db.execute(text(
                        f"UPDATE product_selections SET {', '.join(set_parts)} WHERE id = :id"
                    ), {**updates, "id": row[0]})
                    updated += 1
                    _fba_rescrape_progress_add(done=1, updated=1)
                    if updated % 200 == 0:
                        write_db.commit()  # 分批提交，中途失败已提交的不丢
                    if done % 50 == 0 or done == len(rows):
                        logger.info(f"FBA利润重抓进度: 已处理 {done}/{len(rows)}，已写入 {updated}")
            if aborted_fake is None:
                write_db.commit()
            else:
                write_db.rollback()  # 回滚未提交批次：假数据结果不落库
        finally:
            write_db.close()

        if aborted_fake is not None:
            # 检测到假数据 -> 自动报错中止，并发站内小铃铛通知（受影响租户管理员 + 触发人）
            _fba_fake_abort_day = datetime.now().date()  # 当天冷却：定时补缺不再重复触发
            note = (
                f"检测到接口返回假数据（疑似IP被风控）：{aborted_fake['count']} 个不同ASIN返回同一组费用"
                f"（佣金{aborted_fake['commission']}/尾程{aborted_fake['last_mile_cost']}/"
                f"重量{aborted_fake['weight_kg']}kg），已自动中止本次重抓并回滚未提交数据"
            )
            logger.error(f"========== 选品FBA利润重抓已自动中止：{note} ==========")
            _fba_rescrape_progress_set(
                running=False, note=note,
                finished_at=datetime.now().isoformat(timespec="seconds"),
            )
            try:
                _notify_fba_fake_data_abort(
                    tenant_ids, aborted_fake, trigger_user_id=trigger_user_id,
                )
            except Exception as notify_err:
                logger.warning(f"FBA假数据告警小铃铛通知写入失败: {notify_err}")
            return

        logger.info(
            f"========== 选品FBA利润重抓完成：更新 {updated}"
            f"（恢复显示 {restored}，隐藏 {hidden}），确认无数据 {nodata}，请求失败 {failed} =========="
        )
        _fba_rescrape_progress_set(
            running=False, finished_at=datetime.now().isoformat(timespec="seconds"),
        )
    except Exception as e:
        db.rollback()
        logger.error(f"选品FBA利润重抓任务失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        _fba_rescrape_progress_set(
            running=False, note=f"重抓任务异常: {e}",
            finished_at=datetime.now().isoformat(timespec="seconds"),
        )
    finally:
        if locked:
            release_distributed_lock(db, LOCK_KEY)
        db.close()


def fba_infill_notify_job():
    """每天 9:30：检查 FBA 在途信息（发货日期/运输方式）缺失并通知仓库角色

    与导入后的即时提醒共用同一实现；按天去重保证两次触发一天只发一条。
    定时场景没有 feishu_data，文案走中性表述（不区分「飞书无记录」与「字段未填」）。
    """
    logger.info("========== 开始检查 FBA 在途信息补填 ==========")
    try:
        from services.fba_inbound_fill_notifier import notify_missing_fba_info
        result = notify_missing_fba_info()
        logger.info("FBA在途补填通知(定时): %s", result)
    except Exception as e:
        logger.warning("FBA在途补填通知(定时)失败: %s", e)
    logger.info("========== 检查结束 ==========")


def grade_refresh_job():
    """每月 3 号 06:30：按上月销量重算产品等级池（各租户，幂等重跑）

    设计文档：docs/plans/2026-11-24_产品月销量等级体系_完整实现方案.md
    - 分布式锁防多实例并发；同 period 重跑 = 先删后插，结果幂等。
    - 失败快速重试 2 次（数据库瞬时抖动），仍失败 → 站内通知 admin + 当日 18:00 兜底。
    """
    from database.database import SessionLocal
    from sqlalchemy import text
    import time as _time
    from services.grade_service import (
        recompute_grades, get_current_period, notify_grade_failure,
    )

    logger.info("========== 开始月销量等级池更新 ==========")
    db = SessionLocal()
    try:
        period = get_current_period()
        tenant_ids = [r[0] for r in db.execute(
            text("SELECT id FROM tenants WHERE deleted_at IS NULL")).fetchall()]
        for tid in tenant_ids:
            lock_key = f"grade_recompute_{tid}"
            if not acquire_distributed_lock(db, lock_key, timeout_minutes=30):
                logger.warning("等级池更新: 租户 %s 未获取到锁，跳过", tid)
                continue
            result = {"ok": False, "error": "未执行"}
            for attempt in range(3):
                try:
                    result = recompute_grades(db, tid, period, computed_by="scheduler")
                except Exception as e:  # noqa: BLE001
                    result = {"ok": False, "error": str(e)}
                    try:
                        db.rollback()
                    except Exception:
                        pass
                if result.get("ok"):
                    break
                if attempt < 2:
                    _time.sleep(10)
            if result.get("ok"):
                logger.info("等级池更新: 租户 %s period=%s 行=%s 分布=%s",
                            tid, period, result.get("rows"), result.get("distribution"))
            else:
                logger.error("等级池更新: 租户 %s period=%s 失败: %s（已通知 admin）",
                             tid, period, result.get("error"))
                notify_grade_failure(tid, period, result.get("error", "未知错误"))
            release_distributed_lock(db, lock_key)
    except Exception as e:  # noqa: BLE001
        logger.error("等级池更新 job 异常: %s", e)
    finally:
        db.close()
    logger.info("========== 月销量等级池更新结束 ==========")


def grade_refresh_fallback_job():
    """每月 3 号 18:00：等级池兜底重算（当期已生成则直接跳过，避免重复计算）"""
    from database.database import SessionLocal
    from services.grade_service import get_current_period, get_current_grade_period
    from sqlalchemy import text

    db = SessionLocal()
    missing = []
    try:
        period = get_current_period()
        tenant_ids = [r[0] for r in db.execute(
            text("SELECT id FROM tenants WHERE deleted_at IS NULL")).fetchall()]
        for tid in tenant_ids:
            cur, _ = get_current_grade_period(db, tid)
            if cur != period:
                missing.append(tid)
                logger.warning("等级池兜底: 租户 %s 当期 %s 未生成（当前 %s）", tid, period, cur)
    finally:
        db.close()
    if missing:
        grade_refresh_job()
    else:
        logger.info("等级池兜底: 各租户当期均已生成，无需重算")


def check_overdue_purchase_orders_job():
    """每天早上9点：检查已审批超14天仍未完成入库的采购单，通知相关人员"""
    from database.database import SessionLocal
    from sqlalchemy import text
    from datetime import datetime, date, timedelta

    logger.info("========== 开始检查超期未入库采购单 ==========")

    db = SessionLocal()
    try:
        today = date.today()
        cutoff_date = today - timedelta(days=14)

        # 查询已审批超过14天但状态未完成的采购单
        overdue_orders = db.execute(text("""
            SELECT po.id, po.order_number, po.tenant_id, po.status, po.approved_at,
                   po.created_by, po.approved_by, po.total_amount
            FROM purchase_orders po
            WHERE po.deleted_at IS NULL
              AND po.approved_at IS NOT NULL
              AND DATE(po.approved_at) <= :cutoff_date
              AND po.status NOT IN ('completed', 'cancelled')
            ORDER BY po.tenant_id, po.approved_at ASC
        """), {"cutoff_date": cutoff_date}).fetchall()

        if not overdue_orders:
            logger.info("没有超期未入库的采购单")
            logger.info("========== 检查结束 ==========")
            return

        logger.info(f"发现 {len(overdue_orders)} 个超期未入库的采购单")

        notification_rows = []
        for order in overdue_orders:
            order_id = order[0]
            order_number = order[1]
            tenant_id = order[2]
            status = order[3]
            approved_at = order[4]
            created_by = order[5]
            approved_by = order[6]
            total_amount = float(order[7]) if order[7] else 0

            # 计算已过天数
            days_passed = (today - approved_at.date()).days if approved_at else 0

            # 检查今天是否已发送过该订单的通知
            existing = db.execute(text("""
                SELECT COUNT(*) FROM notifications
                WHERE type = 'warning'
                  AND title LIKE :title_pattern
                  AND DATE(created_at) = :today
            """), {
                "title_pattern": f"%超期未入库提醒%{order_number}%",
                "today": today.isoformat()
            }).scalar()
            if existing > 0:
                logger.info(f"采购单 {order_number} 今天已通知过，跳过")
                continue

            # 查询已入库情况
            received_items = db.execute(text("""
                SELECT COALESCE(SUM(ioi.quantity), 0) as received_qty
                FROM inbound_order_items ioi
                JOIN inbound_orders io ON io.id = ioi.inbound_order_id AND io.deleted_at IS NULL
                WHERE io.purchase_order_id = :po_id
                  AND io.status = 'confirmed'
                  AND ioi.deleted_at IS NULL
            """), {"po_id": order_id}).fetchone()
            received_qty = int(received_items[0]) if received_items and received_items[0] else 0

            # 查询采购单总数量
            total_ordered = db.execute(text("""
                SELECT COALESCE(SUM(quantity), 0) as total_qty,
                       COALESCE(SUM(received_quantity), 0) as total_received
                FROM purchase_order_items
                WHERE purchase_order_id = :po_id AND deleted_at IS NULL
            """), {"po_id": order_id}).fetchone()
            total_qty = int(total_ordered[0]) if total_ordered else 0
            total_received = int(total_ordered[1]) if total_ordered and total_ordered[1] else 0

            # 获取产品明细
            items = db.execute(text("""
                SELECT poi.quantity, poi.received_quantity, p.name as product_name
                FROM purchase_order_items poi
                LEFT JOIN products p ON p.id = poi.product_id AND p.deleted_at IS NULL
                WHERE poi.purchase_order_id = :po_id AND poi.deleted_at IS NULL
            """), {"po_id": order_id}).fetchall()

            item_details = []
            not_received_items = []
            for item in items:
                ordered = int(item[0])
                received = int(item[1])
                product_name = item[2] or "未知产品"
                item_details.append(f"{product_name}(已订{ordered}/已收{received})")
                if received < ordered:
                    not_received_items.append(f"{product_name}(缺{ordered - received}件)")

            # 如果已入库数量 >= 采购数量，说明已完成入库，跳过
            if received_qty >= total_qty:
                logger.info(f"采购单 {order_number} 已全部入库({received_qty}/{total_qty})，跳过")
                continue

            # 构建通知内容
            status_label = {
                'approved': '已审批',
                'purchased': '已采购',
                'partial_received': '部分收货',
            }.get(status, status)

            title = f"超期未入库提醒 - 采购单 {order_number}"

            item_summary = "、".join(item_details[:3])
            if len(item_details) > 3:
                item_summary += f" 等{len(item_details)}项"

            missing_summary = "、".join(not_received_items[:3]) if not_received_items else "全部未入库"

            content = (
                f"采购单「{order_number}」已审批{days_passed}天(状态:{status_label})，"
                f"仍有商品未完成入库。\n"
                f"明细: {item_summary}\n"
                f"待入库: {missing_summary}\n"
                f"总金额: ¥{total_amount:.2f}"
            )

            notified_user_ids = set()
            if created_by:
                notified_user_ids.add(created_by)
            if approved_by:
                notified_user_ids.add(approved_by)

            for user_id in notified_user_ids:
                exists = db.execute(text("""
                    SELECT COUNT(*) FROM notifications
                    WHERE tenant_id = :tid AND user_id = :uid AND title = :title
                      AND created_at >= DATE_SUB(NOW(), INTERVAL 5 MINUTE)
                """), {"tid": tenant_id, "uid": user_id, "title": title}).scalar()
                if exists > 0:
                    logger.info(f"  用户 ID={user_id} 已在5分钟内收到相同通知，跳过")
                    continue
                notification_rows.append({
                    "tid": tenant_id,
                    "tenant_id": tenant_id,
                    "uid": user_id,
                    "title": title,
                    "content": content
                })

            logger.info(
                f"采购单 {order_number}: 已过{days_passed}天, "
                f"已入库{received_qty}/{total_qty}, "
                f"通知{len(notified_user_ids)}人"
            )

        if notification_rows:
            try:
                db.execute(text("""
                    INSERT INTO notifications (tenant_id, user_id, type, title, content, link)
                    VALUES (:tid, :uid, 'warning', :title, :content, '/purchase')
                """), notification_rows)
                logger.info(f"批量写入 {len(notification_rows)} 条超期采购单通知")
            except Exception as e:
                logger.error(f"批量写入通知失败: {e}")
                db.rollback()
                return

        db.commit()
        logger.info(f"========== 检查完成！共 {len(overdue_orders)} 个超期采购单，发送 {len(notification_rows)} 条通知 ==========")

    except Exception as e:
        logger.error(f"超期采购单检查任务失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        db.rollback()
    finally:
        db.close()


def cleanup_expired_ad_data_job():
    """每天凌晨3点：清理超过保留期的广告数据（7张表分批硬删除）

    - 通过 ad_retention_service.cleanup_expired_data 执行
    - 使用独立 db session，异常仅记录日志
    - 不传 tenant_id，清理所有租户的过期数据
    """
    from database.database import SessionLocal

    logger.info("========== 开始执行广告数据清理任务 ==========")
    db = SessionLocal()
    try:
        from services.ad_retention_service import cleanup_expired_data
        result = cleanup_expired_data(db, tenant_id=None)
        logger.info(
            f"广告数据清理任务完成 cutoff_date={result.get('cutoff_date')} "
            f"total_deleted={result.get('total_deleted', 0)} "
            f"success={result.get('success_count', 0)} "
            f"failed={result.get('failed_count', 0)}"
        )
        for tbl in result.get("tables", []):
            err_msg = tbl.get("error")
            logger.info(
                f"  表 {tbl.get('table')}: 删除 {tbl.get('deleted', 0)} 条 "
                + (f"错误: {err_msg}" if err_msg else "成功")
            )
    except Exception as e:
        logger.error(f"广告数据清理任务失败: {e}", exc_info=True)
        import traceback
        logger.error(traceback.format_exc())
    finally:
        db.close()
        logger.info("========== 广告数据清理任务执行结束 ==========")


# ==================== 媒体缺失检测（每周） ====================

def media_gap_scan_job():
    """每周媒体缺失检测：扫描在售产品 ASIN 的图片/视频/A+，按配置自动建「待提交」任务。"""
    from database.database import SessionLocal
    from services import media_gap_service as gap
    from config import get_settings
    from sqlalchemy import text

    tenant_id = getattr(get_settings(), "OVERSEAS_SYNC_TENANT_ID", 1) or 1
    LOCK_KEY = f"media_gap_scan:{tenant_id}"
    db = SessionLocal()
    try:
        cfg = gap.get_config(db, tenant_id)
        if not cfg.get("enabled"):
            logger.info("媒体缺失检测已关闭（系统设置-定时任务设置），跳过")
            return
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=2880):
            logger.info("其他进程正在执行媒体缺失检测，跳过")
            return
        # 任务级防重：多实例（正式 + 开发环境）连同一库时，分布式锁竞态可能失效，
        # 已有 running 的整批检测就不再新建批次，避免双批次并发爬 Amazon 互相触发验证码。
        # 僵尸批次（结果 10 分钟未推进）不算，仍允许新建，旧批次由人工补测兜底。
        running = db.execute(text("""
            SELECT r.id, r.trigger_type,
                   (SELECT MAX(c.checked_at) FROM media_check_results c
                    WHERE c.run_id = r.id) AS last_at
            FROM media_check_runs r
            WHERE r.tenant_id = :tid AND r.status = 'running'
              AND r.trigger_type <> 'manual_patch'
            ORDER BY r.id DESC LIMIT 1
        """), {"tid": tenant_id}).fetchone()
        if running:
            from datetime import datetime, timedelta
            last_at = running[2] or db.execute(text(
                "SELECT started_at FROM media_check_runs WHERE id = :rid"
            ), {"rid": running[0]}).scalar()
            progressing = bool(last_at and last_at >= datetime.now() - timedelta(minutes=10))
            if progressing:
                logger.info(f"媒体缺失检测：批次 {running[0]}（{running[1]}）仍在进行中，跳过本次触发")
                return
            logger.warning(f"媒体缺失检测：发现僵尸批次 {running[0]}（最后推进 {last_at}），跳过本次触发，请人工处理")
        targets = gap.build_targets(db, tenant_id, cfg.get("scope", "active"))
        if not targets:
            logger.info("媒体缺失检测：没有可检测的目标")
            return
        run_id = gap.create_run(db, tenant_id, "schedule", total_targets=len(targets))
        logger.info(f"========== 开始每周媒体缺失检测 run={run_id}，目标 {len(targets)} ==========")
        gap.start_scan(tenant_id, run_id, targets,
                       workers=int(cfg.get("workers") or 6),
                       auto_create=bool(cfg.get("auto_create")), wait=True)
        logger.info(f"========== 媒体缺失检测结束 run={run_id} ==========")
    except Exception as e:
        logger.error(f"媒体缺失检测任务失败: {e}", exc_info=True)
    finally:
        release_distributed_lock(db, LOCK_KEY)
        db.close()


# ==================== 定时任务配置应用（系统设置页） ====================

def push_e_grade_page_info_job():
    """每月3号0点：筛选当前期月销量等级为E的页面优化记录，推送到飞书待评分队列。

    与页面优化机器人「提交待评分队列」同源：发送后标记 pending_rating=1，
    避免下月重复推送已入队的记录。等级匹配口径与列表页一致：
    优先 (asin, account) 精确匹配，该 ASIN 在等级池仅一行时回退按 ASIN 匹配。
    """
    import httpx
    from database.database import SessionLocal
    from sqlalchemy import text as _text
    from sqlalchemy import bindparam
    from config import get_settings as _get_settings

    logger.info("========== 开始推送E等级记录到待评分队列 ==========")
    webhook_url = _get_settings().FEISHU_PAGE_INFO_WEBHOOK_URL
    if not webhook_url:
        logger.error("FEISHU_PAGE_INFO_WEBHOOK_URL 未配置，E等级推送跳过")
        return

    db = SessionLocal()
    try:
        # 遍历存在页面优化记录的租户，按当前期等级池筛选E等级
        tenant_rows = db.execute(_text(
            "SELECT DISTINCT tenant_id FROM product_page_info"
        )).fetchall()
        total_sent = 0
        for (tenant_id,) in tenant_rows:
            period_row = db.execute(_text(
                "SELECT MAX(period) FROM product_sales_grades "
                "WHERE tenant_id = :tid AND deleted_at IS NULL"
            ), {"tid": tenant_id}).scalar()
            if not period_row:
                logger.info(f"租户 {tenant_id} 等级池未生成，跳过")
                continue

            rows = db.execute(_text("""
                SELECT ppi.id, ppi.sku, ppi.asin, ppi.store, ppi.title,
                       ppi.bullet_points, ppi.keywords, ppi.image_count,
                       ppi.product_description, ppi.price
                FROM product_page_info ppi
                JOIN (
                    SELECT asin, account, grade,
                           COUNT(*) OVER (PARTITION BY asin) AS total_cnt
                    FROM product_sales_grades
                    WHERE tenant_id = :tid AND period = :period AND deleted_at IS NULL
                ) g ON g.grade = 'E'
                   AND g.asin = ppi.asin
                   AND (g.account = ppi.store OR g.total_cnt = 1)
                WHERE ppi.tenant_id = :tid
                  AND (ppi.pending_rating IS NULL OR ppi.pending_rating = 0)
                  AND (ppi.eliminated IS NULL OR ppi.eliminated = 0)
                  AND (ppi.full_rating_count IS NULL OR ppi.full_rating_count <= 2)
            """), {"tid": tenant_id, "period": period_row}).fetchall()

            if not rows:
                logger.info(f"租户 {tenant_id} 当前期({period_row})无E等级待推送记录")
                continue

            logger.info(f"租户 {tenant_id} 当前期({period_row})E等级待推送 {len(rows)} 条")
            sent_ids = []
            with httpx.Client(timeout=10.0) as client:
                for row in rows:
                    m = row._mapping
                    payload = {
                        "sku": m["sku"] or "",
                        "asin": m["asin"] or "",
                        "店铺": m["store"] or "",
                        "标题": m["title"] or "",
                        "五点描述": m["bullet_points"] or "",
                        "关键词": m["keywords"] or "",
                        "图片数": str(m["image_count"]) if m["image_count"] else "0",
                        "产品描述": m["product_description"] or "",
                        "价格": m["price"] or "",
                        "数据库ID": str(m["id"]),
                    }
                    try:
                        resp = client.post(webhook_url, json=payload,
                                           headers={"Content-Type": "application/json"})
                        if resp.status_code < 300:
                            sent_ids.append(m["id"])
                            total_sent += 1
                        else:
                            logger.error(f"E等级推送失败 id={m['id']} 飞书响应 {resp.status_code}")
                    except Exception as send_err:
                        logger.error(f"E等级推送异常 id={m['id']}: {send_err}")

            # 只标记发送成功的记录为待评分，避免下月重复推送；
            # feishu_pushed=1 防止全量评分流水线 notify_feishu 阶段重复推送
            if sent_ids:
                db.execute(
                    _text("UPDATE product_page_info SET pending_rating = 1, feishu_pushed = 1 WHERE id IN :ids")
                    .bindparams(bindparam("ids", expanding=True)),
                    {"ids": sent_ids},
                )
                db.commit()

        logger.info(f"========== E等级推送结束，共发送 {total_sent} 条 ==========")
    except Exception as e:
        logger.error(f"E等级推送任务失败: {e}", exc_info=True)
    finally:
        db.close()


def social_security_monthly_job():
    """每月10号自动生成当月社保公积金缴纳明细（沿用上月明细）并生成普通报销单走报销审批流程"""
    db = None
    lock_key = "social_security_monthly"
    try:
        from datetime import datetime as _dt
        from database.database import SessionLocal
        from sqlalchemy import text
        from routers import oa_ext

        db = SessionLocal()
        if not acquire_distributed_lock(db, lock_key, timeout_minutes=30):
            return
        month = _dt.now().strftime("%Y-%m")
        tenants = [r[0] for r in db.execute(text(
            "SELECT DISTINCT tenant_id FROM users WHERE tenant_id IS NOT NULL "
            "AND deleted_at IS NULL AND status = 'active'"
        )).fetchall()]
        for tenant_id in tenants:
            try:
                res = generate_social_security_month(db, oa_ext, tenant_id, month)
                db.commit()
                if res:
                    logger.info(
                        f"[社保月度自动生成] 租户 {tenant_id} {month} 生成明细 {res['inserted']} 条，"
                        f"报销单 #{res['reimbursement_id']}，审批实例 #{res['instance_id']}，"
                        f"共 {res['total_count']} 人 / 合计 {res['total_amount']:.2f} 元"
                    )
            except Exception as e:
                db.rollback()
                logger.error(f"[社保月度自动生成] 租户 {tenant_id} 失败: {e}", exc_info=True)
    except Exception as e:
        logger.error(f"[社保月度自动生成] 任务执行失败: {e}", exc_info=True)
    finally:
        try:
            if db is not None:
                release_distributed_lock(db, lock_key)
                db.close()
        except Exception:
            pass


def generate_social_security_month(db, oa_ext, tenant_id: int, month: str):
    """为单个租户生成当月社保公积金缴纳明细并提交确认单审批（不 commit，由调用方提交）。

    规则：在职员工全员生成；已有当月记录的不覆盖；缺失人员沿用其最近月份明细（无历史则默认未缴纳）。
    若当月确认单已处于「待审批/已通过」，跳过避免重复发起。
    """
    from types import SimpleNamespace
    from sqlalchemy import text
    from services.approval_service import ensure_default_flows

    ensure_default_flows(db, tenant_id)
    rb = db.execute(text(
        "SELECT id, status FROM oa_reimbursements WHERE tenant_id=:t AND type='社保公积金' "
        "AND reason LIKE :pat ORDER BY id DESC LIMIT 1"
    ), {"t": tenant_id, "pat": f"{month} 社保公积金缴纳%"}).mappings().first()
    if rb and (rb["status"] or "") in ("待审批", "已通过"):
        logger.info(f"[社保月度自动生成] 租户 {tenant_id} {month} 已存在社保公积金报销单（{rb['status']}），跳过")
        return None

    users = db.execute(text("""
        SELECT u.id, u.username, COALESCE(NULLIF(u.nickname, ''), u.username) AS name,
               COALESCE(GROUP_CONCAT(DISTINCT d.name ORDER BY d.name SEPARATOR ', '), '') AS department
        FROM users u
        LEFT JOIN user_departments ud ON ud.user_id = u.id AND ud.tenant_id = u.tenant_id AND ud.deleted_at IS NULL
        LEFT JOIN departments d ON d.id = ud.department_id AND d.deleted_at IS NULL
        WHERE u.tenant_id=:t AND u.deleted_at IS NULL AND u.status='active'
        GROUP BY u.id, u.username, u.nickname
        ORDER BY u.id
    """), {"t": tenant_id}).mappings().all()
    if not users:
        logger.info(f"[社保月度自动生成] 租户 {tenant_id} 无在职用户，跳过")
        return None

    existing_names = {r[0] for r in db.execute(text(
        "SELECT username FROM oa_social_security_records WHERE tenant_id=:t AND `year_month`=:m"
    ), {"t": tenant_id, "m": month}).fetchall()}
    prev_rows = db.execute(text(
        "SELECT r.* FROM oa_social_security_records r "
        "JOIN (SELECT username, MAX(`year_month`) AS ym FROM oa_social_security_records "
        "      WHERE tenant_id=:t AND `year_month` < :m GROUP BY username) p "
        "ON p.username = r.username AND p.ym = r.`year_month` "
        "WHERE r.tenant_id=:t"
    ), {"t": tenant_id, "m": month}).mappings().all()
    prev_map = {r["username"]: r for r in prev_rows}

    inserted = 0
    for u in users:
        uname = u["username"]
        if not uname or uname in existing_names:
            continue
        p = prev_map.get(uname)
        db.execute(text(
            "INSERT IGNORE INTO oa_social_security_records (tenant_id, `year_month`, username, name, "
            "department, company, social_tier, social_amount, social_unit_amount, social_person_amount, "
            "social_status, fund_amount, fund_unit_amount, fund_person_amount, fund_status, note, operator) "
            "VALUES (:t, :m, :u, :n, :d, :co, :st, :sa, :sua, :spa, :ss, :fa, :fua, :fpa, :fs, :no, :op)"
        ), {
            "t": tenant_id, "m": month, "u": uname, "n": u["name"] or uname,
            "d": (p["department"] if p and p["department"] else (u["department"] or "未分配")),
            "co": p["company"] if p else None,
            "st": p["social_tier"] if p else None,
            "sa": float(p["social_amount"] or 0) if p else 0,
            "sua": float(p["social_unit_amount"] or 0) if p else 0,
            "spa": float(p["social_person_amount"] or 0) if p else 0,
            "ss": (p["social_status"] if p else "未缴纳") or "未缴纳",
            "fa": float(p["fund_amount"] or 0) if p else 0,
            "fua": float(p["fund_unit_amount"] or 0) if p else 0,
            "fpa": float(p["fund_person_amount"] or 0) if p else 0,
            "fs": (p["fund_status"] if p else "未缴纳") or "未缴纳",
            "no": p["note"] if p else None,
            "op": "系统自动生成",
        })
        inserted += 1

    actor_row = db.execute(text("""
        SELECT u.id, u.tenant_id, u.username, COALESCE(NULLIF(u.nickname, ''), u.username) AS nickname
        FROM users u LEFT JOIN roles r ON r.id = u.role_id AND r.deleted_at IS NULL
        WHERE u.tenant_id=:t AND u.deleted_at IS NULL AND u.status='active'
        ORDER BY CASE WHEN LOWER(COALESCE(r.code, '')) IN ('admin', 'administrator', 'hr') THEN 0 ELSE 1 END, u.id
        LIMIT 1
    """), {"t": tenant_id}).mappings().first()
    if not actor_row:
        logger.warning(f"[社保月度自动生成] 租户 {tenant_id} 未找到可用发起人，跳过")
        return None
    actor = SimpleNamespace(
        id=actor_row["id"], tenant_id=actor_row["tenant_id"],
        username=actor_row["username"], nickname=actor_row["nickname"],
    )
    totals = oa_ext._ss_month_totals(db, tenant_id, month)
    if totals["total_count"] <= 0:
        logger.warning(f"[社保月度自动生成] 租户 {tenant_id} {month} 无缴纳明细，跳过")
        return None
    res = oa_ext._submit_ss_reimbursement(db, actor, month)
    return {**res, "inserted": inserted}


def oa_tea_menu_daily_sync_job():
    """每日同步下午茶美团菜单：按 oa_tea_brand_shops 绑定的门店逐个拉取并更新 oa_tea_menus。"""
    db = None
    lock_key = "oa_tea_menu_daily_sync"
    try:
        from database.database import SessionLocal
        from services.meituan_menu import sync_all_brand_menus

        db = SessionLocal()
        if not acquire_distributed_lock(db, lock_key, timeout_minutes=30):
            return
        results = sync_all_brand_menus()
        if not results:
            logger.info("[下午茶菜单每日同步] 无已绑定门店，跳过")
        for r in results:
            if r.get("success"):
                logger.info(
                    f"[下午茶菜单每日同步] {r.get('brand')} 成功: {r.get('shop_name')} "
                    f"{r.get('items')} 款 / {r.get('categories')} 个分类"
                )
            else:
                logger.warning(f"[下午茶菜单每日同步] {r.get('brand')} 失败: {r.get('error')}")
    except Exception as e:
        logger.error(f"[下午茶菜单每日同步] 任务执行失败: {e}", exc_info=True)
    finally:
        try:
            if db is not None:
                release_distributed_lock(db, lock_key)
                db.close()
        except Exception:
            pass


_JOB_FUNCS = {
    "inventory_check": check_inventory_job,
    "reviews_check": check_reviews_job,
    "daily_report": send_daily_report_job,
    "daily_review_translation": translate_untranslated_reviews_job,
    "daily_review_analysis": analyze_unanalyzed_reviews_job,
    "daily_review_notifications": push_daily_review_notifications_job,
    "product_selection_recalc_polling": recalc_product_selection_scores_job,
    "product_selection_fees_rescrape": product_selection_fees_rescrape_job,
    "overdue_purchase_check": check_overdue_purchase_orders_job,
    "fba_infill_notify": fba_infill_notify_job,
    "grade_refresh": grade_refresh_job,
    "grade_refresh_fallback": grade_refresh_fallback_job,
    "ad_data_cleanup": cleanup_expired_ad_data_job,
    "low_star_stats_daily": low_star_stats_job,
    "startop_word_pull": startop_pull_job,
    "product_sales_name_backfill": backfill_product_sales_name_job,
    "lingxing_full_sync": lingxing_full_sync_job,
    "lingxing_asin_sync": lingxing_asin_sync_job,
    "overseas_inventory_sync": overseas_inventory_sync_job,
    "overseas_inventory_backfill": overseas_backfill_job,
    "product_selection_group_expire": product_selection_group_expire_job,
    "product_selection_favorite_notify": product_selection_favorite_notify_job,
    "media_gap_scan": media_gap_scan_job,
    "e_grade_page_info_push": push_e_grade_page_info_job,
    "oa_social_security_monthly": social_security_monthly_job,
    "oa_tea_menu_daily_sync": oa_tea_menu_daily_sync_job,
}


def _build_trigger(trigger_cfg: dict):
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    t = trigger_cfg or {}
    if (t.get("type") or "cron") == "interval":
        return IntervalTrigger(
            hours=int(t.get("hours") or 0),
            minutes=int(t.get("minutes") or 0),
            seconds=int(t.get("seconds") or 0),
        )
    kwargs = {k: t[k] for k in ("year", "month", "day", "day_of_week", "hour", "minute", "second")
              if t.get(k) not in (None, "")}
    return CronTrigger(**kwargs)


def apply_job_schedule(job_id: str) -> bool:
    """按系统设置页配置重排单个定时任务（关闭则移除）。"""
    from database.database import SessionLocal
    from services import scheduler_config_service as sc
    from config import get_settings

    func = _JOB_FUNCS.get(job_id)
    if not func:
        return False
    tenant_id = getattr(get_settings(), "OVERSEAS_SYNC_TENANT_ID", 1) or 1
    db = SessionLocal()
    try:
        cfg = sc.get_job_config(db, tenant_id, job_id)
    finally:
        db.close()
    if not cfg:
        return False

    if not cfg.get("enabled", True):
        try:
            scheduler.remove_job(job_id)
            logger.info(f"定时任务已关闭: {job_id}")
        except Exception:
            pass
        return True

    try:
        trigger = _build_trigger(cfg.get("trigger") or {})
        # 收藏提醒按分钟整点触发，避免固定间隔带来的最多 1 分钟延迟
        if job_id == "product_selection_favorite_notify":
            from apscheduler.triggers.cron import CronTrigger
            trigger = CronTrigger(second=0)
        scheduler.add_job(
            func,
            trigger=trigger,
            id=job_id,
            name=cfg.get("name") or job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=7200 if job_id == "media_gap_scan" else 3600,
        )
        logger.info(f"定时任务已应用配置: {job_id} -> {cfg.get('trigger')}")
        return True
    except Exception as e:
        logger.error(f"应用定时任务配置失败 {job_id}: {e}")
        return False


def apply_all_job_configs() -> None:
    """启动时批量应用全部定时任务配置。"""
    from services import scheduler_config_service as sc
    for meta in sc.get_registry():
        apply_job_schedule(meta["id"])
