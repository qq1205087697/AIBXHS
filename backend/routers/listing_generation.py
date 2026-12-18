import asyncio
import json
import logging
import os
import re
from typing import List, Optional

from fastapi import APIRouter, Depends
from openai import OpenAI
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from config import get_settings
from database.database import get_db, SessionLocal
from dependencies import get_current_user, PermissionChecker
from models.listing_generation import ListingGeneration
from models.forbidden_word import ForbiddenWord
from models.user import User
from services.amazon_page_service import fetch_asin_info

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/listing-generation", tags=["listing-generation"])

settings = get_settings()
try:
    ai_client = OpenAI(
        api_key=settings.OPENAI_API_KEY,
        base_url=settings.OPENAI_API_BASE
    ) if settings.OPENAI_API_KEY else None
except Exception:
    ai_client = None

# 根目录配置文件路径（listing_generator_config.json）
CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "listing_generator_config.json",
)

# 违禁词库适用位置：整份 Listing 生成时覆盖全部位置
ALL_POSITION_LABELS = ("标题", "五点描述", "产品描述", "后台 Search Terms（关键词）")


def load_config() -> dict:
    """加载根目录 listing_generator_config.json（utf-8-sig 兼容 BOM）"""
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
                return json.load(f)
    except Exception as e:
        logger.warning(f"加载Listing生成配置失败: {e}")
    return {}


def _is_admin(db: Session, user: User) -> bool:
    """判断当前用户是否为 admin 角色（只通过 role_id 检查，与 PermissionChecker 口径一致）"""
    if not user.role_id:
        return False
    role = db.execute(text("""
        SELECT code FROM roles WHERE id = :role_id AND deleted_at IS NULL
    """), {"role_id": user.role_id}).fetchone()
    return bool(role and role[0] == "admin")


def _flatten_forbidden_terms(forbidden_dict: dict) -> list:
    """展平 global_constraints.forbidden_terms 分类字典为禁用词列表"""
    terms = []
    for _, words in (forbidden_dict or {}).items():
        if isinstance(words, list):
            terms.extend([str(w).strip() for w in words if str(w).strip()])
    return terms


def _check_forbidden_terms(text_content: str, forbidden_list: list) -> list:
    """检查生成内容中的禁用词命中（词边界匹配，忽略大小写）"""
    hits = []
    lower = (text_content or "").lower()
    for w in forbidden_list:
        pattern = r"(?<![a-z0-9])" + re.escape(str(w).lower()) + r"(?![a-z0-9])"
        if re.search(pattern, lower):
            hits.append(str(w))
    return hits


def _get_library_forbidden_words(db: Session, tenant_id: int, site_group: str) -> list:
    """从违禁词库读取当前租户+站点区域+全部适用位置匹配的生效词条

    筛选条件：本租户、未删除、状态为生效中(active)、生效时间已到、失效时间未过；
    站点/位置存库为逗号分隔字符串，取回后在Python侧按精确项匹配。
    """
    now = __import__("datetime").datetime.now()
    rows = (
        db.query(ForbiddenWord)
        .filter(
            ForbiddenWord.tenant_id == tenant_id,
            ForbiddenWord.is_deleted == 0,
            ForbiddenWord.status == "active",
        )
        .all()
    )
    matched = []
    for r in rows:
        if r.effective_time and r.effective_time > now:
            continue
        if r.expiration_time and r.expiration_time <= now:
            continue
        sites = [s.strip() for s in (r.applicable_sites or "").split(",") if s.strip()]
        positions = [p.strip() for p in (r.applicable_positions or "").split(",") if p.strip()]
        if site_group not in sites:
            continue
        # 整份 Listing 生成：命中任一适用位置即纳入
        if not any(pos in positions for pos in ALL_POSITION_LABELS):
            continue
        word = (r.main_word or "").strip()
        if not word:
            continue
        matched.append({
            "main_word": word,
            "recommended_action": (r.recommended_action or "").strip(),
            "replacement_suggestion": (r.replacement_suggestion or "").strip(),
        })
    return matched


