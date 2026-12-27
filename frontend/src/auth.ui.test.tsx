/** @vitest-environment jsdom */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { AuthProvider } from "./auth";
import { clearToken, writeToken } from "./session";
import { resetWelcomeCache } from "./voice/welcome";

const profile = {
  user_id: "user-auth",
  email: "auth-ui@example.com",
  display_name: "Asha",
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

function renderApp(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("authentication screens", () => {
  beforeEach(() => {
    sessionStorage.clear();
    resetWelcomeCache();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    sessionStorage.clear();
    resetWelcomeCache();
    clearToken();
  });

  it("registers a new account and loads the personalized profile", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/auth/register") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { display_name?: string; email?: string };
        expect(body.email).toBe("auth-ui@example.com");
        expect(body.display_name).toBe("Asha");
        return jsonResponse({ token: "token-registered" });
      }
      if (path === "/api/profile") {
        return jsonResponse(profile);
      }
      if (path === "/api/cart") {
        return jsonResponse({ restaurant_id: null, items: [], total: 0 });
      }
      if (path.startsWith("/api/restaurants")) {
        return jsonResponse([]);
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderApp("/register");
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "auth-ui@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse" } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Asha" } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("auth-ui@example.com")).toBeTruthy();
    expect(sessionStorage.getItem("twiggy.token")).toBe("token-registered");
  });

  it("shows an error for invalid credentials and keeps the user signed out", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        if (path === "/api/health") {
          return jsonResponse({ status: "ok" });
        }
        if (path === "/api/auth/login") {
          return jsonResponse({ detail: "Invalid email or password" }, 401);
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );

    renderApp("/login");
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "auth-ui@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Invalid email or password")).toBeTruthy();
    expect(sessionStorage.getItem("twiggy.token")).toBeNull();
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("signs in, restores the session after reload, and protects pages after logout", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/health") {
        return jsonResponse({ status: "ok" });
      }
      if (path === "/api/auth/login") {
        return jsonResponse({ token: "token-login" });
      }
      if (path === "/api/profile") {
        return jsonResponse(profile);
      }
      if (path === "/api/cart") {
        return jsonResponse({ restaurant_id: null, items: [], total: 0 });
      }
      if (path.startsWith("/api/restaurants")) {
        return jsonResponse([]);
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    const first = renderApp("/login");
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "auth-ui@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("auth-ui@example.com")).toBeTruthy();
    first.unmount();

    writeToken("token-login");
    const restored = renderApp("/profile");
    expect(await screen.findByDisplayValue("Asha")).toBeTruthy();
    restored.unmount();

    writeToken("token-login");
    renderApp("/");
    await screen.findByText("auth-ui@example.com");
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Hi there! 👋" })).toBeTruthy();
    expect(sessionStorage.getItem("twiggy.token")).toBeNull();

    cleanup();
    renderApp("/genie");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("lets the user sign in again after logout", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        if (path === "/api/health") {
          return jsonResponse({ status: "ok" });
        }
        if (path === "/api/auth/login") {
          return jsonResponse({ token: "token-again" });
        }
        if (path === "/api/profile") {
          return jsonResponse(profile);
        }
        if (path === "/api/cart") {
          return jsonResponse({ restaurant_id: null, items: [], total: 0 });
        }
        if (path.startsWith("/api/restaurants")) {
          return jsonResponse([]);
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );

    writeToken("token-again");
    renderApp("/");
    await screen.findByText("auth-ui@example.com");
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: "Hi there! 👋" });
    fireEvent.click(screen.getByRole("link", { name: "Sign In" }));
    await screen.findByRole("heading", { name: "Sign in" });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "auth-ui@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct-horse" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => {
      expect(sessionStorage.getItem("twiggy.token")).toBe("token-again");
    });
    expect(await screen.findByText("auth-ui@example.com")).toBeTruthy();
  });
});
