# FinPilot AI — Comprehensive Production-Readiness Audit Report

**Audit Date:** 2026-12-24  
**Repository:** `https://github.com/KISHORE-310/finpilot-ai` (audited at commit `dcf5430`)  
**Scope:** Full-stack read-only audit of Backend (`backend/app`, `backend/alembic`, `backend/tests`), AI/LangGraph/RAG (`backend/app/ai`, `backend/knowledge`), Frontend (`frontend/src`), Infrastructure (`docker-compose*.yml`, `Dockerfile*`, `.env.example`), and Security/Regulatory posture.

---

## Executive Summary

### Overall Project Health
FinPilot AI has a solid structural foundation: a clean FastAPI + SQLAlchemy 2.0 Async + Pydantic v2 backend, a Next.js 15 App Router frontend with cohesive dark-mode UI, deterministic financial calculators, and a well-organized 5-node LangGraph pipeline (`planner` -> `context_router` -> `analyst` -> `critic` -> `final_response`). Recent remediation work (`dcf5430`) successfully synced Income/Expense CRUD into the canonical `Transaction` ledger, added FY-aware Indian tax slabs, added proxy-aware IP extraction, and exposed AI mock telemetry on `/ai/health`.

However, **FinPilot AI is NOT production-ready today**. Beneath the passing 103-test SQLite suite and clean Next.js build lie severe accounting invariants bugs, cross-user BOLA vulnerabilities, broken pgvector persistence, non-scalable process-local security controls, and production Dockerfiles that literally run `--reload` and `npm run dev`.

### Production Readiness Assessment: **NOT READY (FAIL)**
Deploying FinPilot AI in its current state to real users would expose the platform to:
1. **Financial ledger corruption** (credit card/loan accounting inversion, race conditions on concurrent balance updates, net worth double-counting).
2. **Broken Object-Level Authorization (BOLA)** allowing authenticated users to attach investments, recurring rules, and transactions to other users' accounts/categories.
3. **Broken persistent RAG** (`PgVectorStore` is never initialized, uses an invalid `asyncpg` DSN, and is called synchronously without `await`).
4. **Security & DoS gaps** (unhandled 500 crash on >72-byte passwords, unbounded RAM upload before size check, XLSX zip-bomb risk, process-local JWT revocation & rate limiting, `localStorage` JWT storage).
5. **Broken production containers** (`docker-compose.prod.yml` builds dev images running `uvicorn --reload` and `next dev` with no Alembic startup migration).

### Biggest Strengths
- Clean modular layering (`routes` -> `services` -> `repositories` -> `db/models`) with async SQLAlchemy 2.0.
- Deterministic financial tools bound to `user_id` at tool-creation time (the LLM cannot supply `user_id` to tools).
- Canonical `Transaction` ledger sync for `Income` and `Expense` with SHA-256 `import_hash` backfill.
- Clean TypeScript compilation (`tsc --noEmit`: 0 errors) and Next.js production build (20 routes).

### Biggest Weaknesses
- **100% of backend tests run on in-memory SQLite (`sqlite+aiosqlite:///:memory:`)**, masking PostgreSQL-only defects (`PgVectorStore`, `SELECT ... FOR UPDATE`, Alembic schema drift, `CheckConstraint` omissions).
- **0 frontend tests** (no unit, integration, or E2E browser tests).
- **Critical accounting & data-integrity defects** in liability sign conventions, net worth aggregation, investment cost basis, and concurrent balance writes.

### Most Urgent Risks
1. **CRIT-01:** Liability (`credit_card` / `loan`) accounting sign inversion corrupts account balances and net worth on every expense or bill-payment transfer.
2. **CRIT-02:** Missing row-level locking (`SELECT ... FOR UPDATE`) causes lost-update race conditions on `Account.current_balance`.
3. **CRIT-03:** `PgVectorStore` is broken in PostgreSQL runtime (never initialized, invalid `+asyncpg` DSN, unawaited async `add_documents` call).
4. **CRIT-04:** Production Dockerfiles run development servers (`uvicorn --reload` and `npm run dev`) as `root` without running Alembic migrations.
5. **CRIT-05:** BOLA on `account_id` in `InvestmentService` & `RecurringService`, and on `category_id` across 5 services.

---

## Verification & Test Summary (Executed During Audit)

