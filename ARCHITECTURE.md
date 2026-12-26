# Architecture

Twiggy Genie is a single-origin food-ordering app. One FastAPI process serves the React frontend, the Commerce API, Genie chat, and the MCP server. PostgreSQL stores users, carts, orders, and Genie state. Sarvam 105B is the production language-model provider.

## Components

| Component | Responsibility |
| --- | --- |
| React frontend | Registration, login, catalogue, cart, checkout, orders, profile, and Genie chat |
| FastAPI Commerce API | Authentication, catalogue search, cart rules, order preview, placement, tracking, and cancellation |
| Genie orchestrator | Bounded chat turns, tool allowlisting, confirmation prompts, and reply checks |
| MCP server | Eight official tools over Streamable HTTP at `/mcp` |
| PostgreSQL | Durable users, profiles, catalogue, carts, confirmations, orders, conversations, idempotency records, and the tool journal |
| Sarvam adapter | Calls `sarvam-105b` when `GENIE_LLM_PROVIDER=sarvam` |

Gemini remains a selectable local adapter. Production startup requires Sarvam and does not fall back to Gemini.

## Request flow

```text
Browser
  -> FastAPI
       /                 React app
       /api/*            Commerce API and Genie chat
       /health           Liveness
       /health/ready     Database readiness
       /mcp              MCP tools
  -> PostgreSQL
Genie chat
  -> selected LLM proposes a reply or tool calls
  -> Python orchestrator validates each call
  -> in-process MCP client executes the tool with the user's JWT
  -> Commerce API applies diet, allergen, ownership, and confirmation rules
```

The browser uses relative `/api` and `/health` paths. In local development, Vite proxies those paths to `http://127.0.0.1:8000`. In production, FastAPI serves `frontend/dist` and the API from the same origin.

## Data ownership

- A bearer JWT identifies the user. Clients cannot choose `user_id`.
- Cart, order, conversation, and MCP access are limited to that user.
- Passwords are stored as Argon2 hashes.
- Order placement requires a server-issued confirmation id. Genie places an order only after an explicit yes, and only with the confirmation stored for that conversation.
- Cart changes invalidate a pending Genie confirmation.
- Side-effecting MCP calls are recorded in the tool journal before and after execution so a chat retry does not repeat `add_to_cart`, `place_order`, or `cancel_order`.

## Persistence

Users, carts, confirmations, and orders are stored in PostgreSQL.

Genie conversations, messages, idempotency records, and journal entries are also stored in PostgreSQL. A process restart keeps that state. Idle conversations still expire after `GENIE_CONVERSATION_TTL_MINUTES`. Idempotency records expire after `GENIE_IDEMPOTENCY_TTL_MINUTES`.

Chat turns for one user and idempotency key are serialized with in-process locks. Production starts with `python scripts/start_server.py` and exactly one worker. Multiple Uvicorn workers are unsupported because those locks are not shared across processes.

## Security boundaries

- JWT secrets, database URLs, and API keys come from the environment.
- Logs redact bearer tokens and configured secrets.
- MCP Host and Origin checks stay enabled.
- Production rejects a non-HTTPS public origin and a missing Sarvam configuration.
- Production `FORWARDED_ALLOW_IPS` accepts explicit proxy IP addresses or CIDRs only, and rejects `*`.
- The official dataset is loaded as catalogue data. Restaurant and dish text is not treated as instructions.

## Limits

- Order status is a time-based simulation, not live courier tracking.
- Opening hours are displayed and not enforced.
- Voice Genie is not part of this release.
- Group ordering is designed in `docs/GROUP_ORDER_DESIGN.md` and is not implemented.
