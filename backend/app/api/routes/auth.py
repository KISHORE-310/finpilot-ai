from datetime import datetime, timezone
from fastapi import APIRouter, Depends, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.dependencies import get_current_user, security_scheme
from app.core.rate_limit import rate_limit_auth
from app.core.security import decode_access_token, revoke_token
from app.db.models.revoked_token import RevokedToken
from app.db.models.user import User
from app.db.session import get_db
from app.services.auth_service import AuthService
from app.schemas.common import MessageResponse
from app.schemas.user import Token, UserCreate, UserLogin, UserResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", response_model=Token, status_code=status.HTTP_201_CREATED, dependencies=[Depends(rate_limit_auth)])
async def register(user_in: UserCreate, db: AsyncSession = Depends(get_db)):
    service = AuthService(db)
    return await service.register(user_in)


@router.post("/login", response_model=Token, dependencies=[Depends(rate_limit_auth)])
async def login(login_in: UserLogin, db: AsyncSession = Depends(get_db)):
    service = AuthService(db)
    return await service.login(login_in)


@router.post("/logout", response_model=MessageResponse)
async def logout(
    current_user: User = Depends(get_current_user),
    cred: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    if cred and cred.credentials:
        payload = decode_access_token(cred.credentials)
        jti = payload.get("jti") if payload else None
        exp = payload.get("exp") if payload else None
        revoke_token(jti or cred.credentials, exp)
        if jti:
            existing = (
                await db.execute(select(RevokedToken.jti).where(RevokedToken.jti == jti).limit(1))
            ).scalar_one_or_none()
            if not existing:
                exp_dt = (
                    datetime.fromtimestamp(exp, tz=timezone.utc)
                    if exp
                    else datetime.now(timezone.utc)
                )
                db.add(RevokedToken(jti=jti, user_id=str(current_user.id), expires_at=exp_dt))
                await db.flush()
    return MessageResponse(message="Logged out successfully.")


@router.get("/me", response_model=UserResponse)
async def get_me(current_user: User = Depends(get_current_user)):
    return UserResponse.model_validate(current_user)
