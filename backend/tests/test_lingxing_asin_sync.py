# -*- coding: utf-8 -*-
"""新品仅同步 ASIN：筛选条件 / 只写 ASIN / 来源优先级 / 最近 N 天 / 上品成功接口回执 单测。

使用内存 SQLite + monkeypatch 领星调用，不连接真实数据库、不发外部请求。
"""
import asyncio
import json
import os
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import services.lingxing_service as lx  # noqa: E402
from routers import products as products_router  # noqa: E402


@event.listens_for(Engine, "connect")
def _register_sqlite_now(dbapi_connection, connection_record):
    if type(dbapi_connection).__module__.startswith("sqlite3"):
        dbapi_connection.create_function(
            "NOW", 0, lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )


DDL = [
    """CREATE TABLE platform_products (
        id INTEGER PRIMARY KEY,
        tenant_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        platform VARCHAR(30),
        store_id TEXT,
        sku VARCHAR(100),
        asin VARCHAR(50),
        title TEXT,
        price REAL,
        status VARCHAR(20),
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
    """CREATE TABLE products (
        id INTEGER PRIMARY KEY, tenant_id INTEGER, product_code VARCHAR(100),
        name VARCHAR(255), deleted_at DATETIME
    )""",
    """CREATE TABLE stores (
        id INTEGER PRIMARY KEY, tenant_id INTEGER, name VARCHAR(100), inventory_name VARCHAR(100),
        platform VARCHAR(30), site VARCHAR(50), ziniao_account VARCHAR(100),
        status VARCHAR(20) DEFAULT 'active', deleted_at DATETIME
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


def _insert_pp(db, rid, *, tenant_id=1, product_id=1, platform="amazon", store_ids="[10]",
               sku="SKU-1", asin=None, uploaded=1, created_at=None,
               title="T", price=9.99):
    created_at = created_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute(text("""
        INSERT INTO platform_products (id, tenant_id, product_id, platform, store_id, sku, asin,
                                       title, price, status, is_uploaded_to_platform,
                                       created_at, updated_at, deleted_at)
        VALUES (:id, :tid, :pid, :pf, :store, :sku, :asin, :title, :price, 'on_sale',
                :up, :ca, :ca, NULL)
    """), {
        "id": rid, "tid": tenant_id, "pid": product_id, "pf": platform,
        "store": store_ids, "sku": sku, "asin": asin, "title": title,
        "price": price, "up": uploaded, "ca": created_at,
    })
    db.commit()


def _pp_row(db, rid):
    r = db.execute(text(
        "SELECT asin, title, price, is_uploaded_to_platform, updated_at "
        "FROM platform_products WHERE id = :id"
    ), {"id": rid}).fetchone()
    return r


class FakeLingxing:
    """领星假实现：listing[(sid, sku)] -> asin；search[(sid, sku)] -> asin。"""

    def __init__(self, listing=None, search=None):
        self.listing = listing or {}
        self.search_map = search or {}
        self.listing_calls = []
        self.search_calls = []

    def call_api(self, method, path, params=None, return_body=False):
        assert path == "/erp/sc/data/mws/listing"
        self.listing_calls.append(dict(params))
        sid = int(params["sid"])
        recs = []
        for sku in params.get("search_value") or []:
            asin = self.listing.get((sid, str(sku)))
            if asin:
                recs.append({"seller_sku": sku, "asin": asin, "is_delete": 0, "status": 1})
        return recs

    def search(self, sid, skus):
        self.search_calls.append((int(sid), list(skus)))
        out = []
        for sku in skus:
            asin = self.search_map.get((int(sid), str(sku)))
            if asin:
                out.append({"msku": sku, "info": {"summaries": [{"asin": asin}]}})
        return out


def _patch_lingxing(monkeypatch, fake, sid_map=None):
    monkeypatch.setattr(
        lx, "build_sid_store_map",
        lambda db: sid_map if sid_map is not None else {10: 1000, 11: 1100, 93: 1348},
    )
    monkeypatch.setattr(lx, "call_api", fake.call_api)
    monkeypatch.setattr(lx, "search_published_products", fake.search)


def test_filter_only_asin_and_sources(db, monkeypatch):
    """只处理 Amazon + 已上传平台=是 + ASIN 为空 + 最近30天；只写 asin；Listing 优先、搜索兜底。"""
    _insert_pp(db, 101, store_ids="[10]", sku="SKU-A", asin=None, title="Keep Title", price=12.34)
    _insert_pp(db, 102, store_ids="[10]", sku="SKU-B", asin="", uploaded=1)
    _insert_pp(db, 103, store_ids="[11]", sku="SKU-S", asin=None)
    _insert_pp(db, 104, store_ids="[10]", sku="SKU-N", asin=None)
    _insert_pp(db, 105, store_ids="[10]", sku="SKU-U", asin=None, uploaded=0)       # 未上传 → 忽略
    _insert_pp(db, 106, store_ids="[10]", sku="SKU-H", asin="B0OLD")                # 已有 ASIN → 忽略
    _insert_pp(db, 107, store_ids="[10]", sku="   ", asin=None)                     # 空 SKU → 跳过
    _insert_pp(db, 108, store_ids="[999]", sku="SKU-X", asin=None)                  # 店铺未映射
    _insert_pp(db, 109, store_ids="[10]", sku="SKU-OLD", asin=None,
               created_at="2025-01-01 00:00:00")                                    # 超 30 天 → 忽略
    _insert_pp(db, 110, platform="temu", store_ids="[10]", sku="SKU-T", asin=None)  # 非 Amazon → 忽略
    _insert_pp(db, 111, store_ids="[10, 11]", sku="SKU-M", asin=None)               # 多店铺：第 2 轮命中

    fake = FakeLingxing(
        listing={(1000, "SKU-A"): "B0ASIN0001", (1000, "SKU-B"): "B0ASIN0002"},
        search={(1100, "SKU-S"): "B0SEARCH01", (1100, "SKU-M"): "B0MULTI001"},
    )
    _patch_lingxing(monkeypatch, fake)

    res = lx.sync_lingxing_asin(db, 1, recent_days=30, operator_name="测试ASIN")

    assert res["rows_total"] == 6          # 101,102,103,104,108,111
    assert res["skipped_no_sku"] == 1
    assert res["rows_unmatched_store"] == 1
    assert res["rows_no_data"] == 1        # 104
    assert res["rows_changed"] == 4
    assert res["rows_updated"] == 4
    assert res["batch_id"]
    assert {r["platform_product_id"]: r["asin"] for r in res["rows"]} == {
        101: "B0ASIN0001", 102: "B0ASIN0002", 103: "B0SEARCH01", 111: "B0MULTI001",
    }

    # 只写 asin，不改其他字段；不符合条件的行保持原样
    r101 = _pp_row(db, 101)
    assert r101[0] == "B0ASIN0001" and r101[1] == "Keep Title" and float(r101[2]) == 12.34
    assert _pp_row(db, 102)[0] == "B0ASIN0002"
    assert _pp_row(db, 103)[0] == "B0SEARCH01"
    assert _pp_row(db, 111)[0] == "B0MULTI001"
    assert _pp_row(db, 104)[0] is None
    assert _pp_row(db, 105)[0] is None
    assert _pp_row(db, 106)[0] == "B0OLD"
    assert _pp_row(db, 109)[0] is None
    assert _pp_row(db, 110)[0] is None

    # Listing 已取到 ASIN 的 SKU 不再走 product/search 兜底
    searched = {sku for _sid, skus in fake.search_calls for sku in skus}
    assert "SKU-A" not in searched and "SKU-B" not in searched
    assert "SKU-S" in searched

    # 同步日志：可撤回批次，记录 before/after
    logs = db.execute(text(
        "SELECT platform_product_id, before_data, after_data, action, operator_name, batch_id "
        "FROM platform_sync_logs ORDER BY platform_product_id"
    )).fetchall()
    assert [int(r[0]) for r in logs] == [101, 102, 103, 111]
    assert json.loads(logs[0][1]) == {"asin": None}
    assert json.loads(logs[0][2]) == {"asin": "B0ASIN0001"}
    assert logs[0][3] == "update_platform" and logs[0][4] == "测试ASIN"
    assert all(r[5] == res["batch_id"] for r in logs)


def test_recent_days_zero_means_unlimited(db, monkeypatch):
    _insert_pp(db, 201, store_ids="[10]", sku="SKU-OLD", asin=None,
               created_at="2025-01-01 00:00:00")
    fake = FakeLingxing(listing={(1000, "SKU-OLD"): "B0OLDROW01"})
    _patch_lingxing(monkeypatch, fake)

    res30 = lx.sync_lingxing_asin(db, 1, recent_days=30)
    assert res30["rows_total"] == 0 and res30["rows_updated"] == 0
    assert fake.listing_calls == []
    assert _pp_row(db, 201)[0] is None

    res0 = lx.sync_lingxing_asin(db, 1, recent_days=0)
    assert res0["rows_total"] == 1 and res0["rows_updated"] == 1
    assert _pp_row(db, 201)[0] == "B0OLDROW01"


def test_dry_run_does_not_write_or_log(db, monkeypatch):
    _insert_pp(db, 301, store_ids="[10]", sku="SKU-D", asin=None)
    fake = FakeLingxing(listing={(1000, "SKU-D"): "B0DRYRUN01"})
    _patch_lingxing(monkeypatch, fake)

    res = lx.sync_lingxing_asin(db, 1, dry_run=True)
    assert res["dry_run"] is True and res["batch_id"] is None
    assert res["rows_changed"] == 1 and res["rows_updated"] == 0
    assert res["rows"][0]["asin"] == "B0DRYRUN01"
    assert _pp_row(db, 301)[0] is None
    assert db.execute(text("SELECT COUNT(*) FROM platform_sync_logs")).scalar() == 0


def test_scope_by_platform_product_ids(db, monkeypatch):
    _insert_pp(db, 401, store_ids="[10]", sku="SKU-1", asin=None)
    _insert_pp(db, 402, store_ids="[10]", sku="SKU-2", asin=None)
    fake = FakeLingxing(listing={(1000, "SKU-1"): "B0SCOPE001", (1000, "SKU-2"): "B0SCOPE002"})
    _patch_lingxing(monkeypatch, fake)

    res = lx.sync_lingxing_asin(db, 1, platform_product_ids=[402])
    assert res["rows_total"] == 1 and res["rows_updated"] == 1
    assert _pp_row(db, 401)[0] is None
    assert _pp_row(db, 402)[0] == "B0SCOPE002"

    res_empty = lx.sync_lingxing_asin(db, 1, platform_product_ids=[])
    assert res_empty["rows_total"] == 0 and res_empty["rows_updated"] == 0


def test_list_to_platform_marks_uploaded_and_returns_sync_result(db, monkeypatch):
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, deleted_at) "
        "VALUES (1, 1, 'BXHS-CP-00001', '测试产品', NULL)"
    ))
    _insert_pp(db, 501, store_ids="[10]", sku="SKU-1", asin=None, uploaded=0)
    _insert_pp(db, 502, store_ids="[10]", sku="SKU-2", asin=None, uploaded=0)
    _insert_pp(db, 503, store_ids="[10]", sku="SKU-3", asin=None, uploaded=1)

    captured = {}

    def fake_sync(session, tenant_id, **kwargs):
        captured["tenant_id"] = tenant_id
        captured.update(kwargs)
        return {
            "dry_run": False, "batch_id": "b1234567890abcde",
            "rows_total": 2, "skipped_no_sku": 0, "rows_changed": 1, "rows_updated": 1,
            "rows_no_data": 1, "rows_unmatched_store": 0, "lingxing_calls": 1,
            "rows": [{"platform_product_id": 501, "product_id": 1, "sku": "SKU-1",
                      "asin": "B0MARK0001", "before_asin": None, "store_ids": [10],
                      "source_store_id": 10}],
            "errors": [], "recent_days": None,
        }

    monkeypatch.setattr(lx, "sync_lingxing_asin", fake_sync)
    user = SimpleNamespace(tenant_id=1, id=5, username="k", nickname="测试员")
    res = asyncio.run(products_router.list_platform_products_to_platform(
        product_id=1,
        data=products_router.ListToPlatformRequest(platform_product_ids=[501, 502]),
        db=db,
        current_user=user,
    ))

    assert res["success"] is True
    assert res["data"]["count"] == 2
    assert res["data"]["marked_uploaded"] == 2
    assert res["data"]["newly_marked_uploaded"] == 2
    assert res["data"]["platform_product_ids"] == [501, 502]
    assert res["data"]["asin_sync"]["rows_updated"] == 1
    assert "已标记 2 条" in res["message"] and "补全 1 条" in res["message"]
    assert "领星暂未查到 1 条" in res["message"]
    # 接口能确定哪些行被标记为已上传平台，并把本次行 ID 传给 ASIN 同步
    assert captured["platform_product_ids"] == [501, 502]
    assert captured["tenant_id"] == 1 and captured["operator_id"] == 5
    assert captured["operator_name"] == "测试员"
    # 勾选行已置为已上传平台；未提交的行不受影响
    assert _pp_row(db, 501)[3] == 1
    assert _pp_row(db, 502)[3] == 1
    assert _pp_row(db, 503)[3] == 1


