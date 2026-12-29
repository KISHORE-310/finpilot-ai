# FinPilot AI — Prioritized Remediation Roadmap

This roadmap sequences all findings from `docs/COMPREHENSIVE_AUDIT_REPORT.md` into five dependency-ordered phases. No source files should be modified until the audit findings and phase priorities are approved.

---

## Phase 1: Critical Security & Financial Correctness Issues

**Goal:** Eliminate data corruption, BOLA vulnerabilities, unhandled auth crashes, and broken accounting invariants.

| IDs Addressed | Exact Files to Modify | Required Changes |
| :--- | :--- | :--- |
| **CRIT-01** (Liability Accounting) | `backend/app/services/transaction_service.py`, `expense_service.py`, `import_service.py`, `account_service.py`, `dashboard_service.py`, `analytics/net_worth_service.py` | Standardize liability normal-balance rules for `CREDIT_CARD` and `LOAN` so `EXPENSE` increases debt owed and `INCOME`/incoming `TRANSFER` decreases debt owed (preserving net worth on bill-pay transfers). |
| **CRIT-02** (Balance Race Conditions) | `backend/app/services/transaction_service.py`, `income_service.py`, `expense_service.py`, `import_service.py`, `investment_service.py` | Lock target `Account` rows with `.with_for_update()` (sorted by `account.id` on transfers) or use atomic SQL relative updates (`Account.current_balance + delta`). |
| **CRIT-05** (BOLA on FKs) | `backend/app/services/investment_service.py`, `recurring_service.py`, `transaction_service.py`, `income_service.py`, `expense_service.py`, `budget_service.py`, `repositories/category_repo.py` | Verify `account.user_id == user_id` in `InvestmentService` and `RecurringService`. Add a shared `CategoryRepository` ownership check (`user_id == current_user.id or is_system`) across all 5 services. |
| **HIGH-01** (72-Byte Bcrypt Crash) | `backend/app/schemas/user.py`, `backend/app/core/security.py` | Restrict `UserCreate.password` / `UserUpdate.password` to `max_length=72` with a UTF-8 byte-length validator (or pre-hash with SHA-256 before bcrypt). |
| **HIGH-02** (Net Worth Double-Count) | `backend/app/services/analytics/net_worth_service.py` | Reconcile `AccountType.INVESTMENT` `current_balance` vs `Investment.current_value` so investment holdings are never counted twice. |
| **HIGH-04** (Upload OOM / Zip-Bomb) | `backend/app/api/routes/imports.py`, `backend/app/services/import_service.py` | Stream-read uploads in chunks aborting at `MAX_UPLOAD_SIZE_BYTES` (413), bound `.xlsx` uncompressed size and row/column iteration, and remove unsupported `.xls` from `ALLOWED_EXTENSIONS`. |

- **Dependencies:** Fix `CRIT-01` and `CRIT-02` together before running any ledger backfill or balance reconciliation.
- **Tests Needed:**
  - Checking -> Credit Card transfer net worth invariance test; Credit Card expense net worth test.
  - Concurrent balance update test (`asyncio.gather`).
  - Cross-user `account_id` and `category_id` BOLA tests for `/investments`, `/recurring`, `/transactions`, `/income`, `/expenses`, `/budgets`.
  - 73+ byte password validation test (expect 422, not 500) and >10 MB / zip-bomb import test.
- **Expected Outcome:** Zero BOLA vectors, atomic and mathematically sound double-entry ledger, and crash-free auth/import boundaries.

---

## Phase 2: Backend Architecture, Database Integrity & API Reliability

**Goal:** Align SQLAlchemy models with PostgreSQL migrations, fix dropped API filters, and harden session/rate-limit infrastructure.

