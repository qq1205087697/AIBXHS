# -*- coding: utf-8 -*-
"""海外仓同步去重：同一 (SKU, 品名) 同一日期多条记录合并（可售求和）

背景：飞书源表偶发同一 SKU 同一天存在多条记录（如分仓/重复录入，
实测示例：同一天「可售」770 与 38 两条），原逻辑只保留最后一条会漏算库存。
纯函数测试，不连库、不发任何外部请求。
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import services.overseas_inventory_service as svc  # noqa: E402

D1 = date(2026, 12, 21)
D2 = date(2026, 12, 22)


def row(*, sku="USA-C-887", name="蓝色月亮豪华笨笨熊蛋糕", qty=0.0,
        age=82.0, d=D1, site="美国", rid="r1"):
    return {
        "sku": sku, "product_name": name, "name_missing": name == sku,
        "available_qty": qty, "max_age": age, "site": site,
        "record_date": d, "feishu_record_id": rid,
    }


def test_same_day_duplicates_are_summed():
    rows = [row(qty=770, rid="r1"), row(qty=38, rid="r2")]
    result, latest_date = svc.dedupe_latest(rows)

    assert len(result) == 1, "同键同日应合并为一条，而不是保留两条"
    merged = result[0]
    assert merged["available_qty"] == 808, "同一天 770 + 38 应求和为 808，不能只取其中一条"
    assert merged["max_age"] == 82
    assert merged["site"] == "美国"
    assert merged["feishu_record_id"] == "r1"
    assert merged["record_date"] == D1
    assert latest_date == D1
    # 不应原地修改入参
    assert rows[0]["available_qty"] == 770 and rows[1]["available_qty"] == 38


def test_three_same_day_rows_accumulate_and_max_age():
    rows = [
        row(qty=10, age=None, rid="a"),
        row(qty=20, age=5, rid="b"),
        row(qty=30, age=None, rid="c"),
    ]
    result, _ = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["available_qty"] == 60
    assert result[0]["max_age"] == 5, "最大库龄取非空最大值"


def test_newer_date_replaces_previous_day_instead_of_accumulating():
    rows = [
        row(qty=770, d=D1), row(qty=38, d=D1),        # 前一天合计 808
        row(qty=50, d=D2, rid="r3"),                  # 最新一天只有一条 50
    ]
    result, latest_date = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["available_qty"] == 50, "跨日期仍取最新日期，不与旧日期累加"
    assert latest_date == D2


def test_older_date_arriving_later_is_ignored():
    rows = [row(qty=50, d=D2, rid="new"), row(qty=770, d=D1, rid="old1"), row(qty=38, d=D1, rid="old2")]
    result, latest_date = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["available_qty"] == 50
    assert latest_date == D2


def test_same_day_merge_after_older_rows_order_independent():
    rows = [row(qty=38, d=D1, rid="r2"), row(qty=770, d=D1, rid="r1"), row(qty=999, d=D1, rid="r3")]
    result, _ = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["available_qty"] == 38 + 770 + 999


def test_different_product_name_same_sku_not_merged():
    rows = [row(name="品名A", qty=100), row(name="品名B", qty=200)]
    result, _ = svc.dedupe_latest(rows)
    assert len(result) == 2
    by_name = {r["product_name"]: r["available_qty"] for r in result}
    assert by_name == {"品名A": 100, "品名B": 200}


def test_different_sku_same_name_merged_as_same_product():
    """2026-12-25：同一产品（品名）+ 站点只算一次，同日不同 SKU 可售求和、SKU 合并记录。"""
    rows = [row(sku="SKU-1", name="品名A", qty=100), row(sku="SKU-2", name="品名A", qty=200)]
    result, _ = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["available_qty"] == 300
    assert result[0]["sku"] == "SKU-1、SKU-2"
    assert result[0]["product_name"] == "品名A"


def test_same_product_old_sku_older_date_dropped():
    """同产品旧 SKU 旧日期记录不再重复计入：只保留最新日期的记录。"""
    rows = [
        row(sku="USA-D-661", name="干花野花蛋糕装饰", qty=868, d=D1),
        row(sku="USA-C-885", name="干花野花蛋糕装饰", qty=868, d=D2),
    ]
    result, latest_date = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["available_qty"] == 868, "不能把旧 SKU 的 868 再加一遍"
    assert result[0]["sku"] == "USA-C-885"
    assert result[0]["record_date"] == D2 and latest_date == D2


def test_same_product_multiple_sites_kept_separately():
    """同一产品在美国/欧洲两个站点分别保留库存，供按站点国家回写。"""
    rows = [
        row(sku="USA-A-341", name="粉色小熊蛋糕装饰", qty=185, site="美国"),
        row(sku="EU-A-410", name="粉色小熊蛋糕装饰", qty=2, site="欧洲"),
    ]
    result, _ = svc.dedupe_latest(rows)
    assert len(result) == 2
    by_site = {r["site"]: r["available_qty"] for r in result}
    assert by_site == {"美国": 185, "欧洲": 2}


def test_products_without_latest_day_data_dropped():
    """当天（全局最新日期）没有数据的产品直接丢弃，不留旧日期兜底。"""
    rows = [
        row(sku="SKU-OLD", name="旧产品", qty=100, d=D1),
        row(sku="SKU-NEW", name="新产品", qty=50, d=D2),
    ]
    result, latest_date = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["product_name"] == "新产品"
    assert result[0]["available_qty"] == 50
    assert latest_date == D2


def test_missing_date_rows_kept_as_oldest_and_not_merged_with_dated():
    # 无日期记录被视为最旧：无论顺序都不能覆盖有日期的同键记录
    rows = [row(qty=10, d=None, rid="nodate"), row(qty=770, d=D1, rid="r1"), row(qty=38, d=D1, rid="r2")]
    result, latest_date = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["available_qty"] == 808
    assert result[0]["record_date"] == D1
    assert latest_date == D1

    rows2 = [row(qty=770, d=D1, rid="r1"), row(qty=38, d=D1, rid="r2"), row(qty=10, d=None, rid="nodate")]
    result2, _ = svc.dedupe_latest(rows2)
    assert len(result2) == 1 and result2[0]["available_qty"] == 808


def test_available_qty_none_treated_as_zero():
    rows = [row(qty=None, rid="r1"), row(qty=38, rid="r2")]
    result, _ = svc.dedupe_latest(rows)
    assert len(result) == 1
    assert result[0]["available_qty"] == 38


def test_missing_config_keys_reports_only_empty_keys(monkeypatch):
    """缺失配置诊断：只返回为空的键名，用于定时任务跳过告警与页面提示"""
    monkeypatch.setattr(svc, "APP_ID", "cli_app")
    monkeypatch.setattr(svc, "APP_SECRET", "")
    monkeypatch.setattr(svc, "BASE_TOKEN", "base_token")
    monkeypatch.setattr(svc, "TABLE_ID", "  ")
    assert svc.is_configured() is False
    assert svc.missing_config_keys() == [
        "FEISHU_SYNC_APP_SECRET", "FEISHU_OVERSEAS_TABLE_ID",
    ]

    monkeypatch.setattr(svc, "APP_SECRET", "secret")
    monkeypatch.setattr(svc, "TABLE_ID", "tbl")
    assert svc.is_configured() is True
    assert svc.missing_config_keys() == []
