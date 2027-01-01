from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, String
from app.db.base import Base


class RevokedToken(Base):
    """Persistent JWT revocation list shared across workers and container restarts."""

    __tablename__ = "revoked_tokens"

    jti = Column(String(255), primary_key=True)
    user_id = Column(String(36), nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
