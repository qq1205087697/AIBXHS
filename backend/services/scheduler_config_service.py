# -*- coding: utf-8 -*-
"""定时任务配置服务：统一管理系统设置页的所有定时任务（开关 / 执行时间 / 内容参数）。

配置持久化到 business_settings(setting_type='scheduler_tasks')，
formula_config 为 {job_id: {enabled, name, trigger, params}}。
scheduler.py 启动时与保存时调用，实时重排 APScheduler 作业。
"""
import json
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from models.business_settings import BusinessSettings

SETTING_TYPE = "scheduler_tasks"

# 媒体检测作业的可配置内容参数
_MEDIA_PARAMS = [
    {"key": "scope", "label": "检测范围", "type": "select", "default": "active",
     "options": [{"value": "active", "label": "全部在售产品"},
                 {"value": "missing_only", "label": "仅缺媒体产品"}]},
    {"key": "workers", "label": "并发数", "type": "number", "default": 6, "min": 1, "max": 20},
    {"key": "auto_create", "label": "检测后自动建单", "type": "boolean", "default": True},
]

# 新品 ASIN 自动同步：只轮询最近 N 天创建的 platform_products 行（0 = 不限），
# 避免历史无数据行每小时重复调用领星
_ASIN_SYNC_PARAMS = [
    {"key": "recent_days", "label": "仅处理最近 N 天创建的平台行（0=不限）", "type": "number",
     "default": 30, "min": 0, "max": 365},
]


