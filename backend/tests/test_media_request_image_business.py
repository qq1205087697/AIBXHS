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
from models.product_bound_image import ProductBoundImage  # noqa: F401  绑定产品图片表
from models.product_selection import ProductSelection  # noqa: F401  Tenant.product_selections 字符串关系需要注册
from models.user import User
from models.tenant import Tenant
from services.auth_service import get_password_hash, create_access_token
from routers.media_requests import READ_PERM, REPORT_PERM, DELETE_PERM, APPROVE_PERM, UPLOAD_PERM, GEN_PERM
from routers.ai_studio import USE_PERM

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
        category VARCHAR(100) NULL,
        brand VARCHAR(100) NULL,
        main_image VARCHAR(500) NULL,
        images TEXT NULL,
        deleted_at DATETIME NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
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
        ziniao_start_name VARCHAR(100) NULL,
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
    """CREATE TABLE media_request_final_images (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER NOT NULL,
        request_id INTEGER NOT NULL,
        role_code VARCHAR(64) NOT NULL,
        asset_id INTEGER NOT NULL,
        source_slot VARCHAR(64) NULL,
        is_current TINYINT(1) NOT NULL DEFAULT 1,
        selected_by INTEGER NULL,
        selected_at DATETIME DEFAULT CURRENT_TIMESTAMP,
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
    needed_tables = ["tenants", "users", "ai_studio_tasks", "ai_studio_assets", "ai_studio_task_assets", "product_bound_images"]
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
        for dep in (READ_PERM, REPORT_PERM, DELETE_PERM, APPROVE_PERM, UPLOAD_PERM, GEN_PERM, USE_PERM):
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
    app.dependency_overrides[GEN_PERM] = lambda: user
    app.dependency_overrides[USE_PERM] = lambda: user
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


class TestExistingMaterialImageCreate:
    """已有素材图片提报（V1.1）：只分 Listing图片 / 普通A+，多选本地图片 → 待确认 → 选角色 → 待上传"""

    def _post_existing(self, client, auth_headers, seed_catalog, images: list[str],
                       business_type: str | None = "listing", **extra) -> dict:
        body = {
            "product_id": seed_catalog["product_id"],
            "demand_types": [],
            "platform_items": [{"pp_id": 1, "store_id": 1}],
            "media_kind": "image",
            "media_urls": images,
        }
        if business_type:
            body["image_business_type"] = business_type
        body.update(extra)
        return client.post("/api/media-requests", json=body, headers=auth_headers)

    def test_existing_material_listing_images_enter_confirm_with_assets(
            self, client, db_session, auth_headers, seed_catalog):
        """Listing图片已有素材：多选 7 张 → 待确认 + 上传资产；选 MAIN/SIZE+5 待上传 → confirm 进待上传"""
        tid = seed_catalog["tenant_id"]
        urls = [f"https://tos.test/existing-listing-{i}.png" for i in range(1, 8)]
        resp = self._post_existing(client, auth_headers, seed_catalog, urls, "listing")
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert len(payload["created_ids"]) == 1
        rid = payload["created_ids"][0]
        data = payload["data"]
        assert data["stage"] == "待确认"
        assert data["image_business_type"] == "listing"
        assert data["demand_type"] == "Listing 图片"
        assert data["demand_types"] == ["Listing 图片"]
        assert data["image_workflow_version"] == "v1"
        assert data["media_urls"] == urls
        assert data["media_url"] == urls[0]
        assert "待确认" in payload["message"]

        row = next(r for r in _list_rows(db_session, tid) if r["id"] == rid)
        assert row["stage"] == "待确认"
        assert row["submit_time"] is not None
        assert row["bind_status"] is None
        assert row["ratio"] is None and row["resolution"] is None and row["duration"] is None
        # 资产列表：7 张 uploaded 资产按上传顺序进入单据
        assets_resp = client.get(f"/api/media-requests/{rid}/assets", headers=auth_headers)
        assert assets_resp.status_code == 200, assets_resp.text
        items = assets_resp.json()["items"]
        assert [a["url"] for a in items] == urls
        assert all(a["source_type"] == "uploaded" and a["available"] for a in items)
        assert all(a["source_slot"] is None and a["version_no"] == 1 for a in items)
        # 日志：创建提报（已有素材），不触发自动绑定产品
        logs = db_session.execute(text(
            "SELECT action, note FROM media_request_logs WHERE request_id=:rid AND tenant_id=:tid"
        ), {"rid": rid, "tid": tid}).mappings().fetchall()
        actions = [l["action"] for l in logs]
        assert "创建提报（已有素材）" in actions
        assert "自动绑定产品" not in actions
        note = next(l["note"] for l in logs if l["action"] == "创建提报（已有素材）")
        assert "Listing 图片" in note and "共 7 张" in note and "待确认" in note
        # 待确认阶段直接选角色：MAIN + SIZE + 5 张待上传 → confirm 通过进待上传
        ids = [a["asset_id"] for a in items]
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": ids[0]}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "SIZE", "asset_id": ids[1]}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        for aid in ids[2:]:
            resp = client.post(f"/api/media-requests/{rid}/final-images",
                               json={"role_code": "UPLOAD", "asset_id": aid}, headers=auth_headers)
            assert resp.status_code == 200, resp.text
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "待上传"

    def test_existing_material_aplus_images_enter_confirm_and_naming(
            self, client, db_session, auth_headers, seed_catalog):
        """普通A+已有素材：5 张 → 待确认；选品牌横幅+4张待上传 → confirm 进待上传；命名 品牌横幅/A+L02.."""
        from routers.media_requests import _collect_final_images_for_upload
        tid = seed_catalog["tenant_id"]
        urls = [f"https://tos.test/existing-aplus-{i}.png" for i in range(1, 6)]
        resp = self._post_existing(client, auth_headers, seed_catalog, urls, "aplus_standard")
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        rid = payload["created_ids"][0]
        data = payload["data"]
        assert data["stage"] == "待确认"
        assert data["image_business_type"] == "aplus_standard"
        assert data["demand_type"] == "普通 A+ 图片"
        assert data["demand_types"] == ["普通 A+ 图片"]
        items = client.get(f"/api/media-requests/{rid}/assets", headers=auth_headers).json()["items"]
        assert [a["url"] for a in items] == urls
        ids = [a["asset_id"] for a in items]
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "BRAND_BANNER", "asset_id": ids[0]},
                           headers=auth_headers).status_code == 200
        for aid in ids[1:]:
            assert client.post(f"/api/media-requests/{rid}/final-images",
                               json={"role_code": "UPLOAD", "asset_id": aid},
                               headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _list_rows(db_session, tid) if r["id"] == rid)
        assert row["stage"] == "待上传"
        imgs = _collect_final_images_for_upload(db_session, tid, rid, "aplus_standard")
        assert [i["name"] for i in imgs] == [
            "品牌横幅.jpg", "A+L02.jpg", "A+L03.jpg", "A+L04.jpg", "A+L05.jpg",
        ]
        assert [i["url"] for i in imgs] == urls

    def test_existing_material_image_multisite_each_request_gets_assets(
            self, client, db_session, auth_headers, seed_catalog):
        """已有素材图片跨站点拆单：每张单各自进入待确认并挂载同一批本地图片资产"""
        tid = seed_catalog["tenant_id"]
        urls = [f"https://tos.test/existing-multi-{i}.png" for i in range(1, 6)]
        platform_items = [{"pp_id": 1, "store_id": 1}, {"pp_id": 2, "store_id": 3}]
        resp = self._post_existing(client, auth_headers, seed_catalog, urls, "listing",
                                   platform_items=platform_items)
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        ids = payload["created_ids"]
        assert len(ids) == 2
        assert "按站点拆为 2 张单" in payload["message"] and "待确认" in payload["message"]
        rows = [next(r for r in _list_rows(db_session, tid) if r["id"] == rid) for rid in ids]
        assert all(r["stage"] == "待确认" for r in rows)
        assert all(r["demand_type"] == "Listing 图片" for r in rows)
        # 两张单各 5 条归集行；资产本体复用（同用户同 URL 5 行）
        link_rows = db_session.execute(text(
            "SELECT request_id, asset_id FROM media_request_assets WHERE tenant_id=:tid ORDER BY id"
        ), {"tid": tid}).mappings().fetchall()
        assert len(link_rows) == 10
        assert {r["request_id"] for r in link_rows} == set(ids)
        assert len({r["asset_id"] for r in link_rows}) == 5

    def test_existing_material_image_validation(self, client, auth_headers, seed_catalog):
        """校验：图片已有素材必须选 Listing/普通A+；新版业务线不能用视频素材；地址必须 http(s)"""
        # 缺业务类型（旧版主图/附图/A+ 分类不再接受）
        resp = self._post_existing(client, auth_headers, seed_catalog,
                                   ["https://tos.test/x1.png"], business_type=None,
                                   media_style="主图")
        assert resp.status_code == 400
        assert "Listing图片 / 普通A+" in resp.json()["detail"]
        # 新版图片业务线传视频素材
        resp = self._post_existing(client, auth_headers, seed_catalog, [], "listing",
                                   media_kind="video", media_url="https://tos.test/v.mp4",
                                   media_urls=[])
        assert resp.status_code == 400
        assert "仅支持已有图片素材" in resp.json()["detail"]
        # 非法地址
        resp = self._post_existing(client, auth_headers, seed_catalog, ["ftp://bad/x.png"], "listing")
        assert resp.status_code == 400
        assert "素材地址无效" in resp.json()["detail"]


class TestWorkbenchProductBinding:
    """图片工作台生成图绑定产品：绑定/换绑/解绑、按绑定状态筛选、产品详情图片资产"""

    def _seed_task(self, db_session, tenant_id, user_id, task_id, keys, *,
                   workflow="amazon-listing", slot="MAIN", product_name="测试商品"):
        for i, key in enumerate(keys, 1):
            db_session.add(AIStudioAsset(
                tenant_id=tenant_id, user_id=user_id, client_key=key,
                url=f"https://tos.test/{key}.png", source="generated",
                width=2048, height=2048, mime="image/png",
            ))
        db_session.add(AIStudioTask(
            tenant_id=tenant_id, user_id=user_id, client_id=task_id,
            workflow=workflow, status="done", prompt="p",
            product_name=product_name,
            payload=json.dumps({
                "id": task_id, "status": "done", "prompt": "p",
                "category": {"workflow": workflow, "amazonSlot": slot, "productName": product_name},
            }),
            output_ids=json.dumps(keys),
        ))
        db_session.commit()

    def _list_tasks(self, client, headers, **params):
        resp = client.get("/api/ai-studio/tasks", params={"limit": 20, "offset": 0, "scope": "mine", **params}, headers=headers)
        assert resp.status_code == 200, resp.text
        return resp.json()

    def test_bind_rebind_unbind_and_filters(self, client, db_session, test_user, auth_headers, seed_catalog):
        tid = seed_catalog["tenant_id"]
        pid1 = seed_catalog["product_id"]
        # 第二个产品（换绑目标）
        db_session.execute(text(
            "INSERT INTO products (tenant_id, product_code, name, main_image, images) "
            "VALUES (:tid, 'PROD-BIND-02', '目标产品二', 'http://img/p2.jpg', NULL)"
        ), {"tid": tid})
        pid2 = int(db_session.execute(text(
            "SELECT id FROM products WHERE tenant_id=:tid AND product_code='PROD-BIND-02'"
        ), {"tid": tid}).scalar())
        self._seed_task(db_session, tid, test_user.id, "task-bind-1", ["key-bind-1"])
        self._seed_task(db_session, tid, test_user.id, "task-bind-2", ["key-bind-2"])

        # 绑定 task-bind-1 → 产品1（Listing，按任务来源推断）
        resp = client.post("/api/ai-studio/tasks/task-bind-1/bind-product",
                           json={"product_id": pid1}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["image_type"] == "listing"
        assert data["image_count"] == 1
        assert data["boundProduct"]["id"] == pid1
        assert data["product"]["product_code"] == "PROD-IMG-01"

        # 列表下发 boundProduct；已绑定/未绑定筛选生效
        items = {it["id"]: it for it in self._list_tasks(client, auth_headers)["items"]}
        assert items["task-bind-1"]["boundProduct"]["name"] == "测试商品"
        assert items["task-bind-1"]["boundProduct"]["imageType"] == "listing"
        assert items["task-bind-1"]["autoBindType"] == "listing"
        assert items["task-bind-2"]["boundProduct"] is None
        assert items["task-bind-2"]["autoBindType"] == "listing"
        bound_ids = [it["id"] for it in self._list_tasks(client, auth_headers, bound="true")["items"]]
        unbound_ids = [it["id"] for it in self._list_tasks(client, auth_headers, bound="false")["items"]]
        assert bound_ids == ["task-bind-1"]
        assert unbound_ids == ["task-bind-2"]

        # 产品详情「图片资产」展示绑定图；不影响产品原有图片字段
        resp = client.get(f"/api/products/{pid1}/bound-images", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        bd = resp.json()["data"]
        assert [i["url"] for i in bd["listing"]] == ["https://tos.test/key-bind-1.png"]
        assert bd["aplus"] == [] and bd["total"] == 1
        prod_row = db_session.execute(text(
            "SELECT main_image, images FROM products WHERE id=:id"
        ), {"id": pid1}).mappings().first()
        assert prod_row["main_image"] == "http://img/main.jpg" and prod_row["images"] is None

        # 换绑到产品2：即使旧调用方传 image_type=aplus，仍按任务记录自动识别为 listing
        resp = client.post("/api/ai-studio/tasks/task-bind-1/bind-product",
                           json={"product_id": pid2, "image_type": "aplus"}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["image_type"] == "listing"
        bd1 = client.get(f"/api/products/{pid1}/bound-images", headers=auth_headers).json()["data"]
        bd2 = client.get(f"/api/products/{pid2}/bound-images", headers=auth_headers).json()["data"]
        assert bd1["total"] == 0
        assert [i["url"] for i in bd2["listing"]] == ["https://tos.test/key-bind-1.png"]
        assert bd2["aplus"] == []

        # 解绑：任务回到未绑定，产品图片资产清空
        resp = client.delete("/api/ai-studio/tasks/task-bind-1/bind-product", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["unbound"] == 1
        items = {it["id"]: it for it in self._list_tasks(client, auth_headers)["items"]}
        assert items["task-bind-1"]["boundProduct"] is None
        bd2 = client.get(f"/api/products/{pid2}/bound-images", headers=auth_headers).json()["data"]
        assert bd2["total"] == 0

    def test_search_products_for_binding_includes_no_image(
            self, client, auth_headers, seed_catalog):
        """绑定产品弹窗搜索：include_no_image=true 时包含无图产品，并返回产品 id"""
        pid = seed_catalog["product_id"]
        resp = client.get("/api/ai-studio/products",
                          params={"keyword": "PROD-IMG-01", "include_no_image": "true"},
                          headers=auth_headers)
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert any(int(it["id"]) == int(pid) and it["product_code"] == "PROD-IMG-01" for it in items)

    def test_aplus_infer_and_multi_output_and_guards(self, client, db_session, test_user, auth_headers, seed_catalog):
        tid = seed_catalog["tenant_id"]
        pid = seed_catalog["product_id"]
        # A+ 任务（槽位 A+L02）多输出：默认推断为 aplus，全部输出图都绑定
        self._seed_task(db_session, tid, test_user.id, "task-bind-aplus",
                        ["key-ap-1", "key-ap-2"], workflow="amazon-aplus", slot="A+L02")
        resp = client.post("/api/ai-studio/tasks/task-bind-aplus/bind-product",
                           json={"product_id": pid}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["image_type"] == "aplus" and data["image_count"] == 2
        bd = client.get(f"/api/products/{pid}/bound-images", headers=auth_headers).json()["data"]
        assert len(bd["aplus"]) == 2
        assert {i["source_slot"] for i in bd["aplus"]} == {"A+L02"}
        items = {it["id"]: it for it in self._list_tasks(client, auth_headers)["items"]}
        assert items["task-bind-aplus"]["autoBindType"] == "aplus"

        # 未完成任务不可绑定；不存在产品 404；非法类型 400
        db_session.add(AIStudioTask(
            tenant_id=tid, user_id=test_user.id, client_id="task-bind-running",
            workflow="amazon-listing", status="running", prompt="p",
            payload=json.dumps({"id": "task-bind-running", "status": "running", "category": {"workflow": "amazon-listing"}}),
            output_ids=json.dumps(["key-ap-1"]),
        ))
        db_session.commit()
        resp = client.post("/api/ai-studio/tasks/task-bind-running/bind-product",
                           json={"product_id": pid}, headers=auth_headers)
        assert resp.status_code == 400
        assert "已生成完成" in resp.json()["detail"]
        resp = client.post("/api/ai-studio/tasks/task-bind-aplus/bind-product",
                           json={"product_id": 999999}, headers=auth_headers)
        assert resp.status_code == 404
        resp = client.post("/api/ai-studio/tasks/task-bind-aplus/bind-product",
                           json={"product_id": pid, "image_type": "banner"}, headers=auth_headers)
        assert resp.status_code == 400
        assert "listing / aplus" in resp.json()["detail"]

    def test_batch_bind_auto_detect_listing_and_aplus(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """多选批量绑定：每条任务按自身记录自动区分 Listing/A+；未完成任务失败不影响其余"""
        tid = seed_catalog["tenant_id"]
        pid = seed_catalog["product_id"]
        self._seed_task(db_session, tid, test_user.id, "task-batch-listing", ["key-batch-l1"])
        self._seed_task(db_session, tid, test_user.id, "task-batch-aplus", ["key-batch-a1", "key-batch-a2"],
                        workflow="amazon-aplus", slot="A+L02")
        self._seed_task(db_session, tid, test_user.id, "task-batch-aplus-banner", ["key-batch-b1"],
                        workflow="amazon-aplus", slot="A+BANNER")
        db_session.add(AIStudioTask(
            tenant_id=tid, user_id=test_user.id, client_id="task-batch-running",
            workflow="amazon-listing", status="running", prompt="p",
            payload=json.dumps({"id": "task-batch-running", "status": "running",
                                "category": {"workflow": "amazon-listing"}}),
            output_ids=json.dumps(["key-batch-l1"]),
        ))
        db_session.commit()

        # 空选择 400
        resp = client.post("/api/ai-studio/tasks/batch-bind-product",
                           json={"task_client_ids": [], "product_id": pid}, headers=auth_headers)
        assert resp.status_code == 400

        # 混合 Listing + A+ + 未完成任务：自动区分类型，未完成失败不阻塞其余
        resp = client.post("/api/ai-studio/tasks/batch-bind-product", json={
            "task_client_ids": ["task-batch-listing", "task-batch-aplus",
                                "task-batch-aplus-banner", "task-batch-running"],
            "product_id": pid,
        }, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["total"] == 4
        assert data["success"] == 3 and data["failed"] == 1 and data["skipped"] == 0
        assert data["mode"] == "skip"
        assert data["product"]["product_code"] == "PROD-IMG-01"
        by_id = {it["task_id"]: it for it in data["items"]}
        assert by_id["task-batch-listing"]["ok"] is True
        assert by_id["task-batch-listing"]["status"] == "bound"
        assert by_id["task-batch-listing"]["image_type"] == "listing"
        assert by_id["task-batch-listing"]["image_count"] == 1
        assert by_id["task-batch-aplus"]["ok"] is True
        assert by_id["task-batch-aplus"]["status"] == "bound"
        assert by_id["task-batch-aplus"]["image_type"] == "aplus"
        assert by_id["task-batch-aplus"]["image_count"] == 2
        assert by_id["task-batch-aplus-banner"]["image_type"] == "aplus"
        assert by_id["task-batch-running"]["ok"] is False
        assert by_id["task-batch-running"]["status"] == "failed"
        assert "已生成完成" in by_id["task-batch-running"]["error"]

        # 产品详情「图片资产」按 Listing / A+ 分块展示
        bd = client.get(f"/api/products/{pid}/bound-images", headers=auth_headers).json()["data"]
        assert [i["url"] for i in bd["listing"]] == ["https://tos.test/key-batch-l1.png"]
        assert sorted(i["url"] for i in bd["aplus"]) == sorted([
            "https://tos.test/key-batch-a1.png",
            "https://tos.test/key-batch-a2.png",
            "https://tos.test/key-batch-b1.png",
        ])

        # 任务列表下发 autoBindType，前端绑定弹窗直接展示自动识别结果
        items = {it["id"]: it for it in self._list_tasks(client, auth_headers)["items"]}
        assert items["task-batch-listing"]["autoBindType"] == "listing"
        assert items["task-batch-aplus"]["autoBindType"] == "aplus"
        assert items["task-batch-aplus-banner"]["autoBindType"] == "aplus"
        assert items["task-batch-listing"]["boundProduct"]["imageType"] == "listing"
        assert items["task-batch-aplus"]["boundProduct"]["imageType"] == "aplus"

        # 产品不存在 404
        resp = client.post("/api/ai-studio/tasks/batch-bind-product",
                           json={"task_client_ids": ["task-batch-aplus"], "product_id": 999999},
                           headers=auth_headers)
        assert resp.status_code == 404

    def test_batch_bind_mixed_bound_and_unbound_modes(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """多选混合已绑定/未绑定：skip 保留原绑定并只绑未绑定，rebind 全部换绑；非法模式 400"""
        tid = seed_catalog["tenant_id"]
        pid1 = seed_catalog["product_id"]
        db_session.execute(text(
            "INSERT INTO products (tenant_id, product_code, name, main_image, images) "
            "VALUES (:tid, 'PROD-BIND-02', '目标产品二', 'http://img/p2.jpg', NULL)"
        ), {"tid": tid})
        pid2 = int(db_session.execute(text(
            "SELECT id FROM products WHERE tenant_id=:tid AND product_code='PROD-BIND-02'"
        ), {"tid": tid}).scalar())

        self._seed_task(db_session, tid, test_user.id, "task-mix-unbound", ["key-mix-u1"])
        self._seed_task(db_session, tid, test_user.id, "task-mix-aplus-unbound", ["key-mix-a1"],
                        workflow="amazon-aplus", slot="A+L02")
        self._seed_task(db_session, tid, test_user.id, "task-mix-bound-other", ["key-mix-o1"])
        self._seed_task(db_session, tid, test_user.id, "task-mix-bound-same", ["key-mix-s1"],
                        workflow="amazon-aplus", slot="A+BANNER")
        db_session.add(AIStudioTask(
            tenant_id=tid, user_id=test_user.id, client_id="task-mix-running",
            workflow="amazon-listing", status="running", prompt="p",
            payload=json.dumps({"id": "task-mix-running", "status": "running",
                                "category": {"workflow": "amazon-listing"}}),
            output_ids=json.dumps(["key-mix-u1"]),
        ))
        db_session.commit()

        # 预先绑定：bound-other 绑到产品2；bound-same 绑到产品1（按任务记录自动为 aplus）
        resp = client.post("/api/ai-studio/tasks/task-mix-bound-other/bind-product",
                           json={"product_id": pid2}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["image_type"] == "listing"
        resp = client.post("/api/ai-studio/tasks/task-mix-bound-same/bind-product",
                           json={"product_id": pid1}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["image_type"] == "aplus"

        # 混合场景 + skip（默认）：未绑定 2 条新绑定；已绑定 2 条跳过保留原绑定；running 失败
        mixed_ids = ["task-mix-unbound", "task-mix-aplus-unbound", "task-mix-bound-other",
                     "task-mix-bound-same", "task-mix-running"]
        resp = client.post("/api/ai-studio/tasks/batch-bind-product", json={
            "task_client_ids": mixed_ids, "product_id": pid1, "bound_mode": "skip",
        }, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["mode"] == "skip"
        assert data["total"] == 5
        assert data["success"] == 2 and data["skipped"] == 2 and data["failed"] == 1
        by_id = {it["task_id"]: it for it in data["items"]}
        assert by_id["task-mix-unbound"]["status"] == "bound"
        assert by_id["task-mix-unbound"]["image_type"] == "listing"
        assert by_id["task-mix-aplus-unbound"]["status"] == "bound"
        assert by_id["task-mix-aplus-unbound"]["image_type"] == "aplus"
        assert by_id["task-mix-bound-other"]["ok"] is False
        assert by_id["task-mix-bound-other"]["status"] == "skipped_bound"
        assert by_id["task-mix-bound-other"]["bound_product"]["id"] == pid2
        assert by_id["task-mix-bound-other"]["bound_product"]["name"] == "目标产品二"
        assert by_id["task-mix-bound-same"]["status"] == "skipped_bound"
        assert by_id["task-mix-bound-same"]["bound_product"]["id"] == pid1
        assert by_id["task-mix-bound-same"]["bound_product"]["image_type"] == "aplus"
        assert by_id["task-mix-running"]["status"] == "failed"

        # 已绑定任务保留原绑定：产品2 仍有 bound-other；产品1 同时有未绑定任务新绑的图
        bd1 = client.get(f"/api/products/{pid1}/bound-images", headers=auth_headers).json()["data"]
        bd2 = client.get(f"/api/products/{pid2}/bound-images", headers=auth_headers).json()["data"]
        assert sorted(i["url"] for i in bd1["listing"]) == ["https://tos.test/key-mix-u1.png"]
        assert sorted(i["url"] for i in bd1["aplus"]) == sorted([
            "https://tos.test/key-mix-a1.png", "https://tos.test/key-mix-s1.png",
        ])
        assert [i["url"] for i in bd2["listing"]] == ["https://tos.test/key-mix-o1.png"]

        # rebind：已绑定任务也换绑到所选产品（产品1），原产品2 清空
        resp = client.post("/api/ai-studio/tasks/batch-bind-product", json={
            "task_client_ids": ["task-mix-unbound", "task-mix-bound-other", "task-mix-bound-same"],
            "product_id": pid1, "bound_mode": "rebind",
        }, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["mode"] == "rebind"
        assert data["success"] == 3 and data["skipped"] == 0 and data["failed"] == 0
        by_id = {it["task_id"]: it for it in data["items"]}
        assert all(it["ok"] and it["status"] == "rebound" for it in data["items"])
        assert by_id["task-mix-unbound"]["from_product"]["id"] == pid1
        assert by_id["task-mix-bound-other"]["from_product"]["id"] == pid2
        assert by_id["task-mix-bound-other"]["from_product"]["name"] == "目标产品二"
        assert by_id["task-mix-bound-same"]["from_product"]["id"] == pid1
        bd1 = client.get(f"/api/products/{pid1}/bound-images", headers=auth_headers).json()["data"]
        bd2 = client.get(f"/api/products/{pid2}/bound-images", headers=auth_headers).json()["data"]
        assert bd2["total"] == 0
        assert sorted(i["url"] for i in bd1["listing"]) == sorted([
            "https://tos.test/key-mix-o1.png", "https://tos.test/key-mix-u1.png",
        ])
        assert sorted(i["url"] for i in bd1["aplus"]) == sorted([
            "https://tos.test/key-mix-a1.png", "https://tos.test/key-mix-s1.png",
        ])

        # 非法 bound_mode → 400
        resp = client.post("/api/ai-studio/tasks/batch-bind-product", json={
            "task_client_ids": ["task-mix-unbound"], "product_id": pid1, "bound_mode": "keep",
        }, headers=auth_headers)
        assert resp.status_code == 400
        assert "skip / rebind" in resp.json()["detail"]

    def test_batch_bind_skip_does_not_leak_invisible_task(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """批量绑定 skip：同租户他人任务不可见，不得返回其绑定产品信息；仅绑定本人任务"""
        tid = seed_catalog["tenant_id"]
        pid = seed_catalog["product_id"]
        other_user_id = test_user.id + 999
        self._seed_task(db_session, tid, test_user.id, "task-leak-self", ["key-leak-self"])
        self._seed_task(db_session, tid, other_user_id, "task-leak-other", ["key-leak-other"],
                        workflow="amazon-aplus", slot="A+L02")
        db_session.add(ProductBoundImage(
            tenant_id=tid, product_id=pid, image_type="aplus",
            url="https://tos.test/key-leak-other.png",
            task_client_id="task-leak-other", bound_by=other_user_id,
        ))
        db_session.commit()

        resp = client.post("/api/ai-studio/tasks/batch-bind-product", json={
            "task_client_ids": ["task-leak-self", "task-leak-other"],
            "product_id": pid, "bound_mode": "skip",
        }, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["success"] == 1 and data["failed"] == 1 and data["skipped"] == 0
        by_id = {it["task_id"]: it for it in data["items"]}
        assert by_id["task-leak-self"]["status"] == "bound"
        assert by_id["task-leak-other"]["status"] == "failed"
        assert "无权" in by_id["task-leak-other"]["error"] or "不存在" in by_id["task-leak-other"]["error"]
        assert "bound_product" not in by_id["task-leak-other"]

        # 他人的绑定记录保持不变
        other_rows = db_session.query(ProductBoundImage).filter(
            ProductBoundImage.task_client_id == "task-leak-other",
            ProductBoundImage.deleted_at.is_(None),
        ).all()
        assert len(other_rows) == 1

    def test_batch_unbind_tasks(self, client, db_session, test_user, auth_headers, seed_catalog):
        """多选已绑定任务批量解除绑定：已绑定任务全部解绑，未绑定任务不影响；空选择 400"""
        tid = seed_catalog["tenant_id"]
        pid = seed_catalog["product_id"]
        self._seed_task(db_session, tid, test_user.id, "task-unbind-l1", ["key-unbind-l1"])
        self._seed_task(db_session, tid, test_user.id, "task-unbind-a1", ["key-unbind-a1", "key-unbind-a2"],
                        workflow="amazon-aplus", slot="A+L02")
        self._seed_task(db_session, tid, test_user.id, "task-unbind-free", ["key-unbind-f1"])
        db_session.commit()

        # 先绑定前两个任务（listing 1 张 / aplus 2 张），第三个保持未绑定
        for task_id in ("task-unbind-l1", "task-unbind-a1"):
            resp = client.post(f"/api/ai-studio/tasks/{task_id}/bind-product",
                               json={"product_id": pid}, headers=auth_headers)
            assert resp.status_code == 200, resp.text
        bd = client.get(f"/api/products/{pid}/bound-images", headers=auth_headers).json()["data"]
        assert len(bd["listing"]) == 1 and len(bd["aplus"]) == 2

        # 空选择 400
        resp = client.post("/api/ai-studio/tasks/batch-unbind-product",
                           json={"task_client_ids": []}, headers=auth_headers)
        assert resp.status_code == 400

        # 批量解除：两条已绑定任务解除（3 张图），未绑定任务无绑定也成功处理
        resp = client.post("/api/ai-studio/tasks/batch-unbind-product",
                           json={"task_client_ids": ["task-unbind-l1", "task-unbind-a1", "task-unbind-free"]},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["total"] == 3 and data["success"] == 3 and data["failed"] == 0
        assert data["unbound"] == 3
        by_id = {it["task_id"]: it for it in data["items"]}
        assert by_id["task-unbind-l1"]["unbound"] == 1
        assert by_id["task-unbind-a1"]["unbound"] == 2
        assert by_id["task-unbind-free"]["unbound"] == 0

        # 任务回到未绑定，产品图片资产清空
        items = {it["id"]: it for it in self._list_tasks(client, auth_headers)["items"]}
        assert items["task-unbind-l1"]["boundProduct"] is None
        assert items["task-unbind-a1"]["boundProduct"] is None
        assert items["task-unbind-free"]["boundProduct"] is None
        bd = client.get(f"/api/products/{pid}/bound-images", headers=auth_headers).json()["data"]
        assert bd["total"] == 0

        # 含不存在任务：逐条返回失败不影响其余
        resp = client.post("/api/ai-studio/tasks/task-unbind-free/bind-product",
                           json={"product_id": pid}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        resp = client.post("/api/ai-studio/tasks/batch-unbind-product",
                           json={"task_client_ids": ["task-unbind-free", "task-does-not-exist"]},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["success"] == 1 and data["failed"] == 1 and data["unbound"] == 1
        by_id = {it["task_id"]: it for it in data["items"]}
        assert by_id["task-unbind-free"]["ok"] is True
        assert by_id["task-does-not-exist"]["ok"] is False
        assert "不存在" in by_id["task-does-not-exist"]["error"]

        # 首条任务不存在/不可见：与批量绑定一致直接 404
        resp = client.post("/api/ai-studio/tasks/batch-unbind-product",
                           json={"task_client_ids": ["task-nope-first", "task-unbind-free"]},
                           headers=auth_headers)
        assert resp.status_code == 404

    def test_task_facets_product_names_and_bound_counts(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """facets：产品名称候选来自全量任务；已绑定/未绑定统计与筛选口径一致"""
        tid = seed_catalog["tenant_id"]
        pid = seed_catalog["product_id"]
        self._seed_task(db_session, tid, test_user.id, "task-facet-1", ["key-facet-1"], product_name="产品甲")
        self._seed_task(db_session, tid, test_user.id, "task-facet-2", ["key-facet-2"], product_name="产品甲")
        self._seed_task(db_session, tid, test_user.id, "task-facet-3", ["key-facet-3"],
                        workflow="amazon-aplus", slot="A+L02", product_name="产品乙")

        # 绑定 task-facet-1 → 已绑定 1 / 未绑定 2；产品候选按名称分组计数
        resp = client.post("/api/ai-studio/tasks/task-facet-1/bind-product",
                           json={"product_id": pid}, headers=auth_headers)
        assert resp.status_code == 200, resp.text

        resp = client.get("/api/ai-studio/tasks/facets", params={"scope": "mine"}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        f = resp.json()
        names = {it["value"]: it["count"] for it in f["product_names"]}
        assert names == {"产品甲": 2, "产品乙": 1}
        assert f["product_titles"] == f["product_names"]
        assert f["uncategorized_count"] == 0
        assert f["bound"] == {"true": 1, "false": 2}
        assert f["total"] == 3

        # 列表「已绑定产品 / 未绑定产品」与产品名称筛选口径一致
        bound_ids = [it["id"] for it in self._list_tasks(client, auth_headers, bound="true")["items"]]
        unbound_ids = [it["id"] for it in self._list_tasks(client, auth_headers, bound="false")["items"]]
        assert bound_ids == ["task-facet-1"]
        assert set(unbound_ids) == {"task-facet-2", "task-facet-3"}
        by_name = [it["id"] for it in self._list_tasks(client, auth_headers, product_name="产品乙")["items"]]
        assert by_name == ["task-facet-3"]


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

    def _seed_ibt_request(self, db_session: Session, tenant_id: int, product_id: int) -> int:
        db_session.execute(text("""
            INSERT INTO media_requests
                (tenant_id, no, seq, product_id, demand_type, description, stage,
                 image_business_type, image_workflow_version, created_at, updated_at)
            VALUES (:tid, 2, '2', :pid, 'Listing 图片', '自动归集测试', '已生成',
                    'listing', 'v1', NOW(), NOW())
        """), {"tid": tenant_id, "pid": product_id})
        db_session.commit()
        return int(db_session.execute(text(
            "SELECT id FROM media_requests WHERE tenant_id=:tid AND seq='2'"
        ), {"tid": tenant_id}).scalar())

    def test_done_task_auto_collects_outputs(self, db_session, test_user, seed_catalog):
        """任务 done 且关联单据 → 服务端自动把输出资产归集到 media_request_assets"""
        from services import ai_studio_service
        tid = seed_catalog["tenant_id"]
        rid = self._seed_ibt_request(db_session, tid, seed_catalog["product_id"])
        # 预置输出资产行（前端上传/生成后 putImage 产生）
        db_session.add(AIStudioAsset(
            tenant_id=tid, user_id=test_user.id, client_key="key-auto-out",
            url="https://tos.test/key-auto-out.png", source="generated",
            width=2048, height=2048, mime="image/png",
        ))
        db_session.commit()
        task = self._base_task()
        task["id"] = "wb-auto-1"
        task["status"] = "done"
        task["outputImages"] = ["key-auto-out"]
        task["category"]["amazonSlot"] = "MAIN"
        task["category"]["mediaRequestId"] = rid
        ai_studio_service.upsert_tasks(db_session, test_user, [task])
        rows = _asset_rows(db_session, tid)
        assert len(rows) == 1
        assert rows[0]["source_type"] == "generated"
        assert rows[0]["source_slot"] == "MAIN"
        assert rows[0]["version_no"] == 1
        # 重复 putTask（前端刷新重传）幂等不重复归集
        ai_studio_service.upsert_tasks(db_session, test_user, [task])
        assert len(_asset_rows(db_session, tid)) == 1

    def test_edit_task_auto_collects_as_edited_version(self, db_session, test_user, seed_catalog):
        """编辑链路任务 done → source_type=edited，挂父资产版本递增"""
        from services import ai_studio_service
        tid = seed_catalog["tenant_id"]
        rid = self._seed_ibt_request(db_session, tid, seed_catalog["product_id"])
        src = AIStudioAsset(
            tenant_id=tid, user_id=test_user.id, client_key="key-edit-src",
            url="https://tos.test/src.png", source="generated",
            width=2048, height=2048, mime="image/png",
        )
        out = AIStudioAsset(
            tenant_id=tid, user_id=test_user.id, client_key="key-edit-out",
            url="https://tos.test/out.png", source="generated",
            width=2048, height=2048, mime="image/png",
        )
        db_session.add_all([src, out])
        db_session.commit()
        # 先归集源资产生成版本（v1）
        base = self._base_task()
        base["id"] = "wb-auto-src"
        base["status"] = "done"
        base["outputImages"] = ["key-edit-src"]
        base["category"]["amazonSlot"] = "PT01"
        base["category"]["mediaRequestId"] = rid
        ai_studio_service.upsert_tasks(db_session, test_user, [base])
        # 再提交编辑任务（sourceImageId 指向源资产）
        edit = self._base_task()
        edit["id"] = "wb-auto-edit"
        edit["status"] = "done"
        edit["outputImages"] = ["key-edit-out"]
        edit["category"]["workflow"] = "seedream-edit"
        edit["category"]["amazonSlot"] = "PT01"
        edit["category"]["mediaRequestId"] = rid
        edit["imageEditContext"] = {"sourceImageId": "key-edit-src"}
        ai_studio_service.upsert_tasks(db_session, test_user, [edit])
        rows = _asset_rows(db_session, tid)
        assert len(rows) == 2
        edited = next(r for r in rows if r["asset_client_key"] == "key-edit-out")
        assert edited["source_type"] == "edited"
        assert edited["version_no"] == 2
        assert edited["parent_asset_id"] == next(
            r["id"] for r in rows if r["asset_client_key"] == "key-edit-src")

    def test_task_detail_endpoint_for_reuse(self, client, db_session, test_user, auth_headers, seed_catalog):
        """GET /api/ai-studio/tasks/{client_id}：返回 payload 原文与输入/输出资产元信息（复用配置用）"""
        from services import ai_studio_service
        tid = seed_catalog["tenant_id"]
        rid = self._seed_ibt_request(db_session, tid, seed_catalog["product_id"])
        db_session.add(AIStudioAsset(
            tenant_id=tid, user_id=test_user.id, client_key="key-detail-in",
            url="https://tos.test/in.png", source="upload",
            width=1024, height=1024, mime="image/png",
        ))
        db_session.commit()
        task = self._base_task()
        task["id"] = "wb-detail-1"
        task["inputImageIds"] = ["key-detail-in"]
        task["category"]["mediaRequestId"] = rid
        ai_studio_service.upsert_tasks(db_session, test_user, [task])
        resp = client.get("/api/ai-studio/tasks/wb-detail-1", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["id"] == "wb-detail-1"
        assert data["prompt"] == "test prompt"
        assert len(data["input_assets"]) == 1
        assert data["input_assets"][0]["url"] == "https://tos.test/in.png"
        assert int(data["media_request_id"]) == int(rid)
        # 不存在的任务 → 404
        resp = client.get("/api/ai-studio/tasks/wb-no-such", headers=auth_headers)
        assert resp.status_code == 404


class TestConfirmImageBusiness:
    """最终确认：图片业务线跳过自动绑定与高清"""

    def test_confirm_image_business_goes_to_upload_without_bind(self, client, db_session, test_user, auth_headers, seed_catalog):
        """工作台生成归集 → 选 MAIN/SIZE → gen-review 通过 → confirm 通过 → 待上传（不写产品图集、不进待高清）

        V1.1 P4 起 confirm 前强校验最终角色（§8.5），本用例走真实链路：
        complete 回调归集资产（替代旧版手动 UPDATE stage='已生成'）+ 最终角色选择。
        """
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog)
        # 生成在 Image Studio 工作台完成：complete 回调归集资产并进入「已生成」
        _seed_workbench_output(db_session, tid, test_user.id, rid, "wb-c-main", "key-c-main", "MAIN")
        _seed_workbench_output(db_session, tid, test_user.id, rid, "wb-c-size", "key-c-size", "SIZE")
        _seed_workbench_output(db_session, tid, test_user.id, rid, "wb-c-pt1", "key-c-pt1", "PT01")
        _seed_workbench_output(db_session, tid, test_user.id, rid, "wb-c-pt2", "key-c-pt2", "PT02")
        _seed_workbench_output(db_session, tid, test_user.id, rid, "wb-c-pt3", "key-c-pt3", "PT03")
        _seed_workbench_output(db_session, tid, test_user.id, rid, "wb-c-pt4", "key-c-pt4", "PT04")
        _seed_workbench_output(db_session, tid, test_user.id, rid, "wb-c-pt5", "key-c-pt5", "PT05")
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete",
                                 "media_urls": ["https://tos.test/key-c-main.png"],
                                 "assets": [
                                     {"task_client_id": "wb-c-main", "asset_client_key": "key-c-main"},
                                     {"task_client_id": "wb-c-size", "asset_client_key": "key-c-size"},
                                     {"task_client_id": "wb-c-pt1", "asset_client_key": "key-c-pt1"},
                                     {"task_client_id": "wb-c-pt2", "asset_client_key": "key-c-pt2"},
                                     {"task_client_id": "wb-c-pt3", "asset_client_key": "key-c-pt3"},
                                     {"task_client_id": "wb-c-pt4", "asset_client_key": "key-c-pt4"},
                                     {"task_client_id": "wb-c-pt5", "asset_client_key": "key-c-pt5"},
                                 ]},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        def _aid(key: str) -> int:
            return int(db_session.execute(text(
                "SELECT id FROM ai_studio_assets WHERE tenant_id=:tid AND client_key=:k"
            ), {"tid": tid, "k": key}).scalar())
        aid_main = _aid("key-c-main")
        aid_size = _aid("key-c-size")
        # 最终角色选择（§8.3/8.5：confirm 前必须完成）+ 待上传池 ≥5 张
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_main},
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "SIZE", "asset_id": aid_size},
                           headers=auth_headers).status_code == 200
        for key in ("key-c-pt1", "key-c-pt2", "key-c-pt3", "key-c-pt4", "key-c-pt5"):
            assert client.post(f"/api/media-requests/{rid}/final-images",
                               json={"role_code": "UPLOAD", "asset_id": _aid(key)},
                               headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/gen-review", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _list_rows(db_session, tid) if r["id"] == rid)
        assert row["stage"] == "待确认"
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _list_rows(db_session, tid) if r["id"] == rid)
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

    def test_duplicate_start_same_user_idempotent_single_log(
            self, client, db_session, auth_headers, seed_catalog):
        """同一用户重复 start 幂等：只记 1 条「工作台开始生成」日志（修复点一次生成日志重复）"""
        rid = self._create_pending_request(client, auth_headers, seed_catalog)
        first = client.post(f"/api/media-requests/{rid}/workbench-callback",
                            json={"event": "start"}, headers=auth_headers)
        assert first.status_code == 200, first.text
        gen_time_1 = self._row(db_session, seed_catalog["tenant_id"], rid)["gen_time"]
        second = client.post(f"/api/media-requests/{rid}/workbench-callback",
                             json={"event": "start"}, headers=auth_headers)
        assert second.status_code == 200, second.text
        row = self._row(db_session, seed_catalog["tenant_id"], rid)
        assert row["gen_status"] == "生成中"
        assert row["gen_time"] == gen_time_1
        logs = db_session.execute(text("""
            SELECT id FROM media_request_logs
            WHERE tenant_id=:tid AND request_id=:rid AND action='工作台开始生成'
        """), {"tid": seed_catalog["tenant_id"], "rid": rid}).fetchall()
        assert len(logs) == 1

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


def _create_pending_image_request(client: TestClient, auth_headers: dict, seed_catalog: dict,
                                  business_type: str = "listing") -> int:
    """图片业务线建单并提交 → 待生成，返回单据 ID"""
    data = _create(client, auth_headers, seed_catalog["product_id"],
                   [{"pp_id": 1, "store_id": 1}], business_type=business_type,
                   description="图片业务线流转场景")
    rid = data["created_ids"][0]
    assert client.post(f"/api/media-requests/{rid}/submit", headers=auth_headers).status_code == 200
    return rid


def _seed_workbench_output(db_session: Session, tenant_id: int, user_id: int,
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


def _asset_rows(db_session: Session, tenant_id: int) -> list[dict]:
    rows = db_session.execute(text(
        "SELECT * FROM media_request_assets WHERE tenant_id=:tid ORDER BY id"
    ), {"tid": tenant_id}).mappings().fetchall()
    return [dict(r) for r in rows]


def _final_rows(db_session: Session, tenant_id: int, request_id: int | None = None) -> list[dict]:
    sql = "SELECT * FROM media_request_final_images WHERE tenant_id=:tid"
    params: dict = {"tid": tenant_id}
    if request_id is not None:
        sql += " AND request_id=:rid"
        params["rid"] = request_id
    rows = db_session.execute(text(sql + " ORDER BY id"), params).mappings().fetchall()
    return [dict(r) for r in rows]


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
    """提报单图片资产（V1.1 P3：complete 归集 / 列表 / 本地上传）；辅助函数用模块级 _create_pending_image_request / _seed_workbench_output / _asset_rows"""

    def test_complete_collects_assets_with_slot_and_idempotent(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """complete 带 assets：按任务 payload 解析槽位归集；同一回调重复项幂等只落一条"""
        rid = _create_pending_image_request(client, auth_headers, seed_catalog)
        _seed_workbench_output(db_session, seed_catalog["tenant_id"], test_user.id,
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
        rows = _asset_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 1
        assert rows[0]["request_id"] == rid
        assert rows[0]["source_type"] == "generated"
        assert rows[0]["source_slot"] == "MAIN"
        assert rows[0]["version_no"] == 1

    def test_complete_skips_tasks_not_linked_to_request(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """未关联本单的工作台任务 → 不归集（防串单）"""
        rid = _create_pending_image_request(client, auth_headers, seed_catalog)
        _seed_workbench_output(db_session, seed_catalog["tenant_id"], test_user.id,
                                    rid + 99999, "wb-x-1", "key-x", "MAIN")
        body = {"event": "complete", "media_urls": ["https://tos.test/key-x.png"],
                "assets": [{"task_client_id": "wb-x-1", "asset_client_key": "key-x"}]}
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback", json=body,
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert _asset_rows(db_session, seed_catalog["tenant_id"]) == []

    def test_asset_list_tenant_isolated_and_rejects_non_image_business(
            self, client, db_session, test_user, auth_headers, seed_catalog, test_tenant):
        """列表：同租户可见；跨租户 404；旧流程单据 400"""
        rid = _create_pending_image_request(client, auth_headers, seed_catalog)
        _seed_workbench_output(db_session, seed_catalog["tenant_id"], test_user.id,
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
        rid = _create_pending_image_request(client, auth_headers, seed_catalog)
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
        assert len(_asset_rows(db_session, seed_catalog["tenant_id"])) == 1

        # 替换：parent_asset_id 指向首行 → v2，旧记录保留
        resp = client.post(f"/api/media-requests/{rid}/assets/upload",
                           files={"file": ("img2.png", PNG_1PX + b"x", "image/png")},
                           data={"parent_asset_id": str(first["id"])},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        second = resp.json()["data"]
        assert second["version_no"] == 2
        assert second["parent_asset_id"] == first["id"]
        rows = _asset_rows(db_session, seed_catalog["tenant_id"])
        assert len(rows) == 2  # v1 未被覆盖

        # 非图片格式拒绝
        resp = client.post(f"/api/media-requests/{rid}/assets/upload",
                           files={"file": ("doc.txt", b"not an image", "text/plain")},
                           headers=auth_headers)
        assert resp.status_code == 400
        assert "PNG" in resp.json()["detail"]


class TestFinalImageConfirm:
    """最终图片角色确认（V1.1 P4：§8.3/8.4/8.5/8.6）"""

    def _setup_generated(self, client, db_session, test_user, auth_headers, seed_catalog,
                         business_type: str = "listing") -> int:
        """建单 → 工作台生成完毕（complete 归集资产）→ 已生成，返回单据 ID"""
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, business_type)
        uid = test_user.id
        tid = seed_catalog["tenant_id"]
        if business_type == "listing":
            # 7 张贴近真实生成（MAIN + 6 张附图）；UPLOAD 待上传池需从附图中选 ≥5 张
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-main", "key-main", "MAIN")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-size", "key-size", "SIZE")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-pt1", "key-pt1", "PT01")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-pt2", "key-pt2", "PT02")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-pt3", "key-pt3", "PT03")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-pt4", "key-pt4", "PT04")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-pt5", "key-pt5", "PT05")
            assets = [
                {"task_client_id": "wb-f-main", "asset_client_key": "key-main"},
                {"task_client_id": "wb-f-size", "asset_client_key": "key-size"},
                {"task_client_id": "wb-f-pt1", "asset_client_key": "key-pt1"},
                {"task_client_id": "wb-f-pt2", "asset_client_key": "key-pt2"},
                {"task_client_id": "wb-f-pt3", "asset_client_key": "key-pt3"},
                {"task_client_id": "wb-f-pt4", "asset_client_key": "key-pt4"},
                {"task_client_id": "wb-f-pt5", "asset_client_key": "key-pt5"},
            ]
        else:
            # 普通 A+：BANNER（品牌横幅）+ 4 张 A+ 模块图（A1..A4）；待上传池需从模块图中选 ≥4 张
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-banner", "key-banner", "BANNER")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-mod1", "key-mod1", "A1")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-mod2", "key-mod2", "A2")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-mod3", "key-mod3", "A3")
            _seed_workbench_output(db_session, tid, uid, rid, "wb-f-mod4", "key-mod4", "A4")
            assets = [
                {"task_client_id": "wb-f-banner", "asset_client_key": "key-banner"},
                {"task_client_id": "wb-f-mod1", "asset_client_key": "key-mod1"},
                {"task_client_id": "wb-f-mod2", "asset_client_key": "key-mod2"},
                {"task_client_id": "wb-f-mod3", "asset_client_key": "key-mod3"},
                {"task_client_id": "wb-f-mod4", "asset_client_key": "key-mod4"},
            ]
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete",
                                 "media_urls": ["https://tos.test/key-main.png"],
                                 "assets": assets},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        return rid

    def _asset_id_by_key(self, db_session: Session, tenant_id: int, client_key: str) -> int:
        return int(db_session.execute(text(
            "SELECT id FROM ai_studio_assets WHERE tenant_id=:tid AND client_key=:k"
        ), {"tid": tenant_id, "k": client_key}).scalar())

    def test_save_main_size_then_confirm_passes_to_upload(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """Listing：选 MAIN+SIZE+待上传池(≥5) → 审核通过 → confirm → 待上传（不写产品图集）"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog)
        aid_main = self._asset_id_by_key(db_session, tid, "key-main")
        aid_size = self._asset_id_by_key(db_session, tid, "key-size")
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_main}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "SIZE", "asset_id": aid_size}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        # 待上传池（V1.1 补充）：从附图资产中标记 5 张，主图+尺寸图+待上传合计 7 张
        for key in ("key-pt1", "key-pt2", "key-pt3", "key-pt4", "key-pt5"):
            aid = self._asset_id_by_key(db_session, tid, key)
            resp = client.post(f"/api/media-requests/{rid}/final-images",
                               json={"role_code": "UPLOAD", "asset_id": aid}, headers=auth_headers)
            assert resp.status_code == 200, resp.text
            assert resp.json()["data"]["action"] == "added"
        rows = _final_rows(db_session, tid, rid)
        assert len([r for r in rows if r["role_code"] == "UPLOAD" and r["is_current"] == 1]) == 5
        # 审核通过 → 待确认 → confirm
        assert client.post(f"/api/media-requests/{rid}/gen-review", json={"passed": True},
                           headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _list_rows(db_session, tid) if r["id"] == rid)
        assert row["stage"] == "待上传"
        assert row["bind_status"] is None  # 不自动写产品图集

    def test_confirm_requires_upload_pool_of_five(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """MAIN/SIZE 已选但待上传池不足 5 张时 confirm 被拒；补足后通过"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog)
        aid_main = self._asset_id_by_key(db_session, tid, "key-main")
        aid_size = self._asset_id_by_key(db_session, tid, "key-size")
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_main},
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "SIZE", "asset_id": aid_size},
                           headers=auth_headers).status_code == 200
        for key in ("key-pt1", "key-pt2", "key-pt3"):
            aid = self._asset_id_by_key(db_session, tid, key)
            assert client.post(f"/api/media-requests/{rid}/final-images",
                               json={"role_code": "UPLOAD", "asset_id": aid},
                               headers=auth_headers).status_code == 200
        assert client.post(f"/api/media-requests/{rid}/gen-review", json={"passed": True},
                           headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 400
        assert "待上传" in resp.json()["detail"]
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "待确认"
        # 补足 5 张（pt4/pt5 两张新增；pt1 已在池中再选会移出）→ 通过
        for key in ("key-pt4", "key-pt5"):
            aid = self._asset_id_by_key(db_session, tid, key)
            resp = client.post(f"/api/media-requests/{rid}/final-images",
                               json={"role_code": "UPLOAD", "asset_id": aid}, headers=auth_headers)
            assert resp.status_code == 200, resp.text
            assert resp.json()["data"]["action"] == "added"
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "待上传"

    def test_upload_pool_toggle_and_duplicate_guard(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """UPLOAD toggle：同图再选=移出；与 MAIN 重复被拒；不同图追加多行 current"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog)
        aid_main = self._asset_id_by_key(db_session, tid, "key-main")
        aid_pt1 = self._asset_id_by_key(db_session, tid, "key-pt1")
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_main},
                           headers=auth_headers).status_code == 200
        # 已被 MAIN 占用的图不能进待上传池
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_main}, headers=auth_headers)
        assert resp.status_code == 400
        assert "不能承担多个角色" in resp.json()["detail"]
        # toggle：加入 → 移出 → 再加入
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_pt1}, headers=auth_headers)
        assert resp.status_code == 200 and resp.json()["data"]["action"] == "added"
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_pt1}, headers=auth_headers)
        assert resp.status_code == 200 and resp.json()["data"]["action"] == "removed"
        rows = [r for r in _final_rows(db_session, tid, rid)
                if r["role_code"] == "UPLOAD" and r["is_current"] == 1]
        assert len(rows) == 0
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_pt1}, headers=auth_headers)
        assert resp.status_code == 200 and resp.json()["data"]["action"] == "added"
        # 不同图追加：多行同时 is_current=1（不替换）
        aid_pt2 = self._asset_id_by_key(db_session, tid, "key-pt2")
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_pt2},
                           headers=auth_headers).status_code == 200
        rows = [r for r in _final_rows(db_session, tid, rid)
                if r["role_code"] == "UPLOAD" and r["is_current"] == 1]
        assert {r["asset_id"] for r in rows} == {aid_pt1, aid_pt2}

    def test_confirm_without_roles_rejected(self, client, db_session, test_user, auth_headers, seed_catalog):
        """缺 MAIN / 缺 SIZE 时 confirm 被拒，不流转"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog)
        assert client.post(f"/api/media-requests/{rid}/gen-review", json={"passed": True},
                           headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 400
        assert "MAIN" in resp.json()["detail"]
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "待确认"
        # 只选 MAIN 仍缺 SIZE
        aid_main = self._asset_id_by_key(db_session, tid, "key-main")
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_main},
                           headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 400
        assert "SIZE" in resp.json()["detail"]

    def test_size_same_asset_as_main_rejected(self, client, db_session, test_user, auth_headers, seed_catalog):
        """MAIN 与 SIZE 不能是同一张图片（保存时即校验）"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog)
        aid_main = self._asset_id_by_key(db_session, tid, "key-main")
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_main},
                           headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "SIZE", "asset_id": aid_main}, headers=auth_headers)
        assert resp.status_code == 400
        assert "不能承担多个角色" in resp.json()["detail"]

    def test_replace_role_keeps_history(self, client, db_session, test_user, auth_headers, seed_catalog):
        """更换 MAIN：旧记录 is_current=0 保留，新记录 current；被拒绝图片不被删除"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog)
        aid_main = self._asset_id_by_key(db_session, tid, "key-main")
        aid_pt1 = self._asset_id_by_key(db_session, tid, "key-pt1")
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_main},
                           headers=auth_headers).status_code == 200
        # 从 PT01 附图更换 MAIN
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_pt1},
                           headers=auth_headers).status_code == 200
        rows = _final_rows(db_session, tid, rid)
        mains = [r for r in rows if r["role_code"] == "MAIN"]
        assert len(mains) == 2  # 历史保留
        current = [r for r in mains if r["is_current"] == 1]
        assert len(current) == 1 and current[0]["asset_id"] == aid_pt1
        # 被替换的旧图（原 MAIN 生成图）资产仍在，未被删除
        assert any(r["asset_id"] == aid_main for r in _asset_rows(db_session, tid))

    def test_cross_request_asset_rejected(self, client, db_session, test_user, auth_headers, seed_catalog):
        """其他单据的资产不能选进当前单据"""
        tid = seed_catalog["tenant_id"]
        rid_a = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog)
        # 另一张单据的资产
        rid_b = _create_pending_image_request(client, auth_headers, seed_catalog)
        _seed_workbench_output(db_session, tid, test_user.id, rid_b, "wb-f-other", "key-other", "MAIN")
        aid_other = self._asset_id_by_key(db_session, tid, "key-other")
        resp = client.post(f"/api/media-requests/{rid_a}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_other}, headers=auth_headers)
        assert resp.status_code == 400
        assert "不属于当前提报单" in resp.json()["detail"]

    def test_aplus_requires_brand_banner_and_whitelist(self, client, db_session, test_user, auth_headers, seed_catalog):
        """A+：confirm 缺 BRAND_BANNER 被拒；MAIN 不在 A+ 角色白名单；
        选 BRAND_BANNER 后仍须待上传池 ≥4 张（合计≥5）才可通过"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog,
                                    business_type="aplus_standard")
        assert client.post(f"/api/media-requests/{rid}/gen-review", json={"passed": True},
                           headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 400
        assert "BRAND_BANNER" in resp.json()["detail"]
        aid_banner = self._asset_id_by_key(db_session, tid, "key-banner")
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_banner}, headers=auth_headers)
        assert resp.status_code == 400
        assert "角色仅支持" in resp.json()["detail"]
        # 选上 BRAND_BANNER 后 confirm 仍被拒：待上传 A+ 图片不足 4 张
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "BRAND_BANNER", "asset_id": aid_banner},
                           headers=auth_headers).status_code == 200
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 400
        assert "待上传 A+ 图片" in resp.json()["detail"]
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "待确认"
        # 从 A+ 模块图中选 4 张为待上传 → confirm 通过 → 待上传
        for key in ("key-mod1", "key-mod2", "key-mod3", "key-mod4"):
            aid = self._asset_id_by_key(db_session, tid, key)
            resp = client.post(f"/api/media-requests/{rid}/final-images",
                               json={"role_code": "UPLOAD", "asset_id": aid}, headers=auth_headers)
            assert resp.status_code == 200, resp.text
            assert resp.json()["data"]["action"] == "added"
        rows = [r for r in _final_rows(db_session, tid, rid)
                if r["role_code"] == "UPLOAD" and r["is_current"] == 1]
        assert len(rows) == 4
        resp = client.post(f"/api/media-requests/{rid}/confirm", json={"passed": True},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "待上传"

    def test_aplus_upload_pool_toggle_and_exclusive_with_banner(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """A+ 待上传池：toggle 同图再选=移出；被 BRAND_BANNER 占用的图不能进池"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog,
                                    business_type="aplus_standard")
        aid_banner = self._asset_id_by_key(db_session, tid, "key-banner")
        aid_mod1 = self._asset_id_by_key(db_session, tid, "key-mod1")
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "BRAND_BANNER", "asset_id": aid_banner},
                           headers=auth_headers).status_code == 200
        # 品牌横幅不能同时进待上传池
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_banner}, headers=auth_headers)
        assert resp.status_code == 400
        assert "不能承担多个角色" in resp.json()["detail"]
        # 模块图加入 → 移出 → 再加入
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_mod1}, headers=auth_headers)
        assert resp.status_code == 200 and resp.json()["data"]["action"] == "added"
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_mod1}, headers=auth_headers)
        assert resp.status_code == 200 and resp.json()["data"]["action"] == "removed"
        rows = [r for r in _final_rows(db_session, tid, rid)
                if r["role_code"] == "UPLOAD" and r["is_current"] == 1]
        assert len(rows) == 0
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": aid_mod1}, headers=auth_headers)
        assert resp.status_code == 200 and resp.json()["data"]["action"] == "added"
        # 待上传池中的图也不能再被选为 BRAND_BANNER
        resp = client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "BRAND_BANNER", "asset_id": aid_mod1}, headers=auth_headers)
        assert resp.status_code == 400
        assert "不能承担多个角色" in resp.json()["detail"]

    def test_final_images_list_tenant_isolated(self, client, db_session, test_user, auth_headers,
                                               seed_catalog, test_tenant):
        """选择历史查询：同租户可见；跨租户 404（READ_PERM 指向他租户用户）"""
        tid = seed_catalog["tenant_id"]
        rid = self._setup_generated(client, db_session, test_user, auth_headers, seed_catalog)
        aid_main = self._asset_id_by_key(db_session, tid, "key-main")
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "MAIN", "asset_id": aid_main},
                           headers=auth_headers).status_code == 200
        resp = client.get(f"/api/media-requests/{rid}/final-images", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert len(items) == 1 and items[0]["is_current"] is True

        other_tenant = Tenant(name="最终确认隔离租户", code="test-final-isolated")
        db_session.add(other_tenant)
        db_session.commit()
        db_session.refresh(other_tenant)
        other_user = User(
            tenant_id=other_tenant.id,
            username="final_other_tenant_user",
            email="final_other_tenant_user@example.com",
            password_hash=get_password_hash("password"),
            nickname="他租户用户",
            role_id=None,
            status="active",
        )
        db_session.add(other_user)
        db_session.commit()
        from routers.media_requests import READ_PERM as _READ
        app.dependency_overrides[_READ] = lambda: other_user
        try:
            resp_b = client.get(f"/api/media-requests/{rid}/final-images", headers=auth_headers)
            assert resp_b.status_code == 404
        finally:
            app.dependency_overrides[_READ] = lambda: test_user


def _seed_request_asset_row(db_session: Session, tenant_id: int, user_id: int,
                            request_id: int, asset_key: str, slot: str | None):
    """直接插入一条已归集到单据的可用图片资产（构造待生成阶段已有资产的场景）"""
    db_session.add(AIStudioAsset(
        tenant_id=tenant_id, user_id=user_id, client_key=asset_key,
        url=f"https://tos.test/{asset_key}.png", source="generated",
        width=2048, height=2048, mime="image/png",
    ))
    db_session.commit()
    aid = db_session.execute(text(
        "SELECT id FROM ai_studio_assets WHERE tenant_id=:tid AND client_key=:k"
    ), {"tid": tenant_id, "k": asset_key}).scalar()
    db_session.execute(text("""
        INSERT INTO media_request_assets
            (tenant_id, request_id, asset_id, asset_client_key, source_type, source_slot, version_no, created_by)
        VALUES (:tid, :rid, :aid, :key, 'uploaded', :slot, 1, :uid)
    """), {"tid": tenant_id, "rid": request_id, "aid": int(aid), "key": asset_key,
           "slot": slot, "uid": user_id})
    db_session.commit()


class TestSkipGenerateAndReject:
    """待生成已有图片资产跳过生成（直接进入成片审核）+ 待确认驳回退回已生成"""

    def test_listing_skip_generate_with_assets_enters_generated(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """Listing：待生成有 Listing 图资产 → 列表/详情 has_image_assets=true → 跳过生成 → 已生成"""
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        _seed_request_asset_row(db_session, tid, test_user.id, rid, "key-skip-l1", "PT01")
        # 列表字段（待生成行）
        resp = client.get("/api/media-requests?stage=待生成", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(i for i in resp.json()["data"]["items"] if i["id"] == rid)
        assert row.get("has_image_assets") is True
        # 详情字段
        detail = client.get(f"/api/media-requests/{rid}", headers=auth_headers).json()["data"]
        assert detail.get("has_image_assets") is True
        # 跳过生成 → 已生成（进入下一审批：成片审核）
        resp = client.post(f"/api/media-requests/{rid}/skip-generate", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert "已生成" in resp.json()["message"]
        row = next(r for r in _list_rows(db_session, tid) if r["id"] == rid)
        assert row["stage"] == "已生成"
        # 跳过生成同样补齐生成时间与成片地址：生成时间列与成片预览不受影响
        assert row["gen_time"] is not None
        assert row["media_url"] == "https://tos.test/key-skip-l1.png"
        assert json.loads(row["media_urls"]) == ["https://tos.test/key-skip-l1.png"]
        # 列表详情返回 media_urls 供成片缩略图条渲染
        detail = client.get(f"/api/media-requests/{rid}", headers=auth_headers).json()["data"]
        assert detail["media_urls"] == ["https://tos.test/key-skip-l1.png"]

    def test_skip_generate_without_assets_rejected(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """Listing：无可用资产 → 跳过生成被拒（提示 Listing 图资产），单据留在待生成"""
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        resp = client.post(f"/api/media-requests/{rid}/skip-generate", headers=auth_headers)
        assert resp.status_code == 400
        assert "Listing 图资产" in resp.json()["detail"]
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "待生成"
        # 列表 has_image_assets=false
        row = next(i for i in client.get("/api/media-requests?stage=待生成", headers=auth_headers)
                   .json()["data"]["items"] if i["id"] == rid)
        assert row.get("has_image_assets") is False

    def test_aplus_skip_generate_requires_aplus_assets(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """普通 A+：只认 A+ 图片资产（A+ 槽位）；Listing 槽位资产不算，补 A+ 资产后可跳过"""
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "aplus_standard")
        resp = client.post(f"/api/media-requests/{rid}/skip-generate", headers=auth_headers)
        assert resp.status_code == 400
        assert "A+ 图片资产" in resp.json()["detail"]
        # Listing 槽位资产不算 A+ 图片资产
        _seed_request_asset_row(db_session, tid, test_user.id, rid, "key-skip-a-main", "MAIN")
        resp = client.post(f"/api/media-requests/{rid}/skip-generate", headers=auth_headers)
        assert resp.status_code == 400
        # A+ 槽位资产（A+ 前缀）满足条件
        _seed_request_asset_row(db_session, tid, test_user.id, rid, "key-skip-a-l1", "A+L1")
        resp = client.post(f"/api/media-requests/{rid}/skip-generate", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "已生成"

    def test_listing_skip_ignores_aplus_slot_assets(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """Listing：A+ 槽位资产不算 Listing 图资产；本地上传（空槽位）算"""
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        _seed_request_asset_row(db_session, tid, test_user.id, rid, "key-skip-l-a1", "A+L1")
        resp = client.post(f"/api/media-requests/{rid}/skip-generate", headers=auth_headers)
        assert resp.status_code == 400
        _seed_request_asset_row(db_session, tid, test_user.id, rid, "key-skip-l-upload", None)
        resp = client.post(f"/api/media-requests/{rid}/skip-generate", headers=auth_headers)
        assert resp.status_code == 200, resp.text

    def test_old_flow_skip_rejected(self, client, db_session, auth_headers, seed_catalog):
        """旧流程（非新版图片业务线）不支持跳过生成"""
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], business_type=None, description="旧流程")
        rid = data["created_ids"][0]
        resp = client.post(f"/api/media-requests/{rid}/skip-generate", headers=auth_headers)
        assert resp.status_code == 400
        assert "仅新版图片业务线" in resp.json()["detail"]

    def test_image_business_confirm_reject_returns_to_generated(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """图片业务线：待确认不通过 → 退回「已生成」重新审核（不是待生成）"""
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        db_session.execute(text(
            "UPDATE media_requests SET stage='待确认' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid})
        db_session.commit()
        resp = client.post(f"/api/media-requests/{rid}/confirm",
                           json={"passed": False, "reason": "画面需重审"}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert "已生成" in resp.json()["message"]
        row = next(r for r in _list_rows(db_session, tid) if r["id"] == rid)
        assert row["stage"] == "已生成"

    def test_old_flow_confirm_reject_returns_to_pending_generate(
            self, client, db_session, auth_headers, seed_catalog):
        """旧流程：待确认不通过仍退回「待生成」（原行为不变）"""
        tid = seed_catalog["tenant_id"]
        data = _create(client, auth_headers, seed_catalog["product_id"],
                       [{"pp_id": 1, "store_id": 1}], business_type=None, description="旧流程驳回")
        rid = data["created_ids"][0]
        db_session.execute(text(
            "UPDATE media_requests SET stage='待确认' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid})
        db_session.commit()
        resp = client.post(f"/api/media-requests/{rid}/confirm",
                           json={"passed": False, "reason": "不通过"}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["stage"] == "待生成"


class TestRemoveUploadedAsset:
    """从单据资产中移除本地上传图片（V1.1 补充）"""

    def test_remove_uploaded_asset_and_clears_final_selection(
            self, client, db_session, test_user, auth_headers, seed_catalog, patched_tos):
        """移除本地上传资产：归集行删除 + 该资产在本单据的待上传/最终角色当前选择被取消"""
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog)
        resp = client.post(f"/api/media-requests/{rid}/assets/upload",
                           files={"file": ("img.png", PNG_1PX, "image/png")}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row_id = resp.json()["data"]["id"]
        asset_id = resp.json()["data"]["asset_id"]
        # 进入「已生成」阶段后才能选最终角色/待上传池，且该阶段仍允许移除
        db_session.execute(text(
            "UPDATE media_requests SET stage='已生成' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid})
        db_session.commit()
        # 选进待上传池
        assert client.post(f"/api/media-requests/{rid}/final-images",
                           json={"role_code": "UPLOAD", "asset_id": asset_id},
                           headers=auth_headers).status_code == 200
        resp = client.delete(f"/api/media-requests/{rid}/assets/{row_id}", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert not any(r["id"] == row_id for r in _asset_rows(db_session, tid))
        current = [r for r in _final_rows(db_session, tid, rid) if r["is_current"] == 1]
        assert not any(r["asset_id"] == asset_id for r in current)

    def test_remove_generated_asset_rejected(
            self, client, db_session, test_user, auth_headers, seed_catalog):
        """生成归集的资产不可通过该接口移除（仅本地上传可移除）"""
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog)
        _seed_workbench_output(db_session, tid, test_user.id, rid, "wb-rm-gen", "key-rm-gen", "MAIN")
        resp = client.post(f"/api/media-requests/{rid}/workbench-callback",
                           json={"event": "complete", "media_urls": ["https://tos.test/key-rm-gen.png"],
                                 "assets": [{"task_client_id": "wb-rm-gen", "asset_client_key": "key-rm-gen"}]},
                           headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row = next(r for r in _asset_rows(db_session, tid) if r["request_id"] == rid)
        resp = client.delete(f"/api/media-requests/{rid}/assets/{row['id']}", headers=auth_headers)
        assert resp.status_code == 400
        assert "仅本地上传" in resp.json()["detail"]

    def test_remove_asset_cross_request_and_stage_guards(
            self, client, db_session, test_user, auth_headers, seed_catalog, patched_tos):
        """跨单据 404；非待生成/已生成阶段 400"""
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog)
        resp = client.post(f"/api/media-requests/{rid}/assets/upload",
                           files={"file": ("img.png", PNG_1PX, "image/png")}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        row_id = resp.json()["data"]["id"]
        rid_b = _create_pending_image_request(client, auth_headers, seed_catalog)
        resp = client.delete(f"/api/media-requests/{rid_b}/assets/{row_id}", headers=auth_headers)
        assert resp.status_code == 404
        db_session.execute(text(
            "UPDATE media_requests SET stage='待确认' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid})
        db_session.commit()
        resp = client.delete(f"/api/media-requests/{rid}/assets/{row_id}", headers=auth_headers)
        assert resp.status_code == 400
        assert "待生成/已生成" in resp.json()["detail"]


class TestImageBusinessUploadToFeishu:
    """新版图片业务线点击上传：最终图片按 MAIN.jpg / PT01.jpg… 命名写入飞书图片上传表"""

    def _seed_final(self, db_session, test_user, tid, rid, role, key, slot=None):
        db_session.add(AIStudioAsset(
            tenant_id=tid, user_id=test_user.id, client_key=key,
            url=f"https://tos.test/{key}.png", source="generated",
            width=2048, height=2048, mime="image/png",
        ))
        db_session.commit()
        aid = int(db_session.execute(text(
            "SELECT id FROM ai_studio_assets WHERE tenant_id=:tid AND client_key=:k"
        ), {"tid": tid, "k": key}).scalar())
        db_session.execute(text("""
            INSERT INTO media_request_assets
                (tenant_id, request_id, asset_id, asset_client_key, source_type, source_slot, version_no, created_by)
            VALUES (:tid, :rid, :aid, :key, 'generated', :slot, 1, :uid)
        """), {"tid": tid, "rid": rid, "aid": aid, "key": key, "slot": slot, "uid": test_user.id})
        db_session.execute(text("""
            INSERT INTO media_request_final_images
                (tenant_id, request_id, role_code, asset_id, source_slot, is_current, selected_by, selected_at)
            VALUES (:tid, :rid, :role, :aid, :slot, 1, :uid, NOW())
        """), {"tid": tid, "rid": rid, "role": role, "aid": aid, "slot": slot, "uid": test_user.id})
        db_session.commit()
        return aid

    def _seed_listing_final_set(self, db_session, test_user, tid, rid):
        self._seed_final(db_session, test_user, tid, rid, "MAIN", f"key-up-{rid}-main", "MAIN")
        self._seed_final(db_session, test_user, tid, rid, "SIZE", f"key-up-{rid}-size", "SIZE")
        for i in range(1, 6):
            self._seed_final(db_session, test_user, tid, rid, "UPLOAD", f"key-up-{rid}-pt{i}", f"PT0{i}")

    def test_collect_final_images_naming(self, client, db_session, test_user, auth_headers, seed_catalog):
        """命名规则：Listing MAIN→MAIN.jpg，SIZE→PT01.jpg，待上传池→PT02..PT06；A+ BRAND_BANNER"""
        from routers.media_requests import _collect_final_images_for_upload
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        self._seed_listing_final_set(db_session, test_user, tid, rid)
        images = _collect_final_images_for_upload(db_session, tid, rid, "listing")
        assert [img["name"] for img in images] == [
            "MAIN.jpg", "PT01.jpg", "PT02.jpg", "PT03.jpg", "PT04.jpg", "PT05.jpg", "PT06.jpg",
        ]
        assert images[0]["url"] == f"https://tos.test/key-up-{rid}-main.png"
        assert images[1]["url"] == f"https://tos.test/key-up-{rid}-size.png"
        assert images[2]["url"] == f"https://tos.test/key-up-{rid}-pt1.png"
        # 普通 A+：BRAND_BANNER → 品牌横幅.jpg；待上传池按选择顺序 A+L02.jpg、A+L03.jpg…
        rid2 = _create_pending_image_request(client, auth_headers, seed_catalog, "aplus_standard")
        self._seed_final(db_session, test_user, tid, rid2, "BRAND_BANNER", f"key-up-{rid2}-banner", "BANNER")
        for i in range(1, 5):
            self._seed_final(db_session, test_user, tid, rid2, "UPLOAD", f"key-up-{rid2}-a{i}", f"A{i}")
        aimgs = _collect_final_images_for_upload(db_session, tid, rid2, "aplus_standard")
        assert [img["name"] for img in aimgs] == [
            "品牌横幅.jpg", "A+L02.jpg", "A+L03.jpg", "A+L04.jpg", "A+L05.jpg",
        ]
        assert aimgs[0]["url"] == f"https://tos.test/key-up-{rid2}-banner.png"
        assert aimgs[1]["url"] == f"https://tos.test/key-up-{rid2}-a1.png"
        # A+ 缺品牌横幅 → 空（上传前校验会拦截）
        rid4 = _create_pending_image_request(client, auth_headers, seed_catalog, "aplus_standard")
        self._seed_final(db_session, test_user, tid, rid4, "UPLOAD", f"key-up-{rid4}-a1", "A1")
        assert _collect_final_images_for_upload(db_session, tid, rid4, "aplus_standard") == []
        # 缺 MAIN → 空（上传前校验会拦截）
        rid3 = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        assert _collect_final_images_for_upload(db_session, tid, rid3, "listing") == []

    def test_image_business_upload_submits_named_images(
            self, client, db_session, test_user, auth_headers, seed_catalog, monkeypatch):
        """图片业务线上传：后台任务收到 MAIN.jpg/PT01..PT06 命名图片与 Amazon SKU 条目"""
        from routers import media_requests as mr
        from services import feishu_image_sku_service as fsvc
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        self._seed_listing_final_set(db_session, test_user, tid, rid)
        db_session.execute(text(
            "UPDATE media_requests SET stage='待上传' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid})
        db_session.commit()
        monkeypatch.setattr(fsvc, "feishu_image_configured", lambda: True)
        captured: dict = {}

        async def fake_bg(tenant_id, request_id, actor_id, actor_name, images, entries):
            captured["images"] = images
            captured["entries"] = entries
            captured["request_id"] = request_id

        monkeypatch.setattr(mr, "_write_final_images_background", fake_bg)
        resp = client.post(f"/api/media-requests/{rid}/upload", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["item"]["upload_status"] == "上传排队中"
        assert [img["name"] for img in captured["images"]] == [
            "MAIN.jpg", "PT01.jpg", "PT02.jpg", "PT03.jpg", "PT04.jpg", "PT05.jpg", "PT06.jpg",
        ]
        assert len(captured["entries"]) == 1
        assert captured["entries"][0]["asin"] == "B0USAAAAA1"
        assert captured["request_id"] == rid

    def test_aplus_upload_submits_named_images_to_aplus_table(
            self, client, db_session, test_user, auth_headers, seed_catalog, monkeypatch):
        """普通 A+ 上传：只校验 A+ 表配置，后台任务带 is_aplus=True 与 品牌横幅/A+L02.. 命名图片"""
        from routers import media_requests as mr
        from services import feishu_image_sku_service as fsvc
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "aplus_standard")
        self._seed_final(db_session, test_user, tid, rid, "BRAND_BANNER", f"key-up-{rid}-banner", "BANNER")
        for i in range(1, 5):
            self._seed_final(db_session, test_user, tid, rid, "UPLOAD", f"key-up-{rid}-a{i}", f"A{i}")
        db_session.execute(text(
            "UPDATE media_requests SET stage='待上传' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid})
        db_session.commit()
        # 未配置 A+ 表 → 400 并提示对应配置项
        monkeypatch.setattr(fsvc, "feishu_image_configured", lambda: False)
        monkeypatch.setattr(fsvc, "feishu_aplus_image_configured", lambda: False)
        resp = client.post(f"/api/media-requests/{rid}/upload", headers=auth_headers)
        assert resp.status_code == 400
        assert "FEISHU_APLUS_IMAGE_TABLE_ID" in resp.json()["detail"]
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["upload_status"] is None
        # 只配置 A+ 表即可上传（Listing 表配置不参与）
        monkeypatch.setattr(fsvc, "feishu_aplus_image_configured", lambda: True)
        captured: dict = {}

        async def fake_bg(tenant_id, request_id, actor_id, actor_name, images, entries, is_aplus=False):
            captured["images"] = images
            captured["is_aplus"] = is_aplus
            captured["request_id"] = request_id

        monkeypatch.setattr(mr, "_write_final_images_background", fake_bg)
        resp = client.post(f"/api/media-requests/{rid}/upload", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert "A+ 图片表" in resp.json()["message"]
        assert resp.json()["item"]["upload_status"] == "上传排队中"
        assert captured["request_id"] == rid
        assert captured["is_aplus"] is True
        assert [img["name"] for img in captured["images"]] == [
            "品牌横幅.jpg", "A+L02.jpg", "A+L03.jpg", "A+L04.jpg", "A+L05.jpg",
        ]

    def test_image_business_upload_never_writes_video_table(
            self, client, db_session, test_user, auth_headers, seed_catalog, monkeypatch):
        """回归：Listing / 普通 A+ 图片上传只写图片表后台任务，绝不触发视频表链路"""
        from routers import media_requests as mr
        from services import feishu_image_sku_service as fsvc
        from services import feishu_video_sku_service as vsvc
        tid = seed_catalog["tenant_id"]
        monkeypatch.setattr(fsvc, "feishu_image_configured", lambda: True)
        monkeypatch.setattr(fsvc, "feishu_aplus_image_configured", lambda: True)

        def _boom(*a, **k):
            raise AssertionError("图片业务线不得写入视频上传表")

        async def _aboom(*a, **k):
            raise AssertionError("图片业务线不得写入视频上传表")

        monkeypatch.setattr(mr, "precheck_sku_video_upload", _boom)
        monkeypatch.setattr(mr, "_upload_video_background", _aboom)
        monkeypatch.setattr(vsvc, "create_sku_video_records", _aboom)
        captured: list = []

        async def fake_bg(tenant_id, request_id, actor_id, actor_name, images, entries, is_aplus=False):
            captured.append((request_id, [img["name"] for img in images], is_aplus))

        monkeypatch.setattr(mr, "_write_final_images_background", fake_bg)

        # Listing：只走图片表命名后台任务
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        self._seed_listing_final_set(db_session, test_user, tid, rid)
        db_session.execute(text(
            "UPDATE media_requests SET stage='待上传' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid})
        db_session.commit()
        resp = client.post(f"/api/media-requests/{rid}/upload", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert captured and captured[-1][0] == rid
        assert captured[-1][1][0] == "MAIN.jpg"
        assert captured[-1][2] is False

        # 普通 A+：同样只走图片表后台任务（A+ 表标记 is_aplus=True）
        rid2 = _create_pending_image_request(client, auth_headers, seed_catalog, "aplus_standard")
        self._seed_final(db_session, test_user, tid, rid2, "BRAND_BANNER", f"key-up-{rid2}-banner", "BANNER")
        for i in range(1, 5):
            self._seed_final(db_session, test_user, tid, rid2, "UPLOAD", f"key-up-{rid2}-a{i}", f"A{i}")
        db_session.execute(text(
            "UPDATE media_requests SET stage='待上传' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid2})
        db_session.commit()
        resp = client.post(f"/api/media-requests/{rid2}/upload", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert captured[-1][0] == rid2
        assert captured[-1][1] == ["品牌横幅.jpg", "A+L02.jpg", "A+L03.jpg", "A+L04.jpg", "A+L05.jpg"]
        assert captured[-1][2] is True

        # 两单据均为上传排队中，且没有走视频链路的「自动绑定产品 / 写入视频上传通道」日志
        for r_id in (rid, rid2):
            row = next(r for r in _list_rows(db_session, tid) if r["id"] == r_id)
            assert row["upload_status"] == "上传排队中"
            logs = db_session.execute(text(
                "SELECT action FROM media_request_logs WHERE request_id=:rid AND tenant_id=:tid"
            ), {"rid": r_id, "tid": tid}).fetchall()
            actions = {l.action for l in logs}
            assert "提交上传" in actions
            assert "自动绑定产品" not in actions
            assert "写入视频上传通道" not in actions

    def test_image_business_upload_without_final_images_rejected(
            self, client, db_session, test_user, auth_headers, seed_catalog, monkeypatch):
        """未完成最终图片选择时上传被拒（400），不进队列"""
        from services import feishu_image_sku_service as fsvc
        tid = seed_catalog["tenant_id"]
        rid = _create_pending_image_request(client, auth_headers, seed_catalog, "listing")
        db_session.execute(text(
            "UPDATE media_requests SET stage='待上传' WHERE tenant_id=:tid AND id=:id"
        ), {"tid": tid, "id": rid})
        db_session.commit()
        monkeypatch.setattr(fsvc, "feishu_image_configured", lambda: True)
        resp = client.post(f"/api/media-requests/{rid}/upload", headers=auth_headers)
        assert resp.status_code == 400
        assert "最终确认图片" in resp.json()["detail"]
        assert next(r for r in _list_rows(db_session, tid) if r["id"] == rid)["upload_status"] is None


def test_create_final_images_sku_records_fields_and_multiselect(monkeypatch):
    """飞书建记录字段契约：「站点」多选必须传数组（否则 MultiSelectFieldConvFail），附件按命名挂载"""
    import asyncio
    from services import feishu_image_sku_service as fsvc

    posted = []

    class FakeResp:
        def __init__(self, content=b"img", status=200, data=None):
            self.content = content
            self.status_code = status
            self._data = data or {}
            self.text = "{}"

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError("http error")

        def json(self):
            return self._data

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return FakeResp(content=b"png-bytes")

        async def post(self, url, headers=None, json=None):
            posted.append({"url": url, "json": json})
            return FakeResp(status=200, data={"code": 0, "data": {"record": {"record_id": "rec-test"}}})

    async def fake_token():
        return "tok"

    async def fake_upload(client, auth, name, content, parent_node=None):
        return f"ft-{name}"

    monkeypatch.setattr(fsvc, "get_access_token", fake_token)
    monkeypatch.setattr(fsvc, "_upload_bitable_attachment", fake_upload)
    monkeypatch.setattr(fsvc, "httpx", type("H", (), {"AsyncClient": FakeClient}))

    result = asyncio.run(fsvc.create_final_images_sku_records(
        [{"name": "MAIN.jpg", "url": "https://tos/x.png"}, {"name": "PT01.jpg", "url": "https://tos/y.png"}],
        [{"asin": "B0TEST", "sku": "S1", "ziniao_account": "泽通",
          "store_name": "E-US", "ziniao_start_name": "深圳市宝华德旺科技有限公司", "site": "美国"}],
        request_id=96,
    ))
    assert result["success"] == 1 and result["failed"] == 0
    fields = posted[0]["json"]["fields"]
    assert fields["站点"] == ["美国"]
    # 「SKU」字段写平台 SKU，不是 ASIN
    assert fields["SKU"] == "S1"
    assert fields["紫鸟账号"] == "泽通"
    # 与视频逻辑一致：店铺写紫鸟启动名（公司主体名），而不是平台店铺编码
    assert fields["店铺"] == "深圳市宝华德旺科技有限公司"
    assert fields["状态"] == "待上传"
    assert fields["单据ID"] == "96"
    assert fields["图片"] == [{"file_token": "ft-MAIN.jpg"}, {"file_token": "ft-PT01.jpg"}]


def test_create_aplus_final_images_sku_records_fields_single_select(monkeypatch):
    """A+ 表契约：独立表 tbl、ASIN / A+图片 字段、站点单选传字符串、店铺写紫鸟启动名并回退店铺名"""
    import asyncio
    from types import SimpleNamespace
    from services import feishu_image_sku_service as fsvc

    posted = []

    class FakeResp:
        def __init__(self, content=b"img", status=200, data=None):
            self.content = content
            self.status_code = status
            self._data = data or {}
            self.text = "{}"

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError("http error")

        def json(self):
            return self._data

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return FakeResp(content=b"png-bytes")

        async def post(self, url, headers=None, json=None):
            posted.append({"url": url, "json": json})
            return FakeResp(status=200, data={"code": 0, "data": {"record": {"record_id": "rec-aplus"}}})

    async def fake_token():
        return "tok"

    async def fake_upload(client, auth, name, content, parent_node=None):
        return f"ft-{name}"

    monkeypatch.setattr(fsvc, "get_access_token", fake_token)
    monkeypatch.setattr(fsvc, "_upload_bitable_attachment", fake_upload)
    monkeypatch.setattr(fsvc, "httpx", type("H", (), {"AsyncClient": FakeClient}))
    monkeypatch.setattr(fsvc, "get_settings", lambda: SimpleNamespace(
        FEISHU_IMAGE_BASE_TOKEN="appTok",
        FEISHU_APLUS_IMAGE_TABLE_ID="tblAplusTest",
    ))

    result = asyncio.run(fsvc.create_aplus_final_images_sku_records(
        [{"name": "品牌横幅.jpg", "url": "https://tos/b.png"},
         {"name": "A+L02.jpg", "url": "https://tos/a2.png"}],
        [
            {"asin": "B0TEST", "sku": "S1", "ziniao_account": "泽通",
             "store_name": "E-US", "ziniao_start_name": "深圳市宝华德旺科技有限公司", "site": "美国"},
            {"asin": "B0TEST2", "sku": "S2", "ziniao_account": "C账号账户管理",
             "store_name": "G-ES", "ziniao_start_name": "", "site": "西班牙"},
        ],
        request_id=97,
    ))
    assert result["success"] == 2 and result["failed"] == 0
    assert posted[0]["url"] == f"{fsvc.FEISHU_API_BASE}/bitable/v1/apps/appTok/tables/tblAplusTest/records"
    fields = posted[0]["json"]["fields"]
    assert fields["ASIN"] == "B0TEST"
    assert "SKU" not in fields and "图片" not in fields
    assert fields["紫鸟账号"] == "泽通"
    assert fields["店铺"] == "深圳市宝华德旺科技有限公司"
    # 站点单选：必须是字符串，不是数组
    assert fields["站点"] == "美国"
    assert fields["状态"] == "待上传"
    assert fields["单据ID"] == "97"
    assert fields["A+图片"] == [{"file_token": "ft-品牌横幅.jpg"}, {"file_token": "ft-A+L02.jpg"}]
    # 紫鸟启动名未映射时回退店铺名
    fields2 = posted[1]["json"]["fields"]
    assert fields2["店铺"] == "G-ES"
    assert fields2["站点"] == "西班牙"
    assert fields2["ASIN"] == "B0TEST2"

