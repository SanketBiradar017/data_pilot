import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { api, tokenStore } from "../../api/client";
import { setTheme } from "../../lib/theme";
import { applyStreamEvent, newRequestId, pilotApi, streamChat, type PilotConversation, type PilotEvent, type PilotMessage, type UiAction } from "../../lib/pilot";

const LS = "datapilot.pilot";
interface Saved { open: boolean; pinned: boolean; max: boolean; cid: number | null }
const load = (): Saved => { try { return { open: false, pinned: true, max: false, cid: null, ...JSON.parse(localStorage.getItem(LS) ?? "{}") }; } catch { return { open: false, pinned: true, max: false, cid: null }; } };

interface Ctx {
  open: boolean; pinned: boolean; max: boolean; busy: boolean; status: string; messages: PilotMessage[]; conversations: PilotConversation[]; cid: number | null; suggestions: string[]; listOpen: boolean;
  setOpen: (v: boolean) => void; setPinned: (v: boolean) => void; setMax: (v: boolean) => void; setListOpen: (v: boolean) => void;
  send: (text: string) => Promise<void>; newChat: () => void; openChat: (id: number) => Promise<void>; deleteChat: (id: number) => Promise<void>;
  confirm: (actionId: string) => Promise<void>; cancel: (actionId: string) => Promise<void>; stop: () => void;
}
const C = createContext<Ctx | null>(null);
export const usePilot = () => { const c = useContext(C); if (!c) throw new Error("usePilot must be used inside PilotProvider"); return c; };

export function PilotProvider({ children }: { children: ReactNode }) {
  const nav = useNavigate();
  const loc = useLocation();
  const qc = useQueryClient();
  const saved = useRef(load()).current;
  const [open, setOpenS] = useState(saved.open);
  const [pinned, setPinnedS] = useState(saved.pinned);
  const [max, setMaxS] = useState(saved.max);
  const [cid, setCid] = useState<number | null>(saved.cid);
  const [messages, setMessages] = useState<PilotMessage[]>([]);
  const [conversations, setConversations] = useState<PilotConversation[]>([]);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [listOpen, setListOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const abort = useRef<AbortController | null>(null);
  const loaded = useRef(false);

  useEffect(() => { try { localStorage.setItem(LS, JSON.stringify({ open, pinned, max, cid })); } catch { /* private mode */ } }, [open, pinned, max, cid]);

  const refreshList = useCallback(() => pilotApi.conversations().then(setConversations).catch(() => undefined), []);

  const runUi = useCallback((acts: UiAction[] | undefined) => {
    for (const a of acts ?? []) {
      if (a.type === "navigate") nav(a.to);
      else if (a.type === "theme") { setTheme(a.value); if (tokenStore.get()) api.put("/settings", { theme: a.value }).catch(() => undefined); }
      else if (a.type === "download") api.download(`/reports/${a.report_id}/download`, `${a.title}.${a.format}`).catch(() => undefined);
      else if (a.type === "refresh") qc.invalidateQueries({ queryKey: [a.what] });
    }
  }, [nav, qc]);

  // load history and suggestions the first time the panel opens (and warm the server)
  useEffect(() => {
    if (!open || loaded.current || !tokenStore.get()) return;
    loaded.current = true;
    pilotApi.warmup(); refreshList(); pilotApi.suggestions().then(setSuggestions).catch(() => undefined);
    if (cid) pilotApi.conversation(cid).then((c) => setMessages(c.messages)).catch(() => { setCid(null); });
  }, [open, cid, refreshList]);

  const addLocal = (m: Partial<PilotMessage> & { role: PilotMessage["role"]; content: string }) => setMessages((x) => [...x, { id: `l${newRequestId()}`, ...m }]);

  const send = useCallback(async (text: string) => {
    const msg = text.trim();
    if (!msg || busy) return;
    setBusy(true); setStatus(""); setListOpen(false);
    const ctl = new AbortController(); abort.current = ctl;
    const tmpId = `s${newRequestId()}`;
    addLocal({ role: "user", content: msg, id: `u${tmpId}` } as any);
    // updaters stay pure (React may run them twice), see applyStreamEvent
    const onEvent = (e: PilotEvent) => {
      if (e.type === "start") { setCid(e.conversation.id); }
      else if (e.type === "status") setStatus(e.text);
      else if (e.type === "delta") {
        setStatus("");
        setMessages((x) => applyStreamEvent(x, tmpId, e));
      } else if (e.type === "final") {
        setMessages((x) => applyStreamEvent(x, tmpId, e));
        setCid(e.conversation.id); runUi(e.message.payload?.ui); refreshList();
      } else if (e.type === "error") addLocal({ role: "assistant", content: e.message, error: true });
    };
    try {
      await streamChat({ message: msg, conversation_id: cid, page: loc.pathname }, onEvent, ctl.signal);
    } catch (err) {
      if ((err as Error).name !== "AbortError") addLocal({ role: "assistant", content: (err as Error).message || "Something went wrong.", error: true });
    } finally { setBusy(false); setStatus(""); abort.current = null; }
  }, [busy, cid, loc.pathname, runUi, refreshList]);

  const resolveAction = useCallback(async (fn: () => Promise<{ message: PilotMessage }>) => {
    try { const r = await fn(); setMessages((x) => [...x, r.message]); runUi(r.message.payload?.ui); } catch (e) { addLocal({ role: "assistant", content: (e as Error).message, error: true }); }
  }, [runUi]);

  const value = useMemo<Ctx>(() => ({
    open, pinned, max, busy, status, messages, conversations, cid, suggestions, listOpen,
    setOpen: setOpenS, setPinned: setPinnedS, setMax: setMaxS, setListOpen,
    send, stop: () => abort.current?.abort(),
    newChat: () => { setCid(null); setMessages([]); setListOpen(false); },
    openChat: async (id) => { const c = await pilotApi.conversation(id); setCid(id); setMessages(c.messages); setListOpen(false); },
    deleteChat: async (id) => { await pilotApi.remove(id); if (id === cid) { setCid(null); setMessages([]); } refreshList(); },
    confirm: (id) => resolveAction(() => pilotApi.confirm(id)), cancel: (id) => resolveAction(() => pilotApi.cancel(id)),
  }), [open, pinned, max, busy, status, messages, conversations, cid, suggestions, listOpen, send, resolveAction, refreshList]);
  return <C.Provider value={value}>{children}</C.Provider>;
}
