# -*- coding: utf-8 -*-
"""A+ 板块化原始提示词构造器（prompt_variant=aplus_structured 专用，纯函数无 IO）。

背景（2026-11-30 全面推翻旧"真实素材合成"抠图合成链路）：入口保留，改为
纯 ComfyUI A+ 生图——商品卡（AI 分析/手填）→ 板块化原始提示词 → PE 优化 → 出图。

对标 AI 生视频的结构化提示词（情节/环境/分镜：镜头一~四），A+ 用「板块」组织画面
内容：主视觉 / 卖点 / 场景 / 细节 / 留白。板块是创意指令（PE 自由决定具体构图），
不是 zones 坐标版式——排版不传入（无 572 版式契约）。

关键设计：
1. 高级A+ 概念重述：PE 对"高级A+"只有模糊认知是旧产出"白底陈列"的根因之一，
   把官方定义（1464×600 全宽沉浸式、≤7 富媒体模块、移动端 600×450、内容红线）
   写进 571 让 PE 可读。
2. PE 行为指令两态：
   - 有商品信息（AI 分析/手填）→ 权威锚定，不得重新识别/改写商品；
   - 无商品信息 → 指示 PE 先看参考图识别商品事实（PE 天然接参考图）再优化。
   两者都在 571 内让 PE 理解（符合"让 PE 分析再优化"的要求）。
"""
from typing import Any, Dict, Optional

# 高级A+ 官方定义（Amazon Seller Central GLG4RQK2Y2RJADU4）：写入 571 供 PE 理解
PREMIUM_APLUS_DEFINITION = """【什么是高级A+（Premium A+）】
亚马逊品牌备案卖家的增强版商品描述区，视觉与排版标准显著高于普通A+：
- 画布：桌面端全宽沉浸式横幅 1464×600（本图即按此目标尺寸设计，21:9 宽幅比例）
- 页面体系：高级A+ 页面由最多 7 个富媒体模块组成（可选 19 种），支持视频、热点、轮播；移动端另有 600×450 独立适配
- 视觉标准：全宽真实使用场景摄影质感（绝非白底棚拍或简单陈列）、排版层次丰富、专业品牌调性
- 内容红线：不得出现价格、促销、质保承诺、竞赛信息；禁水印、二维码、边框装饰"""

# PE 行为指令两态
_PE_ANCHOR_INFO = (
    "以下商品信息为运营确认的权威事实（含品名/品类/颜色/核心卖点/使用方式/使用场景）："
    "不得重新识别或改写商品、不得增删件数与图案、不得替换品类；"
    "仅在事实基础上优化画面描述与设计语言。"
)
_PE_IDENTIFY_INSTRUCTION = (
    "未提供商品信息：请先根据参考图识别商品（品类/颜色/图案/件数/使用方式），"
    "将识别结果作为事实锚定后再优化画面描述；无法从参考图确认的属性不得编造。"
)

# 五板块（对标生视频"分镜"；画面内容组织方式，具体构图交给 PE）
_SECTIONS = """【画面板块结构】（按商品特性灵活取舍数量与排布，避免机械等分栏）
[主视觉板块] 商品主体以真实使用状态呈现的大图，占据画面主导（居中或黄金分割位）；
[卖点板块] 从核心卖点取 1-3 个做可视化呈现（局部特写/视觉锚点），与主视觉呼应不喧宾夺主；
[场景板块] 使用场景氛围延展（环境/道具/光影），服务于商品用途；
[细节板块] 材质、工艺或特殊设计的特写点缀（如商品的特殊边缘/纹理）；
[留白板块] 为标题与文案预留的干净负空间（文字模式为"无文字"时必须保留整块区域）。"""

_TEXT_WITH_CLAUSE = (
    "画面可出现排版文字：只允许品牌文案，语言按目标市场，不出现价签、水印、社媒标识或 logo；"
    "留白板块可承载标题文案。"
)
_TEXT_NOT_CLAUSE = (
    "禁止：画面内出现任何可读的文字、字母、数字、价签、水印、社媒标识或 logo；"
    "商品自带的字母与图案不算文字，必须逐字保留；留白板块必须预留干净整块的文案负空间。"
)


def _brand_line(brand_settings: Optional[Dict[str, Any]]) -> str:
    """国家/语言/平台一行（缺失时用与主链路一致的默认值，保证不缺省）。"""
    bs = dict(brand_settings or {})
    country = str(bs.get("country") or "").strip() or "US 美国"
    language = str(bs.get("language") or "").strip() or "英语"
    platform = str(bs.get("platform") or "").strip() or "亚马逊"
    return f"目标市场 {country}；画面文字语言 {language}；发布平台 {platform}"


def build_structured_prompt(product_info: str,
                            brand_settings: Optional[Dict[str, Any]],
                            extra: str = "",
                            no_text: bool = True) -> str:
    """构造 571 原始提示词全文（prompt_variant=aplus_structured）。

    :param product_info: 商品卡（AI 分析产出或手填）；空 = 指示 PE 看图识别
    :param brand_settings: {country, language, platform, ...}
    :param extra: 用户附加要求，原样拼入
    :param no_text: 文字模式（True=无文字，True 时留白板块强制预留）
    """
    info = (product_info or "").strip()
    # 与主链路口径一致：纯数字/占位类输入视同未提供
    if info.isdigit():
        info = ""
    lines = [
        "【任务】设计一张高级A+（Premium A+）商品描述横幅图：根据商品的核心卖点、"
        "使用方式与使用场景，为指定销售市场与发布平台创作全宽沉浸式横幅。",
        PREMIUM_APLUS_DEFINITION,
    ]
    if info:
        lines += ["【商品信息（权威事实，PE 不得重新识别）】", _PE_ANCHOR_INFO, info]
    else:
        lines += ["【商品识别指令】", _PE_IDENTIFY_INSTRUCTION]
    lines.append(_SECTIONS)
    lines.append("【文字模式】" + (_TEXT_NOT_CLAUSE if no_text else _TEXT_WITH_CLAUSE))
    extra_clean = (extra or "").strip()
    if extra_clean:
        lines.append(f"【附加要求】{extra_clean}")
    lines.append(f"品牌与区域：{_brand_line(brand_settings)}")
    return "\n".join(lines)
