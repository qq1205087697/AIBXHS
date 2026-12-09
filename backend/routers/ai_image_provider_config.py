"""企业统一 AI 配置中心（P0 骨架）。

权限边界：
- 普通用户: 仅 `GET /entry`（是否启用 + 各用途是否就绪）与 `GET /capabilities`（业务参数白名单）
- 管理员:  其余全部（列表 / 发布 / 切换 / 停用 / 删除 / 测试）
- 任何接口都**不返回** baseUrl / apiMode / Manifest / Key，除管理员查看版本详情外。

P0 只做配置中心，不执行上游调用；`/proxy` 仍为旧链路（已修 model 注入），
P1 执行器上线后再从生产路由移除。
"""
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import get_current_user
from models.user import User
from services import ai_provider_config_service as S

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai-image/provider-config", tags=["企业AI配置"])


class PublishBody(BaseModel):
    slot: str = Field(..., description="generation/planning/editing")
    profile: Dict[str, Any] = Field(..., description="完整 ApiProfile（不含 apiKey）")
    custom_providers: Optional[List[Dict[str, Any]]] = None
    capabilities: Optional[Dict[str, Any]] = None
    api_key: Optional[str] = Field(None, description="首次发布必填；留空=沿用当前生效 Key")


def _admin_guard(db: Session, user: User) -> None:
    try:
        S.require_admin(db, user)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))


def _bad(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------- 普通用户可读

@router.get("/entry")
async def get_entry(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """前端启动判定：企业模式是否对本用户生效 + 三个用途是否就绪。

    只回布尔与版本号，不含任何连接信息（PRD 十-1）。
    """
    return S.entry_summary(db, current_user)


@router.get("/capabilities")
async def get_capabilities(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """普通用户唯一可读的配置类数据：允许开放的画幅/尺寸/质量/张数等。"""
    tenant_id = getattr(current_user, "tenant_id", 0) or 0
    return {"slots": S.public_capabilities(db, tenant_id)}


# ---------------------------------------------------------------- 管理员

@router.get("/profiles")
async def list_profiles(
    slot: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _admin_guard(db, current_user)
    tenant_id = getattr(current_user, "tenant_id", 0) or 0
    try:
        return {"items": S.list_versions(db, tenant_id, slot)}
    except S.ProviderConfigError as e:
        raise _bad(e)


@router.post("/profiles/publish")
async def publish_profile(
    body: PublishBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """发布新版本并设为该用途的生效配置（旧版本保留可回滚）。"""
    _admin_guard(db, current_user)
    try:
        result = S.publish_profile(
            db, current_user,
            slot=body.slot,
            profile=body.profile,
            custom_providers=body.custom_providers,
            capabilities=body.capabilities,
            api_key=body.api_key,
        )
    except S.ProviderConfigError as e:
        raise _bad(e)
    logger.info(
        "[企业AI配置] 发布 tenant=%s slot=%s version=%s actor=%s",
        getattr(current_user, "tenant_id", 0), body.slot, result.get("version"),
        getattr(current_user, "id", None),
    )
    return result


@router.post("/profiles/{profile_id}/activate")
async def activate_profile(
    profile_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _admin_guard(db, current_user)
    try:
        return S.activate_version(db, current_user, profile_id)
    except S.ProviderConfigError as e:
        raise _bad(e)


@router.post("/profiles/deactivate")
async def deactivate_slot(
    slot: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _admin_guard(db, current_user)
    try:
        S.deactivate_slot(db, current_user, slot)
    except S.ProviderConfigError as e:
        raise _bad(e)
    return {"ok": True}


@router.delete("/profiles/{profile_id}")
async def delete_profile(
    profile_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _admin_guard(db, current_user)
    try:
        S.delete_version(db, current_user, profile_id)
    except S.ProviderConfigError as e:
        raise _bad(e)
    return {"ok": True}


@router.post("/profiles/{profile_id}/test")
async def test_profile(
    profile_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """连通性探测（P0 不发上游请求、不消耗额度、不回显 Key）。"""
    _admin_guard(db, current_user)
    try:
        return S.test_connection(db, current_user, profile_id)
    except S.ProviderConfigError as e:
        raise _bad(e)
