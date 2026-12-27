/** @vitest-environment jsdom */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GeniePage } from "./pages/GeniePage";
import { writeToken } from "./session";
import { stopPlayback } from "./voice/playback";
import { wavBlob } from "./voice/wav";
import { resetWelcomeCache } from "./voice/welcome";

const startMock = vi.fn(async () => undefined);
const stopMock = vi.fn(async () => wavBlob(new Float32Array(8000).fill(0.1), 16000));
const cancelMock = vi.fn();
let recorderLimit: (() => void) | undefined;

vi.mock("./voice/recorder", async () => {
  const actual = await vi.importActual<typeof import("./voice/recorder")>("./voice/recorder");
  return {
    ...actual,
    createVoiceRecorder: (options?: { onLimit?: () => void }) => {
      recorderLimit = options?.onLimit;
      return {
        start: startMock,
        stop: stopMock,
        cancel: cancelMock,
      };
    },
  };
});

vi.mock("./voice/playback", () => ({
  wavUrlFromBase64: (value: string) => `blob:welcome-${value.length}`,
  audioUrlFromBase64: (value: string) => `blob:welcome-${value.length}`,
  playAudioUrl: vi.fn(async () => ({ played: true, blocked: false, cancelled: false })),
  playAudioResponse: vi.fn(async (response: Response) => ({
    played: true,
    blocked: false,
    cancelled: false,
    audio: await response.blob(),
    startedEarly: true,
  })),
  stopPlayback: vi.fn(),
}));

const greeting =
  "Hello Kesava! Welcome back to Twiggy Genie. I'm your personal food-ordering assistant. What would you like to eat today?";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function chatResponse(user: string, assistant: string, conversationId = "conversation-voice") {
  return jsonResponse({
    conversation_id: conversationId,
    status: "ok",
    detail: "Genie replied",
    state: "collecting",
    messages: [
      { role: "user", content: user },
      { role: "assistant", content: assistant },
    ],
  });
}

function headerValue(init: RequestInit | undefined, name: string): string | null {
  const headers = init?.headers;
  if (!headers) {
    return null;
  }
  if (headers instanceof Headers) {
    return headers.get(name);
  }
  if (Array.isArray(headers)) {
    const match = headers.find(([key]) => key.toLowerCase() === name.toLowerCase());
    return match ? match[1] : null;
  }
  const record = headers as Record<string, string>;
  return record[name] ?? record[name.toLowerCase()] ?? null;
}

