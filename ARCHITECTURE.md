# Architecture

Twiggy Genie is a single-origin food-ordering app. One FastAPI process serves the React frontend, the Commerce API, Genie chat, and the MCP server. PostgreSQL stores users, carts, orders, and Genie state. Sarvam 105B is the production language-model provider.

## Components

| Component | Responsibility |
| --- | --- |
| React frontend | Registration, login, Smart Onboarding, catalogue, cart, checkout, orders, profile, Genie chat, and browser voice recording and playback |
| FastAPI Commerce API | Authentication, catalogue search, cart rules, order preview, placement, tracking, and cancellation |
| Genie orchestrator | Bounded chat turns, tool allowlisting, confirmation prompts, and reply checks |
| MCP server | Eight official tools over Streamable HTTP at `/mcp` |
| PostgreSQL | Durable users, profiles, catalogue, carts, confirmations, orders, conversations, idempotency records, and the tool journal |
| Sarvam adapter | Calls `sarvam-105b` when `GENIE_LLM_PROVIDER=sarvam` |
| Sarvam speech adapter | Calls Saaras V4 speech-to-text and Bulbul V4 Flash text-to-speech. The browser never receives `SARVAM_API_KEY` |

Gemini remains a selectable local adapter. Production startup requires Sarvam and does not fall back to Gemini.

## System architecture

The browser talks only to the FastAPI application. FastAPI serves the React app, Smart Onboarding, and `/guest-welcome.wav`. Authenticated `/api` routes cover authentication, profile, commerce, Genie chat, and voice. Genie executes tools through an in-process MCP client. MCP tools call the Commerce API in-process. Sarvam credentials stay on the server.

```mermaid
flowchart TB
  subgraph Browser["React frontend"]
    UI["React frontend"]
    Onboarding["Smart Onboarding and guest welcome audio"]
  end

  subgraph FastAPI["FastAPI application"]
    Auth["Authentication and profile"]
    Commerce["Commerce API"]
    Voice["Voice API"]
    Orchestrator["Genie orchestrator"]
    McpClient["MCP client"]
    McpTools["Eight MCP tools"]
  end

  SarvamLLM["Sarvam LLM provider"]
  Saaras["Saaras V4 STT"]
  Bulbul["Bulbul V4 Flash TTS"]
  Postgres[("PostgreSQL")]

  FastAPI -->|"serves React app"| UI
  Onboarding -->|"GET /guest-welcome.wav"| FastAPI
  UI -->|"/api/auth and /api/profile"| Auth
  UI -->|"/api catalogue, cart, and orders"| Commerce
  UI -->|"POST /api/genie/chat"| Orchestrator
  UI -->|"/api/genie/voice/*"| Voice

  Auth --> Postgres
  Commerce --> Postgres
  Orchestrator --> SarvamLLM
  Orchestrator --> McpClient
  Orchestrator --> Postgres
  McpClient -->|"user JWT on in-process /mcp"| McpTools
  McpTools -->|"in-process Commerce API"| Commerce
  Voice --> Saaras
  Voice --> Bulbul
  Voice --> Postgres
```

## Request flow

```text
Browser
  -> FastAPI
       /                      React app and /guest-welcome.wav
       /api/*                 Commerce API, Genie chat, and voice routes
       /health                Liveness
       /health/ready          Database readiness
       /mcp                   MCP tools
  -> PostgreSQL
Genie chat
  -> selected LLM proposes a reply or tool calls
  -> Python orchestrator validates each call
  -> in-process MCP client executes the tool with the user's JWT
  -> Commerce API applies diet, allergen, ownership, and confirmation rules
Voice turn
  -> browser records a WAV clip
  -> POST /api/genie/voice/transcribe returns a Saaras transcript
  -> browser sends that transcript to POST /api/genie/chat
  -> POST /api/genie/voice/speak streams the owned assistant reply
```

The browser uses relative `/api` and `/health` paths. In local development, Vite proxies those paths to `http://127.0.0.1:8000`. In production, FastAPI serves `frontend/dist` and the API from the same origin.

## Voice request and response flow

Voice Genie supports English (`en-IN`) and Telugu (`te-IN`). Speech credentials stay on the server.

Smart Onboarding is the signed-out home page. The guest welcome plays `frontend/public/guest-welcome.wav` from `/guest-welcome.wav`. If autoplay is blocked, the page offers a manual Hear Genie welcome control. After sign-in, Genie can request a personalized English greeting from `POST /api/genie/voice/welcome/audio`, with `POST /api/genie/voice/welcome` as the WAV fallback.

A signed-in voice turn uses this sequence:

