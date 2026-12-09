# -*- coding: utf-8 -*-
"""A+ Page Planner 单测：v3 解析 / 后端硬过滤复核 / Prompt Compiler / 覆盖校验。"""
import sys

sys.path.insert(0, ".")

from services import aplus_page_planner as PP

CANVAS = {"width": 1464, "height": 600, "ratio": "21:9"}

_M1 = (
    "[模块一]：全套组成总览｜role=components_display｜x=0 y=0 w=40 h=100\n"
    "module_strategy：whats_included(主)\n"
    "marketing_purpose：全套组成总览，逐件展示全部组件\n"
    "product_components：小熊×1、木马×1、彩虹×1、球形插牌×5、花朵插牌×3\n"
    "required_evidence：全部组件完整且数量分组正确\n"
    "scene：甜品台左侧实景，气球花艺陈设\n"
    "visual_subject：全部组件逐件立于台面带真实接触阴影\n"
    "composition：组件群像构图，主次分明，装入圆角白框卡片\n"
    "camera：【平视微俯】35mm 浅景深\n"
    "lighting：柔光自左上\n"
    "color：腮红粉+奶油白\n"
    "subject_position：组件位于模块中央，完整可见\n"
    "text_policy：无文字（预留标题位负空间于右上）\n"
    "safe_area：四边5%安全区\n"
    "forbidden_content：文字、价格、竞品\n")
_M2 = (
    "[模块二]：蛋糕使用场景｜role=main_visual｜x=40 y=0 w=60 h=100\n"
    "module_strategy：lifestyle_use_cases(辅)\n"
    "marketing_purpose：展示装饰件插在蛋糕上的真实使用效果\n"
    "product_components：小熊×1、球形插牌×5、花朵插牌×3\n"
    "required_evidence：插签插入蛋糕的使用状态\n"
    "scene：甜品台中央蛋糕特写实景\n"
    "visual_subject：装饰插签插入双层蛋糕顶部（使用状态）\n"
    "composition：大卡片居中微旋4度带投影\n"
    "camera：【平视】50mm 浅景深\n"
    "lighting：柔光自左上\n"
    "color：奶油白+粉色\n"
    "subject_position：蛋糕居中完整可见\n"
    "text_policy：无文字（负空间位于顶部）\n"
    "safe_area：四边5%安全区\n"
    "forbidden_content：文字、水印\n")


def _v3_text() -> str:
    return (
        "【商品卡】\n"
        "[品名]：粉色小熊蛋糕装饰 7 件套（Bear Cake Topper Set）\n"
        "[品类]：派对蛋糕装饰 > 蛋糕插牌\n"
        "[颜色]：粉色、奶油白、棕色\n"
        "[材质]：食品级软胶（疑似，待确认）\n"
        "[组件]：小熊×1、木马×1、彩虹×1、球形插牌×5、花朵插牌×3\n"
        "[核心卖点]：造型可爱可重复使用；适配6-8寸蛋糕\n"
        "[使用方式]：球形插牌与花朵插牌均为细长杆结构，使用时插入蛋糕顶部\n"
        "[使用场景]：儿童生日派对、家庭烘焙\n"
        "[待确认]：尺寸未提供\n\n"
        "【策略评分】\n"
        "方案名：全套陈列与场景使用（Warm Studio）\n"
        "主策略：whats_included\n"
        "策略得分：92\n"
        "评分依据：[组件]列出完整组件清单，[使用方式]明确插接关系，套装展示证据充分\n"
        "证据引用：[组件]、[使用方式]、[核心卖点]\n"
        "缺失证据：无\n"
        "辅助策略：lifestyle_use_cases\n"
        "过滤说明：size_compatibility(缺少真实尺寸数据)\n"
        "策略得分表：whats_included:92 lifestyle_use_cases:85 feature_detail_proof:78 "
        "value_proposition:80 size_compatibility:40 howto_diy:60 problem_solution:55 "
        "comparison_selection:30 emotional_gifting:70 brand_story:20\n"
        "营销目标：让买家一眼看到全部组件与组合使用效果\n"
        "消费者需求：确认买到的是什么、怎么用\n"
        "方案摘要：套装总览与蛋糕使用场景双层叙事\n"
        "内容叙事：全套总览 → 使用状态 → 文案留白\n\n"
        "【模块规划】\n"
        "风格锁：色彩体系=腮红粉+奶油白+暖棕；光线=柔和窗光自左上；背景家族=儿童生日甜品台实景；"
        "摄影风格=专业电商摄影；情绪基调=温馨欢快；相机风格=35mm浅景深\n"
        "布局类型：asymmetric_grid\n" + _M1 + _M2 +
        "【coverage_plan】\n"
        "覆盖映射：商品主体→模块二；组件数量→模块一；使用方式→模块二；尺寸→无数据(unknown)\n"
        "重复检查：模块一为单体陈列、模块二为使用状态，已差异化\n"
        "缺失提示：尺寸数据缺失（unknown）")


