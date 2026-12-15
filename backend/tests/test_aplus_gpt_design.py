# -*- coding: utf-8 -*-
"""A+ GPT 设计器单测：校验引擎 / 策略池 / JSON 提取 / 单方案设计流程（GPT 调用 mock）。"""
import json
import sys

sys.path.insert(0, ".")

import pytest

from services import aplus_gpt_design as D
from services import ai_creation_service as ACS


# ---------- 策略池 ----------

class TestStrategyPool:
    def test_pool_shape(self):
        assert len(D.STRATEGY_POOL) == 10
        keys = [s["key"] for s in D.STRATEGY_POOL]
        assert len(keys) == len(set(keys))
        assert len([s for s in D.STRATEGY_POOL if s["type"] == "core"]) == 8
        assert len([s for s in D.STRATEGY_POOL if s["type"] == "conditional"]) == 2

    def test_layout_types(self):
        assert len(D.LAYOUT_TYPES) == 8


# ---------- 布局校验 ----------

def _region(rid="region_01", role="main_visual", x=0, y=0, w=55, h=100,
            text="", bg="scene"):
    return {"region_id": rid, "role": role, "x_percent": x, "y_percent": y,
            "width_percent": w, "height_percent": h,
            "visual_content": "【平视微俯】商品置于台面中央，背景虚化，柔光自左上。",
            "text_content": text, "product_position": "", "background": bg,
            "connection": ""}


def _layout(regions):
    return {"layout_type": "split_layout", "canvas_width": 1464, "canvas_height": 600,
            "canvas_ratio": "21:9", "visual_hierarchy": ["main_product"],
            "regions": regions}


CANVAS = {"width": 1464, "height": 600}


class TestLayoutValidation:
    def test_valid_split_layout_passes(self):
        regions = [
            _region("region_01", "main_visual", 0, 0, 55, 100),
            _region("region_02", "feature_details", 55, 0, 45, 100, text="feature copy"),
        ]
        assert D._validate_layout(_layout(regions), CANVAS) == []

    def test_out_of_canvas_fails(self):
        regions = [_region("region_01", "main_visual", 60, 0, 55, 100)]
        errs = D._validate_layout(_layout(regions), CANVAS)
        assert any("越出画布" in e for e in errs)

    def test_zero_size_fails(self):
        regions = [_region("region_01", "main_visual", 0, 0, 0, 100)]
        errs = D._validate_layout(_layout(regions), CANVAS)
        assert any("大于 0" in e for e in errs)

    def test_canvas_mismatch_fails(self):
        lay = _layout([_region()])
        lay["canvas_width"] = 999
        errs = D._validate_layout(lay, CANVAS)
        assert any("不一致" in e for e in errs)

    def test_severe_overlap_fails(self):
        regions = [
            _region("region_01", "main_visual", 0, 0, 55, 100),
            _region("region_02", "feature_details", 5, 0, 55, 100),
        ]
        errs = D._validate_layout(_layout(regions), CANVAS)
        assert any("严重重叠" in e for e in errs)

    def test_text_covering_product_fails(self):
        # 文字区覆盖商品主区域 80%
        regions = [
            _region("region_01", "main_visual", 0, 0, 50, 100),
            _region("region_02", "copy_block", 10, 0, 30, 100, text="headline"),
        ]
        errs = D._validate_layout(_layout(regions), CANVAS)
        assert any("遮挡" in e for e in errs)

    def test_tiny_text_region_fails(self):
        regions = [
            _region("region_01", "main_visual", 0, 0, 90, 100),
            _region("region_02", "copy_block", 90, 0, 10, 5, text="headline"),
        ]
        errs = D._validate_layout(_layout(regions), CANVAS)
        assert any("文字区域空间不足" in e for e in errs)

    def test_large_whitespace_fails(self):
        regions = [_region("region_01", "main_visual", 0, 0, 40, 60)]
        errs = D._validate_layout(_layout(regions), CANVAS)
        assert any("大面积空白" in e for e in errs)

    def test_unknown_layout_type_fails(self):
        lay = _layout([_region()])
        lay["layout_type"] = "magic_layout"
        errs = D._validate_layout(lay, CANVAS)
        assert any("8 种布局" in e for e in errs)


# ---------- 设计对象校验 ----------

