from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.errors import UnauthorizedException
from app.core.security import decode_access_token
from app.db.models.revoked_token import RevokedToken
from app.db.models.user import User
from app.db.session import get_db
from app.repositories.user_repo import UserRepository

security_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    db: AsyncSession = Depends(get_db),
    cred: HTTPAuthorizationCredentials = Depends(security_scheme),
) -> User:
    if not cred or not cred.credentials:
        raise UnauthorizedException("Authentication token required.")
    token = cred.credentials
    payload = decode_access_token(token)
    if not payload or "sub" not in payload:
        raise UnauthorizedException("Invalid or expired token.")

    jti = payload.get("jti")
    if jti:
        revoked = (
            await db.execute(select(RevokedToken.jti).where(RevokedToken.jti == jti).limit(1))
        ).scalar_one_or_none()
        if revoked:
            raise UnauthorizedException("Token has been revoked.")

    user_id = payload["sub"]
    user_repo = UserRepository(db)
    user = await user_repo.get_by_id(user_id)
    if not user:
        raise UnauthorizedException("User not found.")
    if not user.is_active:
        raise UnauthorizedException("User account is inactive.")
    return user