1. The Genie page records microphone audio in the browser and encodes a WAV clip.
2. `POST /api/genie/voice/transcribe` requires a bearer token and a multipart `file`. The server validates size and duration, then calls Sarvam Saaras V4. The response is the transcript and detected language metadata. This route does not call the Genie orchestrator, and it does not change cart, confirmation, or order state.
3. The browser sends the transcript to the existing authenticated `POST /api/genie/chat` route with `Idempotency-Key` and `language_code` of `en-IN` or `te-IN`. That route uses the same Genie orchestrator, conversation ownership, idempotency, confirmation, diet, allergen, and tool-journal safeguards as typed chat.
4. `POST /api/genie/voice/speak` requires a bearer token and an owned `conversation_id`. It speaks only the latest assistant message from that conversation with Sarvam Bulbul V4 Flash and returns `audio/mpeg`. English replies use speaker `sanchita_en_companion`. Telugu replies use speaker `kavitha_te_conversation`.
5. The browser plays the streamed reply. A speech failure after chat does not resubmit the chat turn.

```mermaid
sequenceDiagram
  actor User
  participant Browser as React frontend
  participant Voice as Voice API
  participant Saaras as Saaras V4 STT
  participant Chat as Genie chat
  participant Orch as Genie orchestrator
  participant LLM as Sarvam LLM provider
  participant MCP as MCP client and eight MCP tools
  participant Commerce as Commerce API
  participant DB as PostgreSQL
  participant Bulbul as Bulbul V4 Flash TTS

  User->>Browser: Record microphone WAV
  Browser->>Voice: POST /api/genie/voice/transcribe with bearer token
  Voice->>Saaras: Transcribe validated audio
  Saaras-->>Voice: Transcript and language metadata
  Voice-->>Browser: Authenticated transcription result
  Browser->>Chat: POST /api/genie/chat with transcript, bearer token, and Idempotency-Key
  Chat->>Orch: Owned conversation turn
  Orch->>LLM: Propose a reply or tool calls
  LLM-->>Orch: Text or tool-call proposals
  Orch->>MCP: Validated tool call with the user JWT
  MCP->>Commerce: In-process Commerce request
  Commerce->>DB: Read or write owned catalogue, cart, or order state
  DB-->>Commerce: Stored state
  Commerce-->>MCP: Tool result
  MCP-->>Orch: Tool result
  Orch->>DB: Store conversation, idempotency, and tool journal
  Orch-->>Chat: Assistant reply
  Chat-->>Browser: conversation_id and messages
  Browser->>Voice: POST /api/genie/voice/speak with owned conversation_id
  Voice->>DB: Read the latest owned assistant reply
  Voice->>Bulbul: Synthesize the reply
  Bulbul-->>Voice: audio/mpeg stream
  Voice-->>Browser: Spoken reply
  Browser->>User: Play reply audio
```

Authenticated voice routes are:

| Method | Path | Role |
| --- | --- | --- |
| POST | `/api/genie/voice/welcome` | Personalized English greeting text and WAV audio |
| POST | `/api/genie/voice/welcome/audio` | Streamed personalized English greeting |
| POST | `/api/genie/voice/transcribe` | Saaras transcript of an uploaded clip |
| POST | `/api/genie/voice/speak` | Bulbul audio for the latest owned assistant reply |

Speech configuration uses these environment-variable names: `SARVAM_API_KEY`, `SARVAM_STT_MODEL`, `SARVAM_TTS_MODEL`, `SARVAM_STT_MODE`, `SARVAM_STT_LANGUAGE`, `SARVAM_SPEECH_TIMEOUT_SECONDS`, `GENIE_VOICE_MAX_AUDIO_BYTES`, and `GENIE_VOICE_MAX_SECONDS`. The supported model values are `saaras:v4` and `bulbul:v4-flash`. Secret values belong only in `.env` or the host environment.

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
- Voice transcribe, speak, and welcome routes require a bearer token. Speak accepts only a conversation owned by that user.
- Production `FORWARDED_ALLOW_IPS` accepts explicit proxy IP addresses or CIDRs only, and rejects `*`.
- The official dataset is loaded as catalogue data. Restaurant and dish text is not treated as instructions.

## Limits

- Order status is a time-based simulation, not live courier tracking.
- Opening hours are displayed and not enforced.
- Group ordering is designed in `docs/GROUP_ORDER_DESIGN.md` and is not implemented.
- Voice clips are limited to `GENIE_VOICE_MAX_AUDIO_BYTES` and `GENIE_VOICE_MAX_SECONDS`.
- Live hosted voice deployment has not been verified in this repository.