| Check | Command | Result | Notes / Limitations |
| :--- | :--- | :--- | :--- |
| Backend Unit/Integration Suite | `pytest -q --tb=short` (in `backend/`) | **103 passed, 0 failed** (99.71s) | Runs exclusively against SQLite in-memory (`conftest.py`), NOT PostgreSQL/pgvector. |
| Frontend Typecheck | `npm run typecheck` (in `frontend/`) | **Passed (0 errors)** | `npm run lint` aliases `tsc --noEmit` rather than ESLint. |
| Frontend Production Build | `npm run build` (in `frontend/`) | **Passed** (20 static routes) | `next.config.mjs` sets `eslint.ignoreDuringBuilds: true`. |
| Docker Compose Dev Config | `docker compose config -q` | **Valid (exit 0)** | Docker daemon not running on host; container startup not tested live. |
| Docker Compose Prod Config | `docker compose -f docker-compose.prod.yml config -q` | **Fail-fast works (exit 1)** | Correctly rejects missing `POSTGRES_USER`, `POSTGRES_DB`, `CORS_ORIGINS`, `NEXT_PUBLIC_API_URL`. |
| Adversarial ASGI E2E Script | `verify_e2e_audit.py` (read-only harness) | **Reproduced 5 defects live** | Verified CC transfer net worth drop (`5000`->`3000`), `POST /investments` BOLA (`201`), `min_amount` filter ignored, `is_mock: False` on `/ai/chat`, and 80-char password `ValueError` crash. |

---

## Critical Findings

### CRIT-01 — Broken Liability & Transfer Accounting Semantics for `CREDIT_CARD` and `LOAN`
- **Severity:** Critical
- **Category:** Financial Accuracy & Double-Entry Accounting
- **File Path:** `backend/app/services/transaction_service.py`, `backend/app/services/expense_service.py`, `backend/app/services/import_service.py`, `backend/app/services/account_service.py`, `backend/app/services/dashboard_service.py`, `backend/app/services/analytics/net_worth_service.py`
- **Function / Class:** `TransactionService.create_transaction` (L91–97), `AccountService.get_net_worth_summary` (L23–29), `NetWorthAnalyticsService.get_current_breakdown` (L47–51)
- **What is wrong:** Net worth treats positive `current_balance` on `CREDIT_CARD` and `LOAN` accounts as liabilities (`net_worth = assets - liabilities`). However, `TransactionService`, `ExpenseService`, and `ImportService` unconditionally subtract `EXPENSE` from `current_balance` and add `INCOME` / incoming `TRANSFER` to `current_balance`.
- **Why it is a problem:** Paying a ₹1,000 credit card bill from a checking account decreases checking by ₹1,000 (`assets -1000`) and *increases* the credit card balance by ₹1,000 (`liabilities +1000`), causing a phantom ₹2,000 drop in net worth. Recording an expense on a credit card *reduces* its balance and artificially *increases* net worth.
- **How to reproduce:** Create `CHECKING` (₹10,000) and `CREDIT_CARD` (₹5,000). Net worth is `5000.00`. Execute `POST /api/v1/transactions` (`transfer`, `1000.00`, `CHECKING` -> `CREDIT_CARD`). `GET /api/v1/accounts/net-worth-summary` returns `3000.00` instead of `5000.00`. (Confirmed live via `verify_e2e_audit.py`.)
- **Recommended correction:** Adopt a consistent normal-balance convention: either invert debit/credit balance signs for liability accounts (`CREDIT_CARD`, `LOAN`) so expenses increase debt and payments decrease debt, or store liability balances as negative values and update net worth summation accordingly.
- **Test exists?** No.
- **Suggested regression test:** Test checking-to-credit-card transfer and credit-card expense, asserting net worth remains invariant on transfer and decreases on expense.

### CRIT-02 — Missing Row-Level Locking (`SELECT ... FOR UPDATE`) on Account Balance Updates
- **Severity:** Critical
- **Category:** Financial Accuracy & Concurrency
- **File Path:** `backend/app/services/transaction_service.py`, `backend/app/services/income_service.py`, `backend/app/services/expense_service.py`, `backend/app/services/import_service.py`, `backend/app/services/investment_service.py`
- **Function / Class:** `create_transaction` (L63–102), `update_transaction` (L104–179), `delete_transaction` (L181–201), `create_income`, `create_expense`, `execute_import`
- **What is wrong:** Services read `account.current_balance` into Python, compute `new_balance = current + delta`, and write it back without `SELECT ... FOR UPDATE` or atomic SQL `current_balance = current_balance + delta`.
- **Why it is a problem:** Concurrent requests (double-click, parallel API calls, or background import + manual entry) suffer lost updates, permanently desynchronizing `Account.current_balance` from the sum of `Transaction` rows.
- **How to reproduce:** Fire two concurrent `POST /api/v1/transactions` `EXPENSE` requests of ₹100 against an account with ₹1,000 balance; both read `1000.00` and write `900.00` instead of `800.00`.
- **Recommended correction:** Use `select(Account).where(...).with_for_update()` (ordering account IDs deterministically on transfers to prevent deadlocks) or atomic SQL relative updates.
- **Test exists?** No.
- **Suggested regression test:** Concurrent `asyncio.gather` balance update test against PostgreSQL.

