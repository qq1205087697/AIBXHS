"""图片工作台「产品名称」链路测试（方案 A：独立 product_name 物化列）。

覆盖：
- 任务写入：productName 与 productTitle 分别落列；旧端只传 productTitle 时回退 product_name
- 筛选：product_name 优先、旧数据回退 product_title；兼容旧参数 product_title；未识别产品
- facets：product_names 聚合（TRIM）、product_titles 兼容字段、uncategorized_count
- 策划会话：标题优先 productName，回退 productTitle（含 summary_json）
"""
from __future__ import annotations

import os
import sys
from typing import Generator

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from types import SimpleNamespace

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from main import app  # noqa: F401  注册全部 ORM 模型，避免关系字符串解析失败
from models.product_selection import ProductSelection  # noqa: F401  Tenant 关系字符串需要
from database.database import Base
from services import ai_studio_service as S
from services.ai_studio_service import UNCATEGORIZED_PRODUCT

TEST_DATABASE_URL = "sqlite:///:memory:"


@pytest.fixture(scope="function")
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    needed_tables = [
        "tenants",
        "users",
        "ai_studio_tasks",
        "ai_studio_projects",
        "ai_studio_assets",
        "ai_studio_task_assets",
        "product_bound_images",
    ]
    tables_to_create = [
        t for name, t in Base.metadata.tables.items() if name in needed_tables
    ]
    Base.metadata.create_all(bind=engine, tables=tables_to_create)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine, tables=tables_to_create)
        engine.dispose()


@pytest.fixture(scope="function")
def test_user(db_session: Session):
    # 服务层只读取 tenant_id / id / role_id，无需建用户与租户行
    return SimpleNamespace(tenant_id=1, id=1, role_id=None)


def _task(task_id: str, category: dict, **extra) -> dict:
    data = {
        "id": task_id,
        "status": "done",
        "prompt": "test prompt",
        "params": {"size": "2048x2048", "n": 1},
        "category": {"workflow": "amazon-listing", **category},
        "outputImages": [],
        "inputImageIds": [],
    }
    data.update(extra)
    return data


def _row(db: Session, task_id: str):
    return db.execute(text(
        "SELECT product_name, product_title FROM ai_studio_tasks WHERE client_id = :cid"
    ), {"cid": task_id}).fetchone()


def test_upsert_task_writes_product_name_and_title_separately(db_session, test_user):
    S.upsert_tasks(db_session, test_user, [
        _task("pn-both", {"productName": "保温杯 A", "productTitle": "Stainless Steel Mug A"}),
        _task("pn-legacy", {"productTitle": "旧商品标题 Only"}),
    ])

    assert tuple(_row(db_session, "pn-both")) == ("保温杯 A", "Stainless Steel Mug A")
    # 旧端未传 productName → product_name 回退 productTitle
    assert tuple(_row(db_session, "pn-legacy")) == ("旧商品标题 Only", "旧商品标题 Only")


def test_task_filter_product_name_prefers_name_and_falls_back_to_title(db_session, test_user):
    S.upsert_tasks(db_session, test_user, [
        _task("pn-new-a", {"productName": "产品 A", "productTitle": "通用标题"}),
        _task("pn-new-b", {"productName": "产品 B", "productTitle": "旧标题"}),
        _task("pn-old", {"productTitle": "旧标题"}),
        _task("pn-empty", {"productName": "", "productTitle": "保留的商品标题"}),
    ])
    # 模拟未跑迁移脚本的历史行：product_name 为 NULL，只有 product_title
    db_session.execute(text(
        "INSERT INTO ai_studio_tasks "
        "(tenant_id, user_id, client_id, workflow, status, payload, is_favorite, "
        " product_title, product_name, created_at, updated_at) "
        "VALUES (1, 1, 'pn-null', 'amazon-listing', 'done', '{}', 0, "
        " '历史标题', NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
    ))
    db_session.commit()

    def ids(**kw):
        rows = S.list_tasks(db_session, test_user, **kw)
        return {r["id"] for r in rows}

    assert ids(product_name="产品 A") == {"pn-new-a"}
    # 新任务优先 product_name：pn-new-b 的 productName 是「产品 B」，不会因 productTitle=旧标题 被命中
    assert ids(product_name="旧标题") == {"pn-old"}
    # 历史行没有 product_name（NULL）→ SQL 回退 product_title
    assert ids(product_name="历史标题") == {"pn-null"}
    # 显式空串 productName 表示未识别产品，即使保留了 productTitle 也不回退
    assert ids(product_name=UNCATEGORIZED_PRODUCT) == {"pn-empty"}
    assert ids(product_name="保留的商品标题") == set()
    # 兼容旧参数 product_title：同样按 product_name -> product_title 回退
    assert ids(product_title="历史标题") == {"pn-null"}

    assert S.count_tasks(db_session, test_user, product_name="产品 A") == 1
    assert S.count_tasks(db_session, test_user, product_name="旧标题") == 1
    assert S.count_tasks(db_session, test_user, product_name="历史标题") == 1
    assert S.count_tasks(db_session, test_user, product_name=UNCATEGORIZED_PRODUCT) == 1
    assert S.count_tasks(db_session, test_user, product_title="历史标题") == 1


