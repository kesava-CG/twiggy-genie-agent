export type SpeechLanguage = "en-IN" | "te-IN";

const TELUGU = /[\u0C00-\u0C7F]/;
const LATIN_WORD = /[A-Za-z]{2,}/;
const TOKEN = /[A-Za-z]+/g;
const ENGLISH_HINTS = new Set([
  "i",
  "want",
  "the",
  "a",
  "an",
  "please",
  "show",
  "my",
  "cart",
  "order",
  "find",
  "what",
  "would",
  "like",
  "just",
  "one",
  "portion",
  "hello",
  "hi",
  "yes",
  "no",
  "thanks",
  "thank",
  "preview",
  "place",
  "how",
  "many",
  "which",
  "restaurant",
  "menu",
  "available",
]);
const ROMAN_TELUGU = new Set([
  "naku",
  "naaku",
  "kavali",
  "kaavali",
  "kaavaali",
  "undi",
  "unnadi",
  "cheyyi",
  "chey",
  "cheyandi",
  "cheyyandi",
  "cheyyava",
  "chestava",
  "cheyyali",
  "emi",
  "emiti",
  "entha",
  "ikkada",
  "ippudu",
  "tinali",
  "tinalani",
  "ivvandi",
  "cheppandi",
  "enduku",
  "ela",
  "ekkada",
  "meeru",
  "nenu",
  "manaki",
  "maaku",
  "oka",
  "okati",
  "rendu",
  "chalu",
  "chaalu",
  "sare",
  "avunu",
  "vaddu",
  "cheyava",
  "pampandi",
  "ivvu",
]);

function tokens(text: string): string[] {
  return text.match(TOKEN)?.map((token) => token.toLowerCase()) ?? [];
}

function romanizedTelugu(text: string): boolean {
  return tokens(text).some((token) => ROMAN_TELUGU.has(token));
}

function clearlyEnglish(text: string): boolean {
  if (TELUGU.test(text) || romanizedTelugu(text)) {
    return false;
  }
  return tokens(text).some((token) => ENGLISH_HINTS.has(token));
}

export function isCodeMixed(text: string): boolean {
  return TELUGU.test(text) && LATIN_WORD.test(text);
}

export function resolveTurnLanguage(message: string, languageCode?: string | null): SpeechLanguage {
  if (TELUGU.test(message) || romanizedTelugu(message)) {
    return "te-IN";
  }
  if (clearlyEnglish(message)) {
    return "en-IN";
  }
  if (languageCode === "te-IN") {
    return "te-IN";
  }
  return "en-IN";
}

export function speechLanguage(languageCode: string | null | undefined, transcript: string): SpeechLanguage {
  return resolveTurnLanguage(transcript, languageCode);
}

export function typedLanguage(message: string): SpeechLanguage {
  return resolveTurnLanguage(message, null);
}

export function replySpeechLanguage(reply: string, requested?: string | null): SpeechLanguage {
  const teluguChars = reply.match(/[\u0C00-\u0C7F]/g)?.length ?? 0;
  const latinChars = reply.match(/[A-Za-z]/g)?.length ?? 0;
  if (teluguChars && latinChars) {
    const teluguShare = teluguChars / (teluguChars + latinChars);
    return teluguChars >= 8 || teluguShare >= 0.28 ? "te-IN" : "en-IN";
  }
  if (teluguChars) {
    return "te-IN";
  }
  if (latinChars) {
    return "en-IN";
  }
  if ((requested === "te-IN" || requested === "en-IN") && !reply.trim()) {
    return requested;
  }
  return "en-IN";
}
