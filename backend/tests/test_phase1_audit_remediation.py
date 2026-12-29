import datetime
from decimal import Decimal
import pytest
from httpx import AsyncClient


async def _register_and_login(client: AsyncClient, email: str, name: str = "User") -> dict:
    await client.post("/api/v1/auth/register", json={"email": email, "password": "Password123!", "name": name})
    res = await client.post("/api/v1/auth/login", json={"email": email, "password": "Password123!"})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


@pytest.mark.asyncio
async def test_credit_card_liability_accounting_and_transfer_net_worth(client: AsyncClient, auth_headers: dict):
    today = datetime.date.today().isoformat()

    chk = await client.post(
        "/api/v1/accounts",
        json={"name": "Checking", "account_type": "checking", "currency": "INR", "current_balance": 10000.0},
        headers=auth_headers,
    )
    cc = await client.post(
        "/api/v1/accounts",
        json={"name": "HDFC Credit Card", "account_type": "credit_card", "currency": "INR", "current_balance": 5000.0},
        headers=auth_headers,
    )
    assert chk.status_code == 201 and cc.status_code == 201
    chk_id = chk.json()["id"]
    cc_id = cc.json()["id"]

    # Initial net worth = 10,000 - 5,000 = 5,000
    nw0 = (await client.get("/api/v1/accounts/net-worth-summary", headers=auth_headers)).json()
    assert Decimal(str(nw0["net_worth"])) == Decimal("5000.00")

    # Transfer 1,000 from Checking to Credit Card (bill payment): net worth must stay 5,000
    tr = await client.post(
        "/api/v1/transactions",
        json={
            "account_id": chk_id,
            "transfer_account_id": cc_id,
            "amount": 1000.0,
            "transaction_type": "transfer",
            "transaction_date": today,
            "description": "CC Bill Payment",
        },
        headers=auth_headers,
    )
    assert tr.status_code == 201

    chk_after = (await client.get(f"/api/v1/accounts/{chk_id}", headers=auth_headers)).json()
    cc_after = (await client.get(f"/api/v1/accounts/{cc_id}", headers=auth_headers)).json()
    assert Decimal(str(chk_after["current_balance"])) == Decimal("9000.00")
    assert Decimal(str(cc_after["current_balance"])) == Decimal("4000.00")

    nw1 = (await client.get("/api/v1/accounts/net-worth-summary", headers=auth_headers)).json()
    assert Decimal(str(nw1["net_worth"])) == Decimal("5000.00")

    # Expense 500 on Credit Card: debt increases to 4,500, net worth drops to 4,500
    exp = await client.post(
        "/api/v1/transactions",
        json={
            "account_id": cc_id,
            "amount": 500.0,
            "transaction_type": "expense",
            "transaction_date": today,
            "description": "Dining on CC",
        },
        headers=auth_headers,
    )
    assert exp.status_code == 201
    cc_after_exp = (await client.get(f"/api/v1/accounts/{cc_id}", headers=auth_headers)).json()
    assert Decimal(str(cc_after_exp["current_balance"])) == Decimal("4500.00")

    nw2 = (await client.get("/api/v1/accounts/net-worth-summary", headers=auth_headers)).json()
    assert Decimal(str(nw2["net_worth"])) == Decimal("4500.00")


@pytest.mark.asyncio
async def test_net_worth_consistent_across_services(client: AsyncClient, auth_headers: dict):
    inv_acc = await client.post(
        "/api/v1/accounts",
        json={"name": "Brokerage", "account_type": "investment", "currency": "INR", "current_balance": 5000.0},
        headers=auth_headers,
    )
    inv_acc_id = inv_acc.json()["id"]
    await client.post(
        "/api/v1/investments",
        json={
            "account_id": inv_acc_id,
            "name": "Nifty ETF",
            "symbol": "NIFTYBEES",
            "asset_type": "etf",
            "quantity": 10.0,
            "average_cost": 200.0,
            "current_value": 2500.0,
        },
        headers=auth_headers,
    )

    acc_nw = Decimal(str((await client.get("/api/v1/accounts/net-worth-summary", headers=auth_headers)).json()["net_worth"]))
    dash_nw = Decimal(str((await client.get("/api/v1/dashboard/overview", headers=auth_headers)).json()["net_worth"]["net_worth"]))
    ana_nw = Decimal(str((await client.get("/api/v1/analytics/net-worth", headers=auth_headers)).json()["current"]["net_worth"]))
    assert acc_nw == dash_nw == ana_nw == Decimal("7500.00")


@pytest.mark.asyncio
async def test_bola_account_and_category_fk_rejected(client: AsyncClient):
    today = datetime.date.today().isoformat()
    h1 = await _register_and_login(client, "owner1@finpilot.ai", "Owner 1")
    h2 = await _register_and_login(client, "attacker2@finpilot.ai", "Attacker 2")

    acc1 = (await client.post("/api/v1/accounts", json={"name": "Owner Checking", "account_type": "checking", "current_balance": 1000.0}, headers=h1)).json()
    cat1 = (await client.post("/api/v1/categories", json={"name": "Owner Secret Cat", "category_type": "expense"}, headers=h1)).json()
    acc2 = (await client.post("/api/v1/accounts", json={"name": "Attacker Checking", "account_type": "checking", "current_balance": 1000.0}, headers=h2)).json()

    # Cross-user account_id on investments and recurring
    inv_res = await client.post(
        "/api/v1/investments",
        json={"account_id": acc1["id"], "symbol": "TCS", "name": "TCS", "asset_type": "stock", "quantity": 1, "average_cost": 100},
        headers=h2,
    )
    assert inv_res.status_code == 404

    rec_res = await client.post(
        "/api/v1/recurring",
        json={"account_id": acc1["id"], "name": "Steal", "amount": 100, "transaction_type": "expense", "frequency": "MONTHLY", "next_occurrence": today},
        headers=h2,
    )
    assert rec_res.status_code == 404

    # Cross-user category_id on transactions, income, expenses, budgets
    tx_res = await client.post(
        "/api/v1/transactions",
        json={"account_id": acc2["id"], "category_id": cat1["id"], "amount": 50, "transaction_type": "expense", "transaction_date": today, "description": "x"},
        headers=h2,
    )
    assert tx_res.status_code == 404

    bud_res = await client.post(
        "/api/v1/budgets",
        json={"name": "B", "category_id": cat1["id"], "amount": 500, "period": "monthly", "start_date": today},
        headers=h2,
    )
    assert bud_res.status_code == 404


@pytest.mark.asyncio
async def test_password_over_72_bytes_returns_422(client: AsyncClient):
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": "longpw72@finpilot.ai", "password": "A" * 80, "name": "Long PW"},
    )
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_legacy_xls_rejected_cleanly(client: AsyncClient, auth_headers: dict):
    res = await client.post(
        "/api/v1/imports/preview",
        files={"file": ("legacy.xls", b"dummy", "application/vnd.ms-excel")},
        headers=auth_headers,
    )
    assert res.status_code == 400