class TestParsePlanV3:
    def test_full_parse(self):
        d, errs = PP.parse_plan_v3(_v3_text(), CANVAS)
        assert errs == []
        assert d["strategy"] == "whats_included"
        assert d["strategy_score"] == 92
        assert d["aux_strategy"] == "lifestyle_use_cases"
        assert "组件" in "、".join(d["evidence_refs"])
        assert len(d["strategy_scores"]) == 10
        assert d["score_reason"]
        comps = d["components"]
        assert len(comps) == 5
        assert {"name": "小熊", "quantity": 1} in comps
        assert {"name": "球形插牌", "quantity": 5} in comps
        assert len(d["module_plan"]) == 2
        m1 = d["module_plan"][0]
        assert m1["module_id"] == "module_01"
        assert m1["role"] == "components_display"
        assert m1["x_percent"] == 0 and m1["width_percent"] == 40
        for f in PP.MODULE_REQUIRED_FIELDS:
            assert str(m1.get(f) or "").strip(), f"模块一缺少字段 {f}"
        assert "细长杆" in d["page_plan"]["usage_line"]
        assert "覆盖映射" in d["page_plan"]["coverage_plan"]
        assert d["final_prompt"] == ""  # 由编译器生成

    def test_missing_sections(self):
        text = _v3_text().split("【模块规划】")[0]
        d, errs = PP.parse_plan_v3(text, CANVAS)
        assert any("缺少【模块规划】段" in e for e in errs)
        assert any("缺少【coverage_plan】段" in e for e in errs)

    def test_missing_module_fields(self):
        text = _v3_text().replace("camera：【平视微俯】35mm 浅景深\n", "")
        d, errs = PP.parse_plan_v3(text, CANVAS)
        assert any("缺少字段" in e and "camera" in e for e in errs)

    def test_too_many_modules(self):
        text = _v3_text().replace(
            "[模块二]：蛋糕使用场景｜role=main_visual｜x=40 y=0 w=60 h=100\n",
            "[模块二]：A｜role=main_visual｜x=40 y=0 w=20 h=100\n"
            "[模块三]：B｜role=feature_details｜x=60 y=0 w=20 h=100\n"
            "[模块四]：C｜role=copy_space｜x=80 y=0 w=20 h=100\n"
            "[模块五]：D｜role=main_visual｜x=10 y=0 w=20 h=100\n")
        _, errs = PP.parse_plan_v3(text, CANVAS)
        assert any("上限" in e for e in errs)


class TestBackendStrategyCheck:
    def _design(self, fact: str = "组件：小熊×1；核心卖点：造型可爱"):
        from tests.test_aplus_gpt_design import _design
        d = _design()
        d["product_facts"] = [{"fact": fact, "source": "design_text"}]
        d["components"] = [{"name": "小熊", "quantity": 1}]
        return d

    def test_whats_included_requires_components(self):
        d = self._design()
        d["components"] = []
        assert PP.backend_strategy_check("whats_included", d) is not None
        assert PP.backend_strategy_check("whats_included", self._design()) is None

    def test_size_requires_real_data(self):
        assert PP.backend_strategy_check("size_compatibility", self._design()) is not None
        assert PP.backend_strategy_check(
            "size_compatibility", self._design("组件：小熊×1；尺寸：直径15cm")) is None

    def test_comparison_requires_evidence(self):
        assert PP.backend_strategy_check("comparison_selection", self._design()) is not None
        assert PP.backend_strategy_check(
            "comparison_selection", self._design("组件：小熊×1；对比：与普通插牌的杆长差异")) is None

    def test_brand_story_requires_material(self):
        assert PP.backend_strategy_check("brand_story", self._design()) is not None
        assert PP.backend_strategy_check(
            "brand_story", self._design("组件：小熊×1；品牌：XX Party 品牌故事")) is None

    def test_value_proposition_requires_facts(self):
        d = self._design(fact="组件：小熊×1")
        assert PP.backend_strategy_check("value_proposition", d) is not None
        assert PP.backend_strategy_check("value_proposition", self._design()) is None


class TestCompilePrompt:
    def test_compiled_prompt_structure(self):
        d, errs = PP.parse_plan_v3(_v3_text(), CANVAS)
        assert errs == []
        fp = PP.compile_prompt(d, CANVAS, text_mode_no_text=True)
        for marker in ("【画布规格】", "【商品身份锁】", "【视觉风格基线】", "【统一风格】",
                       "【分区一】", "【内容】", "【文字区说明】", "【负面约束】"):
            assert marker in fp, f"缺少 {marker}"
        assert "1464×600" in fp
        assert "小熊×1" in fp            # 组件清单进身份锁
        assert "细长杆" in fp            # 使用方式进身份锁
        assert "平视微俯" in fp          # 模块 camera 视角标注
        assert "全套组成总览" in fp      # 模块标题进分区行
        assert len(fp) >= 400

    def test_text_mode_affects_typography_layer(self):
        d, _ = PP.parse_plan_v3(_v3_text(), CANVAS)
        no_text_fp = PP.compile_prompt(d, CANVAS, text_mode_no_text=True)
        with_text_fp = PP.compile_prompt(d, CANVAS, text_mode_no_text=False)
        assert "干净的文案负空间" in no_text_fp
        assert "大标题+副标题" in with_text_fp


class TestValidatePagePlan:
    def _compiled_design(self):
        d, errs = PP.parse_plan_v3(_v3_text(), CANVAS)
        assert errs == []
        d["final_prompt"] = PP.compile_prompt(d, CANVAS, text_mode_no_text=True)
        return d

    def test_valid_plan_passes(self):
        assert PP.validate_page_plan(self._compiled_design(), CANVAS) == []

    def test_component_coverage_check(self):
        d = self._compiled_design()
        d["components"] = [{"name": "不存在的配件", "quantity": 1},
                           {"name": "小熊", "quantity": 1}]
        errs = PP.validate_page_plan(d, CANVAS, components_min=1)
        assert any("未在任何模块中覆盖" in e for e in errs)

    def test_duplicate_purpose_fails(self):
        d, _ = PP.parse_plan_v3(_v3_text(), CANVAS)
        d["final_prompt"] = PP.compile_prompt(d, CANVAS, text_mode_no_text=True)
        d["module_plan"][1]["marketing_purpose"] = \
            d["module_plan"][0]["marketing_purpose"]
        errs = PP.validate_page_plan(d, CANVAS)
        assert any("重复表达" in e for e in errs)
