"""产品月销量等级服务（S/A/B/C/D/E）

设计文档：docs/plans/2026-11-24_产品月销量等级体系_完整实现方案.md
口径要点（2026-12-07 二次拍板，替代 2026-11-24 父行-only 口径）：
- 评级全量：父汇总行（summary_flag='是'，合并口径=Σ product_sales）与所有国家子行
  都评级 —— 库存机器人父行/子行等级列全部显示。
- 等级池（_load_pool_rows / _merge_eu_group）展示口径：只展示子产品行（排除父汇总行）、
  排除国家不进池：巴西、墨西哥、欧洲小国（荷兰/瑞典/波兰/比利时/爱尔兰）、
  小站点（土耳其/新加坡/日本/阿联酋，2026-12-24）；
  德/法/意/西 共享库存组在池内**合并为 1 行**，等级按四国合计销量定档（2026-12-07）。
- 行级销量三级归属：
    ① msku 在快照行集中唯一 → product_sales 自然月精确值
    ② 同 msku 跨行 → store 大区→站点映射认领，唯一命中才认领
    ③ 认领失败 → 该行上月末快照 sales_30d 折算（fallback_30d）
- 六档（v4，2026-12-21）：
    S[301,+∞) A[101,300] B[31,100] C[11,30] E[0,10]；**D = 新品保护等级**（不再承接 0 销量档）。
    新品定义：锚定上架时间（首单优先，缺失回退 Listing 创建日期）在 3 个自然月内，
    月销 0~10 件 → D 新品保护 —— 即创建 3 个月内无销量进 D，首单 3 个月内 1~10 件
    不会掉落 E；新品月销 ≥11 件按销量定档 S/A/B/C。
    三个月以上、月销仍为 0 的产品按销量归 E，不再进 D。
- 可见性铁律：等级池查询复用 inventory_service 的可见行漏斗（含共享子行），
  禁止另写过滤。
"""
import calendar
import logging
import re
import threading
import time as _time
from datetime import date, datetime, timedelta

from sqlalchemy import and_, case, func, insert, literal, or_, select, tuple_, union_all
from sqlalchemy.orm import Session

from models.grade_pool_row import GradePoolRow
from models.product_grade import ProductSalesGrade
from models.product_sales import ProductSales
from models.restock import InventorySnapshot

logger = logging.getLogger("grade_service")

# ===== 等级池排除国家 =====
# 2026-12-07 用户拍板：巴西、墨西哥 + 欧洲小国；欧洲仅保留德法意西，
# 英国为独立站点不属于"小国家"，保留（如需剔除在此加"英国"）。
# 2026-12-24 用户拍板：小站点（土耳其、新加坡、日本、阿联酋）也不进池、不统计。
GRADE_EXCLUDED_COUNTRIES = {
    "巴西", "墨西哥", "荷兰", "瑞典", "波兰", "比利时", "爱尔兰",
    "土耳其", "新加坡", "日本", "阿联酋",
}

# ===== 等级规则（v4，2026-12-21）=====
# 销量档（双闭区间，边界划给更低档：10→E、300→A）：D 不在销量档内，
# 只由「新品保护」产生（见 recompute_grades / _pool_union）。
GRADE_RULES = [
    ("S", 301, None),
    ("A", 101, 300),
    ("B", 31, 100),
    ("C", 11, 30),
    ("E", 0, 10),
]
# v4（2026-12-21 用户拍板，替代 v3）：
#   - E = 0~10 销量；D = 新品保护等级
#   - 新品定义：创建日期 3 个月内没有销量，或首单日期 3 个月内在 1~10 件
#     （锚定上架时间：首单优先，缺失回退创建日期；保护期内月销 0~10 → D，不掉落 E）
#   - 三个月以上且销量仍为 0 → 按销量归 E，不进 D
#   - 新品月销 ≥11、以及非新品：按销量定档 S/A/B/C/E
GRADE_VERSION = "v4"
NEW_PRODUCT_MONTHS = 3
NEW_PRODUCT_PROTECT_MAX_SALES = 10


def new_product_cutoff(ref: date) -> date:
    """上架 N 个自然月内的起点（如 2026-12-07 → 2026-09-07）。"""
    y, m = ref.year, ref.month - NEW_PRODUCT_MONTHS
    while m <= 0:
        y, m = y - 1, m + 12
    day = min(ref.day, calendar.monthrange(y, m)[1])
    return date(y, m, day)


def listing_anchor(first_order, created_at, cutoff: date):
    """锚定上架时间：**首单优先，缺失回退 Listing 创建日期**（2026-12-08 用户口径）。

    返回 (anchor_date, is_new)。两者都缺失 → (None, False)，即无法判定为新品。
    v4 新品定义：锚定 3 个自然月内 —— 创建 3 个月内无销量，或首单 3 个月内 1~10 件。
    """
    anchor = first_order
    if anchor is None and created_at is not None:
        anchor = created_at.date() if hasattr(created_at, "date") else created_at
    return anchor, (anchor is not None and anchor >= cutoff)


def is_new_product(first_order, cutoff: date) -> bool:
    """兼容旧签名：首单时间在 cutoff 之后（含）→ 新品。"""
    return first_order is not None and first_order >= cutoff
GRADE_RANK = {"S": 6, "A": 5, "B": 4, "C": 3, "E": 2, "D": 1}
GRADES = ["S", "A", "B", "C", "D", "E"]

SOURCE_PRODUCT_SALES = "product_sales"
SOURCE_FALLBACK = "fallback_30d"
SOURCE_NO_DATA = "no_data"

# product_sales.store 大区后缀 → 快照 account 中的站点码集合（认领用）
SITE_MAP = {
    "美": {"US", "USA", "美国"},
    "英": {"UK", "英国"},
    "加": {"CA", "加拿大"},
    "澳": {"AU", "澳大利亚"},
    "日": {"JP", "日本"},
    "欧": {"DE", "FR", "IT", "ES", "BE", "NL", "PL", "SE", "IE"},
}
# account 中可能出现的大写站点码（'JeVenis-US'、'D-EU-DE'、'G-USA'）
_EN_SITE_RE = re.compile(
    r"(?<![A-Z])(US|USA|UK|CA|AU|JP|MX|BR|DE|FR|IT|ES|BE|NL|PL|SE|IE|AE|SG|TR)(?![A-Z])"
)
# account 中的中文站点名（'B美国'、'C美国'）
_CN_SITES = ["美国", "英国", "加拿大", "澳大利亚", "日本", "德国", "法国", "意大利",
             "西班牙", "墨西哥", "巴西", "荷兰", "瑞典", "波兰", "比利时", "爱尔兰",
             "阿联酋", "新加坡", "土耳其"]
_STORE_REGION_RE = re.compile(r"([\u4e00-\u9fff]+)$")  # store 末尾中文大区（'A美'→'美'）

_UNMAPPED_SAMPLE_LIMIT = 50


