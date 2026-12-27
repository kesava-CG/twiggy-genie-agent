import { describe, expect, it } from "vitest";
import {
  replySpeechLanguage,
  resolveTurnLanguage,
  speechLanguage,
  typedLanguage,
} from "./language";

describe("turn language", () => {
  it("uses the current transcript instead of stale metadata", () => {
    expect(speechLanguage("te-IN", "I want chicken biryani.")).toBe("en-IN");
    expect(speechLanguage("en-IN", "నాకు చికెన్ బిర్యానీ కావాలి")).toBe("te-IN");
    expect(speechLanguage("te-IN", "నాకు special biryani కావాలి")).toBe("te-IN");
    expect(typedLanguage("Show my cart.")).toBe("en-IN");
    expect(typedLanguage("నాకు దోశ కావాలి")).toBe("te-IN");
    expect(resolveTurnLanguage("naku dosa kavali", "en-IN")).toBe("te-IN");
  });

  it("selects TTS language from the actual reply", () => {
    expect(replySpeechLanguage("Would you prefer special?", "te-IN")).toBe("en-IN");
    expect(replySpeechLanguage("ఎన్ని పోర్షన్లు కావాలి?", "en-IN")).toBe("te-IN");
    expect(replySpeechLanguage("దయచేసి Hyderabadi Chicken Biryani ఎంచుకోండి.")).toBe("te-IN");
  });
});
