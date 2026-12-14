"""媒体任务中心新版图片业务线（V1.1 P1）TDD 测试

业务规则（参见 docs/plans/ERP 媒体任务中心任务书 V1.1 §2.2 / §2.3 / 十六 P1）:
    1. image_business_type=listing/aplus_standard 的提报：仅 Amazon 平台 SKU，
       创建时按 stores.site 分组拆单（一个站点一张单），demand_types 留空、不写视频参数。
    2. 每张拆分单独立执行生成/审核/确认（独立 media_request_id）。
    3. 首张单 seq=no，其余 seq=no-i 且 parent_id 指向首张；站点之间条目不得混单。
    4. 旧流程（image_business_type 为空）行为完全不变：单张单、submit 时按需求类型拆单。
"""
from __future__ import annotations

import base64
import json
import os
import sys
from datetime import datetime, timedelta
from typing import Generator

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import StaticPool

from main import app
from database.database import Base, get_db
from models.ai_studio import AIStudioAsset, AIStudioTask
from models.user import User
from models.tenant import Tenant
from services.auth_service import get_password_hash, create_access_token
from routers.media_requests import READ_PERM, REPORT_PERM, DELETE_PERM, APPROVE_PERM, UPLOAD_PERM

# ==================== SQLite 兼容：注册 NOW() 函数 ====================
@event.listens_for(Engine, "connect")
def _register_sqlite_functions(dbapi_connection, connection_record):
    if type(dbapi_connection).__module__.startswith("sqlite3"):
        dbapi_connection.create_function(
            "NOW", 0, lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )


# ==================== 业务表（SQLite 版 DDL，media_requests 无 ORM 模型） ====================
MEDIA_REQUESTS_DDL = """
CREATE TABLE media_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    no INTEGER NOT NULL,
    seq VARCHAR(20) NOT NULL,
    parent_id INTEGER NULL,
    product_id INTEGER NOT NULL,
    product_code VARCHAR(100) NULL,
    product_name VARCHAR(300) NULL,
    product_image VARCHAR(1000) NULL,
    platform VARCHAR(20) NULL,
    platform_items TEXT NULL,
    demand_types TEXT NULL,
    demand_type VARCHAR(40) NULL,
    description TEXT NULL,
    prompt TEXT NULL,
    plan TEXT NULL,
    ref_images TEXT NULL,
    ratio VARCHAR(10) NULL,
    resolution VARCHAR(10) NULL,
    duration INTEGER NULL,
    video_type VARCHAR(20) NULL,
    stage VARCHAR(20) NULL,
    gen_status VARCHAR(20) NULL,
    gen_task_id INTEGER NULL,
    gen_kind VARCHAR(10) NULL,
    gen_options TEXT NULL,
    gen_user_id INTEGER NULL,
    gen_time DATETIME NULL,
    media_url VARCHAR(1000) NULL,
    media_urls TEXT NULL,
    hd_status VARCHAR(20) NULL,
    hd_task_id INTEGER NULL,
    hd_url VARCHAR(1000) NULL,
    hd_time DATETIME NULL,
    bind_status VARCHAR(20) NULL,
    binding_request_id INTEGER NULL,
    upload_status VARCHAR(20) NULL,
    upload_time DATETIME NULL,
    upload_result TEXT NULL,
    submitter_id INTEGER NULL,
    submitter_name VARCHAR(100) NULL,
    submit_time DATETIME NULL,
    reviewer_id INTEGER NULL,
    reviewer_name VARCHAR(100) NULL,
    reviewer_at DATETIME NULL,
    media_type VARCHAR(10) NULL,
    media_style VARCHAR(20) NULL,
    image_business_type VARCHAR(20) NULL,
    image_workflow_version VARCHAR(20) NULL,
    image_final_confirmed_at DATETIME NULL,
    image_final_confirmed_by INTEGER NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    deleted_at DATETIME NULL
)
"""

BUSINESS_DDLS = [
    MEDIA_REQUESTS_DDL,
    """CREATE TABLE media_request_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL,
        request_id INTEGER NOT NULL,
        actor_id INTEGER NULL,
        actor_name VARCHAR(100) NULL,
        action VARCHAR(50) NULL,
        note VARCHAR(1000) NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL,
        product_code VARCHAR(100) NULL,
        name VARCHAR(255) NULL,
        main_image VARCHAR(500) NULL,
        images TEXT NULL,
        deleted_at DATETIME NULL
    )""",
    """CREATE TABLE platform_products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        platform VARCHAR(20) NULL,
        sku VARCHAR(100) NULL,
        asin VARCHAR(50) NULL,
        platform_product_id VARCHAR(100) NULL,
        store_id VARCHAR(200) NULL,
        deleted_at DATETIME NULL
    )""",
    """CREATE TABLE stores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL,
        name VARCHAR(100) NULL,
        site VARCHAR(50) NULL,
        ziniao_account VARCHAR(100) NULL,
        ozon_client_id VARCHAR(64) NULL,
        ozon_api_key VARCHAR(255) NULL,
        deleted_at DATETIME NULL
    )""",
    """CREATE TABLE media_request_assets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL,
        request_id INTEGER NOT NULL,
        asset_id INTEGER NOT NULL,
        asset_client_key VARCHAR(64) NULL,
        source_task_id INTEGER NULL,
        source_type VARCHAR(20) NOT NULL DEFAULT 'generated',
        source_slot VARCHAR(64) NULL,
        parent_asset_id INTEGER NULL,
        version_no INTEGER NOT NULL DEFAULT 1,
        created_by INTEGER NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""",
]

