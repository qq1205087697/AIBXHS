# -*- coding: utf-8 -*-
"""海外仓回写库存快照（apply_overseas_to_snapshot）与汇总口径测试（内存 SQLite）

2026-12-25 最终口径：
- 显示统一按「飞书 SKU + SKU名称」匹配快照 SKU/品名，不区分国家/站点：
  同一产品所有匹配行（父行/共享子行/普通行，含巴西等）都显示该海外仓可售数；
- 只同步当天（源表最新日期）数据：当天无记录的产品清零，不留旧日期数据；
- 顶部可售合计 = 当天飞书表总数（同一产品只算一次，可售之和）。
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import services.overseas_inventory_service as svc

SNAP_DATE = date(2026, 12, 25)
OLD_DATE = date(2026, 12, 18)


def _make_db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    db = sessionmaker(bind=engine)()
    db.execute(text("""
        CREATE TABLE overseas_inventories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER, sku VARCHAR(255), product_name VARCHAR(255),
            site VARCHAR(100), available_qty FLOAT, max_age FLOAT,
            record_date DATE, feishu_record_id VARCHAR(100), updated_at DATETIME
        )
    """))
    db.execute(text("""
        CREATE TABLE inventory_snapshots (
            id INTEGER PRIMARY KEY,
            tenant_id INTEGER, snapshot_date DATE, deleted_at DATETIME,
            summary_flag VARCHAR(20), asin VARCHAR(100), sku VARCHAR(500),
            product_name VARCHAR(1000), account VARCHAR(1500), country VARCHAR(500),
            overseas_inventory FLOAT DEFAULT 0, overseas_max_age FLOAT
        )
    """))
    db.commit()
    return db


@pytest.fixture()
def db():
    session = _make_db()
    yield session
    session.close()


def add_snapshot(db, sid, flag, asin, sku, name, account, country,
                 overseas=0.0, age=None, tenant=1, sdate=SNAP_DATE):
    db.execute(text("""
        INSERT INTO inventory_snapshots
            (id, tenant_id, snapshot_date, deleted_at, summary_flag, asin, sku,
             product_name, account, country, overseas_inventory, overseas_max_age)
        VALUES (:id, :tid, :sd, NULL, :flag, :asin, :sku, :name, :acc, :country, :ov, :age)
    """), {
        "id": sid, "tid": tenant, "sd": sdate, "flag": flag, "asin": asin,
        "sku": sku, "name": name, "acc": account, "country": country,
        "ov": overseas, "age": age,
    })


def add_overseas(db, sku, name, site, qty, age, rdate=SNAP_DATE, tenant=1):
    db.execute(text("""
        INSERT INTO overseas_inventories
            (tenant_id, sku, product_name, site, available_qty, max_age,
             record_date, feishu_record_id)
        VALUES (:tid, :sku, :name, :site, :qty, :age, :rd, 'r1')
    """), {
        "tid": tenant, "sku": sku, "name": name, "site": site,
        "qty": qty, "age": age, "rd": rdate,
    })


def read_row(db, sid):
    row = db.execute(text(
        "SELECT overseas_inventory, overseas_max_age FROM inventory_snapshots WHERE id=:id"
    ), {"id": sid}).mappings().first()
    return float(row["overseas_inventory"] or 0), row["overseas_max_age"]


def test_us_example_display_unified_all_rows(db):
    """用户口径：用品名+SKU同步，不区分国家——美国海外仓 868 时，
    父行、美国子行、墨西哥子行、独立巴西行（同产品）都显示 868。"""
    add_snapshot(db, 1, "是", "B0H49H541T", "USA-C-885", "干花野花蛋糕装饰",
                 "Roaring-US、Roaring-MX", "美国、墨西哥", overseas=868.0, age=160.0)
    add_snapshot(db, 2, "共享库存", "B0H49H541T", "USA-C-885", "干花野花蛋糕装饰",
                 "Roaring-MX", "墨西哥")
    add_snapshot(db, 3, "共享库存", "B0H49H541T", "USA-C-885", "干花野花蛋糕装饰",
                 "Roaring-US", "美国")
    add_snapshot(db, 4, "0", "B0H49H541T", "USA-C-885", "干花野花蛋糕装饰",
                 "Roaring-BR", "巴西", overseas=868.0, age=160.0)
    add_overseas(db, "USA-C-885", "干花野花蛋糕装饰", "美国", 868.0, 160.0)
    db.commit()

    matched = svc.apply_overseas_to_snapshot(db, 1, SNAP_DATE)

    for sid in (1, 2, 3, 4):
        assert read_row(db, sid) == (868.0, 160.0), f"行 {sid} 应统一显示 868"
    assert matched == 4


def test_apply_only_latest_day_and_old_products_cleared(db):
    """只取当天（最新日期）源数据：只有 12-18 旧数据的产品（如 12-25 无数据）清零。"""
    add_snapshot(db, 11, "是", "B0OLD", "SKU-OLD", "旧产品",
                 "Shop-US、Shop-MX", "美国、墨西哥", overseas=100.0, age=10.0)
    add_snapshot(db, 12, "0", "B0NEW", "SKU-NEW", "新产品", "Shop-US", "美国",
                 overseas=99.0, age=99.0)
    add_overseas(db, "SKU-OLD", "旧产品", "美国", 100.0, 10.0, rdate=OLD_DATE)
    add_overseas(db, "SKU-NEW", "新产品", "美国", 50.0, 20.0, rdate=SNAP_DATE)
    db.commit()

    matched = svc.apply_overseas_to_snapshot(db, 1, SNAP_DATE)

    assert read_row(db, 11)[0] == 0.0 and read_row(db, 11)[1] is None, "旧日期产品应清零"
    assert read_row(db, 12) == (50.0, 20.0), "当天产品正常显示且旧值被覆盖"
    assert matched == 1


def test_weak_match_combined_skus_and_stale_clear(db):
    """源表品名=SKU 时按 SKU 弱匹配；合并后的多 SKU 产品可匹配多个快照 SKU；
    当天无来源的旧值清零。"""
    add_snapshot(db, 31, "0", "B0WEAK", "USA-W-1", "USA-W-1", "Shop-US", "美国",
                 overseas=99.0, age=99.0)
    add_snapshot(db, 32, "0", "B0GONE", "USA-G-1", "已下架产品", "Shop-US", "美国",
                 overseas=77.0, age=77.0)
    add_snapshot(db, 33, "0", "B0MULTI1", "SKU-A", "同产品", "Shop-US", "美国")
    add_snapshot(db, 34, "0", "B0MULTI2", "SKU-B", "同产品", "Shop-US", "美国")
    add_overseas(db, "USA-W-1", "USA-W-1", "美国", 5.0, 10.0)
    add_overseas(db, "SKU-A、SKU-B", "同产品", "美国", 300.0, 30.0)
    db.commit()

    matched = svc.apply_overseas_to_snapshot(db, 1, SNAP_DATE)

    assert read_row(db, 31) == (5.0, 10.0)
    assert read_row(db, 32)[0] == 0.0 and read_row(db, 32)[1] is None
    assert read_row(db, 33) == (300.0, 30.0)
    assert read_row(db, 34) == (300.0, 30.0)
    assert matched == 3


def test_summary_current_day_only(db):
    """顶部汇总只统计当天（最新源数据日期）飞书表总数：同一产品只算一次、可售之和。"""
    add_overseas(db, "USA-A-341", "粉色小熊蛋糕装饰", "美国", 185.0, 86.0)
    add_overseas(db, "EU-A-410", "粉色小熊蛋糕装饰", "欧洲", 2.0, 540.0)
    add_overseas(db, "USA-C-885", "干花野花蛋糕装饰", "美国", 868.0, 161.0)
    # 旧日期数据（12-18）不参与当天计数
    add_overseas(db, "OLD-SKU", "旧产品", "美国", 13359.0, 100.0, rdate=OLD_DATE)
    add_overseas(db, "OLD-SKU2", "旧产品2", "美国", 48.0, 100.0, rdate=OLD_DATE)
    db.commit()

    summary = svc.get_overseas_summary(db, 1)
    assert summary["total_sku"] == 2, "同一产品跨站点只算一次，旧日期不统计"
    assert summary["total_qty"] == 185.0 + 2.0 + 868.0
    assert str(summary["latest_record_date"]) == "2026-12-25"
