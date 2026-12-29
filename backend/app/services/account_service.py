from decimal import Decimal
from typing import List
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.errors import EntityNotFoundException, ForbiddenException
from app.db.models.account import Account, AccountType
from app.db.models.investment import Investment
from app.repositories.account_repo import AccountRepository
from app.schemas.account import AccountCreate, AccountResponse, AccountUpdate, NetWorthSummary


class AccountService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.account_repo = AccountRepository(session)

    async def get_accounts(self, user_id: str, active_only: bool = False) -> List[AccountResponse]:
        accounts = await self.account_repo.get_by_user(user_id=user_id, active_only=active_only)
        return [AccountResponse.model_validate(a) for a in accounts]

    async def get_net_worth_summary(self, user_id: str) -> NetWorthSummary:
        accounts = await self.account_repo.get_by_user(user_id=user_id, active_only=True)
        total_assets = Decimal("0.00")
        total_liabilities = Decimal("0.00")

        for acc in accounts:
            bal = Decimal(str(acc.current_balance))
            if acc.account_type in [AccountType.CREDIT_CARD, AccountType.LOAN]:
                total_liabilities += bal
            else:
                total_assets += bal

        inv_stmt = select(func.coalesce(func.sum(Investment.current_value), 0)).where(
            Investment.user_id == user_id
        )
        inv_total = Decimal(str((await self.session.execute(inv_stmt)).scalar() or 0))
        total_assets += inv_total

        net_worth = total_assets - total_liabilities
        curr = accounts[0].currency if accounts and accounts[0].currency else "INR"
        return NetWorthSummary(
            total_assets=total_assets,
            total_liabilities=total_liabilities,
            net_worth=net_worth,
            currency=curr,
            account_count=len(accounts),
        )

    async def get_account_by_id(self, account_id: str, user_id: str) -> AccountResponse:
        account = await self.account_repo.get_by_id(account_id)
        if not account or account.user_id != user_id:
            raise EntityNotFoundException("Account", account_id)
        return AccountResponse.model_validate(account)

    async def create_account(self, user_id: str, account_in: AccountCreate) -> AccountResponse:
        account_dict = account_in.model_dump()
        account_dict["user_id"] = user_id
        account = await self.account_repo.create(account_dict)
        return AccountResponse.model_validate(account)

    async def update_account(
        self, account_id: str, user_id: str, account_in: AccountUpdate
    ) -> AccountResponse:
        account = await self.account_repo.get_by_id(account_id)
        if not account or account.user_id != user_id:
            raise EntityNotFoundException("Account", account_id)
        update_data = account_in.model_dump(exclude_unset=True)
        updated = await self.account_repo.update(account, update_data)
        return AccountResponse.model_validate(updated)

    async def delete_account(self, account_id: str, user_id: str) -> bool:
        account = await self.account_repo.get_by_id(account_id)
        if not account or account.user_id != user_id:
            raise EntityNotFoundException("Account", account_id)
        return await self.account_repo.delete(account)