def _build_library_forbidden_block(words: list) -> str:
    """把违禁词库命中的词条拼成注入AI提示词的规避要求块"""
    if not words:
        return ""
    lines = []
    for w in words:
        if w["recommended_action"] == "替换为指定表达" and w["replacement_suggestion"]:
            lines.append(
                f"- 「{w['main_word']}」：禁止出现，必须替换为「{w['replacement_suggestion']}」，替换后的表达不得包含原词"
            )
        else:
            # 直接删除（无替换建议的替换类词条也按删除处理）
            lines.append(
                f"- 「{w['main_word']}」：直接删除，生成内容中不得以任何形式出现该词（含大小写变体、复数、连字符等变体）"
            )
    return (
        "\n\n违禁词规避要求（来自违禁词库，优先级最高，生成内容时必须严格执行）：\n"
        + "\n".join(lines)
    )


def _build_translation_source(
    title: str,
    item_highlights: str,
    bullet_points: str,
    description: str,
    search_terms: str,
    subject_matter: str,
) -> str:
    """按Listing分区结构构造翻译源文本（带分区标签+五点编号），保证翻译输出与原Listing逐段对照"""
    lines = []
    if (title or "").strip():
        lines.append(f"标题 Title: {title.strip()}")
    if (item_highlights or "").strip():
        lines.append(f"要点摘要 Item Highlights: {item_highlights.strip()}")
    if (bullet_points or "").strip():
        lines.append("五点描述 Bullet Points:")
        for i, b in enumerate([x.strip() for x in bullet_points.split("\n") if x.strip()], 1):
            lines.append(f"{i}. {b}")
    if (description or "").strip():
        lines.append(f"产品描述 Product Description: {description.strip()}")
    if (search_terms or "").strip():
        lines.append(f"后台搜索词 Search Terms: {search_terms.strip()}")
    if (subject_matter or "").strip():
        lines.append(f"主题词 Subject Matter: {subject_matter.strip()}")
    return "\n".join(lines)


def _parse_listing_json(raw: str) -> Optional[dict]:
    """解析AI返回的Listing JSON：剥离Markdown代码块，失败时截取最外层JSON片段"""
    text_content = (raw or "").strip()
    if not text_content:
        return None
    if text_content.startswith("```"):
        text_content = re.sub(r"^```(?:json)?\s*", "", text_content)
        text_content = re.sub(r"\s*```$", "", text_content).strip()
    try:
        parsed = json.loads(text_content)
    except Exception:
        m = re.search(r"\{.*\}", text_content, re.S)
        if not m:
            return None
        try:
            parsed = json.loads(m.group(1))
        except Exception:
            return None
    return parsed if isinstance(parsed, dict) else None


def _serialize(r: ListingGeneration) -> dict:
    """序列化一行；竞品ASIN存库为逗号分隔字符串，返回时拆成数组"""
    return {
        "id": r.id,
        "product_asin": r.product_asin or "",
        "competitor_asins": [a for a in (r.competitor_asins or "").split(",") if a],
        "marketplace": r.marketplace or "",
        "title": r.title or "",
        "item_highlights": r.item_highlights or "",
        "bullet_points": r.bullet_points or "",
        "product_description": r.product_description or "",
        "search_terms": r.search_terms or "",
        "subject_matter": r.subject_matter or "",
        "translation": r.translation or "",
        "status": r.status or "done",
        "error_message": r.error_message or "",
        "mode": r.mode or 1,
        "prompt": r.prompt or "",
        "images": [u for u in (r.images or "").split(",") if u],
        "created_by": r.created_by or "",
        "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
        "updated_at": r.updated_at.strftime("%Y-%m-%d %H:%M") if r.updated_at else "",
    }


class GeneratePayload(BaseModel):
    product_asin: str = ""
    competitor_asins: List[str] = []
    marketplace: str = "US"
    product_details: str = ""
    competitor_details: str = ""
    extra_requirements: str = ""
    mode: int = 1  # 1=参考竞品写Listing 2=创建新品Listing
    prompt: str = ""  # 新品模式提示词
    images: List[str] = []  # 新品模式产品图片URL（TOS）


class FetchAsinsPayload(BaseModel):
    asins: List[str] = []
    marketplace: str = "US"