def test_list_to_platform_sync_failure_still_marks_uploaded(db, monkeypatch):
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, deleted_at) "
        "VALUES (1, 1, 'BXHS-CP-00001', '测试产品', NULL)"
    ))
    _insert_pp(db, 601, store_ids="[10]", sku="SKU-1", asin=None, uploaded=0)

    def boom(session, tenant_id, **kwargs):
        raise RuntimeError("领星接口超时")

    monkeypatch.setattr(lx, "sync_lingxing_asin", boom)
    user = SimpleNamespace(tenant_id=1, id=5, username="k", nickname="测试员")
    res = asyncio.run(products_router.list_platform_products_to_platform(
        product_id=1,
        data=products_router.ListToPlatformRequest(platform_product_ids=[601]),
        db=db,
        current_user=user,
    ))
    assert res["success"] is True
    assert res["data"]["newly_marked_uploaded"] == 1
    assert "领星接口超时" in res["data"]["asin_sync"]["error"]
    assert "ASIN 同步失败" in res["message"]
    assert _pp_row(db, 601)[3] == 1


def test_list_to_platform_validation(db):
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, deleted_at) "
        "VALUES (1, 1, 'BXHS-CP-00001', '测试产品', NULL)"
    ))
    _insert_pp(db, 701, product_id=1, store_ids="[10]", sku="SKU-1")
    _insert_pp(db, 702, product_id=2, store_ids="[10]", sku="SKU-2")
    db.commit()
    user = SimpleNamespace(tenant_id=1, id=5, username="k", nickname="测试员")
    with pytest.raises(HTTPException) as e1:
        asyncio.run(products_router.list_platform_products_to_platform(
            product_id=1, data=products_router.ListToPlatformRequest(platform_product_ids=[]),
            db=db, current_user=user,
        ))
    assert e1.value.status_code == 400
    with pytest.raises(HTTPException) as e2:
        asyncio.run(products_router.list_platform_products_to_platform(
            product_id=1, data=products_router.ListToPlatformRequest(platform_product_ids=[702]),
            db=db, current_user=user,
        ))
    assert e2.value.status_code == 404


