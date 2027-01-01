import csv
import io
import os
import datetime
import zipfile
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Set
import openpyxl
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import settings
from app.core.errors import EntityNotFoundException, FileValidationException
from app.db.models.account import Account
from app.db.models.category import Category
from app.db.models.transaction import Transaction, TransactionType
from app.repositories.account_repo import AccountRepository
from app.repositories.transaction_repo import TransactionRepository
from app.schemas.imports import (
    ColumnMapping,
    ImportPreviewResponse,
    ImportSummaryResponse,
    ImportErrorDetail,
)
from app.services.ledger_helpers import apply_balance_change, lock_accounts_for_update


class ImportService:
    ALLOWED_EXTENSIONS = {".csv", ".xlsx"}
    MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MB zip-bomb cap
    MAX_IMPORT_ROWS = 50_000
    MAX_IMPORT_COLS = 100

    def __init__(self, session: AsyncSession):
        self.session = session
        self.account_repo = AccountRepository(session)
        self.tx_repo = TransactionRepository(session)

    def _sanitize_filename(self, filename: str) -> str:
        """Sanitize filename to prevent path traversal vulnerabilities."""
        clean = os.path.basename(filename.strip().replace("\\", "/"))
        return clean or "uploaded_file.csv"

    def _parse_tabular_file(self, content: bytes, filename: str) -> List[Dict[str, Any]]:
        # 1. Validate non-empty content
        if not content or len(content) == 0:
            raise FileValidationException("The uploaded file is empty (0 bytes).")

        # 2. Validate file size
        if len(content) > settings.MAX_UPLOAD_SIZE_BYTES:
            raise FileValidationException(
                f"File size ({len(content)} bytes) exceeds the maximum allowed limit of {settings.MAX_UPLOAD_SIZE_BYTES} bytes."
            )

        # 3. Validate file extension
        sanitized_filename = self._sanitize_filename(filename)
        _, ext = os.path.splitext(sanitized_filename.lower())
        if ext not in self.ALLOWED_EXTENSIONS:
            raise FileValidationException(
                f"Unsupported file format '{ext}'. Please upload a CSV (.csv) or Excel (.xlsx) file."
            )

        rows = []
        if ext == ".csv":
            # Attempt decoding with UTF-8 BOM, UTF-8, then fallback to Latin-1
            text = None
            for encoding in ("utf-8-sig", "utf-8", "latin-1"):
                try:
                    text = content.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue

            if text is None:
                raise FileValidationException("Could not decode CSV file. Please ensure valid text encoding (UTF-8).")

            reader = csv.DictReader(io.StringIO(text))
            if not reader.fieldnames:
                raise FileValidationException("CSV file contains no valid headers or data columns.")

            for row in reader:
                clean_row = {k.strip(): (v.strip() if v else "") for k, v in row.items() if k}
                if any(clean_row.values()):
                    rows.append(clean_row)

        elif ext == ".xlsx":
            try:
                # Guard against XLSX zip-bombs by checking uncompressed archive size first
                with zipfile.ZipFile(io.BytesIO(content)) as zf:
                    total_uncompressed = sum(info.file_size for info in zf.infolist())
                    if total_uncompressed > self.MAX_XLSX_UNCOMPRESSED_BYTES:
                        raise FileValidationException(
                            "Excel archive uncompressed size exceeds safety limit."
                        )

                wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
                try:
                    ws = wb.active
                    if ws is None:
                        raise FileValidationException("Excel workbook contains no active worksheet.")
                    row_iter = ws.iter_rows(values_only=True, max_col=self.MAX_IMPORT_COLS)
                    header_row = next(row_iter, None)
                    if header_row is None:
                        return []
                    header = [str(col).strip() if col is not None else f"col_{i}" for i, col in enumerate(header_row)]
                    for idx, r in enumerate(row_iter, start=1):
                        if idx > self.MAX_IMPORT_ROWS:
                            raise FileValidationException(
                                f"Excel file exceeds maximum supported row limit of {self.MAX_IMPORT_ROWS}."
                            )
                        if any(r):
                            row_dict = {header[i]: (str(val).strip() if val is not None else "") for i, val in enumerate(r) if i < len(header)}
                            if any(row_dict.values()):
                                rows.append(row_dict)
                finally:
                    wb.close()
            except FileValidationException:
                raise
            except Exception as e:
                raise FileValidationException(f"Failed to parse Excel workbook: {str(e)}")

        return rows

    def _detect_columns(self, headers: List[str]) -> ColumnMapping:
        mapping = ColumnMapping()
        for col in headers:
            lower = col.lower()
            if not mapping.date and any(w in lower for w in ["date", "time", "posted", "txn_date", "transaction date"]):
                mapping.date = col
            elif not mapping.debit and any(w in lower for w in ["debit", "withdrawal", "spent", "dr", "withdraw"]):
                mapping.debit = col
            elif not mapping.credit and any(w in lower for w in ["credit", "deposit", "received", "cr"]):
                mapping.credit = col
            elif not mapping.amount and any(w in lower for w in ["amount", "total", "net", "txn_amount", "transaction amount"]):
                mapping.amount = col
            elif not mapping.description and any(w in lower for w in ["description", "narration", "particulars", "memo", "title", "details", "remark"]):
                mapping.description = col
            elif not mapping.merchant and any(w in lower for w in ["merchant", "payee", "vendor", "party"]):
                mapping.merchant = col
            elif not mapping.category and any(w in lower for w in ["category", "type", "tag"]):
                mapping.category = col
        return mapping

    async def preview_file(
        self, content: bytes, filename: str, user_id: str, account_id: Optional[str] = None
    ) -> ImportPreviewResponse:
        sanitized_filename = self._sanitize_filename(filename)

        if account_id:
            account = await self.account_repo.get_by_id(account_id)
            if not account or account.user_id != user_id:
                raise EntityNotFoundException("Account", account_id)

        rows = self._parse_tabular_file(content, sanitized_filename)
        if not rows:
            raise FileValidationException("The uploaded file contains no data rows.")

        headers = list(rows[0].keys())
        mapping = self._detect_columns(headers)

        return ImportPreviewResponse(
            filename=sanitized_filename,
            total_rows=len(rows),
            detected_columns=headers,
            suggested_mapping=mapping,
            preview_rows=rows[:10],
        )

    async def execute_import(
        self,
        content: bytes,
        filename: str,
        user_id: str,
        account_id: str,
        mapping: ColumnMapping,
        skip_duplicates: bool = True,
    ) -> ImportSummaryResponse:
        sanitized_filename = self._sanitize_filename(filename)

        # Validate account existence, user ownership, and lock row for update
        locked = await lock_accounts_for_update(self.session, user_id, [account_id])
        account = locked.get(account_id)
        if not account:
            raise EntityNotFoundException("Account", account_id)

        rows = self._parse_tabular_file(content, sanitized_filename)
        if not rows:
            raise FileValidationException("The uploaded file contains no data rows to import.")

        imported = 0
        skipped = 0
        failed = 0
        errors: List[ImportErrorDetail] = []
        occurrence_counts: Dict[tuple, int] = {}
        prepared_rows: List[tuple] = []

        for idx, row in enumerate(rows, start=1):
            try:
                # 1. Parse Date
                date_val = None
                date_str = row.get(mapping.date or "", "").strip()
                if date_str:
                    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%d.%m.%Y", "%Y.%m.%d"):
                        try:
                            date_val = datetime.datetime.strptime(date_str.split()[0], fmt).date()
                            break
                        except (ValueError, TypeError):
                            continue
                if not date_val:
                    date_val = datetime.date.today()

                # 2. Parse Amount & Type with INR/USD currency symbol stripping
                amount = Decimal("0.00")
                tx_type = TransactionType.EXPENSE

                if mapping.amount and row.get(mapping.amount):
                    raw_amt = (
                        row[mapping.amount]
                        .replace("₹", "")
                        .replace("$", "")
                        .replace("€", "")
                        .replace("£", "")
                        .replace(",", "")
                        .strip()
                    )
                    try:
                        amt_val = Decimal(raw_amt)
                    except (InvalidOperation, ValueError):
                        failed += 1
                        errors.append(ImportErrorDetail(row_number=idx, reason=f"Invalid numeric amount '{raw_amt}'", data=row))
                        continue

                    if amt_val < Decimal("0.00"):
                        amount = abs(amt_val)
                        tx_type = TransactionType.EXPENSE
                    else:
                        amount = amt_val
                        raw_type_str = row.get(mapping.type or "", "").lower()
                        tx_type = TransactionType.INCOME if "income" in raw_type_str or "credit" in raw_type_str or "deposit" in raw_type_str else TransactionType.EXPENSE

                elif mapping.debit or mapping.credit:
                    debit_val = Decimal("0.00")
                    credit_val = Decimal("0.00")
                    if mapping.debit and row.get(mapping.debit):
                        raw_debit = row[mapping.debit].replace("₹", "").replace("$", "").replace(",", "").strip()
                        if raw_debit:
                            try:
                                debit_val = Decimal(raw_debit)
                            except (InvalidOperation, ValueError):
                                failed += 1
                                errors.append(ImportErrorDetail(row_number=idx, reason=f"Invalid debit amount '{raw_debit}'", data=row))
                                continue
                    if mapping.credit and row.get(mapping.credit):
                        raw_credit = row[mapping.credit].replace("₹", "").replace("$", "").replace(",", "").strip()
                        if raw_credit:
                            try:
                                credit_val = Decimal(raw_credit)
                            except (InvalidOperation, ValueError):
                                failed += 1
                                errors.append(ImportErrorDetail(row_number=idx, reason=f"Invalid credit amount '{raw_credit}'", data=row))
                                continue

                    if debit_val > Decimal("0.00"):
                        amount = debit_val
                        tx_type = TransactionType.EXPENSE
                    elif credit_val > Decimal("0.00"):
                        amount = credit_val
                        tx_type = TransactionType.INCOME
                    else:
                        failed += 1
                        errors.append(ImportErrorDetail(row_number=idx, reason="Neither debit nor credit contained a positive amount", data=row))
                        continue
                else:
                    failed += 1
                    errors.append(ImportErrorDetail(row_number=idx, reason="No mapped amount, debit, or credit column found for row", data=row))
                    continue

                if amount <= Decimal("0.00"):
                    failed += 1
                    errors.append(ImportErrorDetail(row_number=idx, reason=f"Amount must be strictly positive (got {amount})", data=row))
                    continue

                # 3. Description & Merchant
                desc = row.get(mapping.description or "", "Imported Transaction").strip() or "Imported Transaction"
                merchant = row.get(mapping.merchant or "", "").strip() or None

                # 4. Duplicate Hash Prevention (includes tx_type & intra-file occurrence index)
                occ_key = (account_id, date_val.isoformat(), f"{amount:.2f}", desc.strip().lower(), tx_type.value)
                occ_idx = occurrence_counts.get(occ_key, 0)
                occurrence_counts[occ_key] = occ_idx + 1

                import_hash = Transaction.generate_hash(
                    account_id=account_id,
                    tx_date=date_val,
                    amount=amount,
                    desc=desc,
                    tx_type=tx_type,
                    occurrence_idx=occ_idx,
                )
                prepared_rows.append((date_val, amount, tx_type, desc, merchant, import_hash))
            except Exception as e:
                failed += 1
                errors.append(ImportErrorDetail(row_number=idx, reason=str(e), data=row))

        # Batch-query existing hashes in one round-trip (eliminates N+1 per-row queries)
        existing_hashes: Set[str] = set()
        if skip_duplicates and prepared_rows:
            candidate_hashes = [r[5] for r in prepared_rows]
            existing_stmt = select(Transaction.import_hash).where(
                Transaction.user_id == user_id,
                Transaction.import_hash.in_(candidate_hashes),
            )
            existing_hashes = {h for h in (await self.session.execute(existing_stmt)).scalars().all() if h}

        for date_val, amount, tx_type, desc, merchant, import_hash in prepared_rows:
            if skip_duplicates and import_hash in existing_hashes:
                skipped += 1
                continue
            existing_hashes.add(import_hash)

            tx = Transaction(
                user_id=user_id,
                account_id=account_id,
                amount=amount,
                currency=account.currency or "INR",
                transaction_type=tx_type,
                transaction_date=date_val,
                description=desc,
                merchant_name=merchant,
                import_hash=import_hash,
                is_cleared=True,
            )
            self.session.add(tx)
            imported += 1

            if tx_type in (TransactionType.INCOME, TransactionType.EXPENSE):
                apply_balance_change(account, tx_type, amount)

        await self.session.flush()

        return ImportSummaryResponse(
            total_rows_processed=len(rows),
            imported_count=imported,
            skipped_duplicates_count=skipped,
            failed_count=failed,
            errors=errors[:10],
        )
