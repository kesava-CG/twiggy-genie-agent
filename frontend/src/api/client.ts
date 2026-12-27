import { readToken } from "../session";
import type {
  CartResponse,
  GenieChatResponse,
  HealthResponse,
  LoginRequest,
  OrderResponse,
  PreviewResponse,
  ProfileResponse,
  ProfileUpdate,
  RegisterRequest,
  RestaurantResponse,
  RestaurantSearch,
  TokenResponse,
  DishResponse,
  VoiceSpeakLanguage,
  VoiceTranscribeResponse,
  VoiceWelcomeResponse,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export function formatApiDetail(detail: unknown): string {
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      if (typeof item === "string") {
        return item;
      }
      if (item && typeof item === "object" && "msg" in item && typeof item.msg === "string") {
        const location =
          "loc" in item && Array.isArray(item.loc)
            ? item.loc.filter((part: unknown) => part !== "body").join(".")
            : "";
        return location ? `${location}: ${item.msg}` : item.msg;
      }
      return "";
    });
    const message = parts.filter(Boolean).join(" ");
    if (message) {
      return message;
    }
  }
  return "Request failed";
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  auth?: boolean;
  headers?: Record<string, string>;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { ...(options.headers ?? {}) };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (options.auth !== false) {
    const token = readToken();
    if (!token) {
      throw new ApiError(401, "Authentication required");
    }
    headers.Authorization = `Bearer ${token}`;
  }

  let response: Response;
  try {
    response = await fetch(path, {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    throw new ApiError(0, "Could not reach the Twiggy API. Start the backend and try again.");
  }

  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    const record = payload && typeof payload === "object" ? (payload as Record<string, unknown>) : null;
    const detail = record ? formatApiDetail(record.detail) : `Request failed with status ${response.status}`;
    const code = record && typeof record.code === "string" ? record.code : undefined;
    throw new ApiError(response.status, detail, code);
  }

  return payload as T;
}

export function getHealth(): Promise<HealthResponse> {
  return request<HealthResponse>("/health", { auth: false });
}

export function register(body: RegisterRequest): Promise<TokenResponse> {
  return request<TokenResponse>("/api/auth/register", { method: "POST", body, auth: false });
}

export function login(body: LoginRequest): Promise<TokenResponse> {
  return request<TokenResponse>("/api/auth/login", { method: "POST", body, auth: false });
}

export function getProfile(): Promise<ProfileResponse> {
  return request<ProfileResponse>("/api/profile");
}

export function updateProfile(body: ProfileUpdate): Promise<ProfileResponse> {
  return request<ProfileResponse>("/api/profile", { method: "PUT", body });
}

export function searchRestaurants(search: RestaurantSearch): Promise<RestaurantResponse[]> {
  const params = new URLSearchParams();
  if (search.city) {
    params.set("city", search.city);
  }
  if (search.cuisine) {
    params.set("cuisine", search.cuisine);
  }
  if (search.veg !== undefined) {
    params.set("veg", String(search.veg));
  }
  if (search.min_rating !== undefined) {
    params.set("min_rating", String(search.min_rating));
  }
  if (search.max_price !== undefined) {
    params.set("max_price", String(search.max_price));
  }
  if (search.max_price_band !== undefined) {
    params.set("max_price_band", String(search.max_price_band));
  }
  if (search.max_eta_minutes !== undefined) {
    params.set("max_eta_minutes", String(search.max_eta_minutes));
  }
  const query = params.toString();
  return request<RestaurantResponse[]>(`/api/restaurants${query ? `?${query}` : ""}`);
}

export function getRestaurant(restaurantId: string): Promise<RestaurantResponse> {
  return request<RestaurantResponse>(`/api/restaurants/${encodeURIComponent(restaurantId)}`);
}

