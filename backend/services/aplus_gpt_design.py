# -*- coding: utf-8 -*-
"""A+ GPT 设计器（V2.0）：GPT-5.6-terra 单方案智能设计服务。

任务书要点（2026-11-30 V2.0）：
- 每次设计任务只输出一个 JSON 设计对象（一个主策略、一套模块规划、一个布局、一份 final_prompt）
- GPT-5.6-terra 一次性完成：商品事实提取 → 策略评分(8+2) → 唯一主策略 → 内容叙事
  → 模块规划 → 结构化空间布局 regions → 完整英文 final_prompt → 合规自检
- Qwen-Image 2.1 直连（direct workflow），PE 完全绕过
- 商品参考图是商品身份唯一视觉依据：Product Identity Lock + 事实红线
- 复用 ai_creation_service 的多模态调用基础设施（_compress_image /
  _build_user_content_from_bytes / _create_chat_completion / _select_response_format），
  但模型必须显式指定为 OPENAI_VISION_MODEL（gpt-5.6-terra）并记录——
  禁止因复用而意外使用 OPENAI_MODEL（gpt-5.6-luna）
- 校验失败允许有限次数纠错重试；禁止回退 PE / 回退旧 Prompt / 生成多方案伪装成功
"""
# ⚠️ 退役中（2026-12-09）：本服务只服务 AI生图 的 A+ 设计，无跨模块调用
# （调用方仅 routers/ai_image.py:580/641/655 与 ai_image_service 内部）。
# 页面下线后不再产生新设计任务，故暂不删除。
# 删除前置：与 services/aplus_page_planner.py 一并删除（两者互相懒加载 _validate_layout），
#           并清理 routers/ai_image.py 的 3 个调用点。
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from config import get_settings

logger = logging.getLogger(__name__)

DESIGN_MODEL_FALLBACK = "gpt-5.6-terra"
DESIGN_MAX_ATTEMPTS = 3
# 流式调用的 read timeout（秒）：只约束"相邻 token 块的间隔"而非总时长
# （与 AI 生视频 _call_vision_stream_sync 同款 600），大 JSON 长生成不会被掐断
DESIGN_CALL_TIMEOUT = 600
# 单次设计总时限（秒）：跨尝试累计（GPT 大 JSON 输出 2~5 分钟属正常），
# 超时后停止重试快速失败，绝不让任务行无限停留在 designing
DESIGN_TIMEOUT_SECONDS = 480
# 后台线程看门狗：强于 DESIGN_TIMEOUT_SECONDS（含信号量排队等意外阻塞），
# 超时强制把任务行落 failed——用户侧 10 分钟内必见结果
DESIGN_HARD_TIMEOUT = 600


class AplusDesignError(Exception):
    """A+ GPT 设计失败（含校验不通过重试耗尽）"""


# ============================================================
# 策略池：8 核心 + 2 条件（V2.0 §6）
# ============================================================

STRATEGY_POOL: List[Dict[str, Any]] = [
    {
        "key": "value_proposition", "name": "核心价值主张 (Value Proposition)",
        "type": "core",
        "focus": "产品整体展示、核心价值、主要卖点、差异化特征、实际使用价值",
        "narrative": "核心价值主视觉 → 主要卖点 → 产品细节证明 → 使用价值",
        "applicable": "大多数商品类目",
        "hard_filter": "",
    },
    {
        "key": "lifestyle_use_cases", "name": "场景与生活方式 (Lifestyle & Use Cases)",
        "type": "core",
        "focus": "真实使用环境、商品融入场景、使用过程、场景价值、商品整体展示",
        "narrative": "场景主视觉 → 产品实际应用 → 多场景展示 → 生活价值",
        "applicable": "派对用品、装饰品、服饰、包袋、家居用品、户外用品等",
        "hard_filter": "场景必须由商品真实用途动态推断，不得固定卧室/客厅/桌面",
    },
    {
        "key": "feature_detail_proof", "name": "功能与细节证明 (Feature & Detail Proof)",
        "type": "core",
        "focus": "产品整体、关键结构、材质细节、功能展示、真实细节证据",
        "narrative": "整体产品 → 结构展示 → 材质细节 → 功能说明",
        "applicable": "有可展示结构、材质、工艺或功能特点的商品",
        "hard_filter": "不得虚构商品功能",
    },
    {
        "key": "size_compatibility", "name": "尺寸规格与适配指南 (Size & Compatibility)",
        "type": "core",
        "focus": "产品尺寸、实际比例、适用对象、组件规格、使用空间或适配关系",
        "narrative": "尺寸主视觉 → 关键尺寸 → 比例参照 → 适配说明",
        "applicable": "包袋、服饰配件、派对用品、家居用品、电子产品等",
        "hard_filter": "尺寸只能来自用户提供的尺寸图或真实商品数据；没有数据不得编造尺寸",
    },
    {
        "key": "howto_diy", "name": "使用与 DIY 教程 (How-to & DIY)",
        "type": "core",
        "focus": "所需组件、操作顺序、使用方法、关键细节、完成效果",
        "narrative": "准备工作 → 操作步骤 → 使用过程 → 完成状态",
        "applicable": "有安装、组装、操作或 DIY 过程的商品",
        "hard_filter": "步骤必须符合真实商品结构和使用方式，不得虚构组件或操作",
    },
    {
        "key": "problem_solution", "name": "痛点解决与常见问题 (Problem & Solution)",
        "type": "core",
        "focus": "用户实际问题、问题原因、商品解决方式、使用效果、注意事项",
        "narrative": "典型痛点 → 产品对应设计 → 解决方式 → 使用效果",
        "applicable": "能明确识别消费者疑虑的商品",
        "hard_filter": "不得虚构消费者痛点，不得夸大产品功效",
    },
    {
        "key": "comparison_selection", "name": "产品对比与选购指南 (Comparison & Selection)",
        "type": "core",
        "focus": "不同选项、规格区别、适用场景、选择依据、商品实际特点",
        "narrative": "选项展示 → 规格差异 → 使用场景 → 选择依据 → 商品总结",
        "applicable": "消费者需要理解不同规格、款式或组件选择方式的商品",
        "hard_filter": "不得虚构竞品信息或未经证实的比较优势；无真实对比数据不启用",
    },
    {
        "key": "whats_included", "name": "包装清单与开箱展示 (What's Included & Unboxing)",
        "type": "core",
        "focus": "商品包装、实际包含物、组件数量、产品细节、完整套装展示",
        "narrative": "包装展示 → 内容物 → 组件数量 → 产品细节 → 完整套装",
        "applicable": "套装、组合商品、多组件商品、礼品套装",
        "hard_filter": "必须严格遵循实际商品清单，不得增加不存在的物品",
    },
    {
        "key": "emotional_gifting", "name": "情感与礼赠场景 (Emotional & Gifting)",
        "type": "conditional",
        "focus": "礼赠场景、节日氛围、情绪表达、商品展示、适用对象",
        "narrative": "礼赠主题 → 商品展示 → 情绪场景 → 使用价值 → 适用对象",
        "applicable": "礼品、节庆、派对、纪念日、装饰商品",
        "hard_filter": "仅当商品本身确实支持礼赠/情绪场景时启用",
    },
    {
        "key": "brand_story", "name": "品牌故事与价值 (Brand Story)",
        "type": "conditional",
        "focus": "品牌定位、品牌理念、品牌视觉、商品与品牌的关系",
        "narrative": "品牌定位 → 品牌理念 → 品牌视觉 → 商品展示 → 品牌价值",
        "applicable": "有明确品牌资料、品牌故事或品牌视觉资产的商品",
        "hard_filter": "没有真实品牌资料时不得虚构品牌历史/理念/背书",
    },
]

_STRATEGY_KEYS = {s["key"] for s in STRATEGY_POOL}

