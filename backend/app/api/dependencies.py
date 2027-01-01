from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import settings
from app.core.errors import UnauthorizedException
from app.core.security import decode_access_token
from app.db.models.revoked_token import RevokedToken
from app.db.models.user import User
from app.db.session import get_db
from app.repositories.user_repo import UserRepository

security_scheme = HTTPBearer(auto_error=False)


def extract_request_token(
    request: Request,
    cred: HTTPAuthorizationCredentials | None = None,
) -> str | None:
    """Extract JWT from Authorization Bearer header first, then HttpOnly auth cookie."""
    if cred and cred.credentials:
        return cred.credentials
    return request.cookies.get(settings.AUTH_COOKIE_NAME)


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
    cred: HTTPAuthorizationCredentials = Depends(security_scheme),
) -> User:
    token = extract_request_token(request, cred)
    if not token:
        raise UnauthorizedException("Authentication token required.")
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
