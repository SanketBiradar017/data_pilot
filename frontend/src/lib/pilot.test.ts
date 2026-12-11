import { describe, expect, it } from "vitest";
import { applyStreamEvent, newRequestId, parseNdjson, type PilotEvent, type PilotMessage } from "./pilot";

const delta = (text: string): PilotEvent => ({ type: "delta", text });
const fin = (content: string): PilotEvent => ({ type: "final", message: { id: 7, role: "assistant", content }, conversation: { id: 1, title: "t", dataset_id: null, created_at: "", updated_at: "" } });
const user: PilotMessage = { id: "u1", role: "user", content: "hi" };

describe("parseNdjson", () => {
  it("returns complete events and keeps the unfinished tail", () => {
    const a = parseNdjson('{"type":"status","text":"x"}\n{"type":"delta","te');
    expect(a.events).toEqual([{ type: "status", text: "x" }]);
    expect(a.rest).toBe('{"type":"delta","te');
    const b = parseNdjson(a.rest + 'xt":"y"}\n');
    expect(b.events).toEqual([{ type: "delta", text: "y" }]);
    expect(b.rest).toBe("");
  });
  it("ignores blank lines and tolerates garbage", () => {
    expect(parseNdjson('\n\nnot json\n{"type":"delta","text":"ok"}\n').events).toEqual([{ type: "delta", text: "ok" }]);
  });
});

describe("applyStreamEvent", () => {
  it("the first chunk creates the assistant message and later chunks extend it", () => {
    let x = applyStreamEvent([user], "t", delta("Hello "));
    x = applyStreamEvent(x, "t", delta("world."));
    expect(x.map((m) => m.content)).toEqual(["hi", "Hello world."]);
    expect(x[1].streaming).toBe(true);
  });
  it("the final message replaces the streamed one, or is appended when nothing streamed", () => {
    const streamed = applyStreamEvent(applyStreamEvent([user], "t", delta("Hel")), "t", fin("Hello."));
    expect(streamed).toHaveLength(2);
    expect(streamed[1]).toMatchObject({ id: 7, content: "Hello.", role: "assistant" });
    expect(streamed[1].streaming).toBeUndefined();
    expect(applyStreamEvent([user], "t", fin("Done."))).toHaveLength(2);
  });
  it("is pure: calling the updater twice (React StrictMode) gives the same state as once", () => {
    const once = applyStreamEvent([user], "t", delta("A"));
    const twice = applyStreamEvent([user], "t", delta("A"));
    expect(twice).toEqual(once);
    expect(twice.filter((m) => m.role === "assistant")).toHaveLength(1);   // the bug: the first chunk could be lost entirely
  });
  it("ignores events that do not change messages and never mutates its input", () => {
    const input = [user];
    expect(applyStreamEvent(input, "t", { type: "status", text: "x" })).toBe(input);
    applyStreamEvent(input, "t", delta("z"));
    expect(input).toEqual([user]);
  });
});

describe("newRequestId", () => {
  it("is unique and header-safe", () => {
    const ids = new Set(Array.from({ length: 50 }, newRequestId));
    expect(ids.size).toBe(50);
    for (const i of ids) expect(i).toMatch(/^[a-z0-9]+$/i);
  });
});