### CRIT-03 — `PgVectorStore` Is Broken in PostgreSQL Runtime (Never Initialized, Invalid DSN, Unawaited Coroutine)
- **Severity:** Critical
- **Category:** AI, LangGraph & RAG
- **File Path:** `backend/app/ai/rag/vector_store.py`, `backend/app/ai/rag/semantic_retriever.py`, `backend/app/main.py`
- **Function / Class:** `PgVectorStore` (L78–180), `get_vector_store` (L186–200), `SemanticRetriever._ensure_populated` (L44–61), `SemanticRetriever.retrieve` (L63–74)
- **What is wrong:**
  1. `await pg_store.initialize()` is never called in `app/main.py` `lifespan` or anywhere else, leaving `_available = False` and `storage_type = "in_memory"`.
  2. `PgVectorStore.initialize` passes `settings.DATABASE_URL` (`postgresql+asyncpg://...`) directly to `asyncpg.connect()`, which rejects the `+asyncpg` scheme (`ValueError: invalid DSN`).
  3. `SemanticRetriever._ensure_populated` calls `async def add_documents(...)` synchronously without `await` (L60), dropping documents in PostgreSQL mode.
  4. `SemanticRetriever.retrieve` calls synchronous `similarity_search` (L70) and `count()` (L67), which only inspect `self._fallback` and never query PostgreSQL.
- **Why it is a problem:** Persistent pgvector RAG is completely non-functional in production even when PostgreSQL + pgvector is configured.
- **How to reproduce:** Instantiate `PgVectorStore` with `DATABASE_URL` (`postgresql+asyncpg://...`) and call `SemanticRetriever().query_rag(...)`.
- **Recommended correction:** Strip `+asyncpg` from DSN (or use SQLAlchemy async engine), initialize `PgVectorStore` in `app/main.py` `lifespan`, make `SemanticRetriever` methods `async`, and query `knowledge_vectors` via SQL/pgvector.
- **Test exists?** No (`test_phase4_rag.py` only tests `InMemoryVectorStore`).
- **Suggested regression test:** Integration test against PostgreSQL + pgvector verifying ingestion, restart persistence, and cosine retrieval.

### CRIT-04 — Production Dockerfiles Run Development Servers (`--reload` & `npm run dev`) as `root` Without Migrations
- **Severity:** Critical
- **Category:** Docker & Deployment
- **File Path:** `docker-compose.prod.yml`, `backend/Dockerfile`, `frontend/Dockerfile`
- **Function / Class:** `backend/Dockerfile` (L21), `frontend/Dockerfile` (L8–18), `docker-compose.prod.yml` (L20–23, L52–58)
- **What is wrong:**
  1. `docker-compose.prod.yml` builds the single-stage dev Dockerfiles: `backend/Dockerfile` runs `uvicorn ... --reload` and `frontend/Dockerfile` runs `npm install` + `npm run dev` (never running `next build`).
  2. Neither container switches to a non-root `USER` or defines a `HEALTHCHECK`.
  3. `alembic upgrade head` is never executed on startup, so fresh containers boot against an empty DB.
  4. `NEXT_PUBLIC_API_URL` is only passed at runtime in `docker-compose.prod.yml`, not `build.args`, so a real `next build` will bake `undefined` into the client bundle.
- **Why it is a problem:** Running dev servers (`--reload`, `next dev`) in production causes memory leaks, file-watcher overhead, single-worker bottlenecks, and unbuilt dev error overlays.
- **How to reproduce:** Inspect `backend/Dockerfile:21` and `frontend/Dockerfile:18`.
- **Recommended correction:** Create multi-stage `development` and `production` targets in both Dockerfiles, run `alembic upgrade head` via an entrypoint script, run non-root users, pass `NEXT_PUBLIC_API_URL` as `build.args` (or use `/api/v1` proxy), and add `HEALTHCHECK` directives.
- **Test exists?** No.
- **Suggested regression test:** CI build of `docker compose -f docker-compose.prod.yml build` and `/ready` healthcheck verification.

