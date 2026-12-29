from decimal import Decimal
from typing import List
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.errors import EntityNotFoundException, ValidationException
from app.db.models.investment_transaction import InvestmentTxType
from app.repositories.account_repo import AccountRepository
from app.repositories.investment_repo import InvestmentRepository
from app.schemas.investment import (
    InvestmentCreate,
    InvestmentResponse,
    InvestmentTxCreate,
    InvestmentTxResponse,
    InvestmentUpdate,
)


class InvestmentService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.inv_repo = InvestmentRepository(session)
        self.account_repo = AccountRepository(session)

    async def _validate_account_ownership(self, account_id: str, user_id: str) -> None:
        account = await self.account_repo.get_by_id_and_user(account_id, user_id)
        if not account:
            raise EntityNotFoundException("Account", account_id)

    async def get_investments(self, user_id: str) -> List[InvestmentResponse]:
        items = await self.inv_repo.get_by_user(user_id)
        return [InvestmentResponse.model_validate(item) for item in items]

    async def get_by_id(self, id: str, user_id: str) -> InvestmentResponse:
        item = await self.inv_repo.get_by_id_and_user(id, user_id)
        if not item:
            raise EntityNotFoundException("Investment", id)
        return InvestmentResponse.model_validate(item)

    async def create_investment(self, user_id: str, inv_in: InvestmentCreate) -> InvestmentResponse:
        await self._validate_account_ownership(inv_in.account_id, user_id)
        inv_dict = inv_in.model_dump()
        inv_dict["user_id"] = user_id
        item = await self.inv_repo.create(inv_dict)
        return InvestmentResponse.model_validate(item)

    async def update_investment(self, id: str, user_id: str, inv_in: InvestmentUpdate) -> InvestmentResponse:
        item = await self.inv_repo.get_by_id_and_user(id, user_id)
        if not item:
            raise EntityNotFoundException("Investment", id)
        update_data = inv_in.model_dump(exclude_unset=True)
        if "account_id" in update_data and update_data["account_id"]:
            await self._validate_account_ownership(update_data["account_id"], user_id)
        updated = await self.inv_repo.update(item, update_data)
        return InvestmentResponse.model_validate(updated)

    async def delete_investment(self, id: str, user_id: str) -> bool:
        item = await self.inv_repo.get_by_id_and_user(id, user_id)
        if not item:
            raise EntityNotFoundException("Investment", id)
        return await self.inv_repo.delete(item)

    async def add_transaction(self, id: str, user_id: str, tx_in: InvestmentTxCreate) -> InvestmentTxResponse:
        item = await self.inv_repo.get_by_id_and_user(id, user_id)
        if not item:
            raise EntityNotFoundException("Investment", id)

        current_qty = Decimal(str(item.quantity))
        current_avg_cost = Decimal(str(item.average_cost))
        tx_qty = Decimal(str(tx_in.quantity))
        tx_price = Decimal(str(tx_in.price_per_unit))

        if tx_in.transaction_type == InvestmentTxType.SELL and tx_qty > current_qty:
            raise ValidationException(
                f"Cannot sell {tx_qty} units when current holding quantity is {current_qty}."
            )

        tx_dict = tx_in.model_dump()
        tx_dict["user_id"] = user_id
        tx_dict["investment_id"] = id
        tx = await self.inv_repo.add_transaction(tx_dict)

        new_qty = current_qty
        new_avg_cost = current_avg_cost
        new_value = Decimal(str(item.current_value))

        if tx.transaction_type == InvestmentTxType.BUY:
            new_qty = current_qty + tx_qty
            if new_qty > Decimal("0"):
                total_cost = (current_qty * current_avg_cost) + (tx_qty * tx_price)
                new_avg_cost = (total_cost / new_qty).quantize(Decimal("0.0001"))
            new_value = (new_qty * tx_price).quantize(Decimal("0.01"))
        elif tx.transaction_type == InvestmentTxType.SELL:
            new_qty = current_qty - tx_qty
            new_value = (new_qty * tx_price).quantize(Decimal("0.01"))
        elif tx.transaction_type == InvestmentTxType.SPLIT and tx_qty > Decimal("0"):
            new_qty = current_qty * tx_qty
            new_avg_cost = (current_avg_cost / tx_qty).quantize(Decimal("0.0001"))
        elif tx.transaction_type == InvestmentTxType.DIVIDEND:
            # Dividend does not alter share quantity or cost basis
            pass

        await self.inv_repo.update(
            item,
            {
                "quantity": new_qty,
                "average_cost": new_avg_cost,
                "current_value": new_value,
            },
        )
        return InvestmentTxResponse.model_validate(tx)