TEST_DATABASE_URL = "sqlite:///:memory:"


def _make_engine():
    return create_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def override_get_db_factory(session_local):
    def _override():
        try:
            db = session_local()
            yield db
        finally:
            db.close()
    return _override


@pytest.fixture(scope="function")
def db_session() -> Generator[Session, None, None]:
    engine = _make_engine()
    needed_tables = ["tenants", "users", "ai_studio_tasks", "ai_studio_assets"]
    tables_to_create = [
        t for name, t in Base.metadata.tables.items() if name in needed_tables
    ]
    Base.metadata.create_all(bind=engine, tables=tables_to_create)
    with engine.connect() as conn:
        for ddl in BUSINESS_DDLS:
            conn.execute(text(ddl))
        conn.commit()
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    app.dependency_overrides[get_db] = override_get_db_factory(SessionLocal)

    try:
        yield db
    finally:
        db.close()
        app.dependency_overrides.pop(get_db, None)
        for dep in (READ_PERM, REPORT_PERM, DELETE_PERM, APPROVE_PERM, UPLOAD_PERM):
            app.dependency_overrides.pop(dep, None)
        Base.metadata.drop_all(bind=engine, tables=tables_to_create)
        engine.dispose()


@pytest.fixture(scope="function")
def client(db_session: Session) -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="function")
def test_tenant(db_session: Session) -> Tenant:
    tenant = Tenant(name="媒体图片测试租户", code="test-media-image-biz-001")
    db_session.add(tenant)
    db_session.commit()
    db_session.refresh(tenant)
    return tenant


