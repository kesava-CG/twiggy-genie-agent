# Twiggy Genie

The commerce API, the Twiggy MCP server, Genie chat memory, the Gemini provider adapter, bounded Genie orchestration, safe ordering, and agent guardrails are in place.

## Requirements

- Windows
- Python 3.14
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

`scripts\load_dataset.py` reads `restaurants.json` and `dishes.json` from that folder. Keep the original ids. Leave `DATASET_DIR` empty to use `twiggy_genie_v1`, or set `DATASET_DIR` to another folder that contains the same files.

Load the catalogue. This applies migrations first. An existing M1 database is stamped rather than recreated, so the catalogue rows stay in place. `JWT_SECRET` must already be set in `.env`:

```powershell
python scripts\load_dataset.py
```

Running that command again keeps 120 restaurants and 3,000 dishes when the stored rows still match the dataset. The original ids are not changed. If a stored name, price, description or other catalogue field differs from the dataset, the loader stops and does not overwrite the row.

## Tests

```powershell
python -m pytest -q
```

Tests use `TEST_DATABASE_URL` from `.env`. That database name must end with `_test`, and it must not be the application database. The tests do not modify the files in `twiggy_genie_v1`.

## Configuration

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL URL for the application database. Replace `<local-db-password>` with the local container password |
| `TEST_DATABASE_URL` | PostgreSQL URL used only by tests. Replace `<local-db-password>` with the same local container password |
| `DATASET_DIR` | Optional path to the dataset folder. Empty means `twiggy_genie_v1` |
| `JWT_SECRET` | Required secret for signing bearer tokens. Load it from `.env`. At least 32 characters, and not a common weak value. Use a different value on a hosted server |
| `GEMINI_API_KEY` | Gemini API key for later Genie orchestration. Keep it only in `.env` |
| `GEMINI_MODEL` | Gemini model name. Default `gemini-4-hydrogen` |
| `GENIE_CONVERSATION_TTL_MINUTES` | Minutes before an idle Genie conversation expires. Default `30` |
| `GENIE_MAX_HISTORY_MESSAGES` | Maximum stored messages per conversation. Default `20` |
| `GENIE_IDEMPOTENCY_TTL_MINUTES` | Minutes before a chat idempotency record expires. Default `30` |
| `GENIE_MAX_IDEMPOTENCY_RECORDS` | Maximum stored chat idempotency records. Default `1000` |
| `GENIE_MCP_TIMEOUT_SECONDS` | Seconds before a Genie MCP client request times out. Default `10` |
| `GENIE_LLM_TIMEOUT_SECONDS` | Seconds before a Gemini request times out. Default `60` |
| `GENIE_LLM_MAX_CONTEXT_CHARS` | Maximum characters sent to Gemini from conversation history. Default `12000` |
| `GENIE_LLM_MAX_OUTPUT_CHARS` | Maximum accepted Gemini reply length. Default `4000` |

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

Conversation memory, idempotency records, TTL and history limits live in the API process. Restarting the application clears them. Running more than one worker process does not share this memory, so Genie chat currently requires a single process. Idle conversations expire after `GENIE_CONVERSATION_TTL_MINUTES`. Each conversation keeps at most `GENIE_MAX_HISTORY_MESSAGES` messages. Idempotency records expire after `GENIE_IDEMPOTENCY_TTL_MINUTES` and are capped by `GENIE_MAX_IDEMPOTENCY_RECORDS`.

Genie also has an internal asynchronous MCP client. It connects to the existing `/mcp` endpoint over Streamable HTTP and forwards the signed-in user's JWT. Each user gets a separate client, HTTP transport and session. The client does not accept `user_id`. Chat orchestration uses this client. Placement uses the stored confirmation id only after the user replies yes.

Genie also has an internal Gemini provider adapter. It reads `GEMINI_API_KEY` and `GEMINI_MODEL` on the backend, sends bounded conversation context, and returns validated text or tool-call proposals. Automatic function calling is disabled. Only the Python orchestrator may execute MCP tools. Live Gemini checks are optional and run only when a real API key is configured.
