import { describe, it, expect } from "vitest";
import { errorDetailCode, errorDetailMessage } from "./error-detail";

describe("errorDetailMessage", () => {
  const fallback = "Request failed with status 403";

  it("returns a string detail as-is", () => {
    expect(errorDetailMessage("Invalid credentials", fallback)).toBe("Invalid credentials");
  });

  it("unwraps a structured {code, message} detail (regression #2807)", () => {
    const detail = {
      code: "subscription_required",
      message: "An active subscription is required to access this content.",
    };
    const message = errorDetailMessage(detail, fallback);
    expect(message).toBe("An active subscription is required to access this content.");
    expect(message).not.toContain("[object Object]");
  });

  it("joins FastAPI 422 validation messages", () => {
    const detail = [
      { loc: ["body", "email"], msg: "value is not a valid email address", type: "value_error" },
      { loc: ["body", "name"], msg: "Field required", type: "missing" },
    ];
    expect(errorDetailMessage(detail, fallback)).toBe(
      "value is not a valid email address; Field required",
    );
  });

  it.each([
    ["undefined", undefined],
    ["null", null],
    ["empty string", ""],
    ["object without message", { code: "x" }],
    ["array without msg", [{ loc: ["body"] }]],
    ["number", 42],
  ])("falls back for %s", (_label, detail) => {
    expect(errorDetailMessage(detail, fallback)).toBe(fallback);
  });
});

describe("errorDetailCode", () => {
  it("reads `code`", () => {
    expect(errorDetailCode({ code: "subscription_required", message: "m" })).toBe(
      "subscription_required",
    );
  });

  it("falls back to `error`", () => {
    expect(errorDetailCode({ error: "flashcard_fetch_failed", message: "m" })).toBe(
      "flashcard_fetch_failed",
    );
  });

  it.each([["string", "nope"], ["array", [{ msg: "x" }]], ["null", null], ["undefined", undefined]])(
    "is undefined for %s",
    (_label, detail) => {
      expect(errorDetailCode(detail)).toBeUndefined();
    },
  );
});