| IDs Addressed | Exact Files to Modify | Required Changes |
| :--- | :--- | :--- |
| **HIGH-08** (Dropped Filters) | `backend/app/api/routes/transactions.py`, `schemas/transaction.py`, `services/transaction_service.py`, `repositories/transaction_repo.py` | Wire `min_amount`, `max_amount`, `sort_by` (strict `Literal` allowlist), and `sort_order` through `TransactionFilterParams` to `TransactionRepository`. |
| **MED-01, MED-02, MED-03** | `backend/app/services/transaction_service.py`, `investment_service.py`, `db/models/transaction.py`, `services/import_service.py` | Propagate or block direct edits on `Income`/`Expense`-synced transactions; update weighted `average_cost` on `BUY`, reject `SELL` oversells, handle `SPLIT`/`DIVIDEND`; include `transaction_type` + batch occurrence index in `generate_hash`. |
| **MED-04** (Tax & Precision) | `backend/app/services/calculator_service.py`, `services/analytics/financial_health_service.py`, `schemas/calculator.py` | Update FY 2024-25 / FY 2025-26 Section 87A & slab rules (or document exact scope), remove `float` casts in FIRE/loan loops, remove `int()` truncation in health score weighting, and add disclaimers to all calculator responses. |
| **MED-05** (Migration Drift) | `backend/alembic/versions/0006_*.py` (new migration), `app/db/models/account.py`, `income.py`, `expense.py` | Create Alembic migration adding `ck_transactions_positive_amount`, `ix_categories_user_type`, `users.name` NOT NULL, `recurring_transactions` column lengths (`50`), and aligning `Income`/`Expense` `ondelete` vs ORM cascade behavior. |
| **HIGH-03, MED-06, MED-07** | `backend/app/core/security.py`, `core/rate_limit.py`, `core/config.py`, `main.py`, `api/routes/ai.py`, `api/routes/auth.py` | Enforce `verify_iss=True`, `verify_aud=True`, and `type == "access"` unconditionally; unify `is_production` (`"prod"` / `"production"`); add `rate_limit_ai` to `POST /ai/conversations/{id}/messages`; attach `rate_limit_general`; extract rightmost non-trusted IP in `X-Forwarded-For`; add Redis backend option for blacklist & rate limiter. |
| **MED-08, LOW-01..03** | `backend/app/services/transaction_service.py`, `import_service.py`, `budget_service.py`, `analytics/budget_analytics_service.py`, `repositories/category_repo.py`, `api/routes/*` | Standardize services to `flush()` (let `get_db()` own `commit()`); eliminate N+1 queries in budgets, imports, and `list_conversations`; fix `CategoryRepository.get_by_name` ordering; tighten CORS methods/headers and CSP headers. |

- **Dependencies:** Alembic migration `0006` should be tested against a live PostgreSQL 16 container before merging.
- **Tests Needed:** Transaction filter/sort tests, investment cost-basis & oversell tests, duplicate same-day CSV import test, FY 2024-25/2025-26 tax boundary tests, `rate_limit_ai` test on `/ai/conversations/{id}/messages`, and `alembic upgrade head` smoke check on Postgres.
- **Expected Outcome:** Clean DB schema parity, working filters/sorting, accurate investment & tax math, and consistent unit-of-work transactions.

---

## Phase 3: AI, LangGraph & RAG Reliability

**Goal:** Make persistent pgvector RAG actually work end-to-end and enforce deterministic grounding, safety, and regulatory boundaries.

| IDs Addressed | Exact Files to Modify | Required Changes |
| :--- | :--- | :--- |
| **CRIT-03** (Broken PgVectorStore) | `backend/app/ai/rag/vector_store.py`, `rag/semantic_retriever.py`, `app/main.py` | Strip `+asyncpg` from DSN (or share SQLAlchemy async engine), call `await pg_store.initialize()` in `lifespan`, make `SemanticRetriever` ingestion/retrieval `async`, and query `knowledge_vectors` directly in PostgreSQL. |
| **HIGH-05** (LangGraph Grounding & Telemetry) | `backend/app/ai/graph/nodes.py`, `ai/services/analyst_service.py`, `ai/models/provider.py` | Pass `MASTER_SYSTEM_PROMPT` and recent history to `analyst_node`, `critic_node`, and `final_response_node`; add programmatic numeric grounding checks in `critic_node` (fail closed); separate failed tools from `tools_used`; set `is_mock` and `provider` on `ChatResponse`. |
| **HIGH-06** (AI Guardrails) | `backend/app/ai/safety/guardrails.py`, `ai/graph/nodes.py` | Wrap `tool_outputs` in untrusted-data delimiters; add post-generation output guardrail on `final_response` to block leaked instructions, trade-execution claims, or guaranteed-return phrasing. |
| **HIGH-07** (Embeddings & Corpus) | `backend/app/ai/rag/embeddings.py`, `backend/knowledge/*.md` | Replace SHA-256 mock vectors with deterministic n-gram feature hashing; prevent mixing mock and OpenAI vectors in persistent `PgVectorStore`; add India-first SEBI/RBI/Income Tax educational docs and fix LaTeX `\t` typo in `budgeting_fundamentals.md`. |
| **LOW-04, LOW-06** (Regulatory & Auth) | `backend/app/ai/prompts/graph_prompts.py`, `ai/schemas/chat.py`, `api/routes/ai.py` | Constrain `FINAL_RESPONSE_PROMPT` to observational/educational takeaways (no SEBI-regulated product advice); persist/surface disclaimers in conversation history; protect `/ai/health` and align rate-limit reporting. |