### CRIT-05 — Broken Object-Level Authorization (BOLA) on `account_id` and `category_id` Foreign Keys
- **Severity:** Critical
- **Category:** Security & Authorization
- **File Path:** `backend/app/services/investment_service.py`, `backend/app/services/recurring_service.py`, `backend/app/services/transaction_service.py`, `backend/app/services/income_service.py`, `backend/app/services/expense_service.py`, `backend/app/services/budget_service.py`
- **Function / Class:** `InvestmentService.create_investment` (L28–32) / `update_investment` (L34–39), `RecurringService.create_recurring` (L24–28) / `update_recurring` (L30–35), plus `category_id` handling across all 5 services.
- **What is wrong:** `InvestmentService` and `RecurringService` never validate that `account_id` belongs to `current_user.id`. Additionally, `TransactionService`, `IncomeService`, `ExpenseService`, `BudgetService`, and `RecurringService` never validate that `category_id` belongs to `current_user.id` or `is_system=True`.
- **Why it is a problem:** User B can attach investments/recurring rules to User A's `account_id` and leak User A's private custom `Category.name` via eager-loaded/joined responses.
- **How to reproduce:** As User B, call `POST /api/v1/investments` with User A's `account_id`; backend returns `201 Created`. (Confirmed live via `verify_e2e_audit.py`.)
- **Recommended correction:** Enforce `account.user_id == user_id` in `InvestmentService` and `RecurringService`, and add a shared `CategoryRepository` ownership check (`cat.user_id == user_id or cat.is_system`) across all services accepting `category_id`.
- **Test exists?** Partial (cross-user tests check `GET/DELETE /{id}`, not FK injection on `POST /investments` or `category_id`).
- **Suggested regression test:** Adversarial cross-user FK injection tests for `account_id` and `category_id` across all `POST`/`PATCH` endpoints.

---

## High-Priority Findings

### HIGH-01 — Unhandled `ValueError` (HTTP 500) on Passwords > 72 Bytes
- **Severity:** High
- **Category:** Security & Authentication
- **File Path:** `backend/app/schemas/user.py` (L10, L17), `backend/app/core/security.py` (`get_password_hash`, L69–74)
- **What is wrong:** `UserCreate.password` allows `max_length=128`, but `bcrypt >= 4.x` raises `ValueError: password cannot be longer than 72 bytes` on `bcrypt.hashpw(...)`.
- **Why it is a problem:** Any user submitting a 73–128 character password (e.g., generated by a password manager) triggers an unhandled 500 Internal Server Error.
- **How to reproduce:** `POST /api/v1/auth/register` with an 80-char password. (Confirmed live via `verify_e2e_audit.py`.)
- **Recommended correction:** Enforce `max_length=72` (and UTF-8 byte-length <= 72) in Pydantic schema, or pre-hash with SHA-256 before bcrypt.
- **Test exists?** No.

### HIGH-02 — Net Worth Double-Counting of `Investment` Positions vs `AccountType.INVESTMENT`
- **Severity:** High
- **Category:** Financial Accuracy
- **File Path:** `backend/app/services/analytics/net_worth_service.py` (`get_current_breakdown`, L45–61) vs `backend/app/services/account_service.py` (L20–30) & `dashboard_service.py` (L29–39)
- **What is wrong:** `NetWorthAnalyticsService` sums both `AccountType.INVESTMENT` `current_balance` AND `Investment.current_value` (even though every `Investment` belongs to an `account_id`), whereas `AccountService` and `DashboardService` only sum `Account.current_balance`.
- **Why it is a problem:** Users see conflicting net worth numbers between `/dashboard/overview` and `/analytics/net-worth`.
- **Recommended correction:** Define and enforce a single source of truth (either `Investment` values roll up into `AccountType.INVESTMENT` balance, or `AccountType.INVESTMENT` tracks cash only and excludes `Investment` holdings).
- **Test exists?** No.

### HIGH-03 — Process-Local In-Memory JWT Revocation & Rate Limiting
- **Severity:** High
- **Category:** Security & Scalability
- **File Path:** `backend/app/core/security.py` (`TokenBlacklist`, L11–51), `backend/app/core/rate_limit.py` (`InMemoryRateLimiter`, L9–73)
- **What is wrong:** Both token revocation and rate limiting live in process-local Python dicts. Furthermore, `logout()` (`app/api/routes/auth.py` L28–35) revokes the raw token string instead of `jti` with exact `exp` TTL, and `InMemoryRateLimiter._requests` never evicts stale keys from one-off IPs.
- **Why it is a problem:** Logged-out JWTs remain valid across restarts and across other Uvicorn/Gunicorn workers for up to 24 hours; rate limits multiply by worker count; `_requests` leaks memory.
- **Recommended correction:** Back both with Redis (using `jti` + TTL for revocation and sliding-window counters for rate limits) when running multi-worker/production.
- **Test exists?** Single-process unit tests only.