def _design(**over):
    fp = (
        "【画布规格】1464×600（21:9），亚马逊高级A+横幅，单幅连贯的整体商业设计。\n"
        "【商品身份锁】以参考图商品为唯一依据：逐项锁定件数/组成/每件颜色/图案印刷/造型结构/材质外观/比例姿态；"
        "不得重新设计、不得替换、不得增删组件、不得重复。\n"
        "【视觉风格基线】背景层=布置好的生日甜品台实景（气球花艺桌布陈设，窗光氛围）；"
        "卡片层=3 张圆角白框照片卡片（主卡放蛋糕整体、两小卡放装饰件特写，微旋 3~5 度带柔和投影错落叠放）；"
        "排版层=左侧留白处排版标题与副标题（文案来自商品卖点）；色彩呼应=粉色系出现在气球与花艺中。\n"
        "【统一风格】奶油粉与暖白色系，柔和自然光自左上方，浅景深，专业电商摄影质感，各分区背景与台面无缝衔接。\n"
        "【分区一】主视觉 | 画面左侧约55%×100%\n"
        "【内容】：【平视微俯】主照片卡片压在甜品台背景之上，卡内蛋糕完整可见且构成全套组成总览，"
        "糖霜纹理清晰，卡片微旋 4 度带柔和投影，背景为虚化的烘焙厨房，柔光自左上落在商品上，与右侧分区共享光线方向。\n"
        "【分区二】卖点陈列 | 画面右侧约45%×100%\n"
        "【内容】：【平视】两张小卡片错落叠放，卡内装饰件逐件完整呈现并带真实接触阴影，绝不悬浮，"
        "卡片边缘压过背景陈设，右上预留干净的排版负空间。\n"
        "【负面约束】禁止：修改商品外观/替换商品/增删组件/改变颜色图案印刷/出现任何文字字母水印（排版层文案除外）/"
        "商品平铺陈列照/混乱拼贴/普通廉价场景照。"
    )
    d = {
        "concept_name": "细节展示方案",
        "strategy": "feature_detail_proof",
        "strategy_score": 88,
        "strategy_scores": {},
        "marketing_objective": "展示真实结构与材质",
        "target_customer_need": "了解商品做工",
        "concept_summary": "结构细节展示方案",
        "product_facts": [{"fact": "蛋糕装饰件 7 件套", "source": "image_visible"}],
        "verified_claims": [],
        "unknown_information": [],
        "content_narrative": ["整体外观", "材质细节", "功能证明"],
        "module_plan": [{"module_id": "module_01", "module_type": "feature",
                         "title": "细节", "content": "材质特写"}],
        "layout_plan": _layout([
            _region("region_01", "main_visual", 0, 0, 55, 100),
            _region("region_02", "feature_details", 55, 0, 45, 100, text="copy"),
        ]),
        "final_prompt": fp,
    }
    d.update(over)
    return d


