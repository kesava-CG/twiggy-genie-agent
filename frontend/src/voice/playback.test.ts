/** @vitest-environment jsdom */

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  playAudioResponse,
  playAudioUrl,
  setPlaybackDiagnosticListener,
  stopPlayback,
} from "./playback";

class FakeAudio {
  listeners: Record<string, Array<() => void>> = {};
  play = vi.fn(async () => undefined);
  pause = vi.fn();
  load = vi.fn();
  removeAttribute = vi.fn();

  addEventListener(name: string, listener: () => void) {
    this.listeners[name] = [...(this.listeners[name] ?? []), listener];
  }

  removeEventListener(name: string, listener: () => void) {
    this.listeners[name] = (this.listeners[name] ?? []).filter((item) => item !== listener);
  }

  emit(name: string) {
    for (const listener of this.listeners[name] ?? []) {
      listener();
    }
  }
}

describe("audio playback", () => {
  afterEach(() => {
    setPlaybackDiagnosticListener(null);
    vi.unstubAllGlobals();
  });

  it("reports playback only after the audio ends", async () => {
    const audio = new FakeAudio();
    vi.stubGlobal(
      "Audio",
      vi.fn(function AudioMock() {
        return audio;
      }),
    );
    const pending = playAudioUrl("blob:reply");
    await Promise.resolve();
    audio.emit("ended");
    await expect(pending).resolves.toEqual({ played: true, blocked: false, cancelled: false });
  });

  it("does not treat a playback error as successful audio", async () => {
    const audio = new FakeAudio();
    vi.stubGlobal(
      "Audio",
      vi.fn(function AudioMock() {
        return audio;
      }),
    );
    const pending = playAudioUrl("blob:reply");
    await Promise.resolve();
    audio.emit("error");
    await expect(pending).resolves.toEqual({ played: false, blocked: true, cancelled: false });
  });

  it("cancels playback when a new recording starts", async () => {
    const audio = new FakeAudio();
    vi.stubGlobal(
      "Audio",
      vi.fn(function AudioMock() {
        return audio;
      }),
    );
    const pending = playAudioUrl("blob:reply");
    await Promise.resolve();
    stopPlayback();
    await expect(pending).resolves.toEqual({ played: false, blocked: false, cancelled: true });
    expect(audio.pause).toHaveBeenCalled();
  });

  it("records playback start, interruption, and decode errors", async () => {
    const events: string[] = [];
    setPlaybackDiagnosticListener((detail) => {
      events.push(detail.event);
    });
    const audio = new FakeAudio();
    vi.stubGlobal(
      "Audio",
      vi.fn(function AudioMock() {
        return audio;
      }),
    );
    const pending = playAudioUrl("blob:reply");
    await Promise.resolve();
    audio.emit("error");
    await pending;
    expect(events).toContain("start");
    expect(events).toContain("decode_error");

    const interrupted = playAudioUrl("blob:reply");
    await Promise.resolve();
    stopPlayback();
    await interrupted;
    expect(events).toContain("interrupted");
  });

  it("plays a completed response blob when streaming is unavailable", async () => {
    const audio = new FakeAudio();
    vi.stubGlobal(
      "Audio",
      vi.fn(function AudioMock() {
        return audio;
      }),
    );
    vi.stubGlobal("URL", {
      createObjectURL: vi.fn(() => "blob:stream"),
      revokeObjectURL: vi.fn(),
    });
    const response = new Response(new Blob(["ID3chunk-onechunk-two"], { type: "audio/mpeg" }), {
      status: 200,
      headers: { "Content-Type": "audio/mpeg" },
    });
    const pending = playAudioResponse(response);
    await vi.waitFor(() => {
      expect(audio.play).toHaveBeenCalled();
    });
    audio.emit("ended");
    await expect(pending).resolves.toMatchObject({
      played: true,
      cancelled: false,
      startedEarly: false,
    });
  });
});
