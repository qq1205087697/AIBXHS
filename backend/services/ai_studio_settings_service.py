"""图片工作台「设置」的服务端持久化（租户级、版本化）。

职责边界：
- 存的是**前端 settings 的配置子集**（profiles / 三个选中 id / apiSetupMode /
  customProviders / providerOrder / 旧版单配置字段 / capabilities），字段与前端同构。
- 偏好类字段（enterSubmit、persistInputOnRestart、agent* …）与个人风格参考图
  **不上传**：它们是人各一份的，上传会互相覆盖。
- Key 永不进 settings_json：按 (profile_id, key_version) 存 `enc:v1:` 密文，
  settings 行的 secrets_map_json 记录 `{profileId: key_version}`。
- 保存 = 新增版本（append-only）+ `If-Match` 版本比较，冲突抛 SettingsConflict(409)。
"""
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.ai_studio_settings import (
    AIStudioProfileSecret,
    AIStudioSettings,
    AIStudioSettingsEvent,
)
from services.ai_provider_config_service import (
    API_MODES,
    BUILTIN_PROVIDERS,
    ProviderConfigError,
    _mask_key,
    _validate_base_url,
    validate_capabilities,
    validate_custom_providers,
)
from services.secret_cipher import decrypt_secret, encrypt_secret

logger = logging.getLogger(__name__)

#: 允许持久化的配置键（其余一概忽略并在响应里回告，避免"传了没存"的错觉）
CONFIG_KEYS = (
    "profiles",
    "activeProfileId",
    "amazonPlannerProfileId",
    "seedreamEditorProfileId",
    "apiSetupMode",
    "customProviders",
    "providerOrder",
    # 旧版单配置字段：仅为导入/兼容保留，不参与执行
    "baseUrl",
    "model",
    "timeout",
    "apiMode",
    "codexCli",
    "apiProxy",
    "streamImages",
    "streamPartialImages",
)
#: 明确不落库的键：apiKey 走独立密文表；其余是各人本地偏好
NEVER_STORE_KEYS = ("apiKey",)

#: 前端槽位名 → settings 里指向 profile 的字段
SLOT_PROFILE_FIELD = {
    "image": "activeProfileId",
    "generation": "activeProfileId",
    "planner": "amazonPlannerProfileId",
    "planning": "amazonPlannerProfileId",
    "editor": "seedreamEditorProfileId",
    "editing": "seedreamEditorProfileId",
}

#: 清空 Key 的哨兵值（与前端约定）
CLEAR_KEY_SENTINEL = "__CLEAR__"

#: 明文查看限流：同一管理员 60 秒内最多 3 次
REVEAL_WINDOW_SECONDS = 60
REVEAL_MAX_PER_WINDOW = 3


class SettingsError(Exception):
    """配置读写失败（消息可直接回给管理员，不含密钥）。"""


class SettingsConflict(SettingsError):
    """版本冲突：别人已经保存了新版本。"""

    def __init__(self, current_version: int, updated_by_name: str = "", updated_at: Optional[str] = None):
        self.current_version = current_version
        self.updated_by_name = updated_by_name
        self.updated_at = updated_at
        who = f"（{updated_by_name}）" if updated_by_name else ""
        super().__init__(f"配置已被其他人{who}保存为 v{current_version}，请刷新后重试")


class SettingsRateLimited(SettingsError):
    """查看明文过于频繁。"""


# ---------------------------------------------------------------- 基础工具