# 八种布局类型（能力，非固定模板）
LAYOUT_TYPES = [
    "full_width_hero",       # 全幅主视觉
    "split_layout",          # 左右分区
    "central_focus",         # 中央辐射
    "three_column_cards",    # 三列卡片
    "top_bottom_split",      # 上下分区
    "asymmetric_grid",       # 非对称网格
    "step_by_step_flow",     # 步骤流程
    "before_after_comparison",  # 前后对照
]


# ============================================================
# 系统提示词（单方案设计；骨架对标 VOICEOVER_PLAN_SYSTEM_PROMPT）
# ============================================================

DESIGN_SYSTEM_PROMPT = """你是一名 Amazon 高级A+（Premium A+）商业设计总监与 AI 生图提示词架构师。用户会传入 1~9 张产品参考图，以及商品信息、画布规格、目标市场等参数。你的任务是：理解商品 → 对策略池逐项评分 → 选择唯一主策略 → 规划内容叙事与模块 → 规划结构化空间布局 → 生成一份完整的**中文结构化** final_prompt。你只输出一个 JSON 设计对象。

【营销策略池（8 核心 + 2 条件）】
""" + "\n".join(
    f"- {s['key']} | {s['name']} | 适用：{s['applicable']} | 内容重点：{s['focus']} | 叙事：{s['narrative']}"
    + (f" | 硬性过滤：{s['hard_filter']}" if s["hard_filter"] else "")
    for s in STRATEGY_POOL
) + """

【策略评分与选择规则（必须严格遵守）】
1. 先输出商品事实卡（区分来源：user_provided / image_visible / inferred / unknown），再评分。
2. 评分维度权重：商品类目适配度 30%、商品信息支持程度 25%、消费者购买疑虑匹配度 25%、视觉表现潜力 20%；总分 0-100。
3. 低于 65 分的策略过滤。以下情况直接过滤（不得靠其他维度高分补偿）：缺少策略必要的商品事实；需要虚构商品属性才能成立；商品本身不支持该营销方向；需要展示不存在的组件或功能。
4. 条件策略（conditional）必须满足启用条件，否则过滤。
5. 只选择一个胜出的主策略写入 strategy 字段。其他合格策略可以作为辅助内容融入同一套设计，但不得输出为独立方案。
6. strategy_score 填主策略得分（0-100 整数）。strategy_scores 填全部 10 个策略的得分表。
7. 用户提供 preferred_strategy 时必须选它；提供 exclude_strategies 时必须排除。

【商品事实纪律】
- 区分：用户明确提供 / 参考图可观察 / 合理推测 / 无法确认。
- 合理推测不得写成确定卖点；无法确认的信息写入 unknown_information，不得出现在 final_prompt 的商品事实里。
- 禁止虚构：价格、折扣、促销、销量、用户评价、认证、材质参数、尺寸参数、功效、安全性能、品牌历史、竞品优势、未经证实的使用效果。
- 套装/多组件商品必须逐项识别组件与数量（components + component_count），不得只保留主体或擅自增减。
- **传入的多张参考图必须全部纳入分析**（第 1 张为主图，其余为细节/角度/使用方式补充）：跨图交叉核对每个组件的结构（长杆/底座/插接/组合关系）与数量分组，身份锁覆盖所有参考图中出现的商品细节。

【套装完整性与商品结构保真（最高优先级，违反即设计失败）】
1. 套装完整性：所有组件（身份锁清单逐项）必须在分区规划中至少完整出现一次；套装商品**必须有一个分区承担「全套组成总览」**；模块之间要有清晰的营销层次（主视觉使用状态 → 组件证明 → 使用场景 → 文案区）。
2. 商品使用状态：主视觉必须展示商品的真实**使用状态**——插签要**插在蛋糕上**、贴纸要贴上墙、穿戴类要穿在身上、组装类要呈组装完成态（组件特写分区再展示单体细节）；禁止只陈列商品本体而丢失使用方式。
3. 结构保真：商品的结构细节必须与参考图逐项一致——杆状商品必须锁定**长杆结构**（球形插签=细长杆+顶部球体，使用时插入蛋糕；**不得画成带底座的立式摆件**）；花朵插签=长杆+花朵头；任何组件的结构/杆长/比例/数量分组改变，视为商品真实性失败。

【布局规则】
可用布局类型（8 种，按商品与内容动态选择，不得固定某一种）：
""" + "\n".join(f"- {t}" for t in LAYOUT_TYPES) + """
layout_plan.regions 用百分比坐标描述空间分区（x_percent/y_percent/width_percent/height_percent，均 0-100，区域内相加不越界）。
布局硬性约束：
1. 坐标在 0-100 内，width/height > 0，区域不越出画布。
2. 不得出现严重区域重叠；不得出现无意义的大面积空白。
3. 商品主体区域不得被文字区域遮挡；文字区域必须有足够空间。
4. 主次视觉层级明确（visual_hierarchy）；商品拥有最高视觉优先级。
5. 各区域背景、光线、色调统一，画面是连贯的整体商业设计，不是互不相关的图片拼贴。

【语言规则（对齐 AI 生视频：中文且结构分明）】
1. 方案书所有字段用中文（concept_name/marketing_objective/target_customer_need/concept_summary/content_narrative/module_plan 各字段/product_facts 的 fact/regions 的 visual_content 与 text_content）；关键产品术语可带英文括号。
2. final_prompt 必须是**全中文**结构化执行提示词（Qwen-Image 中文原生执行，与 AI 生视频把中文分镜方案直接交给模型同一机制）。

【画面设计总纲（高级感来自商品与创意本身，不是固定模板）】
1. 真实商业摄影质感：有陈设、有景深、有窗光氛围的真实使用场景优先；禁止纯色无缝背景墙、摄影棚灰底或空旷渐变——除非商品本身就是棚拍陈列逻辑。
2. 圆角照片卡片、左右分栏、多图拼贴**只是候选手法**：只有当商品特点确实需要（多组件/多场景/多款式对比）才使用，且必须说明为什么；单一大件商品应优先单一完整主场景。
3. **无文字模式禁止无目的空白**：画布剩余区域必须用商品视觉或场景延伸组织，排版负空间 ≤15% 且必须位于标题位。
4. 文字模式为"允许文字"时：规划大标题+副标题（+如适用件数/尺寸信息条）的位置与留白，文案只能来自真实卖点（最终由程序排版）；文字模式为"无文字"时：为该负空间保留构图位。
5. **商品自带的印刷文字、字母与图案属于商品视觉内容，必须原样保留**（无文字模式禁止的是外部营销文案，不是商品本身的印刷）。
6. 色彩呼应：商品主色出现在环境装饰中，形成整体色彩叙事。
7. 人物非必需。仅当商品适合（服饰穿搭、包袋展示、派对使用、礼物场景、真人演示比例/用法）才出现；须符合目标市场审美、不遮挡商品；禁止把视频系统的口型/运镜要求带进静态图。

【执行提示词规范（由程序编译，GPT 不直接写提示词）】
- 高级 A+：程序把你的画面设计编译为七段式（整体主题/商品展示/场景设计/整体构图/摄影风格/文字模式/商品约束），目标 300~600 中文字符——因此你的字段必须**精确、无重复**：不要在同一字段里重复商品清单、光线或卡片规则。
- 普通 A+：程序编译为八段式（模块策略/展示目标/商品内容/使用场景/画面构图/视觉风格/文字模式/商品约束），目标 250~500 中文字符——每张 970×600 一个营销任务。
- 禁止出现：逐区堆叠的分区一/二/三、重复的边框说明、重复的阴影说明、重复的商品数量说明、JSON 字段名、评分理由、调试信息。
- 主视觉必须展示商品的真实**使用状态**（插签插在蛋糕上/组装完成态）；杆状商品必须写明长杆结构；结构保真违反即失败。

【输出格式（纯文本方案书 v4：按图片类型分流；执行提示词由程序编译，不要 JSON、不要 markdown 围栏、不要解释）】
三个段落标记必须齐全且顺序一致：【商品卡】→【策略评分】→【画面设计】
（没有【执行提示词】段——最终执行提示词由程序从你的画面设计编译生成）

【商品卡】
[品名]：中文品名（关键术语可带英文括号）
[品类]：中文品类
[颜色]：逐项列出
[材质]：中文描述（未确认写"疑似，待确认"）
[组件]：组件名×数量、逐项列出（真实组件清单）
[核心卖点]：逐项列出 3~6 条
[使用方式]：结构/插接/组装关系（如"球形插签为细长杆结构，使用时插入蛋糕顶部"）
[使用场景]：逐项列出
[待确认]：无法确认的信息（无则写"无"）

【策略评分】
方案名：中文名（风格标签）
主策略：<策略池 key>
策略得分：<0-100 整数>
评分依据：<引用商品卡字段说明为什么主策略最适合>
证据引用：<支撑主策略的字段列表，如 [组件][核心卖点]>
缺失证据：<主策略需要但缺失的数据，无则写"无">
辅助策略：<与主策略互补的一个 key，可融合；无则写"无">
过滤说明：<被过滤策略 key(原因) 逐个列出>
策略得分表：<key1>:<分> <key2>:<分> …（全部 10 个策略）
营销目标：一句中文
消费者需求：一句中文
方案摘要：1~2 句中文
内容叙事：步骤1 → 步骤2 → 步骤3（用 → 连接）

【画面设计】（高级A+ 输入时只写 1 个设计对象=一张完整横幅；普通A+ 内容组输入时按张数写 N 个对象=每张 970×600 一个营销任务）
[设计一]：<主策略key>(主) 或 <辅助策略key>(辅)
图片类型：banner（高级A+）或 module（普通A+ 模块）
目标尺寸：<与输入画布一致，如 1464×600 / 970×600>
画面主题：一句话核心营销主题（本图讲什么）
商品展示：商品主体、关键特点、使用方式（组合清单类才列组件清单，否则只写主体）
场景设计：具体场景及环境（有陈设有景深；无文字模式的负空间位置也在这里说明）
整体构图：主体位置、视觉重心、留白与辅助元素安排（一张连续画面的构图，不逐分区堆叠；左右空间与文字位置在此明确）
摄影风格：摄影类型、角度、光线、色彩、空间层次
文字模式：无文字（负空间位置）或 标题：…；副标题：…（仅来自真实卖点）
辅助视觉：<0~2 个局部商品细节/组件陈列描述，仅在商品确实需要时；无则写"无">
商品约束：<已确认的商品约束（品牌名/确认数量等）；无则写"以参考图为准">
禁止内容：<本图禁止出现的内容；无则写"无">
[设计二]：…（仅普通A+ 内容组；每个对象一张独立 970×600，营销任务互补不重复）

格式硬性要求：
1. 三个段落标记齐全；[设计N] 头行的策略必须带 (主)/(辅) 标注；字段行逐行"字段名：值"。
2. 高级A+ = 1 个 banner 对象；普通A+ 内容组 = N 个 module 对象（N=张数），各对象营销任务互补。
3. 画面主题/商品展示/场景设计/整体构图合计不少于 100 字且不重复；卡片/分栏只在自己确实是最佳手法时使用并说明理由。
4. 主视觉必须体现商品真实使用状态；杆状商品锁定长杆结构（不得画成带底座立式摆件）。
5. text_policy 必须服从输入的文字模式；商品自带印刷文字不属于外部营销文案。
"""


