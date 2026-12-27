# API documentation

All Commerce and Genie routes except registration, login, evaluation tokens, and health checks require `Authorization: Bearer <token>`. Errors return `{"detail":"..."}`. Some guardrail failures also include `code`.

## Health

| Method | Path | Auth | Result |
| --- | --- | --- | --- |
| GET | `/health` | No | `{"status":"ok"}` |
| GET | `/health/ready` | No | `{"status":"ready"}` or HTTP 503 `{"status":"unavailable"}` |

## Authentication and profile

| Method | Path | Body | Result |
| --- | --- | --- | --- |
| POST | `/api/auth/register` | email, password, diet, allergens, city, and optional display_name, budget, address, lat, lng | `{"token":"..."}` |
| POST | `/api/auth/login` | email, password | `{"token":"..."}` |
| POST | `/api/eval/token` | diet, allergens, city, budget | `{"token":"..."}` for a fresh evaluation user |
| GET | `/api/profile` | | Signed-in profile |
| PUT | `/api/profile` | Fields to change | Updated profile |

## Catalogue

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/restaurants` | Optional `city`, `cuisine`, `q`, `veg_only`, `max_price` |
| GET | `/api/restaurants/{restaurant_id}` | One restaurant |
| GET | `/api/restaurants/{restaurant_id}/menu` | Full menu, including diet and allergen fields |

Search applies the signed-in user's diet and allergens. Descriptions are omitted from API and MCP results.

## Cart

| Method | Path | Body |
| --- | --- | --- |
| GET | `/api/cart` | |
| POST | `/api/cart/items` | `dish_id`, `quantity` |
| PATCH | `/api/cart/items/{dish_id}` | `quantity` |
| DELETE | `/api/cart/items/{dish_id}` | |

A successful cart change invalidates a pending Genie confirmation. A failed cart change does not.

## Orders

| Method | Path | Body |
| --- | --- | --- |
| POST | `/api/orders/preview` | Optional `reconfirm` |
| POST | `/api/orders` | `confirmation_id` |
| GET | `/api/orders` | Signed-in user's orders, newest first |
| GET | `/api/orders/{order_id}` | One owned order |
| POST | `/api/orders/{order_id}/cancel` | Cancel an owned order when the simulated status still allows it |

Preview returns a confirmation id. Placement consumes that confirmation once. Totals above ₹2,000 or above the profile budget require a second preview with `reconfirm: true`.

## Genie

`POST /api/genie/chat` requires `Idempotency-Key`.

```json
{"message": "order a masala dosa", "conversation_id": "optional-server-id", "language_code": "en-IN"}
```

`language_code` is optional and may be `en-IN` or `te-IN`. The response includes `conversation_id`, `state`, and `messages`. Retrying the same key and request returns the stored result. Reusing the key with a different request returns 409.

`GET /api/genie/conversations/{conversation_id}` returns the owner's conversation. Another user's id returns 404.

Genie may preview a cart. It places an order only after the user replies yes, using the confirmation stored on the server.

`POST /api/genie/voice/welcome` requires a bearer token. It builds a greeting from the signed-in profile name, speaks it with Bulbul, and returns the greeting text plus base64 WAV audio. An empty name produces a generic greeting. If speech synthesis fails, the greeting text is still returned and `audio_base64` is empty. This route does not create a conversation or change cart or order state.

`POST /api/genie/voice/welcome/audio` requires a bearer token. It speaks the same personalized English greeting with the existing Bulbul stream and returns `audio/mpeg`. The greeting text is in the `X-Welcome-Greeting` header. Browsers that cannot use the stream fall back to the WAV welcome route. This route does not create a conversation or change cart or order state.

`POST /api/genie/voice/transcribe` requires a bearer token and a multipart `file`. The server measures duration, rejects empty, oversized, unsupported, or overlong clips, and returns the Saaras transcript. This route does not call the Genie orchestrator.

`POST /api/genie/voice/speak` requires a bearer token and `{"conversation_id":"...","language_code":"en-IN"}` or `te-IN`. It speaks only the latest assistant message from an owned conversation and returns `audio/mpeg`.

## MCP

Endpoint: `/mcp` using Streamable HTTP.

Send `Authorization: Bearer <token>` on every request. The eight tools are:

- `search_restaurants`
- `get_menu`
- `add_to_cart`
- `view_cart`
- `preview_order`
- `place_order`
- `track_order`
- `cancel_order`

Tools do not accept `user_id`. `place_order` requires a valid unused confirmation id from `preview_order`.

Local clients use `http://127.0.0.1:8000/mcp`. A hosted client uses `https://<public-host>/mcp`.

## Frontend routes

When `frontend/dist` is present, these browser paths return the React app:

- `/`
- `/login`
- `/register`
- `/restaurants/{restaurant_id}`
- `/cart`
- `/checkout`
- `/orders`
- `/orders/{order_id}`
- `/genie`
- `/profile`

Unknown `/api` paths return JSON 404 responses, not the React page.
