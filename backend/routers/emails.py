from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import text
from database.database import get_db
from dependencies import get_current_user
from models.user import User
from pydantic import BaseModel, Field
from typing import Optional
import ast
import asyncio
import json
import logging
import httpx
from openai import OpenAI
from config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()

try:
    ai_client = OpenAI(
        api_key=settings.OPENAI_API_KEY,
        base_url=settings.OPENAI_API_BASE
    ) if settings.OPENAI_API_KEY else None
except Exception:
    ai_client = None

router = APIRouter(prefix="/emails", tags=["emails"])


def is_admin_user(user: User, db: Session) -> bool:
    """判断用户是否是管理员（通过 role_id）"""
    if not user.role_id:
        return False
    role = db.execute(text("""
        SELECT code FROM roles WHERE id = :role_id AND deleted_at IS NULL
    """), {"role_id": user.role_id}).fetchone()
    return role and role[0] == "admin"

# 飞书 webhook - 邮件回复通知地址（从根目录 .env 的 FEISHU_EMAIL_WEBHOOK_URL 读取）
FEISHU_WEBHOOK_URL = settings.FEISHU_EMAIL_WEBHOOK_URL

SITE_NAME_MAP = {
    "amazon_us": "美国", "amazon_uk": "英国", "amazon_de": "德国",
    "amazon_jp": "日本", "amazon_au": "澳洲", "amazon_fr": "法国",
    "amazon_it": "意大利", "amazon_es": "西班牙", "amazon_ca": "加拿大",
    "amazon_in": "印度", "amazon_mx": "墨西哥", "amazon_br": "巴西",
    "amazon_nl": "荷兰", "amazon_se": "瑞典", "amazon_pl": "波兰",
    "amazon_be": "比利时", "amazon_tr": "土耳其", "amazon_ae": "阿联酋",
    "amazon_sa": "沙特", "amazon_sg": "新加坡", "amazon_eg": "埃及",
}

LANGUAGE_NAME_MAP = {
    "en": "英语", "de": "德语", "fr": "法语", "ja": "日语",
    "it": "意大利语", "es": "西班牙语", "pt": "葡萄牙语",
    "nl": "荷兰语", "sv": "瑞典语", "pl": "波兰语",
    "tr": "土耳其语", "ar": "阿拉伯语", "zh": "中文",
    "ko": "韩语", "hi": "印地语", "ru": "俄语",
}

def get_site_name(site: str) -> str:
    return SITE_NAME_MAP.get(site, site)

def get_language_name(lang: str) -> str:
    return LANGUAGE_NAME_MAP.get(lang, lang)

def get_importance_level(mail_subject: str) -> str:
    if not mail_subject:
        return "normal"
    urgent_keywords = ['修改订单', '发票请求', '取消订单']
    for kw in urgent_keywords:
        if kw in mail_subject:
            return "urgent"
    medium_keywords = ['退货和换货', '配送和追踪', '商品定制']
    for kw in medium_keywords:
        if kw in mail_subject:
            return "medium"
    return "normal"

IMPORTANCE_LABEL_MAP = {
    "urgent": "紧急",
    "medium": "中等",
    "normal": "一般",
}


def parse_mail_context(raw) -> list:
    """解析 all_mail_content 字段：存储的是 Python repr 风格的列表字符串（单引号字典），转为 [{time, role, content}, ...]"""
    if not raw:
        return []
    if isinstance(raw, list):
        parsed = raw
    else:
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            try:
                parsed = ast.literal_eval(raw)
            except (ValueError, SyntaxError):
                logger.warning("all_mail_content 解析失败，按原文回退: %s", str(raw)[:100])
                return []
    if not isinstance(parsed, list):
        return []
    result = []
    for item in parsed:
        if isinstance(item, dict):
            result.append({
                "time": str(item.get("time") or ""),
                "role": str(item.get("role") or ""),
                "content": str(item.get("content") or ""),
            })
    return result

class UpdateFollowUpRequest(BaseModel):
    """更新跟进状态请求"""
    follow_up_status: int = Field(..., description="跟进状态：0=未跟进，1=已跟进")


