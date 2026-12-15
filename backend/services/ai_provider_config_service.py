"""企业统一 AI 配置：Profile 校验、版本发布、capabilities 裁剪、企业模式判定。

P0 边界（务必遵守）：
- 只做「配置中心」：存 / 校验 / 版本 / 发布 / 读能力；**不执行任何上游调用**（P1 才做执行器）。
- 绝不把 baseUrl / apiMode / Manifest / Key 下发给普通用户；普通用户只能拿到 capabilities。
- Key 只在写入时解密一次做自检，之后只以密文存在；日志、异常、接口响应里一律不出现明文。

字段口径来自前端 src/types.ts 的 ApiProfile（14 个字段）+ AppSettings.customProviders，
缺字段直接报错，不允许静默丢弃（对应 PRD 第五节「无法确认标记 BLOCKED」）。
"""
import json
import logging
import re
import socket
import urllib.parse
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from config import get_settings
from models.ai_image_provider_profile import (
    AIImageProviderProfile,
    AIImageProviderProfileEvent,
)
from models.user import User
from services.ai_studio_service import is_admin
from services.secret_cipher import decrypt_secret, encrypt_secret

logger = logging.getLogger(__name__)

#: 三个用途。generation=生图，planning=AI 策划，editing=图片编辑
SLOTS = ("generation", "planning", "editing")
SLOT_LABELS = {"generation": "图片生成", "planning": "AI 策划", "editing": "图片编辑"}

#: ApiProfile 必填字段（缺一个就 BLOCKED）
REQUIRED_PROFILE_FIELDS = (
    "provider",
    "baseUrl",
    "model",
    "apiMode",
    "timeout",
    "codexCli",
    "apiProxy",
)
#: ApiProfile 可选字段（缺省按默认值补齐，但要记录在 warnings 里）
OPTIONAL_PROFILE_FIELDS = (
    "responseFormatB64Json",
    "streamImages",
    "streamPartialImages",
    "providerDrafts",
)
#: 允许下发给普通用户的能力键（白名单，未知键直接拒绝）
CAPABILITY_KEYS = (
    "aspect_ratios",      # ["1:1","3:4",...]
    "sizes",              # ["1024x1024", ...]
    "qualities",          # ["auto","low","medium","high"]
    "output_formats",     # ["png","jpeg","webp"]
    "max_images",         # 1..12
    "allow_compression",  # bool
    "allow_moderation",   # bool
)
#: 允许的 apiMode；决定后端执行器打哪个端点
API_MODES = ("images", "responses", "chat")
#: 内置 provider；其余必须是 customProviders 里的 id
BUILTIN_PROVIDERS = ("openai", "volcengine", "fal")

_PRIVATE_HOST_RE = re.compile(
    r"^(localhost|127\.|0\.0\.0\.0|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.)",
    re.IGNORECASE,
)


class ProviderConfigError(Exception):
    """配置校验/操作失败（消息可直接回给管理员，不含密钥）。"""


# ---------------------------------------------------------------- 基础工具

def _s(value: Any) -> str:
    return (value or "").strip() if isinstance(value, str) else ""