@router.post("/fetch-asins", dependencies=[Depends(PermissionChecker("robot:listing:view"))])
async def fetch_asins(
    payload: FetchAsinsPayload,
):
    """批量抓取 ASIN 的亚马逊页面信息（标题/品牌/价格/五点/描述/产品参数）

    - 域名映射：US→amazon.com，UK→amazon.co.uk，EU→amazon.de
    - 抓取为同步IO，通过 asyncio.to_thread 放入线程池避免阻塞事件循环
    - 返回每条 ASIN 的结构化信息与拼接好的文本块（text 字段可直接填入生成表单）
    """
    asins = [a.strip().upper() for a in (payload.asins or []) if a.strip()]
    if not asins:
        return {"success": False, "message": "请提供至少一个ASIN"}
    if len(asins) > 6:
        return {"success": False, "message": "单次最多抓取6个ASIN"}

    marketplace = (payload.marketplace or "US").strip().upper()
    results = await asyncio.gather(*[
        asyncio.to_thread(fetch_asin_info, asin, marketplace) for asin in asins
    ])
    return {
        "success": True,
        "data": [
            {"asin": asin, "success": r["success"], "message": r["message"], "info": r["info"], "text": r["text"]}
            for asin, r in zip(asins, results)
        ],
    }


async def _run_generation_task(gen_id: int, params: dict):
    """后台生成任务：独立DB会话执行AI生成与翻译，完成/失败均更新记录状态

    - 请求接口只负责建记录并立即返回，本任务由 asyncio.create_task 在事件循环中调度
    - AI调用（同步SDK）通过 asyncio.to_thread 放入线程池，不阻塞事件循环
    """
    db = SessionLocal()
    try:
        row = db.query(ListingGeneration).filter(ListingGeneration.id == gen_id).first()
        if not row:
            return
        try:
            await _perform_generation(db, row, params)
            row.status = "done"
            row.error_message = None
            logger.info(f"[Listing生成] 后台任务完成 id={gen_id} product={row.product_asin}")
        except Exception as e:
            logger.error(f"[Listing生成] 后台任务失败 id={gen_id}: {e}")
            row.status = "failed"
            row.error_message = str(e)[:500]
        db.commit()
    finally:
        db.close()


async def _analyze_product_images(image_urls: List[str], prompt: str) -> str:
    """视觉AI预分析产品图片：识别产品（品类/外观/结构/配件）、场景、卖点

    有用户提示词时结合提示词一同分析；失败返回空串（生成流程降级为仅按文字资料创作）。
    """
    if not image_urls or not ai_client:
        return ""
    text = "请识别图片中的产品并分析：1）这是什么产品（品类、外观、结构、配件）；2）适用场景；3）核心卖点。用中文分点输出。"
    if (prompt or "").strip():
        text += "\n\n以下是用户输入的产品信息，请结合一同分析：\n" + prompt.strip()
    content: list = [{"type": "text", "text": text}]
    for u in image_urls:
        content.append({"type": "image_url", "image_url": {"url": u}})
    try:
        resp = await asyncio.to_thread(
            ai_client.chat.completions.create,
            model=settings.OPENAI_MODEL,
            messages=[{"role": "user", "content": content}],
            temperature=0.3,
            timeout=settings.OPENAI_TIMEOUT,
        )
        return resp.choices[0].message.content.strip() if resp.choices else ""
    except Exception as e:
        logger.warning(f"[Listing生成] 图片预分析失败: {e}")
        return ""


