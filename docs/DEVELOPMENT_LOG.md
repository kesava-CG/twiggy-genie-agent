# Development log

## M1 — Foundation

Status: implemented and tested. Waiting for review. M2 has not started.

### Completed work

- Initialized a local git repository. No commit was created, because git has no user name or email configured and a commit was not requested.
- Pinned every dependency in `requirements.txt` to the versions installed in `.venv`.
- Added settings loaded from environment variables.
- Created the PostgreSQL schema for users, profiles, restaurants, dishes, carts, confirmations and orders.
- Loaded the official dataset while keeping ids such as `R001` and `D0001`.

### Files created or modified

- `.gitignore`, `.env.example`, `requirements.txt`, `pytest.ini`, `ruff.toml`
- `backend/app/config.py`, `backend/app/db.py`
- `backend/app/models/tables.py`, `backend/app/models/__init__.py`
- `backend/app/schemas/dataset.py`
- `backend/app/services/dataset_loader.py`
- `scripts/load_dataset.py`
- `tests/conftest.py`, `tests/test_config.py`, `tests/test_schema.py`, `tests/test_dataset_loader.py`
- Package `__init__.py` files under `backend/` and `tests/`
- Local `.env` (ignored by git)

### Commands executed

- Started Docker Desktop and ran PostgreSQL 16 in a container named `twiggy-postgres`.
- Created databases `twiggy` and `twiggy_test`.
- `git init`
- `.venv\Scripts\python.exe -B -m pytest -q`
- `.venv\Scripts\ruff.exe check backend tests scripts`
- `.venv\Scripts\python.exe -B scripts\load_dataset.py` more than once, including a final check after the tests passed

### Test results

- `ruff check backend tests scripts`: all checks passed.
- `python -m pytest -q`: 8 passed.
- `python scripts\load_dataset.py` twice: both runs reported 120 restaurants and 3,000 dishes. PostgreSQL then showed `R001` and dish `D0001` belonging to `R001`.
- Every pin in `requirements.txt` matches the version installed in `.venv`.
- A later reload of the main `twiggy` database again reported 120 restaurants and 3,000 dishes, with `R001` and `D0001` unchanged.

### AI assistance

Cursor assisted with the M1 inspection, the file layout, the schema and loader code, the tests, and this log. The dataset files were not modified. Decisions that still need a human explanation: why restaurant and dish ids stay as strings, why spice level 0 is accepted, why descriptions are stored unchanged, and why one confirmation id can create only one order.

### Known issues

- Git user name and email are not configured, so nothing has been committed.
- The repository has not been published.
- Docker is required for the local PostgreSQL used by these tests. Production hosting is not configured.
- The dataset README says spice level is 1 to 5. The files contain 430 dishes with spice level 0, and the loader accepts 0.

### Remaining tasks

- M2 and later milestones, after M1 is approved.

## M1 hardening

Status: corrections implemented and tested. Waiting for review. M2 has not started. Group ordering was designed and not implemented.

### Completed work

- Recreated the local PostgreSQL container so port 5432 is published on `127.0.0.1` only. The existing data volume was remounted. Catalogue counts stayed 120 restaurants and 3,000 dishes.
- Added a test-database guard. Tests refuse to drop schema unless `TEST_DATABASE_URL` is a dedicated database whose name ends with `_test` and is not the application database.
- The dataset loader now compares stored catalogue fields with the source files on a repeated load. It raises an error and leaves the changed row in place.
- Added Alembic. The existing `twiggy` database was stamped at `0001_initial_schema` instead of being recreated.
- Wrote `docs/GROUP_ORDER_DESIGN.md`. No group-order tables were added.

### Files created or modified

- `README.md`, `.env.example`, `requirements.txt`, `alembic.ini`
- `backend/app/db.py`, `backend/app/db_safety.py`, `backend/app/migrate.py`
- `backend/app/services/dataset_loader.py`
- `scripts/load_dataset.py`
- `migrations/env.py`, `migrations/script.py.mako`, `migrations/versions/0001_initial_schema.py`
- `tests/conftest.py`, `tests/test_db_safety.py`, `tests/test_dataset_loader.py`, `tests/test_schema.py`
- `docs/GROUP_ORDER_DESIGN.md`, `docs/DEVELOPMENT_LOG.md`

### Commands executed

- `python -m pip install alembic==1.20.1`
- Stopped and removed container `twiggy-postgres` without deleting its volume, then started it again with `-p 127.0.0.1:5432:5432` and the same volume.
- `python scripts\load_dataset.py`, which stamped the existing schema and reloaded the catalogue.
- `ruff check backend tests scripts migrations`
- `python -m pytest -q`
- Checked `docker port`, `netstat`, catalogue counts, dataset hashes, and the test-database guard.