def test_asin_sync_registered_in_scheduler():
    from services import scheduler as scheduler_mod
    from services import scheduler_config_service as sc

    meta = sc.get_job_meta("lingxing_asin_sync")
    assert meta is not None
    assert meta["group"] == "产品"
    assert meta["trigger"] == {"type": "interval", "hours": 1}
    param = meta["params"][0]
    assert param["key"] == "recent_days" and param["default"] == 30
    assert param["min"] == 0 and param["max"] == 365
    assert "lingxing_asin_sync" in scheduler_mod._JOB_FUNCS


# --------------------------------------------------------------------------- #
# 上品成功回传接口：按 紫鸟登录账号 + 站点 + SKU 定位平台商品行
# --------------------------------------------------------------------------- #

def _insert_store(db, sid, *, name, ziniao_account, site, platform="amazon",
                  status="active", deleted_at=None, inventory_name=None):
    db.execute(text("""
        INSERT INTO stores (id, tenant_id, name, inventory_name, platform, site, ziniao_account,
                            status, deleted_at)
        VALUES (:id, 1, :name, :inv, :platform, :site, :acct, :status, :deleted)
    """), {
        "id": sid, "name": name, "inv": inventory_name or name, "platform": platform,
        "site": site, "acct": ziniao_account, "status": status, "deleted": deleted_at,
    })
    db.commit()


