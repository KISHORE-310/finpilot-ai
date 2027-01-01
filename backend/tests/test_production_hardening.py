import datetime
from decimal import Decimal
import pytest
from httpx import AsyncClient
from app.core.security import token_blacklist


@pytest.mark.asyncio
async def test_persistent_revoked_token_survives_worker_cache_clear(client: AsyncClient):
    await client.post(
        "/api/v1/auth/register",
        json={"email": "persist_rev@finpilot.ai", "password": "Password123!", "name": "Persist Rev"},
    )
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "persist_rev@finpilot.ai", "password": "Password123!"},
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Logout persists revocation to DB
    lo = await client.post("/api/v1/auth/logout", headers=headers)
    assert lo.status_code == 200

    # Simulate another worker / restarted process with empty in-memory blacklist
    token_blacklist._revoked_tokens.clear()

    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 401


@pytest.mark.asyncio
async def test_bidirectional_transaction_sync_with_income_and_expense(client: AsyncClient, auth_headers: dict):
    today = datetime.date.today().isoformat()
    acc = (await client.post(
        "/api/v1/accounts",
        json={"name": "Checking", "account_type": "checking", "current_balance": 0.0},
        headers=auth_headers,
    )).json()

    inc = (await client.post(
        "/api/v1/income",
        json={"account_id": acc["id"], "source": "salary", "amount": 50000.0, "date": today, "description": "Salary"},
        headers=auth_headers,
    )).json()

    txs = (await client.get("/api/v1/transactions", headers=auth_headers)).json()["items"]
    assert len(txs) == 1
    tx_id = txs[0]["id"]

    # Update via /transactions/{id} -> Income amount must update
    upd = await client.patch(f"/api/v1/transactions/{tx_id}", json={"amount": 60000.0}, headers=auth_headers)
    assert upd.status_code == 200
    inc_after = (await client.get(f"/api/v1/income/{inc['id']}", headers=auth_headers)).json()
    assert Decimal(str(inc_after["amount"])) == Decimal("60000.00")

    # Delete via /transactions/{id} -> Income record must also be deleted
    dele = await client.delete(f"/api/v1/transactions/{tx_id}", headers=auth_headers)
    assert dele.status_code == 200
    inc_gone = await client.get(f"/api/v1/income/{inc['id']}", headers=auth_headers)
    assert inc_gone.status_code == 404


@pytest.mark.asyncio
async def test_csv_import_preserves_same_day_identical_transactions_and_skips_reimport(client: AsyncClient, auth_headers: dict):
    import json
    today = datetime.date.today().isoformat()
    acc = (await client.post(
        "/api/v1/accounts",
        json={"name": "Checking", "account_type": "checking", "current_balance": 1000.0},
        headers=auth_headers,
    )).json()

    csv_bytes = (
        f"date,amount,description,type\n"
        f"{today},50.00,Coffee Shop,expense\n"
        f"{today},50.00,Coffee Shop,expense\n"
    ).encode("utf-8")
    mapping = json.dumps({"date": "date", "amount": "amount", "description": "description", "type": "type"})

    imp1 = await client.post(
        "/api/v1/imports/execute",
        data={"account_id": acc["id"], "mapping": mapping, "skip_duplicates": "true"},
        files={"file": ("stmt.csv", csv_bytes, "text/csv")},
        headers=auth_headers,
    )
    assert imp1.status_code == 200
    assert imp1.json()["imported_count"] == 2
    assert imp1.json()["skipped_duplicates_count"] == 0

    imp2 = await client.post(
        "/api/v1/imports/execute",
        data={"account_id": acc["id"], "mapping": mapping, "skip_duplicates": "true"},
        files={"file": ("stmt.csv", csv_bytes, "text/csv")},
        headers=auth_headers,
    )
    assert imp2.status_code == 200
    assert imp2.json()["imported_count"] == 0
    assert imp2.json()["skipped_duplicates_count"] == 2


def test_fy_2025_26_new_regime_budget_2025_rebate():
    from app.schemas.calculator import TaxCalculatorRequest
    from app.services.calculator_service import CalculatorService

    res = CalculatorService.calculate_tax(
        TaxCalculatorRequest(financial_year="2025-26", gross_annual_income=Decimal("1250000.00"))
    )
    assert res.new_regime.taxable_income == Decimal("1175000.00")
    assert res.new_regime.rebate_87a == res.new_regime.slab_tax
    assert res.new_regime.total_tax_liability == Decimal("0.00")
