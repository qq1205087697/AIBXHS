# -*- coding: utf-8 -*-
"""未收录 SKU「同步产品/信息」预览：同名只匹配成品，配件不造成整批被当成品名歧义跳过。"""
import os
import sys

import pytest
from datetime import datetime
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import services.lingxing_service as lx  # noqa: E402
import services.product_lib_coverage_service as cov  # noqa: E402

@event.listens_for(Engine, "connect")
def _register_sqlite_now(dbapi_connection, connection_record):
    if type(dbapi_connection).__module__.startswith("sqlite3"):
        dbapi_connection.create_function(
            "NOW", 0, lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )


DDL = [
    """CREATE TABLE inventory_snapshots (
        id INTEGER PRIMARY KEY,
        tenant_id INTEGER DEFAULT 1,
        snapshot_date VARCHAR(20),
        asin VARCHAR(50), msku VARCHAR(100), sku VARCHAR(100),
        product_name VARCHAR(255), title TEXT, account VARCHAR(100),
        deleted_at DATETIME
    )""",
    """CREATE TABLE products (
        id INTEGER PRIMARY KEY,
        tenant_id INTEGER,
        product_code VARCHAR(100),
        name VARCHAR(255),
        product_type VARCHAR(30) DEFAULT 'finished',
        deleted_at DATETIME
    )""",
    """CREATE TABLE platform_products (
        id INTEGER PRIMARY KEY,
        tenant_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        platform VARCHAR(30),
        store_id TEXT,
        sku VARCHAR(100),
        asin VARCHAR(50),
        title TEXT,
        title_en TEXT,
        image_url TEXT,
        images TEXT,
        description TEXT,
        bullet_points TEXT,
        keywords TEXT,
        currency VARCHAR(10),
        price REAL,
        status VARCHAR(20),
        highlight TEXT,
        sync_status VARCHAR(20),
        is_uploaded_to_platform INTEGER DEFAULT 0,
        created_at DATETIME,
        updated_at DATETIME,
        deleted_at DATETIME
    )""",
    """CREATE TABLE platform_sync_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER, batch_id VARCHAR(50), operator_id INTEGER, operator_name VARCHAR(100),
        action VARCHAR(50), product_id INTEGER, platform_product_id INTEGER, sku VARCHAR(100),
        before_data TEXT, after_data TEXT, created_at DATETIME, updated_at DATETIME
    )""",
    """CREATE TABLE stores (
        id INTEGER PRIMARY KEY,
        tenant_id INTEGER,
        name VARCHAR(100),
        inventory_name VARCHAR(100),
        shop_abbr VARCHAR(50),
        platform VARCHAR(30),
        deleted_at DATETIME
    )""",
]


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with engine.begin() as conn:
        for ddl in DDL:
            conn.execute(text(ddl))
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_accessory_same_name_does_not_skip_finished_product(db, monkeypatch):
    db.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, asin, msku, sku, product_name, title, account) "
        "VALUES (1, 1, '2026-12-27', 'B0TEST0001', 'USA-A-100', '', '测试品名A', '标题A', '店铺A')"
    ))
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, product_type, deleted_at) "
        "VALUES (11, 1, 'BXHS-CP-00011', '测试品名A', 'finished', NULL)"
    ))
    # 同名配件（非成品）不应参与归属匹配，否则成品会被误判为品名歧义
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, product_type, deleted_at) "
        "VALUES (12, 1, 'BXHS-CP-00012', '测试品名A', 'accessory', NULL)"
    ))
    db.execute(text(
        "INSERT INTO stores (id, tenant_id, name, inventory_name, shop_abbr, platform, deleted_at) "
        "VALUES (23, 1, '店铺A', '店铺A', NULL, 'amazon', NULL)"
    ))
    db.commit()

    monkeypatch.setattr(cov, "find_uncovered_snapshots", lambda *a, **k: {
        "missing_ids": [1],
        "classify": {1: {"issue": cov.ISSUE_MISSING_MAPPING, "action": ""}},
    })
    monkeypatch.setattr(lx, "build_sid_store_map", lambda db: {23: 1348})
    monkeypatch.setattr(lx, "_next_product_code_number", lambda db, tid: 100)

    res = lx.sync_uncovered_platform_info(db, 1, dry_run=True)

    assert res["candidate_rows"] == 1
    assert res["skipped_multi_name"] == 0
    assert res["products_created"] == 0
    assert res["platform_created"] == 1
    assert [(r["action"], r["product_id"], r["sku"]) for r in res["rows"]] == [
        ("create", 11, "USA-A-100")
    ]


