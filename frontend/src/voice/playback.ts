export interface PlaybackResult {
  played: boolean;
  blocked: boolean;
  cancelled: boolean;
}

export interface StreamPlaybackResult extends PlaybackResult {
  audio: Blob | null;
  startedEarly: boolean;
}

export type PlaybackDiagnosticEvent =
  | "start"
  | "interrupted"
  | "error"
  | "unexpected_end"
  | "decode_error";

export interface PlaybackDiagnostic {
  event: PlaybackDiagnosticEvent;
  mode?: "url" | "mse" | "blob";
  detail?: string;
}

let currentAudio: HTMLAudioElement | null = null;
let cancelWait: (() => void) | null = null;
let currentReader: ReadableStreamDefaultReader<Uint8Array> | null = null;
let diagnosticListener: ((detail: PlaybackDiagnostic) => void) | null = null;

export function setPlaybackDiagnosticListener(
  listener: ((detail: PlaybackDiagnostic) => void) | null,
): void {
  diagnosticListener = listener;
}

export function wavUrlFromBase64(audioBase64: string): string {
  return audioUrlFromBase64(audioBase64, "audio/wav");
}

export function audioUrlFromBase64(audioBase64: string, contentType = "audio/wav"): string {
  const binary = atob(audioBase64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return URL.createObjectURL(new Blob([bytes], { type: contentType || "audio/wav" }));
}

export function stopPlayback(): void {
  if (cancelWait) {
    cancelWait();
    cancelWait = null;
  }
  if (currentReader) {
    void currentReader.cancel().catch(() => undefined);
    currentReader = null;
  }
  if (currentAudio) {
    currentAudio.pause();
    currentAudio.removeAttribute("src");
    currentAudio.load();
    currentAudio = null;
    notePlayback({ event: "interrupted", detail: "Playback stopped for a newer voice action." });
  }
}

export async function playAudioUrl(url: string): Promise<PlaybackResult> {
  stopPlayback();
  const audio = new Audio(url);
  currentAudio = audio;
  try {
    await audio.play();
    notePlayback({ event: "start", mode: "url" });
  } catch (caught) {
    if (currentAudio === audio) {
      currentAudio = null;
    }
    notePlayback({
      event: "error",
      mode: "url",
      detail: caught instanceof Error ? caught.message : "Playback was blocked.",
    });
    return { played: false, blocked: true, cancelled: false };
  }
  const finished = await waitForEnd(audio, "url");
  if (currentAudio === audio) {
    currentAudio = null;
  }
  if (finished === "cancelled") {
    return { played: false, blocked: false, cancelled: true };
  }
  return finished === "ended"
    ? { played: true, blocked: false, cancelled: false }
    : { played: false, blocked: true, cancelled: false };
}

export async function playAudioResponse(response: Response): Promise<StreamPlaybackResult> {
  stopPlayback();
  const contentType = response.headers.get("Content-Type") || "audio/mpeg";
  const mime = contentType.split(";")[0]?.trim() || "audio/mpeg";
  if (response.body && canStream(mime)) {
    return playWithMediaSource(response.body, mime);
  }
  const blob = await response.blob();
  if (blob.size === 0) {
    notePlayback({ event: "unexpected_end", mode: "blob", detail: "The audio response was empty." });
    return { played: false, blocked: true, cancelled: false, audio: blob, startedEarly: false };
  }
  const url = URL.createObjectURL(blob);
  try {
    const played = await playAudioUrl(url);
    return { ...played, audio: blob, startedEarly: false };
  } finally {
    URL.revokeObjectURL(url);
  }
}

function canStream(mime: string): boolean {
  return typeof MediaSource !== "undefined" && MediaSource.isTypeSupported(mime);
}

async function playWithMediaSource(
  body: ReadableStream<Uint8Array>,
  mime: string,
): Promise<StreamPlaybackResult> {
  const mediaSource = new MediaSource();
  const url = URL.createObjectURL(mediaSource);
  const audio = new Audio(url);
  currentAudio = audio;
  const chunks: BlobPart[] = [];
  let startedEarly = false;
  let cancelled = false;

  const opened = new Promise<SourceBuffer>((resolve, reject) => {
    mediaSource.addEventListener(
      "sourceopen",
      () => {
        try {
          resolve(mediaSource.addSourceBuffer(mime));
        } catch (error) {
          reject(error);
        }
      },
      { once: true },
    );
    mediaSource.addEventListener(
      "error",
      () => {
        reject(new Error("MediaSource failed"));
      },
      { once: true },
    );
  });

  try {
    const sourceBuffer = await opened;
    const reader = body.getReader();
    currentReader = reader;
    let playStarted = false;

    const append = (chunk: Uint8Array) =>
      new Promise<void>((resolve, reject) => {
        const onUpdate = () => {
          sourceBuffer.removeEventListener("updateend", onUpdate);
          sourceBuffer.removeEventListener("error", onError);
          resolve();
        };
        const onError = () => {
          sourceBuffer.removeEventListener("updateend", onUpdate);
          sourceBuffer.removeEventListener("error", onError);
          reject(new Error("Audio buffer failed"));
        };
        sourceBuffer.addEventListener("updateend", onUpdate);
        sourceBuffer.addEventListener("error", onError);
        const payload = chunk.buffer.slice(chunk.byteOffset, chunk.byteOffset + chunk.byteLength);
        sourceBuffer.appendBuffer(payload as ArrayBuffer);
      });

    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      if (!value || value.byteLength === 0) {
        continue;
      }
      const copy = new Uint8Array(value.byteLength);
      copy.set(value);
      chunks.push(copy);
      await append(copy);
      if (!playStarted) {
        try {
          await audio.play();
          playStarted = true;
          startedEarly = true;
          notePlayback({ event: "start", mode: "mse" });
        } catch (caught) {
          if (currentAudio === audio) {
            currentAudio = null;
          }
          URL.revokeObjectURL(url);
          notePlayback({
            event: "error",
            mode: "mse",
            detail: caught instanceof Error ? caught.message : "Playback was blocked.",
          });
          return {
            played: false,
            blocked: true,
            cancelled: false,
            audio: new Blob(chunks, { type: mime }),
            startedEarly: false,
          };
        }
      }
    }
    if (chunks.length === 0) {
      URL.revokeObjectURL(url);
      notePlayback({ event: "unexpected_end", mode: "mse", detail: "The audio stream ended before any audio arrived." });
      return { played: false, blocked: true, cancelled: false, audio: null, startedEarly: false };
    }
    if (mediaSource.readyState === "open") {
      mediaSource.endOfStream();
    }
    const blob = new Blob(chunks, { type: mime });
    if (!playStarted) {
      URL.revokeObjectURL(url);
      const fallbackUrl = URL.createObjectURL(blob);
      try {
        const played = await playAudioUrl(fallbackUrl);
        return { ...played, audio: blob, startedEarly: false };
      } finally {
        URL.revokeObjectURL(fallbackUrl);
      }
    }
    const finished = await waitForEnd(audio, "mse");
    if (currentAudio === audio) {
      currentAudio = null;
    }
    URL.revokeObjectURL(url);
    if (finished === "cancelled") {
      cancelled = true;
      return { played: false, blocked: false, cancelled: true, audio: blob, startedEarly };
    }
    return finished === "ended"
      ? { played: true, blocked: false, cancelled: false, audio: blob, startedEarly }
      : { played: false, blocked: true, cancelled: false, audio: blob, startedEarly };
  } catch (caught) {
    cancelled = currentAudio !== audio;
    URL.revokeObjectURL(url);
    if (cancelled) {
      notePlayback({ event: "interrupted", mode: "mse" });
      return { played: false, blocked: false, cancelled: true, audio: null, startedEarly };
    }
    notePlayback({
      event: "decode_error",
      mode: "mse",
      detail: caught instanceof Error ? caught.message : "The browser could not decode the audio stream.",
    });
    return { played: false, blocked: true, cancelled: false, audio: null, startedEarly };
  } finally {
    if (currentReader) {
      currentReader = null;
    }
  }
}