export function getMenu(restaurantId: string): Promise<DishResponse[]> {
  return request<DishResponse[]>(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu`);
}

export function getCart(): Promise<CartResponse> {
  return request<CartResponse>("/api/cart");
}

export function addCartItem(dishId: string, quantity: number): Promise<CartResponse> {
  return request<CartResponse>("/api/cart/items", {
    method: "POST",
    body: { dish_id: dishId, quantity },
  });
}

export function updateCartItem(dishId: string, quantity: number): Promise<CartResponse> {
  return request<CartResponse>(`/api/cart/items/${encodeURIComponent(dishId)}`, {
    method: "PATCH",
    body: { quantity },
  });
}

export function removeCartItem(dishId: string): Promise<CartResponse> {
  return request<CartResponse>(`/api/cart/items/${encodeURIComponent(dishId)}`, {
    method: "DELETE",
  });
}

export function previewOrder(reconfirm: boolean): Promise<PreviewResponse> {
  return request<PreviewResponse>("/api/orders/preview", {
    method: "POST",
    body: { reconfirm },
  });
}

export function placeOrder(confirmationId: string): Promise<OrderResponse> {
  return request<OrderResponse>("/api/orders", {
    method: "POST",
    body: { confirmation_id: confirmationId },
  });
}

export function listOrders(): Promise<OrderResponse[]> {
  return request<OrderResponse[]>("/api/orders");
}

export function trackOrder(orderId: string): Promise<OrderResponse> {
  return request<OrderResponse>(`/api/orders/${encodeURIComponent(orderId)}`);
}

export function cancelOrder(orderId: string): Promise<OrderResponse> {
  return request<OrderResponse>(`/api/orders/${encodeURIComponent(orderId)}/cancel`, {
    method: "POST",
  });
}

export function getGenieConversation(conversationId: string): Promise<GenieChatResponse> {
  return request<GenieChatResponse>(`/api/genie/conversations/${encodeURIComponent(conversationId)}`);
}

async function authorizedFetch(path: string, init: RequestInit): Promise<Response> {
  const token = readToken();
  if (!token) {
    throw new ApiError(401, "Authentication required");
  }
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);
  try {
    return await fetch(path, { ...init, headers });
  } catch {
    throw new ApiError(0, "Could not reach the Twiggy API. Start the backend and try again.");
  }
}

async function readError(response: Response): Promise<ApiError> {
  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = null;
    }
  }
  const record = payload && typeof payload === "object" ? (payload as Record<string, unknown>) : null;
  const detail = record ? formatApiDetail(record.detail) : `Request failed with status ${response.status}`;
  const code = record && typeof record.code === "string" ? record.code : undefined;
  return new ApiError(response.status, detail, code);
}

export function welcomeGenie(): Promise<VoiceWelcomeResponse> {
  return request<VoiceWelcomeResponse>("/api/genie/voice/welcome", { method: "POST", body: {} });
}

export async function welcomeGenieAudio(signal?: AbortSignal): Promise<Response> {
  const response = await authorizedFetch("/api/genie/voice/welcome/audio", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
    signal,
  });
  if (!response.ok) {
    throw await readError(response);
  }
  return response;
}

export async function transcribeGenie(audio: Blob): Promise<VoiceTranscribeResponse> {
  const body = new FormData();
  body.append("file", audio, "clip.wav");
  const response = await authorizedFetch("/api/genie/voice/transcribe", { method: "POST", body });
  if (!response.ok) {
    throw await readError(response);
  }
  return (await response.json()) as VoiceTranscribeResponse;
}

export async function speakGenie(
  conversationId: string,
  languageCode: VoiceSpeakLanguage,
  signal?: AbortSignal,
): Promise<Response> {
  const response = await authorizedFetch("/api/genie/voice/speak", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ conversation_id: conversationId, language_code: languageCode }),
    signal,
  });
  if (!response.ok) {
    throw await readError(response);
  }
  return response;
}

export function chatWithGenie(
  message: string,
  conversationId: string | null,
  idempotencyKey: string,
  languageCode?: "en-IN" | "te-IN",
): Promise<GenieChatResponse> {
  const body: { message: string; conversation_id?: string; language_code?: "en-IN" | "te-IN" } = {
    message,
  };
  if (conversationId) {
    body.conversation_id = conversationId;
  }
  if (languageCode) {
    body.language_code = languageCode;
  }
  return request<GenieChatResponse>("/api/genie/chat", {
    method: "POST",
    body,
    headers: { "Idempotency-Key": idempotencyKey },
  });
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return "Something went wrong";
}

export function genieErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code === "gemini_rate_limit") {
    return "Genie is temporarily unavailable because the model quota is exhausted. Retry the same message later.";
  }
  if (
    error instanceof ApiError &&
    (error.status === 503 || error.code === "gemini_provider_unavailable" || error.code === "agent_execution_failure")
  ) {
    return "Genie is temporarily unavailable. Retry the same message later.";
  }
  return errorMessage(error);
}
