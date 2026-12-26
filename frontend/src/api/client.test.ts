import { describe, expect, it } from "vitest";
import { ApiError, formatApiDetail, genieErrorMessage, newIdempotencyKey } from "./client";

describe("formatApiDetail", () => {
  it("returns a commerce detail string", () => {
    expect(formatApiDetail("Invalid email or password")).toBe("Invalid email or password");
  });

  it("joins FastAPI validation messages", () => {
    expect(
      formatApiDetail([
        { loc: ["body", "password"], msg: "String should have at least 8 characters" },
      ]),
    ).toBe("password: String should have at least 8 characters");
  });

  it("falls back when the payload has no usable detail", () => {
    expect(formatApiDetail(null)).toBe("Request failed");
  });
});

describe("newIdempotencyKey", () => {
  it("matches the backend Idempotency-Key pattern", () => {
    expect(newIdempotencyKey()).toMatch(/^[A-Za-z0-9._:-]{8,128}$/);
  });
});

describe("genieErrorMessage", () => {
  it("explains a temporary quota failure", () => {
    expect(genieErrorMessage(new ApiError(503, "Genie is unavailable", "gemini_rate_limit"))).toBe(
      "Genie is temporarily unavailable because the model quota is exhausted. Retry the same message later.",
    );
  });
});