def classify_grade(monthly_sales):
    """纯函数销量分档（v4）：E 覆盖 0~10（None/负数视作 0 → E）；
    D 不在销量档中，仅由新品保护规则产生。全边界用例见测试。"""
    if monthly_sales is None:
        return "E"
    try:
        v = float(monthly_sales)
    except (TypeError, ValueError):
        return "E"
    if v < 0:
        v = 0
    for grade, low, high in GRADE_RULES:
        if v >= low and (high is None or v <= high):
            return grade
    return "E"


def resolve_grade(monthly_sales, is_new: bool) -> str:
    """销量档 + 新品保护（v4）：锚定 3 个月内的新品且月销 ≤10 → D，其余按销量档。"""
    if is_new:
        try:
            v = 0.0 if monthly_sales is None else float(monthly_sales)
        except (TypeError, ValueError):
            v = 0.0
        if v <= NEW_PRODUCT_PROTECT_MAX_SALES:
            return "D"
    return classify_grade(monthly_sales)


def get_current_period(today: date = None) -> str:
    """等级所属销量月份 = 上个自然月（每月 3 号计算）。"""
    d = today or date.today()
    prev_last = d.replace(day=1) - timedelta(days=1)
    return prev_last.strftime("%Y-%m")


def _prev_period(period: str) -> str:
    y, m = int(period[:4]), int(period[5:7])
    if m == 1:
        return f"{y - 1}-12"
    return f"{y}-{m - 1:02d}"


def _period_bounds(period: str):
    y, m = int(period[:4]), int(period[5:7])
    start = date(y, m, 1)
    end = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
    return start, end


def _sites_of(account: str) -> set:
    """从快照行 account 提取站点码集合（父行拼接串返回多码）。"""
    if not account:
        return set()
    sites = set(_EN_SITE_RE.findall(account))
    for cn in _CN_SITES:
        if cn in account:
            sites.add(cn)
    return sites


def _region_codes(store: str) -> set:
    """product_sales.store（品牌字母+大区中文）→ 站点码集合；无法解析返回空集。"""
    m = _STORE_REGION_RE.search(store or "")
    return SITE_MAP.get(m.group(1), set()) if m else set()


def _latest_snapshot_date(db: Session, tenant_id: int, period: str):
    """period 内最新快照日；period 内无快照则退全局最新（degraded=True 告警）。"""
    start, end = _period_bounds(period)
    d = db.query(func.max(InventorySnapshot.snapshot_date)).filter(
        InventorySnapshot.tenant_id == tenant_id,
        InventorySnapshot.snapshot_date >= start,
        InventorySnapshot.snapshot_date <= end,
        InventorySnapshot.deleted_at.is_(None),
    ).scalar()
    if d:
        return d, False
    d = db.query(func.max(InventorySnapshot.snapshot_date)).filter(
        InventorySnapshot.tenant_id == tenant_id,
        InventorySnapshot.deleted_at.is_(None),
    ).scalar()
    return d, True


def _sales_by_sku(db: Session, tenant_id: int, period: str) -> dict:
    """自然月销量合计，键 = UPPER(sku)。product_sales 单日只记有销量 sku → 无键即无销量。"""
    start, end = _period_bounds(period)
    rows = db.query(
        func.upper(ProductSales.sku),
        func.sum(ProductSales.sales_count),
    ).filter(
        ProductSales.tenant_id == tenant_id,
        ProductSales.date >= start,
        ProductSales.date <= end,
    ).group_by(func.upper(ProductSales.sku)).all()
    return {sku: int(qty or 0) for sku, qty in rows}


def _store_sales_by_sku(db: Session, tenant_id: int, period: str, skus: list) -> dict:
    """(sku, store) 维度月销量，仅对需要跨行认领的 sku 查询。"""
    if not skus:
        return {}
    start, end = _period_bounds(period)
    rows = db.query(
        func.upper(ProductSales.sku), ProductSales.store,
        func.sum(ProductSales.sales_count),
    ).filter(
        ProductSales.tenant_id == tenant_id,
        ProductSales.date >= start,
        ProductSales.date <= end,
        func.upper(ProductSales.sku).in_(skus),
    ).group_by(func.upper(ProductSales.sku), ProductSales.store).all()
    out: dict = {}
    for sku, store, qty in rows:
        out.setdefault(sku, []).append((store, int(qty or 0)))
    return out


def _fallback_row(s30) -> tuple:
    """行级兜底：快照 sales_30d 折算。0/NULL 归 no_data。"""
    fb = int(round(float(s30 or 0)))
    if fb > 0:
        return fb, SOURCE_FALLBACK
    return 0, SOURCE_NO_DATA


