/** @vitest-environment jsdom */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { AuthProvider } from "./auth";
import { formatRupees, normalizeInrText } from "./components/Feedback";
import { clearToken, writeConversationId, writeToken } from "./session";
import { resetWelcomeCache } from "./voice/welcome";

const profile = {
  user_id: "user-1",
  email: "m8-frontend@example.com",
  display_name: null,
  diet: "veg",
  allergens: [],
  city: "Bengaluru",
  budget: 800,
  address: "M8 regression address",
  lat: 12.97,
  lng: 77.59,
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function welcomeResponse(): Response {
  return jsonResponse({
    greeting:
      "Hello! Welcome back to Twiggy Genie. I'm your personal food-ordering assistant. What would you like to eat today?",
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

async function sendGenieMessage(message: string) {
  fireEvent.change(screen.getByLabelText("Message"), { target: { value: message } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
}

describe("INR formatting", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    sessionStorage.clear();
    resetWelcomeCache();
  });

  it("formats commerce amounts with the rupee sign", () => {
    expect(formatRupees(0)).toBe("₹0");
    expect(formatRupees(343)).toBe("₹343");
    expect(formatRupees(343)).not.toContain("$");
    expect(normalizeInrText("total is $0")).toBe("total is ₹0");
    expect(normalizeInrText("The dosa costs $343.")).toBe("The dosa costs ₹343.");
    expect(normalizeInrText("Cart total ₹343.")).toBe("Cart total ₹343.");
    expect(normalizeInrText("Use the $variable token")).toBe("Use the $variable token");
    expect(normalizeInrText("The fee is $12.50 today.")).toBe("The fee is ₹12.50 today.");
    expect(normalizeInrText("Already ₹12.50")).toBe("Already ₹12.50");
    expect(normalizeInrText("priced at 343")).toBe("priced at 343");
    expect(normalizeInrText("1 x D0001 from R001, ETA 30 minutes")).toBe(
      "1 x D0001 from R001, ETA 30 minutes",
    );
  });

  it("shows a Commerce add-to-cart reply with rupee amounts", async () => {
    writeToken("token-1");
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
        if (path === "/api/genie/chat") {
          return jsonResponse({
            conversation_id: "conversation-add",
            status: "ok",
            detail: "Genie replied",
            state: "collecting",
            messages: [
              { role: "user", content: "Add 1 Mysore Masala Dosa D0001 to my cart." },
              {
                role: "assistant",
                content:
                  "Added 1 x Mysore Masala Dosa (D0001). Unit price ₹343. Line total ₹343. Cart total ₹343.",
              },
            ],
          });
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );

    renderApp("/genie");
    await screen.findByRole("heading", { name: "Genie" });
    await sendGenieMessage("Add 1 Mysore Masala Dosa D0001 to my cart.");
    await screen.findByText(
      "Added 1 x Mysore Masala Dosa (D0001). Unit price ₹343. Line total ₹343. Cart total ₹343.",
    );
    expect(document.body.textContent).toContain("D0001");
    expect(document.body.textContent).not.toMatch(/priced at 343/);
  });

  it("does not display dollar-formatted Genie totals", async () => {
    writeToken("token-1");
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
        if (path === "/api/genie/chat") {
          return jsonResponse({
            conversation_id: "conversation-1",
            status: "ok",
            detail: "Genie replied",
            state: "collecting",
            messages: [
              { role: "user", content: "Show my cart." },
              {
                role: "assistant",
                content:
                  "Your cart is currently empty. There are no items in it, so the total is $0. The dosa costs $343. A previous total was ₹343.",
              },
            ],
          });
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );

    renderApp("/genie");
    await screen.findByRole("heading", { name: "Genie" });
    await sendGenieMessage("Show my cart.");

    await screen.findByText(/total is/i);
    expect(document.body.textContent).not.toMatch(/\$\s*\d/);
    expect(document.body.textContent).toContain("₹0");
    expect(document.body.textContent).toContain("₹343");
  });
});

describe("Genie conversation restoration", () => {
  beforeEach(() => {
    sessionStorage.clear();
    writeToken("token-1");
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    sessionStorage.clear();
    resetWelcomeCache();
  });

  it("shows the previous transcript after leaving and returning to Genie", async () => {
    const transcript = [
      { role: "user", content: "Find vegetarian restaurants in Bengaluru." },
      { role: "assistant", content: "Chaat Hub 1 is open in Bengaluru." },
      { role: "user", content: "Show the menu for Chaat Hub 1." },
      { role: "assistant", content: "D0001 Mysore Masala Dosa is ₹343." },
    ];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/profile") {
        return jsonResponse(profile);
      }
      if (path === "/api/genie/voice/welcome") {
        return welcomeResponse();
      }
      if (path === "/api/cart") {
        return jsonResponse({ restaurant_id: null, items: [], total: 0 });
      }
      if (path === "/api/genie/conversations/conversation-restore") {
        return jsonResponse({
          conversation_id: "conversation-restore",
          status: "ok",
          detail: "Genie replied",
          state: "collecting",
          messages: transcript,
        });
      }
      if (path === "/api/genie/chat") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { conversation_id?: string };
        if (body.conversation_id) {
          expect(body.conversation_id).toBe("conversation-restore");
        }
        return jsonResponse({
          conversation_id: "conversation-restore",
          status: "ok",
          detail: "Genie replied",
          state: "collecting",
          messages: transcript,
        });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderApp("/genie");
    await screen.findByRole("heading", { name: "Genie" });
    await sendGenieMessage("Find vegetarian restaurants in Bengaluru.");
    await screen.findByText("Chaat Hub 1 is open in Bengaluru.");
    await sendGenieMessage("Show the menu for Chaat Hub 1.");
    await screen.findByText("D0001 Mysore Masala Dosa is ₹343.");
    expect(sessionStorage.getItem("twiggy.conversation")).toBe("conversation-restore");

    fireEvent.click(screen.getByRole("link", { name: "Cart" }));
    await screen.findByRole("heading", { name: "Your cart" });

    const chatCallsBeforeReturn = fetchMock.mock.calls.filter(
      ([path]) => String(path) === "/api/genie/chat",
    ).length;
    fireEvent.click(screen.getByRole("link", { name: "Genie" }));
    await screen.findByRole("heading", { name: "Genie" });

    await waitFor(() => {
      expect(screen.getByText("Find vegetarian restaurants in Bengaluru.")).toBeTruthy();
      expect(screen.getByText("D0001 Mysore Masala Dosa is ₹343.")).toBeTruthy();
    });
    expect(sessionStorage.getItem("twiggy.conversation")).toBe("conversation-restore");
    const chatCallsAfterReturn = fetchMock.mock.calls.filter(
      ([path]) => String(path) === "/api/genie/chat",
    ).length;
    expect(chatCallsAfterReturn).toBe(chatCallsBeforeReturn);
  });

  it("clears the stored conversation when the session ends", () => {
    writeToken("token-1");
    writeConversationId("conversation-restore");
    clearToken();
    expect(sessionStorage.getItem("twiggy.conversation")).toBeNull();
    expect(sessionStorage.getItem("twiggy.token")).toBeNull();
  });

  it("clears the token and conversation when the user signs out", async () => {
    writeToken("token-1");
    writeConversationId("conversation-restore");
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
        if (path === "/api/genie/conversations/conversation-restore") {
          return jsonResponse({
            conversation_id: "conversation-restore",
            status: "ok",
            detail: "Genie replied",
            state: "collecting",
            messages: [{ role: "assistant", content: "Previous reply" }],
          });
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );

    renderApp("/genie");
    await screen.findByRole("heading", { name: "Genie" });
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: "Hi there! 👋" });
    expect(sessionStorage.getItem("twiggy.token")).toBeNull();
    expect(sessionStorage.getItem("twiggy.conversation")).toBeNull();
  });

  it("switches the spoken welcome when a different account signs in", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const headers = init?.headers;
      const authorization =
        headers instanceof Headers
          ? headers.get("Authorization")
          : headers && !Array.isArray(headers)
            ? ((headers as Record<string, string>).Authorization ?? null)
            : null;
      if (path === "/api/health") {
        return jsonResponse({ status: "ok" });
      }
      if (path === "/api/auth/login") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { email?: string };
        return jsonResponse({
          token: body.email === "rahul@example.com" ? "token-rahul" : "token-bhanu",
        });
      }
      if (path === "/api/profile") {
        const rahul = authorization === "Bearer token-rahul";
        return jsonResponse({
          user_id: rahul ? "user-rahul" : "user-bhanu",
          email: rahul ? "rahul@example.com" : "bhanu@example.com",
          display_name: rahul ? "Rahul" : "Bhanu",
          diet: "nonveg",
          allergens: [],
          city: "Hyderabad",
          budget: 5000,
          address: "12 MG Road",
          lat: 17.38,
          lng: 78.48,
        });
      }
      if (path === "/api/genie/voice/welcome") {
        const name = authorization === "Bearer token-rahul" ? "Rahul" : "Bhanu";
        return jsonResponse({
          greeting: `Hello ${name}! Welcome back to Twiggy Genie. I'm your personal food-ordering assistant. What would you like to eat today?`,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/cart" || path.startsWith("/api/restaurants")) {
        return jsonResponse(path === "/api/cart" ? { restaurant_id: null, items: [], total: 0 } : []);
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    writeToken("token-bhanu");

    renderApp("/genie");
    expect(await screen.findByText(/Hello Bhanu!/)).toBeTruthy();
    expect(screen.queryByText(/Hello Rahul!/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: "Hi there! 👋" });
    fireEvent.click(screen.getByRole("link", { name: "Sign In" }));
    await screen.findByRole("heading", { name: "Sign in" });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "rahul@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    fireEvent.click(await screen.findByRole("link", { name: "Genie" }));
    expect(await screen.findByText(/Hello Rahul!/)).toBeTruthy();
    expect(screen.queryByText(/Hello Bhanu!/)).toBeNull();
  });
});
