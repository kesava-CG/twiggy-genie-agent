import { describe, expect, it } from "vitest";
import {
  MAX_RECORDING_BYTES,
  MAX_RECORDING_SECONDS,
  TARGET_SAMPLE_RATE,
  capSamples,
  encodeWav,
  wavBlob,
  wavDurationSeconds,
} from "./wav";

function tone(seconds: number, sampleRate = TARGET_SAMPLE_RATE): Float32Array {
  const samples = new Float32Array(Math.round(seconds * sampleRate));
  for (let index = 0; index < samples.length; index += 1) {
    samples[index] = Math.sin((2 * Math.PI * 440 * index) / sampleRate) * 0.2;
  }
  return samples;
}

describe("WAV recording format", () => {
  it("writes mono 16 kHz 16-bit PCM with independently readable duration", () => {
    const buffer = encodeWav(tone(0.5), TARGET_SAMPLE_RATE);
    const view = new DataView(buffer);
    const ascii = (offset: number, length: number) =>
      String.fromCharCode(...Array.from({ length }, (_, index) => view.getUint8(offset + index)));

    expect(ascii(0, 4)).toBe("RIFF");
    expect(ascii(8, 4)).toBe("WAVE");
    expect(view.getUint16(20, true)).toBe(1);
    expect(view.getUint16(22, true)).toBe(1);
    expect(view.getUint32(24, true)).toBe(16000);
    expect(view.getUint16(34, true)).toBe(16);
    expect(wavDurationSeconds(buffer)).toBeCloseTo(0.5, 3);
    expect(buffer.byteLength).toBeLessThan(MAX_RECORDING_BYTES);
  });

  it("caps recordings at 25 seconds and stays under 2 MB", () => {
    const capped = capSamples(tone(30), TARGET_SAMPLE_RATE);
    const blob = wavBlob(capped, TARGET_SAMPLE_RATE);
    expect(capped.length).toBe(MAX_RECORDING_SECONDS * TARGET_SAMPLE_RATE);
    expect(blob.size).toBeLessThanOrEqual(MAX_RECORDING_BYTES);
    expect(blob.type).toBe("audio/wav");
  });
});