async def _perform_generation(db: Session, row: ListingGeneration, params: dict):
    """执行Listing生成核心流程：组装提示词→AI生成→解析→禁用词校验→中文翻译→回填记录字段

    生成失败（AI调用异常/解析失败/内容不完整）抛出异常，由调用方捕获后标记记录失败。
    """
    product_asin = row.product_asin
    competitors = [c.strip().upper() for c in (row.competitor_asins or "").split(",") if c.strip()]
    market_key = row.marketplace
    mode = row.mode or 1
    tenant_id = params["tenant_id"]

    config = load_config()
    input_config = config.get("input", {})
    profiles = config.get("market_profiles", {})
    profile = profiles.get(market_key, {})
    site = profile.get("site", f"亚马逊{market_key}站")
    market = profile.get("market", market_key)
    language = profile.get("language", "英语")
    localization_requirements = profile.get("localization_prompt", "")

    # ====== 违禁词库匹配：按站点区域读取生效词条（覆盖全部适用位置），注入AI规避要求 ======
    site_group = input_config.get("market_site_group_map", {}).get(market_key, "")
    library_forbidden_words = []
    if site_group:
        try:
            library_forbidden_words = _get_library_forbidden_words(db, tenant_id, site_group)
        except Exception as e:
            logger.warning(f"违禁词库读取失败: {e} (market={market_key})")
    library_forbidden_block = _build_library_forbidden_block(library_forbidden_words)
    all_forbidden_terms = _flatten_forbidden_terms(
        config.get("global_constraints", {}).get("forbidden_terms", {})
    ) + [w["main_word"] for w in library_forbidden_words]

    # ====== 组装提示词（按模式分支：1参考竞品 / 2创建新品） ======
    templates = config.get("prompt_templates", {})
    constraint_prompt = (config.get("global_constraints", {}).get("constraint_prompt") or "").strip()

    if mode == 2:
        # 新品模式：用户提示词 + 产品图片（多模态识别），可选竞品ASIN辅助抓取
        system_template = (templates.get("new_product_system") or "").strip()
        if not system_template:
            raise RuntimeError("配置文件缺少 prompt_templates.new_product_system 模板")

        # ====== 竞品页面抓取（选填）：逐个抓取，单个失败跳过，全部失败则仅引用提示词 ======
        competitor_details_text = "（未提供竞品信息，仅按用户提示词创作）"
        if competitors:
            parts = []
            for asin in competitors:
                try:
                    r = await asyncio.to_thread(fetch_asin_info, asin, market_key)
                    if r.get("success") and (r.get("text") or "").strip():
                        parts.append(f"--- 竞品 {asin} ---\n{r['text']}")
                    else:
                        logger.warning(f"[Listing生成] 竞品页面抓取失败: {asin}: {r.get('message')}")
                except Exception as e:
                    logger.warning(f"[Listing生成] 竞品页面抓取异常: {asin}: {e}")
            if parts:
                competitor_details_text = "\n\n".join(parts)

        replacements = {
            "{{site}}": site,
            "{{language}}": language,
            "{{localization_requirements}}": localization_requirements,
            "{{product_asin}}": product_asin or "未提供",
            "{{user_prompt}}": (row.prompt or "").strip() or "（未提供文字资料）",
            "{{competitor_details}}": competitor_details_text,
            "{{constraint_prompt}}": constraint_prompt,
        }

        # ====== 图片预分析（先识别图片是什么+场景+卖点，结合提示词），结果注入生成模板 ======
        # 必须在占位符替换前完成
        image_urls = [u.strip() for u in (row.images or "").split(",") if u.strip()]
        image_analysis = await _analyze_product_images(image_urls, row.prompt or "")
        replacements["{{image_analysis}}"] = image_analysis or "（未提供图片或分析失败，按用户文字资料创作）"

        system_prompt = system_template
        for k, v in replacements.items():
            system_prompt = system_prompt.replace(k, str(v))
        system_prompt += library_forbidden_block

        user_text = f"请根据以上产品资料生成可直接上架的Listing，站点：{site}。按系统指令输出JSON。"
        user_content: list = [{"type": "text", "text": user_text}]
        for img_url in image_urls:
            user_content.append({"type": "image_url", "image_url": {"url": img_url}})
    else:
        # 参考竞品模式：产品详情 + 竞品详情差异化生成
        system_template = (templates.get("system") or "").strip()
        if not system_template:
            raise RuntimeError("配置文件缺少 prompt_templates.system 模板")
        replacements = {
            "{{site}}": site,
            "{{market}}": market,
            "{{language}}": language,
            "{{localization_requirements}}": localization_requirements,
            "{{product_asin}}": product_asin,
            "{{competitor_asins}}": "、".join(competitors) if competitors else "（未提供）",
            "{{product_details}}": (params.get("product_details") or "").strip() or "（未提供，仅可使用品类常识性场景描述，不得虚构具体参数）",
            "{{competitor_details}}": (params.get("competitor_details") or "").strip() or "（未提供，仅按ASIN数量做竞品数量参考）",
            "{{extra_requirements}}": (params.get("extra_requirements") or "").strip() or "（无）",
            "{{constraint_prompt}}": constraint_prompt,
        }
        system_prompt = system_template
        for k, v in replacements.items():
            system_prompt = system_prompt.replace(k, str(v))
        system_prompt += library_forbidden_block

        user_content = (
            f"请为我方产品 {product_asin} 生成差异化Listing，参考竞品："
            f"{'、'.join(competitors) if competitors else '无'}，站点：{site}。"
            "按系统指令输出JSON。"
        )

    logger.info(
        f"[Listing生成] mode={mode} product={product_asin} "
        f"competitors={competitors} market={market_key} library_words={len(library_forbidden_words)} images={len([u for u in (row.images or '').split(',') if u.strip()])}"
    )

    # ====== AI调用（同步SDK放入线程池，避免阻塞事件循环） ======
    try:
        response = await asyncio.to_thread(
            ai_client.chat.completions.create,
            model=settings.OPENAI_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=settings.OPENAI_TEMPERATURE,
            timeout=settings.OPENAI_TIMEOUT,
        )
        raw = response.choices[0].message.content.strip() if response.choices else ""
    except Exception as e:
        logger.error(f"Listing生成AI调用失败: {e}")
        raise RuntimeError(f"AI生成失败: {str(e)}")

    listing = _parse_listing_json(raw)
    if not listing:
        raise RuntimeError("AI返回内容解析失败，请重试")

    title = str(listing.get("title") or "").strip()[:500]
    item_highlights = str(listing.get("item_highlights") or "").strip()[:1000]
    bullets = listing.get("bullet_points") or []
    if isinstance(bullets, str):
        bullets = [b.strip() for b in bullets.split("\n") if b.strip()]
    bullets = [str(b).strip() for b in bullets if str(b).strip()]
    bullet_points = "\n".join(bullets)
    product_description = str(listing.get("product_description") or "").strip()
    search_terms = str(listing.get("search_terms") or "").strip()[:500]
    subject_matter = str(listing.get("subject_matter") or "").strip()[:500]

    if not title or not bullets:
        raise RuntimeError("AI生成内容不完整（缺少标题或五点描述），请重试")

    # ====== 代码层禁用词校验（配置文件禁用词 + 违禁词库主词） ======
    full_text = "\n".join([title, item_highlights, bullet_points, product_description, search_terms, subject_matter])
    forbidden_hits = _check_forbidden_terms(full_text, all_forbidden_terms)
    if forbidden_hits:
        logger.warning(f"[Listing生成] 命中禁用词: {forbidden_hits} (product={product_asin})")

    # ====== 中文翻译（独立调用，失败不影响主内容）：按Listing分区结构对照翻译 ======
    translation = ""
    trans_template = (templates.get("translation") or "").strip()
    trans_source = _build_translation_source(
        title, item_highlights, bullet_points, product_description, search_terms, subject_matter,
    )
    if trans_template and trans_source:
        try:
            trans_resp = await asyncio.to_thread(
                ai_client.chat.completions.create,
                model=settings.OPENAI_MODEL,
                messages=[
                    {"role": "system", "content": trans_template},
                    {"role": "user", "content": trans_source},
                ],
                temperature=0.3,
                timeout=settings.OPENAI_TIMEOUT,
            )
            translation = trans_resp.choices[0].message.content.strip() if trans_resp.choices else ""
        except Exception as te:
            logger.warning(f"[Listing生成] 中文翻译生成失败: {te} (product={product_asin})")

    # ====== 回填记录字段 ======
    row.title = title
    row.item_highlights = item_highlights
    row.bullet_points = bullet_points
    row.product_description = product_description
    row.search_terms = search_terms
    row.subject_matter = subject_matter
    row.translation = translation
    db.commit()


