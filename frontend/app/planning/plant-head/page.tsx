"use client";
import React, { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CalendarRange, CheckCircle2, Printer, Search, Truck } from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import { getPlantHeadDashboard, PlantHeadDashboard, PlantHeadRow } from "@/lib/api";

// Plant Head weekly follow-up: work orders by commitment date. For this week and next week it shows what has to be
// DISPATCHED (commitment date in the week) and which stages have to be DONE (planned finish in the week).

type Tab = "THIS" | "NEXT" | "OVERDUE" | "LATER" | "NO_DATE";
const dm = (iso?: string | null) => (iso ? new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short" }) : "—");
const dmy = (iso?: string | null) => (iso ? new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const errText = (e: any, fb: string) => e?.response?.data?.detail || e?.message || fb;

export default function PlantHeadPage() {
  const [data, setData] = useState<PlantHeadDashboard | null>(null);
  const [setup, setSetup] = useState("");
  const [customer, setCustomer] = useState("");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [tab, setTab] = useState<Tab>("THIS");
  const [stageF, setStageF] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => { const t = setTimeout(() => setQ(search.trim()), 300); return () => clearTimeout(t); }, [search]);
  useEffect(() => {
    setLoading(true); setError("");
    getPlantHeadDashboard({ setup, customer, q, date_from: dateFrom, date_to: dateTo }).then(setData).catch((e) => setError(errText(e, "Could not load the dashboard."))).finally(() => setLoading(false));
  }, [setup, customer, q, dateFrom, dateTo]);

  const rows = useMemo(() => {
    const all = data?.rows || [];
    const inTab = (r: PlantHeadRow) => {
      if (tab === "THIS") return r.due === "THIS_WEEK" || r.todo_this_week.length > 0;
      if (tab === "NEXT") return r.due === "NEXT_WEEK" || r.todo_next_week.length > 0;
      return r.due === tab;
    };
    return all.filter(inTab).filter((r) => !stageF || (tab === "NEXT" ? r.todo_next_week : r.todo_this_week).some((s) => s.stage === stageF) || r.current_stage === stageF);
  }, [data, tab, stageF]);

  const k = data?.kpis;
  const w = data?.weeks;
  const stageChips = tab === "NEXT" ? data?.stages_next_week : data?.stages_this_week;

  const card = (id: Tab, label: string, sub: string, v?: { wos: number; pcs: number }, tone = "") => (
    <button type="button" onClick={() => { setTab(id); setStageF(""); }}
      className={`rounded-2xl border p-3 text-left transition ${tab === id ? "border-orange-500 ring-2 ring-orange-300/60" : "border-zinc-200 dark:border-zinc-800"} bg-white dark:bg-zinc-900`}>
      <div className="text-[11px] font-bold uppercase tracking-wider text-zinc-500">{label}</div>
      <div className={`text-2xl font-extrabold tabular-nums ${tone}`}>{v?.wos ?? "–"}<span className="ml-1 text-xs font-semibold text-zinc-400">WOs</span></div>
      <div className="text-[11px] text-zinc-500">{(v?.pcs ?? 0).toLocaleString("en-IN")} pcs · {sub}</div>
    </button>
  );

  return (
    <AppShell>
      <div className="mx-auto max-w-[1500px] space-y-4 print:space-y-2">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <div className="flex items-center gap-2"><span className="rounded-md bg-rose-600 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">Plant Head</span><span className="text-xs text-zinc-400">Planning &amp; Scheduling</span></div>
            <h1 className="mt-1 flex items-center gap-2 text-2xl font-extrabold tracking-tight"><CalendarRange className="h-6 w-6 text-rose-500" /> Weekly Follow-up</h1>
            <p className="mt-0.5 max-w-3xl text-xs text-zinc-500">Work orders by commitment date. For each week: what has to be <b>dispatched</b> (commitment date in the week) and which <b>stages have to be done</b> (planned finish in the week). Weeks run Monday to Sunday.</p>
          </div>
          <button onClick={() => window.print()} className="flex items-center gap-1.5 rounded-xl border border-zinc-300 px-3 py-2 text-xs font-bold dark:border-zinc-700 print:hidden"><Printer className="h-3.5 w-3.5" /> Print</button>
        </div>

        <div className="flex flex-wrap items-center gap-2 print:hidden">
          <select value={setup} onChange={(e) => setSetup(e.target.value)} aria-label="Setup" className="rounded-xl border border-zinc-300 bg-transparent px-2 py-2 text-xs font-bold dark:border-zinc-700">
            <option value="">All setups</option>{(data?.setups || []).map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <select value={customer} onChange={(e) => setCustomer(e.target.value)} aria-label="Customer" className="max-w-[16rem] rounded-xl border border-zinc-300 bg-transparent px-2 py-2 text-xs font-bold dark:border-zinc-700">
            <option value="">All customers</option>{(data?.customers || []).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <div className="relative w-72">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-zinc-400" />
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Work order, part, customer, PO or OAR…" aria-label="Search" className="w-full rounded-xl border border-zinc-300 bg-transparent py-2 pl-8 pr-2 text-xs dark:border-zinc-700" />
          </div>
          <label className="flex items-center gap-1 text-[11px] font-bold text-zinc-500">Commitment from
            <input type="date" value={dateFrom} max={dateTo || undefined} onChange={(e) => setDateFrom(e.target.value)} aria-label="Commitment date from" className="rounded-xl border border-zinc-300 bg-transparent px-2 py-1.5 text-xs font-semibold text-zinc-800 dark:border-zinc-700 dark:text-zinc-100" />
          </label>
          <label className="flex items-center gap-1 text-[11px] font-bold text-zinc-500">to
            <input type="date" value={dateTo} min={dateFrom || undefined} onChange={(e) => setDateTo(e.target.value)} aria-label="Commitment date to" className="rounded-xl border border-zinc-300 bg-transparent px-2 py-1.5 text-xs font-semibold text-zinc-800 dark:border-zinc-700 dark:text-zinc-100" />
          </label>
          {(setup || customer || search || stageF || dateFrom || dateTo) && <button type="button" onClick={() => { setSetup(""); setCustomer(""); setSearch(""); setStageF(""); setDateFrom(""); setDateTo(""); }} className="text-xs font-bold text-orange-700 hover:underline">Clear filters</button>}
          {w && <span className="ml-auto text-[11px] text-zinc-500">This week {dm(w.this_start)} – {dm(w.this_end)} · Next week {dm(w.next_start)} – {dm(w.next_end)} · as of {dmy(data?.as_of)}</span>}
        </div>

        {error && <div role="alert" className="flex items-center gap-2 rounded-xl border border-rose-300 bg-rose-50 p-3 text-xs font-semibold text-rose-700"><AlertTriangle className="h-4 w-4" />{error}</div>}
        {loading && !data && <div className="p-8 text-center text-xs text-zinc-500">Loading…</div>}

        {data && (<>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            {card("OVERDUE", "Overdue", "commitment passed", k?.overdue, "text-rose-600")}
            {card("THIS", "Dispatch this week", "due by " + dm(w?.this_end), k?.dispatch_this_week, "text-orange-600")}
            {card("NEXT", "Dispatch next week", "due by " + dm(w?.next_end), k?.dispatch_next_week, "text-sky-600")}
            {card("LATER", "Later", "after next week", k?.later)}
            {card("NO_DATE", "No commitment date", "planner to set", k?.no_date, "text-zinc-500")}
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            {([["This week", data.stages_this_week, "THIS"], ["Next week", data.stages_next_week, "NEXT"]] as const).map(([label, list, t]) => (
              <div key={label} className="rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
                <div className="mb-1.5 text-[11px] font-bold uppercase tracking-wider text-zinc-500">Stage work to finish — {label}</div>
                {list.length === 0 ? <div className="text-xs text-zinc-400">Nothing planned to finish.</div> : (
                  <div className="flex flex-wrap gap-1.5">
                    {list.map((s) => (
                      <button key={s.stage} type="button" onClick={() => { setTab(t); setStageF(stageF === s.stage && tab === t ? "" : s.stage); }}
                        className={`rounded-lg border px-2.5 py-1 text-xs font-bold ${stageF === s.stage && tab === t ? "border-orange-500 bg-orange-50 text-orange-700 dark:bg-orange-950/40" : "border-zinc-200 dark:border-zinc-700"}`}>
                        {s.stage} <span className="font-extrabold tabular-nums">{s.wos}</span><span className="text-[10px] font-semibold text-zinc-500"> WO · {s.pcs.toLocaleString("en-IN")} pcs</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            {([["THIS", "This week"], ["NEXT", "Next week"], ["OVERDUE", "Overdue"], ["LATER", "Later"], ["NO_DATE", "No date"]] as [Tab, string][]).map(([id, label]) => (
              <button key={id} type="button" onClick={() => { setTab(id); setStageF(""); }}
                className={`rounded-full px-3 py-1 font-bold ${tab === id ? "bg-orange-600 text-white" : "border border-zinc-300 dark:border-zinc-700"}`}>{label}</button>
            ))}
            <span className="ml-2 text-zinc-500">{rows.length} work orders{stageF ? ` · stage ${stageF}` : ""}{k && k.ready_to_dispatch.wos ? ` · ${k.ready_to_dispatch.wos} at Packing / Dispatch now` : ""}</span>
          </div>

          <div className="overflow-x-auto rounded-2xl border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900">
            <table className="w-full min-w-[1100px] text-xs">
              <thead>
                <tr className="bg-amber-400/90 text-zinc-900">
                  <th className="p-2 text-center">FIFO #</th><th className="p-2 text-left">Setup</th><th className="p-2 text-left">WO</th><th className="p-2 text-left">Customer</th>
                  <th className="p-2 text-left">Part</th><th className="p-2 text-right">Qty</th><th className="p-2 text-left">Now at</th>
                  <th className="p-2 text-left">{tab === "NEXT" ? "To finish next week" : "To finish this week"}</th><th className="p-2 text-center">Commitment</th><th className="p-2 text-center">Plan finish</th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && <tr><td colSpan={10} className="p-6 text-center text-zinc-500">Nothing here{stageF || setup || customer || q ? " for these filters" : ""}.</td></tr>}
                {rows.map((r) => {
                  const todo = tab === "NEXT" ? r.todo_next_week : r.todo_this_week;
                  const dispatchTag = r.due === "THIS_WEEK" ? "Dispatch this week" : r.due === "NEXT_WEEK" ? "Dispatch next week" : r.due === "OVERDUE" ? "Overdue" : "";
                  return (
                    <tr key={r.wo_number} className="border-t border-zinc-100 align-top dark:border-zinc-800">
                      <td className="p-2 text-center font-extrabold tabular-nums">{r.fifo}</td>
                      <td className="p-2 font-mono">{r.setup_number || <span className="text-zinc-400">—</span>}</td>
                      <td className="p-2"><div className="font-mono font-bold">{r.wo_number}</div><div className="text-[11px] text-zinc-500">{r.oar_numbers.join(", ")}</div></td>
                      <td className="p-2">{r.customer}</td>
                      <td className="p-2"><div className="font-semibold">{r.part_number}</div><div className="text-[11px] text-zinc-500">{r.description}</div></td>
                      <td className="p-2 text-right tabular-nums">{r.qty}</td>
                      <td className="p-2"><span className="font-bold">{r.current_stage || "—"}</span>{r.at_packing && <span className="ml-1 inline-flex items-center gap-0.5 rounded bg-emerald-100 px-1 text-[10px] font-bold text-emerald-700"><Truck className="h-3 w-3" />ready</span>}</td>
                      <td className="p-2">
                        <div className="flex flex-wrap gap-1">
                          {todo.length === 0 && !r.behind_stages.length && <span className="text-zinc-400">—</span>}
                          {todo.map((s) => <span key={s.stage} className="rounded border border-zinc-300 px-1.5 py-0.5 font-bold dark:border-zinc-600">{s.stage} <span className="font-semibold text-zinc-500">by {dm(s.planned_end)}</span></span>)}
                          {tab !== "NEXT" && r.behind_stages.map((s) => <span key={"b" + s.stage} className="rounded border border-rose-300 bg-rose-50 px-1.5 py-0.5 font-bold text-rose-700" title="Planned earlier and still not done">{s.stage} <span className="font-semibold">{s.late_days}d behind</span></span>)}
                        </div>
                      </td>
                      <td className="p-2 text-center"><div className="font-bold tabular-nums">{dmy(r.commitment_date)}</div>{dispatchTag && <div className={`text-[10px] font-bold ${r.due === "OVERDUE" ? "text-rose-600" : "text-orange-600"}`}>{dispatchTag}</div>}</td>
                      <td className="p-2 text-center tabular-nums">{dmy(r.completes_on)}{r.on_time === false ? <div className="text-[10px] font-bold text-rose-600">{r.slip_days} d late</div> : r.on_time ? <div className="inline-flex items-center gap-0.5 text-[10px] font-bold text-emerald-600"><CheckCircle2 className="h-3 w-3" />on time</div> : null}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>)}
      </div>
    </AppShell>
  );
}