def _mask_key(api_key: Optional[str]) -> str:
    key = (api_key or "").strip()
    return f"****{key[-4:]}" if len(key) > 8 else ("****" if key else "")


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_load(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def _retain_days() -> int:
    days = getattr(get_settings(), "IMAGE_STUDIO_KEY_RETAIN_DAYS", 30)
    try:
        return max(1, int(days))
    except (TypeError, ValueError):
        return 30


# ---------------------------------------------------------------- 企业模式

def enterprise_mode() -> str:
    """off | tenant | all（默认 off），由 .env 控制。"""
    mode = _s(getattr(get_settings(), "IMAGE_STUDIO_ENTERPRISE_MODE", "off")).lower()
    return mode if mode in ("off", "tenant", "all") else "off"


def _id_list(raw: Optional[str]) -> set:
    out = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return out


def is_enterprise_enabled(tenant_id: int, user_id: Optional[int] = None) -> bool:
    """灰度判定：all=全员；tenant=租户白名单；用户白名单优先放行。"""
    mode = enterprise_mode()
    if mode == "off":
        return False
    if user_id is not None and user_id in _id_list(
        getattr(get_settings(), "IMAGE_STUDIO_ENTERPRISE_USERS", "")
    ):
        return True
    if mode == "all":
        return True
    return tenant_id in _id_list(getattr(get_settings(), "IMAGE_STUDIO_ENTERPRISE_TENANTS", ""))


# ---------------------------------------------------------------- 校验

def _validate_base_url(base_url: str) -> str:
    url = _s(base_url).rstrip("/")
    if not url:
        raise ProviderConfigError("baseUrl 不能为空")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ProviderConfigError("baseUrl 必须是 http(s) 绝对地址")
    host = (parsed.hostname or "").lower()
    if _PRIVATE_HOST_RE.match(host) and not getattr(
        get_settings(), "IMAGE_STUDIO_ALLOW_PRIVATE_UPSTREAM", False
    ):
        # 后端代发会变成 SSRF：默认禁止指向内网，需要显式开关
        raise ProviderConfigError(f"baseUrl 指向内网地址被拒绝：{host}")
    return url


def validate_profile(
    profile: Dict[str, Any],
    custom_providers: Optional[Iterable[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """校验并规范化 Profile。返回 (clean_profile, warnings)。

    - 必填字段缺失 → ProviderConfigError（BLOCKED）
    - 可选字段缺失 → 补默认值 + warning（不静默丢字段）
    - 任何位置出现 apiKey → 直接拒绝（Key 必须走独立字段，不能混进快照）
    """
    if not isinstance(profile, dict):
        raise ProviderConfigError("profile 必须是对象")
    if "apiKey" in profile or "api_key" in profile:
        raise ProviderConfigError("apiKey 不能放进 profile_json，请用独立字段提交")

    missing = [f for f in REQUIRED_PROFILE_FIELDS if f not in profile]
    if missing:
        raise ProviderConfigError(f"Profile 缺少必填字段（BLOCKED）：{', '.join(missing)}")

    warnings: List[str] = []
    clean: Dict[str, Any] = {}

    provider = _s(profile.get("provider"))
    custom_ids = {_s(p.get("id")) for p in (custom_providers or []) if isinstance(p, dict)}
    if provider not in BUILTIN_PROVIDERS and provider not in custom_ids:
        raise ProviderConfigError(
            f"provider={provider!r} 既不是内置服务商，也不在 customProviders 里"
        )
    clean["provider"] = provider

    clean["baseUrl"] = _validate_base_url(profile.get("baseUrl"))

    model = _s(profile.get("model"))
    if not model:
        raise ProviderConfigError("model 不能为空")
    clean["model"] = model

    api_mode = _s(profile.get("apiMode")).lower()
    if api_mode not in API_MODES:
        raise ProviderConfigError(f"apiMode 非法：{api_mode!r}（允许 {API_MODES}）")
    clean["apiMode"] = api_mode

    try:
        timeout = int(profile.get("timeout"))
    except (TypeError, ValueError):
        raise ProviderConfigError("timeout 必须是整数秒")
    if not 5 <= timeout <= 1800:
        raise ProviderConfigError("timeout 必须在 5~1800 秒之间")
    clean["timeout"] = timeout

    for flag in ("codexCli", "apiProxy"):
        if not isinstance(profile.get(flag), bool):
            raise ProviderConfigError(f"{flag} 必须是布尔值")
        clean[flag] = bool(profile.get(flag))

    # 可选字段：给出默认值，同时记录 warning（便于后续审计是否与前端一致）
    defaults = {
        "responseFormatB64Json": False,
        "streamImages": False,
        "streamPartialImages": 1,
    }
    for field, default in defaults.items():
        if field in profile and profile[field] is not None:
            clean[field] = profile[field]
        else:
            clean[field] = default
            warnings.append(f"{field} 未提供，按默认 {default!r} 处理")

    if "providerDrafts" in profile and profile["providerDrafts"] is not None:
        if not isinstance(profile["providerDrafts"], dict):
            raise ProviderConfigError("providerDrafts 必须是对象")
        clean["providerDrafts"] = profile["providerDrafts"]
    else:
        warnings.append("providerDrafts 未提供（多服务商草稿，执行器不使用）")

    # 语义映射提示：这些前端字段在后端执行器的落点（P1 实现，P0 先固化口径）
    clean["_backend_semantics"] = {
        "apiMode": {
            "images": "POST {baseUrl}/images/generations | /images/edits",
            "responses": "POST {baseUrl}/responses",
            "chat": "POST {baseUrl}/chat/completions",
        }[clean["apiMode"]],
        "responseFormatB64Json": "请求体 response_format=b64_json" if clean["responseFormatB64Json"] else "请求体不强制 response_format（按 url 解析）",
        "streamImages": "后端代发不向前端透传流式，改为完成后一次性返回" if clean["streamImages"] else "非流式",
        "codexCli": "Codex CLI 兼容请求形态（逐张串行 + quality=auto）" if clean["codexCli"] else "标准请求形态",
        "apiProxy": "浏览器开发代理开关，后端恒为 false" ,
    }
    if clean["apiProxy"]:
        warnings.append("apiProxy=true 是浏览器开发代理开关，后端执行时忽略并恒为 false")

    return clean, warnings


def validate_custom_providers(items: Any) -> List[Dict[str, Any]]:
    """校验 customProviders Manifest 结构（P0 只做结构校验，执行在 P1）。"""
    if items in (None, "", []):
        return []
    if not isinstance(items, list):
        raise ProviderConfigError("customProviders 必须是数组")
    out: List[Dict[str, Any]] = []
    seen = set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise ProviderConfigError(f"customProviders[{idx}] 必须是对象")
        pid = _s(item.get("id"))
        if not pid:
            raise ProviderConfigError(f"customProviders[{idx}] 缺少 id")
        if pid in seen:
            raise ProviderConfigError(f"customProviders id 重复：{pid}")
        seen.add(pid)
        submit = item.get("submit")
        if not isinstance(submit, dict) or not _s(submit.get("path")):
            raise ProviderConfigError(f"customProviders[{idx}].submit.path 缺失")
        out.append(item)
    return out


def validate_capabilities(caps: Any) -> Dict[str, Any]:
    """能力白名单：只允许 CAPABILITY_KEYS，未知键直接拒绝（防止夹带连接信息）。"""
    if caps in (None, "", {}):
        return {}
    if not isinstance(caps, dict):
        raise ProviderConfigError("capabilities 必须是对象")
    unknown = [k for k in caps if k not in CAPABILITY_KEYS]
    if unknown:
        raise ProviderConfigError(f"capabilities 含未知键：{', '.join(unknown)}")
    clean: Dict[str, Any] = {}
    for key, value in caps.items():
        if key in ("aspect_ratios", "sizes", "qualities", "output_formats"):
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ProviderConfigError(f"capabilities.{key} 必须是字符串数组")
            clean[key] = [v.strip() for v in value if v.strip()]
        elif key == "max_images":
            # 严格整数：不接受 "4"（字符串）或 True（bool 是 int 的子类）
            if not isinstance(value, int) or isinstance(value, bool):
                raise ProviderConfigError("capabilities.max_images 必须是整数")
            if not 1 <= value <= 12:
                raise ProviderConfigError("capabilities.max_images 必须在 1~12")
            clean[key] = value
        else:  # allow_compression / allow_moderation
            if not isinstance(value, bool):
                raise ProviderConfigError(f"capabilities.{key} 必须是布尔值")
            clean[key] = value
    return clean


# ---------------------------------------------------------------- 读写

def _active_row(db: Session, tenant_id: int, slot: str) -> Optional[AIImageProviderProfile]:
    return db.query(AIImageProviderProfile).filter(
        AIImageProviderProfile.tenant_id == tenant_id,
        AIImageProviderProfile.slot == slot,
        AIImageProviderProfile.active_key == slot,
        AIImageProviderProfile.deleted_at.is_(None),
    ).first()


def _to_public(row: AIImageProviderProfile, include_profile: bool = True) -> Dict[str, Any]:
    """管理端视图（脱敏：绝不含密文与明文 Key）。"""
    data: Dict[str, Any] = {
        "id": row.id,
        "slot": row.slot,
        "slot_label": SLOT_LABELS.get(row.slot, row.slot),
        "version": row.version,
        "is_active": bool(row.is_active),
        "configured": bool(row.api_key_ciphertext),
        "key_hint": row.key_hint or "",
        "capabilities": _json_load(row.capabilities_json, {}),
        "has_custom_providers": bool(row.custom_providers_json),
        "published_by": row.published_by,
        "published_at": row.published_at.isoformat() if row.published_at else None,
        "key_retain_until": row.key_retain_until.isoformat() if row.key_retain_until else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if include_profile:
        data["profile"] = _json_load(row.profile_json, {})
        data["custom_providers"] = _json_load(row.custom_providers_json, [])
    return data


def publish_profile(
    db: Session,
    user: User,
    slot: str,
    profile: Dict[str, Any],
    custom_providers: Any = None,
    capabilities: Any = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """发布新版本并设为生效。api_key 留空 = 沿用当前生效版本的 Key（只改配置时不用重输）。"""
    slot = _s(slot).lower()
    if slot not in SLOTS:
        raise ProviderConfigError(f"slot 非法：{slot!r}（允许 {SLOTS}）")

    tenant_id = getattr(user, "tenant_id", 0) or 0
    current = _active_row(db, tenant_id, slot)

    # Manifest / capabilities 的继承语义（很重要）：
    #   传 None  = 沿用当前生效版本（管理员只想改模型时，不该把白名单和 Manifest 清空）
    #   传 []/{} = 显式清空
    inherited: List[str] = []
    if custom_providers is None:
        providers = _json_load(current.custom_providers_json, []) if current else []
        if current is not None and current.custom_providers_json:
            inherited.append("custom_providers")
    else:
        providers = validate_custom_providers(custom_providers)

    clean_profile, warnings = validate_profile(profile, providers)

    if capabilities is None:
        clean_caps = _json_load(current.capabilities_json, {}) if current else {}
        if current is not None and current.capabilities_json:
            inherited.append("capabilities")
    else:
        clean_caps = validate_capabilities(capabilities)

    # Key 处理：新填则加密；留空则沿用当前生效版本的密文（不能明文回填）
    if api_key and api_key.strip():
        plain = api_key.strip()
        cipher = encrypt_secret(plain)
        if decrypt_secret(cipher) != plain:
            raise ProviderConfigError("密钥加解密自检失败，请重试")
        hint = _mask_key(plain)
    else:
        if current is None or not current.api_key_ciphertext:
            raise ProviderConfigError("首次发布必须提供 API Key")
        cipher = current.api_key_ciphertext
        hint = current.key_hint or ""

    next_version = int(
        db.query(func.coalesce(func.max(AIImageProviderProfile.version), 0))
        .filter(
            AIImageProviderProfile.tenant_id == tenant_id,
            AIImageProviderProfile.slot == slot,
        )
        .scalar()
        or 0
    ) + 1

    # 停用旧生效版本（active_key 置 NULL，释放唯一键位）
    if current is not None:
        current.is_active = 0
        current.active_key = None
        db.add(current)
        db.flush()

    now = datetime.now()
    row = AIImageProviderProfile(
        tenant_id=tenant_id,
        slot=slot,
        version=next_version,
        profile_json=_json_dump({k: v for k, v in clean_profile.items() if k != "_backend_semantics"}),
        custom_providers_json=_json_dump(providers) if providers else None,
        capabilities_json=_json_dump(clean_caps) if clean_caps else None,
        api_key_ciphertext=cipher,
        key_hint=hint,
        key_retain_until=now + timedelta(days=_retain_days()),
        is_active=1,
        active_key=slot,
        published_by=getattr(user, "id", None),
        published_at=now,
    )
    db.add(row)
    db.flush()

    db.add(AIImageProviderProfileEvent(
        tenant_id=tenant_id, slot=slot, version=next_version,
        action="publish", actor_id=getattr(user, "id", None),
        detail=f"model={clean_profile['model']} apiMode={clean_profile['apiMode']}",
    ))
    db.commit()
    db.refresh(row)

    result = _to_public(row)
    result["warnings"] = warnings
    result["inherited"] = inherited
    result["backend_semantics"] = clean_profile["_backend_semantics"]
    return result


def list_versions(db: Session, tenant_id: int, slot: Optional[str] = None) -> List[Dict[str, Any]]:
    query = db.query(AIImageProviderProfile).filter(
        AIImageProviderProfile.tenant_id == tenant_id,
        AIImageProviderProfile.deleted_at.is_(None),
    )
    if slot:
        slot = _s(slot).lower()
        if slot not in SLOTS:
            raise ProviderConfigError(f"slot 非法：{slot!r}")
        query = query.filter(AIImageProviderProfile.slot == slot)
    rows = query.order_by(
        AIImageProviderProfile.slot.asc(), AIImageProviderProfile.version.desc()
    ).all()
    return [_to_public(r) for r in rows]


def activate_version(db: Session, user: User, profile_id: int) -> Dict[str, Any]:
    tenant_id = getattr(user, "tenant_id", 0) or 0
    row = db.query(AIImageProviderProfile).filter(
        AIImageProviderProfile.id == profile_id,
        AIImageProviderProfile.tenant_id == tenant_id,
        AIImageProviderProfile.deleted_at.is_(None),
    ).first()
    if row is None:
        raise ProviderConfigError("配置不存在")
    current = _active_row(db, tenant_id, row.slot)
    if current is not None and current.id == row.id:
        return _to_public(row)
    if current is not None:
        current.is_active = 0
        current.active_key = None
        db.add(current)
        db.flush()
    row.is_active = 1
    row.active_key = row.slot
    db.add(row)
    db.add(AIImageProviderProfileEvent(
        tenant_id=tenant_id, slot=row.slot, version=row.version,
        action="activate", actor_id=getattr(user, "id", None),
    ))
    db.commit()
    db.refresh(row)
    return _to_public(row)


def deactivate_slot(db: Session, user: User, slot: str) -> None:
    tenant_id = getattr(user, "tenant_id", 0) or 0
    slot = _s(slot).lower()
    if slot not in SLOTS:
        raise ProviderConfigError(f"slot 非法：{slot!r}")
    current = _active_row(db, tenant_id, slot)
    if current is None:
        return
    current.is_active = 0
    current.active_key = None
    db.add(current)
    db.add(AIImageProviderProfileEvent(
        tenant_id=tenant_id, slot=slot, version=current.version,
        action="deactivate", actor_id=getattr(user, "id", None),
    ))
    db.commit()


def delete_version(db: Session, user: User, profile_id: int) -> None:
    tenant_id = getattr(user, "tenant_id", 0) or 0
    row = db.query(AIImageProviderProfile).filter(
        AIImageProviderProfile.id == profile_id,
        AIImageProviderProfile.tenant_id == tenant_id,
        AIImageProviderProfile.deleted_at.is_(None),
    ).first()
    if row is None:
        raise ProviderConfigError("配置不存在")
    if row.active_key == row.slot:
        raise ProviderConfigError("当前生效版本不能删除，请先切换到其他版本或停用")
    row.deleted_at = datetime.now()
    row.api_key_ciphertext = None
    db.add(row)
    db.add(AIImageProviderProfileEvent(
        tenant_id=tenant_id, slot=row.slot, version=row.version,
        action="delete", actor_id=getattr(user, "id", None),
    ))
    db.commit()


def get_active_for_execution(db: Session, tenant_id: int, slot: str) -> Optional[Dict[str, Any]]:
    """**仅供后端执行器（P1）调用**：含明文 Key。禁止在任何 HTTP 响应里使用。"""
    row = _active_row(db, tenant_id, slot)
    if row is None:
        return None
    return {
        "id": row.id,
        "slot": row.slot,
        "version": row.version,
        "profile": _json_load(row.profile_json, {}),
        "custom_providers": _json_load(row.custom_providers_json, []),
        "capabilities": _json_load(row.capabilities_json, {}),
        "api_key": decrypt_secret(row.api_key_ciphertext),
        "model": _json_load(row.profile_json, {}).get("model", ""),
    }


def public_capabilities(db: Session, tenant_id: int) -> Dict[str, Any]:
    """普通用户唯一能读的配置类接口：只有业务能力，没有任何连接信息。"""
    out: Dict[str, Any] = {}
    for slot in SLOTS:
        row = _active_row(db, tenant_id, slot)
        if row is None:
            out[slot] = {"configured": False, "capabilities": {}}
            continue
        out[slot] = {
            "configured": True,
            "capabilities": _json_load(row.capabilities_json, {}),
        }
    return out


def entry_summary(db: Session, user: User) -> Dict[str, Any]:
    """前端启动用：是否启用企业模式 + 各 slot 是否已就绪（不含任何连接信息）。"""
    tenant_id = getattr(user, "tenant_id", 0) or 0
    slots = []
    for slot in SLOTS:
        row = _active_row(db, tenant_id, slot)
        slots.append({
            "slot": slot,
            "slot_label": SLOT_LABELS.get(slot, slot),
            "configured": bool(row and row.api_key_ciphertext),
            "version": row.version if row else 0,
        })
    return {
        "enterprise_mode": enterprise_mode(),
        "enabled": is_enterprise_enabled(tenant_id, getattr(user, "id", None)),
        "slots": slots,
    }


def test_connection(db: Session, user: User, profile_id: int) -> Dict[str, Any]:
    """P0 骨架：只做本地可验证的三件事，不发送任何上游请求、不消耗额度。

    1. 配置能解析、Key 能解密且非空
    2. baseUrl 能被解析且不是内网
    3. DNS/TCP 能连通（仅 socket.connect，不带 Key、不发 HTTP）
    """
    tenant_id = getattr(user, "tenant_id", 0) or 0
    row = db.query(AIImageProviderProfile).filter(
        AIImageProviderProfile.id == profile_id,
        AIImageProviderProfile.tenant_id == tenant_id,
        AIImageProviderProfile.deleted_at.is_(None),
    ).first()
    if row is None:
        raise ProviderConfigError("配置不存在")

    profile = _json_load(row.profile_json, {})
    plain_key = decrypt_secret(row.api_key_ciphertext)
    checks = {
        "profile_parsed": bool(profile.get("baseUrl") and profile.get("model")),
        "key_present": bool(plain_key),
        "base_url_valid": False,
        "tcp_reachable": False,
    }
    detail = ""
    try:
        base = _validate_base_url(profile.get("baseUrl", ""))
        checks["base_url_valid"] = True
        parsed = urllib.parse.urlparse(base)
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=5):
            checks["tcp_reachable"] = True
    except Exception as e:  # noqa: BLE001 诊断信息不含 Key
        detail = f"{type(e).__name__}: {e}"[:200]

    return {
        "ok": all(checks.values()),
        "checks": checks,
        "detail": detail,
        "note": "P0 仅做连通性探测，不发送带 Key 的上游请求；真实生成测试在 P1 执行器上线后提供",
    }


def require_admin(db: Session, user: User) -> None:
    if not is_admin(db, user):
        raise PermissionError("仅管理员可管理企业 AI 配置")
