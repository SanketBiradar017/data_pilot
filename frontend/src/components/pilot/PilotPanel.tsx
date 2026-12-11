import clsx from "clsx";
import { ArrowUp, ExternalLink, MessageSquarePlus, Minimize2, Maximize2, PanelLeft, Pin, Square, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { PilotMessage } from "../../lib/pilot";
import { ChartRenderer } from "../ChartRenderer";
import { Spinner } from "../ui";
import { usePilot } from "./PilotProvider";

/** The AutoMail plane: static artwork plus a propeller layer that is the only thing that moves. */
export function Plane({ className = "" }: { className?: string }) {
  return (
    <span className={clsx("pilot-plane", className)} aria-hidden="true">
      <img className="pf-base" src="/pilot/copilot-plane-base.png" alt="" width={382} height={315} draggable={false} />
      <img className="pf-prop" src="/pilot/copilot-plane-prop.png" alt="" width={200} height={200} draggable={false} />
      <img className="pf-hub" src="/pilot/copilot-plane-hub.png" alt="" width={40} height={40} draggable={false} />
    </span>
  );
}

/** Floating plane button. Hidden while the panel is open, and when the user has switched "AI Pilot" off. */
export function PilotLauncher() {
  const { open, pinned, setOpen } = usePilot();
  if (open || !pinned) return null;
  return <button type="button" className="pilot-fab" aria-label="Open AI Pilot" title="AI Pilot" onClick={() => setOpen(true)}><Plane /></button>;
}

function Bubble({ m, last, onConfirm, onCancel, busy }: { m: PilotMessage; last: boolean; onConfirm: (id: string) => void; onCancel: (id: string) => void; busy: boolean }) {
  const nav = useNavigate();
  const { setOpen, setMax } = usePilot();
  const user = m.role === "user";
  const p = m.payload ?? {};
  return (
    <div className={clsx("flex", user ? "justify-end" : "justify-start")}>
      <div className={clsx("max-w-[92%] space-y-2 rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed", user ? "rounded-br-md bg-brand-600 text-white" : m.error ? "rounded-bl-md bg-red-500/10 text-red-700 dark:text-red-300" : "rounded-bl-md bg-slate-100 text-slate-800 dark:bg-white/[.06] dark:text-slate-100")}>
        <p className="whitespace-pre-wrap break-words">{m.content}{m.streaming && <span className="pilot-caret" aria-hidden="true" />}</p>
        {!user && (p.charts ?? []).slice(0, 2).map((c, i) => <div key={i} className="rounded-lg bg-white p-2 dark:bg-ink-900"><ChartRenderer spec={c} height={170} /></div>)}
        {!user && (p.links ?? []).length > 0 && (
          <div className="flex flex-wrap gap-1.5 pt-0.5">
            {p.links!.map((l) => (
              <button key={l.to} type="button" onClick={() => { nav(l.to); setMax(false); if (window.innerWidth < 1024) setOpen(false); }}
                className="inline-flex items-center gap-1 rounded-full border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:border-brand-600 hover:text-brand-700 dark:border-white/15 dark:bg-transparent dark:text-slate-200 dark:hover:border-brand-400 dark:hover:text-brand-400">
                {l.label} <ExternalLink className="h-3 w-3" /></button>))}
          </div>)}
        {!user && last && p.action && (
          <div className="mt-1 rounded-xl border border-amber-400/50 bg-amber-50 p-2.5 dark:border-amber-500/30 dark:bg-amber-500/10">
            <p className="mb-2 text-xs font-medium text-amber-900 dark:text-amber-200">Needs your confirmation</p>
            <div className="flex gap-2">
              <button type="button" disabled={busy} className="btn-primary !px-3 !py-1.5 text-xs" onClick={() => onConfirm(p.action!.id)}>Confirm</button>
              <button type="button" disabled={busy} className="btn-ghost !px-3 !py-1.5 text-xs" onClick={() => onCancel(p.action!.id)}>Cancel</button>
            </div>
          </div>)}
      </div>
    </div>
  );
}

export function PilotPanel() {
  const P = usePilot();
  const [text, setText] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { if (P.open) setTimeout(() => input.current?.focus(), 50); }, [P.open]);
  useEffect(() => { log.current?.scrollTo({ top: log.current.scrollHeight, behavior: "smooth" }); }, [P.messages, P.status]);
  useEffect(() => { const t = input.current; if (t) { t.style.height = "auto"; t.style.height = `${Math.min(t.scrollHeight, 120)}px`; } }, [text]);
  if (!P.open) return null;
  const submit = () => { const t = text.trim(); if (!t || P.busy) return; setText(""); P.send(t); };
  const empty = P.messages.length === 0;
  return (
    <section role="dialog" aria-label="AI Pilot" onKeyDown={(e) => { if (e.key === "Escape") P.setOpen(false); }}
      className={clsx("pilot-panel fixed z-50 flex flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-pop dark:border-white/10 dark:bg-ink-900",
        P.max ? "inset-3 sm:inset-6" : "inset-x-2 bottom-2 top-16 sm:inset-x-auto sm:bottom-4 sm:right-4 sm:top-auto sm:h-[min(680px,calc(100vh-2rem))] sm:w-[420px]")}>
      <header className="flex items-center gap-2 border-b border-slate-200 px-3 py-2.5 dark:border-white/10">
        <button type="button" className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-500/10" aria-label="Conversations" aria-pressed={P.listOpen} title="Conversations" onClick={() => P.setListOpen(!P.listOpen)}><PanelLeft className="h-4 w-4" /></button>
        <Plane className="pilot-plane-sm" />
        <div className="min-w-0 flex-1 leading-tight"><p className="text-sm font-semibold">AI Pilot</p><p className="truncate text-[11px] text-slate-500">Ask in plain words. I only read your data.</p></div>
        <button type="button" role="switch" aria-checked={P.pinned} onClick={() => P.setPinned(!P.pinned)} title="Keep the Pilot on screen"
          className={clsx("inline-flex items-center gap-1 rounded-full border px-2 py-1 text-[11px] font-medium transition", P.pinned ? "border-brand-600 bg-brand-600/10 text-brand-700 dark:border-brand-400 dark:text-brand-400" : "border-slate-300 text-slate-500 dark:border-white/15")}>
          <Pin className="h-3 w-3" /> {P.pinned ? "On" : "Off"}</button>
        <button type="button" className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-500/10" aria-label="New chat" title="New chat" onClick={P.newChat}><MessageSquarePlus className="h-4 w-4" /></button>
        <button type="button" className="hidden rounded-lg p-1.5 text-slate-500 hover:bg-slate-500/10 sm:block" aria-label={P.max ? "Restore size" : "Maximise"} title={P.max ? "Restore" : "Maximise"} onClick={() => P.setMax(!P.max)}>{P.max ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}</button>
        <button type="button" className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-500/10" aria-label="Close" title="Close" onClick={() => P.setOpen(false)}><X className="h-4 w-4" /></button>
      </header>
      <div className="relative min-h-0 flex-1">
        {P.listOpen && (
          <aside className="absolute inset-0 z-10 flex flex-col bg-white dark:bg-ink-900" aria-label="Conversations">
            <p className="px-4 pt-3 text-xs font-semibold uppercase tracking-wide text-slate-500">Chats</p>
            <div className="min-h-0 flex-1 space-y-1 overflow-y-auto p-2">
              {P.conversations.length === 0 && <p className="px-2 py-3 text-sm text-slate-500">No chats yet.</p>}
              {P.conversations.map((c) => (
                <div key={c.id} className={clsx("group flex items-center rounded-lg", c.id === P.cid ? "bg-brand-600/10" : "hover:bg-slate-500/10")}>
                  <button type="button" className="min-w-0 flex-1 truncate px-3 py-2 text-left text-sm" onClick={() => P.openChat(c.id)}>{c.title}</button>
                  <button type="button" aria-label={`Delete chat ${c.title}`} className="mr-1 rounded p-1.5 text-slate-400 opacity-0 hover:text-red-600 focus:opacity-100 group-hover:opacity-100" onClick={() => P.deleteChat(c.id)}><Trash2 className="h-3.5 w-3.5" /></button>
                </div>))}
            </div>
          </aside>)}
        <div ref={log} role="log" aria-live="polite" aria-label="Conversation" className="h-full space-y-3 overflow-y-auto px-3 py-3">
          {empty && (
            <div className="flex h-full flex-col items-center justify-center gap-3 px-3 text-center">
              <Plane className="pilot-plane-lg" />
              <div><p className="font-semibold">How can I help?</p><p className="mt-1 text-sm text-slate-500">Ask about your data, open any page, or have me look for what changed.</p></div>
              <div className="flex flex-wrap justify-center gap-1.5">
                {P.suggestions.map((s) => <button key={s} type="button" onClick={() => P.send(s)} className="rounded-full border border-slate-300 px-3 py-1.5 text-xs text-slate-600 transition hover:border-brand-600 hover:text-brand-700 dark:border-white/15 dark:text-slate-300 dark:hover:border-brand-400 dark:hover:text-brand-400">{s}</button>)}
              </div>
            </div>)}
          {P.messages.map((m, i) => <Bubble key={m.id} m={m} last={i === P.messages.length - 1} busy={P.busy} onConfirm={P.confirm} onCancel={P.cancel} />)}
          {P.busy && <div className="flex items-center gap-2 px-1 text-xs text-slate-500" role="status"><Spinner className="text-brand-600" /> {P.status || "Thinking…"}</div>}
        </div>
      </div>
      <form className="flex items-end gap-2 border-t border-slate-200 p-3 dark:border-white/10" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <textarea ref={input} rows={1} value={text} onChange={(e) => setText(e.target.value)} maxLength={2000} aria-label="Message the AI Pilot" placeholder="Ask anything…"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }}
          className="input max-h-[120px] min-h-[40px] flex-1 resize-none !py-2.5" />
        {P.busy
          ? <button type="button" className="btn-ghost h-10 w-10 shrink-0 !p-0" aria-label="Stop" title="Stop" onClick={P.stop}><Square className="h-3.5 w-3.5 fill-current" /></button>
          : <button type="submit" className="btn-primary h-10 w-10 shrink-0 !p-0" aria-label="Send" title="Send" disabled={!text.trim()}><ArrowUp className="h-4 w-4" /></button>}
      </form>
    </section>
  );
}