@pytest.fixture(scope="function")
def test_user(db_session: Session, test_tenant: Tenant) -> User:
    user = User(
        tenant_id=test_tenant.id,
        username="media_reporter",
        email="media_reporter@example.com",
        password_hash=get_password_hash("password"),
        nickname="提报员",
        role_id=None,
        status="active",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    # 权限依赖直接覆盖为返回该用户（绕开 roles/permissions 表，权限矩阵另有测试覆盖）
    app.dependency_overrides[REPORT_PERM] = lambda: user
    app.dependency_overrides[READ_PERM] = lambda: user
    app.dependency_overrides[DELETE_PERM] = lambda: user
    app.dependency_overrides[APPROVE_PERM] = lambda: user
    app.dependency_overrides[UPLOAD_PERM] = lambda: user
    return user


@pytest.fixture(scope="function")
def auth_headers(test_user: User) -> dict:
    token = create_access_token(
        data={"sub": test_user.username},
        expires_delta=timedelta(minutes=30),
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="function")
def seed_catalog(db_session: Session, test_tenant: Tenant) -> dict:
    """产品 + Amazon 三个站点条目 + Ozon 条目。

    pp1(amazon) → store 1(美国US) + store 2(美国US)
    pp2(amazon) → store 3(德国DE)
    pp3(amazon) → store 4(法国FR)
    pp4(ozon)   → store 5(俄罗斯RU)
    """
    tid = test_tenant.id
    db_session.execute(text(
        "INSERT INTO products (tenant_id, product_code, name, main_image, images) "
        "VALUES (:tid, 'PROD-IMG-01', '测试商品', 'http://img/main.jpg', NULL)"
    ), {"tid": tid})
    pid = db_session.execute(text(
        "SELECT id FROM products WHERE tenant_id=:tid"
    ), {"tid": tid}).scalar()

    stores = [(1, "US 店铺 A", "美国US"), (2, "US 店铺 B", "美国US"), (3, "DE 店铺", "德国DE"),
              (4, "FR 店铺", "法国FR"), (5, "RU 店铺", "俄罗斯RU")]
    for sid, name, site in stores:
        db_session.execute(text(
            "INSERT INTO stores (tenant_id, name, site, ziniao_account) "
            "VALUES (:tid, :name, :site, :acct)"
        ), {"tid": tid, "name": name, "site": site, "acct": f"ziniao-{sid}"})

    pps = [
        (1, "amazon", "SKU-US-A", "B0USAAAAA1", json.dumps([1, 2])),
        (2, "amazon", "SKU-DE", "B0DEBBBBB2", json.dumps([3])),
        (3, "amazon", "SKU-FR", "B0FRCCCC3", json.dumps([4])),
        (4, "ozon", "OZ-RU-01", None, json.dumps([5])),
    ]
    for ppid, plat, sku, asin, store_ids in pps:
        db_session.execute(text(
            "INSERT INTO platform_products (tenant_id, product_id, platform, sku, asin, store_id) "
            "VALUES (:tid, :pid, :plat, :sku, :asin, :sids)"
        ), {"tid": tid, "pid": pid, "plat": plat, "sku": sku, "asin": asin, "sids": store_ids})
    db_session.commit()
    return {"tenant_id": tid, "product_id": int(pid)}


def _create(client: TestClient, headers: dict, product_id: int, platform_items: list,
            business_type: str | None = None, description: str = "") -> dict:
    body: dict = {
        "product_id": product_id,
        "demand_types": [],
        "description": description,
        "platform_items": platform_items,
    }
    if business_type:
        body["image_business_type"] = business_type
    resp = client.post("/api/media-requests", json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _list_rows(db_session: Session, tenant_id: int) -> list[dict]:
    rows = db_session.execute(text(
        "SELECT * FROM media_requests WHERE tenant_id=:tid AND deleted_at IS NULL ORDER BY id"
    ), {"tid": tenant_id}).mappings().fetchall()
    return [dict(r) for r in rows]


class TestImageBusinessCreate:
    """创建提报：业务线校验与站点拆单"""

    def test_invalid_business_type_rejected(self, client, auth_headers, seed_catalog):
        """非法业务类型必须 400"""
        resp = client.post("/api/media-requests", json={
            "product_id": seed_catalog["product_id"], "demand_types": [],
            "image_business_type": "aplus_premium",
            "platform_items": [{"pp_id": 1, "store_id": 1}],
        }, headers=auth_headers)
        assert resp.status_code == 400
        assert "listing" in resp.json()["detail"]

    def test_ozon_sku_rejected_for_image_business(self, client, auth_headers, seed_catalog):
        """图片业务线仅支持 Amazon 平台 SKU"""
        resp = client.post("/api/media-requests", json={
            "product_id": seed_catalog["product_id"], "demand_types": [],
            "image_business_type": "listing",
            "platform_items": [{"pp_id": 4, "store_id": 5}],
        }, headers=auth_headers)
        assert resp.status_code == 400
        assert "Amazon" in resp.json()["detail"]

    def test_single_site_creates_one_request(self, client, db_session, auth_headers, seed_catalog):
        """单站点（美国US）多 SKU 多店铺 → 一张提报单，条目全部保留"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}, {"pp_id": 1, "store_id": 2}],
                       business_type="listing", description="白底主图+6张附图")
        rows = _list_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 1
        row = rows[0]
        assert row["image_business_type"] == "listing"
        assert row["image_workflow_version"] == "v1"
        assert row["stage"] == "待提交"
        assert json.loads(row["demand_types"]) == []
        # 新业务线不写视频生成参数
        assert row["ratio"] is None and row["resolution"] is None and row["duration"] is None
        items = json.loads(row["platform_items"])
        assert len(items) == 2
        assert all(i["site"] == "美国US" for i in items)

    def test_multi_site_splits_into_independent_requests(self, client, db_session, auth_headers, seed_catalog):
        """跨站点一次提交 → 每个站点一张独立提报单；首张 seq=no，其余 seq=no-i 且 parent_id 指向首张"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}, {"pp_id": 1, "store_id": 2},
                        {"pp_id": 2, "store_id": 3}, {"pp_id": 3, "store_id": 4}],
                       business_type="listing")
        created_ids = data["created_ids"]
        assert len(created_ids) == 3

        rows = {r["id"]: r for r in _list_rows(db_session, seed_catalog["tenant_id"])}
        assert len(rows) == 3
        first = rows[created_ids[0]]
        assert first["seq"] == str(first["no"])
        assert first["parent_id"] is None

        for cid in created_ids[1:]:
            child = rows[cid]
            assert child["no"] == first["no"]
            assert child["seq"] == f"{first['no']}-{created_ids.index(cid) + 1}"
            assert child["parent_id"] == first["id"]

    def test_sites_do_not_mix_within_request(self, client, db_session, auth_headers, seed_catalog):
        """不同站点的目标对象不能混入同一张提报单"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}, {"pp_id": 1, "store_id": 2},
                        {"pp_id": 2, "store_id": 3}, {"pp_id": 3, "store_id": 4}],
                       business_type="aplus_standard")
        rows = {r["id"]: r for r in _list_rows(db_session, seed_catalog["tenant_id"])}
        sites_per_row = []
        for r in rows.values():
            sites = {i["site"] for i in json.loads(r["platform_items"])}
            sites_per_row.append(sites)
            assert len(sites) == 1, f"单据 {r['id']} 混入了多个站点: {sites}"
            assert r["image_business_type"] == "aplus_standard"
        assert {next(iter(s)) for s in sites_per_row} == {"美国US", "德国DE", "法国FR"}


class TestImageBusinessSubmit:
    """提交流转：新业务线不依赖需求类型"""

    def test_submit_image_business_without_demand_types(self, client, auth_headers, seed_catalog):
        """新版图片业务线：无需需求类型，提交后直接进入「待生成」"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], business_type="listing",
                       description="Listing 六张附图，突出安装步骤")
        rid = data["created_ids"][0]
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["stage"] == "待生成"

    def test_submit_image_business_requires_description(self, client, auth_headers, seed_catalog):
        """需求描述仍然必填"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], business_type="listing")
        rid = data["created_ids"][0]
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 400
        assert "需求描述" in resp.json()["detail"]


class TestLegacyFlowRegression:
    """旧流程回归：image_business_type 为空时行为不变"""

    def test_legacy_create_stays_single_request_with_video_params(self, client, db_session, auth_headers, seed_catalog):
        """不带业务类型：单张单、默认视频参数照旧写入"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}, {"pp_id": 2, "store_id": 3}])
        rows = _list_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 1
        row = rows[0]
        assert row["image_business_type"] is None
        assert row["image_workflow_version"] is None
        assert row["ratio"] == "9:16" and row["resolution"] == "0.5" and row["duration"] == 15

    def test_legacy_submit_still_requires_demand_types(self, client, auth_headers, seed_catalog):
        """旧流程：无需求类型时 submit 仍然 400"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], description="旧流程需求")
        rid = data["created_ids"][0]
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 400
        assert "需求类型" in resp.json()["detail"]


class TestInlineDemandSelection:
    """行内选择需求类型（V1.1 交互：弹窗只选产品，类型在待提交行内下拉选择）"""

    def _create_and_pick(self, client, auth_headers, seed_catalog, demands: list) -> int:
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], description="行内选择需求类型场景")
        rid = data["created_ids"][0]
        resp = client.patch(f"/api/media-requests/{rid}", json={"demand_types": demands},
                            headers=auth_headers)
        assert resp.status_code == 200, resp.text
        return rid

    def test_inline_listing_demand_maps_to_image_business(self, client, db_session, auth_headers, seed_catalog):
        """行内选「Listing 图片」→ 提交后单张进入待生成并写入 image_business_type=listing"""
        rid = self._create_and_pick(client, auth_headers, seed_catalog, ["Listing 图片"])
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _list_rows(db_session, seed_catalog["tenant_id"]) if r["id"] == rid)
        assert row["stage"] == "待生成"
        assert row["demand_type"] == "Listing 图片"
        assert row["image_business_type"] == "listing"
        assert row["image_workflow_version"] == "v1"
        assert row["ratio"] is None and row["resolution"] is None and row["duration"] is None

    def test_mixed_video_and_listing_split_into_two(self, client, db_session, auth_headers, seed_catalog):
        """「Listing 图片」+「口播带货视频」混合 → 拆两张子单：视频子单带默认参数，图片子单带业务线"""
        rid = self._create_and_pick(client, auth_headers, seed_catalog,
                                    ["Listing 图片", "口播带货视频"])
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        rows = _list_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 2
        children = [r for r in rows if r["id"] != rid]
        by_type = {r["demand_type"]: r for r in children}
        assert set(by_type) == {"Listing 图片", "口播带货视频"}
        img = by_type["Listing 图片"]
        assert img["image_business_type"] == "listing" and img["image_workflow_version"] == "v1"
        assert img["ratio"] is None
        vid = by_type["口播带货视频"]
        assert vid["image_business_type"] is None
        assert vid["ratio"] == "9:16"
        # 原单已软删除
        raw = db_session.execute(text("SELECT deleted_at FROM media_requests WHERE id=:id"),
                                 {"id": rid}).scalar()
        assert raw is not None

    def test_legacy_image_demand_types_removed(self, client, db_session, auth_headers, seed_catalog):
        """旧 AI 生图类型（白底图等）不再可选：行内保存时被过滤，提交时 400"""
        rid = self._create_and_pick(client, auth_headers, seed_catalog, ["白底图", "卖点图"])
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 400
        assert "需求类型" in resp.json()["detail"]
        row = next(r for r in _list_rows(db_session, seed_catalog["tenant_id"]) if r["id"] == rid)
        assert json.loads(row["demand_types"]) == []

    def test_aplus_standard_inline_demand_maps_to_ibt(self, client, db_session, auth_headers, seed_catalog):
        """行内选「普通 A+ 图片」→ image_business_type=aplus_standard"""
        rid = self._create_and_pick(client, auth_headers, seed_catalog, ["普通 A+ 图片"])
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _list_rows(db_session, seed_catalog["tenant_id"]) if r["id"] == rid)
        assert row["image_business_type"] == "aplus_standard"
        assert row["demand_type"] == "普通 A+ 图片"

    def test_cross_site_image_demand_splits_by_site(self, client, db_session, auth_headers, seed_catalog):
        """跨站点单据（美国US×2 + 德国DE）选「Listing 图片」提交 → 按站点拆成两张子单，站点不混单"""
        rid = self._create_and_pick_multi(client, auth_headers, seed_catalog,
                                          [{"pp_id": 1, "store_id": 1}, {"pp_id": 1, "store_id": 2},
                                           {"pp_id": 2, "store_id": 3}],
                                          ["Listing 图片"])
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert "按站点拆成 2 张" in resp.json()["message"]
        rows = _list_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 2
        sites_per_row = []
        for r in rows:
            assert r["stage"] == "待生成"
            assert r["image_business_type"] == "listing"
            assert r["parent_id"] == rid
            assert r["seq"].endswith(("-1", "-2"))
            items = json.loads(r["platform_items"])
            sites = {i["site"] for i in items}
            sites_per_row.append(sites)
            assert len(sites) == 1, f"子单 {r['id']} 混入多站点: {sites}"
        assert {next(iter(s)) for s in sites_per_row} == {"美国US", "德国DE"}
        # 原单软删除
        raw = db_session.execute(text("SELECT deleted_at FROM media_requests WHERE id=:id"),
                                 {"id": rid}).scalar()
        assert raw is not None

    def test_single_site_image_demand_stays_one_request(self, client, db_session, auth_headers, seed_catalog):
        """单站点图片业务线提交不拆单，原单直接进入待生成"""
        rid = self._create_and_pick_multi(client, auth_headers, seed_catalog,
                                          [{"pp_id": 1, "store_id": 1}, {"pp_id": 1, "store_id": 2}],
                                          ["Listing 图片"])
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        rows = _list_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 1 and rows[0]["id"] == rid
        assert rows[0]["stage"] == "待生成"
        items = json.loads(rows[0]["platform_items"])
        assert len(items) == 2  # 同站点两店铺保留在同一张单

    def _create_and_pick_multi(self, client, auth_headers, seed_catalog, platform_items: list, demands: list) -> int:
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       platform_items, description="跨站点拆单场景")
        rid = data["created_ids"][0]
        resp = client.patch(f"/api/media-requests/{rid}", json={"demand_types": demands},
                            headers=auth_headers)
        assert resp.status_code == 200, resp.text
        return rid


class TestWorkbenchTaskLink:
    """工作台任务 ↔ 提报单关联（V1.1 P2：upsert_tasks 核验后写入 media_request_id）"""

    def _base_task(self) -> dict:
        return {
            "id": "wb-task-link-1",
            "status": "running",
            "prompt": "test prompt",
            "params": {"size": "2048x2048", "n": 1},
            "category": {"workflow": "amazon-listing", "productTitle": "测试商品"},
            "outputImages": [],
            "inputImageIds": [],
        }

    def test_task_links_to_image_business_request(self, db_session, test_user, seed_catalog):
        """图片业务线单据：category.mediaRequestId 核验通过后写入 media_request_id"""
        # 直接建单（不走 HTTP：upsert_tasks 直连 service 层测试）
        db_session.execute(text("""
            INSERT INTO media_requests
                (tenant_id, no, seq, product_id, demand_type, description, stage,
                 image_business_type, image_workflow_version, created_at, updated_at)
            VALUES (:tid, 1, '1', :pid, 'Listing 图片', '关联测试', '待生成',
                    'listing', 'v1', NOW(), NOW())
        """), {"tid": seed_catalog["tenant_id"], "pid": seed_catalog["product_id"]})
        db_session.commit()
        rid = db_session.execute(text(
            "SELECT id FROM media_requests WHERE tenant_id=:tid"
        ), {"tid": seed_catalog["tenant_id"]}).scalar()

        from services import ai_studio_service
        task = self._base_task()
        task["category"]["mediaRequestId"] = int(rid)
        saved = ai_studio_service.upsert_tasks(db_session, test_user, [task])
        assert saved == ["wb-task-link-1"]
        row = db_session.execute(text(
            "SELECT media_request_id FROM ai_studio_tasks WHERE client_id='wb-task-link-1'"
        )).scalar()
        assert int(row) == int(rid)

    def test_task_rejects_invalid_media_request_id(self, db_session, test_user, seed_catalog):
        """不存在的单据 / 租户不符 → 拒绝关联，media_request_id 保持为空"""
        from services import ai_studio_service
        task = self._base_task()
        task["id"] = "wb-task-link-2"
        task["category"]["mediaRequestId"] = 999999
        ai_studio_service.upsert_tasks(db_session, test_user, [task])
        row = db_session.execute(text(
            "SELECT media_request_id FROM ai_studio_tasks WHERE client_id='wb-task-link-2'"
        )).scalar()
        assert row is None

    def test_task_link_stays_empty_without_context(self, db_session, test_user, seed_catalog):
        """独立使用工作台（不带 mediaRequestId）→ media_request_id 保持为空"""
        from services import ai_studio_service
        task = self._base_task()
        task["id"] = "wb-task-link-3"
        ai_studio_service.upsert_tasks(db_session, test_user, [task])
        row = db_session.execute(text(
            "SELECT media_request_id FROM ai_studio_tasks WHERE client_id='wb-task-link-3'"
        )).scalar()
        assert row is None


class TestConfirmImageBusiness:
    """最终确认：图片业务线跳过自动绑定与高清"""

    def test_confirm_image_business_goes_to_upload_without_bind(self, client, db_session, auth_headers, seed_catalog):
        """gen-review 通过 → 待确认 → confirm 通过 → 待上传（不写产品图集、不进待高清）"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], business_type="listing",
                       description="确认流转场景")
        rid = data["created_ids"][0]
        assert client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers).status_code == 200
        # 生成在 Image Studio 工作台完成（P2 接入回调）；此处模拟工作台产出后单据进入「已生成」
        db_session.execute(text("UPDATE media_requests SET stage='已生成' WHERE id=:id"), {"id": rid})
        db_session.commit()
        resp = client.post(f"/api/media-requests/{rid}/gen-review", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _list_rows(db_session, seed_catalog["tenant_id"]) if r["id"] == rid)
        assert row["stage"] == "待确认"
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _list_rows(db_session, seed_catalog["tenant_id"]) if r["id"] == rid)
        assert row["stage"] == "待上传"
        assert row["image_final_confirmed_at"] is not None
        assert row["image_final_confirmed_by"] is not None
        assert row["bind_status"] is None  # 未触发自动绑定


