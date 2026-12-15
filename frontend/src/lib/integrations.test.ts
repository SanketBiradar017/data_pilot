import { describe, expect, it } from "vitest";
import { googleResultMessage, intervalLabel, statusTone } from "./integrations";

describe("integrations helpers", () => {
  it("maps OAuth callback results to messages", () => {
    expect(googleResultMessage(null)).toBeNull();
    expect(googleResultMessage("connected")?.tone).toBe("ok");
    for (const c of ["denied", "invalid_state", "failed", "weird"]) expect(googleResultMessage(c)?.tone).toBe("error");
  });
  it("labels intervals and statuses", () => {
    expect(intervalLabel("15m")).toBe("Every 15 minutes");
    expect(intervalLabel("1M")).toBe("Monthly");
    expect(statusTone("failed")).toBe("red");
    expect(statusTone("retrying")).toBe("amber");
    expect(statusTone("unchanged")).toBe("slate");
  });
});
