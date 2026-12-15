# -*- coding: utf-8 -*-
"""A+ 第三阶段：三锁 + One Prompt Per Module 规划层（纯函数，不触网不写库）。

设计来源：ecommerce-image-skills（amazon-a-plus / lifestyle-scene /
selling-point-infographic / multi-angle-set）的 identity lock + style lock +
one prompt per module 方法，适配本项目的 ComfyUI + Qwen Image 2.1 链路。

核心原则（与现有 ai_image_service 的分工）：
- 本模块只产出「文本」：571 的 module brief、572 的三锁契约。
- 不替换 submit_image_task 的任何链路；PoC 脚本把产出喂给现有 _build_workflow。
- Product Identity Lock 原样进 572（PE 输出之后拼接），PE 改写不到 ——
  解决 PE 改写商品名/颜色/结构的问题。
- Campaign Style Lock 每个任务派生一次、全模块共享 —— 解决 art direction
  按 seq 轮换导致的多图风格漂移。
- 未知事实一律不编造：只写参考图可观察或事实卡里已有的信息。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

# 模块任务白名单：每个模块只承担一个明确的展示任务
MODULE_KINDS = ("hero", "lifestyle", "detail")

MODULE_TASK = {
    "hero": "商品主体与核心价值：让商品成为画面唯一主角，一眼看清整套构成与主打颜色。",
    "lifestyle": "真实使用场景：商品按实际用途出现在使用瞬间，环境服务于商品而非抢主体。",
    "detail": "结构与材质细节：呈现最关键的工艺、连接件、纹理与印刷，帮助判断做工。",
}

MODULE_BRIEF = {
    "hero": (
        "画面任务：商品全景英雄图。整套商品完整可见、件数与事实卡一致；"
        "商品占画面主体，光线突出表面质感；背景干净、与商品主色呼应，不加任何文字。"
    ),
    "lifestyle": (
        "画面任务：真实使用场景图。按事实卡的用途让商品出现在自然的使用瞬间；"
        "人物/手部如需出现，商品仍是清晰主体，不得遮挡关键件；"
        "环境元素控制在陪衬地位，不加任何文字。"
    ),
    "detail": (
        "画面任务：结构与材质特写。选取最能体现做工的一到两处（连接件、缝线、纹理、印刷）；"
        "浅景深、纹理清晰可辨；不额外发明事实卡未记载的部件，不加任何文字。"
    ),
}

# 输出契约：确定性目标，与版式/比例无关的部分固定写死
_OUTPUT_CONTRACT = (
    "【输出契约 —— 最高优先级，PE 输出不得覆盖】\n"
    "目标画布 1464×600（Premium A+ 全图），按横向 2.44:1 构图；\n"
    "商品完整落在画面中央安全区（左右各留 8%、上下各留 10% 不计入主体），不得被裁切或贴边；\n"
    "画面中不出现任何文字、标语、水印、尺寸标注或社媒标识（文字由后期排版）；\n"
    "不得新增商品本体以外的销售件，不得改变组件数量、颜色、结构与印刷内容；\n"
    "不得新增事实卡禁止出现的对象，也不得把它们作为场景道具重新引入。"
)


def _first_str(*vals: Any) -> str:
    for v in vals:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def build_identity_lock(fact_card: Optional[Dict[str, Any]],
                        product_name: str = "") -> Dict[str, Any]:
    """从事实卡 + 用户确认商品名构建 Product Identity Lock。

    只取参考图可观察或事实卡已确认的信息；未提供的字段留空，绝不猜测。
    返回结构化字典，render_identity_lock() 负责渲染成契约文本。
    """
    card = fact_card if isinstance(fact_card, dict) else {}
    ident = card.get("product_identity") or {}
    components = [
        c for c in (card.get("components") or [])
        if isinstance(c, dict) and c.get("is_sold_item")
    ]
    parts: List[str] = []
    for c in components:
        name = _first_str(c.get("name"))
        if not name:
            continue
        qty = c.get("quantity", "待确认")
        colors = "、".join(str(x) for x in (c.get("color") or []) if str(x).strip())
        material = _first_str(c.get("material"))
        printed = "、".join(str(x) for x in (c.get("printed_details") or []) if str(x).strip())
        seg = f"{name}×{qty}"
        if colors:
            seg += f"（颜色：{colors}"
            if material:
                seg += f"；材质：{material}"
            if printed:
                seg += f"；印刷：{printed}"
            seg += "）"
        elif material:
            seg += f"（材质：{material}）"
        parts.append(seg)

    return {
        "name": _first_str(product_name, ident.get("name")),
        "category": _first_str(ident.get("category")),
        "parts": parts,
        "excluded": [
            str(x).strip() for x in (card.get("excluded_objects") or [])
            if isinstance(x, str) and x.strip()
        ],
        # 以下三项为第三阶段新增字段：事实卡未提供则留空，不编造
        "proportions": _first_str(
            (card.get("visual_identity_lock") or {}).get("proportions")
            if isinstance(card.get("visual_identity_lock"), dict) else ""
        ),
        "surface_finish": _first_str(
            (card.get("visual_identity_lock") or {}).get("surface_finish")
            if isinstance(card.get("visual_identity_lock"), dict) else ""
        ),
        "print_placement": _first_str(
            (card.get("visual_identity_lock") or {}).get("print_placement")
            if isinstance(card.get("visual_identity_lock"), dict) else ""
        ),
    }


def render_identity_lock(lock: Dict[str, Any]) -> str:
    """Identity Lock → 572 契约文本。所有模块共用、逐字一致。"""
    lines: List[str] = [
        "【商品身份锁 —— 以参考图为唯一依据，逐字保留，不得改写或替换】"
    ]
    name = _first_str(lock.get("name"))
    if name:
        lines.append(f"商品名称：{name}。画面必须呈现该商品本身，不得改名、不得替换为其他商品。")
    else:
        lines.append("商品名称未提供：不得自行命名商品，画面只呈现参考图中实际存在的商品。")
    parts = lock.get("parts") or []
    if parts:
        lines.append("组件与件数（唯一数量依据，不得增减、不得为填充画面重复整套商品）："
                     + "；".join(parts))
    else:
        lines.append("组件构成以参考图实际商品为准：不得增加、删除或替换任何部件；"
                     "无法从参考图确认的数量与结构一律不得编造。")
    for key, label in (
        ("proportions", "主体比例"),
        ("surface_finish", "表面视觉质感"),
        ("print_placement", "图案与印刷位置"),
    ):
        val = _first_str(lock.get(key))
        if val:
            lines.append(f"{label}：{val}（按此保留，不得改变）")
    excluded = lock.get("excluded") or []
    if excluded:
        lines.append("禁止出现的对象（不得作为场景道具重新引入）：" + "；".join(excluded))
    return "\n".join(lines)


def build_style_lock(fact_card: Optional[Dict[str, Any]],
                     art_direction: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """从 art direction + 事实卡视觉方向派生一次 Campaign Style Lock。

    关键：不按 seq 轮换 —— 所有模块共用同一份，保证色彩/光影/摄影风格一致。
    场景与景别由各模块 brief 自行决定，锁只约束"风格体系"而非"同一背景"。
    """
    card = fact_card if isinstance(fact_card, dict) else {}
    visual = card.get("visual_identity") or {}
    art = art_direction or {}
    return {
        "palette": _first_str(visual.get("color_direction")),
        "lighting": _first_str(art.get("lighting")),
        "background_family": _first_str(art.get("scene")),
        "mood": _first_str(visual.get("theme")),
        "photography_style": _first_str(visual.get("photography_style"), art.get("style")),
        "camera": _first_str(art.get("composition")),
        "category_label": _first_str(art.get("category_label")),
    }


def render_style_lock(lock: Dict[str, Any]) -> str:
    """Style Lock → 572 契约文本。所有模块逐字一致。"""
    lines: List[str] = [
        "【全局视觉风格锁 —— 同一 A+ 任务所有图片共用，不得逐张重新设计风格】"
    ]
    filled = False
    for key, label in (
        ("palette", "色彩体系"),
        ("lighting", "光线"),
        ("background_family", "背景环境体系"),
        ("mood", "品牌情绪"),
        ("photography_style", "摄影风格"),
        ("camera", "构图基调"),
    ):
        val = _first_str(lock.get(key))
        if val:
            lines.append(f"{label}：{val}")
            filled = True
    if not filled:
        lines.append("视觉风格以参考图为准：保持色彩、光影与摄影质感的一致性，"
                     "不同模块可换场景与景别，但风格体系必须统一。")
    lines.append("注意：本锁只约束风格一致性，不要求各模块使用相同背景或相同场景。")
    return "\n".join(lines)


def build_module_plan(kinds: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """生成 Module Plan：每个模块一个明确的展示任务（默认 hero/lifestyle/detail）。

    返回 [{kind, task, brief}, ...]，顺序稳定，便于 A/B 一一对应。
    """
    selected = list(kinds) if kinds else list(MODULE_KINDS)
    plan: List[Dict[str, Any]] = []
    for kind in selected:
        if kind not in MODULE_BRIEF:
            continue
        plan.append({
            "kind": kind,
            "task": MODULE_TASK[kind],
            "brief": MODULE_BRIEF[kind],
        })
    return plan


def build_module_brief_text(module: Dict[str, Any],
                            identity_lock: Dict[str, Any]) -> str:
    """571 输入：模块专属创意 brief（PE 可润色摄影语言）。

    只放"这张图要表达什么/怎么展示"，商品身份与风格不变量放 572。
    """
    name = _first_str(identity_lock.get("name"))
    subject = f"商品：{name}。" if name else "商品：以参考图实际商品为准。"
    return (
        f"{subject}\n"
        f"本图营销任务：{module.get('task', '')}\n"
        f"{module.get('brief', '')}\n"
        "按参考图实际商品设计画面，场景、机位与光线交给视觉表达；"
        "不得改变商品本身的形状、颜色、结构与件数。"
    )


def build_contract_text(identity_lock: Dict[str, Any],
                        style_lock: Dict[str, Any]) -> str:
    """572 输入：PIL（原样）+ CSL（统一）+ Output Contract，PE 之后拼接。"""
    return "\n\n".join([
        render_identity_lock(identity_lock),
        render_style_lock(style_lock),
        _OUTPUT_CONTRACT,
    ])
