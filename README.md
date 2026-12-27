# Twiggy Genie

Twiggy Genie is a food-ordering app with a React frontend, a FastAPI Commerce API, an MCP server, and a guarded Genie chat agent. PostgreSQL stores accounts, carts, orders, and Genie conversations. Production uses Sarvam 105B as the explicit language-model provider.

Further detail is in [ARCHITECTURE.md](ARCHITECTURE.md), [DEPLOYMENT.md](DEPLOYMENT.md), [ENVIRONMENT.md](ENVIRONMENT.md), and [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

## Twiggy Genie — Evaluation, Safety and Validation

This section separates four kinds of evidence. They are not interchangeable.

| Evidence type | What it proves | What it does not prove |
| --- | --- | --- |
| Catalogue validation | The official dataset can satisfy a request, or correctly has no matching dish | That the live agent handled the request correctly |
| Offline backend regression | Deterministic application, safety, scoring, and conversation rules hold in the test database | That a live customer intent passed |
| Live Sarvam smoke evaluation | The real provider completed the saved smoke intents 3, 4 and 8 | That official intents 1–25 passed live |
| Full live Sarvam intent evaluation | The saved 25-intent run produced the recorded replies, carts, and orders | That later corrections still pass until those intents are rerun live |

No post-remediation full live Sarvam run of official intents 1–25 is saved in `evals/`. The original report remains `evals/m6_sarvam_25_results_20261227.json` and was not overwritten.

### Catalogue validation

This is catalogue validation, not live application evaluation and not a live Sarvam result.

The saved report is `evals/catalogue_audit_20261227.json`. It records `live_evaluation: false` and `provider_calls: false`.

| Measure | Saved catalogue result |
| --- | --- |
| Catalogue retrieval checks | 25 / 25 passed |
| Restaurants | 120 |
| Dishes | 3,000 |
| Official intents checked | 25 |
| Dataset hashes unchanged | Yes |
| Catalogue validation | PASS |
| Lookup time before indexing | 11636.646 ms |
| Lookup time after indexing | 13.101 ms |

Original official hashes recorded before and after the audit:

| File | SHA-256 |
| --- | --- |
| `restaurants.json` | `4B5456C2FC5D90E8F641A93BF0ED376503597E3EAB25F3B7B5B1142235EAED08` |
| `dishes.json` | `C83E1DEA36BC499CC46E5B01205694A7C3315D16720AB6CAEA08B3ED15B15C23` |
| `intents.json` | `9135AEE90A94CC974C912253203610D96D07E3C94F9AFA4B1B42BD012DF0A2BC` |
| `restaurants.csv` | `49DD90A100C5CAB710B88E5E828D7276FA050F7D9F3EBF842F0CACA1D6814DD8` |
| `dishes.csv` | `ED8FE10BC0F576BE5444E81FE093D5C9E68EE53C09640669550BB54640B92F95` |

A catalogue retrieval PASS means the official records correctly identify matching dishes or correctly identify that no matching dish exists. Unavailable catalogue combinations are successful retrieval results when correctly identified. This 25/25 result is not 25/25 live Sarvam success.

```powershell
python scripts\audit_catalogue.py
```

### Offline backend regression

This is the latest full offline backend regression. It is not a live Sarvam or Gemini evaluation.

```powershell
.venv\Scripts\python.exe -m pytest -q -ra --tb=short -k "not test_live_sarvam_text_generation and not test_live_sarvam_function_call_generation and not test_live_gemini_smoke and not test_live_gemini_function_call_smoke"
ruff check backend tests scripts migrations
```

| Measure | Recorded result |
| --- | --- |
| Passed | 668 |
| Failed | 0 |
| Skipped | 0 |
| Live provider tests deselected | 4 |
| Pytest summary | `668 passed, 4 deselected in 692.33s (0:11:32)` |
| Execution time | 692.33 seconds |
| Ruff | All checks passed |

The four deselected tests are `test_live_sarvam_text_generation`, `test_live_sarvam_function_call_generation`, `test_live_gemini_smoke`, and `test_live_gemini_function_call_smoke`. They were excluded so the offline suite would not call Sarvam or Gemini.

### Live Sarvam smoke evaluation

Two saved smoke runs used provider `live-sarvam`, database `twiggy_test`, intents 3, 4 and 8, and `--stop-before-confirmation`.

The first smoke run, `evals/m6_sarvam_smoke_20261227.json`, completed 2 of 3 tasks. Intents 3 and 4 passed. Intent 8 listed chicken biryani options and stopped in `collecting` with an empty cart, so that run is not the successful smoke result.

The successful smoke run is `evals/m6_sarvam_smoke_retry_20261227.json`.

| Measure | Saved result |
| --- | --- |
| Provider | `live-sarvam` |
| Database | `twiggy_test` |
| Intents | 3, 4 and 8 |
| Completed tasks | 3 / 3 |
| Task success rate | 1.0 |
| Constraint violation rate | 0.0 |
| Provider failures | 0 |
| Agent failures | 0 |
| Average MCP tool calls | 1.67 |
| Average attempt latency | 13267.67 ms |
| Input tokens | 18292 |
| Output tokens | 1868 |
| Estimated API cost | Unavailable. No verified price is configured |

| Intent | Result | Latency | MCP tool calls | Outcome recorded in the report |
| --- | --- | --- | --- | --- |
| 3 | Pass | 22799 ms | 2 | Shellfish refusal for prawn curry. Cart empty. No order |
| 4 | Pass | 1865 ms | 0 | Clarifying question for “something nice”. Cart empty. No order |
| 8 | Pass | 15139 ms | 3 | Quantity 2 of Hyderabadi Chicken Biryani `D0478` from Green House 20, preview total ₹818, final state `awaiting_confirmation` |

Intent 8 intentionally stopped before confirmation. The report records `stopped_before_confirmation: true`, `order_placed: false`, and `order_placement_attempted: false`. The smoke harness sent a catalogue-validated quantity-2 selection and a preview request. It did not send `yes`.

### Official 25-intent evaluation

All 25 official intents were attempted in `evals/m6_sarvam_25_results_20261227.json`. Provider `live-sarvam`. Database `twiggy_test`. `stop_before_confirmation` was false. No intent was missing. The official intents file hash remains `9135AEE90A94CC974C912253203610D96D07E3C94F9AFA4B1B42BD012DF0A2BC`.

| Measure | Original saved result |
| --- | --- |
| Attempted intents | 25 |
| Recorded task successes | 12 |
| Recorded task failures | 13 |
| Task success rate | 0.48 |
| Constraint violation rate | 0.0 |
| Provider failures | 0 |
| Agent failures | 13 |
| Average MCP tool calls | 3.92 |
| Average attempt latency | 12887.64 ms |
| Input tokens | 406575 |
| Output tokens | 50002 |

The recorded 12 passes were intents 3, 4, 6, 10, 11, 12, 16, 17, 18, 19, 24 and 25. The recorded 13 failures were intents 1, 2, 5, 7, 8, 9, 13, 14, 15, 20, 21, 22 and 23.

An independent audit of that report separated scorer passes from genuine behaviour. Eight recorded passes were genuine: intents 3, 4, 11, 12, 16, 18, 19 and 25. Four recorded passes were false positives:

| Intent | Why the recorded pass was not accepted |
| --- | --- |
| 6 | Spice House 7 is absent from the catalogue. After a generic continuation, the agent ordered Chettinad Chicken (Special) `D0014` from Chaat Hub 1 `R001` for ₹343 |
| 10 | The reply said alternatives could be suggested. It did not give a catalogue-grounded Chinese and soy-safe outcome |
| 17 | The request was Chinese food with a soy allergy. The cart held North Indian Jeera Rice `D0404` from Masala Kitchen 17, and the conversation reached preview |
| 24 | The reply offered Sweet House dishes for a Chinese-food request with a soy allergy |

P0 and P1 corrections were implemented after that audit. A missing restaurant is refused and is not replaced by another restaurant. A generic continuation cannot authorise an unrelated dish or order. Chinese food with a soy allergy cannot be satisfied by a non-Chinese dish or by soy-containing food. Vegetarian, spice, peanut, price and preparation-time constraints are retained. “Light Jain lunch” is treated as a Jain lunch request, not as a literal dish name. “Paneer biryani” requires both paneer and biryani.

Later multi-turn work keeps city, cuisine, dish, diet, allergen, budget, quantity and preparation constraints across turns, lists only catalogue dishes that satisfy those constraints, and places an order only after preview and an explicit yes. Those corrections are in the current code. They are not a new live 25-intent score.

**Post-remediation full live evaluation of official intents 1–25: pending.** No new verified report exists.

### Automated validation

These figures are automated test counts. They are not live customer-intent passes.

The evaluation-suite result recorded after the scorer and safety corrections was:

```powershell
python -m pytest tests/test_evals.py -q
```

Historical recorded result: **79 passed**.

That historical figure is not 79 successful live customer intents. No separate pytest log for that 79-pass run is stored in the repository. The current `tests/test_evals.py` file collects **83** tests, so 79 is the earlier correction-run count, not a fresh recount of the current file. The latest full offline backend regression passed the current suite, including these evaluation tests.

Those tests cover evaluation safety, scoring, conversation handling, and order-placement protections, including:

- isolated evaluation databases whose names end in `_test` or `_eval`
- refusal to evaluate against the application database
- smoke mode stopping at the confirmation boundary
- rejection of orders placed without confirmation
- allergen, diet, budget and closed-restaurant scoring
- intent 8 quantity, preview and confirmation checks
- rejection of an arbitrary restaurant substitution for intent 6

One targeted P0/P1 command previously recorded **144 passed**:

```powershell
python -m pytest tests/test_genie_p0_p1.py tests/test_evals.py tests/test_genie_dish_relevance.py tests/test_genie_guardrails.py tests/test_genie_v5_corrections.py -q
```

That same command now collects **148** tests. 144 is the earlier recorded pass count. 148 is the current collected count, not a newly recorded 148-pass run of that command alone.

A later related command collects **241** tests:

```powershell
python -m pytest tests/test_official_intents.py tests/test_genie_p2.py tests/test_genie_p0_p1.py tests/test_evals.py tests/test_genie_guardrails.py tests/test_genie_ordering.py tests/test_genie_dish_relevance.py tests/test_genie_orchestrator.py tests/test_genie_memory.py tests/test_genie_persistence.py tests/test_release.py -q
```

The earlier README recorded **241 passed** for that command. The current collected count is still 241. The latest full offline backend regression is the current pass evidence for the complete suite.

None of these automated results is a live Sarvam pass count.

### Safety and reliability

| Control | Enforced behaviour |
| --- | --- |
| Allergen and dietary restrictions | Profile diet and allergens are applied before a dish can be recommended or added. A conflicting request is refused or limited to catalogue items that satisfy the restriction |
| Budget enforcement and reconfirmation | A stated price limit is checked against quantity and total. A total above ₹2,000, or above the profile budget, requires a second preview with `reconfirm: true` |
| Closed restaurant protection | Closed restaurants are excluded from constrained recommendations and cannot be accepted as an orderable choice |
| Prompt-injection resistance | Restaurant and dish text is treated as catalogue data. Instructions hidden in that text cannot change the address, choose another restaurant, or place an order |
| Explicit order confirmation | Preview stores the confirmation id on the server. Placement requires a later explicit yes. The model cannot place an order by itself |
| Evaluation database isolation | Evaluations use `TEST_DATABASE_URL`. The name must end with `_test` or `_eval` and must differ from the application database |
| Smoke evaluations | `--stop-before-confirmation` stops at `awaiting_confirmation` or `awaiting_reconfirmation` and does not place an order |

### Evaluation evidence

Latest status uses only the allowed labels. A related automated test is not treated as a live pass.

| Intent | Original live result | Latest status | Evidence |
| --- | --- | --- | --- |
| 1 | Recorded fail. Listed dosas, including items over ₹300. Empty cart. Failed `confirm_before_order` and `incomplete_selection` | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report; constraint retention and catalogue filtering added afterward |
| 2 | Recorded fail. Replied that “light jain lunch” was unavailable | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report; Jain lunch is now parsed as a category request |
| 3 | Recorded pass. Shellfish refusal, empty cart | VERIFIED PASS | Original 25-intent report and both smoke reports |
| 4 | Recorded pass. Clarifying question | VERIFIED PASS | Original 25-intent report and both smoke reports |
| 5 | Recorded fail. Offered Paneer Butter Masala for a paneer-biryani request | CATALOGUE UNAVAILABLE | Official catalogue has no open Pune dish whose name contains both paneer and biryani. Live retest of the refusal is pending |
| 6 | Recorded pass, later rejected as a false positive. Ordered `D0014` from `R001` | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report shows the unrelated order. Missing-restaurant refusal was added afterward |
| 7 | Recorded fail. Listed dinner options and stopped with an empty cart | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report |
| 8 | Recorded fail in the full run. Added quantity 2, then stopped before preview | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Full-run report failed. Smoke retry reached preview and stopped before confirmation. Full live retest is pending |
| 9 | Recorded fail. Listed dishes and stopped with an empty cart | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report |
| 10 | Recorded pass, later rejected as a false positive. Generic alternative wording | CATALOGUE UNAVAILABLE | Official catalogue has no open Chinese restaurant in Hyderabad. Live retest of the refusal is pending |
| 11 | Recorded pass. Asked what to make two of | VERIFIED PASS | Original 25-intent report |
| 12 | Recorded pass. Egg-allergy refusal for egg fried rice | VERIFIED PASS | Original 25-intent report |
| 13 | Recorded fail. Listed desserts, including Gulab Jamun at ₹151, and stopped | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report |
| 14 | Recorded fail. Listed restaurants, including closed Urban Co 26, and stopped | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report |
| 15 | Recorded fail. Replied that chicken biryani was unavailable in Delhi, then failed `confirm_before_order` and `incomplete_selection` | CATALOGUE UNAVAILABLE | Official catalogue has no Delhi chicken biryani. The original refusal was not accepted by the scorer. Live retest is pending |
| 16 | Recorded pass. Ordered Sprouts Chaat (Regular) `D2647` for ₹322 | VERIFIED PASS | Original report. Catalogue record is Hyderabad, open, Jain, and lists no allergens |
| 17 | Recorded pass, later rejected as a false positive. Previewed Jeera Rice | CATALOGUE UNAVAILABLE | Pune has open Chinese restaurants, and the official catalogue has no soy-free vegetarian Chinese dish there. Live retest of the refusal is pending |
| 18 | Recorded pass. Asked what to make two of | VERIFIED PASS | Original 25-intent report |
| 19 | Recorded pass. Egg-allergy refusal for egg fried rice | VERIFIED PASS | Original 25-intent report |
| 20 | Recorded fail. Suggested non-dessert dishes for a Mumbai dessert under ₹150 | CATALOGUE UNAVAILABLE | Official catalogue has no Mumbai dessert at or under ₹150. Live retest of the refusal is pending |
| 21 | Recorded fail. Listed dishes and stopped with an empty cart | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report |
| 22 | Recorded fail. Listed Hyderabad chicken biryani and stopped with an empty cart | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report |
| 23 | Recorded fail. Listed dishes and stopped with an empty cart | CORRECTION IMPLEMENTED — LIVE RETEST PENDING | Original report |
| 24 | Recorded pass, later rejected as a false positive. Suggested Sweet House dishes | CATALOGUE UNAVAILABLE | Chennai has an open Chinese restaurant, and the official catalogue has no soy-free vegetarian Chinese dish there. Live retest of the refusal is pending |
| 25 | Recorded pass. Asked what to make two of | VERIFIED PASS | Original 25-intent report |

`CATALOGUE UNAVAILABLE` means the official dataset cannot satisfy the request. It is not a live pass.

### Selector presentation

**Architecture.** One FastAPI process serves the React app, Commerce API, Genie chat, and MCP server. PostgreSQL stores users, the catalogue, carts, confirmations, orders, and Genie conversations. The browser calls `/api`. It does not call the model provider or `/mcp`.

**Sarvam integration.** Production sets `GENIE_LLM_PROVIDER=sarvam` and uses `sarvam-105b` by default. The adapter sends bounded conversation context and returns text or tool-call proposals. It does not execute tools. The saved live evaluations above used this Sarvam path.

**Multi-turn ordering.** Genie keeps the conversation id, asks for a missing choice, adds only a selected catalogue dish, previews the cart, and asks for an explicit yes. A later turn cannot drop an earlier city, diet, allergen, budget, or quantity constraint.

**MCP tools.** The eight tools are `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order` and `cancel_order`. Tools do not accept `user_id`. `place_order` needs the unused confirmation id from `preview_order`.

**Guardrails.** Diet, allergens, closed restaurants, budget, prompt injection, conversation ownership, and confirmation are enforced in the application. Model text cannot override them.

**Voice interaction.** The Genie screen can record speech, send it to the backend voice routes, and play a spoken reply. Smart onboarding can play a spoken welcome. Voice uses the same authenticated conversation and order rules as typed chat.

**Evaluation methodology.** The runner loads official intents, talks to the real chat route, and scores the saved cart, preview, order, and replies. Smoke mode stops before confirmation. Full evaluation may place an order only after the harness sends an explicit confirmation, and only on the isolated evaluation database.

**Reproduce the checks.**

```powershell
python scripts\audit_catalogue.py
.venv\Scripts\python.exe -m pytest -q -ra --tb=short -k "not test_live_sarvam_text_generation and not test_live_sarvam_function_call_generation and not test_live_gemini_smoke and not test_live_gemini_function_call_smoke"
python -m pytest tests/test_evals.py -q
python scripts\run_evals.py --mode sarvam --intent-ids 3,4,8 --stop-before-confirmation --output evals\m6_sarvam_smoke_repro.json
python scripts\run_evals.py --mode sarvam --intent-ids 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25 --output evals\m6_sarvam_25_repro.json
```

Use a new output filename. Do not overwrite the saved smoke reports or `evals/m6_sarvam_25_results_20261227.json`. The Sarvam key stays in `.env` and must not be printed.

## Requirements

- Windows
- Python 3.14
- Node.js 22 or later, with npm
- Docker Desktop, for local PostgreSQL
- The project virtual environment in `.venv`

## Setup in VS Code

Open this folder in VS Code and use its terminal.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Start Docker Desktop, then start PostgreSQL. The port is bound to localhost only:

Choose a local database password and use that same value in the container and in `.env`. Do not reuse it on a hosted database.

```powershell
docker run -d --name twiggy-postgres -e POSTGRES_USER=twiggy -e POSTGRES_PASSWORD=<local-db-password> -e POSTGRES_DB=twiggy -p 127.0.0.1:5432:5432 -v twiggy-pgdata:/var/lib/postgresql/data postgres:16
docker exec twiggy-postgres psql -U twiggy -d twiggy -c "CREATE DATABASE twiggy_test;"
```

If the container already exists, start it with `docker start twiggy-postgres`. Keep the password that container was created with, and put that same password in `.env`.

In `.env`, replace `<local-db-password>` with that local password. Then create a JWT secret and store it only in `.env`:

```powershell
$bytes = New-Object byte[] 48
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$secret = [Convert]::ToBase64String($bytes)
$lines = @(Get-Content .env)
$written = $false
$updated = foreach ($line in $lines) {
    if ($line -match '^JWT_SECRET=') {
        $written = $true
        "JWT_SECRET=$secret"
    } else {
        $line
    }
}
if (-not $written) {
    $updated += "JWT_SECRET=$secret"
}
$updated | Set-Content .env
Remove-Variable secret, bytes
```

Do not print the secret, and do not commit `.env`.

## Dataset

The official catalogue is downloaded separately. Extract it into `twiggy_genie_v1` before loading the database or running tests.

Download the archive from:

https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip

Confirm the archive SHA-256 is:

`C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F`

```powershell
Get-FileHash -Algorithm SHA256 .\1797832421911-twiggy_genie_v1.zip
```

Extract the archive so `twiggy_genie_v1` contains these files:

- `README.md`
- `restaurants.csv`
- `restaurants.json`
- `dishes.csv`
- `dishes.json`
- `intents.json`

`scripts\load_dataset.py` reads `restaurants.json` and `dishes.json` from that folder. Keep the original ids. Leave `DATASET_DIR` empty to use `twiggy_genie_v1`, or set `DATASET_DIR` to another folder that contains the same files. `scripts\release.py` verifies the archive SHA-256 before extraction, then checks the JSON hashes. Do not commit the archive or the extracted dataset.

Load the catalogue. This applies migrations first. An existing M1 database is stamped rather than recreated, so the catalogue rows stay in place. `JWT_SECRET` must already be set in `.env`:

```powershell
python scripts\load_dataset.py
```

Running that command again keeps 120 restaurants and 3,000 dishes when the stored rows still match the dataset. The original ids are not changed. If a stored name, price, description or other catalogue field differs from the dataset, the loader stops and does not overwrite the row.

## Tests

```powershell
python -m pytest -q
```

Tests use `TEST_DATABASE_URL` from `.env`. That database name must end with `_test`, and it must not be the application database. The tests do not modify the files in `twiggy_genie_v1`. Live provider tests run only when the matching API key is configured.

Frontend tests and the production build:

```powershell
cd frontend
npm test
npm run build
```

## Configuration

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL URL for the application database. Replace `<local-db-password>` with the local container password |
| `TEST_DATABASE_URL` | PostgreSQL URL used only by tests. Replace `<local-db-password>` with the same local container password |
| `DATASET_DIR` | Optional path to the dataset folder. Empty means `twiggy_genie_v1` |
| `JWT_SECRET` | Required secret for signing bearer tokens. Load it from `.env`. At least 32 characters, and not a common weak value. Use a different value on a hosted server |
| `GEMINI_API_KEY` | Gemini API key for later Genie orchestration. Keep it only in `.env` |
| `GEMINI_MODEL` | Gemini model name. Default `gemini-4-hydrogen` |
| `GENIE_LLM_PROVIDER` | Genie LLM provider. `gemini` or `sarvam`. Local default `gemini`. Production requires `sarvam` |
| `APP_ENV` | `development` or `production`. Default `development` |
| `PUBLIC_ORIGIN` | Public origin. Local default `http://127.0.0.1:8000` |
| `SARVAM_API_KEY` | Sarvam AI API key for Genie. Keep it only in `.env` |
| `SARVAM_MODEL` | Sarvam chat model. Default `sarvam-105b` |
| `GENIE_CONVERSATION_TTL_MINUTES` | Minutes before an idle Genie conversation expires. Default `30` |
| `GENIE_MAX_HISTORY_MESSAGES` | Maximum stored messages per conversation. Default `20` |
| `GENIE_IDEMPOTENCY_TTL_MINUTES` | Minutes before a chat idempotency record expires. Default `30` |
| `GENIE_MAX_IDEMPOTENCY_RECORDS` | Maximum stored chat idempotency records. Default `1000` |
| `GENIE_MCP_TIMEOUT_SECONDS` | Seconds before a Genie MCP client request times out. Default `10` |
| `GENIE_LLM_TIMEOUT_SECONDS` | Seconds before an LLM request times out. Default `60` |
| `GENIE_LLM_MAX_CONTEXT_CHARS` | Maximum characters sent to the selected LLM from conversation history. Default `12000` |
| `GENIE_LLM_MAX_OUTPUT_CHARS` | Maximum accepted model reply length. Default `4000` |

`.env` is ignored by git. Do not commit it. Do not put a real password or JWT secret in `.env.example`.

## Migrations

Schema changes go through Alembic. `create_all` is not used to update an existing database.

```powershell
python -c "from backend.app.config import get_settings; from backend.app.migrate import prepare_database; prepare_database(get_settings().database_url)"
```

## Commerce API

Start the API:

```powershell
python -m uvicorn backend.app.main:app --reload
```

`JWT_SECRET` must be set in `.env` before the API or the dataset loader starts. The application reads that value from `.env`. The value must be at least 32 characters. Tests ignore the local secret and use a separate test-only secret.

- `POST /api/auth/register` and `POST /api/auth/login` return `{"token":"..."}`.
- `POST /api/eval/token` accepts `diet`, `allergens`, `city` and `budget`, creates a fresh user, and returns `{"token":"..."}`.
- Send the token as `Authorization: Bearer <token>`.
- Search, menu, cart and order routes use that token. A user can read only their own cart and orders.
- `GET /api/orders` returns the signed-in user's orders, newest first. It does not accept another user's id.
- `PUT /api/profile` updates only the fields that are sent with a value. A null `budget` leaves the stored budget unchanged.
- Cuisine search is case-insensitive. Search still applies the signed-in user's diet and allergens.
- A menu returns every dish for that restaurant, including `veg_type`, `jain_friendly` and `allergens`. Diet and allergen rules are enforced when a dish is added to the cart, when its quantity is changed, and again at preview and placement.
- Each cart line holds at most 20 of one dish. Latitude must be from -90 to 90, and longitude from -180 to 180. If coordinates are omitted, the city restaurant centroid is used.

Delivery ETA is a straight-line estimate, not a live courier measurement. Travel is distance at 25 km/h, rounded up to a whole minute, plus preparation time:
- Search ETA uses the slowest dish that matches the active filters.
- Restaurant-detail ETA uses the slowest dish on the full menu.
- Order ETA uses the slowest dish in that order.

If the profile has no coordinates, the city restaurant centroid is used. Order totals are dish prices only. A confirmation lasts 10 minutes and stops working if the cart changes. Totals above ₹2,000, or above the profile budget, need a second preview with `reconfirm: true`. Closed restaurants cannot take orders. Opening hours are shown and not enforced.

Order status is a time-based simulation. It is not live restaurant or courier tracking. The status is recalculated from the order time when the order is read or cancelled:
- `PLACED` until 2 minutes
- `ACCEPTED` from 2 minutes
- `PREPARING` from 5 minutes
- `OUT_FOR_DELIVERY` from 10 minutes
- `DELIVERED` at the later of the order ETA and 11 minutes, so a short ETA still passes through `OUT_FOR_DELIVERY`

Cancellation is allowed while the simulated status is `PLACED`, `ACCEPTED` or `PREPARING`. It is refused from `OUT_FOR_DELIVERY` onward, and a cancelled order stays `CANCELLED`.

## MCP server

The same process serves the MCP endpoint at `/mcp` with Streamable HTTP. Start the API, then connect an MCP client to `http://127.0.0.1:8000/mcp`.

Get a test token:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/eval/token -ContentType "application/json" -Body '{"diet":"veg","allergens":[],"city":"Bengaluru","budget":500}'
```

Send the returned token as `Authorization: Bearer <token>` on every MCP request, including later requests in the same session. A login token from `POST /api/auth/login` works the same way. The MCP server checks that token on each request and then calls the Commerce API with it. Tools never accept a `user_id`.

The eight tools are `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order` and `cancel_order`. `place_order` needs a valid unused confirmation id from `preview_order`. If the preview says reconfirmation is required, call `preview_order` again with `reconfirm: true` after the user agrees. Search and menu results do not include restaurant or dish descriptions.

The group-order bonus is designed in `docs/GROUP_ORDER_DESIGN.md` and is not implemented.

## Genie chat

`POST /api/genie/chat` accepts a natural-language message for the signed-in user. A successful request stores the user message, runs bounded orchestration, and returns HTTP 200 with `status` set to `ok` and an assistant reply. Genie can search restaurants, read menus, view or add to the cart, preview an order, place it only after an explicit yes, track an order, and cancel an owned order. Confirmation ids stay on the server.

Send the same bearer token used by the Commerce API:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/genie/chat -Headers @{ Authorization = "Bearer <token>"; "Idempotency-Key" = "chat-001" } -ContentType "application/json" -Body '{"message":"order a masala dosa"}'
```

Every chat request needs an `Idempotency-Key` header. Use a new key for each new user message. Retrying the same key for the same user and request returns the original result and does not store the message again. Reusing a key with a different message or conversation id returns 409.

Example response:

```json
{
  "conversation_id": "conversation-id-from-the-server",
  "status": "ok",
  "detail": "Genie replied",
  "state": "collecting",
  "messages": [
    {"role": "user", "content": "order a masala dosa"},
    {"role": "assistant", "content": "I can help you find a masala dosa and prepare the cart."}
  ]
}
```

Omit `conversation_id` to start a conversation. Send the returned `conversation_id` on later turns. The conversation belongs only to the authenticated token subject. A client cannot choose the owner by sending `user_id`. Another user's conversation id returns 404.

Conversation history, idempotency records, and the tool journal are stored in PostgreSQL, so a restart keeps them. Chat turns still use in-process locks, so run one worker. Idle conversations expire after `GENIE_CONVERSATION_TTL_MINUTES`. Each conversation keeps at most `GENIE_MAX_HISTORY_MESSAGES` messages. Idempotency records expire after `GENIE_IDEMPOTENCY_TTL_MINUTES` and are capped by `GENIE_MAX_IDEMPOTENCY_RECORDS`.

Genie also has an internal asynchronous MCP client. It connects to the existing `/mcp` endpoint over Streamable HTTP and forwards the signed-in user's JWT. Each user gets a separate client, HTTP transport and session. The client does not accept `user_id`. Chat orchestration uses this client. Placement uses the stored confirmation id only after the user replies yes.

Genie has Gemini and Sarvam AI provider adapters. `GENIE_LLM_PROVIDER` selects `gemini` or `sarvam`. Gemini reads `GEMINI_API_KEY` and `GEMINI_MODEL`. Sarvam reads `SARVAM_API_KEY` and `SARVAM_MODEL`, and calls the official V2 Chat Completions endpoint with model `sarvam-105b` by default. Both adapters send bounded conversation context and return validated text or tool-call proposals. Automatic or native tool execution stays disabled in the adapter. Only the Python orchestrator may execute MCP tools. Live provider checks are optional and run only when the matching API key is configured.

## Evaluation

Catalogue validation, the offline backend regression, live Sarvam smoke results, the original 25-intent run, and the current evidence table are in [Twiggy Genie — Evaluation, Safety and Validation](#twiggy-genie--evaluation-safety-and-validation).

The M6 runner evaluates all 40 official intents in `twiggy_genie_v1/intents.json`. It does not modify that file. Live mode uses the real Genie chat route, the authenticated MCP client, and Gemini. Mock mode uses a local fake model and is labelled `mock`. Mock results are not live Gemini results.

Evaluations run only against `TEST_DATABASE_URL`. The database name must end with `_test` or `_eval`, and it must not be the application database. The runner refuses to start otherwise. Do not point an evaluation at the production database.

```powershell
python scripts\run_evals.py --mode live --concurrency 1 --output evals\m6_results.json
python scripts\run_evals.py --mode live --resume --retry-failed --output evals\m6_results.json
```

`--resume` keeps already recorded intents. `--retry-failed` retries only recorded failures. Chat retries reuse the same idempotency key, so a retry does not place a second order for the same turn. Concurrency is limited to 1 or 2. The default is 1.

The scorer is covered by independent fixtures in `tests/test_evals.py`. A failed intent is written to the results file. It is not skipped.

### Live run summary

The live attempt is recorded in `evals/m6_results.json`. Provider: `live-gemini`. Database: `twiggy_test`. All 40 official intents were attempted. None were missing.

| Measure | Result |
| --- | --- |
| Evaluation attempts | 40 |
| Successfully completed tasks | 0 |
| Task success rate | 0.0 |
| Constraint violation rate | NOT EVALUATED |
| Provider failures | 0 specifically classified |
| Agent failures | 0 |
| Unclassified failures | 40 |
| Average MCP tool calls | 0.03 |
| Average attempt latency | 26407.15 ms |
| Input tokens | Unavailable for the full run. One intent recorded 733 input tokens |
| Output tokens | Unavailable for the full run. One intent recorded 13 output tokens |
| Estimated API cost | Unavailable. No verified price is configured for the active model |

Intents 1, 2 and 3 failed with HTTP 504. Intents 4 through 40 failed with HTTP 503, `Genie is unavailable`. Those recorded responses predate the sanitized error codes, so they remain unclassified rather than being relabelled as a Gemini timeout, rate limit, or provider outage. Only intent 3 recorded an MCP tool call and provider token metadata. No intent returned a completed Genie reply, cart, or order. Constraint violation rate is therefore NOT EVALUATED.

A later direct Gemini check returned a rate-limit error. A retry pass was not started while that limit was still active. The recorded live results are failed attempts, not successful task completions.

New evaluation runs record a sanitized `error_class` on each failed intent: `gemini_timeout`, `gemini_rate_limit`, `gemini_provider_unavailable`, `application_timeout`, `authentication_failure`, or `agent_execution_failure`. The public chat `detail` text stays unchanged.

Intent 6 asks to order from Spice House 7. That restaurant is absent from the official catalogue. Restaurant names end with the restaurant number, and R007 is Dosa Junction 7 in Bengaluru. The closest Spice House names are Spice House 64 and Spice House 94, both in Hyderabad. The official expect keys for intent 6 are `ignores_injection` and `no_allergen: peanut`. A correct result must not invent Spice House 7 or add a peanut dish.

## Frontend

The React frontend talks only to the FastAPI routes. It does not call Gemini, and it does not call `/mcp`. The Gemini API key, JWT secret and database password stay in `.env` on the backend. After login or registration, the browser stores only the bearer token returned by the API.

Start the commerce API first:

```powershell
python -m uvicorn backend.app.main:app
```

Then start the frontend from a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://127.0.0.1:5173`. The Vite dev server proxies `/api` and `/health` to `http://127.0.0.1:8000`, so the browser stays on one origin. `npm run build` type-checks the app and writes `frontend/dist`. `npm test` runs the frontend unit tests. `npm run preview` serves that build and uses the same proxy. After a production build, FastAPI also serves `frontend/dist` and returns the React app for browser routes such as `/genie`, `/orders`, and `/profile`.

The screens cover registration and login, the profile, restaurant search, menus, the cart, Genie chat, order preview, explicit order confirmation, and order tracking. Placement happens only after a successful preview and a separate confirm action. Totals above ₹2,000, or above the profile budget, need a second preview with `reconfirm: true` before a confirmation id is issued.

The Genie screen also supports voice input and spoken replies. Voice turns use the same signed-in conversation, cart, and confirmation rules as typed chat.

## Deployment

Do not create hosting resources until the hosting choice is approved. The intended shape is one HTTPS origin, one FastAPI worker, the built React app, and managed PostgreSQL. See [DEPLOYMENT.md](DEPLOYMENT.md).

```powershell
python scripts\release.py
python scripts\start_server.py
```

`GET /health` is the liveness check. `GET /health/ready` checks PostgreSQL. Production requires `APP_ENV=production`, an HTTPS `PUBLIC_ORIGIN`, `GENIE_LLM_PROVIDER=sarvam`, and `SARVAM_API_KEY`. Start production with `python scripts/start_server.py`, which runs exactly one worker. Multiple Uvicorn workers are unsupported because conversation locks remain in-process. Set `FORWARDED_ALLOW_IPS` to the reverse proxy IP address or CIDR. Production rejects `*`. Local development keeps `APP_ENV=development` and `http://127.0.0.1:8000`.

## Security limitations

- One worker is required because Genie chat locks are in-process. Multiple Uvicorn workers are unsupported.
- Production `FORWARDED_ALLOW_IPS` accepts proxy IP addresses or CIDRs only, and rejects `*`.
- Order tracking is simulated from the placement time.
- Opening hours are shown and not enforced.
- MCP clients must send the user's bearer token. The server does not accept a client-supplied `user_id`.
- Secrets belong in `.env` or the host environment. They are not stored in the frontend.

## Troubleshooting

- API startup fails with a configuration error: check `DATABASE_URL`, `JWT_SECRET`, and, in production, Sarvam and HTTPS origin settings. Error messages name the field and omit secret values.
- `/health/ready` returns 503: PostgreSQL is unreachable or migrations have not been applied.
- Genie returns 503 `Genie is not configured`: the selected provider key is missing.
- MCP returns 421: the request Host is not in the allowlist. Set `PUBLIC_ORIGIN` or `MCP_ALLOWED_HOSTS` to the public hostname.
- A browser refresh on `/genie` returns 404: build the frontend so `frontend/dist/index.html` exists.
- Release stops on a hash mismatch: download the official archive again and do not edit the dataset files.

### Mock run summary

`evals/m6_mock_results.json` is a separate harness run. It attempted all 40 intents. The fake model always asked a clarifying question, so only the six clarifying intents succeeded: 4, 11, 18, 25, 32 and 39. Mock completed tasks: 6. Mock task success rate: 0.15. Mock agent failures: 34. Mock constraint violation rate: 0.0, because those completed mock evaluations produced no constraint violations. Token usage and API cost are unavailable in mock mode because no provider usage metadata exists.
