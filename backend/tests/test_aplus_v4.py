# -*- coding: utf-8 -*-
"""A+ v4（第六阶段：图片类型纠偏）单测：banner/module 解析与编译器。"""
import sys

sys.path.insert(0, ".")

from services import aplus_page_planner as PP
from services.aplus_gpt_design import _validate_design

BANNER_CANVAS = {"aplus_type": "aplus_advanced", "width": 1464, "height": 600, "ratio": "21:9"}
MODULE_CANVAS = {"aplus_type": "aplus_normal", "width": 970, "height": 600, "ratio": "16:9"}


def _head() -> str:
    return (
        "【商品卡】\n"
        "[品名]：粉色小熊蛋糕装饰 7 件套（Bear Cake Topper Set）\n"
        "[品类]：派对蛋糕装饰 > 蛋糕插牌\n"
        "[颜色]：粉色、奶油白、棕色\n"
        "[组件]：小熊×1、木马×1、彩虹×1、球形插牌×5、花朵插牌×3\n"
        "[核心卖点]：造型可爱可重复使用；适配6-8寸蛋糕\n"
        "[使用方式]：球形插牌与花朵插牌均为细长杆结构，使用时插入蛋糕顶部；"
        "小熊、木马与彩虹为摆件，摆放在蛋糕层级或旁边\n"
        "[使用场景]：儿童生日派对\n"
        "[待确认]：尺寸未提供\n\n"
        "【策略评分】\n"
        "方案名：暖色甜品台（Warm Studio）\n"
        "主策略：whats_included\n"
        "策略得分：92\n"
        "评分依据：[组件]与[使用方式]完整，套装证明证据充分\n"
        "证据引用：[组件]、[使用方式]\n"
        "缺失证据：无\n"
        "辅助策略：lifestyle_use_cases\n"
        "过滤说明：brand_story(缺少品牌资料)\n"
        "策略得分表：whats_included:92 lifestyle_use_cases:86 feature_detail_proof:78 "
        "value_proposition:80 size_compatibility:40 howto_diy:60 problem_solution:55 "
        "comparison_selection:30 emotional_gifting:70 brand_story:20\n"
        "营销目标：让买家一眼看到全部组件与组合使用效果\n"
        "消费者需求：确认买到的是什么、怎么用\n"
        "方案摘要：套装总览与蛋糕使用场景双层叙事\n"
        "内容叙事：全套总览 → 使用状态 → 文案留白\n\n"
    )


def _v4_banner_text() -> str:
    return _head() + (
        "【画面设计】\n"
        "[设计一]：whats_included(主)\n"
        "图片类型：banner\n"
        "目标尺寸：1464×600\n"
        "画面主题：一套蛋糕装饰插签，把普通蛋糕变成完整的儿童生日甜品台主角\n"
        "商品展示：泰迪熊、木马、彩虹摆件环绕蛋糕层级摆放，10 支细长杆球形与花朵插签已插入蛋糕顶部\n"
        "场景设计：布置完成的儿童生日甜品台实景，粉色织物与气球陈设，窗光氛围，景深自然\n"
        "整体构图：完成态蛋糕居中偏右为视觉重心，摆件环绕其左侧与后侧，左上保留标题位负空间，无独立卡片拼贴\n"
        "摄影风格：专业电商静物摄影，平视微俯，50mm 浅景深，唯一柔光自左上，接触阴影真实\n"
        "文字模式：无文字（左上保留标题位负空间，负空间不超过画布 15%）\n"
        "辅助视觉：无\n"
        "商品约束：以参考图为准\n"
        "禁止内容：文字水印、价格标签、无关道具")


def _v4_module_text(sheets: int = 2) -> str:
    objs = []
    specs = [
        ("whats_included(主)", "module", "970×600",
         "一张独立图片完整展示套装的全部组成与数量",
         "泰迪熊×1、木马×1、彩虹×1、球形插牌×5、花朵插牌×3 逐件立于奶油白台面",
         "奶油白背景前的组件陈列摄影，等距排列带真实接触阴影",
         "水平平视，40mm，深景深保证每件清晰"),
        ("lifestyle_use_cases(辅)", "module", "970×600",
         "展示装饰件插入蛋糕后的真实使用效果",
         "双层蛋糕顶部插满球形与花朵插签，小熊坐于蛋糕旁",
         "生日派对餐桌实景，虚化的宾客与气球",
         "平视微俯，50mm 浅景深，柔光自左上"),
    ]
    cn = ["一", "二", "三", "四"]
    for i in range(min(sheets, len(specs))):
        st, it, sz, theme, disp, scene, photo = specs[i]
        objs.append(
            f"[设计{cn[i]}]：{st}\n"
            f"图片类型：{it}\n目标尺寸：{sz}\n"
            f"画面主题：{theme}\n"
            f"商品展示：{disp}\n"
            f"场景设计：{scene}\n"
            f"整体构图：单幅连续画面，主体居中完整可见，边缘安全区 5%\n"
            f"摄影风格：{photo}\n"
            "文字模式：无文字（顶部保留标题位负空间）\n"
            "辅助视觉：无\n"
            "商品约束：以参考图为准\n"
            "禁止内容：文字水印、价格\n")
    return _head() + "【画面设计】\n" + "\n".join(objs)


class TestParseDesignV4Banner:
    def test_banner_single_object(self):
        d, errs = PP.parse_design_v4(_v4_banner_text(), BANNER_CANVAS)
        assert errs == []
        assert d["strategy"] == "whats_included"
        assert len(d["design_objects"]) == 1
        o = d["design_objects"][0]
        assert o["图片类型"] == "banner"
        assert o["目标尺寸"] == "1464×600"
        assert "细长杆" in d["page_plan"]["usage_line"]
        fp = PP.compile_banner_prompt(o, d, BANNER_CANVAS, no_text=True)
        d["final_prompt"] = fp
        assert "【整体主题】" in fp and "【商品约束】" in fp
        assert "1464×600" in fp
        assert "小熊×1" in fp and "细长杆" in fp
        assert "印刷文字" in fp  # 商品自带印刷文字保留条款
        assert len(fp) < 900  # 精简目标（300~600 初始目标，含约束段上限）
        d["image_type"] = "banner"
        assert _validate_design(d, BANNER_CANVAS) == []


class TestParseDesignV4Module:
    def test_module_group(self):
        d, errs = PP.parse_design_v4(_v4_module_text(2), MODULE_CANVAS)
        assert errs == []
        assert len(d["design_objects"]) == 2
        prompts = [PP.compile_module_prompt(o, d, MODULE_CANVAS, no_text=True)
                   for o in d["design_objects"]]
        d["sheet_prompts"] = prompts
        d["final_prompt"] = prompts[0]
        d["image_type"] = "module"
        assert len(prompts) == 2
        for p in prompts:
            for mk in ("【模块策略】", "【展示目标】", "【商品内容】", "【使用场景】",
                       "【画面构图】", "【视觉风格】", "【文字模式】", "【商品约束】"):
                assert mk in p
            assert "970×600" in p
        # 两张图营销任务不重复
        assert "全部组成" in prompts[0] or "组件" in prompts[0]
        assert "插入蛋糕" in prompts[1]
        assert _validate_design(d, MODULE_CANVAS) == []

    def test_object_count_mismatch_reported_by_caller(self):
        """普通A+ 张数与对象数不一致由 design_aplus 上报（此处只验证解析不限制数量）。"""
        d, errs = PP.parse_design_v4(_v4_module_text(1), MODULE_CANVAS)
        assert errs == []
        assert len(d["design_objects"]) == 1