def get_registry() -> List[Dict[str, Any]]:
    """全部定时任务元数据（默认配置 + 可编辑字段）。"""
    try:
        from config import get_settings
        s = get_settings()
        startop_hour = getattr(s, "STARTOP_PULL_HOUR", 2) or 2
        overseas_hour = getattr(s, "OVERSEAS_SYNC_HOUR", 21) or 21
    except Exception:
        startop_hour, overseas_hour = 2, 21

    def cron(name, group, hour=0, minute=0, day=None, day_of_week=None, desc="", params=None,
             default_enabled=True):
        trigger = {"type": "cron", "hour": hour, "minute": minute}
        if day is not None:
            trigger["day"] = day
        if day_of_week is not None:
            trigger["day_of_week"] = day_of_week
        return {"id": name, "name": desc or name, "group": group, "trigger": trigger,
                "params": params or [], "desc": "", "default_enabled": default_enabled}

    def interval(name, group, hours=0, minutes=0, desc="", params=None, default_enabled=True):
        trigger = {"type": "interval"}
        if hours:
            trigger["hours"] = hours
        if minutes:
            trigger["minutes"] = minutes
        return {"id": name, "name": desc or name, "group": group, "trigger": trigger,
                "params": params or [], "desc": "", "default_enabled": default_enabled}

    registry = [
        interval("inventory_check", "库存", hours=1, desc="库存检查"),
        interval("reviews_check", "差评", minutes=30, desc="差评监控"),
        cron("daily_report", "报表", hour=9, desc="每日运营报告"),
        cron("daily_review_translation", "差评", hour=6, minute=30, desc="每日翻译未翻译差评"),
        cron("daily_review_analysis", "差评", hour=7, desc="每日AI分析差评"),
        cron("daily_review_notifications", "差评", hour=8, desc="每日推送未处理差评通知"),
        interval("product_selection_recalc_polling", "选品", hours=2, desc="选品评分轮询计算"),
        cron("product_selection_fees_rescrape", "选品", hour=1, desc="选品费用字段重抓"),
        cron("overdue_purchase_check", "采购", hour=9, desc="检查超期未入库采购单"),
        cron("fba_infill_notify", "采购", hour=9, minute=30, desc="检查FBA在途信息补填"),
        cron("grade_refresh", "产品", day=3, hour=6, minute=30, desc="月销量等级池更新"),
        cron("grade_refresh_fallback", "产品", day=3, hour=18, desc="月销量等级池兜底更新"),
        cron("ad_data_cleanup", "广告", hour=3, desc="广告数据清理"),
        cron("low_star_stats_daily", "差评", hour=3, minute=30, desc="低分产品统计"),
        cron("startop_word_pull", "选品", hour=startop_hour, desc="星拓搜索词拉取与自动打标"),
        cron("product_sales_name_backfill", "产品", hour=9, desc="商品销量品名回填"),
        cron("lingxing_full_sync", "产品", day_of_week="sun", hour=1, minute=0,
             desc="全量同步领星信息（亚马逊平台商品）"),
        interval("lingxing_asin_sync", "产品", hours=1,
                 desc="已上传平台新品ASIN自动同步", params=_ASIN_SYNC_PARAMS),
        cron("overseas_inventory_sync", "库存", hour=overseas_hour, desc="海外仓库存每日同步"),
        interval("overseas_inventory_backfill", "库存", minutes=60, desc="海外仓库存快照补写"),
        interval("product_selection_group_expire", "选品", hours=1, desc="选品拼团超期处理"),
        interval("product_selection_favorite_notify", "选品", minutes=1, desc="选品收藏夹定时提醒"),
        cron("auto_media_scan", "媒体", hour="20-23,0-7", minute=0,
             desc="开发新品自动媒体提报补偿扫描（每晚20点至次日8点每小时）", default_enabled=False),
        cron("media_gap_scan", "媒体", day_of_week="sun", hour=2, minute=0,
             desc="每周媒体缺失检测", params=_MEDIA_PARAMS),
        cron("e_grade_page_info_push", "产品", day=3, hour=0,
             desc="每月E等级推送待评分队列（排除已淘汰、全量评分次数>2的记录）"),
        cron("pending_queue_pipeline_weekly", "产品", day_of_week="sun", hour=4, minute=30,
             desc="页面优化机器人全量评分流水线（每周日4:30）"),
        cron("oa_social_security_monthly", "OA", day=10, hour=9, minute=0,
             desc="每月10号自动生成社保公积金缴纳报销单并提交报销审批"),
        cron("oa_tea_menu_daily_sync", "OA", hour=9, minute=5,
             desc="每日同步下午茶美团菜单"),
    ]

    # 各任务的详细描述（系统设置页描述列展示）
    details = {
        "inventory_check": "按固定间隔扫描库存变动，触发库存预警与补货提醒",
        "reviews_check": "轮询各店铺新品差评，发现新差评后进入差评处理流程",
        "daily_report": "汇总当日销售、库存与运营指标，生成并推送运营日报",
        "daily_review_translation": "将尚未翻译的海外差评翻译为中文，供后续分析使用",
        "daily_review_analysis": "调用 AI 分析新差评的原因、情感与是否需要申诉",
        "daily_review_notifications": "推送当日仍未处理的差评清单，提醒运营跟进",
        "product_selection_recalc_polling": "轮询重算选品池产品的综合评分",
        "product_selection_fees_rescrape": "重抓选品池产品的费用字段，保证利润测算准确",
        "overdue_purchase_check": "检查创建后超期仍未入库的采购单并通知采购负责人",
        "fba_infill_notify": "检查 FBA 在途信息是否已补填完整，缺失时提醒补填",
        "grade_refresh": "每月 3 日凌晨重建月销量等级池，刷新产品销量分层",
        "grade_refresh_fallback": "等级池主任务失败时，当晚兜底重跑一次",
        "ad_data_cleanup": "清理过期的广告投放数据，控制数据库体积",
        "low_star_stats_daily": "统计近 7/30 天低分（≤3 星）产品数量与占比",
        "startop_word_pull": "拉取星拓搜索词报告，并自动打标到相关产品",
        "product_sales_name_backfill": "回填商品销量报表中的标准品名，修正展示口径",
        "lingxing_full_sync": "全量同步平台商品的领星信息（标题/亮点/描述/五点/关键词/ASIN/价格/币种/成本价/状态），按主店铺分组流水线执行，单次约 40~70 分钟，进度在产品管理页进度条查看，按店铺批次可在同步记录撤回；仅服务器启用调度（ENABLE_SCHEDULER=true），本地不执行",
        "lingxing_asin_sync": "每小时轮询「是否已上传平台=是 且 ASIN 为空」的 Amazon 平台商品行，只查领星补全 ASIN（不覆盖已有 ASIN、不改其他字段，写入可在同步记录按批次撤回）；默认只处理最近 30 天创建的行，可在编辑里改天数（0=不限）",
        "overseas_inventory_sync": "每日定时同步海外仓库存到本地库存表",
        "overseas_inventory_backfill": "补写缺失时段的海外仓库存快照，保证曲线完整",
        "product_selection_group_expire": "处理超期未完成的选品拼团任务并释放资源",
        "product_selection_favorite_notify": "扫描选品收藏夹的定时提醒，推送站内铃铛与飞书消息",
        "media_gap_scan": "每周日凌晨实时爬取 Amazon，检测产品视频/图片/A+ 缺失情况，可自动生成媒体任务",
        "auto_media_scan": "每晚 20:00 至次日 08:00 每小时整点扫描具备资格的开发机器人新品（auto_media_enabled=1，仓库已传图且平台行已回传 ASIN），满足条件且未自动提报的产品自动创建 Listing 图任务并触发生成；默认关闭，需在系统设置显式开启；单轮最多检查 20 个候选、新建 5 个任务、错误 3 次即中止，单租户进行中自动任务上限 4，全局图片生成并发 2",
        "e_grade_page_info_push": "每月 3 日凌晨筛选月销量等级为 E 的页面优化记录，自动推送到飞书待评分队列",
        "pending_queue_pipeline_weekly": "每周日凌晨跑页面优化机器人待评分队列全量流水线：前台检查视频/A+（英德站错峰限速）→ 星级/图片数 → 广告数 → 反查流量词+自动评分 → 已填竞品价格的记录自动评分收官并退出待评分队列",
        "oa_social_security_monthly": "每月 10 日自动为在职员工生成当月社保公积金缴纳明细（沿用最近月份明细），并生成普通报销单（类型：社保公积金）走报销审批流程、通知审批人",
        "oa_tea_menu_daily_sync": "每天定时通过 meituan-cli 读取已绑定门店的美团真实菜单，更新下午茶各品牌菜品、规格组、价格与售罄状态（需配置 MEITUAN_CLI_* 且 ENABLE_SCHEDULER=true）",
    }
    for item in registry:
        item["desc"] = details.get(item["id"], "")
    return registry


