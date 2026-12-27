export const TARGET_SAMPLE_RATE = 16000;
export const MAX_RECORDING_SECONDS = 25;
export const MAX_RECORDING_BYTES = 2_000_000;
export const MIN_RECORDING_SECONDS = 0.25;

export function encodeWav(samples: Float32Array, sampleRate = TARGET_SAMPLE_RATE): ArrayBuffer {
  const capped = capSamples(samples, sampleRate);
  const buffer = new ArrayBuffer(44 + capped.length * 2);
  const view = new DataView(buffer);
  writeAscii(view, 0, "RIFF");
  view.setUint32(4, 36 + capped.length * 2, true);
  writeAscii(view, 8, "WAVE");
  writeAscii(view, 12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeAscii(view, 36, "data");
  view.setUint32(40, capped.length * 2, true);
  let offset = 44;
  for (const sample of capped) {
    const clipped = Math.max(-1, Math.min(1, sample));
    view.setInt16(offset, clipped < 0 ? clipped * 0x8000 : clipped * 0x7fff, true);
    offset += 2;
  }
  return buffer;
}

export function wavDurationSeconds(buffer: ArrayBuffer): number {
  if (buffer.byteLength < 44) {
    throw new Error("WAV audio is incomplete");
  }
  const view = new DataView(buffer);
  const sampleRate = view.getUint32(24, true);
  const channels = view.getUint16(22, true);
  const bits = view.getUint16(34, true);
  const dataSize = view.getUint32(40, true);
  const byteRate = sampleRate * channels * (bits / 8);
  if (!byteRate) {
    throw new Error("WAV duration could not be read");
  }
  return dataSize / byteRate;
}

export function resampleMono(input: Float32Array, fromRate: number, toRate = TARGET_SAMPLE_RATE): Float32Array {
  if (fromRate === toRate) {
    return input;
  }
  if (fromRate <= 0 || toRate <= 0 || input.length === 0) {
    return new Float32Array();
  }
  const ratio = fromRate / toRate;
  const length = Math.max(1, Math.round(input.length / ratio));
  const output = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    const source = index * ratio;
    const left = Math.floor(source);
    const right = Math.min(left + 1, input.length - 1);
    const weight = source - left;
    output[index] = input[left] * (1 - weight) + input[right] * weight;
  }
  return output;
}

export function mixToMono(channels: Float32Array[]): Float32Array {
  if (channels.length === 0) {
    return new Float32Array();
  }
  if (channels.length === 1) {
    return channels[0];
  }
  const length = channels[0].length;
  const mixed = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    let total = 0;
    for (const channel of channels) {
      total += channel[index] ?? 0;
    }
    mixed[index] = total / channels.length;
  }
  return mixed;
}

export function capSamples(samples: Float32Array, sampleRate = TARGET_SAMPLE_RATE): Float32Array {
  const maxSamples = Math.floor(MAX_RECORDING_SECONDS * sampleRate);
  return samples.length > maxSamples ? samples.slice(0, maxSamples) : samples;
}

export function samplesRms(samples: Float32Array): number {
  if (samples.length === 0) {
    return 0;
  }
  let total = 0;
  for (const sample of samples) {
    total += sample * sample;
  }
  return Math.sqrt(total / samples.length);
}

export function wavBlob(samples: Float32Array, sampleRate = TARGET_SAMPLE_RATE): Blob {
  const buffer = encodeWav(samples, sampleRate);
  if (buffer.byteLength > MAX_RECORDING_BYTES) {
    throw new Error("The recording is too large to send.");
  }
  return new Blob([buffer], { type: "audio/wav" });
}

function writeAscii(view: DataView, offset: number, value: string): void {
  for (let index = 0; index < value.length; index += 1) {
    view.setUint8(offset + index, value.charCodeAt(index));
  }
}