class TestDesignValidation:
    def test_valid_design_passes(self):
        assert D._validate_design(_design(), CANVAS) == []

    def test_unknown_strategy_fails(self):
        errs = D._validate_design(_design(strategy="magic"), CANVAS)
        assert any("策略池" in e for e in errs)

    def test_multi_concept_forbidden(self):
        errs = D._validate_design(_design(concepts=[1, 2, 3]), CANVAS)
        assert any("禁止输出多方案" in e for e in errs)

    def test_short_final_prompt_fails(self):
        errs = D._validate_design(_design(final_prompt="too short"), CANVAS)
        assert any("final_prompt 过短" in e for e in errs)

    def test_missing_identity_lock_fails(self):
        d = _design()
        d["final_prompt"] = "x" * 400
        errs = D._validate_design(d, CANVAS)
        assert any("身份锁" in e for e in errs)

    def test_missing_visual_baseline_fails(self):
        """缺少三层堆叠视觉基线（背景层/卡片层/排版层）直接判败。"""
        d = _design()
        d["final_prompt"] = d["final_prompt"].replace(
            "【视觉风格基线】背景层=布置好的生日甜品台实景（气球花艺桌布陈设，窗光氛围）；"
            "卡片层=3 张圆角白框照片卡片（主卡放蛋糕整体、两小卡放装饰件特写，微旋 3~5 度带柔和投影错落叠放）；"
            "排版层=左侧留白处排版标题与副标题（文案来自商品卖点）；色彩呼应=粉色系出现在气球与花艺中。\n", "")
        errs = D._validate_design(d, CANVAS)
        assert any("视觉风格基线" in e for e in errs)

    def test_flat_product_layout_fails(self):
        """平铺陈列照写法（无卡片/排版层描述）判败。"""
        d = _design()
        d["final_prompt"] = d["final_prompt"].replace("卡片", "").replace("排版", "")
        errs = D._validate_design(d, CANVAS)
        assert any("卡片层" in e for e in errs)

    def test_set_missing_overview_fails(self):
        """套装商品缺少「全套组成总览」分区判败（问题二）。"""
        d = _design()
        d["components"] = [{"name": "小熊", "quantity": 1}, {"name": "木马", "quantity": 1}]
        d["final_prompt"] = d["final_prompt"].replace("全套组成总览", "整体展示")
        errs = D._validate_design(d, CANVAS)
        assert any("全套组成总览" in e for e in errs)

    def test_missing_structure_lock_fails(self):
        """缺少商品结构与使用方式锁定判败（问题三：长杆改底座）。"""
        d = _design()
        d["final_prompt"] = d["final_prompt"].replace("结构", "")
        errs = D._validate_design(d, CANVAS)
        assert any("结构与使用方式" in e for e in errs)

    def test_english_final_prompt_fails(self):
        """final_prompt 必须中文结构化（对标生视频中文分镜）。"""
        d = _design()
        d["final_prompt"] = (
            "Premium A+ banner design at 1464x600. Product identity lock: do not redesign. "
            "Layout: left region main visual, right region feature details. "
            "Negative: no text, no price, no clutter collage. " * 5
        )
        errs = D._validate_design(d, CANVAS)
        assert any("中文" in e for e in errs)

    def test_missing_region_structure_fails(self):
        d = _design()
        d["final_prompt"] = (
            "【画布规格】1464×600 高级A+横幅。【商品身份锁】以参考图为准不得改动，禁止修改商品。"
            "整体为连贯商业设计，柔和光线，浅景深，专业质感。" * 5
        )
        errs = D._validate_design(d, CANVAS)
        assert any("分区结构" in e or "分区粒度" in e for e in errs)

    def test_canvas_size_missing_in_prompt_fails(self):
        d = _design()
        d["final_prompt"] = d["final_prompt"].replace("1464×600", "超宽横幅")
        errs = D._validate_design(d, CANVAS)
        assert any("画布宽度" in e for e in errs)


# ---------- JSON 提取 ----------

class TestExtractJson:
    def test_plain(self):
        assert D._extract_json('{"a": 1}') == {"a": 1}

    def test_fenced(self):
        assert D._extract_json('```json\n{"a": 1}\n```') == {"a": 1}

    def test_with_prefix_text(self):
        assert D._extract_json('Here is the design:\n{"a": 2}\nDone.') == {"a": 2}

    def test_invalid_returns_none(self):
        assert D._extract_json("no json here") is None


# ---------- 单方案设计流程（GPT mock） ----------

def _plan_text(d=None) -> str:
    """把设计对象渲染为文本方案书（模拟 GPT 的文本输出，对标生视频）"""
    d = d or _design()
    cn = ["一", "二", "三", "四", "五"]
    region_lines = []
    for i, rg in enumerate(d["layout_plan"]["regions"]):
        region_lines.append(
            f"[分区{cn[i]}]：{rg['role']}｜role={rg['role']}｜"
            f"x={int(rg['x_percent'])} y={int(rg['y_percent'])} "
            f"w={int(rg['width_percent'])} h={int(rg['height_percent'])}")
        region_lines.append(f"【内容】：{rg['visual_content']}")
    text = (
        "【商品卡】\n"
        "[品名]：粉色小熊蛋糕装饰 7 件套（Bear Cake Topper Set）\n"
        "[品类]：派对蛋糕装饰 > 蛋糕插牌\n"
        "[颜色]：粉色、奶油白、棕色\n"
        "[待确认]：尺寸未提供\n\n"
        "【方案】\n"
        f"方案名：{d['concept_name']}（Warm Studio）\n"
        f"主策略：{d['strategy']}\n"
        f"策略得分：{d['strategy_score']}\n"
        f"营销目标：{d['marketing_objective']}\n"
        f"消费者需求：{d['target_customer_need']}\n"
        f"方案摘要：{d['concept_summary']}\n"
        f"内容叙事：{' → '.join(d['content_narrative'])}\n\n"
        "【模块规划】\n"
    )
    for m in d["module_plan"]:
        text += f"· {m['module_id']}｜{m['title']}｜内容：{m['content']}\n"
    text += ("\n【空间布局】\n"
             f"布局类型：{d['layout_plan']['layout_type']}\n"
             + "\n".join(region_lines) + "\n\n"
             "【执行提示词】\n" + d["final_prompt"])
    return text