def get_job_meta(job_id: str) -> Optional[Dict[str, Any]]:
    for meta in get_registry():
        if meta["id"] == job_id:
            return meta
    return None


def _load_store(db: Session, tenant_id: int) -> Dict[str, Any]:
    row = db.query(BusinessSettings).filter(
        BusinessSettings.tenant_id == tenant_id,
        BusinessSettings.setting_type == SETTING_TYPE,
    ).first()
    if row and row.formula_config:
        try:
            data = json.loads(row.formula_config)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_store(db: Session, tenant_id: int, data: Dict[str, Any]) -> None:
    row = db.query(BusinessSettings).filter(
        BusinessSettings.tenant_id == tenant_id,
        BusinessSettings.setting_type == SETTING_TYPE,
    ).first()
    payload = json.dumps(data, ensure_ascii=False)
    if row:
        row.formula_config = payload
        row.is_active = 1
    else:
        db.add(BusinessSettings(tenant_id=tenant_id, setting_type=SETTING_TYPE,
                                setting_name="定时任务配置", formula_config=payload,
                                is_active=1))
    db.commit()


def _merge(meta: Dict[str, Any], saved: Dict[str, Any]) -> Dict[str, Any]:
    default_enabled = bool(meta.get("default_enabled", True))
    cfg = {
        "id": meta["id"],
        "name": meta["name"],
        "group": meta["group"],
        "desc": meta.get("desc", ""),
        "enabled": default_enabled,
        "trigger": dict(meta["trigger"]),
        "params": {p["key"]: p.get("default") for p in meta["params"]},
        "param_defs": meta["params"],
    }
    if saved:
        cfg["enabled"] = bool(saved.get("enabled", default_enabled))
        if isinstance(saved.get("trigger"), dict):
            saved_trigger = saved["trigger"]
            if saved_trigger.get("type") and saved_trigger.get("type") != cfg["trigger"].get("type"):
                # 触发类型切换（如 interval -> cron）时整体替换，避免残留旧类型字段
                cfg["trigger"] = dict(saved_trigger)
            else:
                cfg["trigger"] = {**cfg["trigger"], **saved_trigger}
        if isinstance(saved.get("params"), dict):
            cfg["params"] = {**cfg["params"], **saved["params"]}
    return cfg


