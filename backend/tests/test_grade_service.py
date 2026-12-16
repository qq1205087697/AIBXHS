# -*- coding: utf-8 -*-
"""月销量等级 service 单元测试（内存 SQLite，不连正式库）

覆盖：
- classify_grade 全边界（10→E、300→A、0/NULL/负数→D、301→S）
- recompute_grades 行级三级归属：
    ① msku 唯一认领（product_sales 精确值）
    ② 同 msku 跨店 → store 大区→站点认领（唯一命中才认领，用户实例 B0COWBOY）
    ③ 认领失败 → 行级 sales_30d 折算（fallback_30d / no_data）
- 评级全量：父汇总行（合并口径）与全国家子行都评级（2026-12-07 二次拍板）
- 等级池展示层过滤：父汇总行不进池；排除国家（巴西/墨西哥/欧洲小国）不进池
- 「欧」合并多国歧义 → 不认领、全组 fallback
- 未映射 sku 清单、幂等重跑、租户隔离
- list_grade_pool：admin 全量 / 等级过滤 / 关键词 / rank 排序 / operator 店铺隔离
- attach_grades：库存列表出参合并
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pkgutil  # noqa: E402
import importlib  # noqa: E402
import models as _models_pkg  # noqa: E402

# models/__init__.py 导不全（缺 ProductSelection 等），必须动态导入全部模型，
# 否则 ORM mapper 初始化报 'ProductSelection' failed to locate
for _m in pkgutil.iter_modules(_models_pkg.__path__):
    importlib.import_module(f"models.{_m.name}")
import pytest  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from database.database import Base  # noqa: E402
from models.grade_pool_row import GradePoolRow  # noqa: E402
from models.product_grade import ProductSalesGrade  # noqa: E402
from models.product_sales import ProductSales  # noqa: E402
from models.restock import InventorySnapshot  # noqa: E402
from models.store import Store  # noqa: E402
import services.grade_service as svc  # noqa: E402

TENANT = 1
PERIOD = "2026-10"
SNAP_DATE = "2026-10-31"

# (id, summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at)
SNAP_ROWS = [
    (1, "是", "B0COWBOY", "USA-A-1635", "JeVenis-US、JeVenis-MX、JeVenis-BR", 162.0, "美国、墨西哥、巴西", "2025-01-01"),
    (2, "共享库存", "B0COWBOY", "USA-A-1635", "JeVenis-US", 161.0, "美国", "2025-01-01"),
    (3, "共享库存", "B0COWBOY", "USA-A-1635", "JeVenis-CA", 0.0, "加拿大", "2025-01-01"),
    (4, "共享库存", "B0COWBOY", "USA-A-1635", "JeVenis-MX", 0.0, "墨西哥", "2025-01-01"),   # 排除国家
    (5, "共享库存", "B0COWBOY", "USA-A-1635", "JeVenis-BR", 1.0, "巴西", "2025-01-01"),     # 排除国家
    (6, "0", "B0UNIQ", "USA-B-100", "G-USA", 50.0, "美国", "2025-01-01"),
    (7, "共享库存", "B0EU1", "EU-C-900", "D-EU-DE", 20.0, "德国", "2025-01-01"),
    (8, "共享库存", "B0EU1", "EU-C-900", "D-EU-FR", 5.0, "法国", "2025-01-01"),
    (9, "0", "B0NOMSKU", None, "E-US", 7.0, None, "2025-01-01"),
]

# (sku, store, sales_count) —— 同 sku 多日由多条记录模拟
SALES_ROWS = [
    ("USA-A-1635", "A美", 50), ("USA-A-1635", "A美", 51),   # 101 → A 档下边界
    ("USA-B-100", "G美", 95),
    ("EU-C-900", "C欧", 40),                                 # 「欧」歧义：DE/FR 两行都命中
    ("GHOST-1", "X美", 33),                                  # 无快照行 → 未映射
]

STORES = [(10, "JeVenis-US"), (11, "JeVenis-MX"), (12, "JeVenis-BR")]


def _make_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[
        InventorySnapshot.__table__, ProductSales.__table__,
        ProductSalesGrade.__table__, Store.__table__,
        GradePoolRow.__table__,
    ])
    TestingSession = sessionmaker(bind=engine)
    db = TestingSession()
    db.execute(text(
        "CREATE TABLE user_stores (id INTEGER PRIMARY KEY, user_id INTEGER, "
        "tenant_id INTEGER, store_id INTEGER)"))
    db.commit()
    return db


def _seed(db, tenant=TENANT):
    for rid, sf, asin, msku, account, s30, country, first_order in SNAP_ROWS:
        db.execute(text(
            "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
            "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at) "
            "VALUES (:id, :t, :d, NULL, :sf, :asin, :msku, :acc, :s30, :country, :fo)"),
            {"id": rid, "t": tenant, "d": SNAP_DATE, "sf": sf, "asin": asin,
             "msku": msku, "acc": account, "s30": s30, "country": country,
             "fo": first_order})
    day = 1
    for sku, store, qty in SALES_ROWS:
        db.execute(text(
            "INSERT INTO product_sales (tenant_id, date, store, sku, sales_count, deleted_at) "
            "VALUES (:t, :d, :st, :sku, :q, NULL)"),
            {"t": tenant, "d": f"2026-10-{day:02d}", "st": store, "sku": sku, "q": qty})
        day += 1
    for sid, name in STORES:
        db.execute(text(
            "INSERT INTO stores (id, tenant_id, name, platform, inventory_name, status, "
            "created_at, updated_at, deleted_at) "
            "VALUES (:id, :t, :n, 'amazon', :n, 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, NULL)"),
            {"id": sid, "t": tenant, "n": name})
    db.commit()


@pytest.fixture()
def db_session():
    db = _make_db()
    _seed(db)
    yield db
    db.close()


# ===== classify_grade =====

@pytest.mark.parametrize("sales,expected", [
    (None, "D"), (-5, "D"), (0, "D"),
    (1, "E"), (9, "E"), (10, "E"),
    (11, "C"), (30, "C"),
    (31, "B"), (100, "B"),
    (101, "A"), (300, "A"),
    (301, "S"), (9999, "S"),
])
def test_classify_grade_boundaries(sales, expected):
    assert svc.classify_grade(sales) == expected


# ===== recompute_grades =====

def test_recompute_user_example(db_session):
    """用户实例（2026-12-07 二次拍板）：评级全量（父行合并口径 + 全国家子行），
    等级池展示层才过滤（见 pool_* 用例）"""
    result = svc.recompute_grades(db_session, TENANT, period=PERIOD)
    assert result["ok"] is True
    assert result["rows"] == 9  # 全量：父行 + 5 子行（US/CA/MX/BR）+ B0UNIQ + EU×2 + B0NOMSKU

    rows = db_session.query(ProductSalesGrade).filter(
        ProductSalesGrade.tenant_id == TENANT,
        ProductSalesGrade.period == PERIOD,
        ProductSalesGrade.asin == "B0COWBOY",
    ).all()
    by_account = {r.account: r for r in rows}
    assert set(by_account) == {
        "JeVenis-US、JeVenis-MX、JeVenis-BR", "JeVenis-US", "JeVenis-CA",
        "JeVenis-MX", "JeVenis-BR"}

    father = by_account["JeVenis-US、JeVenis-MX、JeVenis-BR"]
    assert father.grade == "A" and father.monthly_sales == 101
    assert father.sales_source == "product_sales"

    us = by_account["JeVenis-US"]
    assert us.grade == "A" and us.monthly_sales == 101
    assert us.sales_source == "product_sales"

    ca = by_account["JeVenis-CA"]
    assert ca.grade == "D" and ca.monthly_sales == 0
    assert ca.sales_source == "no_data"

    mx = by_account["JeVenis-MX"]
    assert mx.grade == "D" and mx.monthly_sales == 0
    assert mx.sales_source == "no_data"

    br = by_account["JeVenis-BR"]
    assert br.grade == "E" and br.monthly_sales == 1
    assert br.sales_source == "fallback_30d"


def test_recompute_unique_claim_and_eu_ambiguity(db_session):
    """唯一认领 95→B；「欧」歧义组不认领、两行各自 fallback；无 msku 行 fallback"""
    result = svc.recompute_grades(db_session, TENANT, period=PERIOD)

    uniq = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period=PERIOD, asin="B0UNIQ").first()
    assert uniq.grade == "B" and uniq.monthly_sales == 95
    assert uniq.sales_source == "product_sales"

    de = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period=PERIOD, account="D-EU-DE").first()
    assert de.grade == "C" and de.monthly_sales == 20
    assert de.sales_source == "fallback_30d"

    fr = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period=PERIOD, account="D-EU-FR").first()
    assert fr.grade == "E" and fr.monthly_sales == 5
    assert fr.sales_source == "fallback_30d"

    nom = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period=PERIOD, asin="B0NOMSKU").first()
    assert nom.grade == "E" and nom.monthly_sales == 7

    assert result["source_count"]["product_sales"] == 3  # US 子行 + B0UNIQ + 父行合并
    assert result["source_count"]["fallback_30d"] == 4   # BR / DE / FR / NOMSKU
    assert result["source_count"]["no_data"] == 2        # CA / MX 子行
    assert result["unmapped_count"] == 1
    assert "GHOST-1" in result["unmapped_sample"]


def test_recompute_distribution_and_prev_grade(db_session):
    result = svc.recompute_grades(db_session, TENANT, period=PERIOD)
    assert result["distribution"] == {"S": 0, "A": 2, "B": 1, "C": 1, "D": 2, "E": 3}
    rows = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period=PERIOD).all()
    assert all(r.prev_grade is None for r in rows)
    assert all(r.grade_rule_version == svc.GRADE_VERSION for r in rows)


def test_recompute_idempotent(db_session):
    first = svc.recompute_grades(db_session, TENANT, period=PERIOD)
    second = svc.recompute_grades(db_session, TENANT, period=PERIOD)
    assert first["rows"] == second["rows"] == 9
    count = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period=PERIOD).count()
    assert count == 9  # 先删后插，不翻倍


def test_recompute_prev_grade_after_two_periods(db_session):
    """两期连跑：第二期 prev_grade 取第一期等级"""
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    # 造 11 月快照与销量，跑 2026-11
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, listing_first_order_at) "
        "VALUES (21, :t, '2026-11-30', NULL, '0', 'B0UNIQ', 'USA-B-100', 'G-USA', 88, "
        "'2025-01-01')"),
        {"t": TENANT})
    db_session.execute(text(
        "INSERT INTO product_sales (tenant_id, date, store, sku, sales_count, deleted_at) "
        "VALUES (:t, '2026-11-05', 'G美', 'USA-B-100', 250, NULL)"), {"t": TENANT})
    db_session.commit()
    result = svc.recompute_grades(db_session, TENANT, period="2026-11")
    assert result["ok"] is True
    nov = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period="2026-11", asin="B0UNIQ").first()
    assert nov.grade == "A" and nov.monthly_sales == 250
    assert nov.prev_grade == "B"  # 10 月 95 → B


def test_new_product_rule_force_d(db_session):
    """v3 新品规则（2026-12-08 修正）：仍按销量评级，**仅当新品销量落在 E（1~10）时升 D**；
    首单为空 → D（视为未动销）；monthly_sales 始终保留真实销量。"""
    from datetime import date
    # 快照日 2026-11-30 → cutoff = 2026-08-30
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at) "
        "VALUES (31, :t, '2026-11-30', NULL, '0', 'B0NEW1', 'USA-N-1', 'G-USA', 250, '美国', "
        "'2026-10-01')"), {"t": TENANT})
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at) "
        "VALUES (32, :t, '2026-11-30', NULL, '0', 'B0NEW2', 'USA-N-2', 'G-USA', 95, '美国', "
        "NULL)"), {"t": TENANT})
    # 保护期内新品 + 微量动销（5 件）→ 升 D
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at) "
        "VALUES (33, :t, '2026-11-30', NULL, '0', 'B0NEW3', 'USA-N-3', 'G-USA', 5, '美国', "
        "'2026-10-02')"), {"t": TENANT})
    # 首单缺失，回退 Listing 创建日期（2026-10-03 在保护期内）→ 新品
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at, "
        "listing_created_at) VALUES (34, :t, '2026-11-30', NULL, '0', 'B0NEW4', 'USA-N-4', "
        "'G-USA', 5, '美国', NULL, '2026-10-03 08:00:00')"), {"t": TENANT})
    for sku, qty, day in (("USA-N-1", 250, "2026-11-05"), ("USA-N-2", 95, "2026-11-06"),
                          ("USA-N-3", 5, "2026-11-07"), ("USA-N-4", 5, "2026-11-08")):
        db_session.execute(text(
            "INSERT INTO product_sales (tenant_id, date, store, sku, sales_count, deleted_at) "
            "VALUES (:t, :d, 'G美', :sku, :q, NULL)"), {"t": TENANT, "d": day, "sku": sku, "q": qty})
    db_session.commit()

    result = svc.recompute_grades(db_session, TENANT, period="2026-11")
    assert result["ok"] is True
    assert result["new_product_rows"] >= 1
    assert result["no_first_order_rows"] >= 1

    # 新品 250 件 → 照销量判 A（v3 核心变化：不再一律 D）
    new = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period="2026-11", asin="B0NEW1").first()
    assert new.grade == "A" and new.monthly_sales == 250 and new.is_new_product is True

    # 首单、创建时间都缺失 → 无法判新品，照销量判 B（95 件）
    unknown = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period="2026-11", asin="B0NEW2").first()
    assert unknown.grade == "B" and unknown.monthly_sales == 95
    assert unknown.is_new_product is False

    # 首单缺失但创建日期在保护期内 + 5 件 → 新品升 D
    fb = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period="2026-11", asin="B0NEW4").first()
    assert fb.grade == "D" and fb.monthly_sales == 5 and fb.is_new_product is True

    # listing_anchor 单元行为：首单优先 > 创建日期兜底
    from datetime import date as _d
    cut = _d(2026, 8, 30)
    assert svc.listing_anchor(_d(2026, 9, 1), None, cut) == (_d(2026, 9, 1), True)
    assert svc.listing_anchor(None, _d(2026, 10, 3), cut) == (_d(2026, 10, 3), True)
    assert svc.listing_anchor(None, _d(2026, 1, 5), cut) == (_d(2026, 1, 5), False)
    assert svc.listing_anchor(None, None, cut) == (None, False)

    # 新品 5 件（落在 E 档）→ 升 D，且打新品标
    small = db_session.query(ProductSalesGrade).filter_by(
        tenant_id=TENANT, period="2026-11", asin="B0NEW3").first()
    assert small.grade == "D" and small.monthly_sales == 5
    assert small.is_new_product is True

    # 边界：cutoff 前一天算老品，按销量评级
    assert svc.new_product_cutoff(date(2026, 11, 30)) == date(2026, 8, 30)
    assert svc.is_new_product(date(2026, 8, 30), date(2026, 8, 30)) is True
    assert svc.is_new_product(date(2026, 8, 29), date(2026, 8, 30)) is False
    assert svc.is_new_product(None, date(2026, 8, 30)) is False


def test_recompute_tenant_isolation(db_session):
    """其它租户无任何快照 → 返回 ok=False（无数据可算），不串租户"""
    result = svc.recompute_grades(db_session, 2, period=PERIOD)
    assert result["ok"] is False
    assert "无任何库存快照" in result["error"]
    count = db_session.query(ProductSalesGrade).filter_by(tenant_id=2).count()
    assert count == 0


# ===== list_grade_pool =====

def test_pool_admin_all(db_session):
    """列表口径（2026-12-07）：等级池只展示子产品行（含共享子行），
    父汇总行（合并口径=总销量）不进池；德法意西共享库存组合并为 1 行"""
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    result = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin", holiday_filter="all")
    assert result["total"] == 5  # US/CA 子行 + B0UNIQ + 欧洲合并行 + B0NOMSKU（父行/MX/BR 不进池）
    assert result["period"] == PERIOD
    assert result["distribution"]["A"] == 1
    accounts = {it["account"] for it in result["items"]}
    assert "JeVenis-US、JeVenis-MX、JeVenis-BR" not in accounts  # 父行不进池
    assert "JeVenis-MX" not in accounts and "JeVenis-BR" not in accounts  # 排除国家
    assert "JeVenis-US" in accounts  # 共享子行进池
    us = next(it for it in result["items"] if it["account"] == "JeVenis-US")
    assert us["grade"] == "A" and us["monthly_sales"] == 101

    # 德/法 共享库存 → 合并 1 行：20 + 5 = 25 → C（原来 DE=20→C、FR=5→E，两行不一致）
    eu = next(it for it in result["items"] if it["asin"] == "B0EU1")
    assert eu["account"] == "D-EU-DE、D-EU-FR"
    assert eu["country"] == "德国、法国"
    assert eu["monthly_sales"] == 25 and eu["grade"] == "C"
    assert eu["sales_source"] == svc.SOURCE_EU_GROUP
    assert eu["is_group"] is True
    assert eu["group_countries"] == ["德国", "法国"]


def test_eu_group_merge_and_single_row(db_session):
    """欧洲共享组按 asin+msku 合并；非欧洲行不做合并标记"""
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    result = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin", holiday_filter="all")
    eu = [it for it in result["items"] if it["asin"] == "B0EU1"]
    assert len(eu) == 1 and eu[0]["is_group"] is True
    # 单国行（美国）保持原样，不打合计标记
    us = next(it for it in result["items"] if it["asin"] == "B0UNIQ")
    assert us["is_group"] is False and us["country"] == "美国"
    assert us["sales_source"] != svc.SOURCE_EU_GROUP



def test_eu_group_new_product_forced_d(db_session):
    """欧洲合并组：四国**最早**首单在 3 个月内 → 整组强制 D（合计销量不参与定档）。

    构造：DE 首单 2026-09-10（新品）、FR 首单 2025-01-01（老品），各 20 件
    → 合计 40 本应 B，但按最早首单不是新品？不 —— 最早是 2025-01-01（老品）→ B。
    再构造一组：两国都是 2026-09-10 → 合计 40 应 B，但新品 → D。
    """
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at) "
        "VALUES (41, :t, '2026-10-31', NULL, '共享库存', 'B0EUNEW', 'EU-N-1', 'D-EU-DE', 3, "
        "'德国', '2026-09-10')"), {"t": TENANT})
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at) "
        "VALUES (42, :t, '2026-10-31', NULL, '共享库存', 'B0EUNEW', 'EU-N-1', 'D-EU-FR', 3, "
        "'法国', '2026-09-20')"), {"t": TENANT})
    # 对照：新品但四国合计 40 件 → 按销量判 B（不再强制 D）
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at) "
        "VALUES (43, :t, '2026-10-31', NULL, '共享库存', 'B0EUHIGH', 'EU-H-1', 'D-EU-DE', 20, "
        "'德国', '2026-09-11')"), {"t": TENANT})
    db_session.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, deleted_at, "
        "summary_flag, asin, msku, account, sales_30d, country, listing_first_order_at) "
        "VALUES (44, :t, '2026-10-31', NULL, '共享库存', 'B0EUHIGH', 'EU-H-1', 'D-EU-FR', 20, "
        "'法国', '2026-09-21')"), {"t": TENANT})
    for sku, qty, day in (("EU-N-1", 3, "2026-10-05"), ("EU-N-1", 3, "2026-10-06"),
                          ("EU-H-1", 20, "2026-10-07"), ("EU-H-1", 20, "2026-10-08")):
        db_session.execute(text(
            "INSERT INTO product_sales (tenant_id, date, store, sku, sales_count, deleted_at) "
            "VALUES (:t, :d, 'C欧', :sku, :q, NULL)"),
            {"t": TENANT, "d": day, "sku": sku, "q": qty})
    db_session.commit()

    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    rows = db_session.execute(text(
        "SELECT grade, monthly_sales, sales_source FROM product_sales_grades "
        "WHERE tenant_id=:t AND period=:p AND asin='B0EUNEW' AND deleted_at IS NULL"),
        {"t": TENANT, "p": PERIOD}).fetchall()
    assert len(rows) == 2
    for g, ms, src in rows:  # 行级：新品各 3 件（E 档）→ 升 D，销量保留真实值
        assert g == "D", (g, ms, src)

    # 池里合并成 1 行，等级同样 D（按四国最早首单 2026-09-10），销量=合计
    db_session.execute(text("DELETE FROM grade_pool_rows WHERE tenant_id=:t"), {"t": TENANT})
    result = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin", holiday_filter="all",
        keyword="B0EUNEW")
    assert result["total"] == 1
    it = result["items"][0]
    assert it["is_group"] is True and it["grade"] == "D"
    assert it["is_new"] is True and it["monthly_sales"] == 6
    # D 档新品计数同步（统计卡紫色用）
    assert result["distribution_new"]["D"] == 1

    # 对照：新品但合计 40 件 → B（保护期只影响 E 档）
    high = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin", holiday_filter="all",
        keyword="B0EUHIGH")
    assert high["total"] == 1
    assert high["items"][0]["grade"] == "B" and high["items"][0]["monthly_sales"] == 40


def test_pool_grade_filter_and_keyword(db_session):
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    only_a = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin",
        grades=["A"], holiday_filter="all")
    assert only_a["total"] == 1  # 仅 JeVenis-US 子行
    assert all(it["grade"] == "A" for it in only_a["items"])

    kw = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin",
        keyword="B0UNIQ", holiday_filter="all")
    assert kw["total"] == 1
    assert kw["items"][0]["asin"] == "B0UNIQ"


def test_pool_sort_by_grade_rank(db_session):
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    result = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin",
        holiday_filter="all", sort_field="grade", sort_order="desc")
    ranks = [svc.GRADE_RANK[it["grade"]] for it in result["items"]]
    assert ranks == sorted(ranks, reverse=True)
    assert ranks[0] == 5  # A（无 S）


def test_pool_operator_isolation(db_session):
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    # 未授权任何店铺 → 空
    empty = svc.list_grade_pool(
        db_session, TENANT, user_id=99, user_role="operator", holiday_filter="all")
    assert empty["total"] == 0
    # 授权 JeVenis-US → 精确匹配 US 子行（父行已不进池；G-USA 不匹配）
    db_session.execute(text(
        "INSERT INTO user_stores (user_id, tenant_id, store_id) VALUES (99, :t, 10)"),
        {"t": TENANT})
    db_session.commit()
    scoped = svc.list_grade_pool(
        db_session, TENANT, user_id=99, user_role="operator", holiday_filter="all")
    assert scoped["total"] == 1
    assert scoped["items"][0]["account"] == "JeVenis-US"
    assert scoped["items"][0]["grade"] == "A"


def test_pool_no_grades(db_session):
    result = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin", holiday_filter="all")
    assert result["total"] == 0
    assert result["period"] is None


def test_pool_facets_are_pool_scoped(db_session):
    """筛选候选取自等级池口径：不含排除国家、不含父行拼接店铺（2026-12-07 新增）"""
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    r = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin", holiday_filter="all")
    assert "巴西" not in r["countries"] and "墨西哥" not in r["countries"]
    assert "美国" in r["countries"] and "德国" in r["countries"]
    # 父汇总行的「店A、店B」拼接 account 不应出现在候选
    assert all("、" not in a for a in r["accounts"])
    assert "JeVenis-US" in r["accounts"]
    # 候选与筛选无关：选中某国后其余国家仍可选（避免下拉缩水）
    only_us = svc.list_grade_pool(
        db_session, TENANT, user_id=1, user_role="admin",
        country=["美国"], holiday_filter="all")
    assert only_us["countries"] == r["countries"]


def test_pool_summary(db_session):
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    summary = svc.grade_pool_summary(
        db_session, TENANT, user_id=1, user_role="admin", holiday_filter="all")
    assert summary["total"] == 5  # 欧洲两行合并为 1 行
    assert summary["distribution"]["A"] == 1
    assert summary["distribution"]["C"] == 1  # 德+法合计 25 → C
    # 测试数据只灌了 5 天销量（5/31=16% < 90%）→ 必须触发完整性提示
    assert summary["integrity_warning"] and "仅供参考" in summary["integrity_warning"]
    assert 0 < summary["fallback_ratio"] < 1


# ===== attach_grades =====

def test_current_grade_period_is_latest(db_session):
    """跨期漂移回归（2026-12-11）：get_current_grade_period 曾缺 ORDER BY，
    MySQL 返回旧期 → 库存机器人「按等级筛选」用旧期、列表展示用最新期 → 筛 A 混出 C/B 行。
    此处断言：当前期必须是最新期，且 attach_grades 与筛选同源。"""
    from datetime import datetime

    db_session.add_all([
        ProductSalesGrade(tenant_id=TENANT, period="2026-09", asin="B0SPAN", account="S-1",
                          grade="A", monthly_sales=150, sales_source="product_sales",
                          computed_at=datetime(2026, 10, 1), deleted_at=None),
        ProductSalesGrade(tenant_id=TENANT, period="2026-10", asin="B0SPAN", account="S-1",
                          grade="C", monthly_sales=20, sales_source="product_sales",
                          computed_at=datetime(2026, 11, 1), deleted_at=None),
    ])
    db_session.commit()

    period, _ = svc.get_current_grade_period(db_session, TENANT)
    assert period == "2026-10", f"当前期应为最新期，实得 {period}"

    items = [{"asin": "B0SPAN", "account": "S-1"}]
    svc.attach_grades(db_session, TENANT, items)
    assert items[0]["grade"] == "C", "展示等级必须来自最新期（与筛选同源）"


def test_attach_grades_merges_into_items(db_session):
    svc.recompute_grades(db_session, TENANT, period=PERIOD)
    items = [
        {"asin": "B0COWBOY", "account": "JeVenis-US"},
        {"asin": "B0COWBOY", "account": "JeVenis-CA"},
        {"asin": "B0COWBOY", "account": "JeVenis-MX"},
        {"asin": "B0COWBOY", "account": "JeVenis-US、JeVenis-MX、JeVenis-BR"},  # 父行=合并口径
        {"asin": "B0NOTHERE", "account": "Whatever"},
    ]
    svc.attach_grades(db_session, TENANT, items)
    assert items[0]["grade"] == "A" and items[0]["monthly_sales"] == 101
    assert items[1]["grade"] == "D"
    assert items[2]["grade"] == "D"  # 排除国家子行也评级（仅池展示层过滤）
    assert items[3]["grade"] == "A" and items[3]["monthly_sales"] == 101
    assert "grade" not in items[4]
