# -*- coding: utf-8 -*-
"""动态店铺分组（all_amazon）：自动包含全部 Amazon 店铺，不影响其他分组。"""
import asyncio
import os
import sys
from types import SimpleNamespace

import pytest
from datetime import datetime
from fastapi import HTTPException
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers import store_groups as sg  # noqa: E402

@event.listens_for(Engine, "connect")
def _register_sqlite_now(dbapi_connection, connection_record):
    if type(dbapi_connection).__module__.startswith("sqlite3"):
        dbapi_connection.create_function(
            "NOW", 0, lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )


DDL = [
    """CREATE TABLE store_groups (
        id INTEGER PRIMARY KEY, tenant_id INTEGER, name VARCHAR(100), description TEXT,
        rule_type VARCHAR(32), created_at DATETIME, updated_at DATETIME, deleted_at DATETIME
    )""",
    """CREATE TABLE stores (
        id INTEGER PRIMARY KEY, tenant_id INTEGER, name VARCHAR(100), inventory_name VARCHAR(100),
        ziniao_account VARCHAR(100), ziniao_start_name VARCHAR(100), shop_abbr VARCHAR(100),
        platform VARCHAR(50), site VARCHAR(50), status VARCHAR(20) DEFAULT 'active',
        group_id INTEGER, deleted_at DATETIME, updated_at DATETIME
    )""",
    """CREATE TABLE user_stores (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER, user_id INTEGER, store_id INTEGER,
        created_at DATETIME
    )""",
    """CREATE TABLE users (
        id INTEGER PRIMARY KEY, tenant_id INTEGER, username VARCHAR(100), nickname VARCHAR(100),
        email VARCHAR(100), status VARCHAR(20) DEFAULT 'active', deleted_at DATETIME
    )""",
    """CREATE TABLE store_group_stores (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER, group_id INTEGER,
        store_id INTEGER, created_at DATETIME
    )""",
    """CREATE TABLE store_group_users (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER, group_id INTEGER,
        user_id INTEGER, created_at DATETIME
    )""",
]


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        for ddl in DDL:
            conn.execute(text(ddl))
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed(db):
    db.execute(text(
        "INSERT INTO store_groups (id, tenant_id, name, rule_type, created_at) VALUES "
        "(2, 1, 'A美', NULL, '2026-09-01 10:00:00'), "
        "(79, 1, '亚马逊全账号', 'all_amazon', '2026-12-25 17:17:38')"
    ))
    db.execute(text(
        "INSERT INTO stores (id, tenant_id, name, inventory_name, shop_abbr, platform, site, group_id) VALUES "
        "(1, 1, 'JeVenis-US', 'JeVenis-US', 'A美', 'amazon', '美国', 2), "
        "(2, 1, 'JeVenis-UK', 'JeVenis-UK', 'A美', 'amazon', '英国', 2), "
        "(3, 1, 'B美国', 'B美国', 'B美国', 'walmart', '美国', 2)"
    ))
    db.execute(text("INSERT INTO users (id, tenant_id, username, nickname) VALUES (10, 1, 'u10', '张三')"))
    db.execute(text("INSERT INTO user_stores (tenant_id, user_id, store_id) VALUES (1, 10, 2)"))
    db.commit()
    return SimpleNamespace(tenant_id=1, id=5, username="admin", role_id=None)


def test_dynamic_group_contains_all_amazon_without_stealing_stores(db):
    user = _seed(db)
    res = asyncio.run(sg.get_store_groups(db=db, current_user=user))
    groups = {g["id"]: g for g in res["data"]}
    assert groups[79]["rule_type"] == "all_amazon"
    assert groups[79]["store_count"] == 2
    assert [m["id"] for m in groups[79]["members"]] == [10]
    # 原分组仍保留自己的店铺
    assert groups[2]["store_count"] == 3

    tree = asyncio.run(sg.get_store_group_tree(db=db, current_user=user))
    g79 = next(g for g in tree["data"]["groups"] if g["id"] == 79)
    assert sorted(s["id"] for s in g79["stores"]) == [1, 2]

    stores = asyncio.run(sg.get_group_stores(79, db=db, current_user=user))
    assert sorted(s["id"] for s in stores["data"]) == [1, 2]

    dash = asyncio.run(sg.get_dashboard_filter_options(db=db, current_user=user))
    g = next(x for x in dash["data"]["groups"] if x["name"] == "亚马逊全账号")
    assert g["store_count"] == 2 and "amazon" in g["platforms"]

    # 动态分组禁止手动加/移店铺和批量覆盖人员
    with pytest.raises(HTTPException) as e1:
        asyncio.run(sg.batch_add_stores_to_group(
            79, sg.BatchAddStoresRequest(store_ids=[1]), db=db, current_user=user
        ))
    assert e1.value.status_code == 400
    with pytest.raises(HTTPException) as e2:
        asyncio.run(sg.set_group_members(
            79, sg.GroupMemberRequest(user_ids=[10]), db=db, current_user=user
        ))
    assert e2.value.status_code == 400