def get_all_configs(db: Session, tenant_id: int) -> List[Dict[str, Any]]:
    store = _load_store(db, tenant_id)
    return [_merge(meta, store.get(meta["id"])) for meta in get_registry()]


def get_job_config(db: Session, tenant_id: int, job_id: str) -> Dict[str, Any]:
    meta = get_job_meta(job_id)
    if not meta:
        return {}
    store = _load_store(db, tenant_id)
    return _merge(meta, store.get(job_id))


_DOW_NAMES = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}


def _parse_int_list(v: Any, key: str, lo: int, hi: int) -> Any:
    """解析为 int 或逗号分隔的多值（如 "1,15"），超范围报错。"""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, int):
        items = [v]
    else:
        try:
            items = [int(x) for x in str(v).split(",") if str(x).strip() != ""]
        except (TypeError, ValueError):
            raise ValueError(f"{key} 必须是数字或逗号分隔的数字")
    if not items:
        return None
    for n in items:
        if n < lo or n > hi:
            raise ValueError(f"{key} 超出范围 {lo}-{hi}")
    # 去重保持顺序
    seen, ordered = set(), []
    for n in items:
        if n not in seen:
            seen.add(n)
            ordered.append(n)
    return ordered[0] if len(ordered) == 1 else ",".join(str(n) for n in ordered)


def _parse_cron_hour(v: Any) -> Any:
    """小时支持单值或 cron 表达式（如 20-23,0-7），返回 int 或规范化字符串。"""
    if isinstance(v, int):
        if 0 <= v <= 23:
            return v
        raise ValueError("hour 超出范围 0-23")
    s = str(v).strip()
    if not s:
        raise ValueError("hour 必须是数字或小时表达式（如 20-23,0-7）")
    parts: List[str] = []
    for token in s.split(","):
        token = token.strip()
        if not token:
            raise ValueError("hour 表达式格式不正确（如 20-23,0-7）")
        if "-" in token:
            a, b = token.split("-", 1)
            try:
                ai, bi = int(a), int(b)
            except (TypeError, ValueError):
                raise ValueError("hour 表达式格式不正确（如 20-23,0-7）")
            if ai < 0 or bi > 23 or ai > bi:
                raise ValueError("hour 超出范围 0-23 或区间顺序不正确")
            parts.append(f"{ai}-{bi}")
        else:
            try:
                hi = int(token)
            except (TypeError, ValueError):
                raise ValueError("hour 表达式格式不正确（如 20-23,0-7）")
            if hi < 0 or hi > 23:
                raise ValueError("hour 超出范围 0-23")
            parts.append(str(hi))
    if len(parts) == 1 and "-" not in parts[0]:
        return int(parts[0])
    return ",".join(parts)


