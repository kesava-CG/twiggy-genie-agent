# Environment

Copy `.env.example` to `.env` for local development. A hosted server should receive the same names from the host environment. Never commit `.env`, and never put real secrets in documentation.

## Required

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL URL. Local example: `postgresql+psycopg://twiggy:<local-db-password>@localhost:5432/twiggy` |
| `JWT_SECRET` | At least 32 characters, and not a weak placeholder |

## Production

| Variable | Required value |
| --- | --- |
| `APP_ENV` | `production` |
| `PUBLIC_ORIGIN` | Public HTTPS origin, for example `https://<app-name>.onrender.com` |
| `GENIE_LLM_PROVIDER` | `sarvam` |
| `SARVAM_API_KEY` | Real Sarvam key, stored only in the host environment |
| `SARVAM_MODEL` | `sarvam-105b` |
| `FORWARDED_ALLOW_IPS` | Explicit reverse-proxy IP addresses or CIDRs allowed to set `X-Forwarded-Proto` and `X-Forwarded-For`. Production rejects `*` |

Production startup fails if the provider is missing, set to Gemini, or the Sarvam key is absent. There is no automatic Gemini fallback.

## Optional

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | `development` or `production` |
| `PUBLIC_ORIGIN` | `http://127.0.0.1:8000` | Public origin used for MCP issuer and resource URLs |
| `MCP_ALLOWED_HOSTS` | Derived from `PUBLIC_ORIGIN` | Comma-separated Host allowlist |
| `MCP_ISSUER_URL` | `PUBLIC_ORIGIN` | MCP issuer URL |
| `MCP_RESOURCE_SERVER_URL` | `PUBLIC_ORIGIN` plus `/mcp` | MCP resource URL |
| `TRUST_PROXY_HEADERS` | `false` | Trust `X-Forwarded-*` headers. Production enables this |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Addresses trusted to supply `X-Forwarded-Proto` and `X-Forwarded-For`. Production accepts IP addresses or CIDRs only and rejects `*`. Local development keeps this default |
| `TEST_DATABASE_URL` | unset | Dedicated test database whose name ends with `_test` |
| `DATASET_DIR` | `twiggy_genie_v1` | Folder containing the official dataset files |
| `DATASET_ARCHIVE` | `1797832421911-twiggy_genie_v1.zip` | Official dataset archive verified by `scripts/release.py` before extraction |
| `GENIE_LLM_PROVIDER` | `gemini` | Local selector. Production requires `sarvam` |
| `GEMINI_API_KEY` | unset | Local Gemini adapter key |
| `GEMINI_MODEL` | `gemini-4-hydrogen` | Local Gemini model |
| `SARVAM_API_KEY` | unset | Sarvam key |
| `SARVAM_MODEL` | `sarvam-105b` | Sarvam model |
| `SARVAM_STT_MODEL` | `saaras:v4` | Saaras speech-to-text model |
| `SARVAM_TTS_MODEL` | `bulbul:v4-flash` | Bulbul text-to-speech model |
| `SARVAM_STT_MODE` | `codemix` | Saaras output mode |
| `SARVAM_STT_LANGUAGE` | `unknown` | Saaras language, or `unknown` for detection |
| `SARVAM_SPEECH_TIMEOUT_SECONDS` | `30` | STT and TTS request timeout |
| `GENIE_VOICE_MAX_AUDIO_BYTES` | `2000000` | Maximum uploaded voice clip size |
| `GENIE_VOICE_MAX_SECONDS` | `25` | Maximum voice clip duration |
| `JWT_EXPIRE_MINUTES` | `1440` | Access-token lifetime |
| `CONFIRMATION_TTL_MINUTES` | `10` | Order confirmation lifetime |
| `GENIE_CONVERSATION_TTL_MINUTES` | `30` | Idle conversation lifetime |
| `GENIE_MAX_HISTORY_MESSAGES` | `20` | Stored messages per conversation |
| `GENIE_IDEMPOTENCY_TTL_MINUTES` | `30` | Chat idempotency lifetime |
| `GENIE_MAX_IDEMPOTENCY_RECORDS` | `1000` | Maximum stored chat results |
| `GENIE_MCP_TIMEOUT_SECONDS` | `10` | MCP client timeout |
| `GENIE_LLM_TIMEOUT_SECONDS` | `60` | Model request timeout |
| `GENIE_LLM_MAX_CONTEXT_CHARS` | `12000` | Conversation context limit |
| `GENIE_LLM_MAX_OUTPUT_CHARS` | `4000` | Model reply limit |
| `PORT` | `8000` | Listen port for `scripts/start_server.py` |
| `WEB_CONCURRENCY` | unset | Must be unset or `1`. The start command refuses any other value |
| `UVICORN_WORKERS` | unset | Must be unset or `1`. The start command refuses any other value |

## Local and hosted differences

Local development can keep `APP_ENV=development`, the localhost origin, and `GENIE_LLM_PROVIDER=gemini` or `sarvam`.

A hosted deployment must set `APP_ENV=production`, an HTTPS `PUBLIC_ORIGIN`, `GENIE_LLM_PROVIDER=sarvam`, and `SARVAM_API_KEY`. Use a hosted database URL and a JWT secret that is different from the local secret. Start the hosted process with `python scripts/start_server.py`. Multiple Uvicorn workers are unsupported because conversation locks remain in-process.