### HIGH-04 — Unbounded Upload Memory Read & XLSX Zip-Bomb DoS
- **Severity:** High
- **Category:** Security & Availability
- **File Path:** `backend/app/api/routes/imports.py` (`preview_file` L26, `execute_import` L47), `backend/app/services/import_service.py` (`_parse_tabular_file` L78–94)
- **What is wrong:** `await file.read()` buffers the entire upload in memory *before* checking `MAX_UPLOAD_SIZE_BYTES` (10 MB). For `.xlsx`, `list(ws.iter_rows(values_only=True))` materializes the entire decompressed worksheet in RAM, and `.xls` is listed in `ALLOWED_EXTENSIONS` despite `openpyxl` not supporting `.xls`.
- **Why it is a problem:** A single large upload or <10 MB `.xlsx` zip-bomb can OOM-crash the API container.
- **Recommended correction:** Stream-read in chunks aborting at `MAX_UPLOAD_SIZE_BYTES` (413), enforce row/column caps and uncompressed ZIP size checks on `.xlsx`, and remove `.xls` from `ALLOWED_EXTENSIONS`.
- **Test exists?** Partial (tests check >10 MB `BytesIO` in memory, not streaming/zip-bombs).

### HIGH-05 — AI Critic Node Does Not Deterministically Verify Grounding; `MASTER_SYSTEM_PROMPT` Dropped in Downstream Nodes
- **Severity:** High
- **Category:** AI, LangGraph & RAG
- **File Path:** `backend/app/ai/graph/nodes.py` (`analyst_node` L222–256, `critic_node` L269–316, `final_response_node` L336), `backend/app/ai/models/provider.py` (L73–75), `backend/app/ai/services/analyst_service.py` (L150–156)
- **What is wrong:**
  1. `DeterministicMockFinancialLLM` unconditionally returns `VERDICT: PASS` for Critic; `critic_node` defaults malformed verdicts to `PASS` and performs zero programmatic verification that response figures match `tool_outputs`.
  2. `analyst_node`, `critic_node`, and `final_response_node` ignore `state["messages"]` (dropping `MASTER_SYSTEM_PROMPT` and multi-turn history).
  3. Tool exceptions are caught into `tool_outputs[t_name] = {"error": str(exc)}` while still appending `t_name` to `tools_used`, causing `analyst_service.py` to display `"Data Source: Verified Cash Ledger"` even when tools failed.
  4. `ChatResponse` never populates `is_mock` or `provider` (verified live: `is_mock: False, provider: ''` while running mock LLM).
- **Recommended correction:** Pass `MASTER_SYSTEM_PROMPT` to all LLM nodes, add deterministic numeric grounding & output safety checks in `critic_node` (failing closed), exclude failed tools from `tools_used`, and populate `is_mock`/`provider` on `ChatResponse`.
- **Test exists?** Partial (`test_ai_grounding_and_hallucination.py` only tests mock Happy Path).

### HIGH-06 — Regex-Only Input Guardrails & Indirect Prompt Injection via Merchant/Description Data
- **Severity:** High
- **Category:** AI Security
- **File Path:** `backend/app/ai/safety/guardrails.py` (`inspect_query` L4–64), `backend/app/ai/graph/nodes.py` (L240–256)
- **What is wrong:** Safety relies on 14 static regexes on user input only; no output guardrail inspects `final_response`. User-supplied/CSV-imported `merchant_name` and `description` values are interpolated raw into `ANALYST_PROMPT` and `CRITIC_PROMPT` without `MASTER_SYSTEM_PROMPT` or untrusted-data delimiters.
- **Recommended correction:** Add output guardrails on `final_response`, wrap `tool_outputs` in untrusted-data delimiters, and retain `MASTER_SYSTEM_PROMPT` in `analyst_node`/`critic_node`.
- **Test exists?** Basic regex unit tests only.

### HIGH-07 — `MockEmbeddingProvider` Uses SHA-256 Hash Vectors (Non-Semantic RAG) & US-Centric Knowledge Base
- **Severity:** High
- **Category:** AI & RAG
- **File Path:** `backend/app/ai/rag/embeddings.py` (L43–55, L76–84), `backend/app/ai/rag/semantic_retriever.py` (L84–135), `backend/knowledge/*.md`
- **What is wrong:** Default `EMBEDDING_PROVIDER="mock"` embeds text by repeating raw SHA-256 bytes, destroying semantic/lexical similarity. `OpenAIEmbeddingProvider` silently falls back to `MockEmbeddingProvider` on failure, risking mixed vector spaces in `PgVectorStore`. All knowledge docs cite US agencies (SEC/CFPB/FDIC) rather than Indian regulators (SEBI/RBI/AMFI).
- **Recommended correction:** Replace SHA-256 mock vectors with deterministic n-gram/TF-IDF hashing, forbid mixing mock/OpenAI vectors in persistent storage, and add India-first financial literacy docs.