def recompute_grades(db: Session, tenant_id: int, period: str = None,
                     computed_by: str = "scheduler") -> dict:
    """等级池全量重算（幂等：先删该期再插入）。返回统计摘要。"""
    period = period or get_current_period()
    snap_date, degraded = _latest_snapshot_date(db, tenant_id, period)
    if not snap_date:
        return {"ok": False, "error": "无任何库存快照，无法计算等级", "period": period}

    # ===== 1. 行集（全量：普通行 + 共享子行 + 父汇总行）=====
    # 2026-12-07 二次拍板：评级恢复全量（父行=合并口径、排除国家子行也评级），
    # 库存机器人父行/子行等级列全部可显示；"只展示子产品行 + 排除国家"仅在
    # 等级池查询层（_pool_union）过滤。
    rows = db.query(
        InventorySnapshot.summary_flag,
        func.upper(func.coalesce(InventorySnapshot.msku, "")),
        InventorySnapshot.asin,
        func.coalesce(InventorySnapshot.account, ""),
        InventorySnapshot.sales_30d,
        InventorySnapshot.listing_first_order_at,
        InventorySnapshot.listing_created_at,
    ).filter(
        InventorySnapshot.tenant_id == tenant_id,
        InventorySnapshot.snapshot_date == snap_date,
        InventorySnapshot.deleted_at.is_(None),
        InventorySnapshot.asin.isnot(None),
        InventorySnapshot.asin != "",
    ).all()

    sales = _sales_by_sku(db, tenant_id, period)

    # ===== 2. 非父行：按 msku 分组归属 =====
    # msku_groups: {UPPER(msku): [行下标]}（不含父行）
    msku_groups: dict = {}
    asin_msus: dict = {}  # asin -> {UPPER(msku)}（父行合并口径用）
    for idx, (flag, msku, asin, account, s30, _lfo, _crt) in enumerate(rows):
        if (flag or "") == "是":
            continue
        if msku:
            msku_groups.setdefault(msku, []).append(idx)
            asin_msus.setdefault(asin, set()).add(msku)

    # 需要 (sku, store) 维度做认领的 sku：同 msku 多行
    claim_skus = [msku for msku, idxs in msku_groups.items() if len(idxs) > 1 and msku in sales]
    store_sales = _store_sales_by_sku(db, tenant_id, period, claim_skus)

    assigned = {}  # 行下标 -> (qty, source)
    multi_asin_skus = []

    for msku, idxs in msku_groups.items():
        qty = sales.get(msku)
        if qty is None:
            for i in idxs:  # product_sales 无此 msku → 行级兜底
                assigned[i] = _fallback_row(rows[i][4])
            continue
        group_asins = {rows[i][2] for i in idxs}
        if len(group_asins) > 1:
            # 同 msku 对应多个 asin（罕见）：均摊 + 告警
            share = max(1, round(qty / len(idxs)))
            multi_asin_skus.append({"sku": msku, "asins": sorted(group_asins), "qty": qty})
            for i in idxs:
                assigned[i] = (share, SOURCE_PRODUCT_SALES)
            continue
        if len(idxs) == 1:
            assigned[idxs[0]] = (qty, SOURCE_PRODUCT_SALES)
            continue
        # 同 asin 跨店多行：store 大区→站点认领。
        # 分配规则按「记录」维度：每条 store 记录只归属唯一命中行；
        # 多行同时命中同一记录（如「欧」合并多国）→ 该记录不分配（全组走 fallback）。
        st_sales = store_sales.get(msku) or []
        alloc: dict = {}  # 行下标 -> 认领销量合计
        for st, q in st_sales:
            codes = _region_codes(st)
            if not codes:
                continue
            hits = [i for i in idxs if _sites_of(rows[i][3]) & codes]
            if len(hits) == 1:
                alloc[hits[0]] = alloc.get(hits[0], 0) + q
        for i in idxs:
            if i in alloc:
                assigned[i] = (alloc[i], SOURCE_PRODUCT_SALES)
            else:
                assigned[i] = _fallback_row(rows[i][4])

    # ===== 3. 父汇总行：合并口径 = 该 ASIN 全部 msku 的 product_sales 合计 =====
    for idx, (flag, msku, asin, account, s30, _lfo, _crt) in enumerate(rows):
        if (flag or "") != "是":
            continue
        merged = sum(sales.get(ms, 0) for ms in asin_msus.get(asin, ()))
        assigned[idx] = (merged, SOURCE_PRODUCT_SALES)

    # 兜底：任何未归属行（如 msku 为空串被分组跳过）按行级 sales_30d 兜底
    for idx in range(len(rows)):
        if idx not in assigned:
            assigned[idx] = _fallback_row(rows[idx][4])

    # 未映射 sku：product_sales 有销量但快照行集（非父）不含该 msku
    covered_msus = set(msku_groups.keys())
    unmapped = {sku: qty for sku, qty in sales.items() if sku not in covered_msus}

    # ===== 4. prev_grade 快照 + 落库（先删该期，再批量插入）=====
    prev_rows = db.query(ProductSalesGrade.asin, ProductSalesGrade.account,
                         ProductSalesGrade.grade).filter(
        ProductSalesGrade.tenant_id == tenant_id,
        ProductSalesGrade.period == _prev_period(period),
        ProductSalesGrade.deleted_at.is_(None),
    ).all()
    prev_map = {(a, acc): g for a, acc, g in prev_rows}

    now = datetime.now()
    cutoff = new_product_cutoff(snap_date)
    insert_rows = []
    new_count = 0
    no_first_order_count = 0
    for idx, (flag, msku, asin, account, s30, first_order, created_at) in enumerate(rows):
        qty, source = assigned[idx]
        _anchor, _new = listing_anchor(first_order, created_at, cutoff)
        if first_order is None:
            no_first_order_count += 1  # 统计：首单缺失（已回退创建日期判定）
        # v4 新品保护：锚定 3 个月内且月销 0~10（销量档 E）→ D，不掉落 E；
        # 三个月以上 0 销量按销量档归 E，不进 D
        g = resolve_grade(qty, _new)
        if _new and g == "D":
            new_count += 1
        insert_rows.append({
            "tenant_id": tenant_id,
            "period": period,
            "asin": asin,
            "account": account or "",
            "grade": g,
            "monthly_sales": int(qty),
            "sales_source": source,
            "is_new_product": _new,
            "grade_rule_version": GRADE_VERSION,
            "prev_grade": prev_map.get((asin, account or "")),
            "computed_at": now,
            "computed_by": computed_by,
            "created_at": now,
            "updated_at": now,
        })

    db.query(ProductSalesGrade).filter(
        ProductSalesGrade.tenant_id == tenant_id,
        ProductSalesGrade.period == period,
    ).delete(synchronize_session=False)
    if insert_rows:
        db.bulk_insert_mappings(ProductSalesGrade, insert_rows, return_defaults=False)
    db.commit()

    # ===== 5. 统计 =====
    distribution = {g: 0 for g in GRADES}
    source_count = {SOURCE_PRODUCT_SALES: 0, SOURCE_FALLBACK: 0, SOURCE_NO_DATA: 0}
    for r in insert_rows:
        distribution[r["grade"]] += 1
        source_count[r["sales_source"]] += 1

    prev_distribution = None
    shift_warning = False
    if prev_rows:
        prev_distribution = {g: 0 for g in GRADES}
        for _, _, g in prev_rows:
            if g in prev_distribution:
                prev_distribution[g] += 1
        total_now = max(1, len(insert_rows))
        total_prev = max(1, len(prev_rows))
        for g in GRADES:
            if abs(distribution[g] / total_now - prev_distribution[g] / total_prev) > 0.20:
                shift_warning = True
                break

    if degraded:
        logger.warning("等级计算 period=%s 在该月内无快照，已退用全局最新快照 %s", period, snap_date)
    if multi_asin_skus:
        logger.warning("等级计算发现同 msku 跨多个 asin（已均摊）: %s", multi_asin_skus[:10])
    if unmapped:
        logger.warning(
            "等级计算 period=%s 未映射销量 sku %s 个（多为下架品），样例: %s",
            period, len(unmapped), dict(list(unmapped.items())[:_UNMAPPED_SAMPLE_LIMIT]),
        )

    # 等级库已变：筛选候选缓存必须立即失效（池行集由 SQL 实时合并，无全量缓存）
    _FACET_CACHE.clear()
    _DIST_CACHE.clear()
    _CTX_CACHE.clear()

    return {
        "ok": True,
        "period": period,
        "snapshot_date": snap_date.isoformat(),
        "degraded_snapshot": degraded,
        "rows": len(insert_rows),
        "distribution": distribution,
        "prev_distribution": prev_distribution,
        "shift_warning": shift_warning,
        "source_count": source_count,
        "new_product_rows": new_count,
        "no_first_order_rows": no_first_order_count,
        "unmapped_count": len(unmapped),
        "unmapped_sample": dict(list(unmapped.items())[:_UNMAPPED_SAMPLE_LIMIT]),
        "multi_asin_skus": multi_asin_skus[:20],
        "computed_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "computed_by": computed_by,
    }


# ===== 后台重算任务（非阻塞 + 同租户单飞）=====
# 项目强制单进程（main.py workers=1），FastAPI 多线程内用内存状态机 + 互斥锁协调：
# 同一租户同一时间仅允许一个重算任务；多人同时点击时后到请求返回 running，
# 前端直接接入同一任务的进度轮询，不会重复计算。
_RECOMPUTE_STATUS: dict = {}
_RECOMPUTE_GUARD = threading.Lock()


def _idle_recompute_status() -> dict:
    return {
        "is_running": False,
        "period": None,
        "progress": 0,
        "step": "",
        "started_at": None,
        "finished_at": None,
        "started_by": None,
        "result": None,
        "error": None,
    }