- **Dependencies:** `CRIT-03` depends on PostgreSQL + `pgvector` running in Phase 5/CI for integration verification.
- **Tests Needed:** `PgVectorStore` async ingestion + persistence + retrieval test on Postgres, `ChatResponse.is_mock` assertion test, failed-tool telemetry test, indirect prompt injection test via merchant name, and output guardrail test.
- **Expected Outcome:** Persistent pgvector retrieval works in production, AI responses are deterministically grounded and honest about mock/live status, and SEBI non-advisory boundaries are enforced.

---

## Phase 4: Frontend Correctness, UX & Performance

**Goal:** Fix all API contract mismatches, secure client auth handling, eliminate broken UI controls, and establish automated frontend testing.

| IDs Addressed | Exact Files to Modify | Required Changes |
| :--- | :--- | :--- |
| **HIGH-09** (Auth & Cookie Flow) | `frontend/src/lib/api.ts`, `components/AuthPage.tsx`, `app/dashboard/layout.tsx`, `app/dashboard/settings/page.tsx` (+ backend cookie auth support) | Migrate JWT storage from `localStorage` to `HttpOnly` cookies (or short-lived memory token + refresh cookie); call `POST /auth/logout` on sign-out; return early on 401 redirect; normalize `HeadersInit`. |
| **HIGH-10** (Contract Mismatches & Broken UI) | `frontend/src/app/dashboard/budgets/page.tsx`, `investments/page.tsx`, `transactions/page.tsx`, `income/page.tsx`, `expenses/page.tsx`, `page.tsx`, `ai/page.tsx`, `import/page.tsx`, `types/index.ts`, `app/dashboard/recurring/page.tsx` | Fix `"yearly"` -> `"annual"` and `"commodity"` -> valid `AssetType`; align `ImportPreviewResponse` / `ImportExecuteResponse` types; add pagination & real category display in `TransactionsPage`; remove modal state from `useCallback` deps; wire `trajectoryPeriod` in `DashboardPage`; add `/dashboard/recurring` page; fix `AIAnalystPage` new-thread metadata overwrite. |
| **MED-09, LOW-05** (Formatting, A11y, Tests) | `frontend/src/lib/utils.ts`, `components/ui/Modal.tsx`, `components/AuthPage.tsx`, `frontend/package.json`, `frontend/next.config.mjs` | Fix `formatCurrency` currency fallback and local-timezone date initialization; replace `alert()`/`confirm()` with `useToast()` & modal dialogs; fix `EmptyState` `icon="account"` string bug; add `htmlFor`, `role="dialog"`, focus trap, and `⌘J` shortcut; add Vitest + React Testing Library + Playwright smoke suite and enable real ESLint checks. |

- **Dependencies:** Backend cookie auth support (if moving off `localStorage`) and Phase 2 API contract stabilization.
- **Tests Needed:** Vitest unit tests for `formatCurrency`, `formatDate`, `ApiClient`, and form validation; Playwright E2E test covering login -> account -> income/expense -> transfer -> budget -> CSV import -> AI chat -> logout.
- **Expected Outcome:** Zero 422 mismatches, truthful UI controls, accessible dialogs, and automated frontend regression coverage.

---

## Phase 5: Deployment, Scalability, Observability & Documentation

**Goal:** Ship real production containers, automated migrations, Postgres-backed CI, and accurate documentation.

| IDs Addressed | Exact Files to Modify | Required Changes |
| :--- | :--- | :--- |
| **CRIT-04** (Prod Dockerfiles & Migrations) | `backend/Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml`, `docker-compose.prod.yml`, `.env.example` | Implement multi-stage `development` and `production` targets; run `alembic upgrade head` in backend entrypoint; remove `--reload` and `npm run dev` from prod; add non-root `USER` and `HEALTHCHECK`; pass `NEXT_PUBLIC_API_URL` in `build.args`; bind dev Postgres to `127.0.0.1:5432`; document `TRUSTED_PROXIES` for Docker networks. |
| **MED-10** (Postgres CI) | `.github/workflows/ci.yml` (or test config), `backend/tests/conftest.py` | Add a PostgreSQL 16 + `pgvector` service in CI to run Alembic migrations, locking tests, and `PgVectorStore` integration tests alongside fast SQLite unit tests. |
| Docs Alignment | `README.md`, `docs/architecture.md`, `docs/api.md` | Align documented features (e.g., token refresh, multi-stage Docker, persistent RAG, rate limits) strictly with verified implementation. |

- **Dependencies:** Phases 1–4 complete.
- **Tests Needed:** Full `docker compose -f docker-compose.prod.yml up --build` smoke test verifying Postgres `pgvector`, `alembic upgrade head`, `/health`, `/ready`, and frontend SSR/API connectivity.
- **Expected Outcome:** Fresh `docker compose up` boots a fully migrated, non-root, health-checked production stack with persistent pgvector RAG.