describe("Genie voice interface", () => {
  beforeEach(() => {
    sessionStorage.clear();
    writeToken("token-1");
    resetWelcomeCache();
    startMock.mockClear();
    stopMock.mockClear();
    cancelMock.mockClear();
    recorderLimit = undefined;
    vi.stubGlobal("URL", {
      createObjectURL: vi.fn(() => "blob:reply"),
      revokeObjectURL: vi.fn(),
    });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    sessionStorage.clear();
    resetWelcomeCache();
  });

  it("shows the personalized welcome once per authenticated session", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "UklGRg==",
        });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    const first = render(<GeniePage />);
    expect(await screen.findByText(greeting)).toBeTruthy();
    expect(screen.getAllByText(greeting)).toHaveLength(1);
    first.unmount();

    render(<GeniePage />);
    expect(await screen.findByText(greeting)).toBeTruthy();
    expect(screen.getAllByText(greeting)).toHaveLength(1);
    const welcomeCalls = fetchMock.mock.calls.filter(([path]) => String(path) === "/api/genie/voice/welcome");
    expect(welcomeCalls).toHaveLength(1);
    expect(fetchMock.mock.calls.some(([path]) => String(path) === "/api/genie/chat")).toBe(false);
  });

  it("shows the personalized greeting only in the welcome area", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input) === "/api/genie/voice/welcome") {
          return jsonResponse({
            greeting,
            language_code: "en-IN",
            speaker: "sanchita_en_companion",
            content_type: "audio/wav",
            audio_base64: "UklGRg==",
          });
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );

    render(<GeniePage />);
    expect(await screen.findByText(greeting)).toBeTruthy();
    expect(screen.getAllByText(greeting)).toHaveLength(1);
    expect(screen.getByText("Welcome")).toBeTruthy();
    expect(screen.queryByRole("article")).toBeNull();
    expect(await screen.findByRole("button", { name: "Play welcome" })).toBeTruthy();
  });

  it("keeps typed chat working", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/chat") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { message?: string; language_code?: string };
        expect(body.message).toBe("Show my cart.");
        expect(body.language_code).toBe("en-IN");
        return chatResponse("Show my cart.", "Your cart is currently empty.");
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Show my cart." } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Your cart is currently empty.")).toBeTruthy();
    expect(fetchMock.mock.calls.some(([path]) => String(path) === "/api/genie/voice/transcribe")).toBe(false);
  });

  it("transcribes speech, chats, and plays the spoken reply", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        expect(init?.body).toBeInstanceOf(FormData);
        return jsonResponse({
          transcript: "నాకు దోసె కావాలి",
          language_code: "te-IN",
          language_probability: 0.91,
        });
      }
      if (path === "/api/genie/chat") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { message?: string; language_code?: string };
        expect(body.message).toBe("నాకు దోసె కావాలి");
        expect(body.language_code).toBe("te-IN");
        return chatResponse("నాకు దోసె కావాలి", "మీకు ఏ రెస్టారెంట్ కావాలి?");
      }
      if (path === "/api/genie/voice/speak") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { language_code?: string };
        expect(body.language_code).toBe("te-IN");
        return new Response(new Blob(["RIFF"], { type: "audio/wav" }), {
          status: 200,
          headers: { "Content-Type": "audio/wav" },
        });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    expect(await screen.findByRole("button", { name: "Stop" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));

    expect((await screen.findAllByText("నాకు దోసె కావాలి")).length).toBeGreaterThan(0);
    expect(await screen.findByText("మీకు ఏ రెస్టారెంట్ కావాలి?")).toBeTruthy();
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([path]) => String(path) === "/api/genie/voice/speak")).toBe(true);
    });
    expect(await screen.findByText("Reply played.")).toBeTruthy();
  });

  it("retries a failed voice chat with the same idempotency key", async () => {
    const chatKeys: Array<string | null> = [];
    let chatAttempts = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        return jsonResponse({
          transcript: "Find vegetarian restaurants",
          language_code: "en-IN",
          language_probability: 0.88,
        });
      }
      if (path === "/api/genie/chat") {
        chatAttempts += 1;
        chatKeys.push(headerValue(init, "Idempotency-Key"));
        const body = JSON.parse(String(init?.body ?? "{}")) as { message?: string };
        expect(body.message).toBe("Find vegetarian restaurants");
        if (chatAttempts === 1) {
          return jsonResponse({ detail: "Genie is unavailable" }, 503);
        }
        return chatResponse("Find vegetarian restaurants", "Chaat Hub 1 is open.");
      }
      if (path === "/api/genie/voice/speak") {
        return new Response(new Blob(["RIFF"], { type: "audio/wav" }), { status: 200 });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByRole("button", { name: "Retry recognized message" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry recognized message" }));
    expect(await screen.findByText("Chaat Hub 1 is open.")).toBeTruthy();
    expect(chatKeys).toHaveLength(2);
    expect(chatKeys[0]).toBeTruthy();
    expect(chatKeys[1]).toBe(chatKeys[0]);
  });

  it("retries speech without sending chat again", async () => {
    let speakAttempts = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        return jsonResponse({
          transcript: "Show the menu",
          language_code: "en-IN",
          language_probability: 0.9,
        });
      }
      if (path === "/api/genie/chat") {
        return chatResponse("Show the menu", "Here is the menu.");
      }
      if (path === "/api/genie/voice/speak") {
        speakAttempts += 1;
        if (speakAttempts === 1) {
          return jsonResponse({ detail: "Voice service is unavailable" }, 503);
        }
        return new Response(new Blob(["RIFF"], { type: "audio/wav" }), { status: 200 });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("Here is the menu.")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Retry speech" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry speech" }));
    await waitFor(() => {
      expect(speakAttempts).toBe(2);
    });
    expect(fetchMock.mock.calls.filter(([path]) => String(path) === "/api/genie/chat")).toHaveLength(1);
  });

  it("prevents repeated microphone submissions while a turn is processing", async () => {
    let releaseTranscribe: ((value: Response) => void) | undefined;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        return new Promise<Response>((resolve) => {
          releaseTranscribe = resolve;
        });
      }
      if (path === "/api/genie/chat") {
        return chatResponse("Hello Genie", "How can I help?");
      }
      if (path === "/api/genie/voice/speak") {
        return new Response(new Blob(["RIFF"], { type: "audio/wav" }), { status: 200 });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await screen.findByText("Recognizing your speech…");
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    expect(startMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls.filter(([path]) => String(path) === "/api/genie/voice/transcribe")).toHaveLength(1);
    releaseTranscribe?.(
      jsonResponse({
        transcript: "Hello Genie",
        language_code: "en-IN",
        language_probability: 0.8,
      }),
    );
    expect(await screen.findByText("How can I help?")).toBeTruthy();
  });

  it("submits the recording when the 25-second limit is reached", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        return jsonResponse({
          transcript: "Twenty five seconds",
          language_code: "en-IN",
          language_probability: 0.7,
        });
      }
      if (path === "/api/genie/chat") {
        return chatResponse("Twenty five seconds", "I heard you.");
      }
      if (path === "/api/genie/voice/speak") {
        return new Response(new Blob(["RIFF"], { type: "audio/wav" }), { status: 200 });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    recorderLimit?.();
    expect(await screen.findByText("I heard you.")).toBeTruthy();
  });

  it("shows a microphone permission error from the recorder", async () => {
    const { VoiceCaptureError } = await import("./voice/recorder");
    startMock.mockRejectedValueOnce(
      new VoiceCaptureError(
        "permission",
        "Microphone permission is required to talk to Genie. In Chrome, click the lock or tune icon at the left of the address bar, open Site settings, set Microphone to Allow, then use Retry microphone. You can still type to Genie.",
      ),
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input) === "/api/genie/voice/welcome") {
          return jsonResponse({
            greeting,
            language_code: "en-IN",
            speaker: "sanchita_en_companion",
            content_type: "audio/wav",
            audio_base64: "",
          });
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    expect(
      await screen.findByText(
        "Microphone permission is required to talk to Genie. In Chrome, click the lock or tune icon at the left of the address bar, open Site settings, set Microphone to Allow, then use Retry microphone. You can still type to Genie.",
      ),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry microphone" })).toBeTruthy();
    expect(screen.getByLabelText("Message")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Hold" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry microphone" }));
    await waitFor(() => {
      expect(startMock).toHaveBeenCalledTimes(2);
    });
  });

  it("plays streamed welcome audio and does not request it again after remount", async () => {
    const { playAudioResponse } = await import("./voice/playback");
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome/audio") {
        return new Response(new Blob(["ID3welcome"], { type: "audio/mpeg" }), {
          status: 200,
          headers: {
            "Content-Type": "audio/mpeg",
            "X-Welcome-Greeting": encodeURIComponent(greeting),
            "X-Voice-Speaker": "sanchita_en_companion",
          },
        });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    const first = render(<GeniePage />);
    expect(await screen.findByText(greeting)).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Play welcome" })).toBeTruthy();
    await waitFor(() => {
      expect(playAudioResponse).toHaveBeenCalled();
    });
    first.unmount();

    render(<GeniePage />);
    expect(await screen.findByText(greeting)).toBeTruthy();
    const streamCalls = fetchMock.mock.calls.filter(([path]) => String(path) === "/api/genie/voice/welcome/audio");
    const wavCalls = fetchMock.mock.calls.filter(([path]) => String(path) === "/api/genie/voice/welcome");
    expect(streamCalls).toHaveLength(1);
    expect(wavCalls).toHaveLength(0);
  });

  it("shows an empty-recording error without sending chat", async () => {
    const { VoiceCaptureError } = await import("./voice/recorder");
    stopMock.mockRejectedValueOnce(
      new VoiceCaptureError("empty", "No speech was recorded. Hold the microphone and try again."),
    );
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("No speech was recorded. Hold the microphone and try again.")).toBeTruthy();
    expect(fetchMock.mock.calls.some(([path]) => String(path) === "/api/genie/chat")).toBe(false);
  });

  it("shows a transcription failure without sending chat", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        return jsonResponse({ detail: "Voice service is unavailable" }, 503);
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("Genie is temporarily unavailable. Retry the same message later.")).toBeTruthy();
    expect(fetchMock.mock.calls.some(([path]) => String(path) === "/api/genie/chat")).toBe(false);
  });

  it("shows a network interruption without creating a second chat turn", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        throw new TypeError("Failed to fetch");
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("Could not reach the Twiggy API. Start the backend and try again.")).toBeTruthy();
    expect(fetchMock.mock.calls.some(([path]) => String(path) === "/api/genie/chat")).toBe(false);
  });

  it("switches TTS language across English and Telugu voice turns", async () => {
    const speakLanguages: string[] = [];
    let turn = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        turn += 1;
        if (turn === 1) {
          return jsonResponse({
            transcript: "I want a masala dosa",
            language_code: "en-IN",
            language_probability: 0.97,
          });
        }
        return jsonResponse({
          transcript: "ఒకటి చాలు",
          language_code: "te-IN",
          language_probability: 0.95,
        });
      }
      if (path === "/api/genie/chat") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { message?: string; language_code?: string };
        return chatResponse(body.message ?? "", body.language_code === "te-IN" ? "సరే." : "Sure.");
      }
      if (path === "/api/genie/voice/speak") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { language_code?: string };
        speakLanguages.push(body.language_code ?? "");
        return new Response(new Blob(["RIFF"], { type: "audio/wav" }), { status: 200 });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    expect(stopPlayback).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("Sure.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("సరే.")).toBeTruthy();
    expect(speakLanguages).toEqual(["en-IN", "te-IN"]);
  });

  it("does not let a typed English message inherit an earlier Telugu voice language", async () => {
    const chatLanguages: string[] = [];
    let turn = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        turn += 1;
        return jsonResponse({
          transcript: "ఒకటి చాలు",
          language_code: "te-IN",
          language_probability: 0.95,
        });
      }
      if (path === "/api/genie/chat") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { message?: string; language_code?: string };
        chatLanguages.push(body.language_code ?? "");
        return chatResponse(body.message ?? "", body.language_code === "te-IN" ? "సరే." : "Sure.");
      }
      if (path === "/api/genie/voice/speak") {
        return new Response(new Blob(["RIFF"], { type: "audio/wav" }), { status: 200 });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("సరే.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Show my cart." } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Sure.")).toBeTruthy();
    expect(chatLanguages).toEqual(["te-IN", "en-IN"]);
    expect(turn).toBe(1);
  });

  it("asks the user to say yes in English before placing an order", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        if (path === "/api/genie/voice/welcome") {
          return jsonResponse({
            greeting,
            language_code: "en-IN",
            speaker: "sanchita_en_companion",
            content_type: "audio/wav",
            audio_base64: "",
          });
        }
        if (path === "/api/genie/chat") {
          return jsonResponse({
            conversation_id: "conversation-preview",
            status: "ok",
            detail: "Genie replied",
            state: "awaiting_confirmation",
            messages: [
              { role: "user", content: "preview my cart" },
              {
                role: "assistant",
                content:
                  "Your order summary: 1 x Hyderabadi Chicken Biryani (Special). Restaurant: Tiffin Express 76. Delivery address: 12 MG Road. Total: ₹286. Shall I place your order? Reply yes to place this order, or no to stop. Say yes in English.",
              },
            ],
          });
        }
        return jsonResponse({ detail: "not found" }, 404);
      }),
    );

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "preview my cart" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText(/Say yes in English to place the order/)).toBeTruthy();
    expect(screen.getByText(/Tiffin Express 76/)).toBeTruthy();
  });

  it("shows a friendly message when speech recognition hears silence", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/genie/voice/welcome") {
        return jsonResponse({
          greeting,
          language_code: "en-IN",
          speaker: "sanchita_en_companion",
          content_type: "audio/wav",
          audio_base64: "",
        });
      }
      if (path === "/api/genie/voice/transcribe") {
        return jsonResponse({ detail: "No speech was recognized. Please speak again." }, 422);
      }
      return jsonResponse({ detail: "not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GeniePage />);
    await screen.findByText(greeting);
    fireEvent.click(screen.getByRole("button", { name: "Hold" }));
    await screen.findByRole("button", { name: "Stop" });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText("No speech was recognized. Please speak again.")).toBeTruthy();
    expect(fetchMock.mock.calls.some(([path]) => String(path) === "/api/genie/chat")).toBe(false);
  });
});
