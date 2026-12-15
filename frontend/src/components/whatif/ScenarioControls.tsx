import { RotateCcw, Wand2 } from "lucide-react";
import { DEFAULTS, LABELS, LIMITS, SLIDER, validate, type Assumptions } from "../../lib/whatif";

interface Spec { key: keyof Assumptions; unit: string; help: string; show?: (hasCost: boolean) => boolean }
const SPECS: Spec[] = [
  { key: "price_pct", unit: "%", help: "Change in your average selling price." },
  { key: "volume_pct", unit: "%", help: "Change in units sold, before any reaction to price." },
  { key: "cost_pct", unit: "%", help: "Change in operating costs (materials, labour, overheads).", show: (c) => c },
  { key: "discount_pct", unit: "%", help: "Discount offered off the selling price." },
  { key: "discount_reach_pct", unit: "%", help: "Share of sales that receive the discount." },
  { key: "elasticity", unit: "", help: "How demand reacts to price: -1 means a 10% price rise loses about 10% of volume." },
  { key: "fixed_cost_pct", unit: "%", help: "Share of costs that do not move with volume.", show: (c) => c },
];

export function ScenarioControls({ value, onChange, hasCost, color, onReset, onSuggest, canSuggest }: {
  value: Assumptions; onChange: (a: Assumptions) => void; hasCost: boolean; color: string; onReset: () => void; onSuggest?: () => void; canSuggest: boolean;
}) {
  const err = validate(value);
  const set = (k: keyof Assumptions, v: number) => onChange({ ...value, [k]: v });
  return (
    <div>
      <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
        {SPECS.filter((s) => !s.show || s.show(hasCost)).map(({ key, unit, help }) => {
          const [lo, hi, step] = SLIDER[key];
          const v = value[key];
          const bad = !Number.isFinite(v) || v < LIMITS[key][0] || v > LIMITS[key][1];
          return (
            <div key={key}>
              <div className="flex items-center justify-between gap-2">
                <label htmlFor={`wi-${key}`} className="text-sm font-medium text-slate-700 dark:text-slate-200">{LABELS[key]}</label>
                <span className="flex items-center gap-1">
                  <input aria-label={`${LABELS[key]} value`} type="number" step={step} value={Number.isFinite(v) ? v : ""} onChange={(e) => set(key, e.target.value === "" ? NaN : Number(e.target.value))}
                    className={`input !w-20 !py-1 text-right tabular-nums ${bad ? "!border-red-500" : ""}`} />
                  {unit && <span className="w-3 text-xs text-slate-500">{unit}</span>}
                </span>
              </div>
              <input id={`wi-${key}`} type="range" min={lo} max={hi} step={step} value={Math.min(hi, Math.max(lo, Number.isFinite(v) ? v : 0))} onChange={(e) => set(key, Number(e.target.value))}
                aria-label={LABELS[key]} className="mt-2 w-full" style={{ accentColor: color }} />
              <p className="mt-0.5 text-xs text-slate-500">{help}</p>
            </div>
          );
        })}
      </div>
      {err && <p role="alert" className="mt-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-500/10 dark:text-red-300">{err}</p>}
      <div className="mt-5 flex flex-wrap gap-2">
        <button type="button" className="btn-ghost" onClick={onReset}><RotateCcw className="h-4 w-4" /> Reset to no change</button>
        {canSuggest && onSuggest && <button type="button" className="btn-ghost" onClick={onSuggest}><Wand2 className="h-4 w-4" /> Use ranges from my history</button>}
      </div>
    </div>
  );
}

export const isDefault = (a: Assumptions) => (Object.keys(DEFAULTS) as (keyof Assumptions)[]).every((k) => a[k] === DEFAULTS[k]);