@router.post("/generate", dependencies=[Depends(PermissionChecker("robot:listing:generate"))])
async def generate_listing(
    payload: GeneratePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """异步生成差异化Listing：立即创建记录（status=generating）并返回，AI生成由后台任务执行

    - 前端通过生成队列轮询列表接口获取生成状态（generating/done/failed）
    - 提示词模板与市场档案从根目录 listing_generator_config.json 读取
    - 注入违禁词库生效词条规避要求，生成后做代码层禁用词校验
    - AI调用通过 asyncio.to_thread 放入线程池执行，避免阻塞事件循环
    """
    if not ai_client:
        return {"success": False, "message": "AI服务未配置，请检查.env中的OPENAI_API_KEY"}

    mode = payload.mode if payload.mode in (1, 2) else 1
    product_asin = (payload.product_asin or "").strip().upper()
    competitors = [a.strip().upper() for a in (payload.competitor_asins or []) if a.strip()]
    prompt = (payload.prompt or "").strip()
    image_urls = [u.strip() for u in (payload.images or []) if u.strip().startswith("http")]

    # ====== 按模式校验必填项 ======
    if mode == 2:
        if not prompt:
            return {"success": False, "message": "请填写产品提示词（品牌、卖点、规格或图片说明）"}
    else:
        if not product_asin:
            return {"success": False, "message": "我方产品ASIN不能为空"}

    marketplace_input = (payload.marketplace or "").strip()

    config = load_config()
    alias_map = config.get("input", {}).get("site_alias_map", {})
    market_key = alias_map.get(marketplace_input) or alias_map.get(marketplace_input.upper()) \
        or marketplace_input.upper() or config.get("input", {}).get("market_profile_key", "US")

    # ====== 立即建记录落库（生成中状态），前端队列即时可见 ======
    row = ListingGeneration(
        tenant_id=current_user.tenant_id,
        product_asin=product_asin,
        competitor_asins=",".join(competitors),
        marketplace=market_key,
        mode=mode,
        prompt=prompt,
        images=",".join(image_urls),
        status="generating",
        created_by=current_user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    # ====== 后台任务执行生成（参数快照传入，不依赖请求作用域对象） ======
    params = {
        "tenant_id": current_user.tenant_id,
        "product_details": payload.product_details or "",
        "competitor_details": payload.competitor_details or "",
        "extra_requirements": payload.extra_requirements or "",
    }
    asyncio.create_task(_run_generation_task(row.id, params))

    return {"success": True, "data": {"record": _serialize(row)}}


@router.get("", dependencies=[Depends(PermissionChecker("robot:listing:view"))])
async def list_generations(
    mode: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """生成记录列表（租户隔离+软删除过滤，按创建时间倒序）

    可见范围：管理员可见租户内所有创建人的记录，其他用户仅可见自己创建的记录。
    mode：可选筛选（1参考竞品/2创建新品），不传返回全部。
    """
    query = db.query(ListingGeneration).filter(
        ListingGeneration.tenant_id == current_user.tenant_id,
        ListingGeneration.is_deleted == 0,
    )
    if mode in (1, 2):
        query = query.filter(ListingGeneration.mode == mode)
    if not _is_admin(db, current_user):
        query = query.filter(ListingGeneration.created_by == current_user.username)
    rows = query.order_by(ListingGeneration.created_at.desc(), ListingGeneration.id.desc()).all()
    return {"success": True, "data": [_serialize(r) for r in rows]}


class OptimizePromptPayload(BaseModel):
    """新品提示词优化请求（images：产品图片URL，有图时结合图片识别分析）"""
    prompt: str = ""
    images: List[str] = []


@router.post("/optimize-prompt", dependencies=[Depends(PermissionChecker("robot:listing:generate"))])
async def optimize_prompt(payload: OptimizePromptPayload):
    """AI优化新品提示词：将输入信息拆分为【场景】/【卖点】/【适用人群】结构

    - 提供图片时先识别图片（产品/场景/卖点），与提示词一同分析
    - 无图片时纯文本拆分整理
    """
    if not ai_client:
        return {"success": False, "message": "AI服务未配置，请检查.env中的OPENAI_API_KEY"}
    text = (payload.prompt or "").strip()
    image_urls = [u.strip() for u in (payload.images or []) if u.strip().startswith("http")]
    if not text and not image_urls:
        return {"success": False, "message": "请先输入产品提示词或上传产品图片"}

    config = load_config()
    opt_template = (config.get("prompt_templates", {}).get("prompt_optimizer") or "").strip()
    if not opt_template:
        return {"success": False, "message": "配置文件缺少 prompt_templates.prompt_optimizer 模板"}

    user_text = text or "（未提供文字资料，请根据图片识别产品并按格式输出）"
    if image_urls:
        user_content: list = [{"type": "text", "text": user_text}]
        for u in image_urls:
            user_content.append({"type": "image_url", "image_url": {"url": u}})
        messages = [
            {"role": "system", "content": opt_template},
            {"role": "user", "content": user_content},
        ]
    else:
        messages = [
            {"role": "system", "content": opt_template},
            {"role": "user", "content": user_text},
        ]

    try:
        resp = await asyncio.to_thread(
            ai_client.chat.completions.create,
            model=settings.OPENAI_MODEL,
            messages=messages,
            temperature=0.4,
            timeout=settings.OPENAI_TIMEOUT,
        )
        optimized = resp.choices[0].message.content.strip() if resp.choices else ""
    except Exception as e:
        logger.error(f"[Listing生成] 提示词优化失败: {e}")
        return {"success": False, "message": f"提示词优化失败: {str(e)}"}

    if not optimized:
        return {"success": False, "message": "AI返回内容为空，请重试"}
    return {"success": True, "data": {"prompt": optimized}}


@router.get("/{generation_id}", dependencies=[Depends(PermissionChecker("robot:listing:view"))])
async def get_generation(
    generation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """生成记录详情"""
    row = (
        db.query(ListingGeneration)
        .filter(
            ListingGeneration.id == generation_id,
            ListingGeneration.tenant_id == current_user.tenant_id,
            ListingGeneration.is_deleted == 0,
        )
        .first()
    )
    if not row:
        return {"success": False, "message": "记录不存在"}
    if not _is_admin(db, current_user) and (row.created_by or "") != (current_user.username or ""):
        return {"success": False, "message": "仅管理员可查看他人创建的记录"}
    return {"success": True, "data": _serialize(row)}


@router.post("/{generation_id}/translate", dependencies=[Depends(PermissionChecker("robot:listing:view"))])
async def translate_generation(
    generation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """生成/返回记录的中文翻译

    - 记录已有翻译时直接返回（翻译在生成时已落库）
    - 历史记录无翻译时调用AI生成并持久化到 translation 列
    """
    row = (
        db.query(ListingGeneration)
        .filter(
            ListingGeneration.id == generation_id,
            ListingGeneration.tenant_id == current_user.tenant_id,
            ListingGeneration.is_deleted == 0,
        )
        .first()
    )
    if not row:
        return {"success": False, "message": "记录不存在"}
    if not _is_admin(db, current_user) and (row.created_by or "") != (current_user.username or ""):
        return {"success": False, "message": "仅管理员可操作他人创建的记录"}

    if (row.translation or "").strip():
        return {"success": True, "data": {"translation": row.translation}}

    if not ai_client:
        return {"success": False, "message": "AI服务未配置，请检查.env中的OPENAI_API_KEY"}

    config = load_config()
    trans_template = (config.get("prompt_templates", {}).get("translation") or "").strip()
    if not trans_template:
        return {"success": False, "message": "配置文件缺少 prompt_templates.translation 模板"}

    trans_source = _build_translation_source(
        row.title or "",
        row.item_highlights or "",
        row.bullet_points or "",
        row.product_description or "",
        row.search_terms or "",
        row.subject_matter or "",
    )
    if not trans_source:
        return {"success": False, "message": "记录内容为空，无法翻译"}

    try:
        trans_resp = await asyncio.to_thread(
            ai_client.chat.completions.create,
            model=settings.OPENAI_MODEL,
            messages=[
                {"role": "system", "content": trans_template},
                {"role": "user", "content": trans_source},
            ],
            temperature=0.3,
            timeout=settings.OPENAI_TIMEOUT,
        )
        translation = trans_resp.choices[0].message.content.strip() if trans_resp.choices else ""
    except Exception as e:
        logger.error(f"[Listing生成] 翻译生成失败: {e} (id={generation_id})")
        return {"success": False, "message": f"翻译生成失败: {str(e)}"}

    if not translation:
        return {"success": False, "message": "AI返回翻译为空，请重试"}

    row.translation = translation
    db.commit()
    return {"success": True, "data": {"translation": translation}}


@router.delete("/{generation_id}", dependencies=[Depends(PermissionChecker("robot:listing:delete"))])
async def delete_generation(
    generation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """软删除生成记录"""
    row = (
        db.query(ListingGeneration)
        .filter(
            ListingGeneration.id == generation_id,
            ListingGeneration.tenant_id == current_user.tenant_id,
            ListingGeneration.is_deleted == 0,
        )
        .first()
    )
    if not row:
        return {"success": False, "message": "记录不存在"}
    if not _is_admin(db, current_user) and (row.created_by or "") != (current_user.username or ""):
        return {"success": False, "message": "仅管理员可操作他人创建的记录"}
    row.is_deleted = 1
    db.commit()
    return {"success": True}
