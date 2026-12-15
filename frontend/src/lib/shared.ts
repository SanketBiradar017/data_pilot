import { API_BASE, tokenStore } from "../api/client";

const key = (token: string) => `datapilot.share.${token}`;
export const viewerStore = {
  get: (t: string) => { try { return sessionStorage.getItem(key(t)); } catch { return null; } },
  set: (t: string, v: string) => { try { sessionStorage.setItem(key(t), v); } catch { /* ignore */ } },
  clear: (t: string) => { try { sessionStorage.removeItem(key(t)); } catch { /* ignore */ } },
};
/** After signing in from a private share link, come back to it. */
export const NEXT_KEY = "datapilot.next";

export class ShareError extends Error { constructor(public status: number, message: string) { super(message); } }

/** Plain fetch for the public viewer API: never goes through the app client (a 401 there would sign a viewer out). */
export async function sharedFetch(token: string, path: string, body?: unknown): Promise<Response> {
  const headers: Record<string, string> = {};
  const access = viewerStore.get(token); if (access) headers["X-Share-Access"] = access;
  const app = tokenStore.get(); if (app) headers.Authorization = `Bearer ${app}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(`${API_BASE}/shared/${encodeURIComponent(token)}${path}`, { method: body === undefined && !path.endsWith("export.pdf") ? "GET" : "POST", headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!res.ok) {
    const j = await res.json().catch(() => null);
    throw new ShareError(res.status, typeof j?.detail === "string" ? j.detail : "Something went wrong.");
  }
  return res;
}
export const sharedJson = async <T,>(token: string, path: string, body?: unknown) => (await sharedFetch(token, path, body)).json() as Promise<T>;
