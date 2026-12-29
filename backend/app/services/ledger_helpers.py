from decimal import Decimal
from typing import Dict, Iterable, Optional
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import EntityNotFoundException
from app.db.models.account import Account, AccountType
from app.db.models.category import Category
from app.db.models.transaction import TransactionType

LIABILITY_ACCOUNT_TYPES = (AccountType.CREDIT_CARD, AccountType.LOAN)


def is_liability_account(account: Account) -> bool:
    """Return True for debt/liability accounts whose positive balance represents amount owed."""
    return account.account_type in LIABILITY_ACCOUNT_TYPES


def compute_balance_delta(
    account: Account,
    tx_type: TransactionType,
    amount: Decimal,
    is_transfer_dest: bool = False,
    reverse: bool = False,
) -> Decimal:
    """
    Compute the signed change to `account.current_balance` for a ledger event.

    Asset accounts:
      - INCOME or incoming TRANSFER: +amount
      - EXPENSE or outgoing TRANSFER: -amount
    Liability accounts (CREDIT_CARD, LOAN where positive balance = debt owed):
      - EXPENSE or outgoing TRANSFER (charge/advance): +amount
      - INCOME (refund) or incoming TRANSFER (bill payment): -amount
    """
    amt = Decimal(str(amount))
    if tx_type == TransactionType.INCOME:
        delta = amt
    elif tx_type == TransactionType.EXPENSE:
        delta = -amt
    elif tx_type == TransactionType.TRANSFER:
        delta = amt if is_transfer_dest else -amt
    else:
        delta = Decimal("0.00")

    if is_liability_account(account):
        delta = -delta

    if reverse:
        delta = -delta

    return delta


def apply_balance_change(
    account: Account,
    tx_type: TransactionType,
    amount: Decimal,
    is_transfer_dest: bool = False,
    reverse: bool = False,
) -> None:
    """Apply a deterministic Decimal balance delta to an Account."""
    delta = compute_balance_delta(
        account=account,
        tx_type=tx_type,
        amount=amount,
        is_transfer_dest=is_transfer_dest,
        reverse=reverse,
    )
    account.current_balance = Decimal(str(account.current_balance)) + delta


async def lock_accounts_for_update(
    session: AsyncSession,
    user_id: str,
    account_ids: Iterable[Optional[str]],
) -> Dict[str, Account]:
    """
    Acquire row-level locks (`SELECT ... FOR UPDATE`) on user-owned accounts
    in deterministic ID order to prevent lost updates and deadlocks.
    """
    unique_ids = sorted({aid for aid in account_ids if aid})
    if not unique_ids:
        return {}

    stmt = (
        select(Account)
        .where(Account.id.in_(unique_ids), Account.user_id == user_id)
        .order_by(Account.id.asc())
        .with_for_update()
    )
    result = await session.execute(stmt)
    return {acc.id: acc for acc in result.scalars().all()}


async def validate_category_ownership(
    session: AsyncSession,
    category_id: Optional[str],
    user_id: str,
) -> None:
    """Ensure a referenced category_id is either a system category or owned by user_id."""
    if not category_id:
        return
    stmt = select(Category.id).where(
        Category.id == category_id,
        or_(Category.user_id == user_id, Category.is_system.is_(True)),
    )
    found = (await session.execute(stmt)).scalar_one_or_none()
    if not found:
        raise EntityNotFoundException("Category", category_id)
