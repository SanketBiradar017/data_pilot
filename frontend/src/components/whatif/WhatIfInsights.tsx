import { AlertTriangle, CheckCircle2, Info, Lightbulb, Loader2, Sparkles, Target, TrendingUp } from "lucide-react";
import { Card, ErrorNote } from "../ui";
import type { WhatIfSimulation } from "../../lib/types";

const META: Record<string, { label: string; icon: typeof Info; tone: string }> = {
  finding: { label: "Outcome", icon: TrendingUp, tone: "text-brand-600 dark:text-brand-400" },
  range: { label: "Range", icon: Target, tone: "text-brand-600 dark:text-brand-400" },
  risk: { label: "Risk", icon: AlertTriangle, tone: "text-red-600 dark:text-red-400" },
  caution: { label: "Check this assumption", icon: Info, tone: "text-amber-600 dark:text-amber-400" },
  driver: { label: "Biggest lever", icon: Lightbulb, tone: "text-brand-600 dark:text-brand-400" },
  opportunity: { label: "To hold profit", icon: Target, tone: "text-emerald-600 dark:text-emerald-400" },
  recommendation: { label: "Suggestion", icon: CheckCircle2, tone: "text-emerald-600 dark:text-emerald-400" },
};

export function WhatIfInsights({ data, loading, error, stale, disabled, onRun }: { data?: WhatIfSimulation; loading: boolean; error: unknown; stale: boolean; disabled: boolean; onRun: () => void }) {
  return (
    <Card title="AI insights: what could happen" action={
      <button type="button" className="btn-primary !py-1.5" onClick={onRun} disabled={loading || disabled}>
        {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}{data ? "Refresh insights" : "Explain these scenarios"}
      </button>}>
      {error ? <ErrorNote error={error} /> : null}
      {!data && !loading && !error && <p className="text-sm text-slate-500">Get a plain-language explanation of the three outcomes, the biggest risks and the levers that matter most, computed from your own numbers.</p>}
      {data && (
        <div className="space-y-4">
          {stale && <p role="status" className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-500/10 dark:text-amber-200">You changed the assumptions after these insights were written. Refresh to update them.</p>}
          {data.narrative && (
            <div className="rounded-xl border border-brand-300/50 bg-brand-50 p-4 dark:border-brand-500/30 dark:bg-brand-500/10">
              <p className="mb-1 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-brand-700 dark:text-brand-300"><Sparkles className="h-3.5 w-3.5" />{data.ai_enhanced ? "AI summary" : "Summary"}</p>
              <p className="text-sm leading-relaxed text-slate-800 dark:text-slate-100">{data.narrative}</p>
              {!data.ai_enhanced && <p className="mt-2 text-xs text-slate-500">Written from rules because no AI model is configured or its rewrite added numbers that were not in your data.</p>}
            </div>)}
          <ul className="space-y-2">
            {data.insights.map((i, k) => { const m = META[i.kind] ?? META.finding; return (
              <li key={k} className="flex gap-3 rounded-lg border border-slate-200 p-3 dark:border-white/10">
                <m.icon className={`mt-0.5 h-4 w-4 shrink-0 ${m.tone}`} />
                <div><p className={`text-xs font-semibold uppercase tracking-wide ${m.tone}`}>{m.label}</p><p className="text-sm text-slate-700 dark:text-slate-200">{i.text}</p></div>
              </li>); })}
          </ul>
          <p className="text-xs text-slate-500">{data.disclaimer}</p>
        </div>)}
    </Card>
  );
}