def _s(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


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
    from config import get_settings
    try:
        return max(1, int(getattr(get_settings(), "IMAGE_STUDIO_KEY_RETAIN_DAYS", 30)))
    except (TypeError, ValueError):
        return 30


def _is_admin(db: Session, user) -> bool:
    # 延迟导入：ai_studio_service 会反向依赖本模块解析代理目标，模块级导入会成环
    from services.ai_studio_service import is_admin
    return is_admin(db, user)


def require_admin(db: Session, user) -> None:
    if not _is_admin(db, user):
        raise PermissionError("仅管理员可管理 AI 配置")


def _user_name(db: Session, user_id: Optional[int]) -> str:
    if not user_id:
        return ""
    row = db.execute(text("SELECT username FROM users WHERE id = :i"), {"i": user_id}).fetchone()
    return (row[0] if row else "") or ""


def _event(db: Session, tenant_id: int, action: str, *, version: Optional[int] = None,
           profile_id: Optional[str] = None, actor_id: Optional[int] = None,
           detail: str = "") -> None:
    db.add(AIStudioSettingsEvent(
        tenant_id=tenant_id,
        action=action,
        version=version,
        profile_id=profile_id,
        actor_id=actor_id,
        detail=(detail or "")[:255] or None,
    ))


# ---------------------------------------------------------------- 读取

def current_version(db: Session, tenant_id: int) -> int:
    value = db.query(func.max(AIStudioSettings.version)).filter(
        AIStudioSettings.tenant_id == tenant_id,
        AIStudioSettings.deleted_at.is_(None),
    ).scalar()
    return int(value or 0)


def latest_row(db: Session, tenant_id: int) -> Optional[AIStudioSettings]:
    return db.query(AIStudioSettings).filter(
        AIStudioSettings.tenant_id == tenant_id,
        AIStudioSettings.deleted_at.is_(None),
    ).order_by(AIStudioSettings.version.desc()).first()


def _row_by_version(db: Session, tenant_id: int, version: int) -> Optional[AIStudioSettings]:
    return db.query(AIStudioSettings).filter(
        AIStudioSettings.tenant_id == tenant_id,
        AIStudioSettings.version == version,
        AIStudioSettings.deleted_at.is_(None),
    ).first()


def _secret_row(db: Session, tenant_id: int, profile_id: str,
                key_version: int) -> Optional[AIStudioProfileSecret]:
    return db.query(AIStudioProfileSecret).filter(
        AIStudioProfileSecret.tenant_id == tenant_id,
        AIStudioProfileSecret.profile_id == profile_id,
        AIStudioProfileSecret.key_version == key_version,
        AIStudioProfileSecret.deleted_at.is_(None),
    ).first()


def _secrets_map(row: Optional[AIStudioSettings]) -> Dict[str, int]:
    raw = _json_load(row.secrets_map_json, {}) if row is not None else {}
    out: Dict[str, int] = {}
    if isinstance(raw, dict):
        for pid, kv in raw.items():
            try:
                out[str(pid)] = int(kv)
            except (TypeError, ValueError):
                continue
    return out


def key_hints(db: Session, tenant_id: int, row: Optional[AIStudioSettings]) -> Dict[str, str]:
    """{profileId: '****abcd'}，供前端在 Key 输入框显示"已保存在服务端"。"""
    if row is None:
        return {}
    out: Dict[str, str] = {}
    for pid, kv in _secrets_map(row).items():
        secret = _secret_row(db, tenant_id, pid, kv)
        if secret is not None and secret.key_hint:
            out[pid] = secret.key_hint
    return out


def _plain_key(db: Session, tenant_id: int, row: Optional[AIStudioSettings],
               profile_id: str) -> Optional[str]:
    """仅供服务端代发与"查看明文"使用，绝不放进任何下发结构。"""
    if row is None:
        return None
    kv = _secrets_map(row).get(profile_id)
    if not kv:
        return None
    secret = _secret_row(db, tenant_id, profile_id, kv)
    if secret is None:
        return None
    return decrypt_secret(secret.ciphertext) or None


# ---------------------------------------------------------------- 校验

def normalize_settings_payload(payload: Any) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]], List[str], List[str]]:
    """校验并规范化配置文档。

    返回 (settings, key_actions, warnings, ignored_keys)：
    - settings：可直接落库的配置子集（每个 profile 的 apiKey 恒为 ''）
    - key_actions：{profileId: {"mode": "inherit"|"clear"|"set", "key": str|None}}
    - warnings：不阻断保存、但需要让管理员看到的问题
    - ignored_keys：被忽略的非配置键（偏好类，各人本地保留）
    """
    if not isinstance(payload, dict):
        raise SettingsError("settings 必须是对象")

    raw_profiles = payload.get("profiles")
    if not isinstance(raw_profiles, list) or not raw_profiles:
        raise SettingsError("profiles 不能为空，至少保留一套配置")

    providers = validate_custom_providers(payload.get("customProviders"))
    custom_ids = {_s(p.get("id")) for p in providers if isinstance(p, dict)}

    warnings: List[str] = []
    profiles: List[Dict[str, Any]] = []
    key_actions: Dict[str, Dict[str, Any]] = {}
    seen: set = set()

    for index, item in enumerate(raw_profiles):
        if not isinstance(item, dict):
            raise SettingsError(f"profiles[{index}] 必须是对象")
        profile = dict(item)

        pid = _s(profile.get("id"))
        if not pid:
            raise SettingsError(f"profiles[{index}].id 不能为空")
        if pid in seen:
            raise SettingsError(f"profile id 重复：{pid}")
        seen.add(pid)

        # Key 不在文档里：抽出来交给 secrets 表
        raw_key = profile.pop("apiKey", None)
        if raw_key == CLEAR_KEY_SENTINEL:
            key_actions[pid] = {"mode": "clear", "key": None}
        elif _s(raw_key):
            key_actions[pid] = {"mode": "set", "key": _s(raw_key)}
        else:
            key_actions[pid] = {"mode": "inherit", "key": None}
        profile["apiKey"] = ""

        provider = _s(profile.get("provider"))
        if provider not in BUILTIN_PROVIDERS and provider not in custom_ids:
            raise SettingsError(
                f"配置「{_s(profile.get('name')) or pid}」的 provider={provider!r} "
                "既不是内置服务商，也不在 customProviders 里"
            )
        profile["provider"] = provider

        try:
            profile["baseUrl"] = _validate_base_url(profile.get("baseUrl"))
        except ProviderConfigError as e:
            raise SettingsError(f"配置「{_s(profile.get('name')) or pid}」：{e}")

        if not _s(profile.get("model")):
            raise SettingsError(f"配置「{_s(profile.get('name')) or pid}」的 model 不能为空")
        profile["model"] = _s(profile.get("model"))

        api_mode = _s(profile.get("apiMode")).lower()
        if api_mode not in API_MODES:
            raise SettingsError(f"配置「{_s(profile.get('name')) or pid}」的 apiMode 非法：{api_mode!r}")
        profile["apiMode"] = api_mode

        try:
            timeout = int(profile.get("timeout"))
        except (TypeError, ValueError):
            raise SettingsError(f"配置「{_s(profile.get('name')) or pid}」的 timeout 必须是整数秒")
        if not 5 <= timeout <= 1800:
            raise SettingsError(f"配置「{_s(profile.get('name')) or pid}」的 timeout 必须在 5~1800 秒")
        profile["timeout"] = timeout

        for flag in ("codexCli", "apiProxy"):
            if not isinstance(profile.get(flag), bool):
                raise SettingsError(f"配置「{_s(profile.get('name')) or pid}」的 {flag} 必须是布尔值")
            profile[flag] = bool(profile.get(flag))

        profile["name"] = _s(profile.get("name")) or pid
        profiles.append(profile)

    ids = [p["id"] for p in profiles]
    active_id = _s(payload.get("activeProfileId"))
    if not active_id:
        active_id = ids[0]
        warnings.append(f"activeProfileId 未提供，默认使用第一套配置 {active_id}")
    if active_id not in ids:
        raise SettingsError(f"activeProfileId={active_id} 不在 profiles 里")

    planner_id = _s(payload.get("amazonPlannerProfileId"))
    if planner_id and planner_id not in ids:
        raise SettingsError(f"amazonPlannerProfileId={planner_id} 不在 profiles 里")

    editor_id = _s(payload.get("seedreamEditorProfileId"))
    if editor_id and editor_id not in ids:
        raise SettingsError(f"seedreamEditorProfileId={editor_id} 不在 profiles 里")

    setup_mode = _s(payload.get("apiSetupMode")) or "standard"
    if setup_mode not in ("standard", "single-connection"):
        raise SettingsError(f"apiSetupMode 非法：{setup_mode!r}")

    provider_order = payload.get("providerOrder")
    if provider_order is not None:
        if not isinstance(provider_order, list) or not all(isinstance(x, str) for x in provider_order):
            raise SettingsError("providerOrder 必须是字符串数组")

    settings: Dict[str, Any] = {
        "profiles": profiles,
        "activeProfileId": active_id,
        "amazonPlannerProfileId": planner_id,
        "seedreamEditorProfileId": editor_id,
        "apiSetupMode": setup_mode,
        "customProviders": providers,
    }
    if provider_order is not None:
        settings["providerOrder"] = provider_order

    # 旧版单配置字段：原样保留，缺失不补（前端 normalizeSettings 会兜底）
    for legacy in ("baseUrl", "model", "timeout", "apiMode", "codexCli", "apiProxy",
                   "streamImages", "streamPartialImages"):
        if legacy in payload:
            settings[legacy] = payload[legacy]

    if _s(payload.get("apiKey")):
        warnings.append("settings.apiKey 已忽略：Key 只能由每个 profile 独立提交")

    ignored = [
        k for k in payload.keys()
        if k not in CONFIG_KEYS and k != "capabilities" and k not in NEVER_STORE_KEYS
    ]
    return settings, key_actions, warnings, ignored