### Test results

- `ruff check backend tests scripts migrations`: all checks passed.
- `python -m pytest -q`: 18 passed in 17.11s.
- After the tests, `twiggy` still had 120 restaurants and 3,000 dishes. `R001` was still `Chaat Hub 1`. `D0001` was still `Mysore Masala Dosa` on `R001`.
- After the tests, `twiggy_test` had no tables.
- `docker port twiggy-postgres` reported `5432/tcp -> 127.0.0.1:5432`. `netstat` showed `127.0.0.1:5432` listening.
- The guard accepted `twiggy_test` and rejected `DATABASE_URL` when it was passed as the test URL.
- Dataset file hashes matched the original zip hashes recorded before this hardening.
- A final `python scripts\load_dataset.py` reported 120 restaurants and 3,000 dishes.

### AI assistance

Cursor assisted with the hardening changes, the migration baseline, the tests, the group-order design, and this log. The dataset files were not modified. The group-order design is a proposal for review.

### Known issues

- Git user name and email are still not configured, so nothing has been committed.
- The local Docker password is still documented for local setup. It must not be reused on a hosted database.
- Transitive packages other than the direct pins are still not locked in `requirements.txt`.
- Alembic downgrade of the baseline revision would drop the catalogue tables. It was not run.
- Cart and order ownership across users is still an application rule for a later milestone. The schema stores `user_id` but does not compare cart, confirmation and order owners.
- Group ordering is not implemented.

### Remaining tasks

- Review of the M1 hardening and the group-order design.
- M2 and later milestones, after approval.

## M2 — Commerce API

Status: implemented and tested. Waiting for review. M3 has not started. Group ordering was not implemented.

### Completed work

- Added registration, login, profile read and update, and `POST /api/eval/token`.
- Passwords are hashed with Argon2. Bearer tokens use HS256 and name one user.
- Added restaurant search, restaurant detail and menus. Dataset ids such as `R001` and `D0001` are unchanged. Restaurant descriptions are not returned.
- Added personal cart operations. A cart belongs to one user and one restaurant.
- Diet, allergens, closed restaurants, the ₹2,000 re-ask and the profile-budget re-ask are enforced in code.
- Added preview, confirmation, transactional placement, tracking, cancellation and a time-based status simulator.
- Delivery ETA is the slowest dish prep time plus straight-line travel at 25 km/h.
- Orders and carts are loaded by id and signed-in user together. Another user receives not found.

### Files created or modified

- `backend/app/config.py`, `backend/app/security.py`, `backend/app/errors.py`, `backend/app/deps.py`, `backend/app/main.py`
- `backend/app/api/routes.py`, `backend/app/schemas/commerce.py`
- `backend/app/services/auth.py`, `catalogue.py`, `cart.py`, `orders.py`, `guardrails.py`, `eta.py`, `location.py`
- `tests/conftest.py`, `tests/test_config.py`, `tests/test_commerce.py`, `tests/test_eta.py`
- `README.md`, `.env.example`, `ruff.toml`, `docs/DEVELOPMENT_LOG.md`

### Commands executed

- `ruff check backend tests scripts migrations`
- `python -m pytest -q`
- Checked catalogue counts, Alembic revision, dataset hashes, Postgres port binding, and test-database cleanup.

### Test results

- `ruff check backend tests scripts migrations`: all checks passed.
- `python -m pytest -q`: 31 passed in 28.27s.
- The suite covers registration, login, profiles, eval tokens, search, menu ids, diet, allergens, Jain rules, closed restaurants, single-restaurant carts, budget reconfirmation, confirmation expiry, cart changes after preview, concurrent placement of one confirmation, ownership isolation, status progression and cancellation.
- After the tests, the application database still had 120 restaurants and 3,000 dishes, and Alembic remained at `0001_initial_schema`.
- `twiggy_test` had no tables after the suite.
- Dataset hashes were unchanged.
- Postgres remained bound to `127.0.0.1:5432`.

### AI assistance

Cursor assisted with the commerce API, the tests, and this log. The dataset files and the approved group-order design were not changed.

### Known issues

- `JWT_SECRET` is required and is not set in the local `.env`. The API will not start until a local secret is added. Tests use a test-only secret.
- Git user name and email are still not configured, so nothing has been committed.
- Status timing is an implementation assumption written in the README.
- Group ordering remains unimplemented.
- MCP, Genie and the React app are not started.

### Remaining tasks

- Review of M2.
- Set a local `JWT_SECRET` before running the API.
- M3 and later milestones, after approval.

## M2 remediation

