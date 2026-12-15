import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useState } from "react";
import { Card, Stat } from "../ui";
import { C } from "../../lib/chartTheme";
import { axisWidth, useNumFmt } from "../../lib/numfmt";
import { KINDS, actualOf, monthly, pctChange, project, sensitivity, type Assumptions, type Kind, type MonthPoint, type Totals } from "../../lib/whatif";

export const COLORS: Record<Kind | "actual", string> = { actual: "rgb(var(--slate-500))", worst: C.neg, expected: "rgb(var(--brand-600))", best: C.pos };
const axis = { fontSize: 11, fill: C.axis };

interface Props { actual: Totals; series: MonthPoint[]; scenarios: Record<Kind, Assumptions>; active: Kind; hasCost: boolean }

const Delta = ({ v, suffix = "%", invert = false }: { v: number | null; suffix?: string; invert?: boolean }) => {
  if (v == null) return <span className="text-slate-400">—</span>;
  const good = invert ? v <= 0 : v >= 0;
  return <span className={`text-xs tabular-nums ${Math.abs(v) < 0.005 ? "text-slate-500" : good ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}`}>{v > 0 ? "+" : ""}{v.toFixed(1)}{suffix}</span>;
};

export function WhatIfResults({ actual0, series, scenarios, active, hasCost }: Omit<Props, "actual"> & { actual0: Totals }) {
  const { fmt } = useNumFmt();
  const [metric, setMetric] = useState<"profit" | "revenue">(hasCost ? "profit" : "revenue");
  const actual = actualOf(actual0);
  const cost = hasCost ? actual.cost : undefined;
  const proj = Object.fromEntries(KINDS.map(({ kind }) => [kind, project(actual.revenue, cost, actual.quantity, scenarios[kind])])) as Record<Kind, ReturnType<typeof project>>;
  const key = hasCost ? "profit" : "revenue";
  const fmtPct = (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(1)}%`);

  const rows: { label: string; k: "revenue" | "cost" | "profit" | "margin" | "quantity"; kind: "money" | "pct"; costOnly?: boolean; invert?: boolean }[] = [
    { label: "Revenue", k: "revenue", kind: "money" }, { label: "Operating costs", k: "cost", kind: "money", costOnly: true, invert: true },
    { label: "Profit", k: "profit", kind: "money", costOnly: true }, { label: "Profit margin", k: "margin", kind: "pct", costOnly: true }, { label: "Units sold", k: "quantity", kind: "money" },
  ];
  const visible = rows.filter((r) => (!r.costOnly || hasCost) && actual[r.k] !== undefined);

  const bars = ["revenue", ...(hasCost ? ["cost", "profit"] : [])].map((k) => ({
    name: k === "cost" ? "Costs" : k[0].toUpperCase() + k.slice(1), Actual: (actual as any)[k], ...Object.fromEntries(KINDS.map(({ kind, label }) => [label, (proj[kind] as any)[k]])),
  }));
  const margins = hasCost ? [{ name: "Actual", v: actual.margin ?? 0, fill: COLORS.actual }, ...KINDS.map(({ kind, label }) => ({ name: label.replace(" case", ""), v: proj[kind].margin ?? 0, fill: COLORS[kind] }))] : [];
  const line = series.length >= 2 ? series.map((m) => ({ period: m.period, Actual: metric === "profit" ? m.revenue - (m.cost ?? 0) : m.revenue,
    ...Object.fromEntries(KINDS.map(({ kind, label }) => { const p = monthly([m], scenarios[kind])[0]; return [label, metric === "profit" ? p.profit : p.revenue]; })) })) : [];
  const sens = sensitivity(actual.revenue, cost, actual.quantity, scenarios[active]);
  const tor = sens.map((s) => ({ name: s.label, Decrease: s.down, Increase: s.up }));
  const worstProfit = proj.worst[key]!;

  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat label={`Actual ${key}`} value={fmt(actual[key])} hint={hasCost ? `Margin ${fmtPct(actual.margin)}` : "Historical baseline"} />
        {KINDS.map(({ kind, label }) => {
          const v = proj[kind][key]!;
          return <div key={kind} className="card p-5" style={{ borderTop: `3px solid ${COLORS[kind]}` }}>
            <p className="text-sm text-slate-500">{label}</p>
            <p className="mt-2 font-display text-3xl font-bold leading-tight text-slate-900">{fmt(v)}</p>
            <p className="mt-1 flex items-center gap-2 text-xs text-slate-500"><Delta v={pctChange(v, actual[key])} /> vs actual{hasCost && <span>· margin {fmtPct(proj[kind].margin)}</span>}</p>
          </div>;
        })}
      </div>

      {hasCost && worstProfit < 0 && <p role="alert" className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-200">The worst case turns a profit into a loss of {fmt(Math.abs(worstProfit))}.</p>}

      <Card title="Actual vs scenarios" pad={false}>
        <div className="overflow-x-auto">
          <table className="min-w-full">
            <thead><tr><th className="th">Metric</th>
              <th className="th text-right"><span className="mr-1 rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-bold text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300">ACTUAL</span></th>
              {KINDS.map(({ kind, label }) => <th key={kind} className="th text-right" style={{ borderBottom: `2px solid ${COLORS[kind]}` }}><span className="mr-1 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-800 dark:bg-amber-500/20 dark:text-amber-300">EST.</span>{label}</th>)}</tr></thead>
            <tbody>{visible.map((r) => (
              <tr key={r.k} className="hover:bg-slate-50 dark:hover:bg-white/5">
                <td className="td font-medium">{r.label}</td>
                <td className="td text-right tabular-nums">{r.kind === "pct" ? fmtPct(actual.margin) : fmt(actual[r.k] as number)}</td>
                {KINDS.map(({ kind }) => {
                  const v = proj[kind][r.k] as number | null | undefined; const b = actual[r.k] as number | null | undefined;
                  return <td key={kind} className="td text-right tabular-nums"><span className="font-semibold">{r.kind === "pct" ? fmtPct(v) : v == null ? "—" : fmt(v)}</span>{" "}
                    {r.kind === "pct" ? <Delta v={v != null && b != null ? v - b : null} suffix=" pts" /> : <Delta v={pctChange(v, b)} invert={r.invert} />}</td>;
                })}
              </tr>))}</tbody>
          </table>
        </div>
      </Card>

      <div className="grid gap-5 xl:grid-cols-2">
        <Card title="Revenue, costs and profit">
          <div role="img" aria-label="Grouped bars comparing actual with worst, expected and best case" style={{ height: 280 }}>
            <ResponsiveContainer><BarChart data={bars} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid stroke={C.grid} vertical={false} /><XAxis dataKey="name" tick={axis} /><YAxis tick={axis} width={axisWidth(bars.flatMap((b) => [b.Actual, ...KINDS.map((k) => (b as any)[k.label])]), fmt)} tickFormatter={fmt} />
              <Tooltip formatter={(v) => fmt(Number(v))} cursor={{ fill: C.cursor }} /><Legend />
              <ReferenceLine y={0} stroke={C.axis} />
              <Bar dataKey="Actual" fill={COLORS.actual} radius={[3, 3, 0, 0]} />
              {KINDS.map(({ kind, label }) => <Bar key={kind} dataKey={label} fill={COLORS[kind]} radius={[3, 3, 0, 0]} />)}
            </BarChart></ResponsiveContainer>
          </div>
        </Card>
        {hasCost && (
          <Card title="Profit margin">
            <div role="img" aria-label="Profit margin for actual and each scenario" style={{ height: 280 }}>
              <ResponsiveContainer><BarChart data={margins} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={C.grid} vertical={false} /><XAxis dataKey="name" tick={axis} /><YAxis tick={axis} unit="%" width={48} />
                <Tooltip formatter={(v) => `${Number(v).toFixed(1)}%`} cursor={{ fill: C.cursor }} /><ReferenceLine y={0} stroke={C.axis} />
                <Bar dataKey="v" name="Margin" radius={[3, 3, 0, 0]}>{margins.map((m) => <Cell key={m.name} fill={m.fill} />)}</Bar>
              </BarChart></ResponsiveContainer>
            </div>
          </Card>)}
      </div>

      {line.length > 0 && (
        <Card title="Month by month: actual vs scenarios" action={hasCost && (
          <div className="flex gap-1 text-xs">{(["profit", "revenue"] as const).map((m) => <button key={m} type="button" aria-pressed={metric === m} onClick={() => setMetric(m)}
            className={`rounded-md px-2.5 py-1 font-medium capitalize ${metric === m ? "bg-brand-600 text-white" : "border border-slate-300 text-slate-600 dark:border-white/15 dark:text-slate-300"}`}>{m}</button>)}</div>)}>
          <div role="img" aria-label={`Monthly ${metric}: actual and the three scenarios`} style={{ height: 300 }}>
            <ResponsiveContainer><LineChart data={line} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
              <CartesianGrid stroke={C.grid} vertical={false} /><XAxis dataKey="period" tick={axis} /><YAxis tick={axis} width={axisWidth(line.map((l) => l.Actual), fmt)} tickFormatter={fmt} />
              <Tooltip formatter={(v) => fmt(Number(v))} /><Legend /><ReferenceLine y={0} stroke={C.axis} />
              <Line type="monotone" dataKey="Actual" stroke={COLORS.actual} strokeWidth={2.5} dot={false} />
              {KINDS.map(({ kind, label }) => <Line key={kind} type="monotone" dataKey={label} stroke={COLORS[kind]} strokeWidth={2} strokeDasharray="5 4" dot={false} />)}
            </LineChart></ResponsiveContainer>
          </div>
          <p className="mt-2 text-xs text-slate-500">Each month of your actual history, re-run with the scenario assumptions.</p>
        </Card>)}

      <Card title={`What moves ${key} most (${KINDS.find((k) => k.kind === active)!.label.toLowerCase()})`}>
        <div role="img" aria-label="Sensitivity: change in result when each driver moves 10 points" style={{ height: 40 + tor.length * 52 }}>
          <ResponsiveContainer><BarChart data={tor} layout="vertical" margin={{ top: 4, right: 16, left: 8, bottom: 0 }} stackOffset="sign">
            <CartesianGrid stroke={C.grid} horizontal={false} /><XAxis type="number" tick={axis} tickFormatter={fmt} /><YAxis type="category" dataKey="name" tick={axis} width={120} />
            <Tooltip formatter={(v) => fmt(Number(v))} cursor={{ fill: C.cursor }} /><Legend /><ReferenceLine x={0} stroke={C.axis} />
            <Bar dataKey="Decrease" stackId="s" fill={C.neg} /><Bar dataKey="Increase" stackId="s" fill={C.pos} />
          </BarChart></ResponsiveContainer>
        </div>
        <p className="mt-2 text-xs text-slate-500">Change in {key} if that driver moves 10 points up or down, other assumptions unchanged.</p>
      </Card>
    </div>
  );
}