### HIGH-08 — `GET /api/v1/transactions` Drops `min_amount`, `max_amount`, `sort_by`, `sort_order`
- **Severity:** High
- **Category:** API & Integration
- **File Path:** `backend/app/api/routes/transactions.py` (`get_transactions` L21–49), `backend/app/schemas/transaction.py` (`TransactionFilterParams` L59–68), `backend/app/repositories/transaction_repo.py` (L67)
- **What is wrong:** The route accepts `min_amount`, `max_amount`, `sort_by`, and `sort_order` query params, then drops all four when instantiating `TransactionFilterParams`. Additionally, `TransactionRepository` uses unvalidated `getattr(Transaction, sort_by, ...)` which would 500 on non-column attributes if wired through directly.
- **How to reproduce:** `GET /api/v1/transactions?min_amount=40000` returns all 3 transactions including ₹1,000 and ₹15,000. (Confirmed live via `verify_e2e_audit.py`.)
- **Recommended correction:** Add the 4 fields to `TransactionFilterParams` with strict `Literal` allowlists for `sort_by` and `sort_order`, and forward them in `TransactionService`.

### HIGH-09 — JWT Stored in `localStorage`, Broken 401 Redirect, and Logout Never Revokes Server Token
- **Severity:** High
- **Category:** Frontend Security & Auth
- **File Path:** `frontend/src/lib/api.ts` (L53–64, L79–98), `frontend/src/app/dashboard/layout.tsx` (L254–259), `frontend/src/app/dashboard/settings/page.tsx` (L38–45)
- **What is wrong:** JWT is stored in `localStorage` under two keys (`token`, `finpilot_token`); `ApiClient.request` sets `window.location.href = '/login'` on 401 without returning early; `handleLogout` clears `localStorage` without calling `POST /api/v1/auth/logout`; there is no token refresh despite `README.md` claiming `"JWT + Auto Reauth"`.
- **Recommended correction:** Migrate to `HttpOnly; Secure; SameSite=Lax` cookies, call `/auth/logout` on sign-out, return early on 401 redirects, and implement refresh-token flow.

### HIGH-10 — Frontend API Contract Mismatches Causing HTTP 422s & Broken UI Controls
- **Severity:** High
- **Category:** Frontend & Integration
- **File Path:** `frontend/src/app/dashboard/budgets/page.tsx` (L275), `frontend/src/app/dashboard/investments/page.tsx` (L310), `frontend/src/types/index.ts` (L88–94, L512–527), `frontend/src/app/dashboard/transactions/page.tsx` (L72, L249, L323–336), `frontend/src/app/dashboard/page.tsx` (L30, L319), `frontend/src/app/dashboard/ai/page.tsx` (L185–201)
- **What is wrong:**
  1. Budgets modal sends `period="yearly"` while backend expects `"annual"` -> HTTP 422.
  2. Investments modal sends `asset_type="commodity"` (invalid in backend `AssetType`) -> HTTP 422.
  3. `ImportPreviewResponse` / `ImportExecuteResponse` types in `types/index.ts` do not match backend field names (`detected_columns`, `suggested_mapping`, `preview_rows`, etc.), forcing `any` casts in `import/page.tsx`.
  4. `TransactionsPage` has no pagination UI (only page 1 is reachable), displays `tx.transaction_type` in the Category column, and refetches the API whenever the modal account dropdown changes.
  5. `DashboardPage` `trajectoryPeriod` toggle (`1M`/`3M`/`6M`/`1Y`/`ALL`) updates local state without fetching/filtering chart data.
  6. `AIAnalystPage` overwrites transient `key_metrics`/`is_mock` metadata when starting a new thread because `loadHealthAndConversations()` runs concurrently and reloads messages from DB.
  7. No `/dashboard/recurring` page exists despite backend `/api/v1/recurring` endpoints.

---

## Medium-Priority Findings

### MED-01 — One-Way `Income`/`Expense` <-> `Transaction` Sync
- **File Path:** `backend/app/services/transaction_service.py` (L104–201)
- **What is wrong:** Editing or deleting an auto-synced `Transaction` via `/transactions/{id}` does not update or delete the source `Income`/`Expense` record, leaving orphaned/stale records in `/income` or `/expenses`.
- **Recommended correction:** Propagate updates/deletes back to linked `Income`/`Expense` rows (or block direct mutation of `Income:`/`Expense:` synced transactions).

### MED-02 — `InvestmentService.add_transaction` Fails to Update Cost Basis, Ignores Dividends/Splits, and Clamps Oversells
- **File Path:** `backend/app/services/investment_service.py` (L49–68)
- **What is wrong:** `BUY` does not update weighted `average_cost`; `SELL` silently clamps `quantity` to `0` instead of rejecting oversells; `DIVIDEND` and `SPLIT` are ignored.
- **Recommended correction:** Implement weighted-average cost recalculation on `BUY`, raise `ValidationException` on oversell, and handle `SPLIT` / `DIVIDEND`.