def _validate(trigger: Dict[str, Any]) -> Dict[str, Any]:
    t = dict(trigger or {})
    ttype = t.get("type") or "cron"
    if ttype == "cron":
        out = {"type": "cron"}
        for key in ("hour", "minute", "second"):
            if t.get(key) in (None, ""):
                continue
            if key == "hour":
                out["hour"] = _parse_cron_hour(t["hour"])
                continue
            try:
                v = int(t[key])
            except (TypeError, ValueError):
                raise ValueError(f"{key} 必须是数字")
            lo, hi = (0, 59) if key != "hour" else (0, 23)
            if v < lo or v > hi:
                raise ValueError(f"{key} 超出范围 {lo}-{hi}")
            out[key] = v
        day = _parse_int_list(t.get("day"), "day", 1, 31)
        if day is not None:
            out["day"] = day
        month = _parse_int_list(t.get("month"), "month", 1, 12)
        if month is not None:
            out["month"] = month
        dow = t.get("day_of_week")
        if dow not in (None, ""):
            tokens = [x.strip().lower() for x in str(dow).split(",") if x.strip()]
            if not tokens:
                raise ValueError("day_of_week 格式不正确")
            for tk in tokens:
                if tk in _DOW_NAMES:
                    continue
                try:
                    if not 0 <= int(tk) <= 6:
                        raise ValueError
                except (TypeError, ValueError):
                    raise ValueError("day_of_week 格式不正确")
            uniq = list(dict.fromkeys(tokens))
            out["day_of_week"] = uniq[0] if len(uniq) == 1 else ",".join(uniq)
        if not any(k in out for k in ("hour", "minute", "day", "day_of_week", "second")):
            raise ValueError("请至少设置执行时间")
        return out
    if ttype == "interval":
        hours = int(t.get("hours") or 0)
        minutes = int(t.get("minutes") or 0)
        seconds = int(t.get("seconds") or 0)
        if hours <= 0 and minutes <= 0 and seconds <= 0:
            raise ValueError("间隔时间必须大于 0")
        if hours < 0 or minutes < 0 or seconds < 0:
            raise ValueError("间隔时间不能为负")
        out = {"type": "interval"}
        if hours:
            out["hours"] = hours
        if minutes:
            out["minutes"] = minutes
        if seconds:
            out["seconds"] = seconds
        return out
    raise ValueError("不支持的触发类型")


def save_job_config(db: Session, tenant_id: int, job_id: str,
                    payload: Dict[str, Any]) -> Dict[str, Any]:
    meta = get_job_meta(job_id)
    if not meta:
        raise ValueError("未知的定时任务")
    store = _load_store(db, tenant_id)
    current = store.get(job_id) or {}
    merged = _merge(meta, current)

    if "enabled" in payload:
        merged["enabled"] = bool(payload["enabled"])
    if isinstance(payload.get("trigger"), dict):
        merged["trigger"] = _validate(payload["trigger"])
    if isinstance(payload.get("params"), dict):
        allowed = {p["key"] for p in meta["params"]}
        for k, v in payload["params"].items():
            if k in allowed:
                merged["params"][k] = v
        # 数值参数类型收敛：按 param_defs 的 min/max 夹取，非法值回落默认值
        defs_by_key = {p["key"]: p for p in meta["params"]}
        for k in list(merged["params"].keys()):
            pdef = defs_by_key.get(k)
            if not pdef or pdef.get("type") != "number":
                continue
            try:
                val = int(merged["params"][k])
            except (TypeError, ValueError):
                val = int(pdef.get("default") or 0)
            lo = int(pdef.get("min", 0))
            hi = int(pdef.get("max", 10**6))
            merged["params"][k] = max(lo, min(hi, val))

    store[job_id] = {
        "enabled": merged["enabled"],
        "trigger": merged["trigger"],
        "params": merged["params"],
    }
    _save_store(db, tenant_id, store)
    return get_job_config(db, tenant_id, job_id)
