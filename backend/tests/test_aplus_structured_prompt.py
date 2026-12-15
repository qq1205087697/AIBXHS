# -*- coding: utf-8 -*-
"""A+ 板块化提示词构造器单测。"""
import sys

sys.path.insert(0, ".")

from services.aplus_structured_prompt import build_structured_prompt

BS = {"country": "US 美国", "language": "英语", "platform": "亚马逊"}


class TestStructuredPrompt:
    def test_with_product_info_anchors_pe(self):
        p = build_structured_prompt(
            "品名：海洋主题派对爆米花盒\n颜色：白色、蓝色\n核心卖点：海洋主题彩色插画",
            BS, no_text=True)
        assert "不得重新识别或改写商品" in p
        assert "海洋主题派对爆米花盒" in p
        # 无分析指令不应出现
        assert "请先根据参考图识别商品" not in p

    def test_without_info_instructs_pe_identify(self):
        p = build_structured_prompt("", BS, no_text=True)
        assert "请先根据参考图识别商品" in p
        assert "不得编造" in p

    def test_digit_only_info_treated_as_missing(self):
        p = build_structured_prompt("12345", BS, no_text=True)
        assert "请先根据参考图识别商品" in p

    def test_premium_definition_present(self):
        p = build_structured_prompt("", BS, no_text=True)
        assert "高级A+（Premium A+）" in p
        assert "1464×600" in p
        assert "600×450" in p  # 移动端适配
        assert "最多 7 个富媒体模块" in p
        assert "绝非白底棚拍" in p  # 反白底陈列红线
        assert "不得出现价格" in p  # 内容红线

    def test_five_sections_present(self):
        p = build_structured_prompt("", BS, no_text=True)
        for s in ("[主视觉板块]", "[卖点板块]", "[场景板块]", "[细节板块]", "[留白板块]"):
            assert s in p

    def test_no_text_mode_reserves_whitespace(self):
        p = build_structured_prompt("", BS, no_text=True)
        assert "禁止：画面内出现任何可读的文字" in p
        assert "必须预留干净整块的文案负空间" in p

    def test_text_mode_allows_copy(self):
        p = build_structured_prompt("", BS, no_text=False)
        assert "画面可出现排版文字" in p
        assert "禁止：画面内出现任何可读的文字" not in p

    def test_extra_prompt_included(self):
        p = build_structured_prompt("", BS, extra="左侧留出蛋糕摆放空间", no_text=True)
        assert "【附加要求】左侧留出蛋糕摆放空间" in p

    def test_brand_line_embedded(self):
        p = build_structured_prompt("", BS, no_text=True)
        assert "目标市场 US 美国" in p
        assert "画面文字语言 英语" in p
        assert "发布平台 亚马逊" in p

    def test_brand_defaults_when_missing(self):
        p = build_structured_prompt("", None, no_text=True)
        assert "目标市场 US 美国" in p  # 与主链路 DEFAULT_BRAND_SETTINGS 一致

    def test_no_layout_terms(self):
        """排版不传入：不得出现版式坐标/分栏条款。"""
        p = build_structured_prompt("", BS, no_text=True)
        assert "zones" not in p.lower()
        assert "版式" not in p
