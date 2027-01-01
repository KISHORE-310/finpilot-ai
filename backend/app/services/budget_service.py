from decimal import Decimal
from typing import List
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.errors import EntityNotFoundException
from app.db.models.budget import Budget
from app.db.models.transaction import Transaction, TransactionType
from app.repositories.budget_repo import BudgetRepository
from app.schemas.budget import BudgetCreate, BudgetResponse, BudgetUpdate
from app.services.ledger_helpers import validate_category_ownership


class BudgetService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.budget_repo = BudgetRepository(session)

    async def _populate_budget_metrics(self, budget: Budget, user_id: str) -> BudgetResponse:
        stmt = select(func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.user_id == user_id,
            Transaction.category_id == budget.category_id,
            Transaction.transaction_type == TransactionType.EXPENSE,
            Transaction.transaction_date >= budget.start_date,
        )
        if budget.end_date:
            stmt = stmt.where(Transaction.transaction_date <= budget.end_date)
        spent = (await self.session.execute(stmt)).scalar() or Decimal("0.00")
        spent_dec = Decimal(str(spent))
        amount_dec = Decimal(str(budget.amount))
        remaining = max(Decimal("0.00"), amount_dec - spent_dec)
        pct = float(min(Decimal("100.0"), (spent_dec / amount_dec * Decimal("100.0")))) if amount_dec > 0 else 0.0

        resp = BudgetResponse.model_validate(budget)
        resp.spent_amount = spent_dec
        resp.remaining_amount = remaining
        resp.percentage_used = round(pct, 1)
        return resp

    async def get_budgets(self, user_id: str) -> List[BudgetResponse]:
        budgets = await self.budget_repo.get_by_user(user_id)
        if not budgets:
            return []

        min_start = min(b.start_date for b in budgets)
        cat_ids = {b.category_id for b in budgets if b.category_id}

        tx_stmt = select(
            Transaction.category_id,
            Transaction.transaction_date,
            Transaction.amount,
        ).where(
            Transaction.user_id == user_id,
            Transaction.transaction_type == TransactionType.EXPENSE,
            Transaction.transaction_date >= min_start,
            Transaction.category_id.in_(cat_ids) if cat_ids else Transaction.category_id.is_(None),
        )
        tx_rows = (await self.session.execute(tx_stmt)).all()

        results: List[BudgetResponse] = []
        for b in budgets:
            spent_dec = sum(
                (
                    Decimal(str(amt))
                    for cat_id, tx_date, amt in tx_rows
                    if cat_id == b.category_id
                    and tx_date >= b.start_date
                    and (not b.end_date or tx_date <= b.end_date)
                ),
                Decimal("0.00"),
            )
            amount_dec = Decimal(str(b.amount))
            remaining = max(Decimal("0.00"), amount_dec - spent_dec)
            pct = float(min(Decimal("100.0"), (spent_dec / amount_dec * Decimal("100.0")))) if amount_dec > 0 else 0.0

            resp = BudgetResponse.model_validate(b)
            resp.spent_amount = spent_dec
            resp.remaining_amount = remaining
            resp.percentage_used = round(pct, 1)
            results.append(resp)

        return results

    async def create_budget(self, user_id: str, budget_in: BudgetCreate) -> BudgetResponse:
        await validate_category_ownership(self.session, budget_in.category_id, user_id)
        b_dict = budget_in.model_dump()
        b_dict["user_id"] = user_id
        budget = await self.budget_repo.create(b_dict)
        reloaded = await self.budget_repo.get_by_id_and_user(budget.id, user_id)
        return await self._populate_budget_metrics(reloaded or budget, user_id)


    async def update_budget(self, id: str, user_id: str, budget_in: BudgetUpdate) -> BudgetResponse:
        budget = await self.budget_repo.get_by_id_and_user(id, user_id)
        if not budget:
            raise EntityNotFoundException("Budget", id)
        update_data = budget_in.model_dump(exclude_unset=True)
        if "category_id" in update_data:
            await validate_category_ownership(self.session, update_data["category_id"], user_id)
        updated = await self.budget_repo.update(budget, update_data)
        reloaded = await self.budget_repo.get_by_id_and_user(updated.id, user_id)
        return await self._populate_budget_metrics(reloaded or updated, user_id)


    async def delete_budget(self, id: str, user_id: str) -> bool:
        budget = await self.budget_repo.get_by_id_and_user(id, user_id)
        if not budget:
            raise EntityNotFoundException("Budget", id)
        return await self.budget_repo.delete(budget)