### MED-03 — Duplicate Same-Day Identical Transactions Dropped by `Transaction.generate_hash`
- **File Path:** `backend/app/db/models/transaction.py` (L46–51), `backend/app/services/import_service.py` (L258–276)
- **What is wrong:** `generate_hash` omits `transaction_type` and intra-file occurrence index, so two legitimate ₹50 coffee purchases on the same day in one CSV produce identical hashes and the second is silently skipped.
- **Recommended correction:** Include `transaction_type` and a per-batch occurrence counter in import deduplication hashing.

### MED-04 — Outdated FY 2024-25 / FY 2025-26 Section 87A Rules, `float` Drift, & Missing Calculator Disclaimers
- **File Path:** `backend/app/services/calculator_service.py` (L68, L125–126, L222–330), `backend/app/services/analytics/financial_health_service.py` (L125)
- **What is wrong:**
  1. New Regime Section 87A rebate is capped at `₹20,000` for `<= ₹7L` (actual FY 2024-25 New Regime rebate is up to `₹25,000` for `<= ₹7L`, and FY 2025-26 Union Budget 2025 changed slabs and raised the 87A threshold to `₹12L`). No surcharge (>₹50L) or marginal relief is modeled.
  2. `calculate_fire` and `calculate_loan_prepayment` convert `Decimal` to IEEE-754 `float` in compounding/amortization loops.
  3. `FinancialHealthService` truncates each weighted dimension score with `int(...)` before summing (`L125`).
  4. Calculator endpoints return `"recommended_regime"` and `"Recommended monthly SIP"` without non-advisory disclaimers.

### MED-05 — Alembic Migration vs. SQLAlchemy Model Drift
- **File Path:** `backend/alembic/versions/0001_initial_phase1_schema.py`, `backend/app/db/models/transaction.py`, `income.py`, `expense.py`, `account.py`, `user.py`, `recurring_transaction.py`, `category.py`
- **What is wrong:**
  1. `ck_transactions_positive_amount` is defined on `Transaction` model but missing from migrations `0001` and `0005`.
  2. `Income.account_id` / `Expense.account_id` use `ondelete='CASCADE'` in `0001`, `ondelete='SET NULL'` on the child models, and `cascade="all, delete-orphan"` on `Account`.
  3. `users.name` is `nullable=True` in `0001` vs `nullable=False` in `User`.
  4. `recurring_transactions.transaction_type` & `frequency` are `String(20)` in `0001` vs `length=50` in model.
  5. `ix_categories_user_type` is missing from `0001`.

### MED-06 — Missing Rate Limit on `POST /ai/conversations/{id}/messages` & Unused `rate_limit_general`
- **File Path:** `backend/app/api/routes/ai.py` (L199), `backend/app/core/rate_limit.py` (L25–30, L79)
- **What is wrong:** `send_message_to_conversation` lacks `Depends(rate_limit_ai)`, allowing unlimited AI calls on an existing thread. `rate_limit_general` is never attached to any router. `_get_client_identifier` uses the leftmost `X-Forwarded-For` IP instead of the rightmost non-trusted IP.

### MED-07 — Conditional JWT `iss`/`aud` Verification & Environment Check Drift (`"prod"` vs `"production"`)
- **File Path:** `backend/app/core/security.py` (`decode_access_token` L119–133), `backend/app/main.py` (L39–41, L54, L93)
- **What is wrong:** `decode_access_token` disables PyJWT's built-in `verify_iss`/`verify_aud` and only validates them *if* present in the payload. `main.py` checks `ENVIRONMENT == "production"` while `config.py` also accepts `"prod"`.

### MED-08 — Inconsistent DB `commit()` Boundaries & N+1 Queries
- **File Path:** `backend/app/services/transaction_service.py`, `import_service.py`, `budget_service.py`, `analytics/budget_analytics_service.py`, `api/routes/ai.py` (`list_conversations`)
- **What is wrong:** `TransactionService` and `ImportService` call `session.commit()` directly instead of `flush()` (breaking outer `get_db()` unit-of-work atomicity). `BudgetService`, `BudgetAnalyticsService`, `ImportService`, and `list_conversations` execute N+1 queries inside loops.

### MED-09 — Frontend Date/Timezone, Currency & Error-Handling Bugs
- **File Path:** `frontend/src/lib/utils.ts` (L8–33), `frontend/src/app/dashboard/*`
- **What is wrong:** `formatCurrency` returns hardcoded `'₹0.00'` on null/NaN ignoring `currency`; forms hardcode `currency: "INR"` and initialize dates with UTC `toISOString().split("T")[0]`; 9 pages use native `alert()`/`confirm()`; `import/page.tsx:161` passes string `icon="account"` to `<EmptyState>`.

