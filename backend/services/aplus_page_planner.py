# -*- coding: utf-8 -*-
"""A+ Page Planner（第五阶段）：策略 → 页面内容结构 → 模块视觉任务 → Prompt Compiler。

职责边界（任务书 §四/§十五，2026-12-01）：
- 策略池（STRATEGY_POOL）决定商业表达方向——保持不变，本模块不做策略选择
- Page Planner：把主策略+辅助策略转换为页面内容结构（模块规划 + coverage_plan）
- Module Planner：每个模块的独立视觉任务（Module Planner 必备字段）
- **Prompt Compiler：纯程序把页面规划编译成 Qwen 直连的中文分区分镜式执行提示词**
  —— 布局 JSON 与执行提示词由同一份数据生成，结构性一致（根治"布局与提示词不一致"）
- 不引入额外付费模型调用：页面规划由现有单次 GPT 流式调用输出（文本方案书 v3），
  本模块只做解析/校验/编译/硬过滤复核（全部纯程序）

三种任务形态（§五）：
- A. 单张高级 A+：主策略 1 个 + 可融合辅助策略 ≤1 个（不得多策略硬塞单张）
- B. 普通 A+：按模块规格分别规划（每模块明确任务）
- C. 完整 A+ 内容组：总体主策略 + 其他策略分配到不同模块（Campaign Style Lock 全局统一）
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# Module Planner 必备字段（§六）——缺失即判模块不合法
MODULE_REQUIRED_FIELDS = (
    "module_strategy", "marketing_purpose", "product_components",
    "required_evidence", "scene", "visual_subject", "composition",
    "camera", "lighting", "color", "subject_position", "text_policy",
    "safe_area", "forbidden_content",
)

# 模块标题行 / 字段行解析
_MOD_HEAD_RE = re.compile(
    r"^\[模块[一二三四五六七八九十\d]+\][ \t]*：([^｜\n]+)｜role=([a-z_]+)"
    r"[ \t]*｜x=(-?[\d.]+)[ \t]*y=(-?[\d.]+)[ \t]*w=(-?[\d.]+)[ \t]*h=(-?[\d.]+)")


def _sec(text: str, marker: str, markers: Tuple[str, ...]) -> str:
    """截取段落标记到下一个段落标记之间的内容"""
    i = text.find(marker)
    if i < 0:
        return ""
    start = i + len(marker)
    ends = [text.find(m, start) for m in markers if m != marker]
    ends = [e for e in ends if e > start]
    return text[start:min(ends)] if ends else text[start:]


def _strip_fences(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"```\s*$", "", t).strip()
    return t


# ============================================================
# 后端策略硬过滤复核（§三.2：硬过滤由后端再次校验，不完全依赖 GPT）
# ============================================================

def backend_strategy_check(strategy_key: str, design: Dict[str, Any]) -> Optional[str]:
    """对 GPT 选出的策略做后端硬过滤复核。返回过滤原因（None=通过）。

    依据商品卡事实（product_facts/components）做数据依赖检查——
    缺必要事实的策略不允许靠其他维度高分放行。
    """
    fact_text = "；".join(str(f.get("fact") or "") for f in (design.get("product_facts") or []))
    comps = design.get("components") or []
    if strategy_key == "whats_included" and not comps:
        return "缺少真实组件清单（[组件] 行），包装清单策略无法保证真实性"
    if strategy_key == "size_compatibility" and not re.search(
            r"尺寸|寸|厘米|cm|mm|英寸", fact_text):
        return "缺少真实尺寸数据，尺寸适配策略禁止编造尺寸"
    if strategy_key == "comparison_selection" and not re.search(
            r"对比|竞品|版本|款式|型号", fact_text):
        return "缺少已验证的比较资料，对比策略禁止虚构差异"
    if strategy_key == "brand_story" and "品牌" not in fact_text:
        return "缺少真实品牌资料，品牌故事策略禁止虚构"
    if strategy_key == "value_proposition" and "卖点" not in fact_text:
        return "缺少核心卖点事实，价值主张必须基于事实证据"
    return None


# ============================================================
# 文本方案书 v3 解析（策略可追溯 + 模块化页面规划）
# ============================================================

def parse_plan_v3(raw: Optional[str], canvas: Dict[str, Any]
                  ) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """解析 v3 文本方案书：【商品卡】【策略评分】【模块规划】【coverage_plan】。

    与 v2（【执行提示词】由 GPT 直写）的区别：执行提示词由 Prompt Compiler
    从模块规划程序化编译——布局与提示词结构性一致。
    """
    errors: List[str] = []
    text = _strip_fences(raw or "")
    if not text:
        return None, ["模型返回内容为空"]
    markers = ("【商品卡】", "【策略评分】", "【模块规划】", "【coverage_plan】")

    card = _sec(text, "【商品卡】", markers)
    score_sec = _sec(text, "【策略评分】", markers)
    modules_sec = _sec(text, "【模块规划】", markers)
    coverage_sec = _sec(text, "【coverage_plan】", markers)

    for name, sec in (("【商品卡】", card), ("【策略评分】", score_sec),
                      ("【模块规划】", modules_sec), ("【coverage_plan】", coverage_sec)):
        if not sec.strip():
            errors.append(f"方案书缺少{name}段（四段标记必须齐全且顺序一致）")

    # ---- 商品卡 ----
    facts: List[Dict[str, Any]] = []
    comps: List[Dict[str, Any]] = []
    unknown: List[str] = []
    usage_line = ""
    for line in card.splitlines():
        m = re.match(r"^[ \t]*[\[【]([^】\]]{1,20})[\]】][ \t]*：?[ \t]*(.+)$", line.strip())
        if not m or not m.group(2).strip():
            continue
        label, val = m.group(1).strip(), m.group(2).strip()
        if label == "待确认":
            unknown = [s.strip() for s in re.split(r"[；;]", val)
                       if s.strip() and val != "无"]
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
            if label == "使用方式":
                usage_line = val
            facts.append({"fact": f"{label}：{val}", "source": "design_text"})
    if not facts:
        errors.append("【商品卡】没有可解析的 [标签]：内容 行")

    # ---- 策略评分（可追溯）----
    def _sf(name: str) -> str:
        m = re.search(rf"^{name}[：:][ \t]*(.+)$", score_sec, re.M)
        return m.group(1).strip() if m else ""

    primary = _sf("主策略")
    score_m = re.search(r"^策略得分[：:][ \t]*(\d{1,3})", score_sec, re.M)
    score_reason = _sf("评分依据")
    evidence_refs = [s.strip() for s in re.split(r"[、,，]", _sf("证据引用")) if s.strip()]
    missing_evidence = _sf("缺失证据")
    aux = _sf("辅助策略")
    if aux.lower() in ("无", ""):
        aux = ""
    filter_reason = _sf("过滤说明")
    concept_name = _sf("方案名")
    marketing_objective = _sf("营销目标")
    target_need = _sf("消费者需求")
    summary = _sf("方案摘要")
    narrative_m = re.search(r"^内容叙事[：:][ \t]*(.+)$", score_sec, re.M)
    scores_table: Dict[str, int] = {}
    st_m = re.search(r"^策略得分表[：:][ \t]*(.+)$", score_sec, re.M)
    if st_m:
        for kv in re.split(r"[、\s]+", st_m.group(1).strip()):
            if ":" in kv or "：" in kv:
                k, v = re.split(r"[：:]", kv, maxsplit=1)
                try:
                    scores_table[k.strip()] = int(re.sub(r"\D", "", v) or 0)
                except ValueError:
                    pass

    if not primary:
        errors.append("【策略评分】缺少「主策略：」")
    if not score_m:
        errors.append("【策略评分】缺少「策略得分：」")
    if not score_reason:
        errors.append("【策略评分】缺少「评分依据：」（score_reason 可追溯性要求）")
    if not evidence_refs:
        errors.append("【策略评分】缺少「证据引用：」（evidence_refs 可追溯性要求）")

    # ---- 模块规划（Module Planner 字段）----
    style_lock: Dict[str, str] = {}
    lock_m = re.search(r"^风格锁[：:][ \t]*(.+)$", modules_sec, re.M)
    if lock_m:
        for kv in re.split(r"[；;]", lock_m.group(1)):
            if "=" in kv:
                k, v = kv.split("=", 1)
                style_lock[k.strip()] = v.strip()
    if not style_lock:
        errors.append("【模块规划】缺少「风格锁：」（Campaign Style Lock 必须全局统一）")
    lt_m = re.search(r"^布局类型[：:][ \t]*([a-z_]+)", modules_sec, re.M)
    layout_type = lt_m.group(1).strip() if lt_m else ""
    if not layout_type:
        errors.append("【模块规划】缺少「布局类型：」")

    modules: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    idx = 0
    for line in modules_sec.splitlines():
        s = line.strip()
        hm = _MOD_HEAD_RE.match(s)
        if hm:
            idx += 1
            cur = {
                "module_id": f"module_{idx:02d}",
                "title": hm.group(1).strip(),
                "role": hm.group(2),
                "x_percent": float(hm.group(3)),
                "y_percent": float(hm.group(4)),
                "width_percent": float(hm.group(5)),
                "height_percent": float(hm.group(6)),
            }
            modules.append(cur)
            continue
        if cur is None or not s or s.startswith(("风格锁", "布局类型")):
            continue
        if "：" in s or ":" in s:
            k, v = re.split(r"[：:]", s, maxsplit=1)
            k = k.strip()
            if k in MODULE_REQUIRED_FIELDS:
                cur[k] = v.strip()
    if not modules:
        errors.append("【模块规划】没有可解析的模块行（[模块一]：标题｜role=…｜x=… y=… w=… h=…）")
    else:
        for m_ in modules:
            miss = [f for f in MODULE_REQUIRED_FIELDS if not str(m_.get(f) or "").strip()]
            if miss:
                errors.append(f"模块 {m_['module_id']} 缺少字段：{'、'.join(miss)}")
        if len(modules) > 4:
            errors.append(f"模块数量 {len(modules)} 超过单张高级A+上限（2~4 个分区）")
        if len(modules) < 2:
            errors.append("单张高级A+至少需要 2 个模块（主视觉+辅助表达）")

    coverage_text = coverage_sec.strip()
    if not coverage_text:
        errors.append("方案书缺少【coverage_plan】段（商品信息覆盖机制）")

    regions = [{"region_id": m["module_id"], "role": m["role"],
                "x_percent": m["x_percent"], "y_percent": m["y_percent"],
                "width_percent": m["width_percent"], "height_percent": m["height_percent"],
                "visual_content": f"{m.get('visual_subject', '')}；{m.get('scene', '')}",
                "text_content": (m.get("text_policy", "") if "标题" in str(m.get("text_policy", "")) else ""),
                "product_position": m.get("subject_position", ""),
                "background": m.get("scene", ""), "connection": ""}
               for m in modules]
    design: Dict[str, Any] = {
        "concept_name": concept_name or "",
        "strategy": primary,
        "strategy_score": int(score_m.group(1)) if score_m else 0,
        "score_reason": score_reason,
        "evidence_refs": evidence_refs,
        "missing_evidence": missing_evidence,
        "aux_strategy": aux,
        "filter_reason": filter_reason,
        "strategy_scores": scores_table,
        "marketing_objective": marketing_objective,
        "target_customer_need": target_need,
        "concept_summary": summary,
        "product_facts": facts,
        "components": comps,
        "verified_claims": [],
        "unknown_information": unknown,
        "content_narrative": [s.strip() for s in re.split(r"→", narrative_m.group(1))
                              if s.strip()] if narrative_m else [],
        "module_plan": modules,
        "layout_plan": {
            "layout_type": layout_type, "regions": regions,
            "visual_hierarchy": ["main_product"],
        },
        "page_plan": {"style_lock": style_lock,
                      "usage_line": usage_line,
                      "coverage_plan": coverage_text},
        "final_prompt": "",  # 由 compile_prompt 程序化编译
    }
    return design, errors


# ============================================================
# Prompt Compiler：页面规划 → Qwen 直连执行提示词（纯程序，布局与提示词同源）
# ============================================================

def _pos_label(x: float, w: float) -> str:
    cx = x + w / 2
    if cx < 33:
        return "左侧"
    if cx > 66:
        return "右侧"
    return "中部"


def compile_prompt(design: Dict[str, Any], canvas: Dict[str, Any],
                   text_mode_no_text: bool = True) -> str:
    """从页面规划（模块字段 + 风格锁 + 商品事实）程序化编译执行提示词。

    同一份数据既生成布局 JSON 又生成提示词——两者结构性一致由构造保证。
    """
    w = int(canvas.get("width") or 1464)
    h = int(canvas.get("height") or 600)
    ratio = canvas.get("ratio") or "21:9"
    pp = design.get("page_plan") or {}
    lock = pp.get("style_lock") or {}
    usage = pp.get("usage_line") or ""
    comps_text = "、".join(
        f"{c.get('name')}×{c.get('quantity')}" for c in (design.get("components") or []))

    lines: List[str] = [
        f"【画布规格】{w}×{h}（{ratio}），亚马逊高级A+横幅，单幅连贯的整体商业设计。",
        "【商品身份锁】以参考图商品为唯一依据："
        + (f"组件清单：{comps_text}；" if comps_text else "")
        + (f"使用方式：{usage}；" if usage else "")
        + "逐项锁定件数/组成/每件颜色/图案印刷/造型结构（长杆/插接/组装关系）/材质外观/比例姿态；"
        "不得重新设计、不得替换、不得增删组件、不得重复（照片卡片内的商品同样受此约束）。",
        "【视觉风格基线】三层堆叠设计："
        + f"背景层={lock.get('背景家族', '真实使用场景实景')}（有陈设、有景深、有窗光氛围，禁止纯色无缝背景墙）；"
        + "卡片层=圆角白框照片卡片（同边框粗细/同圆角半径/同投影风格，主次分明、错落有序，"
        "部分卡片边缘压过背景陈设，卡片内商品完整可见）；"
        + ("排版层=大标题+副标题+件数信息条（文案仅来自真实卖点，语言按目标市场）；"
           if not text_mode_no_text else
           "排版层=干净的文案负空间（保留标题位构图，负空间不超过画布 15%）；")
        + f"色彩呼应={lock.get('色彩体系', '商品主色出现在环境装饰中')}。",
        "【统一风格】"
        + f"色彩体系={lock.get('色彩体系', '')}；光线={lock.get('光线', '')}；"
        f"摄影风格={lock.get('摄影风格', '')}；情绪基调={lock.get('情绪基调', '')}；"
        f"相机风格={lock.get('相机风格', '')}；背景家族={lock.get('背景家族', '')}；"
        "全画面唯一光源、各分区背景无缝衔接为一个真实场景。",
    ]
    text_policies: List[str] = []
    forbids: List[str] = []
    for i, m in enumerate(design.get("module_plan") or [], start=1):
        cn = ["一", "二", "三", "四", "五"][i - 1] if i <= 5 else str(i)
        pos = _pos_label(m["x_percent"], m["width_percent"])
        lines.append(
            f"【分区{cn}】{m.get('title', '')} | 画面{pos}约{int(m['width_percent'])}%×{int(m['height_percent'])}%")
        content = "；".join(filter(None, [
            m.get("camera"), m.get("composition"), m.get("visual_subject"),
            m.get("scene"), m.get("lighting"),
            f"商品位置：{m.get('subject_position')}" if m.get("subject_position") else "",
            f"必须证明：{m.get('required_evidence')}" if m.get("required_evidence") else "",
        ]))
        lines.append(f"【内容】：{content}")
        tp = str(m.get("text_policy") or "")
        if tp:
            text_policies.append(f"分区{cn}：{tp}")
        fb = str(m.get("forbidden_content") or "")
        if fb:
            forbids.append(fb)

    lines.append("【文字区说明】" + ("；".join(text_policies) if text_policies
                                    else "全画面为干净的文案负空间（保留标题位构图）"))
    lines.append("【负面约束】禁止：修改商品外观/替换商品/增删组件/改变颜色图案印刷/改变数量/"
                 "改变商品结构（长杆改底座、杆长变短等）/出现任何文字字母数字水印价格标签"
                 "（允许文字模式下仅限排版层文案）/无关装饰元素/商品平铺陈列照/商品被遮挡或裁切"
                 + ("；各模块特别禁止：" + "；".join(forbids) if forbids else ""))
    return "\n".join(lines)


# ============================================================
# 页面规划校验 + 商品信息覆盖检查（§八）
# ============================================================

def validate_page_plan(design: Dict[str, Any], canvas: Dict[str, Any],
                       components_min: int = 0) -> List[str]:
    """页面规划校验：模块字段/坐标/覆盖机制/套装总览。返回错误列表。"""
    errors: List[str] = []
    modules = design.get("module_plan") or []
    if not modules:
        return ["页面规划没有模块"]

    # 坐标合法性（复用布局校验的几何规则）
    from services.aplus_gpt_design import _validate_layout
    errors.extend(_validate_layout(design.get("layout_plan") or {}, canvas))

    # 模块独立目的与重复表达（§六.1/§六.2）
    purposes = [str(m.get("marketing_purpose") or "").strip() for m in modules]
    if any(not p for p in purposes):
        errors.append("存在缺少 marketing_purpose 的模块（每个模块必须有独立展示目的）")
    dup = {p for p in purposes if p and purposes.count(p) > 1}
    if dup:
        errors.append(f"模块营销目的重复表达：{'、'.join(sorted(dup))}")

    # 商品组件覆盖（§八 coverage_plan 程序复核）
    comps = design.get("components") or []
    if len(comps) >= components_min and components_min > 0:
        covered_text = "；".join(
            str(m.get("product_components") or "") + str(m.get("visual_subject") or "")
            for m in modules)
        missing = [c["name"] for c in comps
                   if c["name"] not in covered_text]
        if missing:
            errors.append(f"以下组件未在任何模块中覆盖：{'、'.join(missing)}")

    # 套装总览
    if len(comps) >= 2:
        fp = str(design.get("final_prompt") or "")
        pp_text = str(design.get("page_plan") or {})
        if "总览" not in fp and "全套" not in fp and "总览" not in pp_text:
            errors.append("套装商品缺少「全套组成总览」模块")

    # 文字模式联动（§十）：无文字模式必须有排版负空间规划
    for m in modules:
        tp = str(m.get("text_policy") or "")
        if not tp:
            errors.append(f"模块 {m.get('module_id')} 缺少 text_policy（文字模式联动要求）")
            break
    return errors


# ============================================================
# v4（第六阶段 2026-12-01）：图片类型纠偏——高级A+ 单幅横幅 / 普通A+ 独立模块
# ============================================================
# 根因（审计 FACT）：
# 1. v3 把"三层堆叠+卡片层"写成硬性要求且校验器强制"卡片"字样 → 每张高级A+
#    都输出卡片拼贴（任务 #144/#145/e54ec582 实拍），违反"布局由商品特点决定"。
# 2. compile_prompt 逐分区堆叠 14 字段 + 身份锁/基线/风格锁整段 → 3161 字符，
#   存在大量重复（风格锁字段在基线与统一风格重复、组件清单多处重复）。
# v4 原则：
# - 高级A+ = 一张 1464×600 完整连续商业横幅（单设计对象，七段式提示词 300~600 字）
# - 普通A+ = 多张各自独立的 970×600 内容模块（每张一个营销任务，八段式 250~500 字）
# - 卡片/分栏只是候选手法，由商品特点决定；商品自带印刷文字必须保留

_BANNER_FIELDS = ("图片类型", "目标尺寸", "画面主题", "商品展示", "场景设计",
                  "整体构图", "摄影风格", "文字模式", "辅助视觉", "商品约束", "禁止内容")
_MODULE_EXTRA = ("模块策略", "展示目标")


def _parse_objects(sec: str) -> List[Dict[str, str]]:
    """【画面设计】段 → 设计对象列表（[设计N]：<策略>(主/辅) 头行 + 字段行）"""
    objs: List[Dict[str, str]] = []
    cur: Optional[Dict[str, str]] = None
    for line in sec.splitlines():
        s = line.strip()
        hm = re.match(r"^\[设计[一二三四五六七八九十\d]+\][ \t]*：(.+)$", s)
        if hm:
            cur = {"module_strategy": hm.group(1).strip()}
            objs.append(cur)
            continue
        if cur is None or not s:
            continue
        if "：" in s or ":" in s:
            k, v = re.split(r"[：:]", s, maxsplit=1)
            k = k.strip()
            if k in _BANNER_FIELDS:
                cur[k] = v.strip()
    return objs


def parse_design_v4(raw: Optional[str], canvas: Dict[str, Any]
                    ) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """解析 v4 文本方案书：【商品卡】【策略评分】【画面设计】(+【coverage_plan】可选)。

    高级A+：画面设计段含 1 个设计对象（单幅横幅）。
    普通A+：含 N 个设计对象（每张 970×600 一个营销任务）。
    """
    errors: List[str] = []
    text = _strip_fences(raw or "")
    if not text:
        return None, ["模型返回内容为空"]
    markers = ("【商品卡】", "【策略评分】", "【画面设计】")
    card = _sec(text, "【商品卡】", markers)
    score_sec = _sec(text, "【策略评分】", markers)
    design_sec = _sec(text, "【画面设计】", markers)
    if not design_sec.strip():
        errors.append("方案书缺少【画面设计】段")
    if not card.strip():
        errors.append("方案书缺少【商品卡】段")

    # 商品卡（同 v3）
    facts: List[Dict[str, Any]] = []
    comps: List[Dict[str, Any]] = []
    unknown: List[str] = []
    usage_line = ""
    for line in card.splitlines():
        m = re.match(r"^[ \t]*[\[【]([^】\]]{1,20})[\]】][ \t]*：?[ \t]*(.+)$", line.strip())
        if not m or not m.group(2).strip():
            continue
        label, val = m.group(1).strip(), m.group(2).strip()
        if label == "待确认":
            unknown = [s.strip() for s in re.split(r"[；;]", val)
                       if s.strip() and val != "无"]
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
            if label == "使用方式":
                usage_line = val
            facts.append({"fact": f"{label}：{val}", "source": "design_text"})
    if not facts:
        errors.append("【商品卡】没有可解析的 [标签]：内容 行")

    # 策略评分（可追溯字段同 v3）
    def _sf(name: str) -> str:
        m = re.search(rf"^{name}[：:][ \t]*(.+)$", score_sec, re.M)
        return m.group(1).strip() if m else ""

    primary = _sf("主策略")
    score_m = re.search(r"^策略得分[：:][ \t]*(\d{1,3})", score_sec, re.M)
    score_reason = _sf("评分依据")
    evidence_refs = [s.strip() for s in re.split(r"[、,，]", _sf("证据引用")) if s.strip()]
    aux = _sf("辅助策略")
    if aux.lower() in ("无", ""):
        aux = ""
    filter_reason = _sf("过滤说明")
    concept_name = _sf("方案名")
    marketing_objective = _sf("营销目标")
    target_need = _sf("消费者需求")
    summary = _sf("方案摘要")
    narrative_m = re.search(r"^内容叙事[：:][ \t]*(.+)$", score_sec, re.M)
    scores_table: Dict[str, int] = {}
    st_m = re.search(r"^策略得分表[：:][ \t]*(.+)$", score_sec, re.M)
    if st_m:
        for kv in re.split(r"[、\s]+", st_m.group(1).strip()):
            if ":" in kv or "：" in kv:
                k, v = re.split(r"[：:]", kv, maxsplit=1)
                try:
                    scores_table[k.strip()] = int(re.sub(r"\D", "", v) or 0)
                except ValueError:
                    pass
    if not primary:
        errors.append("【策略评分】缺少「主策略：」")
    if not score_m:
        errors.append("【策略评分】缺少「策略得分：」")
    if not score_reason:
        errors.append("【策略评分】缺少「评分依据：」")
    if not evidence_refs:
        errors.append("【策略评分】缺少「证据引用：」")

    # 画面设计对象
    objs = _parse_objects(design_sec)
    if not objs:
        errors.append("【画面设计】没有可解析的设计对象（[设计一]：<策略>(主) 头行 + 字段行）")
    else:
        for i, o in enumerate(objs, start=1):
            miss = [f for f in _BANNER_FIELDS if not str(o.get(f) or "").strip()]
            if miss:
                errors.append(f"设计对象 {i} 缺少字段：{'、'.join(miss)}")

    design: Dict[str, Any] = {
        "concept_name": concept_name or "",
        "strategy": primary,
        "strategy_score": int(score_m.group(1)) if score_m else 0,
        "score_reason": score_reason,
        "evidence_refs": evidence_refs,
        "aux_strategy": aux,
        "filter_reason": filter_reason,
        "strategy_scores": scores_table,
        # 兼容字段（前端方案弹窗与既有校验消费）：营销目标/摘要/叙事 来自【策略评分】段
        "marketing_objective": marketing_objective,
        "target_customer_need": target_need,
        "concept_summary": summary,
        "content_narrative": [s.strip() for s in re.split(r"→", narrative_m.group(1))
                              if s.strip()] if narrative_m else [],
        # module_plan 由设计对象合成（每个对象=一个营销任务）
        "module_plan": [
            {"module_id": f"module_{i:02d}",
             "module_type": str(o.get("图片类型") or "banner"),
             "title": str(o.get("画面主题") or "")[:40],
             "content": str(o.get("商品展示") or "")}
            for i, o in enumerate(objs, start=1)
        ],
        "product_facts": facts,
        "components": comps,
        "verified_claims": [],
        "unknown_information": unknown,
        "page_plan": {"usage_line": usage_line},
        "design_objects": objs,
        "final_prompt": "",   # 单对象（banner）由编译器生成
        "sheet_prompts": [],  # 内容组（module）逐张编译
    }
    return design, errors


def _text_mode_clause(tp: str, no_text: bool) -> str:
    """文字模式段：无文字/指定语言 + 商品自带印刷文字保留条款（§十）"""
    keep = ("商品自带的印刷文字、字母与图案（如商品本身印刷的装饰字样）属于商品视觉内容，"
            "必须原样保留，不属于外部营销文案。")
    if no_text:
        return (f"无文字：画面不出现任何外部营销文字、字母、数字、水印或价格标签；{tp}。{keep}")
    return f"指定语言文案：{tp or '由文案候选经事实校验后程序排版'}。{keep}"


def compile_banner_prompt(obj: Dict[str, Any], design: Dict[str, Any],
                          canvas: Dict[str, Any], no_text: bool = True) -> str:
    """高级A+ 七段式执行提示词（目标 300~600 中文字符，非硬性截断）。"""
    w = int(canvas.get("width") or 1464)
    h = int(canvas.get("height") or 600)
    comps = design.get("components") or []
    usage = (design.get("page_plan") or {}).get("usage_line") or ""
    lock_text = "以参考图商品为唯一依据"
    if comps:
        lock_text += "：" + "、".join(f"{c.get('name')}×{c.get('quantity')}"
                                      for c in comps)
    if usage:
        lock_text += f"；使用方式：{usage}"
    cons = str(obj.get("商品约束") or "").strip()
    if not cons or cons in ("无", "以参考图为准"):
        cons = "逐项锁定件数、颜色、图案印刷、造型结构与比例姿态"
    forbid = str(obj.get("禁止内容") or "").strip()
    aux_vis = str(obj.get("辅助视觉") or "").strip()
    lines = [
        f"【整体主题】{obj.get('画面主题', '')}",
        f"【商品展示】{obj.get('商品展示', '')}",
        f"【场景设计】{obj.get('场景设计', '')}",
        f"【整体构图】{obj.get('整体构图', '')}"
        + (f"（{w}×{h} 横向单幅画面）" if f"{w}" not in str(obj.get('整体构图', '')) else ""),
        f"【摄影风格】{obj.get('摄影风格', '')}",
        "【文字模式】" + _text_mode_clause(obj.get("文字模式", ""), no_text)
        + (f" 可保留的辅助视觉：{aux_vis}。" if aux_vis and aux_vis != "无" else ""),
        f"【商品约束】{lock_text}；{cons}；不得修改商品真实外观、结构、颜色、图案和确认数量"
        + (f"；禁止：{forbid}" if forbid and forbid != "无" else ""),
    ]
    return "\n".join(lines)


def compile_module_prompt(obj: Dict[str, Any], design: Dict[str, Any],
                          canvas: Dict[str, Any], no_text: bool = True) -> str:
    """普通A+ 八段式模块执行提示词（目标 250~500 中文字符，非硬性截断）。"""
    w = int(canvas.get("width") or 970)
    h = int(canvas.get("height") or 600)
    comps = design.get("components") or []
    usage = (design.get("page_plan") or {}).get("usage_line") or ""
    lock_text = "以参考图商品为唯一依据"
    if comps:
        lock_text += "：" + "、".join(f"{c.get('name')}×{c.get('quantity')}"
                                      for c in comps)
    if usage:
        lock_text += f"；使用方式：{usage}"
    cons = str(obj.get("商品约束") or "").strip()
    if not cons or cons in ("无", "以参考图为准"):
        cons = "逐项锁定件数、颜色、图案印刷、造型结构与比例姿态"
    forbid = str(obj.get("禁止内容") or "").strip()
    ms = obj.get("module_strategy", "")
    return "\n".join([
        f"【模块策略】{ms}",
        f"【展示目标】{obj.get('展示目标') or obj.get('画面主题', '')}",
        f"【商品内容】{obj.get('商品展示', '')}",
        f"【使用场景】{obj.get('场景设计', '')}",
        f"【画面构图】{obj.get('整体构图', '')}"
        + (f"（{w}×{h}）" if f"{w}" not in str(obj.get('整体构图', '')) else ""),
        "【视觉风格】" + obj.get("摄影风格", "") + "（与整套 A+ 内容组统一）",
        "【文字模式】" + _text_mode_clause(obj.get("文字模式", ""), no_text),
        f"【商品约束】{lock_text}；{cons}；不得修改商品真实外观、结构、颜色、图案和确认数量"
        + (f"；禁止：{forbid}" if forbid and forbid != "无" else ""),
    ])