class BatchUpdateFollowUpRequest(BaseModel):
    """批量更新跟进状态请求"""
    email_ids: list = Field(..., min_length=1, description="邮件ID列表")
    follow_up_status: int = Field(..., description="跟进状态：0=未跟进，1=已跟进")

class UpdateNeedReplyRequest(BaseModel):
    """更新需要回复状态请求"""
    need_reply: int = Field(..., description="需要回复：0=不需要，1=需要")
    reply_text: Optional[str] = Field(None, description="回复内容")


class AIReplyRequest(BaseModel):
    """AI生成回复请求"""
    requirements: Optional[str] = Field(None, description="自定义回复需求（为空则根据邮件上下文自动生成）")


class TranslateRequest(BaseModel):
    """AI翻译请求"""
    text: str = Field(..., description="要翻译的文本")
    direction: str = Field("to_zh", description="翻译方向：to_zh=译为中文，to_en=译为英文")


@router.get("/")
async def get_email_messages(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页条数"),
    buyer_mail_number_search: str = Query(None, description="买家邮件号搜索"),
    store_name_search: str = Query(None, description="账号名称搜索"),
    follow_up_status: int = Query(None, description="跟进状态筛选：0-未跟进，1-已跟进"),
    mail_subject: str = Query(None, description="邮件主题筛选"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """获取邮件信息列表（支持分页、搜索）"""
    try:
        logger.info(f"用户 {current_user.username} (ID:{current_user.id}) 请求获取邮件列表")
        
        where_conditions = ["e.tenant_id = :tenant_id"]
        params = {"tenant_id": current_user.tenant_id, "limit": page_size, "offset": (page - 1) * page_size}

        if not is_admin_user(current_user, db):
            params["user_id"] = current_user.id
            where_conditions.append("""
                e.store_id IN (
                    SELECT s.id FROM stores s
                    WHERE s.group_id IN (
                        SELECT DISTINCT s2.group_id FROM stores s2
                        INNER JOIN user_stores us ON s2.id = us.store_id
                        WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                          AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                    )
                )
            """)

        if buyer_mail_number_search:
            where_conditions.append("e.buyer_mail_number LIKE :buyer_mail_number_search")
            params["buyer_mail_number_search"] = f"%{buyer_mail_number_search}%"

        if store_name_search:
            where_conditions.append("s.name LIKE :store_name_search")
            params["store_name_search"] = f"%{store_name_search}%"

        if follow_up_status is not None:
            where_conditions.append("e.follow_up_status = :follow_up_status")
            params["follow_up_status"] = follow_up_status

        if mail_subject:
            where_conditions.append("e.mail_subject LIKE :mail_subject")
            params["mail_subject"] = f"%{mail_subject}%"

        where_clause = " AND ".join(where_conditions) if where_conditions else "1=1"

        order_by_clause = "e.reply_date DESC"

        count_query = text(f"""
            SELECT COUNT(*)
            FROM email_messages e
            LEFT JOIN stores s ON e.store_id = s.id
            WHERE {where_clause}
        """)
        count_result = db.execute(count_query, params)
        total = count_result.scalar()
        
        logger.info(f"找到 {total} 条邮件记录")

        query = text(f"""
            SELECT
                e.id,
                e.tenant_id,
                e.store_id,
                e.site,
                e.language,
                e.mail_subject,
                e.mail_content,
                e.mail_content_chinese,
                e.buyer_mail_number,
                e.ai_reply_content,
                e.reply_date,
                s.name AS store_name,
                e.follow_up_status,
                e.need_reply,
                e.reply_text,
                e.reply_text_time,
                e.all_mail_content,
                e.order_num,
                e.ASIN,
                e.ai_reply_content_tran
            FROM email_messages e
            LEFT JOIN stores s ON e.store_id = s.id
            WHERE {where_clause}
            ORDER BY {order_by_clause}
            LIMIT :limit OFFSET :offset
        """)

        result = db.execute(query, params)
        emails = result.fetchall()

        # 复用页面优化机器人的逻辑：按ASIN关联产品库取主图（platform_products -> products.main_image）
        from routers.product_page_info import get_main_image_map
        from services.tos_service import build_thumbnail_url
        image_map = get_main_image_map(db, current_user.tenant_id, [row[18] for row in emails])

        email_data = []
        for row in emails:
            email_data.append({
                "id": str(row[0]),
                "tenant_id": row[1] or "",
                "store_id": row[2] or "",
                "site": row[3] or "",
                "language": row[4] or "",
                "mail_subject": row[5] or "",
                "mail_content": row[6] or "",
                "mail_content_chinese": row[7] or "",
                "buyer_mail_number": row[8] or "",
                "ai_reply_content": row[9] or "",
                "reply_date": row[10].strftime("%Y-%m-%d %H:%M:%S") if row[10] is not None else "",
                "store_name": row[11] or "",
                "follow_up_status": row[12] or 0,
                "need_reply": row[13] or 0,
                "reply_text": row[14] or "",
                "reply_text_time": row[15].strftime("%Y-%m-%d %H:%M:%S") if row[15] is not None else "",
                "mail_context": parse_mail_context(row[16]),
                "order_num": row[17] or "",
                "asin": row[18] or "",
                "ai_reply_content_tran": row[19] or "",
                "main_image_url": image_map.get(row[18] or "", ""),
                "main_image_thumb_url": build_thumbnail_url(image_map.get(row[18] or "", ""), 128),
                "importance_level": get_importance_level(row[5] or ""),
            })
        
        logger.info(f"返回 {len(email_data)} 条邮件记录")
        
        return {
            "success": True,
            "data": email_data,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": (total + page_size - 1) // page_size if total > 0 else 0
        }

    except Exception as e:
        logger.error(f"获取邮件列表失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"获取邮件列表失败: {str(e)}")


@router.get("/store-names")
async def get_store_names(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """获取所有店铺名称（去重），用于下拉选择"""
    try:
        if not is_admin_user(current_user, db):
            query = text("""
                SELECT DISTINCT s.name FROM stores s
                WHERE s.tenant_id = :tenant_id
                  AND s.deleted_at IS NULL
                  AND s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
                ORDER BY s.name
            """)
            result = db.execute(query, {"user_id": current_user.id, "tenant_id": current_user.tenant_id})
        else:
            query = text("SELECT DISTINCT name FROM stores WHERE tenant_id = :tenant_id ORDER BY name")
            result = db.execute(query, {"tenant_id": current_user.tenant_id})

        names = [row[0] for row in result.fetchall() if row[0]]
        return {"success": True, "data": names}
    except Exception as e:
        logger.error(f"获取店铺名称列表失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"获取店铺名称列表失败: {str(e)}")


@router.get("/unfollowed-count")
async def get_unfollowed_count(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """获取未跟进邮件数量（按重要程度分类）"""
    try:
        dep_filter = ""
        dep_params = {"tenant_id": current_user.tenant_id}
        if not is_admin_user(current_user, db):
            dep_filter = """ AND e.store_id IN (
                SELECT s.id FROM stores s
                WHERE s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
            )"""
            dep_params["user_id"] = current_user.id

        query = text(f"""
            SELECT
                SUM(CASE WHEN e.mail_subject LIKE '%修改订单%'
                         OR e.mail_subject LIKE '%发票请求%'
                         OR e.mail_subject LIKE '%取消订单%' THEN 1 ELSE 0 END) as urgent,
                SUM(CASE WHEN e.mail_subject LIKE '%退货和换货%'
                         OR e.mail_subject LIKE '%配送和追踪%'
                         OR e.mail_subject LIKE '%商品定制%' THEN 1 ELSE 0 END) as medium,
                SUM(CASE WHEN e.mail_subject NOT LIKE '%修改订单%'
                         AND e.mail_subject NOT LIKE '%发票请求%'
                         AND e.mail_subject NOT LIKE '%取消订单%'
                         AND e.mail_subject NOT LIKE '%退货和换货%'
                         AND e.mail_subject NOT LIKE '%配送和追踪%'
                         AND e.mail_subject NOT LIKE '%商品定制%' THEN 1 ELSE 0 END) as normal,
                COUNT(*) as total
            FROM email_messages e
            WHERE e.tenant_id = :tenant_id AND e.follow_up_status = 0{dep_filter}
        """)

        result = db.execute(query, dep_params)
        row = result.fetchone()

        return {
            "success": True,
            "data": {
                "urgent": row[0] or 0,
                "medium": row[1] or 0,
                "normal": row[2] or 0,
                "total": row[3] or 0,
            }
        }
    except Exception as e:
        logger.error(f"获取未跟进邮件数量失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"获取未跟进邮件数量失败: {str(e)}")


@router.post("/translate")
async def translate_reply_text(
    request: TranslateRequest,
    current_user: User = Depends(get_current_user)
):
    """AI翻译文本：中英互译（to_zh=译为中文，to_en=译为英文）"""
    if not ai_client:
        raise HTTPException(status_code=503, detail="AI服务未配置")

    text_content = (request.text or "").strip()
    if not text_content:
        raise HTTPException(status_code=400, detail="翻译内容不能为空")

    if request.direction == "to_en":
        system_prompt = "你是一个专业翻译助手，请将以下文本翻译成地道的英文，只输出翻译结果，不要解释。"
    else:
        system_prompt = "你是一个专业翻译助手，请将以下文本翻译成中文，只输出翻译结果，不要解释。"

    try:
        # OpenAI SDK 同步客户端为阻塞调用，放入线程池执行，避免阻塞事件循环导致全站请求排队
        response = await asyncio.to_thread(
            ai_client.chat.completions.create,
            model=settings.OPENAI_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": text_content}
            ],
            temperature=0.3,
            timeout=60
        )
        translated = response.choices[0].message.content.strip() if response.choices else ""
        return {"success": True, "data": {"translated_text": translated}}
    except Exception as e:
        logger.error(f"AI翻译失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"AI翻译失败: {str(e)}")


@router.post("/{email_id}/ai-reply")
async def generate_ai_reply(
    email_id: str,
    request: AIReplyRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """AI生成邮件回复"""
    if not ai_client:
        raise HTTPException(status_code=503, detail="AI服务未配置")

    try:
        query = text("""
            SELECT e.mail_subject, e.mail_content, e.mail_content_chinese,
                   e.language, e.site, e.buyer_mail_number, e.all_mail_content, e.ai_reply_content
            FROM email_messages e
            LEFT JOIN stores s ON e.store_id = s.id
            WHERE e.id = :email_id AND e.tenant_id = :tenant_id
        """)
        result = db.execute(query, {"email_id": email_id, "tenant_id": current_user.tenant_id})
        row = result.fetchone()

        if not row:
            raise HTTPException(status_code=404, detail=f"邮件 {email_id} 不存在")

        mail_subject = row[0] or ""
        mail_content = row[1] or ""
        mail_content_chinese = row[2] or ""
        language = row[3] or "en"
        site_name = get_site_name(row[4] or "")
        buyer_email = row[5] or ""
        mail_context = parse_mail_context(row[6])
        ai_reply_content = row[7] or ""

        language_name = get_language_name(language)

        # 将对话记录（all_mail_content 解析结果）整理为多轮上下文文本，无解析结果时回退原文
        context_lines = []
        for msg in mail_context:
            role_name = "买家" if msg["role"] == "customer" else "卖家"
            context_lines.append(f"[{msg['time']}] {role_name}：\n{msg['content']}")
        conversation_text = "\n\n".join(context_lines) if context_lines else mail_content

        chinese_ref = f"\n\n邮件中文翻译参考：\n{mail_content_chinese}" if mail_content_chinese else ""
        site_info = f"站点：{site_name}" if site_name else ""

        requirements = (request.requirements or "").strip()
        if requirements:
            req_part = f"3. 以下是用户的自定义需求，请严格按要求回复：\n{requirements}"
        else:
            req_part = "3. 未提供自定义需求，请根据对话记录和邮件上下文自动生成合适的回复"

        if ai_reply_content:
            # 已回复过的邮件：生成全新的跟进回复，明确禁止重复已发送内容
            task_desc = "这封邮件此前已经回复过一次。现在买家还没撤回问题或需要再次跟进，请写一封全新的【跟进回复】。"
            avoid_part = f"""

已发送的回复（买家已经收到过，仅供你了解背景，新回复中严禁重复其中的任何观点、句式或措辞）：
{ai_reply_content}

新回复的写法要求：
- 不要复述"已发送回复"里说过的内容（例如价格可能变动、建议关注商品页等已表达过的意思一律换新角度）
- 从新角度推进沟通，例如：针对买家最初的问题提供补充信息或替代方案、跟进确认问题是否解决、主动提供进一步帮助
- 开头称呼可以感谢买家的耐心/再次联系，体现这是一封新的跟进邮件而不是重发"""
        else:
            task_desc = "请根据完整对话记录生成一封合适的回复邮件。"
            avoid_part = ""

        system_prompt = f"""你是专业的跨境电商客服人员。{task_desc}

要求：
1. 回复语言使用{language_name}撰写
2. 保持专业、友好的语气
{req_part}

请输出纯文本格式的回复内容，不要添加任何说明。"""

        user_prompt = f"""邮件主题：{mail_subject}
完整对话记录：
{conversation_text}{avoid_part}{chinese_ref}
{site_info}
买家邮箱：{buyer_email}"""

        logger.info(f"AI生成回复: 邮件ID={email_id}, 需求={requirements[:100] if requirements else '(自动生成)'}")

        # OpenAI SDK 同步客户端为阻塞调用，放入线程池执行，避免阻塞事件循环导致全站请求排队
        response = await asyncio.to_thread(
            ai_client.chat.completions.create,
            model=settings.OPENAI_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.7,
            timeout=120
        )

        reply_text = response.choices[0].message.content.strip() if response.choices else ""

        translate_response = await asyncio.to_thread(
            ai_client.chat.completions.create,
            model=settings.OPENAI_MODEL,
            messages=[
                {"role": "system", "content": "你是一个专业翻译助手，请将以下文本翻译成中文，只输出翻译结果。"},
                {"role": "user", "content": reply_text}
            ],
            temperature=0.3,
            timeout=60
        )

        reply_text_chinese = translate_response.choices[0].message.content.strip() if translate_response.choices else ""

        logger.info(f"AI回复生成成功: 邮件ID={email_id}, 回复长度={len(reply_text)}")

        return {
            "success": True,
            "data": {
                "reply_text": reply_text,
                "reply_text_chinese": reply_text_chinese
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"AI生成回复失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"AI生成回复失败: {str(e)}")


@router.get("/department-todos")
async def get_department_todos(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """获取当前用户的待办事项（按机器人类型汇总）"""
    try:
        if is_admin_user(current_user, db):
            dep_filter_review = ""
            dep_filter_email = ""
        else:
            dep_filter_review = """ AND r.store_id IN (
                SELECT s.id FROM stores s
                WHERE s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
            )"""
            dep_filter_email = """ AND e.store_id IN (
                SELECT s.id FROM stores s
                WHERE s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
            )"""

        params = {"tenant_id": current_user.tenant_id}
        if not is_admin_user(current_user, db):
            params["user_id"] = current_user.id

        review_query = text(f"""
            SELECT COUNT(*), MAX(r.review_date)
            FROM reviews r
            JOIN stores s ON r.store_id = s.id
            WHERE r.status NOT IN ('resolved', 'dismissed')
            AND r.tenant_id = (SELECT tenant_id FROM users WHERE id = :user_id)
            AND r.deleted_at IS NULL{dep_filter_review}
        """)
        result = db.execute(review_query, params if params else {"user_id": current_user.id})
        review_row = result.fetchone()
        pending_reviews = review_row[0] or 0
        latest_review_date = review_row[1].strftime('%Y-%m-%d') if review_row[1] else ''

        email_query = text(f"""
            SELECT COUNT(*), MAX(e.reply_date)
            FROM email_messages e
            JOIN stores s ON e.store_id = s.id
            WHERE e.tenant_id = :tenant_id AND e.follow_up_status = 0{dep_filter_email}
        """)
        result = db.execute(email_query, params)
        email_row = result.fetchone()
        pending_emails = email_row[0] or 0
        latest_email_date = email_row[1].strftime('%Y-%m-%d') if email_row[1] else ''

        return {
            "success": True,
            "data": {
                "reviews": {"count": pending_reviews, "latest_date": latest_review_date},
                "emails": {"count": pending_emails, "latest_date": latest_email_date},
            }
        }

    except Exception as e:
        logger.error(f"获取待办事项失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"获取待办事项失败: {str(e)}")


@router.get("/{email_id}")
async def get_email_detail(
    email_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """获取邮件详情"""
    try:
        if not is_admin_user(current_user, db):
            access_filter = """ AND e.store_id IN (
                SELECT s.id FROM stores s
                WHERE s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
            )"""
        else:
            access_filter = ""

        query = text(f"""
            SELECT
                e.id,
                e.tenant_id,
                e.store_id,
                e.site,
                e.language,
                e.mail_subject,
                e.mail_content,
                e.mail_content_chinese,
                e.buyer_mail_number,
                e.ai_reply_content,
                e.reply_date,
                s.name AS store_name,
                e.follow_up_status,
                e.need_reply,
                e.reply_text,
                e.reply_text_time,
                e.all_mail_content,
                e.order_num,
                e.ASIN,
                e.ai_reply_content_tran
            FROM email_messages e
            LEFT JOIN stores s ON e.store_id = s.id
            WHERE e.id = :email_id AND e.tenant_id = :tenant_id{access_filter}
        """)

        params = {"email_id": email_id, "tenant_id": current_user.tenant_id}
        if not is_admin_user(current_user, db):
            params["user_id"] = current_user.id

        result = db.execute(query, params)
        row = result.fetchone()

        if not row:
            raise HTTPException(status_code=404, detail=f"邮件 {email_id} 不存在")

        # 复用页面优化机器人的逻辑：按ASIN关联产品库取主图
        from routers.product_page_info import get_main_image_map
        from services.tos_service import build_thumbnail_url
        image_map = get_main_image_map(db, current_user.tenant_id, [row[18]])

        email_detail = {
            "id": str(row[0]),
            "tenant_id": row[1] or "",
            "store_id": row[2] or "",
            "site": row[3] or "",
            "language": row[4] or "",
            "mail_subject": row[5] or "",
            "mail_content": row[6] or "",
            "mail_content_chinese": row[7] or "",
            "buyer_mail_number": row[8] or "",
            "ai_reply_content": row[9] or "",
            "reply_date": row[10].strftime("%Y-%m-%d %H:%M:%S") if row[10] else "",
            "store_name": row[11] or "",
            "follow_up_status": row[12] or 0,
            "need_reply": row[13] or 0,
            "reply_text": row[14] or "",
            "reply_text_time": row[15].strftime("%Y-%m-%d %H:%M:%S") if row[15] is not None else "",
            "mail_context": parse_mail_context(row[16]),
            "order_num": row[17] or "",
            "asin": row[18] or "",
            "ai_reply_content_tran": row[19] or "",
            "main_image_url": image_map.get(row[18] or "", ""),
            "main_image_thumb_url": build_thumbnail_url(image_map.get(row[18] or "", ""), 128),
            "importance_level": get_importance_level(row[5] or ""),
        }

        return {"success": True, "data": email_detail}

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取邮件详情失败: {str(e)}")


@router.put("/batch/follow-up")
async def batch_update_follow_up(
    request: BatchUpdateFollowUpRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """批量更新邮件跟进状态"""
    try:
        if not request.email_ids:
            raise HTTPException(status_code=400, detail="邮件ID列表不能为空")

        if not is_admin_user(current_user, db):
            access_filter = """ AND store_id IN (
                SELECT s.id FROM stores s
                WHERE s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
            )"""
        else:
            access_filter = ""

        placeholders = ','.join([f":id_{i}" for i in range(len(request.email_ids))])
        update_query = text(f"""
            UPDATE email_messages 
            SET follow_up_status = :follow_up_status
            WHERE tenant_id = :tenant_id AND id IN ({placeholders}){access_filter}
        """)

        params = {"tenant_id": current_user.tenant_id, "follow_up_status": request.follow_up_status}
        for i, email_id in enumerate(request.email_ids):
            params[f"id_{i}"] = email_id
        if not is_admin_user(current_user, db):
            params["user_id"] = current_user.id

        result = db.execute(update_query, params)
        db.commit()

        logger.info(f"用户 {current_user.username} 批量更新了 {result.rowcount} 封邮件的跟进状态为 {request.follow_up_status}")

        return {"success": True, "message": f"成功更新 {result.rowcount} 封邮件", "count": result.rowcount}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"批量更新跟进状态失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"批量更新跟进状态失败: {str(e)}")


@router.put("/{email_id}/follow-up")
async def update_follow_up(
    email_id: str,
    request: UpdateFollowUpRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """更新邮件跟进状态"""
    try:
        if not is_admin_user(current_user, db):
            access_filter = """ AND store_id IN (
                SELECT s.id FROM stores s
                WHERE s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
            )"""
        else:
            access_filter = ""

        update_query = text(f"""
            UPDATE email_messages 
            SET follow_up_status = :follow_up_status
            WHERE tenant_id = :tenant_id AND id = :email_id{access_filter}
        """)
        
        params = {
            "tenant_id": current_user.tenant_id,
            "follow_up_status": request.follow_up_status,
            "email_id": email_id,
        }
        if not is_admin_user(current_user, db):
            params["user_id"] = current_user.id
        
        db.execute(update_query, params)
        db.commit()
        
        logger.info(f"用户 {current_user.username} 更新了邮件 {email_id} 的跟进状态为 {request.follow_up_status}")
        
        return {"success": True, "message": "更新成功"}
        
    except Exception as e:
        db.rollback()
        logger.error(f"更新跟进状态失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"更新跟进状态失败: {str(e)}")


async def send_feishu_webhook(
    email_id: str,
    reply_text: str,
    db: Session,
    current_user: User
):
    """发送飞书webhook（复用逻辑）"""
    if not is_admin_user(current_user, db):
        webhook_access_filter = """ AND s.group_id IN (
            SELECT DISTINCT s2.group_id FROM stores s2
            INNER JOIN user_stores us ON s2.id = us.store_id
            WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
              AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
        )"""
    else:
        webhook_access_filter = ""

    query = text(f"""
        SELECT
            e.id, e.mail_subject, e.mail_content,
            e.mail_content_chinese, e.buyer_mail_number,
            e.ai_reply_content, e.site, e.language,
            s.name AS store_name
        FROM email_messages e
        LEFT JOIN stores s ON e.store_id = s.id
        WHERE e.id = :email_id AND e.tenant_id = :tenant_id{webhook_access_filter}
    """)
    params = {"email_id": email_id, "tenant_id": current_user.tenant_id}
    if not is_admin_user(current_user, db):
        params["user_id"] = current_user.id
    result = db.execute(query, params)
    row = result.fetchone()
    
    if row:
        webhook_data = {
            "紫鸟账号": (row[-1] or ""),
            "站点": get_site_name(row[-3] or ""),
            "语言": get_language_name(row[-2] or ""),
            "邮件主题": row[1] or "",
            "邮件内容": row[2] or "",
            "邮件内容-中文": row[3] or "",
            "买家邮件": row[4] or "",
            "AI回复内容": row[5] or "",
            "自定义回复": reply_text or "",
            "数据库ID": str(row[0]),
        }
        
        logger.info(f"发送飞书webhook: 邮件ID={email_id}")
        
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(FEISHU_WEBHOOK_URL, json=webhook_data)
                if resp.status_code == 200:
                    logger.info(f"飞书webhook发送成功: 邮件ID={email_id}")
                else:
                    logger.warning(f"飞书webhook发送异常: 状态码={resp.status_code}, 响应={resp.text}")
        except Exception as hook_error:
            logger.error(f"飞书webhook发送失败: {hook_error}", exc_info=True)


@router.put("/{email_id}/need-reply")
async def update_need_reply(
    email_id: str,
    request: UpdateNeedReplyRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """更新邮件需要回复状态"""
    try:
        if request.need_reply == 1 and not request.reply_text:
            raise HTTPException(status_code=400, detail="需要回复时必须填写回复内容")
        
        if not is_admin_user(current_user, db):
            access_filter = """ AND store_id IN (
                SELECT s.id FROM stores s
                WHERE s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
            )"""
        else:
            access_filter = ""

        if request.need_reply == 1:
            update_query = text(f"""
                UPDATE email_messages 
                SET need_reply = 1,
                    reply_text = :reply_text,
                    reply_text_time = NOW()
                WHERE tenant_id = :tenant_id AND id = :email_id{access_filter}
            """)
        else:
            update_query = text(f"""
                UPDATE email_messages 
                SET need_reply = 0,
                    reply_text = '',
                    reply_text_time = NULL
                WHERE tenant_id = :tenant_id AND id = :email_id{access_filter}
            """)
        
        params = {
            "tenant_id": current_user.tenant_id,
            "reply_text": request.reply_text or "",
            "email_id": email_id,
        }
        if not is_admin_user(current_user, db):
            params["user_id"] = current_user.id
        
        db.execute(update_query, params)
        db.commit()
        
        logger.info(f"用户 {current_user.username} 更新了邮件 {email_id} 的需要回复状态")
        
        if request.need_reply == 1:
            await send_feishu_webhook(email_id, request.reply_text or "", db, current_user)
        
        return {"success": True, "message": "更新成功"}
        
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"更新需要回复状态失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"更新需要回复状态失败: {str(e)}")


@router.post("/{email_id}/re-run")
async def re_run_robot(
    email_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """重新运行机器人（重新发送飞书Webhook）"""
    try:
        # 获取邮件信息
        if not is_admin_user(current_user, db):
            access_filter = """ AND store_id IN (
                SELECT s.id FROM stores s
                WHERE s.group_id IN (
                    SELECT DISTINCT s2.group_id FROM stores s2
                    INNER JOIN user_stores us ON s2.id = us.store_id
                    WHERE us.user_id = :user_id AND us.tenant_id = :tenant_id
                      AND s2.group_id IS NOT NULL AND s2.deleted_at IS NULL
                )
            )"""
        else:
            access_filter = ""

        query = text(f"""
            SELECT e.need_reply, e.reply_text
            FROM email_messages e
            WHERE e.id = :email_id AND e.tenant_id = :tenant_id{access_filter}
        """)
        params = {"email_id": email_id, "tenant_id": current_user.tenant_id}
        if not is_admin_user(current_user, db):
            params["user_id"] = current_user.id
        
        result = db.execute(query, params)
        row = result.fetchone()
        
        if not row:
            raise HTTPException(status_code=404, detail=f"邮件 {email_id} 不存在")
        
        need_reply = row[0] or 0
        reply_text = row[1] or ""
        
        if need_reply != 1:
            raise HTTPException(status_code=400, detail="该邮件未设置需要回复")
        
        if not reply_text:
            raise HTTPException(status_code=400, detail="该邮件无回复内容")
        
        # 更新时间
        update_time_query = text(f"""
            UPDATE email_messages 
            SET reply_text_time = NOW()
            WHERE tenant_id = :tenant_id AND id = :email_id{access_filter}
        """)
        db.execute(update_time_query, params)
        db.commit()
        
        # 重新发送飞书
        await send_feishu_webhook(email_id, reply_text, db, current_user)
        
        logger.info(f"用户 {current_user.username} 重新运行了邮件 {email_id} 的机器人")
        
        return {"success": True, "message": "重新运行成功"}
        
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"重新运行失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"重新运行失败: {str(e)}")
