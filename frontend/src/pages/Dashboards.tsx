import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LayoutDashboard, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { Card, Empty, ErrorNote, Loading, PageHeader, Spinner } from "../components/ui";
import { ago } from "../lib/format";
import type { Dashboard, DashboardSummary } from "../lib/dashboards";

export default function Dashboards() {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [name, setName] = useState("");
  const list = useQuery({ queryKey: ["dashboards"], queryFn: () => api.get<DashboardSummary[]>("/dashboards") });
  const create = useMutation({ mutationFn: () => api.post<Dashboard>("/dashboards", { name }), onSuccess: (d) => { qc.invalidateQueries({ queryKey: ["dashboards"] }); nav(`/dashboards/${d.id}?edit=1`); } });
  const del = useMutation({ mutationFn: (id: number) => api.del(`/dashboards/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: ["dashboards"] }) });
  const submit = (e: FormEvent) => { e.preventDefault(); if (name.trim()) create.mutate(); };
  return (
    <>
      <PageHeader title="Dashboards" subtitle="Build interactive dashboards from your datasets: KPI cards, charts and tables with filters, drill-down and PDF export." />
      <Card className="mb-6">
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <div className="min-w-[14rem] flex-1"><label className="label" htmlFor="dash-name">New dashboard</label><input id="dash-name" className="input" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Sales overview" /></div>
          <button className="btn-primary" disabled={!name.trim() || create.isPending}>{create.isPending ? <Spinner /> : <Plus className="h-4 w-4" />} Create</button>
        </form>
        <div className="mt-2"><ErrorNote error={create.error ?? del.error} /></div>
      </Card>
      {list.isLoading ? <Loading /> : list.error ? <ErrorNote error={list.error} /> : !list.data?.length ? (
        <Empty icon={LayoutDashboard} title="No dashboards yet" text="Create one above, then add widgets from any of your datasets." />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{list.data.map((d) => (
          <Card key={d.id} className="relative">
            <Link to={`/dashboards/${d.id}`} className="block">
              <h2 className="truncate font-semibold hover:text-brand-600">{d.name}</h2>
              <p className="mt-1 line-clamp-2 min-h-[2.5rem] text-sm text-slate-500">{d.description || "No description"}</p>
              <p className="mt-3 text-xs text-slate-500">{d.widgets} widget{d.widgets === 1 ? "" : "s"} · updated {ago(d.updated_at)}</p>
            </Link>
            <button className="absolute right-3 top-3 rounded p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600" aria-label={`Delete ${d.name}`} onClick={() => confirm(`Delete dashboard "${d.name}"? This cannot be undone.`) && del.mutate(d.id)}><Trash2 className="h-4 w-4" /></button>
          </Card>))}</div>
      )}
    </>
  );
}
