import enum
import hashlib
import uuid
from datetime import date
from decimal import Decimal
from typing import Optional, Union
from sqlalchemy import Boolean, CheckConstraint, Column, Date, Enum, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.orm import relationship
from app.db.base import Base, TimestampMixin


class TransactionType(str, enum.Enum):
    INCOME = "income"
    EXPENSE = "expense"
    TRANSFER = "transfer"


class Transaction(Base, TimestampMixin):
    __tablename__ = "transactions"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(String(36), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    transfer_account_id = Column(String(36), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    category_id = Column(String(36), ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True)

    amount = Column(Numeric(18, 2), nullable=False)
    currency = Column(String(10), nullable=False, default="INR")
    transaction_type = Column(Enum(TransactionType, native_enum=False, length=20), nullable=False)
    transaction_date = Column(Date, nullable=False, index=True)
    description = Column(String(500), nullable=False)
    merchant_name = Column(String(255), nullable=True)
    is_cleared = Column(Boolean, default=True, nullable=False)
    import_hash = Column(String(64), nullable=True, index=True)
    notes = Column(Text, nullable=True)

    user = relationship("User", back_populates="transactions")
    account = relationship("Account", foreign_keys=[account_id], back_populates="transactions")
    transfer_account = relationship("Account", foreign_keys=[transfer_account_id])
    category = relationship("Category", back_populates="transactions")

    __table_args__ = (
        Index("ix_transactions_user_date", "user_id", "transaction_date"),
        Index("ix_transactions_user_hash", "user_id", "import_hash"),
        CheckConstraint("amount > 0", name="ck_transactions_positive_amount"),
    )

    @staticmethod
    def generate_hash(
        account_id: str,
        tx_date: date,
        amount: Decimal,
        desc: str,
        tx_type: Optional[Union[str, TransactionType]] = None,
        occurrence_idx: Optional[int] = None,
    ) -> str:
        d_str = tx_date.isoformat() if hasattr(tx_date, "isoformat") else str(tx_date)
        a_str = f"{Decimal(str(amount)):.2f}"
        parts = [account_id, d_str, a_str, desc.strip().lower()]
        if tx_type is not None:
            t_val = tx_type.value if hasattr(tx_type, "value") else str(tx_type)
            parts.append(t_val.lower())
        if occurrence_idx is not None and occurrence_idx > 0:
            parts.append(f"#{occurrence_idx}")
        raw = ":".join(parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