def test_ambiguous_finished_products_skipped(db, monkeypatch):
    db.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, asin, msku, sku, product_name, title, account) "
        "VALUES (2, 1, '2026-12-27', 'B0TEST0002', 'USA-A-200', '', '测试品名B', '标题B', '店铺A')"
    ))
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, product_type, deleted_at) "
        "VALUES (21, 1, 'BXHS-CP-00021', '测试品名B', 'finished', NULL), "
        "       (22, 1, 'BXHS-CP-00022', '测试品名B', 'finished', NULL)"
    ))
    db.execute(text(
        "INSERT INTO stores (id, tenant_id, name, inventory_name, shop_abbr, platform, deleted_at) "
        "VALUES (23, 1, '店铺A', '店铺A', NULL, 'amazon', NULL)"
    ))
    db.commit()

    monkeypatch.setattr(cov, "find_uncovered_snapshots", lambda *a, **k: {
        "missing_ids": [2],
        "classify": {2: {"issue": cov.ISSUE_NAME_AMBIGUOUS, "action": ""}},
    })
    monkeypatch.setattr(lx, "build_sid_store_map", lambda db: {23: 1348})

    res = lx.sync_uncovered_platform_info(db, 1, dry_run=True)
    assert res["skipped_ambiguous"] == 1
    assert res["rows"] == []
    assert res["platform_created"] == 0


def test_row_key_unique_per_store_and_selected_keys_filters_store(db, monkeypatch):
    db.execute(text(
        "INSERT INTO inventory_snapshots (id, tenant_id, snapshot_date, asin, msku, sku, product_name, title, account) "
        "VALUES (3, 1, '2026-12-27', 'B0TEST0003', 'USA-A-300', '', '测试品名C', '标题C', '店铺A、店铺B')"
    ))
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, product_type, deleted_at) "
        "VALUES (31, 1, 'BXHS-CP-00031', '测试品名C', 'finished', NULL)"
    ))
    db.execute(text(
        "INSERT INTO stores (id, tenant_id, name, inventory_name, shop_abbr, platform, deleted_at) "
        "VALUES (23, 1, '店铺A', '店铺A', NULL, 'amazon', NULL), "
        "       (24, 1, '店铺B', '店铺B', NULL, 'amazon', NULL)"
    ))
    db.commit()

    monkeypatch.setattr(cov, "find_uncovered_snapshots", lambda *a, **k: {
        "missing_ids": [3],
        "classify": {3: {"issue": cov.ISSUE_MISSING_MAPPING, "action": ""}},
    })
    monkeypatch.setattr(lx, "build_sid_store_map", lambda db: {23: 1348, 24: 1349})
    monkeypatch.setattr(lx, "_next_product_code_number", lambda db, tid: 100)
    monkeypatch.setattr(lx, "search_published_products", lambda sid, skus: [])

    preview = lx.sync_uncovered_platform_info(db, 1, dry_run=True)
    rows = preview["rows"]
    assert len(rows) == 2
    assert len({r["row_key"] for r in rows}) == 2
    assert {tuple(r["store_ids"]) for r in rows} == {(23,), (24,)}
    assert preview["platform_created"] == 2

    # 只勾选店铺A 的平台行，执行同步后只新增 1 条
    target_key = next(r["row_key"] for r in rows if r["store_ids"] == [23])
    res = lx.sync_uncovered_platform_info(
        db, 1, dry_run=False, selected_keys=[target_key], batch_id="batch-test"
    )
    assert res["skipped_unselected"] == 0
    assert res["platform_created"] == 1
    inserted = db.execute(text(
        "SELECT store_id, sku, is_uploaded_to_platform FROM platform_products WHERE product_id = 31"
    )).fetchall()
    assert [(r[0], r[1], r[2]) for r in inserted] == [("[23]", "USA-A-300", 1)]
