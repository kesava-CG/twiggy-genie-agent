const TOKEN_KEY = "twiggy.token";
const ORDERS_KEY = "twiggy.orders";
const CONVERSATION_KEY = "twiggy.conversation";
const WELCOME_KEY = "twiggy.welcome";
const WELCOME_TEXT_KEY = "twiggy.welcomeText";
const WELCOME_AUDIO_KEY = "twiggy.welcomeAudio";
const WELCOME_TYPE_KEY = "twiggy.welcomeType";

export function readToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function writeToken(token: string): void {
  sessionStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(CONVERSATION_KEY);
  clearWelcomeState();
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

export function readWelcomeState(): string | null {
  return sessionStorage.getItem(WELCOME_KEY);
}

export function writeWelcomeState(state: "pending" | "shown"): void {
  sessionStorage.setItem(WELCOME_KEY, state);
}

export function readWelcomeText(): string | null {
  return sessionStorage.getItem(WELCOME_TEXT_KEY);
}

export function writeWelcomeText(greeting: string): void {
  sessionStorage.setItem(WELCOME_TEXT_KEY, greeting);
}

export function clearWelcomeState(): void {
  sessionStorage.removeItem(WELCOME_KEY);
  sessionStorage.removeItem(WELCOME_TEXT_KEY);
  sessionStorage.removeItem(WELCOME_AUDIO_KEY);
  sessionStorage.removeItem(WELCOME_TYPE_KEY);
}

export function readWelcomeAudio(): string | null {
  return sessionStorage.getItem(WELCOME_AUDIO_KEY);
}

export function writeWelcomeAudio(audioBase64: string, contentType = "audio/wav"): void {
  if (audioBase64) {
    sessionStorage.setItem(WELCOME_AUDIO_KEY, audioBase64);
    sessionStorage.setItem(WELCOME_TYPE_KEY, contentType || "audio/wav");
    return;
  }
  sessionStorage.removeItem(WELCOME_AUDIO_KEY);
  sessionStorage.removeItem(WELCOME_TYPE_KEY);
}

export function readWelcomeContentType(): string {
  return sessionStorage.getItem(WELCOME_TYPE_KEY) || "audio/wav";
}
