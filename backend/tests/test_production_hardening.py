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


@pytest.mark.asyncio
async def test_httponly_cookie_auth_and_logout_revocation(client: AsyncClient):
    await client.post(
        "/api/v1/auth/register",
        json={"email": "cookie_user@finpilot.ai", "password": "Password123!", "name": "Cookie User"},
    )
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "cookie_user@finpilot.ai", "password": "Password123!"},
    )
    assert login_res.status_code == 200
    set_cookie_hdr = login_res.headers.get("set-cookie", "")
    assert "finpilot_access_token=" in set_cookie_hdr
    assert "httponly" in set_cookie_hdr.lower()

    cookie_val = login_res.cookies.get("finpilot_access_token")
    assert cookie_val

    # Authenticate using HttpOnly cookie only (no Authorization header)
    me_res = await client.get("/api/v1/auth/me", cookies={"finpilot_access_token": cookie_val})
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "cookie_user@finpilot.ai"

    # Logout via cookie clears cookie and revokes token
    lo_res = await client.post("/api/v1/auth/logout", cookies={"finpilot_access_token": cookie_val})
    assert lo_res.status_code == 200

    # Replaying revoked cookie must return 401
    replay_res = await client.get("/api/v1/auth/me", cookies={"finpilot_access_token": cookie_val})
    assert replay_res.status_code == 401


@pytest.mark.asyncio
async def test_redis_rate_limiter_sliding_window_and_fallback(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.core.config import settings
    from app.core.rate_limit import SlidingWindowRateLimiter

    class _FakePipe:
        def __init__(self, store: dict):
            self.store = store
            self.key = ""
            self.cutoff = 0.0
            self.member = ""

        def zremrangebyscore(self, key, _min, max_score):
            self.key = key
            self.cutoff = float(max_score)

        def zcard(self, key):
            self.key = key

        def zadd(self, key, mapping):
            self.key = key
            self.member = next(iter(mapping.keys()))
            self.score = float(next(iter(mapping.values())))

        def expire(self, key, _ttl):
            pass

        async def execute(self):
            items = [(m, s) for m, s in self.store.get(self.key, []) if s > self.cutoff]
            count_before = len(items)
            items.append((self.member, self.score))
            self.store[self.key] = items
            return [0, count_before, 1, True]

    class _FakeRedis:
        def __init__(self):
            self.store = {}

        def pipeline(self, transaction=True):
            return _FakePipe(self.store)

        async def zrem(self, key, member):
            self.store[key] = [(m, s) for m, s in self.store.get(key, []) if m != member]

    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    limiter = SlidingWindowRateLimiter("test_redis", lambda: 2, window_seconds=60)
    fake_redis = _FakeRedis()
    monkeypatch.setattr(limiter, "_get_redis_client", lambda: fake_redis)

    req = Request({"type": "http", "client": ("10.0.0.5", 1234), "headers": []})
    await limiter.check_rate_limit_async(req)
    await limiter.check_rate_limit_async(req)
    with pytest.raises(HTTPException) as exc:
        await limiter.check_rate_limit_async(req)
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_openai_provider_without_key_returns_503_no_silent_mock(client: AsyncClient, auth_headers: dict, monkeypatch):
    from app.ai.config import ai_settings

    monkeypatch.setattr(ai_settings, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(ai_settings, "LLM_API_KEY", None)

    health = await client.get("/api/v1/ai/health")
    assert health.status_code == 200
    assert health.json()["mode"] == "offline"
    assert health.json()["is_mock"] is False

    chat = await client.post("/api/v1/ai/chat", json={"message": "What is my net worth?"}, headers=auth_headers)
    assert chat.status_code == 503


@pytest.mark.asyncio
async def test_live_openai_smoke(client: AsyncClient, auth_headers: dict):
    import os
    api_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key:
        pytest.skip("LLM_API_KEY / OPENAI_API_KEY not configured on host")

    res = await client.post(
        "/api/v1/ai/chat",
        json={"message": "What is my current net worth?"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_mock"] is False
    assert data["provider"] == "openai"
