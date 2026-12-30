import json
import re
from typing import Dict, Optional, Tuple
import openai
from openai import OpenAI
from config import get_settings

settings = get_settings()

client: Optional[OpenAI] = None
if settings.OPENAI_API_KEY:
    client = OpenAI(api_key=settings.OPENAI_API_KEY, base_url=settings.OPENAI_API_BASE)


def _contains_chinese(text: str) -> bool:
    """检测文本是否包含中文字符"""
    return bool(re.search(r'[\u4e00-\u9fff]', text))


def _is_mostly_chinese(text: str, threshold: float = 0.5) -> bool:
    """检测文本是否主要为中文"""
    if not text:
        return False
    chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', text))
    total_chars = len(re.sub(r'\s', '', text))
    if total_chars == 0:
        return False
    return chinese_chars / total_chars >= threshold


def translate_text(text: str, source_lang: str = "auto", target_lang: str = "zh") -> Optional[str]:
    """
    使用AI翻译文本

    :param text: 要翻译的文本
    :param source_lang: 源语言，默认自动检测
    :param target_lang: 目标语言，默认中文
    :return: 翻译后的文本，如果失败返回None
    """
    if not client:
        return None

    text = (text or "").strip()
    if not text:
        return ""

    # 如果已经是中文，直接返回原文
    if _is_mostly_chinese(text):
        return text

    def _is_mostly_english(text: str) -> bool:
        """检测文本是否主要为英文字母"""
        if not text:
            return False
        letters = len(re.findall(r'[a-zA-Z]', text))
        total = len(re.sub(r'\s', '', text))
        return total > 0 and letters / total > 0.4

    def _call_translate(prompt_text: str, system_content: str, temperature: float = 0.3) -> Optional[str]:
        try:
            response = client.chat.completions.create(
                model=settings.OPENAI_MODEL,
                messages=[
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": prompt_text}
                ],
                temperature=temperature,
                max_tokens=2048,
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            print(f"翻译失败: {str(e)}")
            return None

    # 第一次翻译：强制要求输出中文
    system_msg = (
        "你是专业翻译助手。规则：\n"
        "1. 必须将用户提供的文本翻译成流利的中文。\n"
        "2. 输出必须是中文，禁止输出英文原文。\n"
        "3. 专有名词、品牌名、ASIN可保留英文，但整句必须是中文。\n"
        "4. 只输出翻译结果，不要解释、不要加引号。"
    )
    prompt = f"""将以下英文差评翻译成中文：

{text}
"""
    result = _call_translate(prompt, system_msg)

    if result is None:
        return None

    result_clean = re.sub(r'^["\']|["\']$', '', result.strip())

    # 如果结果仍然是英文（或等于原文），用更高温度重试
    if _is_mostly_english(result_clean) or result_clean.lower() == text.lower():
        retry_prompt = f"""这是英文评论，必须翻译成中文。不要返回任何英文：

{text}
"""
        retry_result = _call_translate(retry_prompt, system_msg, temperature=0.5)
        if retry_result:
            retry_clean = re.sub(r'^["\']|["\']$', '', retry_result.strip())
            if not _is_mostly_english(retry_clean):
                return retry_clean

    return result_clean


def translate_review(title: Optional[str], content: str) -> Tuple[Optional[str], Optional[str]]:
    """
    翻译评论的标题和内容

    :param title: 评论标题（可为空）
    :param content: 评论内容
    :return: 翻译后的标题和内容
    """
    translated_title = None
    translated_content = None

    if title:
        translated_title = translate_text(title)

    translated_content = translate_text(content)

    return translated_title, translated_content


# ==================== Listing 多站点语言翻译（开发机器人新品回传平台信息） ====================

def _parse_listing_translation(raw: str) -> Optional[dict]:
    """解析模型返回的 JSON（容错：剥离 ```json 代码块、截取最外层 {...}）。"""
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
            return data if isinstance(data, dict) else None
        except Exception:
            return None


def translate_listing_fields(
    fields: Dict[str, object],
    target_code: str,
    target_label: str,
) -> Optional[Dict[str, str]]:
    """把英文 Listing 五段（title/highlights/bullets/description/search_terms）翻译成目标语言。

    一次模型调用返回结构化 JSON，保证五点条数与段落顺序对齐；失败返回 None 由调用方标记。
    - fields.bullets 可为换行分隔字符串或字符串列表
    - 返回 dict 的 bullets 统一为换行分隔字符串
    """
    if not client:
        return None

    def _clean(v: object) -> str:
        return str(v if v is not None else "").strip()

    bullets_raw = fields.get("bullets") or ""
    if isinstance(bullets_raw, list):
        bullets_list = [_clean(b) for b in bullets_raw if _clean(b)]
    else:
        bullets_list = [b.strip() for b in re.split(r"[\r\n]+", _clean(bullets_raw)) if b.strip()]

    source = {
        "title": _clean(fields.get("title")),
        "highlights": _clean(fields.get("highlights")),
        "bullets": bullets_list,
        "description": _clean(fields.get("description")),
        "search_terms": _clean(fields.get("search_terms")),
    }
    if not any(source.values()):
        return None

    system_msg = (
        f"You are a professional Amazon listing translator. Translate the given English listing "
        f"into natural, native {target_label} ({target_code}) for the corresponding Amazon marketplace. "
        "Rules:\n"
        "1. Output ONLY one minified JSON object, no markdown, no explanation.\n"
        "2. JSON keys must be exactly: title, highlights, bullets, description, search_terms.\n"
        "3. `bullets` must be a JSON array of strings with the SAME number and order of bullet points as the source.\n"
        "4. Keep brand names, model numbers, dimensions, numbers, units and ASINs unchanged when appropriate; "
        "do not add claims, promotions or keywords that are not in the source.\n"
        "5. `search_terms` are backend search keywords: translate/localize them into commonly searched terms, "
        "comma separated, no duplication, stay under 900 characters.\n"
        "6. Use marketplace-local vocabulary and spelling."
    )
    user_msg = "Translate this listing JSON:\n" + json.dumps(source, ensure_ascii=False)

    def _call(temperature: float) -> Optional[dict]:
        try:
            resp = client.chat.completions.create(
                model=settings.OPENAI_MODEL,
                messages=[
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg},
                ],
                temperature=temperature,
                max_tokens=3000,
            )
            raw = resp.choices[0].message.content if resp.choices else ""
            return _parse_listing_translation(raw or "")
        except Exception as e:
            print(f"Listing 翻译失败({target_code}): {str(e)}")
            return None

    data = _call(0.3)
    if data is None:
        # 解析失败/模型抖动：提高温度重试一次
        data = _call(0.5)
    if data is None:
        return None

    out_bullets = data.get("bullets")
    if isinstance(out_bullets, list):
        bullets_text = "\n".join(str(b).strip() for b in out_bullets if str(b).strip())
    else:
        bullets_text = _clean(out_bullets)

    result = {
        "title": _clean(data.get("title")),
        "highlights": _clean(data.get("highlights")),
        "bullets": bullets_text,
        "description": _clean(data.get("description")),
        "search_terms": _clean(data.get("search_terms")),
    }
    # 全部为空视为失败，避免用空译文覆盖原文
    return result if any(result.values()) else None