### MED-10 — Zero Frontend Tests & SQLite-Only Backend Tests
- **File Path:** `frontend/package.json`, `backend/tests/conftest.py`
- **What is wrong:** Frontend has zero automated tests. Backend tests only run on in-memory SQLite, leaving PostgreSQL constraints, pgvector, Alembic migrations, and row-level locking completely untested.

---

## Low-Priority Improvements

- **LOW-01 — API Consistency (`PUT`/`PATCH`, `DELETE` 200 vs 204, Unbounded Lists):** Standardize partial updates on `PATCH`, `DELETE` response codes, and add pagination to `/income`, `/expenses`, `/accounts`, `/investments`, `/budgets`, `/goals`, and `/recurring`. (`backend/app/api/routes/*`)
- **LOW-02 — Security Headers & CORS:** Replace deprecated `X-XSS-Protection: 1; mode=block`, add `Content-Security-Policy` & `Permissions-Policy`, and replace `allow_methods=["*"]` / `allow_headers=["*"]` with explicit allowlists (`backend/app/main.py` L47–67).
- **LOW-03 — `CategoryRepository.get_by_name` `MultipleResultsFound` Risk:** Order by `user_id.desc()` and use `.scalars().first()` (`backend/app/repositories/category_repo.py` L18–24).
- **LOW-04 — Unauthenticated `/api/v1/ai/health` & Stale Rate Limit Config:** Require auth (or trim metadata) on `/ai/health`, and align `ai_settings.RATE_LIMIT_REQUESTS_PER_MINUTE` with `settings.RATE_LIMIT_AI_PER_MINUTE` (`backend/app/api/routes/ai.py` L67).
- **LOW-05 — Frontend Accessibility & Dead Shortcuts:** Link `<label htmlFor>` in `AuthPage.tsx`, add `role="dialog"` / focus trap in `Modal.tsx`, wire `⌘J` shortcut advertised in `layout.tsx:331`, and remove `any` types across pages.
- **LOW-06 — SEBI/DPDP Regulatory Posture:** `FINAL_RESPONSE_PROMPT` (`backend/app/ai/prompts/graph_prompts.py` L94) encourages `"actionable suggestion"`, which with live LLMs can cross into unregistered investment advice under SEBI (Investment Advisers) Regulations, 2013; disclaimers are not persisted in conversation history.

---

## Unverified Risks Requiring Further Investigation

1. **Live PostgreSQL 16 + pgvector Migration & Query Execution:** Docker daemon was stopped on the audit host, so `alembic upgrade head` against PostgreSQL 16 (especially `0001`–`0005` constraint alignment and `0004` `vector` extension creation) could not be executed live.
2. **Live OpenAI API Multi-Agent Execution:** No `OPENAI_API_KEY` was configured, so live LLM prompt-injection resilience, tool-calling argument accuracy, and token-cost/latency behavior under real GPT-4o-mini/GPT-4o responses remain unverified.
3. **Browser-Based Frontend E2E Flow:** Without a running Postgres + Playwright/Cypress suite, client-side hydration, chart rendering on mobile viewports, and multi-tab `localStorage` auth edge cases were inspected statically rather than clicked through in a headless browser.

---

## Production-Readiness Verdict: Interviewer / Real-User Rejection Reasons

**If FinPilot AI were presented to an experienced software engineering interviewer or deployed for real users today, here are the strongest reasons they would reject it:**

1. **"Your double-entry ledger breaks basic accounting on credit cards."** Transferring ₹1,000 from checking to pay a credit card bill drops net worth by ₹2,000 (`5000` -> `3000`), and concurrent transactions overwrite balances with no `SELECT ... FOR UPDATE`.
2. **"Your pgvector RAG doesn't actually work."** `PgVectorStore` is never initialized, crashes on `+asyncpg` DSNs, and its `async def add_documents` is called without `await`—while your tests pass only because they mock everything with in-memory SHA-256 hash vectors on SQLite.
3. **"Your 'production' Docker Compose ships `uvicorn --reload` and `npm run dev`."** Nobody can deploy `docker-compose.prod.yml` to production as-is without running dev servers as `root` against an unmigrated database.
4. **"You have BOLA and an unhandled 500 on registration."** User B can attach investments to User A's accounts (`POST /investments` returns `201`), `GET /transactions?min_amount=...` silently ignores its own query parameters, and an 80-character password crashes `POST /auth/register` with an unhandled `bcrypt` `ValueError` despite the schema allowing 128 characters.
5. **"Your frontend stores JWTs in `localStorage`, never calls `/logout` on the backend, and has zero tests."** Even though you built a backend token blacklist, the frontend never invokes it on logout, and two dropdowns (`yearly` budgets, `commodity` investments) send invalid enum values that 422 against the backend.
