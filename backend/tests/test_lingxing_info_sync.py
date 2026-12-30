# -*- coding: utf-8 -*-
"""「同步领星信息」字段规则 & 平台商品重复清理计划 单元测试（纯函数，不连库、不调外部接口）"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.lingxing_service import (  # noqa: E402
    build_lingxing_incoming_fields,
    compute_lingxing_info_changes,
    parse_published_product_info,
    split_title_highlight,
)
from services.platform_product_dedupe import plan_cleanup  # noqa: E402


# --------------------------------------------------------------------------- #
# 字段覆盖规则：空补全 / 双方有值不同覆盖 / 领星空不清空 / 相同不变
# --------------------------------------------------------------------------- #

def _empty_existing():
    return {
        "title": None, "description": "", "bullet_points": None, "keywords": "",
        "currency": None, "price": None, "cost_price": None, "status": "",
    }


def test_fill_when_local_empty_and_lingxing_has_value():
    incoming = {
        "title": "  New Title ", "description": "<p>desc</p>", "bullet_points": "b1\nb2",
        "keywords": "kw1, kw2", "currency": "USD", "price": "11.0400",
        "cost_price": "6.1", "status": "on_sale",
    }
    changes = compute_lingxing_info_changes(_empty_existing(), incoming)
    assert set(changes.keys()) == {
        "title", "description", "bullet_points", "keywords",
        "currency", "price", "cost_price", "status",
    }
    assert all(c["action"] == "fill" for c in changes.values())
    assert changes["title"]["old"] is None and changes["title"]["new"] == "New Title"
    assert changes["price"]["new"] == 11.04
    assert changes["cost_price"]["new"] == 6.1
    assert changes["status"]["new"] == "on_sale"


def test_overwrite_only_when_both_present_and_different():
    existing = {
        "title": "old title", "description": "old desc", "bullet_points": "old b",
        "keywords": "old kw", "currency": "EUR", "price": 8.99,
        "cost_price": 5.0, "status": "active",
    }
    incoming = {
        "title": "new title", "description": "old desc", "bullet_points": "old b",
        "keywords": "old kw", "currency": "EUR", "price": 9.99,
        "cost_price": 6.1, "status": "on_sale",
    }
    changes = compute_lingxing_info_changes(existing, incoming)
    assert set(changes.keys()) == {"title", "price", "cost_price", "status"}
    assert changes["title"] == {"action": "overwrite", "old": "old title", "new": "new title"}
    assert changes["price"] == {"action": "overwrite", "old": 8.99, "new": 9.99}
    assert changes["cost_price"] == {"action": "overwrite", "old": 5.0, "new": 6.1}
    assert changes["status"] == {"action": "overwrite", "old": "active", "new": "on_sale"}


def test_keep_local_when_lingxing_empty():
    existing = {
        "title": "local title", "description": "local desc", "bullet_points": "local b",
        "keywords": "local kw", "currency": "USD", "price": 12.5,
        "cost_price": 3.2, "status": "on_sale",
    }
    incoming = {
        "title": "", "description": None, "bullet_points": "   ",
        "keywords": None, "currency": "", "price": None,
        "cost_price": None, "status": "",
    }
    assert compute_lingxing_info_changes(existing, incoming) == {}


def test_equal_values_no_change_with_numeric_precision():
    existing = {
        "title": "Same", "description": "d", "bullet_points": "b", "keywords": "k",
        "currency": "USD", "price": 9.99, "cost_price": 6.10, "status": "on_sale",
        "asin": "B0SAME00001",
    }
    incoming = {
        "title": " Same ", "description": "d", "bullet_points": "b", "keywords": "k",
        "currency": "USD", "price": "9.9900", "cost_price": "6.1", "status": "on_sale",
        "asin": "B0SAME00001",
    }
    assert compute_lingxing_info_changes(existing, incoming) == {}


def test_existing_asin_only_overwritten_when_different_not_when_equal():
    base = {
        "title": "T", "description": "", "bullet_points": "", "keywords": "",
        "currency": "USD", "price": 1.0, "cost_price": None, "status": "on_sale",
    }
    # 本地已有相同 ASIN → 不产生变更
    same = compute_lingxing_info_changes(
        {**base, "asin": "B0EXIST0001"},
        {**base, "asin": "B0EXIST0001"},
    )
    assert same == {}
    # 本地没有 ASIN → 补全
    empty = compute_lingxing_info_changes(
        {**base, "asin": None},
        {**base, "asin": "B0EXIST0001"},
    )
    assert empty == {"asin": {"action": "fill", "old": None, "new": "B0EXIST0001"}}
    # 本地已有但不同 → 领星覆盖
    diff = compute_lingxing_info_changes(
        {**base, "asin": "B0OLD000001"},
        {**base, "asin": "B0EXIST0001"},
    )
    assert diff == {"asin": {"action": "overwrite", "old": "B0OLD000001", "new": "B0EXIST0001"}}


# --------------------------------------------------------------------------- #
# 标题 / 亮点拆解：领星 itemName 可能是「标题 | 亮点」，独立字段 title_differentiation 为亮点
# --------------------------------------------------------------------------- #

def test_split_title_highlight():
    assert split_title_highlight("标题 | 亮点内容") == ("标题", "亮点内容")
    assert split_title_highlight("标题｜亮点内容") == ("标题", "亮点内容")
    assert split_title_highlight("只有标题") == ("只有标题", "")
    assert split_title_highlight("") == ("", "")
    assert split_title_highlight(None) == ("", "")


def test_parse_title_highlight_from_separate_attributes():
    info = {
        "summaries": [{
            "asin": "B0TEST",
            "itemName": "décorations marines pour premier anniversaire | décorations marines banderole animaux océan",
            "status": ["DISCOVERABLE"],
        }],
        "attributes": {
            "item_name": [{"value": "décorations marines pour premier anniversaire"}],
            "title_differentiation": [{"value": "décorations marines banderole animaux océan"}],
        },
    }
    parsed = parse_published_product_info(info)
    assert parsed["title"] == "décorations marines pour premier anniversaire"
    assert parsed["highlight"] == "décorations marines banderole animaux océan"


def test_parse_combined_summary_title_without_separate_title_diff():
    info = {
        "summaries": [{"itemName": "Plain Title | Highlight from summary", "status": []}],
        "attributes": {"item_name": [{"value": "Plain Title"}]},
    }
    parsed = parse_published_product_info(info)
    assert parsed["title"] == "Plain Title"
    assert parsed["highlight"] == "Highlight from summary"


def test_parse_plain_title_with_separate_highlight():
    info = {
        "summaries": [{"itemName": "E-水母1岁横幅", "status": ["DISCOVERABLE"]}],
        "attributes": {
            "item_name": [{"value": "E-水母1岁横幅"}],
            "title_differentiation": [{"value": "海洋动物生日横幅装饰"}],
        },
    }
    parsed = parse_published_product_info(info)
    assert parsed["title"] == "E-水母1岁横幅"
    assert parsed["highlight"] == "海洋动物生日横幅装饰"


def test_parse_combined_title_in_item_name_and_empty_title_diff_splits():
    """情况2：标题与亮点被组合进标题（item_name/summary 均含 |），独立亮点字段为空"""
    raw_title = "JeVenis Sweet Sassy and Six Birthday Decorations - NOT A TOY | ADULT USE ONLY"
    info = {
        "summaries": [{"itemName": raw_title, "status": ["DISCOVERABLE"]}],
        "attributes": {"item_name": [{"value": raw_title}]},
    }
    parsed = parse_published_product_info(info)
    assert parsed["title"] == "JeVenis Sweet Sassy and Six Birthday Decorations - NOT A TOY"
    assert parsed["highlight"] == "ADULT USE ONLY"


def test_parse_combined_title_in_item_name_with_title_diff_present():
    """情况3：标题是合并串且亮点独立字段也有值 → 标题取 | 前，亮点取独立字段"""
    info = {
        "summaries": [{"itemName": "Title Part | Summary Highlight", "status": ["DISCOVERABLE"]}],
        "attributes": {
            "item_name": [{"value": "Title Part | Summary Highlight"}],
            "title_differentiation": [{"value": "Independent Highlight"}],
        },
    }
    parsed = parse_published_product_info(info)
    assert parsed["title"] == "Title Part"
    assert parsed["highlight"] == "Independent Highlight"


def test_parse_combined_summary_with_title_diff_present_title_plain():
    """情况3变体：item_name 是纯标题，summary 是合并串，亮点独立字段有值"""
    info = {
        "summaries": [{"itemName": "Plain Title | Combined Highlight", "status": ["DISCOVERABLE"]}],
        "attributes": {
            "item_name": [{"value": "Plain Title"}],
            "title_differentiation": [{"value": "Independent Highlight"}],
        },
    }
    parsed = parse_published_product_info(info)
    assert parsed["title"] == "Plain Title"
    assert parsed["highlight"] == "Independent Highlight"


def test_parse_normal_title_and_highlight_both_separate():
    """情况1：标题/亮点本来就正常分开"""
    info = {
        "summaries": [{"itemName": "Normal Title", "status": ["DISCOVERABLE"]}],
        "attributes": {
            "item_name": [{"value": "Normal Title"}],
            "title_differentiation": [{"value": "Normal Highlight"}],
        },
    }
    parsed = parse_published_product_info(info)
    assert parsed["title"] == "Normal Title"
    assert parsed["highlight"] == "Normal Highlight"


def test_highlight_field_fill_and_overwrite():
    base = {
        "title": "T", "asin": "B0X", "description": "", "bullet_points": "", "keywords": "",
        "currency": "USD", "price": 1.0, "cost_price": None, "status": "on_sale",
    }
    fill = compute_lingxing_info_changes(
        {**base, "highlight": None},
        {**base, "highlight": "亮点A"},
    )
    assert fill == {"highlight": {"action": "fill", "old": None, "new": "亮点A"}}
    overwrite = compute_lingxing_info_changes(
        {**base, "highlight": "旧亮点"},
        {**base, "highlight": "亮点A"},
    )
    assert overwrite == {"highlight": {"action": "overwrite", "old": "旧亮点", "new": "亮点A"}}
    same = compute_lingxing_info_changes(
        {**base, "highlight": "亮点A"},
        {**base, "highlight": "亮点A"},
    )
    assert same == {}


def test_zero_is_treated_as_value_for_numeric_fields():
    existing = {"price": None, "cost_price": 1.0, "title": "", "description": "",
                "bullet_points": "", "keywords": "", "currency": "", "status": ""}
    incoming = {"price": 0, "cost_price": 0, "title": "", "description": "",
                "bullet_points": "", "keywords": "", "currency": "", "status": ""}
    changes = compute_lingxing_info_changes(existing, incoming)
    assert changes["price"] == {"action": "fill", "old": None, "new": 0.0}
    assert changes["cost_price"] == {"action": "overwrite", "old": 1.0, "new": 0.0}


def test_invalid_numeric_incoming_is_ignored():
    existing = {"price": 10, "cost_price": 5, "title": "t", "description": "",
                "bullet_points": "", "keywords": "", "currency": "USD", "status": "on_sale"}
    incoming = {"price": "abc", "cost_price": None, "title": "t", "description": "",
                "bullet_points": "", "keywords": "", "currency": "USD", "status": "on_sale"}
    assert compute_lingxing_info_changes(existing, incoming) == {}


# --------------------------------------------------------------------------- #
# Listing 兜底：已删除状态 / 价格币种 / 标题 / 无 product/search 资料
# --------------------------------------------------------------------------- #

def test_build_incoming_deleted_listing_status_and_fallbacks():
    listing = {
        "is_delete": 1, "status": 0, "seller_sku": "EU-G-302",
        "item_name": "Deleted listing title", "price": "201.04", "currency_code": "SEK",
        "asin": "B0GXZSJJ1R", "local_sku": "EU-G-302",
    }
    incoming = build_lingxing_incoming_fields({}, listing)
    assert incoming["status"] == "deleted"
    assert incoming["asin"] == "B0GXZSJJ1R"
    assert incoming["title"] == "Deleted listing title"
    assert incoming["price"] == "201.04"
    assert incoming["currency"] == "SEK"
    assert incoming["description"] == "" and incoming["bullet_points"] == "" and incoming["keywords"] == ""


def test_build_incoming_listing_status_overrides_discoverable():
    parsed = {"title": "P", "asin": "B0TEST00001", "description": "d", "bullet_points": "b",
              "keywords": "k", "currency": "EUR", "price": 9.99, "status": "on_sale"}
    incoming = build_lingxing_incoming_fields(parsed, {"is_delete": 1, "status": 1})
    assert incoming["status"] == "deleted"
    assert incoming["title"] == "P" and incoming["price"] == 9.99 and incoming["currency"] == "EUR"
    # product/search 的 ASIN 优先，不被 Listing 覆盖
    assert incoming["asin"] == "B0TEST00001"


def test_build_incoming_asin_fallback():
    parsed = {"title": "P", "asin": "", "status": "on_sale"}
    listing = {"is_delete": 0, "status": 1, "asin": "B0FROMASIN"}
    assert build_lingxing_incoming_fields(parsed, listing)["asin"] == "B0FROMASIN"


def test_build_incoming_parsed_primary_listing_price_fallback():
    parsed = {"title": "P", "asin": "B0X", "description": "d", "bullet_points": "b", "keywords": "k",
              "currency": "", "price": None, "status": "on_sale"}
    listing = {"is_delete": 0, "status": 1, "item_name": "L",
               "price": "314.97", "currency_code": "MXN"}
    incoming = build_lingxing_incoming_fields(parsed, listing)
    # product/search 缺失价格币种时用 Listing 兜底；标题仍以 product/search 为准
    assert incoming["price"] == "314.97" and incoming["currency"] == "MXN"
    assert incoming["title"] == "P"
    assert incoming["status"] == "on_sale"


def test_build_incoming_highlight_listing_fallback():
    parsed = {"title": "T", "asin": "B0X", "highlight": ""}
    listing = {"is_delete": 0, "status": 1, "item_name": "T",
               "title_differentiation": "Listing Highlight"}
    assert build_lingxing_incoming_fields(parsed, listing)["highlight"] == "Listing Highlight"
    # product/search 有亮点时以 product/search 为准，不用 Listing 覆盖
    parsed2 = {"title": "T", "highlight": "Search Highlight"}
    assert build_lingxing_incoming_fields(parsed2, listing)["highlight"] == "Search Highlight"
    # 没有任何亮点时保持为空
    assert build_lingxing_incoming_fields({}, {"is_delete": 1, "status": 0})["highlight"] == ""


def test_build_incoming_listing_status_zero_is_off_sale():
    incoming = build_lingxing_incoming_fields({}, {"is_delete": 0, "status": 0})
    assert incoming["status"] == "off_sale"


def test_build_incoming_without_listing_uses_parsed_status():
    parsed = {"title": "T", "currency": "USD", "price": 1.0, "status": "off_sale"}
    incoming = build_lingxing_incoming_fields(parsed, None)
    assert incoming["status"] == "off_sale"
    assert incoming["title"] == "T" and incoming["price"] == 1.0
    assert build_lingxing_incoming_fields({}, None)["status"] == ""


def test_deleted_listing_end_to_end_changes():
    existing = {
        "title": "Thirty and Tresty Under havet", "asin": None, "description": "", "bullet_points": "",
        "keywords": "", "currency": "SEK", "price": 199.55, "cost_price": None, "status": "active",
    }
    listing = {"is_delete": 1, "status": 0, "item_name": "Thirty and Tresty Under havet",
               "asin": "B0GXZSJJ1R", "price": "201.04", "currency_code": "SEK"}
    incoming = build_lingxing_incoming_fields({}, listing)
    incoming["cost_price"] = 7.5
    changes = compute_lingxing_info_changes(existing, incoming)
    assert changes["status"] == {"action": "overwrite", "old": "active", "new": "deleted"}
    assert changes["asin"] == {"action": "fill", "old": None, "new": "B0GXZSJJ1R"}
    assert changes["price"] == {"action": "overwrite", "old": 199.55, "new": 201.04}
    assert changes["cost_price"] == {"action": "fill", "old": None, "new": 7.5}
    assert "title" not in changes and "currency" not in changes


# --------------------------------------------------------------------------- #
# 重复清理计划：按 店铺+SKU 唯一，保留最完整行、合并空字段、跳过多店铺/空SKU
# --------------------------------------------------------------------------- #

def _row(rid, pid, store_ids, sku, created, **kw):
    base = {
        "id": rid, "product_id": pid, "store_ids": store_ids, "sku": sku,
        "created_at": created, "title": "", "title_en": "", "description": "",
        "bullet_points": "", "keywords": "", "currency": "", "price": None,
        "cost_price": None, "status": "", "asin": "", "platform_product_id": "",
        "spu": "", "image_url": "", "images": None,
    }
    base.update(kw)
    return base


def test_cleanup_keeps_most_complete_and_merges_missing_fields():
    t1 = datetime(2026, 8, 14, 15, 21, 41)
    t2 = datetime(2026, 8, 14, 15, 21, 42)
    rows = [
        _row(101, 10, [10], "SKU-A", t1, title="Title", price=9.99),
        _row(102, 10, [10], "SKU-A", t2, title="Title", price=9.99,
             currency="USD", status="active"),
        _row(103, 10, [10], "SKU-A", t1, title="", description="desc from loser", status="active"),
    ]
    plan = plan_cleanup(rows)
    assert plan["multi_store_skipped"] == 0
    assert plan["empty_sku_skipped"] == 0
    assert len(plan["groups"]) == 1
    g = plan["groups"][0]
    # 102 字段最完整（title/price/currency/status），即使创建更晚、id 更大也保留
    assert g["keeper_id"] == 102
    assert sorted(g["delete_ids"]) == [101, 103]
    # 空字段从其它重复行合并补全（不覆盖已有值）
    assert g["merged"].get("description") == "desc from loser"
    assert "title" not in g["merged"]
    assert "price" not in g["merged"]


def test_cleanup_tie_breaks_by_created_at_then_id():
    t1 = datetime(2026, 8, 14, 15, 21, 41)
    t2 = datetime(2026, 8, 14, 15, 21, 42)
    rows = [
        _row(501, 10, [10], "SKU-T", t2, title="T", price=1.0),
        _row(502, 10, [10], "SKU-T", t1, title="T", price=1.0),
        _row(503, 10, [10], "SKU-T", t1, title="T", price=1.0),
    ]
    g = plan_cleanup(rows)["groups"][0]
    # 502 与 503 创建时间更早且同分，取 id 更小的 502
    assert g["keeper_id"] == 502
    assert sorted(g["delete_ids"]) == [501, 503]


def test_cleanup_groups_by_store_and_sku_and_flags_cross_product():
    t = datetime(2026, 12, 22, 18, 3, 42)
    rows = [
        _row(201, 1, [175], "EU-G-9999", t, title="A"),
        _row(202, 2, [175], "EU-G-9999", t, title="A"),
        _row(203, 3, [175], "EU-G-0001", t, title="B"),
        _row(204, 4, [176], "EU-G-9999", t, title="C"),
    ]
    plan = plan_cleanup(rows)
    assert len(plan["groups"]) == 1
    g = plan["groups"][0]
    assert g["store_id"] == 175 and g["sku"] == "EU-G-9999"
    assert g["cross_product"] is True
    assert g["keeper_id"] == 201 and g["delete_ids"] == [202]


def test_cleanup_skips_multi_store_and_empty_sku():
    t = datetime(2026, 12, 22, 18, 0, 0)
    rows = [
        _row(301, 1, [57, 58], "SKU-M", t),
        _row(302, 1, [57, 58], "SKU-M", t),
        _row(303, 1, [10], "", t),
        _row(304, 1, [10], "  ", t),
        _row(305, 1, [10], "SKU-OK", t, title="T"),
    ]
    plan = plan_cleanup(rows)
    assert plan["groups"] == []
    assert plan["multi_store_skipped"] == 2
    assert plan["empty_sku_skipped"] == 2


def test_cleanup_no_duplicates():
    t = datetime(2026, 12, 22, 18, 0, 0)
    rows = [
        _row(401, 1, [10], "SKU-1", t, title="A"),
        _row(402, 1, [10], "SKU-2", t, title="B"),
        _row(403, 1, [18], "SKU-1", t, title="C"),
    ]
    plan = plan_cleanup(rows)
    assert plan["groups"] == []