Status: audit defects corrected. Waiting for review. M3 has not started. Group ordering was not implemented.

### Corrected defects

- Bearer tokens must contain `sub` and `exp`. Missing, expired, tampered and non-HS256 tokens are rejected.
- `JWT_SECRET` must be present, at least 32 characters, and not a weak value. Tests use a separate test-only secret.
- Concurrent first-cart creation uses PostgreSQL `ON CONFLICT DO NOTHING` and keeps one cart per user.
- Concurrent duplicate registration returns HTTP 409.
- A cart line cannot exceed quantity 20. Quantity updates recheck diet, allergens and restaurant availability.
- Latitude and longitude are range-checked. Missing coordinates still use the city centroid.
- Cuisine search is case-insensitive. Menus still return the full restaurant catalogue.
- The README now matches the simulated status thresholds and states that status is not live delivery tracking.
- Configuration errors and logs omit database URLs and secret values.

### Commands executed

- `ruff check backend tests scripts migrations`
- `python -m pytest -q`
- Live HTTP concurrency checks against the dedicated test database.

### Test results

- Ruff: all checks passed.
- Pytest: 46 passed.
- Live concurrent registration returned 200 and 409. Live concurrent first-cart requests both returned 200 with quantity 2.
- After the checks, the application database still had 120 restaurants and 3,000 dishes. Dataset hashes were unchanged. Postgres remained bound to `127.0.0.1:5432`.

### Remaining tasks

- Review of the M2 remediation.
- Set a local `JWT_SECRET` of at least 32 characters before running the API.
- M3 and later milestones, after approval.

## M3 — MCP server

Status: implemented and tested. Waiting for review. M4 has not started. Group ordering was not implemented.

### Completed work

- Mounted an authenticated Streamable HTTP MCP endpoint at `/mcp` in the same FastAPI process as the Commerce API.
- Reused the existing JWT. Every MCP request, including a request on an established session, is checked again. The Commerce API remains the authority for users, carts, confirmations and orders.
- Added exactly eight tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order` and `cancel_order`.
- Tools call the Commerce API in-process and do not copy commerce rules. Search and menu results omit descriptions. Tools do not accept `user_id`.
- `place_order` requires a confirmation id from `preview_order`. A total above the profile budget or ₹2,000 needs `preview_order` with `reconfirm: true`.

### Files created or modified

- `backend/app/main.py`
- `backend/app/mcp_server/__init__.py`, `backend/app/mcp_server/auth.py`, `backend/app/mcp_server/commerce.py`, `backend/app/mcp_server/server.py`
- `tests/test_mcp.py`
- `README.md`, `docs/DEVELOPMENT_LOG.md`

### Commands executed

- `ruff check backend tests scripts migrations`
- `python -m pytest -q`

### Test results

- Ruff: all checks passed.
- Pytest: 67 passed. The 48 M2 tests still passed, and 19 MCP tests covered the eight tools, auth, session isolation, confirmation rules and the official Streamable HTTP client.
- After the suite, the application database still had 120 restaurants and 3,000 dishes, with 0 users and 0 orders. Alembic remained at `0001_initial_schema`.
- `twiggy_test` had no tables after the suite.
- Dataset hashes were unchanged. `.env` remained ignored.

### AI assistance

Cursor assisted with the MCP server, the tests, and this log. The dataset files were not modified.

### Known issues

- Git user name and email are still not configured, so nothing has been committed.
- A later public deployment must allow the public Host header. Local MCP accepts `127.0.0.1` and `localhost`.
- Quantity changes and cart-item removal remain Commerce API routes. They are not MCP tools.

### Remaining tasks

- Review of M3.
- M4 and later milestones, after approval.

## M1–M3 formal acceptance

Status: M1, M2 and M3 are formally accepted. M4 has not started. Group ordering was not implemented.

The earlier milestone sections above are historical records. Their original “waiting for review” lines are unchanged.

### Acceptance

- M1 Foundation, including the later M1 hardening, is formally accepted.
- M2 Commerce API, including the later M2 remediation, is formally accepted.
- M3 MCP server is formally accepted after the independent acceptance audit.

### Publication security cleanup

- Removed the live local PostgreSQL password from publishable source.
- Replaced hardcoded test database credentials with the artificial placeholder `test-only-db-password`.
- Removed that live password from the weak JWT secret list and kept weak-secret rejection in place.
- Expanded `.gitignore` to exclude `.env`, `.env.*`, credential files and private keys, while keeping `.env.example` publishable.
- Left the local `.env` database credentials and `JWT_SECRET` unchanged.

### Remaining tasks

- GitHub publication, after approval.
- M4 and later milestones, after approval.
