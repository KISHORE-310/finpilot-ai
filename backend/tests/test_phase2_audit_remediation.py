import datetime
from decimal import Decimal
import jwt
import pytest
from httpx import AsyncClient
from app.core.config import settings
from app.core.security import decode_access_token


@pytest.mark.asyncio
async def test_transaction_min_max_amount_and_sorting(client: AsyncClient, auth_headers: dict):
    today = datetime.date.today().isoformat()
    acc = (await client.post("/api/v1/accounts", json={"name": "Checking", "account_type": "checking", "current_balance": 100000.0}, headers=auth_headers)).json()

    for amt, desc in [(500.0, "Small"), (15000.0, "Medium"), (50000.0, "Large")]:
        r = await client.post(
            "/api/v1/transactions",
            json={"account_id": acc["id"], "amount": amt, "transaction_type": "expense", "transaction_date": today, "description": desc},
            headers=auth_headers,
        )
        assert r.status_code == 201

    res = await client.get("/api/v1/transactions?min_amount=1000&max_amount=40000&sort_by=amount&sort_order=asc", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert data["items"][0]["description"] == "Medium"


@pytest.mark.asyncio
async def test_investment_buy_cost_basis_and_sell_oversell_rejected(client: AsyncClient, auth_headers: dict):
    today = datetime.date.today().isoformat()
    acc = (await client.post("/api/v1/accounts", json={"name": "Brokerage", "account_type": "investment", "current_balance": 50000.0}, headers=auth_headers)).json()
    inv = (await client.post(
        "/api/v1/investments",
        json={"account_id": acc["id"], "name": "TCS", "symbol": "TCS", "asset_type": "stock", "quantity": 10.0, "average_cost": 100.0, "current_value": 1000.0},
        headers=auth_headers,
    )).json()

    # BUY 10 more @ 200 -> qty 20, weighted avg cost = (10*100 + 10*200)/20 = 150
    buy_res = await client.post(
        f"/api/v1/investments/{inv['id']}/transactions",
        json={"transaction_type": "buy", "quantity": 10.0, "price_per_unit": 200.0, "total_amount": 2000.0, "transaction_date": today},
        headers=auth_headers,
    )
    assert buy_res.status_code == 201

    updated = (await client.get(f"/api/v1/investments/{inv['id']}", headers=auth_headers)).json()
    assert Decimal(str(updated["quantity"])) == Decimal("20")
    assert Decimal(str(updated["average_cost"])) == Decimal("150")

    # Oversell 25 units -> 400
    oversell = await client.post(
        f"/api/v1/investments/{inv['id']}/transactions",
        json={"transaction_type": "sell", "quantity": 25.0, "price_per_unit": 210.0, "total_amount": 5250.0, "transaction_date": today},
        headers=auth_headers,
    )
    assert oversell.status_code == 400


def test_decode_access_token_requires_iss_aud_type():
    token = jwt.encode(
        {"sub": "user-123", "exp": int(datetime.datetime.now(datetime.timezone.utc).timestamp()) + 3600},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    assert decode_access_token(token) is None