def test_task_facets_product_names_and_uncategorized(db_session, test_user):
    S.upsert_tasks(db_session, test_user, [
        _task("pf-1", {"productName": "产品 A", "productTitle": "标题 1"}),
        _task("pf-2", {"productName": " 产品 A ", "productTitle": "标题 2"}),
        _task("pf-3", {"productTitle": "旧标题"}),
        _task("pf-4", {"productName": "", "productTitle": "保留的商品标题"}),
    ])
    # 模拟未迁移历史行：product_name NULL → 回退 product_title
    db_session.execute(text(
        "INSERT INTO ai_studio_tasks "
        "(tenant_id, user_id, client_id, workflow, status, payload, is_favorite, "
        " product_title, product_name, created_at, updated_at) "
        "VALUES (1, 1, 'pf-null', 'amazon-listing', 'done', '{}', 0, "
        " '历史标题', NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
    ))
    db_session.commit()

    facets = S.task_facets(db_session, test_user)
    names = {item["value"]: item["count"] for item in facets["product_names"]}
    titles = {item["value"]: item["count"] for item in facets["product_titles"]}
    assert names == {"产品 A": 2, "旧标题": 1, "历史标题": 1}
    # 旧字段名与 product_names 同口径，保证旧前端仍能读取
    assert titles == names
    assert facets["uncategorized_count"] == 1
    assert facets["total"] == 5


def test_project_title_prefers_product_name(db_session, test_user):
    base = {
        "mode": "listing",
        "marketplaceId": "US",
        "listingText": "Title: demo",
        "imagePlans": [{"slot": "MAIN"}],
    }
    S.upsert_projects(db_session, test_user, [{
        **base,
        "id": "proj-new",
        "title": "前端旧标题",
        "draft": {"productName": "产品名称 A", "productTitle": "商品标题 A"},
    }, {
        **base,
        "id": "proj-legacy",
        "title": "会话标题兜底",
        "draft": {"productTitle": "旧会话商品标题"},
    }])

    row_new = db_session.execute(text(
        "SELECT title, summary_json FROM ai_studio_projects WHERE client_id='proj-new'"
    )).fetchone()
    assert row_new[0] == "产品名称 A"
    assert '"title": "产品名称 A"' in row_new[1].replace("\\u", "\\u") or "产品名称 A" in row_new[1]

    projects = {p["id"]: p for p in S.list_projects(db_session, test_user)}
    assert projects["proj-new"]["title"] == "产品名称 A"
    assert projects["proj-legacy"]["title"] == "旧会话商品标题"


def test_task_to_dict_projects_product_name_column_when_payload_missing(db_session, test_user):
    """前端读 payload.category.productName；运维只改 product_name 列时由后端兜底投影。"""
    S.upsert_tasks(db_session, test_user, [
        _task("pn-col-missing", {"productTitle": "英文标题"}),
        _task("pn-col-explicit", {"productName": "显式名称", "productTitle": "显式标题"}),
        _task("pn-col-empty", {"productName": "", "productTitle": "保留标题"}),
    ])
    # 模拟直接改库：列改成中文产品名，payload 里没有 productName（或值不同）
    db_session.execute(text(
        "UPDATE ai_studio_tasks SET product_name='中文产品名' WHERE client_id='pn-col-missing'"
    ))
    db_session.execute(text(
        "UPDATE ai_studio_tasks SET product_name='列里的名称' WHERE client_id='pn-col-explicit'"
    ))
    # 未回填的历史行：product_name 为 NULL，不应注入 productName，保留旧回退
    db_session.execute(text(
        "INSERT INTO ai_studio_tasks "
        "(tenant_id, user_id, client_id, workflow, status, payload, is_favorite, "
        " product_title, product_name, created_at, updated_at) "
        "VALUES (1, 1, 'pn-col-null', 'amazon-listing', 'done', "
        " '{\"category\": {\"productTitle\": \"历史标题\"}}', 0, "
        " '历史标题', NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
    ))
    db_session.commit()

    data = {r["id"]: r for r in S.list_tasks(db_session, test_user)}
    assert data["pn-col-missing"]["category"]["productName"] == "中文产品名"
    # payload 已有显式 productName 时以 payload 为准，不被列覆盖
    assert data["pn-col-explicit"]["category"]["productName"] == "显式名称"
    # 显式空串表示未识别产品
    assert data["pn-col-empty"]["category"]["productName"] == ""
    # 列为 NULL 的历史行不注入字段，保留前端对商品标题/prompt 的回退
    assert "productName" not in data["pn-col-null"]["category"]
    assert data["pn-col-null"]["category"]["productTitle"] == "历史标题"

    # 单任务详情（复用配置入口）同样走该兜底
    detail = S.get_task_detail(db_session, test_user, "pn-col-missing")
    assert detail["category"]["productName"] == "中文产品名"


def test_upsert_drops_derived_bound_fields_and_trims_name(db_session, test_user):
    """保存任务：绑定派生字段不落库；产品名称首尾空格归一化；facets 与筛选按 TRIM 口径一致"""
    import json

    S.upsert_tasks(db_session, test_user, [
        _task(
            "pn-derived",
            {"productName": "  空格产品  "},
            boundProduct={"id": 1, "name": "不应落库"},
            autoBindType="aplus",
        ),
    ])
    row = db_session.execute(text(
        "SELECT product_name, payload FROM ai_studio_tasks WHERE client_id = 'pn-derived'"
    )).mappings().first()
    assert row["product_name"] == "空格产品"
    payload = json.loads(row["payload"])
    assert "boundProduct" not in payload and "autoBindType" not in payload

    # 历史脏数据（未 trim）也能被 facets 候选与产品名称筛选匹配
    db_session.execute(text(
        "UPDATE ai_studio_tasks SET product_name = '  空格产品  ' WHERE client_id = 'pn-derived'"
    ))
    db_session.commit()
    facets = S.task_facets(db_session, test_user)
    assert {"value": "空格产品", "count": 1} in facets["product_names"]
    tasks = S.list_tasks(db_session, test_user, product_name="空格产品", limit=10, offset=0)
    assert [t["id"] for t in tasks] == ["pn-derived"]
