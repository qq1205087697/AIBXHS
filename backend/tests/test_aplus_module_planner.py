# -*- coding: utf-8 -*-
"""A+ 第三阶段三锁规划层回归（纯函数，不触网不写库）"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import aplus_module_planner as P  # noqa: E402


def _card():
    return {
        "product_identity": {
            "name": "维京腰包", "category": "服饰配件", "usage": "中世纪主题装扮",
            "target_audience": "成人", "theme": "中世纪",
        },
        "components": [
            {"id": "pouch", "name": "翻盖腰包", "quantity": 1,
             "color": ["棕色"], "material": "皮革", "printed_details": [],
             "is_sold_item": True, "must_preserve": True},
            {"id": "belt", "name": "长皮带", "quantity": 1,
             "color": ["棕色"], "material": "皮革", "printed_details": [],
             "is_sold_item": True, "must_preserve": True},
            {"id": "bracer", "name": "交叉绑带护腕", "quantity": 2,
             "color": ["棕色"], "material": "皮革", "printed_details": [],
             "is_sold_item": True, "must_preserve": True},
            {"id": "gift", "name": "赠品礼品", "quantity": 1,
             "color": [], "material": "", "printed_details": [],
             "is_sold_item": False, "must_preserve": False},
        ],
        "excluded_objects": ["真人面部", "任何文字"],
        "visual_identity": {
            "theme": "中世纪", "color_direction": "棕色皮革+墨绿",
            "photography_style": "商业节庆摄影",
        },
    }


def test_module_plan_three_distinct_tasks():
    plan = P.build_module_plan()
    assert [m["kind"] for m in plan] == ["hero", "lifestyle", "detail"]
    assert len({m["task"] for m in plan}) == 3
    assert len({m["brief"] for m in plan}) == 3


def test_module_plan_unknown_kind_ignored():
    plan = P.build_module_plan(["hero", "bogus", "detail"])
    assert [m["kind"] for m in plan] == ["hero", "detail"]


def test_identity_lock_only_sold_items_and_counts():
    il = P.build_identity_lock(_card(), "维京腰包")
    assert il["name"] == "维京腰包"
    assert len(il["parts"]) == 3
    assert any("交叉绑带护腕×2" in p for p in il["parts"])
    assert not any("赠品礼品" in p for p in il["parts"])


def test_identity_lock_never_invents_unknown_fields():
    il = P.build_identity_lock(_card())
    assert il["proportions"] == ""
    assert il["surface_finish"] == ""
    assert il["print_placement"] == ""
    text = P.render_identity_lock(il)
    assert "主体比例" not in text
    assert "不得增减" in text
    empty_text = P.render_identity_lock(P.build_identity_lock({}, ""))
    assert "一律不得编造" in empty_text


def test_identity_lock_optional_fields_when_confirmed():
    card = _card()
    card["visual_identity_lock"] = {
        "proportions": "翻盖为正方形、包身略窄",
        "surface_finish": "哑光做旧 leather",
        "print_placement": "无印刷",
    }
    text = P.render_identity_lock(P.build_identity_lock(card))
    assert "翻盖为正方形" in text
    assert "哑光做旧" in text


def test_identity_lock_into_contract_verbatim():
    il = P.build_identity_lock(_card(), "维京腰包")
    sl = P.build_style_lock(_card(), None)
    contract = P.build_contract_text(il, sl)
    identity_text = P.render_identity_lock(il)
    assert identity_text in contract
    assert "翻盖腰包×1" in contract
    assert "商品身份锁" in contract


def test_style_lock_shared_across_all_modules():
    card = _card()
    art = {"lighting": "暖调烛光", "scene": "石堡", "category_label": "服饰"}
    sl = P.build_style_lock(card, art)
    c1 = P.build_contract_text(P.build_identity_lock(card), sl)
    c2 = P.build_contract_text(P.build_identity_lock(card), sl)
    assert c1 == c2
    assert "暖调烛光" in c1
    assert "同一 A+ 任务所有图片共用" in c1


def test_style_lock_no_seq_rotation():
    card = _card()
    art = {"lighting": "暖调烛光", "scene": "石堡"}
    sls = [P.build_style_lock(card, art) for _ in range(3)]
    assert sls[0] == sls[1] == sls[2]
    assert "seq" not in P.build_style_lock.__code__.co_varnames


def test_style_lock_fallback_when_no_art_direction():
    text = P.render_style_lock(P.build_style_lock({}, None))
    assert "以参考图为准" in text
    assert "风格体系必须统一" in text


def test_module_briefs_are_independent():
    il = P.build_identity_lock(_card(), "维京腰包")
    briefs = [P.build_module_brief_text(m, il) for m in P.build_module_plan()]
    assert len(set(briefs)) == 3
    assert "全景英雄图" in briefs[0]
    assert "真实使用场景" in briefs[1]
    assert "结构与材质特写" in briefs[2]


def test_brief_does_not_carry_identity_invariants():
    il = P.build_identity_lock(_card(), "维京腰包")
    brief = P.build_module_brief_text(P.build_module_plan()[0], il)
    assert "翻盖腰包×1" not in brief
    assert "不得改变商品本身" in brief


def test_output_contract_hard_rules():
    contract = P.build_contract_text(
        P.build_identity_lock(_card()), P.build_style_lock(_card(), None)
    )
    assert "1464×600" in contract
    assert "安全区" in contract
    assert "不出现任何文字" in contract
    assert "最高优先级" in contract


def test_unknown_product_name_not_named():
    text = P.render_identity_lock(P.build_identity_lock({}, ""))
    assert "不得自行命名商品" in text
