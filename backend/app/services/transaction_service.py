import hashlib
import math
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.errors import EntityNotFoundException, ValidationException
from app.db.models.expense import Expense
from app.db.models.income import Income
from app.db.models.transaction import Transaction, TransactionType
from app.repositories.transaction_repo import TransactionRepository
from app.repositories.account_repo import AccountRepository
from app.schemas.common import PaginatedResponse
from app.schemas.transaction import (
    TransactionCreate,
    TransactionFilterParams,
    TransactionResponse,
    TransactionUpdate,
)
from app.services.ledger_helpers import (
    apply_balance_change,
    lock_accounts_for_update,
    validate_category_ownership,
)


class TransactionService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.tx_repo = TransactionRepository(session)
        self.account_repo = AccountRepository(session)

    async def get_transactions(
        self, user_id: str, filters: TransactionFilterParams
    ) -> PaginatedResponse[TransactionResponse]:
        items, total = await self.tx_repo.filter_transactions(
            user_id=user_id,
            account_id=filters.account_id,
            category_id=filters.category_id,
            transaction_type=filters.transaction_type,
            start_date=filters.start_date,
            end_date=filters.end_date,
            search=filters.search,
            min_amount=filters.min_amount,
            max_amount=filters.max_amount,
            sort_by=filters.sort_by,
            sort_order=filters.sort_order,
            page=filters.page,
            page_size=filters.page_size,
        )
        return PaginatedResponse(
            items=[TransactionResponse.model_validate(tx) for tx in items],
            total=total,
            page=filters.page,
            page_size=filters.page_size,
            total_pages=math.ceil(total / filters.page_size),
        )

    async def get_transaction(self, tx_id: str, user_id: str) -> TransactionResponse:
        tx = await self.tx_repo.get_by_id(tx_id)
        if not tx or tx.user_id != user_id:
            raise EntityNotFoundException("Transaction", tx_id)
        return TransactionResponse.model_validate(tx)

    async def get_by_id(self, tx_id: str, user_id: str) -> TransactionResponse:
        return await self.get_transaction(tx_id=tx_id, user_id=user_id)

    async def create_transaction(
        self, user_id: str, tx_in: TransactionCreate
    ) -> TransactionResponse:
        if tx_in.transaction_type == TransactionType.TRANSFER:
            if not tx_in.transfer_account_id:
                raise ValidationException("transfer_account_id is required for transfer transactions.")
            if tx_in.transfer_account_id == tx_in.account_id:
                raise ValidationException("Source account and destination transfer account cannot be the same.")

        await validate_category_ownership(self.session, tx_in.category_id, user_id)

        locked = await lock_accounts_for_update(
            self.session,
            user_id,
            [tx_in.account_id, tx_in.transfer_account_id if tx_in.transaction_type == TransactionType.TRANSFER else None],
        )
        account = locked.get(tx_in.account_id)
        if not account:
            raise EntityNotFoundException("Account", tx_in.account_id)

        dest_account = None
        if tx_in.transaction_type == TransactionType.TRANSFER and tx_in.transfer_account_id:
            dest_account = locked.get(tx_in.transfer_account_id)
            if not dest_account:
                raise EntityNotFoundException("Destination Account", tx_in.transfer_account_id)

        tx_dict = tx_in.model_dump()
        tx_dict["user_id"] = user_id
        tx_dict["import_hash"] = Transaction.generate_hash(
            account_id=tx_in.account_id,
            tx_date=tx_in.transaction_date,
            amount=tx_in.amount,
            desc=tx_in.description,
        )

        tx = await self.tx_repo.create(tx_dict)

        amt = Decimal(str(tx.amount))
        apply_balance_change(account, tx.transaction_type, amt, is_transfer_dest=False)
        if tx.transaction_type == TransactionType.TRANSFER and dest_account is not None:
            apply_balance_change(dest_account, tx.transaction_type, amt, is_transfer_dest=True)

        await self.session.flush()
        await self.session.refresh(tx)
        return TransactionResponse.model_validate(tx)

    async def update_transaction(
        self, tx_id: str, user_id: str, tx_in: TransactionUpdate
    ) -> TransactionResponse:
        tx = await self.tx_repo.get_by_id(tx_id)
        if not tx or tx.user_id != user_id:
            raise EntityNotFoundException("Transaction", tx_id)

        old_amount = Decimal(str(tx.amount))
        old_type = tx.transaction_type
        old_account_id = tx.account_id
        old_transfer_account_id = tx.transfer_account_id

        update_data = tx_in.model_dump(exclude_unset=True)
        if "category_id" in update_data:
            await validate_category_ownership(self.session, update_data["category_id"], user_id)

        new_type = update_data.get("transaction_type", old_type)
        new_account_id = update_data.get("account_id", old_account_id)
        new_transfer_account_id = (
            update_data.get("transfer_account_id", old_transfer_account_id)
            if new_type == TransactionType.TRANSFER
            else None
        )
        new_amount = Decimal(str(update_data.get("amount", old_amount)))

        if new_type == TransactionType.TRANSFER:
            if not new_transfer_account_id:
                raise ValidationException("transfer_account_id is required for transfer transactions.")
            if new_transfer_account_id == new_account_id:
                raise ValidationException("Source account and destination transfer account cannot be the same.")

        locked = await lock_accounts_for_update(
            self.session,
            user_id,
            [old_account_id, old_transfer_account_id, new_account_id, new_transfer_account_id],
        )

        new_source = locked.get(new_account_id)
        if not new_source:
            raise EntityNotFoundException("Account", new_account_id)

        new_dest = None
        if new_type == TransactionType.TRANSFER and new_transfer_account_id:
            new_dest = locked.get(new_transfer_account_id)
            if not new_dest:
                raise EntityNotFoundException("Destination Account", new_transfer_account_id)

        # 1. Reverse old ledger balance effect
        old_src = locked.get(old_account_id)
        if old_src:
            apply_balance_change(old_src, old_type, old_amount, is_transfer_dest=False, reverse=True)
        if old_type == TransactionType.TRANSFER and old_transfer_account_id:
            old_dst = locked.get(old_transfer_account_id)
            if old_dst:
                apply_balance_change(old_dst, old_type, old_amount, is_transfer_dest=True, reverse=True)

        # 2. Apply new ledger balance effect
        apply_balance_change(new_source, new_type, new_amount, is_transfer_dest=False)
        if new_type == TransactionType.TRANSFER and new_dest is not None:
            apply_balance_change(new_dest, new_type, new_amount, is_transfer_dest=True)

        if new_type != TransactionType.TRANSFER:
            update_data["transfer_account_id"] = None

        updated = await self.tx_repo.update(tx, update_data)
        await self._sync_linked_source_on_update(updated, user_id)
        await self.session.flush()
        await self.session.refresh(updated)
        return TransactionResponse.model_validate(updated)

    async def delete_transaction(self, tx_id: str, user_id: str) -> bool:
        tx = await self.tx_repo.get_by_id(tx_id)
        if not tx or tx.user_id != user_id:
            raise EntityNotFoundException("Transaction", tx_id)

        locked = await lock_accounts_for_update(
            self.session, user_id, [tx.account_id, tx.transfer_account_id]
        )

        amt = Decimal(str(tx.amount))
        account = locked.get(tx.account_id)
        if account:
            apply_balance_change(account, tx.transaction_type, amt, is_transfer_dest=False, reverse=True)
            if tx.transaction_type == TransactionType.TRANSFER and tx.transfer_account_id:
                dest_acc = locked.get(tx.transfer_account_id)
                if dest_acc:
                    apply_balance_change(dest_acc, tx.transaction_type, amt, is_transfer_dest=True, reverse=True)

        await self._sync_linked_source_on_delete(tx, user_id)
        await self.tx_repo.delete(tx)
        await self.session.flush()
        return True

    def _extract_linked_record(self, tx: Transaction) -> tuple[str | None, str | None]:
        notes = tx.notes or ""
        for prefix, kind in (
            ("Auto-synced from Income record ", "income"),
            ("Backfilled from Income record ", "income"),
            ("Auto-synced from Expense record ", "expense"),
            ("Backfilled from Expense record ", "expense"),
        ):
            if notes.startswith(prefix):
                rec_id = notes[len(prefix):].strip()
                expected_hash = hashlib.sha256(f"{kind}:{rec_id}".encode("utf-8")).hexdigest()
                if tx.import_hash == expected_hash:
                    return kind, rec_id
        return None, None

    async def _sync_linked_source_on_update(self, tx: Transaction, user_id: str) -> None:
        kind, rec_id = self._extract_linked_record(tx)
        if not kind or not rec_id:
            return
        if kind == "income":
            rec = (await self.session.execute(
                select(Income).where(Income.id == rec_id, Income.user_id == user_id)
            )).scalar_one_or_none()
            if rec:
                rec.amount = tx.amount
                rec.account_id = tx.account_id
                rec.category_id = tx.category_id
                rec.date = tx.transaction_date
                rec.currency = tx.currency
                rec.description = tx.description
        elif kind == "expense":
            rec = (await self.session.execute(
                select(Expense).where(Expense.id == rec_id, Expense.user_id == user_id)
            )).scalar_one_or_none()
            if rec:
                rec.amount = tx.amount
                rec.account_id = tx.account_id
                rec.category_id = tx.category_id
                rec.date = tx.transaction_date
                rec.currency = tx.currency
                rec.name = tx.description

    async def _sync_linked_source_on_delete(self, tx: Transaction, user_id: str) -> None:
        kind, rec_id = self._extract_linked_record(tx)
        if not kind or not rec_id:
            return
        if kind == "income":
            rec = (await self.session.execute(
                select(Income).where(Income.id == rec_id, Income.user_id == user_id)
            )).scalar_one_or_none()
            if rec:
                await self.session.delete(rec)
        elif kind == "expense":
            rec = (await self.session.execute(
                select(Expense).where(Expense.id == rec_id, Expense.user_id == user_id)
            )).scalar_one_or_none()
            if rec:
                await self.session.delete(rec)
