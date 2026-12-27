/** @vitest-environment jsdom */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { AuthProvider } from "./auth";
import { clearToken, writeConversationId, writeToken } from "./session";
import { GUEST_WELCOME_AUDIO_URL, resetGuestWelcomePlayback } from "./voice/guestWelcome";
import { resetWelcomeCache } from "./voice/welcome";

const profile = {
  user_id: "user-onboarding",
  email: "bhanu@example.com",
  display_name: "Bhanu",
  diet: "veg",
  allergens: [],
  city: "Bengaluru",
  budget: 800,
  address: "12 MG Road",
  lat: 12.97,
  lng: 77.59,
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function welcomeResponse(name = "Bhanu"): Response {
  return jsonResponse({
    greeting: `Hello ${name}! Welcome back to Twiggy Genie. I'm your personal food-ordering assistant. What would you like to eat today?`,
    language_code: "en-IN",
    speaker: "sanchita_en_companion",
    content_type: "audio/wav",
    audio_base64: "",
  });
}

function renderApp(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

class FakeGuestAudio {
  src: string;
  play: ReturnType<typeof vi.fn>;
  pause = vi.fn();
  load = vi.fn();
  removeAttribute = vi.fn();
  listeners: Record<string, Array<() => void>> = {};

  constructor(src = "", play: ReturnType<typeof vi.fn>) {
    this.src = src;
    this.play = play;
    guestAudioInstances.push(this);
  }

  addEventListener(name: string, listener: () => void) {
    this.listeners[name] = [...(this.listeners[name] ?? []), listener];
  }

  removeEventListener(name: string, listener: () => void) {
    this.listeners[name] = (this.listeners[name] ?? []).filter((item) => item !== listener);
  }
}

let guestAudioInstances: FakeGuestAudio[] = [];

function stubGuestAudio(mode: "allow" | "block") {
  guestAudioInstances = [];
  const play = vi.fn(() =>
    mode === "allow"
      ? Promise.resolve()
      : Promise.reject(
          new DOMException(
            "play() failed because the user didn't interact with the document first.",
            "NotAllowedError",
          ),
        ),
  );
  vi.stubGlobal(
    "Audio",
    vi.fn(function AudioMock(src?: string) {
      return new FakeGuestAudio(src ?? "", play);
    }),
  );
  return { play, instances: guestAudioInstances };
}

function stubAuthenticatedApi(options?: { loginStatus?: number; loginDetail?: string }) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (path === "/api/health") {
      return jsonResponse({ status: "ok" });
    }
    if (path === "/api/auth/login") {
      if (options?.loginStatus && options.loginStatus >= 400) {
        return jsonResponse({ detail: options.loginDetail ?? "Invalid email or password" }, options.loginStatus);
      }
      return jsonResponse({ token: "token-onboarding" });
    }
    if (path === "/api/profile") {
      return jsonResponse(profile);
    }
    if (path === "/api/genie/voice/welcome") {
      return welcomeResponse(profile.display_name);
    }
    if (path === "/api/cart") {
      return jsonResponse({ restaurant_id: null, items: [], total: 0 });
    }
    if (path.startsWith("/api/restaurants")) {
      return jsonResponse([]);
    }
    if (path === "/api/genie/chat") {
      const body = JSON.parse(String(init?.body ?? "{}")) as { message?: string };
      return jsonResponse({
        conversation_id: "conversation-onboarding",
        status: "ok",
        detail: "Genie replied",
        state: "collecting",
        messages: [
          { role: "user", content: body.message ?? "" },
          { role: "assistant", content: "I can help you find a dosa." },
        ],
      });
    }
    return jsonResponse({ detail: "not found" }, 404);
  });
}

