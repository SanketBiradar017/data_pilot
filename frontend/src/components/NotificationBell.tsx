import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { ago } from "../lib/format";
import type { AppNotification } from "../lib/integrations";

export default function NotificationBell({ className = "" }: { className?: string }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const q = useQuery({ queryKey: ["notifications"], queryFn: () => api.get<{ unread: number; items: AppNotification[] }>("/integrations/notifications"), refetchInterval: 60_000 });
  const refresh = () => qc.invalidateQueries({ queryKey: ["notifications"] });
  const readAll = useMutation({ mutationFn: () => api.post("/integrations/notifications/read-all"), onSuccess: refresh });
  const readOne = useMutation({ mutationFn: (id: number) => api.post(`/integrations/notifications/${id}/read`), onSuccess: refresh });
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  const unread = q.data?.unread ?? 0;
  return (
    <div ref={box} className="relative">
      <button type="button" onClick={() => setOpen(!open)} aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`} aria-expanded={open}
        className={`relative rounded p-1.5 hover:bg-side-fg/10 ${className}`}>
        <Bell className="h-4 w-4" />
        {unread > 0 && <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-brand-600 px-1 text-[10px] font-semibold text-on-brand">{unread > 9 ? "9+" : unread}</span>}
      </button>
      {open && (
        <div role="dialog" aria-label="Notifications" className="absolute bottom-full left-0 z-50 mb-2 w-72 rounded-xl border border-slate-200 bg-white text-slate-900 dark:border-white/10 dark:bg-ink-800 dark:text-slate-100">
          <div className="flex items-center justify-between border-b border-slate-100 px-3 py-2 dark:border-white/10"><span className="text-sm font-semibold">Notifications</span>
            {unread > 0 && <button className="text-xs text-brand-700 underline dark:text-brand-400" onClick={() => readAll.mutate()}>Mark all read</button>}</div>
          <ul className="max-h-72 overflow-y-auto">
            {!q.data?.items.length ? <li className="p-4 text-sm text-slate-500">You're all caught up.</li> : q.data.items.map((n) => (
              <li key={n.id}><button type="button" className={`block w-full px-3 py-2 text-left hover:bg-slate-50 dark:hover:bg-white/5 ${n.read ? "opacity-60" : ""}`}
                onClick={() => { if (!n.read) readOne.mutate(n.id); setOpen(false); if (n.link) nav(n.link); }}>
                <span className="block text-sm font-medium">{n.title}</span><span className="line-clamp-2 block text-xs text-slate-500">{n.body}</span><span className="text-[11px] text-slate-400">{ago(n.created_at)}</span></button></li>))}
          </ul>
        </div>)}
    </div>
  );
}
