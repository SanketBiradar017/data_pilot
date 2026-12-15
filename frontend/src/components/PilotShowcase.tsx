import { Plane } from "./pilot/PilotPanel";

const LINES = [
  "Ask in plain words. It reads your data and asks before taking any action.",
  "Open: click the plane (bottom-right) or AI Pilot in the sidebar.",
  "Maximise with the expand button; minimise with X or Esc. Your chat is kept.",
  "Turn it off with the On/Off switch in its header; turn it back on from the sidebar.",
];

/** Compact AI Pilot blurb; each line mirrors a real control in the in-app panel. */
export function PilotShowcase() {
  return (
    <div className="mx-auto flex max-w-3xl flex-col items-center gap-6 rounded-2xl border border-white/10 bg-white/[.03] p-6 sm:flex-row sm:items-start">
      <Plane className="!w-24 shrink-0" />
      <div>
        <h2 className="text-xl font-bold text-white">AI Pilot <span className="text-sm font-medium text-brand-400">· your built-in assistant</span></h2>
        <ul className="mt-3 space-y-1.5">
          {LINES.map((l) => <li key={l} className="flex items-start gap-2 text-sm text-slate-400"><span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-brand-400" />{l}</li>)}
        </ul>
      </div>
    </div>
  );
}
