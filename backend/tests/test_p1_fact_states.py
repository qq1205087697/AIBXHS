# -*- coding: utf-8 -*-
"""P1 商品事实可选流转：三状态 + 572 硬约束 + 占位信息处理的静态/单元测试。

不调用真实模型；覆盖任务书 §2.7 的 A/B/C 三状态的数据流处理。
"""
import json
import os
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

from services.ai_image_service import (  # noqa: E402
    _build_prompt,
    _product_hard_constraints,
    _layout_contract,
)
from services.aplus_fact_card import (  # noqa: E402
    normalize_fact_card,
    render_fact_card,
    validate_fact_card,
)


# ---------- 状态 A：无分析结果 ----------

def test_state_a_placeholder_digits_dropped():
    """占位数字「1」（任务 #122 场景）不得作为商品描述注入提示词。"""
    p = _build_prompt("aplus_advanced", "1", "", "", no_text=True)
    assert "\n1\n" not in p and "商品信息：\n1" not in p
    assert "未提供" in p  # 走参考图兜底


def test_state_a_real_quantity_text_preserved():
    """含文字的数量描述不受纯数字规则影响（§2.5 禁止全局删数字）。"""
    p = _build_prompt("aplus_advanced", "2件装，红色", "", "", no_text=True)
    assert "2件装" in p


def test_state_a_generic_ok():
    """正常商品信息原样进入提示词。"""
    p = _build_prompt("aplus_advanced", "冬季宠物保暖斗篷", "", "", no_text=True)
    assert "冬季宠物保暖斗篷" in p


# ---------- 572 商品硬约束 ----------

FACT_CARD = {
    "product_identity": {
        "name": "冬季宠物保暖连帽斗篷", "category": "宠物服饰",
        "usage": "冬季外出保暖", "target_audience": "宠物主人", "theme": "星星保暖",
    },
    "components": [
        {"id": "c1", "name": "连帽斗篷", "quantity": 1, "color": ["浅蓝"],
         "material": "绒面", "printed_details": ["黄色五角星"], "is_sold_item": True,
         "must_preserve": True},
    ],
    "excluded_objects": ["狗", "猫"],
    "visual_identity": {"theme": "星星保暖", "color_direction": "浅蓝+明黄",
                        "photography_style": "商业场景摄影"},
    "global_requirements": ["商品为画面主体"],
    "coverage_plan": {
        "strategy": "主体优先", "global_quantity_rule": "全套 1 件",
        "zones": [{"zone_id": "z1", "scene_type": "usage", "component_ids": ["c1"]}],
    },
}


def test_hard_constraints_with_fact_card():
    hard = _product_hard_constraints("英欧冬季宠物保暖-蓝星-猫西高地-M", FACT_CARD)
    assert "商品名称（用户确认，不得改写）：英欧冬季宠物保暖-蓝星-猫西高地-M" in hard
    assert "连帽斗篷×1" in hard
    assert "禁止出现的对象" in hard and "狗" in hard


def test_hard_constraints_generic_when_no_card():
    hard = _product_hard_constraints("", None)
    assert "以参考图实际商品为准" in hard
    assert "不得自行命名商品" in hard
    assert "商品名称（用户确认" not in hard


def test_append_contract_merges_hard_constraints():
    """append 契约 = 版式契约 + 商品硬约束（submit 快照同款合并逻辑）。"""
    lay = {
        "key": "preset:left_text_right_image",
        "structure": "左侧约40%为干净的留白区；右侧约60%为商品场景大图。",
        "zones": [{"x": 0, "y": 0, "w": 0.4, "h": 1, "t": "txt"},
                  {"x": 0.4, "y": 0, "w": 0.6, "h": 1, "t": "img"}],
    }
    contract = _layout_contract(lay, "aplus_advanced", True)
    hard = _product_hard_constraints("测试商品名", FACT_CARD)
    merged = f"{contract}\n\n{hard}"
    assert "【最终版式约束" in merged
    assert "【商品硬约束（PE 输出之后追加" in merged
    assert "连帽斗篷×1" in merged


# ---------- 状态 B：外部分析结果（事实卡） ----------

def test_state_b_fact_card_validate_and_render():
    errors = validate_fact_card(FACT_CARD)
    assert errors == [], errors
    card = normalize_fact_card(FACT_CARD)
    text = render_fact_card(card)
    assert "组件清单" in text and "连帽斗篷 ×1" in text


def test_state_b_build_prompt_uses_fact_card():
    card = normalize_fact_card(FACT_CARD)
    p = _build_prompt("aplus_advanced", render_fact_card(card), "", "",
                      no_text=True, fact_card=card)
    assert "结构化商品事实卡" in p


# ---------- 状态 C：分析失败降级 ----------

def test_state_c_invalid_fact_card_does_not_crash_render():
    """非法事实卡：校验返回错误列表而非抛异常（提交层拒绝、线程层降级的前提）。"""
    errors = validate_fact_card({"components": "not-a-list"})
    assert errors and "缺少字段" in errors[0]


def test_state_c_merge_facts_user_priority():
    """relay 分析失败/无结果时保留用户信息；分析成功时不覆盖用户字段。"""
    from services.ai_image_service import _merge_facts

    assert _merge_facts("用户信息", "") == "用户信息"          # 分析无结果
    merged = _merge_facts("品名：A斗篷\n", "品名：B斗篷\n材质：绒面")
    assert "A斗篷" in merged and "B斗篷" not in merged        # 用户字段优先
    assert "材质：绒面" in merged                             # 只补用户没写的


def test_banner_prompt_has_no_hard_constraints():
    """banner 分支不受商品硬约束影响（§3.7 分支隔离）。"""
    p = _build_prompt("aplus_banner", "x", "", "", no_text=True, brand_name="MyBrand")
    assert "商品硬约束" not in p


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"[OK] {name}")
            except AssertionError as e:
                fails += 1
                print(f"[FAIL] {name}: {e}")
            except Exception as e:  # noqa: BLE001
                fails += 1
                print(f"[ERROR] {name}: {type(e).__name__}: {e}")
    print(f"\n结论：{'PASS' if fails == 0 else f'FAIL({fails})'}")
    sys.exit(0 if fails == 0 else 1)