# ---------------------------------------------------------------- 保存

def _strip_unchanged_keys(db: Session, tenant_id: int, latest: Optional[AIStudioSettings],
                          payload: Any) -> Any:
    """前端把服务端下发的明文 Key 原样回传时视为"沿用"。

    否则每次保存都会为所有 profile 生成新的 key_version（审计噪音 + 密文膨胀）。
    只有真的改了 Key 才走加密写入。
    """
    if not isinstance(payload, dict):
        return payload
    profiles = payload.get("profiles")
    if not isinstance(profiles, list):
        return payload
    cleaned = []
    for raw in profiles:
        if not isinstance(raw, dict):
            cleaned.append(raw)
            continue
        item = dict(raw)
        plain = _s(item.get("apiKey"))
        if plain and plain != CLEAR_KEY_SENTINEL:
            if _plain_key(db, tenant_id, latest, _s(item.get("id"))) == plain:
                item["apiKey"] = ""
        cleaned.append(item)
    merged = dict(payload)
    merged["profiles"] = cleaned
    return merged


def save_settings(db: Session, user, payload: Any, base_version: Optional[int]) -> Dict[str, Any]:
    """保存配置 → 生成新版本。

    `base_version` 必须是调用方读到的版本（首次保存传 0）。
    并发保存时靠 UNIQUE(tenant_id, version) 兜底：谁先插入谁赢，输的一方收到 409。
    """
    require_admin(db, user)
    tenant_id = getattr(user, "tenant_id", 0) or 0
    if base_version is None:
        raise SettingsError("缺少版本号：保存时必须带上当前配置版本（首次保存传 0）")

    latest = latest_row(db, tenant_id)
    current = latest.version if latest is not None else 0
    if int(base_version) != current:
        raise SettingsConflict(
            current,
            _user_name(db, latest.updated_by if latest else None),
            latest.updated_at.isoformat() if latest and latest.updated_at else None,
        )

    payload = _strip_unchanged_keys(db, tenant_id, latest, payload)
    settings, key_actions, warnings, ignored = normalize_settings_payload(payload)

    prev_map = _secrets_map(latest)
    new_map: Dict[str, int] = {}
    retain_until = datetime.now() + timedelta(days=_retain_days())

    for pid, action in key_actions.items():
        mode = action["mode"]
        if mode == "inherit":
            if pid in prev_map:
                new_map[pid] = prev_map[pid]
            else:
                warnings.append(f"配置 {pid} 尚未保存 Key，保存后普通用户无法用它出图")
        elif mode == "clear":
            # 显式清空：不写映射；历史版本仍指向旧 key_version
            continue
        else:
            max_kv = db.query(func.max(AIStudioProfileSecret.key_version)).filter(
                AIStudioProfileSecret.tenant_id == tenant_id,
                AIStudioProfileSecret.profile_id == pid,
            ).scalar()
            key_version = int(max_kv or 0) + 1
            plain = action["key"] or ""
            db.add(AIStudioProfileSecret(
                tenant_id=tenant_id,
                profile_id=pid,
                key_version=key_version,
                ciphertext=encrypt_secret(plain),
                key_hint=_mask_key(plain),
                retain_until=retain_until,
            ))
            new_map[pid] = key_version
            _event(db, tenant_id, "key_set", profile_id=pid,
                   actor_id=getattr(user, "id", None),
                   detail=f"key_version={key_version}")

    active_id = settings["activeProfileId"]
    if active_id not in new_map:
        raise SettingsError(
            f"当前生效的配置「{_s(_profile_name(settings, active_id)) or active_id}」没有可用的 Key，"
            "请填写 Key 后再保存（否则所有人生图都会失败）"
        )

    # capabilities：不传=继承上一版，传 {} = 显式清空
    if "capabilities" in payload:
        try:
            caps = validate_capabilities(payload.get("capabilities"))
        except ProviderConfigError as e:
            raise SettingsError(f"capabilities 校验失败：{e}")
    else:
        caps = _json_load(latest.capabilities_json, {}) if latest is not None else {}

    next_version = current + 1
    row = AIStudioSettings(
        tenant_id=tenant_id,
        version=next_version,
        settings_json=_json_dump(settings),
        secrets_map_json=_json_dump(new_map),
        capabilities_json=_json_dump(caps) if caps else None,
        updated_by=getattr(user, "id", None),
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        # 并发：别人刚插入了同一版本
        db.rollback()
        raise SettingsConflict(current_version(db, tenant_id) or next_version)

    _event(db, tenant_id, "save", version=next_version,
           actor_id=getattr(user, "id", None),
           detail=f"profiles={len(settings['profiles'])} active={active_id}")
    db.commit()
    db.refresh(row)

    return {
        "version": row.version,
        "settings": settings,
        "key_hints": key_hints(db, tenant_id, row),
        "capabilities": caps,
        "warnings": warnings,
        "ignored_keys": ignored,
        "updated_by": row.updated_by,
        "updated_by_name": _user_name(db, row.updated_by),
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


#: 每个用途块保存时对应的"生效配置"指针字段
SLOT_POINTERS = {
    "image": "activeProfileId",
    "planner": "amazonPlannerProfileId",
    "editor": "seedreamEditorProfileId",
}


def save_slot(db: Session, user, slot: str, profile_payload: Any,
              api_setup_mode: Optional[str] = None) -> Dict[str, Any]:
    """按用途块独立保存：只动这一块对应的 profile 与指针，其余块原样保留。

    与 `save_settings` 的区别：
    - 不需要 `base_version`：服务端读最新版本再合并，两个管理员改不同块不会互相 409；
    - 只 upsert 传入的这一个 profile，不会把别块的改动一起提交。

    底层仍复用 `save_settings`（版本号、Key 加密、生效配置必须有 Key 的校验都在那里）。
    """
    require_admin(db, user)
    slot_key = _s(slot)
    pointer = SLOT_POINTERS.get(slot_key)
    if pointer is None:
        raise SettingsError(f"未知的配置块：{slot!r}（可选 {', '.join(SLOT_POINTERS)}）")

    profile = dict(profile_payload or {}) if isinstance(profile_payload, dict) else {}
    pid = _s(profile.get("id"))
    if not pid:
        raise SettingsError("配置缺少 id，无法保存")
    if not _s(profile.get("name")):
        profile["name"] = pid

    tenant_id = getattr(user, "tenant_id", 0) or 0
    last_conflict: Optional[SettingsConflict] = None
    for _ in range(3):
        latest = latest_row(db, tenant_id)
        base = _json_load(latest.settings_json, {}) if latest is not None else {}
        if not isinstance(base, dict):
            base = {}
        profiles = [dict(p) for p in (base.get("profiles") or []) if isinstance(p, dict)]
        idx = next((i for i, p in enumerate(profiles) if _s(p.get("id")) == pid), None)
        if idx is None:
            profiles.append(profile)
        else:
            profiles[idx] = profile
        payload: Dict[str, Any] = dict(base)
        payload["profiles"] = profiles
        # 生效指针指向刚保存的这条；别块的指针字段不传，保持原值
        payload[pointer] = pid
        if slot_key == "planner" and api_setup_mode:
            payload["apiSetupMode"] = api_setup_mode
        payload.setdefault("apiSetupMode", "standard")

        try:
            return save_settings(db, user, payload, latest.version if latest else 0)
        except SettingsConflict as exc:
            # 别人刚保存了别的块：重读最新版本再合并一次（最多 3 次）
            last_conflict = exc
            db.rollback()
            continue
    raise last_conflict or SettingsError("保存失败，请重试")


def _profile_name(settings: Dict[str, Any], profile_id: str) -> str:
    for p in settings.get("profiles") or []:
        if _s(p.get("id")) == profile_id:
            return _s(p.get("name"))
    return ""


# ---------------------------------------------------------------- 读取（前端）

def _with_plain_keys(db: Session, tenant_id: int, row: AIStudioSettings,
                     settings: Dict[str, Any]) -> Dict[str, Any]:
    """把该版本各 profile 的明文 Key 填进返回结构（仅供管理员读）。

    存储里 apiKey 恒为 ''，明文只在内存里拼进响应；普通用户走 `proxy_view`，
    永远拿不到这个结构。
    """
    out = dict(settings or {})
    profiles = []
    for raw in out.get("profiles") or []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        plain = _plain_key(db, tenant_id, row, _s(item.get("id")))
        item["apiKey"] = plain or ""
        profiles.append(item)
    out["profiles"] = profiles
    return out


def public_settings(db: Session, user, *, include_keys: bool = True) -> Dict[str, Any]:
    """管理员读：整份配置；默认把 Key 明文填进 profile.apiKey（管理员编辑用）。

    `include_keys=False` 时保持 Key 为空（只看结构）。
    """
    require_admin(db, user)
    tenant_id = getattr(user, "tenant_id", 0) or 0
    row = latest_row(db, tenant_id)
    if row is None:
        return {
            "version": 0,
            "settings": None,
            "key_hints": {},
            "capabilities": {},
            "updated_by": None,
            "updated_by_name": "",
            "updated_at": None,
            "has_server_settings": False,
        }
    settings = _json_load(row.settings_json, None)
    if settings and include_keys:
        settings = _with_plain_keys(db, tenant_id, row, settings)
    return {
        "version": row.version,
        "settings": settings,
        "key_hints": key_hints(db, tenant_id, row),
        "capabilities": _json_load(row.capabilities_json, {}),
        "updated_by": row.updated_by,
        "updated_by_name": _user_name(db, row.updated_by),
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "has_server_settings": True,
    }


def reveal_key(db: Session, user, profile_id: str) -> Dict[str, Any]:
    """管理员查看明文（每次留审计、限流）。返回的明文只应显示在弹窗里。"""
    require_admin(db, user)
    tenant_id = getattr(user, "tenant_id", 0) or 0
    profile_id = _s(profile_id)
    if not profile_id:
        raise SettingsError("profile_id 不能为空")

    since = datetime.now() - timedelta(seconds=REVEAL_WINDOW_SECONDS)
    recent = db.query(func.count(AIStudioSettingsEvent.id)).filter(
        AIStudioSettingsEvent.tenant_id == tenant_id,
        AIStudioSettingsEvent.action == "reveal",
        AIStudioSettingsEvent.actor_id == getattr(user, "id", None),
        AIStudioSettingsEvent.created_at >= since,
    ).scalar()
    if int(recent or 0) >= REVEAL_MAX_PER_WINDOW:
        raise SettingsRateLimited(
            f"查看过于频繁，每分钟最多 {REVEAL_MAX_PER_WINDOW} 次，请稍后再试"
        )

    row = latest_row(db, tenant_id)
    if row is None:
        raise SettingsError("服务端还没有保存任何配置")
    settings = _json_load(row.settings_json, {})
    if not any(_s(p.get("id")) == profile_id for p in (settings.get("profiles") or [])):
        raise SettingsError("配置不存在或已被删除")

    key_version = _secrets_map(row).get(profile_id)
    plain = _plain_key(db, tenant_id, row, profile_id)
    if not plain:
        raise SettingsError(
            "这套配置没有可用的 Key（或密文无法解密，可能 SECRET_KEY 已轮换），请重新填写并保存"
        )

    _event(db, tenant_id, "reveal", version=row.version, profile_id=profile_id,
           actor_id=getattr(user, "id", None), detail=f"key_version={key_version}")
    db.commit()
    return {"profile_id": profile_id, "api_key": plain, "key_version": key_version}


# ---------------------------------------------------------------- 执行层 / 普通用户

def proxy_view(db: Session, user) -> Dict[str, Any]:
    """普通用户可见的最小配置视图。

    只给"够构造请求"的元数据 + 代理地址，不给真实上游、不给 Key、不给 Manifest。
    这是 P1 后端代发上线前的过渡形态，届时会退化成只有 capabilities。
    """
    tenant_id = getattr(user, "tenant_id", 0) or 0
    row = latest_row(db, tenant_id)
    if row is None:
        return {"has_server_settings": False, "version": 0, "profiles": [], "capabilities": {}}

    settings = _json_load(row.settings_json, {})
    hints = key_hints(db, tenant_id, row)
    profiles = []
    for p in settings.get("profiles") or []:
        provider = _s(p.get("provider"))
        pid = _s(p.get("id"))
        profiles.append({
            "id": pid,
            "name": _s(p.get("name")) or pid,
            "provider": provider,
            "apiMode": _s(p.get("apiMode")) or "images",
            "model": _s(p.get("model")),
            "timeout": p.get("timeout"),
            # 请求形态：浏览器要用它决定请求体与解析方式。
            # 这两个不是连接信息，但确实属于"请求构造参数"——P1 后端代发后会从视图里移除。
            "codexCli": bool(p.get("codexCli")),
            "responseFormatB64Json": bool(p.get("responseFormatB64Json")),
            # 代理地址（不是真实上游）：浏览器只需要知道打到哪
            "baseUrl": f"/api/ai-studio/proxy/{provider}/v1",
            "hasKey": pid in hints,
        })
    return {
        "has_server_settings": True,
        "version": row.version,
        "activeProfileId": _s(settings.get("activeProfileId")),
        "amazonPlannerProfileId": _s(settings.get("amazonPlannerProfileId")),
        "seedreamEditorProfileId": _s(settings.get("seedreamEditorProfileId")),
        "apiSetupMode": _s(settings.get("apiSetupMode")) or "standard",
        "profiles": profiles,
        "capabilities": _json_load(row.capabilities_json, {}),
    }


def resolve_proxy_target(db: Session, tenant_id: int, target_key: str) -> Optional[Dict[str, Any]]:
    """代理转发前查上游：按槽位/提供方找到 profile，并取到可用版本的明文 Key。

    返回 {base_url, api_key, model, provider, profile_id, version}；未配置返回 None。
    调用方只应把 key 放进发往上游的请求头，绝不回传前端。
    """
    row = latest_row(db, tenant_id)
    if row is None:
        return None
    settings = _json_load(row.settings_json, {})
    profiles = settings.get("profiles") or []
    if not profiles:
        return None

    key = _s(target_key).lower()
    field = SLOT_PROFILE_FIELD.get(key)
    profile = None
    if field:
        pid = _s(settings.get(field))
        profile = next((p for p in profiles if _s(p.get("id")) == pid), None)
    if profile is None:
        # 提供方兜底：兼容旧的 /proxy/relay/... 链接
        profile = next((p for p in profiles if _s(p.get("provider")) == key), None)
    if profile is None:
        return None

    pid = _s(profile.get("id"))
    plain = _plain_key(db, tenant_id, row, pid)
    if not plain:
        return None
    return {
        "base_url": _s(profile.get("baseUrl")).rstrip("/"),
        "api_key": plain,
        "model": _s(profile.get("model")),
        "provider": _s(profile.get("provider")),
        "profile_id": pid,
        "version": row.version,
    }


def profile_with_key(db: Session, user, profile_id: str) -> Dict[str, Any]:
    """管理员测试连接用：取某个 profile 的连接参数 + 明文 Key（只在服务端内使用）。"""
    require_admin(db, user)
    tenant_id = getattr(user, "tenant_id", 0) or 0
    row = latest_row(db, tenant_id)
    if row is None:
        raise SettingsError("服务端还没有保存任何配置")
    settings = _json_load(row.settings_json, {})
    pid = _s(profile_id)
    profile = next((p for p in (settings.get("profiles") or []) if _s(p.get("id")) == pid), None)
    if profile is None:
        raise SettingsError("配置不存在或已被删除")
    plain = _plain_key(db, tenant_id, row, pid)
    if not plain:
        raise SettingsError("这套配置还没有可用的 Key，请先填写 Key 并保存")
    return {
        "id": pid,
        "name": _s(profile.get("name")) or pid,
        "provider": _s(profile.get("provider")),
        "baseUrl": _s(profile.get("baseUrl")),
        "model": _s(profile.get("model")),
        "apiMode": _s(profile.get("apiMode")),
        "api_key": plain,
    }


# ---------------------------------------------------------------- 维护

def prune_old_versions(db: Session, tenant_id: int, keep: int = 200) -> Dict[str, int]:
    """只保留最近 N 个版本（被任务引用的版本由调用方保证不删，暂不在此处理）。

    P1 接入任务表后，这里要改成"跳过被 ai_studio_tasks.settings_version 引用的版本"。
    """
    rows = db.query(AIStudioSettings).filter(
        AIStudioSettings.tenant_id == tenant_id
    ).order_by(AIStudioSettings.version.desc()).offset(keep).all()
    removed = 0
    for row in rows:
        row.deleted_at = datetime.now()
        removed += 1
    if removed:
        db.commit()
    return {"removed": removed}