function waitForEnd(
  audio: HTMLAudioElement,
  mode: "url" | "mse" | "blob",
): Promise<"ended" | "error" | "cancelled"> {
  return new Promise((resolve) => {
    const finish = (result: "ended" | "error" | "cancelled") => {
      audio.removeEventListener("ended", onEnded);
      audio.removeEventListener("error", onError);
      if (cancelWait === onCancel) {
        cancelWait = null;
      }
      resolve(result);
    };
    const onEnded = () => {
      if (audio.currentTime === 0 && audio.duration === 0) {
        notePlayback({ event: "unexpected_end", mode, detail: "Playback ended before audio advanced." });
      }
      finish("ended");
    };
    const onError = () => {
      notePlayback({
        event: "decode_error",
        mode,
        detail: audio.error?.message || "The browser reported an audio decoding error.",
      });
      finish("error");
    };
    const onCancel = () => {
      notePlayback({ event: "interrupted", mode });
      finish("cancelled");
    };
    cancelWait = onCancel;
    audio.addEventListener("ended", onEnded);
    audio.addEventListener("error", onError);
  });
}

function notePlayback(detail: PlaybackDiagnostic): void {
  console.info("voice-playback", detail.event, detail.mode ?? "", detail.detail ?? "");
  diagnosticListener?.(detail);
}