describe("smart onboarding", () => {
  beforeEach(() => {
    sessionStorage.clear();
    resetWelcomeCache();
    resetGuestWelcomePlayback();
    stubGuestAudio("allow");
  });

  afterEach(() => {
    cleanup();
    resetGuestWelcomePlayback();
    vi.unstubAllGlobals();
    sessionStorage.clear();
    resetWelcomeCache();
    clearToken();
  });

  it("shows onboarding to an unauthenticated visitor", async () => {
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Hi there! 👋" })).toBeTruthy();
    expect(screen.getByText(/I'm Genie, your AI food-ordering assistant/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Create Account" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Sign In" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Genie" })).toBeNull();
  });

  it("opens the existing registration screen from Create Account", async () => {
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/");
    fireEvent.click(await screen.findByRole("link", { name: "Create Account" }));
    expect(await screen.findByRole("heading", { name: "Create an account" })).toBeTruthy();
  });

  it("opens the existing login screen from Sign In", async () => {
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/");
    fireEvent.click(await screen.findByRole("link", { name: "Sign In" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(
      screen.getByText("Welcome back! Sign in to continue your food-ordering experience with Genie."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: /forgot password/i })).toBeNull();
  });

  it("lets a returning user sign in and opens Genie", async () => {
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/");
    fireEvent.click(await screen.findByRole("link", { name: "Sign In" }));
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "bhanu@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Genie" })).toBeTruthy();
    expect(await screen.findByText(/Hello Bhanu!/)).toBeTruthy();
    expect(sessionStorage.getItem("twiggy.token")).toBe("token-onboarding");
  });

  it("shows a login error and keeps the visitor signed out", async () => {
    vi.stubGlobal(
      "fetch",
      stubAuthenticatedApi({ loginStatus: 401, loginDetail: "Invalid email or password" }),
    );
    renderApp("/login");
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "bhanu@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Invalid email or password")).toBeTruthy();
    expect(sessionStorage.getItem("twiggy.token")).toBeNull();
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("lets an authenticated user bypass onboarding and shows the profile name", async () => {
    writeToken("token-onboarding");
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Genie" })).toBeTruthy();
    expect(await screen.findByText(/Hello Bhanu!/)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Hi there! 👋" })).toBeNull();
    expect(screen.queryByText("Kesava")).toBeNull();
  });

  it("returns to onboarding after logout", async () => {
    writeToken("token-onboarding");
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/genie");
    await screen.findByRole("heading", { name: "Genie" });
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Hi there! 👋" })).toBeTruthy();
    expect(sessionStorage.getItem("twiggy.token")).toBeNull();
  });

  it("redirects unauthenticated visitors away from protected routes", async () => {
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/cart");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    cleanup();
    renderApp("/profile");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    cleanup();
    renderApp("/genie");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("returns a signed-in user to the protected page they originally opened", async () => {
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/cart");
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "bhanu@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Your cart" })).toBeTruthy();
  });

  it("restores an authenticated session after reload", async () => {
    writeToken("token-onboarding");
    writeConversationId("conversation-onboarding");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        if (path === "/api/profile") {
          return jsonResponse(profile);
        }
        if (path === "/api/genie/voice/welcome") {
          return welcomeResponse();
        }
        if (path === "/api/genie/conversations/conversation-onboarding") {
          return jsonResponse({
            conversation_id: "conversation-onboarding",
            status: "ok",
            detail: "Genie replied",
            state: "collecting",
            messages: [{ role: "assistant", content: "Previous dosa reply" }],
          });
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );
    const first = renderApp("/");
    expect(await screen.findByText(/Hello Bhanu!/)).toBeTruthy();
    expect(await screen.findByText("Previous dosa reply")).toBeTruthy();
    first.unmount();

    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Genie" })).toBeTruthy();
    expect(await screen.findByText("Previous dosa reply")).toBeTruthy();
    expect(sessionStorage.getItem("twiggy.token")).toBe("token-onboarding");
  });

  it("keeps typed chat and the voice controls available after sign-in", async () => {
    writeToken("token-onboarding");
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/genie");
    expect(await screen.findByRole("heading", { name: "Genie" })).toBeTruthy();
    expect(screen.getByLabelText("Message")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send" })).toBeTruthy();
    expect(document.querySelector(".mic-button")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Find a dosa" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("I can help you find a dosa.")).toBeTruthy();
  });

  it("sends an authenticated visitor on the login page to Genie", async () => {
    writeToken("token-onboarding");
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    renderApp("/login");
    expect(await screen.findByRole("heading", { name: "Genie" })).toBeTruthy();
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    });
  });

  it("plays the spoken guest welcome once when autoplay is allowed", async () => {
    const fetchMock = stubAuthenticatedApi();
    vi.stubGlobal("fetch", fetchMock);
    const { play, instances } = stubGuestAudio("allow");
    const view = renderApp("/");
    expect(await screen.findByRole("heading", { name: "Hi there! 👋" })).toBeTruthy();
    await waitFor(() => {
      expect(play).toHaveBeenCalledTimes(1);
    });
    expect(instances[0]?.src).toBe(GUEST_WELCOME_AUDIO_URL);
    expect(screen.queryByRole("button", { name: "Hear Genie welcome" })).toBeNull();
    view.rerender(
      <MemoryRouter initialEntries={["/"]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Hi there! 👋" })).toBeTruthy();
    });
    expect(await screen.findByRole("heading", { name: "Hi there! 👋" })).toBeTruthy();
    expect(play).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls.some(([path]) => String(path).includes("/api/genie/voice/welcome"))).toBe(false);
  });

  it("shows a manual welcome button when autoplay is blocked", async () => {
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    const { play } = stubGuestAudio("block");
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Hi there! 👋" })).toBeTruthy();
    const hearButton = await screen.findByRole("button", { name: "Hear Genie welcome" });
    expect(play).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("link", { name: "Create Account" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Sign In" })).toBeTruthy();
    await waitFor(() => {
      expect(play).toHaveBeenCalledTimes(1);
    });
    play.mockImplementation(() => Promise.resolve());
    fireEvent.click(hearButton);
    await waitFor(() => {
      expect(play).toHaveBeenCalledTimes(2);
    });
    expect(screen.queryByRole("button", { name: "Hear Genie welcome" })).toBeNull();
  });

  it("keeps Create Account usable when autoplay is blocked", async () => {
    vi.stubGlobal("fetch", stubAuthenticatedApi());
    stubGuestAudio("block");
    renderApp("/");
    await screen.findByRole("button", { name: "Hear Genie welcome" });
    fireEvent.click(screen.getByRole("link", { name: "Create Account" }));
    expect(await screen.findByRole("heading", { name: "Create an account" })).toBeTruthy();
  });

  it("does not play the guest welcome for an authenticated visitor", async () => {
    writeToken("token-onboarding");
    const fetchMock = stubAuthenticatedApi();
    vi.stubGlobal("fetch", fetchMock);
    const { instances } = stubGuestAudio("allow");
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Genie" })).toBeTruthy();
    expect(await screen.findByText(/Hello Bhanu!/)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Hi there! 👋" })).toBeNull();
    expect(instances.some((audio) => audio.src === GUEST_WELCOME_AUDIO_URL)).toBe(false);
    expect(
      fetchMock.mock.calls.some(
        ([path]) =>
          String(path) === "/api/genie/voice/welcome" || String(path) === "/api/genie/voice/welcome/audio",
      ),
    ).toBe(true);
  });
});
