from __future__ import annotations
import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from database.database import get_db
from services.auth_service import authenticate_user, create_user, create_access_token, get_password_hash, verify_password
from services.operation_log import write_log
from dependencies import get_current_user
from models.user import User
from typing import Optional

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _get_client_ip(request: Request) -> str:
    """获取客户端 IP（优先反向代理下发的 X-Forwarded-For 首个地址）"""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:50]
    return (request.client.host if request.client else "")[:50]


class UserRegister(BaseModel):
    username: str
    email: EmailStr
    password: str
    nickname: Optional[str] = None
    # nickname: str | None = None
    company_name: str | None = None
    company_code: str | None = None


class UserLogin(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    id: int
    username: str
    email: Optional[str] = None
    nickname: Optional[str]
    role: str
    tenant_id: int | None = None
    tenant_name: str | None = None
    tenant_code: str | None = None
    is_personal: bool = False
    is_supplier: bool = False


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., description="旧密码")
    new_password: str = Field(..., description="新密码", min_length=6)


class ChangePasswordResponse(BaseModel):
    success: bool
    message: str


@router.post("/register", response_model=TokenResponse)
async def register(user_data: UserRegister, db: Session = Depends(get_db)):
    """注册新用户"""
    from services.auth_service import get_user
    
    # 检查用户名是否已存在
    existing_user = get_user(db, user_data.username)
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名已存在"
        )
    
    # 检查邮箱是否已存在
    existing_email = db.query(User).filter(User.email == user_data.email).first()
    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="邮箱已注册"
        )
    
    # 创建用户
    user = create_user(
        db,
        username=user_data.username,
        email=user_data.email,
        password=user_data.password,
        nickname=user_data.nickname,
        company_name=user_data.company_name,
        company_code=user_data.company_code
    )
    
    # 创建访问令牌
    access_token = create_access_token(data={"sub": user.username, "uid": user.id, "tid": user.tenant_id})
    
    return TokenResponse(access_token=access_token)


@router.post("/login", response_model=TokenResponse)
async def login(user_data: UserLogin, request: Request, db: Session = Depends(get_db)):
    """登录（支持用户名或邮箱）"""
    user = authenticate_user(db, user_data.username, user_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名/邮箱或密码错误"
        )

    # 记录登录操作日志（日志写入失败不能影响正常登录）
    try:
        ip = _get_client_ip(request)
        display_name = user.nickname or user.username
        write_log(
            db,
            user.tenant_id,
            user.id,
            display_name,
            module="system",
            action="login",
            target_type="user",
            target_id=user.id,
            target_name=display_name,
            after_data={
                "ip_address": ip,
                "user_agent": (request.headers.get("user-agent") or "")[:200],
            },
            summary=f"{display_name}登录了系统" + (f"，IP：{ip}" if ip else ""),
            ip_address=ip,
            commit=True,
        )
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.warning("写入登录日志失败: %s", e)

    access_token = create_access_token(data={"sub": user.username, "uid": user.id, "tid": user.tenant_id})
    return TokenResponse(access_token=access_token)


@router.get("/me", response_model=UserResponse)
async def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """获取当前用户信息"""
    role_code = None
    if current_user.role_id:
        role_row = db.execute(text(
            "SELECT code FROM roles WHERE id = :role_id AND deleted_at IS NULL"
        ), {"role_id": current_user.role_id}).fetchone()
        if role_row:
            role_code = role_row[0]
    
    # 供应商自助账号：仅可访问供应商资料页面并只看自己绑定的供应商数据
    supplier_row = db.execute(text("""
        SELECT id FROM suppliers
        WHERE tenant_id = :tid AND user_id = :uid AND deleted_at IS NULL
        LIMIT 1
    """), {"tid": current_user.tenant_id, "uid": current_user.id}).fetchone()

    return UserResponse(
        id=current_user.id,
        username=current_user.username,
        email=current_user.email,
        nickname=current_user.nickname,
        role=role_code or "operator",
        tenant_id=current_user.tenant_id,
        tenant_name=getattr(current_user, '_tenant_name', None),
        tenant_code=getattr(current_user, '_tenant_code', None),
        is_personal=getattr(current_user, '_is_personal', False),
        is_supplier=bool(supplier_row),
    )


@router.post("/change-password", response_model=ChangePasswordResponse)
async def change_password(
    data: ChangePasswordRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """修改当前用户密码"""
    # 验证旧密码
    if not verify_password(data.old_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="旧密码错误"
        )
    
    # 验证新密码与旧密码不能相同
    if verify_password(data.new_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="新密码不能与旧密码相同"
        )
    
    # 更新密码
    current_user.password_hash = get_password_hash(data.new_password)
    db.commit()
    
    return ChangePasswordResponse(
        success=True,
        message="密码修改成功"
    )