def _make_second_user_token(db_session: Session, test_tenant: Tenant, username: str) -> dict:
    """第二个工作台用户（抢占防护用例）：创建账号并发 token"""
    user = User(
        tenant_id=test_tenant.id,
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash("password"),
        nickname=username,
        role_id=None,
        status="active",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    token = create_access_token(data={"sub": username}, expires_delta=timedelta(minutes=30))
    return {"Authorization": f"Bearer {token}"}


class TestWorkbenchCallback:
    """图片工作台自动编排回写（V1.1 P2/P3：start/complete/fail）"""

    def _create_pending_request(self, client, auth_headers, seed_catalog,
                                business_type: str = "listing") -> int:
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], business_type=business_type,
                       description="工作台回调场景")
        rid = data["created_ids"][0]
        resp = client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        return rid

    def _row(self, db_session, tenant_id: int, rid: int) -> dict:
        return next(r for r in _list_rows(db_session, tenant_id) if r["id"] == rid)

    def test_start_marks_generating_and_records_user(self, client, db_session, auth_headers, seed_catalog):
        """start：gen_status=生成中，登记 gen_user_id，stage 保持待生成"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = self._row(db_session, seed_catalog["tenant_id"], rid)
        assert row["stage"] == "待生成"
        assert row["gen_status"] == "生成中"
        assert row["gen_kind"] == "image"
        assert row["gen_user_id"] is not None
        assert row["gen_time"] is not None

    def test_complete_writes_media_urls_and_advances(self, client, db_session, auth_headers, seed_catalog):
        """start → complete：media_urls/media_url 落库、stage=已生成，衔接 gen-review 审核"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        assert client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=auth_headers).status_code == 200
        urls = ["https://tos.example.com/a.png", "https://tos.example.com/b.png"]
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete", "media_urls": urls}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = self._row(db_session, seed_catalog["tenant_id"], rid)
        assert row["stage"] == "已生成"
        assert row["gen_status"] is None
        assert row["media_url"] == urls[0]
        assert json.loads(row["media_urls"]) == urls
        assert row["gen_time"] is not None
        # 衔接既有审核链路：美工审核通过 → 待确认
        resp = client.post(f"/api/media-requests/{rid}/gen-review", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert self._row(db_session, seed_catalog["tenant_id"], rid)["stage"] == "待确认"

    def test_fail_keeps_request_regeneratable(self, client, db_session, auth_headers, seed_catalog):
        """fail：gen_status=失败，stage 保持待生成，可重新点生成（再次 start）"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        assert client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "fail"}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = self._row(db_session, seed_catalog["tenant_id"], rid)
        assert row["stage"] == "待生成"
        assert row["gen_status"] == "失败"
        # 失败后重新发起（重新生成）不被抢占防护拦截（本人重启）
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=auth_headers)
        assert resp.status_code == 200, resp.text

    def test_rejects_non_image_business_request(self, client, db_session, auth_headers, seed_catalog):
        """旧流程单据（image_business_type 为空）不允许工作台回调"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        # 旧流程：需求类型是视频类，demand_type=口播带货视频 → image_business_type 为空
        db_session.execute(text("UPDATE media_requests SET image_business_type=NULL WHERE id=:id"), {"id": rid})
        db_session.commit()
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=auth_headers)
        assert resp.status_code == 400
        assert "图片业务线" in resp.json()["detail"]

    def test_rejects_when_stage_not_pending_generate(self, client, db_session, auth_headers, seed_catalog):
        """stage 非「待生成」时回调被拒（complete 之后不能重复 complete）"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        assert client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete",
                                 "media_urls": ["https://tos.example.com/a.png"]},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete",
                                 "media_urls": ["https://tos.example.com/again.png"]},
                           headers=auth_headers)
        assert resp.status_code == 400
        assert "待生成" in resp.json()["detail"]

    def test_complete_requires_media_urls(self, client, db_session, auth_headers, seed_catalog):
        """complete 不带成片地址 → 400"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete"}, headers=auth_headers)
        assert resp.status_code == 400
        assert "成片地址" in resp.json()["detail"]

    def test_rejects_unknown_event(self, client, db_session, auth_headers, seed_catalog):
        """非法 event → 400"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "whatever"}, headers=auth_headers)
        assert resp.status_code == 400

    def test_second_user_cannot_preempt_running_request(self, client, db_session, auth_headers, seed_catalog, test_tenant):
        """抢占防护：A 用户 start 后，B 用户 start/complete 均被 409 拦截"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        assert client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=auth_headers).status_code == 200
        headers_b = _make_second_user_token(db_session, test_tenant, "media_wb_rival")
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=headers_b)
        assert resp.status_code == 409, resp.text
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete", "media_urls": ["https://tos.example.com/x.png"]},
                           headers=headers_b)
        assert resp.status_code == 409, resp.text
        # B 用户 fail 也不允许踩掉 A 的进行中任务
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "fail"}, headers=headers_b)
        assert resp.status_code == 409, resp.text