def get_recompute_status(tenant_id: int) -> dict:
    """获取租户当前后台重算状态（浅拷贝，避免调用方改到内部状态）。"""
    with _RECOMPUTE_GUARD:
        cur = _RECOMPUTE_STATUS.get(tenant_id)
        return dict(cur) if cur else _idle_recompute_status()


def _update_recompute_status(tenant_id: int, **kwargs) -> None:
    with _RECOMPUTE_GUARD:
        cur = _RECOMPUTE_STATUS.get(tenant_id)
        if cur is None:
            cur = _idle_recompute_status()
            _RECOMPUTE_STATUS[tenant_id] = cur
        cur.update(kwargs)


def _do_recompute_background(tenant_id: int, period: str, computed_by: str) -> None:
    """后台线程：独立 DB Session 执行全量重算，结果写回内存状态机。"""
    from database.database import SessionLocal

    db = SessionLocal()
    started = _time.time()
    try:
        _update_recompute_status(
            tenant_id, progress=10, step="正在按上月销量重算全部产品等级…")
        result = recompute_grades(db, tenant_id, period=period, computed_by=computed_by)
        result = dict(result or {})
        result["elapsed_ms"] = int((_time.time() - started) * 1000)
        finished_at = datetime.now().isoformat(timespec="seconds")
        if result.get("ok"):
            _update_recompute_status(
                tenant_id,
                is_running=False,
                progress=100,
                finished_at=finished_at,
                result=result,
                error=None,
                step=(
                    f"重算完成：{result.get('rows', 0)} 行，"
                    f"耗时 {result['elapsed_ms'] / 1000:.1f} 秒"
                ),
            )
        else:
            err = result.get("error") or "重算失败"
            _update_recompute_status(
                tenant_id,
                is_running=False,
                progress=100,
                finished_at=finished_at,
                result=result,
                error=err,
                step=f"重算失败：{err}",
            )
    except Exception as e:  # noqa: BLE001 后台线程异常必须回收状态机，避免永远「重算中」
        try:
            db.rollback()
        except Exception:
            pass
        logger.exception("等级池后台重算失败 tenant=%s period=%s", tenant_id, period)
        _update_recompute_status(
            tenant_id,
            is_running=False,
            progress=100,
            finished_at=datetime.now().isoformat(timespec="seconds"),
            result=None,
            error=str(e),
            step=f"重算失败：{e}",
        )
    finally:
        db.close()


def start_recompute_async(tenant_id: int, period: str = None,
                          computed_by: str = "manual") -> dict:
    """启动后台重算（非阻塞；同租户单飞，重复触发返回 running）。

    返回字段供前端区分：
    - started=True：已启动新任务，前端开始轮询 recompute-status
    - started=False, reason="running"：已有任务在运行，前端直接接入同一任务轮询
    - started=False, reason="thread_failed"：后台线程启动失败
    """
    period = period or get_current_period()
    with _RECOMPUTE_GUARD:
        cur = _RECOMPUTE_STATUS.get(tenant_id)
        if cur and cur.get("is_running"):
            return {
                "started": False,
                "reason": "running",
                "message": "等级池重算任务正在后台运行中",
                "period": cur.get("period"),
                "status": dict(cur),
            }
        status = {
            "is_running": True,
            "period": period,
            "progress": 0,
            "step": "任务已提交，等待后台执行…",
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
            "started_by": computed_by,
            "result": None,
            "error": None,
        }
        _RECOMPUTE_STATUS[tenant_id] = status
        try:
            thread = threading.Thread(
                target=_do_recompute_background,
                args=(tenant_id, period, computed_by),
                daemon=True,
            )
            thread.start()
        except Exception as e:  # noqa: BLE001
            status.update(
                is_running=False,
                progress=100,
                finished_at=datetime.now().isoformat(timespec="seconds"),
                error=f"启动后台线程失败: {e}",
                step=f"启动失败: {e}",
            )
            return {
                "started": False,
                "reason": "thread_failed",
                "message": f"启动后台线程失败: {e}",
                "period": period,
                "status": dict(status),
            }
        return {
            "started": True,
            "reason": None,
            "message": "等级池重算任务已转入后台执行",
            "period": period,
            "status": dict(status),
        }


def get_current_grade_period(db: Session, tenant_id: int):
    """等级池当前期与生成时间。无数据返回 (None, None)。"""
    # 必须确定性取**最新期**：此前缺 ORDER BY，MySQL 可能返回旧期（2026-10），
    # 导致库存机器人「按等级筛选」用的期与列表展示（MAX(period)）不一致 → 筛 A 混出 C/B 行。
    row = db.query(
        ProductSalesGrade.period,
        func.max(ProductSalesGrade.computed_at),
    ).filter(
        ProductSalesGrade.tenant_id == tenant_id,
        ProductSalesGrade.deleted_at.is_(None),
    ).group_by(ProductSalesGrade.period).order_by(ProductSalesGrade.period.desc()).first()
    if not row or not row[0]:
        return None, None
    return row[0], row[1]


def _grade_base_query(db: Session, tenant_id: int, user_stores, keyword: str = None,
                      account=None, country=None, holiday_filter=None,
                      grade_filter=None):
    """等级池基础查询：可见快照行（含共享子行）JOIN 当前等级。

    复用 inventory_service 的可见行漏斗（铁律：不另写过滤），并开启
    include_shared_children 让有父行的共享子行也进池。
    等级池只展示子产品行：父汇总行（多国家合并口径=总销量）与排除国家不展示。
    返回 ORM Query（InventorySnapshot, ProductSalesGrade）或 None（无可见行）。
    """
    from services.inventory_service import (
        build_visible_snapshots, build_keep_cond,
    )

    latest = db.query(func.max(InventorySnapshot.snapshot_date)).filter(
        InventorySnapshot.tenant_id == tenant_id).scalar()
    if not latest:
        return None, None, None

    # user_stores=None → 不做店铺隔离（admin 语义，与 visible_store_names 一致）
    stores = user_stores

    visible_subq = build_visible_snapshots(
        db, tenant_id, latest, keyword=keyword, holiday_filter=holiday_filter,
        account=account, country=country, user_stores=stores,
        include_shared_children=True,
    )
    if visible_subq is None:
        return None, None, latest

    cur_period = db.query(func.max(ProductSalesGrade.period)).filter(
        ProductSalesGrade.tenant_id == tenant_id,
        ProductSalesGrade.deleted_at.is_(None),
    ).scalar()
    if not cur_period:
        return "NO_GRADES", None, latest

    q = db.query(InventorySnapshot, ProductSalesGrade).outerjoin(
        ProductSalesGrade,
        and_(
            ProductSalesGrade.tenant_id == tenant_id,
            ProductSalesGrade.period == cur_period,
            ProductSalesGrade.deleted_at.is_(None),
            ProductSalesGrade.asin == InventorySnapshot.asin,
            func.coalesce(ProductSalesGrade.account, "") == func.coalesce(InventorySnapshot.account, ""),
        ),
    ).filter(
        InventorySnapshot.tenant_id == tenant_id,
        InventorySnapshot.snapshot_date == latest,
        InventorySnapshot.id.in_(visible_subq),
        InventorySnapshot.deleted_at.is_(None),
        # 只展示子产品行：父汇总行（多国家合并口径=总销量）不展示（NULL 安全写法）
        or_(InventorySnapshot.summary_flag.is_(None),
            InventorySnapshot.summary_flag != "是"),
        # 排除国家（巴西/墨西哥/欧洲小国/小站点）不展示
        or_(InventorySnapshot.country.is_(None),
            InventorySnapshot.country.notin_(sorted(GRADE_EXCLUDED_COUNTRIES))),
    )
    keep_cond = build_keep_cond(db, tenant_id, holiday_filter)
    if keep_cond is not None:
        q = q.filter(keep_cond)
    if grade_filter:
        q = q.filter(ProductSalesGrade.grade.in_(grade_filter))
    return q, cur_period, latest


