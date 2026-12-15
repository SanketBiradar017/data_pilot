/** What-if projection. Mirrors backend/app/analytics/whatif.py `project` exactly; both are pinned by the same golden vectors in their tests. */
export type Assumptions = Record<"price_pct" | "volume_pct" | "cost_pct" | "discount_pct" | "discount_reach_pct" | "elasticity" | "fixed_cost_pct", number>;
export type Kind = "worst" | "expected" | "best";
export interface Totals { revenue: number; cost?: number; quantity?: number; profit?: number; margin?: number | null }
export interface Projection extends Totals { price_factor: number; volume_factor: number }
export interface ScenarioDef { name: string; kind: Kind | "custom"; assumptions: Assumptions }
export interface MonthPoint { period: string; revenue: number; cost?: number; quantity?: number }

export const DEFAULTS: Assumptions = { price_pct: 0, volume_pct: 0, cost_pct: 0, discount_pct: 0, discount_reach_pct: 100, elasticity: 0, fixed_cost_pct: 0 };
export const LIMITS: Record<keyof Assumptions, [number, number]> = {
  price_pct: [-90, 500], volume_pct: [-100, 500], cost_pct: [-50, 500], discount_pct: [0, 99], discount_reach_pct: [0, 100], elasticity: [-10, 10], fixed_cost_pct: [0, 100],
};
/** Slider windows are narrower than the accepted range so the controls stay usable; typed values may go further. */
export const SLIDER: Record<keyof Assumptions, [number, number, number]> = {
  price_pct: [-50, 100, 0.5], volume_pct: [-80, 150, 0.5], cost_pct: [-30, 100, 0.5], discount_pct: [0, 60, 0.5], discount_reach_pct: [0, 100, 1], elasticity: [-5, 2, 0.1], fixed_cost_pct: [0, 100, 1],
};
export const LABELS: Record<keyof Assumptions, string> = {
  price_pct: "Selling price", volume_pct: "Sales volume", cost_pct: "Operating costs", discount_pct: "Discount", discount_reach_pct: "Discount reach", elasticity: "Demand sensitivity", fixed_cost_pct: "Fixed-cost share",
};
export const KINDS: { kind: Kind; label: string; text: string }[] = [
  { kind: "worst", label: "Worst case", text: "Things go against you" },
  { kind: "expected", label: "Expected case", text: "Your most likely plan" },
  { kind: "best", label: "Best case", text: "Things go your way" },
];

/** First problem with an assumption set, or null. Out-of-range values are flagged rather than silently clamped. */
export function validate(a: Assumptions): string | null {
  for (const k of Object.keys(LIMITS) as (keyof Assumptions)[]) {
    const v = a[k];
    if (typeof v !== "number" || !Number.isFinite(v)) return `${LABELS[k]} must be a number`;
    if (v < LIMITS[k][0] || v > LIMITS[k][1]) return `${LABELS[k]} must be between ${LIMITS[k][0]} and ${LIMITS[k][1]}`;
  }
  return null;
}

export function factors(a: Assumptions): [number, number] {
  const pf = (1 + a.price_pct / 100) * (1 - (a.discount_pct * a.discount_reach_pct) / 10000);
  const vf = Math.max(0, (1 + a.volume_pct / 100) * (1 + a.elasticity * (pf - 1)));
  return [pf, vf];
}

export function project(rev: number, cost: number | undefined, qty: number | undefined, a: Assumptions): Projection {
  const [pf, vf] = factors(a);
  const r = rev * pf * vf;
  const out: Projection = { revenue: r, price_factor: pf, volume_factor: vf };
  if (qty !== undefined) out.quantity = qty * vf;
  if (cost !== undefined) {
    const phi = a.fixed_cost_pct / 100;
    const c = cost * ((1 - phi) * vf + phi) * (1 + a.cost_pct / 100);
    out.cost = c; out.profit = r - c; out.margin = r > 1e-9 ? ((r - c) / r) * 100 : null;
  }
  return out;
}

export const actualOf = (t: Totals): Totals => ({ ...t, ...(t.cost !== undefined ? { profit: t.revenue - (t.cost ?? 0), margin: t.revenue > 1e-9 ? ((t.revenue - (t.cost ?? 0)) / t.revenue) * 100 : null } : {}) });

/** Profit (or revenue) swing from moving each driver ±step, others held. Sorted by size. */
export function sensitivity(rev: number, cost: number | undefined, qty: number | undefined, a: Assumptions, step = 10) {
  const metric = cost !== undefined ? "profit" : "revenue";
  const base = project(rev, cost, qty, a)[metric]!;
  const drivers: (keyof Assumptions)[] = ["price_pct", "volume_pct", ...(cost !== undefined ? ["cost_pct" as const] : []), "discount_pct"];
  return drivers.map((k) => {
    const at = (s: number) => project(rev, cost, qty, { ...a, [k]: Math.min(LIMITS[k][1], Math.max(LIMITS[k][0], a[k] + s * step)) })[metric]! - base;
    const down = at(-1), up = at(1);
    return { driver: k, label: LABELS[k], down, up, swing: Math.abs(up - down) };
  }).sort((x, y) => y.swing - x.swing);
}

/** Each month of actuals pushed through the same assumptions (shows the scenario against the real seasonal shape). */
export const monthly = (series: MonthPoint[], a: Assumptions) => series.map((m) => ({ period: m.period, actual: m, ...project(m.revenue, m.cost, m.quantity, a) }));

export const pctChange = (now: number | null | undefined, base: number | null | undefined): number | null => (now == null || base == null || base === 0 ? null : ((now - base) / Math.abs(base)) * 100);

export const withSuggestion = (_kind: Kind, patch: Partial<Assumptions> | undefined, elasticity: number): Assumptions => ({ ...DEFAULTS, elasticity, ...(patch ?? {}) });