def test_new_group_can_add_existing_grouped_stores_and_assign_members_without_side_effects(db):
    user = _seed(db)
    # 原分组 A美 已有自己的人员名单（store_group_users）和店铺权限（user_stores）
    db.execute(text("INSERT INTO store_group_users (tenant_id, group_id, user_id) VALUES (1, 2, 10)"))
    db.commit()

    # 新建分组（初始没有店铺）
    res = asyncio.run(sg.create_store_group(
        sg.StoreGroupCreate(name="新分组"), db=db, current_user=user
    ))
    new_gid = res["data"]["id"]

    # 新分组可以直接分配人员：写入分组自身名单，不影响原分组名单、user_stores 和店铺分组
    db.execute(text("INSERT INTO users (id, tenant_id, username, nickname) VALUES (11, 1, 'u11', '李四')"))
    db.commit()
    r = asyncio.run(sg.set_group_members(
        new_gid, sg.GroupMemberRequest(user_ids=[11]), db=db, current_user=user
    ))
    assert r["success"] is True
    assert sorted(x["id"] for x in asyncio.run(
        sg.get_group_members(new_gid, db=db, current_user=user)
    )["data"]) == [11]
    assert sorted(x["id"] for x in asyncio.run(
        sg.get_group_members(2, db=db, current_user=user)
    )["data"]) == [10]
    assert db.execute(text("SELECT user_id, store_id FROM user_stores WHERE tenant_id=1")).fetchall() == [(10, 2)]
    assert db.execute(text("SELECT group_id FROM stores WHERE id=1")).scalar() == 2

    # 已属于 A美 的店铺可以加入新分组：多分组加入，原分组保留、人员不变
    r2 = asyncio.run(sg.batch_add_stores_to_group(
        new_gid, sg.BatchAddStoresRequest(store_ids=[1]), db=db, current_user=user
    ))
    assert r2["success"] is True
    assert db.execute(text("SELECT group_id FROM stores WHERE id=1")).scalar() == 2
    assert db.execute(text(
        "SELECT store_id FROM store_group_stores WHERE group_id=:g AND tenant_id=1"
    ), {"g": new_gid}).fetchall() == [(1,)]
    new_group_stores = asyncio.run(sg.get_group_stores(new_gid, db=db, current_user=user))["data"]
    old_group_stores = asyncio.run(sg.get_group_stores(2, db=db, current_user=user))["data"]
    assert sorted(s["id"] for s in new_group_stores) == [1]
    assert sorted(s["id"] for s in old_group_stores) == [1, 2, 3]

    # 未分组店铺也可以加入新分组（成为其主分组），且不影响其他
    db.execute(text(
        "INSERT INTO stores (id, tenant_id, name, inventory_name, shop_abbr, platform, site, group_id) "
        "VALUES (4, 1, '新店铺', '新店铺', '', 'amazon', '美国', NULL)"
    ))
    db.commit()
    asyncio.run(sg.batch_add_stores_to_group(
        new_gid, sg.BatchAddStoresRequest(store_ids=[4]), db=db, current_user=user
    ))
    assert db.execute(text("SELECT group_id FROM stores WHERE id=4")).scalar() == new_gid
    assert db.execute(text("SELECT group_id FROM stores WHERE id=1")).scalar() == 2
    pairs = sorted(db.execute(text(
        "SELECT user_id, store_id FROM user_stores WHERE tenant_id=1"
    )).fetchall())
    assert pairs == [(10, 2)]

    # 分组列表统计：新分组 2 个店铺 + 1 名人员；A美 仍 3 个店铺 + 原人员
    groups = {g["id"]: g for g in asyncio.run(
        sg.get_store_groups(db=db, current_user=user)
    )["data"]}
    assert groups[new_gid]["store_count"] == 2
    assert [m["id"] for m in groups[new_gid]["members"]] == [11]
    assert groups[2]["store_count"] == 3
    assert [m["id"] for m in groups[2]["members"]] == [10]
