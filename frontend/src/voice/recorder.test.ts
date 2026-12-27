/** @vitest-environment jsdom */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VoiceCaptureError, createVoiceRecorder } from "./recorder";
import { wavDurationSeconds } from "./wav";

class FakeTrack {
  stopped = false;
  stop() {
    this.stopped = true;
  }
}

class FakeStream {
  tracks = [new FakeTrack()];
  getTracks() {
    return this.tracks;
  }
}

class FakeAudioContext {
  static last: FakeAudioContext | null = null;
  sampleRate = 48000;
  destination = {};
  processor: { onaudioprocess: ((event: { inputBuffer: { getChannelData: (channel: number) => Float32Array } }) => void) | null; connect: () => void; disconnect: () => void } | null = null;

  constructor() {
    FakeAudioContext.last = this;
  }

  createMediaStreamSource() {
    return { connect() {}, disconnect() {} };
  }

  createScriptProcessor() {
    this.processor = {
      onaudioprocess: null,
      connect() {},
      disconnect() {},
    };
    return this.processor;
  }

  createGain() {
    return { gain: { value: 1 }, connect() {}, disconnect() {} };
  }

  close() {
    return Promise.resolve();
  }
}

function emitSpeech(seconds: number) {
  const context = FakeAudioContext.last;
  if (!context?.processor?.onaudioprocess) {
    throw new Error("Recorder is not capturing");
  }
  const samples = new Float32Array(Math.round(seconds * context.sampleRate));
  samples.fill(0.1);
  context.processor.onaudioprocess({
    inputBuffer: {
      getChannelData: () => samples,
    },
  });
}

describe("voice recorder", () => {
  let stream: FakeStream;

  beforeEach(() => {
    stream = new FakeStream();
    FakeAudioContext.last = null;
    vi.stubGlobal("AudioContext", FakeAudioContext);
    vi.stubGlobal(
      "navigator",
      {
        mediaDevices: {
          getUserMedia: vi.fn(async () => stream),
        },
      },
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("records after microphone permission is granted", async () => {
    const recorder = createVoiceRecorder();
    await recorder.start();
    emitSpeech(0.4);
    const blob = await recorder.stop();
    const duration = wavDurationSeconds(await blob.arrayBuffer());
    expect(blob.type).toBe("audio/wav");
    expect(duration).toBeGreaterThan(0.25);
    expect(stream.tracks[0].stopped).toBe(true);
  });

  it("reports a denied microphone permission", async () => {
    const getUserMedia = vi.fn(async () => {
      throw new DOMException("Permission denied", "NotAllowedError");
    });
    vi.stubGlobal("navigator", {
      mediaDevices: { getUserMedia },
    });
    const recorder = createVoiceRecorder();
    await expect(recorder.start()).rejects.toMatchObject({
      name: "VoiceCaptureError",
      code: "permission",
    } satisfies Partial<VoiceCaptureError>);
    expect(getUserMedia).toHaveBeenCalledTimes(1);
  });

  it("reports a missing microphone separately from a permission denial", async () => {
    vi.stubGlobal("navigator", {
      mediaDevices: {
        getUserMedia: vi.fn(async () => {
          throw new DOMException("Requested device not found", "NotFoundError");
        }),
      },
    });
    const recorder = createVoiceRecorder();
    await expect(recorder.start()).rejects.toMatchObject({ code: "not_found" });
  });

  it("reports an occupied microphone", async () => {
    vi.stubGlobal("navigator", {
      mediaDevices: {
        getUserMedia: vi.fn(async () => {
          throw new DOMException("Could not start audio source", "NotReadableError");
        }),
      },
    });
    const recorder = createVoiceRecorder();
    await expect(recorder.start()).rejects.toMatchObject({ code: "unavailable" });
  });

  it("retries once with simpler constraints when the preferred microphone settings are unsupported", async () => {
    const getUserMedia = vi.fn(async (constraints: MediaStreamConstraints) => {
      if (constraints.audio !== true) {
        throw new DOMException("Constraints not satisfied", "OverconstrainedError");
      }
      return stream;
    });
    vi.stubGlobal("navigator", {
      mediaDevices: { getUserMedia },
    });
    const recorder = createVoiceRecorder();
    await recorder.start();
    expect(getUserMedia).toHaveBeenCalledTimes(2);
    recorder.cancel();
    expect(stream.tracks[0].stopped).toBe(true);
  });

  it("reports unsupported microphone settings when the simple fallback also fails", async () => {
    vi.stubGlobal("navigator", {
      mediaDevices: {
        getUserMedia: vi.fn(async () => {
          throw new DOMException("Constraints not satisfied", "OverconstrainedError");
        }),
      },
    });
    const recorder = createVoiceRecorder();
    await expect(recorder.start()).rejects.toMatchObject({ code: "unsupported_config" });
  });

  it("reports an unsupported browser recording API", async () => {
    vi.stubGlobal("navigator", {});
    const recorder = createVoiceRecorder();
    await expect(recorder.start()).rejects.toMatchObject({ code: "unsupported" });
  });

  it("rejects a silent recording", async () => {
    const recorder = createVoiceRecorder();
    await recorder.start();
    const context = FakeAudioContext.last;
    if (!context?.processor?.onaudioprocess) {
      throw new Error("Recorder is not capturing");
    }
    context.processor.onaudioprocess({
      inputBuffer: {
        getChannelData: () => new Float32Array(Math.round(0.4 * context.sampleRate)),
      },
    });
    await expect(recorder.stop()).rejects.toMatchObject({
      code: "empty",
    });
  });

  it("rejects an empty recording", async () => {
    const recorder = createVoiceRecorder();
    await recorder.start();
    await expect(recorder.stop()).rejects.toMatchObject({
      code: "empty",
    });
    expect(stream.tracks[0].stopped).toBe(true);
  });

  it("stops capturing at the 25-second limit", async () => {
    vi.useFakeTimers();
    const onLimit = vi.fn();
    const recorder = createVoiceRecorder({ onLimit });
    await recorder.start();
    emitSpeech(1);
    await vi.advanceTimersByTimeAsync(25000);
    expect(onLimit).toHaveBeenCalledTimes(1);
    const blob = await recorder.stop();
    const duration = wavDurationSeconds(await blob.arrayBuffer());
    expect(duration).toBeLessThanOrEqual(25.05);
    expect(stream.tracks[0].stopped).toBe(true);
  });
});