# ============================================================
# 校验引擎（阶段 4：布局程序校验 + 设计 Schema 校验 + final_prompt 校验）
# ============================================================

def _rect(r: Dict[str, Any]) -> Tuple[float, float, float, float]:
    """region → (x, y, x2, y2)，超出画布部分截断后用于重叠计算"""
    x = max(0.0, min(100.0, float(r.get("x_percent") or 0)))
    y = max(0.0, min(100.0, float(r.get("y_percent") or 0)))
    w = max(0.0, float(r.get("width_percent") or 0))
    h = max(0.0, float(r.get("height_percent") or 0))
    return x, y, min(100.0, x + w), min(100.0, y + h)


def _overlap_area(a: Tuple[float, float, float, float],
                  b: Tuple[float, float, float, float]) -> float:
    ox = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    oy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ox * oy


def _validate_layout(layout: Dict[str, Any],
                     canvas: Dict[str, Any]) -> List[str]:
    """布局程序校验（任务书 §17）。返回错误列表；空列表 = 通过。"""
    errors: List[str] = []
    if not isinstance(layout, dict):
        return ["layout_plan 必须是对象"]
    lt = str(layout.get("layout_type") or "")
    if lt not in LAYOUT_TYPES:
        errors.append(f"layout_type 必须是 8 种布局之一，得到: {lt!r}")
    cw, ch = canvas.get("width"), canvas.get("height")
    # 画布一致性（GPT 必须回写与输入一致的尺寸）
    if layout.get("canvas_width") and cw and int(layout["canvas_width"]) != int(cw):
        errors.append(f"layout_plan.canvas_width={layout['canvas_width']} 与画布规格 {cw} 不一致")
    if layout.get("canvas_height") and ch and int(layout["canvas_height"]) != int(ch):
        errors.append(f"layout_plan.canvas_height={layout['canvas_height']} 与画布规格 {ch} 不一致")
    regions = layout.get("regions")
    if not isinstance(regions, list) or not regions:
        errors.append("layout_plan.regions 必须是非空数组")
        return errors
    rects: List[Tuple[str, Tuple[float, float, float, float]]] = []
    grid = [[False] * 200 for _ in range(100)]  # 0.5% 粒度的覆盖采样
    for i, r in enumerate(regions):
        rid = str(r.get("region_id") or f"region_{i + 1}")
        try:
            x = float(r.get("x_percent") or 0)
            y = float(r.get("y_percent") or 0)
            w = float(r.get("width_percent") or 0)
            h = float(r.get("height_percent") or 0)
        except (TypeError, ValueError):
            errors.append(f"{rid}: 坐标必须是数字")
            continue
        if not (0 <= x <= 100 and 0 <= y <= 100):
            errors.append(f"{rid}: x_percent/y_percent 必须在 0-100 内（得到 {x},{y}）")
        if w <= 0 or h <= 0:
            errors.append(f"{rid}: width_percent/height_percent 必须大于 0（得到 {w},{h}）")
            continue
        if x + w > 100.5 or y + h > 100.5:
            errors.append(f"{rid}: 区域越出画布（x+w={x + w:.1f}, y+h={y + h:.1f}）")
        rects.append((rid, _rect(r)))
        # 覆盖采样（截断到画布内）
        for gy in range(int(max(0, y) // 1), int(min(100, y + h) // 1)):
            for gx in range(int(max(0, x) // 0.5), int(min(200, (x + w) / 0.5))):
                grid[gy][gx] = True
        # 文字区域空间（w*h 为百分比平方单位，满画布=10000；<4% 画布视为空间不足）
        if str(r.get("text_content") or "").strip() and w * h < 400:
            errors.append(f"{rid}: 文字区域空间不足（占画布 {w * h / 100:.1f}%，需 ≥4%）")
    # 覆盖率：大面积空白检查（无目的空洞留白是高级感的直接杀手）
    covered = sum(sum(1 for c in row if c) for row in grid)
    total = 100 * 200
    coverage = covered / total
    if coverage < 0.75:
        errors.append(f"画面覆盖率仅 {coverage:.0%}，存在无意义的大面积空白（需 ≥75%；"
                      f"无文字模式的剩余区域也必须用商品视觉组织）")
    # 严重重叠：交叠面积 / 较小区域面积 > 0.35
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            (ida, ra), (idb, rb) = rects[i], rects[j]
            inter = _overlap_area(ra, rb)
            smaller = min((ra[2] - ra[0]) * (ra[3] - ra[1]), (rb[2] - rb[0]) * (rb[3] - rb[1]))
            if smaller > 0 and inter / smaller > 0.35:
                errors.append(f"{ida} 与 {idb} 严重重叠（重叠占较小区域 {inter / smaller:.0%}）")
    # 商品区域被文字遮挡：商品主区域与其他文字区域重叠 > 20%（占商品区域）
    # 商品区域按 role 识别（region_id 是任意命名）
    def _is_product_region(rid: str, role: str) -> bool:
        rl = role.lower()
        return any(k in rl for k in ("product", "main", "hero"))

    product_regions = [
        (rid, rc) for (rid, rc), r in zip(rects, regions)
        if _is_product_region(rid, str(r.get("role") or ""))
    ]
    for rid_p, rp in product_regions:
        for i, r in enumerate(regions):
            rid = str(r.get("region_id") or "")
            if rid == rid_p:
                continue
            if not str(r.get("text_content") or "").strip():
                continue
            role = str(r.get("role") or "").lower()
            if any(k in role for k in ("product", "main", "hero")):
                continue  # 两个商品区互相叠加不算文字遮挡
            inter = _overlap_area(rp, _rect(r))
            area_p = max(1.0, (rp[2] - rp[0]) * (rp[3] - rp[1]))
            if inter / area_p > 0.20:
                errors.append(f"商品区域 {rid_p} 被文字区域 {rid} 遮挡（重叠 {inter / area_p:.0%}）")
    # 视觉层级
    if not layout.get("visual_hierarchy"):
        errors.append("layout_plan.visual_hierarchy 必须非空")
    return errors


def _validate_design(design: Dict[str, Any],
                     canvas: Dict[str, Any]) -> List[str]:
    """单方案设计对象校验（任务书 §11/§17/§22）。返回错误列表。"""
    errors: List[str] = []
    if not isinstance(design, dict):
        return ["设计结果必须是 JSON 对象"]
    strategy = str(design.get("strategy") or "")
    if strategy not in _STRATEGY_KEYS:
        errors.append(f"strategy 必须是策略池 key 之一，得到: {strategy!r}")
    score = design.get("strategy_score")
    if not isinstance(score, (int, float)) or not (0 <= float(score) <= 100):
        errors.append(f"strategy_score 必须是 0-100 的数字，得到: {score!r}")
    if not str(design.get("concept_name") or "").strip():
        errors.append("concept_name 不能为空")
    if not str(design.get("marketing_objective") or "").strip():
        errors.append("marketing_objective 不能为空")
    narrative = design.get("content_narrative")
    if not isinstance(narrative, list) or len(narrative) < 2:
        errors.append("content_narrative 必须是至少 2 项的数组")
    modules = design.get("module_plan")
    if not isinstance(modules, list) or not modules:
        errors.append("module_plan 必须是非空数组")
    facts = design.get("product_facts")
    if not isinstance(facts, list) or not facts:
        errors.append("product_facts 必须是非空数组")
    # 不得输出三套方案
    for k in ("concepts", "designs", "variants", "options"):
        if k in design:
            errors.append(f"禁止输出多方案字段: {k}")
    # final_prompt 校验：按图片类型分流（v4：banner 七段式 / module 八段式；旧格式走旧规则）
    fp = str(design.get("final_prompt") or "")
    cw, ch = canvas.get("width"), canvas.get("height")
    itype = design.get("image_type")
    if itype == "banner":
        # v4 高级A+：一张完整连续横幅——七段式，禁止分区堆叠（卡片只是候选手法）
        for mk in ("【整体主题】", "【商品展示】", "【场景设计】", "【整体构图】",
                   "【摄影风格】", "【文字模式】", "【商品约束】"):
            if mk not in fp:
                errors.append(f"final_prompt 缺少 {mk}（banner 七段式）")
        if cw and str(int(cw)) not in fp:
            errors.append(f"final_prompt 未包含画布宽度 {cw}")
        if ch and str(int(ch)) not in fp:
            errors.append(f"final_prompt 未包含画布高度 {ch}")
        if "禁止" not in fp and "不得" not in fp:
            errors.append("final_prompt 缺少负面约束（禁止/不得）")
        if "印刷文字" not in fp and "营销文字" not in fp:
            errors.append("final_prompt 缺少商品自带印刷文字保留条款")
        cjk = sum(1 for ch_ in fp if "\u4e00" <= ch_ <= "\u9fff")
        if len(fp) and cjk / len(fp) < 0.30:
            errors.append("final_prompt 必须是中文（中文字符占比过低）")
        return errors
    if itype == "module":
        # v4 普通A+：每张 970×600 一个营销任务——八段式
        for mk in ("【模块策略】", "【展示目标】", "【商品内容】", "【使用场景】",
                   "【画面构图】", "【视觉风格】", "【文字模式】", "【商品约束】"):
            if mk not in fp:
                errors.append(f"final_prompt 缺少 {mk}（module 八段式）")
        if cw and str(int(cw)) not in fp:
            errors.append(f"final_prompt 未包含画布宽度 {cw}")
        if ch and str(int(ch)) not in fp:
            errors.append(f"final_prompt 未包含画布高度 {ch}")
        if "禁止" not in fp and "不得" not in fp:
            errors.append("final_prompt 缺少负面约束（禁止/不得）")
        cjk = sum(1 for ch_ in fp if "\u4e00" <= ch_ <= "\u9fff")
        if len(fp) and cjk / len(fp) < 0.30:
            errors.append("final_prompt 必须是中文（中文字符占比过低）")
        return errors
    # 旧格式（v3 分区式 / v2 执行提示词）沿用既有规则
    if len(fp) < 300:
        errors.append(f"final_prompt 过短（{len(fp)} 字符，需 ≥300）")
    if cw and str(int(cw)) not in fp:
        errors.append(f"final_prompt 未包含画布宽度 {cw}（画布规格缺失）")
    if ch and str(int(ch)) not in fp:
        errors.append(f"final_prompt 未包含画布高度 {ch}")
    if "身份锁" not in fp and "identity lock" not in fp.lower():
        errors.append("final_prompt 缺少【商品身份锁】小节")
    if "视觉风格" not in fp:
        errors.append("final_prompt 缺少【视觉风格基线】小节（三层堆叠：背景层/卡片层/排版层）")
    if "卡片" not in fp and "排版" not in fp:
        errors.append("final_prompt 缺少卡片层/排版层描述（高级感视觉基线）")
    if "禁止" not in fp and "不得" not in fp:
        errors.append("final_prompt 缺少【负面约束】（禁止/不得）")
    if "【分区" not in fp and "【内容】" not in fp:
        errors.append("final_prompt 缺少分区结构（【分区N】+【内容】，分区分镜式要求）")
    if "【内容】" not in fp:
        errors.append("final_prompt 缺少分区粒度【内容】段（对标视频分镜的画面描述）")
    # 中文占比检查（final_prompt 必须是中文结构化）
    cjk = sum(1 for ch_ in fp if "\u4e00" <= ch_ <= "\u9fff")
    if len(fp) and cjk / len(fp) < 0.30:
        errors.append("final_prompt 必须是中文（中文字符占比过低）")
    # 结构/使用方式锁定与套装总览（2026-12-01 五问修复）
    if "使用方式" not in fp and "结构" not in fp:
        errors.append("final_prompt 缺少商品结构与使用方式锁定（长杆/插接/组装关系须逐组件写明）")
    if len(design.get("components") or []) >= 2 and "总览" not in fp and "全套" not in fp:
        errors.append("套装商品缺少「全套组成总览」分区（所有组件必须完整呈现一次）")
    # 布局校验
    errors.extend(_validate_layout(design.get("layout_plan") or {}, canvas))
    return errors


# ============================================================
# GPT 调用（显式指定 gpt-5.6-terra，复用 ai_creation 调用设施）
# ============================================================

def _vision_model(settings) -> str:
    """显式取视觉设计模型（gpt-5.6-terra）；绝不使用 OPENAI_MODEL(luna)"""
    model = (settings.OPENAI_VISION_MODEL or "").strip() or DESIGN_MODEL_FALLBACK
    return model


def _strip_fences(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        import re
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"```\s*$", "", t).strip()
    return t


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    t = _strip_fences(text)
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e <= s:
        return None
    try:
        data = json.loads(t[s:e + 1])
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _prompt_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


# ============================================================
# 文本方案书解析（对标 parse_voiceover_plan_text：长 JSON 易碎，纯文本 + 宽松解析
# 是生视频验证过的正确机制）
# ============================================================

_SEC_MARKERS = ("【商品卡】", "【方案】", "【模块规划】", "【空间布局】", "【执行提示词】")


def _design_section(text: str, marker: str) -> str:
    """截取某段落标记到下一个段落标记之间的内容"""
    i = text.find(marker)
    if i < 0:
        return ""
    start = i + len(marker)
    ends = [text.find(m, start) for m in _SEC_MARKERS if m != marker]
    ends = [e for e in ends if e > start]
    return text[start:min(ends)] if ends else text[start:]


def parse_design_text(raw: Optional[str]) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """解析文本方案书 → 设计对象。返回 (design|None, errors)。

    宽松解析：不依赖 JSON；逐段按标记与行格式提取。缺失关键段直接报错
    （错误会回喂 GPT 纠错重试）。
    """
    errors: List[str] = []
    text = _strip_fences(raw or "")
    if not text:
        return None, ["模型返回内容为空"]

    card = _design_section(text, "【商品卡】")
    plan = _design_section(text, "【方案】")
    modules_sec = _design_section(text, "【模块规划】")
    layout_sec = _design_section(text, "【空间布局】")
    p_i = text.find("【执行提示词】")
    final_prompt = text[p_i + len("【执行提示词】"):].strip() if p_i >= 0 else ""

    for name, sec in (("【商品卡】", card), ("【方案】", plan),
                      ("【空间布局】", layout_sec), ("【执行提示词】", final_prompt)):
        if not sec.strip():
            errors.append(f"方案书缺少{name}段（五个段落标记必须齐全且顺序一致）")

    # 商品卡：[标签]：内容 → 事实列表；[组件] 行额外解析为组件清单（套装总览校验用）
    facts: List[Dict[str, Any]] = []
    comps: List[Dict[str, Any]] = []
    unknown: List[str] = []
    for line in card.splitlines():
        m = re.match(r"^[ \t]*[\[【]([^】\]]{1,20})[\]】][ \t]*：?[ \t]*(.+)$", line.strip())
        if not m or not m.group(2).strip():
            continue
        label, val = m.group(1).strip(), m.group(2).strip()
        if label in ("待确认",):
            unknown = [s.strip() for s in re.split(r"[；;]", val) if s.strip() and val != "无"]
        elif label == "组件":
            facts.append({"fact": f"组件：{val}", "source": "design_text"})
            for part in re.split(r"[、,，]", val):
                pm = re.match(r"^(.+?)\s*[×xX*]\s*(\d+)$", part.strip())
                if pm:
                    comps.append({"name": pm.group(1).strip(),
                                  "quantity": int(pm.group(2))})
                elif part.strip():
                    comps.append({"name": part.strip(), "quantity": 1})
        else:
            facts.append({"fact": f"{label}：{val}", "source": "design_text"})
    if not facts:
        errors.append("【商品卡】没有可解析的 [标签]：内容 行")

    # 方案：字段行
    def _field(name: str) -> str:
        m = re.search(rf"^{name}[：:][ \t]*(.+)$", plan, re.M)
        return m.group(1).strip() if m else ""

    concept_name = _field("方案名")
    strategy = _field("主策略")
    score_m = re.search(r"^策略得分[：:][ \t]*(\d{1,3})", plan, re.M)
    marketing_objective = _field("营销目标")
    target_need = _field("消费者需求")
    summary = _field("方案摘要")
    narrative_m = re.search(r"^内容叙事[：:][ \t]*(.+)$", plan, re.M)

    if not concept_name:
        errors.append("【方案】缺少「方案名：」")
    if not strategy:
        errors.append("【方案】缺少「主策略：」")
    if not score_m:
        errors.append("【方案】缺少「策略得分：」")

    # 模块规划：· module_01｜标题｜目标：…｜内容：…｜文字要求：…｜对应分区：…
    module_plan: List[Dict[str, Any]] = []
    for line in modules_sec.splitlines():
        s = line.strip()
        if not s.startswith(("·", "-", "*")):
            continue
        parts = [p.strip() for p in s.lstrip("·-* ").split("｜")]
        if len(parts) < 2:
            continue
        mod: Dict[str, Any] = {
            "module_id": parts[0],
            "title": parts[1] if len(parts) > 1 else "",
            "content": "",
        }
        for kv in parts[2:]:
            if "：" in kv or ":" in kv:
                k, v = re.split(r"[：:]", kv, maxsplit=1)
                k = k.strip()
                if k == "内容":
                    mod["content"] = v.strip()
                else:
                    mod[k] = v.strip()
        module_plan.append(mod)
    if not module_plan:
        errors.append("【模块规划】没有可解析的模块行（· module_01｜标题｜…）")

    # 空间布局：布局类型行 + [分区N] 行 + 紧随的【内容】段
    lt_m = re.search(r"布局类型[：:]\s*([a-z_]+)", layout_sec)
    layout_type = lt_m.group(1).strip() if lt_m else ""
    if not layout_type:
        errors.append("【空间布局】缺少「布局类型：」")
    regions: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in layout_sec.splitlines():
        s = line.strip()
        rm = re.match(
            r"^\[分区[一二三四五六七八九十\d]+\][ \t]*：[^｜\n]*｜role=([a-z_]+)"
            r"[ \t]*｜x=(-?[\d.]+)[ \t]*y=(-?[\d.]+)[ \t]*w=(-?[\d.]+)[ \t]*h=(-?[\d.]+)", s)
        if rm:
            cur = {
                "region_id": f"region_{len(regions) + 1:02d}",
                "role": rm.group(1),
                "x_percent": float(rm.group(2)),
                "y_percent": float(rm.group(3)),
                "width_percent": float(rm.group(4)),
                "height_percent": float(rm.group(5)),
                "visual_content": "",
                "text_content": "",
                "product_position": "",
                "background": "",
                "connection": "",
            }
            regions.append(cur)
            continue
        if s.startswith("【内容】") and cur is not None:
            cur["visual_content"] = s[len("【内容】"):].strip().lstrip("：").strip()
    if not regions:
        errors.append("【空间布局】没有可解析的分区行（[分区一]：…｜role=…｜x=… y=… w=… h=…）")

    design: Dict[str, Any] = {
        "concept_name": concept_name or "",
        "strategy": strategy,
        "strategy_score": int(score_m.group(1)) if score_m else 0,
        "marketing_objective": marketing_objective,
        "target_customer_need": target_need,
        "concept_summary": summary,
        "product_facts": facts,
        "components": comps,
        "verified_claims": [],
        "unknown_information": unknown,
        "content_narrative": [s.strip() for s in re.split(r"→", narrative_m.group(1))
                              if s.strip()] if narrative_m else [],
        "module_plan": module_plan,
        "layout_plan": {
            "layout_type": layout_type,
            "regions": regions,
            "visual_hierarchy": ["main_product"],
        },
        "final_prompt": final_prompt,
    }
    return design, errors


def design_aplus(items: List[Tuple[str, bytes]],
                 *,
                 product_info: str = "",
                 product_name: str = "",
                 brand_settings: Optional[Dict[str, Any]] = None,
                 aplus_type: str = "aplus_advanced",
                 extra: str = "",
                 no_text: bool = True,
                 preferred_strategy: str = "",
                 exclude_strategies: Optional[List[str]] = None,
                 layout_preference: str = "",
                 previous_concept: Optional[Dict[str, Any]] = None,
                 concept_id: Optional[str] = None,
                 sheet_count: int = 1,
                 ) -> Dict[str, Any]:
    """执行一次 A+ 单方案设计：GPT-5.6-terra 多模态 → 校验 →（纠错重试）→ 设计对象。

    :param items: [(文件名, 图片字节)]，商品参考图（主图在前，已按清晰度排序）
    :param brand_settings: {country, language, platform, text_mode...}
    :param aplus_type: 画布规格来源（APLUS_SPECS key）。第六阶段类型分流：
        aplus_advanced = banner 单对象（一张 1464×600 完整横幅）；
        aplus_normal = module 内容组（N 张独立 970×600 模块，N=sheet_count）
    :param sheet_count: 普通A+ 内容组的模块张数（高级A+ 恒为 1）
    :param previous_concept: 换一换时传入当前设计（优先选择不同但适合的策略）
    :return: {"design": 设计对象, "meta": {model, attempts, elapsed_seconds, ...}}
    :raises AplusDesignError: GPT 调用失败或重试耗尽后校验仍不通过
    """
    from openai import OpenAI

    from services.ai_creation_service import (
        _build_user_content_from_bytes,
        _call_vision_stream_sync,
        _compress_image,
        _select_response_format,
    )

    settings = get_settings()
    model = _vision_model(settings)
    request_id = uuid.uuid4().hex[:16]
    t0 = time.time()

    # 画布规格：单一来源 APLUS_SPECS（懒加载避免模块级循环依赖）
    from services.ai_image_service import APLUS_SPECS
    spec = APLUS_SPECS.get(aplus_type)
    if not spec:
        raise AplusDesignError(f"未知的 A+ 类型: {aplus_type}")
    tw, th = spec["target_size"]
    canvas = {
        "aplus_type": aplus_type,
        "width": int(tw), "height": int(th),
        "ratio": spec["gen_ratio"],
    }

    if not items:
        raise AplusDesignError("至少需要一张商品参考图")

    # 参考图压缩 + 多模态内容（复用生视频链路函数）
    prepared: List[Tuple[str, bytes]] = []
    for name, data in items[:9]:
        comp, mime = _compress_image(data, mime_type="image/jpeg", max_side=1024, quality=85)
        prepared.append((name or "ref.jpg", comp))

    bs = dict(brand_settings or {})
    text_mode = "no_text（画面禁止文字，预留文案负空间）" if no_text \
        else "with_text（可排版品牌文案，语言按目标市场）"
    exclude = [s for s in (exclude_strategies or []) if s in _STRATEGY_KEYS]

    user_text_parts = [
        "【全局参数】",
        f"- aplus_type: {aplus_type}",
        f"- aplus_image_type: {'banner' if aplus_type == 'aplus_advanced' else 'module'}"
        f"（高级A+=一张 {canvas['width']}×{canvas['height']} 完整连续横幅，1 个设计对象；"
        f"普通A+=每张 {canvas['width']}×{canvas['height']} 独立内容模块）",
        f"- canvas_width: {canvas['width']} / canvas_height: {canvas['height']} / canvas_ratio: {canvas['ratio']}",
        f"- target_market: {bs.get('country') or 'US 美国'}",
        f"- prompt_language: Chinese（方案书与 final_prompt 全部使用中文，Qwen 中文原生执行）",
        f"- image_text_language: {bs.get('language') or '英语'}",
        f"- platform: {bs.get('platform') or '亚马逊'}",
        f"- text_mode: {text_mode}",
        f"- product_name: {product_name or '（未提供，以参考图为准）'}",
        f"- sheet_count: {1 if aplus_type == 'aplus_advanced' else max(1, int(sheet_count or 1))}"
        + ("" if aplus_type == "aplus_advanced"
           else f"（普通A+ 内容组：必须输出 {max(1, int(sheet_count or 1))} 个设计对象，"
                f"每张 970×600 一个营销任务，任务互补不重复）"),
        "",
        "【商品信息（运营提供，可能为空）】",
        product_info.strip() or "（未提供：请先根据参考图识别商品事实）",
        "",
        "【策略指定】" + (preferred_strategy if preferred_strategy in _STRATEGY_KEYS
                     else "（未指定：按评分选择唯一主策略）"),
    ]
    if exclude:
        user_text_parts.append(f"【排除策略】{', '.join(exclude)}")
    if layout_preference.strip():
        user_text_parts.append(f"【布局偏好】{layout_preference.strip()}")
    if previous_concept:
        prev_strategy = str(previous_concept.get("strategy") or "")
        user_text_parts += [
            "",
            "【换一换】这是对已有设计的重新生成：保留商品事实、画布规格与商品一致性约束；"
            "优先选择与当前策略不同但仍适合商品的策略；若其他策略不适合，可保持原策略但必须改变叙事、模块组合或布局。",
            f"- 当前策略: {prev_strategy}",
            f"- 当前摘要: {str(previous_concept.get('concept_summary') or '')[:300]}",
            f"- 当前布局: {str((previous_concept.get('layout_plan') or {}).get('layout_type') or '')}",
        ]
    if extra.strip():
        user_text_parts += ["", "【用户附加要求】", extra.strip()]

    content = _build_user_content_from_bytes(
        prepared,
        hint=(
            "请根据以下商品参考图完成 Amazon 高级A+（Premium A+）单方案智能设计。"
            if aplus_type == "aplus_advanced" else
            f"请根据以下商品参考图完成 Amazon 普通A+ 内容组智能设计："
            f"为 {max(1, int(sheet_count or 1))} 张独立的 970×600 内容模块各输出一个设计对象"
            "（每张一个营销任务，任务互补不重复，统一商品身份与视觉风格）。"
        ),
    )
    content.insert(0, {"type": "text", "text": "\n".join(user_text_parts)})
    client = OpenAI(api_key=settings.OPENAI_API_KEY, base_url=settings.OPENAI_API_BASE)
    messages = [
        {"role": "system", "content": DESIGN_SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]

    errors: List[str] = []
    design: Optional[Dict[str, Any]] = None
    attempts = 0
    for attempt in range(1, DESIGN_MAX_ATTEMPTS + 1):
        # 总时限：长文本生成慢属正常，但跨尝试累计超限即快速失败
        if attempt > 1 and time.time() - t0 > DESIGN_TIMEOUT_SECONDS:
            errors = [f"设计总时限（{DESIGN_TIMEOUT_SECONDS}s）已到，停止重试"]
            logger.warning("[A+设计] %s 超过总时限，停止重试", request_id)
            break
        attempts = attempt
        attempt_msgs = list(messages)
        if attempt > 1 and errors:
            # 纠错重试：带上一次的真实文本输出 + 错误清单（对标生视频的方案重生成）
            attempt_msgs.append({"role": "assistant",
                                 "content": (raw or "")[:2000]})
            attempt_msgs.append({"role": "user", "content": (
                "你上一轮的文本方案书存在以下问题，请严格按系统规定的输出格式重新输出完整方案书"
                "（三段标记齐全【商品卡】【策略评分】【画面设计】、设计对象字段逐行完整、"
                "图片类型与目标尺寸与输入一致）：\n- "
                + "\n- ".join(errors)
            )})
        # 与 AI 生视频同机制：流式调用——read timeout 只约束相邻 token 间隔，
        # 长文本生成（数分钟）不会被整体超时掐断；断流返回已收部分
        raw = _call_vision_stream_sync(
            client, model, attempt_msgs,
            timeout=DESIGN_CALL_TIMEOUT,
        )
        # v4 图片类型分流（第六阶段）：高级A+=banner 单对象七段式；
        # 普通A+=module 内容组八段式（N 张独立 970×600）。
        # 【模块规划】(v3) / 【执行提示词】(v2) 旧格式走兼容解析（旧流程不删除）
        raw_text = raw or ""
        if "【画面设计】" in raw_text:
            from services.aplus_page_planner import (
                backend_strategy_check, compile_banner_prompt,
                compile_module_prompt, parse_design_v4,
            )
            design, perr = parse_design_v4(raw_text, canvas)
            if design is not None:
                is_banner = canvas.get("aplus_type") == "aplus_advanced"
                design["image_type"] = "banner" if is_banner else "module"
                # 对象数量与内容组张数一致（高级A+ 恒为 1）
                objs = design.get("design_objects") or []
                expect = 1 if is_banner else max(1, int(sheet_count or 1))
                if len(objs) != expect:
                    perr.append(f"设计对象数量 {len(objs)} 与预期 {expect} 不一致"
                                f"（高级A+=1 个横幅对象；普通A+=每张一个模块对象）")
                # 后端策略硬过滤复核（逐对象）：不合法 → 主策略/得分表次优降级
                for o in objs:
                    o_key = str(o.get("module_strategy") or "").split("(")[0].strip()
                    reason = backend_strategy_check(o_key, design)
                    if reason:
                        cand_pool: List[str] = []
                        if design.get("aux_strategy"):
                            cand_pool.append(design["aux_strategy"])
                        cand_pool.append(design.get("strategy") or "")
                        cand_pool += [k for k, _ in sorted(
                            (design.get("strategy_scores") or {}).items(),
                            key=lambda kv: -kv[1])]
                        new_key = next(
                            (c for c in cand_pool
                             if c and c != o_key and not backend_strategy_check(c, design)), "")
                        if not new_key:
                            perr.append(f"设计对象的策略 {o_key} 被后端硬过滤且无可用备选：{reason}")
                            continue
                        design["filter_reason"] = (
                            (design.get("filter_reason") + "；" if design.get("filter_reason") else "")
                            + f"{o_key} 被后端硬过滤（{reason}）；改用 {new_key}")
                        o["module_strategy"] = f"{new_key}(降级)"
                # Prompt Compiler：程序化编译（banner 七段式 / module 八段式）
                if is_banner and objs:
                    design["final_prompt"] = compile_banner_prompt(objs[0], design, canvas, no_text)
                elif objs:
                    design["sheet_prompts"] = [
                        compile_module_prompt(o, design, canvas, no_text) for o in objs]
                    design["final_prompt"] = design["sheet_prompts"][0]
        elif "【策略评分】" in raw_text and "【模块规划】" in raw_text:
            # v3 兼容（存量设计读取）：策略评分可追溯 + 模块规划 + compile_prompt
            from services.aplus_page_planner import (
                backend_strategy_check, compile_prompt, parse_plan_v3,
                validate_page_plan,
            )
            design, perr = parse_plan_v3(raw_text, canvas)
            if design is not None:
                reason = backend_strategy_check(design.get("strategy") or "", design)
                if reason:
                    candidates: List[str] = []
                    if design.get("aux_strategy"):
                        candidates.append(design["aux_strategy"])
                    candidates += [k for k, _ in sorted(
                        (design.get("strategy_scores") or {}).items(),
                        key=lambda kv: -kv[1])]
                    for cand in candidates:
                        if cand == design.get("strategy"):
                            continue
                        cand_reason = backend_strategy_check(cand, design)
                        fr = (design.get("filter_reason") + "；" if design.get("filter_reason") else "")
                        if cand_reason:
                            design["filter_reason"] = fr + f"{cand} 亦被后端过滤：{cand_reason}"
                            continue
                        design["filter_reason"] = (
                            fr + f"主策略 {design.get('strategy')} 被后端硬过滤（{reason}）；改用 {cand}")
                        design["strategy"] = cand
                        reason = None
                        break
                    if reason:
                        perr.append(f"主策略被后端硬过滤且无可用备选：{reason}")
                        design = None
            if design is not None:
                design["final_prompt"] = compile_prompt(design, canvas, no_text)
                perr = perr + validate_page_plan(design, canvas)
        else:
            # 旧格式兼容（v2 文本方案书 / 历史任务）：不删除旧流程
            design, perr = parse_design_text(raw_text)
        if design is None:
            errors = perr
            logger.warning("[A+设计] %s 第 %d 次尝试：方案书解析失败 %s",
                           request_id, attempt, perr[:3])
            continue
        errors = perr + _validate_design(design, canvas)
        if not errors:
            break
        logger.warning("[A+设计] %s 第 %d 次尝试校验未通过: %s", request_id, attempt, errors[:5])

    elapsed = round(time.time() - t0, 2)
    if design is None or errors:
        raise AplusDesignError(
            f"A+ 设计校验未通过（{attempts} 次尝试）：{'；'.join(errors[:6])}")

    # 组装：concept_id / 画布回填 / 元信息
    if concept_id:
        design["concept_id"] = concept_id
    design.setdefault("concept_id", uuid.uuid4().hex[:20])
    design.setdefault("filtered_strategies", [])
    design.setdefault("strategy_scores", {})
    design.setdefault("unknown_information", [])
    fp = design["final_prompt"]
    meta = {
        "design_request_id": request_id,
        "model": model,
        "model_version": (settings.OPENAI_VISION_MODEL or ""),
        "attempts": attempts,
        "elapsed_seconds": elapsed,
        "image_count": len(prepared),
        "canvas": canvas,
        "target_market": bs.get("country") or "US 美国",
        "final_prompt_sha256": _prompt_hash(fp),
        "final_prompt_chars": len(fp),
        "validation": "passed",
    }
    log_payload = {
        "design_request_id": request_id, "model": model, "attempts": attempts,
        "elapsed_seconds": elapsed, "strategy": design.get("strategy"),
        "strategy_score": design.get("strategy_score"),
        "layout_type": (design.get("layout_plan") or {}).get("layout_type"),
        "final_prompt_sha256": meta["final_prompt_sha256"],
        "final_prompt_chars": meta["final_prompt_chars"],
        "canvas": canvas, "image_count": len(prepared),
    }
    logger.info("[A+设计][DESIGN] %s", json.dumps(log_payload, ensure_ascii=False))
    return {"design": design, "meta": meta}


# ============================================================
# 方案存储 + 后台任务化（对标 AI 生视频：服务端 daemon 线程执行，
# 状态落库，切页/刷新后凭 design_request_id 恢复轮询，不受页面生命周期影响）
# ============================================================

def _design_db():
    """设计表会话与模型类（延迟导入，避免模块级循环依赖）"""
    import pkgutil
    import importlib

    import models as _m
    for _mod in pkgutil.iter_modules(_m.__path__):
        importlib.import_module(f"models.{_mod.name}")
    from database.database import SessionLocal
    from models.aplus_design import AplusDesign

    return SessionLocal(), AplusDesign


def start_design(items: List[Tuple[str, bytes]], *,
                 tenant_id: int, user_id: int,
                 product_info: str = "",
                 product_name: str = "",
                 brand_settings: Optional[Dict[str, Any]] = None,
                 aplus_type: str = "aplus_advanced",
                 extra: str = "",
                 no_text: bool = True,
                 preferred_strategy: str = "",
                 exclude_strategies: Optional[List[str]] = None,
                 layout_preference: str = "",
                 previous_concept_id: str = "",
                 sheet_count: int = 1) -> Dict[str, Any]:
    """启动后台设计任务：立即创建 designing 状态记录并返回 request_id。

    用户可切页/刷新；凭 design_request_id 轮询 get_design_status 恢复进度。
    """
    import threading

    request_id = uuid.uuid4().hex[:16]
    prev_id = previous_concept_id or ""
    # 换一换上下文：先读出上一版设计（GPT 据此选择不同策略/改变叙事与布局）
    prev_ctx = None
    if prev_id:
        prev_row = get_design(prev_id, tenant_id)
        if prev_row and prev_row.get("design"):
            prev_ctx = prev_row["design"]

    def _worker() -> None:
        # 看门狗：design_aplus 放入独立线程池执行，外层限时等待。
        # AI 调用槽（ai_call_slot，容量 3，阻塞获取）被其他业务占满时，
        # 设计线程可能长时间拿不到槽——看门狗保证任务行 6 分钟内必见结果。
        from concurrent.futures import ThreadPoolExecutor
        from concurrent.futures import TimeoutError as FutureTimeoutError

        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aplus-design-run")
        try:
            future = pool.submit(
                design_aplus, items,
                product_info=product_info, product_name=product_name,
                brand_settings=brand_settings, aplus_type=aplus_type,
                extra=extra, no_text=no_text,
                preferred_strategy=preferred_strategy,
                exclude_strategies=exclude_strategies,
                layout_preference=layout_preference,
                previous_concept=prev_ctx,
                concept_id=concept_id,  # 复用预创建行的 concept_id（轮询期间 ID 不变）
                sheet_count=sheet_count,  # 普通 A+ 内容组的模块张数（高级 A+ 恒为 1）
            )
            try:
                result = future.result(timeout=DESIGN_HARD_TIMEOUT)
            except FutureTimeoutError:
                logger.warning("[A+设计] %s 触发看门狗超时（%ss）", request_id, DESIGN_HARD_TIMEOUT)
                _fail_design_row(
                    request_id,
                    f"设计超时（{DESIGN_HARD_TIMEOUT}s，GPT 繁忙或调用阻塞），请重试",
                )
                return
            _finalize_design_row(request_id, result["design"], result["meta"],
                                 tenant_id, user_id, prev_id)
        except Exception as e:  # noqa: BLE001 — 后台线程兜底：失败必须可见
            logger.warning("[A+设计] %s 后台设计失败: %s", request_id, str(e)[:200])
            _fail_design_row(request_id, str(e)[:400])
        finally:
            # 不等待卡死的底层线程（若真阻塞在信号量上，随其释放自然结束）
            pool.shutdown(wait=False)

    th = threading.Thread(target=_worker, daemon=True, name=f"aplus-design-{request_id}")
    # 先落 designing 行（返回后线程再启动，避免竞态），version_number 在完成时计算
    import pkgutil
    import importlib

    import models as _m
    for _mod in pkgutil.iter_modules(_m.__path__):
        importlib.import_module(f"models.{_mod.name}")
    from database.database import SessionLocal
    from models.aplus_design import AplusDesign

    concept_id = uuid.uuid4().hex[:20]
    db = SessionLocal()
    try:
        db.add(AplusDesign(
            tenant_id=tenant_id, user_id=user_id,
            concept_id=concept_id,
            aplus_type=aplus_type,
            design_json=json.dumps({"concept_id": concept_id}, ensure_ascii=False),
            final_prompt="",  # designing 阶段尚无提示词（完成态回填；兼容历史 NOT NULL 约束）
            status="designing",
            design_request_id=request_id,
            previous_concept_id=prev_id or None,
            version_number=1,
        ))
        db.commit()
    finally:
        db.close()
    th.start()
    return {"design_request_id": request_id, "concept_id": concept_id,
            "status": "designing"}


def _finalize_design_row(request_id: str, design: Dict[str, Any],
                         meta: Dict[str, Any], tenant_id: int, user_id: int,
                         previous_concept_id: str) -> None:
    """后台设计完成：回填设计对象并计算版本号（换一换旧版标记 superseded）。"""
    _db, AplusDesign = _design_db()
    db = _db
    canvas = meta.get("canvas") or {}
    version = 1
    prev_id = previous_concept_id or ""
    try:
        if prev_id:
            prev = db.query(AplusDesign).filter(
                AplusDesign.concept_id == prev_id,
                AplusDesign.tenant_id == tenant_id,
            ).first()
            if prev:
                version = int(prev.version_number or 1) + 1
                prev.status = "superseded"
        row = db.query(AplusDesign).filter(
            AplusDesign.design_request_id == request_id).first()
        if not row:
            logger.warning("[A+设计] %s 完成但行已丢失", request_id)
            return
        row.concept_id = design.get("concept_id") or row.concept_id
        row.design_json = json.dumps(design, ensure_ascii=False)
        row.strategy = str(design.get("strategy") or "")
        row.strategy_score = int(design.get("strategy_score") or 0)
        row.layout_type = str((design.get("layout_plan") or {}).get("layout_type") or "")
        row.final_prompt = str(design.get("final_prompt") or "")
        row.prompt_hash = meta.get("final_prompt_sha256")
        row.target_market = str(meta.get("target_market") or "")
        row.canvas_spec = f"{canvas.get('width')}x{canvas.get('height')} {canvas.get('ratio')}"
        row.gpt_model = str(meta.get("model") or "")
        row.version_number = version
        row.status = "active"
        row.meta_json = json.dumps(meta, ensure_ascii=False)
        row.error_message = None
        db.commit()
    finally:
        db.close()


def _fail_design_row(request_id: str, error: str) -> None:
    _db, AplusDesign = _design_db()
    db = _db
    try:
        row = db.query(AplusDesign).filter(
            AplusDesign.design_request_id == request_id).first()
        if not row:
            return
        row.status = "failed"
        row.error_message = error[:480]
        db.commit()
    finally:
        db.close()


def get_design_status(design_request_id: str, tenant_id: int,
                      user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """后台设计状态查询（切页恢复轮询用）。active 时返回完整设计对象。

    自愈：designing 行超过看门狗时限仍无进展（进程重启/线程意外死亡），
    下次轮询时自动落 failed——用户不会无限期停留在"设计中"。
    """
    _db, AplusDesign = _design_db()
    db = _db
    try:
        q = db.query(AplusDesign).filter(
            AplusDesign.design_request_id == design_request_id,
            AplusDesign.tenant_id == tenant_id,
            AplusDesign.deleted_at.is_(None),
        )
        if user_id:
            q = q.filter(AplusDesign.user_id == user_id)
        row = q.first()
        if not row:
            return None
        if row.status == "designing" and row.updated_at is not None:
            import time as _time
            stale = _time.time() - row.updated_at.timestamp()
            if stale > DESIGN_HARD_TIMEOUT + 120:
                row.status = "failed"
                row.error_message = (
                    f"设计任务中断（{int(stale)}s 无进展，进程重启或线程异常），请重新设计"
                )
                db.commit()
                logger.warning("[A+设计] %s 陈旧 designing 行自愈为 failed（%ds 无进展）",
                               design_request_id, int(stale))
        out: Dict[str, Any] = {
            "status": row.status,
            "concept_id": row.concept_id,
            "version_number": row.version_number,
            "strategy": row.strategy,
            "layout_type": row.layout_type,
            "gpt_model": row.gpt_model,
            "error_message": row.error_message,
        }
        if row.status == "active" and row.design_json:
            try:
                design = json.loads(row.design_json)
            except Exception:
                design = {}
            meta = {}
            if row.meta_json:
                try:
                    meta = json.loads(row.meta_json)
                except Exception:
                    meta = {}
            out["design"] = design
            out["meta"] = meta
        return out
    finally:
        db.close()


def get_design(concept_id: str, tenant_id: int) -> Optional[Dict[str, Any]]:
    """按 concept_id 读取设计对象（生图任务提交/重试时校验与取 final_prompt 用）。"""
    import pkgutil
    import importlib

    import models as _m
    for _mod in pkgutil.iter_modules(_m.__path__):
        importlib.import_module(f"models.{_mod.name}")
    from database.database import SessionLocal
    from models.aplus_design import AplusDesign

    db = SessionLocal()
    try:
        row = db.query(AplusDesign).filter(
            AplusDesign.concept_id == concept_id,
            AplusDesign.tenant_id == tenant_id,
            AplusDesign.deleted_at.is_(None),
        ).first()
        if not row:
            return None
        try:
            design = json.loads(row.design_json)
        except Exception:
            return None
        return {
            "design": design,
            "concept_id": row.concept_id,
            "final_prompt": row.final_prompt,
            "prompt_hash": row.prompt_hash,
            "strategy": row.strategy,
            "version_number": row.version_number,
            "gpt_model": row.gpt_model,
        }
    finally:
        db.close()