# 标准 1x1 PNG（内容寻址上传打桩用真实图片字节）
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def patched_tos(monkeypatch):
    """TOS 上传打桩：资产上传不连真实对象存储，缩略图关闭。"""
    from services import tos_service
    import services.ai_studio_service as svc

    def _fake_upload(data, filename, content_type=None, subdir=None):
        return f"https://tos.test/{subdir or 'asset'}/{filename}"

    monkeypatch.setattr(tos_service, "upload_file_dedup", _fake_upload)

    class _StubSettings:
        TOS_IMAGE_PROCESS_ENABLED = False

    monkeypatch.setattr(svc, "get_settings", lambda: _StubSettings)


class TestMediaRequestAssets:
    """提报单图片资产（V1.1 P3：complete 归集 / 列表 / 本地上传）"""

    def _create_pending(self, client, auth_headers, seed_catalog, business_type="listing") -> int:
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], business_type=business_type,
                       description="资产场景")
        rid = data["created_ids"][0]
        assert client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers).status_code == 200
        return rid

    def _seed_workbench_output(self, db_session: Session, tenant_id: int, user_id: int,
                               request_id: int, task_client_id: str, asset_key: str, slot: str):
        """预置一条已关联单据的工作台任务 + 其输出资产（模拟编排生成完毕）"""
        db_session.add(AIStudioTask(
            tenant_id=tenant_id, user_id=user_id, client_id=task_client_id,
            workflow="amazon-listing", status="done", prompt="p",
            media_request_id=request_id,
            payload=json.dumps({"id": task_client_id, "status": "done",
                                "category": {"workflow": "amazon-listing", "amazonSlot": slot}}),
        ))
        db_session.add(AIStudioAsset(
            tenant_id=tenant_id, user_id=user_id, client_key=asset_key,
            url=f"https://tos.test/{asset_key}.png", source="generated",
            width=2048, height=2048, mime="image/png",
        ))
        db_session.commit()

    def _asset_rows(self, db_session: Session, tenant_id: int) -> list[dict]:
        rows = db_session.execute(text(
            "SELECT * FROM media_request_assets WHERE tenant_id=:tid ORDER BY id"
        ), {"tid": tenant_id}).mappings().fetchall()
        return [dict(r) for r in rows]

    def test_complete_collects_assets_with_slot_and_idempotent(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """complete 带 assets：按任务 payload 解析槽位归集；同一回调重复项幂等只落一条"""
        rid = self._create_pending(client, auth_headers, seed_catalog)
        self._seed_workbench_output(db_session, seed_catalog["tenant_id"], test_user.id,
                                    rid, "wb-a-1", "key-main", "MAIN")
        body = {
            "event": "complete",
            "media_urls": ["https://tos.test/key-main.png"],
            "assets": [
                {"task_client_id": "wb-a-1", "asset_client_key": "key-main"},
                {"task_client_id": "wb-a-1", "asset_client_key": "key-main"},  # 重复项
            ],
        }
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback", json=body,
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        rows = self._asset_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 1
        assert rows[0]["request_id"] == rid
        assert rows[0]["source_type"] == "generated"
        assert rows[0]["source_slot"] == "MAIN"
        assert rows[0]["version_no"] == 1

    def test_complete_skips_tasks_not_linked_to_request(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """未关联本单的工作台任务 → 不归集（防串单）"""
        rid = self._create_pending(client, auth_headers, seed_catalog)
        self._seed_workbench_output(db_session, seed_catalog["tenant_id"], test_user.id,
                                    rid + 99999, "wb-x-1", "key-x", "MAIN")
        body = {"event": "complete", "media_urls": ["https://tos.test/key-x.png"],
                "assets": [{"task_client_id": "wb-x-1", "asset_client_key": "key-x"}]}
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback", json=body,
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert self._asset_rows(db_session, seed_catalog["tenant_id"]) == []

    def test_asset_list_tenant_isolated_and_rejects_non_image_business(
            self, client, db_session, test_user, auth_headers, seed_catalog, test_tenant):
        """列表：同租户可见；跨租户 404；旧流程单据 400"""
        rid = self._create_pending(client, auth_headers, seed_catalog)
        self._seed_workbench_output(db_session, seed_catalog["tenant_id"], test_user.id,
                                    rid, "wb-a-2", "key-pt01", "PT01")
        assert client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "start"}, headers=auth_headers).status_code == 200
        assert client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete", "media_urls": ["https://tos.test/key-pt01.png"],
                                 "assets": [{"task_client_id": "wb-a-2", "asset_client_key": "key-pt01"}]},
                           headers=auth_headers).status_code == 200

        resp = client.get(f"/api/media-requests/{rid}/assets", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert len(items) == 1
        assert items[0]["source_slot"] == "PT01"
        assert items[0]["available"] is True
        assert items[0]["url"].startswith("https://tos.test/")

        # 跨租户：临时把 READ_PERM 指向他租户用户 → 单据查不到 → 404
        other_tenant = Tenant(name="资产隔离租户", code="test-asset-isolated")
        db_session.add(other_tenant)
        db_session.commit()
        db_session.refresh(other_tenant)
        other_user = User(
            tenant_id=other_tenant.id,
            username="asset_other_tenant_user",
            email="asset_other_tenant_user@example.com",
            password_hash=get_password_hash("password"),
            nickname="他租户用户",
            role_id=None,
            status="active",
        )
        db_session.add(other_user)
        db_session.commit()
        app.dependency_overrides[READ_PERM] = lambda: other_user
        try:
            resp_b = client.get(f"/api/media-requests/{rid}/assets", headers=auth_headers)
            assert resp_b.status_code == 404
        finally:
            app.dependency_overrides[READ_PERM] = lambda: test_user

        # 旧流程单据：image_business_type 置空 → 400
        db_session.execute(text("UPDATE media_requests SET image_business_type=NULL WHERE id=:id"),
                           {"id": rid})
        db_session.commit()
        resp = client.get(f"/api/media-requests/{rid}/assets", headers=auth_headers)
        assert resp.status_code == 400

    def test_upload_local_image_and_replace_version(
            self, client, db_session, test_user, auth_headers, seed_catalog, patched_tos):
        """本地上传：source_type=uploaded；替换（parent_asset_id）版本递增且旧行保留"""
        rid = self._create_pending(client, auth_headers, seed_catalog)
        resp = client.post(f"/api/media-requests/{rid}/assets/upload",
                           files={"file": ("img.png", PNG_1PX, "image/png")},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        first = resp.json()["data"]
        assert first["source_type"] == "uploaded"
        assert first["version_no"] == 1
        assert first["available"] is True

        # 重复上传同一张图：幂等返回既有归集行，不新增
        resp = client.post(f"/api/media-requests/{rid}/assets/upload",
                           files={"file": ("img.png", PNG_1PX, "image/png")},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert len(self._asset_rows(db_session, seed_catalog["tenant_id"])) == 1

        # 替换：parent_asset_id 指向首行 → v2，旧记录保留
        resp = client.post(f"/api/media-requests/{rid}/assets/upload",
                           files={"file": ("img2.png", PNG_1PX + b"x", "image/png")},
                           data={"parent_asset_id": str(first["id"])},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        second = resp.json()["data"]
        assert second["version_no"] == 2
        assert second["parent_asset_id"] == first["id"]
        rows = self._asset_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 2  # v1 未被覆盖

        # 非图片格式拒绝
        resp = client.post(f"/api/media-requests/{rid}/assets/upload",
                           files={"file": ("doc.txt", b"not an image", "text/plain")},
                           headers=auth_headers)
        assert resp.status_code == 400
        assert "PNG" in resp.json()["detail"]