def _cb_settings(monkeypatch, token="cb-token-123"):
    monkeypatch.setattr(
        products_router, "get_settings",
        lambda: SimpleNamespace(RPA_UPLOAD_CALLBACK_TOKEN=token, OVERSEAS_SYNC_TENANT_ID=1),
    )


def _call_cb(db, *, ziniao_account="B账号账户管理", site="英国", sku="UK-B-1204",
             token="cb-token-123", credentials=None):
    return asyncio.run(products_router.list_to_platform_callback_by_sku(
        data=products_router.ListToPlatformCallbackRequest(
            ziniao_account=ziniao_account, site=site, sku=sku,
        ),
        db=db, x_callback_token=token, credentials=credentials,
    ))


def _seed_callback_world(db):
    _insert_store(db, 93, name="LaVenty-EU-UK", ziniao_account="B账号账户管理", site="英国")
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, deleted_at) "
        "VALUES (4093, 1, 'BXHS-CP-04093', '二厂丛林带球宝宝蛋糕', NULL)"
    ))
    db.commit()
    _insert_pp(db, 801, product_id=4093, store_ids="[93]", sku="UK-B-1204", asin=None, uploaded=0)


def test_callback_by_ziniao_site_sku_marks_and_syncs_asin(db, monkeypatch):
    _seed_callback_world(db)
    _cb_settings(monkeypatch)
    fake = FakeLingxing(listing={(1348, "UK-B-1204"): "B0H8WND8MQ"})
    _patch_lingxing(monkeypatch, fake)

    res = _call_cb(db)
    assert res["success"] is True
    d = res["data"]
    assert d["matched"] is True
    assert d["product_id"] == 4093
    assert d["product_code"] == "BXHS-CP-04093"
    assert d["product_name"] == "二厂丛林带球宝宝蛋糕"
    assert d["platform_product_id"] == 801
    assert d["store_id"] == 93 and d["store_name"] == "LaVenty-EU-UK"
    assert d["site"] == "英国" and d["sku"] == "UK-B-1204"
    assert d["is_uploaded_to_platform"] is True
    assert d["newly_marked_uploaded"] is True
    assert d["asin"] == "B0H8WND8MQ"
    assert d["asin_sync"]["rows_updated"] == 1
    assert "已标记为已上传平台" in res["message"] and "补全 1 条" in res["message"]
    # 库内：已上传平台=是，ASIN 已补全，同步日志 operator=上品回传
    row = db.execute(text(
        "SELECT asin, is_uploaded_to_platform FROM platform_products WHERE id=801"
    )).fetchone()
    assert row[0] == "B0H8WND8MQ" and row[1] == 1
    log = db.execute(text(
        "SELECT operator_name, action, after_data FROM platform_sync_logs "
        "WHERE platform_product_id=801"
    )).fetchone()
    assert log[0] == "上品回传" and log[1] == "update_platform"
    assert json.loads(log[2]) == {"asin": "B0H8WND8MQ"}


