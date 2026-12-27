import {
  MAX_RECORDING_BYTES,
  MAX_RECORDING_SECONDS,
  MIN_RECORDING_SECONDS,
  TARGET_SAMPLE_RATE,
  capSamples,
  mixToMono,
  resampleMono,
  samplesRms,
  wavBlob,
  wavDurationSeconds,
} from "./wav";

const SILENCE_RMS = 0.01;

export type VoiceCaptureCode =
  | "permission"
  | "not_found"
  | "unavailable"
  | "unsupported_config"
  | "unsupported"
  | "empty"
  | "failed";

export const MICROPHONE_PERMISSION_MESSAGE =
  "Microphone permission is required to talk to Genie. In Chrome, click the lock or tune icon at the left of the address bar, open Site settings, set Microphone to Allow, then use Retry microphone. You can still type to Genie.";

export class VoiceCaptureError extends Error {
  readonly code: VoiceCaptureCode;

  constructor(code: VoiceCaptureCode, message: string) {
    super(message);
    this.name = "VoiceCaptureError";
    this.code = code;
  }
}

export interface VoiceRecorder {
  start: () => Promise<void>;
  stop: () => Promise<Blob>;
  cancel: () => void;
}

const PREFERRED_AUDIO: MediaTrackConstraints = {
  channelCount: 1,
  echoCancellation: true,
  noiseSuppression: true,
};

export function classifyMicrophoneError(caught: unknown): VoiceCaptureError {
  const name = errorName(caught);
  if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") {
    return new VoiceCaptureError("permission", MICROPHONE_PERMISSION_MESSAGE);
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return new VoiceCaptureError(
      "not_found",
      "No microphone was found. Connect a microphone and use Retry microphone. You can still type to Genie.",
    );
  }
  if (name === "NotReadableError" || name === "TrackStartError") {
    return new VoiceCaptureError(
      "unavailable",
      "The microphone is unavailable or already in use by another application. Close the other app and use Retry microphone. You can still type to Genie.",
    );
  }
  if (name === "OverconstrainedError" || name === "ConstraintNotSatisfiedError") {
    return new VoiceCaptureError(
      "unsupported_config",
      "This microphone does not support the requested recording settings. Use Retry microphone. You can still type to Genie.",
    );
  }
  return new VoiceCaptureError(
    "failed",
    "The microphone could not be started. Use Retry microphone, or type to Genie.",
  );
}

export function createVoiceRecorder(options?: { onLimit?: () => void }): VoiceRecorder {
  let stream: MediaStream | null = null;
  let context: AudioContext | null = null;
  let processor: ScriptProcessorNode | null = null;
  let source: MediaStreamAudioSourceNode | null = null;
  let mute: GainNode | null = null;
  let chunks: Float32Array[] = [];
  let stopTimer: number | null = null;
  let stopped: Promise<Blob> | null = null;

  async function start(): Promise<void> {
    cancel();
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new VoiceCaptureError(
        "unsupported",
        "This browser cannot record microphone audio. You can still type to Genie.",
      );
    }
    try {
      stream = await requestMicrophone();
    } catch (caught) {
      throw classifyMicrophoneError(caught);
    }

    const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextCtor) {
      release();
      throw new VoiceCaptureError(
        "unsupported",
        "This browser cannot prepare WAV recordings. You can still type to Genie.",
      );
    }
    context = new AudioContextCtor();
    source = context.createMediaStreamSource(stream);
    processor = context.createScriptProcessor(4096, 1, 1);
    chunks = [];
    processor.onaudioprocess = (event) => {
      chunks.push(new Float32Array(event.inputBuffer.getChannelData(0)));
    };
    mute = context.createGain();
    mute.gain.value = 0;
    source.connect(processor);
    processor.connect(mute);
    mute.connect(context.destination);
    stopTimer = window.setTimeout(() => {
      options?.onLimit?.();
    }, MAX_RECORDING_SECONDS * 1000);
  }

  async function stop(): Promise<Blob> {
    if (stopped) {
      return stopped;
    }
    stopped = finish();
    return stopped;
  }

  async function finish(): Promise<Blob> {
    const recordedRate = context?.sampleRate ?? TARGET_SAMPLE_RATE;
    const recorded = concat(chunks);
    release();
    if (recorded.length === 0) {
      throw new VoiceCaptureError("empty", "No speech was recorded. Hold the microphone and try again.");
    }
    const mono = resampleMono(mixToMono([recorded]), recordedRate, TARGET_SAMPLE_RATE);
    const capped = capSamples(mono, TARGET_SAMPLE_RATE);
    if (samplesRms(capped) < SILENCE_RMS) {
      throw new VoiceCaptureError("empty", "I did not hear any speech. Please speak again.");
    }
    let blob: Blob;
    try {
      blob = wavBlob(capped, TARGET_SAMPLE_RATE);
    } catch {
      throw new VoiceCaptureError("failed", "The recording is too large to send. Speak a shorter message.");
    }
    if (blob.size > MAX_RECORDING_BYTES) {
      throw new VoiceCaptureError("failed", "The recording is too large to send. Speak a shorter message.");
    }
    const duration = wavDurationSeconds(await blob.arrayBuffer());
    if (duration < MIN_RECORDING_SECONDS) {
      throw new VoiceCaptureError("empty", "The recording was too short. Speak a little longer and try again.");
    }
    if (duration > MAX_RECORDING_SECONDS + 0.05) {
      throw new VoiceCaptureError("failed", "The recording exceeded the 25-second limit.");
    }
    return blob;
  }

  function cancel(): void {
    release();
    chunks = [];
    stopped = null;
  }

  function release(): void {
    if (stopTimer !== null) {
      window.clearTimeout(stopTimer);
      stopTimer = null;
    }
    processor?.disconnect();
    source?.disconnect();
    mute?.disconnect();
    processor = null;
    source = null;
    mute = null;
    stream?.getTracks().forEach((track) => track.stop());
    stream = null;
    if (context) {
      void context.close();
      context = null;
    }
  }

  return { start, stop, cancel };
}

async function requestMicrophone(): Promise<MediaStream> {
  try {
    return await navigator.mediaDevices.getUserMedia({ audio: PREFERRED_AUDIO });
  } catch (caught) {
    if (errorName(caught) !== "OverconstrainedError" && errorName(caught) !== "ConstraintNotSatisfiedError") {
      throw caught;
    }
    return navigator.mediaDevices.getUserMedia({ audio: true });
  }
}

function errorName(caught: unknown): string {
  if (caught && typeof caught === "object" && "name" in caught && typeof caught.name === "string") {
    return caught.name;
  }
  return "";
}

function concat(parts: Float32Array[]): Float32Array {
  const length = parts.reduce((total, part) => total + part.length, 0);
  const merged = new Float32Array(length);
  let offset = 0;
  for (const part of parts) {
    merged.set(part, offset);
    offset += part.length;
  }
  return merged;
}

declare global {
  interface Window {
    webkitAudioContext?: typeof AudioContext;
  }
}
