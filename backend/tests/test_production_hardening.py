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
