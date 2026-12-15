/** Client for the AI Pilot (/api/v1/assistant): conversations, the NDJSON chat stream, and confirmation of risky actions. */
import { api, API_BASE, tokenStore } from "../api/client";
import type { ChartSpec } from "./types";

export type UiAction =
  | { type: "navigate"; to: string }
  | { type: "theme"; value: "light" | "dark" | "system" }
  | { type: "download"; report_id: number; format: string; title: string }
  | { type: "refresh"; what: string };
export interface PilotAction { id: string; tool: string; summary: string; expires_in_minutes?: number }
export interface PilotPayload {
  tool?: string; ui?: UiAction[]; links?: { label: string; to: string }[]; charts?: ChartSpec[]; action?: PilotAction; analysis_id?: number;
  result_columns?: string[]; result_rows?: Record<string, any>[]; sql?: string; recommendations?: string[]; report_id?: number;
}
export interface PilotMessage { id: number | string; role: "user" | "assistant"; content: string; payload?: PilotPayload; created_at?: string; streaming?: boolean; error?: boolean }
export interface PilotConversation { id: number; title: string; dataset_id: number | null; created_at: string; updated_at: string }
export type PilotEvent =
  | { type: "start"; conversation: PilotConversation; user_message: PilotMessage }
  | { type: "status"; text: string }
  | { type: "delta"; text: string }
  | { type: "final"; message: PilotMessage; conversation: PilotConversation }
  | { type: "error"; message: string; status?: number };

/** Split a growing NDJSON text buffer into complete events and the unfinished remainder. */
export function parseNdjson(buffer: string): { events: PilotEvent[]; rest: string } {
  const lines = buffer.split("\n");
  const rest = lines.pop() ?? "";
  const events: PilotEvent[] = [];
  for (const l of lines) {
    if (!l.trim()) continue;
    try { events.push(JSON.parse(l) as PilotEvent); } catch { /* a torn line never reaches here: only complete lines are parsed */ }
  }
  return { events, rest };
}

export const pilotApi = {
  conversations: () => api.get<PilotConversation[]>("/assistant/conversations"),
  conversation: (id: number) => api.get<PilotConversation & { messages: PilotMessage[]; pending: PilotAction | null }>(`/assistant/conversations/${id}`),
  remove: (id: number) => api.del(`/assistant/conversations/${id}`),
  suggestions: () => api.get<string[]>("/assistant/suggestions"),
  warmup: () => api.get<void>("/assistant/warmup").catch(() => undefined),
  confirm: (id: string) => api.post<{ message: PilotMessage; status: string }>(`/assistant/actions/${id}/confirm`),
  cancel: (id: string) => api.post<{ message: PilotMessage; status: string }>(`/assistant/actions/${id}/cancel`),
};

export const newRequestId = () => (globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`).replace(/-/g, "");

/** POST a message and call `onEvent` for every streamed event. Resolves when the stream ends; rejects with a readable message on HTTP errors. */
export async function streamChat(body: { message: string; conversation_id?: number | null; page?: string; dataset_id?: number | null }, onEvent: (e: PilotEvent) => void, signal?: AbortSignal): Promise<void> {
  const t = tokenStore.get();
  const res = await fetch(`${API_BASE}/assistant/chat/stream`, {
    method: "POST", signal, headers: { "Content-Type": "application/json", ...(t ? { Authorization: `Bearer ${t}` } : {}) },
    body: JSON.stringify({ ...body, request_id: newRequestId() }),
  });
  if (!res.ok) {
    const j = await res.json().catch(() => null);
    throw new Error(typeof j?.detail === "string" ? j.detail : `Request failed (${res.status})`);
  }
  if (!res.body) throw new Error("Streaming is not supported by this browser.");
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const { events, rest } = parseNdjson(buf);
    buf = rest;
    events.forEach(onEvent);
  }
  buf += dec.decode();
  parseNdjson(buf + "\n").events.forEach(onEvent);
}

/** Pure update of the message list for a streamed event. React may call state updaters twice, so this must give the same result every time. */
export function applyStreamEvent(x: PilotMessage[], tmpId: string, e: PilotEvent): PilotMessage[] {
  const has = x.some((m) => m.id === tmpId);
  if (e.type === "delta") return has ? x.map((m) => (m.id === tmpId ? { ...m, content: m.content + e.text } : m)) : [...x, { id: tmpId, role: "assistant", content: e.text, streaming: true }];
  if (e.type === "final") return has ? x.map((m) => (m.id === tmpId ? e.message : m)) : [...x, e.message];
  return x;
}
