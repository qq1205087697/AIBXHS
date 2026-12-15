"""选品收藏夹定时提醒服务

职责：
1. 计算收藏项的下次提醒时间（每天 / 每周 / 仅一次）；
2. 定时扫描到期收藏，写入站内通知（右上角铃铛）并推送飞书；
3. 推送后推进下次提醒时间，保证同一时间点不重复提醒。
"""
import asyncio
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

NOTIFY_TYPE = "selection_favorite"
LOCK_KEY = "product_selection_favorite_notify"

WEEKDAY_NAMES = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}

VALID_FREQUENCIES = ("daily", "weekly", "once")


def parse_hhmm(value: str) -> Optional[tuple]:
    """解析 HH:MM，非法返回 None"""
    try:
        h, m = str(value or "").strip().split(":")
        h, m = int(h), int(m)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except (TypeError, ValueError):
        pass
    return None


def compute_next_notify_at(
    frequency: str,
    time_str: str,
    weekday: Optional[int] = None,
    once_at: Optional[datetime] = None,
    now: Optional[datetime] = None,
) -> Optional[datetime]:
    """计算下一次提醒时间；时间非法或仅一次已过期时返回 None"""
    now = now or datetime.now()
    if frequency == "once":
        return once_at if once_at and once_at > now else None

    hm = parse_hhmm(time_str)
    if not hm:
        return None
    hour, minute = hm

    if frequency == "weekly":
        # weekday: 1=周一 ... 7=周日；Python weekday(): 周一=0
        target = int(weekday or 1)
        if target < 1 or target > 7:
            target = 1
        days_ahead = (target - 1 - now.weekday()) % 7
        candidate = (now + timedelta(days=days_ahead)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if candidate <= now:
            candidate += timedelta(days=7)
        return candidate

    # daily（默认）
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def describe_schedule(frequency: str, time_str: str, weekday: Optional[int] = None) -> str:
    """把提醒配置转成展示文案（供通知内容使用）"""
    if frequency == "once":
        return "仅一次"
    if frequency == "weekly":
        return f"每{WEEKDAY_NAMES.get(int(weekday or 1), '周一')} {time_str}"
    return f"每天 {time_str}"


def _item_line(row) -> str:
    title = (row[9] or "未命名商品").strip()
    asin = row[10] or ""
    site = row[11] or ""
    score = row[13]
    line = title
    if asin:
        line += f"（{asin}）"
    if site:
        line += f"｜{site}"
    if score is not None:
        line += f"｜综合分 {float(score):.1f}"
    if row[4]:
        line += f"\n  备注：{row[4]}"
    return line


def _build_feishu_text(user_name: str, rows: List, limit: int = 20) -> str:
    lines = [f"【选品收藏提醒】{user_name}，你有 {len(rows)} 个收藏商品到了提醒时间："]
    for idx, row in enumerate(rows[:limit], start=1):
        lines.append(f"{idx}. {_item_line(row)}")
    if len(rows) > limit:
        lines.append(f"…等共 {len(rows)} 个商品，其余请在系统收藏夹查看")
    lines.append("请登录「选品机器人 - 收藏夹」查看详情。")
    return "\n".join(lines)


async def _push_feishu(user_name: str, rows: List, username: Optional[str] = None) -> bool:
    """按用户姓名查找飞书账号并发送私聊；查不到时仅保留站内铃铛提醒，不再发群"""
    from services.feishu_service import (
        find_feishu_open_id_by_name,
        send_text_to_user_by_open_id,
    )

    text = _build_feishu_text(user_name, rows)
    last_error = ""

    tried_names = set()
    for raw_name in (user_name, username):
        name = (raw_name or "").strip()
        if not name or name in tried_names:
            continue
        tried_names.add(name)
        try:
            open_id = await find_feishu_open_id_by_name(name)
        except Exception as e:  # noqa: BLE001
            last_error = str(e)
            logger.warning("选品收藏提醒按姓名查飞书用户失败(%s): %s", name, e)
            break
        if not open_id:
            continue
        try:
            await send_text_to_user_by_open_id(open_id, text)
            logger.info("选品收藏提醒已私聊推送飞书: %s(%s)", name, open_id)
            return True
        except Exception as e:  # noqa: BLE001
            last_error = str(e)
            logger.warning("选品收藏提醒飞书私聊发送失败(%s): %s", name, e)

    logger.warning("选品收藏提醒未找到同名飞书用户，仅保留站内铃铛提醒: %s", last_error or user_name)
    return False


def run_due_favorite_notifications() -> dict:
    """扫描到期的收藏提醒：写站内铃铛通知 + 推送飞书，并推进下次提醒时间

    自带分布式锁与异常兜底，任何失败都不抛出。
    """
    from database.database import SessionLocal
    from services.scheduler import acquire_distributed_lock, release_distributed_lock

    db = SessionLocal()
    locked = False
    try:
        if not acquire_distributed_lock(db, LOCK_KEY, timeout_minutes=3):
            return {"ok": True, "skipped": "locked"}
        locked = True

        now = datetime.now()
        rows = db.execute(
            text(
                """
                SELECT f.id, f.tenant_id, f.user_id, f.selection_id, f.note,
                       f.notify_frequency, f.notify_time, f.notify_weekday, f.notify_once_at,
                       ps.product_title, ps.asin, ps.site, ps.price, ps.composite_score,
                       COALESCE(NULLIF(u.nickname, ''), u.username) AS user_name,
                       u.username
                FROM product_selection_favorites f
                INNER JOIN product_selections ps
                    ON ps.id = f.selection_id AND ps.deleted_at IS NULL
                INNER JOIN users u ON u.id = f.user_id AND u.deleted_at IS NULL
                WHERE f.deleted_at IS NULL AND f.notify_enabled = 1
                  AND f.next_notify_at IS NOT NULL AND f.next_notify_at <= :now
                ORDER BY f.user_id, f.id
                """
            ),
            {"now": now},
        ).fetchall()

        if not rows:
            db.commit()
            return {"ok": True, "notified": 0}

        groups: Dict[int, List] = {}
        for row in rows:
            groups.setdefault(int(row[2]), []).append(row)

        # 1) 站内通知（右上角铃铛）
        notif_rows = []
        for user_id, items in groups.items():
            title = f"选品收藏提醒（{len(items)} 个商品）"
            content_lines = [_item_line(r) for r in items[:50]]
            if len(items) > 50:
                content_lines.append(f"…等共 {len(items)} 个商品")
            content_lines.append("请进入「选品机器人 - 收藏夹」查看。")
            notif_rows.append({
                "tid": items[0][1],
                "uid": user_id,
                "type": NOTIFY_TYPE,
                "title": title,
                "content": "\n".join(content_lines),
                "link": "/product-selection",
                "now": now,
            })

        db.execute(
            text(
                "INSERT INTO notifications "
                "(tenant_id, user_id, type, title, content, link, created_at, updated_at) "
                "VALUES (:tid, :uid, :type, :title, :content, :link, :now, :now)"
            ),
            notif_rows,
        )

        # 2) 推进每条收藏的下次提醒时间
        updates = []
        for row in rows:
            frequency = row[5] or "daily"
            nxt = compute_next_notify_at(
                frequency, row[6], row[7], row[8], now,
            )
            # 仅一次或时间非法 -> 关闭提醒
            enabled = 0 if (frequency == "once" or nxt is None) else 1
            updates.append({
                "id": row[0],
                "last": now,
                "next": nxt,
                "enabled": enabled,
            })
        db.execute(
            text(
                "UPDATE product_selection_favorites "
                "SET last_notified_at = :last, next_notify_at = :next, "
                "    notify_enabled = :enabled, updated_at = NOW() "
                "WHERE id = :id"
            ),
            updates,
        )
        db.commit()

        # 数据已落库（下次提醒时间已推进），先释放锁，避免飞书慢请求长时间占锁
        try:
            release_distributed_lock(db, LOCK_KEY)
            locked = False
        except Exception:
            pass

        # 3) 飞书推送（每个用户一条汇总消息）
        feishu_ok = 0
        for user_id, items in groups.items():
            try:
                if asyncio.run(_push_feishu(items[0][14], items, items[0][15])):
                    feishu_ok += 1
            except Exception as e:  # noqa: BLE001 飞书失败不影响站内通知
                logger.warning("选品收藏提醒飞书推送异常(user=%s): %s", user_id, e)

        result = {
            "ok": True,
            "notified": len(rows),
            "users": len(groups),
            "feishu": feishu_ok,
        }
        logger.info("选品收藏提醒完成: %s", result)
        return result
    except Exception as e:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:
            pass
        logger.error("选品收藏提醒任务失败: %s", e, exc_info=True)
        return {"ok": False, "error": str(e)}
    finally:
        if locked:
            try:
                release_distributed_lock(db, LOCK_KEY)
            except Exception:
                pass
        db.close()