def test_callback_site_alias_and_already_uploaded_with_asin(db, monkeypatch):
    _insert_store(db, 93, name="LaVenty-EU-UK", ziniao_account="B账号账户管理", site="英国")
    db.execute(text(
        "INSERT INTO products (id, tenant_id, product_code, name, deleted_at) "
        "VALUES (4093, 1, 'BXHS-CP-04093', '二厂丛林带球宝宝蛋糕', NULL)"
    ))
    db.commit()
    _insert_pp(db, 802, product_id=4093, store_ids="[93]", sku="UK-B-1204",
               asin="B0EXIST001", uploaded=1)
    _cb_settings(monkeypatch)
    fake = FakeLingxing()
    _patch_lingxing(monkeypatch, fake)

    # 站点传代码 UK / 带「站」后缀均应命中「英国」；已有 ASIN 已是已上传 → 无需补全、不调领星
    for site_arg in ("UK", "英国站"):
        res = _call_cb(db, site=site_arg, sku="UK-B-1204")
        d = res["data"]
        assert d["site"] == "英国"
        assert d["newly_marked_uploaded"] is False
        assert d["asin"] == "B0EXIST001"
        assert d["asin_sync"]["rows_total"] == 0 and d["asin_sync"]["lingxing_calls"] == 0
        assert "原本已是已上传平台" in res["message"] and "无需补全" in res["message"]
    assert fake.listing_calls == [] and fake.search_calls == []


