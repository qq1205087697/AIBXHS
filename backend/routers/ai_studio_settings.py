"""图片工作台「设置」接口：租户级配置的服务端持久化。

权限：
- `GET/PUT /settings`、`reveal-key`、`test` 仅管理员（普通用户 403）。
- `GET /entry` 所有人可读，但只返回"够构造请求"的最小视图（不含真实上游/Key/Manifest）。
"""
import logging
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user
from models.user import User
from services import ai_studio_settings_service as SS
from services.ai_provider_config_service import enterprise_mode, is_enterprise_enabled

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai-studio", tags=["图片工作台-设置"])

#: 测试连接超时（只探 /models，不产生出图费用）
TEST_TIMEOUT = 12


class SettingsBody(BaseModel):
    """整份配置保存体。base_version 也可用 If-Match 头传。"""

    base_version: Optional[int] = None
    settings: Dict[str, Any] = Field(default_factory=dict)
    capabilities: Optional[Dict[str, Any]] = None


class TestBody(BaseModel):
    profile_id: str


class SlotBody(BaseModel):
    """按用途块保存：只提交这一块的 profile（图片生成 / AI 策划 / Seedream 编辑）。"""

    profile: Dict[str, Any] = Field(default_factory=dict)
    apiSetupMode: Optional[str] = None


class RevealBody(BaseModel):
    """预留：后续可要求二次确认口令。"""

    confirm: bool = True


def _err(exc: Exception) -> HTTPException:
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, SS.SettingsConflict):
        return HTTPException(status_code=409, detail={
            "message": str(exc),
            "current_version": exc.current_version,
            "updated_by_name": exc.updated_by_name,
            "updated_at": exc.updated_at,
        })
    if isinstance(exc, SS.SettingsRateLimited):
        return HTTPException(status_code=429, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/settings")
async def get_settings_doc(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """管理员读整份配置。profile.apiKey 直接给出明文（管理员编辑用，管理员才有权读）。"""
    try:
        return SS.public_settings(db, current_user)
    except (SS.SettingsError, PermissionError) as e:
        raise _err(e)


@router.put("/settings/slot/{slot}")
async def put_settings_slot(
    slot: str,
    body: SlotBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按块保存：图片生成 / AI 策划 / Seedream 图片编辑 各自独立提交。

    服务端读最新版本、只替换这一块的 profile 并改对应指针，别的块不受影响，
    因此不需要 `base_version`，两个管理员改不同块也不会互相 409。
    """
    try:
        result = SS.save_slot(db, current_user, slot, body.profile, body.apiSetupMode)
        doc = SS.public_settings(db, current_user)
        doc["warnings"] = result.get("warnings") or []
        doc["slot"] = slot
        return doc
    except (SS.SettingsError, PermissionError) as e:
        raise _err(e)


@router.put("/settings")
async def put_settings_doc(
    body: SettingsBody,
    if_match: Optional[str] = Header(None, alias="If-Match"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """保存配置 → 新版本。

    - `base_version`（或 `If-Match` 头）必须等于当前版本，否则 409；
      首次保存传 0。
    - 每个 profile 的 `apiKey`：留空=沿用、`__CLEAR__`=清除、有值=新增 Key 版本。
    - `capabilities` 不传=继承上一版，传 `{}`=显式清空。
    """
    base_version = body.base_version
    if base_version is None and if_match:
        try:
            base_version = int(str(if_match).strip().strip('"'))
        except ValueError:
            raise HTTPException(status_code=400, detail="If-Match 必须是整数版本号")

    payload = dict(body.settings or {})
    if body.capabilities is not None:
        payload["capabilities"] = body.capabilities

    try:
        return SS.save_settings(db, current_user, payload, base_version)
    except (SS.SettingsError, PermissionError) as e:
        raise _err(e)


@router.post("/settings/profiles/{profile_id}/reveal-key")
async def reveal_profile_key(
    profile_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """管理员显式查看明文 Key（前端应只在弹窗里短暂显示，不写入任何持久化存储）。"""
    try:
        return SS.reveal_key(db, current_user, profile_id)
    except (SS.SettingsError, PermissionError) as e:
        raise _err(e)


@router.post("/settings/test")
async def test_profile_connection(
    body: TestBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """配置体检：带 Key 请求一次 `GET {baseUrl}/models`。

    不产生出图费用；用于在保存前确认"地址通、Key 有效"。
    部分中转站不提供 /models，此时返回 reachable=true 并说明原因。
    """
    try:
        profile = SS.profile_with_key(db, current_user, body.profile_id)
    except (SS.SettingsError, PermissionError) as e:
        raise _err(e)

    base = (profile["baseUrl"] or "").rstrip("/")
    url = f"{base}/models"
    result: Dict[str, Any] = {
        "profile_id": profile["id"],
        "provider": profile["provider"],
        "model": profile["model"],
        "url": url,
        "reachable": False,
        "ok": False,
        "status": None,
        "message": "",
    }
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=8, read=TEST_TIMEOUT, write=TEST_TIMEOUT, pool=8),
            follow_redirects=True,
            trust_env=False,
        ) as client:
            resp = await client.get(url, headers={"Authorization": f"Bearer {profile['api_key']}"})
        result["reachable"] = True
        result["status"] = resp.status_code
        if resp.status_code < 300:
            result["ok"] = True
            result["message"] = "地址与 Key 均有效"
        elif resp.status_code in (401, 403):
            result["message"] = "地址可达，但 Key 被拒绝（401/403），请检查 Key 是否正确"
        elif resp.status_code in (404, 405):
            result["ok"] = True
            result["message"] = "地址可达，Key 未能通过 /models 校验（该服务商未提供此接口），"
            result["message"] += "建议用一次小尺寸出图确认"
        else:
            result["message"] = f"地址可达，返回 HTTP {resp.status_code}"
    except httpx.HTTPError as e:
        result["message"] = f"连接失败：{type(e).__name__}（请检查地址、网络或白名单）"

    SS._event(db, getattr(current_user, "tenant_id", 0) or 0, "test",
              profile_id=profile["id"], actor_id=getattr(current_user, "id", None),
              detail=(result["message"] or "")[:200])
    db.commit()
    return result


@router.get("/entry")
async def studio_entry(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """前端启动读：是否启用企业模式 + 最小可用配置视图（不含 Key / 真实上游 / Manifest）。"""
    tenant_id = getattr(current_user, "tenant_id", 0) or 0
    view = SS.proxy_view(db, current_user)
    return {
        "enterprise_mode": enterprise_mode(),
        "enabled": is_enterprise_enabled(tenant_id, getattr(current_user, "id", None)),
        **view,
    }