def _mock_gpt(text: str):
    """返回一个 mock：替换 ai_creation_service._call_vision_stream_sync（流式）"""

    def fake(client, model, messages, timeout=600, response_format=None, **kwargs):
        assert "terra" in model, f"必须显式使用 gpt-5.6-terra（得到 {model}）"
        assert timeout == D.DESIGN_CALL_TIMEOUT, "流式调用必须使用设计专用的间隔超时"
        return text

    return fake


IMG = b"\x89PNG\r\n\x1a\n"


class TestParseDesignText:
    """文本方案书宽松解析（对标 parse_voiceover_plan_text 机制）。"""

    def test_full_text_parses(self):
        d, errs = D.parse_design_text(_plan_text())
        assert errs == []
        assert d["concept_name"].startswith("细节展示方案")
        assert d["strategy"] == "feature_detail_proof"
        assert d["strategy_score"] == 88
        assert len(d["product_facts"]) >= 3
        assert d["unknown_information"] == ["尺寸未提供"]
        assert d["content_narrative"] == ["整体外观", "材质细节", "功能证明"]
        assert d["module_plan"][0]["module_id"] == "module_01"
        lp = d["layout_plan"]
        assert lp["layout_type"] == "split_layout"
        assert len(lp["regions"]) == 2
        r1 = lp["regions"][0]
        assert r1["role"] == "main_visual"
        assert r1["x_percent"] == 0 and r1["width_percent"] == 55
        assert "平视微俯" in r1["visual_content"]
        assert d["final_prompt"].startswith("【画布规格】")

    def test_missing_section_errors(self):
        text = _plan_text().split("【空间布局】")[0]  # 截断后两段
        d, errs = D.parse_design_text(text)
        # 缺段以错误清单呈现（调用方据此判该次尝试失败并回喂纠错）
        assert any("缺少【空间布局】段" in e for e in errs)
        assert any("缺少【执行提示词】段" in e for e in errs)

    def test_malformed_region_line_errors(self):
        text = _plan_text().replace("｜role=", "｜roleX=")  # 所有分区行都不符合格式
        d, errs = D.parse_design_text(text)
        assert d is not None
        assert any("分区行" in e for e in errs)

    def test_empty_raw(self):
        d, errs = D.parse_design_text("")
        assert d is None
        assert errs == ["模型返回内容为空"]


class TestDesignAplus:
    def test_success_single_design(self, monkeypatch):
        monkeypatch.setattr(ACS, "_call_vision_stream_sync", _mock_gpt(_plan_text()))
        out = D.design_aplus(
            [("a.png", IMG)], product_info="海洋主题派对爆米花盒",
            product_name="爆米花盒", brand_settings={"country": "US 美国"},
            aplus_type="aplus_advanced")
        design = out["design"]
        assert design["strategy"] == "feature_detail_proof"
        assert design["concept_id"]
        assert out["meta"]["attempts"] == 1
        assert "terra" in out["meta"]["model"]
        assert out["meta"]["canvas"]["width"] == 1464
        assert len(out["meta"]["final_prompt_sha256"]) == 64
        # 回填文本框的内容 = final_prompt（中文结构化）
        assert design["final_prompt"].startswith("【画布规格】")

    def test_retry_then_success(self, monkeypatch):
        bad = _design(strategy="magic")  # 第一轮校验失败
        calls = {"n": 0}

        def fake(client, model, messages, timeout=600, response_format=None, **kwargs):
            calls["n"] += 1
            return _plan_text(bad if calls["n"] == 1 else _design())

        monkeypatch.setattr(ACS, "_call_vision_stream_sync", fake)
        out = D.design_aplus([("a.png", IMG)], aplus_type="aplus_advanced")
        assert out["meta"]["attempts"] == 2
        assert out["design"]["strategy"] == "feature_detail_proof"

    def test_exhausted_attempts_raises(self, monkeypatch):
        bad = _design(final_prompt="x" * 400)  # 永远缺身份锁/分区结构
        monkeypatch.setattr(ACS, "_call_vision_stream_sync",
                            lambda *a, **k: _plan_text(bad))
        with pytest.raises(D.AplusDesignError, match="校验未通过"):
            D.design_aplus([("a.png", IMG)], aplus_type="aplus_advanced")

    def test_empty_images_raises(self):
        with pytest.raises(D.AplusDesignError, match="参考图"):
            D.design_aplus([], aplus_type="aplus_advanced")

    def test_unknown_aplus_type_raises(self):
        with pytest.raises(D.AplusDesignError, match="未知的 A\\+ 类型"):
            D.design_aplus([("a.png", IMG)], aplus_type="nope")