def test_callback_not_found_conflict_and_validation(db, monkeypatch):
    _seed_callback_world(db)
    _cb_settings(monkeypatch)
    _patch_lingxing(monkeypatch, FakeLingxing())

    # 紫鸟账号+站点 无店铺 → 404
    with pytest.raises(HTTPException) as e1:
        _call_cb(db, ziniao_account="不存在账号")
    assert e1.value.status_code == 404 and "未找到店铺" in e1.value.detail
    # 站点不匹配 → 404
    with pytest.raises(HTTPException) as e2:
        _call_cb(db, site="美国")
    assert e2.value.status_code == 404
    # 店铺存在、SKU 不存在 → 404
    with pytest.raises(HTTPException) as e3:
        _call_cb(db, sku="NOT-EXIST-1")
    assert e3.value.status_code == 404 and "未找到平台商品行" in e3.value.detail
    # 删除的店铺不参与匹配
    _insert_store(db, 11, name="LaVenty-UK-UK", ziniao_account="B账号账户管理", site="英国",
                  deleted_at="2026-12-25 13:09:06")
    # 参数缺失 → 400
    with pytest.raises(HTTPException) as e4:
        _call_cb(db, sku="  ")
    assert e4.value.status_code == 400
    # 账号+站点 匹配到多个启用店铺 → 409
    _insert_store(db, 94, name="LaVenty-EU-UK-2", ziniao_account="B账号账户管理", site="英国")
    with pytest.raises(HTTPException) as e5:
        _call_cb(db)
    assert e5.value.status_code == 409 and "多个店铺" in e5.value.detail


def test_callback_duplicate_platform_rows_conflict(db, monkeypatch):
    _seed_callback_world(db)
    _insert_pp(db, 803, product_id=4093, store_ids="[93]", sku="UK-B-1204", asin=None, uploaded=0)
    _cb_settings(monkeypatch)
    _patch_lingxing(monkeypatch, FakeLingxing())
    with pytest.raises(HTTPException) as e:
        _call_cb(db)
    assert e.value.status_code == 409 and "多条平台商品行" in e.value.detail


def test_callback_auth_errors_and_jwt_fallback(db, monkeypatch):
    _seed_callback_world(db)
    _patch_lingxing(monkeypatch, FakeLingxing(listing={(1348, "UK-B-1204"): "B0JWT00001"}))
    _cb_settings(monkeypatch, token="right-token")

    # 无鉴权 → 401
    with pytest.raises(HTTPException) as e1:
        _call_cb(db, token=None)
    assert e1.value.status_code == 401
    # 令牌错误 → 401
    with pytest.raises(HTTPException) as e2:
        _call_cb(db, token="wrong-token")
    assert e2.value.status_code == 401
    # 服务端未配置令牌 → 503
    _cb_settings(monkeypatch, token="")
    with pytest.raises(HTTPException) as e3:
        _call_cb(db, token="any")
    assert e3.value.status_code == 503

    # 登录用户 JWT 通道（权限校验通过）→ 成功，operator 为登录用户
    class _FakePerm:
        def __init__(self, *perms):
            self.perms = perms

        async def __call__(self, current_user=None, db=None):
            return current_user

    async def _fake_get_current_user(response=None, credentials=None, db=None):
        return SimpleNamespace(tenant_id=1, id=9, username="k", nickname="运营小王")

    monkeypatch.setattr(products_router, "PermissionChecker", _FakePerm)
    monkeypatch.setattr(products_router, "get_current_user", _fake_get_current_user)
    res = _call_cb(db, token=None, credentials=object())
    assert res["success"] is True
    assert res["data"]["asin"] == "B0JWT00001"
    log = db.execute(text(
        "SELECT operator_name FROM platform_sync_logs WHERE platform_product_id=801"
    )).fetchone()
    assert log[0] == "运营小王"