# ===== 欧洲四国共享库存组：德/法/意/西 合计定级（2026-12-07 用户拍板）=====
# 四国共享同一库存、销量无法按国拆分 → 池里合并为 1 行，等级按「四国合计销量」定档。
# 仅作用于等级池展示；库存机器人仍显示各国行级等级（落库口径不变）。
EU_GROUP_COUNTRIES = ("德国", "法国", "意大利", "西班牙")
SOURCE_EU_GROUP = "eu_group"

# 筛选候选缓存（国家 / 店铺）：只随可见范围与快照日变化
_FACET_CACHE: dict = {}
_FACET_TTL = 300.0
_FACET_CACHE_MAX = 64


def _cache_engine_key(db: Session):
    try:
        return db.get_bind()
    except Exception:  # pragma: no cover - 极端情况退化为不缓存
        return None


_CTX_CACHE: dict = {}
_CTX_TTL = 60.0


def _pool_context(db: Session, tenant_id: int):
    """(最新快照日, 当前等级期)，60s 进程缓存 —— MAX() 在远程库要 ~1s，且每请求都要用。"""
    key = (_cache_engine_key(db), tenant_id)
    hit = _CTX_CACHE.get(key)
    if hit and _time.monotonic() - hit[0] < _CTX_TTL:
        return hit[1]
    latest = db.query(func.max(InventorySnapshot.snapshot_date)).filter(
        InventorySnapshot.tenant_id == tenant_id).scalar()
    period = db.query(func.max(ProductSalesGrade.period)).filter(
        ProductSalesGrade.tenant_id == tenant_id,
        ProductSalesGrade.deleted_at.is_(None),
    ).scalar()
    val = (latest, period)
    if len(_CTX_CACHE) >= 64:
        _CTX_CACHE.clear()
    _CTX_CACHE[key] = (_time.monotonic(), val)
    return val


def _eu_cond():
    """欧洲四国共享库存行（要合并的那些）。"""
    return and_(
        InventorySnapshot.country.in_(EU_GROUP_COUNTRIES),
        InventorySnapshot.summary_flag == "共享库存",
    )


def _not_eu_cond():
    """非合并行（NULL 安全：country/flag 为空的行走这支）。"""
    return or_(
        InventorySnapshot.country.is_(None),
        InventorySnapshot.country.notin_(EU_GROUP_COUNTRIES),
        InventorySnapshot.summary_flag.is_(None),
        InventorySnapshot.summary_flag != "共享库存",
    )


