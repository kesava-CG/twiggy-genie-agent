const TOKEN_KEY = "twiggy.token";
const ORDERS_KEY = "twiggy.orders";
const CONVERSATION_KEY = "twiggy.conversation";

export function readToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function writeToken(token: string): void {
  sessionStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(CONVERSATION_KEY);
}

export function readOrderIds(): string[] {
  const raw = localStorage.getItem(ORDERS_KEY);
  if (!raw) {
    return [];
  }
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) {
      return [];
    }
    return parsed.filter((item): item is string => typeof item === "string");
  } catch {
    return [];
  }
}

export function rememberOrderId(orderId: string): void {
  const next = [orderId, ...readOrderIds().filter((id) => id !== orderId)].slice(0, 20);
  localStorage.setItem(ORDERS_KEY, JSON.stringify(next));
}

export function readConversationId(): string | null {
  return sessionStorage.getItem(CONVERSATION_KEY);
}

export function writeConversationId(conversationId: string): void {
  sessionStorage.setItem(CONVERSATION_KEY, conversationId);
}

export function clearConversationId(): void {
  sessionStorage.removeItem(CONVERSATION_KEY);
}
