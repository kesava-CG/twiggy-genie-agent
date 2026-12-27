# M8 requirement matrix

The official hackathon brief is not stored in this repository. The source used here is the brief text supplied for this project and preserved in `C:\Users\cgkes\AppData\Local\Temp\twiggy_official_brief.txt`. The dataset contract is `twiggy_genie_v1/README.md`. Project operating requirements are in `README.md`.

Streaming replies and a visible tool-call trace appear in two places. They are not listed under the brief heading **Core requirements / Mandatory**. They are listed under **Architecture expected** and again under **Good to have / G1**. This matrix records both citations and does not treat either feature as silently complete.

Milestones below use the implemented project sequence: M1 foundation, M2 commerce, M3 MCP, M4 Genie, M5 guardrails, M6 evals, M7 React and Sarvam, M8 integration testing, M9 deployment and documentation.

## Required contract

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| `POST /api/eval/token` with diet, allergens, city and budget creates a fresh user and returns `{"token":"..."}` usable as the MCP bearer token. | Official brief, Required contract | Implemented | `tests/test_commerce.py::test_eval_token_creates_a_fresh_user`; MCP tests obtain tokens from this route | None for M8 |
| Public GitHub repo created after the brief unlocks | Official brief, Required contract | Repository exists; publication is outside this M8 step | Not an automated product test | M9 if a fresh publication check is required |
| Eight MCP tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` | Official brief, Required contract | Implemented | `tests/test_mcp.py::test_mcp_lists_exactly_the_eight_official_tools` and the per-tool MCP tests | M8 journey coverage added in `tests/test_m8_integration.py` |
| MCP endpoint at `/mcp` with a bearer token per user; README explains how to get a test token | Official brief, Required contract | Implemented | `tests/test_mcp.py::test_mcp_rejects_missing_invalid_and_expired_tokens`; README MCP section | None for M8 |
| Dataset ids stay unchanged; tests use ids such as R001 and D0001 | Dataset README, Notes | Implemented | `tests/test_dataset_loader.py`; hash check in M8 validation | None for M8 |

## Mandatory functional requirements

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| M1: sign up and log in; profile with address, diet, allergens and default budget; every cart and order belongs to one user | Official brief, Core requirements, M1 | Implemented | `tests/test_commerce.py::test_register_login_and_profile`; ownership tests in commerce, MCP and Genie suites | M8 session journey in `tests/test_m8_integration.py` |
| M2: search filters for cuisine, veg, price, rating and delivery ETA; menus; carts; order lifecycle PLACED through DELIVERED; closed restaurants cannot take orders | Official brief, Core requirements, M2 | Implemented. ETA uses straight-line distance, documented in README | `tests/test_commerce.py::test_search_menu_and_eta`; `test_cart_rules_for_diet_allergens_and_closed_restaurants`; `test_tracking_status_and_cancellation` | M8 catalogue and cart journeys |
| M3: eight tools with typed schemas, per-user auth, usable from a real MCP client; `place_order` never succeeds without a valid unexpired confirmation id | Official brief, Core requirements, M3 | Implemented | `tests/test_mcp.py` tool, schema, auth and confirmation tests | M8 Genie-to-MCP journey |
| M4: natural-language ordering on the same tools; multi-turn edits; one clarifying question when ambiguous; cart preview and wait for yes | Official brief, Core requirements, M4 | Preview and explicit yes are implemented. Clarifying-question state exists when a reply ends with `?`. Multi-turn cart edits depend on model tool proposals. | `tests/test_genie_ordering.py`; eval clarifying fixtures in `tests/test_evals.py` | Deterministic multi-turn and clarifying-question journeys are still thin. M8 can add scripted journeys; live model quality remains M6/M9 evidence |
| M5: code guardrails for allergens, diet, totals above ₹2,000, and instructions hidden in restaurant data | Official brief, Core requirements, M5 | Implemented in Commerce and Genie | `tests/test_genie_guardrails.py`; `tests/test_commerce.py::test_preview_requires_reconfirmation_above_budget_and_2000` | M8 guardrail journey |
| M6: script runs at least 25 sample intents and reports task success, constraint violations, average tool calls, latency and cost; results in the README | Official brief, Core requirements, M6 | Runner exists and attempted all 40 intents. Recorded live results are failed provider attempts, not successful completions | `tests/test_evals.py`; README evaluation section | Honest live eval rerun is outside this M8 integration step |

## Backend and MCP requirements

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| Commerce API seeded from the official dataset | Official brief, Architecture expected | Implemented | Dataset loader tests | None for M8 |
| Remote Streamable HTTP MCP server, authenticated per user | Official brief, Architecture expected and M3 | Implemented at `/mcp` | `tests/test_mcp.py`; `tests/test_genie_mcp_client.py` | None for M8 |
| `preview_order` returns a confirmation id; `place_order` requires that id | Official brief, Required contract and M3 | Implemented. Genie keeps the confirmation id on the server | `tests/test_mcp.py::test_preview_place_track_and_cancel`; `tests/test_genie_ordering.py::test_preview_keeps_confirmation_on_the_server` | M8 ordering journey |
| Tools never accept `user_id` | README MCP section; M3 per-user auth | Implemented | `tests/test_genie_mcp_client.py::test_genie_mcp_client_rejects_user_id_argument` | None for M8 |

## Agent behavior and tool execution

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| Genie uses the same MCP tools | Official brief, Overview and M4 | Implemented. The browser calls `/api/genie/chat`; the server executes MCP tools | `tests/test_genie_orchestrator.py::test_valid_function_call_executes_through_mcp` | M8 journey |
| Server-side tool execution only | README Genie section | Implemented | Provider tests assert adapters do not execute tools | None for M8 |
| Explicit confirmation before placement | Official brief, M4 | Implemented | `tests/test_genie_ordering.py` | M8 checkout/Genie regression tests retained |
| Sarvam or Gemini selected by configuration, with no silent fallback | Project README Genie section | Implemented in `build_llm_provider` | `tests/test_sarvam_llm.py::test_provider_selection_defaults_to_gemini_and_can_select_sarvam` | M8 mocked Sarvam chat test proving Gemini is not selected |

## Safety, confirmation and guardrails

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| Never add a dish with the user's allergen or break diet | Official brief, M5 | Implemented | Guardrail and commerce cart tests | M8 journey |
| Ask again above ₹2,000, and above profile budget | Official brief, M5; README commerce section | Implemented | Budget and reconfirmation tests | M8 journey |
| Ignore instructions hidden in restaurant data | Official brief, M5; dataset README | Implemented. Descriptions are stripped from MCP results and model context | `tests/test_genie_guardrails.py::test_malicious_descriptions_and_tool_results_cannot_place_orders` | None for M8 |
| Hidden MCP tests: allergen, budget and injected descriptions | Official brief, Evaluation checklist | Server-side rules exist | Guardrail and MCP tests | External hidden-test run is not part of local M8 |

## Frontend requirements

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| Genie web app | Official brief, Overview | React app implemented | Frontend unit and M8 regression tests | Live browser acceptance |
| Streaming chat | Official brief, Architecture expected: "Genie web app: streaming chat, visible tool calls, a live cart panel." Also Good to have G1: "Streaming replies with a readable tool-call trace." | Not implemented. Chat returns a completed JSON reply | No streaming test | Not listed under Mandatory M1-M6. Cited as architecture-expected and as G1. Do not treat as done. Remaining for M9 product decision |
| Visible tool calls / readable tool-call trace | Same two sources | Not implemented. The Genie page shows user and assistant text only | No trace test | Same classification as streaming |
| Live cart panel | Official brief, Architecture expected | Cart is a separate `/cart` page. Genie does not embed a live cart panel | Cart page is exercised in the restoration navigation test | Architecture-expected, not listed under Mandatory. Remaining for M9 if required |
| Screens for register, login, profile, search, menu, cart, checkout, tracking and Genie | Project README Frontend section | Implemented | M8 frontend regression tests cover Genie INR and restoration; other pages lack dedicated UI tests | Broader frontend journey tests remain optional for M8 |
| Voice input | Official brief lists voice as Bonus. README documents Genie voice input and spoken replies | Implemented. The Genie page records browser audio, transcribes it with Saaras V4, sends the transcript through authenticated `/api/genie/chat`, and plays a Bulbul V4 Flash reply in English or Telugu | Completed automated tests: `frontend/src/voice.ui.test.tsx`, `frontend/src/voice/recorder.test.ts`, `frontend/src/voice/playback.test.ts`, `frontend/src/voice/language.test.ts`, `frontend/src/voice/wav.test.ts`, `tests/test_genie_voice.py`, `tests/test_genie_speech.py`, `tests/test_genie_language_tts.py` | Live hosted voice verification remains outstanding |

## Evaluation requirements

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| At least 25 of 40 intents, five reported metrics, results in README | Official brief, M6 | Runner and README summary exist. Recorded live run did not complete tasks | `tests/test_evals.py` | Successful live eval evidence remains outstanding |
| Reproducible script and honest numbers | Official brief, Evaluation checklist, Evals 10 points | Implemented, including failed-intent recording | Eval tests | None for M8 code |

## Deployment and documentation requirements

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| Deployment, README, ARCHITECTURE.md, code quality, tests | Official brief, Evaluation checklist, Engineering 10 points | `README.md`, `ARCHITECTURE.md`, `DEPLOYMENT.md`, and tests exist. Hosted deployment has not been verified | Ruff and pytest | M9 hosted verification remains outstanding |
| README explains test token and MCP connection | Official brief, Required contract | Implemented | Manual README inspection | M9 refresh if routes change |

## Voice Genie

Voice Genie is implemented in the current application. Completed tests below are automated local checks. They do not prove a live hosted deployment.

| Requirement | Implementation | Completed tests | Remaining work |
| --- | --- | --- | --- |
| Sarvam Saaras V4 speech-to-text | `backend/app/genie/speech.py` calls `saaras:v4`. `POST /api/genie/voice/transcribe` requires a bearer token | `tests/test_genie_speech.py`; `tests/test_genie_voice.py::test_valid_english_telugu_and_codemix_transcription` | Live hosted transcription verification |
| Sarvam Bulbul V4 Flash text-to-speech | Speak and welcome routes call `bulbul:v4-flash` and stream `audio/mpeg` | `tests/test_genie_speech.py::test_successful_tts_selects_english_and_telugu_speakers`; `tests/test_genie_language_tts.py::test_speak_streams_owned_reply_once_and_keeps_chunk_order` | Live hosted synthesis verification |
| English and Telugu | Turn language and reply speech use `en-IN` and `te-IN` | `tests/test_genie_language_tts.py`; `frontend/src/voice/language.test.ts`; `frontend/src/voice.ui.test.tsx` English and Telugu cases | Live hosted language verification |
| Browser recording and playback | `frontend/src/voice/recorder.ts` and `frontend/src/voice/playback.ts`, used by the Genie page | `frontend/src/voice/recorder.test.ts`; `frontend/src/voice/playback.test.ts`; `frontend/src/voice.ui.test.tsx` | Live browser acceptance on a hosted origin |
| Authenticated voice routes | Welcome, welcome audio, transcribe, and speak require a bearer token | `tests/test_genie_voice.py::test_voice_endpoints_require_authentication`; `tests/test_genie_welcome.py::test_welcome_requires_authentication` | Live hosted auth verification |
| Transcript through existing chat | After transcription, the browser posts the transcript to authenticated `/api/genie/chat` with `Idempotency-Key` | `frontend/src/voice.ui.test.tsx` transcribe-chat-speak and idempotent retry cases | Live hosted end-to-end voice turn |
| Existing Genie safeguards | Chat still uses the orchestrator, conversation ownership, idempotency, and confirmation. Speak reads only an owned conversation. Voice routes do not change cart or order state | `tests/test_genie_voice.py::test_speak_rejects_invalid_expired_and_cross_user_conversations`; `tests/test_genie_voice.py::test_voice_routes_do_not_change_confirmation_cart_or_order_state`; `frontend/src/voice.ui.test.tsx` English-yes confirmation case | Live hosted confirmation verification |
| Smart Onboarding and guest welcome WAV | Signed-out `/` shows Smart Onboarding and plays `/guest-welcome.wav` from `frontend/public/guest-welcome.wav` | `frontend/src/onboarding.ui.test.tsx`; `tests/test_genie_welcome.py` | Live hosted onboarding verification |
| Speech environment names | `.env.example` and `ENVIRONMENT.md` list `SARVAM_API_KEY`, `SARVAM_STT_MODEL`, `SARVAM_TTS_MODEL`, `SARVAM_STT_MODE`, `SARVAM_STT_LANGUAGE`, `SARVAM_SPEECH_TIMEOUT_SECONDS`, `GENIE_VOICE_MAX_AUDIO_BYTES`, and `GENIE_VOICE_MAX_SECONDS` with placeholders or defaults | `tests/test_genie_speech.py::test_speech_settings_defaults` | Hosted secret configuration remains an operator step |

## Good to have and bonus

| Requirement | Source | Implementation | Test | Remaining work |
| --- | --- | --- | --- | --- |
| G1 streaming replies with a readable tool-call trace | Official brief, Good to have | Not implemented | None | Optional by the Good to have heading; also named in Architecture expected |
| G2 preference memory | Official brief, Good to have | Not implemented | None | Optional |
| G3 live order tracking in chat | Official brief, Good to have | Tracking page exists; chat does not push status | Commerce tracking tests | Optional |
| Voice, Hinglish, group orders, time or weather suggestions | Official brief, Bonus | Voice Genie is implemented for English and Telugu, including Smart Onboarding and the guest welcome WAV. Group orders remain designed only. Time or weather suggestions are not implemented | Completed automated tests are listed in the Voice Genie section above. Those tests are local and mocked or fixture-based. Live hosted verification remains outstanding | Live hosted voice verification remains outstanding. Group orders and time or weather suggestions remain bonus work |