def _like_escape(v: str) -> str:
    return (v or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _pool_union(db: Session, tenant_id: int, stores, latest, cur_period, holiday_filter):
    """池行集（合并后）：普通行 UNION ALL 欧洲四国共享组。

    合并与分页都在 SQL 侧完成 —— 远程库带宽是瓶颈（拉 2.8 万行进 Python
    再合并实测 15~22s），这里只回当前页。
    可见性铁律不变：仍走 inventory_service.build_visible_snapshots。
    """
    from services.inventory_service import build_visible_snapshots, build_keep_cond
    from models.restock import ReplenishmentDecision

    visible_subq = build_visible_snapshots(
        db, tenant_id, latest, user_stores=stores, include_shared_children=True,
    )
    if visible_subq is None:
        return None

    keep_cond = build_keep_cond(db, tenant_id, holiday_filter)
    if keep_cond is None:
        is_keep = literal(1)
        decision_join = None
    else:
        is_keep = case((keep_cond, 1), else_=0)
        decision_join = (ReplenishmentDecision, and_(
            ReplenishmentDecision.snapshot_id == InventorySnapshot.id,
            ReplenishmentDecision.snapshot_date == latest,
            ReplenishmentDecision.tenant_id == tenant_id,
        ))

    base = (
        InventorySnapshot.tenant_id == tenant_id,
        InventorySnapshot.snapshot_date == latest,
        InventorySnapshot.deleted_at.is_(None),
        InventorySnapshot.id.in_(visible_subq),
        or_(InventorySnapshot.summary_flag.is_(None), InventorySnapshot.summary_flag != "是"),
        or_(InventorySnapshot.country.is_(None),
            InventorySnapshot.country.notin_(sorted(GRADE_EXCLUDED_COUNTRIES))),
    )

    new_cutoff = new_product_cutoff(latest)
    # 锚定上架时间：首单优先，缺失回退 Listing 创建日期（2026-12-08 口径）
    anchor_plain = func.coalesce(
        InventorySnapshot.listing_first_order_at,
        func.date(InventorySnapshot.listing_created_at),
    )

    grade_join = (ProductSalesGrade, and_(
        ProductSalesGrade.tenant_id == tenant_id,
        ProductSalesGrade.period == cur_period,
        ProductSalesGrade.deleted_at.is_(None),
        ProductSalesGrade.asin == InventorySnapshot.asin,
        ProductSalesGrade.account == InventorySnapshot.account,
    ))

    # ① 普通行（非欧洲共享组）：一行到底
    plain = select(
        InventorySnapshot.asin.label("asin"),
        InventorySnapshot.sku.label("sku"),
        InventorySnapshot.msku.label("msku"),
        InventorySnapshot.product_name.label("product_name"),
        InventorySnapshot.account.label("account"),
        InventorySnapshot.country.label("country"),
        InventorySnapshot.summary_flag.label("summary_flag"),
        # v4 新品保护：锚定 3 个月内且月销 0~10 → D；其余按已定等级（E=0~10）
        # （查询期按当前快照锚点覆写，防查询期与计算期漂移）
        case((and_(ProductSalesGrade.grade.isnot(None),
                   anchor_plain >= new_cutoff,
                   func.coalesce(ProductSalesGrade.monthly_sales, 0)
                   <= NEW_PRODUCT_PROTECT_MAX_SALES), literal("D")),
             else_=ProductSalesGrade.grade).label("grade"),
        ProductSalesGrade.monthly_sales.label("monthly_sales"),
        ProductSalesGrade.sales_source.label("sales_source"),
        ProductSalesGrade.prev_grade.label("prev_grade"),
        ProductSalesGrade.computed_at.label("computed_at"),
        anchor_plain.label("listing_first_order_at"),
        case((anchor_plain >= new_cutoff, 1), else_=0).label("is_new"),
        literal(0).label("is_group"),
        is_keep.label("is_keep"),
        literal(1).label("group_n"),
    ).select_from(InventorySnapshot).outerjoin(*grade_join)
    if decision_join is not None:
        plain = plain.outerjoin(*decision_join)
    plain = plain.where(*base, _not_eu_cond())

    # ② 欧洲共享组：按 (asin, msku) 聚合，等级由四国合计销量重新定档
    total_sales = func.coalesce(
        func.sum(func.coalesce(ProductSalesGrade.monthly_sales, 0)), 0)
    has_grade = func.count(ProductSalesGrade.grade) > 0
    group_n = func.count()
    tier = case(
        (total_sales >= 301, "S"), (total_sales >= 101, "A"),
        (total_sales >= 31, "B"), (total_sales >= 11, "C"),
        else_="E",
    )
    merged = select(
        InventorySnapshot.asin.label("asin"),
        func.max(InventorySnapshot.sku).label("sku"),
        func.max(InventorySnapshot.msku).label("msku"),
        func.max(InventorySnapshot.product_name).label("product_name"),
        func.replace(func.group_concat(InventorySnapshot.account), ",", "、").label("account"),
        func.replace(func.group_concat(InventorySnapshot.country), ",", "、").label("country"),
        literal("共享库存").label("summary_flag"),
        # v4 新品保护：四国最早锚点在 3 个月内 且 合计销量 ≤10 → D；否则按合计销量定档（0~10→E）
        case((and_(has_grade, func.min(anchor_plain) >= new_cutoff,
                   total_sales <= NEW_PRODUCT_PROTECT_MAX_SALES), literal("D")),
             (has_grade, tier),
             else_=literal(None)).label("grade"),
        case((has_grade, total_sales), else_=literal(None)).label("monthly_sales"),
        case((has_grade, literal(SOURCE_EU_GROUP)), else_=literal(None)).label("sales_source"),
        # 多国合计没有可比的上期口径 → 置空（前端显示「—」）；单国组保留
        case((group_n >= 2, literal(None)),
             else_=func.max(ProductSalesGrade.prev_grade)).label("prev_grade"),
        func.max(ProductSalesGrade.computed_at).label("computed_at"),
        func.min(anchor_plain).label("listing_first_order_at"),
        case((func.min(anchor_plain) >= new_cutoff, 1), else_=0).label("is_new"),
        literal(1).label("is_group"),
        func.max(is_keep).label("is_keep"),
        group_n.label("group_n"),
    ).select_from(InventorySnapshot).outerjoin(*grade_join)
    if decision_join is not None:
        merged = merged.outerjoin(*decision_join)
    merged = merged.where(*base, _eu_cond()).group_by(
        InventorySnapshot.asin, func.coalesce(InventorySnapshot.msku, ""))

    return union_all(plain, merged).subquery("pool")


def _store_bound_conds(col, store: str):
    """合并行店铺列的「顿号边界」精确匹配（防 F-DE 命中 F-DE2 之类越权）。"""
    v = _like_escape(store)
    return or_(
        col == store,
        col.like(f"{v}、%", escape="\\"),
        col.like(f"%、{v}、%", escape="\\"),
        col.like(f"%、{v}", escape="\\"),
    )


def _pool_filter_conds(t, keyword, grades, account, country):
    """合并行集上的筛选条件（t = 物化表 或 union 子查询，二者列名一致）。

    country/account 可能是「德国、法国…」「店A、店B」拼接串 → 包含即命中，
    所以选中任一成员国/任一店铺都能筛出该合并行。
    """
    conds = []
    if grades:
        conds.append(t.c.grade.in_(list(grades)))
    if country:
        conds.append(or_(*[
            t.c.country.like(f"%{_like_escape(v)}%", escape="\\") for v in country]))
    if account:
        conds.append(or_(*[
            t.c.account.like(f"%{_like_escape(v)}%", escape="\\") for v in account]))
    if keyword:
        kw = f"%{_like_escape(keyword.strip())}%"
        conds.append(or_(
            t.c.asin.like(kw, escape="\\"),
            t.c.product_name.like(kw, escape="\\"),
            t.c.sku.like(kw, escape="\\"),
            t.c.msku.like(kw, escape="\\"),
        ))
    return conds


_DIST_CACHE: dict = {}
_DIST_TTL = 600.0


def _pool_distribution(db: Session, t, conds, cache_key=None):
    """一次 group by (grade, is_new) 得出六档计数、各档新品数与 total。

    含 grade 为空的组（保证 total 准确）；新品数用于 D 档（新品保护）计数。
    """
    if cache_key is not None:
        hit = _DIST_CACHE.get(cache_key)
        if hit and _time.monotonic() - hit[0] < _DIST_TTL:
            return hit[1], hit[2], hit[3]
    distribution = {g: 0 for g in GRADES}
    new_by_grade = {g: 0 for g in GRADES}
    total = 0
    for g, nw, c in db.execute(
        select(t.c.grade, t.c.is_new, func.count()).where(*conds)
        .group_by(t.c.grade, t.c.is_new)
    ).all():
        total += c
        if g in distribution:
            distribution[g] += c
            if nw:
                new_by_grade[g] += c
    if cache_key is not None:
        if len(_DIST_CACHE) >= 64:
            _DIST_CACHE.clear()
        _DIST_CACHE[cache_key] = (_time.monotonic(), distribution, new_by_grade, total)
    return distribution, new_by_grade, total


def _dist_key(db: Session, tenant_id, stores, latest, cur_period, holiday_filter,
              keyword, grades, account, country):
    return (_cache_engine_key(db), tenant_id,
            tuple(sorted(stores)) if stores else None, str(latest), str(cur_period),
            str(holiday_filter), (keyword or "").strip().lower(),
            tuple(sorted(grades or ())), tuple(sorted(account or ())),
            tuple(sorted(country or ())))


def _pool_item(row) -> dict:
    order = {c: i for i, c in enumerate(EU_GROUP_COUNTRIES)}
    # 合并行是「德国、法国…」顿号串（物化表/子查询里都用顿号拼）
    countries = sorted({c.strip() for c in (row.country or "").split("、") if c.strip()},
                       key=lambda c: order.get(c, 99))
    accounts = sorted({a.strip() for a in (row.account or "").split("、") if a.strip()})
    at = row.computed_at
    return {
        "snapshot_id": None,
        "asin": row.asin,
        "sku": row.sku,
        "msku": row.msku,
        "product_name": row.product_name,
        "account": "、".join(accounts),
        "country": "、".join(countries),
        "summary_flag": row.summary_flag,
        "grade": row.grade,
        "monthly_sales": row.monthly_sales,
        "sales_source": row.sales_source,
        "prev_grade": row.prev_grade,
        "computed_at": at.strftime("%Y-%m-%d %H:%M") if at else None,
        "listing_first_order_at": row.listing_first_order_at.isoformat()
        if getattr(row, "listing_first_order_at", None) else None,
        "is_new": bool(getattr(row, "is_new", 0)),
        "group_countries": countries,
        "group_accounts": accounts,
        "is_group": bool(row.is_group),
    }


def _pool_facets(db: Session, tenant_id: int, stores, latest):
    """筛选候选（国家 / 店铺）：取池口径快照行（可见 + 非父行 + 非排除国家）的去重值。"""
    from services.inventory_service import build_visible_snapshots

    key = (_cache_engine_key(db), tenant_id,
           tuple(sorted(stores)) if stores else None, str(latest))
    now = _time.monotonic()
    hit = _FACET_CACHE.get(key)
    if hit and now - hit[0] < _FACET_TTL:
        return hit[1]

    out = {"countries": [], "accounts": []}
    visible_subq = build_visible_snapshots(
        db, tenant_id, latest, user_stores=stores, include_shared_children=True,
    )
    if visible_subq is not None:
        pairs = db.execute(select(
            InventorySnapshot.country, InventorySnapshot.account,
        ).where(
            InventorySnapshot.tenant_id == tenant_id,
            InventorySnapshot.snapshot_date == latest,
            InventorySnapshot.deleted_at.is_(None),
            InventorySnapshot.id.in_(visible_subq),
            or_(InventorySnapshot.summary_flag.is_(None), InventorySnapshot.summary_flag != "是"),
            or_(InventorySnapshot.country.is_(None),
                InventorySnapshot.country.notin_(sorted(GRADE_EXCLUDED_COUNTRIES))),
        ).distinct()).all()
        out = {
            "countries": sorted({c for c, _a in pairs if c}),
            "accounts": sorted({a for _c, a in pairs if a}),
        }

    if len(_FACET_CACHE) >= _FACET_CACHE_MAX:
        _FACET_CACHE.clear()
    _FACET_CACHE[key] = (now, out)
    return out


# ===== 物化池表（合并结果落地，分页/筛选变普通表查询；见 models/grade_pool_row.py）=====
_POOL_REFRESH_LOCK = threading.Lock()


def _pool_cache_stale(db: Session, tenant_id: int, latest, cur_period) -> bool:
    cnt, max_at = db.query(
        func.count(GradePoolRow.id), func.max(GradePoolRow.computed_at),
    ).filter(
        GradePoolRow.tenant_id == tenant_id,
        GradePoolRow.snapshot_date == latest,
        GradePoolRow.period == cur_period,
        GradePoolRow.deleted_at.is_(None),
    ).first() or (0, None)
    if not cnt:
        return True
    # 排除国家口径可能调整（如新增小站点）：物化表若残留排除国家行 → 视为过期并重建，
    # 避免必须手动重算后池里旧国家行才消失
    excluded_present = db.query(GradePoolRow.id).filter(
        GradePoolRow.tenant_id == tenant_id,
        GradePoolRow.country.in_(sorted(GRADE_EXCLUDED_COUNTRIES)),
    ).first()
    if excluded_present:
        return True
    grade_at = db.query(func.max(ProductSalesGrade.computed_at)).filter(
        ProductSalesGrade.tenant_id == tenant_id,
        ProductSalesGrade.period == cur_period,
        ProductSalesGrade.deleted_at.is_(None),
    ).scalar()
    return max_at != grade_at


def _ensure_pool_cache(db: Session, tenant_id: int, latest, cur_period) -> bool:
    """确保物化池表是当前版本；返回 True 表示可用。

    重建 = DELETE 该租户 + INSERT ... SELECT（服务端一次聚合，不拉数据到应用）。
    """
    if not _pool_cache_stale(db, tenant_id, latest, cur_period):
        return True
    with _POOL_REFRESH_LOCK:
        if not _pool_cache_stale(db, tenant_id, latest, cur_period):
            return True
        p = _pool_union(db, tenant_id, None, latest, cur_period, "all")
        if p is None:
            return False
        db.query(GradePoolRow).filter(
            GradePoolRow.tenant_id == tenant_id).delete(synchronize_session=False)
        cols = ["tenant_id", "snapshot_date", "period", "asin", "sku", "msku",
                "product_name", "account", "country", "summary_flag", "grade",
                "monthly_sales", "sales_source", "prev_grade", "computed_at",
                "listing_first_order_at", "is_new", "is_group", "group_n"]
        src = select(
            literal(tenant_id), literal(latest), literal(cur_period),
            p.c.asin, p.c.sku, p.c.msku, p.c.product_name, p.c.account, p.c.country,
            p.c.summary_flag, p.c.grade, p.c.monthly_sales, p.c.sales_source,
            p.c.prev_grade, p.c.computed_at, p.c.listing_first_order_at,
            p.c.is_new, p.c.is_group, p.c.group_n,
        )
        db.execute(insert(GradePoolRow).from_select(cols, src))
        db.commit()
        logger.info("等级池物化表已重建 tenant=%s latest=%s period=%s",
                    tenant_id, latest, cur_period)
    return True


def _pool_source(db: Session, tenant_id: int, stores, latest, cur_period, holiday_filter):
    """返回 (列容器 t, 基础条件 conds, 是否可用)。

    holiday_filter='all'（页面固定值）走物化表（快）；
    其它 KEEP 语义没有落表 → 退回实时 UNION（慢但口径正确）。
    """
    if holiday_filter == "all" and _ensure_pool_cache(db, tenant_id, latest, cur_period):
        conds = [
            GradePoolRow.tenant_id == tenant_id,
            GradePoolRow.snapshot_date == latest,
            GradePoolRow.period == cur_period,
            GradePoolRow.deleted_at.is_(None),
        ]
        if stores:
            conds.append(or_(*[_store_bound_conds(GradePoolRow.account, s) for s in stores]))
        return GradePoolRow.__table__, conds

    p = _pool_union(db, tenant_id, stores, latest, cur_period, holiday_filter)
    if p is None:
        return None, None
    return p, [p.c.is_keep > 0]


def list_grade_pool(db: Session, tenant_id: int, user_id: int = None, user_role: str = None,
                    keyword: str = None, grades=None, account=None, country=None,
                    holiday_filter=None, sort_field: str = None, sort_order: str = None,
                    page: int = 1, page_size: int = 20) -> dict:
    """等级池列表（含六档计数）。

    德/法/意/西 共享库存组在池内合并为 1 行，等级 = 四国合计销量定档。
    权限隔离：物化表在查询期按「顿号边界」匹配可见店铺；实时路径由漏斗内完成。
    """
    from services.inventory_service import visible_store_names

    empty = {"items": [], "total": 0, "page": page, "page_size": page_size,
             "period": None, "distribution": {g: 0 for g in GRADES},
            "distribution_new": {g: 0 for g in GRADES}, "new_total": 0,
             "countries": [], "accounts": []}
    stores = visible_store_names(db, tenant_id, user_id, user_role)
    if stores == []:
        return empty

    latest, cur_period = _pool_context(db, tenant_id)
    if not latest or not cur_period:
        return {**empty, "period": cur_period}

    t, base = _pool_source(db, tenant_id, stores, latest, cur_period, holiday_filter)
    if t is None:
        return {**empty, "period": cur_period}

    conds = base + _pool_filter_conds(t, keyword, grades, account, country)
    distribution, new_by_grade, total = _pool_distribution(
        db, t, conds,
        cache_key=_dist_key(db, tenant_id, stores, latest, cur_period, holiday_filter,
                            keyword, grades, account, country))

    desc = (sort_order != "asc")
    rank_expr = case({g: r for g, r in GRADE_RANK.items()}, value=t.c.grade, else_=0)
    if sort_field == "monthly_sales":
        order = [func.coalesce(t.c.monthly_sales, 0).desc() if desc
                 else func.coalesce(t.c.monthly_sales, 0).asc(), t.c.asin, t.c.account]
    elif sort_field and sort_field != "grade" and sort_field in t.c:
        col = t.c[sort_field]
        order = [col.desc() if desc else col.asc(), t.c.account]
    else:
        # 同档内新品（锚定 3 个月内）置顶（D 档本身即新品保护档）
        order = [rank_expr.desc() if desc else rank_expr.asc(),
                 t.c.is_new.desc(), t.c.asin, t.c.account]

    rows = db.execute(
        select(t).where(*conds).order_by(*order)
        .limit(page_size).offset((page - 1) * page_size)
    ).all()
    facets = _pool_facets(db, tenant_id, stores, latest)
    return {"items": [_pool_item(r) for r in rows], "total": total,
            "page": page, "page_size": page_size, "period": cur_period,
            "distribution": distribution,
            "distribution_new": new_by_grade,
            "new_total": sum(new_by_grade.values()),
            "countries": facets["countries"], "accounts": facets["accounts"]}


def grade_pool_summary(db: Session, tenant_id: int, user_id: int = None,
                       user_role: str = None, keyword: str = None, grades=None,
                       account=None, country=None, holiday_filter=None) -> dict:
    """等级池六档统计 + 数据完整性提示（与列表同一份行集，口径不会漂）。"""
    from services.inventory_service import visible_store_names

    base = {"period": None, "distribution": {g: 0 for g in GRADES},
            "distribution_new": {g: 0 for g in GRADES}, "new_total": 0,
            "total": 0, "fallback_ratio": 0, "integrity_warning": None}
    stores = visible_store_names(db, tenant_id, user_id, user_role)
    if stores == []:
        return base

    latest, cur_period = _pool_context(db, tenant_id)
    if not latest or not cur_period:
        return {**base, "period": cur_period}

    t, base_conds = _pool_source(db, tenant_id, stores, latest, cur_period, holiday_filter)
    if t is None:
        return {**base, "period": cur_period}

    conds = base_conds + _pool_filter_conds(t, keyword, grades, account, country)
    distribution, new_by_grade, total = _pool_distribution(
        db, t, conds,
        cache_key=_dist_key(db, tenant_id, stores, latest, cur_period, holiday_filter,
                            keyword, grades, account, country))
    fb_rows = db.execute(
        select(func.count()).where(*conds, t.c.sales_source == SOURCE_FALLBACK)
    ).scalar() or 0
    fallback_ratio = round(fb_rows / total, 4) if total else 0

    # 数据完整性：product_sales 当期天数覆盖率（全租户口径）
    integrity_warning = None
    start, end = _period_bounds(cur_period)
    days = db.query(func.count(func.distinct(ProductSales.date))).filter(
        ProductSales.tenant_id == tenant_id,
        ProductSales.date >= start,
        ProductSales.date <= end,
    ).scalar() or 0
    period_days = (end - start).days + 1
    if days and days / period_days < 0.9:
        integrity_warning = (
            f"上月销量数据仅覆盖 {days}/{period_days} 天，本期等级仅供参考"
        )

    return {"period": cur_period, "distribution": distribution,
            "distribution_new": new_by_grade, "new_total": sum(new_by_grade.values()),
            "total": total,
            "fallback_ratio": fallback_ratio, "integrity_warning": integrity_warning}



def attach_grades(db: Session, tenant_id: int, items: list) -> None:
    """给库存列表 items（dict，含 asin/account）就地合并等级字段。

    命中 (asin, account) 的行显示 grade/monthly_sales/sales_source；
    父汇总行与子行各有自己的等级；未生成的行不写字段（前端显示 -）。
    """
    if not items:
        return
    asins = list({it.get("asin") for it in items if it.get("asin")})
    if not asins:
        return
    # 与「按等级筛选」同源：统一走 get_current_grade_period（最新期），杜绝两处期口径漂移
    cur_period, _ = get_current_grade_period(db, tenant_id)
    if not cur_period:
        return
    rows = db.query(
        ProductSalesGrade.asin, ProductSalesGrade.account, ProductSalesGrade.grade,
        ProductSalesGrade.monthly_sales, ProductSalesGrade.sales_source,
        ProductSalesGrade.is_new_product,
    ).filter(
        ProductSalesGrade.tenant_id == tenant_id,
        ProductSalesGrade.period == cur_period,
        ProductSalesGrade.deleted_at.is_(None),
        ProductSalesGrade.asin.in_(asins),
    ).all()
    gmap = {(a, acc or ""): (g, ms, src, bool(nw)) for a, acc, g, ms, src, nw in rows}
    for it in items:
        hit = gmap.get((it.get("asin"), (it.get("account") or "")))
        if hit:
            it["grade"], it["monthly_sales"], it["sales_source"], it["is_new"] = hit


def notify_grade_failure(tenant_id: int, period: str, error: str) -> None:
    """等级池更新失败 → 站内通知 admin 角色（按天去重），自建 Session，吞异常。"""
    from database.database import SessionLocal
    from sqlalchemy import text

    db = None
    try:
        db = SessionLocal()
        title = f"等级池更新失败（{period}）"
        content = (
            f"产品月销量等级池 {period} 期自动更新失败，请到「等级池」页手动重算。\n"
            f"原因：{error}"
        )
        today = datetime.now().strftime("%Y-%m-%d")
        admins = db.execute(text(
            "SELECT DISTINCT u.id FROM users u "
            "JOIN roles r ON r.id = u.role_id AND r.deleted_at IS NULL "
            "WHERE u.tenant_id = :tid AND r.code = 'admin' "
            "AND u.deleted_at IS NULL AND u.status = 'active'"
        ), {"tid": tenant_id}).fetchall()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rows = []
        for (uid,) in admins:
            dup = db.execute(text(
                "SELECT COUNT(*) FROM notifications "
                "WHERE tenant_id = :tid AND user_id = :uid AND title = :title "
                "AND deleted_at IS NULL AND DATE(created_at) = :today"
            ), {"tid": tenant_id, "uid": uid, "title": title, "today": today}).scalar()
            if dup:
                continue
            rows.append({"tid": tenant_id, "uid": uid, "title": title,
                         "content": content, "now": now_str})
        if rows:
            db.execute(text(
                "INSERT INTO notifications "
                "(tenant_id, user_id, type, title, content, created_at, updated_at) "
                "VALUES (:tid, :uid, 'warning', :title, :content, :now, :now)"
            ), rows)
            db.commit()
            logger.warning("等级池失败通知已发送租户 %s：%s 条", tenant_id, len(rows))
    except Exception as e:  # noqa: BLE001 通知失败不允许阻塞主流程
        if db is not None:
            try:
                db.rollback()
            except Exception:
                pass
        logger.warning("等级池失败通知发送失败: %s", e)
    finally:
        if db is not None:
            db.close()
