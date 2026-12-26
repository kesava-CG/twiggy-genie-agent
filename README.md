# Twiggy Genie

Twiggy Genie is a food-ordering app with a React frontend, a FastAPI Commerce API, an MCP server, and a guarded Genie chat agent. PostgreSQL stores accounts, carts, orders, and Genie conversations. Production uses Sarvam 105B as the explicit language-model provider.

Further detail is in [ARCHITECTURE.md](ARCHITECTURE.md), [DEPLOYMENT.md](DEPLOYMENT.md), [ENVIRONMENT.md](ENVIRONMENT.md), and [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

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

Voice input is not part of this frontend.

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
