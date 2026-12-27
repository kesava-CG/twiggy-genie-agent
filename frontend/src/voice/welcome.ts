import { welcomeGenie, welcomeGenieAudio } from "../api/client";
import type { VoiceWelcomeResponse } from "../api/types";
import {
  clearWelcomeState,
  readWelcomeAudio,
  readWelcomeContentType,
  readWelcomeState,
  readWelcomeText,
  writeWelcomeAudio,
  writeWelcomeState,
  writeWelcomeText,
} from "../session";

let cachedWelcome: VoiceWelcomeResponse | null = null;
let welcomeRequest: Promise<VoiceWelcomeResponse> | null = null;
let welcomeAudioRequest: Promise<Response> | null = null;

export function resetWelcomeCache(): void {
  cachedWelcome = null;
  welcomeRequest = null;
  welcomeAudioRequest = null;
}

export function storedWelcome(): VoiceWelcomeResponse | null {
  if (readWelcomeState() !== "shown") {
    return null;
  }
  const greeting = readWelcomeText();
  if (!greeting) {
    return null;
  }
  const contentType = readWelcomeContentType();
  return {
    greeting,
    language_code: "en-IN",
    speaker: "",
    content_type: contentType === "audio/mpeg" ? "audio/mpeg" : "audio/wav",
    audio_base64: readWelcomeAudio() ?? "",
  };
}

export function fetchWelcomeOnce(): Promise<VoiceWelcomeResponse> {
  const stored = storedWelcome();
  if (stored) {
    return Promise.resolve(stored);
  }
  if (cachedWelcome && readWelcomeState() !== "shown") {
    return Promise.resolve(cachedWelcome);
  }
  if (!welcomeRequest) {
    welcomeRequest = welcomeGenie()
      .then((response) => {
        cachedWelcome = response;
        return response;
      })
      .finally(() => {
        welcomeRequest = null;
      });
  }
  return welcomeRequest;
}

export async function fetchWelcomeAudioOnce(): Promise<Response> {
  if (!welcomeAudioRequest) {
    welcomeAudioRequest = welcomeGenieAudio().finally(() => {
      welcomeAudioRequest = null;
    });
  }
  const response = await welcomeAudioRequest;
  return response.clone();
}

export function markWelcomeShown(greeting: string, audioBase64 = "", contentType = "audio/wav"): void {
  writeWelcomeText(greeting);
  writeWelcomeAudio(audioBase64, contentType);
  writeWelcomeState("shown");
}

export function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = typeof reader.result === "string" ? reader.result : "";
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.onerror = () => reject(reader.error ?? new Error("Welcome audio could not be stored."));
    reader.readAsDataURL(blob);
  });
}

export function forgetWelcome(): void {
  resetWelcomeCache();
  clearWelcomeState();
}
